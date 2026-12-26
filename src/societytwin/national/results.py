"""Weighted aggregation of structured experiment responses.

Each final, valid response is weighted by its persona's cohort analysis weight (population weight ÷
inclusion probability) divided by the number of repetitions, so a run estimates the response
distribution of the cohort's eligible *synthetic* population. Uncertainty is shown as an approximate
95% Wilson interval on the Kish effective sample size: it covers persona sampling only, not model
stochasticity, prompt sensitivity or validity. Groups below a minimum size are suppressed.

Wording is descriptive: "within this synthetic experiment, group A selected X more often than group B".
Nothing here estimates a causal effect or a real-world share.
"""

from __future__ import annotations

import math
from typing import Sequence

from societytwin.uncertainty.bootstrap import mrp_poststratify, rao_wu_bootstrap_ci

MIN_GROUP_PERSONAS = 10
MIN_ADEQUATE_PERSONAS = 15
GROUPABLE = (
    "province_code", "sex", "age_group", "marital_status", "education_level", "labour_status",
    "household_size_class", "household_type", "urbanicity",
    "district_name", "ses_tier", "income_quintile", "dwelling_tenure", "car_ownership",
    "primary_commute_mode", "student_status",
)
INFERENCE_NOTE = ("Descriptive results of a synthetic, persona-conditioned AI experiment. Shares estimate the cohort's eligible "
                  "synthetic population under this model and prompt; they are not predictions of real behaviour and do not "
                  "identify causal effects. Intervals reflect persona sampling only.")


def _confidence_flag(personas: int, effective_n: float) -> str:
    return "LOW_CONFIDENCE" if personas < MIN_ADEQUATE_PERSONAS or effective_n < MIN_ADEQUATE_PERSONAS else "ADEQUATE"


def _benchmark_summary_for_scenario(scenario_id: str | None) -> dict | None:
    if not scenario_id:
        return None
    if scenario_id == "transport_fare_001":
        from societytwin.validation.behavioral import get_ankara_transit_fare_bundle

        bundle = get_ankara_transit_fare_bundle()
        return {
            "bundle_id": bundle.bundle_id,
            "scenario_id": bundle.scenario_id,
            "total_benchmarks": len(bundle.benchmarks),
            "available_benchmarks": len(bundle.available_benchmarks()),
            "unavailable_benchmarks": len(bundle.unavailable_benchmarks()),
            "has_direct_ground_truth": any(b.comparability.is_direct_ground_truth for b in bundle.benchmarks),
        }
    return {
        "bundle_id": None,
        "scenario_id": scenario_id,
        "total_benchmarks": 0,
        "available_benchmarks": 0,
        "unavailable_benchmarks": 0,
        "has_direct_ground_truth": False,
    }


def wilson(p: float, n: float, z: float = 1.959964) -> tuple[float, float] | None:
    if n <= 0:
        return None
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def _clustered_effective_n(per_persona: list[tuple[float, float]], share: float, n_eff_personas: float,
                           n_eff_rows: float | None = None) -> float:
    """Effective sample size for one option share when personas answered more than once.

    The persona is the sampling unit; repeated answers of one persona are correlated (same profile, same prompt), so
    they must not count as independent observations. ``per_persona`` holds (persona weight a_i, share y_i of that
    persona's answers choosing the option). The weighted share p = Σ a_i y_i / Σ a_i has the Taylor-linearised
    (cluster-robust, with-replacement) variance

        Var(p) ≈ n/(n-1) · Σ a_i² (y_i − p)² / (Σ a_i)²

    and the effective n is p(1−p)/Var(p) (the design-effect form). Averaging a persona's repetitions legitimately reduces
    its noise, so n* may exceed the number of personas; it is capped at the ROW-level Kish n_eff, because with
    non-negative within-persona correlation repeated answers can never be worth more than independent respondents.
    (Monte Carlo check, audit 2026-12-05: the former cap at the persona count over-covered, ≈99.5% for a nominal 95%.)
    """
    n = len(per_persona)
    total = math.fsum(a for a, _ in per_persona)
    cap = n_eff_rows if n_eff_rows is not None else n_eff_personas
    if n < 2 or total <= 0 or share in (0.0, 1.0):
        return n_eff_personas
    var = n / (n - 1) * math.fsum((a * (y - share)) ** 2 for a, y in per_persona) / total ** 2
    if var <= 0:
        return cap
    return min(share * (1 - share) / var, cap)


def _encode_mrp_cell_key(attrs: dict) -> tuple[int, ...]:
    """Encode universal resident demographics into a 9-feature binary tuple for Ridge-MRP post-stratification."""
    sex_f = 1 if str(attrs.get("sex") or "").lower() == "female" else 0
    age_raw = attrs.get("age")
    if isinstance(age_raw, (int, float)):
        age_v = int(age_raw)
    else:
        ag = str(attrs.get("age_group") or "30-34")
        digits = "".join(ch for ch in ag.split("-", 1)[0] if ch.isdigit())
        age_v = int(digits) if digits else 35
    a_30_49 = 1 if 30 <= age_v < 50 else 0
    a_50_64 = 1 if 50 <= age_v < 65 else 0
    a_65p = 1 if age_v >= 65 else 0

    mar = str(attrs.get("marital_status") or "").lower()
    m_married = 1 if mar in ("married", "evli") else 0
    m_wid_div = 1 if mar in ("widowed", "divorced", "boşandı", "eşi öldü") else 0

    edu = str(attrs.get("education_level") or "").lower()
    e_high = 1 if edu in ("higher_education", "higher", "masters", "doctorate") else 0
    e_usec = 1 if edu == "upper_secondary" else 0

    urb = str(attrs.get("urbanicity") or "").lower()
    u_rural = 1 if urb in ("town_village", "rural") else 0
    return (sex_f, a_30_49, a_50_64, a_65p, m_married, m_wid_div, e_high, e_usec, u_rural)


def build_target_poststrat_frame(table) -> dict | None:
    """Collapse a PyArrow population/cohort table into grouped demographic cells for fast O(1) Ridge-MRP."""
    import numpy as np

    if table is None or getattr(table, "num_rows", 0) < 2:
        return None
    cols = set(table.column_names)
    sexes = table["sex"].to_pylist() if "sex" in cols else [None] * table.num_rows
    ages = table["age"].to_pylist() if "age" in cols else [None] * table.num_rows
    mars = table["marital_status"].to_pylist() if "marital_status" in cols else [None] * table.num_rows
    edus = table["education_level"].to_pylist() if "education_level" in cols else [None] * table.num_rows
    urbs = table["urbanicity"].to_pylist() if "urbanicity" in cols else [None] * table.num_rows
    weights = table["population_weight"].to_pylist() if "population_weight" in cols else [1.0] * table.num_rows

    cell_weights: dict[tuple[int, ...], float] = {}
    for s, a, m, e, u, w in zip(sexes, ages, mars, edus, urbs, weights):
        wv = float(w or 0.0)
        if wv <= 0.0:
            continue
        key = _encode_mrp_cell_key({"sex": s, "age": a, "marital_status": m, "education_level": e, "urbanicity": u})
        cell_weights[key] = cell_weights.get(key, 0.0) + wv
    if len(cell_weights) < 2:
        return None
    ordered_keys = sorted(cell_weights)
    return {
        "design_matrix": np.asarray(ordered_keys, dtype=np.float64),
        "pop_weights": np.asarray([cell_weights[k] for k in ordered_keys], dtype=np.float64),
        "cell_count": len(ordered_keys),
    }


def _distribution(
    rows: list[dict],
    option_ids: list[str],
    *,
    include_rao_wu: bool = True,
    strata_key: str = "province_code",
    n_boot: int = 200,
    seed: int = 42,
    model_draws_by_option: dict[str, Sequence[Sequence[float]]] | None = None,
    paraphrase_draws_by_option: dict[str, Sequence[Sequence[float]]] | None = None,
    poststrat_frame: dict | None = None,
) -> dict:
    total_w = math.fsum(r["weight"] for r in rows)
    by_persona: dict[str, list[dict]] = {}
    for r in rows:
        by_persona.setdefault(r["synthetic_id"], []).append(r)
    repeated = any(len(v) > 1 for v in by_persona.values())
    persona_w = {sid: math.fsum(r["weight"] for r in v) for sid, v in by_persona.items()}
    sq = math.fsum(w ** 2 for w in persona_w.values())
    # Kish effective n over personas. With one answer per persona this equals the former row-level value exactly.
    n_eff = (total_w ** 2 / sq) if sq else 0.0
    personas = len(by_persona)
    sq_rows = math.fsum(r["weight"] ** 2 for r in rows)
    n_eff_rows = (total_w ** 2 / sq_rows) if sq_rows else 0.0

    # Collapse to persona-level units for Rao-Wu bootstrap when personas have repeated answers so
    # repetitions do not artificially inflate the stratified sampling denominator.
    pos_personas = [(sid, v) for sid, v in by_persona.items() if persona_w[sid] > 0]
    rw_weights = [float(persona_w[sid]) for sid, _ in pos_personas]
    rw_strata = [((v[0].get("attributes") or {}).get(strata_key) or "all") for _, v in pos_personas]
    uniform_rep_len = len({len(v) for _, v in pos_personas}) == 1 if pos_personas else False
    paraphrase_ids = sorted({int(r.get("paraphrase_index") or 0) for r in rows})
    has_multi_paraphrase = len(paraphrase_ids) >= 2 and all(
        len({int(r.get("paraphrase_index") or 0) for r in v}) == len(paraphrase_ids)
        for _, v in pos_personas
    )
    has_option_probs = any(isinstance(r.get("option_probs"), dict) and r["option_probs"] for r in rows)
    run_rw = bool(include_rao_wu and len(pos_personas) >= 2 and total_w > 0.0)
    run_mrp = bool(
        poststrat_frame is not None
        and len(pos_personas) >= 6
        and total_w > 0.0
    )
    mrp_X_sample = None
    if run_mrp:
        import numpy as np

        mrp_X_sample = np.asarray(
            [_encode_mrp_cell_key((v[0].get("attributes") or {})) for _, v in pos_personas],
            dtype=np.float64,
        )

    out = []
    for oid in option_ids:
        chosen = [r for r in rows if r["choice"] == oid]
        w = math.fsum(r["weight"] for r in chosen)
        share = w / total_w if total_w else None
        n_ci = n_eff
        if repeated and share is not None:
            per = [(persona_w[sid], math.fsum(r["weight"] for r in v if r["choice"] == oid) / persona_w[sid])
                   for sid, v in pos_personas]
            n_ci = _clustered_effective_n(per, share, n_eff, n_eff_rows)
        entry = {
            "option_id": oid,
            "responses": len(chosen),
            "weighted_share": share,
            "unweighted_share": len(chosen) / len(rows) if rows else None,
            "ci95": wilson(share, n_ci) if share is not None else None,
            "ci_effective_n": n_ci,
        }
        if has_option_probs and total_w > 0:
            prob_w = math.fsum(
                r["weight"] * float((r.get("option_probs") or {}).get(oid, 1.0 if r["choice"] == oid else 0.0))
                for r in rows
            )
            entry["expected_prob_share"] = round(prob_w / total_w, 6)
        if run_mrp and mrp_X_sample is not None and poststrat_frame is not None and share is not None:
            if has_option_probs:
                y_mrp = [
                    math.fsum(
                        r["weight"] * float((r.get("option_probs") or {}).get(oid, 1.0 if r["choice"] == oid else 0.0))
                        for r in v
                    )
                    / persona_w[sid]
                    for sid, v in pos_personas
                ]
            else:
                y_mrp = [math.fsum(r["weight"] for r in v if r["choice"] == oid) / persona_w[sid] for sid, v in pos_personas]
            mrp_res = mrp_poststratify(
                mrp_X_sample,
                y_mrp,
                rw_weights,
                poststrat_frame["design_matrix"],
                poststrat_frame["pop_weights"],
                ridge_alpha=5.0,
            )
            entry["mrp_poststratified_share"] = mrp_res["poststratified_estimate"]
            entry["mrp_shift"] = mrp_res["poststratification_shift"]
        if run_rw and share is not None:
            m_draws = (model_draws_by_option or {}).get(oid)
            p_draws = (paraphrase_draws_by_option or {}).get(oid)
            if m_draws is not None or p_draws is not None:
                # Caller supplied draw matrices aligned to raw rows (or collapsed respondents)
                use_raw_len = (
                    (m_draws is not None and len(m_draws) == len(rows))
                    or (p_draws is not None and len(p_draws) == len(rows))
                )
                if use_raw_len and len(rows) != len(pos_personas):
                    rw_vals = [1.0 if r["choice"] == oid else 0.0 for r in rows]
                    rw_w = [float(r["weight"]) for r in rows]
                    rw_st = [((r.get("attributes") or {}).get(strata_key) or "all") for r in rows]
                else:
                    rw_vals = [math.fsum(r["weight"] for r in v if r["choice"] == oid) / persona_w[sid] for sid, v in pos_personas]
                    rw_w, rw_st = rw_weights, rw_strata
            else:
                rw_vals = [math.fsum(r["weight"] for r in v if r["choice"] == oid) / persona_w[sid] for sid, v in pos_personas]
                rw_w, rw_st = rw_weights, rw_strata
                if has_multi_paraphrase:
                    p_draws = [
                        [
                            sum(1.0 if (r["choice"] == oid) else 0.0 for r in v if int(r.get("paraphrase_index") or 0) == pidx)
                            / max(1, sum(1 for r in v if int(r.get("paraphrase_index") or 0) == pidx))
                            for pidx in paraphrase_ids
                        ]
                        for _, v in pos_personas
                    ]
                    rep_ids = sorted({int(r.get("sample_index") or 1) for r in rows})
                    if len(rep_ids) >= 2 and all(len({int(r.get("sample_index") or 1) for r in v}) == len(rep_ids) for _, v in pos_personas):
                        m_draws = [
                            [
                                sum(1.0 if (r["choice"] == oid) else 0.0 for r in v if int(r.get("sample_index") or 1) == ridx)
                                / max(1, sum(1 for r in v if int(r.get("sample_index") or 1) == ridx))
                                for ridx in rep_ids
                            ]
                            for _, v in pos_personas
                        ]
                elif repeated and uniform_rep_len:
                    m_draws = [[1.0 if r["choice"] == oid else 0.0 for r in v] for _, v in pos_personas]
            rw = rao_wu_bootstrap_ci(
                rw_vals,
                rw_w,
                rw_st,
                model_draws=m_draws,
                paraphrase_draws=p_draws,
                n_boot=n_boot,
                alpha=0.05,
                seed=seed,
            )
            entry["rao_wu_ci95"] = [rw["ci_lower"], rw["ci_upper"]]
            entry["rao_wu_se"] = rw["total_se"]
            entry["variance_shares"] = rw["variance_shares"]
        out.append(entry)
    return {
        "responses": len(rows),
        "personas": personas,
        "effective_n": n_eff,
        "confidence_flag": _confidence_flag(personas, n_eff),
        "ci_method": ("Wilson 95% on the persona-clustered effective n (Taylor-linearised variance over personas; "
                      "repeated answers of a persona are not independent)." if repeated else
                      "Wilson 95% on the Kish effective n (one answer per persona)."),
        "options": out,
    }


def aggregate(final_rows: list[dict], members: dict[str, dict], option_ids: list[str], repetitions: int,
              group_by: list[str] | None = None, min_group: int = MIN_GROUP_PERSONAS,
              *, scenario_id: str | None = None, include_rao_wu: bool = True,
              bootstrap_replicates: int = 200, bootstrap_seed: int = 42,
              model_draws_by_option: dict[str, Sequence[Sequence[float]]] | None = None,
              paraphrase_draws_by_option: dict[str, Sequence[Sequence[float]]] | None = None,
              epistemic_confidence: dict | None = None,
              poststrat_frame: dict | None = None) -> dict:
    valid = [r for r in final_rows if r["status"] == "ok"]
    status_counts: dict[str, int] = {}
    for r in final_rows:
        status_counts[r["status"]] = status_counts.get(r["status"], 0) + 1
    weighted = []
    for r in valid:
        m = members[r["synthetic_id"]]
        weighted.append({**r, "weight": m["analysis_weight"] / repetitions, "attributes": m})
    overall = _distribution(
        weighted,
        option_ids,
        include_rao_wu=include_rao_wu,
        n_boot=bootstrap_replicates,
        seed=bootstrap_seed,
        model_draws_by_option=model_draws_by_option,
        paraphrase_draws_by_option=paraphrase_draws_by_option,
        poststrat_frame=poststrat_frame,
    )
    groups = {}
    for field in group_by or []:
        if field not in GROUPABLE:
            raise ValueError(f"Cannot group by {field!r}")
        buckets: dict = {}
        for r in weighted:
            buckets.setdefault(r["attributes"].get(field), []).append(r)
        entries = []
        for value, rows in sorted(buckets.items(), key=lambda kv: (kv[0] is None, str(kv[0]))):
            personas = len({r["synthetic_id"] for r in rows})
            entry = {"value": value if value is not None else "unavailable", "personas": personas}
            if personas < min_group:
                entry.update(
                    suppressed=True,
                    confidence_flag="LOW_CONFIDENCE",
                    reason=f"Fewer than {min_group} personas; not reported.",
                )
            else:
                entry.update(
                    suppressed=False,
                    **_distribution(rows, option_ids, include_rao_wu=include_rao_wu, n_boot=bootstrap_replicates, seed=bootstrap_seed),
                )
            entries.append(entry)
        groups[field] = {"groups": entries, "min_group_personas": min_group,
                         "comparisons": _comparisons(entries, option_ids)}
    low_conf_subgroups = sum(
        1 for g in groups.values() for e in g["groups"] if e.get("confidence_flag") == "LOW_CONFIDENCE"
    )
    total_final = len(final_rows)
    valid_count = len(valid)
    quality_audit = {
        "completion_rate": round(valid_count / total_final, 6) if total_final > 0 else 0.0,
        "valid_responses": valid_count,
        "failed_responses": total_final - valid_count,
        "status_counts": status_counts,
        "overall_confidence_flag": overall["confidence_flag"],
        "min_adequate_personas": MIN_ADEQUATE_PERSONAS,
        "low_confidence_subgroup_count": low_conf_subgroups,
        "k5_benchmark_status": _benchmark_summary_for_scenario(scenario_id),
        "epistemic_confidence": epistemic_confidence or {
            "confidence_tier": "LOW",
            "ground_truth_status": "uncalibrated_policy_shock_exploratory",
            "note": "No validated direct human policy-shock ground truth is attached to this scenario.",
        },
    }
    return {"overall": overall, "by": groups, "status_counts": status_counts, "valid_responses": len(valid),
            "final_responses": len(final_rows), "quality_audit": quality_audit, "inference_note": INFERENCE_NOTE,
            "weighting": "analysis_weight = population weight ÷ inclusion probability, divided by repetitions per persona."}


def _comparisons(entries: list[dict], option_ids: list[str]) -> list[str]:
    reported = [e for e in entries if not e.get("suppressed")]
    if len(reported) < 2:
        return []
    out = []
    for oid in option_ids:
        shares = [(e["value"], next(o for o in e["options"] if o["option_id"] == oid)) for e in reported]
        hi = max(shares, key=lambda s: s[1]["weighted_share"] or 0)
        lo = min(shares, key=lambda s: s[1]["weighted_share"] or 0)
        if hi[0] == lo[0] or hi[1]["ci95"] is None or lo[1]["ci95"] is None:
            continue
        if hi[1]["ci95"][0] > lo[1]["ci95"][1]:
            out.append(f"Within this synthetic experiment, '{hi[0]}' selected {oid} more often than '{lo[0]}' "
                       f"({hi[1]['weighted_share']:.0%} vs {lo[1]['weighted_share']:.0%}; intervals do not overlap). "
                       "This is a descriptive difference, not a causal effect.")
    return out

