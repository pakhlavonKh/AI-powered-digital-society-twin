"""Empirical human microdata (WVS/EBRD + PPI) and TÜİK Youth 2021–2025 subgroup evaluators."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from societytwin.empirical.tuik_xls import (
    parse_tuik_youth_genai_2025,
    parse_tuik_youth_satisfaction_series,
)
from societytwin.population.canonical import CanonicalPersona
from societytwin.survey.metrics import distribution_metrics, pearson
from societytwin.uncertainty.bootstrap import prediction_powered_inference


def _wvs_binary_life_satisfaction(p: CanonicalPersona) -> float | None:
    raw = (p.unmapped_fields.get("observed_outcomes") or {}).get("wvs_q49_life_satisfaction")
    if isinstance(raw, (int, float)) and 1 <= int(raw) <= 10:
        return 1.0 if int(raw) >= 7 else 0.0
    return None


def _wvs_binary_happiness(p: CanonicalPersona) -> float | None:
    raw = (p.unmapped_fields.get("observed_outcomes") or {}).get("wvs_q46_happiness")
    if isinstance(raw, (int, float)) and 1 <= int(raw) <= 4:
        return 1.0 if int(raw) in (1, 2) else 0.0
    return None


def _wvs_binary_trust(p: CanonicalPersona) -> float | None:
    raw = (p.unmapped_fields.get("observed_outcomes") or {}).get("wvs_q57_generalized_trust")
    if isinstance(raw, (int, float)) and 1 <= int(raw) <= 2:
        return 1.0 if int(raw) == 1 else 0.0
    return None


def _ebrd_binary_life_satisfaction(p: CanonicalPersona) -> float | None:
    raw = (p.unmapped_fields.get("observed_outcomes") or {}).get("ebrd_q401c")
    if not isinstance(raw, str):
        return None
    low = raw.strip().lower()
    if low in ("strongly agree", "agree"):
        return 1.0
    if low in ("neither agree nor disagree", "disagree", "strongly disagree"):
        return 0.0
    return None


BUILTIN_CONSTRUCT_EXTRACTORS: dict[str, Callable[[CanonicalPersona], float | None]] = {
    "wvs_q49_life_satisfied_ge7": _wvs_binary_life_satisfaction,
    "wvs_q46_happy": _wvs_binary_happiness,
    "wvs_q57_generalized_trust": _wvs_binary_trust,
    "ebrd_q401c_positive": _ebrd_binary_life_satisfaction,
}


def evaluate_microdata_with_ppi(
    personas: Sequence[CanonicalPersona],
    real_preds_by_id: Mapping[str, float],
    *,
    construct_id: str = "wvs_q49_life_satisfied_ge7",
    extractor: Callable[[CanonicalPersona], float | None] | None = None,
    synth_preds: Sequence[float] | None = None,
    alpha: float = 0.05,
) -> dict[str, Any]:
    """Evaluate aligned model predictions against real human respondents and de-bias via PPI.

    Refusals / missing codes in real survey respondents are excluded from the labeled metric
    numerator and explicitly reported via ``non_response_rate`` (never imputed).
    """
    fn = extractor or BUILTIN_CONSTRUCT_EXTRACTORS.get(construct_id)
    if fn is None:
        raise ValueError(f"Unknown construct_id {construct_id!r} and no extractor provided.")

    y_real: list[float] = []
    f_real: list[float] = []
    weights: list[float] = []
    missing_or_refused = 0
    unpredicted = 0

    for p in personas:
        if p.cohort_type != "TR_EMPIRICAL":
            raise ValueError(f"Expected TR_EMPIRICAL persona, got {p.cohort_type!r} ({p.persona_id})")
        y_val = fn(p)
        if y_val is None:
            missing_or_refused += 1
            continue
        if p.persona_id not in real_preds_by_id:
            unpredicted += 1
            continue
        pred = float(real_preds_by_id[p.persona_id])
        if not math.isfinite(pred):
            unpredicted += 1
            continue
        y_real.append(float(y_val))
        f_real.append(pred)
        weights.append(float(p.analysis_weight))

    total_personas = len(personas)
    if not y_real:
        raise ValueError(f"No aligned valid labeled respondents for construct '{construct_id}'.")

    w_sum = sum(weights)
    w_human_mean = sum(w * y for w, y in zip(weights, y_real)) / w_sum
    w_model_mean = sum(w * f for w, f in zip(weights, f_real)) / w_sum
    brier = sum(w * (f - y) ** 2 for w, y, f in zip(weights, y_real, f_real)) / w_sum
    mae = sum(w * abs(f - y) for w, y, f in zip(weights, y_real, f_real)) / w_sum
    corr = pearson(y_real, f_real) if len(y_real) >= 3 else None

    # If no large unlabeled synthetic prediction pool is supplied, pass aligned f_real as fallback
    # so API callers inspect rectifier & uncertainty structure cleanly; full PPI uses large synth_preds.
    fs_pool = list(synth_preds) if (synth_preds is not None and len(synth_preds) > 0) else list(f_real)
    ppi = prediction_powered_inference(fs_pool, y_real, f_real, alpha=alpha)

    return {
        "construct_id": construct_id,
        "total_personas": total_personas,
        "valid_evaluated": len(y_real),
        "missing_or_refused_count": missing_or_refused,
        "non_response_rate": round(missing_or_refused / total_personas, 4) if total_personas else 0.0,
        "unpredicted_count": unpredicted,
        "weighted_human_mean": round(w_human_mean, 6),
        "weighted_raw_model_mean": round(w_model_mean, 6),
        "brier_score": round(brier, 6),
        "mae": round(mae, 6),
        "pearson_r": round(corr, 4) if corr is not None else None,
        "ppi": ppi,
        "used_unlabeled_synthetic_pool": bool(synth_preds is not None and len(synth_preds) > 0),
    }


def evaluate_youth_satisfaction_benchmark(
    csv_path: str | Path,
    pred_shares_by_cell: Mapping[tuple[str, str], Sequence[float]],
    *,
    year: int = 2025,
    level_order: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Compare predicted categorical distributions against TÜİK 58017 sex × age_band truth."""
    parsed = parse_tuik_youth_satisfaction_series(csv_path)
    grouped: dict[tuple[str, str], dict[str, float]] = {}
    ordered_levels: list[str] = []
    for row in parsed:
        val = row["shares_by_year"].get(year)
        if val is None:
            continue
        cell = (row["sex"], row["age_band"])
        grouped.setdefault(cell, {})[row["level_label"]] = float(val)
        if row["level_label"] not in ordered_levels:
            ordered_levels.append(row["level_label"])

    levels = list(level_order) if level_order is not None else ordered_levels
    per_cell: dict[str, Any] = {}
    tvds: list[float] = []
    wass_list: list[float] = []

    for cell, p_map in sorted(pred_shares_by_cell.items()):
        if cell not in grouped:
            continue
        truth_vec = [grouped[cell].get(lv, 0.0) for lv in levels]
        pred_vec = [float(x) for x in p_map]
        if len(truth_vec) != len(pred_vec) or sum(truth_vec) <= 0:
            continue
        t_sum = sum(truth_vec)
        truth_norm = [v / t_sum for v in truth_vec]
        p_sum = sum(pred_vec)
        pred_norm = [v / p_sum for v in pred_vec] if p_sum > 0 else [1.0 / len(pred_vec)] * len(pred_vec)

        m = distribution_metrics(truth_norm, pred_norm, ordinal=True)
        per_cell[f"{cell[0]}:{cell[1]}"] = m
        tvds.append(m["tvd"])
        if "wasserstein" in m:
            wass_list.append(m["wasserstein"])

    return {
        "year": year,
        "cells_evaluated": len(per_cell),
        "mean_tvd": round(sum(tvds) / len(tvds), 6) if tvds else None,
        "mean_wasserstein": round(sum(wass_list) / len(wass_list), 6) if wass_list else None,
        "per_cell": per_cell,
    }


def load_youth_genai_reference(csv_path: str | Path) -> dict[str, dict[str, float | None]]:
    """Return 2025 headline generative AI usage rate by age band (total population share)."""
    rows = parse_tuik_youth_genai_2025(csv_path)
    headline = next((r for r in rows if r["section"] == "headline" and "kullanan" in r["indicator_label"].lower()), None)
    if headline is None:
        return {}
    return dict(headline["shares_by_age_sex"])
