"""Deterministic Rule-Based and Calibrated Logit micro-baselines for 3-engine validation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from societytwin.uncertainty.calibration import (
    jensen_shannon_divergence,
    softmax,
    total_variation_distance,
)


def _norm_opt(oid: str) -> str:
    return oid.strip().lower()


def _extract_features(record: Mapping[str, Any], tariff_change_pct: float | None = None) -> dict[str, float]:
    age_val = record.get("age")
    if isinstance(age_val, (int, float)):
        age = float(age_val)
    else:
        ag = str(record.get("age_group") or "30-34")
        age = 90.0 if ag.startswith("90") else float(ag.split("-")[0]) + 2.0 if "-" in ag else 32.0

    labour = str(record.get("labour_status") or "").lower()
    edu = str(record.get("education_level") or "").lower()
    urban = str(record.get("urbanicity") or "").lower()
    income_q = record.get("income_quintile")
    ses_score = record.get("ses_score")
    car_own = record.get("car_ownership")
    concession = record.get("concession_eligible")
    concession_kind = str(record.get("concession_eligibility") or "").strip().lower()
    is_student_concession = "student" in concession_kind

    is_senior = (
        1.0
        if (
            age >= 65.0
            or concession_kind == "65plus_free_law_4736"
            or (concession is True and not is_student_concession)
        )
        else 0.0
    )
    is_student = (
        1.0
        if (
            18.0 <= age <= 24.0
            or is_student_concession
            or str(record.get("occupation_group") or "") == "student"
            or labour == "student"
        )
        else 0.0
    )
    is_employed = 1.0 if labour in ("employed", "working") else 0.0
    is_unemployed = 1.0 if labour == "unemployed" else 0.0
    is_high_edu = 1.0 if any(k in edu for k in ("higher", "university", "bachelor", "graduate")) else 0.0
    is_urban = 1.0 if "centre" in urban or "center" in urban or "urban" in urban else 0.0

    if isinstance(income_q, (int, float)):
        inc_norm = (float(income_q) - 3.0) / 2.0  # [-1, +1]
    elif isinstance(ses_score, (int, float)):
        inc_norm = max(-1.0, min(1.0, (float(ses_score) - 100.0) / 40.0))
    else:
        inc_norm = 0.35 * is_employed + 0.35 * is_high_edu - 0.55 * is_unemployed

    has_car = 1.0 if car_own is True else (0.0 if car_own is False else (1.0 if inc_norm > 0.45 else 0.0))
    shock = float(tariff_change_pct or 0.0) / 100.0
    raw_km = record.get("trip_distance_km") if "trip_distance_km" in record else record.get("trip_km")
    trip_km = float(raw_km) if isinstance(raw_km, (int, float)) else None

    return {
        "age": age,
        "is_senior": is_senior,
        "is_student": is_student,
        "is_employed": is_employed,
        "is_unemployed": is_unemployed,
        "is_high_edu": is_high_edu,
        "is_urban": is_urban,
        "inc_norm": max(-1.0, min(1.0, inc_norm)),
        "has_car": has_car,
        "shock": shock,
        "trip_km": trip_km,
    }


def predict_rule_based_choice(
    record: Mapping[str, Any],
    option_ids: Sequence[str],
    *,
    tariff_change_pct: float | None = None,
) -> dict[str, Any]:
    """Predict deterministic micro-economic rule choice for one persona over closed options."""
    if not option_ids:
        raise ValueError("option_ids cannot be empty")
    f = _extract_features(record, tariff_change_pct=tariff_change_pct)
    norm_map = {_norm_opt(oid): oid for oid in option_ids}
    norm_keys = set(norm_map)

    # 1. Transit fare domain rules (Ankara Law 4736 65+ exemption, car access, price elasticity)
    if {"maintain_usage", "reduce_optional_trips"} & norm_keys:
        if f["is_senior"] > 0.5 and "maintain_usage" in norm_map:
            chosen = norm_map["maintain_usage"]
            reason = "Senior 65+ Law 4736 concession insulates against fare increases."
        elif f["shock"] <= 0.0 and "maintain_usage" in norm_map:
            chosen = norm_map["maintain_usage"]
            reason = "No positive fare shock; maintains baseline transit trips."
        elif f["has_car"] > 0.5 and f["inc_norm"] > 0.30 and f["shock"] >= 0.25 and "switch_to_private_car_or_taxi" in norm_map:
            chosen = norm_map["switch_to_private_car_or_taxi"]
            reason = "High-income car owner shifts marginal trips after >=25% fare rise."
        elif f["is_unemployed"] > 0.5 or f["inc_norm"] < -0.15 or f["is_student"] > 0.5:
            walkable = f["trip_km"] is None or f["trip_km"] <= 3.0
            if f["shock"] >= 0.30 and f["is_urban"] > 0.5 and walkable and "switch_to_walking" in norm_map:
                chosen = norm_map["switch_to_walking"]
                reason = "Budget-constrained urban resident substitutes short transit trips with walking."
            else:
                chosen = norm_map.get("reduce_optional_trips", option_ids[0])
                reason = "Budget-constrained resident curtails discretionary transit usage."
        elif f["shock"] >= 0.15 and "reduce_optional_trips" in norm_map:
            chosen = norm_map["reduce_optional_trips"]
            reason = "Moderate fare hike trims optional trips while preserving commuting."
        else:
            chosen = norm_map.get("maintain_usage", option_ids[0])
            reason = "Maintains essential commuting usage under modest adjustment."
        return {"choice": chosen, "rule_reason": reason}

    # 2. Generic yes/no or support/oppose policy rule heuristic
    if {"yes", "no"} <= norm_keys or {"support", "oppose"} <= norm_keys:
        pos_id = norm_map.get("yes") or norm_map.get("support") or option_ids[0]
        neg_id = norm_map.get("no") or norm_map.get("oppose") or option_ids[-1]
        if f["shock"] > 0.0:
            # Higher price shock reduces support unless senior/insulated
            chosen = pos_id if (f["is_senior"] > 0.5 and f["shock"] < 0.25) else neg_id
            reason = "Rule evaluates net cost incidence from positive price change."
        else:
            chosen = pos_id if (f["inc_norm"] >= -0.2 or f["is_urban"] > 0.5) else neg_id
            reason = "Rule supports non-cost-increasing / relief scenario."
        return {"choice": chosen, "rule_reason": reason}

    return {"choice": option_ids[0], "rule_reason": "Default structural first-option baseline."}


def _logit_scores_for_options(
    f: dict[str, float],
    option_ids: Sequence[str],
) -> list[float]:
    scores: list[float] = []
    for idx, oid in enumerate(option_ids):
        k = _norm_opt(oid)
        if k == "maintain_usage":
            u = 0.85 + 1.25 * f["is_senior"] + 0.45 * f["inc_norm"] + 0.35 * f["is_employed"] - 2.1 * max(0.0, f["shock"])
        elif k == "reduce_optional_trips":
            u = 0.35 + 1.9 * max(0.0, f["shock"]) - 0.30 * f["inc_norm"] + 0.40 * f["is_student"] - 0.55 * f["is_senior"]
        elif k == "switch_to_walking":
            dist_pen = -0.95 if (f.get("trip_km") is not None and float(f["trip_km"]) > 3.0) else 0.0
            u = -0.35 + 1.15 * max(0.0, f["shock"]) + 0.50 * f["is_urban"] - 0.55 * f["inc_norm"] - 0.60 * f["is_senior"] + dist_pen
        elif k == "switch_to_private_car_or_taxi":
            u = -1.65 + 1.45 * f["has_car"] + 1.15 * f["inc_norm"] + 1.05 * max(0.0, f["shock"])
        elif k in ("unsure", "other", "neutral"):
            u = -0.95 - 0.15 * f["is_high_edu"]
        elif k in ("yes", "support", "strongly_support"):
            u = 0.25 + 0.35 * f["inc_norm"] + 0.20 * f["is_high_edu"] - 1.65 * f["shock"]
        elif k in ("no", "oppose", "strongly_oppose"):
            u = -0.15 - 0.25 * f["inc_norm"] + 1.55 * f["shock"]
        else:
            u = -0.20 * idx + 0.15 * f["inc_norm"]
        scores.append(float(u))
    return scores


def predict_logit_baseline_choice(
    record: Mapping[str, Any],
    option_ids: Sequence[str],
    *,
    tariff_change_pct: float | None = None,
    temperature: float = 1.0,
) -> dict[str, Any]:
    """Predict multinomial logit probability distribution and modal choice over options."""
    if not option_ids:
        raise ValueError("option_ids cannot be empty")
    f = _extract_features(record, tariff_change_pct=tariff_change_pct)
    logits = np.asarray(_logit_scores_for_options(f, option_ids), dtype=np.float64)[None, :]
    probs_arr = softmax(logits, temperature=max(0.05, float(temperature)))[0]
    best_idx = int(np.argmax(probs_arr))
    probs_map = {oid: round(float(p), 6) for oid, p in zip(option_ids, probs_arr.tolist())}
    return {
        "choice": option_ids[best_idx],
        "confidence": round(float(probs_arr[best_idx]), 6),
        "probs": probs_map,
    }


def compare_three_engines(
    members: Sequence[Mapping[str, Any]],
    option_ids: Sequence[str],
    primary_choices: Sequence[str | None],
    *,
    weights: Sequence[float] | None = None,
    tariff_change_pct: float | None = None,
    engine_label: str = "llm",
    temperature: float = 1.0,
    jsd_alert_threshold: float = 0.20,
) -> dict[str, Any]:
    """Compare Rule-Based, Calibrated Logit, and Primary/LLM engines on the exact same cohort."""
    if len(members) != len(primary_choices):
        raise ValueError("members and primary_choices must have equal length")
    if not option_ids:
        raise ValueError("option_ids cannot be empty")

    w_arr = [float(weights[i]) if weights is not None else float(members[i].get("analysis_weight") or 1.0) for i in range(len(members))]
    tot_w = sum(w for w, c in zip(w_arr, primary_choices) if c in option_ids)

    rule_choices = [predict_rule_based_choice(m, option_ids, tariff_change_pct=tariff_change_pct)["choice"] for m in members]
    logit_preds = [
        predict_logit_baseline_choice(m, option_ids, tariff_change_pct=tariff_change_pct, temperature=temperature)
        for m in members
    ]
    logit_choices = [lp["choice"] for lp in logit_preds]

    def _dist(choices: Sequence[str | None]) -> list[float]:
        vec = [0.0] * len(option_ids)
        idx_map = {oid: i for i, oid in enumerate(option_ids)}
        used_w = 0.0
        for w, ch in zip(w_arr, choices):
            if ch in idx_map:
                vec[idx_map[ch]] += w
                used_w += w
        if used_w <= 0.0:
            return [1.0 / len(option_ids)] * len(option_ids)
        return [v / used_w for v in vec]

    # For Logit baseline, use weighted expected probability vector for smooth distributional fidelity
    logit_dist = [0.0] * len(option_ids)
    w_all = sum(w_arr) or 1.0
    for w, lp in zip(w_arr, logit_preds):
        for idx, oid in enumerate(option_ids):
            logit_dist[idx] += (w / w_all) * lp["probs"][oid]

    p_dist = _dist(primary_choices)
    r_dist = _dist(rule_choices)

    def _agreement(c1: Sequence[str | None], c2: Sequence[str | None]) -> float | None:
        valid_pairs = [(a, b) for a, b in zip(c1, c2) if a in option_ids and b in option_ids]
        if not valid_pairs:
            return None
        return round(sum(1 for a, b in valid_pairs if a == b) / len(valid_pairs), 4)

    pr_tvd = round(total_variation_distance(p_dist, r_dist), 6) if tot_w > 0 else None
    pr_jsd = round(jensen_shannon_divergence(p_dist, r_dist), 6) if tot_w > 0 else None
    pl_tvd = round(total_variation_distance(p_dist, logit_dist), 6) if tot_w > 0 else None
    pl_jsd = round(jensen_shannon_divergence(p_dist, logit_dist), 6) if tot_w > 0 else None
    rl_tvd = round(total_variation_distance(r_dist, logit_dist), 6)
    rl_jsd = round(jensen_shannon_divergence(r_dist, logit_dist), 6)

    div_alert = bool(
        pr_jsd is not None and pl_jsd is not None and pr_jsd > jsd_alert_threshold and pl_jsd > jsd_alert_threshold
    )

    return {
        "n_respondents": len(members),
        "primary_engine": engine_label,
        "distributions": {
            engine_label: {oid: round(p, 6) for oid, p in zip(option_ids, p_dist)},
            "rule_based": {oid: round(p, 6) for oid, p in zip(option_ids, r_dist)},
            "logit_baseline": {oid: round(p, 6) for oid, p in zip(option_ids, logit_dist)},
        },
        "pairwise": {
            f"{engine_label}_vs_rule": {
                "tvd": pr_tvd,
                "jsd": pr_jsd,
                "agreement_rate": _agreement(primary_choices, rule_choices),
            },
            f"{engine_label}_vs_logit": {
                "tvd": pl_tvd,
                "jsd": pl_jsd,
                "agreement_rate": _agreement(primary_choices, logit_choices),
            },
            "rule_vs_logit": {
                "tvd": rl_tvd,
                "jsd": rl_jsd,
                "agreement_rate": _agreement(rule_choices, logit_choices),
            },
        },
        "divergence_alert": div_alert,
        "jsd_alert_threshold": jsd_alert_threshold,
        "note": (
            f"Warning: {engine_label} choices diverge sharply from both Rule-Based (JSD={pr_jsd}) and Logit (JSD={pl_jsd}) baselines."
            if div_alert
            else f"Checked {engine_label} against deterministic Rule-Based and Multinomial Logit baselines on identical cohort."
        ),
    }
