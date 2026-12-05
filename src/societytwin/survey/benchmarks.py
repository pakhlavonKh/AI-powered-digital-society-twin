"""Survey-response benchmarks against published TÜİK aggregates, with leakage-controlled splits and baselines.

Ground truth (official, public, in the TÜİK province package):

* ``lss2013_happiness`` (FINAL TEST): Life Satisfaction Survey 2013, happiness (happy / neutral / unhappy) by province
  × sex (162 cells). Ordinal.
* ``lss2013_services`` (DEVELOPMENT): the same survey's 16 municipal and public-service satisfaction items by province
  (share satisfied). Used to choose estimator settings; never for final claims.
* ``wbi2015_*`` (RESERVED): 2015 Provincial Well-being Index survey items. Not read by this module, so they stay
  untouched for a pre-registered real-model evaluation (``preregistration.py``).

Splits: provinces are split 50/50 within each NUTS-1 region (seeded). Every learnt baseline is fitted on train
provinces only; its ridge penalty is chosen by leave-one-out inside train. Test provinces are never seen.
Baselines: M0 uniform, M1 national average, M1s national average by sex, M2 demographic ridge on population features.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

import numpy as np

from societytwin.survey.metrics import cluster_bootstrap, distribution_metrics, pearson, spearman
from societytwin.uncertainty import fit_split_conformal, predict_conformal_interval

SEXES = ("male", "female")
HAPPINESS = ("happy", "neutral", "unhappy")
ORDINAL_HAPPINESS = ("unhappy", "neutral", "happy")
OLD_BANDS = ("65-69", "70-74", "75-79", "80-84", "85-89", "90+")
CHILD_BANDS = ("0-4", "5-9", "10-14", "15-19")
FEATURES = ("age20_29", "age65p", "higher_education", "low_education", "married", "widowed", "town_village")
HIGHER = ("higher_education", "masters", "doctorate")
LOW = ("illiterate", "literate_no_diploma", "primary")


def _rows(package_dir: Path, name: str):
    with open(Path(package_dir) / name, encoding="utf-8-sig") as f:
        yield from csv.DictReader(f)


def load_ground_truth(package_dir: Path) -> dict:
    happy: dict = defaultdict(dict)
    services: dict = defaultdict(dict)
    nuts1 = {}
    for r in _rows(package_dir, "wellbeing_and_life_satisfaction_indicators.csv"):
        nuts1[r["province_code"]] = r["nuts3_code"][:3]
        if r["year"] == "2013" and r["indicator"].startswith("happiness_"):
            _, cat, sex, _ = r["indicator"].split("_")
            if sex in SEXES:
                happy[(r["province_code"], sex)][cat] = float(r["value"])
    for r in _rows(package_dir, "municipal_and_public_services_satisfaction.csv"):
        if r["year"] == "2013":
            services[r["indicator"]][r["province_code"]] = float(r["value"]) / 100
    truth = {}
    for cell, d in happy.items():
        if all(c in d for c in HAPPINESS):
            v = np.array([d[c] for c in HAPPINESS], dtype=float)
            truth[cell] = v / v.sum()
    if len(truth) != 162:
        raise ValueError(f"Expected 162 province × sex happiness cells, found {len(truth)}")
    return {"happiness": truth, "services": dict(services), "nuts1": nuts1,
            "provenance": {"source": "TÜİK Life Satisfaction Survey 2013 (provincial), via the team TÜİK package",
                           "files": ["wellbeing_and_life_satisfaction_indicators.csv",
                                     "municipal_and_public_services_satisfaction.csv"],
                           "roles": {"lss2013_happiness": "final_test", "lss2013_services": "development",
                                     "wbi2015_items": "reserved_untouched"}}}


def adult_weights(package_dir: Path, year: str = "2016") -> dict:
    """Adult (≈18+) residents per province × sex. 2016 is the earliest age × sex year in the package (survey: 2013)."""
    out: dict = defaultdict(float)
    for r in _rows(package_dir, "population_by_age_sex.csv"):
        ind = r["indicator"]
        if r["year"] != year or not ind.startswith("pop_age_") or ind.startswith("pop_age_total") or ind.endswith("_total"):
            continue
        body, sex = ind[len("pop_age_"):].rsplit("_", 1)
        band = "90+" if body == "90_plus" else body.replace("_", "-")
        share = 0.4 if band == "15-19" else (0.0 if band in CHILD_BANDS else 1.0)
        out[(r["province_code"], sex)] += share * float(r["value"])
    return dict(out)


def population_features(columns: dict) -> dict:
    """Province × sex adult (20+) feature vector from a synthetic population, using population weights."""
    acc: dict = defaultdict(lambda: defaultdict(float))
    for p, s, a, m, e, u, w in zip(columns["province_code"], columns["sex"], columns["age_group"], columns["marital_status"],
                                   columns["education_level"], columns["urbanicity"], columns["population_weight"]):
        if a in CHILD_BANDS:
            continue
        d = acc[(p, s)]
        d["n"] += w
        d["age20_29"] += w * (a in ("20-24", "25-29"))
        d["age65p"] += w * (a in OLD_BANDS)
        d["higher_education"] += w * (e in HIGHER)
        d["low_education"] += w * (e in LOW)
        d["married"] += w * (m == "married")
        d["widowed"] += w * (m == "widowed")
        d["town_village"] += w * (u == "town_village")
    return {k: np.array([v[f] / v["n"] for f in FEATURES]) for k, v in acc.items() if v["n"] > 0}


def province_split(provinces, nuts1: dict, seed: int) -> tuple[list[str], list[str]]:
    rng = np.random.default_rng(seed)
    groups: dict = defaultdict(list)
    for p in sorted(provinces):
        groups[nuts1[p]].append(p)
    train = []
    for g in sorted(groups):
        ps = list(groups[g])
        rng.shuffle(ps)
        extra = int(rng.random() < 0.5) if len(ps) % 2 else 0
        train += ps[: len(ps) // 2 + extra]
    return sorted(train), sorted(p for p in provinces if p not in train)


# ------------------------------------------------------------------------------------------------ ridge (alr) model
def ridge_fit(X, Y, lam):
    X, Y = np.asarray(X, float), np.asarray(Y, float)
    mu, sd = X.mean(0), X.std(0) + 1e-9
    Z = np.hstack([np.ones((len(X), 1)), (X - mu) / sd])
    pen = lam * np.eye(Z.shape[1])
    pen[0, 0] = 0.0
    B = np.linalg.solve(Z.T @ Z + pen, Z.T @ Y)
    return lambda Xn: np.hstack([np.ones((len(Xn), 1)), (np.asarray(Xn, float) - mu) / sd]) @ B


def loo_lambda(X, Y, grid=(0.1, 1, 3, 10, 30, 100, 300)) -> float:
    X, Y = np.asarray(X, float), np.asarray(Y, float)
    best = None
    for lam in grid:
        err = 0.0
        for i in range(len(X)):
            m = np.ones(len(X), bool)
            m[i] = False
            err += float(((ridge_fit(X[m], Y[m], lam)(X[i:i + 1]) - Y[i]) ** 2).sum())
        if best is None or err < best[1]:
            best = (lam, err)
    return best[0]


def alr(P):
    P = np.clip(np.asarray(P, float), 1e-4, 1)
    return np.column_stack([np.log(P[:, i] / P[:, 0]) for i in range(1, P.shape[1])])


def alr_inv(Y):
    e = np.column_stack([np.ones(len(Y)), np.exp(Y)])
    return e / e.sum(1, keepdims=True)


def _design(cells, feats):
    return np.array([np.append(feats[c], 1.0 if c[1] == "female" else 0.0) for c in cells])


def _wavg(cells, vecs, weights):
    w = np.array([weights[c] for c in cells])
    return (np.array(vecs) * w[:, None]).sum(0) / w.sum()


def baseline_predictions(train, test, truth, feats, weights) -> dict:
    tr = [(p, s) for p in train for s in SEXES]
    te = [(p, s) for p in test for s in SEXES]
    k = len(next(iter(truth.values())))
    out = {"M0_uniform": {c: np.full(k, 1 / k) for c in te}}
    nat = _wavg(tr, [truth[c] for c in tr], weights)
    out["M1_national_average"] = {c: nat for c in te}
    by_sex = {s: _wavg([c for c in tr if c[1] == s], [truth[c] for c in tr if c[1] == s], weights) for s in SEXES}
    out["M1s_national_by_sex"] = {c: by_sex[c[1]] for c in te}
    if feats is not None:
        X, Y = _design(tr, feats), alr(np.array([truth[c] for c in tr]))
        lam = loo_lambda(X, Y)
        out["M2_demographic"] = dict(zip(te, alr_inv(ridge_fit(X, Y, lam)(_design(te, feats)))))
    return out


def conformal_m2_intervals(train, test, truth, feats, weights, *, alpha: float = 0.05) -> dict:
    """Split-conformal 95% prediction intervals for the first-category share (e.g. % happy) of M2.

    Calibration scores are |truth − prediction| for train-province cells predicted with that province LEFT OUT
    (leave-one-province-out within train, penalty fixed from the train LOO choice), so the intervals reflect real
    out-of-sample prediction error, not only sampling noise. Coverage is then measured on the test provinces.
    Exchangeability across cells is assumed (two cells per province share a province effect; stated limitation).
    """
    tr = [(p, s) for p in train for s in SEXES]
    te = [(p, s) for p in test for s in SEXES]
    X, Y = _design(tr, feats), alr(np.array([truth[c] for c in tr]))
    lam = loo_lambda(X, Y)
    preds, obs = [], []
    for p in train:
        keep = [i for i, c in enumerate(tr) if c[0] != p]
        hold = [i for i, c in enumerate(tr) if c[0] == p]
        f = ridge_fit(X[keep], Y[keep], lam)
        for i, v in zip(hold, alr_inv(f(X[hold]))):
            preds.append(v[0])
            obs.append(truth[tr[i]][0])
    cal = fit_split_conformal(obs, preds, alpha=alpha, clip_low=0.0, clip_high=1.0)
    test_pred = alr_inv(ridge_fit(X, Y, lam)(_design(te, feats)))[:, 0]
    iv = predict_conformal_interval(cal, test_pred)
    hits = [lo_hi["lower"] <= truth[c][0] <= lo_hi["upper"] for c, lo_hi in zip(te, iv)]
    return {"calibrator": cal.to_dict(), "coverage": float(np.mean(hits)),
            "mean_width_pp": float(np.mean([100 * (x["upper"] - x["lower"]) for x in iv]))}


def evaluate_cells(pred: dict, truth: dict, cells, weights, *, ordinal_order=None) -> dict:
    cells = [c for c in cells if c in pred]
    order = [HAPPINESS.index(x) for x in ordinal_order] if ordinal_order else None
    per = {}
    for c in cells:
        t, q = truth[c], pred[c]
        if order:
            t, q = t[order], q[order]
        per[c] = distribution_metrics(t, q, ordinal=bool(order))
    keys = next(iter(per.values())).keys()
    first_t = np.array([truth[c][0] for c in cells])
    first_p = np.array([pred[c][0] for c in cells])
    nat_t = _wavg(cells, [truth[c] for c in cells], weights)
    nat_p = _wavg(cells, [pred[c] for c in cells], weights)
    gaps_t, gaps_p = [], []
    for p in sorted({c[0] for c in cells}):
        if (p, "female") in pred and (p, "male") in pred:
            gaps_t.append(truth[(p, "female")][0] - truth[(p, "male")][0])
            gaps_p.append(pred[(p, "female")][0] - pred[(p, "male")][0])
    slope = np.polyfit(first_p, first_t, 1) if first_p.std() > 1e-12 else [None, None]
    return {"cells": len(cells), **{f"mean_{k}": float(np.mean([m[k] for m in per.values()])) for k in keys},
            "first_category_pearson": pearson(first_t, first_p), "first_category_spearman": spearman(first_t, first_p),
            "first_category_mse": float(((first_t - first_p) ** 2).mean()),
            "sex_gap_pearson": pearson(gaps_t, gaps_p),
            "calibration_slope": None if slope[0] is None else float(slope[0]),
            "calibration_in_the_large_pp": 100 * float((first_t - first_p).mean()),
            "national": distribution_metrics(nat_t, nat_p), "per_cell_tvd": {f"{c[0]}|{c[1]}": per[c]["tvd"] for c in cells}}


def run_benchmark(truth: dict, nuts1: dict, weights: dict, feats: dict | None, *, n_splits: int = 50,
                  extra: dict[str, Callable] | None = None, reference: str = "M1s_national_by_sex") -> dict:
    """Repeat the province split ``n_splits`` times; summarise every method; cluster-bootstrap paired differences."""
    provinces = sorted({c[0] for c in truth})
    per_split: dict = defaultdict(list)
    paired: dict = defaultdict(lambda: defaultdict(list))
    conformal = []
    for sd in range(n_splits):
        train, test = province_split(provinces, nuts1, sd)
        preds = baseline_predictions(train, test, truth, feats, weights)
        if feats is not None:
            conformal.append(conformal_m2_intervals(train, test, truth, feats, weights))
        for name, fn in (extra or {}).items():
            preds[name] = fn(train, test)
        cells = [(p, s) for p in test for s in SEXES]
        res = {k: evaluate_cells(v, truth, cells, weights, ordinal_order=ORDINAL_HAPPINESS) for k, v in preds.items()}
        for k, r in res.items():
            r["skill_vs_reference"] = 1 - r["first_category_mse"] / res[reference]["first_category_mse"]
            per_split[k].append(r)
            if sd == 0:
                for cid, t in r["per_cell_tvd"].items():
                    paired[k][cid.split("|")[0]].append(t - res[reference]["per_cell_tvd"][cid])
    summary = {}
    for k, runs in per_split.items():
        s = {}
        for metric in runs[0]:
            if metric in ("per_cell_tvd", "national"):
                continue
            vals = np.array([np.nan if r[metric] is None else r[metric] for r in runs], float)
            if np.isnan(vals).all():
                s[metric] = None
                continue
            s[metric] = {"mean": float(np.nanmean(vals)), "split_p2.5": float(np.nanquantile(vals, .025)),
                         "split_p97.5": float(np.nanquantile(vals, .975))}
        nat = np.array([r["national"]["tvd"] for r in runs])
        s["national_tvd"] = {"mean": float(nat.mean()), "split_p2.5": float(np.quantile(nat, .025)),
                             "split_p97.5": float(np.quantile(nat, .975))}
        summary[k] = s
    boot = {k: cluster_bootstrap(dict(v), lambda xs: float(np.mean([np.mean(x) for x in xs])), seed=11)
            for k, v in paired.items() if k != reference}
    conf = None
    if conformal:
        cov = np.array([c["coverage"] for c in conformal])
        conf = {"target": "first-category share (e.g. % happy), M2 point prediction", "nominal": 0.95,
                "coverage_mean": float(cov.mean()), "coverage_split_p2.5": float(np.quantile(cov, .025)),
                "coverage_split_p97.5": float(np.quantile(cov, .975)),
                "mean_width_pp": float(np.mean([c["mean_width_pp"] for c in conformal])),
                "method": "split conformal; scores from leave-one-province-out predictions within train provinces"}
    return {"n_splits": n_splits, "reference": reference, "summary": summary, "conformal_intervals_M2": conf,
            "paired_tvd_difference_vs_reference_split0": boot,
            "split_rule": "50/50 provinces within each NUTS-1 region, seeds 0..n-1; learnt models see train provinces only"}


def service_items_benchmark(services: dict, nuts1: dict, weights: dict, feats: dict | None, n_splits: int = 50) -> dict:
    """DEVELOPMENT benchmark on the 16 binary service-satisfaction items (province level)."""
    provinces = sorted(next(iter(services.values())))
    pfeat = {p: (feats[(p, "male")] + feats[(p, "female")]) / 2 for p in provinces} if feats else None
    pw = np.array([weights[(p, "male")] + weights[(p, "female")] for p in provinces])
    acc: dict = defaultdict(lambda: defaultdict(list))
    for sd in range(n_splits):
        train, test = province_split(provinces, nuts1, sd)
        itr = [provinces.index(p) for p in train]
        ite = [provinces.index(p) for p in test]
        for item, values in sorted(services.items()):
            y = np.array([values[p] for p in provinces])
            nat = float((y[itr] * pw[itr]).sum() / pw[itr].sum())
            preds = {"M0_uniform": np.full(len(ite), 0.5), "M1_national_average": np.full(len(ite), nat)}
            if pfeat:
                X = np.array([pfeat[p] for p in provinces])
                yl = np.log(np.clip(y, 1e-3, 1 - 1e-3) / (1 - np.clip(y, 1e-3, 1 - 1e-3)))[:, None]
                lam = loo_lambda(X[itr], yl[itr])
                preds["M2_demographic"] = 1 / (1 + np.exp(-ridge_fit(X[itr], yl[itr], lam)(X[ite])[:, 0]))
            for k, pv in preds.items():
                err = y[ite] - pv
                acc[k]["mae_pp"].append(100 * float(np.abs(err).mean()))
                acc[k]["rmse_pp"].append(100 * float(np.sqrt((err ** 2).mean())))
                acc[k]["mse"].append(float((err ** 2).mean()))
                acc[k]["pearson"].append(pearson(y[ite], pv))
    out = {}
    for k, d in acc.items():
        skill = 1 - np.array(d["mse"]) / np.array(acc["M1_national_average"]["mse"])
        pr = [x for x in d["pearson"] if x is not None]
        out[k] = {"mae_pp": float(np.mean(d["mae_pp"])), "rmse_pp": float(np.mean(d["rmse_pp"])),
                  "pearson": float(np.mean(pr)) if pr else None, "skill_vs_national": float(np.mean(skill)),
                  "share_item_splits_beating_national": float(np.mean(skill > 0))}
    return {"role": "development", "items": sorted(services), "n_splits": n_splits, "summary": out}
