"""Workbench service bridge for Candidate Population v2 (staged enrichment & Method A/B preference pipeline)."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from scenarios.university_llm import check_university_llm_availability, resolve_university_llm_client_spec
from societytwin.candidates.academic_v2 import AcademicConfig, enrich as enrich_academic
from societytwin.candidates.compatibility_v2 import SERIALIZED_V2_ROW_SCHEMA_VERSION, to_placement
from societytwin.candidates.contracts_v2 import CandidateV2, CohortV2, PreferenceChoice, PreferenceList
from societytwin.candidates.demographics_v2 import FILES as EVIDENCE_FILES
from societytwin.candidates.demographics_v2 import DemographicConfig, build_cohort
from societytwin.candidates.economic_v2 import EconomicConfig, enrich_economics
from societytwin.candidates.intelligence_v2 import FACTORS, IntelligenceConfig, enrich_intelligence
from societytwin.candidates.method_a_engine import (
    MethodConfig,
    Scenario,
    catalog_hash,
    evaluate_preference_sensitivity,
    load_features,
    run as run_method_a,
)
from societytwin.candidates.method_a_stabilization import stabilize_catalog
from societytwin.candidates.method_b_comparison import compare_pairs, evaluate as evaluate_method_b_shortlist
from societytwin.candidates.method_b_v2 import offline as run_method_b_offline
from societytwin.candidates.method_b_v2 import parse as parse_method_b_response
from societytwin.candidates.method_b_v2 import render as render_method_b_prompt
from societytwin.candidates.method_b_v2 import shortlist as build_method_b_shortlist
from societytwin.common import canonical_hash, new_id, utc_now
from societytwin.errors import invalid, not_found, unavailable
from societytwin.national.rng import MAX_SEED
from societytwin.national.runner import list_trained_local_qlora_adapters, resolve_local_qlora_spec

if TYPE_CHECKING:
    from societytwin.national.service import NationalService

DEFAULT_AVAILABILITY: dict[str, float] = {
    "TYT": 0.95,
    "SAY": 0.5,
    "EA": 0.55,
    "SOZ": 0.45,
    "DIL": 0.08,
}
CORRELATED_MATRIX: tuple[tuple[float, ...], ...] = (
    (1.0, 0.45, 0.45, 0.45, 0.45),
    (0.45, 1.0, 0.45, 0.45, 0.45),
    (0.45, 0.45, 1.0, 0.45, 0.45),
    (0.45, 0.45, 0.45, 1.0, 0.45),
    (0.45, 0.45, 0.45, 0.45, 1.0),
)
INDEPENDENT_MATRIX: tuple[tuple[float, ...], ...] = (
    (1.0, 0.0, 0.0, 0.0, 0.0),
    (0.0, 1.0, 0.0, 0.0, 0.0),
    (0.0, 0.0, 1.0, 0.0, 0.0),
    (0.0, 0.0, 0.0, 1.0, 0.0),
    (0.0, 0.0, 0.0, 0.0, 1.0),
)
ECONOMIC_PRESETS: dict[str, tuple[float, float]] = {
    "reference": (40_000.0, 300_000.0),
    "low_resource": (20_000.0, 150_000.0),
    "high_resource": (80_000.0, 600_000.0),
}
INTELLIGENCE_PRESETS: dict[str, dict[str, Any]] = {
    "reference": {},
    "high_response": {"response_coefficient": 2.0},
    "low_response": {"response_coefficient": 0.5},
    "unconditional": {"priority_mode": "unconditional"},
}
METHOD_A_PRESETS: dict[str, dict[str, Any]] = {
    "stabilized": {"restriction_policy": "exclude_specialist"},
    "reference": {},
    "stabilized_gap": {"restriction_policy": "exclude_specialist", "max_utility_gap": 0.1},
    "missing_low": {"missing_value": 0.25},
    "seeded_tie_penalized": {
        "restriction_policy": "exclude_specialist",
        "missing_policy": "penalize_by_coverage",
        "missing_value": 0.0,
        "tie_policy": "candidate_seeded_hash",
    },
    "exclude_unknown_tuition": {
        "restriction_policy": "exclude_specialist",
        "missing_policy": "exclude_unknown_tuition",
        "tie_policy": "candidate_seeded_hash",
    },
}
SCENARIO_PRESETS: dict[str, dict[str, Any]] = {
    "baseline": {"scenario_ref": "baseline"},
    "tuition_increase": {"scenario_ref": "tuition-increase", "tuition_change_pct": 20.0, "tuition_target": "foundation"},
    "grant": {"scenario_ref": "grant", "additional_grant": 50_000.0},
    "budget_cut_only": {"scenario_ref": "budget-cut-only", "budget_change_pct": -30.0},
    "budget_cut_response": {
        "scenario_ref": "budget-cut-response",
        "budget_change_pct": -30.0,
        "response_mode": "behavioral_response",
    },
}
REQUIRED_EVIDENCE_KEYS = (
    "entrant_age_sex",
    "province_graduates",
    "applicants",
    "scores",
    "school_cohorts",
    "graduation_status",
)
PREFERRED_V2_SNAPSHOT_ID = "sha256:e0e6cbb3e91e4a9dce26dde346f1d8af518cc97f682f65bb13887e96ac96aada"


class CandidateV2RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    size: int = Field(default=200, ge=20, le=2000)
    seed: int = Field(default=42, ge=0, le=MAX_SEED)
    origin_scope: list[str] = Field(default_factory=list, max_length=81)
    academic_preset: Literal["correlated", "independent"] = "correlated"
    score_kind: Literal["placement_score_obp_adjusted", "raw_exam_score"] = "placement_score_obp_adjusted"
    economic_preset: Literal["reference", "low_resource", "high_resource"] = "reference"
    budget_min: float | None = Field(default=None, ge=0.0, le=10_000_000.0)
    budget_max: float | None = Field(default=None, ge=0.0, le=10_000_000.0)
    intelligence_preset: Literal["reference", "high_response", "low_response", "unconditional"] = "reference"
    method_a_preset: Literal[
        "stabilized",
        "reference",
        "stabilized_gap",
        "missing_low",
        "seeded_tie_penalized",
        "exclude_unknown_tuition",
    ] = "stabilized"
    scenario_preset: Literal["baseline", "tuition_increase", "grant", "budget_cut_only", "budget_cut_response"] = (
        "baseline"
    )
    tuition_change_pct: float | None = Field(default=None, ge=-100.0, le=1000.0)
    budget_change_pct: float | None = Field(default=None, ge=-100.0, le=1000.0)
    additional_grant: float | None = Field(default=None, ge=0.0, le=5_000_000.0)
    response_mode: Literal["circumstances_only", "behavioral_response"] | None = None
    run_method_b: bool = False
    method_b_mode: Literal["offline", "llm", "qlora"] = "offline"
    method_b_count: int = Field(default=10, ge=1, le=25)
    method_b_shortlist_size: int = Field(default=30, ge=5, le=100)
    method_b_model: str | None = Field(default=None, max_length=128)
    snapshot_id: str | None = Field(default=None, max_length=128)


def _locate_evidence_source(service: NationalService) -> Path | None:
    candidates = [
        service.settings.repo_root / "data" / "raw" / "candidate-v2",
        service.settings.repo_root / "tuik_province_data" / "osym" / "evidence",
        service.settings.repo_root / "data" / "raw" / "university" / "osym" / "evidence",
    ]
    for root in candidates:
        if root.is_dir() and all((root / EVIDENCE_FILES[k][0]).is_file() for k in REQUIRED_EVIDENCE_KEYS):
            return root
    return None


def _locate_guide_csv(service: NationalService) -> Path | None:
    candidates = [
        service.settings.repo_root / "tuik_province_data" / "osym" / "ankara_kilavuz_preplacement_2019_2026.csv",
        service.settings.repo_root / "data" / "raw" / "university" / "osym" / "ankara_kilavuz_preplacement_2019_2026.csv",
    ]
    for p in candidates:
        if p.is_file():
            return p
    return None


def _inspect_and_prepare_evidence(service: NationalService) -> tuple[bool, Path | None, list[dict[str, Any]], list[str]]:
    """Verify exact SHA-256 or Git CRLF->LF-normalized SHA-256 of local v2 evidence files."""
    src_root = _locate_evidence_source(service)
    reasons: list[str] = []
    if src_root is None:
        reasons.append(
            "Required v2 evidence CSVs not found under data/raw/candidate-v2 or tuik_province_data/osym/evidence."
        )
        return False, None, [], reasons

    cache_root = service.settings.state_dir / "candidate_v2_evidence"
    needs_normalized_copy = False
    entries: list[dict[str, Any]] = []

    for key, (fname, expected) in EVIDENCE_FILES.items():
        path = src_root / fname
        required = key in REQUIRED_EVIDENCE_KEYS
        if not path.is_file():
            entries.append({"evidence_id": key, "filename": fname, "present": False, "verified": False, "required": required})
            if required:
                reasons.append(f"Missing required evidence file: {fname}")
            continue
        raw = path.read_bytes()
        exact_sha = hashlib.sha256(raw).hexdigest()
        lf_bytes = raw.replace(b"\r\n", b"\n")
        lf_sha = hashlib.sha256(lf_bytes).hexdigest()
        if exact_sha == expected:
            entries.append(
                {"evidence_id": key, "filename": fname, "present": True, "verified": True, "eol": "lf", "required": required}
            )
        elif lf_sha == expected:
            needs_normalized_copy = True
            entries.append(
                {
                    "evidence_id": key,
                    "filename": fname,
                    "present": True,
                    "verified": True,
                    "eol": "crlf_normalized",
                    "required": required,
                }
            )
        else:
            entries.append({"evidence_id": key, "filename": fname, "present": True, "verified": False, "required": required})
            if required:
                reasons.append(f"SHA-256 mismatch for required evidence file: {fname}")

    if reasons:
        return False, None, entries, reasons

    if not needs_normalized_copy:
        return True, src_root, entries, []

    cache_root.mkdir(parents=True, exist_ok=True)
    for key, (fname, expected) in EVIDENCE_FILES.items():
        src_file = src_root / fname
        if not src_file.is_file():
            continue
        raw = src_file.read_bytes()
        normalized = raw if hashlib.sha256(raw).hexdigest() == expected else raw.replace(b"\r\n", b"\n")
        if hashlib.sha256(normalized).hexdigest() != expected:
            continue
        dst_file = cache_root / fname
        if not dst_file.is_file() or hashlib.sha256(dst_file.read_bytes()).hexdigest() != expected:
            tmp_file = cache_root / f".{fname}.tmp"
            tmp_file.write_bytes(normalized)
            shutil.move(str(tmp_file), str(dst_file))

    return True, cache_root, entries, []


def _resolve_v2_registry_snapshot(
    service: NationalService, guide_path: Path | None, requested_snapshot: str | None
) -> tuple[str | None, list[dict[str, Any]], str | None]:
    db_path = service.settings.university_db_path
    try:
        snaps_payload = service.list_university_registry_snapshots()
    except Exception:
        snaps_payload = {"available": False, "items": []}
    if not snaps_payload.get("available"):
        return None, [], f"University SQLite registry not found at {db_path}."
    if guide_path is None:
        return None, [], "Pre-placement guide CSV (ankara_kilavuz_preplacement_2019_2026.csv) not found."

    snapshots = [
        {
            "snapshot_id": s["snapshot_id"],
            "source_filename": s.get("source_filename"),
            "imported_at": s.get("imported_at"),
            "verification_status": s.get("verification_status"),
        }
        for s in (snaps_payload.get("items") or [])
    ]
    if not snapshots:
        return None, [], "No source snapshots found in university SQLite registry."

    if requested_snapshot:
        if any(s["snapshot_id"] == requested_snapshot for s in snapshots):
            return requested_snapshot, snapshots, None
        return None, snapshots, f"Unknown university snapshot '{requested_snapshot}'."

    if any(s["snapshot_id"] == PREFERRED_V2_SNAPSHOT_ID for s in snapshots):
        return PREFERRED_V2_SNAPSHOT_ID, snapshots, None
    return snapshots[0]["snapshot_id"], snapshots, None


def get_v2_pipeline_status(service: NationalService) -> dict[str, Any]:
    """Return availability, verified evidence hashes, SQLite snapshot info, and Method B LLM readiness."""
    ev_ok, ev_root, ev_entries, ev_reasons = _inspect_and_prepare_evidence(service)
    guide_path = _locate_guide_csv(service)
    snap_id, snapshots, reg_reason = _resolve_v2_registry_snapshot(service, guide_path, None)
    llm_ok, llm_reason = check_university_llm_availability(
        live_execution_enabled=bool(service.settings.live_execution_enabled),
        model=None,
    )
    qlora_adapters = list_trained_local_qlora_adapters(Path(service.settings.state_dir))
    _, _, _, qlora_reason = resolve_local_qlora_spec(Path(service.settings.state_dir))
    reasons = [*ev_reasons]
    if reg_reason:
        reasons.append(reg_reason)

    guide_sha256 = (
        hashlib.sha256(guide_path.read_bytes()).hexdigest()
        if guide_path is not None and guide_path.is_file()
        else None
    )
    return {
        "available": ev_ok and snap_id is not None,
        "reasons": reasons,
        "evidence_root": str(ev_root) if ev_root else None,
        "evidence_files": ev_entries,
        "guide_path": str(guide_path) if guide_path else None,
        "guide_sha256": guide_sha256,
        "reference_cycle": 2026,
        "evidence_max_year": 2026,
        "default_snapshot_id": snap_id,
        "snapshots": snapshots,
        "method_b_llm": {
            "available": llm_ok,
            "reasons": [llm_reason] if llm_reason else [],
        },
        "method_b_qlora": {
            "available": bool(qlora_adapters) and qlora_reason is None,
            "adapters": qlora_adapters,
            "reasons": [qlora_reason] if qlora_reason else [],
        },
        "presets": {
            "academic": list(("correlated", "independent")),
            "economic": list(ECONOMIC_PRESETS.keys()),
            "intelligence": list(INTELLIGENCE_PRESETS.keys()),
            "method_a": list(METHOD_A_PRESETS.keys()),
            "scenario": list(SCENARIO_PRESETS.keys()),
        },
        "representativeness_audit": {
            "ankara_applicant_universe": "proxy_from_national_entrants_and_hs_graduates",
            "unsupported_joint_links": [
                {"joint_cell": "age_sex_x_home_province", "status": "unscored_unavailable_joint_ground_truth"},
                {"joint_cell": "age_sex_x_educational_background", "status": "unscored_unavailable_joint_ground_truth"},
                {"joint_cell": "multi_track_exam_score_copula", "status": "unscored_unavailable_joint_ground_truth"},
                {"joint_cell": "household_resource_x_education_budget", "status": "unscored_unavailable_joint_ground_truth"},
                {"joint_cell": "individual_applicant_preference_lists", "status": "unscored_unavailable_under_law_6114"},
            ],
        },
        "disclosure": (
            "Development checkpoint pipeline (experimental, uncalibrated). "
            "Statistical transfers and experimental preferences are not representative applicant forecasts or ÖSYM eligibility."
        ),
    }


def _compact_cohort_summary(cohort: CohortV2) -> dict[str, Any]:
    sexes = Counter(c.demographics.sex or "unknown" for c in cohort.candidates)
    provs = Counter(c.demographics.home_province or "unknown" for c in cohort.candidates)
    edus = Counter(c.demographics.educational_background or "unknown" for c in cohort.candidates)
    ages = [c.demographics.age for c in cohort.candidates if c.demographics.age is not None]
    evidence_summary = [
        {
            "key": k,
            "attribute": ref.attribute,
            "classification": ref.classification,
            "kind": ref.kind,
            "source": ref.source,
            "reference_period": ref.reference_period,
            "method": ref.method,
            "validation_status": ref.validation_status,
            "assumptions": list(ref.assumptions),
        }
        for k, ref in sorted(cohort.manifest.evidence.items())
    ]
    return {
        "size": len(cohort.candidates),
        "age_known_count": len(ages),
        "age_mean": round(sum(ages) / len(ages), 2) if ages else None,
        "sex_counts": dict(sexes),
        "top_provinces": [{"province_code": k, "count": v} for k, v in provs.most_common(12)],
        "distinct_provinces": len([k for k in provs if k != "unknown"]),
        "education_counts": dict(edus),
        "evidence": evidence_summary,
        "experimental_assumptions": list(cohort.manifest.experimental_assumptions),
        "missing_evidence": list(cohort.manifest.missing_evidence),
    }


def _run_method_b_live_llm(
    *,
    candidates: tuple[CandidateV2, ...],
    programs: list[dict[str, Any]],
    scenario: Scenario,
    snapshot_id: str,
    shortlist_size: int,
    seed: int,
    model: str | None,
) -> tuple[list[PreferenceList], list[dict[str, Any]], dict[str, Any]]:
    """Run Method B shortlist + render + strict parse against configured OpenAI/Gemini LLM."""
    from openai import OpenAI  # type: ignore

    provider, model_name, api_key, base_url = resolve_university_llm_client_spec(model)
    started = time.perf_counter()

    def _eval_one(cand: CandidateV2) -> tuple[PreferenceList, dict[str, Any]]:
        shared, selected, shortlist_id = build_method_b_shortlist(
            cand, programs, scenario, size=shortlist_size, seed=seed
        )
        system, user = render_method_b_prompt(cand, shared, selected, shortlist_id)
        if not selected:
            env = PreferenceList(
                cohort_id=cand.cohort_id,
                candidate_id=cand.candidate_id,
                snapshot_id=snapshot_id,
                decision_cycle=2026,
                method="method-b-live-llm-runtime",
                method_version="university-response-v1",
                configuration_ref="university-decision-v1",
                scenario_ref=scenario.scenario_ref,
                status="no_feasible_alternatives",
                choices=(),
                diagnostics=("empty shortlist; no model call needed",),
            )
            return env, {
                "candidate_id": cand.candidate_id,
                "status": "no_feasible_alternatives",
                "shortlist_size": 0,
                "shortlist_id": shortlist_id,
                "prompt_characters": 0,
                "model_called": False,
                "input_tokens": 0,
                "output_tokens": 0,
                "error": None,
            }

        last_err: str | None = None
        in_tok = 0
        out_tok = 0
        strict_system = (
            f"{system} Output ONLY a single JSON object with EXACTLY 3 top-level keys: "
            f"'candidate_id' (must equal '{cand.candidate_id}'), "
            "'status' ('generated' if choices non-empty else 'submitted_empty'), and "
            "'choices' (ordered array of at most 24 unique items from alternatives[].program.program_code, "
            "each an object {'program_code': '...', 'position': 1..N} with contiguous 1-based integers starting at 1). "
            "Do NOT include any extra keys or prose."
        )
        for attempt in range(2):
            try:
                client = OpenAI(api_key=api_key, base_url=base_url) if base_url else OpenAI(api_key=api_key)
                resp = client.chat.completions.create(
                    model=model_name,
                    messages=[
                        {"role": "system", "content": strict_system},
                        {"role": "user", "content": user},
                    ],
                    response_format={"type": "json_object"},
                    temperature=0.1,
                    max_tokens=900,
                )
                usage = getattr(resp, "usage", None)
                in_tok += int(getattr(usage, "prompt_tokens", 0) or 0)
                out_tok += int(getattr(usage, "completion_tokens", 0) or 0)
                raw = resp.choices[0].message.content or ""
                env = parse_method_b_response(
                    raw,
                    cand,
                    selected,
                    snapshot_id,
                    2026,
                    scenario.scenario_ref,
                    method="method-b-live-llm-runtime",
                )
                return env, {
                    "candidate_id": cand.candidate_id,
                    "status": env.status,
                    "shortlist_size": len(selected),
                    "shortlist_id": shortlist_id,
                    "prompt_characters": len(system) + len(user),
                    "model_called": True,
                    "attempts": attempt + 1,
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "error": None,
                }
            except Exception as exc:  # noqa: BLE001
                last_err = f"{type(exc).__name__}: {str(exc)[:220]}"

        failed_env = PreferenceList(
            cohort_id=cand.cohort_id,
            candidate_id=cand.candidate_id,
            snapshot_id=snapshot_id,
            decision_cycle=2026,
            method="method-b-live-llm-runtime",
            method_version="university-response-v1",
            configuration_ref="university-decision-v1",
            scenario_ref=scenario.scenario_ref,
            status="failed",
            choices=(),
            diagnostics=(f"LLM response error: {last_err}",),
        )
        return failed_env, {
            "candidate_id": cand.candidate_id,
            "status": "failed",
            "shortlist_size": len(selected),
            "shortlist_id": shortlist_id,
            "prompt_characters": len(system) + len(user),
            "model_called": True,
            "attempts": 2,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "error": last_err,
        }

    workers = min(6, max(1, len(candidates)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(_eval_one, candidates))

    envelopes = [r[0] for r in results]
    rows = [r[1] for r in results]
    total_in = sum(r["input_tokens"] for r in rows)
    total_out = sum(r["output_tokens"] for r in rows)
    model_calls = sum(1 for r in rows if r["model_called"])
    failed_count = sum(1 for r in rows if r["status"] == "failed")
    meta = {
        "transport": "live_llm_api",
        "provider": provider,
        "model": f"{provider}/{model_name}",
        "actual_model_calls": model_calls,
        "requested": len(candidates),
        "completed": len(candidates) - failed_count,
        "failed": failed_count,
        "usage": {
            "input_tokens": total_in,
            "output_tokens": total_out,
            "total_tokens": total_in + total_out,
        },
        "elapsed_seconds": round(time.perf_counter() - started, 2),
    }
    return envelopes, rows, meta


def _run_method_b_local_qlora(
    *,
    candidates: tuple[CandidateV2, ...],
    programs: list[dict[str, Any]],
    scenario: Scenario,
    snapshot_id: str,
    shortlist_size: int,
    seed: int,
    state_dir: Path,
    model: str | None,
) -> tuple[list[PreferenceList], list[dict[str, Any]], dict[str, Any]]:
    from societytwin.training.corpus import GroundingCorpusRecord
    from societytwin.training.qlora_inference import LocalQLoRAChoiceScorer

    adapter_dir, base_model, temperature, error = resolve_local_qlora_spec(state_dir, model)
    if error or adapter_dir is None:
        raise ValueError(error or "Local QLoRA adapter is unavailable.")

    contexts: dict[str, dict[str, Any]] = {}
    remaining: dict[str, list[dict[str, Any]]] = {}
    ranked: dict[str, list[str]] = {}
    scoring_steps: Counter[str] = Counter()
    for candidate in candidates:
        shared, shortlist, shortlist_id = build_method_b_shortlist(
            candidate,
            programs,
            scenario,
            size=shortlist_size,
            seed=seed,
        )
        _, rendered_user = render_method_b_prompt(candidate, shared, shortlist, shortlist_id)
        contexts[candidate.candidate_id] = {
            "candidate": candidate,
            "shared": shared,
            "shortlist": shortlist,
            "shortlist_id": shortlist_id,
            "prompt_payload": json.loads(rendered_user),
        }
        remaining[candidate.candidate_id] = list(shortlist)
        ranked[candidate.candidate_id] = []

    started = time.perf_counter()
    system_prompt = (
        "You are a synthetic university applicant. Choose the most preferred program from the supplied "
        "remaining options, using only the provided candidate and program information. Return one choice ID "
        "from the list. Do not invent programs or infer unavailable facts."
    )
    with LocalQLoRAChoiceScorer(
        adapter_dir=adapter_dir,
        base_model=base_model,
        temperature=temperature,
    ) as scorer:
        for rank_position in range(24):
            records: list[GroundingCorpusRecord] = []
            record_contexts: list[tuple[str, dict[str, dict[str, Any]]]] = []
            for candidate in candidates:
                candidate_id = candidate.candidate_id
                options = remaining[candidate_id]
                if len(ranked[candidate_id]) >= 24 or len(options) < 2:
                    continue
                option_map = {
                    f"choice_{idx + 1:03d}": program
                    for idx, program in enumerate(options)
                }
                context = contexts[candidate_id]
                prompt_payload = dict(context["prompt_payload"])
                prompt_payload["ranking_state"] = {
                    "rank_position": rank_position + 1,
                    "already_ranked_program_codes": ranked[candidate_id],
                    "remaining_options": [
                        {"choice_id": choice_id, "alternative": program}
                        for choice_id, program in option_map.items()
                    ],
                    "instruction": "Select the single most-preferred choice_id among remaining_options.",
                }
                prompt_payload["schema"] = {
                    "choice": "one choice_id from ranking_state.remaining_options",
                }
                option_ids = list(option_map)
                records.append(
                    GroundingCorpusRecord(
                        record_id=f"{candidate_id}:rank:{rank_position + 1}",
                        domain="university_program_preference",
                        source_year=2026,
                        temporal_cutoff_year=2026,
                        province_code="00",
                        province_name="Unknown",
                        stratum_id=f"university:{candidate_id}",
                        system_prompt=system_prompt,
                        user_prompt=json.dumps(prompt_payload, ensure_ascii=False, sort_keys=True),
                        district_ablated_prompt=json.dumps(prompt_payload, ensure_ascii=False, sort_keys=True),
                        option_ids=option_ids,
                        empirical_option_probs=[1.0 / len(option_ids)] * len(option_ids),
                        target_choice=option_ids[0],
                        target_confidence=0.5,
                        uncertainty_reason="Uncalibrated local QLoRA preference ranking.",
                        rationale="Ranking inferred from finite-choice option scores.",
                        is_abstention_example=False,
                        provenance={"synthetic": True, "method": "local_qlora_iterative"},
                        template_family="university_method_b_qlora_v1",
                    )
                )
                record_contexts.append((candidate_id, option_map))

            if not records:
                break
            probabilities = scorer.score(records)
            for (candidate_id, option_map), option_probs in zip(record_contexts, probabilities):
                chosen_id = min(
                    option_map,
                    key=lambda key: (
                        -option_probs[key],
                        option_map[key]["program"]["program_code"],
                    ),
                )
                chosen_program = option_map[chosen_id]
                ranked[candidate_id].append(chosen_program["program"]["program_code"])
                remaining[candidate_id].remove(chosen_program)
                scoring_steps[candidate_id] += 1

        for candidate in candidates:
            candidate_id = candidate.candidate_id
            if len(ranked[candidate_id]) < 24 and len(remaining[candidate_id]) == 1:
                ranked[candidate_id].append(remaining[candidate_id][0]["program"]["program_code"])

    envelopes: list[PreferenceList] = []
    rows: list[dict[str, Any]] = []
    for candidate in candidates:
        candidate_id = candidate.candidate_id
        shortlist = contexts[candidate_id]["shortlist"]
        choices = tuple(
            PreferenceChoice(program_code=program_code, position=position)
            for position, program_code in enumerate(ranked[candidate_id], start=1)
        )
        status = "generated" if choices else "no_feasible_alternatives"
        envelopes.append(
            PreferenceList(
                cohort_id=candidate.cohort_id,
                candidate_id=candidate_id,
                snapshot_id=snapshot_id,
                decision_cycle=2026,
                method="method-b-local-qlora",
                method_version="university-qlora-iterative-v1",
                configuration_ref="university-decision-v1",
                scenario_ref=scenario.scenario_ref,
                status=status,
                choices=choices,
                diagnostics=(
                    "Ordered by iterative local QLoRA Prefix-Trie option probabilities; "
                    "not calibrated for applicant preference and no rationale was generated.",
                ),
            )
        )
        rows.append(
            {
                "candidate_id": candidate_id,
                "status": status,
                "shortlist_size": len(shortlist),
                "shortlist_id": contexts[candidate_id]["shortlist_id"],
                "model_called": scoring_steps[candidate_id] > 0,
                "choice_scoring_steps": scoring_steps[candidate_id],
                "ranked_count": len(choices),
                "error": None,
            }
        )

    total_steps = sum(scoring_steps.values())
    return envelopes, rows, {
        "transport": "local_qlora_iterative",
        "provider": "local",
        "model": model or f"qlora/{adapter_dir.parent.name}",
        "actual_model_calls": total_steps,
        "requested": len(candidates),
        "completed": len(candidates),
        "failed": 0,
        "usage": {"input_tokens": None, "output_tokens": None, "total_tokens": None},
        "elapsed_seconds": round(time.perf_counter() - started, 2),
    }


def _serialize_candidate_row(
    cand: CandidateV2,
    pref_a: PreferenceList,
    prog_lookup: dict[str, dict[str, Any]],
    example_map: dict[str, dict[str, Any]],
    pref_b: PreferenceList | None,
    method_b_meta_row: dict[str, Any] | None,
    proj: Any | None,
    proj_error: str | None,
) -> dict[str, Any]:
    names = {"SOZ": "SÖZ", "DIL": "DİL"}
    scores = [
        {
            "score_type": names.get(r.score_type, r.score_type),
            "raw_score_type": r.score_type,
            "cycle": r.cycle,
            "placement_score": r.placement_score,
            "exam_score": r.exam_score,
            "score": r.placement_score if r.placement_score is not None else r.exam_score,
            "score_kind": (
                "placement_score"
                if r.placement_score is not None
                else ("exam_score" if r.exam_score is not None else "none")
            ),
            "observed_national_rank": r.observed_national_rank,
            "estimated_national_rank": r.estimated_national_rank,
            "estimated_rank_lower_bound": r.estimated_rank_lower_bound,
            "estimated_rank_upper_bound": r.estimated_rank_upper_bound,
            "cohort_rank": r.cohort_rank,
        }
        for r in cand.academic.results
    ]
    ex_details = {c["code"]: c for c in (example_map.get(cand.candidate_id, {}).get("choices") or [])}

    def _resolve_choices(pref: PreferenceList | None) -> list[dict[str, Any]]:
        if pref is None:
            return []
        out = []
        for ch in pref.choices:
            item = prog_lookup.get(ch.program_code)
            feat = item["feature"] if item else None
            det = ex_details.get(ch.program_code) or {}
            out.append(
                {
                    "position": ch.position,
                    "program_code": ch.program_code,
                    "program_name": feat.program_name if feat else ch.program_code,
                    "university_name": feat.university_name if feat else None,
                    "university_type": item.get("university_type") if item else None,
                    "score_type": feat.score_type if feat else None,
                    "subject": feat.subject if feat else None,
                    "tuition": feat.tuition.amount if feat and feat.tuition else None,
                    "utility": det.get("utility"),
                    "coverage": det.get("coverage"),
                    "utility_lower": det.get("utility_lower"),
                    "utility_upper": det.get("utility_upper"),
                    "restriction_status": (det.get("restriction") or {}).get("status"),
                }
            )
        return out

    budget_money = cand.circumstances.annual_education_budget
    liq_money = cand.circumstances.liquid_budget
    ceil_money = cand.circumstances.tuition_ceiling
    aid_money = cand.circumstances.need_aid_grant
    ref_money = budget_money or liq_money or ceil_money or aid_money
    return {
        "schema_version": SERIALIZED_V2_ROW_SCHEMA_VERSION,
        "cohort_id": cand.cohort_id,
        "reference_cycle": pref_a.decision_cycle,
        "candidate_id": cand.candidate_id,
        "demographics": {
            "age": cand.demographics.age,
            "age_source_bin": cand.demographics.age_source_bin,
            "sex": cand.demographics.sex,
            "home_province": cand.demographics.home_province,
            "educational_background": cand.demographics.educational_background,
            "applicant_status": cand.demographics.applicant_status,
        },
        "academic": {
            "availability": dict(cand.academic.availability),
            "results": scores,
            "diploma_eligible": cand.academic.diploma_eligible,
            "diploma_grade": cand.academic.diploma_grade,
            "obp_contribution": cand.academic.obp_contribution,
        },
        "circumstances": {
            "household_resource_category": cand.circumstances.household_resource_category,
            "annual_education_budget": budget_money.amount if budget_money else None,
            "currency": ref_money.currency if ref_money else "TRY",
            "period": ref_money.period if ref_money else "annual",
            "reference_period": ref_money.reference_period if ref_money else None,
            "annual_education_budget_money": budget_money.model_dump(mode="json") if budget_money else None,
            "liquid_budget": liq_money.amount if liq_money else None,
            "liquid_budget_money": liq_money.model_dump(mode="json") if liq_money else None,
            "tuition_ceiling": ceil_money.amount if ceil_money else None,
            "tuition_ceiling_money": ceil_money.model_dump(mode="json") if ceil_money else None,
            "need_aid_grant": aid_money.amount if aid_money else None,
            "need_aid_grant_money": aid_money.model_dump(mode="json") if aid_money else None,
            "allowed_provinces": (
                list(cand.circumstances.allowed_provinces)
                if cand.circumstances.allowed_provinces is not None
                else None
            ),
        },
        "behavior": cand.behavior.model_dump(mode="json") if cand.behavior else None,
        "priorities": (
            {
                "interests": list(cand.priorities.interests),
                "interest_affinities": dict(cand.priorities.interest_affinities or {}),
                "weights": dict(cand.priorities.weights or {}),
                "complete": cand.priorities.complete,
            }
            if cand.priorities
            else None
        ),
        "method_a": {
            "status": pref_a.status,
            "choice_count": len(pref_a.choices),
            "choices": _resolve_choices(pref_a),
            "diagnostics": list(pref_a.diagnostics),
        },
        "method_b": (
            {
                "status": pref_b.status,
                "method": pref_b.method,
                "choice_count": len(pref_b.choices),
                "choices": _resolve_choices(pref_b),
                "diagnostics": list(pref_b.diagnostics),
                "meta": method_b_meta_row,
            }
            if pref_b is not None
            else None
        ),
        "compatibility": {
            "approved": bool(proj.approved) if proj is not None else False,
            "critical": list(proj.critical) if proj is not None else ([proj_error] if proj_error else []),
        },
    }


def run_v2_pipeline_workbench(service: NationalService, req: CandidateV2RunRequest) -> dict[str, Any]:
    """Execute the full Candidate Population v2 staged pipeline and persist results."""
    t0 = time.perf_counter()
    ev_ok, ev_root, ev_entries, ev_reasons = _inspect_and_prepare_evidence(service)
    if not ev_ok or ev_root is None:
        raise unavailable("candidate_v2_evidence_unavailable", "; ".join(ev_reasons) or "Evidence CSVs unavailable.")

    guide_path = _locate_guide_csv(service)
    snapshot_id, _, reg_reason = _resolve_v2_registry_snapshot(service, guide_path, req.snapshot_id)
    if not snapshot_id or guide_path is None:
        raise unavailable("candidate_v2_registry_unavailable", reg_reason or "University registry unavailable.")

    if req.run_method_b and req.method_b_mode == "llm":
        llm_ok, llm_reason = check_university_llm_availability(
            live_execution_enabled=bool(service.settings.live_execution_enabled),
            model=req.method_b_model,
        )
        if not llm_ok:
            raise unavailable(
                "candidate_v2_llm_unavailable",
                llm_reason or "Live LLM execution is unavailable for Method B.",
            )
    elif req.run_method_b and req.method_b_mode == "qlora":
        _, _, _, qlora_reason = resolve_local_qlora_spec(
            Path(service.settings.state_dir),
            req.method_b_model,
        )
        if qlora_reason:
            raise unavailable("candidate_v2_qlora_unavailable", qlora_reason)

    # Validate stage configs
    try:
        dem_cfg = DemographicConfig(
            allow_transfer=True,
            education_strategy="graduation_status_preference_applicants",
            origin_scope=tuple(req.origin_scope),
            missing_policy="error",
        )
        acad_cfg = AcademicConfig(
            score_kind=req.score_kind,
            availability=DEFAULT_AVAILABILITY,
            dependency_version=(
                "experimental-correlated-v1" if req.academic_preset == "correlated" else "experimental-independent-v1"
            ),
            correlation=CORRELATED_MATRIX if req.academic_preset == "correlated" else INDEPENDENT_MATRIX,
        )
        base_bmin, base_bmax = ECONOMIC_PRESETS[req.economic_preset]
        econ_cfg = EconomicConfig(
            budget_min=req.budget_min if req.budget_min is not None else base_bmin,
            budget_max=req.budget_max if req.budget_max is not None else base_bmax,
        )
        intel_cfg = IntelligenceConfig(**INTELLIGENCE_PRESETS[req.intelligence_preset])
        method_cfg = MethodConfig(**METHOD_A_PRESETS[req.method_a_preset])

        scen_kw = dict(SCENARIO_PRESETS[req.scenario_preset])
        if req.tuition_change_pct is not None:
            scen_kw["tuition_change_pct"] = req.tuition_change_pct
        if req.budget_change_pct is not None:
            scen_kw["budget_change_pct"] = req.budget_change_pct
        if req.additional_grant is not None:
            scen_kw["additional_grant"] = req.additional_grant
        if req.response_mode is not None:
            scen_kw["response_mode"] = req.response_mode
        scenario = Scenario(**scen_kw)
    except Exception as exc:  # noqa: BLE001
        raise invalid("invalid_candidate_v2_config", str(exc)) from exc

    # Stages 1..4: Demographics -> Academic -> Economic -> Intelligence
    dem_cohort, dem_diag = build_cohort(req.size, req.seed, dem_cfg, ev_root)
    acad_cohort, acad_diag = enrich_academic(dem_cohort, acad_cfg, ev_root, req.seed)
    econ_cohort, econ_diag = enrich_economics(acad_cohort, econ_cfg, req.seed)
    intel_cohort, intel_diag = enrich_intelligence(econ_cohort, intel_cfg, req.seed)

    # Stage 5: Method A catalog load (+ optional stabilization) & ranking
    db_path = service.resolve_university_db_path(snapshot_id)
    assert db_path is not None
    raw_catalog, audit, snap_meta = load_features(
        str(db_path), str(guide_path), snapshot_id, 2026, "2026-07-01", "experimental"
    )
    stabilized = req.method_a_preset in ("stabilized", "stabilized_gap")
    catalog = stabilize_catalog(raw_catalog, str(guide_path), 2026) if stabilized else raw_catalog
    prog_lookup = {item["feature"].program_code: item for item in catalog}
    valid_program_codes = set(prog_lookup.keys())

    prefs_a, stats_a, examples_a = run_method_a(intel_cohort, catalog, scenario, method_cfg, decision_date="2026-07-01")
    sensitivity_a = evaluate_preference_sensitivity(
        intel_cohort,
        catalog,
        scenario,
        method_cfg,
        base_profiles=prefs_a,
        sample_limit=250,
        decision_date="2026-07-01",
    )
    example_map = {ex["candidate_id"]: ex for ex in examples_a}
    stats_a["feature_coverage"] = {
        "programs": len(catalog),
        "known_tuition": sum(x["feature"].tuition is not None for x in catalog),
        "known_language": sum(x["feature"].teaching_language is not None for x in catalog),
        "known_prior_rank": sum(x["feature"].historical_admission_rank is not None for x in catalog),
        "classified_subject": sum(x["feature"].subject is not None for x in catalog),
        "ambiguous_subject": (
            sum(len(x.get("mapping_matches", ())) > 1 for x in catalog)
            if stabilized
            else sum(len(x["matches"]) > 1 for x in audit)
        ),
        "unclassified_subject": (
            sum(x["feature"].subject is None and not x.get("mapping_matches", ()) for x in catalog)
            if stabilized
            else sum(not x["matches"] for x in audit)
        ),
        "university_identity_conflicts": sum(not x["identity_match"] for x in catalog),
    }

    # Baseline delta comparison if policy scenario modifies economic levers
    baseline_comparison: dict[str, Any] | None = None
    if scenario.tuition_change_pct != 0 or scenario.budget_change_pct != 0 or scenario.additional_grant != 0:
        base_prefs, base_stats, _ = run_method_a(
            intel_cohort, catalog, Scenario(scenario_ref="baseline"), method_cfg, decision_date="2026-07-01"
        )
        pair_cmp = compare_pairs(base_prefs, prefs_a)
        baseline_comparison = {
            "baseline_generated": base_stats.get("generated", 0),
            "policy_generated": stats_a.get("generated", 0),
            "generated_delta": int(stats_a.get("generated", 0)) - int(base_stats.get("generated", 0)),
            "baseline_no_feasible": base_stats.get("no_feasible_alternatives", 0),
            "policy_no_feasible": stats_a.get("no_feasible_alternatives", 0),
            "no_feasible_delta": int(stats_a.get("no_feasible_alternatives", 0))
            - int(base_stats.get("no_feasible_alternatives", 0)),
            "baseline_mean_length": base_stats.get("mean_length"),
            "policy_mean_length": stats_a.get("mean_length"),
            "mean_length_delta": (
                round(float(stats_a["mean_length"]) - float(base_stats["mean_length"]), 3)
                if stats_a.get("mean_length") is not None and base_stats.get("mean_length") is not None
                else None
            ),
            "baseline_mean_first_tuition": base_stats.get("mean_first_tuition_known"),
            "policy_mean_first_tuition": stats_a.get("mean_first_tuition_known"),
            "pair_agreement": pair_cmp,
        }

    # Stage 6: Optional Method B (Shortlist + Offline Stub or Live LLM + Comparison)
    method_b_summary: dict[str, Any] | None = None
    prefs_b_map: dict[str, PreferenceList] = {}
    meta_b_map: dict[str, dict[str, Any]] = {}
    if req.run_method_b:
        b_catalog = catalog if stabilized else stabilize_catalog(raw_catalog, str(guide_path), 2026)
        b_cands = intel_cohort.candidates[: req.method_b_count]
        sub_cohort = intel_cohort.model_copy(
            update={
                "manifest": intel_cohort.manifest.model_copy(update={"size": len(b_cands)}),
                "candidates": b_cands,
            }
        )
        b_eval = evaluate_method_b_shortlist(
            sub_cohort,
            b_catalog,
            scenario,
            prefs_a[: len(b_cands)],
            size=req.method_b_shortlist_size,
            seed=req.seed,
        )
        if req.method_b_mode == "offline":
            b_envelopes: list[PreferenceList] = []
            b_rows: list[dict[str, Any]] = []
            for cand in b_cands:
                env_b, prov_b = run_method_b_offline(
                    cand, b_catalog, scenario, size=req.method_b_shortlist_size, seed=req.seed
                )
                b_envelopes.append(env_b)
                b_rows.append(
                    {
                        "candidate_id": cand.candidate_id,
                        "status": env_b.status,
                        "shortlist_id": prov_b["shortlist_id"],
                        "prompt_characters": prov_b["prompt_characters"],
                        "model_called": False,
                        "error": None,
                    }
                )
            b_meta = {
                "transport": "offline_stub",
                "model": None,
                "actual_model_calls": 0,
                "requested": len(b_cands),
                "completed": len(b_cands),
                "failed": 0,
            }
        elif req.method_b_mode == "llm":
            b_envelopes, b_rows, b_meta = _run_method_b_live_llm(
                candidates=b_cands,
                programs=b_catalog,
                scenario=scenario,
                snapshot_id=snapshot_id,
                shortlist_size=req.method_b_shortlist_size,
                seed=req.seed,
                model=req.method_b_model,
            )
            if b_meta["completed"] == 0:
                first_err = next((r.get("error") for r in b_rows if r.get("error")), None)
                raise unavailable(
                    "candidate_v2_llm_failed",
                    first_err or "All Method B Live LLM evaluations failed.",
                )
        else:
            try:
                b_envelopes, b_rows, b_meta = _run_method_b_local_qlora(
                    candidates=b_cands,
                    programs=b_catalog,
                    scenario=scenario,
                    snapshot_id=snapshot_id,
                    shortlist_size=req.method_b_shortlist_size,
                    seed=req.seed,
                    state_dir=Path(service.settings.state_dir),
                    model=req.method_b_model,
                )
            except (ImportError, OSError, RuntimeError, ValueError) as exc:
                raise unavailable("candidate_v2_qlora_failed", str(exc)) from exc

        b_vs_a = compare_pairs(prefs_a[: len(b_cands)], b_envelopes)
        for cand, env_b, row_meta in zip(b_cands, b_envelopes, b_rows):
            prefs_b_map[cand.candidate_id] = env_b
            meta_b_map[cand.candidate_id] = row_meta
        method_b_summary = {
            **b_meta,
            "shortlist_size": req.method_b_shortlist_size,
            "shortlist_retention": {
                "requested": b_eval["requested"],
                "empty_shortlists": b_eval["empty_shortlists"],
                "mean_shortlist_size": b_eval["mean_shortlist_size"],
                "full_nonempty": b_eval["full_nonempty"],
                "full_first_retained": b_eval["full_first_retained"],
                "full_top3_retained": b_eval["full_top3_retained"],
                "full_top5_retained": b_eval["full_top5_retained"],
                "full_top24_retained": b_eval["full_top24_retained"],
                "a_full_vs_shortlist": b_eval["a1_vs_a2"],
            },
            "method_a_vs_method_b": b_vs_a,
        }

    # Stage 7: Compatibility v2 projection audit (non-strict to expose exact critical blockers)
    critical_counter: Counter[str] = Counter()
    sample_limitations: list[str] = []
    projected_count = 0
    approved_count = 0
    strict_ready_count = 0
    cand_rows: list[dict[str, Any]] = []

    for cand, pref_a in zip(intel_cohort.candidates, prefs_a):
        proj = None
        proj_err = None
        if pref_a.status in ("generated", "submitted_empty", "no_feasible_alternatives"):
            try:
                proj = to_placement(
                    cand,
                    pref_a,
                    cycle=2026,
                    strict=False,
                    cohort=intel_cohort,
                    snapshot_id=snapshot_id,
                    program_codes=valid_program_codes,
                    max_length=method_cfg.max_length,
                )
                projected_count += 1
                if proj.approved:
                    approved_count += 1
                if not proj.critical:
                    strict_ready_count += 1
                for item in proj.critical:
                    critical_counter[item] += 1
                if not sample_limitations:
                    sample_limitations = list(proj.limitations)
            except Exception as exc:  # noqa: BLE001
                proj_err = str(exc)
        else:
            proj_err = f"preferences not available ({pref_a.status})"

        cand_rows.append(
            _serialize_candidate_row(
                cand,
                pref_a,
                prog_lookup,
                example_map,
                prefs_b_map.get(cand.candidate_id),
                meta_b_map.get(cand.candidate_id),
                proj,
                proj_err,
            )
        )

    compatibility_summary = {
        "strict_ready_count": strict_ready_count,
        "non_strict_projected_count": projected_count,
        "approved_count": approved_count,
        "critical_reason_counts": dict(critical_counter),
        "limitations": sample_limitations,
    }

    overview = _compact_cohort_summary(intel_cohort)
    req_payload = req.model_dump(mode="json")
    guide_sha256 = hashlib.sha256(guide_path.read_bytes()).hexdigest()
    manifest = {
        "cohort_id": intel_cohort.manifest.cohort_id,
        "row_schema_version": SERIALIZED_V2_ROW_SCHEMA_VERSION,
        "demographic_cohort_id": dem_cohort.manifest.cohort_id,
        "academic_cohort_id": acad_cohort.manifest.cohort_id,
        "economic_cohort_id": econ_cohort.manifest.cohort_id,
        "snapshot_id": snapshot_id,
        "snapshot": snap_meta,
        "reference_cycle": 2026,
        "decision_date": "2026-07-01",
        "evidence_max_year": 2026,
        "catalog_sha256": catalog_hash(catalog),
        "guide_sha256": guide_sha256,
        "evidence_verified": True,
        "evidence_files_checked": len([e for e in ev_entries if e["verified"]]),
        "evidence_fingerprints": {e["evidence_id"]: EVIDENCE_FILES[e["evidence_id"]][1] for e in ev_entries if e["verified"]},
        "factors": list(FACTORS),
        "runtime_seconds": round(time.perf_counter() - t0, 2),
        "validation_status": "experimental checkpoint; not official ÖSYM eligibility or calibrated demand",
    }
    summary = {
        "cohort": overview,
        "method_a": {
            "method_version": stats_a.get("method_version") or "method-a-v1.0",
            "stabilized": stabilized,
            "scenario": scenario.model_dump(mode="json"),
            "candidate_count": stats_a.get("candidate_count"),
            "program_count": stats_a.get("program_count"),
            "generated": stats_a.get("generated", 0),
            "submitted_empty": stats_a.get("submitted_empty", 0),
            "no_feasible_alternatives": stats_a.get("no_feasible_alternatives", 0),
            "failed": stats_a.get("failed", 0),
            "mean_length": stats_a.get("mean_length"),
            "median_length": stats_a.get("median_length"),
            "top_interval_robust": stats_a.get("top_interval_robust", 0),
            "mean_first_tuition_known": stats_a.get("mean_first_tuition_known"),
            "mean_retained_weighted_coverage": stats_a.get("mean_retained_weighted_coverage"),
            "first_choice_subject": stats_a.get("first_choice_subject", {}),
            "first_choice_university": dict(Counter(stats_a.get("first_choice_university", {})).most_common(12)),
            "first_choice_scholarship": stats_a.get("first_choice_scholarship", {}),
            "feature_coverage": stats_a.get("feature_coverage", {}),
            "field_missingness": stats_a.get("field_missingness", {}),
            "preference_sensitivity": sensitivity_a,
            "examples": examples_a,
        },
        "baseline_comparison": baseline_comparison,
        "method_b": method_b_summary,
        "compatibility": compatibility_summary,
    }
    diagnostics = {
        "demographics": dem_diag,
        "academic": acad_diag,
        "economic": econ_diag,
        "intelligence": intel_diag,
    }

    run_id = new_id("cv2")
    created_at = utc_now()
    record = {
        "run_id": run_id,
        "cohort_id": intel_cohort.manifest.cohort_id,
        "size": req.size,
        "seed": req.seed,
        "request_hash": canonical_hash(req_payload),
        "request": req_payload,
        "manifest": manifest,
        "summary": summary,
        "diagnostics": diagnostics,
        "candidates": cand_rows,
        "created_at": created_at,
    }
    service.db.insert_candidate_v2_run(record)

    return {
        "run_id": run_id,
        "cohort_id": intel_cohort.manifest.cohort_id,
        "size": req.size,
        "seed": req.seed,
        "created_at": created_at,
        "request": req_payload,
        "manifest": manifest,
        "summary": summary,
        "diagnostics": diagnostics,
        "candidates_preview": cand_rows[:25],
        "candidates_total": len(cand_rows),
    }


def list_v2_runs_workbench(service: NationalService) -> dict[str, Any]:
    rows = service.db.candidate_v2_runs()
    return {"items": rows, "total": len(rows)}


def get_v2_run_workbench(service: NationalService, run_id: str) -> dict[str, Any]:
    row = service.db.candidate_v2_run(run_id, include_candidates=True)
    if row is None:
        raise not_found("unknown_candidate_v2_run", f"No candidate v2 run '{run_id}'.")
    cands = row.pop("candidates", [])
    row["candidates_preview"] = cands[:25]
    row["candidates_total"] = len(cands)
    return row


def query_v2_run_candidates_workbench(
    service: NationalService,
    run_id: str,
    *,
    score_type: str | None = None,
    resource_category: str | None = None,
    status: str | None = None,
    has_method_b: bool = False,
    q: str | None = None,
    offset: int = 0,
    limit: int = 25,
) -> dict[str, Any]:
    row = service.db.candidate_v2_run(run_id, include_candidates=True)
    if row is None:
        raise not_found("unknown_candidate_v2_run", f"No candidate v2 run '{run_id}'.")
    all_cands: list[dict[str, Any]] = row.get("candidates") or []
    needle = (q or "").strip().lower()

    filtered: list[dict[str, Any]] = []
    for c in all_cands:
        if score_type:
            st_norm = {"SÖZ": "SOZ", "DİL": "DIL"}.get(score_type, score_type)
            avail = c.get("academic", {}).get("availability", {})
            if avail.get(st_norm) != "available":
                continue
        if resource_category and c.get("circumstances", {}).get("household_resource_category") != resource_category:
            continue
        if status and c.get("method_a", {}).get("status") != status:
            continue
        if has_method_b and c.get("method_b") is None:
            continue
        if needle:
            cid = str(c.get("candidate_id", "")).lower()
            prov = str(c.get("demographics", {}).get("home_province", "")).lower()
            interests = " ".join(c.get("priorities", {}).get("interests") or []).lower()
            top_prog = " ".join(
                f"{ch.get('program_name', '')} {ch.get('university_name', '')}"
                for ch in (c.get("method_a", {}).get("choices") or [])[:3]
            ).lower()
            if needle not in cid and needle not in prov and needle not in interests and needle not in top_prog:
                continue
        filtered.append(c)

    return {
        "run_id": run_id,
        "total": len(filtered),
        "all_total": len(all_cands),
        "offset": offset,
        "limit": limit,
        "items": filtered[offset : offset + limit],
    }
