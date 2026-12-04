"""Phase 6 tests: TUIK v2 district ingestion, retention calibration & conformal backtest,
OSYM special sub-quotas, strategic rival response, SHA-256 pre-registration, and Project Scorecard."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from scenarios.placement.engine import run_placement
from scenarios.placement.interventions import apply_intervention
from scenarios.placement.models import (
    CandidateRecord,
    PlacementRuleset,
    ProgramOffering,
)
from scenarios.schema import UniversityPolicyIntervention
from scenarios.university.calibration import (
    backtest_university_retention,
    calibrate_retention_utility_smm,
)
from societytwin.validation.pre_registration import (
    get_prospective_forecast,
    list_prospective_forecasts,
    register_prospective_forecast,
    score_prospective_forecast,
)
from societytwin.validation.scorecard import compute_project_confidence_scorecard


def test_retention_smm_calibration_and_conformal_backtest() -> None:
    cal = calibrate_retention_utility_smm(cohort_size=40, semester_count=2, max_evals=35, seed=42)
    assert cal["coefficients_calibrated"] is True
    assert cal["calibrated_weights"].coefficients_calibrated is True
    assert cal["empirical_panel_grounded"] is False
    assert cal["calibration_basis"] == "synthetic_reference_benchmark"
    assert cal["smm_diagnostics"]["final_loss"] <= cal["smm_diagnostics"]["initial_loss"] + 1e-9
    assert len(cal["parameter_se"]) == 6
    assert cal["parameter_uncertainty_ci"]["ci_lower"] <= cal["parameter_uncertainty_ci"]["ci_upper"]

    bt = backtest_university_retention(cohort_size=40, semester_count=2, max_evals=30, alpha=0.10, seed=42)
    assert bt["coefficients_calibrated"] is True
    assert bt["empirical_panel_grounded"] is False
    assert bt["split_sizes"]["test_observations"] > 0
    for key in ("retention_rate", "dropout_rate", "stop_out_rate", "mean_gpa"):
        diag = bt["conformal"][key]["diagnostics"]
        assert 0.0 <= diag["picp"] <= 1.0
        assert diag["mpiw"] >= 0.0
        assert bt["conformal"][key]["mae"] >= 0.0


def test_osym_special_subquotas_and_stability() -> None:
    progs = [
        ProgramOffering(
            program_id="P_ENG",
            university_id="U1",
            university_name="Test State Uni",
            university_type="state",
            department_name="Computer Engineering",
            score_type="SAY",
            capacity=1,
            special_quotas={"okul_birincisi": 1, "women_34_plus": 1, "earthquake_affected": 1},
        )
    ]
    cands = [
        CandidateRecord(candidate_id="C_TOP", age=18, sex="male", scores={"SAY": 480.0}, preferences=["P_ENG"]),
        CandidateRecord(
            candidate_id="C_VAL",
            age=18,
            sex="female",
            scores={"SAY": 440.0},
            preferences=["P_ENG"],
            is_valedictorian=True,
        ),
        CandidateRecord(
            candidate_id="C_WOMAN34",
            age=36,
            sex="female",
            scores={"SAY": 410.0},
            preferences=["P_ENG"],
            is_woman_34_plus=True,
        ),
        CandidateRecord(
            candidate_id="C_EQ",
            age=19,
            sex="male",
            scores={"SAY": 395.0},
            preferences=["P_ENG"],
            is_earthquake_affected=True,
        ),
        CandidateRecord(candidate_id="C_OTHER", age=19, sex="male", scores={"SAY": 430.0}, preferences=["P_ENG"]),
    ]

    # Disabled by default -> only C_TOP fits general seat
    res_off = run_placement(cands, progs, ruleset=PlacementRuleset(special_quotas_enabled=False))
    assert res_off.manifest.quota_scope == "general_only"
    assert res_off.aggregate_metrics["placed_count"] == 1
    assert res_off.aggregate_metrics["special_quota_placed_count"] == 0

    # Enabled -> C_TOP takes general, and C_VAL / C_WOMAN34 / C_EQ fill special sub-quotas
    res_on = run_placement(cands, progs, ruleset=PlacementRuleset(special_quotas_enabled=True))
    assert res_on.manifest.quota_scope == "general_and_special_subquotas"
    assert res_on.manifest.invariants_passed is True
    assert res_on.aggregate_metrics["placed_count"] == 4
    assert res_on.aggregate_metrics["special_quota_placed_count"] == 3
    by_cid = {o.candidate_id: o for o in res_on.candidate_outcomes}
    assert by_cid["C_TOP"].quota_bucket == "general"
    assert by_cid["C_VAL"].quota_bucket == "okul_birincisi"
    assert by_cid["C_WOMAN34"].quota_bucket == "women_34_plus"
    assert by_cid["C_EQ"].quota_bucket == "earthquake_affected"
    assert by_cid["C_OTHER"].placement_status == "unplaced"


def test_strategic_rival_response_intervention() -> None:
    progs = [
        ProgramOffering(
            program_id="P_TARGET",
            university_id="UNI_TARGET",
            university_name="Target Foundation",
            university_type="foundation",
            department_name="Law",
            score_type="EA",
            capacity=10,
            tuition_annual=200_000.0,
        ),
        ProgramOffering(
            program_id="P_RIVAL",
            university_id="UNI_RIVAL",
            university_name="Competing Foundation",
            university_type="foundation",
            department_name="Law",
            score_type="EA",
            capacity=10,
            tuition_annual=200_000.0,
            scholarship_pct=25.0,
        ),
    ]
    base_rules = PlacementRuleset()
    iv_fixed = UniversityPolicyIntervention(
        target_university_ids=["UNI_TARGET"],
        tuition_change_pct=-20.0,
        aid_budget_change_pct=50.0,
        rival_response_enabled=False,
    )
    _, p_fixed, _, meta_fixed = apply_intervention([], progs, base_rules, iv_fixed)
    assert meta_fixed["rivals_mode"] == "fixed"
    assert meta_fixed["rivals_fixed"] is True
    assert p_fixed[1].tuition_annual == 200_000.0

    iv_resp = iv_fixed.model_copy(update={"rival_response_enabled": True, "rival_response_elasticity": 0.5})
    _, p_resp, _, meta_resp = apply_intervention([], progs, base_rules, iv_resp)
    assert meta_resp["rivals_mode"] == "strategic_response"
    assert meta_resp["rivals_fixed"] is False
    assert meta_resp["responding_rival_program_count"] == 1
    assert p_resp[1].tuition_annual == pytest.approx(180_000.0)
    assert p_resp[1].scholarship_pct == pytest.approx(30.0)


def test_preregistration_commit_score_and_tamper_detection(tmp_path: Path) -> None:
    db_path = tmp_path / "prereg.sqlite3"
    rec = register_prospective_forecast(
        db_path,
        domain="demographics",
        as_of_year=2025,
        target_year=2026,
        model_id="cohort_component_ridge",
        model_version="2.0",
        hypothesis="Ex-ante 2026 Ankara forecast",
        metrics=[
            {"metric_name": "total_population", "entity_id": "06", "point": 5_950_000.0, "lower": 5_900_000.0, "upper": 6_000_000.0, "alpha": 0.10},
            {"metric_name": "total_population", "entity_id": "34", "point": 15_900_000.0, "lower": 15_800_000.0, "upper": 16_000_000.0, "alpha": 0.10},
        ],
    )
    assert rec["integrity_verified"] is True
    assert rec["status"] == "registered"

    scored = score_prospective_forecast(
        db_path,
        rec["record_id"],
        {"total_population::06": 5_960_000.0, "total_population::34": 15_920_000.0},
    )
    assert scored["status"] == "scored"
    assert scored["integrity_verified"] is True
    assert scored["scoring"]["picp"] == 1.0
    assert scored["scoring"]["mae"] == pytest.approx(15_000.0)

    # Tamper directly with SQLite row and confirm fail-closed detection
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "UPDATE forecast_registrations SET metrics_json = ? WHERE record_id = ?",
            (json.dumps([{"metric_name": "total_population", "entity_id": "06", "point": 9_999_999.0}]), rec["record_id"]),
        )
        conn.commit()
    tampered = get_prospective_forecast(db_path, rec["record_id"])
    assert tampered is not None and tampered["integrity_verified"] is False
    listed = list_prospective_forecasts(db_path)
    assert listed["integrity_verified_all"] is False
    with pytest.raises(ValueError, match="integrity check failed"):
        score_prospective_forecast(db_path, rec["record_id"], {"total_population::06": 5_960_000.0})


def test_scorecard_and_phase6_api_routes(national_client, population_id: str) -> None:
    # 1. Direct scorecard check on NationalService with built controls + population
    sc_direct = compute_project_confidence_scorecard(
        national_client.app.state.workbench.national,
        population_id=population_id,
    )
    assert sc_direct["overall_confidence_tier"] == "PARTIAL_CALIBRATED"
    assert sc_direct["behavioral_ground_truth_status"] == "UNAVAILABLE"
    assert set(sc_direct["pillars"]) == {
        "data_grounding",
        "demographic_forecasting",
        "university_calibration",
        "survey_behavioral",
        "gates_and_preregistration",
    }

    # 2. HTTP Scorecard
    r_sc = national_client.get(f"/api/v2/validation/project-scorecard?population_id={population_id}")
    assert r_sc.status_code == 200
    assert r_sc.json()["overall_confidence_tier"] == "PARTIAL_CALIBRATED"
    assert r_sc.json()["pillars"]["demographic_forecasting"]["status"] == "VALIDATED_MARGINALS"
    assert any("GPU" in b for b in r_sc.json()["blocking_criteria_for_empirical_tier"])

    # 3. Pre-registration POST / GET / POST score
    r_pre = national_client.post(
        "/api/v2/validation/preregister",
        json={
            "domain": "university_retention",
            "as_of_year": 2025,
            "target_year": 2026,
            "model_id": "powell_smm_v1",
            "model_version": "1.0",
            "hypothesis": "Baseline retention commitment",
            "metrics": [{"metric_name": "retention_rate", "entity_id": "national", "point": 0.91, "lower": 0.87, "upper": 0.95}],
        },
    )
    assert r_pre.status_code == 201
    rec_id = r_pre.json()["record_id"]
    assert r_pre.json()["integrity_verified"] is True

    r_list = national_client.get("/api/v2/validation/preregister")
    assert r_list.status_code == 200
    assert r_list.json()["total"] == 1

    r_score = national_client.post(
        f"/api/v2/validation/preregister/{rec_id}/score",
        json={"actuals": {"retention_rate::national": 0.92}, "actuals_source": "test_release"},
    )
    assert r_score.status_code == 200
    assert r_score.json()["scoring"]["picp"] == 1.0

    # 4. Retention calibrate & backtest API routes
    r_cal = national_client.post(
        "/api/v2/university/retention/calibrate",
        json={"cohort_size": 30, "semester_count": 2, "max_evals": 25},
    )
    assert r_cal.status_code == 200
    assert r_cal.json()["coefficients_calibrated"] is True

    r_bt = national_client.post(
        "/api/v2/university/retention/backtest",
        json={"cohort_size": 30, "semester_count": 2, "max_evals": 25, "alpha": 0.10},
    )
    assert r_bt.status_code == 200
    assert r_bt.json()["coefficients_calibrated"] is True
    assert "retention_rate" in r_bt.json()["conformal"]


def test_prospective_2026_cqr_forecast_and_approved_gpu_blocker_text(tmp_path: Path) -> None:
    from societytwin.agents.matraix_runtime import MatraixRuntime
    from societytwin.config import load_settings
    from societytwin.national.service import NationalService
    from societytwin.registry.store import Registry

    tuik_dir = Path("data/raw/tuik_package")
    if (tuik_dir / "population_by_age_sex.csv").is_file():
        from societytwin.forecasting import forecast_tuik_demographics_prospective

        pro = forecast_tuik_demographics_prospective(tuik_dir, as_of_year=2025, alpha=0.10, model_backend="ridge")
        assert pro["temporal_protocol"]["target_year"] == 2026
        assert pro["temporal_protocol"]["future_leakage_prevented"] is True
        assert pro["n_provinces"] == 81
        for row in pro["province_forecasts"]:
            assert row["ci_lower"] <= row["predicted_total"] <= row["ci_upper"]

    # When gpu_benchmarks/latest.json exists with APPROVED gates, scorecard should not claim GPU benchmark is missing.
    state_dir = tmp_path / "state"
    bench_path = state_dir / "gpu_benchmarks" / "latest.json"
    bench_path.parent.mkdir(parents=True, exist_ok=True)
    bench_path.write_text(
        json.dumps(
            {
                "schema_version": "gpu-qlora-benchmark-v1",
                "base_model": "Qwen/Qwen2.5-1.5B-Instruct",
                "gates_report": {"release_decision": "APPROVED"},
            }
        ),
        encoding="utf-8",
    )
    settings = load_settings().with_overrides(
        state_dir=state_dir,
        national_controls_dir=tmp_path / "empty_controls",
        populations_dir=tmp_path / "empty_pops",
    )
    svc = NationalService(settings, Registry(settings.registry_path), MatraixRuntime(settings))
    sc_before = compute_project_confidence_scorecard(svc)
    assert all("Execute QLoRA" not in b and "BLOCKED" not in b for b in sc_before["blocking_criteria_for_empirical_tier"])
    assert "scoring_formula" in sc_before
    p5_before = sc_before["pillars"]["gates_and_preregistration"]["score"]
    assert sc_before["pillars"]["survey_behavioral"]["score"] == pytest.approx(0.40)

    # Committing an UNSCORED pre-registration must NOT raise Pillar 5 or overall readiness.
    prereg_db = state_dir / "preregistration.sqlite3"
    reg = register_prospective_forecast(
        prereg_db,
        domain="demographics",
        as_of_year=2025,
        target_year=2026,
        model_id="naive_locf",
        metrics=[{"metric_name": "total_population", "entity_id": "06", "point": 5900000.0}],
    )
    sc_unscored = compute_project_confidence_scorecard(svc)
    assert sc_unscored["pillars"]["gates_and_preregistration"]["score"] == pytest.approx(p5_before)
    assert sc_unscored["overall_readiness_score"] == pytest.approx(sc_before["overall_readiness_score"])

    # Only POST-RELEASE SCORING raises Pillar 5.
    score_prospective_forecast(prereg_db, reg["record_id"], {"total_population::06": 5910000.0})
    sc_scored = compute_project_confidence_scorecard(svc)
    assert sc_scored["pillars"]["gates_and_preregistration"]["score"] > p5_before

    # BLOCKED GPU benchmark yields lower Pillar 4 score than APPROVED GPU benchmark.
    bench_path.write_text(
        json.dumps(
            {
                "schema_version": "gpu-qlora-benchmark-v1",
                "base_model": "Qwen/Qwen2.5-1.5B-Instruct",
                "gates_report": {"release_decision": "BLOCKED"},
            }
        ),
        encoding="utf-8",
    )
    sc_blocked = compute_project_confidence_scorecard(svc)
    assert sc_blocked["pillars"]["survey_behavioral"]["score"] == pytest.approx(0.30)
    assert any("BLOCKED" in b for b in sc_blocked["blocking_criteria_for_empirical_tier"])
