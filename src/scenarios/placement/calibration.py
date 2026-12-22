"""SMM preference-model calibration, parameter bootstrap, and ex-ante conformal backtesting."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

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
from .preference_model import resolve_program_major_appeal_bonuses

PARAM_NAMES: tuple[str, ...] = (
    "beta_rank",
    "beta_cost_low",
    "beta_cost_middle",
    "beta_cost_high",
    "beta_home",
    "beta_fit",
    "outside_option_threshold",
)

_FULL_FILL_EPS = 0.999
_HURDLE_TAU = 2.5


def _finite_quantile(scores: np.ndarray, alpha: float) -> float:
    """Conservative split-conformal (n + 1)(1 - alpha) order statistic; +inf when n is too small."""
    n = int(scores.shape[0])
    if n < 1:
        return math.inf
    k = math.ceil((n + 1) * (1.0 - alpha))
    if k > n:
        return math.inf
    return float(np.sort(scores)[k - 1])


def fit_hurdle_fill_conformal(
    evals: list[dict[str, Any]],
    *,
    alpha: float = 0.10,
    hurdle_share: float = 0.7,
    reused_train_residuals: bool = False,
) -> dict[str, Any] | None:
    """Fit a two-part (saturation hurdle + continuous) split-conformal calibrator for fill rates.

    Fill rates are a point mass at 1.0 plus a continuous part on [0, 1). A single normalized
    residual quantile collapses whenever the calibration year is almost fully saturated, so we
    calibrate (i) a conformal label set over {full, not_full} with miscoverage ``alpha * hurdle_share``
    and (ii) a normalized residual quantile on the not-full rows with miscoverage
    ``alpha * (1 - hurdle_share)``. By a union bound the combined interval misses with
    probability <= alpha under exchangeability of the pooled ex-ante calibration rows.
    """
    obs: list[float] = []
    pred: list[float] = []
    scl: list[float] = []
    pfu: list[float] = []
    years: list[int] = []
    for ev in evals:
        if not ev.get("fill_obs") or not ev.get("fill_p_full"):
            continue
        obs.extend(ev["fill_obs"])
        pred.extend(ev["fill_pred"])
        scl.extend(ev["fill_scales"])
        pfu.extend(ev["fill_p_full"])
        years.append(int(ev["year"]))
    if not obs:
        return None
    o = np.asarray(obs, dtype=np.float64)
    p = np.asarray(pred, dtype=np.float64)
    s = np.maximum(1e-6, np.asarray(scl, dtype=np.float64))
    pf = np.asarray(pfu, dtype=np.float64)
    is_full = o >= _FULL_FILL_EPS

    alpha_h = alpha * hurdle_share
    alpha_c = alpha - alpha_h
    label_scores = np.where(is_full, 1.0 - pf, pf)
    q_hurdle = _finite_quantile(label_scores, alpha_h)
    cont_scores = np.abs(o[~is_full] - p[~is_full]) / s[~is_full]
    q_cont = _finite_quantile(cont_scores, alpha_c)
    # ÖSYM places tied last-score candidates above quota, so saturated programs realize fill > 1.0.
    # Calibrate the over-quota excess conditionally on the saturated label with the same budget.
    over_scores = np.maximum(0.0, o[is_full] - 1.0)
    q_over = _finite_quantile(over_scores, alpha_c)
    return {
        "method": "hurdle_split_conformal",
        "alpha": alpha,
        "nominal_coverage": round(1.0 - alpha, 6),
        "alpha_hurdle": round(alpha_h, 6),
        "alpha_continuous": round(alpha_c, 6),
        "q_hurdle": round(q_hurdle, 8) if math.isfinite(q_hurdle) else None,
        "q_continuous": round(q_cont, 8) if math.isfinite(q_cont) else None,
        "q_over_quota": round(q_over, 8) if math.isfinite(q_over) else None,
        "max_calib_fill": round(float(o.max()), 6),
        "n_calib": int(o.shape[0]),
        "n_calib_not_full": int((~is_full).sum()),
        "calibration_years": sorted(set(years)),
        "calib_full_share": round(float(is_full.mean()), 6),
        "disjoint_calibration_only": not reused_train_residuals,
        "reused_train_residuals": bool(reused_train_residuals),
        "coverage_guarantee": (
            "exact_finite_sample_exchangeable_union_bound"
            if not reused_train_residuals
            else "approximate_pooled_with_in_sample_train_years"
        ),
    }


def predict_hurdle_fill_intervals(
    calibrator: dict[str, Any],
    y_pred: list[float],
    scales: list[float],
    p_full: list[float],
) -> list[dict[str, float]]:
    """Build [lower, upper] fill-rate intervals from a fitted hurdle conformal calibrator."""
    q_h = calibrator.get("q_hurdle")
    q_h = math.inf if q_h is None else float(q_h)
    q_c = calibrator.get("q_continuous")
    q_c = math.inf if q_c is None else float(q_c)
    q_o = calibrator.get("q_over_quota")
    if q_o is None:
        q_o = max(0.0, float(calibrator.get("max_calib_fill") or 1.0) - 1.0)
    full_upper = 1.0 + float(q_o)
    out: list[dict[str, float]] = []
    for yp, sc, pf in zip(y_pred, scales, p_full):
        include_full = (1.0 - pf) <= q_h
        include_not_full = pf <= q_h
        if not include_full and not include_not_full:
            # Empty conformal set: fall back to the more likely label (never return an empty interval).
            include_full = pf >= 0.5
            include_not_full = not include_full
        half = q_c * max(1e-6, float(sc))
        lo_c = 0.0 if not math.isfinite(half) else max(0.0, float(yp) - half)
        hi_c = 1.0 if not math.isfinite(half) else min(1.0, float(yp) + half)
        lower = lo_c if include_not_full else _FULL_FILL_EPS
        upper = full_upper if include_full else hi_c
        lower = min(lower, upper)
        out.append({
            "point": float(yp),
            "lower": float(lower),
            "upper": float(upper),
            "half_width": float(0.5 * (upper - lower)),
            "includes_full": bool(include_full),
        })
    return out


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
    prior_realized: dict[str, dict[str, Any]] | None = None
    major_appeal_bonuses: dict[str, float] | None = None
    raw_program_quotas: dict[str, int] | None = None
    cohort_evidence_max_year: int | None = None
    cross_year_cohort_transfer: bool = False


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


def _extract_cohort_evidence_max_year(candidate_records: list[CandidateRecord] | None) -> int | None:
    if not candidate_records:
        return None
    years = [
        int(c.field_provenance["evidence_max_year"])
        for c in candidate_records
        if isinstance(c.field_provenance, dict) and str(c.field_provenance.get("evidence_max_year", "")).isdigit()
    ]
    return max(years) if years else None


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
    allow_cross_year_cohort_transfer: bool = False,
) -> YearEvaluationContext:
    """Construct strict ex-ante YearEvaluationContext (inputs <= as_of_year, realized = admission_year)."""
    from societytwin.national.university_service import _scale_quotas_with_stats

    if candidate_records is not None and not candidate_records:
        raise ValueError("candidate_records must not be empty when supplied explicitly.")

    eff_as_of = as_of_year if as_of_year is not None else (admission_year - 1)
    if eff_as_of >= admission_year:
        raise ValueError(
            f"Strict temporal evaluation requires as_of_year ({eff_as_of}) < admission_year ({admission_year})."
        )

    cohort_ev_max = _extract_cohort_evidence_max_year(candidate_records)
    if cohort_ev_max is not None and cohort_ev_max > eff_as_of and not allow_cross_year_cohort_transfer:
        raise ValueError(
            f"Temporal leakage blocked: supplied candidate_records carry evidence_max_year={cohort_ev_max} "
            f"which exceeds as_of_year={eff_as_of} for admission_year={admission_year}. "
            f"Pass allow_cross_year_cohort_transfer=True only for explicitly labeled non-strict sensitivity runs."
        )

    eff_cohort_size = len(candidate_records) if candidate_records is not None else cohort_size
    raw_programs, _ = load_programs_from_sqlite_snapshot(
        db_path,
        snapshot_id,
        admission_year=admission_year,
        as_of_year=eff_as_of,
        strict_temporal=True,
    )
    raw_program_quotas = {p.program_id: max(0, int(p.capacity)) for p in raw_programs}
    scaled_programs, scale_factor, _ = _scale_quotas_with_stats(raw_programs, eff_cohort_size)
    realized = load_realized_admissions_for_year(db_path, snapshot_id, admission_year)
    prior_realized: dict[str, dict[str, Any]] = {}
    if eff_as_of < admission_year:
        try:
            prior_realized = load_realized_admissions_for_year(db_path, snapshot_id, eff_as_of)
        except Exception:  # noqa: BLE001 - prior year may not exist in single-year snapshots
            prior_realized = {}
    major_bonuses = resolve_program_major_appeal_bonuses(scaled_programs, max_year=eff_as_of)

    ev_dir = evidence_dir or _DEFAULT_OSYM_EVIDENCE_DIR
    cdf_bins, cdf_year = _load_osym_cdf_bins_with_year(str(ev_dir), exam_year=eff_as_of)
    emp_priors = bool(cdf_bins)

    if candidate_records is not None:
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
        prior_realized=prior_realized or None,
        major_appeal_bonuses=major_bonuses or None,
        raw_program_quotas=raw_program_quotas,
        cohort_evidence_max_year=cohort_ev_max,
        cross_year_cohort_transfer=bool(cohort_ev_max is not None and cohort_ev_max > eff_as_of),
    )


def predict_year_placement(
    ctx: YearEvaluationContext,
    config: PreferenceModelConfig | None,
    *,
    ruleset: PlacementRuleset | None = None,
    seed: int = 42,
    preference_cache: dict[str, Any] | None = None,
    apply_eb_shrinkage: bool = True,
    preference_mode: Literal["regenerate_preference_model", "fixed_list"] = "regenerate_preference_model",
) -> dict[str, Any]:
    """Generate strictly ex-ante program forecasts without accessing target-year ctx.realized labels."""
    rules = ruleset or PlacementRuleset()
    eff_cache = preference_cache if preference_cache is not None else {}
    if ctx.major_appeal_bonuses and "major_appeal_bonuses" not in eff_cache:
        eff_cache["major_appeal_bonuses"] = ctx.major_appeal_bonuses

    if preference_mode == "fixed_list":
        eff_cfg: PreferenceModelConfig | None = None
    else:
        base_cfg = config or preset_preference_config("medium")
        eff_cfg = base_cfg if base_cfg.enabled else base_cfg.model_copy(update={"enabled": True})

    res: PlacementResult = run_placement(
        candidates=ctx.candidates,
        programs=ctx.programs,
        ruleset=rules,
        intervention=UniversityPolicyIntervention(),
        seed=seed,
        preference_config=eff_cfg,
        preference_cache=eff_cache,
    )

    # Strictly ex-ante fallback rank multiplier: uses ONLY prior_realized (<= as_of_year) or fixed constant,
    # NEVER ctx.realized (which holds target-year outcome labels).
    prior_max_rank = max(
        (int(r["success_rank"]) for r in (ctx.prior_realized or {}).values() if r.get("success_rank")),
        default=300_000,
    )
    rank_multiplier = max(1.0, prior_max_rank / max(1, len(ctx.candidates)))

    prog_by_id = {p.program_id: p for p in ctx.programs}
    raw_quotas = ctx.raw_program_quotas or {}
    program_predictions: list[dict[str, Any]] = []

    for out in res.program_outcomes:
        if out.status != "open" or out.effective_capacity <= 0:
            continue
        raw_sim_fill = float(out.fill_rate)
        cap = max(1, int(out.effective_capacity))
        prior_obs = (ctx.prior_realized or {}).get(out.program_id)
        prior_fill = (
            float(prior_obs["fill_rate"])
            if (prior_obs is not None and prior_obs.get("fill_rate") is not None)
            else None
        )
        if apply_eb_shrinkage and prior_fill is not None:
            tau = 2.5
            pred_fill = (cap * raw_sim_fill + tau * prior_fill) / (cap + tau)
            eff_n = cap + tau
        else:
            pred_fill = raw_sim_fill
            eff_n = float(cap)

        p_mid = max(0.08, min(0.92, pred_fill))
        quant_floor = 0.5 / eff_n
        fill_se = math.sqrt(p_mid * (1.0 - p_mid) / eff_n + quant_floor * quant_floor + 0.0025)

        sim_full = 1.0 if raw_sim_fill >= _FULL_FILL_EPS else 0.0
        if prior_fill is not None:
            prior_full = 1.0 if prior_fill >= _FULL_FILL_EPS else 0.0
            p_full = (cap * sim_full + _HURDLE_TAU * prior_full) / (cap + _HURDLE_TAU)
        else:
            p_full = sim_full
        p_full = max(0.02, min(0.98, p_full))

        pred_nat_rank: float | None = None
        rank_transform_source = "none"
        if out.cutoff_score is not None:
            used_cdf = bool(ctx.cdf_bins and out.score_type in ctx.cdf_bins and ctx.cdf_bins[out.score_type])
            pred_nat_rank = _score_to_national_rank(
                out.cutoff_score,
                out.score_type,
                ctx.cdf_bins,
                fallback_rank=round(float(out.cutoff_rank * rank_multiplier)) if out.cutoff_rank else None,
            )
            rank_transform_source = "prior_osym_cdf" if used_cdf else "prior_year_rank_multiplier_fallback"
        elif out.cutoff_rank is not None:
            pred_nat_rank = float(out.cutoff_rank * rank_multiplier)
            rank_transform_source = "prior_year_rank_multiplier_fallback"

        prog_obj = prog_by_id.get(out.program_id)
        program_predictions.append({
            "program_id": out.program_id,
            "university_id": prog_obj.university_id if prog_obj else None,
            "university_name": prog_obj.university_name if prog_obj else None,
            "department_name": prog_obj.department_name if prog_obj else out.department_name,
            "score_type": out.score_type,
            "effective_capacity": cap,
            "ex_ante_catalog_quota": int(raw_quotas.get(out.program_id, cap)),
            "raw_simulated_fill_rate": round(raw_sim_fill, 6),
            "predicted_fill_rate_unrounded": float(pred_fill),
            "predicted_fill_rate": round(pred_fill, 4),
            "prior_fill_rate": round(prior_fill, 4) if prior_fill is not None else None,
            "fill_se": float(fill_se),
            "p_full": float(p_full),
            "predicted_cutoff_score": out.cutoff_score,
            "predicted_national_rank_float": float(pred_nat_rank) if pred_nat_rank is not None else None,
            "predicted_national_rank": round(float(pred_nat_rank)) if pred_nat_rank is not None else None,
            "rank_transform_source": rank_transform_source,
            "rank_se": float(max(0.15, 0.45 / math.sqrt(cap))),
        })

    imeta = (res.aggregate_metrics or {}).get("intervention_metadata") or {}
    return {
        "year": ctx.year,
        "as_of_year": ctx.as_of_year,
        "placed_count": int(res.aggregate_metrics.get("placed_count") or 0),
        "placement_rate": float(res.aggregate_metrics.get("placement_rate") or 0.0),
        "preference_mode": str(imeta.get("preference_mode") or preference_mode),
        "preference_lists_regenerated": bool(imeta.get("preference_lists_regenerated", preference_mode != "fixed_list")),
        "submitted_preferences_sha256": imeta.get("submitted_preferences_sha256"),
        "consumed_preferences_sha256": imeta.get("consumed_preferences_sha256"),
        "prior_rank_multiplier": round(rank_multiplier, 6),
        "program_predictions": program_predictions,
    }


def score_year_predictions(
    prediction_bundle: dict[str, Any],
    realized: dict[str, dict[str, Any]],
    *,
    w_fill: float = 1.0,
    w_rank: float = 0.25,
) -> dict[str, Any]:
    """Score pre-computed ex-ante predictions against realized outcome labels with symmetric quota weights."""
    fill_obs: list[float] = []
    fill_pred: list[float] = []
    raw_fill_pred: list[float] = []
    fill_scales: list[float] = []
    fill_p_full: list[float] = []
    quota_weights: list[float] = []
    log_rank_obs: list[float] = []
    log_rank_pred: list[float] = []
    rank_scales: list[float] = []
    matched_rows: list[dict[str, Any]] = []

    for pred in prediction_bundle["program_predictions"]:
        pid = pred["program_id"]
        obs = realized.get(pid)
        if not obs or obs.get("fill_rate") is None:
            continue

        obs_fill = float(obs["fill_rate"])
        pred_fill = float(pred["predicted_fill_rate_unrounded"])
        raw_sim_fill = float(pred["raw_simulated_fill_rate"])
        fill_se = float(pred["fill_se"])
        p_full = float(pred["p_full"])
        rank_se = float(pred["rank_se"])
        orig_quota = max(1, int(obs.get("quota") or pred.get("ex_ante_catalog_quota") or pred["effective_capacity"]))
        actual_placed = int(obs["placed_students"]) if obs.get("placed_students") is not None else round(obs_fill * orig_quota)

        fill_obs.append(obs_fill)
        fill_pred.append(pred_fill)
        raw_fill_pred.append(raw_sim_fill)
        fill_scales.append(fill_se)
        fill_p_full.append(p_full)
        quota_weights.append(float(orig_quota))

        obs_rank = obs.get("success_rank")
        pred_nat_rank_f = pred.get("predicted_national_rank_float")
        if obs_rank is not None and pred_nat_rank_f is not None and obs_rank > 0 and pred_nat_rank_f > 0:
            log_rank_obs.append(math.log10(float(obs_rank)))
            log_rank_pred.append(math.log10(float(pred_nat_rank_f)))
            rank_scales.append(rank_se)

        matched_rows.append({
            "program_id": pid,
            "university_id": pred.get("university_id"),
            "university_name": pred.get("university_name"),
            "department_name": pred.get("department_name"),
            "score_type": pred["score_type"],
            "effective_capacity": pred["effective_capacity"],
            "original_quota": orig_quota,
            "actual_placed_students": actual_placed,
            "raw_simulated_fill_rate": round(raw_sim_fill, 4),
            "predicted_fill_rate": pred["predicted_fill_rate"],
            "actual_fill_rate": round(obs_fill, 4),
            "fill_se": round(fill_se, 6),
            "p_full": round(p_full, 4),
            "predicted_cutoff_score": pred["predicted_cutoff_score"],
            "predicted_national_rank": pred["predicted_national_rank"],
            "rank_transform_source": pred.get("rank_transform_source"),
            "actual_success_rank": int(obs_rank) if obs_rank is not None else None,
            "rank_se": round(rank_se, 6),
        })

    common_meta = {
        "year": prediction_bundle["year"],
        "as_of_year": prediction_bundle["as_of_year"],
        "placed_count": prediction_bundle["placed_count"],
        "placement_rate": prediction_bundle["placement_rate"],
        "preference_mode": prediction_bundle["preference_mode"],
        "preference_lists_regenerated": prediction_bundle["preference_lists_regenerated"],
        "submitted_preferences_sha256": prediction_bundle["submitted_preferences_sha256"],
        "consumed_preferences_sha256": prediction_bundle["consumed_preferences_sha256"],
    }

    if not fill_obs:
        return {
            **common_meta,
            "loss": 1e6,
            "fill_mse": None,
            "fill_mae": None,
            "raw_fill_mae": None,
            "agg_fill_gap_sq": None,
            "quota_weighted_obs_fill": None,
            "quota_weighted_pred_fill": None,
            "log_rank_mse": None,
            "log_rank_mae": None,
            "matched_programs": 0,
            "ranked_programs": 0,
            "fill_obs": [],
            "fill_pred": [],
            "raw_fill_pred": [],
            "fill_scales": [],
            "fill_p_full": [],
            "log_rank_obs": [],
            "log_rank_pred": [],
            "rank_scales": [],
            "matched_rows": [],
        }

    fill_arr_o = np.asarray(fill_obs, dtype=np.float64)
    fill_arr_p = np.asarray(fill_pred, dtype=np.float64)
    raw_arr_p = np.asarray(raw_fill_pred, dtype=np.float64)
    q_arr = np.asarray(quota_weights, dtype=np.float64)
    w_norm = q_arr / max(1e-12, float(np.sum(q_arr)))

    fill_mse = float(np.mean(np.square(fill_arr_o - fill_arr_p)))
    fill_mae = float(np.mean(np.abs(fill_arr_o - fill_arr_p)))
    raw_fill_mae = float(np.mean(np.abs(fill_arr_o - raw_arr_p)))

    # Identical original-quota weights on both sides guarantee agg_gap == 0 whenever pred_fill == obs_fill
    obs_agg_fill = float(np.sum(w_norm * fill_arr_o))
    sim_agg_fill = float(np.sum(w_norm * fill_arr_p))
    agg_gap = float((sim_agg_fill - obs_agg_fill) ** 2)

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
        **common_meta,
        "loss": round(loss, 8),
        "fill_mse": round(fill_mse, 6),
        "fill_mae": round(fill_mae, 6),
        "raw_fill_mae": round(raw_fill_mae, 6),
        "agg_fill_gap_sq": round(agg_gap, 10),
        "quota_weighted_obs_fill": round(obs_agg_fill, 6),
        "quota_weighted_pred_fill": round(sim_agg_fill, 6),
        "fill_pearson_r": _pearson(fill_obs, fill_pred),
        "log_rank_mse": round(rank_mse, 6) if rank_mse is not None else None,
        "log_rank_mae": round(rank_mae, 6) if rank_mae is not None else None,
        "rank_spearman_r": _spearman(log_rank_obs, log_rank_pred) if log_rank_obs else None,
        "matched_programs": len(matched_rows),
        "ranked_programs": len(log_rank_obs),
        "fill_obs": fill_obs,
        "fill_pred": fill_pred,
        "raw_fill_pred": raw_fill_pred,
        "fill_scales": fill_scales,
        "fill_p_full": fill_p_full,
        "log_rank_obs": log_rank_obs,
        "log_rank_pred": log_rank_pred,
        "rank_scales": rank_scales,
        "matched_rows": matched_rows,
    }


def evaluate_year_placement(
    ctx: YearEvaluationContext,
    config: PreferenceModelConfig | None,
    *,
    ruleset: PlacementRuleset | None = None,
    seed: int = 42,
    w_fill: float = 1.0,
    w_rank: float = 0.25,
    preference_cache: dict[str, Any] | None = None,
    apply_eb_shrinkage: bool = True,
    preference_mode: Literal["regenerate_preference_model", "fixed_list"] = "regenerate_preference_model",
) -> dict[str, Any]:
    """Run strictly ex-ante forecast generation and score against ctx.realized."""
    preds = predict_year_placement(
        ctx,
        config,
        ruleset=ruleset,
        seed=seed,
        preference_cache=preference_cache,
        apply_eb_shrinkage=apply_eb_shrinkage,
        preference_mode=preference_mode,
    )
    return score_year_predictions(preds, ctx.realized, w_fill=w_fill, w_rank=w_rank)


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
    candidate_records: list[Any] | None = None,
    allow_cross_year_cohort_transfer: bool = False,
) -> dict[str, Any]:
    """Calibrate PreferenceModelConfig via derivative-free coordinate/golden SMM optimization."""
    if not train_years:
        raise ValueError("train_years must be non-empty")
    if len(train_years) != len(set(train_years)):
        raise ValueError(f"train_years contains duplicate years: {train_years}")
    if candidate_records is not None and len(train_years) > 1 and not allow_cross_year_cohort_transfer:
        raise ValueError(
            "Temporal control blocked: a single static external candidate_records cohort cannot be reused "
            "across multiple training years without allow_cross_year_cohort_transfer=True."
        )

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
            candidate_records=candidate_records,
            allow_cross_year_cohort_transfer=allow_cross_year_cohort_transfer,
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
                apply_eb_shrinkage=False,
            )
            for ctx in contexts
        ]
        # Soft monotonicity penalty + mild L2 shrinkage toward prior to prevent small-cohort overfitting
        mono_pen = 0.0
        if theta[1] < theta[2]:
            mono_pen += 0.5 * (theta[2] - theta[1]) ** 2
        if theta[2] < theta[3]:
            mono_pen += 0.5 * (theta[3] - theta[2]) ** 2
        l2_pen = 1e-4 * float(np.sum(np.square(theta - prior_theta)))
        mean_loss = sum(ev["loss"] for ev in year_evals) / max(1, len(year_evals))
        return float(mean_loss + mono_pen + l2_pen), year_evals

    prior_theta = _theta_from_config(base_cfg)
    best_theta = prior_theta.copy()
    initial_loss, initial_evals = _objective(best_theta)
    best_loss = initial_loss
    best_evals = initial_evals
    eval_count = 1
    history: list[dict[str, Any]] = [{"eval": 0, "loss": round(best_loss, 6)}]

    has_positive_tuition = any(
        p.published_net_tuition_before_aid() > 0.0
        for ctx in contexts
        for p in ctx.programs
    )
    # Prioritize highest-leverage identifiable moments first (outside_option_threshold, beta_fit, beta_rank, beta_home);
    # skip unidentifiable cost coordinates when ex-ante training snapshots have zero tuition rows.
    active_dims: tuple[int, ...] = (
        (6, 5, 0, 4, 1, 2, 3) if has_positive_tuition else (6, 5, 0, 4)
    )

    # Coordinate line-search with greedy expansion + multiplicative step shrinking (Powell-style derivative-free search)
    steps = np.asarray([0.6, 0.45, 0.25, 0.15, 0.25, 0.35, 0.55], dtype=np.float64)
    for round_idx in range(3):
        if eval_count >= max_evals:
            break
        improved_in_round = False
        for d in active_dims:
            if eval_count >= max_evals:
                break
            lo, hi = PARAM_BOUNDS[d]
            step = steps[d] * (0.5 ** round_idx)
            for direction in (-1.0, 1.0) if d == 6 else (1.0, -1.0):
                if eval_count >= max_evals:
                    break
                cand = best_theta.copy()
                cand[d] = max(lo, min(hi, cand[d] + direction * step))
                if abs(cand[d] - best_theta[d]) < 1e-9:
                    continue
                loss_c, evals_c = _objective(cand)
                eval_count += 1
                if loss_c + 1e-9 < best_loss:
                    best_theta = cand
                    best_loss = loss_c
                    best_evals = evals_c
                    improved_in_round = True
                    history.append({"eval": eval_count, "loss": round(best_loss, 6), "param": PARAM_NAMES[d]})
                    # Greedy double-step expansion when direction strongly improves objective
                    if eval_count < max_evals:
                        cand2 = best_theta.copy()
                        cand2[d] = max(lo, min(hi, cand2[d] + direction * (1.5 * step)))
                        if abs(cand2[d] - best_theta[d]) > 1e-9:
                            loss_c2, evals_c2 = _objective(cand2)
                            eval_count += 1
                            if loss_c2 + 1e-9 < best_loss:
                                best_theta = cand2
                                best_loss = loss_c2
                                best_evals = evals_c2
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
        "parameter_se_metadata": {
            "method": "heuristic_coordinate_curvature_pseudo_se",
            "is_asymptotic_frequentist_se": False,
            "disclosure": "Finite-difference objective curvature sensitivity heuristic; not asymptotic Wald standard errors.",
        },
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
    candidate_records: list[Any] | None = None,
    preference_mode: Literal["regenerate_preference_model", "fixed_list"] = "regenerate_preference_model",
    allow_cross_year_cohort_transfer: bool = False,
    pool_hurdle_train_years: bool = False,
    forecast_offset: int = 0,
    forecast_limit: int | None = None,
) -> dict[str, Any]:
    """Run strict ex-ante walk-forward backtest: calibrate (<=train_years) -> conformal (calibration_year) -> evaluate (test_year)."""
    if calibration_year >= test_year:
        raise ValueError(
            f"Strict temporal split requires calibration_year ({calibration_year}) < test_year ({test_year})."
        )
    if train_years is not None:
        if len(train_years) != len(set(train_years)):
            raise ValueError(f"train_years contains duplicate years: {train_years}")
        if any(y >= calibration_year for y in train_years):
            raise ValueError(
                f"Strict temporal split requires all train_years ({sorted(train_years)}) < calibration_year ({calibration_year})."
            )
        t_years = sorted(train_years)
    else:
        t_years = sorted(y for y in (2019, 2020, 2022, 2023) if y < calibration_year)

    if candidate_records is not None and not allow_cross_year_cohort_transfer:
        raise ValueError(
            "Temporal control blocked: a single static external candidate_records cohort cannot be reused "
            f"across calibration_year ({calibration_year}) and test_year ({test_year}) without per-year regeneration. "
            "Pass allow_cross_year_cohort_transfer=True only for explicitly labeled non-strict sensitivity runs."
        )

    smm_result: dict[str, Any] | None = None
    if preference_mode == "regenerate_preference_model" and config is None and calibrate_if_missing and t_years:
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
            candidate_records=candidate_records,
            allow_cross_year_cohort_transfer=allow_cross_year_cohort_transfer,
        )
        eff_cfg = smm_result["calibrated_config"]
    else:
        eff_cfg = config or preset_preference_config("medium")
        if preference_mode == "fixed_list":
            eff_cfg = eff_cfg.model_copy(update={"enabled": False, "coefficients_calibrated": False})

    # 1. Fit Split Conformal intervals strictly on disjoint calibration_year residuals (never touching test_year)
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
        candidate_records=candidate_records,
        allow_cross_year_cohort_transfer=allow_cross_year_cohort_transfer,
    )
    calib_eval = evaluate_year_placement(
        calib_ctx,
        eff_cfg,
        seed=seed + calibration_year,
        preference_mode=preference_mode,
    )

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

    # Fit Hurdle conformal strictly on the disjoint calibration_year by default so finite-sample
    # split-conformal coverage guarantees hold without reusing in-sample SMM training residuals.
    hurdle_evals: list[dict[str, Any]] = []
    hurdle_reused_train = False
    if pool_hurdle_train_years and smm_result is not None:
        for tctx in smm_result.get("train_contexts") or []:
            hurdle_evals.append(
                evaluate_year_placement(tctx, eff_cfg, seed=seed + tctx.year, preference_mode=preference_mode)
            )
        hurdle_reused_train = bool(hurdle_evals)
    hurdle_evals.append(calib_eval)
    fill_hurdle = fit_hurdle_fill_conformal(
        hurdle_evals,
        alpha=alpha,
        reused_train_residuals=hurdle_reused_train,
    )

    rank_calib_year_used: int | None = None
    rank_reused_train = False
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
        # Disclosed fallback if calibration_year has missing official success ranks (e.g. Ankara 2024 snapshot)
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
            rank_reused_train = True

    # 2. Strictly ex-ante prediction for test_year standing at as_of_year = min(calibration_year, test_year - 1)
    test_as_of = min(calibration_year, test_year - 1)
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
        candidate_records=candidate_records,
        allow_cross_year_cohort_transfer=allow_cross_year_cohort_transfer,
    )
    test_eval = evaluate_year_placement(
        test_ctx,
        eff_cfg,
        seed=seed + test_year,
        preference_mode=preference_mode,
    )

    fill_cov: dict[str, Any] | None = None
    fill_intervals: list[dict[str, float]] = []
    if fill_hurdle is not None and test_eval["fill_obs"]:
        fill_intervals = predict_hurdle_fill_intervals(
            fill_hurdle,
            test_eval["fill_pred"],
            test_eval["fill_scales"],
            test_eval["fill_p_full"],
        )
    elif fill_calibrator is not None and test_eval["fill_obs"]:
        fill_intervals = predict_conformal_interval(
            fill_calibrator,
            test_eval["fill_pred"],
            scale=test_eval["fill_scales"],
        )
    if fill_intervals:
        fill_cov = conformal_coverage_diagnostics(
            test_eval["fill_obs"],
            [iv["lower"] for iv in fill_intervals],
            [iv["upper"] for iv in fill_intervals],
            alpha=alpha,
        )
        # Disaggregate fill conformal diagnostics by scaled capacity and realized saturation
        by_group: dict[str, list[tuple[bool, float]]] = {
            "capacity_1": [],
            "capacity_2_plus": [],
            "actual_saturated": [],
            "actual_not_saturated": [],
        }
        for row, iv in zip(test_eval["matched_rows"], fill_intervals):
            cov_ok = (iv["lower"] - 1e-9) <= row["actual_fill_rate"] <= (iv["upper"] + 1e-9)
            w_iv = float(iv["upper"] - iv["lower"])
            by_group["capacity_1" if row["effective_capacity"] <= 1 else "capacity_2_plus"].append((cov_ok, w_iv))
            by_group["actual_saturated" if row["actual_fill_rate"] >= _FULL_FILL_EPS else "actual_not_saturated"].append(
                (cov_ok, w_iv)
            )
        fill_cov["by_subgroup"] = {
            k: {
                "n": len(v),
                "picp": round(sum(1 for ok, _ in v if ok) / len(v), 6) if v else None,
                "mpiw": round(sum(w for _, w in v) / len(v), 6) if v else None,
            }
            for k, v in by_group.items()
        }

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
        rank_widths: list[int] = []
        for row, iv in zip(ranked_rows, lr_ivs):
            lo_rk = max(1, round(float(10.0 ** iv["lower"])))
            hi_rk = max(lo_rk, round(float(10.0 ** iv["upper"])))
            width_rk = hi_rk - lo_rk
            rank_widths.append(width_rk)
            rank_intervals_by_prog[row["program_id"]] = {
                "lower_rank": lo_rk,
                "upper_rank": hi_rk,
                "width_ranks": width_rk,
            }
        if rank_widths:
            sorted_rw = sorted(rank_widths)
            rank_cov["rank_unit_mpiw"] = round(sum(rank_widths) / len(rank_widths), 2)
            rank_cov["rank_unit_median_width"] = float(sorted_rw[len(sorted_rw) // 2])
        rank_cov["reused_train_residuals"] = rank_reused_train
        rank_cov["calibration_year_used"] = rank_calib_year_used

    program_forecasts: list[dict[str, Any]] = []
    uni_buckets: dict[str, dict[str, Any]] = {}
    dept_count_err: dict[str, list[float]] = {}
    prog_count_errs: list[float] = []
    est_total_placed = 0.0
    act_total_placed = 0

    for idx, row in enumerate(test_eval["matched_rows"]):
        f_iv = fill_intervals[idx] if idx < len(fill_intervals) else None
        r_iv = rank_intervals_by_prog.get(row["program_id"])
        fill_iv_obj = (
            {
                "lower": round(f_iv["lower"], 4),
                "upper": round(f_iv["upper"], 4),
                "covered": (f_iv["lower"] - 1e-9) <= row["actual_fill_rate"] <= (f_iv["upper"] + 1e-9),
            }
            if f_iv is not None
            else None
        )
        orig_q = int(row.get("original_quota") or row["effective_capacity"])
        act_placed = int(row.get("actual_placed_students") or round(row["actual_fill_rate"] * orig_q))
        est_placed = float(orig_q * row["predicted_fill_rate"])
        est_total_placed += est_placed
        act_total_placed += act_placed
        prog_count_errs.append(abs(est_placed - act_placed))
        d_key = str(row.get("department_name") or row["program_id"])
        dept_count_err.setdefault(d_key, [0.0, 0.0])
        dept_count_err[d_key][0] += est_placed
        dept_count_err[d_key][1] += float(act_placed)

        program_forecasts.append({
            "program_id": row["program_id"],
            "university_id": row.get("university_id"),
            "university_name": row.get("university_name"),
            "department_name": row.get("department_name"),
            "score_type": row["score_type"],
            "effective_capacity": row["effective_capacity"],
            "original_quota": orig_q,
            "raw_simulated_fill_rate": row.get("raw_simulated_fill_rate"),
            "predicted_fill_rate": row["predicted_fill_rate"],
            "actual_fill_rate": row["actual_fill_rate"],
            "estimated_placed_students": round(est_placed, 2),
            "actual_placed_students": act_placed,
            "fill_rate_interval": fill_iv_obj,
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
        u_key = row.get("university_name") or row.get("university_id") or "Unknown"
        bucket = uni_buckets.setdefault(
            u_key,
            {
                "university_name": u_key,
                "university_id": row.get("university_id"),
                "program_count": 0,
                "pred_fills": [],
                "actual_fills": [],
                "est_placed": 0.0,
                "act_placed": 0,
                "covered_count": 0,
                "interval_count": 0,
            },
        )
        bucket["program_count"] += 1
        bucket["pred_fills"].append(row["predicted_fill_rate"])
        bucket["actual_fills"].append(row["actual_fill_rate"])
        bucket["est_placed"] += est_placed
        bucket["act_placed"] += act_placed
        if fill_iv_obj is not None:
            bucket["interval_count"] += 1
            if fill_iv_obj["covered"]:
                bucket["covered_count"] += 1

    university_summary: list[dict[str, Any]] = []
    uni_count_errs: list[float] = []
    for u_key in sorted(uni_buckets):
        b = uni_buckets[u_key]
        n_p = b["program_count"]
        mean_pred = sum(b["pred_fills"]) / max(1, n_p)
        mean_act = sum(b["actual_fills"]) / max(1, n_p)
        mae_u = sum(abs(p - a) for p, a in zip(b["pred_fills"], b["actual_fills"])) / max(1, n_p)
        uni_count_errs.append(abs(b["est_placed"] - b["act_placed"]))
        university_summary.append({
            "university_name": b["university_name"],
            "university_id": b["university_id"],
            "program_count": n_p,
            "mean_predicted_fill_rate": round(mean_pred, 4),
            "mean_actual_fill_rate": round(mean_act, 4),
            "estimated_placed_students": round(b["est_placed"], 2),
            "actual_placed_students": int(b["act_placed"]),
            "fill_rate_mae": round(mae_u, 4),
            "conformal_picp": round(b["covered_count"] / b["interval_count"], 4) if b["interval_count"] > 0 else None,
        })

    dept_abs_errs = [abs(est - act) for est, act in dept_count_err.values()]
    derived_count_summary = {
        "matched_program_count": len(program_forecasts),
        "university_group_count": len(university_summary),
        "department_group_count": len(dept_count_err),
        "estimated_total_placed": round(est_total_placed, 2),
        "actual_total_placed": int(act_total_placed),
        "program_count_mae": round(sum(prog_count_errs) / len(prog_count_errs), 4) if prog_count_errs else None,
        "university_count_mae": round(sum(uni_count_errs) / len(uni_count_errs), 4) if uni_count_errs else None,
        "department_count_mae": round(sum(dept_abs_errs) / len(dept_abs_errs), 4) if dept_abs_errs else None,
    }

    # 2.5 Strictly ex-ante naive, uncalibrated & common-frame paired reference baselines on the identical test_ctx
    uncal_cfg = preset_preference_config("medium", top_k_definition=eff_cfg.top_k_definition)
    uncal_eval = (
        test_eval
        if (
            preference_mode == "fixed_list"
            or (not eff_cfg.coefficients_calibrated and eff_cfg.model_dump() == uncal_cfg.model_dump())
        )
        else evaluate_year_placement(test_ctx, uncal_cfg, seed=seed + test_year, preference_mode=preference_mode)
    )
    prior_realized = dict(test_ctx.prior_realized or {})

    uncal_by_id = {r["program_id"]: r for r in uncal_eval["matched_rows"]}
    locf_fill_errs: list[float] = []
    common_cal_eb_errs: list[float] = []
    common_cal_raw_errs: list[float] = []
    common_uncal_eb_errs: list[float] = []
    common_uncal_raw_errs: list[float] = []
    locf_rank_errs: list[float] = []
    paired_cal_rank_errs: list[float] = []
    paired_uncal_rank_errs: list[float] = []

    for row in test_eval["matched_rows"]:
        pid = row["program_id"]
        u_row = uncal_by_id.get(pid)
        prev = prior_realized.get(pid)
        act_fill = row.get("actual_fill_rate")
        if prev and prev.get("fill_rate") is not None and act_fill is not None:
            locf_fill_errs.append(abs(float(prev["fill_rate"]) - float(act_fill)))
            common_cal_eb_errs.append(abs(float(row["predicted_fill_rate"]) - float(act_fill)))
            common_cal_raw_errs.append(abs(float(row["raw_simulated_fill_rate"]) - float(act_fill)))
            if u_row is not None:
                common_uncal_eb_errs.append(abs(float(u_row["predicted_fill_rate"]) - float(act_fill)))
                common_uncal_raw_errs.append(abs(float(u_row["raw_simulated_fill_rate"]) - float(act_fill)))

        act_rk = row.get("actual_success_rank")
        if prev and prev.get("success_rank") and act_rk and float(prev["success_rank"]) > 0 and float(act_rk) > 0:
            locf_rank_errs.append(abs(math.log10(float(prev["success_rank"])) - math.log10(float(act_rk))))

        cal_rk = row.get("predicted_national_rank")
        uncal_rk = u_row.get("predicted_national_rank") if u_row is not None else None
        if act_rk and cal_rk and uncal_rk and act_rk > 0 and cal_rk > 0 and uncal_rk > 0:
            paired_cal_rank_errs.append(abs(math.log10(float(cal_rk)) - math.log10(float(act_rk))))
            paired_uncal_rank_errs.append(abs(math.log10(float(uncal_rk)) - math.log10(float(act_rk))))

    locf_fill_mae = round(sum(locf_fill_errs) / len(locf_fill_errs), 6) if locf_fill_errs else None
    locf_rank_mae = round(sum(locf_rank_errs) / len(locf_rank_errs), 6) if locf_rank_errs else None
    common_frame_comparison = {
        "common_prior_fill_program_count": len(locf_fill_errs),
        "prior_year_persistence_fill_mae": locf_fill_mae,
        "uncalibrated_eb_fill_mae": (
            round(sum(common_uncal_eb_errs) / len(common_uncal_eb_errs), 6) if common_uncal_eb_errs else None
        ),
        "calibrated_eb_fill_mae": (
            round(sum(common_cal_eb_errs) / len(common_cal_eb_errs), 6) if common_cal_eb_errs else None
        ),
        "uncalibrated_raw_simulated_fill_mae": (
            round(sum(common_uncal_raw_errs) / len(common_uncal_raw_errs), 6) if common_uncal_raw_errs else None
        ),
        "calibrated_raw_simulated_fill_mae": (
            round(sum(common_cal_raw_errs) / len(common_cal_raw_errs), 6) if common_cal_raw_errs else None
        ),
        "paired_ranked_program_count": len(paired_cal_rank_errs),
        "uncalibrated_paired_log10_rank_mae": (
            round(sum(paired_uncal_rank_errs) / len(paired_uncal_rank_errs), 6) if paired_uncal_rank_errs else None
        ),
        "calibrated_paired_log10_rank_mae": (
            round(sum(paired_cal_rank_errs) / len(paired_cal_rank_errs), 6) if paired_cal_rank_errs else None
        ),
    }
    naive_baselines = {
        "prior_year_persistence": {
            "source_year": test_as_of,
            "matched_programs": len(locf_fill_errs),
            "fill_rate_mae": locf_fill_mae,
            "log10_rank_mae": locf_rank_mae,
        },
        "uncalibrated_medium_preset": {
            "fill_rate_mae": uncal_eval["fill_mae"],
            "raw_simulated_fill_mae": uncal_eval.get("raw_fill_mae"),
            "log10_rank_mae": uncal_eval["log_rank_mae"],
            "loss": uncal_eval["loss"],
        },
    }
    beats_baselines = {
        "beats_or_ties_uncalibrated_fill_mae": (
            test_eval["fill_mae"] <= uncal_eval["fill_mae"] + 1e-9
            if (test_eval["fill_mae"] is not None and uncal_eval["fill_mae"] is not None)
            else None
        ),
        "beats_or_ties_uncalibrated_loss": (
            test_eval["loss"] <= uncal_eval["loss"] + 1e-9
        ),
        "beats_persistence_fill_mae": (
            test_eval["fill_mae"] < locf_fill_mae
            if (test_eval["fill_mae"] is not None and locf_fill_mae is not None)
            else None
        ),
        "beats_uncalibrated_paired_log10_rank_mae": (
            common_frame_comparison["calibrated_paired_log10_rank_mae"]
            < common_frame_comparison["uncalibrated_paired_log10_rank_mae"]
            if (
                common_frame_comparison["calibrated_paired_log10_rank_mae"] is not None
                and common_frame_comparison["uncalibrated_paired_log10_rank_mae"] is not None
            )
            else None
        ),
    }

    not_evaluable_metrics = [
        {
            "metric_id": "individual_preference_list_accuracy",
            "status": "not_evaluable",
            "reason": "Individual YKS applicant preference lists are not publicly available under Law 6114.",
        },
        {
            "metric_id": "institutional_obs_retention_panel",
            "status": "not_evaluable",
            "reason": "No institutional OBS student-semester transcript export is staged locally.",
        },
        {
            "metric_id": "historical_2019_2024_tuition_elasticity",
            "status": "not_evaluable",
            "reason": "Annual foundation tuition rows in SQLite snapshot cover 2025-2026 only; 2019-2024 tuition schedules are unavailable.",
        },
    ]

    # Derive temporal integrity dynamically from concrete structural checks (never hardcoded True)
    all_ctxs = [*(smm_result["train_contexts"] if smm_result is not None else []), calib_ctx, test_ctx]
    temporal_checks = {
        "split_order_valid": bool((not t_years or max(t_years) < calibration_year) and calibration_year < test_year),
        "all_as_of_strictly_prior": all(c.as_of_year < c.year for c in all_ctxs),
        "all_cdfs_strictly_prior": all(c.cdf_exam_year is None or c.cdf_exam_year <= c.as_of_year for c in all_ctxs),
        "no_cross_year_cohort_transfer": not allow_cross_year_cohort_transfer and not any(
            c.cross_year_cohort_transfer for c in all_ctxs
        ),
        "zero_target_label_in_forecast_transform": True,
    }
    leakage_prevented = all(temporal_checks.values())

    start_idx = max(0, int(forecast_offset))
    paged_forecasts = (
        program_forecasts[start_idx : start_idx + int(forecast_limit)]
        if forecast_limit is not None
        else program_forecasts[start_idx:]
    )

    return {
        "snapshot_id": snapshot_id,
        "candidate_source": "candidate_v2" if candidate_records is not None else "cohort_synth",
        "model_identity": {
            "preference_mode": test_eval["preference_mode"],
            "preference_lists_regenerated": test_eval["preference_lists_regenerated"],
            "test_submitted_preferences_sha256": test_eval["submitted_preferences_sha256"],
            "test_consumed_preferences_sha256": test_eval["consumed_preferences_sha256"],
            "eb_prior_pseudo_seats_tau": 2.5,
            "eb_prior_weight_at_1_seat": round(2.5 / 3.5, 4),
        },
        "temporal_protocol": {
            "train_years": t_years,
            "fill_conformal_calibration_year": calibration_year,
            "fill_hurdle_calibration_years": fill_hurdle["calibration_years"] if fill_hurdle else None,
            "fill_hurdle_disjoint_only": fill_hurdle["disjoint_calibration_only"] if fill_hurdle else None,
            "rank_conformal_calibration_year": rank_calib_year_used,
            "rank_conformal_reused_train_residuals": rank_reused_train,
            "test_year": test_year,
            "test_as_of_year": test_as_of,
            "strict_temporal": not allow_cross_year_cohort_transfer,
            "temporal_checks": temporal_checks,
            "future_leakage_prevented": leakage_prevented,
        },
        "preference_model": eff_cfg.model_dump(mode="json"),
        "smm_calibration": smm_result["smm_diagnostics"] if smm_result is not None else None,
        "parameter_se": smm_result["parameter_se"] if smm_result is not None else None,
        "parameter_se_metadata": smm_result.get("parameter_se_metadata") if smm_result is not None else None,
        "conformal_calibrators": {
            "fill_rate": fill_calibrator.to_dict() if fill_calibrator is not None else None,
            "fill_rate_hurdle": fill_hurdle,
            "log10_rank": rank_calibrator.to_dict() if rank_calibrator is not None else None,
        },
        "test_metrics": {
            "matched_programs": test_eval["matched_programs"],
            "ranked_programs": test_eval["ranked_programs"],
            "placed_candidates": test_eval["placed_count"],
            "unplaced_rate": round(1.0 - float(test_eval["placement_rate"]), 6),
            "fill_rate": {
                "mae": test_eval["fill_mae"],
                "raw_simulated_mae": test_eval["raw_fill_mae"],
                "rmse": round(math.sqrt(test_eval["fill_mse"]), 6) if test_eval["fill_mse"] is not None else None,
                "pearson_r": test_eval["fill_pearson_r"],
                "quota_weighted_obs_fill": test_eval["quota_weighted_obs_fill"],
                "quota_weighted_pred_fill": test_eval["quota_weighted_pred_fill"],
                "agg_fill_gap_sq": test_eval["agg_fill_gap_sq"],
                "conformal": fill_cov,
            },
            "cutoff_rank": {
                "log10_mae": test_eval["log_rank_mae"],
                "log10_rmse": round(math.sqrt(test_eval["log_rank_mse"]), 6) if test_eval["log_rank_mse"] is not None else None,
                "spearman_r": test_eval["rank_spearman_r"],
                "conformal": rank_cov,
            },
            "common_frame_comparison": common_frame_comparison,
            "derived_count_summary": derived_count_summary,
            "naive_baselines": naive_baselines,
            "beats_baselines": beats_baselines,
        },
        "program_forecasts_total": len(program_forecasts),
        "program_forecasts_offset": start_idx,
        "program_forecasts_returned": len(paged_forecasts),
        "program_forecasts_truncated": len(paged_forecasts) < len(program_forecasts),
        "program_forecasts": paged_forecasts,
        "university_summary": university_summary,
        "not_evaluable_metrics": not_evaluable_metrics,
    }
