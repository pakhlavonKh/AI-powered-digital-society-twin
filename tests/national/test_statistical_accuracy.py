"""Regression tests for the statistical-accuracy fixes (audit 2026-12-04). Artificial data only.

* national age seeds for the marital/education IPF (age dependency was erased by a flat seed);
* source-fit validation on small builds (division by zero when a province had no record of one sex);
* persona-clustered confidence intervals for repeated responses (repetitions were counted as independent);
* installation run limits and the cost safeguard for unpriced live runs.
"""

from __future__ import annotations

import json
import math
import shutil
from collections import Counter

import numpy as np
import pytest

from societytwin.national import age_seeds
from societytwin.national.generator import GenerationConfig, generate
from societytwin.national.results import _distribution, aggregate, wilson
from societytwin.national.validation import validate

MARITAL = ("never_married", "married", "divorced", "widowed")


def _artificial_seed_payload() -> dict:
    """Artificial national seed with a strong age pattern: nobody married before 20, no widowhood before 60."""
    marital = {}
    for sex in ("male", "female"):
        rows = {}
        for age in range(15, 91):
            married = 0.0 if age < 20 else min(0.85, (age - 19) * 0.08)
            widowed = 0.0 if age < 60 else min(0.6, (age - 59) * 0.03)
            divorced = 0.0 if age < 22 else 0.05
            single = max(1.0 - married - widowed - divorced, 0.01)
            rows[str(age)] = {"never_married": single * 1000, "married": married * 1000, "divorced": divorced * 1000,
                              "widowed": widowed * 1000}
        marital[sex] = rows
    edu = {}
    for sex in ("male", "female"):
        bands = {}
        for i, band in enumerate(age_seeds.LFS_BANDS + ("70-74",)):
            low = 10 + 6 * i
            bands[band] = {"ED0-2": float(low), "ED3_4": 40.0, "ED5-8": float(max(90 - 6 * i, 5))}
        edu[sex] = bands
    src = {"provider": "artificial", "updated": None, "raw_sha256": "0" * 64, "label": "artificial", "url": "", "licence": ""}
    return {"seed_version": age_seeds.SEED_VERSION, "calibration_year": 2023, "geography": "artificial", "role": "test",
            "sources": {"demo_pjanmarsta": src, "lfsa_pgaed": src},
            "marital_status": {"unit": "persons", "rows": "single year", "by_sex": marital, "note": "artificial"},
            "education_level": {"unit": "persons", "rows": "band", "groups": list(age_seeds.ISCED_GROUPS),
                                "category_to_group": age_seeds.EDUCATION_TO_ISCED, "by_sex": edu, "notes": ["artificial"]}}


@pytest.fixture
def seeds(tmp_path):
    path = tmp_path / "seed.json"
    path.write_text(json.dumps(_artificial_seed_payload()))
    return age_seeds.load(path)


def _weighted(columns, *keys, where=lambda i: True):
    out = Counter()
    for i in range(len(columns["synthetic_id"])):
        if where(i):
            out[tuple(columns[k][i] for k in keys)] += columns["population_weight"][i]
    return out


# ------------------------------------------------------------------------------------------------ age seeds
def test_seed_rows_follow_the_national_structure(seeds):
    codes = ("never_married", "married", "divorced", "widowed")
    assert seeds.row("marital_status", "female", 17, codes)[1] == 0.0
    assert seeds.row("marital_status", "female", 45, codes)[1] > 0.5
    assert seeds.row("marital_status", "male", 95, codes) == seeds.row("marital_status", "male", 90, codes)  # 90+ top code
    edu = ("illiterate", "upper_secondary", "higher_education", "unknown")
    young, old = seeds.row("education_level", "male", 27, edu), seeds.row("education_level", "male", 82, edu)
    assert young[2] > old[2] and young[0] < old[0]
    assert young[3] == 1.0 and old[3] == 1.0  # categories outside the ISCED map carry no age pattern
    assert seeds.row("education_level", "male", 12, edu) is None


def test_missing_seed_file_means_no_seed_and_bad_version_is_rejected(tmp_path):
    assert age_seeds.load(tmp_path / "absent.json") is None
    bad = _artificial_seed_payload() | {"seed_version": "other"}
    (tmp_path / "bad.json").write_text(json.dumps(bad))
    with pytest.raises(age_seeds.AgeSeedError):
        age_seeds.load(tmp_path / "bad.json")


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
    return {"id": ids, "size": sizes, "value": out, "updated": "2026-01-01", "label": "artificial",
            "dimension": {d: {"category": {"index": index[d]}} for d in ids}}


def test_build_uses_only_the_calibration_year_and_derives_70_74(tmp_path):
    ages = [f"Y{a}" for a in range(15, 100)] + ["Y_OPEN"]
    years = ["2023", "2025"]
    mar = {}
    for t in years:
        for s in ("M", "F"):
            for a in ages:
                for m, v in (("SIN", 70.0), ("MAR", 30.0 if t == "2023" else 99.0), ("DIV", 0.0), ("WID", 0.0)):
                    mar[("A", "NR", s, a, m, "TR", t)] = v
    demo = _jsonstat({"freq": ["A"], "unit": ["NR"], "sex": ["M", "F"], "age": ages, "marsta": ["SIN", "MAR", "DIV", "WID"],
                      "geo": ["TR"], "time": years}, mar)
    bands = [f"Y{b}" for b in age_seeds.LFS_BANDS] + ["Y50-74"]
    edu = {}
    for t in years:
        for s in ("M", "F"):
            for b in bands:
                for g in age_seeds.ISCED_GROUPS:
                    edu[("A", "THS_PER", s, b, g, "TR", t)] = 100.0 if b == "Y50-74" else 10.0
    lfs = _jsonstat({"freq": ["A"], "unit": ["THS_PER"], "sex": ["M", "F"], "age": bands,
                     "isced11": list(age_seeds.ISCED_GROUPS), "geo": ["TR"], "time": years}, edu)
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "demo_pjanmarsta_TR.json").write_text(json.dumps(demo))
    (raw / "lfsa_pgaed_TR.json").write_text(json.dumps(lfs))
    info = age_seeds.build(raw, tmp_path / "seed.json", calibration_year=2023)
    seed = age_seeds.load(tmp_path / "seed.json")
    assert info["calibration_year"] == 2023 and seed.calibration_year == 2023
    row = seed.row("marital_status", "male", 40, MARITAL)
    assert math.isclose(row[1], 0.3)  # 2023 value, not the 2025 one
    # 90 aggregates 90..99 and the open band: 11 single ages
    assert math.isclose(seed.data["marital_status"]["by_sex"]["male"]["90"]["never_married"], 70.0 * 11)
    assert seed.data["education_level"]["by_sex"]["female"]["70-74"]["ED0-2"] == pytest.approx(100.0 - 40.0)
    with pytest.raises(age_seeds.AgeSeedError):
        age_seeds.build(raw, tmp_path / "x.json", calibration_year=2019)


def test_age_seed_restores_the_age_pattern_and_keeps_province_margins(store, seeds):
    flat = generate(store, GenerationConfig(synthetic_size=5000, seed=42))
    seeded = generate(store, GenerationConfig(synthetic_size=5000, seed=42), age_seeds=seeds)
    c = seeded.columns
    young = [i for i in range(len(c["age"])) if 15 <= c["age"][i] <= 19]
    assert young and all(c["marital_status"][i] == "never_married" for i in young)          # seed zero stays zero
    assert not any(c["marital_status"][i] == "widowed" and c["age"][i] < 60 for i in range(len(c["age"])))
    flat_young_married = sum(1 for i in range(len(flat.columns["age"]))
                             if 15 <= flat.columns["age"][i] <= 19 and flat.columns["marital_status"][i] == "married")
    assert flat_young_married > 0                                                            # the defect being fixed
    # Province × sex margins are still matched exactly where raking imposed them in both builds (same targets).
    imposed = [cf["province_code"] for cf, cs in zip(flat.manifest["calibration"], seeded.manifest["calibration"])
               if "marital_status_sex" in cf["margins"] and "marital_status_sex" in cs["margins"]]
    assert imposed
    a = _weighted(flat.columns, "province_code", "sex", "marital_status", where=lambda i: flat.columns["age"][i] >= 15)
    b = _weighted(c, "province_code", "sex", "marital_status", where=lambda i: c["age"][i] >= 15)
    for key, value in a.items():
        if key[0] in imposed:
            assert b[key] == pytest.approx(value, rel=1e-6)
    prov = seeded.profiles[c["provenance_profile"][0]]["fields"]["marital_status"]
    assert prov["age_seed"]["calibration_year"] == 2023 and prov["conditioning"] == ["age", "sex"]
    assert seeded.manifest["generator_version"].endswith("+" + age_seeds.SEED_VERSION)
    assert seeded.manifest["source_versions"]["age_seeds"]["seed_sha256"] == seeds.sha256
    assert seeded.manifest["population_id"] != flat.manifest["population_id"]


def test_age_seeded_generation_is_deterministic_and_unseeded_is_unchanged(store, seeds, generated):
    one = generate(store, GenerationConfig(synthetic_size=5000, seed=42), age_seeds=seeds)
    two = generate(store, GenerationConfig(synthetic_size=5000, seed=42), age_seeds=seeds)
    assert one.manifest["content_sha256"] == two.manifest["content_sha256"]
    assert generated.manifest["generator_version"] == "national-generator-1.1"  # no seed: former behaviour and ids
    assert "age_seeds" not in generated.manifest["source_versions"]


def test_seeded_population_passes_constraint_checks(store, seeds):
    pop = generate(store, GenerationConfig(synthetic_size=3000, seed=7), age_seeds=seeds)
    report = validate(pop.columns, pop.manifest, store)
    assert all(r["violations"] == 0 for r in report["constraints"])


# ------------------------------------------------------------------------------------------------ validation crash
@pytest.mark.parametrize("size", [3, 5, 8, 13])
def test_validation_handles_provinces_without_records_of_one_sex(store, size):
    pop = generate(store, GenerationConfig(synthetic_size=size, seed=1))
    report = validate(pop.columns, pop.manifest, store)  # raised ZeroDivisionError before the fix
    assert report["population_id"] == pop.manifest["population_id"]
    notes = json.dumps(report, ensure_ascii=False)
    if any(sorted(set(pop.columns["sex"][i] for i in range(size) if pop.columns["province_code"][i] == p)) != ["female", "male"]
           for p in set(pop.columns["province_code"])):
        assert "no record" in notes


# ------------------------------------------------------------------------------------------------ clustered CIs
def _rows(answers: dict[str, list[str]], weight: float = 1.0) -> list[dict]:
    rows = []
    for sid, choices in answers.items():
        for ch in choices:
            rows.append({"synthetic_id": sid, "choice": ch, "weight": weight / len(choices)})
    return rows


def test_single_answer_per_persona_keeps_the_kish_wilson_interval():
    answers = {f"p{i}": ["a" if i % 3 else "b"] for i in range(30)}
    dist = _distribution(_rows(answers), ["a", "b"])
    share = dist["options"][0]["weighted_share"]
    assert dist["effective_n"] == pytest.approx(30)
    assert dist["options"][0]["ci95"] == pytest.approx(wilson(share, 30))


def test_repeated_identical_answers_do_not_narrow_the_interval():
    once = {f"p{i}": ["a" if i % 3 else "b"] for i in range(30)}
    thrice = {sid: ch * 3 for sid, ch in once.items()}
    d1, d3 = _distribution(_rows(once), ["a", "b"]), _distribution(_rows(thrice), ["a", "b"])
    w1 = d1["options"][0]["ci95"][1] - d1["options"][0]["ci95"][0]
    w3 = d3["options"][0]["ci95"][1] - d3["options"][0]["ci95"][0]
    assert d3["personas"] == 30 and d3["responses"] == 90
    assert d3["effective_n"] == pytest.approx(30)          # was 90: repetitions counted as independent personas
    assert w3 >= w1 - 1e-12
    assert "clustered" in d3["ci_method"]


def test_clustered_effective_n_never_exceeds_independent_answers():
    answers = {f"p{i}": ["a", "b"] for i in range(20)}  # every persona splits 50/50 internally
    rows = _rows(answers)
    d = _distribution(rows, ["a", "b"])
    tw = sum(r["weight"] for r in rows)
    row_neff = tw * tw / sum(r["weight"] ** 2 for r in rows)
    assert d["options"][0]["ci_effective_n"] <= row_neff + 1e-9


def test_clustered_interval_has_nominal_coverage_by_simulation():
    """Monte Carlo: heterogeneous personas, 3 answers each. Clustered CIs cover the persona-population share at about
    95%; treating answers as independent (the former behaviour) under-covers."""
    rng = np.random.default_rng(11)
    pop_p = rng.beta(2, 3, 5000)
    target = float(pop_p.mean())
    hits_new = hits_naive = 0
    sims = 400
    for _ in range(sims):
        idx = rng.choice(5000, 60, replace=False)
        rows = [{"synthetic_id": str(i), "choice": "a" if rng.random() < pop_p[i] else "b", "weight": 1 / 3}
                for i in idx for _ in range(3)]
        d = _distribution(rows, ["a", "b"])
        lo, hi = d["options"][0]["ci95"]
        hits_new += lo <= target <= hi
        lo2, hi2 = wilson(d["options"][0]["weighted_share"], len(rows))
        hits_naive += lo2 <= target <= hi2
    assert 0.92 <= hits_new / sims <= 0.985
    assert hits_naive / sims < hits_new / sims


def test_aggregate_uses_persona_clusters_for_repetitions():
    members = {f"p{i}": {"analysis_weight": 10.0 + i, "sex": "male" if i % 2 else "female"} for i in range(24)}
    rows = []
    for sid in members:
        for _ in range(3):
            rows.append({"synthetic_id": sid, "status": "ok", "choice": "a" if int(sid[1:]) % 4 else "b"})
    out = aggregate(rows, members, ["a", "b"], repetitions=3, group_by=["sex"])
    assert out["overall"]["personas"] == 24 and out["overall"]["effective_n"] <= 24


# ------------------------------------------------------------------------------------------------ limits & costs
def test_run_limit_settings_are_validated(monkeypatch):
    from societytwin.config import _bounded_int

    monkeypatch.setenv("SOCIETYTWIN_MAX_AGENTS", "5000")
    with pytest.raises(ValueError):
        _bounded_int("SOCIETYTWIN_MAX_AGENTS", 200, 1, 1000)
    monkeypatch.setenv("SOCIETYTWIN_MAX_AGENTS", "many")
    with pytest.raises(ValueError):
        _bounded_int("SOCIETYTWIN_MAX_AGENTS", 200, 1, 1000)
    monkeypatch.setenv("SOCIETYTWIN_MAX_AGENTS", "750")
    assert _bounded_int("SOCIETYTWIN_MAX_AGENTS", 200, 1, 1000) == 750


@pytest.fixture
def limited_client(make_settings, tmp_path):
    from tests.conftest import make_client
    from tests.national.conftest import MAPPING, PACKAGE

    package = tmp_path / "data" / "raw" / "tuik_package"
    shutil.copytree(PACKAGE, package)
    settings = make_settings(tuik_package_dir=package, tuik_mapping_path=MAPPING, max_calls_per_run=10,
                             max_cost_usd_per_run=0.01)
    with make_client(settings) as c:
        assert c.post("/api/v2/controls/build").status_code == 200
        r = c.post("/api/v2/populations", json={"synthetic_size": 3000, "seed": 42})
        assert r.status_code == 201, r.text
        yield c, r.json()["population"]["population_id"]


def _plan_codes(c, definition) -> set[str]:
    exp = c.post("/api/v2/experiments", json=definition).json()
    return {b["code"] for b in c.post(f"/api/v2/experiments/{exp['experiment_id']}/plan").json()["blockers"]}


def test_plan_blocks_runs_beyond_installation_call_limit_and_unpriced_live_runs(limited_client):
    from societytwin.national.experiments import example_fare_definition

    c, pop = limited_client
    cid = c.post("/api/v2/cohorts", json={"name": "adults", "population_id": pop, "filters": {"adult_only": True}}).json()["cohort_id"]
    d = example_fare_definition(cid)
    d["cohort"]["sample_size"] = 20
    d["execution"]["max_calls"] = 20
    assert "calls_exceed_installation_limit" in _plan_codes(c, d)
    live = example_fare_definition(cid)
    live["cohort"]["sample_size"] = 5
    live["execution"]["max_calls"] = 5
    live["model"] = {"backend": "matraix", "transport": "live", "model": "anthropic/test-model", "temperature": 0}
    codes = _plan_codes(c, live)
    # Default: paid calls of unknown cost are blocked (no price table configured).
    assert "price_unknown_for_live_run" in codes and "installation_cost_cap_unenforceable" in codes
    stub = example_fare_definition(cid)
    stub["cohort"]["sample_size"] = 5
    stub["execution"]["max_calls"] = 5
    assert not _plan_codes(c, stub)


def test_unpriced_live_runs_need_explicit_opt_in(make_settings, tmp_path, monkeypatch):
    from societytwin.config import Settings, load_settings
    from tests.conftest import make_client
    from tests.national.conftest import MAPPING, PACKAGE
    from societytwin.national.experiments import example_fare_definition

    assert Settings.__dataclass_fields__["allow_unpriced_live_runs"].default is False
    monkeypatch.delenv("SOCIETYTWIN_ALLOW_UNPRICED_LIVE", raising=False)
    assert load_settings().allow_unpriced_live_runs is False
    monkeypatch.setenv("SOCIETYTWIN_ALLOW_UNPRICED_LIVE", "1")
    assert load_settings().allow_unpriced_live_runs is True
    package = tmp_path / "data" / "raw" / "tuik_package"
    shutil.copytree(PACKAGE, package)
    settings = make_settings(tuik_package_dir=package, tuik_mapping_path=MAPPING, allow_unpriced_live_runs=True)
    with make_client(settings) as c:
        assert c.post("/api/v2/controls/build").status_code == 200
        pop = c.post("/api/v2/populations", json={"synthetic_size": 3000, "seed": 42}).json()["population"]["population_id"]
        cid = c.post("/api/v2/cohorts", json={"name": "adults", "population_id": pop, "filters": {"adult_only": True}}).json()["cohort_id"]
        live = example_fare_definition(cid)
        live["cohort"]["sample_size"] = 5
        live["execution"]["max_calls"] = 5
        live["model"] = {"backend": "matraix", "transport": "live", "model": "anthropic/test-model", "temperature": 0}
        assert "price_unknown_for_live_run" not in _plan_codes(c, live)   # explicit opt-in lifts only this block


# ------------------------------------------------------------------------------------------------ calibration visibility
def test_missing_seed_is_reported_and_population_marked_uncalibrated(national_client, tmp_path):
    c = national_client
    caps = c.get("/api/v2/capabilities").json()
    assert caps["age_seeds"]["status"] == "missing" and caps["age_seeds"]["calibrated_generation"] is False
    assert "build-age-seeds" in caps["age_seeds"]["message"]
    r = c.post("/api/v2/populations", json={"synthetic_size": 2000, "seed": 3})
    assert r.status_code == 201
    body = r.json()
    assert body["population"]["calibration"]["mode"] == "flat_seed" and body["population"]["calibration"]["calibrated"] is False
    assert any("WITHOUT age calibration" in w for w in body["warnings"])
    listed = c.get("/api/v2/populations").json()["items"]
    assert all(i["calibration"]["calibrated"] is False for i in listed)


def test_seeded_generation_is_marked_calibrated(make_settings, tmp_path):
    from tests.conftest import make_client
    from tests.national.conftest import MAPPING, PACKAGE

    package = tmp_path / "data" / "raw" / "tuik_package"
    shutil.copytree(PACKAGE, package)
    seed_path = tmp_path / "seed.json"
    seed_path.write_text(json.dumps(_artificial_seed_payload()))
    settings = make_settings(tuik_package_dir=package, tuik_mapping_path=MAPPING, age_seeds_path=seed_path)
    with make_client(settings) as c:
        assert c.post("/api/v2/controls/build").status_code == 200
        assert c.get("/api/v2/capabilities").json()["age_seeds"]["status"] in ("available", "integrity_warning")
        body = c.post("/api/v2/populations", json={"synthetic_size": 2000, "seed": 3}).json()
        cal = body["population"]["calibration"]
        assert cal["mode"] == "national_age_seeds" and cal["calibrated"] and cal["calibration_year"] == 2023
        assert body["warnings"] == []


def test_disabled_and_invalid_seeds_are_never_silent(tmp_path):
    assert age_seeds.status(tmp_path / "x.json", False, tmp_path)["status"] == "disabled"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(_artificial_seed_payload() | {"seed_version": "zzz"}))
    st = age_seeds.status(bad, True, tmp_path)
    assert st["status"] == "invalid" and st["calibrated_generation"] is False


def test_seed_integrity_detects_changed_raw_files(tmp_path, seeds):
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "demo_pjanmarsta_TR.json").write_text("{}")  # artificial seed records sha256 "0"*64
    checks = age_seeds.verify(seeds, raw)
    assert checks["demo_pjanmarsta"]["status"] == "mismatch" and checks["lfsa_pgaed"]["status"] == "raw_absent"


def test_population_calibration_reads_old_manifests_as_uncalibrated():
    assert age_seeds.population_calibration({"source_versions": {}})["mode"] == "flat_seed"
    assert age_seeds.population_calibration({"source_versions": {"age_seeds": {"calibration_year": 2023}}})["calibrated"]
