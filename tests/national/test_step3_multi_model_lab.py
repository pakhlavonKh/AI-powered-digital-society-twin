"""Step 3 tests: Unified Persona Registry, BehavioralAgent Adapters, Paired Lab & /api/v2/lab routes."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from societytwin.agents.multi_model import (
    FoundationLLMAgent,
    LogitAgent,
    MatrAIxPersonaAgentAdapter,
    NormalizedAgentPrediction,
    QLoRAAgent,
    RuleAgent,
)
from societytwin.evaluation.paired_comparison import compute_paired_comparison
from societytwin.experiments.multi_model_lab import (
    PairedExperimentRequest,
    build_lab_cohorts,
    execute_paired_multi_model_experiment,
)
from societytwin.national.personas import build_persona
from societytwin.population.canonical import (
    build_cohort_profile,
    from_matraix_persona,
    from_societytwin_persona,
)


def test_canonical_persona_adapters_and_strict_cohort_separation() -> None:
    manifest = {
        "population_id": "pop-test-canonical",
        "generator_version": "gen-v2",
        "seed": 7,
        "reference_year": 2024,
        "profiles": {
            "default": {
                "source_years": {"population": 2024},
                "fields": {
                    "province_code": {"evidence": "AGGREGATE_CONTROL", "table_id": "tuik_pop"},
                    "age_group": {"evidence": "AGGREGATE_CONTROL", "table_id": "tuik_pop"},
                    "age": {"evidence": "ASSUMED", "method": "uniform"},
                    "sex": {"evidence": "AGGREGATE_CONTROL", "table_id": "tuik_pop"},
                    "marital_status": {"evidence": "AGGREGATE_CONTROL", "table_id": "tuik_mar"},
                    "education_level": {"evidence": "AGGREGATE_CONTROL", "table_id": "tuik_edu"},
                    "labour_status": {"evidence": "AGGREGATE_CONTROL", "table_id": "tuik_lab"},
                    "household_type": {"evidence": "AGGREGATE_CONTROL", "table_id": "tuik_hh"},
                    "urbanicity": {"evidence": "AGGREGATE_CONTROL", "table_id": "tuik_urb"},
                },
            }
        },
    }
    rec = {
        "synthetic_id": "SYN_001",
        "province_code": "06",
        "province_name": "Ankara",
        "age_group": "65-69",
        "age": 68,
        "age_top_coded": False,
        "sex": "female",
        "marital_status": "widowed",
        "education_level": "lower_secondary",
        "labour_status": "retired",
        "household_type": "one_person",
        "urbanicity": "centre",
        "reference_year": 2024,
        "provenance_profile": "default",
        "population_weight": 1.2,
    }
    p_view = build_persona(rec, manifest, visible_fields=["province_name", "age_group", "age", "sex", "labour_status"])
    tr_persona = from_societytwin_persona(
        p_view,
        raw_record=rec,
        enriched={"car_ownership": False, "income_quintile": 2, "estimated_monthly_disposable_income_try": 16000.0},
    )
    assert tr_persona.cohort_type == "TR_SYNTHETIC"
    assert tr_persona.demographics.province_code == "06"
    assert tr_persona.attribute_metadata["car_ownership"].value_status == "inferred"
    assert tr_persona.attribute_metadata["price_sensitivity"].value_status == "unavailable"
    assert "price_sensitivity" in tr_persona.missing_attributes

    # Tracked MatrAIx YAML personas preserve Ankara crosswalk while keeping missing car/income unavailable.
    mx_path = Path("experiments/matraix_simulation/personas/persona_b.yaml")
    if mx_path.is_file():
        mx_yaml = from_matraix_persona(mx_path)
        assert mx_yaml.cohort_type == "MATRAIX_REFERENCE"
        assert mx_yaml.demographics.age_group == "80-84"
        assert "car_ownership" in mx_yaml.missing_attributes
        assert "household_income_try" in mx_yaml.missing_attributes
        assert mx_yaml.socioeconomics.car_ownership is None

    # External non-Turkish MatrAIx persona must NEVER receive invented Turkish geography or socioeconomics.
    mx_ext = from_matraix_persona({
        "persona_id": "US_REF_99",
        "source": "matraix_external",
        "dimensions": {
            "age_bracket": "25-34",
            "gender_identity": "Female",
            "demo_employment_status": "employed",
            "region": "NorthAmerica",
            "custom_extra_tag": "preserve_me",
        },
        "metadata": {"source_population": "MatrAIx US Reference"},
    })
    assert mx_ext.cohort_type == "MATRAIX_REFERENCE"
    assert mx_ext.demographics.province_code is None
    assert mx_ext.demographics.district_code is None
    assert mx_ext.socioeconomics.car_ownership is None
    assert mx_ext.unmapped_fields["custom_extra_tag"] == "preserve_me"

    # Reject mixed unlabelled cohorts & duplicate IDs
    with pytest.raises(ValueError, match="mixed or mismatched"):
        build_cohort_profile([tr_persona, mx_ext], cohort_id="bad_mix", cohort_type="TR_SYNTHETIC")
    with pytest.raises(ValueError, match="duplicate persona_id"):
        build_cohort_profile([tr_persona, tr_persona], cohort_id="bad_dup", cohort_type="TR_SYNTHETIC")


def test_behavioral_agents_no_silent_imputation_and_error_vs_abstain(tmp_path: Path) -> None:
    cohorts = build_lab_cohorts(seed=42)
    tr_pool = cohorts["tr_synthetic_ankara_v1"]["personas"]
    mx_pool = cohorts["matraix_reference_v1"]["personas"]

    scenario = {
        "scenario_id": "ankara_transit_fare_hike_20pct",
        "domain": "transit_fare_policy",
        "title": "Fare Hike +20%",
        "description": "Public transit fare increase.",
        "question": "Choose?",
        "parameters": {"tariff_change_percent": 20.0},
        "required_attributes": ["age", "car_ownership", "household_income_try"],
        "abstain_on_missing": True,
    }
    schema = {
        "option_ids": [
            "maintain_usage",
            "reduce_optional_trips",
            "switch_to_private_car_or_taxi",
            "ABSTAIN",
        ]
    }
    ctx = {"experiment_id": "exp1", "run_id": "run1", "seed": 42}

    rule = RuleAgent()
    logit = LogitAgent()
    senior = next(p for p in tr_pool if (p.demographics.age or 0) >= 65)
    incomplete_mx = next(p for p in mx_pool if p.persona_id == "mx-MATRAIX_REF_US_001")

    # Complete senior -> RuleAgent picks Law 4736 maintain_usage with NO fabricated probabilities
    p_sen_rule = asyncio.run(rule.predict(senior, scenario, ctx, schema))
    assert p_sen_rule.status == "ok"
    assert p_sen_rule.choice == "maintain_usage"
    assert p_sen_rule.probabilities is None

    # Complete senior -> LogitAgent emits finite probabilities summing to 1.0
    p_sen_logit = asyncio.run(logit.predict(senior, scenario, ctx, schema))
    assert p_sen_logit.status == "ok"
    assert p_sen_logit.probabilities is not None
    assert abs(sum(p_sen_logit.probabilities.values()) - 1.0) <= 1e-4

    # Incomplete MatrAIx persona -> abstains cleanly without silent imputation
    p_inc_logit = asyncio.run(logit.predict(incomplete_mx, scenario, ctx, schema))
    assert p_inc_logit.status == "abstained" and p_inc_logit.choice == "ABSTAIN"
    assert "car_ownership" in p_inc_logit.missing_information_used

    # When abstain_on_missing=False -> ineligible (not silent prediction, not abstention)
    inelig_scenario = {**scenario, "abstain_on_missing": False}
    p_inc_strict = asyncio.run(rule.predict(incomplete_mx, inelig_scenario, ctx, schema))
    assert p_inc_strict.status == "ineligible" and p_inc_strict.eligible is False and p_inc_strict.choice is None

    # Disabled live adapters report provider_unavailable and NEVER fake abstention
    llm = FoundationLLMAgent(allow_live=False)
    mx_rt = MatrAIxPersonaAgentAdapter()
    p_llm = asyncio.run(llm.predict(senior, scenario, ctx, schema))
    p_mx = asyncio.run(mx_rt.predict(senior, scenario, ctx, schema))
    assert p_llm.status == "provider_unavailable" and p_llm.abstained is False
    assert p_mx.status == "provider_unavailable" and p_mx.abstained is False

    # Missing QLoRA adapter fails health check cleanly
    missing_ql = QLoRAAgent(adapter_dir=tmp_path / "missing_adapter")
    assert missing_ql.health_check()["available"] is False
    p_ql = asyncio.run(missing_ql.predict(senior, scenario, ctx, schema))
    assert p_ql.status == "provider_unavailable" and p_ql.abstained is False

    with pytest.raises(ValueError, match="never be labelled as abstained"):
        NormalizedAgentPrediction(
            experiment_id="e",
            run_id="r",
            persona_id="p",
            cohort_id="c",
            cohort_type="TR_SYNTHETIC",
            agent_id="a",
            agent_type="foundation_llm",
            scenario_id="s",
            status="error",
            abstained=True,
        )


def test_paired_experiment_orchestrator_evaluation_and_api_routes(national_client) -> None:
    req = PairedExperimentRequest(
        scenario_id="municipal_concession_eligibility_v1",
        cohort_ids=["tr_synthetic_ankara_v1", "matraix_reference_v1"],
        agent_ids=["rule_v1", "logit_v1"],
        sample_size=6,
        seed=42,
    )
    res = execute_paired_multi_model_experiment(req)
    assert res["schema_version"] == "multi-model-lab-experiment-v1"
    comp = res["comparison"]
    assert set(comp["cohorts_evaluated"]) == {"MATRAIX_REFERENCE", "TR_SYNTHETIC"}
    assert set(comp["agents_evaluated"]) == {"logit_v1", "rule_v1"}
    assert len(comp["by_cohort"]["TR_SYNTHETIC"]["pairwise_comparisons"]) == 1
    assert "rule_v1" in comp["cross_cohort_sensitivity"]
    assert comp["scientific_guardrails"]["agreement_is_not_ground_truth"] is True

    # Verify model independence audit catches shared QLoRA backbone
    indep = compute_paired_comparison(
        [],
        ["a", "b"],
        agent_metadata=[
            {"agent_id": "q1", "agent_type": "qlora_adapter", "model_name": "Qwen/Qwen2.5-1.5B-Instruct"},
            {"agent_id": "q2", "agent_type": "qlora_adapter", "model_name": "Qwen/Qwen2.5-1.5B-Instruct"},
        ],
    )["model_independence"]
    assert indep["correlated_agents_detected"] is True

    # API Routes
    r_ov = national_client.get("/api/v2/lab/overview")
    assert r_ov.status_code == 200
    assert len(r_ov.json()["cohorts"]) == 2
    assert len(r_ov.json()["agents"]) >= 4

    r_co = national_client.get("/api/v2/lab/cohorts")
    assert r_co.status_code == 200 and len(r_co.json()["items"]) == 2

    r_ag = national_client.get("/api/v2/lab/agents")
    assert r_ag.status_code == 200 and any(a["agent_id"] == "rule_v1" for a in r_ag.json()["items"])

    r_post = national_client.post(
        "/api/v2/lab/experiments",
        json={
            "scenario_id": "ankara_transit_fare_hike_20pct",
            "cohort_ids": ["tr_synthetic_ankara_v1", "matraix_reference_v1"],
            "agent_ids": ["rule_v1", "logit_v1"],
            "sample_size": 5,
            "seed": 42,
        },
    )
    assert r_post.status_code == 201, r_post.text
    exp_id = r_post.json()["experiment_id"]
    assert r_post.json()["comparison"]["by_cohort"]["MATRAIX_REFERENCE"]["per_agent"]["logit_v1"]["abstention_rate"] > 0.5

    r_list = national_client.get("/api/v2/lab/experiments")
    assert r_list.status_code == 200 and any(it["experiment_id"] == exp_id for it in r_list.json()["items"])

    r_get = national_client.get(f"/api/v2/lab/experiments/{exp_id}")
    assert r_get.status_code == 200 and r_get.json()["experiment_id"] == exp_id

    r_cmp = national_client.get(f"/api/v2/lab/experiments/{exp_id}/comparison")
    assert r_cmp.status_code == 200 and "by_cohort" in r_cmp.json()["comparison"]

    assert national_client.get("/api/v2/lab/experiments/mlab_nonexistent").status_code == 404
    assert national_client.post("/api/v2/lab/experiments", json={"bad_field": 1}).status_code == 422
