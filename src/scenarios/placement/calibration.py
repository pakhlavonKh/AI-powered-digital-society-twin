"""SMM preference-model calibration, parameter bootstrap, and ex-ante conformal backtesting."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from societytwin.national.store import LoadedPopulation
from societytwin.uncertainty.conformal import (
    ConformalCalibrator,
    conformal_coverage_diagnostics,
    fit_split_conformal,
    predict_conformal_interval,
)
from societytwin.university.service import (
    load_programs_from_sqlite_snapshot,
    load_realized_admissions_for_year,
)

from ..schema import UniversityPolicyIntervention
from ..university_query import PreferenceModelConfig, preset_preference_config
from .cohort_synth import (
    _DEFAULT_OSYM_EVIDENCE_DIR,
    _load_osym_cdf_bins_with_year,
    build_standalone_test_cohort,
    build_tuik_anchored_candidates,
)
from .engine import run_placement
from .models import CandidateRecord, PlacementResult, PlacementRuleset, ProgramOffering

PARAM_NAMES: tuple[str, ...] = (
    "beta_rank",
    "beta_cost_low",
    "beta_cost_middle",
    "beta_cost_high",
    "beta_home",
    "beta_fit",
    "outside_option_threshold",
)

PARAM_BOUNDS: tuple[tuple[float, float], ...] = (
    (0.1, 8.0),
    (0.05, 6.0),
    (0.02, 5.0),
    (0.01, 4.0),
    (0.0, 4.0),
    (0.05, 5.0),
    (-2.0, 3.0),
)


@dataclass(frozen=True)
class YearEvaluationContext:
    """Ex-ante frozen catalog, scaled capacities, candidate cohort, and realized outcome targets for one year."""

    year: int
    as_of_year: int
    programs: list[ProgramOffering]
    candidates: list[CandidateRecord]
    realized: dict[str, dict[str, Any]]
    cdf_bins: dict[str, list[tuple[float, float, float]]] | None
    cdf_exam_year: int | None
    quota_scale_factor: float


def _theta_from_config(cfg: PreferenceModelConfig) -> np.ndarray:
    return np.asarray(
        [
            float(cfg.beta_rank),
            float(cfg.beta_cost_by_income.get("low", 1.45)),
            float(cfg.beta_cost_by_income.get("middle", 0.72)),
            float(cfg.beta_cost_by_income.get("high", 0.42)),
            float(cfg.beta_home),
            float(cfg.beta_fit),
            float(cfg.outside_option_threshold),
        ],
        dtype=np.float64,
    )


def _config_from_theta(
    theta: np.ndarray,
    *,
    calibrated: bool,
    note: str,
    top_k: int = 3,
) -> PreferenceModelConfig:
    clipped = np.asarray(
        [max(lo, min(hi, float(v))) for v, (lo, hi) in zip(theta, PARAM_BOUNDS)],
        dtype=np.float64,
    )
    # Enforce monotonic income sensitivity: low >= middle >= high
    c_high = round(float(clipped[3]), 4)
    c_mid = round(max(c_high, float(clipped[2])), 4)
    c_low = round(max(c_mid, float(clipped[1])), 4)
    return PreferenceModelConfig(
        enabled=True,
        elasticity_preset="medium",
        beta_rank=round(float(clipped[0]), 4),
        beta_cost_by_income={"low": c_low, "middle": c_mid, "high": c_high},
        beta_home=round(float(clipped[4]), 4),
        beta_fit=round(float(clipped[5]), 4),
        outside_option_threshold=round(float(clipped[6]), 4),
        top_k_definition=top_k,
        coefficients_calibrated=calibrated,
        calibration_note=note,
    )


def _score_to_national_rank(
    score: float | None,
    score_type: str,
    cdf_bins: dict[str, list[tuple[float, float, float]]] | None,
    fallback_rank: int | None = None,
) -> float | None:
    """Map simulated cutoff score onto national ÖSYM cumulative standing scale when empirical bins exist."""
    if score is None:
        return float(fallback_rank) if fallback_rank is not None else None
    if cdf_bins and score_type in cdf_bins and cdf_bins[score_type]:
        bins = cdf_bins[score_type]
        total = bins[-1][2]
        # Bins are ascending by score with cumulative candidates BELOW high edge.
        cum_below = total
        prev_cum = 0.0
        for lo, hi, cum in bins:
            if score <= lo:
                cum_below = prev_cum
                break
            if score <= hi:
                span = max(1e-9, hi - lo)
                frac = (score - lo) / span
                cum_below = prev_cum + frac * (cum - prev_cum)
                break
            prev_cum = cum
        candidates_above = max(1.0, total - cum_below)
        return float(candidates_above)
    return float(fallback_rank) if fallback_rank is not None else None


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2:
        return None
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
    return round(num / den, 4) if den > 1e-12 else None


def _spearman(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2:
        return None

    def _ranks(vals: list[float]) -> list[float]:
        order = sorted(range(len(vals)), key=lambda i: vals[i])
        out = [0.0] * len(vals)
        i = 0
        while i < len(order):
            j = i + 1
            while j < len(order) and vals[order[j]] == vals[order[i]]:
                j += 1
            avg_rank = 0.5 * (i + j - 1) + 1.0
            for k in range(i, j):
                out[order[k]] = avg_rank
            i = j
        return out

    return _pearson(_ranks(xs), _ranks(ys))


def build_year_evaluation_context(
    db_path: Path,
    snapshot_id: str,
    admission_year: int,
    *,
    as_of_year: int | None = None,
    cohort_size: int = 240,
    seed: int = 42,
    loaded_population: LoadedPopulation | None = None,
    candidate_records: list[CandidateRecord] | None = None,
    use_ankara_od_flows: bool = True,
    evidence_dir: Path | None = None,
) -> YearEvaluationContext:
    """Construct strict ex-ante YearEvaluationContext (inputs <= as_of_year, realized = admission_year)."""
    from societytwin.national.university_service import _scale_quotas_with_stats

    eff_as_of = as_of_year if as_of_year is not None else (admission_year - 1)
    raw_programs, _ = load_programs_from_sqlite_snapshot(
        db_path,
        snapshot_id,
        admission_year=admission_year,
        as_of_year=eff_as_of,
        strict_temporal=True,
    )
    scaled_programs, scale_factor, _ = _scale_quotas_with_stats(raw_programs, cohort_size)
    realized = load_realized_admissions_for_year(db_path, snapshot_id, admission_year)

    ev_dir = evidence_dir or _DEFAULT_OSYM_EVIDENCE_DIR
    cdf_bins, cdf_year = _load_osym_cdf_bins_with_year(str(ev_dir), exam_year=eff_as_of)
    emp_priors = bool(cdf_bins)

    if candidate_records is not None:
        if not candidate_records:
            raise ValueError("candidate_records must not be empty when supplied explicitly.")
        candidates_out = list(candidate_records)
    elif loaded_population is not None:
        cohort = build_tuik_anchored_candidates(
            loaded_population,
            scaled_programs,
            sample_size=cohort_size,
            seed=seed,
            empirical_priors=emp_priors,
            populate_initial_preferences=False,
            exam_year=eff_as_of,
            use_ankara_od_flows=use_ankara_od_flows,
        )
        candidates_out = cohort.candidates
    else:
        cohort = build_standalone_test_cohort(
            scaled_programs,
            size=cohort_size,
            seed=seed,
            empirical_priors=emp_priors,
            populate_initial_preferences=False,
            exam_year=eff_as_of,
        )
        candidates_out = cohort.candidates

    return YearEvaluationContext(
        year=admission_year,
        as_of_year=eff_as_of,
        programs=scaled_programs,
        candidates=candidates_out,
        realized=realized,
        cdf_bins=cdf_bins or None,
        cdf_exam_year=cdf_year,
        quota_scale_factor=scale_factor,
    )


def evaluate_year_placement(
    ctx: YearEvaluationContext,
    config: PreferenceModelConfig,
    *,
    ruleset: PlacementRuleset | None = None,
    seed: int = 42,
    w_fill: float = 1.0,
    w_rank: float = 0.25,
    preference_cache: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run ex-ante placement for a single year and compare simulated vs. realized program outcomes."""
    rules = ruleset or PlacementRuleset()
    res: PlacementResult = run_placement(
        candidates=ctx.candidates,
        programs=ctx.programs,
        ruleset=rules,
        intervention=UniversityPolicyIntervention(),
        seed=seed,
        preference_config=config,
        preference_cache=preference_cache,
    )

    fill_obs: list[float] = []
    fill_pred: list[float] = []
    fill_scales: list[float] = []
    log_rank_obs: list[float] = []
    log_rank_pred: list[float] = []
    rank_scales: list[float] = []
    matched_rows: list[dict[str, Any]] = []

    max_realized_rank = max(
        (int(r["success_rank"]) for r in ctx.realized.values() if r.get("success_rank")),
        default=100_000,
    )
    rank_multiplier = max(1.0, max_realized_rank / max(1, len(ctx.candidates)))

    for out in res.program_outcomes:
        if out.status != "open" or out.effective_capacity <= 0:
            continue
        obs = ctx.realized.get(out.program_id)
        if not obs or obs.get("fill_rate") is None:
            continue

        obs_fill = float(obs["fill_rate"])
        pred_fill = float(out.fill_rate)
        # Binomial scale floor for normalized conformal residuals
        cap = max(1, int(out.effective_capacity))
        p_mid = max(0.08, min(0.92, pred_fill))
        fill_se = math.sqrt(p_mid * (1.0 - p_mid) / cap + 0.01)

        fill_obs.append(obs_fill)
        fill_pred.append(pred_fill)
        fill_scales.append(fill_se)

        obs_rank = obs.get("success_rank")
        pred_nat_rank: float | None = None
        if out.cutoff_score is not None:
            pred_nat_rank = _score_to_national_rank(
                out.cutoff_score,
                out.score_type,
                ctx.cdf_bins,
                fallback_rank=round(float(out.cutoff_rank * rank_multiplier)) if out.cutoff_rank else None,
            )
        elif out.cutoff_rank is not None:
            pred_nat_rank = float(out.cutoff_rank * rank_multiplier)

        if obs_rank is not None and pred_nat_rank is not None and obs_rank > 0 and pred_nat_rank > 0:
            obs_lr = math.log10(float(obs_rank))
            pred_lr = math.log10(float(pred_nat_rank))
            log_rank_obs.append(obs_lr)
            log_rank_pred.append(pred_lr)
            # Slightly larger log10 rank variance at smaller sample sizes / tail capacities
            rank_scales.append(max(0.15, 0.45 / math.sqrt(cap)))

        matched_rows.append({
            "program_id": out.program_id,
            "score_type": out.score_type,
            "effective_capacity": cap,
            "predicted_fill_rate": round(pred_fill, 4),
            "actual_fill_rate": round(obs_fill, 4),
            "fill_se": round(fill_se, 6),
            "predicted_cutoff_score": out.cutoff_score,
            "predicted_national_rank": round(float(pred_nat_rank)) if pred_nat_rank is not None else None,
            "actual_success_rank": int(obs_rank) if obs_rank is not None else None,
            "rank_se": round(max(0.15, 0.45 / math.sqrt(cap)), 6),
        })

    if not fill_obs:
        return {
            "year": ctx.year,
            "as_of_year": ctx.as_of_year,
            "loss": 1e6,
            "fill_mse": None,
            "fill_mae": None,
            "log_rank_mse": None,
            "log_rank_mae": None,
            "matched_programs": 0,
            "fill_obs": [],
            "fill_pred": [],
            "fill_scales": [],
            "log_rank_obs": [],
            "log_rank_pred": [],
            "rank_scales": [],
            "matched_rows": [],
        }

    fill_arr_o = np.asarray(fill_obs, dtype=np.float64)
    fill_arr_p = np.asarray(fill_pred, dtype=np.float64)
    fill_mse = float(np.mean(np.square(fill_arr_o - fill_arr_p)))
    fill_mae = float(np.mean(np.abs(fill_arr_o - fill_arr_p)))

    obs_agg_fill = sum(
        int(ctx.realized[r["program_id"]]["placed_students"] or 0) for r in matched_rows
    ) / max(1, sum(int(ctx.realized[r["program_id"]]["quota"] or 0) for r in matched_rows))
    sim_agg_fill = float(np.mean(fill_arr_p))
    agg_gap = (sim_agg_fill - obs_agg_fill) ** 2

    if log_rank_obs:
        lr_o = np.asarray(log_rank_obs, dtype=np.float64)
        lr_p = np.asarray(log_rank_pred, dtype=np.float64)
        rank_mse = float(np.mean(np.square(lr_o - lr_p)))
        rank_mae = float(np.mean(np.abs(lr_o - lr_p)))
    else:
        rank_mse = None
        rank_mae = None

    loss = w_fill * (fill_mse + 0.5 * agg_gap) + (w_rank * rank_mse if rank_mse is not None else 0.0)
    return {
        "year": ctx.year,
        "as_of_year": ctx.as_of_year,
        "loss": round(loss, 8),
        "fill_mse": round(fill_mse, 6),
        "fill_mae": round(fill_mae, 6),
        "fill_pearson_r": _pearson(fill_obs, fill_pred),
        "log_rank_mse": round(rank_mse, 6) if rank_mse is not None else None,
        "log_rank_mae": round(rank_mae, 6) if rank_mae is not None else None,
        "rank_spearman_r": _spearman(log_rank_obs, log_rank_pred) if log_rank_obs else None,
        "matched_programs": len(matched_rows),
        "ranked_programs": len(log_rank_obs),
        "fill_obs": fill_obs,
        "fill_pred": fill_pred,
        "fill_scales": fill_scales,
        "log_rank_obs": log_rank_obs,
        "log_rank_pred": log_rank_pred,
        "rank_scales": rank_scales,
        "matched_rows": matched_rows,
    }


def calibrate_preference_smm(
    db_path: Path,
    snapshot_id: str,
    train_years: list[int],
    *,
    initial_config: PreferenceModelConfig | None = None,
    cohort_size: int = 240,
    seed: int = 42,
    loaded_population: LoadedPopulation | None = None,
    use_ankara_od_flows: bool = True,
    max_evals: int = 45,
    w_fill: float = 1.0,
    w_rank: float = 0.25,
    evidence_dir: Path | None = None,
) -> dict[str, Any]:
    """Calibrate PreferenceModelConfig via derivative-free coordinate/golden SMM optimization."""
    if not train_years:
        raise ValueError("train_years must be non-empty")

    base_cfg = initial_config or preset_preference_config("medium")
    contexts = [
        build_year_evaluation_context(
            db_path,
            snapshot_id,
            yr,
            as_of_year=yr - 1,
            cohort_size=cohort_size,
            seed=seed + yr,
            loaded_population=loaded_population,
            use_ankara_od_flows=use_ankara_od_flows,
            evidence_dir=evidence_dir,
        )
        for yr in sorted(train_years)
    ]

    year_caches: dict[int, dict[str, Any]] = {ctx.year: {} for ctx in contexts}

    def _objective(theta: np.ndarray) -> tuple[float, list[dict[str, Any]]]:
        cfg = _config_from_theta(theta, calibrated=True, note="SMM trial", top_k=base_cfg.top_k_definition)
        year_evals = [
            evaluate_year_placement(
                ctx,
                cfg,
                seed=seed + ctx.year,
                w_fill=w_fill,
                w_rank=w_rank,
                preference_cache=year_caches[ctx.year],
            )
            for ctx in contexts
        ]
        # Soft monotonicity penalty to preserve economic low >= middle >= high ordering
        mono_pen = 0.0
        if theta[1] < theta[2]:
            mono_pen += 0.5 * (theta[2] - theta[1]) ** 2
        if theta[2] < theta[3]:
            mono_pen += 0.5 * (theta[3] - theta[2]) ** 2
        mean_loss = sum(ev["loss"] for ev in year_evals) / max(1, len(year_evals))
        return float(mean_loss + mono_pen), year_evals

    best_theta = _theta_from_config(base_cfg)
    initial_loss, initial_evals = _objective(best_theta)
    best_loss = initial_loss
    best_evals = initial_evals
    eval_count = 1
    history: list[dict[str, Any]] = [{"eval": 0, "loss": round(best_loss, 6)}]

    # Coordinate line-search + multiplicative step shrinking (Powell-style derivative-free search)
    steps = np.asarray([0.6, 0.45, 0.25, 0.15, 0.25, 0.30, 0.30], dtype=np.float64)
    for round_idx in range(3):
        if eval_count >= max_evals:
            break
        improved_in_round = False
        for d in range(len(PARAM_NAMES)):
            if eval_count >= max_evals:
                break
            lo, hi = PARAM_BOUNDS[d]
            step = steps[d] * (0.5 ** round_idx)
            for direction in (1.0, -1.0):
                if eval_count >= max_evals:
                    break
                cand = best_theta.copy()
                cand[d] = max(lo, min(hi, cand[d] + direction * step))
                loss_c, evals_c = _objective(cand)
                eval_count += 1
                if loss_c + 1e-9 < best_loss:
                    best_theta = cand
                    best_loss = loss_c
                    best_evals = evals_c
                    improved_in_round = True
                    history.append({"eval": eval_count, "loss": round(best_loss, 6), "param": PARAM_NAMES[d]})
                    break
        if not improved_in_round and round_idx >= 1:
            break

    # Estimate finite-difference parameter sensitivity & pseudo-SEs across block perturbations
    param_se: dict[str, float] = {}
    for d, name in enumerate(PARAM_NAMES):
        lo, hi = PARAM_BOUNDS[d]
        delta = max(0.05, 0.15 * steps[d])
        up = best_theta.copy()
        dn = best_theta.copy()
        up[d] = min(hi, up[d] + delta)
        dn[d] = max(lo, dn[d] - delta)
        if eval_count + 2 <= max_evals + 16:
            loss_u, _ = _objective(up)
            loss_d, _ = _objective(dn)
            eval_count += 2
            curv = max(1e-3, abs((loss_u - 2.0 * best_loss + loss_d) / max(1e-6, delta * delta)))
            se_est = min(1.5, max(0.03, math.sqrt(max(1e-4, best_loss) / curv) * 0.25))
        else:
            se_est = round(0.1 * steps[d], 4)
        param_se[name] = round(se_est, 4)

    cal_note = (
        f"SMM-calibrated on snapshot '{snapshot_id}' train_years={sorted(train_years)} "
        f"(ex-ante strict_temporal=True; initial_loss={initial_loss:.4f} -> final_loss={best_loss:.4f})."
    )
    calibrated_cfg = _config_from_theta(
        best_theta,
        calibrated=True,
        note=cal_note,
        top_k=base_cfg.top_k_definition,
    )
    return {
        "calibrated_config": calibrated_cfg,
        "parameter_estimates": {name: round(float(v), 4) for name, v in zip(PARAM_NAMES, best_theta)},
        "parameter_se": param_se,
        "smm_diagnostics": {
            "snapshot_id": snapshot_id,
            "train_years": sorted(train_years),
            "initial_loss": round(initial_loss, 6),
            "final_loss": round(best_loss, 6),
            "loss_reduction_pct": round(100.0 * (initial_loss - best_loss) / max(1e-9, initial_loss), 2),
            "n_evaluations": eval_count,
            "history": history,
            "train_year_summaries": [
                {
                    "year": ev["year"],
                    "matched_programs": ev["matched_programs"],
                    "fill_mae": ev["fill_mae"],
                    "log_rank_mae": ev["log_rank_mae"],
                }
                for ev in best_evals
            ],
        },
        "train_contexts": contexts,
        "train_evals": best_evals,
    }


def backtest_university_placement(
    db_path: Path,
    snapshot_id: str,
    *,
    train_years: list[int] | None = None,
    calibration_year: int = 2024,
    test_year: int = 2025,
    config: PreferenceModelConfig | None = None,
    cohort_size: int = 240,
    seed: int = 42,
    alpha: float = 0.10,
    loaded_population: LoadedPopulation | None = None,
    use_ankara_od_flows: bool = True,
    calibrate_if_missing: bool = True,
    max_evals: int = 40,
    evidence_dir: Path | None = None,
) -> dict[str, Any]:
    """Run strict ex-ante walk-forward backtest: calibrate (<=train_years) -> conformal (calibration_year) -> evaluate (test_year)."""
    t_years = sorted(train_years or [y for y in (2019, 2020, 2022, 2023) if y < calibration_year])

    smm_result: dict[str, Any] | None = None
    if config is None and calibrate_if_missing and t_years:
        smm_result = calibrate_preference_smm(
            db_path,
            snapshot_id,
            t_years,
            cohort_size=cohort_size,
            seed=seed,
            loaded_population=loaded_population,
            use_ankara_od_flows=use_ankara_od_flows,
            max_evals=max_evals,
            evidence_dir=evidence_dir,
        )
        eff_cfg = smm_result["calibrated_config"]
    else:
        eff_cfg = config or preset_preference_config("medium")

    # 1. Fit Split Conformal intervals strictly on calibration_year residuals (never touching test_year)
    calib_ctx = build_year_evaluation_context(
        db_path,
        snapshot_id,
        calibration_year,
        as_of_year=calibration_year - 1,
        cohort_size=cohort_size,
        seed=seed + calibration_year,
        loaded_population=loaded_population,
        use_ankara_od_flows=use_ankara_od_flows,
        evidence_dir=evidence_dir,
    )
    calib_eval = evaluate_year_placement(calib_ctx, eff_cfg, seed=seed + calibration_year)

    fill_calibrator: ConformalCalibrator | None = None
    if calib_eval["fill_obs"]:
        fill_calibrator = fit_split_conformal(
            calib_eval["fill_obs"],
            calib_eval["fill_pred"],
            scale=calib_eval["fill_scales"],
            alpha=alpha,
            clip_low=0.0,
            clip_high=1.0,
        )

    rank_calib_year_used: int | None = None
    rank_calibrator: ConformalCalibrator | None = None
    if len(calib_eval["log_rank_obs"]) >= 5:
        rank_calibrator = fit_split_conformal(
            calib_eval["log_rank_obs"],
            calib_eval["log_rank_pred"],
            scale=calib_eval["rank_scales"],
            alpha=alpha,
            clip_low=0.0,
            clip_high=7.0,
        )
        rank_calib_year_used = calibration_year
    elif smm_result is not None:
        # Fallback if calibration_year has missing official success ranks (e.g. Ankara 2024 snapshot)
        ranked_train = [ev for ev in reversed(smm_result["train_evals"]) if len(ev["log_rank_obs"]) >= 5]
        if ranked_train:
            best_rank_ev = ranked_train[0]
            rank_calibrator = fit_split_conformal(
                best_rank_ev["log_rank_obs"],
                best_rank_ev["log_rank_pred"],
                scale=best_rank_ev["rank_scales"],
                alpha=alpha,
                clip_low=0.0,
                clip_high=7.0,
            )
            rank_calib_year_used = best_rank_ev["year"]

    # 2. Strictly ex-ante prediction for test_year standing at as_of_year = test_year - 1
    test_as_of = min(calibration_year, test_year - 1) if calibration_year < test_year else (test_year - 1)
    test_ctx = build_year_evaluation_context(
        db_path,
        snapshot_id,
        test_year,
        as_of_year=test_as_of,
        cohort_size=cohort_size,
        seed=seed + test_year,
        loaded_population=loaded_population,
        use_ankara_od_flows=use_ankara_od_flows,
        evidence_dir=evidence_dir,
    )
    test_eval = evaluate_year_placement(test_ctx, eff_cfg, seed=seed + test_year)

    fill_cov: dict[str, Any] | None = None
    fill_intervals: list[dict[str, float]] = []
    if fill_calibrator is not None and test_eval["fill_obs"]:
        fill_intervals = predict_conformal_interval(
            fill_calibrator,
            test_eval["fill_pred"],
            scale=test_eval["fill_scales"],
        )
        fill_cov = conformal_coverage_diagnostics(
            test_eval["fill_obs"],
            [iv["lower"] for iv in fill_intervals],
            [iv["upper"] for iv in fill_intervals],
            alpha=alpha,
        )

    rank_cov: dict[str, Any] | None = None
    rank_intervals_by_prog: dict[str, dict[str, int]] = {}
    if rank_calibrator is not None and test_eval["log_rank_obs"]:
        lr_ivs = predict_conformal_interval(
            rank_calibrator,
            test_eval["log_rank_pred"],
            scale=test_eval["rank_scales"],
        )
        rank_cov = conformal_coverage_diagnostics(
            test_eval["log_rank_obs"],
            [iv["lower"] for iv in lr_ivs],
            [iv["upper"] for iv in lr_ivs],
            alpha=alpha,
        )
        ranked_rows = [
            row
            for row in test_eval["matched_rows"]
            if row["actual_success_rank"] is not None and row["predicted_national_rank"] is not None
        ]
        for row, iv in zip(ranked_rows, lr_ivs):
            rank_intervals_by_prog[row["program_id"]] = {
                "lower_rank": max(1, round(float(10.0 ** iv["lower"]))),
                "upper_rank": max(1, round(float(10.0 ** iv["upper"]))),
            }

    program_forecasts: list[dict[str, Any]] = []
    for idx, row in enumerate(test_eval["matched_rows"]):
        f_iv = fill_intervals[idx] if idx < len(fill_intervals) else None
        r_iv = rank_intervals_by_prog.get(row["program_id"])
        program_forecasts.append({
            "program_id": row["program_id"],
            "score_type": row["score_type"],
            "effective_capacity": row["effective_capacity"],
            "predicted_fill_rate": row["predicted_fill_rate"],
            "actual_fill_rate": row["actual_fill_rate"],
            "fill_rate_interval": (
                {
                    "lower": round(f_iv["lower"], 4),
                    "upper": round(f_iv["upper"], 4),
                    "covered": (f_iv["lower"] - 1e-9) <= row["actual_fill_rate"] <= (f_iv["upper"] + 1e-9),
                }
                if f_iv is not None
                else None
            ),
            "predicted_national_rank": row["predicted_national_rank"],
            "actual_success_rank": row["actual_success_rank"],
            "rank_interval": (
                {
                    **r_iv,
                    "covered": (
                        r_iv["lower_rank"] <= row["actual_success_rank"] <= r_iv["upper_rank"]
                        if row["actual_success_rank"] is not None
                        else None
                    ),
                }
                if r_iv is not None
                else None
            ),
        })

    return {
        "snapshot_id": snapshot_id,
        "temporal_protocol": {
            "train_years": t_years,
            "fill_conformal_calibration_year": calibration_year,
            "rank_conformal_calibration_year": rank_calib_year_used,
            "test_year": test_year,
            "test_as_of_year": test_as_of,
            "strict_temporal": True,
            "future_leakage_prevented": True,
        },
        "preference_model": eff_cfg.model_dump(mode="json"),
        "smm_calibration": smm_result["smm_diagnostics"] if smm_result is not None else None,
        "parameter_se": smm_result["parameter_se"] if smm_result is not None else None,
        "conformal_calibrators": {
            "fill_rate": fill_calibrator.to_dict() if fill_calibrator is not None else None,
            "log10_rank": rank_calibrator.to_dict() if rank_calibrator is not None else None,
        },
        "test_metrics": {
            "matched_programs": test_eval["matched_programs"],
            "ranked_programs": test_eval["ranked_programs"],
            "fill_rate": {
                "mae": test_eval["fill_mae"],
                "rmse": round(math.sqrt(test_eval["fill_mse"]), 6) if test_eval["fill_mse"] is not None else None,
                "pearson_r": test_eval["fill_pearson_r"],
                "conformal": fill_cov,
            },
            "cutoff_rank": {
                "log10_mae": test_eval["log_rank_mae"],
                "log10_rmse": round(math.sqrt(test_eval["log_rank_mse"]), 6) if test_eval["log_rank_mse"] is not None else None,
                "spearman_r": test_eval["rank_spearman_r"],
                "conformal": rank_cov,
            },
        },
        "program_forecasts": program_forecasts[:50],
    }
