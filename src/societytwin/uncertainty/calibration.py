"""Probability calibration diagnostics (ECE, Brier, NLL) and post-hoc Temperature Scaling."""

from __future__ import annotations

import math
from collections.abc import Iterable

import numpy as np


def softmax(logits: np.ndarray, *, temperature: float = 1.0) -> np.ndarray:
    """Numerically stable row-wise softmax scaled by temperature T > 0."""
    if temperature <= 0.0:
        raise ValueError(f"temperature must be > 0, got {temperature}")
    x = np.asarray(logits, dtype=np.float64) / float(temperature)
    shifted = x - np.max(x, axis=-1, keepdims=True)
    exps = np.exp(shifted)
    return exps / np.sum(exps, axis=-1, keepdims=True)


def negative_log_likelihood(
    logits_or_probs: np.ndarray,
    labels: Iterable[int],
    *,
    from_logits: bool = True,
    temperature: float = 1.0,
) -> float:
    """Compute multi-class negative log-likelihood (cross-entropy)."""
    arr = np.asarray(logits_or_probs, dtype=np.float64)
    y = np.asarray(list(labels), dtype=np.int64)
    if arr.ndim != 2 or y.shape != (arr.shape[0],):
        raise ValueError("logits_or_probs must have shape (N, C) matching labels of length N")
    probs = softmax(arr, temperature=temperature) if from_logits else np.clip(arr, 1e-12, 1.0)
    chosen = np.clip(probs[np.arange(y.shape[0]), y], 1e-12, 1.0)
    return float(-np.mean(np.log(chosen)))


def brier_score(probs: np.ndarray, labels: Iterable[int]) -> float:
    """Compute multi-class Brier score (sum of squared probability errors per item)."""
    p = np.asarray(probs, dtype=np.float64)
    y = np.asarray(list(labels), dtype=np.int64)
    if p.ndim == 1:
        p = np.column_stack([1.0 - p, p])
    if p.ndim != 2 or y.shape != (p.shape[0],):
        raise ValueError("probs must match labels shape")
    one_hot = np.zeros_like(p)
    one_hot[np.arange(y.shape[0]), y] = 1.0
    return float(np.mean(np.sum(np.square(p - one_hot), axis=1)))


def expected_calibration_error(
    probs: np.ndarray,
    labels: Iterable[int],
    *,
    n_bins: int = 10,
) -> float:
    """Compute top-label Expected Calibration Error (ECE) over equal-width confidence bins."""
    p = np.asarray(probs, dtype=np.float64)
    y = np.asarray(list(labels), dtype=np.int64)
    if p.ndim == 1:
        p = np.column_stack([1.0 - p, p])
    if p.ndim != 2 or y.shape != (p.shape[0],) or y.size == 0:
        raise ValueError("Invalid probs/labels for ECE")
    confs = np.max(p, axis=1)
    preds = np.argmax(p, axis=1)
    accs = (preds == y).astype(np.float64)

    edges = np.linspace(0.0, 1.0, n_bins + 1)
    n = float(y.shape[0])
    ece = 0.0
    for idx in range(n_bins):
        lo, hi = edges[idx], edges[idx + 1]
        in_bin = (confs >= lo) & (confs <= hi) if idx == 0 else (confs > lo) & (confs <= hi)
        cnt = int(np.sum(in_bin))
        if cnt > 0:
            ece += (cnt / n) * abs(float(np.mean(accs[in_bin])) - float(np.mean(confs[in_bin])))
    return float(ece)


def fit_temperature_scaling(
    logits: np.ndarray,
    labels: Iterable[int],
    *,
    min_t: float = 0.05,
    max_t: float = 10.0,
    brier_weight: float = 0.0,
    ece_weight: float = 0.0,
    l2_reg: float = 0.0,
) -> dict[str, float]:
    """Fit post-hoc Temperature Scaling T > 0 minimizing calibration NLL (with optional Brier/ECE/L2 regularization)."""
    x = np.asarray(logits, dtype=np.float64)
    y = np.asarray(list(labels), dtype=np.int64)
    if x.ndim != 2 or y.shape != (x.shape[0],) or y.size == 0:
        raise ValueError("logits (N, C) and non-empty labels (N,) required")

    before_probs = softmax(x, temperature=1.0)
    before_nll = negative_log_likelihood(x, y, from_logits=True, temperature=1.0)
    before_ece = expected_calibration_error(before_probs, y)
    before_brier = brier_score(before_probs, y)

    bw = max(0.0, float(brier_weight))
    ew = max(0.0, float(ece_weight))
    reg = max(0.0, float(l2_reg))

    def _loss(log_t: float) -> float:
        t = math.exp(log_t)
        val = negative_log_likelihood(x, y, from_logits=True, temperature=t)
        if bw > 0.0 or ew > 0.0:
            probs_t = softmax(x, temperature=t)
            if bw > 0.0:
                val += bw * brier_score(probs_t, y)
            if ew > 0.0:
                val += ew * expected_calibration_error(probs_t, y)
        if reg > 0.0:
            val += reg * (log_t * log_t)
        return val

    # Coarse log-grid scan followed by golden-section refinement
    grid = np.linspace(math.log(min_t), math.log(max_t), 41)
    vals = [_loss(float(g)) for g in grid]
    best_idx = int(np.argmin(vals))
    a = float(grid[max(0, best_idx - 1)])
    b = float(grid[min(len(grid) - 1, best_idx + 1)])

    phi = (math.sqrt(5.0) - 1.0) / 2.0
    c = b - phi * (b - a)
    d = a + phi * (b - a)
    fc, fd = _loss(c), _loss(d)
    for _ in range(36):
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - phi * (b - a)
            fc = _loss(c)
        else:
            a, c, fc = c, d, fd
            d = a + phi * (b - a)
            fd = _loss(d)

    opt_t = math.exp(0.5 * (a + b))
    after_probs = softmax(x, temperature=opt_t)
    after_nll = negative_log_likelihood(x, y, from_logits=True, temperature=opt_t)
    after_ece = expected_calibration_error(after_probs, y)
    after_brier = brier_score(after_probs, y)

    return {
        "temperature": round(opt_t, 6),
        "n_calib": int(y.shape[0]),
        "before_nll": round(before_nll, 6),
        "after_nll": round(after_nll, 6),
        "before_ece": round(before_ece, 6),
        "after_ece": round(after_ece, 6),
        "before_brier": round(before_brier, 6),
        "after_brier": round(after_brier, 6),
    }


def apply_temperature_scaling(logits: np.ndarray, temperature: float) -> np.ndarray:
    """Return calibrated class probability matrix using fitted temperature T > 0."""
    return softmax(logits, temperature=temperature)


def pinball_loss(y_true: Iterable[float], y_pred: Iterable[float], quantile: float) -> float:
    """Compute mean pinball (tick) quantile loss at level q in (0, 1)."""
    if not (0.0 < quantile < 1.0):
        raise ValueError(f"quantile must lie in (0, 1), got {quantile}")
    yt = np.asarray(list(y_true), dtype=np.float64)
    yp = np.asarray(list(y_pred), dtype=np.float64)
    if yt.shape != yp.shape or yt.size == 0:
        raise ValueError("y_true and y_pred must be non-empty 1D arrays of equal length")
    diff = yt - yp
    return float(np.mean(np.where(diff >= 0.0, quantile * diff, (quantile - 1.0) * diff)))


def jensen_shannon_divergence(p: Iterable[float], q: Iterable[float]) -> float:
    """Compute Jensen-Shannon divergence (base-2, bounded in [0, 1]) between two nonnegative distributions."""
    pa = np.maximum(0.0, np.asarray(list(p), dtype=np.float64))
    qa = np.maximum(0.0, np.asarray(list(q), dtype=np.float64))
    if pa.shape != qa.shape or pa.size == 0:
        raise ValueError("p and q must be non-empty arrays of equal shape")
    sp, sq = float(np.sum(pa)), float(np.sum(qa))
    if sp <= 0.0 or sq <= 0.0:
        raise ValueError("Distributions must have positive total mass")
    pn = pa / sp
    qn = qa / sq
    mn = 0.5 * (pn + qn)

    def _kl(a: np.ndarray, m: np.ndarray) -> float:
        mask = (a > 0.0) & (m > 0.0)
        return float(np.sum(a[mask] * np.log2(a[mask] / m[mask])))

    return max(0.0, 0.5 * _kl(pn, mn) + 0.5 * _kl(qn, mn))


def total_variation_distance(p: Iterable[float], q: Iterable[float]) -> float:
    """Compute Total Variation Distance 0.5 * sum(|p_i - q_i|) in [0, 1]."""
    pa = np.maximum(0.0, np.asarray(list(p), dtype=np.float64))
    qa = np.maximum(0.0, np.asarray(list(q), dtype=np.float64))
    if pa.shape != qa.shape or pa.size == 0:
        raise ValueError("p and q must be non-empty arrays of equal shape")
    sp, sq = float(np.sum(pa)), float(np.sum(qa))
    if sp <= 0.0 or sq <= 0.0:
        raise ValueError("Distributions must have positive total mass")
    return float(0.5 * np.sum(np.abs((pa / sp) - (qa / sq))))
