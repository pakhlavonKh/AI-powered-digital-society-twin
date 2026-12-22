"""Unified Project Confidence & Readiness Scorecard across all 5 empirical pillars."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from societytwin.common import utc_now
from societytwin.errors import WorkbenchError
from societytwin.national.controls import ControlsError
from societytwin.national.validation import summarize
from societytwin.validation.pre_registration import list_prospective_forecasts

if TYPE_CHECKING:
    from societytwin.national.service import NationalService


ReadinessTier = Literal["PROTOTYPE_STRUCTURAL", "PARTIAL_CALIBRATED", "CALIBRATED_EMPIRICAL"]


def _is_live_provider_run(run: dict[str, Any]) -> bool:
    """Return True only when a completed experiment actually invoked a live LLM provider or local QLoRA adapter."""
    summary = run.get("summary") or {}
    backend = str(summary.get("backend") or "")
    if backend in ("stub", "calibrated_logit", ""):
        return False
    if backend == "local_qlora":
        return int(summary.get("valid_responses") or 0) > 0
    provider_calls = int(summary.get("provider_calls") or 0)
    transport = str(summary.get("transport") or "").lower()
    return provider_calls > 0 or transport == "live"


def _prereg_db_path(service: NationalService) -> Path:
    return Path(service.settings.state_dir) / "preregistration.sqlite3"


def _detect_local_empirical_bundle(service: NationalService) -> dict[str, Any]:
    """Detect staged KVKK-safe empirical handover files under ``data/empirical_data`` without reading restricted payloads."""
    emp_root = Path(service.settings.repo_root) / "data" / "empirical_data"
    handover = emp_root / "csv_handover"
    assets = {
        "wvs_wave7_tr": (handover / "wvs_wave7_turkey_2018_kvkk_safe.csv").is_file(),
        "ebrd_lits4_tr": (handover / "ebrd_lits4_turkey_2022_2023_kvkk_safe.csv").is_file(),
        "osym_2026_tablo3_onlisans": (handover / "osym_2026_tablo3_onlisans.csv").is_file(),
        "osym_2026_tablo4_lisans": (handover / "osym_2026_tablo4_lisans.csv").is_file(),
        "tuik_he_employment_2025": (handover / "tuik_he_employment_2025").is_dir(),
        "tuik_youth_stats_2025": (handover / "tuik_youth_stats_2025").is_dir(),
        "eurostudent_vii_tr": (handover / "eurostudent_vii_tr").is_dir(),
        "uci_262_gazi_ankara": (handover / "uci_262_gazi_ankara_student_eval_2013.csv").is_file(),
        "osym_2026_ruleset_draft": (emp_root / "osym_ruleset" / "osym_kilavuz_ruleset_verified.yaml").is_file(),
    }
    has_micro = bool(assets["wvs_wave7_tr"] or assets["ebrd_lits4_tr"])
    return {
        "bundle_present": handover.is_dir(),
        "national_attitudinal_external_status": "AVAILABLE_LOCALLY" if has_micro else "UNAVAILABLE",
        "policy_vignette_human_truth_status": "UNAVAILABLE",
        "available_count": sum(1 for v in assets.values() if v),
        "total_tracked": len(assets),
        "assets": assets,
    }


def compute_project_confidence_scorecard(
    service: NationalService,
    *,
    population_id: str | None = None,
) -> dict[str, Any]:
    """Audit and aggregate all 5 empirical confidence pillars without hiding uncalibrated gaps."""
    controls = service.controls_status()
    caps = service.capabilities()
    age_seed_info = service.age_seeds_status()
    acc_report = service.accuracy_report()
    pops = service.list_populations().get("items", [])
    uni_reg = service.university_registry_status()
    placement_runs = service.db.placement_runs()
    univ_runs = service.db.university_runs()
    uquery_runs = service.db.university_query_runs()
    experiments = service.db.experiments()
    exp_runs = service.db.runs()

    # ------------------------------------------------------------------ Pillar 1: Data Grounding
    audits_list = controls.get("audits") or []
    tuik_audit = next((a for a in audits_list if a.get("adapter") == "tuik_long_format_package"), {})
    controls_built = controls.get("status") == "built"
    if not tuik_audit and controls_built:
        try:
            store = service.store()
            tuik_audit = next((a for a in store.audits if a.get("adapter") == "tuik_long_format_package"), {})
        except (WorkbenchError, ControlsError, OSError, ValueError, KeyError):
            tuik_audit = {}

    audit_counts = (tuik_audit.get("counts") or {}) if isinstance(tuik_audit, dict) else {}
    wide_audit = (tuik_audit.get("wide_files") or {}) if isinstance(tuik_audit, dict) else {}
    rejected_rows = int(audit_counts.get("rejected_rows", 0))
    conflicting_keys = int(audit_counts.get("duplicate_keys_conflicting", 0))
    wide_mismatches = int(wide_audit.get("mismatches", 0))
    uni_snapshots = len(uni_reg.get("snapshots") or [])

    p1_gaps: list[str] = []
    if not controls_built:
        p1_gaps.append("TÜİK controls store has not been built yet.")
    if rejected_rows > 0:
        p1_gaps.append(f"TÜİK package has {rejected_rows} rejected row(s).")
    if conflicting_keys > 0:
        p1_gaps.append(f"TÜİK package has {conflicting_keys} conflicting duplicate key(s).")
    if wide_mismatches > 0:
        p1_gaps.append(f"TÜİK wide verification reported {wide_mismatches} mismatch(es).")
    if uni_snapshots == 0:
        p1_gaps.append("No ÖSYM/YÖK Atlas SQLite university registry snapshot imported.")

    p1_score = (
        (0.60 if controls_built else 0.0)
        + (0.15 if controls_built and rejected_rows == 0 and conflicting_keys == 0 else 0.0)
        + (0.15 if controls_built and wide_mismatches == 0 else 0.0)
        + (0.10 if uni_snapshots > 0 else 0.0)
    )
    p1_status = (
        "STRONG"
        if controls_built and rejected_rows == 0 and conflicting_keys == 0 and wide_mismatches == 0 and uni_snapshots > 0
        else ("PARTIAL" if controls_built else "UNVALIDATED")
    )

    # ------------------------------------------------------------------ Pillar 2: Demographic Synthesis & Forecast Validation
    target_pop = None
    if population_id:
        matches = [p for p in pops if p.get("population_id") == population_id]
        target_pop = matches[0] if matches else None
    elif pops:
        target_pop = pops[0]

    pop_val_summary: dict[str, Any] | None = None
    if target_pop is not None:
        try:
            pop_val = service.validation(target_pop["population_id"])
            val_sum = summarize(pop_val)
            status_counts = val_sum.get("status_counts") or {}
            failed_cells = sum(int(v) for k, v in status_counts.items() if k in ("fail", "error"))
            pop_passed = int(pop_val.get("constraint_violations", 0)) == 0 and failed_cells == 0
            pop_val_summary = {
                "population_id": target_pop["population_id"],
                "synthetic_size": target_pop.get("synthetic_size"),
                "reference_year": target_pop.get("reference_year"),
                "passed": pop_passed,
                "constraint_violations": int(pop_val.get("constraint_violations", 0)),
                "tables_checked": len((pop_val.get("national") or {}).get("tables") or []),
            }
        except (WorkbenchError, ControlsError, OSError, ValueError, KeyError):
            pop_val_summary = None

    p2_gaps: list[str] = [
        "Province-level HLFS & income tables remain published at NUTS-2 (regional fallback applied).",
        "Settlement urbanicity breakdown last updated in TÜİK 2012 control series.",
    ]
    latest_calibration = target_pop.get("calibration") if target_pop is not None else None
    if target_pop is None:
        p2_gaps.append("No synthetic national population has been generated yet.")
    else:
        if pop_val_summary is not None and not pop_val_summary["passed"]:
            p2_gaps.append("Latest generated population failed at least one demographic marginal check.")
        if isinstance(latest_calibration, dict) and not latest_calibration.get("calibrated", False):
            p2_gaps.append(
                "Latest generated population uses a flat marital/education IPF seed; run `python -m societytwin.national build-age-seeds --download` for national age × sex calibration."
            )

    p2_score = (
        (0.45 if controls_built else 0.0)
        + (0.35 if pop_val_summary and pop_val_summary["passed"] else (0.15 if target_pop else 0.0))
        + 0.20  # Cohort-component + Ridge/LightGBM CQR backtest infrastructure available
    )
    p2_status = "VALIDATED_MARGINALS" if (controls_built and pop_val_summary and pop_val_summary["passed"]) else ("PARTIAL" if controls_built else "UNVALIDATED")

    # ------------------------------------------------------------------ Pillar 3: University Placement & Retention Calibration
    n_place = len(placement_runs)
    n_univ = len(univ_runs)
    n_uquery = len(uquery_runs)
    any_osym_verified = any(bool(r.get("osym_verified")) for r in (placement_runs + uquery_runs))
    any_pref_calibrated = any(bool(r.get("coefficients_calibrated")) for r in uquery_runs)
    any_ret_calibrated = any(bool(r.get("coefficients_calibrated")) for r in univ_runs)

    p3_gaps: list[str] = []
    if not any_osym_verified:
        p3_gaps.append("Placement ruleset runs with osym_verified=False (simplified/hypothetical kılavuz proxy).")
    if not any_pref_calibrated:
        p3_gaps.append("No persisted university placement query run uses SMM-calibrated preference coefficients.")
    if not any_ret_calibrated:
        p3_gaps.append("No persisted multi-semester simulation uses SMM-calibrated retention UtilityWeights.")
    p3_gaps.append("Individual student-level transcript/retention panels & stated-choice survey datasets are UNAVAILABLE.")

    p3_score = (
        (0.35 if uni_snapshots > 0 else 0.0)
        + 0.25  # Placement SMM + Split Conformal + Special Quotas + Strategic Rivals implemented
        + 0.20  # Multi-semester retention Powell SMM + Split Conformal implemented
        + (0.10 if any_pref_calibrated or n_uquery > 0 or n_place > 0 else 0.0)
        + (0.10 if any_ret_calibrated else 0.0)
    )
    p3_status = "CALIBRATED_EMPIRICAL" if (any_osym_verified and any_pref_calibrated and any_ret_calibrated) else "PARTIAL_STRUCTURAL"

    # ------------------------------------------------------------------ Pillar 4: Survey & Behavioral Calibration
    n_exps = len(experiments)
    completed_runs = [r for r in exp_runs if r.get("state") in ("completed", "completed_with_errors")]
    live_provider_runs = [r for r in completed_runs if _is_live_provider_run(r)]
    synthetic_placeholder_runs = [
        r
        for r in completed_runs
        if not _is_live_provider_run(r)
        and str((r.get("summary") or {}).get("backend") or "") not in ("stub", "calibrated_logit", "")
    ]
    has_live_llm = any(
        bool(v.get("available"))
        for k, v in (caps.get("backends") or {}).items()
        if k in ("matraix_live", "native_async_live", "local_qlora")
    )

    gpu_bench_path = Path(service.settings.state_dir) / "gpu_benchmarks" / "latest.json"
    gpu_bench: dict[str, Any] | None = None
    if gpu_bench_path.is_file():
        try:
            loaded_gb = json.loads(gpu_bench_path.read_text(encoding="utf-8"))
            if isinstance(loaded_gb, dict) and loaded_gb.get("schema_version") == "gpu-qlora-benchmark-v1":
                gpu_bench = loaded_gb
        except (OSError, ValueError):
            gpu_bench = None
    gpu_gates_approved = (
        gpu_bench is not None
        and (gpu_bench.get("gates_report") or {}).get("release_decision") == "APPROVED"
    )

    emp_bundle = _detect_local_empirical_bundle(service)
    p4_gaps: list[str] = [
        "Direct Ankara policy vignette human ground truth (Dataset B) remains UNAVAILABLE (WVS 2018 / EBRD 2022-2023 cannot proxy transit fare elasticity).",
    ]
    if emp_bundle["bundle_present"]:
        p4_gaps.append(
            f"Local empirical bundle staged ({emp_bundle['available_count']}/{emp_bundle['total_tracked']} sources incl. WVS-7/EBRD-LiTS4/ÖSYM-2026/TÜİK-58027&58017); live evaluation calibration runs pending."
        )
    if gpu_bench is None:
        p4_gaps.append("Persona QLoRA vs base-LLM held-out cross-wave evaluation benchmark not yet executed.")
    else:
        dec_status = (gpu_bench.get("gates_report") or {}).get("release_decision", "UNKNOWN")
        p4_gaps.append(
            f"GPU QLoRA benchmark executed on {gpu_bench.get('base_model')} (gates={dec_status}; "
            "evaluated on synthetic-rule/TÜİK corpus; external human survey wave remains UNAVAILABLE)."
        )
    if not live_provider_runs:
        p4_gaps.append(
            "No completed survey experiment run executed live LLM provider calls "
            f"(stub/zero-cost simulation runs={len(completed_runs)})."
        )

    p4_score = (
        0.25  # Rao-Wu survey bootstrap + 3-engine Rule/Logit/LLM comparison architecture
        + (0.15 if gpu_gates_approved else (0.05 if gpu_bench is not None else 0.0))
        + (0.10 if live_provider_runs else 0.0)
        # Remaining 0.50 reserved strictly for external human-survey ground-truth validation
    )
    p4_status = "UNAVAILABLE_EMPIRICAL_GROUND_TRUTH"

    # ------------------------------------------------------------------ Pillar 5: Pre-Publish Gates & Prospective Pre-Registration
    prereg_summary = list_prospective_forecasts(_prereg_db_path(service))
    prereg_total = int(prereg_summary["total"])
    prereg_scored = int(prereg_summary["scored_count"])
    integrity_ok = bool(prereg_summary["integrity_verified_all"])

    p5_gaps: list[str] = []
    if not integrity_ok:
        p5_gaps.append("One or more pre-registered forecast records failed SHA-256 commitment integrity verification!")
    if prereg_total == 0:
        p5_gaps.append("No prospective ex-ante forecasts have been pre-registered yet.")
    elif prereg_scored == 0:
        p5_gaps.append("Pre-registered forecasts exist, but none have been scored post-release yet (unscored commitments do not add readiness points).")

    p5_score = (
        0.45  # All 6 automated pre-publish validation gates implemented
        + (0.25 if integrity_ok else 0.0)
        + (0.30 if (prereg_scored > 0 and integrity_ok) else 0.0)
    )
    p5_status = (
        "VERIFIED_WITH_SCORED_FORECASTS"
        if (integrity_ok and prereg_scored > 0)
        else ("READY_AWAITING_RELEASE" if integrity_ok else "INTEGRITY_FAILURE")
    )

    # ------------------------------------------------------------------ Aggregate Decomposition
    structural_score = round(
        (0.28 * (1.0 if (controls_built and rejected_rows == 0 and wide_mismatches == 0) else 0.35))
        + (0.22 * (1.0 if (pop_val_summary and pop_val_summary["passed"]) else 0.70))
        + (0.20 * 1.0)  # Placement DA + special sub-quotas + retention SMM + Conformal architecture complete
        + (0.15 * 1.0)  # Survey Rao-Wu + 3-engine baselines + Gates complete
        + (0.15 * (1.0 if integrity_ok else 0.0)),
        4,
    )
    has_local_attitudinal = emp_bundle.get("national_attitudinal_external_status") == "AVAILABLE_LOCALLY"
    empirical_score = round(
        (0.25 * (1.0 if (controls_built and uni_snapshots > 0) else 0.0))
        + (0.20 * min(1.0, (0.6 if any_pref_calibrated else 0.25) + (0.4 if any_osym_verified else 0.0)))
        + (0.25 * (0.0))  # Institutional retention transcripts & individual stated-choice panels unavailable
        + (
            0.20
            * min(
                1.0,
                (0.35 if live_provider_runs else 0.0)
                + (0.20 if has_local_attitudinal else 0.0)
                + (0.25 if gpu_gates_approved else (0.10 if gpu_bench is not None else 0.0)),
            )
        )
        + (0.10 * (1.0 if (prereg_scored > 0 and integrity_ok) else 0.0)),
        4,
    )
    overall_score = round(0.5 * structural_score + 0.5 * empirical_score, 4)

    empirical_tier_met = (
        controls_built
        and rejected_rows == 0
        and conflicting_keys == 0
        and wide_mismatches == 0
        and integrity_ok
        and any_osym_verified
        and bool(live_provider_runs)
        and prereg_scored > 0
    )
    if not controls_built:
        tier: ReadinessTier = "PROTOTYPE_STRUCTURAL"
    elif empirical_tier_met:
        tier = "CALIBRATED_EMPIRICAL"
    else:
        tier = "PARTIAL_CALIBRATED"

    blocking_for_empirical = [
        "Ingest and pass external human survey validation benchmark (currently UNAVAILABLE).",
        "Obtain institutional student-level transcript/retention panel or calibrated university tuition-aid survey.",
    ]
    if gpu_bench is None:
        blocking_for_empirical.insert(
            1, "Execute QLoRA persona vs base-LLM held-out wave evaluation benchmark on GPU."
        )
    elif (gpu_bench.get("gates_report") or {}).get("release_decision") != "APPROVED":
        blocking_for_empirical.insert(
            1,
            "Resolve blocked Phase 4 behavioral/calibration gates on the QLoRA GPU adapter "
            f"(currently {(gpu_bench.get('gates_report') or {}).get('release_decision', 'BLOCKED')}).",
        )
    if not any_osym_verified:
        blocking_for_empirical.append("Load verified official ÖSYM kılavuz ruleset checksum (`osym_verified=True`).")
    if prereg_scored == 0:
        blocking_for_empirical.append("Score at least one SHA-256 pre-registered forecast against post-release TÜİK/ÖSYM data.")

    return {
        "schema_version": "project-scorecard-v1",
        "generated_at": utc_now(),
        "overall_confidence_tier": tier,
        "structural_integrity_score": structural_score,
        "empirical_external_validation_score": empirical_score,
        "overall_readiness_score": overall_score,
        "behavioral_ground_truth_status": "UNAVAILABLE",
        "honest_disclosure": (
            "Structural pipelines, TÜİK/ÖSYM ingestion integrity, Split Conformal intervals, and automated pre-publish gates "
            "are verified, whereas empirical human survey benchmarks, individual YKS candidate preference panels, and longitudinal "
            "student transcript panels remain UNAVAILABLE — preventing promotion to CALIBRATED_EMPIRICAL."
        ),
        "pillars": {
            "data_grounding": {
                "title": "Official TÜİK & ÖSYM Data Grounding",
                "status": p1_status,
                "score": round(p1_score, 4),
                "metrics": {
                    "controls_built": controls_built,
                    "tuik_datasets": audit_counts.get("datasets"),
                    "tuik_indicators": audit_counts.get("indicators"),
                    "tuik_long_rows": audit_counts.get("long_rows"),
                    "rejected_rows": rejected_rows,
                    "conflicting_duplicate_keys": conflicting_keys,
                    "wide_mismatches": wide_mismatches,
                    "university_registry_snapshots": uni_snapshots,
                },
                "gaps": p1_gaps,
            },
            "demographic_forecasting": {
                "title": "Demographic Synthesis & Forecast Validation",
                "status": p2_status,
                "score": round(p2_score, 4),
                "metrics": {
                    "populations_count": len(pops),
                    "latest_population_validation": pop_val_summary,
                    "age_seeds": age_seed_info,
                    "latest_population_calibration": latest_calibration,
                },
                "gaps": p2_gaps,
            },
            "university_calibration": {
                "title": "University Placement & Retention Calibration",
                "status": p3_status,
                "score": round(p3_score, 4),
                "metrics": {
                    "placement_runs": n_place,
                    "university_retention_runs": n_univ,
                    "university_query_runs": n_uquery,
                    "any_osym_verified": any_osym_verified,
                    "any_placement_smm_calibrated": any_pref_calibrated,
                    "any_retention_smm_calibrated": any_ret_calibrated,
                    "osym_special_quotas_supported": True,
                    "strategic_rival_response_supported": True,
                },
                "gaps": p3_gaps,
            },
            "survey_behavioral": {
                "title": "Human Survey & Behavioral Ground Truth",
                "status": p4_status,
                "score": round(p4_score, 4),
                "metrics": {
                    "behavioral_ground_truth_status": "UNAVAILABLE",
                    "national_attitudinal_external_status": emp_bundle["national_attitudinal_external_status"],
                    "local_empirical_bundle": emp_bundle,
                    "experiments_count": n_exps,
                    "completed_runs": len(completed_runs),
                    "non_stub_runs": len(live_provider_runs),
                    "live_provider_runs": len(live_provider_runs),
                    "synthetic_placeholder_runs": len(synthetic_placeholder_runs),
                    "live_llm_configured": has_live_llm,
                    "gpu_benchmark_executed": gpu_bench is not None,
                    "empirical_survey_benchmarks": acc_report,
                    "installation_execution_guards": {
                        "max_calls_per_run": service.settings.max_calls_per_run,
                        "max_cost_usd_per_run": service.settings.max_cost_usd_per_run,
                        "allow_unpriced_live_runs": service.settings.allow_unpriced_live_runs,
                    },
                    "gpu_benchmark": (
                        {
                            "base_model": gpu_bench.get("base_model"),
                            "device": (gpu_bench.get("cuda_compute") or {}).get("device_name"),
                            "peak_vram_mb": gpu_bench.get("peak_vram_mb"),
                            "total_elapsed_sec": gpu_bench.get("total_elapsed_sec"),
                            "base_vs_qlora": gpu_bench.get("base_vs_qlora"),
                            "gates_release_decision": (gpu_bench.get("gates_report") or {}).get("release_decision"),
                        }
                        if gpu_bench is not None
                        else None
                    ),
                },
                "gaps": p4_gaps,
            },
            "gates_and_preregistration": {
                "title": "Pre-Publish Gates & Prospective Pre-Registration",
                "status": p5_status,
                "score": round(p5_score, 4),
                "metrics": {
                    "preregistered_total": prereg_total,
                    "preregistered_registered": int(prereg_summary["registered_count"]),
                    "preregistered_scored": prereg_scored,
                    "integrity_verified_all": integrity_ok,
                    "pre_publish_gates_count": 6,
                },
                "gaps": p5_gaps,
            },
        },
        "blocking_criteria_for_empirical_tier": blocking_for_empirical,
        "scoring_formula": {
            "overall_readiness_score": "0.5 * structural_integrity_score + 0.5 * empirical_external_validation_score",
            "structural_weights": {
                "data_grounding_integrity": 0.28,
                "demographic_marginal_validation": 0.22,
                "placement_da_and_smm_architecture": 0.20,
                "survey_uncertainty_and_gates_architecture": 0.15,
                "sha256_prereg_ledger_integrity": 0.15,
            },
            "empirical_weights": {
                "official_tuik_and_osym_snapshots": 0.25,
                "placement_smm_and_osym_verified": 0.20,
                "human_student_transcript_and_stated_choice_panels": 0.25,
                "live_provider_survey_runs": 0.20,
                "scored_preregistered_forecasts": 0.10,
            },
            "pillar_rules": {
                "survey_behavioral": "0.25 architecture + (0.15 if GPU gates APPROVED else 0.05 if GPU bench ran) + 0.10 live provider calls; 0.50 reserved strictly for human ground truth.",
                "gates_and_preregistration": "0.45 gates + 0.25 SHA-256 ledger integrity + 0.30 post-release scored forecasts; unscored commitments add 0.00.",
            },
        },
    }
