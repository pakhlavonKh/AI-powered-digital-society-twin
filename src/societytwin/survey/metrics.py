"""Distribution-accuracy metrics for categorical survey and population distributions.

All functions take two non-negative vectors over the SAME ordered categories and normalise them. No function returns a
pass/fail verdict or an "accuracy %": thresholds are research targets reported next to the measured value.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

METRIC_DEFINITIONS = {
    "tvd": "Total variation distance ½Σ|p−q| (0 = identical, 1 = disjoint): the share of probability mass to move.",
    "jsd": "Jensen–Shannon divergence, base 2 (0..1): symmetric and finite with empty cells.",
    "mae_pp": "Mean absolute error over category shares, in percentage points (depends on the number of categories).",
    "rmse_pp": "Root mean squared error over category shares, in percentage points (weights large errors).",
    "max_pp": "Largest absolute category error, percentage points.",
    "overlap": "Distribution overlap Σ min(p, q) = 1 − TVD.",
    "wasserstein": "Wasserstein-1 on an ordinal scale with unit spacing (only for ordered categories).",
}


def normalise(v: Sequence[float]) -> np.ndarray:
    a = np.asarray(v, dtype=float)
    if (a < 0).any():
        raise ValueError("distributions must be non-negative")
    s = a.sum()
    if s <= 0:
        raise ValueError("distribution has no mass")
    return a / s


def tvd(p, q) -> float:
    return 0.5 * float(np.abs(normalise(p) - normalise(q)).sum())


def jsd(p, q) -> float:
    p, q = normalise(p), normalise(q)
    m = 0.5 * (p + q)

    def kl(a, b):
        mask = a > 0
        return float((a[mask] * np.log2(a[mask] / b[mask])).sum())

    return 0.5 * kl(p, m) + 0.5 * kl(q, m)


def distribution_metrics(reference, estimate, *, ordinal: bool = False) -> dict[str, float]:
    p, q = normalise(reference), normalise(estimate)
    diff = np.abs(p - q)
    out = {"tvd": 0.5 * float(diff.sum()), "jsd": jsd(p, q), "mae_pp": 100 * float(diff.mean()),
           "rmse_pp": 100 * float(np.sqrt(((p - q) ** 2).mean())), "max_pp": 100 * float(diff.max()),
           "overlap": float(np.minimum(p, q).sum())}
    if ordinal:
        out["wasserstein"] = float(np.abs(np.cumsum(p) - np.cumsum(q)).sum())
    return out


def pearson(x, y) -> float | None:
    x, y = np.asarray(x, float), np.asarray(y, float)
    if len(x) < 3 or x.std() == 0 or y.std() == 0:
        return None
    return float(np.corrcoef(x, y)[0, 1])


def spearman(x, y) -> float | None:
    x, y = np.asarray(x, float), np.asarray(y, float)
    if len(x) < 3:
        return None
    return pearson(np.argsort(np.argsort(x)), np.argsort(np.argsort(y)))


def cramers_v(table) -> float:
    t = np.asarray(table, dtype=float)
    t = t[t.sum(1) > 0][:, t.sum(0) > 0]
    n = t.sum()
    if n <= 0 or min(t.shape) < 2:
        return 0.0
    exp = np.outer(t.sum(1), t.sum(0)) / n
    chi2 = float((((t - exp) ** 2) / exp).sum())
    return math.sqrt(chi2 / (n * (min(t.shape) - 1)))


def percentile_ci(samples, alpha: float = 0.05) -> tuple[float, float]:
    s = np.asarray(samples, float)
    return float(np.quantile(s, alpha / 2)), float(np.quantile(s, 1 - alpha / 2))


def cluster_bootstrap(values_by_cluster: dict, stat, *, n_boot: int = 2000, seed: int = 0, alpha: float = 0.05):
    """Percentile CI of ``stat(list_of_cluster_values)`` resampling whole clusters (e.g. provinces) with replacement."""
    keys = sorted(values_by_cluster)
    rng = np.random.default_rng(seed)
    point = stat([values_by_cluster[k] for k in keys])
    reps = []
    for _ in range(n_boot):
        pick = rng.integers(0, len(keys), len(keys))
        reps.append(stat([values_by_cluster[keys[i]] for i in pick]))
    lo, hi = percentile_ci(reps, alpha)
    return {"point": float(point), "ci95": [lo, hi], "n_clusters": len(keys), "n_boot": n_boot, "method": "cluster percentile bootstrap"}
