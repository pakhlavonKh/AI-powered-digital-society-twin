"""Phase 1 regression tests: temporal isolation, quota scaling, copula/OD priors, Candidate v2 bridge, and filter/quality audit."""

from __future__ import annotations

import csv
import math
import sqlite3
from pathlib import Path

import pytest

from scenarios.adapter import scenario_to_experiment_definition
from scenarios.placement.cohort_synth import (
    _DEFAULT_OSYM_EVIDENCE_DIR,
    _load_osym_cdf_bins_with_year,
    build_standalone_test_cohort,
    build_tuik_anchored_candidates,
)
from scenarios.placement.engine import run_placement
from scenarios.placement.models import PlacementRuleset, ProgramOffering
from scenarios.schema import (
    PolicyConfig,
    PolicyParameters,
    PopulationFilterConfig,
    QuestionConfig,
    QuestionOption,
    ScenarioConfig,
    ScenarioLocation,
    ScenarioMetadata,
)
from societytwin.candidates.compatibility_v2 import cohort_v2_to_placement_cohort
from societytwin.candidates.contracts_v2 import (
    Academic,
    CandidateV2,
    Circumstances,
    CohortManifest,
    CohortV2,
    Demographics,
    EvidenceRef,
    ExamResult,
    Money,
    PreferenceChoice,
    PreferenceList,
)
from societytwin.errors import WorkbenchError
from societytwin.national.experiments import ScenarioReference, scenario_scope_issues
from societytwin.national.results import aggregate
from societytwin.national.university_service import _scale_quotas_with_stats
from societytwin.national.vocab import Evidence
from societytwin.university.db import initialize_database
from societytwin.university.osym_importer import import_validated_osym_csvs
from societytwin.university.service import (
    load_programs_from_sqlite_snapshot,
    load_realized_admissions_for_year,
)


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _create_multiyear_test_snapshot(db_path: Path, snapshot_id: str = "snap-temporal") -> None:
    initialize_database(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO source_snapshots(snapshot_id, source_filename, file_sha256, imported_at, importer_version, verification_status) "
            "VALUES (?, 'test.csv', ?, '2026-01-01T00:00:00Z', 'osym-validated-csv-v1', 'verified')",
            (snapshot_id, "a" * 64),
        )
        conn.execute(
            "INSERT INTO universities(university_id, snapshot_id, university_key, name_original, name_normalized, university_type, city) "
            "VALUES (1, ?, 'uni_ank_test', 'Ankara Vakıf Test', 'Ankara Vakıf Test', 'Vakıf', 'Ankara')",
            (snapshot_id,),
        )
        conn.execute(
            "INSERT INTO programs(program_id, snapshot_id, university_id, program_code, name_original, degree_level, score_type, scholarship_original, source_sheet, source_row) "
            "VALUES (101, ?, 1, '200100101', 'Bilgisayar Mühendisliği', 'Lisans', 'SAY', '%50 İndirimli', 'prog', 2)",
            (snapshot_id,),
        )
        conn.execute(
            "INSERT INTO programs(program_id, snapshot_id, university_id, program_code, name_original, degree_level, score_type, scholarship_original, source_sheet, source_row) "
            "VALUES (102, ?, 1, '200100102', 'Hukuk', 'Lisans', 'EA', 'Burslu (%100)', 'prog', 3)",
            (snapshot_id,),
        )
        # 2024 realized rows
        conn.execute(
            "INSERT INTO annual_admissions(program_id, snapshot_id, admission_year, quota, placed_students, success_rank, source_sheet, source_row) "
            "VALUES (101, ?, 2024, 60, 60, 50000, 'adm', 2)",
            (snapshot_id,),
        )
        conn.execute(
            "INSERT INTO annual_admissions(program_id, snapshot_id, admission_year, quota, placed_students, success_rank, source_sheet, source_row) "
            "VALUES (102, ?, 2024, 20, 20, 15000, 'adm', 3)",
            (snapshot_id,),
        )
        # 2025 realized rows (future relative to as_of_year=2024)
        conn.execute(
            "INSERT INTO annual_admissions(program_id, snapshot_id, admission_year, quota, placed_students, success_rank, source_sheet, source_row) "
            "VALUES (101, ?, 2025, 65, 65, 12000, 'adm', 4)",
            (snapshot_id,),
        )
        conn.execute(
            "INSERT INTO annual_admissions(program_id, snapshot_id, admission_year, quota, placed_students, success_rank, source_sheet, source_row) "
            "VALUES (102, ?, 2025, 25, 25, 8000, 'adm', 5)",
            (snapshot_id,),
        )
        # Tuition rows across 2024, 2025, and future 2026
        conn.execute(
            "INSERT INTO annual_tuition(program_id, snapshot_id, academic_year_start, full_amount_minor, net_amount_minor, currency, source_sheet, source_row) "
            "VALUES (101, ?, 2024, 60000000, 30000000, 'TRY', 'tuit', 2)",
            (snapshot_id,),
        )
        conn.execute(
            "INSERT INTO annual_tuition(program_id, snapshot_id, academic_year_start, full_amount_minor, net_amount_minor, currency, source_sheet, source_row) "
            "VALUES (101, ?, 2025, 90000000, 45000000, 'TRY', 'tuit', 3)",
            (snapshot_id,),
        )
        conn.execute(
            "INSERT INTO annual_tuition(program_id, snapshot_id, academic_year_start, full_amount_minor, net_amount_minor, currency, source_sheet, source_row) "
            "VALUES (101, ?, 2026, 120000000, 60000000, 'TRY', 'tuit', 4)",
            (snapshot_id,),
        )
        conn.commit()


def test_osym_importer_strict_as_of_year_excludes_future_rows(tmp_path: Path) -> None:
    p_csv = tmp_path / "programs.csv"
    a_csv = tmp_path / "admissions.csv"
    t_csv = tmp_path / "tuition.csv"
    db_path = tmp_path / "uni.sqlite3"

    _write_csv(
        p_csv,
        [
            "program_code", "admission_year", "campus_city", "university_name_official",
            "university_type", "program_regime", "scholarship_tier", "degree_level",
            "score_type", "program_name_official",
        ],
        [
            {
                "program_code": "1001001", "admission_year": 2024, "campus_city": "ANKARA",
                "university_name_official": "ANKARA TEST ÜNİVERSİTESİ", "university_type": "VAKIF",
                "program_regime": "paid", "scholarship_tier": "%50 İndirimli", "degree_level": "Lisans",
                "score_type": "SAY", "program_name_official": "Yazılım Mühendisliği",
            },
            {
                "program_code": "1001001", "admission_year": 2025, "campus_city": "ANKARA",
                "university_name_official": "ANKARA TEST ÜNİVERSİTESİ", "university_type": "VAKIF",
                "program_regime": "paid", "scholarship_tier": "%50 İndirimli", "degree_level": "Lisans",
                "score_type": "SAY", "program_name_official": "Yazılım Mühendisliği",
            },
        ],
    )
    _write_csv(
        a_csv,
        ["quota_track", "program_code", "admission_year", "quota", "placed", "official_success_rank"],
        [
            {"quota_track": "genel", "program_code": "1001001", "admission_year": 2024, "quota": 50, "placed": 50, "official_success_rank": 48000},
            {"quota_track": "genel", "program_code": "1001001", "admission_year": 2025, "quota": 55, "placed": 55, "official_success_rank": 22000},
        ],
    )
    _write_csv(
        t_csv,
        ["program_code", "academic_year", "full_annual_tuition_try", "net_annual_tuition_try", "currency"],
        [
            {"program_code": "1001001", "academic_year": "2024-2025", "full_annual_tuition_try": 500000, "net_annual_tuition_try": 250000, "currency": "TRY"},
            {"program_code": "1001001", "academic_year": "2026-2027", "full_annual_tuition_try": 900000, "net_annual_tuition_try": 450000, "currency": "TRY"},
        ],
    )

    report = import_validated_osym_csvs(
        programs_csv=p_csv,
        admissions_csv=a_csv,
        tuition_csv=t_csv,
        database_path=db_path,
        target_year=2024,
        strict_as_of_year=True,
    )
    assert report["counts"]["annual_admissions"] == 1
    assert report["counts"]["annual_tuition"] == 1

    import json

    with sqlite3.connect(db_path) as conn:
        adm_years = [r[0] for r in conn.execute("SELECT admission_year FROM annual_admissions").fetchall()]
        tuit_years = [r[0] for r in conn.execute("SELECT academic_year_start FROM annual_tuition").fetchall()]
        notes_raw = conn.execute(
            "SELECT notes FROM source_snapshots WHERE snapshot_id = ?",
            (report["snapshot_id"],),
        ).fetchone()[0]
    assert adm_years == [2024]
    assert tuit_years == [2024]
    assert json.loads(notes_raw)["strict_as_of_year"] is True


def test_load_snapshot_ex_ante_prevents_future_rank_and_tuition_leakage(tmp_path: Path) -> None:
    db_path = tmp_path / "temporal.sqlite3"
    _create_multiyear_test_snapshot(db_path)

    # Default ex-post for 2025: reads 2025 rank & 2025 tuition, never 2026 tuition
    ex_post_progs, ex_post_meta = load_programs_from_sqlite_snapshot(
        db_path, "snap-temporal", admission_year=2025
    )
    by_id_post = {p.program_id: p for p in ex_post_progs}
    assert ex_post_meta["temporal_mode"] == "ex_post_snapshot"
    assert ex_post_meta["tuition_cutoff_year"] == 2025
    assert by_id_post["200100101"].university_rank == 12000
    assert by_id_post["200100101"].tuition_annual == 900_000.0
    assert by_id_post["200100101"].published_net_tuition_before_aid() == 450_000.0

    # Strict ex-ante prediction for 2025 standing at as_of_year=2024: uses <=2024 ranks and <=2024 tuition only
    ex_ante_progs, ex_ante_meta = load_programs_from_sqlite_snapshot(
        db_path, "snap-temporal", admission_year=2025, as_of_year=2024, strict_temporal=True
    )
    by_id_ante = {p.program_id: p for p in ex_ante_progs}
    assert ex_ante_meta["temporal_mode"] == "ex_ante"
    assert ex_ante_meta["future_leakage_prevented"] is True
    assert ex_ante_meta["rank_cutoff_year"] == 2024
    assert ex_ante_meta["tuition_cutoff_year"] == 2024
    assert by_id_ante["200100101"].capacity == 65
    assert by_id_ante["200100101"].university_rank == 50000
    assert by_id_ante["200100102"].university_rank == 15000
    assert by_id_ante["200100101"].tuition_annual == 600_000.0
    assert by_id_ante["200100101"].published_net_tuition_before_aid() == 300_000.0

    with pytest.raises(WorkbenchError) as exc_info:
        load_programs_from_sqlite_snapshot(
            db_path, "snap-temporal", admission_year=2025, as_of_year=2026
        )
    assert exc_info.value.code == "invalid_temporal_cutoff"

    realized = load_realized_admissions_for_year(db_path, "snap-temporal", 2025)
    assert realized["200100101"]["success_rank"] == 12000
    assert realized["200100101"]["fill_rate"] == 1.0


def test_osym_cdf_bins_respect_exam_year_cutoff() -> None:
    if not (_DEFAULT_OSYM_EVIDENCE_DIR / "osym_cumulative_score_distributions_2019_2026.csv").is_file():
        pytest.skip("ÖSYM evidence CSV not present in workspace.")
    bins_2024, selected_2024 = _load_osym_cdf_bins_with_year(str(_DEFAULT_OSYM_EVIDENCE_DIR), exam_year=2024)
    assert selected_2024 == 2024
    assert "TYT" in bins_2024 and "SAY" in bins_2024

    bins_old, selected_old = _load_osym_cdf_bins_with_year(str(_DEFAULT_OSYM_EVIDENCE_DIR), exam_year=2015)
    assert bins_old == {}
    assert selected_old is None


def test_university_query_ex_ante_manifest_and_cohort_year(national_client, national_settings) -> None:
    _create_multiyear_test_snapshot(national_settings.university_db_path, "snap-qtemporal")

    plan_res = national_client.post(
        "/api/v2/university/query/plan",
        json={
            "prompt": "What happens if Ankara Vakıf Test cuts Bilgisayar Mühendisliği tuition by 20%?",
            "snapshot_id": "snap-qtemporal",
            "admission_year": 2025,
            "as_of_year": 2024,
            "strict_temporal": True,
            "cohort_size": 80,
            "seed": 42,
        },
    )
    assert plan_res.status_code == 200, plan_res.text
    plan = plan_res.json()
    assert plan["executable"] is True
    assert plan["catalog"]["temporal_mode"] == "ex_ante"
    assert plan["catalog"]["future_leakage_prevented"] is True
    assert plan["catalog"]["rank_cutoff_year"] == 2024
    assert plan["catalog"]["tuition_cutoff_year"] == 2024

    run_res = national_client.post(
        "/api/v2/university/query/runs",
        json={
            "prompt": "What happens if Ankara Vakıf Test cuts Bilgisayar Mühendisliği tuition by 20%?",
            "snapshot_id": "snap-qtemporal",
            "admission_year": 2025,
            "as_of_year": 2024,
            "strict_temporal": True,
            "cohort_size": 80,
            "seed": 42,
        },
    )
    assert run_res.status_code == 201, run_res.text
    manifest = run_res.json()["manifest"]
    assert manifest["temporal_mode"] == "ex_ante"
    assert manifest["as_of_year"] == 2024
    assert manifest["rank_cutoff_year"] == 2024
    assert manifest["tuition_cutoff_year"] == 2024
    assert manifest["future_leakage_prevented"] is True
    if manifest["cohort_cdf_exam_year"] is not None:
        assert manifest["cohort_cdf_exam_year"] <= 2024

    prun_res = national_client.post(
        "/api/v2/placement/runs",
        json={
            "snapshot_id": "snap-qtemporal",
            "admission_year": 2025,
            "as_of_year": 2024,
            "strict_temporal": True,
            "cohort_size": 60,
            "seed": 7,
        },
    )
    assert prun_res.status_code == 201, prun_res.text
    assert prun_res.json()["result"]["catalog_meta"]["future_leakage_prevented"] is True


def test_scale_quotas_to_cohort_conserves_target_seats_without_clamping() -> None:
    progs = [
        ProgramOffering(
            program_id=f"P_{i:04d}",
            university_id=f"UNI_{i % 20:02d}",
            university_name=f"Uni {i % 20}",
            university_type="state" if i % 2 == 0 else "foundation",
            province_code="06",
            department_name=f"Dept {i}",
            degree_level="bachelor",
            score_type="SAY",
            capacity=50 if i % 5 else 150,
            status="open",
        )
        for i in range(1200)
    ]
    scaled, scale_factor, stats = _scale_quotas_with_stats(
        progs, cohort_size=200, priority_program_ids={"P_0001", "P_0002"}
    )
    open_scaled = [p for p in scaled if p.status == "open" and p.capacity > 0]
    closed_scaled = [p for p in scaled if p.status == "closed"]
    assert sum(p.capacity for p in open_scaled) == round(200 * 0.86)
    assert stats["allocated_total"] == 172
    assert stats["unrepresented_open_programs"] == len(closed_scaled)
    assert scale_factor < 0.01
    by_id = {p.program_id: p for p in scaled}
    assert by_id["P_0001"].status == "open" and by_id["P_0001"].capacity >= 1
    assert by_id["P_0002"].status == "open" and by_id["P_0002"].capacity >= 1

    # With cohort_size=2000 (target=1720 > 1200), every program stays open and sums to 1720
    scaled_large, _, stats_large = _scale_quotas_with_stats(progs, cohort_size=2000)
    assert stats_large["unrepresented_open_programs"] == 0
    assert all(p.status == "open" and p.capacity >= 1 for p in scaled_large)
    assert sum(p.capacity for p in scaled_large) == 1720


def _pearson(xs: list[float], ys: list[float]) -> float:
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
    return num / den if den > 0 else 0.0


def test_copula_synthesized_cohort_and_yok_od_flows(store) -> None:
    if not (_DEFAULT_OSYM_EVIDENCE_DIR / "osym_cumulative_score_distributions_2019_2026.csv").is_file():
        pytest.skip("ÖSYM evidence CSV not present in workspace.")

    cohort = build_standalone_test_cohort(
        size=250,
        seed=42,
        empirical_priors=True,
        exam_year=2024,
    )
    assert cohort.field_provenance["all_attributes"]["cdf_exam_year"] == 2024
    assert cohort.field_provenance["all_attributes"]["copula"] == "gaussian_cholesky_5x5"
    say_pairs = [
        (float(c.scores["TYT"]), float(c.scores["SAY"]))
        for c in cohort.candidates
        if c.scores.get("TYT") is not None and c.scores.get("SAY") is not None
    ]
    assert len(say_pairs) >= 40
    corr = _pearson([x for x, _ in say_pairs], [y for _, y in say_pairs])
    assert corr > 0.45

    from societytwin.national.generator import GenerationConfig, generate
    from societytwin.national.store import PopulationStore

    pop = generate(store, GenerationConfig(synthetic_size=1500, seed=11))
    # Verify write/load + OD-flow sampling on national TÜİK population
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        pop_store = PopulationStore(Path(td) / "pops")
        pop_store.write(pop, {})
        loaded = pop_store.load(pop.manifest["population_id"])
        od_cohort = build_tuik_anchored_candidates(
            loaded,
            sample_size=200,
            seed=99,
            age_min=17,
            age_max=25,
            empirical_priors=True,
            exam_year=2024,
            use_ankara_od_flows=True,
        )
        assert od_cohort.field_provenance["scores"]["cdf_exam_year"] == 2024
        assert od_cohort.field_provenance["province_code"].get("origin_weighting") == "yok_2021_ankara_od_flows"
        assert len(od_cohort.candidates) > 0


def test_cohort_v2_to_placement_cohort_bridge_and_run_placement() -> None:
    manifest = CohortManifest(
        cohort_id="v2-bridge-test",
        generator_version="v2.0",
        random_stream_version="stream-v1",
        seed=42,
        size=2,
        source_population="pop_synth_test",
        target_universe="experimental_synthetic_university_applicants",
        evidence={
            "academic": EvidenceRef(
                attribute="academic",
                classification="empirical_marginal",
                source="osym_cdf",
                target_universe="experimental_synthetic_university_applicants",
                method="gaussian_copula",
            )
        },
    )
    c1 = CandidateV2(
        cohort_id="v2-bridge-test",
        candidate_id="C2_001",
        demographics=Demographics(age=19, home_province="06", sex="female", educational_background="upper_secondary"),
        academic=Academic(
            obp_contribution=48.0,
            diploma_eligible=None,
            results=(
                ExamResult(score_type="TYT", cycle=2025, exam_score=390.0, placement_score=438.0),
                ExamResult(score_type="SAY", cycle=2025, exam_score=410.0, placement_score=458.0, estimated_national_rank=18000),
                ExamResult(score_type="SOZ", cycle=2025, exam_score=300.0, placement_score=348.0),
            ),
        ),
        circumstances=Circumstances(
            liquid_budget=Money(amount=250000.0, currency="TRY", period="annual"),
            tuition_ceiling=Money(amount=350000.0, currency="TRY", period="annual"),
            need_aid_grant=None,
        ),
    )
    c2 = CandidateV2(
        cohort_id="v2-bridge-test",
        candidate_id="C2_002",
        demographics=Demographics(age=20, home_province="34", sex="male", educational_background="upper_secondary"),
        academic=Academic(
            obp_contribution=42.0,
            diploma_eligible=True,
            results=(
                ExamResult(score_type="TYT", cycle=2025, exam_score=340.0, placement_score=382.0),
                ExamResult(score_type="SAY", cycle=2025, exam_score=350.0, placement_score=392.0),
            ),
        ),
        circumstances=Circumstances(
            need_aid_grant=Money(amount=20000.0, currency="TRY", period="annual"),
        ),
    )
    v2 = CohortV2(manifest=manifest, candidates=(c1, c2))
    placement_cohort = cohort_v2_to_placement_cohort(v2, cycle=2025)
    assert placement_cohort.demographic_source == "tuik_population"
    assert len(placement_cohort.candidates) == 2
    assert placement_cohort.candidates[0].scores["SÖZ"] == 348.0
    assert placement_cohort.candidates[0].ranks["SAY"] == 18000
    assert placement_cohort.candidates[0].field_provenance["diploma_eligible"] == Evidence.ASSUMED
    assert placement_cohort.candidates[0].field_provenance["need_aid_grant"] == Evidence.ASSUMED
    assert placement_cohort.candidates[1].field_provenance["diploma_eligible"] == Evidence.DIRECT_SOURCE
    assert "diploma_eligible" in placement_cohort.field_provenance["candidate_v2_bridge"]["assumed_defaults_applied"]

    prefs = {
        cid: PreferenceList(
            cohort_id="v2-bridge-test",
            candidate_id=cid,
            snapshot_id="snap-test",
            decision_cycle=2025,
            method="utility",
            method_version="1.0",
            configuration_ref="cfg-1",
            status="generated",
            choices=(PreferenceChoice(program_code="PRG_SAY_1", position=1),),
        )
        for cid in ("C2_001", "C2_002")
    }
    placement_with_prefs = cohort_v2_to_placement_cohort(v2, prefs, cycle=2025)
    # Feed bridged cohort directly into central placement
    res = run_placement(
        candidates=placement_with_prefs.candidates,
        programs=[
            ProgramOffering(
                program_id="PRG_SAY_1",
                university_id="UNI_1",
                university_name="Ankara Test",
                university_type="state",
                province_code="06",
                department_name="Computer Engineering",
                degree_level="bachelor",
                score_type="SAY",
                capacity=1,
            )
        ],
        ruleset=PlacementRuleset(),
        seed=42,
    )
    assert res.aggregate_metrics["placed_count"] == 1
    placed = [co for co in res.candidate_outcomes if co.assigned_program_id == "PRG_SAY_1"]
    assert [co.candidate_id for co in placed] == ["C2_001"]

    # Strict mode still raises ValueError when PreferenceList is absent
    with pytest.raises(ValueError, match="strict Candidate v2 bridge"):
        cohort_v2_to_placement_cohort(v2, cycle=2025, strict=True)


def test_scenario_filters_sex_marital_education_enforced_in_plan(national_client, population_id: str) -> None:
    scenario = ScenarioConfig(
        scenario_id="filter_enforcement_test",
        name="Demographic Filter Enforcement Test",
        description="Hypothetical policy intervention to verify sex, marital status, and education filters.",
        version="1.0.0",
        metadata=ScenarioMetadata(author="tester", hypothetical=True),
        location=ScenarioLocation(province_code="06", province_name="Ankara"),
        policy=PolicyConfig(
            category="social_policy",
            type="subsidy",
            parameters=PolicyParameters(policy_summary="Test demographic filters."),
        ),
        target_population=PopulationFilterConfig(
            province_codes=["06"],
            minimum_age=18,
            sexes=["female"],
            marital_statuses=["single"],
            education_levels=["upper_secondary"],
            required_attributes=["age", "province_code", "sex", "marital_status", "education_level"],
        ),
        questions=[
            QuestionConfig(
                id="q1",
                text="Support this measure?",
                options=[QuestionOption(id="yes", label="Yes"), QuestionOption(id="no", label="No")],
            )
        ],
    )
    defn = scenario_to_experiment_definition(scenario, cohort_id="cht_placeholder")
    assert defn["scenario_ref"]["unenforced_filters"] == []
    assert defn["scenario_ref"]["sexes"] == ["female"]
    assert defn["scenario_ref"]["marital_statuses"] == ["single"]
    assert defn["scenario_ref"]["education_levels"] == ["upper_secondary"]

    ref = ScenarioReference.model_validate(defn["scenario_ref"])
    assert scenario_scope_issues(ref, {"province_code": "06", "age": 22, "sex": "female", "marital_status": "single", "education_level": "upper_secondary"}) == []
    issues = scenario_scope_issues(ref, {"province_code": "06", "age": 22, "sex": "male", "marital_status": "married", "education_level": "primary"})
    assert set(issues) == {"sex_outside_scope", "marital_status_outside_scope", "education_level_outside_scope"}

    # Unfiltered adult cohort in province 06 contains mixed sex/marital/education -> plan must block
    cohort_res = national_client.post(
        "/api/v2/cohorts",
        json={"population_id": population_id, "name": "ank_mixed", "filters": {"province_codes": ["06"], "age_min": 18}},
    )
    assert cohort_res.status_code == 201, cohort_res.text
    cohort_id = cohort_res.json()["cohort_id"]

    defn["cohort"]["cohort_id"] = cohort_id
    defn["cohort"]["sample_size"] = 25
    exp_res = national_client.post("/api/v2/experiments", json=defn)
    assert exp_res.status_code == 201, exp_res.text
    exp_id = exp_res.json()["experiment_id"]

    plan_res = national_client.post(f"/api/v2/experiments/{exp_id}/plan")
    assert plan_res.status_code == 201, plan_res.text
    blocker_codes = {b["code"] for b in plan_res.json()["blockers"]}
    assert "scenario_filters_unenforced" not in blocker_codes
    assert blocker_codes & {"scenario_sex_mismatch", "scenario_marital_status_mismatch", "scenario_education_level_mismatch"}


def test_aggregate_quality_audit_confidence_flags_and_k5_bundle() -> None:
    members = {}
    finals = []
    # Group A: 12 personas (>=10 min_group, <15 min_adequate -> not suppressed, LOW_CONFIDENCE)
    # Group B: 20 personas (>=15 -> ADEQUATE)
    for i in range(12):
        sid = f"A_{i:02d}"
        members[sid] = {"sex": "female", "analysis_weight": 100.0}
        finals.append({"synthetic_id": sid, "status": "ok", "choice": "opt_a"})
    for i in range(20):
        sid = f"B_{i:02d}"
        members[sid] = {"sex": "male", "analysis_weight": 100.0}
        finals.append({"synthetic_id": sid, "status": "ok", "choice": "opt_b"})
    # 2 failed rows to verify completion rate
    finals.append({"synthetic_id": "A_00", "status": "failed", "choice": None})
    finals.append({"synthetic_id": "B_00", "status": "failed", "choice": None})

    res = aggregate(
        finals,
        members,
        ["opt_a", "opt_b"],
        repetitions=1,
        group_by=["sex"],
        min_group=10,
        scenario_id="transport_fare_001",
    )
    assert res["overall"]["confidence_flag"] == "ADEQUATE"
    sex_groups = {g["value"]: g for g in res["by"]["sex"]["groups"]}
    assert sex_groups["female"]["suppressed"] is False
    assert sex_groups["female"]["confidence_flag"] == "LOW_CONFIDENCE"
    assert sex_groups["male"]["confidence_flag"] == "ADEQUATE"

    qa = res["quality_audit"]
    assert qa["valid_responses"] == 32
    assert qa["failed_responses"] == 2
    assert abs(qa["completion_rate"] - (32 / 34)) < 1e-5
    assert qa["low_confidence_subgroup_count"] == 1
    assert qa["k5_benchmark_status"]["bundle_id"] == "ankara_transit_fare_increase_20pct_bundle"
    assert qa["k5_benchmark_status"]["scenario_id"] == "transport_fare_001"
