"""Unit tests for empirical data loaders, KVKK Art. 6 guards, ÖSYM 2026 Madde 3.2 placement rules,
PPI survey calibration, multi-wave corpus splitting, and prompt confidence assessment.

All fixtures are constructed cleanly inside ``tmp_path`` so CI stays independent of
git-ignored files under ``data/empirical_data/``.
"""

from __future__ import annotations

import csv
import hashlib
from pathlib import Path

import pytest

from scenarios.compiler import compile_scenario_from_prompt
from scenarios.placement.engine import run_placement
from scenarios.placement.models import CandidateRecord, PlacementRuleset, ProgramOffering
from societytwin.empirical.eurostudent_uci import load_eurostudent_topic, load_uci_gazi_evaluations
from societytwin.empirical.kvkk import assert_kvkk_safe_headers, verify_handover_checksums
from societytwin.empirical.microdata import load_ebrd_lits4_tr_personas, load_wvs_tr_personas
from societytwin.empirical.tuik_xls import (
    parse_tuik_he_program_table,
    parse_tuik_youth_genai_2025,
    parse_tuik_youth_satisfaction_series,
)
from societytwin.survey.empirical_eval import evaluate_microdata_with_ppi, evaluate_youth_satisfaction_benchmark
from societytwin.training.corpus import KVKKComplianceError, TemporalLeakageError
from societytwin.training.empirical_corpus import (
    build_empirical_human_corpus_split,
    build_mixed_turkish_empirical_bundles,
)
from societytwin.university.national_importer import COMMITTED_REGISTRY, NationalImportError
from societytwin.university.osym_2026_national import (
    build_osym_2026_program_offerings,
    import_osym_2026_to_sqlite,
)


def _write_csv(path: Path, rows: list[list[str]], *, delimiter: str = ",") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        csv.writer(fh, delimiter=delimiter).writerows(rows)
    return path


def test_kvkk_guards_and_checksum_manifest(tmp_path: Path) -> None:
    with pytest.raises(KVKKComplianceError, match="wvs_wave7_tr"):
        assert_kvkk_safe_headers(["D_INTERVIEW", "Q47", "Q260"], dataset_kind="wvs_wave7_tr")
    with pytest.raises(KVKKComplianceError, match="ebrd_lits4_tr"):
        assert_kvkk_safe_headers(["hhid", "q811_ethnic", "region"], dataset_kind="ebrd_lits4_tr")
    assert_kvkk_safe_headers(["hhid", "q1031", "region"], dataset_kind="ebrd_lits4_tr")

    f1 = tmp_path / "sample.csv"
    f1.write_text("a,b\n1,2\n", encoding="utf-8")
    digest = hashlib.sha256(f1.read_bytes()).hexdigest()
    (tmp_path / "SHA256SUMS.txt").write_text(f"{digest}  sample.csv\n", encoding="utf-8")
    res = verify_handover_checksums(tmp_path)
    assert res["passed"] is True and res["verified_count"] == 1


def test_tuik_xls_spacer_column_and_youth_hierarchical_parsers(tmp_path: Path) -> None:
    he_csv = _write_csv(
        tmp_path / "he_emp_02.csv",
        [
            ["Lisans mezunlarının bölümlere göre kayıtlı istihdam oranı, 2022-2025"],
            ["Registered employment rate"],
            ["", "", "", "", "", "", "", "(%)"],
            ["Bölüm Programme", "2022", "", "2023", "", "2024", "", "2025"],
            ["Toplam Total", "75.1", "", "75.6", "", "75.0", "", "73.9"],
            ["Tıp Medicine", "95.1", "", "95.3", "", "96.4", "", "95.5"],
            ["Küçük Program Small Program", ".", "", ".", "", ".", "", "."],
            ["TÜİK, 2025"],
        ],
    )
    recs = parse_tuik_he_program_table(he_csv)
    assert len(recs) == 3
    assert recs[1]["programme_tr"] == "Tıp"
    assert recs[1]["programme_tr_key"] == "tip"
    assert recs[1]["values_by_year"][2025] == pytest.approx(95.5)
    assert recs[2]["values_by_year"][2025] is None  # '.' suppression preserved as None

    y11_csv = _write_csv(
        tmp_path / "youth_11.csv",
        [
            ["Mutluluk"],
            ["Happiness"],
            ["[18+]"],
            ["", "", "", "", "", "(%)"],
            ["Mutluluk düzeyi Level of happiness", "2024", "2025"],
            ["Toplam-Total", "", ""],
            ["Mutlu-Happy", "50.0", "55.0"],
            ["Orta-Neutral", "35.0", "30.0"],
            ["Mutsuz-Unhappy", "15.0", "15.0"],
            ["18-24 yaş-age", "", ""],
            ["Mutlu-Happy", "52.0", "56.0"],
            ["Orta-Neutral", "36.0", "32.0"],
            ["Mutsuz-Unhappy", "12.0", "12.0"],
            ["TÜİK, İstatistiklerle Gençlik, 2025"],
        ],
    )
    y_rows = parse_tuik_youth_satisfaction_series(y11_csv)
    assert len(y_rows) == 6
    assert y_rows[0]["age_band"] == "18+"
    assert y_rows[3]["age_band"] == "18-24" and y_rows[3]["shares_by_year"][2025] == pytest.approx(0.56)

    bench = evaluate_youth_satisfaction_benchmark(
        y11_csv,
        {("total", "18-24"): [0.56, 0.32, 0.12]},
        year=2025,
    )
    assert bench["cells_evaluated"] == 1
    assert bench["mean_tvd"] == pytest.approx(0.0)

    y18_csv = _write_csv(
        tmp_path / "youth_18.csv",
        [
            ["Gen AI"],
            ["Gen AI"],
            ["(%)"],
            ["", "", "", "", "", "", "Yaş grubu"],
            ["", "", "", "", "", "", "16-24", "", "", "16-29"],
            ["", "", "Toplam Total", "Erkek Male", "Kadın Female", "", "Toplam Total", "Erkek Male", "Kadın Female", "Toplam Total"],
            ["Yapay zeka kullanan bireyler", "", "19.1", "19.4", "18.8", "", "39.4", "38.3", "40.5", "37.0"],
            ["Yapay zeka kullanma amacı(1)", "", "", "", "", "", "", "", "", ""],
            ["", "Örgün eğitim için For formal education", "31.4", "26.7", "36.6", "", "53.9", "47.6", "60.2", "44.0"],
            ["TÜİK, İstatistiklerle Gençlik, 2025"],
        ],
    )
    y18 = parse_tuik_youth_genai_2025(y18_csv)
    assert len(y18) == 2
    assert y18[0]["shares_by_age_sex"]["16-24"]["total"] == pytest.approx(0.394)
    assert y18[1]["section"] == "use_purpose"
    assert y18[1]["shares_by_age_sex"]["16-24"]["female"] == pytest.approx(0.602)


def test_wvs_ebrd_tr_empirical_ppi_and_corpus_split(tmp_path: Path) -> None:
    wvs_csv = _write_csv(
        tmp_path / "wvs.csv",
        [
            ["D_INTERVIEW", "N_REGION_WVS", "H_URBRURAL", "W_WEIGHT", "Q46", "Q49", "Q57", "Q260", "Q262", "Q273", "Q275", "Q279", "Q288"],
            ["7.92070001E8", "792109.0", "1.0", "1.0", "1.0", "8.0", "2.0", "2.0", "24.0", "6.0", "6.0", "6.0", "5.0"],
            ["7.92070002E8", "792101.0", "2.0", "1.0", "-2.0", "-1.0", "1.0", "1.0", "52.0", "1.0", "1.0", "1.0", "3.0"],
        ],
        delimiter=";",
    )
    ebrd_csv = _write_csv(
        tmp_path / "ebrd.csv",
        [
            ["hhid", "region", "urbanity", "weight_trt", "q1", "q1031", "q1051", "q107b", "q109b", "q701", "q225", "q237", "q401c"],
            ["135101001", "İstanbul", "Urban", "1.2", "3", "Female", "29", "Married", "Bachelor's degree or more", "Paid employee, full time", "15000", "6", "Agree"],
            ["135101002", "Batı Anadolu", "Rural", "0.8", "1", "Male", "68", "Widowed", "Primary education", "Not employed and not seeking employment (including retired)", "Don't know", "3", "Refused"],
        ],
    )
    wvs = load_wvs_tr_personas(wvs_csv)
    ebrd = load_ebrd_lits4_tr_personas(ebrd_csv)
    assert len(wvs) == 2 and wvs[0].cohort_type == "TR_EMPIRICAL"
    assert wvs[0].demographics.province_code == "06"
    assert wvs[1].demographics.province_code == "34"
    assert ebrd[0].demographics.province_code == "34"
    assert ebrd[1].demographics.province_code is None  # Batı Anadolu is multi-province NUTS-1
    assert ebrd[1].socioeconomics.household_income_try is None  # "Don't know" never imputed

    ppi_res = evaluate_microdata_with_ppi(
        wvs,
        {wvs[0].persona_id: 0.72, wvs[1].persona_id: 0.30},
        construct_id="wvs_q49_life_satisfied_ge7",
        synth_preds=[0.50] * 100,
    )
    assert ppi_res["valid_evaluated"] == 1
    assert ppi_res["missing_or_refused_count"] == 1
    assert ppi_res["non_response_rate"] == pytest.approx(0.5)
    assert ppi_res["ppi"]["n_synth"] == 100

    corpus = build_empirical_human_corpus_split(
        wvs_csv=wvs_csv,
        ebrd_csv=ebrd_csv,
        train_cutoff_year=2020,
        train_template_families=("structured_card_v1",),
        oot_template_families=("narrative_vignette_v2",),
    )
    assert corpus["summary"]["train_count"] == 2
    assert corpus["summary"]["train_abstention_count"] == 1
    assert corpus["summary"]["external_oot_count"] == 2
    assert corpus["summary"]["external_oot_abstention_count"] == 1

    with pytest.raises(TemporalLeakageError):
        build_empirical_human_corpus_split(wvs_csv=wvs_csv, train_cutoff_year=2017)


def test_eurostudent_uci_and_osym_2026_rules_plus_importer(tmp_path: Path) -> None:
    es_csv = _write_csv(
        tmp_path / "es_f.csv",
        [
            ["workbook", "sheet_name", "is_sample_size_sheet", "table_code", "table_title", "table_description", "fg_code", "focusgroup", "fgi_code", "focusgroup_item", "indicator_code", "indicator_sub", "indicator_item", "unit", "turkey_value"],
            ["F.xlsx", "costs_all_total", "false", "costs_all_total", "Total", "Desc", "all_students", "All students", "all", "All", "totalcosts", "mean", "Mean: Total costs", "NCU", "3000.0"],
        ],
    )
    es = load_eurostudent_topic(es_csv, inflation_factor_to_2026=5.0)
    assert es[0]["turkey_value_adjusted_2026"] == pytest.approx(15000.0)

    uci_csv = _write_csv(
        tmp_path / "uci.csv",
        [
            ["instr", "class", "nb.repeat", "attendance", "difficulty", "Q1"],
            ["1", "2", "1", "3", "4", "5"],
            ["2", "5", "2", "1", "2", "3"],
        ],
    )
    uci = load_uci_gazi_evaluations(uci_csv)
    assert uci["rows"] == 2 and uci["repeat_enrollment_share"] == pytest.approx(0.5)

    # ÖSYM 2026 YAML ruleset + Madde 3.2 tie break + okul_birincisi -> general overflow
    rs_yaml = tmp_path / "ruleset.yaml"
    rs_yaml.write_text(
        """
placement_ruleset:
  ruleset_id: "osym_test_2026"
  rule_fidelity: "hypothetical_simplified"
  osym_verified: false
  require_tyt_for_bachelor: true
  special_quotas_enabled: true
  special_quota_priority_order: ["okul_birincisi", "women_34_plus", "sehit_gazi"]
  tie_break_policy:
    use_raw_score: true
    use_obp: true
    prefer_earlier_choice: true
    age_tie_rule: "younger_first"
""",
        encoding="utf-8",
    )
    rs = PlacementRuleset.from_osym_yaml(rs_yaml)
    assert rs.tie_break_policy.tie_order == "osym_madde_3_2"

    progs = [
        ProgramOffering(program_id="OTHER", university_id="U1", university_name="Uni", university_type="state", province_code="06", department_name="Other", score_type="EA", capacity=1),
        ProgramOffering(program_id="TARGET", university_id="U1", university_name="Uni", university_type="state", province_code="06", department_name="Law", score_type="EA", capacity=1, special_quotas={"okul_birincisi": 1, "women_34_plus": 1}),
    ]
    cands = [
        CandidateRecord(candidate_id="C_OTHER_TOP", scores={"EA": 500.0, "TYT": 400.0}, ranks={"EA": 1}, preferences=["OTHER"]),
        CandidateRecord(candidate_id="C_GEN_SEAT1", scores={"EA": 450.0, "TYT": 360.0}, raw_scores={"EA": 400.0}, obp_contribution=50.0, ranks={"EA": 5}, preferences=["TARGET"]),
        CandidateRecord(candidate_id="HIGH_OBP_SECOND", scores={"EA": 420.0, "TYT": 350.0}, raw_scores={"EA": 370.0}, obp_contribution=50.0, ranks={"EA": 10}, preferences=["OTHER", "TARGET"]),
        CandidateRecord(candidate_id="LOW_OBP_FIRST", scores={"EA": 420.0, "TYT": 350.0}, raw_scores={"EA": 370.0}, obp_contribution=45.0, ranks={"EA": 10}, preferences=["TARGET"]),
    ]
    res = run_placement(cands, progs, ruleset=rs)
    assert any(e.program_id == "TARGET" and e.admitted_candidate_id == "LOW_OBP_FIRST" and e.deciding_criterion == "preference_rank" for e in res.tie_break_events)
    target_out = next(o for o in res.program_outcomes if o.program_id == "TARGET")
    # Unfilled okul_birincisi seat overflows to general (cap 1 -> 2), while women_34_plus stays reserved (1)
    assert target_out.effective_capacity == 2
    assert target_out.filled == 2
    assert target_out.special_quota_capacities == {"okul_birincisi": 0, "women_34_plus": 1}

    # ÖSYM 2026 national Tablo-3/4 parser + SQLite importer
    hdr = [
        "program_kodu", "universite_turu", "universite_adi", "fakulte_yuksekokul_adi", "program_adi", "puan_turu",
        "genel_kontenjan", "genel_yerlesen", "genel_en_kucuk_puan", "genel_en_buyuk_puan",
        "okul_birincisi_kontenjan", "okul_birincisi_yerlesen", "okul_birincisi_en_kucuk_puan", "okul_birincisi_en_buyuk_puan",
        "kadin_34_ustu_kontenjan", "kadin_34_ustu_yerlesen", "kadin_34_ustu_en_kucuk_puan", "kadin_34_ustu_en_buyuk_puan",
        "sehit_gazi_kontenjan", "sehit_gazi_yerlesen", "sehit_gazi_en_kucuk_puan", "sehit_gazi_en_buyuk_puan",
    ]
    t3 = _write_csv(tmp_path / "tablo3.csv", [hdr, ["200150001", "VAKIF", "DENEME ÜNİVERSİTESİ (ANKARA)", "MYO", "Aşçılık (%50 İndirimli)", "TYT", "30", "30", "250.5", "330.2", "--", "--", "--", "--", "--", "--", "--", "--", "1", "0", "--", "--"]])
    t4 = _write_csv(tmp_path / "tablo4.csv", [hdr, ["106510090", "DEVLET", "ÖRNEK ÜNİVERSİTESİ (İSTANBUL)", "TIP FAKÜLTESİ", "Tıp", "SAY", "50", "50", "510.1", "540.9", "2", "2", "505.0", "509.0", "--", "--", "--", "--", "--", "--", "--", "--"]])
    offerings = build_osym_2026_program_offerings(tablo3_csv=t3, tablo4_csv=t4)
    assert len(offerings) == 2
    assert offerings[0].degree_level == "associate" and offerings[0].province_code == "06"
    assert offerings[1].baraj_group == "medicine" and offerings[1].province_code == "34"

    with pytest.raises(NationalImportError):
        import_osym_2026_to_sqlite(tablo3_csv=t3, tablo4_csv=t4, database_path=COMMITTED_REGISTRY)

    imp = import_osym_2026_to_sqlite(tablo3_csv=t3, tablo4_csv=t4, database_path=tmp_path / "nat2026.sqlite3")
    assert imp["total_programs"] == 2 and imp["tablo3_associate_rows"] == 1 and imp["tablo4_bachelor_rows"] == 1


def test_compiler_attaches_epistemic_confidence_assessment() -> None:
    s_bus = compile_scenario_from_prompt("What happens in Ankara if EGO bus fares rise 25%?", force_heuristic=True)
    c_bus = s_bus.policy.parameters.custom_details["confidence_assessment"]
    assert c_bus["confidence_tier"] == "LOW"
    assert c_bus["ground_truth_status"] == "uncalibrated_policy_shock_exploratory"

    s_uni = compile_scenario_from_prompt("Simulate ÖSYM TYt/SAY cutoffs if CS seat quota rises 15%.", force_heuristic=True)
    c_uni = s_uni.policy.parameters.custom_details["confidence_assessment"]
    assert c_uni["confidence_tier"] == "MEDIUM"

    s_wb = compile_scenario_from_prompt("Compare youth happiness and life satisfaction across Ankara.", force_heuristic=True)
    c_wb = s_wb.policy.parameters.custom_details["confidence_assessment"]
    assert c_wb["confidence_tier"] == "MEDIUM"
    assert "wvs_wave7_tr_2018" in c_wb["calibrated_datasets"]


def test_mixed_corpus_aggregate_confidence_and_validation_bundle_endpoint(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from societytwin.api.app import create_app
    from societytwin.national.results import aggregate

    wvs_csv = _write_csv(
        tmp_path / "wvs.csv",
        [
            ["D_INTERVIEW", "N_REGION_WVS", "H_URBRURAL", "W_WEIGHT", "Q46", "Q49", "Q57", "Q260", "Q262", "Q273", "Q275", "Q279", "Q288"],
            ["7.92070001E8", "792109.0", "1.0", "1.0", "1.0", "8.0", "2.0", "2.0", "24.0", "6.0", "6.0", "6.0", "5.0"],
        ],
        delimiter=";",
    )
    ebrd_csv = _write_csv(
        tmp_path / "ebrd.csv",
        [
            ["hhid", "region", "urbanity", "weight_trt", "q1", "q1031", "q1051", "q107b", "q109b", "q701", "q225", "q237", "q401c"],
            ["135101001", "İstanbul", "Urban", "1.2", "3", "Female", "29", "Married", "Bachelor's degree or more", "Paid employee, full time", "15000", "6", "Agree"],
        ],
    )
    mixed = build_mixed_turkish_empirical_bundles(
        tuik_package_dir=None,
        wvs_csv=wvs_csv,
        ebrd_csv=ebrd_csv,
        cutoff_year=2024,
        wvs_limit=2,
        ebrd_oot_limit=2,
        train_template_families=("structured_card_v1",),
    )
    assert mixed["train_bundle"].summary["empirical_wvs_added"] == 1
    # Expanded across both OUT_OF_TEMPLATE_FAMILIES ("narrative_vignette_v2", "bullet_policy_brief_v3")
    assert mixed["external_oot_bundle"].summary["total_records"] == 2

    # Aggregate results carry epistemic_confidence cleanly
    agg = aggregate(
        [{"synthetic_id": "p1", "choice": "maintain_usage", "status": "ok"}],
        {"p1": {"synthetic_id": "p1", "analysis_weight": 1.0, "province_code": "06"}},
        ["maintain_usage", "reduce_optional_trips"],
        repetitions=1,
        scenario_id="transport_fare_001",
    )
    assert agg["quality_audit"]["epistemic_confidence"]["confidence_tier"] == "LOW"

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        r = client.get("/api/v2/validation/empirical-bundle")
        assert r.status_code == 200
        assert "status" in r.json()


def test_counterfactual_transit_regimes_and_stratified_wvs_q49_sampling(tmp_path: Path) -> None:
    from societytwin.training.corpus import build_turkish_grounding_corpus

    bundle = build_turkish_grounding_corpus(
        tuik_package_dir=None,
        cutoff_year=2024,
        life_satisfaction_limit=12,
        transit_limit=36,
        university_limit=12,
        abstention_limit=12,
        seed=42,
        template_families=("structured_card_v1", "narrative_vignette_v2"),
    )
    transit_recs = [r for r in bundle.records if r.domain == "transit_fare_policy"]
    assert len(transit_recs) == 36
    # Spurious daily_errands shortcut fix: both maintain_usage (senior_law4736) and reduce_optional_trips (standard) appear on daily_errands
    assert any("daily_errands" in r.user_prompt or "daily errands" in r.user_prompt for r in transit_recs if r.target_choice == "reduce_optional_trips")
    assert any(r.target_choice == "switch_to_walking" for r in transit_recs)
    assert any("ABSTAIN" in r.option_ids and r.target_choice != "ABSTAIN" for r in transit_recs)

    # WVS Q46 + Q49 with stratified downsampling respects 5% refusal cap (avoids 25% ABSTAIN distortion)
    rows = [["D_INTERVIEW", "N_REGION_WVS", "H_URBRURAL", "W_WEIGHT", "Q46", "Q49", "Q57", "Q260", "Q262", "Q273", "Q275", "Q279", "Q288"]]
    for idx in range(25):
        q46 = "-2" if idx < 5 else ("1" if idx < 12 else ("3" if idx < 19 else "4"))
        q49 = "-1" if idx < 5 else ("9" if idx < 12 else ("5" if idx < 19 else "2"))
        rows.append([str(792000100 + idx), "792109.0", "1.0", "1.0", q46, q49, "2.0", "2.0", str(20 + idx), "6.0", "6.0", "6.0", "5.0"])
    wvs_csv = _write_csv(tmp_path / "wvs_balanced.csv", rows, delimiter=";")

    split = build_empirical_human_corpus_split(
        wvs_csv=wvs_csv,
        train_cutoff_year=2020,
        max_train_records=20,
        train_template_families=("structured_card_v1",),
        wvs_items=("q46", "q49"),
        stratify_by_choice=True,
    )
    choices = {r.target_choice for r in split["train_records"]}
    assert {"happy", "neutral", "unhappy", "agree", "neither", "disagree"}.issubset(choices)
    # 5% of 20 == 1 natural survey refusal record instead of flooding complete profiles with ABSTAIN
    assert split["summary"]["train_abstention_count"] <= 2


def test_distance_aware_rule_baseline_and_ex_ante_macro_context(tmp_path: Path) -> None:
    from societytwin.agents.baselines import predict_rule_based_choice
    from societytwin.training.empirical_corpus import _load_tuik_macro_context_by_year

    opts = ["maintain_usage", "reduce_optional_trips", "switch_to_walking", "switch_to_private_car_or_taxi"]
    # Short urban hop walks under 35% shock; 9 km urban trip curtails optional trips instead of walking
    short_trip = {"age": 30, "labour_status": "employed", "income_quintile": 1, "car_ownership": False, "urbanicity": "centre", "trip_distance_km": 1.5}
    long_trip = {**short_trip, "trip_distance_km": 9.0}
    assert predict_rule_based_choice(short_trip, opts, tariff_change_pct=35.0)["choice"] == "switch_to_walking"
    assert predict_rule_based_choice(long_trip, opts, tariff_change_pct=35.0)["choice"] == "reduce_optional_trips"

    # Macro context helper extracts strictly year-scoped TÜİK GDP/unemployment lines
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    _write_csv(
        pkg / "gdp_and_economy_by_sector.csv",
        [
            ["province_code", "province_name", "year", "indicator", "value"],
            ["06", "Ankara", "2018", "gdp_per_capita_try", "40000"],
            ["06", "Ankara", "2018", "gdp_per_capita_usd", "8000"],
            ["06", "Ankara", "2023", "gdp_per_capita_try", "240000"],
            ["06", "Ankara", "2023", "gdp_per_capita_usd", "10000"],
        ],
    )
    _write_csv(
        pkg / "labor_force_indicators.csv",
        [
            ["province_code", "province_name", "year", "indicator", "value"],
            ["06", "Ankara", "2023", "unemployment_rate", "9.5"],
        ],
    )
    macro = _load_tuik_macro_context_by_year(pkg)
    assert "SurveyYear=2018" in macro[2018] and "2023" not in macro[2018]
    assert "nominal_TRY_index_vs_2018=6.00x" in macro[2023] and "national_mean_unemployment=9.50%" in macro[2023]

