"""Regularized Quantile Regression and Conformalized Quantile Regression (CQR) over TÜİK panels."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np

from societytwin.uncertainty.calibration import (
    jensen_shannon_divergence,
    pinball_loss,
    total_variation_distance,
)
from societytwin.uncertainty.conformal import (
    conformal_coverage_diagnostics,
    fit_cqr_calibrator,
    predict_cqr_interval,
)

from .cohort_component import (
    AGE_BANDS,
    SEXES,
    TuikDemographicPanel,
    _latest_indicator,
    load_tuik_demographic_panel,
    project_cohort_component,
)


@dataclass(frozen=True)
class QuantileRidgeModel:
    """L2-regularized quantile regression model trained via Huber-smoothed IRLS."""

    quantile: float
    weights: np.ndarray
    feature_mean: np.ndarray
    feature_std: np.ndarray
    ridge_alpha: float

    def predict(self, features: np.ndarray) -> np.ndarray:
        X = np.asarray(features, dtype=np.float64)
        if X.ndim == 1:
            X = X[None, :]
        Z = (X - self.feature_mean) / self.feature_std
        X_aug = np.column_stack([np.ones(Z.shape[0], dtype=np.float64), Z])
        return X_aug @ self.weights


def fit_quantile_ridge(
    features: np.ndarray,
    targets: np.ndarray,
    *,
    quantile: float = 0.50,
    ridge_alpha: float = 10.0,
    n_iter: int = 35,
    eps: float = 1e-4,
) -> QuantileRidgeModel:
    """Fit L2-regularized linear quantile regression using IRLS with Huber threshold epsilon."""
    if not (0.0 < quantile < 1.0):
        raise ValueError(f"quantile must lie in (0, 1), got {quantile}")
    X = np.asarray(features, dtype=np.float64)
    y = np.asarray(targets, dtype=np.float64)
    if X.ndim != 2 or y.shape != (X.shape[0],) or X.shape[0] < 3:
        raise ValueError("Require 2D feature matrix (>= 3 rows) matching 1D targets")

    mean = np.mean(X, axis=0)
    std = np.where(np.std(X, axis=0) > 1e-9, np.std(X, axis=0), 1.0)
    Z = (X - mean) / std
    X_aug = np.column_stack([np.ones(Z.shape[0], dtype=np.float64), Z])

    pen = np.eye(X_aug.shape[1], dtype=np.float64) * float(ridge_alpha)
    pen[0, 0] = 0.0  # Do not shrink intercept

    # Initialize from OLS/Ridge solution
    beta = np.linalg.solve(X_aug.T @ X_aug + pen, X_aug.T @ y)
    for _ in range(n_iter):
        res = y - (X_aug @ beta)
        asym = np.where(res >= 0.0, quantile, 1.0 - quantile)
        w = asym / np.maximum(eps, np.abs(res))
        Xw = X_aug * w[:, None]
        beta_next = np.linalg.solve(Xw.T @ X_aug + pen, Xw.T @ y)
        if float(np.max(np.abs(beta_next - beta))) < 1e-7:
            beta = beta_next
            break
        beta = beta_next

    return QuantileRidgeModel(
        quantile=float(quantile),
        weights=beta,
        feature_mean=mean,
        feature_std=std,
        ridge_alpha=float(ridge_alpha),
    )


def predict_quantile_ridge(model: QuantileRidgeModel, features: np.ndarray) -> np.ndarray:
    return model.predict(features)


def fit_quantile_lightgbm(
    features: np.ndarray,
    targets: np.ndarray,
    *,
    quantile: float = 0.50,
    n_estimators: int = 80,
    learning_rate: float = 0.06,
    min_child_samples: int = 8,
    random_state: int = 42,
):
    """Fit LightGBM gradient-boosted quantile regressor when ``lightgbm`` is installed."""
    import lightgbm as lgb

    if not (0.0 < quantile < 1.0):
        raise ValueError(f"quantile must lie in (0, 1), got {quantile}")
    X = np.asarray(features, dtype=np.float64)
    y = np.asarray(targets, dtype=np.float64)
    model = lgb.LGBMRegressor(
        objective="quantile",
        alpha=float(quantile),
        n_estimators=int(n_estimators),
        learning_rate=float(learning_rate),
        min_child_samples=max(2, min(int(min_child_samples), max(2, X.shape[0] // 4))),
        num_leaves=15,
        random_state=int(random_state),
        verbosity=-1,
    )
    model.fit(X, y)
    return model


def _province_year_features(
    panel: TuikDemographicPanel,
    province_code: str,
    year: int,
    *,
    cc_proj: dict[str, Any] | None = None,
) -> np.ndarray | None:
    """Build strictly ex-ante predictors for provincial log-growth rate year -> year + 1."""
    tot_t = panel.totals.get((province_code, year))
    tot_prev = panel.totals.get((province_code, year - 1))
    if not tot_t or tot_t <= 0.0 or not tot_prev or tot_prev <= 0.0:
        return None
    cells = panel.age_sex.get((province_code, year))
    if not cells:
        return None

    cc = cc_proj or project_cohort_component(panel, province_code, year, horizon=1)
    cc_log_growth = math.log(max(1e-6, float(cc["projected_total"]) / tot_t))
    lag_log_growth = math.log(tot_t / tot_prev)
    cbr = _latest_indicator(panel, province_code, year, "crude_birth_rate", 12.0) / 1000.0
    cdr = _latest_indicator(panel, province_code, year, "crude_death_rate", 5.8) / 1000.0
    natural_rate = cbr - cdr
    mig_rate = _latest_indicator(panel, province_code, year, "internal_net_migration_rate", 0.0) / 1000.0
    tfr = _latest_indicator(panel, province_code, year, "total_fertility_rate", 1.7)
    ya_pop = sum(
        float(cells.get((AGE_BANDS[idx], sex), 0.0))
        for idx in (3, 4, 5, 6)
        for sex in SEXES
    )
    ya_share = ya_pop / max(1.0, tot_t)
    seniors_pop = sum(
        float(cells.get((band, sex), 0.0))
        for band in ("65_69", "70_74", "75_79", "80_84", "85_89", "90_plus")
        for sex in SEXES
    )
    senior_share = seniors_pop / max(1.0, tot_t)

    return np.asarray(
        [
            lag_log_growth,
            cc_log_growth,
            mig_rate,
            natural_rate,
            tfr,
            ya_share,
            senior_share,
            math.log(tot_t),
        ],
        dtype=np.float64,
    )


def _collect_transition_rows(
    panel: TuikDemographicPanel,
    target_years: list[int],
) -> tuple[np.ndarray, np.ndarray, list[dict[str, Any]]]:
    feats: list[np.ndarray] = []
    targets: list[float] = []
    meta: list[dict[str, Any]] = []

    for tgt_yr in sorted(target_years):
        base_yr = tgt_yr - 1
        for code in panel.provinces:
            tot_next = panel.totals.get((code, tgt_yr))
            tot_base = panel.totals.get((code, base_yr))
            if not tot_next or not tot_base or tot_base <= 0.0 or tot_next <= 0.0:
                continue
            cc = project_cohort_component(panel, code, base_yr, horizon=1)
            x = _province_year_features(panel, code, base_yr, cc_proj=cc)
            if x is None:
                continue
            y_log_growth = math.log(tot_next / tot_base)
            feats.append(x)
            targets.append(y_log_growth)
            meta.append({
                "province_code": code,
                "base_year": base_yr,
                "target_year": tgt_yr,
                "base_total": float(tot_base),
                "actual_total": float(tot_next),
                "cc_projected_total": float(cc["projected_total"]),
                "cc_shares": cc["age_sex_shares"],
            })
    if not feats:
        raise ValueError(f"No valid province-year transitions found for target_years={target_years}")
    return np.vstack(feats), np.asarray(targets, dtype=np.float64), meta


def _fit_quantile_triplet_and_cqr(
    tuik_package_dir: Path | str,
    *,
    train_end_year: int,
    calibration_year: int,
    alpha: float,
    ridge_alpha: float,
    model_backend: Literal["ridge", "lightgbm"],
) -> tuple[Any, Any, Any, Any, list[int]]:
    """Train ex-ante lower/median/upper quantile regressors and CQR calibrator strictly <= calibration_year."""
    panel_train = load_tuik_demographic_panel(
        tuik_package_dir,
        as_of_year=train_end_year,
        include_official_projections=False,
    )
    train_target_years = [
        yr
        for yr in panel_train.years
        if yr <= train_end_year and (yr - 1) in panel_train.years and (yr - 2) in panel_train.years
    ]
    if not train_target_years:
        raise ValueError(f"Insufficient consecutive years <= {train_end_year} for lag features and training targets")

    X_train, y_train, _ = _collect_transition_rows(panel_train, train_target_years)

    q_lo_level = 0.5 * alpha
    q_hi_level = 1.0 - 0.5 * alpha
    if model_backend == "lightgbm":
        m_low = fit_quantile_lightgbm(X_train, y_train, quantile=q_lo_level)
        m_med = fit_quantile_lightgbm(X_train, y_train, quantile=0.50)
        m_high = fit_quantile_lightgbm(X_train, y_train, quantile=q_hi_level)
    elif model_backend == "ridge":
        m_low = fit_quantile_ridge(X_train, y_train, quantile=q_lo_level, ridge_alpha=ridge_alpha)
        m_med = fit_quantile_ridge(X_train, y_train, quantile=0.50, ridge_alpha=ridge_alpha)
        m_high = fit_quantile_ridge(X_train, y_train, quantile=q_hi_level, ridge_alpha=ridge_alpha)
    else:
        raise ValueError(f"Unsupported model_backend={model_backend!r}")

    panel_cal = load_tuik_demographic_panel(
        tuik_package_dir,
        as_of_year=calibration_year,
        include_official_projections=False,
    )
    X_cal, y_cal, _ = _collect_transition_rows(panel_cal, [calibration_year])
    ql_c = m_low.predict(X_cal)
    qh_c = m_high.predict(X_cal)
    cqr_cal = fit_cqr_calibrator(y_cal, np.minimum(ql_c, qh_c), np.maximum(ql_c, qh_c), alpha=alpha)
    return m_low, m_med, m_high, cqr_cal, train_target_years


def _compute_forecast_error_metrics(
    actuals: Sequence[float],
    preds: Sequence[float],
) -> dict[str, float]:
    """Compute uniform province-level population error metrics (no division by zero)."""
    act = np.asarray(actuals, dtype=np.float64)
    prd = np.asarray(preds, dtype=np.float64)
    err = prd - act
    abs_err = np.abs(err)
    denom = np.maximum(1.0, act)
    pct_err = 100.0 * abs_err / denom
    sum_act = max(1.0, float(np.sum(act)))
    return {
        "mae_persons": round(float(np.mean(abs_err)), 1),
        "rmse_persons": round(float(np.sqrt(np.mean(np.square(err)))), 1),
        "mape_pct": round(float(np.mean(pct_err)), 4),
        "wape_pct": round(100.0 * float(np.sum(abs_err)) / sum_act, 4),
        "mean_signed_error_persons": round(float(np.mean(err)), 1),
    }


def forecast_tuik_demographics_prospective(
    tuik_package_dir: Path | str,
    *,
    as_of_year: int = 2025,
    alpha: float = 0.10,
    ridge_alpha: float = 8.0,
    model_backend: Literal["ridge", "lightgbm"] = "ridge",
) -> dict[str, Any]:
    """Generate genuine ex-ante next-year CQR forecasts standing strictly at ``as_of_year``."""
    train_end_year = int(as_of_year) - 1
    calibration_year = int(as_of_year)
    target_year = int(as_of_year) + 1
    m_low, m_med, m_high, cqr_cal, train_target_years = _fit_quantile_triplet_and_cqr(
        tuik_package_dir,
        train_end_year=train_end_year,
        calibration_year=calibration_year,
        alpha=alpha,
        ridge_alpha=ridge_alpha,
        model_backend=model_backend,
    )
    panel_as_of = load_tuik_demographic_panel(
        tuik_package_dir,
        as_of_year=as_of_year,
        include_official_projections=True,
    )
    feats: list[np.ndarray] = []
    meta_rows: list[dict[str, Any]] = []
    for code in panel_as_of.provinces:
        tot_base = panel_as_of.totals.get((code, as_of_year))
        tot_prev = panel_as_of.totals.get((code, as_of_year - 1))
        if not tot_base or tot_base <= 0.0:
            continue
        cc = project_cohort_component(panel_as_of, code, as_of_year, horizon=1)
        x = _province_year_features(panel_as_of, code, as_of_year, cc_proj=cc)
        if x is None:
            continue
        prev_growth_pred = (
            float(tot_base) * (float(tot_base) / float(tot_prev))
            if (tot_prev and tot_prev > 0.0)
            else float(tot_base)
        )
        feats.append(x)
        meta_rows.append(
            {
                "province_code": code,
                "base_total": float(tot_base),
                "locf_predicted_total": float(tot_base),
                "prev_growth_predicted_total": prev_growth_pred,
                "cc_projected_total": float(cc["projected_total"]),
                "tuik_official_projection": panel_as_of.official_projections.get((code, target_year)),
            }
        )
    if not feats:
        raise ValueError(f"No provinces available at as_of_year={as_of_year} for prospective forecast.")

    X_fut = np.vstack(feats)
    ql = m_low.predict(X_fut)
    qm = m_med.predict(X_fut)
    qh = m_high.predict(X_fut)
    ql_ord = np.minimum(ql, np.minimum(qm, qh))
    qh_ord = np.maximum(qh, np.maximum(qm, ql))
    qm_ord = np.clip(qm, ql_ord, qh_ord)
    ivs = predict_cqr_interval(cqr_cal, ql_ord, qh_ord, q_med_pred=qm_ord)

    province_forecasts: list[dict[str, Any]] = []
    for row, iv in zip(meta_rows, ivs):
        base_tot = row["base_total"]
        province_forecasts.append(
            {
                "province_code": row["province_code"],
                "base_total": round(base_tot, 1),
                "predicted_total": round(base_tot * math.exp(iv["point"]), 1),
                "ci_lower": round(base_tot * math.exp(iv["lower"]), 1),
                "ci_upper": round(base_tot * math.exp(iv["upper"]), 1),
                "locf_predicted_total": round(row["locf_predicted_total"], 1),
                "prev_growth_predicted_total": round(row["prev_growth_predicted_total"], 1),
                "cc_only_predicted_total": round(row["cc_projected_total"], 1),
                "tuik_official_projection": round(row["tuik_official_projection"], 1)
                if row["tuik_official_projection"] is not None
                else None,
            }
        )
    return {
        "temporal_protocol": {
            "train_target_years": train_target_years,
            "train_end_year": train_end_year,
            "calibration_year": calibration_year,
            "as_of_year": int(as_of_year),
            "target_year": target_year,
            "future_leakage_prevented": True,
        },
        "model_backend": model_backend,
        "alpha": float(alpha),
        "cqr_calibrator": cqr_cal.to_dict(),
        "n_provinces": len(province_forecasts),
        "province_forecasts": province_forecasts,
    }


def forecast_tuik_demographics_backtest(
    tuik_package_dir: Path | str,
    *,
    train_end_year: int = 2023,
    calibration_year: int = 2024,
    test_year: int = 2025,
    alpha: float = 0.10,
    ridge_alpha: float = 8.0,
    model_backend: Literal["ridge", "lightgbm"] = "ridge",
) -> dict[str, Any]:
    """Ex-ante rolling demographic backtest using Cohort-Component + CQR Quantile Regression.

    Strictly trains on transitions `<= train_end_year` using `panel_train(as_of_year=train_end_year)`,
    calibrates CQR intervals on `calibration_year` (standing at `calibration_year - 1`), and evaluates
    on held-out `test_year` (standing at `test_year - 1`, never inspecting `test_year` during fitting).
    """
    if not (train_end_year < calibration_year < test_year):
        raise ValueError("Require train_end_year < calibration_year < test_year for clean temporal split")

    q_lo_level = 0.5 * alpha
    q_hi_level = 1.0 - 0.5 * alpha
    m_low, m_med, m_high, cqr_cal, train_target_years = _fit_quantile_triplet_and_cqr(
        tuik_package_dir,
        train_end_year=train_end_year,
        calibration_year=calibration_year,
        alpha=alpha,
        ridge_alpha=ridge_alpha,
        model_backend=model_backend,
    )

    # 3. Ex-ante forecast standing at as_of = test_year - 1 -> evaluate against actual test_year panel
    as_of_test = test_year - 1
    panel_as_of = load_tuik_demographic_panel(
        tuik_package_dir,
        as_of_year=as_of_test,
        include_official_projections=True,
    )
    panel_actual = load_tuik_demographic_panel(
        tuik_package_dir,
        as_of_year=test_year,
        include_official_projections=True,
    )

    test_feats: list[np.ndarray] = []
    test_y_growth: list[float] = []
    test_rows: list[dict[str, Any]] = []
    for code in panel_as_of.provinces:
        tot_base = panel_as_of.totals.get((code, as_of_test))
        tot_prev = panel_as_of.totals.get((code, as_of_test - 1))
        tot_act = panel_actual.totals.get((code, test_year))
        if not tot_base or not tot_act or tot_base <= 0.0 or tot_act <= 0.0:
            continue
        cc = project_cohort_component(panel_as_of, code, as_of_test, horizon=1)
        x = _province_year_features(panel_as_of, code, as_of_test, cc_proj=cc)
        if x is None:
            continue
        act_cells = panel_actual.age_sex.get((code, test_year))
        act_flat = (
            [float(act_cells.get((band, sex), 0.0)) for band in AGE_BANDS for sex in SEXES]
            if act_cells
            else None
        )
        prev_growth_pred = (
            float(tot_base) * (float(tot_base) / float(tot_prev))
            if (tot_prev and tot_prev > 0.0)
            else float(tot_base)
        )
        test_feats.append(x)
        test_y_growth.append(math.log(tot_act / tot_base))
        test_rows.append({
            "province_code": code,
            "base_total": float(tot_base),
            "actual_total": float(tot_act),
            "locf_total": float(tot_base),
            "prev_growth_total": prev_growth_pred,
            "cc_projected_total": float(cc["projected_total"]),
            "cc_shares": cc["age_sex_shares"],
            "actual_age_sex_flat": act_flat,
            "tuik_official_projection": panel_as_of.official_projections.get((code, test_year)),
        })

    X_test = np.vstack(test_feats)
    y_test = np.asarray(test_y_growth, dtype=np.float64)
    ql_t = m_low.predict(X_test)
    qm_t = m_med.predict(X_test)
    qh_t = m_high.predict(X_test)
    ql_t_ord = np.minimum(ql_t, np.minimum(qm_t, qh_t))
    qh_t_ord = np.maximum(qh_t, np.maximum(qm_t, ql_t))
    qm_t_ord = np.clip(qm_t, ql_t_ord, qh_t_ord)

    cqr_growth_ivs = predict_cqr_interval(cqr_cal, ql_t_ord, qh_t_ord, q_med_pred=qm_t_ord)

    # Map log-growth forecasts & CQR intervals back onto person headcounts
    act_totals: list[float] = []
    pred_totals: list[float] = []
    locf_totals: list[float] = []
    pg_totals: list[float] = []
    cc_totals: list[float] = []
    lo_totals: list[float] = []
    hi_totals: list[float] = []
    rel_widths: list[float] = []
    tuik_errors_pct: list[float] = []
    our_errors_pct: list[float] = []
    tvd_scores: list[float] = []
    jsd_scores: list[float] = []
    province_forecasts: list[dict[str, Any]] = []

    for row, iv in zip(test_rows, cqr_growth_ivs):
        base_tot = row["base_total"]
        act_tot = row["actual_total"]
        pt_tot = base_tot * math.exp(iv["point"])
        lo_tot = base_tot * math.exp(iv["lower"])
        hi_tot = base_tot * math.exp(iv["upper"])

        act_totals.append(act_tot)
        pred_totals.append(pt_tot)
        locf_totals.append(row["locf_total"])
        pg_totals.append(row["prev_growth_total"])
        cc_totals.append(row["cc_projected_total"])
        lo_totals.append(lo_tot)
        hi_totals.append(hi_tot)
        rel_widths.append((hi_tot - lo_tot) / max(1.0, pt_tot))
        our_err_pct = 100.0 * abs(pt_tot - act_tot) / act_tot
        our_errors_pct.append(our_err_pct)

        tuik_off = row["tuik_official_projection"]
        tuik_err_pct = 100.0 * abs(tuik_off - act_tot) / act_tot if tuik_off else None
        if tuik_err_pct is not None:
            tuik_errors_pct.append(tuik_err_pct)

        if row["actual_age_sex_flat"] is not None and sum(row["actual_age_sex_flat"]) > 0.0:
            tvd_scores.append(total_variation_distance(row["cc_shares"], row["actual_age_sex_flat"]))
            jsd_scores.append(jensen_shannon_divergence(row["cc_shares"], row["actual_age_sex_flat"]))

        province_forecasts.append({
            "province_code": row["province_code"],
            "base_total": round(base_tot, 1),
            "actual_total": round(act_tot, 1),
            "predicted_total": round(pt_tot, 1),
            "ci_lower": round(lo_tot, 1),
            "ci_upper": round(hi_tot, 1),
            "covered": lo_tot - 1e-6 <= act_tot <= hi_tot + 1e-6,
            "mape_pct": round(our_err_pct, 4),
            "tuik_official_projection": round(tuik_off, 1) if tuik_off is not None else None,
            "tuik_official_mape_pct": round(tuik_err_pct, 4) if tuik_err_pct is not None else None,
        })

    cov_pop = conformal_coverage_diagnostics(act_totals, lo_totals, hi_totals, alpha=alpha)
    cov_growth = conformal_coverage_diagnostics(
        y_test,
        [iv["lower"] for iv in cqr_growth_ivs],
        [iv["upper"] for iv in cqr_growth_ivs],
        alpha=alpha,
    )
    ml_errs = _compute_forecast_error_metrics(act_totals, pred_totals)
    locf_errs = _compute_forecast_error_metrics(act_totals, locf_totals)
    pg_errs = _compute_forecast_error_metrics(act_totals, pg_totals)
    cc_errs = _compute_forecast_error_metrics(act_totals, cc_totals)

    p_lo = pinball_loss(y_test, ql_t_ord, q_lo_level)
    p_med = pinball_loss(y_test, qm_t_ord, 0.50)
    p_hi = pinball_loss(y_test, qh_t_ord, q_hi_level)

    return {
        "temporal_protocol": {
            "train_target_years": train_target_years,
            "train_end_year": train_end_year,
            "calibration_year": calibration_year,
            "test_year": test_year,
            "test_as_of_year": as_of_test,
            "future_leakage_prevented": True,
            "conformal_exchangeability_caveat": (
                "Single calibration year violates strict exchangeability across annual series; "
                "evaluate rolling origins alongside interval width."
            ),
            "official_comparison_caveat": (
                "TÜİK official projection uses a fixed earlier vintage rather than updated t-1 provincial counts; "
                "treat as non-equivalent context, not an equal-information head-to-head."
            ),
        },
        "cqr_calibrator": cqr_cal.to_dict(),
        "test_metrics": {
            "n_provinces": len(test_rows),
            "metric_level": "province_total_persons",
            "picp": cov_pop["picp"],
            "nominal_coverage": cov_pop["nominal_coverage"],
            "coverage_gap": cov_pop["coverage_gap"],
            "mpiw_persons": round(float(cov_pop["mpiw"]), 1),
            "mpiw_relative_pct": round(100.0 * float(np.mean(rel_widths)), 3),
            "mae_persons": ml_errs["mae_persons"],
            "rmse_persons": ml_errs["rmse_persons"],
            "mape_pct": ml_errs["mape_pct"],
            "wape_pct": ml_errs["wape_pct"],
            "mean_signed_error_persons": ml_errs["mean_signed_error_persons"],
            "naive_baselines": {
                "locf": locf_errs,
                "prev_growth": pg_errs,
                "cohort_component_only": cc_errs,
            },
            "beats_baselines": {
                "beats_locf_mape": ml_errs["mape_pct"] < locf_errs["mape_pct"],
                "beats_prev_growth_mape": ml_errs["mape_pct"] < pg_errs["mape_pct"],
                "beats_cc_only_mape": ml_errs["mape_pct"] < cc_errs["mape_pct"],
            },
            "tuik_official_mape_pct": round(float(np.mean(tuik_errors_pct)), 4) if tuik_errors_pct else None,
            "mean_pinball_loss": round((p_lo + p_med + p_hi) / 3.0, 6),
            "pinball_losses": {
                "q_low": round(p_lo, 6),
                "q_med": round(p_med, 6),
                "q_high": round(p_hi, 6),
            },
            "growth_rate_coverage": cov_growth,
            "mean_age_sex_tvd": round(float(np.mean(tvd_scores)), 6) if tvd_scores else None,
            "mean_age_sex_jsd": round(float(np.mean(jsd_scores)), 6) if tvd_scores else None,
        },
        "province_forecasts": province_forecasts,
    }


def forecast_tuik_demographics_rolling_backtest(
    tuik_package_dir: Path | str,
    *,
    test_years: Sequence[int] = (2021, 2022, 2023, 2024, 2025),
    alpha: float = 0.10,
    ridge_alpha: float = 8.0,
    model_backend: Literal["ridge", "lightgbm"] = "ridge",
) -> dict[str, Any]:
    """Run multi-origin rolling demographic backtest against LOCF, PrevGrowth, and Cohort-Component baselines."""
    origins: list[dict[str, Any]] = []
    for tgt in test_years:
        bt = forecast_tuik_demographics_backtest(
            tuik_package_dir,
            train_end_year=int(tgt) - 2,
            calibration_year=int(tgt) - 1,
            test_year=int(tgt),
            alpha=alpha,
            ridge_alpha=ridge_alpha,
            model_backend=model_backend,
        )
        tm = bt["test_metrics"]
        origins.append({
            "test_year": int(tgt),
            "train_end_year": int(tgt) - 2,
            "calibration_year": int(tgt) - 1,
            "n_provinces": tm["n_provinces"],
            "mape_pct": tm["mape_pct"],
            "mae_persons": tm["mae_persons"],
            "wape_pct": tm["wape_pct"],
            "picp": tm["picp"],
            "mpiw_persons": tm["mpiw_persons"],
            "mpiw_relative_pct": tm["mpiw_relative_pct"],
            "locf_mape_pct": tm["naive_baselines"]["locf"]["mape_pct"],
            "prev_growth_mape_pct": tm["naive_baselines"]["prev_growth"]["mape_pct"],
            "cc_only_mape_pct": tm["naive_baselines"]["cohort_component_only"]["mape_pct"],
            "beats_locf": tm["beats_baselines"]["beats_locf_mape"],
            "beats_cc_only": tm["beats_baselines"]["beats_cc_only_mape"],
            "tuik_official_mape_pct": tm["tuik_official_mape_pct"],
        })
    return {
        "model_backend": model_backend,
        "alpha": float(alpha),
        "origin_count": len(origins),
        "origins": origins,
        "summary": {
            "mean_mape_pct": round(float(np.mean([o["mape_pct"] for o in origins])), 4),
            "mean_locf_mape_pct": round(float(np.mean([o["locf_mape_pct"] for o in origins])), 4),
            "mean_prev_growth_mape_pct": round(float(np.mean([o["prev_growth_mape_pct"] for o in origins])), 4),
            "mean_cc_only_mape_pct": round(float(np.mean([o["cc_only_mape_pct"] for o in origins])), 4),
            "origins_beating_locf": sum(1 for o in origins if o["beats_locf"]),
            "origins_beating_cc_only": sum(1 for o in origins if o["beats_cc_only"]),
            "mean_picp": round(float(np.mean([o["picp"] for o in origins])), 4),
            "min_picp": round(float(np.min([o["picp"] for o in origins])), 4),
            "mean_mpiw_relative_pct": round(float(np.mean([o["mpiw_relative_pct"] for o in origins])), 3),
        },
    }
