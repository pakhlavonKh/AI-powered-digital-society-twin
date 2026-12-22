"""Hurdle (saturation + continuous) split-conformal fill-rate intervals."""

from __future__ import annotations

import numpy as np

from scenarios.placement.calibration import (
    fit_hurdle_fill_conformal,
    predict_hurdle_fill_intervals,
)


def _synthetic_year(rng: np.random.Generator, year: int, n: int, full_share: float) -> dict:
    p_full = rng.uniform(0.02, 0.98, size=n)
    # Saturation drawn from a slightly shifted, but informative, version of p_full.
    is_full = rng.uniform(size=n) < np.clip(0.5 * p_full + 0.5 * full_share, 0.0, 1.0)
    obs = np.where(is_full, 1.0, rng.uniform(0.0, 0.95, size=n))
    pred = np.clip(p_full + rng.normal(0.0, 0.1, size=n), 0.0, 1.0)
    scales = np.full(n, 0.25)
    return {
        "year": year,
        "fill_obs": obs.tolist(),
        "fill_pred": pred.tolist(),
        "fill_scales": scales.tolist(),
        "fill_p_full": p_full.tolist(),
    }


def test_hurdle_conformal_covers_under_year_shift() -> None:
    rng = np.random.default_rng(7)
    calib = [_synthetic_year(rng, y, 300, fs) for y, fs in ((2022, 0.9), (2023, 0.8), (2024, 0.95))]
    cal = fit_hurdle_fill_conformal(calib, alpha=0.10)
    assert cal is not None
    assert cal["method"] == "hurdle_split_conformal"
    assert cal["calibration_years"] == [2022, 2023, 2024]
    assert abs(cal["alpha_hurdle"] + cal["alpha_continuous"] - 0.10) < 1e-9

    test = _synthetic_year(rng, 2025, 2000, 0.85)
    ivs = predict_hurdle_fill_intervals(cal, test["fill_pred"], test["fill_scales"], test["fill_p_full"])
    covered = [iv["lower"] - 1e-9 <= y <= iv["upper"] + 1e-9 for iv, y in zip(ivs, test["fill_obs"])]
    assert np.mean(covered) >= 0.85
    for iv in ivs:
        assert 0.0 <= iv["lower"] <= iv["upper"] <= 1.0


def test_hurdle_conformal_degenerate_saturated_calibration_never_empty() -> None:
    # Fully saturated calibration year: no not-full rows -> continuous quantile is undefined (+inf).
    ev = {"year": 2024, "fill_obs": [1.0] * 20, "fill_pred": [1.0] * 20,
          "fill_scales": [0.1] * 20, "fill_p_full": [0.98] * 20}
    cal = fit_hurdle_fill_conformal([ev], alpha=0.10)
    assert cal is not None and cal["q_continuous"] is None and cal["n_calib_not_full"] == 0
    ivs = predict_hurdle_fill_intervals(cal, [1.0, 0.3], [0.1, 0.1], [0.98, 0.02])
    assert ivs[0]["upper"] == 1.0
    # Low saturation probability falls back to the not-full branch with a full-width continuous band.
    assert ivs[1]["lower"] == 0.0
    assert fit_hurdle_fill_conformal([], alpha=0.10) is None


def test_hurdle_conformal_covers_osym_over_quota_fill_above_one() -> None:
    # ÖSYM places tied last-score candidates above quota, so realized fill rates reach ~1.03.
    rng = np.random.default_rng(11)
    n = 400
    obs = np.where(rng.uniform(size=n) < 0.5, 1.0, 1.0 + rng.uniform(0.0, 0.035, size=n))
    ev = {"year": 2024, "fill_obs": obs.tolist(), "fill_pred": [1.0] * n,
          "fill_scales": [0.1] * n, "fill_p_full": [0.95] * n}
    cal = fit_hurdle_fill_conformal([ev], alpha=0.10)
    assert cal is not None and cal["q_over_quota"] is not None and cal["q_over_quota"] > 0.02
    test_obs = 1.0 + rng.uniform(0.0, 0.035, size=n)
    ivs = predict_hurdle_fill_intervals(cal, [1.0] * n, [0.1] * n, [0.95] * n)
    covered = [iv["lower"] <= y <= iv["upper"] for iv, y in zip(ivs, test_obs)]
    assert np.mean(covered) >= 0.85
    assert all(iv["upper"] > 1.0 for iv in ivs)
