"""Hybrid survey estimator: persona responses -> post-stratified province × sex estimates with persona-level uncertainty.

Pipeline (any response source: stub, MatrAIx, a live model, or a simulation):

1. Persona outcome y_i,o = share of persona i's valid answers choosing option o (repetitions averaged: the persona is
   the unit of analysis, never the individual repetition).
2. Small-area model (MRP-style): for each option, a ridge-regularised regression of y_i,o on persona attributes
   (province indicators, sex, age group, education group, marital status, settlement type), weighted by the persona's
   analysis weight. The ridge penalty shrinks province effects toward the national pattern, as a multilevel random
   effect would. Implementation: ``societytwin.uncertainty.mrp_poststratify`` (pakhlavonKh, calibration branch).
3. Post-stratification: predictions for every population cell (province × sex × age group × education × marital ×
   settlement) are averaged with the synthetic population's weights; options are clipped to [0, 1] and renormalised.
4. Optional statistical prior (offset): the province × sex prediction of a statistical baseline (e.g. the demographic
   model M2) is used as an offset; the persona responses estimate only a ridge-shrunk CORRECTION to it, so personas that
   carry no extra signal leave the baseline unchanged. Comparing "baseline" with "baseline + persona correction"
   measures whether the personas add predictive value beyond simple statistics.
   The ridge penalty is chosen by 5-fold cross-validation on the persona responses themselves (never on ground truth).
   Level anchoring (default with a prior): the population-weighted NATIONAL distribution is reset to the prior's, so
   persona responses may move provinces and subgroups relative to each other but cannot shift the national level. A
   systematic level bias of the response source (e.g. a model that is too negative) therefore cannot leak into the
   estimates; the national level stays anchored to the data-based baseline (the rectifier idea of prediction-powered
   inference).
5. Uncertainty: persona bootstrap stratified by province (whole personas resampled with replacement, model refitted),
   giving percentile 95% intervals that include repetitions' within-persona correlation by construction.

Limitations: the regression is a linear-probability model (clipped) rather than a multinomial multilevel model; the
ridge penalty is fixed per call, not estimated; intervals cover persona sampling only, not prompt or model variance
unless those replicates are supplied as separate response sets.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable

import numpy as np

from societytwin.uncertainty import mrp_poststratify

AGE4 = {"15-19": "18-29", "20-24": "18-29", "25-29": "18-29", "30-34": "30-44", "35-39": "30-44", "40-44": "30-44",
        "45-49": "45-64", "50-54": "45-64", "55-59": "45-64", "60-64": "45-64"}
EDU3 = {"illiterate": "low", "literate_no_diploma": "low", "primary": "low", "basic_8yr": "low", "lower_secondary": "low",
        "upper_secondary": "mid", "higher_education": "high", "masters": "high", "doctorate": "high"}
CATEGORICAL = {"sex": ("female",), "age4": ("30-44", "45-64", "65+"), "edu3": ("mid", "high", "unknown"),
               "marital": ("married", "divorced", "widowed"), "urban": ("town_village",)}


def _profile(rec: dict) -> dict:
    return {"province": rec["province_code"], "sex": rec["sex"], "age4": AGE4.get(rec["age_group"], "65+"),
            "edu3": EDU3.get(rec.get("education_level") or "", "unknown"),
            "marital": rec.get("marital_status") or "never_married", "urban": rec.get("urbanicity") or "unknown"}


ALPHA_GRID = (1.0, 5.0, 20.0, 80.0, 320.0, 1280.0)


class Encoder:
    def __init__(self, provinces):
        self.provinces = sorted(provinces)[1:]  # first province is the reference level

    def row(self, prof: dict) -> np.ndarray:
        v = [1.0 if prof["province"] == p else 0.0 for p in self.provinces]
        for field, levels in CATEGORICAL.items():
            v += [1.0 if prof[field] == lv else 0.0 for lv in levels]
        return np.array(v)


def cv_alpha(X: np.ndarray, Y: np.ndarray, w: np.ndarray, *, grid=ALPHA_GRID, folds: int = 5, seed: int = 0) -> float:
    """Ridge penalty minimising weighted squared error of held-out PERSONAS' answers (k-fold; no ground truth used)."""
    n = len(X)
    if n < 2 * folds:
        return float(grid[len(grid) // 2])
    order = np.random.default_rng(seed).permutation(n)
    parts = np.array_split(order, folds)
    best = None
    for alpha in grid:
        err = 0.0
        for k in range(folds):
            te = parts[k]
            tr = np.concatenate([parts[j] for j in range(folds) if j != k])
            for j in range(Y.shape[1]):
                pred = np.array(mrp_poststratify(X[tr], Y[tr, j], w[tr], X[te], w[te], ridge_alpha=alpha,
                                                 clip_unit_interval=False)["cell_predictions"])
                err += float((w[te] * (Y[te, j] - pred) ** 2).sum())
        if best is None or err < best[1]:
            best = (alpha, err)
    return float(best[0])


def persona_outcomes(responses: list[dict], option_ids: list[str]) -> list[dict]:
    """Collapse response rows to one row per persona: y = share of the persona's valid answers per option."""
    by: dict = defaultdict(list)
    meta = {}
    for r in responses:
        if r.get("choice") in option_ids:
            by[r["synthetic_id"]].append(r["choice"])
            meta[r["synthetic_id"]] = r
    out = []
    for sid, choices in by.items():
        y = np.array([choices.count(o) / len(choices) for o in option_ids])
        out.append({"synthetic_id": sid, "y": y, "weight": float(meta[sid]["weight"]), "answers": len(choices),
                    "profile": _profile(meta[sid])})
    return out


def population_cells(columns: dict, *, min_age: int = 18) -> list[dict]:
    """Post-stratification cells from a synthetic population (weights = persons represented)."""
    acc: dict = defaultdict(float)
    keys = {}
    for i in range(len(columns["synthetic_id"])):
        if columns["age"][i] < min_age:
            continue
        rec = {k: columns[k][i] for k in ("province_code", "sex", "age_group", "education_level", "marital_status", "urbanicity")}
        prof = _profile(rec)
        key = tuple(prof[k] for k in ("province", "sex", "age4", "edu3", "marital", "urban"))
        acc[key] += columns["population_weight"][i]
        keys[key] = prof
    return [{"profile": keys[k], "weight": w} for k, w in acc.items()]


def direct_estimates(personas: list[dict], k: int) -> dict:
    """Design-based estimate: weighted mean of persona outcomes within each province × sex (no model)."""
    num: dict = defaultdict(lambda: np.zeros(k))
    den: dict = defaultdict(float)
    for p in personas:
        cell = (p["profile"]["province"], p["profile"]["sex"])
        num[cell] += p["weight"] * p["y"]
        den[cell] += p["weight"]
    return {c: num[c] / den[c] for c in num if den[c] > 0}


def hybrid_estimates(personas: list[dict], cells: list[dict], option_ids: list[str], *, ridge_alpha: float | str = "cv",
                     prior: Callable[[str, str], np.ndarray] | None = None, anchor_level: bool = True,
                     diagnostics: dict | None = None) -> dict:
    """Post-stratified province × sex distributions.

    ``prior(province, sex)`` is a baseline distribution used as an offset (persona responses fit a shrunk correction).
    ``ridge_alpha="cv"`` selects the penalty by persona-level cross-validation.
    """
    provinces = sorted({c["profile"]["province"] for c in cells})
    enc = Encoder(provinces)
    X = np.array([enc.row(p["profile"]) for p in personas])
    w = np.array([p["weight"] for p in personas])
    Xt = np.array([enc.row(c["profile"]) for c in cells])
    tw = np.array([c["weight"] for c in cells])
    Y = np.array([p["y"] for p in personas], dtype=float)
    off = np.zeros_like(Y)
    off_t = np.zeros((len(cells), len(option_ids)))
    if prior is not None:
        off = np.array([prior(p["profile"]["province"], p["profile"]["sex"]) for p in personas], dtype=float)
        off_t = np.array([prior(c["profile"]["province"], c["profile"]["sex"]) for c in cells], dtype=float)
    alpha = cv_alpha(X, Y - off, w) if ridge_alpha == "cv" else float(ridge_alpha)
    if diagnostics is not None:
        diagnostics["ridge_alpha"] = alpha
    preds = np.zeros((len(cells), len(option_ids)))
    for j in range(len(option_ids)):
        fit = mrp_poststratify(X, Y[:, j] - off[:, j], w, Xt, tw, ridge_alpha=alpha, clip_unit_interval=False)
        preds[:, j] = np.clip(np.array(fit["cell_predictions"]) + off_t[:, j], 0.0, 1.0)
    num: dict = defaultdict(lambda: np.zeros(len(option_ids)))
    den: dict = defaultdict(float)
    for c, pr in zip(cells, preds):
        key = (c["profile"]["province"], c["profile"]["sex"])
        num[key] += c["weight"] * pr
        den[key] += c["weight"]
    out = {}
    for key in num:
        v = np.clip(num[key] / den[key], 0, None)
        out[key] = v / v.sum() if v.sum() > 0 else np.full(len(option_ids), 1 / len(option_ids))
    if prior is not None and anchor_level:
        # Rake the cell distributions to the prior's national distribution (alternate option scaling and per-cell
        # normalisation until both hold): relative differences between provinces/subgroups are kept.
        keys = list(out)
        wts = np.array([den[k] for k in keys])
        M = np.array([out[k] for k in keys])
        target = (wts[:, None] * np.array([np.asarray(prior(*k), dtype=float) for k in keys])).sum(0) / wts.sum()
        before = (wts[:, None] * M).sum(0) / wts.sum()
        for _ in range(500):
            nat = (wts[:, None] * M).sum(0) / wts.sum()
            M = M * np.where(nat > 0, target / np.where(nat > 0, nat, 1), 1.0)[None, :]
            M = M / M.sum(1, keepdims=True)
            if np.abs((wts[:, None] * M).sum(0) / wts.sum() - target).max() < 1e-12:
                break
        out = {k: M[i] for i, k in enumerate(keys)}
        if diagnostics is not None:
            diagnostics["level_shift_removed"] = (before - target).tolist()
    return out


def bootstrap_hybrid(personas: list[dict], cells: list[dict], option_ids: list[str], *, n_boot: int = 100, seed: int = 0,
                     ridge_alpha: float | str = "cv", prior=None, alpha: float = 0.05) -> dict:
    """Persona bootstrap stratified by province: percentile CI for every province × sex × option share.

    The ridge penalty is selected once on the full sample and held fixed across replicates (it is a tuning choice,
    not part of the sampling variability being estimated).
    """
    rng = np.random.default_rng(seed)
    if ridge_alpha == "cv":
        diag: dict = {}
        hybrid_estimates(personas, cells, option_ids, prior=prior, diagnostics=diag)
        ridge_alpha = diag["ridge_alpha"]
    strata: dict = defaultdict(list)
    for i, p in enumerate(personas):
        strata[p["profile"]["province"]].append(i)
    reps: dict = defaultdict(list)
    for _ in range(n_boot):
        pick = []
        for idx in strata.values():
            pick += list(rng.choice(idx, size=len(idx), replace=True))
        est = hybrid_estimates([personas[i] for i in pick], cells, option_ids, ridge_alpha=ridge_alpha, prior=prior)
        for key, v in est.items():
            reps[key].append(v)
    out = {}
    for key, vs in reps.items():
        a = np.array(vs)
        out[key] = {"lower": np.quantile(a, alpha / 2, axis=0), "upper": np.quantile(a, 1 - alpha / 2, axis=0)}
    return {"intervals": out, "n_boot": n_boot, "method": "persona bootstrap stratified by province (percentile)"}


def gated_estimates(personas: list[dict], cells: list[dict], option_ids: list[str], *,
                    prior: Callable[[str, str], np.ndarray], dev_truth: dict, n_boot: int = 2000, seed: int = 0) -> dict:
    """Adopt persona-based (hybrid) estimates ONLY if they beat the statistical baseline on development data.

    ``dev_truth`` maps (province, sex) -> published distribution for DEVELOPMENT provinces (never the final test).
    The paired difference in TVD (hybrid − baseline) is averaged per province and resampled by province (cluster
    bootstrap). The hybrid is adopted only if the upper 95% bound is below zero; otherwise the baseline is returned and
    the rejection is recorded. Unreliable responses therefore cannot silently replace a better statistical estimate.
    """
    hybrid = hybrid_estimates(personas, cells, option_ids, prior=prior)
    by_prov: dict = defaultdict(list)
    for (p, s), truth in dev_truth.items():
        if (p, s) not in hybrid:
            continue
        t = np.asarray(truth, float) / np.sum(truth)
        base = np.asarray(prior(p, s), float)
        by_prov[p].append(0.5 * np.abs(hybrid[(p, s)] - t).sum() - 0.5 * np.abs(base - t).sum())
    keys = sorted(by_prov)
    evidence = {"development_provinces": len(keys), "rule": "adopt hybrid iff upper 95% bound of mean paired ΔTVD < 0"}
    if len(keys) < 5:
        decision, diff, ci = "baseline", None, None
        evidence["reason"] = "Too few development provinces to test the response source."
    else:
        rng = np.random.default_rng(seed)
        means = np.array([np.mean(by_prov[k]) for k in keys])
        reps = [means[rng.integers(0, len(keys), len(keys))].mean() for _ in range(n_boot)]
        diff, ci = float(means.mean()), [float(np.quantile(reps, 0.025)), float(np.quantile(reps, 0.975))]
        decision = "hybrid" if ci[1] < 0 else "baseline"
        evidence["reason"] = ("Persona responses improved on the baseline on development provinces." if decision == "hybrid" else
                              "Persona responses did not demonstrably improve on the baseline; the baseline is used.")
    evidence.update(mean_delta_tvd=diff, ci95=ci)
    chosen = hybrid if decision == "hybrid" else {k: np.asarray(prior(*k), float) for k in hybrid}
    return {"estimates": chosen, "source": decision, "evidence": evidence}
