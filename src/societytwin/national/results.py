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

from societytwin.uncertainty.bootstrap import rao_wu_bootstrap_ci

MIN_GROUP_PERSONAS = 10
MIN_ADEQUATE_PERSONAS = 15
GROUPABLE = ("province_code", "sex", "age_group", "marital_status", "education_level", "labour_status",
             "household_size_class", "household_type", "urbanicity")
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
) -> dict:
    total_w = math.fsum(r["weight"] for r in rows)
    sq = math.fsum(r["weight"] ** 2 for r in rows)
    n_eff = (total_w ** 2 / sq) if sq else 0.0
    personas = len({r["synthetic_id"] for r in rows})
    weights_vec = [float(r["weight"]) for r in rows]
    strata_vec = [r["attributes"].get(strata_key) or "all" for r in rows]
    run_rw = bool(include_rao_wu and personas >= 2 and len(rows) >= 2 and total_w > 0.0)
    out = []
    for oid in option_ids:
        chosen = [r for r in rows if r["choice"] == oid]
        w = math.fsum(r["weight"] for r in chosen)
        share = w / total_w if total_w else None
        entry = {
            "option_id": oid,
            "responses": len(chosen),
            "weighted_share": share,
            "unweighted_share": len(chosen) / len(rows) if rows else None,
            "ci95": wilson(share, n_eff) if share is not None else None,
        }
        if run_rw and share is not None:
            indicators = [1.0 if r["choice"] == oid else 0.0 for r in rows]
            rw = rao_wu_bootstrap_ci(
                indicators,
                weights_vec,
                strata_vec,
                model_draws=(model_draws_by_option or {}).get(oid),
                paraphrase_draws=(paraphrase_draws_by_option or {}).get(oid),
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
        "options": out,
    }


def aggregate(final_rows: list[dict], members: dict[str, dict], option_ids: list[str], repetitions: int,
              group_by: list[str] | None = None, min_group: int = MIN_GROUP_PERSONAS,
              *, scenario_id: str | None = None, include_rao_wu: bool = True,
              bootstrap_replicates: int = 200, bootstrap_seed: int = 42,
              model_draws_by_option: dict[str, Sequence[Sequence[float]]] | None = None,
              paraphrase_draws_by_option: dict[str, Sequence[Sequence[float]]] | None = None) -> dict:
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

