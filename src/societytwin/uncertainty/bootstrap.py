"""Rao-Wu rescaled survey bootstrap, MRP poststratification, PPI, and parameter bootstraps."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence
from statistics import NormalDist
from typing import Any

import numpy as np

from societytwin.national.rng import Stream

_NORMAL = NormalDist()


def rao_wu_bootstrap_ci(
    values: Iterable[float],
    weights: Iterable[float],
    strata: Iterable[Any] | None = None,
    *,
    model_draws: Sequence[Sequence[float]] | None = None,
    paraphrase_draws: Sequence[Sequence[float]] | None = None,
    n_boot: int = 500,
    alpha: float = 0.05,
    seed: int = 42,
) -> dict[str, Any]:
    """Compute stratified Rao-Wu (n_h - 1) rescaled bootstrap CIs spanning sampling, model, and prompt variance.

    When `model_draws` (shape n_respondents x K_draws) and/or `paraphrase_draws` (n_respondents x M_prompts)
    are supplied, each replicate draws a Rao-Wu stratum weight rescaling AND resamples a stochastic
    model draw + prompt paraphrase per respondent (when applicable) to decompose total uncertainty.
    """
    y = np.asarray(list(values), dtype=np.float64)
    w = np.asarray(list(weights), dtype=np.float64)
    if y.ndim != 1 or w.ndim != 1 or y.shape != w.shape:
        raise ValueError("values and weights must be 1D sequences of equal length")
    n = int(y.shape[0])
    if n == 0:
        raise ValueError("rao_wu_bootstrap_ci requires at least 1 observation")
    w = np.maximum(0.0, w)
    tot_w = float(np.sum(w))
    if tot_w <= 0.0:
        raise ValueError("Total survey weight must be positive")

    point = float(np.sum(w * y) / tot_w)
    strata_arr = list(strata) if strata is not None else ["all"] * n
    if len(strata_arr) != n:
        raise ValueError("strata length must match values length")

    by_stratum_raw: dict[Any, list[int]] = {}
    for idx, s in enumerate(strata_arr):
        by_stratum_raw.setdefault(s, []).append(idx)
    pooled_singletons: list[int] = []
    by_stratum: dict[Any, list[int]] = {}
    for s, idxs in by_stratum_raw.items():
        if len(idxs) == 1:
            pooled_singletons.extend(idxs)
        else:
            by_stratum[s] = idxs
    if len(pooled_singletons) >= 2:
        by_stratum["__pooled_singletons__"] = pooled_singletons
    elif len(pooled_singletons) == 1:
        by_stratum["__singleton__"] = pooled_singletons
    stratum_indices = {s: np.asarray(idxs, dtype=np.int64) for s, idxs in by_stratum.items()}

    rng = np.random.default_rng(int(Stream("uncertainty:rao_wu", seed).next_u64()))

    # Pre-check optional model/paraphrase grids
    m_grid = np.asarray(model_draws, dtype=np.float64) if model_draws is not None else None
    p_grid = np.asarray(paraphrase_draws, dtype=np.float64) if paraphrase_draws is not None else None
    if m_grid is not None and (m_grid.ndim != 2 or m_grid.shape[0] != n or m_grid.shape[1] < 1):
        raise ValueError("model_draws must have shape (n, k_draws >= 1)")
    if p_grid is not None and (p_grid.ndim != 2 or p_grid.shape[0] != n or p_grid.shape[1] < 1):
        raise ValueError("paraphrase_draws must have shape (n, m_paraphrases >= 1)")

    # Stratified Rao-Wu weight replicates
    w_reps = np.empty((n_boot, n), dtype=np.float64)
    for b in range(n_boot):
        wb = np.empty(n, dtype=np.float64)
        for idxs in stratum_indices.values():
            nh = int(idxs.shape[0])
            if nh <= 1:
                wb[idxs] = w[idxs]
            else:
                # Draw m_h = n_h - 1 with replacement and scale via Rao-Wu (1988) formula
                m_h = nh - 1
                drawn = rng.choice(idxs, size=m_h, replace=True)
                counts = np.bincount(
                    np.searchsorted(idxs, drawn) if np.all(idxs[:-1] <= idxs[1:]) else np.array([int(np.where(idxs == d)[0][0]) for d in drawn]),
                    minlength=nh,
                )
                scale = (nh / float(m_h)) * counts
                # When m_h = n_h - 1, Var(scale) = n_h / (n_h - 1), directly unbiased for SRSWR within stratum
                wb[idxs] = w[idxs] * scale
        w_reps[b] = wb

    def _weighted_means(w_mat: np.ndarray, y_mat: np.ndarray) -> np.ndarray:
        denom = np.sum(w_mat, axis=1)
        safe = denom > 0.0
        out = np.full(w_mat.shape[0], point, dtype=np.float64)
        out[safe] = np.sum(w_mat[safe] * y_mat[safe], axis=1) / denom[safe]
        return out

    base_mat = np.broadcast_to(y, (n_boot, n))
    sampling_reps = _weighted_means(w_reps, base_mat)

    # Model stochasticity deviations centered per respondent (sampling fixed)
    if m_grid is not None:
        col_m = rng.integers(0, m_grid.shape[1], size=(n_boot, n))
        row_idx = np.broadcast_to(np.arange(n), (n_boot, n))
        m_dev = m_grid[row_idx, col_m] - np.mean(m_grid, axis=1)[None, :]
        model_only_reps = _weighted_means(np.broadcast_to(w, (n_boot, n)), base_mat + m_dev)
    else:
        m_dev = np.zeros((n_boot, n), dtype=np.float64)
        model_only_reps = np.full(n_boot, point, dtype=np.float64)

    # Paraphrase perturbation deviations centered per respondent (sampling fixed)
    if p_grid is not None:
        col_p = rng.integers(0, p_grid.shape[1], size=(n_boot, n))
        row_idx = np.broadcast_to(np.arange(n), (n_boot, n))
        p_dev = p_grid[row_idx, col_p] - np.mean(p_grid, axis=1)[None, :]
        para_only_reps = _weighted_means(np.broadcast_to(w, (n_boot, n)), base_mat + p_dev)
    else:
        p_dev = np.zeros((n_boot, n), dtype=np.float64)
        para_only_reps = np.full(n_boot, point, dtype=np.float64)

    total_reps = _weighted_means(w_reps, base_mat + m_dev + p_dev)

    lo_q = 100.0 * (alpha / 2.0)
    hi_q = 100.0 * (1.0 - alpha / 2.0)
    ci_lo = float(np.percentile(total_reps, lo_q))
    ci_hi = float(np.percentile(total_reps, hi_q))

    var_samp = float(np.var(sampling_reps, ddof=1)) if n_boot > 1 else 0.0
    var_mod = float(np.var(model_only_reps, ddof=1)) if (n_boot > 1 and m_grid is not None) else 0.0
    var_para = float(np.var(para_only_reps, ddof=1)) if (n_boot > 1 and p_grid is not None) else 0.0
    var_tot = float(np.var(total_reps, ddof=1)) if n_boot > 1 else 0.0
    comp_sum = var_samp + var_mod + var_para

    return {
        "point_estimate": round(point, 6),
        "n_respondents": n,
        "n_strata": len(stratum_indices),
        "n_boot": n_boot,
        "alpha": alpha,
        "ci_lower": round(ci_lo, 6),
        "ci_upper": round(ci_hi, 6),
        "total_se": round(math.sqrt(max(0.0, var_tot)), 6),
        "sampling_se": round(math.sqrt(max(0.0, var_samp)), 6),
        "model_se": round(math.sqrt(max(0.0, var_mod)), 6),
        "paraphrase_se": round(math.sqrt(max(0.0, var_para)), 6),
        "variance_shares": {
            "sampling": round(var_samp / comp_sum, 4) if comp_sum > 0 else 1.0,
            "model": round(var_mod / comp_sum, 4) if comp_sum > 0 else 0.0,
            "paraphrase": round(var_para / comp_sum, 4) if comp_sum > 0 else 0.0,
        },
    }


def mrp_poststratify(
    design_matrix: np.ndarray,
    outcomes: Iterable[float],
    sample_weights: Iterable[float],
    target_design_matrix: np.ndarray,
    target_pop_weights: Iterable[float],
    *,
    ridge_alpha: float = 5.0,
    clip_unit_interval: bool = True,
) -> dict[str, Any]:
    """Regularized multilevel/ridge regression & poststratification onto TÜİK demographic cell weights."""
    X = np.asarray(design_matrix, dtype=np.float64)
    y = np.asarray(list(outcomes), dtype=np.float64)
    sw = np.maximum(1e-9, np.asarray(list(sample_weights), dtype=np.float64))
    Xt = np.asarray(target_design_matrix, dtype=np.float64)
    tw = np.maximum(0.0, np.asarray(list(target_pop_weights), dtype=np.float64))

    if X.ndim != 2 or Xt.ndim != 2 or X.shape[1] != Xt.shape[1]:
        raise ValueError("design_matrix and target_design_matrix must be 2D with equal feature columns")
    if y.shape != (X.shape[0],) or sw.shape != (X.shape[0],):
        raise ValueError("outcomes and sample_weights must match design_matrix rows")
    if tw.shape != (Xt.shape[0],) or float(np.sum(tw)) <= 0.0:
        raise ValueError("target_pop_weights must match target rows and sum positively")

    # Add unpenalized intercept column at index 0
    X_aug = np.column_stack([np.ones(X.shape[0], dtype=np.float64), X])
    Xt_aug = np.column_stack([np.ones(Xt.shape[0], dtype=np.float64), Xt])
    sw_norm = sw / np.mean(sw)
    W_sqrt = np.sqrt(sw_norm)[:, None]
    Xw = X_aug * W_sqrt
    yw = y * W_sqrt[:, 0]

    pen = np.eye(X_aug.shape[1], dtype=np.float64) * float(ridge_alpha)
    pen[0, 0] = 0.0
    coef = np.linalg.solve(Xw.T @ Xw + pen, Xw.T @ yw)

    cell_preds = Xt_aug @ coef
    if clip_unit_interval:
        cell_preds = np.clip(cell_preds, 0.0, 1.0)
    poststrat_est = float(np.sum(tw * cell_preds) / np.sum(tw))
    unadjusted_est = float(np.sum(sw * y) / np.sum(sw))
    return {
        "poststratified_estimate": round(poststrat_est, 6),
        "raw_weighted_estimate": round(unadjusted_est, 6),
        "poststratification_shift": round(poststrat_est - unadjusted_est, 6),
        "cell_predictions": [round(float(v), 6) for v in cell_preds.tolist()],
        "coefficients": [round(float(v), 6) for v in coef.tolist()],
        "ridge_alpha": float(ridge_alpha),
    }


def prediction_powered_inference(
    synth_preds: Iterable[float],
    real_labels: Iterable[float],
    real_preds: Iterable[float],
    *,
    alpha: float = 0.05,
) -> dict[str, Any]:
    """Prediction-Powered Inference (Angelopoulos et al., 2023) debiasing LLM/model predictions with real anchors."""
    fs = np.asarray(list(synth_preds), dtype=np.float64)
    yr = np.asarray(list(real_labels), dtype=np.float64)
    fr = np.asarray(list(real_preds), dtype=np.float64)
    if fs.size == 0 or yr.size == 0 or yr.shape != fr.shape:
        raise ValueError("Require non-empty synth_preds and aligned non-empty real_labels/real_preds")
    if not (0.0 < alpha < 1.0):
        raise ValueError("alpha must lie in (0, 1)")

    n_synth = int(fs.size)
    n_real = int(yr.size)
    mean_fs = float(np.mean(fs))
    rectifier_terms = yr - fr
    rectifier = float(np.mean(rectifier_terms))
    theta_ppi = mean_fs + rectifier

    var_fs = float(np.var(fs, ddof=1)) / n_synth if n_synth > 1 else 0.0
    var_rec = float(np.var(rectifier_terms, ddof=1)) / n_real if n_real > 1 else 0.0
    se_ppi = math.sqrt(max(0.0, var_fs + var_rec))

    real_only_mean = float(np.mean(yr))
    var_real_only = float(np.var(yr, ddof=1)) / n_real if n_real > 1 else 0.0
    se_real_only = math.sqrt(max(0.0, var_real_only))

    z = _NORMAL.inv_cdf(1.0 - alpha / 2.0)
    return {
        "ppi_estimate": round(theta_ppi, 6),
        "raw_synth_mean": round(mean_fs, 6),
        "bias_rectifier": round(rectifier, 6),
        "real_only_estimate": round(real_only_mean, 6),
        "ppi_se": round(se_ppi, 6),
        "real_only_se": round(se_real_only, 6),
        "variance_reduction_ratio": round(se_ppi / se_real_only, 4) if se_real_only > 0 else 1.0,
        "ci_lower": round(theta_ppi - z * se_ppi, 6),
        "ci_upper": round(theta_ppi + z * se_ppi, 6),
        "alpha": alpha,
        "n_synth": n_synth,
        "n_real": n_real,
    }


def parametric_parameter_bootstrap(
    point_params: np.ndarray,
    cov_or_std: np.ndarray,
    eval_fn: Callable[[np.ndarray], float],
    *,
    n_draws: int = 100,
    alpha: float = 0.10,
    seed: int = 42,
    lower_bounds: np.ndarray | None = None,
    upper_bounds: np.ndarray | None = None,
) -> dict[str, Any]:
    """Propagate parameter estimation covariance through an arbitrary scalar evaluator."""
    mu = np.asarray(point_params, dtype=np.float64)
    cs = np.asarray(cov_or_std, dtype=np.float64)
    if mu.ndim != 1:
        raise ValueError("point_params must be 1D")
    if cs.ndim == 1:
        cov = np.diag(np.square(cs))
    elif cs.ndim == 2 and cs.shape == (mu.shape[0], mu.shape[0]):
        cov = cs
    else:
        raise ValueError("cov_or_std must be 1D std vector or (d, d) covariance matrix")

    rng = np.random.default_rng(int(Stream("uncertainty:param_boot", seed).next_u64()))
    draws = rng.multivariate_normal(mu, cov, size=n_draws)
    if lower_bounds is not None:
        draws = np.maximum(np.asarray(lower_bounds, dtype=np.float64), draws)
    if upper_bounds is not None:
        draws = np.minimum(np.asarray(upper_bounds, dtype=np.float64), draws)

    outputs = np.asarray([float(eval_fn(theta)) for theta in draws], dtype=np.float64)
    point = float(eval_fn(mu))
    return {
        "point": round(point, 6),
        "mean": round(float(np.mean(outputs)), 6),
        "std": round(float(np.std(outputs, ddof=1)) if n_draws > 1 else 0.0, 6),
        "ci_lower": round(float(np.percentile(outputs, 100.0 * (alpha / 2.0))), 6),
        "ci_upper": round(float(np.percentile(outputs, 100.0 * (1.0 - alpha / 2.0))), 6),
        "alpha": alpha,
        "n_draws": n_draws,
    }
