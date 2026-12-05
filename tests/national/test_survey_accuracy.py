"""Survey accuracy package: metrics, leakage-safe splits, baselines, hybrid estimator, pre-registration, API. Artificial data."""

from __future__ import annotations

import json

import numpy as np
import pytest

from societytwin.survey import benchmarks as bm
from societytwin.survey import estimator as est
from societytwin.survey import preregistration as pr
from societytwin.survey.metrics import cluster_bootstrap, distribution_metrics, jsd, tvd


def test_metrics_definitions():
    p, q = [0.5, 0.3, 0.2], [0.2, 0.3, 0.5]
    m = distribution_metrics(p, q, ordinal=True)
    assert m["tvd"] == pytest.approx(0.3) and m["overlap"] == pytest.approx(0.7)
    assert m["mae_pp"] == pytest.approx(20.0) and m["max_pp"] == pytest.approx(30.0)
    assert m["wasserstein"] == pytest.approx(0.6)
    assert tvd(p, p) == 0 and jsd(p, p) == pytest.approx(0) and 0 < jsd(p, q) <= 1
    with pytest.raises(ValueError):
        tvd([0, 0], [1, 0])


def test_cluster_bootstrap_contains_point_and_is_deterministic():
    data = {f"p{i}": [float(i % 5)] for i in range(40)}
    a = cluster_bootstrap(data, lambda xs: float(np.mean([x[0] for x in xs])), n_boot=300, seed=3)
    b = cluster_bootstrap(data, lambda xs: float(np.mean([x[0] for x in xs])), n_boot=300, seed=3)
    assert a == b and a["ci95"][0] <= a["point"] <= a["ci95"][1]


def _world(n_prov: int = 40, seed: int = 0):
    """Artificial provinces whose happiness depends on one demographic feature plus noise."""
    rng = np.random.default_rng(seed)
    provinces = [f"{i:02d}" for i in range(1, n_prov + 1)]
    nuts1 = {p: f"TR{(i % 4) + 1}" for i, p in enumerate(provinces)}
    feats, truth, weights = {}, {}, {}
    for p in provinces:
        x = rng.uniform(0, 1)
        for s in bm.SEXES:
            f = np.array([x, rng.uniform(), rng.uniform(), 1 - x, rng.uniform(), rng.uniform(), rng.uniform()])
            happy = 0.35 + 0.4 * x + (0.05 if s == "female" else 0) + rng.normal(0, 0.01)
            unhappy = 0.12 - 0.08 * x
            truth[(p, s)] = np.array([happy, 1 - happy - unhappy, unhappy])
            feats[(p, s)] = f
            weights[(p, s)] = rng.uniform(1e4, 1e6)
    return provinces, nuts1, feats, truth, weights


def test_split_is_disjoint_stratified_and_seeded():
    provinces, nuts1, *_ = _world()
    tr, te = bm.province_split(provinces, nuts1, 5)
    assert set(tr).isdisjoint(te) and sorted(tr + te) == provinces
    assert bm.province_split(provinces, nuts1, 5) == (tr, te)
    for region in set(nuts1.values()):
        assert any(nuts1[p] == region for p in tr) and any(nuts1[p] == region for p in te)


def test_learnt_baseline_never_sees_test_provinces():
    provinces, nuts1, feats, truth, weights = _world()
    tr, te = bm.province_split(provinces, nuts1, 0)
    poisoned = dict(truth)
    for p in te:
        for s in bm.SEXES:
            poisoned[(p, s)] = np.array([0.01, 0.01, 0.98])   # if test truth leaked into fitting, predictions would move
    a = bm.baseline_predictions(tr, te, truth, feats, weights)
    b = bm.baseline_predictions(tr, te, poisoned, feats, weights)
    for c in a["M2_demographic"]:
        assert np.allclose(a["M2_demographic"][c], b["M2_demographic"][c])
        assert np.allclose(a["M1_national_average"][c], b["M1_national_average"][c])


def test_demographic_baseline_beats_national_when_signal_exists_and_conformal_covers():
    provinces, nuts1, feats, truth, weights = _world()
    out = bm.run_benchmark(truth, nuts1, weights, feats, n_splits=6)
    s = out["summary"]
    assert s["M2_demographic"]["mean_tvd"]["mean"] < s["M1s_national_by_sex"]["mean_tvd"]["mean"] < s["M0_uniform"]["mean_tvd"]["mean"]
    assert out["conformal_intervals_M2"]["coverage_mean"] >= 0.8
    assert out["paired_tvd_difference_vs_reference_split0"]["M2_demographic"]["ci95"][1] < 0


def _personas(provinces, truth, n_per_cell, source, rng):
    rows = []
    k = 0
    for p in provinces:
        for s in bm.SEXES:
            for _ in range(n_per_cell):
                k += 1
                prob = source((p, s))
                choice = bm.HAPPINESS[rng.choice(3, p=prob)]
                rows.append({"synthetic_id": f"S{k}", "choice": choice, "weight": 100.0, "province_code": p, "sex": s,
                             "age_group": "30-34", "education_level": "upper_secondary", "marital_status": "married",
                             "urbanicity": "province_district_centre"})
    return rows


def _cells(provinces):
    return [{"profile": {"province": p, "sex": s, "age4": "30-44", "edu3": "mid", "marital": "married",
                         "urban": "province_district_centre"}, "weight": 1000.0} for p in provinces for s in bm.SEXES]


def test_persona_outcomes_average_repetitions_per_persona():
    rows = [{"synthetic_id": "a", "choice": "happy", "weight": 2.0, "province_code": "01", "sex": "male", "age_group": "30-34"},
            {"synthetic_id": "a", "choice": "unhappy", "weight": 2.0, "province_code": "01", "sex": "male", "age_group": "30-34"},
            {"synthetic_id": "b", "choice": "neutral", "weight": 1.0, "province_code": "01", "sex": "male", "age_group": "30-34"}]
    out = {p["synthetic_id"]: p for p in est.persona_outcomes(rows, list(bm.HAPPINESS))}
    assert np.allclose(out["a"]["y"], [0.5, 0, 0.5]) and out["a"]["answers"] == 2 and len(out) == 2


def test_hybrid_recovers_signal_and_level_anchoring_removes_a_global_bias():
    provinces, nuts1, feats, truth, weights = _world(20)
    rng = np.random.default_rng(1)
    cells = _cells(provinces)
    flat = np.array([0.55, 0.33, 0.12])
    # informative personas: answer from the truth
    personas = est.persona_outcomes(_personas(provinces, truth, 60, lambda c: truth[c], rng), list(bm.HAPPINESS))
    hyb = est.hybrid_estimates(personas, cells, list(bm.HAPPINESS))
    err_h = np.mean([tvd(truth[c], hyb[c]) for c in truth])
    assert err_h < np.mean([tvd(truth[c], flat) for c in truth])
    # biased personas: everyone 30 pp less happy. With a prior and level anchoring, the national level stays at the prior's.
    shift = np.array([-0.3, 0.2, 0.1])
    biased = est.persona_outcomes(_personas(provinces, truth, 60, lambda c: np.clip(truth[c] + shift, 0.01, 1) /
                                            np.clip(truth[c] + shift, 0.01, 1).sum(), rng), list(bm.HAPPINESS))
    diag: dict = {}
    anchored = est.hybrid_estimates(biased, cells, list(bm.HAPPINESS), prior=lambda p, s: flat, diagnostics=diag)
    total = sum(c["weight"] for c in cells)
    national = sum(c["weight"] * anchored[(c["profile"]["province"], c["profile"]["sex"])] for c in cells) / total
    assert np.allclose(national, flat, atol=1e-9)
    assert diag["level_shift_removed"][0] < -0.1 and diag["ridge_alpha"] in est.ALPHA_GRID
    unanchored = est.hybrid_estimates(biased, cells, list(bm.HAPPINESS), prior=lambda p, s: flat, anchor_level=False)
    nat_un = sum(c["weight"] * unanchored[(c["profile"]["province"], c["profile"]["sex"])] for c in cells) / total
    assert nat_un[0] < national[0] - 0.1


def test_personas_without_extra_signal_leave_the_prior_and_flat_personas_flatten_regions():
    provinces, nuts1, feats, truth, weights = _world(20)
    rng = np.random.default_rng(2)
    prior = {c: truth[c] * 0.9 + 0.1 / 3 for c in truth}
    cells = _cells(provinces)
    # Personas that answer from the prior itself carry no extra information: estimates stay near the prior.
    neutral = est.persona_outcomes(_personas(provinces, truth, 30, lambda c: prior[c], rng), list(bm.HAPPINESS))
    out = est.hybrid_estimates(neutral, cells, list(bm.HAPPINESS), prior=lambda p, s: prior[(p, s)])
    assert np.mean([tvd(prior[c], out[c]) for c in truth]) < 0.03
    # Personas that answer identically everywhere ASSERT that regions do not differ: the estimator shrinks regional
    # differences toward them (a documented risk of a poor response source; the national level stays anchored).
    flat = est.persona_outcomes(_personas(provinces, truth, 30, lambda c: np.ones(3) / 3, rng), list(bm.HAPPINESS))
    out_flat = est.hybrid_estimates(flat, cells, list(bm.HAPPINESS), prior=lambda p, s: prior[(p, s)])
    spread_prior = np.std([prior[c][0] for c in truth])
    spread_flat = np.std([out_flat[c][0] for c in truth])
    assert spread_flat < spread_prior


def test_bootstrap_intervals_are_ordered_and_deterministic():
    provinces, nuts1, feats, truth, weights = _world(10)
    rng = np.random.default_rng(3)
    personas = est.persona_outcomes(_personas(provinces, truth, 15, lambda c: truth[c], rng), list(bm.HAPPINESS))
    a = est.bootstrap_hybrid(personas, _cells(provinces), list(bm.HAPPINESS), n_boot=20, seed=4)
    b = est.bootstrap_hybrid(personas, _cells(provinces), list(bm.HAPPINESS), n_boot=20, seed=4)
    for k, iv in a["intervals"].items():
        assert np.all(iv["lower"] <= iv["upper"]) and np.allclose(iv["lower"], b["intervals"][k]["lower"])


def test_preregistration_is_frozen_hashed_and_reads_no_ground_truth(tmp_path):
    frozen = pr.freeze(tmp_path / "prereg.json")
    assert frozen["sha256"] == pr.spec_sha256() and len(frozen["sha256"]) == 64
    assert json.loads((tmp_path / "prereg.json").read_text())["sha256"] == frozen["sha256"]
    assert all(i["indicator"].startswith("wb_ind_") for i in pr.SPEC["items"])
    assert not any("value" in i for i in pr.SPEC["items"])           # identifiers only, never reserved values
    plan = pr.call_plan()
    assert plan["calls_per_model"] == 5 * 3000 * 2 * 2 * 2 * 1
    assert pr.estimate_cost(300, 40, None)["usd"] is None              # never assumes a price
    priced = pr.estimate_cost(300, 40, {"input_per_mtok": 1.0, "output_per_mtok": 2.0})
    assert priced["usd"] == pytest.approx((plan["calls_per_model"] * 300 * 1.0 + plan["calls_per_model"] * 40 * 2.0) / 1e6, abs=0.01)


def test_accuracy_endpoint_reports_unavailable_then_condensed_report(national_settings):
    from tests.conftest import make_client

    with make_client(national_settings) as c:
        r = c.get("/api/v2/validation/accuracy")
        assert r.status_code == 200 and r.json()["status"] == "unavailable"
        bench = national_settings.state_dir / "benchmarks"
        bench.mkdir(parents=True, exist_ok=True)
        (bench / "latest.json").write_text("{not json")
        assert c.get("/api/v2/validation/accuracy").json()["status"] == "unavailable"
        (bench / "latest.json").write_text(json.dumps(_minimal_report()))
        body = c.get("/api/v2/validation/accuracy").json()
        assert body["status"] == "available"
        assert body["population"]["after_age_seeds"]["by_size"]["100"]["final_2025"]["marital_tvd"]["mean"] == pytest.approx(0.02)
        assert "unavailable" in body["evidence_vocabulary"] and "overall_accuracy" not in json.dumps(body)


def _pop_metrics(tvd_value):
    return {"marital_by_age": {"weighted_tvd": tvd_value, "weighted_jsd": 0.01, "weighted_mae_pp": 1.0, "weighted_overlap": 0.98,
                               "cramers_v_age_marital": {"female": {"reference": 0.5, "synthetic": 0.4},
                                                         "male": {"reference": 0.5, "synthetic": 0.4}}, "cells": []},
            "education_by_age": {"mean_tvd": 0.06, "level_adjusted_mean_tvd": 0.02, "mean_wasserstein": 0.07, "cells": [],
                                 "source_gap_20_64": {}},
            "persona_plausibility": {"impossible_register_zero_cells": 0, "share_below_0_1pct": 0.0001},
            "independent_province_checks": {"data": {s: {"age_at_first_marriage": {"pearson": 0.4, "mean_bias_years": 0.1},
                                                         "years_of_schooling_25plus": {"pearson": 0.9}} for s in ("female", "male")}}}


def _minimal_report():
    run = lambda v: {"size": 100, "seed": 1, "dev_2024": _pop_metrics(v), "final_2025": _pop_metrics(v)}  # noqa: E731
    return {"report_version": "accuracy-report-1", "generated_at": "2026-12-04T00:00:00Z", "configuration": {"sizes": [100]},
            "evidence_vocabulary": {"measured": "m", "unavailable": "u"}, "data_roles": {}, "targets": {}, "metric_definitions": {},
            "population": {"before_flat_seed": {"age_seed": None, "runs": [run(0.3)]},
                           "after_age_seeds": {"age_seed": {"calibration_year": 2023}, "runs": [run(0.02)]}},
            "survey": {"final_test_lss2013_happiness": {}, "development_lss2013_services": {}}, "hybrid": None, "unavailable": []}


def test_population_metrics_tolerate_age_cells_without_records(monkeypatch, tmp_path):
    """A 100-record build leaves some age × sex cells empty; the metric skips and counts them instead of crashing."""
    from societytwin.survey import report as rp

    ref = {(s, g): {"ED0-2": 40.0, "ED3_4": 30.0, "ED5-8": 30.0} for s in ("male", "female") for g in rp.EDU_AGE}
    monkeypatch.setattr(rp, "eurostat_education", lambda raw, year: ref)
    monkeypatch.setattr(rp, "eurostat_marital_bands", lambda raw, year: None)
    cols = {"province_code": ["01", "01"], "sex": ["male", "female"], "age": [27, 33], "age_group": ["25-29", "30-34"],
            "marital_status": ["married", "never_married"], "education_level": ["upper_secondary", "higher_education"],
            "population_weight": [1.0, 1.0], "urbanicity": ["town_village", "town_village"]}
    out = rp.population_metrics(cols, tmp_path, {}, "2025")
    edu = out["education_by_age"]
    assert edu["status"] == "measured" and len(edu["cells"]) == 2
    assert "male 20-24" in edu["cells_without_records"] and "independent_province_checks" in out
    none = rp.population_metrics({**cols, "age_group": ["70-74", "75-79"], "age": [72, 77]}, tmp_path, {}, "2025")
    assert none["education_by_age"]["status"] == "unavailable"


def test_gate_adopts_informative_personas_and_rejects_misleading_or_empty_ones():
    provinces, nuts1, feats, truth, weights = _world(30)
    rng = np.random.default_rng(9)
    cells = _cells(provinces)
    prior = {c: np.array([0.55, 0.33, 0.12]) for c in truth}            # a weak baseline (no regional signal)
    dev = {c: truth[c] for c in truth if int(c[0]) % 2 == 0}            # development provinces only
    opts = list(bm.HAPPINESS)

    def run(source):
        personas = est.persona_outcomes(_personas(provinces, truth, 80, source, rng), opts)
        return est.gated_estimates(personas, cells, opts, prior=lambda p, s: prior[(p, s)], dev_truth=dev, n_boot=500)

    good = run(lambda c: truth[c])
    assert good["source"] == "hybrid" and good["evidence"]["ci95"][1] < 0
    misleading = run(lambda c: truth[c][::-1])                          # systematically wrong relative pattern
    assert misleading["source"] == "baseline"
    assert all(np.allclose(misleading["estimates"][k], prior[k]) for k in misleading["estimates"])
    empty = run(lambda c: prior[c])                                     # no extra information
    assert empty["source"] == "baseline"
    few = est.gated_estimates(est.persona_outcomes(_personas(provinces[:3], truth, 5, lambda c: truth[c], rng), opts),
                              _cells(provinces[:3]), opts, prior=lambda p, s: prior[(p, s)],
                              dev_truth={c: truth[c] for c in truth if c[0] in provinces[:3]})
    assert few["source"] == "baseline" and "Too few" in few["evidence"]["reason"]


def test_staged_plan_sizes_and_reserved_items_untouched_by_pilot():
    one, two = pr.stage_call_plan(1), pr.stage_call_plan(2)
    assert one["calls_per_model"] == 2 * 1000 * 2 and two["calls_per_model"] == 4 * 5000 * 2
    pilot = next(s for s in pr.SPEC["stages"] if s["stage"] == 1)
    assert all(i.startswith("lss2013:") for i in pilot["items"])            # development items only
    assert not set(pilot["items"]) & {i["indicator"] for i in pr.SPEC["items"]}
