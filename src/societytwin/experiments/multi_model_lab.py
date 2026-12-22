"""Reproducible Paired Multi-Model Simulation Lab Orchestrator (Workstreams C & I)."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from societytwin.agents.multi_model import (
    BehavioralAgent,
    FoundationLLMAgent,
    LogitAgent,
    MatrAIxPersonaAgentAdapter,
    NormalizedAgentPrediction,
    QLoRAAgent,
    RuleAgent,
)
from societytwin.common import canonical_hash, new_id, utc_now
from societytwin.config import Settings
from societytwin.enrichment.socioeconomic import (
    enrich_resident_socioeconomic,
    load_provincial_socioeconomic_table,
)
from societytwin.evaluation.paired_comparison import compute_paired_comparison
from societytwin.national.personas import build_persona
from societytwin.population.canonical import (
    CanonicalPersona,
    build_cohort_profile,
    from_matraix_persona,
    from_societytwin_persona,
)

LAB_SCENARIOS: dict[str, dict[str, Any]] = {
    "ankara_transit_fare_hike_20pct": {
        "scenario_id": "ankara_transit_fare_hike_20pct",
        "version": "1.0",
        "domain": "transit_fare_policy",
        "title": "Public Transit +20% Tariff Shock (Law 4736 Protection & Socioeconomic Substitution)",
        "description": (
            "Hypothetical policy shock raising standard municipal bus/rail fares by +20% while keeping "
            "Turkish Law No. 4736 65+ free municipal transit rides and student concessions intact."
        ),
        "question": "How would this resident adjust their public transit usage under a +20% fare increase?",
        "parameters": {"tariff_change_percent": 20.0},
        "option_ids": [
            "maintain_usage",
            "reduce_optional_trips",
            "switch_to_private_car_or_taxi",
            "ABSTAIN",
        ],
        "required_attributes": ["age", "car_ownership", "household_income_try"],
        "abstain_on_missing": True,
        "hypothetical": True,
    },
    "municipal_concession_eligibility_v1": {
        "scenario_id": "municipal_concession_eligibility_v1",
        "version": "1.0",
        "domain": "transit_fare_policy",
        "title": "Demography-Conditioned Municipal Transit Concession & Essential Usage Check",
        "description": (
            "Cross-cohort benchmark scenario evaluating statutory age/employment eligibility response "
            "to a mild +10% municipal transit adjustment without requiring private car or detailed earnings."
        ),
        "question": "Given only statutory age bracket and labour status under a +10% fare change, select the most plausible response.",
        "parameters": {"tariff_change_percent": 10.0},
        "option_ids": [
            "maintain_usage",
            "reduce_optional_trips",
            "ABSTAIN",
        ],
        "required_attributes": ["age", "employment"],
        "abstain_on_missing": True,
        "hypothetical": True,
    },
}


class PairedExperimentRequest(BaseModel):
    """Explicit specification for creating and running a paired multi-model experiment (§6.1)."""

    model_config = ConfigDict(extra="forbid")

    scenario_id: str = Field(default="ankara_transit_fare_hike_20pct")
    cohort_ids: list[str] = Field(default_factory=lambda: ["tr_synthetic_ankara_v1", "matraix_reference_v1"], min_length=1, max_length=4)
    agent_ids: list[str] = Field(default_factory=lambda: ["rule_v1", "logit_v1"], min_length=1, max_length=6)
    sample_size: int = Field(default=8, ge=2, le=64)
    seed: int = Field(default=42, ge=0, le=999_999)
    randomized_agent_order: bool = True


def _build_synthetic_tr_records(seed: int) -> list[dict[str, Any]]:
    """Build deterministic Ankara/İstanbul/İzmir synthetic records matching ``build_persona`` contract."""
    rng = np.random.default_rng(int(seed))
    provs = [
        ("06", "Ankara", "TR511"),
        ("34", "İstanbul", "TR100"),
        ("35", "İzmir", "TR310"),
    ]
    profiles = [
        ("65-69", 68, "female", "widowed", "lower_secondary", "retired", "one_person", "1", "centre"),
        ("75-79", 77, "male", "married", "primary", "retired", "couple", "2", "centre"),
        ("20-24", 21, "female", "never_married", "upper_secondary", "inactive", "extended", "4+", "centre"),
        ("30-34", 32, "male", "married", "higher", "employed", "nuclear", "3", "centre"),
        ("45-49", 47, "female", "married", "higher", "employed", "nuclear", "4+", "centre"),
        ("35-39", 37, "male", "never_married", "upper_secondary", "unemployed", "one_person", "1", "centre"),
        ("50-54", 52, "female", "divorced", "upper_secondary", "employed", "one_person", "1", "centre"),
        ("25-29", 27, "male", "never_married", "higher", "employed", "nuclear", "2", "centre"),
        ("40-44", 42, "female", "married", "higher", "employed", "nuclear", "3", "centre"),
        ("65-69", 66, "male", "married", "upper_secondary", "retired", "couple", "2", "rural"),
        ("55-59", 56, "female", "married", "lower_secondary", "inactive", "couple", "2", "centre"),
        ("18-19", 19, "male", "never_married", "upper_secondary", "inactive", "extended", "4+", "centre"),
    ]
    records: list[dict[str, Any]] = []
    for idx, (ag, age, sex, mar, edu, lab, htype, hsz, urb) in enumerate(profiles):
        pcode, pname, nuts3 = provs[idx % len(provs)]
        records.append({
            "synthetic_id": f"TRSYN_{seed}_{idx:03d}",
            "province_code": pcode,
            "province_name": pname,
            "nuts1_code": nuts3[:3],
            "nuts2_code": nuts3[:4],
            "nuts3_code": nuts3,
            "age_group": ag,
            "age": age,
            "age_top_coded": False,
            "sex": sex,
            "marital_status": mar,
            "education_level": edu,
            "labour_status": lab,
            "household_type": htype,
            "household_size_class": hsz,
            "urbanicity": urb,
            "reference_year": 2024,
            "provenance_profile": "default",
            "population_weight": float(round(rng.uniform(0.8, 1.5), 3)),
        })
    return records


def _synthetic_manifest(seed: int) -> dict[str, Any]:
    meta_field = {"evidence": "AGGREGATE_CONTROL", "table_id": "tuik_population_v2", "source_year": 2024, "geo_level": "province"}
    return {
        "population_id": "pop-lab-tr-synthetic",
        "generator_version": "national-generator-v2",
        "seed": seed,
        "reference_year": 2024,
        "profiles": {
            "default": {
                "source_years": {"population": 2024},
                "fields": {
                    "province_code": meta_field,
                    "age_group": meta_field,
                    "age": {"evidence": "ASSUMED", "method": "uniform within five-year band"},
                    "sex": meta_field,
                    "marital_status": meta_field,
                    "education_level": meta_field,
                    "labour_status": meta_field,
                    "household_type": meta_field,
                    "household_size_class": meta_field,
                    "urbanicity": meta_field,
                },
            }
        },
    }


def build_lab_cohorts(settings: Settings | None = None, *, seed: int = 42) -> dict[str, dict[str, Any]]:
    """Build strictly separated TR_SYNTHETIC and MATRAIX_REFERENCE cohorts from repo artifacts."""
    tuik_dir = settings.tuik_package_dir if (settings and settings.tuik_package_dir.is_dir()) else None
    se_table = load_provincial_socioeconomic_table(str(tuik_dir), reference_year=2024) if tuik_dir else {}
    manifest = _synthetic_manifest(seed)

    tr_personas: list[CanonicalPersona] = []
    for idx, rec in enumerate(_build_synthetic_tr_records(seed)):
        p_view = build_persona(
            rec,
            manifest,
            visible_fields=[
                "province_name", "age_group", "age", "sex", "marital_status",
                "education_level", "labour_status", "household_type", "urbanicity", "reference_year",
            ],
        )
        enr = enrich_resident_socioeconomic(rec, prov_stats=se_table.get(rec["province_code"]), seed=seed + idx)
        # Keep index 10 missing socioeconomics explicitly as an observable incomplete-record probe.
        if idx == 10:
            enr = {}
        else:
            enr["concession_eligibility"] = (
                "65plus_free_law_4736" if rec["age"] >= 65
                else ("student_concession" if rec["age"] <= 22 else "standard")
            )
            if idx in (3, 4, 8):
                enr["car_ownership"] = True
                enr["income_quintile"] = 5
                enr["estimated_monthly_disposable_income_try"] = 72000.0
            elif idx in (2, 5):
                enr["car_ownership"] = False
                enr["income_quintile"] = 1
                enr["estimated_monthly_disposable_income_try"] = 13500.0
        tr_personas.append(
            from_societytwin_persona(
                p_view,
                raw_record=rec,
                enriched=enr or None,
                cohort_id="tr_synthetic_ankara_v1",
                cohort_type="TR_SYNTHETIC",
            )
        )

    # MATRAIX_REFERENCE cohort loaded from real tracked YAML fixtures + non-Turkish external schemas
    mx_personas: list[CanonicalPersona] = []
    repo_root = settings.repo_root if settings else Path(__file__).resolve().parents[3]
    yaml_dir = repo_root / "experiments" / "matraix_simulation" / "personas"
    for yname in ("test_persona.yaml", "persona_b.yaml"):
        ypath = yaml_dir / yname
        if ypath.is_file():
            mx_personas.append(
                from_matraix_persona(
                    ypath,
                    cohort_id="matraix_reference_v1",
                    dataset_name=f"tracked_matraix_yaml:{yname}",
                )
            )

    external_records = [
        {
            "persona_id": "MATRAIX_REF_US_001",
            "source": "matraix_persona_8b_external",
            "version": "1.0",
            "dimensions": {
                "age_bracket": "25-34",
                "gender_identity": "Non-binary",
                "highest_education": "BachelorDegree",
                "demo_employment_status": "employed",
                "demo_marital_status": "Single",
                "lstyle_household_size": "1-person",
                "region": "NorthAmerica",
            },
            "metadata": {"source_population": "MatrAIx US/Global Reference Sample (non-Turkish)"},
        },
        {
            "persona_id": "MATRAIX_REF_EU_002",
            "source": "matraix_persona_8b_external",
            "version": "1.0",
            "dimensions": {
                "age_bracket": "65-74",
                "gender_identity": "Female",
                "highest_education": "HighSchool",
                "demo_employment_status": "retired",
                "demo_marital_status": "Married",
                "lstyle_household_size": "2-person",
                "region": "WesternEurope",
            },
            "metadata": {"source_population": "MatrAIx US/Global Reference Sample (non-Turkish)"},
        },
        {
            "persona_id": "MATRAIX_REF_US_003",
            "source": "matraix_persona_8b_external",
            "version": "1.0",
            "dimensions": {
                "age_bracket": "18-24",
                "gender_identity": "Male",
                "highest_education": "SomeCollege",
                "demo_employment_status": "student",
                "demo_marital_status": "Single",
                "lstyle_household_size": "3-4-person",
                "region": "NorthAmerica",
            },
            "metadata": {"source_population": "MatrAIx US/Global Reference Sample (non-Turkish)"},
        },
        {
            "persona_id": "MATRAIX_REF_EU_004",
            "source": "matraix_persona_8b_external",
            "version": "1.0",
            "dimensions": {
                "age_bracket": "45-54",
                "gender_identity": "Male",
                "highest_education": "MasterDegree",
                "demo_employment_status": "employed",
                "demo_marital_status": "Married",
                "lstyle_household_size": "3-4-person",
                "region": "WesternEurope",
            },
            "metadata": {"source_population": "MatrAIx US/Global Reference Sample (non-Turkish)"},
        },
        {
            "persona_id": "MATRAIX_REF_US_005",
            "source": "matraix_persona_8b_external",
            "version": "1.0",
            "dimensions": {
                "age_bracket": "75-84",
                "gender_identity": "Female",
                "highest_education": "HighSchool",
                "demo_employment_status": "retired",
                "demo_marital_status": "Widowed",
                "lstyle_household_size": "1-person",
                "region": "NorthAmerica",
            },
            "metadata": {"source_population": "MatrAIx US/Global Reference Sample (non-Turkish)"},
        },
        {
            "persona_id": "MATRAIX_REF_GL_006",
            "source": "matraix_persona_8b_external",
            "version": "1.0",
            "dimensions": {
                "age_bracket": "35-44",
                "gender_identity": "Female",
                "highest_education": "BachelorDegree",
                "demo_employment_status": "unemployed",
                "demo_marital_status": "Divorced",
                "lstyle_household_size": "2-person",
                "region": "GlobalMixed",
            },
            "metadata": {"source_population": "MatrAIx US/Global Reference Sample (non-Turkish)"},
        },
    ]
    for item in external_records:
        mx_personas.append(from_matraix_persona(item, cohort_id="matraix_reference_v1"))

    return {
        "tr_synthetic_ankara_v1": {
            "profile": build_cohort_profile(
                tr_personas,
                cohort_id="tr_synthetic_ankara_v1",
                cohort_type="TR_SYNTHETIC",
                label="TR_SYNTHETIC — TÜİK-Anchored Socioeconomic Personas (Ankara/İstanbul/İzmir)",
            ),
            "personas": tr_personas,
        },
        "matraix_reference_v1": {
            "profile": build_cohort_profile(
                mx_personas,
                cohort_id="matraix_reference_v1",
                cohort_type="MATRAIX_REFERENCE",
                label="MATRAIX_REFERENCE — External MatrAIx Persona Reference Cohort (Missing TR Covariates)",
            ),
            "personas": mx_personas,
        },
    }


def build_lab_agents(settings: Settings | None = None) -> dict[str, BehavioralAgent]:
    """Instantiate available BehavioralAgent adapters matching saved local checkpoints and engines."""
    agents: dict[str, BehavioralAgent] = {
        "rule_v1": RuleAgent(agent_id="rule_v1"),
        "logit_v1": LogitAgent(agent_id="logit_v1", temperature=1.0),
    }
    state_dir = Path(settings.state_dir) if settings else Path("data/results/societytwin_local")
    qwen3_emp_adapter = state_dir / "gpu_benchmarks" / "qwen3_4b_empirical_v1" / "adapter"
    qwen3_base_adapter = state_dir / "gpu_benchmarks" / "qwen3_4b_qlora" / "adapter"
    qwen3_adapter = qwen3_emp_adapter if (qwen3_emp_adapter / "adapter_config.json").is_file() else qwen3_base_adapter
    v1_adapter = state_dir / "gpu_benchmarks" / "qwen25_15b_qlora" / "adapter"
    cross_adapter = state_dir / "gpu_benchmarks" / "qwen25_15b_cross_template" / "adapter"
    emp_v5_adapter = state_dir / "gpu_benchmarks" / "qwen25_15b_empirical_v5" / "adapter"
    emp_v4_adapter = state_dir / "gpu_benchmarks" / "qwen25_15b_empirical_v4" / "adapter"
    emp_3b_adapter = state_dir / "gpu_benchmarks" / "qwen25_3b_empirical" / "adapter"

    agents["qlora_qwen3_4b"] = QLoRAAgent(
        adapter_dir=qwen3_adapter,
        base_model="Qwen/Qwen3-4B",
        agent_id="qlora_qwen3_4b",
        model_version="qwen3-4b-qlora-calibrated",
        temperature=1.0,
        template_family="structured_card_v1",
        enable_thinking=False,
    )
    agents["qlora_empirical_v5"] = QLoRAAgent(
        adapter_dir=emp_v5_adapter,
        base_model="Qwen/Qwen2.5-1.5B-Instruct",
        agent_id="qlora_empirical_v5",
        model_version="qwen25-1.5b-empirical-v5-approved",
        temperature=0.5815,
        template_family="structured_card_v1",
    )
    agents["qlora_empirical_v4"] = QLoRAAgent(
        adapter_dir=emp_v4_adapter,
        base_model="Qwen/Qwen2.5-1.5B-Instruct",
        agent_id="qlora_empirical_v4",
        model_version="qwen25-1.5b-empirical-v4-calibrated",
        temperature=1.1229,
        template_family="structured_card_v1",
    )
    agents["qlora_3b_empirical"] = QLoRAAgent(
        adapter_dir=emp_3b_adapter,
        base_model="Qwen/Qwen2.5-3B-Instruct",
        agent_id="qlora_3b_empirical",
        model_version="qwen25-3b-empirical-calibrated",
        temperature=1.8417,
        template_family="structured_card_v1",
    )
    agents["qlora_tr_v1"] = QLoRAAgent(
        adapter_dir=v1_adapter,
        base_model="Qwen/Qwen2.5-1.5B-Instruct",
        agent_id="qlora_tr_v1",
        model_version="qwen25-1.5b-qlora-step1",
        temperature=1.2737,
        template_family="structured_card_v1",
    )
    agents["qlora_cross_v1"] = QLoRAAgent(
        adapter_dir=cross_adapter,
        base_model="Qwen/Qwen2.5-1.5B-Instruct",
        agent_id="qlora_cross_v1",
        model_version="qwen25-1.5b-qlora-cross-v1v2",
        temperature=0.5874,
        template_family="narrative_vignette_v2",
    )
    allow_live = bool(settings.live_execution_enabled) if settings else False
    agents["foundation_llm_v1"] = FoundationLLMAgent(
        model="openai/gpt-4o-mini",
        agent_id="foundation_llm_v1",
        allow_live=allow_live,
    )
    agents["matraix_persona_runtime"] = MatrAIxPersonaAgentAdapter(
        settings=settings,
        agent_id="matraix_persona_runtime",
    )
    return agents


async def _run_paired_experiment_async(
    request: PairedExperimentRequest,
    *,
    cohorts: dict[str, dict[str, Any]],
    agents: dict[str, BehavioralAgent],
    persist_dir: Path | None = None,
) -> dict[str, Any]:
    if request.scenario_id not in LAB_SCENARIOS:
        raise KeyError(f"Unknown lab scenario '{request.scenario_id}'. Available: {sorted(LAB_SCENARIOS)}")
    scenario = LAB_SCENARIOS[request.scenario_id]
    unknown_cohorts = [c for c in request.cohort_ids if c not in cohorts]
    if unknown_cohorts:
        raise KeyError(f"Unknown cohort_ids={unknown_cohorts}. Available: {sorted(cohorts)}")
    unknown_agents = [a for a in request.agent_ids if a not in agents]
    if unknown_agents:
        raise KeyError(f"Unknown agent_ids={unknown_agents}. Available: {sorted(agents)}")

    experiment_id = new_id("mlab")
    run_id = new_id("mrun")
    created_at = utc_now()
    rng = np.random.default_rng(int(request.seed))

    selected_personas: list[CanonicalPersona] = []
    cohort_profiles: dict[str, Any] = {}
    for cid in request.cohort_ids:
        entry = cohorts[cid]
        pool: list[CanonicalPersona] = list(entry["personas"])
        k = min(int(request.sample_size), len(pool))
        # Deterministic permutation sampled from cohort pool without crossing cohort boundaries
        perm = rng.permutation(len(pool))[:k]
        picked = [pool[int(i)] for i in sorted(perm.tolist())]
        selected_personas.extend(picked)
        cohort_profiles[cid] = entry["profile"]

    selected_agent_ids = list(request.agent_ids)
    if request.randomized_agent_order and len(selected_agent_ids) > 1:
        order = rng.permutation(len(selected_agent_ids)).tolist()
        selected_agent_ids = [selected_agent_ids[int(i)] for i in order]

    output_schema = {"option_ids": list(scenario["option_ids"])}
    exp_context = {"experiment_id": experiment_id, "run_id": run_id, "seed": int(request.seed)}

    all_predictions: list[NormalizedAgentPrediction] = []
    agent_meta: list[dict[str, Any]] = []
    for aid in selected_agent_ids:
        agent = agents[aid]
        agent_meta.append(agent.metadata_dict())
        preds = await agent.predict_batch(selected_personas, scenario, exp_context, output_schema)
        all_predictions.extend(preds)

    comparison = compute_paired_comparison(
        all_predictions,
        scenario["option_ids"],
        agent_metadata=agent_meta,
    )

    spec_payload = {
        "experiment_id": experiment_id,
        "run_id": run_id,
        "created_at": created_at,
        "request": request.model_dump(mode="json"),
        "scenario_version": scenario["version"],
        "agent_execution_order": selected_agent_ids,
        "persona_ids": [p.persona_id for p in selected_personas],
    }
    spec_sha256 = canonical_hash(spec_payload)

    # Build paired row table grouped by cohort -> persona -> agent prediction
    paired_rows: list[dict[str, Any]] = []
    by_pair = {(p.persona_id, p.agent_id): p for p in all_predictions}
    for persona in selected_personas:
        agent_cells = {}
        for aid in request.agent_ids:
            pred = by_pair.get((persona.persona_id, aid))
            if pred is not None:
                agent_cells[aid] = {
                    "status": pred.status,
                    "choice": pred.choice,
                    "abstained": pred.abstained,
                    "eligible": pred.eligible,
                    "probabilities": pred.probabilities,
                    "latency_ms": pred.execution_metadata.get("latency_ms"),
                }
        paired_rows.append({
            "persona_id": persona.persona_id,
            "cohort_id": persona.cohort_id,
            "cohort_type": persona.cohort_type,
            "demographics": persona.demographics.model_dump(mode="json"),
            "missing_attributes_count": len(persona.missing_attributes),
            "predictions_by_agent": agent_cells,
        })

    record = {
        "schema_version": "multi-model-lab-experiment-v1",
        "experiment_id": experiment_id,
        "run_id": run_id,
        "created_at": created_at,
        "spec_sha256": spec_sha256,
        "request": request.model_dump(mode="json"),
        "scenario": scenario,
        "cohorts": cohort_profiles,
        "agents": agent_meta,
        "paired_rows": paired_rows,
        "predictions": [p.model_dump(mode="json") for p in all_predictions],
        "comparison": comparison,
    }

    if persist_dir is not None:
        persist_dir.mkdir(parents=True, exist_ok=True)
        out_path = persist_dir / f"{experiment_id}.json"
        out_path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")

    return record


def execute_paired_multi_model_experiment(
    request: PairedExperimentRequest,
    *,
    settings: Settings | None = None,
    cohorts: dict[str, dict[str, Any]] | None = None,
    agents: dict[str, BehavioralAgent] | None = None,
    persist_dir: Path | None = None,
) -> dict[str, Any]:
    """Synchronously execute one reproducible paired multi-model experiment."""
    eff_cohorts = cohorts if cohorts is not None else build_lab_cohorts(settings, seed=request.seed)
    eff_agents = agents if agents is not None else build_lab_agents(settings)
    eff_dir = persist_dir
    if eff_dir is None and settings is not None:
        eff_dir = Path(settings.state_dir) / "multi_model_lab" / "runs"
    return asyncio.run(
        _run_paired_experiment_async(
            request,
            cohorts=eff_cohorts,
            agents=eff_agents,
            persist_dir=eff_dir,
        )
    )


def list_lab_experiments(persist_dir: Path) -> list[dict[str, Any]]:
    if not persist_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for p in sorted(persist_dir.glob("mlab_*.json"), reverse=True):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            items.append({
                "experiment_id": doc["experiment_id"],
                "run_id": doc["run_id"],
                "created_at": doc["created_at"],
                "spec_sha256": doc["spec_sha256"],
                "scenario_id": doc["scenario"]["scenario_id"],
                "cohorts_evaluated": doc["comparison"]["cohorts_evaluated"],
                "agents_evaluated": doc["comparison"]["agents_evaluated"],
                "n_predictions": len(doc.get("predictions", [])),
            })
        except (OSError, ValueError, KeyError, TypeError) as exc:
            logging.getLogger(__name__).debug("Skipping unreadable lab run %s: %s", p, exc)
            continue
    items.sort(key=lambda r: str(r.get("created_at", "")), reverse=True)
    return items


def get_lab_experiment(persist_dir: Path, experiment_id: str) -> dict[str, Any] | None:
    safe_id = Path(experiment_id).name
    target = persist_dir / f"{safe_id}.json"
    if not target.is_file():
        return None
    return json.loads(target.read_text(encoding="utf-8"))
