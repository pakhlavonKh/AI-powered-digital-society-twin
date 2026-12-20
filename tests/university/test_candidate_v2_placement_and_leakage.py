"""Tests for Candidate V2 -> Placement integration, historical leakage prevention, and evidence registry."""

from __future__ import annotations

from pathlib import Path

import pytest

from scenarios.placement.calibration import build_year_evaluation_context, evaluate_year_placement
from scenarios.placement.models import CandidateRecord
from scenarios.university_query import preset_preference_config
from societytwin.config import load_settings
from societytwin.empirical.audit import build_university_evidence_registry_2019_2026
from societytwin.empirical.eurostudent_uci import get_documented_inflation_factor
from societytwin.errors import WorkbenchError
from societytwin.national.service import NationalService
from societytwin.national.university_service import PlacementRunRequest, run_placement_workbench
from societytwin.national.registry import Registry
from societytwin.agents.matraix_runtime import MatraixRuntime


def _isolated_service(tmp_path: Path) -> NationalService:
    settings = load_settings().with_overrides(
        state_dir=tmp_path / "state",
        import_runs_root=tmp_path / "imports",
    )
    return NationalService(settings, Registry(settings.registry_path), MatraixRuntime(settings))


def test_placement_consumes_candidate_v2_ids_and_preferences_without_replacement(tmp_path: Path):
    service = _isolated_service(tmp_path)
    run_id = "cv2-test-run-1"
    service.db.insert_candidate_v2_run(
        {
            "run_id": run_id,
            "cohort_id": "cv2-cohort-1",
            "size": 2,
            "seed": 7,
            "request_hash": "abc123",
            "request": {"seed": 7, "size": 2},
            "manifest": {"cohort_id": "cv2-cohort-1"},
            "summary": {"total": 2, "method_a": {"generated": 2, "mean_length": 1.0}},
            "diagnostics": {},
            "candidates": [
                {
                    "candidate_id": "CV2-ALICE-001",
                    "scores": {"SAY": 480.0, "TYT": 420.0},
                    "obp_contribution": 52.0,
                    "diploma_eligible": True,
                    "demographics": {"age": 19, "home_province": "06", "sex": "female"},
                    "economics": {"income_band": "middle", "liquid_budget_try": 250000.0, "need_aid_grant_try": 0.0},
                    "method_a": {"choices": [{"program_code": "DEMO-CS-01", "position": 1}]},
                    "method_b": {"choices": [{"program_code": "DEMO-EE-02", "position": 1}]},
                },
                {
                    "candidate_id": "CV2-BOB-002",
                    "scores": {"EA": 430.0, "TYT": 390.0},
                    "obp_contribution": 45.0,
                    "diploma_eligible": True,
                    "demographics": {"age": 20, "home_province": "34", "sex": "male"},
                    "economics": {"income_band": "low", "liquid_budget_try": 120000.0, "need_aid_grant_try": 20000.0},
                    "method_a": {"choices": [{"program_code": "DEMO-ECON-03", "position": 1}]},
                    "method_b": {"choices": [{"program_code": "DEMO-LAW-04", "position": 1}]},
                },
            ],
            "created_at": "2026-12-20T00:00:00Z",
        }
    )

    out_a = run_placement_workbench(
        service,
        PlacementRunRequest(candidate_v2_run_id=run_id, candidate_v2_method="method_a", compare_baseline=False),
    )
    assert out_a["result"]["candidate_source"] == "candidate_v2"
    assert out_a["result"]["candidate_v2_run_id"] == run_id
    assert out_a["result"]["candidate_v2_method"] == "method_a"
    placed_ids_a = {c["candidate_id"] for c in out_a["result"]["cohort"]["candidates"]}
    assert placed_ids_a == {"CV2-ALICE-001", "CV2-BOB-002"}

    out_b = run_placement_workbench(
        service,
        PlacementRunRequest(candidate_v2_run_id=run_id, candidate_v2_method="method_b", compare_baseline=False),
    )
    prefs_by_id = {c["candidate_id"]: c["preferences"] for c in out_b["result"]["cohort"]["candidates"]}
    assert prefs_by_id["CV2-ALICE-001"] == ["DEMO-EE-02"]
    assert prefs_by_id["CV2-BOB-002"] == ["DEMO-LAW-04"]

    with pytest.raises(WorkbenchError):
        run_placement_workbench(
            service,
            PlacementRunRequest(candidate_v2_run_id="nonexistent-cv2-run", compare_baseline=False),
        )


def test_year_evaluation_context_prevents_future_leakage_and_accepts_external_candidates():
    settings = load_settings()
    db_paths = settings.university_registry_db_paths()
    from societytwin.university.service import list_university_snapshots, resolve_university_snapshot_db

    snaps = list_university_snapshots(db_paths[0], extra_db_paths=db_paths[1:]).get("snapshots") or []
    if not snaps:
        pytest.skip("No university registry snapshot available locally")
    snap_id = snaps[0]["snapshot_id"]
    db_path = resolve_university_snapshot_db(db_paths[0], snap_id, extra_db_paths=db_paths[1:])

    custom_candidates = [
        CandidateRecord(
            candidate_id="CV2-EXT-01",
            age=19,
            province_code="06",
            scores={"SAY": 450.0, "EA": 410.0, "SÖZ": 390.0, "DİL": 380.0, "TYT": 400.0},
            raw_scores={"SAY": 410.0},
            ranks={},
            obp_contribution=40.0,
            diploma_eligible=True,
            income_band="middle",
            liquid_budget=180000.0,
            need_aid_grant=0.0,
            max_affordable_tuition=250000.0,
            preferences=[],
            field_provenance={"source": "candidate_v2"},
        )
    ]

    ctx = build_year_evaluation_context(
        db_path,
        snap_id,
        admission_year=2025,
        as_of_year=2024,
        cohort_size=20,
        candidate_records=custom_candidates,
    )
    assert ctx.as_of_year == 2024
    assert ctx.as_of_year < ctx.year
    assert ctx.cdf_exam_year is None or ctx.cdf_exam_year <= ctx.as_of_year
    assert [c.candidate_id for c in ctx.candidates] == ["CV2-EXT-01"]

    ev = evaluate_year_placement(ctx, preset_preference_config("medium"))
    assert ev["year"] == 2025
    assert ev["as_of_year"] == 2024


def test_documented_cpi_inflation_and_university_evidence_registry():
    cpi = get_documented_inflation_factor("2018-2021")
    assert cpi is not None
    assert cpi["factor"] > 1.0
    assert cpi["target_year"] == 2026

    emp_root = Path(load_settings().repo_root) / "data" / "empirical_data"
    reg = build_university_evidence_registry_2019_2026(emp_root)
    assert reg["schema_version"] == "university-evidence-registry-2019-2026-v1"
    ids = {e["dataset_id"]: e for e in reg["entries"]}
    assert ids["individual_yks_preference_observations"]["status"] == "UNAVAILABLE"
    assert ids["osym_2026_tablo3_and_tablo4"]["campus_scope"] == "national_228_universities_ankara_separable"
