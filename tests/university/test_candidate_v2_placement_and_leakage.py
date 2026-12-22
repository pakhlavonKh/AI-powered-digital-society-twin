"""Acceptance tests for Candidate V2 -> Placement handoff, temporal controls, model identity, and calibration invariants."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from scenarios.placement.calibration import (
    backtest_university_placement,
    build_year_evaluation_context,
    calibrate_preference_smm,
    evaluate_year_placement,
    predict_year_placement,
    score_year_predictions,
)
from scenarios.placement.models import CandidateRecord
from scenarios.schema import UniversityPolicyIntervention
from scenarios.university_query import preset_preference_config
from societytwin.agents.matraix_runtime import MatraixRuntime
from societytwin.candidates.compatibility_v2 import SERIALIZED_V2_ROW_SCHEMA_VERSION
from societytwin.config import load_settings
from societytwin.empirical.audit import (
    audit_historical_university_snapshots_2019_2026,
    build_university_evidence_registry_2019_2026,
)
from societytwin.empirical.eurostudent_uci import get_documented_inflation_factor
from societytwin.errors import WorkbenchError
from societytwin.national.candidates_v2_service import (
    CandidateV2RunRequest,
    get_v2_pipeline_status,
    run_v2_pipeline_workbench,
)
from societytwin.national.registry import Registry
from societytwin.national.service import NationalService
from societytwin.national.university_service import (
    CandidateV2BenchmarkRequest,
    PlacementRunRequest,
    benchmark_candidate_v2_placement_workbench,
    run_placement_workbench,
)


def _isolated_service(tmp_path: Path) -> NationalService:
    settings = load_settings().with_overrides(
        state_dir=tmp_path / "state",
        import_runs_root=tmp_path / "imports",
    )
    return NationalService(settings, Registry(settings.registry_path), MatraixRuntime(settings))


def _canonical_v2_row(
    candidate_id: str,
    *,
    say_placement: float | None = 460.0,
    say_exam: float | None = None,
    rank_bounds: tuple[int, int] | None = (8_000, 15_000),
    age: int | None = 19,
    home_province: str | None = "06",
    resource_cat: str | None = "middle",
    budget_try: float | None = 220_000.0,
    currency: str = "TRY",
    period: str = "annual",
    diploma_eligible: bool | None = None,
    choices_a: list[str] | None = None,
    choices_b: list[str] | None = None,
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    if say_placement is not None or say_exam is not None:
        results.append(
            {
                "score_type": "SAY",
                "raw_score_type": "SAY",
                "cycle": 2026,
                "placement_score": say_placement,
                "exam_score": say_exam,
                "score": say_placement if say_placement is not None else say_exam,
                "score_kind": "placement_score" if say_placement is not None else "exam_score",
                "estimated_rank_lower_bound": rank_bounds[0] if rank_bounds else None,
                "estimated_rank_upper_bound": rank_bounds[1] if rank_bounds else None,
                "cohort_rank": 1,
            }
        )
    c_a = choices_a if choices_a is not None else ["DEMO-CS-01"]
    return {
        "schema_version": SERIALIZED_V2_ROW_SCHEMA_VERSION,
        "cohort_id": "cv2-fixture-cohort",
        "reference_cycle": 2026,
        "candidate_id": candidate_id,
        "demographics": {
            "age": age,
            "age_source_bin": "18_20" if age is not None else "unknown",
            "sex": "female",
            "home_province": home_province,
            "educational_background": "senior_high_school",
            "applicant_status": "first_time",
        },
        "academic": {
            "availability": {"SAY": "available" if results else "unavailable"},
            "results": results,
            "diploma_eligible": diploma_eligible,
            "diploma_grade": None,
            "obp_contribution": None,
        },
        "circumstances": {
            "household_resource_category": resource_cat,
            "annual_education_budget": budget_try,
            "currency": currency,
            "period": period,
            "reference_period": "2026-2027",
            "need_aid_grant": None,
        },
        "method_a": {
            "status": "generated" if c_a else "submitted_empty",
            "choice_count": len(c_a),
            "choices": [{"position": idx + 1, "program_code": code} for idx, code in enumerate(c_a)],
        },
        "method_b": (
            {
                "status": "generated" if choices_b else "submitted_empty",
                "choice_count": len(choices_b),
                "choices": [{"position": idx + 1, "program_code": code} for idx, code in enumerate(choices_b)],
            }
            if choices_b is not None
            else None
        ),
    }


def test_real_1000_row_candidate_v2_roundtrip_placement_and_repeatability(tmp_path: Path):
    """Priority 1, 4, 7 & 10: Generate, persist, reload, and place 1,000 real V2 rows + verify seed-42 determinism."""
    service = _isolated_service(tmp_path / "run1")
    st = get_v2_pipeline_status(service)
    if not st["available"]:
        pytest.skip(f"Local Candidate V2 evidence/registry not provisioned: {st['reasons']}")

    assert st["guide_sha256"] is not None
    assert "representativeness_audit" in st

    req_v2 = CandidateV2RunRequest(
        size=1000,
        seed=42,
        run_method_b=True,
        method_b_mode="offline",
        method_b_count=10,
    )
    v2_out = run_v2_pipeline_workbench(service, req_v2)
    run_id = v2_out["run_id"]
    assert "field_missingness" in v2_out["summary"]["method_a"]
    assert "preference_sensitivity" in v2_out["summary"]["method_a"]

    persisted = service.db.candidate_v2_run(run_id, include_candidates=True)
    assert persisted is not None
    rows = persisted["candidates"]
    assert len(rows) == 1000

    place_out = run_placement_workbench(
        service,
        PlacementRunRequest(candidate_v2_run_id=run_id, candidate_v2_method="method_a", compare_baseline=False),
    )["result"]

    assert place_out["candidate_source"] == "candidate_v2"
    assert place_out["model_identity"]["preference_mode"] == "fixed_list"
    assert place_out["model_identity"]["preference_lists_regenerated"] is False
    assert (
        place_out["model_identity"]["submitted_preferences_sha256"]
        == place_out["model_identity"]["consumed_preferences_sha256"]
    )

    placed_cands = place_out["cohort"]["candidates"]
    assert len(placed_cands) == 1000

    # Compare every single ID, ordered preference list, score map, rank bound, and financial attribute
    scored_in_source = 0
    for src_row, dst_row in zip(rows, placed_cands):
        assert dst_row["candidate_id"] == src_row["candidate_id"]
        expected_prefs = [ch["program_code"] for ch in src_row["method_a"]["choices"]]
        assert dst_row["preferences"] == expected_prefs
        assert dst_row["age"] == src_row["demographics"]["age"]
        assert dst_row["province_code"] == src_row["demographics"]["home_province"]
        assert dst_row["income_band"] == src_row["circumstances"]["household_resource_category"]
        assert dst_row["max_affordable_tuition"] == pytest.approx(src_row["circumstances"]["annual_education_budget"])
        # placement_score_obp_adjusted must populate scores and keep raw_scores empty (never copied)
        expected_scores = {r["score_type"]: r["placement_score"] for r in src_row["academic"]["results"]}
        expected_ranks = {r["score_type"]: r["estimated_rank_upper_bound"] for r in src_row["academic"]["results"]}
        if expected_scores:
            scored_in_source += 1
        assert dst_row["scores"] == pytest.approx(expected_scores)
        assert dst_row["raw_scores"] == {}
        assert dst_row["ranks"] == expected_ranks

    assert scored_in_source > 900
    assert place_out["admitted_count"] > 0
    assert place_out["placement_result"]["aggregate_metrics"]["placed_count"] > 0

    # Partial 10/1000 Method B coverage blocks full-cohort placement and full-cohort benchmark,
    # while allowing declared paired-subset evaluation on the common 10 candidates.
    with pytest.raises(WorkbenchError) as exc_b:
        run_placement_workbench(
            service,
            PlacementRunRequest(
                candidate_v2_run_id=run_id,
                candidate_v2_method="method_b",
                subset_policy="require_complete",
                compare_baseline=False,
            ),
        )
    assert exc_b.value.code == "incomplete_method_b_coverage"

    with pytest.raises(WorkbenchError) as exc_full_bench:
        benchmark_candidate_v2_placement_workbench(
            service,
            CandidateV2BenchmarkRequest(
                candidate_v2_run_id=run_id,
                comparison_scope="require_full_coverage",
                seeds=[42],
            ),
        )
    assert exc_full_bench.value.code == "incomplete_method_b_coverage"

    paired_bench = benchmark_candidate_v2_placement_workbench(
        service,
        CandidateV2BenchmarkRequest(
            candidate_v2_run_id=run_id,
            comparison_scope="declared_paired_subset",
            seeds=[42, 43],
        ),
    )
    cov = paired_bench["coverage_audit"]
    assert cov["total_cohort_size"] == 1000
    assert cov["paired_evaluated_count"] == 10
    assert cov["excluded_candidate_count"] == 990
    assert cov["full_cohort_comparison_valid"] is False
    assert cov["method_b_transport"] == "offline_stub"
    assert cov["method_b_is_live_llm"] is False

    # Seed-42 fresh-state repeatability check ( smaller n=40 for fast exact equality verification + raw_exam_score distinction )
    svc_rep1 = _isolated_service(tmp_path / "rep1")
    svc_rep2 = _isolated_service(tmp_path / "rep2")
    rep_req = CandidateV2RunRequest(size=40, seed=42, score_kind="raw_exam_score", run_method_b=True, method_b_count=25)
    r1 = run_v2_pipeline_workbench(svc_rep1, rep_req)
    r2 = run_v2_pipeline_workbench(svc_rep2, rep_req)
    c1 = svc_rep1.db.candidate_v2_run(r1["run_id"], include_candidates=True)["candidates"]
    c2 = svc_rep2.db.candidate_v2_run(r2["run_id"], include_candidates=True)["candidates"]
    assert c1 == c2
    p1 = run_placement_workbench(svc_rep1, PlacementRunRequest(candidate_v2_run_id=r1["run_id"], compare_baseline=False))["result"]
    p2 = run_placement_workbench(svc_rep2, PlacementRunRequest(candidate_v2_run_id=r2["run_id"], compare_baseline=False))["result"]
    assert p1["placement_result"]["candidate_outcomes"] == p2["placement_result"]["candidate_outcomes"]
    # raw_exam_score keeps raw_scores populated
    assert any(bool(cand["raw_scores"]) for cand in p1["cohort"]["candidates"])


def test_adapter_budget_rejection_preserved_unknowns_and_malformed_rejection(tmp_path: Path):
    """Priority 1: Require positive assignment, budget rejection, preserved unknowns, distinct raw/adjusted scores, and malformed rejection."""
    from scenarios.placement.cohort_synth import build_standalone_demo_programs

    service = _isolated_service(tmp_path)
    demo_progs = build_standalone_demo_programs()
    paid_say = next(p.program_id for p in demo_progs if p.score_type == "SAY" and p.published_net_tuition_before_aid() > 30_000)
    free_say = [p.program_id for p in demo_progs if p.score_type == "SAY" and p.published_net_tuition_before_aid() == 0.0]
    assert len(free_say) >= 1

    run_id = "cv2-contract-audit"
    base_record = {
        "run_id": run_id,
        "cohort_id": "cv2-cohort-audit",
        "size": 3,
        "seed": 7,
        "request_hash": "abc123",
        "request": {"seed": 7, "size": 3},
        "manifest": {"cohort_id": "cv2-cohort-audit", "evidence_max_year": 2026},
        "summary": {"total": 3, "method_b": {"transport": "offline_stub", "actual_model_calls": 0}},
        "diagnostics": {},
        "candidates": [
            _canonical_v2_row(
                "CV2-BUDGET-TEST",
                say_placement=495.0,
                say_exam=445.0,
                rank_bounds=(2_000, 4_500),
                budget_try=20_000.0,
                resource_cat="low",
                choices_a=[paid_say, free_say[0]],
                choices_b=[free_say[0]],
            ),
            _canonical_v2_row(
                "CV2-UNKNOWNS-PRESERVED",
                say_placement=470.0,
                say_exam=None,
                rank_bounds=(10_000, 18_000),
                age=None,
                home_province=None,
                resource_cat=None,
                budget_try=None,
                choices_a=[free_say[-1]],
                choices_b=[free_say[-1]],
            ),
            _canonical_v2_row(
                "CV2-NO-DIPLOMA",
                say_placement=500.0,
                rank_bounds=(500, 1_000),
                diploma_eligible=False,
                choices_a=[free_say[0]],
                choices_b=[free_say[0]],
            ),
        ],
        "created_at": "2026-12-21T00:00:00Z",
    }
    service.db.insert_candidate_v2_run(base_record)

    out = run_placement_workbench(
        service,
        PlacementRunRequest(candidate_v2_run_id=run_id, compare_baseline=False),
    )["result"]

    by_id = {c["candidate_id"]: c for c in out["cohort"]["candidates"]}
    outcomes_by_id = {o["candidate_id"]: o for o in out["placement_result"]["candidate_outcomes"]}

    # 1. Distinct raw vs adjusted scores + budget rejection + positive second-choice assignment
    assert by_id["CV2-BUDGET-TEST"]["scores"] == {"SAY": 495.0}
    assert by_id["CV2-BUDGET-TEST"]["raw_scores"] == {"SAY": 445.0}
    assert by_id["CV2-BUDGET-TEST"]["ranks"] == {"SAY": 4500}
    assert outcomes_by_id["CV2-BUDGET-TEST"]["preference_evaluations"][0]["reason_code"] == "AFFORDABILITY_EXCLUDED"
    assert outcomes_by_id["CV2-BUDGET-TEST"]["placement_status"] == "placed"
    assert outcomes_by_id["CV2-BUDGET-TEST"]["assigned_program_id"] == free_say[0]

    # 2. Preserved unknowns (never silently turned into age=19, province="06", income_band="middle")
    assert by_id["CV2-UNKNOWNS-PRESERVED"]["age"] is None
    assert by_id["CV2-UNKNOWNS-PRESERVED"]["province_code"] is None
    assert by_id["CV2-UNKNOWNS-PRESERVED"]["income_band"] is None
    assert by_id["CV2-UNKNOWNS-PRESERVED"]["max_affordable_tuition"] is None
    assert by_id["CV2-UNKNOWNS-PRESERVED"]["raw_scores"] == {}

    # 3. Explicit diploma_eligible=False excluded cleanly
    assert outcomes_by_id["CV2-NO-DIPLOMA"]["eligibility_status"] == "excluded"

    # 4. 100% Method B coverage succeeds under require_full_coverage
    full_bench = benchmark_candidate_v2_placement_workbench(
        service,
        CandidateV2BenchmarkRequest(
            candidate_v2_run_id=run_id,
            comparison_scope="require_full_coverage",
            seeds=[42, 43],
        ),
    )
    assert full_bench["coverage_audit"]["full_cohort_comparison_valid"] is True
    assert full_bench["coverage_audit"]["excluded_candidate_count"] == 0

    # 5. Malformed records (legacy flat fields, non-TRY currency, reversed rank bounds) fail closed
    for idx, bad_cand in enumerate(
        [
            {"candidate_id": "BAD-FLAT", "scores": {"SAY": 450.0}, "economics": {"income_band": "low"}},
            _canonical_v2_row("BAD-USD", currency="USD", budget_try=5_000.0),
            _canonical_v2_row("BAD-MONTHLY", period="monthly", budget_try=5_000.0),
            _canonical_v2_row("BAD-RANKS", rank_bounds=(20_000, 10_000)),
        ]
    ):
        bad_id = f"cv2-malformed-{idx}"
        service.db.insert_candidate_v2_run(
            {
                **base_record,
                "run_id": bad_id,
                "size": 1,
                "candidates": [bad_cand],
            }
        )
        with pytest.raises(WorkbenchError) as bad_exc:
            run_placement_workbench(service, PlacementRunRequest(candidate_v2_run_id=bad_id, compare_baseline=False))
        assert bad_exc.value.code == "malformed_candidate_v2_record"


def test_model_identity_opposite_first_choices_and_snapshot_mismatch(tmp_path: Path):
    """Priority 3: Fixed lists must honor opposite feasible first choices; regenerated mode labeled separately; snapshot mismatch rejected."""
    service = _isolated_service(tmp_path)
    from scenarios.placement.cohort_synth import build_standalone_demo_programs

    free_say = [
        p.program_id
        for p in build_standalone_demo_programs()
        if p.score_type == "SAY" and p.published_net_tuition_before_aid() == 0.0
    ]
    prog_a, prog_b = free_say[0], free_say[1]

    for run_id, order in (("cv2-order-ab", [prog_a, prog_b]), ("cv2-order-ba", [prog_b, prog_a])):
        service.db.insert_candidate_v2_run(
            {
                "run_id": run_id,
                "cohort_id": f"coh-{run_id}",
                "size": 1,
                "seed": 42,
                "request_hash": run_id,
                "request": {"seed": 42, "size": 1},
                "manifest": {"cohort_id": f"coh-{run_id}", "snapshot_id": "snap-bound-A"},
                "summary": {"total": 1},
                "diagnostics": {},
                "candidates": [_canonical_v2_row("CAND-FLIP", say_placement=490.0, choices_a=order)],
                "created_at": "2026-12-21T00:00:00Z",
            }
        )

    res_ab = run_placement_workbench(
        service,
        PlacementRunRequest(candidate_v2_run_id="cv2-order-ab", preference_mode="fixed_list", compare_baseline=False),
    )["result"]
    res_ba = run_placement_workbench(
        service,
        PlacementRunRequest(candidate_v2_run_id="cv2-order-ba", preference_mode="fixed_list", compare_baseline=False),
    )["result"]

    assert res_ab["placement_result"]["candidate_outcomes"][0]["assigned_program_id"] == prog_a
    assert res_ba["placement_result"]["candidate_outcomes"][0]["assigned_program_id"] == prog_b
    assert res_ab["model_identity"]["preference_mode"] == "fixed_list"
    assert res_ab["model_identity"]["preference_lists_regenerated"] is False
    assert (
        res_ab["model_identity"]["consumed_preferences_sha256"]
        != res_ba["model_identity"]["consumed_preferences_sha256"]
    )

    # Regenerated mode explicitly re-labels model identity and marks lists as regenerated
    res_regen = run_placement_workbench(
        service,
        PlacementRunRequest(
            candidate_v2_run_id="cv2-order-ab",
            preference_mode="regenerate_preference_model",
            compare_baseline=False,
        ),
    )["result"]
    assert res_regen["model_identity"]["preference_mode"] == "regenerate_preference_model"
    assert res_regen["model_identity"]["preference_lists_regenerated"] is True
    assert res_regen["model_identity"]["preference_origin"] == "placement_behavioral_logit"

    # Conflicting fixed_list + enabled preference_config rejected
    with pytest.raises(WorkbenchError) as exc_conf:
        run_placement_workbench(
            service,
            PlacementRunRequest(
                candidate_v2_run_id="cv2-order-ab",
                preference_mode="fixed_list",
                preference_config=preset_preference_config("medium"),
                compare_baseline=False,
            ),
        )
    assert exc_conf.value.code == "conflicting_preference_mode"

    # Snapshot mismatch rejected
    with pytest.raises(WorkbenchError) as exc_snap:
        run_placement_workbench(
            service,
            PlacementRunRequest(
                candidate_v2_run_id="cv2-order-ab",
                snapshot_id="snap-DIFFERENT-B",
                compare_baseline=False,
            ),
        )
    assert exc_snap.value.code == "candidate_v2_snapshot_mismatch"


def test_temporal_controls_missing_cdf_label_permutation_and_quota_weighted_objective():
    """Priority 2, 6, 8 & 9: Reject bad splits/future cohorts, enforce byte-identical forecasts under missing-CDF 10x label permutation, and verify zero agg penalty + full export."""
    from societytwin.university.service import list_university_snapshots, resolve_university_snapshot_db

    settings = load_settings()
    db_paths = settings.university_registry_db_paths()
    snaps = list_university_snapshots(db_paths[0], extra_db_paths=db_paths[1:]).get("items") or []
    multi_year = [s for s in snaps if {2023, 2024, 2025}.issubset(set(s.get("admission_years") or []))]
    if not multi_year:
        pytest.skip("No multi-year university registry snapshot (2023-2025) available locally")
    snap_id = multi_year[0]["snapshot_id"]
    db_path = resolve_university_snapshot_db(db_paths[0], snap_id, extra_db_paths=db_paths[1:])

    # 1. Reject invalid temporal splits & future-dated Candidate V2 cohorts in historical years
    with pytest.raises(ValueError, match="as_of_year"):
        build_year_evaluation_context(db_path, snap_id, admission_year=2025, as_of_year=2025, cohort_size=30)

    with pytest.raises(ValueError, match="train_years"):
        backtest_university_placement(
            db_path, snap_id, train_years=[2023, 2024], calibration_year=2024, test_year=2025, cohort_size=30
        )

    with pytest.raises(ValueError, match="calibration_year"):
        backtest_university_placement(
            db_path, snap_id, train_years=[2022], calibration_year=2025, test_year=2025, cohort_size=30
        )

    future_cand = CandidateRecord(
        candidate_id="CV2-FUTURE-2026",
        age=19,
        province_code="06",
        scores={"SAY": 450.0, "EA": 410.0, "TYT": 400.0},
        preferences=[],
        field_provenance={"source": "candidate_v2", "evidence_max_year": "2026"},
    )
    with pytest.raises(ValueError, match="Temporal leakage blocked"):
        build_year_evaluation_context(
            db_path, snap_id, admission_year=2025, as_of_year=2024, candidate_records=[future_cand]
        )

    with pytest.raises(ValueError, match="Temporal control blocked"):
        calibrate_preference_smm(
            db_path,
            snap_id,
            train_years=[2022, 2023],
            candidate_records=[future_cand.model_copy(update={"field_provenance": {"evidence_max_year": "2021"}})],
        )

    # 2. Controlled Challenge: Force cdf_bins=None AND multiply/permute/mask all target-year test labels by 10x.
    # Pre-score forecasts MUST remain 100% byte-identical!
    base_ctx = replace(
        build_year_evaluation_context(db_path, snap_id, admission_year=2025, as_of_year=2024, cohort_size=120, seed=2067),
        cdf_bins=None,
    )
    cfg = preset_preference_config("medium")
    pred_before = predict_year_placement(base_ctx, cfg, seed=2067)
    eval_before = evaluate_year_placement(base_ctx, cfg, seed=2067)

    mutated_realized = {
        pid: {
            **vals,
            "success_rank": (int(vals["success_rank"]) * 10 if vals.get("success_rank") else None),
            "fill_rate": 0.1234,
        }
        for pid, vals in base_ctx.realized.items()
    }
    mutated_ctx = replace(base_ctx, realized=mutated_realized)
    pred_after = predict_year_placement(mutated_ctx, cfg, seed=2067)
    eval_after = evaluate_year_placement(mutated_ctx, cfg, seed=2067)

    assert pred_before == pred_after
    assert [r["predicted_national_rank"] for r in eval_before["matched_rows"]] == [
        r["predicted_national_rank"] for r in eval_after["matched_rows"]
    ]
    assert [r["predicted_fill_rate"] for r in eval_before["matched_rows"]] == [
        r["predicted_fill_rate"] for r in eval_after["matched_rows"]
    ]

    # 3. Priority 9: Unequal quotas (1 vs 250) with identical per-program predicted & realized fill rates MUST yield zero agg_fill_gap_sq
    synthetic_realized = {}
    for idx, p in enumerate(pred_before["program_predictions"][:12]):
        synthetic_realized[p["program_id"]] = {
            "quota": 1 if idx % 2 == 0 else 250,
            "fill_rate": p["predicted_fill_rate_unrounded"],
            "placed_students": round((1 if idx % 2 == 0 else 250) * p["predicted_fill_rate_unrounded"]),
            "success_rank": None,
        }
    exact_score = score_year_predictions(pred_before, synthetic_realized)
    assert exact_score["agg_fill_gap_sq"] == 0.0
    assert exact_score["fill_mae"] == 0.0
    assert exact_score["loss"] == 0.0

    # 4. Priority 6, 8 & 9: Full walk-forward backtest calculation check (no test-year win assertion!),
    # disjoint calibration-year hurdle conformal, rank-unit intervals, and full non-truncated export reconciliation.
    bt = backtest_university_placement(
        db_path,
        snap_id,
        train_years=[2022, 2023],
        calibration_year=2024,
        test_year=2025,
        cohort_size=120,
        seed=42,
        max_evals=10,
    )
    assert bt["temporal_protocol"]["future_leakage_prevented"] is True
    assert bt["temporal_protocol"]["fill_hurdle_disjoint_only"] is True
    assert bt["conformal_calibrators"]["fill_rate_hurdle"]["reused_train_residuals"] is False
    assert bt["conformal_calibrators"]["fill_rate_hurdle"]["calibration_years"] == [2024]
    assert bt["parameter_se_metadata"]["is_asymptotic_frequentist_se"] is False

    # Full export reconciliation (all matched rows exported by default, not truncated to 50)
    assert bt["program_forecasts_truncated"] is False
    assert len(bt["program_forecasts"]) == bt["program_forecasts_total"] == bt["test_metrics"]["matched_programs"]
    sum_uni_progs = sum(u["program_count"] for u in bt["university_summary"])
    assert sum_uni_progs == len(bt["program_forecasts"])
    est_sum = round(sum(r["original_quota"] * r["predicted_fill_rate"] for r in bt["program_forecasts"]), 2)
    assert est_sum == pytest.approx(bt["test_metrics"]["derived_count_summary"]["estimated_total_placed"], abs=0.2)

    # Rank intervals reported in rank units too
    rank_conf = bt["test_metrics"]["cutoff_rank"]["conformal"]
    if rank_conf is not None:
        assert "rank_unit_mpiw" in rank_conf
        assert any(
            r["rank_interval"] is not None and "width_ranks" in r["rank_interval"]
            for r in bt["program_forecasts"]
        )

    # Deterministic baseline calculation check (replaces development test-win assertion)
    cf = bt["test_metrics"]["common_frame_comparison"]
    assert cf["common_prior_fill_program_count"] > 0
    uncal_loss = bt["test_metrics"]["naive_baselines"]["uncalibrated_medium_preset"]["loss"]
    cal_fill_mae = bt["test_metrics"]["fill_rate"]["mae"]
    uncal_fill_mae = bt["test_metrics"]["naive_baselines"]["uncalibrated_medium_preset"]["fill_rate_mae"]
    assert bt["test_metrics"]["beats_baselines"]["beats_or_ties_uncalibrated_fill_mae"] == (
        cal_fill_mae <= uncal_fill_mae + 1e-9
    )
    assert isinstance(uncal_loss, float)


def test_documented_cpi_inflation_and_university_evidence_registry():
    cpi = get_documented_inflation_factor("2018-2021")
    assert cpi is not None
    assert cpi["factor"] > 1.0
    assert cpi["target_year"] == 2026

    repo_root = Path(load_settings().repo_root)
    emp_root = repo_root / "data" / "empirical_data"
    reg = build_university_evidence_registry_2019_2026(emp_root)
    assert reg["schema_version"] == "university-evidence-registry-2019-2026-v1"
    ids = {e["dataset_id"]: e for e in reg["entries"]}
    assert ids["individual_yks_preference_observations"]["status"] == "UNAVAILABLE"
    assert ids["osym_2026_tablo3_and_tablo4"]["campus_scope"] == "national_228_universities_ankara_separable"

    hist = audit_historical_university_snapshots_2019_2026(repo_root)
    if hist["status"] != "UNAVAILABLE":
        years = {y["year"]: y for y in hist["years"]}
        assert 2019 in years and 2025 in years
        assert years[2025]["tuition_status"] == "AVAILABLE"
        assert years[2019]["tuition_status"] == "UNAVAILABLE"
