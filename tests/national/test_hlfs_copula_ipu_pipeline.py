"""Regression and statistical validation tests for HLFS labour IPF, Socioeconomic Copula, and IPU Household Linkage.

Covers all 5 audited defects and validation requirements:
1. `labour_status` synthesized via 4-way Eurostat/TÜİK HLFS IPF (never None when v2 age_seeds active).
2. Working-age adults (26–64) in `socioeconomic.py` never collapse to 100% `not_in_labour_force` (both when
   `labour_status` is present on the record and via the defensive provincial HLFS conditional fallback when None).
3. Conditional Gaussian Copula socioeconomic enrichment reproduces positive education/employment -> income gradients
   and empirical Turkish Spearman rank correlations while preserving provincial SES margins.
4. Iterative Proportional Updating (IPU) household-person linkage matches provincial household composition and size
   distributions while enforcing 0 minors living alone, 0 spousal age-gap (>25y) anomalies, 0 parent-child age-gap
   (<15y) anomalies, and 0 structural zero violations.
5. Held-out 2025 official Eurostat/TÜİK joint distributions (3-way and 4-way TVDs) and K4 joint dependency checks.
"""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
import json
import math
from pathlib import Path

import pytest

from societytwin.config import REPO_ROOT_DEFAULT, load_settings
from societytwin.empirical.copula_calibration import (
    conditional_copula_quintile_probs,
    fit_socioeconomic_joint_copula,
)
from societytwin.enrichment.socioeconomic import (
    conditional_labour_probabilities,
    enrich_population_socioeconomic,
    enrich_resident_socioeconomic,
)
from societytwin.households.linked_synthesis import synthesize_linked_households
from societytwin.national import age_seeds
from societytwin.national.controls import ContextRow, ControlStore, read_store
from societytwin.national.generator import GenerationConfig, generate
from societytwin.national.personas import build_persona, matraix_persona
from societytwin.national.validation import validate, validate_socioeconomic_and_household_joints
from societytwin.national.vocab import NOT_APPLICABLE, Evidence, ValueStatus
from societytwin.validation.dependencies import validate_dependencies


def _jsonstat(dims: dict[str, list[str]], values: dict[tuple, float]) -> dict:
    ids = list(dims)
    sizes = [len(v) for v in dims.values()]
    index = {d: {c: i for i, c in enumerate(cs)} for d, cs in dims.items()}
    out = {}
    for key, v in values.items():
        flat = 0
        for d, k in zip(ids, key):
            flat = flat * len(dims[d]) + index[d][k]
        out[str(flat)] = v
    return {
        "id": ids,
        "size": sizes,
        "value": out,
        "updated": "2026-12-10",
        "label": "artificial_hlfs",
        "dimension": {d: {"category": {"index": index[d]}} for d in ids},
    }


@pytest.fixture
def artificial_v2_seeds(tmp_path: Path) -> age_seeds.AgeSeeds:
    """Build an offline artificial v2 seed containing marital, education, and 4-way HLFS labour tables."""
    ages = [f"Y{a}" for a in range(15, 100)] + ["Y_OPEN"]
    years = ["2023", "2025"]
    mar = {}
    for t in years:
        for s in ("M", "F"):
            for a_code in ages:
                age_num = 90 if a_code == "Y_OPEN" else int(a_code[1:])
                p_mar = 0.01 if age_num < 20 else (0.12 if age_num < 25 else 0.70)
                if t == "2025":
                    p_mar = 0.99  # sentinel to verify strict 2023 calibration-only discipline
                mar[("A", "NR", s, a_code, "SIN", "TR", t)] = (1.0 - p_mar) * 100.0
                mar[("A", "NR", s, a_code, "MAR", "TR", t)] = p_mar * 100.0
                mar[("A", "NR", s, a_code, "DIV", "TR", t)] = 0.0
                mar[("A", "NR", s, a_code, "WID", "TR", t)] = 0.0
    demo = _jsonstat(
        {"freq": ["A"], "unit": ["NR"], "sex": ["M", "F"], "age": ages, "marsta": ["SIN", "MAR", "DIV", "WID"], "geo": ["TR"], "time": years},
        mar,
    )

    bands = [f"Y{b}" for b in age_seeds.LFS_BANDS] + ["Y50-74"]
    pgaed, egaed, agaed = {}, {}, {}
    for t in years:
        for s in ("M", "F"):
            for b in bands:
                for g in age_seeds.ISCED_GROUPS:
                    pop_val = 500.0 if b == "Y50-74" else 100.0
                    emp_share = (0.85 if g == "ED5-8" else (0.72 if g == "ED3_4" else 0.58)) if s == "M" else (0.66 if g == "ED5-8" else (0.38 if g == "ED3_4" else 0.28))
                    if b in ("Y15-19", "Y65-69", "Y50-74"):
                        emp_share *= 0.35
                    if t == "2025":
                        emp_share = 0.05  # sentinel to verify 2025 is never leaked into 2023 seed
                    act_share = min(0.96, emp_share + 0.06)
                    pgaed[("A", "THS_PER", s, b, g, "TR", t)] = pop_val
                    egaed[("A", "THS_PER", s, b, g, "TR", t)] = pop_val * emp_share
                    agaed[("A", "THS_PER", s, b, g, "TR", t)] = pop_val * act_share

    ed_dims = {
        "freq": ["A"],
        "unit": ["THS_PER"],
        "sex": ["M", "F"],
        "age": bands,
        "isced11": list(age_seeds.ISCED_GROUPS),
        "geo": ["TR"],
        "time": years,
    }
    pgaed_doc = _jsonstat(ed_dims, pgaed)
    egaed_doc = _jsonstat(ed_dims, egaed)
    agaed_doc = _jsonstat(ed_dims, agaed)

    ws_ages = [f"Y{b}" for b in age_seeds.LFS_BANDS] + ["Y70-74", "Y_GE75"]
    pganws = {}
    for t in years:
        for s in ("M", "F"):
            for b in ws_ages:
                emp = 8.0 if b == "Y_GE75" else (18.0 if b == "Y70-74" else (68.0 if s == "M" else 34.0))
                une = 0.5 if b in ("Y70-74", "Y_GE75") else 5.0
                ina = 100.0 - emp - une
                pganws[("A", "THS_PER", s, "TOTAL", b, "POP", "TR", t)] = 100.0
                pganws[("A", "THS_PER", s, "TOTAL", b, "EMP", "TR", t)] = emp
                pganws[("A", "THS_PER", s, "TOTAL", b, "UNE", "TR", t)] = une
                pganws[("A", "THS_PER", s, "TOTAL", b, "INAC", "TR", t)] = ina
    pganws_doc = _jsonstat(
        {
            "freq": ["A"],
            "unit": ["THS_PER"],
            "sex": ["M", "F"],
            "citizen": ["TOTAL"],
            "age": ws_ages,
            "wstatus": ["POP", "EMP", "UNE", "INAC"],
            "geo": ["TR"],
            "time": years,
        },
        pganws,
    )

    raw = tmp_path / "eurostat"
    raw.mkdir()
    (raw / "demo_pjanmarsta_TR.json").write_text(json.dumps(demo), encoding="utf-8")
    (raw / "lfsa_pgaed_TR.json").write_text(json.dumps(pgaed_doc), encoding="utf-8")
    (raw / "lfsa_egaed_TR.json").write_text(json.dumps(egaed_doc), encoding="utf-8")
    (raw / "lfsa_agaed_TR.json").write_text(json.dumps(agaed_doc), encoding="utf-8")
    (raw / "lfsa_pganws_TR.json").write_text(json.dumps(pganws_doc), encoding="utf-8")

    seed_out = tmp_path / "v2_seed.json"
    built = age_seeds.build(raw, seed_out, calibration_year=2023)
    assert built["seed_version"] == age_seeds.SEED_VERSION_V2
    assert built["includes_labour_status"] is True
    loaded = age_seeds.load(seed_out)
    assert loaded is not None
    return loaded


def _augment_store_with_hlfs_and_household_context(base_store: ControlStore) -> ControlStore:
    """Attach realistic HLFS and household context rows to the 3-province artificial ControlStore."""
    extra_ctx: list[ContextRow] = list(base_store.context)
    for code, emp_r, unemp_r, lfpr_r, avg_hh in (
        ("01", 47.5, 10.2, 52.9, 3.35),
        ("06", 49.34, 8.48, 53.91, 2.8636),
        ("69", 46.0, 7.5, 49.7, 3.10),
    ):
        extra_ctx.extend([
            ContextRow("labor_force_indicators_employment_rate", "economy", "Employment rate", "İstihdam oranı",
                       "province", code, 2025, emp_r, ValueStatus.OBSERVED, "percent", "tuik_pkg:labor_force_indicators", "test"),
            ContextRow("labor_force_indicators_unemployment_rate", "economy", "Unemployment rate", "İşsizlik oranı",
                       "province", code, 2025, unemp_r, ValueStatus.OBSERVED, "percent", "tuik_pkg:labor_force_indicators", "test"),
            ContextRow("labor_force_indicators_labor_force_participation_rate", "economy", "LFPR", "İKO",
                       "province", code, 2025, lfpr_r, ValueStatus.OBSERVED, "percent", "tuik_pkg:labor_force_indicators", "test"),
            ContextRow("households_size_and_types_average_household_size", "households", "Avg HH size", "Ort HH",
                       "province", code, 2025, avg_hh, ValueStatus.OBSERVED, "persons", "tuik_pkg:households_size_and_types", "test"),
            ContextRow("households_size_and_types_households_total", "households", "Total HH", "Toplam HH",
                       "province", code, 2025, 100000.0, ValueStatus.OBSERVED, "household", "tuik_pkg:households_size_and_types", "test"),
            ContextRow("households_size_and_types_households_one_person", "households", "1p HH", "Tek",
                       "province", code, 2025, 20150.0, ValueStatus.OBSERVED, "household", "tuik_pkg:households_size_and_types", "test"),
            ContextRow("households_size_and_types_households_nuclear_couple_only", "households", "Couple HH", "Eşler",
                       "province", code, 2025, 14710.0, ValueStatus.OBSERVED, "household", "tuik_pkg:households_size_and_types", "test"),
            ContextRow("households_size_and_types_households_nuclear_couple_with_children", "households", "Couple+kids", "Çocuklu",
                       "province", code, 2025, 39510.0, ValueStatus.OBSERVED, "household", "tuik_pkg:households_size_and_types", "test"),
            ContextRow("households_size_and_types_households_nuclear_lone_parent", "households", "Lone parent", "Tek ebeveyn",
                       "province", code, 2025, 11820.0, ValueStatus.OBSERVED, "household", "tuik_pkg:households_size_and_types", "test"),
            ContextRow("households_size_and_types_households_extended_family", "households", "Extended", "Geniş",
                       "province", code, 2025, 10340.0, ValueStatus.OBSERVED, "household", "tuik_pkg:households_size_and_types", "test"),
            ContextRow("households_size_and_types_households_multi_person_no_family", "households", "Non-family", "Çekirdeksiz",
                       "province", code, 2025, 3470.0, ValueStatus.OBSERVED, "household", "tuik_pkg:households_size_and_types", "test"),
        ])
    extra_sources = list(base_store.sources) + [
        {"source_id": "tuik_pkg:labor_force_indicators", "title_en": "HLFS indicators", "status": "used"},
        {"source_id": "tuik_pkg:households_size_and_types", "title_en": "Household types", "status": "used"},
    ]
    return ControlStore(base_store.tables, base_store.rows, extra_ctx, extra_sources, base_store.built_at,
                        base_store.inputs, base_store.warnings, base_store.fingerprint, base_store.audits)


def test_hlfs_v2_seed_strict_2023_calibration_and_education_gradient(artificial_v2_seeds: age_seeds.AgeSeeds) -> None:
    assert artificial_v2_seeds.supports("labour_status") is True
    f_high = artificial_v2_seeds.labour_row("female", 35, "higher_education")
    f_low = artificial_v2_seeds.labour_row("female", 35, "primary")
    assert f_high is not None and f_low is not None
    # Higher education female employment strictly exceeds primary education, and 2025 sentinel (0.05) was NOT leaked
    assert f_high[0] > 0.60 and f_low[0] < 0.35
    assert f_high[0] > f_low[0]
    # 75+ uses directly observed Y_GE75 (8.0%) rather than 35-39 working-age rate
    m_78 = artificial_v2_seeds.row("labour_status", "male", 78, age_seeds.LABOUR_CODES)
    assert m_78 is not None and m_78[0] == pytest.approx(0.08, abs=1e-4)
    assert artificial_v2_seeds.labour_row("male", 12, "primary") is None


def test_generator_v2_populates_labour_and_ipu_households_deterministically(
    store: ControlStore,
    artificial_v2_seeds: age_seeds.AgeSeeds,
) -> None:
    aug_store = _augment_store_with_hlfs_and_household_context(store)
    p1 = generate(aug_store, GenerationConfig(synthetic_size=3000, seed=42), age_seeds=artificial_v2_seeds)
    p2 = generate(aug_store, GenerationConfig(synthetic_size=3000, seed=42), age_seeds=artificial_v2_seeds)
    p_other = generate(aug_store, GenerationConfig(synthetic_size=3000, seed=99), age_seeds=artificial_v2_seeds)

    assert p1.manifest["content_sha256"] == p2.manifest["content_sha256"]
    assert p1.manifest["content_sha256"] != p_other.manifest["content_sha256"]
    assert p1.manifest["generator_version"].endswith("+national-age-seeds-2")

    cols = p1.columns
    assert all(x is not None for x in cols["labour_status"])
    assert all(x is not None for x in cols["household_type"])
    assert all(x is not None for x in cols["household_size_class"])

    # Children < 15 have labour_status == not_applicable, and NEVER live in one_person / size '1' households
    for age, ls, ht, hsz in zip(cols["age"], cols["labour_status"], cols["household_type"], cols["household_size_class"]):
        assert (ls == NOT_APPLICABLE) == (age < 15)
        if age < 18:
            assert ht != "one_person" and hsz != "1"
        if ht == "one_person":
            assert hsz == "1"
        elif ht == "extended_family":
            assert hsz not in ("1", "2")
        else:
            assert hsz != "1"

    # Source-fit and hard constraints pass with 0 violations
    rep = validate(cols, p1.manifest, aug_store)
    assert rep["constraint_violations"] == 0

    # Provenance distinguishes DIRECT_SOURCE, ASSUMED, MARGINAL_INFERENCE, REGIONAL_SURVEY_INFERENCE, and UNAVAILABLE
    ank_fields = p1.profiles["prov-06"]["fields"]
    assert ank_fields["age_group"]["evidence"] == Evidence.DIRECT_SOURCE
    assert ank_fields["age"]["evidence"] == Evidence.ASSUMED
    assert ank_fields["marital_status"]["evidence"] == Evidence.MARGINAL_INFERENCE
    assert ank_fields["labour_status"]["evidence"] == Evidence.REGIONAL_SURVEY_INFERENCE
    assert ank_fields["household_type"]["evidence"] == Evidence.REGIONAL_SURVEY_INFERENCE
    assert ank_fields["household_size_class"]["evidence"] == Evidence.REGIONAL_SURVEY_INFERENCE
    # Bayburt (69) in artificial store has 2026-only education -> remains explicitly UNAVAILABLE, never fabricated!
    assert p1.profiles["prov-69"]["fields"]["education_level"]["evidence"] == Evidence.UNAVAILABLE

    # Persona builder and MatrAIx crosswalk project the new attributes cleanly without error
    adult_idx = next(i for i, a in enumerate(cols["age"]) if a >= 28 and cols["province_code"][i] == "06")
    rec = {k: cols[k][adult_idx] for k in cols}
    persona = build_persona(rec, p1.manifest)
    assert "labour_status" in persona["model_visible"]
    assert "household_type" in persona["model_visible"]
    assert "household_size_class" in persona["model_visible"]
    projected = matraix_persona(persona)
    assert "dst_labour_status" in projected["dimensions"]
    assert "dst_household_type" in projected["dimensions"]
    assert "dst_household_size_class" in projected["dimensions"]


def test_working_age_26_64_employment_not_misclassified_regression() -> None:
    """Direct regression test for Defects 1 & 2: working-age adults (26–64) with labour_status=None."""
    prov_stats = {
        "province_code": "06",
        "employment_rate_pct": 49.34,
        "unemployment_rate_pct": 8.48,
        "labor_force_participation_rate_pct": 53.91,
        "quintile_shares": (0.14, 0.19, 0.23, 0.23, 0.21),
        "ses_average_score": 149.7,
        "gdp_per_capita_try": 520_000.0,
        "estimated_household_car_rate": 0.48,
    }
    raw_adults = [
        {
            "synthetic_id": f"REG-26-64-{i:04d}",
            "province_code": "06",
            "age": 26 + (i % 39),
            "sex": "male" if i % 2 == 0 else "female",
            "marital_status": "married" if i % 3 else "never_married",
            "education_level": ("higher_education" if i % 3 == 0 else ("upper_secondary" if i % 3 == 1 else "primary")),
            "labour_status": None,  # The exact pre-fix defect condition!
            "household_type": None,
            "household_size_class": None,
            "urbanicity": "province_district_centre",
        }
        for i in range(400)
    ]
    enriched = [enrich_resident_socioeconomic(r, prov_stats=prov_stats, seed=42) for r in raw_adults]
    statuses = Counter(r["occupation_or_student_status"] for r in enriched)

    # Before the fix, statuses["not_in_labour_force"] was 400/400 (100.0%) and employed was 0!
    assert statuses["employed"] > 180
    assert statuses["unemployed"] >= 8
    assert statuses["not_in_labour_force"] < 200
    assert all(r["labour_status"] in ("employed", "unemployed", "not_in_labour_force") for r in enriched)
    assert all(r["household_type"] in ("one_person", "nuclear_family", "extended_family", "non_family_multi_person") for r in enriched)
    assert all(r["enrichment_evidence"]["labour_status"] == Evidence.REGIONAL_SURVEY_INFERENCE for r in enriched)

    # Verify education & sex conditional employment odds follow HLFS structure
    p_emp_f_uni = conditional_labour_probabilities(age=34, sex="female", education_level="higher_education", prov_stats=prov_stats)[0]
    p_emp_f_pri = conditional_labour_probabilities(age=34, sex="female", education_level="primary", prov_stats=prov_stats)[0]
    assert p_emp_f_uni > p_emp_f_pri + 0.20


def test_conditional_gaussian_copula_socioeconomic_dependence() -> None:
    cop = fit_socioeconomic_joint_copula(str(REPO_ROOT_DEFAULT))
    assert cop["schema_version"] == "tr-socioeconomic-copula-2.0"
    assert cop["respondent_count"] >= 900

    shares = (0.20, 0.20, 0.20, 0.20, 0.20)
    p_high = conditional_copula_quintile_probs(
        age=38, education_level="doctorate", labour_status="employed", household_size=2, marginal_shares=shares
    )
    p_low = conditional_copula_quintile_probs(
        age=38, education_level="illiterate", labour_status="not_in_labour_force", household_size=6, marginal_shares=shares
    )
    assert math.isclose(sum(p_high), 1.0, rel_tol=1e-6)
    assert math.isclose(sum(p_low), 1.0, rel_tol=1e-6)
    # Expected quintile E[Q] strictly higher for employed doctorate holder than inactive low-education respondent
    eq_high = sum((i + 1) * p for i, p in enumerate(p_high))
    eq_low = sum((i + 1) * p for i, p in enumerate(p_low))
    assert eq_high > eq_low + 0.8


def test_ipu_household_linkage_consistency_and_kinship_invariants(
    store: ControlStore,
    artificial_v2_seeds: age_seeds.AgeSeeds,
) -> None:
    aug_store = _augment_store_with_hlfs_and_household_context(store)
    pop = generate(aug_store, GenerationConfig(synthetic_size=1200, seed=42, provinces=("06",)), age_seeds=artificial_v2_seeds)
    recs = [{k: pop.columns[k][i] for k in pop.columns} for i in range(1200)]

    synth = synthesize_linked_households(recs, seed=42)
    assert synth["total_residents"] == 1200
    assert synth["minors_living_alone"] == 0
    assert synth["spousal_age_gap_violations_over_25y"] == 0
    assert synth["parent_child_age_gap_violations_under_15y"] == 0

    all_member_ids = [m["synthetic_id"] for h in synth["households"] for m in h["members"]]
    assert len(all_member_ids) == 1200 and set(all_member_ids) == set(pop.columns["synthetic_id"])

    for h in synth["households"]:
        assert h["household_size"] == len(h["members"])
        assert h["household_weight"] > 0
        ct = h["canonical_household_type"]
        if ct == "one_person":
            assert h["household_size"] == 1
        elif ct == "extended_family":
            assert h["household_size"] >= 3
        else:
            assert h["household_size"] >= 2

    ipu_06 = synth["ipu_diagnostics"]["06"]
    assert ipu_06["household_type_tvd_weighted"] <= 0.02
    assert ipu_06["household_size_tvd_weighted"] <= 0.02
    assert ipu_06["person_age_sex_tvd_weighted"] <= 0.02


def test_real_81_province_heldout_2025_joints_and_k4_validation() -> None:
    """End-to-end held-out 2025 official Eurostat/TÜİK joint validation when local data is provisioned."""
    settings = load_settings()
    if not (settings.national_controls_dir / "manifest.json").is_file():
        pytest.skip("National control store not built on this machine")
    seeds = age_seeds.load(settings.age_seeds_path)
    if seeds is None or not seeds.supports("labour_status"):
        pytest.skip("v2 HLFS age seeds not built on this machine")

    store = read_store(settings.national_controls_dir)
    pop_tr = generate(store, GenerationConfig(reference_year=2025, synthetic_size=10_000, seed=42), age_seeds=seeds)
    assert pop_tr.manifest["scope"]["province_count"] == 81

    joint_rep = validate_socioeconomic_and_household_joints(pop_tr.columns, pop_tr.manifest, store=store, eval_year=2025)
    hj = joint_rep["heldout_eurostat_joints"]
    assert hj["marital_by_age_tvd"] is not None and hj["marital_by_age_tvd"] <= 0.03
    assert hj["labour_3way_age_sex_tvd"] is not None and hj["labour_3way_age_sex_tvd"] <= 0.035
    assert hj["labour_4way_age_sex_isced_tvd"] is not None and hj["labour_4way_age_sex_isced_tvd"] <= 0.045
    assert joint_rep["working_age_26_64_audit"]["misclassification_collapse_detected"] is False
    assert 0.50 <= joint_rep["working_age_26_64_audit"]["shares"]["employed"] <= 0.68
    assert joint_rep["socioeconomic_copula_audit"]["income_predictor_spearman_mae"] <= 0.045

    ipu_aud = joint_rep["ipu_household_consistency_audit"]
    assert ipu_aud["resident_roster_bijection"] is True
    assert ipu_aud["size_matches_roster_count"] is True
    assert ipu_aud["minors_living_alone"] == 0
    assert ipu_aud["spousal_age_gap_violations_over_25y"] == 0
    assert ipu_aud["parent_child_age_gap_violations_under_15y"] == 0
    assert ipu_aud["structural_zero_violations"] == 0

    # Ankara K4 joint dependency validator passes all 4 supported multidimensional joint checks,
    # and catches an injected working-age employment collapse!
    pop_ank = generate(store, GenerationConfig(reference_year=2025, synthetic_size=3000, seed=42, provinces=("06",)), age_seeds=seeds)
    k4_pass = validate_dependencies(pop_ank)
    assert k4_pass.overall_status == "pass", k4_pass.summary_reason
    assert k4_pass.get_check("joint_age_employment").status == "pass"
    assert k4_pass.get_check("joint_household_size_type").status == "pass"

    collapsed_cols = deepcopy(pop_ank.columns)
    collapsed_cols["labour_status"] = [
        NOT_APPLICABLE if a < 15 else "not_in_labour_force" for a in collapsed_cols["age"]
    ]
    k4_fail = validate_dependencies({"columns": collapsed_cols, "manifest": pop_ank.manifest})
    assert k4_fail.get_check("joint_age_employment").status == "fail"
