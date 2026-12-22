"""Phase 3 tests: NativeAsyncRouter, SQLite cache/budget, Rule/Logit 3-engine baselines, and Turkish socioeconomic enrichment."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from scenarios.placement.cohort_synth import (
    build_standalone_demo_programs,
    build_standalone_test_cohort,
)
from scenarios.university_compiler import compile_university_query
from scenarios.university_llm import (
    resolve_university_llm_client_spec,
    run_llm_applicant_panel,
)
from societytwin.agents import (
    NativeAsyncRouter,
    RouterRequest,
    compare_three_engines,
    extract_option_logprobs,
    predict_logit_baseline_choice,
    predict_rule_based_choice,
    render_paraphrased_prompts,
    resolve_provider_endpoint,
)
from societytwin.enrichment.socioeconomic import (
    enrich_population_socioeconomic,
    province_economic_prompt_context,
)
from societytwin.national.vocab import Evidence


def test_router_provider_resolution_logprobs_and_paraphrases(monkeypatch) -> None:
    monkeypatch.setenv("VLLM_BASE_URL", "http://localhost:8001/v1")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:11434/v1")
    p_vllm = resolve_provider_endpoint("vllm/Qwen2.5-7B-Instruct")
    assert p_vllm[0] == "vllm" and p_vllm[1] == "Qwen2.5-7B-Instruct"
    assert p_vllm[3] == "http://localhost:8001/v1"
    p_ollama = resolve_provider_endpoint("ollama/llama3.1:8b")
    assert p_ollama[0] == "ollama" and p_ollama[1] == "llama3.1:8b"

    lp_payload = {
        "content": [
            {
                "token": "maintain_usage",
                "logprob": -0.25,
                "top_logprobs": [
                    {"token": "maintain_usage", "logprob": -0.25},
                    {"token": "reduce_optional_trips", "logprob": -1.45},
                    {"token": "unsure", "logprob": -3.10},
                ],
            }
        ]
    }
    lp_sharp, probs_sharp = extract_option_logprobs(
        lp_payload, ["maintain_usage", "reduce_optional_trips", "unsure"], temperature=0.5
    )
    _, probs_soft = extract_option_logprobs(
        lp_payload, ["maintain_usage", "reduce_optional_trips", "unsure"], temperature=2.5
    )
    assert lp_sharp["maintain_usage"] == pytest.approx(-0.25)
    assert abs(sum(probs_sharp.values()) - 1.0) < 1e-4
    assert probs_sharp["maintain_usage"] > probs_soft["maintain_usage"]

    variants = render_paraphrased_prompts("SYS", "USER", paraphrase_count=3)
    assert len(variants) == 3
    assert len({u for _, _, u in variants}) == 3


def test_router_requires_explicit_local_endpoints(monkeypatch) -> None:
    monkeypatch.delenv("VLLM_BASE_URL", raising=False)
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    with pytest.raises(ValueError, match="VLLM_BASE_URL"):
        resolve_provider_endpoint("vllm/Qwen2.5-7B-Instruct")
    with pytest.raises(ValueError, match="OLLAMA_BASE_URL"):
        resolve_provider_endpoint("ollama/qwen2.5:7b")


def test_native_async_router_caching_budget_and_logprobs(tmp_path: Path) -> None:
    calls = 0

    async def fake_async_transport(payload: dict) -> dict:
        nonlocal calls
        calls += 1
        assert payload.get("logprobs") is True
        return {
            "choices": [
                {
                    "message": {
                        "content": json.dumps({
                            "choice": "reduce_optional_trips",
                            "confidence": 0.82,
                            "rationale": "Household trims discretionary transit travel.",
                        })
                    },
                    "logprobs": {
                        "content": [
                            {
                                "token": "reduce_optional_trips",
                                "logprob": -0.3,
                                "top_logprobs": [
                                    {"token": "reduce_optional_trips", "logprob": -0.3},
                                    {"token": "maintain_usage", "logprob": -1.7},
                                ],
                            }
                        ]
                    },
                }
            ],
            "usage": {"prompt_tokens": 120, "completion_tokens": 40},
        }

    cache_db = tmp_path / "router_cache.sqlite3"
    prices = {"openai/gpt-4o-mini": {"input_per_mtok": 1.0, "output_per_mtok": 2.0}}
    router = NativeAsyncRouter(
        model="openai/gpt-4o-mini",
        transport="live",
        max_concurrency=4,
        max_cost_usd=0.0005,
        cache_db_path=cache_db,
        price_table=prices,
        async_transport=fake_async_transport,
    )
    reqs = [
        RouterRequest(key=f"r{i}", system="sys", user=f"user {i}", option_ids=["maintain_usage", "reduce_optional_trips"])
        for i in range(4)
    ]
    # Cost per call = (120*1 + 40*2)/1e6 = 0.0002 -> ~2-3 calls fit under 0.0005 before budget stops remaining
    res1 = router.execute_batch(reqs)
    assert any(r.ok and r.frame is not None and r.frame.choice == "reduce_optional_trips" for r in res1)
    assert any(r.error_kind == "budget" for r in res1)

    # Re-running cached items with high budget uses SQLite cache (zero new provider calls for cached keys!)
    calls_before = calls
    router2 = NativeAsyncRouter(
        model="openai/gpt-4o-mini",
        transport="live",
        cache_db_path=cache_db,
        async_transport=fake_async_transport,
    )
    cached_ok = [r for r, req in zip(res1, reqs) if r.ok]
    assert cached_ok
    cached_reqs = [req for r, req in zip(res1, reqs) if r.ok]
    res2 = router2.execute_batch(cached_reqs)
    assert all(r.ok and r.from_cache for r in res2)
    assert calls == calls_before


def test_rule_logit_and_three_engine_comparison() -> None:
    opts = [
        "maintain_usage",
        "reduce_optional_trips",
        "switch_to_walking",
        "switch_to_private_car_or_taxi",
        "unsure",
    ]
    senior = {"age": 69, "labour_status": "not_in_labour_force", "concession_eligible": True, "analysis_weight": 100.0}
    car_rich = {"age": 42, "labour_status": "employed", "income_quintile": 5, "car_ownership": True, "analysis_weight": 100.0}
    student = {"age": 20, "labour_status": "not_in_labour_force", "education_level": "upper_secondary", "urbanicity": "province_district_centre", "analysis_weight": 100.0}

    assert predict_rule_based_choice(senior, opts, tariff_change_pct=30.0)["choice"] == "maintain_usage"
    assert predict_rule_based_choice(car_rich, opts, tariff_change_pct=30.0)["choice"] == "switch_to_private_car_or_taxi"
    assert predict_rule_based_choice(student, opts, tariff_change_pct=30.0)["choice"] == "switch_to_walking"

    l_senior = predict_logit_baseline_choice(senior, opts, tariff_change_pct=20.0)
    assert abs(sum(l_senior["probs"].values()) - 1.0) < 1e-4
    assert l_senior["choice"] == "maintain_usage"

    members = [senior] * 10 + [car_rich] * 10
    # Extreme mismatch: LLM says everyone picks unsure -> JSD against baselines should trigger divergence_alert
    cmp_div = compare_three_engines(members, opts, ["unsure"] * 20, tariff_change_pct=30.0)
    assert cmp_div["divergence_alert"] is True
    assert cmp_div["pairwise"]["llm_vs_rule"]["jsd"] > 0.20

    # Aligned choices should not trigger divergence alert
    aligned = ["maintain_usage"] * 10 + ["switch_to_private_car_or_taxi"] * 10
    cmp_ok = compare_three_engines(members, opts, aligned, tariff_change_pct=30.0)
    assert cmp_ok["divergence_alert"] is False
    assert cmp_ok["pairwise"]["llm_vs_rule"]["agreement_rate"] == 1.0


def test_socioeconomic_enrichment_and_province_context() -> None:
    real_tuik = Path("data/raw/tuik_package")
    tuik_arg = real_tuik if real_tuik.is_dir() else None

    records = [
        {"synthetic_id": "S_01", "province_code": "06", "age": 68, "education_level": "primary", "labour_status": "not_in_labour_force", "urbanicity": "province_district_centre"},
        {"synthetic_id": "S_02", "province_code": "06", "age": 21, "education_level": "upper_secondary", "labour_status": "not_in_labour_force", "urbanicity": "province_district_centre"},
        {"synthetic_id": "S_03", "province_code": "34", "age": 38, "education_level": "higher", "labour_status": "employed", "urbanicity": "province_district_centre"},
    ]
    enriched = enrich_population_socioeconomic(records, tuik_arg, reference_year=2025, seed=42)
    assert len(enriched) == 3
    assert enriched[0]["concession_eligible"] is True
    assert enriched[0]["occupation_or_student_status"] == "retired_senior"
    assert enriched[0]["enrichment_evidence"]["concession_eligible"] == Evidence.RULE_CONSTRAINED
    assert enriched[0]["enrichment_evidence"]["income_quintile"] == Evidence.REGIONAL_SURVEY_INFERENCE
    assert enriched[1]["occupation_or_student_status"] == "student"
    assert enriched[2]["occupation_or_student_status"] == "employed"
    assert 1 <= enriched[2]["income_quintile"] <= 5
    assert isinstance(enriched[2]["car_ownership"], bool)

    if tuik_arg is not None:
        ctx = province_economic_prompt_context(tuik_arg, "06", reference_year=2025)
        ind_ids = {c["indicator_id"] for c in ctx}
        assert "gdp_per_capita_try" in ind_ids
        assert "ses_average_score" in ind_ids


def test_native_async_end_to_end_experiment_pipeline(national_client, population_id: str) -> None:
    c = national_client
    cohort_res = c.post(
        "/api/v2/cohorts",
        json={"population_id": population_id, "name": "phase3_ank", "filters": {"province_codes": ["06"], "age_min": 18}},
    )
    assert cohort_res.status_code == 201, cohort_res.text
    cohort_id = cohort_res.json()["cohort_id"]

    ex_res = c.get("/api/v2/examples/fare-experiment", params={"cohort_id": cohort_id})
    assert ex_res.status_code == 200
    defn = ex_res.json()
    defn["cohort"]["sample_size"] = 16
    defn["model"] = {
        "backend": "native_async",
        "transport": "fake",
        "model": "vllm/Qwen2.5-7B-Instruct",
        "temperature": 0.2,
        "seed": 42,
        "paraphrase_variants": 2,
        "temperature_scale": 1.25,
    }
    defn["persona"] = {"include_socioeconomic": True}
    defn["execution"] = {"repetitions": 1, "max_attempts": 1, "max_calls": 40}

    exp = c.post("/api/v2/experiments", json=defn)
    assert exp.status_code == 201, exp.text
    exp_id = exp.json()["experiment_id"]

    plan = c.post(f"/api/v2/experiments/{exp_id}/plan")
    assert plan.status_code == 201, plan.text
    pdata = plan.json()
    assert pdata["executable"] is True
    assert pdata["calls"]["planned"] == 32  # 16 personas * 2 paraphrase variants
    assert "Socioeconomic & mobility context" in pdata["example_prompt"]["system"]

    run = c.post(
        f"/api/v2/experiments/{exp_id}/runs",
        json={"plan_hash": pdata["plan_hash"], "idempotency_key": "phase3_e2e_run1", "confirm": True},
    )
    assert run.status_code == 202, run.text
    run_id = run.json()["run"]["run_id"]

    agg = c.get(f"/api/v2/runs/{run_id}/aggregate")
    assert agg.status_code == 200, agg.text
    adata = agg.json()
    assert adata["three_engine_comparison"] is not None
    assert "rule_based" in adata["three_engine_comparison"]["distributions"]
    assert "logit_baseline" in adata["three_engine_comparison"]["distributions"]

    resp = c.get(f"/api/v2/runs/{run_id}/responses")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert any(r.get("paraphrase_index") == 1 for r in items)
    assert all(r.get("confidence") is not None for r in items if r["status"] == "ok")
    assert all(isinstance(r.get("option_probs"), dict) and r["option_probs"] for r in items if r["status"] == "ok")
    assert all("expected_prob_share" in opt for opt in adata["overall"]["options"])

    # Verify native in-process calibrated_logit backend executes offline with exact choice probabilities
    defn_logit = dict(defn)
    defn_logit["model"] = {
        "backend": "calibrated_logit",
        "transport": "fake",
        "temperature": 0.0,
        "seed": 42,
        "temperature_scale": 1.0,
    }
    defn_logit["execution"] = {"repetitions": 1, "max_attempts": 1, "max_calls": 20}
    exp_l = c.post("/api/v2/experiments", json=defn_logit)
    assert exp_l.status_code == 201, exp_l.text
    plan_l = c.post(f"/api/v2/experiments/{exp_l.json()['experiment_id']}/plan")
    assert plan_l.status_code == 201 and plan_l.json()["executable"] is True
    run_l = c.post(
        f"/api/v2/experiments/{exp_l.json()['experiment_id']}/runs",
        json={"plan_hash": plan_l.json()["plan_hash"], "idempotency_key": "phase3_logit_run1", "confirm": True},
    )
    assert run_l.status_code == 202, run_l.text
    agg_l = c.get(f"/api/v2/runs/{run_l.json()['run']['run_id']}/aggregate").json()
    assert agg_l["is_stub"] is False
    assert agg_l["is_placeholder"] is False
    assert all("expected_prob_share" in opt for opt in agg_l["overall"]["options"])
    assert all("mrp_poststratified_share" in opt and "mrp_shift" in opt for opt in agg_l["overall"]["options"])

    # Verify local_qlora blocks cleanly when adapter is missing
    defn_ql_bad = dict(defn)
    defn_ql_bad["model"] = {"backend": "local_qlora", "transport": "fake", "model": "qlora/nonexistent_adapter"}
    defn_ql_bad["execution"] = {"repetitions": 1, "max_attempts": 1, "max_calls": 20}
    exp_qb = c.post("/api/v2/experiments", json=defn_ql_bad).json()
    plan_qb = c.post(f"/api/v2/experiments/{exp_qb['experiment_id']}/plan").json()
    assert plan_qb["executable"] is False
    assert any(b["code"] == "local_qlora_unavailable" for b in plan_qb["blockers"])

    # Verify likert_5 ordinal question auto-options and /scenarios/{id}/experiment-batch battery compilation
    custom_sc = {
        "scenario_id": "multi_q_transit_battery_01",
        "version": "1.0.0",
        "name": "Multi-Question Transit & Likert Battery",
        "description": "Evaluates fare behavioral shift and ordinal policy fairness rating on the same cohort.",
        "location": {"province_code": "06", "province_name": "Ankara"},
        "policy": {
            "category": "transportation",
            "type": "fare_increase",
            "parameters": {"baseline_fare": 40.0, "new_fare": 48.0, "increase_percentage": 20.0, "currency": "TL"},
        },
        "target_population": {"province_codes": ["06"], "adult_only": True},
        "questions": [
            {
                "id": "q_behavior",
                "text": "How would you adjust your public transport usage?",
                "type": "single_choice",
                "options": [
                    {"id": "maintain", "label": "Maintain current usage"},
                    {"id": "reduce", "label": "Reduce optional trips"},
                ],
            },
            {
                "id": "q_fairness_likert",
                "text": "Keeping Law 4736 65+ free rides while raising standard fares is fair.",
                "type": "likert_5",
            },
            {
                "id": "q_multi_unsupported",
                "text": "Select all modes you use.",
                "type": "multiple_choice",
                "options": [{"id": "bus", "label": "Bus"}, {"id": "metro", "label": "Metro"}],
            },
        ],
    }
    sc_res = c.post("/api/v2/scenarios", json=custom_sc)
    assert sc_res.status_code == 201, sc_res.text
    batch_res = c.get("/api/v2/scenarios/multi_q_transit_battery_01/experiment-batch", params={"cohort_id": cohort_id, "seed": 19})
    assert batch_res.status_code == 200, batch_res.text
    bjson = batch_res.json()
    assert bjson["total_questions"] == 3
    assert bjson["executable_count"] == 2
    assert bjson["skipped_count"] == 1
    likert_item = next(it for it in bjson["items"] if it["question_id"] == "q_fairness_likert")
    assert len(likert_item["definition"]["task"]["options"]) == 5
    assert likert_item["definition"]["scenario_ref"]["question_type"] == "likert_5"

    # Verify capabilities exposes calibrated_logit and native_async backends
    caps = c.get("/api/v2/capabilities").json()
    assert caps["backends"]["calibrated_logit"]["available"] is True
    assert caps["backends"]["native_async_fake"]["available"] is True


def test_university_llm_vllm_provider_and_confidence() -> None:
    prov, model_name, _api_key, base_url = resolve_university_llm_client_spec("vllm/Qwen2.5-7B-Instruct")
    assert prov == "vllm" and model_name == "Qwen2.5-7B-Instruct" and "http://" in base_url

    progs = build_standalone_demo_programs()
    cohort = build_standalone_test_cohort(progs, size=20, seed=42)
    spec = compile_university_query("What happens if tuition drops 20% at Bilkent or Ankara?", catalog=progs)

    class _FakeCompletions:
        @staticmethod
        def create(**kwargs):
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=json.dumps({
                                "baseline_action": "prefer_rival_university",
                                "policy_action": "apply_target_first_choice",
                                "chosen_program": "Computer Engineering",
                                "confidence": 0.77,
                                "rationale": "Tuition discount makes target affordable.",
                            })
                        )
                    )
                ],
                usage=SimpleNamespace(prompt_tokens=150, completion_tokens=45),
            )

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions()))
    panel = run_llm_applicant_panel(
        query_spec=spec,
        candidates=cohort.candidates,
        programs=progs,
        target_program_ids={progs[0].program_id},
        intervention=spec.levers,
        sample_size=5,
        seed=42,
        model="vllm/Qwen2.5-7B-Instruct",
        client_factory=lambda _k, _u: fake_client,
    )
    assert panel["completed_agents"] == 5
    assert all(a["confidence"] == pytest.approx(0.77) for a in panel["agents"])
