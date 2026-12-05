"""Split Conformal Prediction and Conformalized Quantile Regression (CQR) utilities."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

import numpy as np


@dataclass(frozen=True)
class ConformalCalibrator:
    """Distribution-free finite-sample conformal residual quantile calibrator."""

    method: Literal["split_conformal", "normalized_split_conformal", "cqr"]
    alpha: float
    q_hat: float
    n_calib: int
    clip_low: float | None = None
    clip_high: float | None = None

    @property
    def nominal_coverage(self) -> float:
        return round(1.0 - self.alpha, 6)

    def to_dict(self) -> dict:
        return {
            "method": self.method,
            "alpha": self.alpha,
            "nominal_coverage": self.nominal_coverage,
            "q_hat": self.q_hat,
            "n_calib": self.n_calib,
            "clip_low": self.clip_low,
            "clip_high": self.clip_high,
        }


def _finite_sample_quantile(scores: np.ndarray, alpha: float) -> float:
    """Compute exact (n + 1)(1 - alpha) / n finite-sample conformal quantile."""
    if not (0.0 < alpha < 1.0):
        raise ValueError(f"alpha must lie in (0, 1), got {alpha}")
    n = int(scores.shape[0])
    if n < 1:
        raise ValueError("Conformal calibration requires at least 1 residual")
    level = min(1.0, ((n + 1) * (1.0 - alpha)) / n)
    sorted_scores = np.sort(scores)
    # Use higher order statistic so empirical coverage >= 1 - alpha holds conservatively
    idx = min(n - 1, max(0, math.ceil(level * n) - 1))
    return float(sorted_scores[idx])


def _as_1d_float(values: Iterable[float], name: str) -> np.ndarray:
    arr = np.asarray(list(values), dtype=np.float64)
    if arr.ndim != 1:
        raise ValueError(f"{name} must be 1-dimensional")
    if arr.size > 0 and not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} contains non-finite values")
    return arr


def fit_split_conformal(
    y_true: Iterable[float],
    y_pred: Iterable[float],
    *,
    scale: Iterable[float] | None = None,
    alpha: float = 0.10,
    min_scale: float = 1e-6,
    clip_low: float | None = None,
    clip_high: float | None = None,
) -> ConformalCalibrator:
    """Calibrate split conformal or scale-normalized split conformal intervals."""
    yt = _as_1d_float(y_true, "y_true")
    yp = _as_1d_float(y_pred, "y_pred")
    if yt.shape != yp.shape:
        raise ValueError(f"Shape mismatch between y_true {yt.shape} and y_pred {yp.shape}")
    abs_err = np.abs(yt - yp)
    if scale is not None:
        sc = np.maximum(min_scale, _as_1d_float(scale, "scale"))
        if sc.shape != yt.shape:
            raise ValueError(f"Shape mismatch between scale {sc.shape} and y_true {yt.shape}")
        scores = abs_err / sc
        method: Literal["split_conformal", "normalized_split_conformal"] = "normalized_split_conformal"
    else:
        scores = abs_err
        method = "split_conformal"
    q_hat = _finite_sample_quantile(scores, alpha)
    return ConformalCalibrator(
        method=method,
        alpha=alpha,
        q_hat=round(q_hat, 8),
        n_calib=int(yt.shape[0]),
        clip_low=clip_low,
        clip_high=clip_high,
    )


def predict_conformal_interval(
    calibrator: ConformalCalibrator,
    y_pred: Iterable[float],
    *,
    scale: Iterable[float] | None = None,
    min_scale: float = 1e-6,
) -> list[dict[str, float]]:
    """Construct calibrated [lower, upper] prediction intervals around point forecasts."""
    yp = _as_1d_float(y_pred, "y_pred")
    if calibrator.method == "normalized_split_conformal":
        if scale is None:
            raise ValueError("scale is required for normalized_split_conformal calibrator")
        sc = np.maximum(min_scale, _as_1d_float(scale, "scale"))
        if sc.shape != yp.shape:
            raise ValueError("scale shape must match y_pred")
        half = calibrator.q_hat * sc
    else:
        half = np.full_like(yp, calibrator.q_hat)

    lo = yp - half
    hi = yp + half
    if calibrator.clip_low is not None:
        lo = np.maximum(calibrator.clip_low, lo)
        hi = np.maximum(calibrator.clip_low, hi)
    if calibrator.clip_high is not None:
        lo = np.minimum(calibrator.clip_high, lo)
        hi = np.minimum(calibrator.clip_high, hi)
    return [
        {
            "point": float(p),
            "lower": float(l),
            "upper": float(u),
            "half_width": float(0.5 * (u - l)),
        }
        for p, l, u in zip(yp.tolist(), lo.tolist(), hi.tolist())
    ]


def fit_cqr_calibrator(
    y_true: Iterable[float],
    q_low_pred: Iterable[float],
    q_high_pred: Iterable[float],
    *,
    alpha: float = 0.10,
    clip_low: float | None = None,
    clip_high: float | None = None,
) -> ConformalCalibrator:
    """Calibrate Conformalized Quantile Regression (Romano et al., 2019) nonconformity scores."""
    yt = _as_1d_float(y_true, "y_true")
    ql = _as_1d_float(q_low_pred, "q_low_pred")
    qh = _as_1d_float(q_high_pred, "q_high_pred")
    if not (yt.shape == ql.shape == qh.shape):
        raise ValueError("y_true, q_low_pred, and q_high_pred must have matching 1D shapes")
    ql_eff = np.minimum(ql, qh)
    qh_eff = np.maximum(ql, qh)
    scores = np.maximum(ql_eff - yt, yt - qh_eff)
    q_hat = _finite_sample_quantile(scores, alpha)
    return ConformalCalibrator(
        method="cqr",
        alpha=alpha,
        q_hat=round(q_hat, 8),
        n_calib=int(yt.shape[0]),
        clip_low=clip_low,
        clip_high=clip_high,
    )


def predict_cqr_interval(
    calibrator: ConformalCalibrator,
    q_low_pred: Iterable[float],
    q_high_pred: Iterable[float],
    *,
    q_med_pred: Iterable[float] | None = None,
) -> list[dict[str, float]]:
    """Apply CQR margin adjustment [q_low - q_hat, q_high + q_hat] to quantile forecasts."""
    ql = _as_1d_float(q_low_pred, "q_low_pred")
    qh = _as_1d_float(q_high_pred, "q_high_pred")
    if ql.shape != qh.shape:
        raise ValueError("q_low_pred and q_high_pred must have matching shapes")
    ql_eff = np.minimum(ql, qh)
    qh_eff = np.maximum(ql, qh)
    lo = ql_eff - calibrator.q_hat
    hi = qh_eff + calibrator.q_hat
    if calibrator.clip_low is not None:
        lo = np.maximum(calibrator.clip_low, lo)
        hi = np.maximum(calibrator.clip_low, hi)
    if calibrator.clip_high is not None:
        lo = np.minimum(calibrator.clip_high, lo)
        hi = np.minimum(calibrator.clip_high, hi)
    pts = _as_1d_float(q_med_pred, "q_med_pred") if q_med_pred is not None else 0.5 * (lo + hi)
    return [
        {
            "point": float(p),
            "lower": float(l),
            "upper": float(u),
            "width": float(max(0.0, u - l)),
        }
        for p, l, u in zip(pts.tolist(), lo.tolist(), hi.tolist())
    ]


def conformal_coverage_diagnostics(
    y_true: Iterable[float],
    lower: Iterable[float],
    upper: Iterable[float],
    *,
    alpha: float = 0.10,
) -> dict[str, float | int]:
    """Compute PICP, MPIW, and coverage gap against nominal 1 - alpha target."""
    yt = _as_1d_float(y_true, "y_true")
    lo = _as_1d_float(lower, "lower")
    hi = _as_1d_float(upper, "upper")
    if not (yt.shape == lo.shape == hi.shape):
        raise ValueError("y_true, lower, and upper must have equal shapes")
    n = int(yt.shape[0])
    if n == 0:
        return {
            "n_eval": 0,
            "nominal_coverage": round(1.0 - alpha, 6),
            "picp": 0.0,
            "mpiw": 0.0,
            "coverage_gap": 0.0,
        }
    covered = (yt >= lo - 1e-12) & (yt <= hi + 1e-12)
    picp = float(np.mean(covered))
    mpiw = float(np.mean(np.maximum(0.0, hi - lo)))
    nominal = 1.0 - alpha
    return {
        "n_eval": n,
        "nominal_coverage": round(nominal, 6),
        "picp": round(picp, 6),
        "mpiw": round(mpiw, 6),
        "coverage_gap": round(picp - nominal, 6),
    }
