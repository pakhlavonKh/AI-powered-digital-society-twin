"""Independent Evaluation Engine for Paired Multi-Model Experiments (Workstreams C, D & H).

Computes distributions, pairwise Cohen's kappa, TVD, JSD, abstention rates,
cross-cohort sensitivity, and optional external ground-truth metrics completely
outside agent implementations while preserving strict cohort separation.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from societytwin.agents.multi_model import NormalizedAgentPrediction
from societytwin.uncertainty.calibration import (
    brier_score,
    expected_calibration_error,
    jensen_shannon_divergence,
    negative_log_likelihood,
    total_variation_distance,
)


def _cohens_kappa(labels_a: Sequence[str], labels_b: Sequence[str], categories: Sequence[str]) -> float:
    n = len(labels_a)
    if n == 0:
        return 0.0
    po = sum(1 for a, b in zip(labels_a, labels_b) if a == b) / float(n)
    pe = 0.0
    for cat in categories:
        pa = sum(1 for a in labels_a if a == cat) / float(n)
        pb = sum(1 for b in labels_b if b == cat) / float(n)
        pe += pa * pb
    if abs(1.0 - pe) <= 1e-12:
        return 1.0 if abs(po - 1.0) <= 1e-12 else 0.0
    return round((po - pe) / (1.0 - pe), 6)


def _distribution_vector(
    preds: Sequence[NormalizedAgentPrediction],
    option_ids: Sequence[str],
) -> tuple[list[float], dict[str, int]]:
    counts = {opt: 0 for opt in option_ids}
    used = 0
    # Prefer valid probabilistic predictions when available; otherwise empirical choice frequencies.
    prob_rows = [p for p in preds if p.status in ("ok", "abstained") and p.probabilities is not None]
    choice_rows = [p for p in preds if p.status in ("ok", "abstained") and p.choice in counts]
    for p in choice_rows:
        counts[str(p.choice)] += 1
        used += 1
    if len(prob_rows) == len(choice_rows) and len(prob_rows) > 0:
        vec = [
            float(np.mean([float((p.probabilities or {}).get(opt, 0.0)) for p in prob_rows]))
            for opt in option_ids
        ]
        tot = sum(vec) or 1.0
        return [round(v / tot, 6) for v in vec], counts
    if used <= 0:
        k = max(1, len(option_ids))
        return [round(1.0 / float(k), 6) for _ in option_ids], counts
    return [round(counts[opt] / float(used), 6) for opt in option_ids], counts


def _summarize_group(
    preds: Sequence[NormalizedAgentPrediction],
    option_ids: Sequence[str],
    *,
    ground_truth_by_persona: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    n_total = len(preds)
    n_ok = sum(1 for p in preds if p.status == "ok")
    n_abst = sum(1 for p in preds if p.status == "abstained")
    n_inelig = sum(1 for p in preds if p.status == "ineligible")
    n_unavail = sum(1 for p in preds if p.status == "provider_unavailable")
    n_err = sum(1 for p in preds if p.status == "error")

    dist_vec, counts = _distribution_vector(preds, option_ids)
    latencies = [
        float(p.execution_metadata["latency_ms"])
        for p in preds
        if isinstance(p.execution_metadata.get("latency_ms"), (int, float))
    ]
    out: dict[str, Any] = {
        "n_total": n_total,
        "n_answered_non_abstain": n_ok,
        "n_abstained": n_abst,
        "n_ineligible": n_inelig,
        "n_provider_unavailable": n_unavail,
        "n_error": n_err,
        "eligible_rate": round((n_total - n_inelig) / float(max(1, n_total)), 4),
        "abstention_rate": round(n_abst / float(max(1, n_total)), 4),
        "distribution": {opt: val for opt, val in zip(option_ids, dist_vec)},
        "counts": counts,
        "mean_latency_ms": round(float(np.mean(latencies)), 3) if latencies else None,
        "ground_truth_evaluated": False,
    }

    if ground_truth_by_persona:
        idx_map = {opt: idx for idx, opt in enumerate(option_ids)}
        matched = [
            p
            for p in preds
            if p.status in ("ok", "abstained") and p.persona_id in ground_truth_by_persona and ground_truth_by_persona[p.persona_id] in idx_map
        ]
        if matched:
            acc = sum(1 for p in matched if p.choice == ground_truth_by_persona[p.persona_id]) / float(len(matched))
            out["ground_truth_evaluated"] = True
            out["ground_truth_n"] = len(matched)
            out["ground_truth_accuracy"] = round(acc, 4)
            prob_matched = [p for p in matched if p.probabilities is not None]
            if prob_matched:
                p_mat = np.asarray(
                    [[float((p.probabilities or {}).get(opt, 0.0)) for opt in option_ids] for p in prob_matched],
                    dtype=np.float64,
                )
                y_arr = [idx_map[ground_truth_by_persona[p.persona_id]] for p in prob_matched]
                out["ground_truth_brier"] = round(brier_score(p_mat, y_arr), 6)
                out["ground_truth_ece"] = round(expected_calibration_error(p_mat, y_arr), 6)
                out["ground_truth_nll"] = round(negative_log_likelihood(p_mat, y_arr, from_logits=False), 6)
    return out


def _model_independence_audit(agent_metadata: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Check whether compared LLM agents share the same underlying backbone."""
    by_backbone: dict[str, list[str]] = {}
    for meta in agent_metadata:
        if meta.get("agent_type") in ("foundation_llm", "qlora_adapter", "matraix_persona_runtime"):
            mname = str(meta.get("model_name") or "unknown")
            by_backbone.setdefault(mname, []).append(str(meta.get("agent_id")))
    shared = {k: v for k, v in by_backbone.items() if len(v) > 1}
    return {
        "shared_backbone_groups": shared,
        "correlated_agents_detected": bool(shared),
        "note": (
            f"Warning: {shared} share the same underlying base model and must be treated as prompt/adapter variants, not independent model families."
            if shared
            else "All evaluated LLM/adapter agents have distinct base model identities."
        ),
    }


def compute_paired_comparison(
    predictions: Sequence[NormalizedAgentPrediction],
    option_ids: Sequence[str],
    *,
    agent_metadata: Sequence[Mapping[str, Any]] | None = None,
    ground_truth_by_persona: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Independently compute Type 1 (across-agent) and Type 2 (across-cohort) metrics."""
    cohorts = sorted({p.cohort_type for p in predictions})
    agents = sorted({p.agent_id for p in predictions})

    by_cohort: dict[str, Any] = {}
    for cohort_type in cohorts:
        c_preds = [p for p in predictions if p.cohort_type == cohort_type]
        c_agents = sorted({p.agent_id for p in c_preds})

        per_agent: dict[str, Any] = {}
        pred_lookup: dict[tuple[str, str], NormalizedAgentPrediction] = {}
        for aid in c_agents:
            a_preds = [p for p in c_preds if p.agent_id == aid]
            per_agent[aid] = _summarize_group(
                a_preds,
                option_ids,
                ground_truth_by_persona=ground_truth_by_persona,
            )
            for p in a_preds:
                pred_lookup[(aid, p.persona_id)] = p

        # Experiment Type 1: same personas compared pairwise across eligible agents
        pairwise: list[dict[str, Any]] = []
        persona_ids = sorted({p.persona_id for p in c_preds})
        for i, a1 in enumerate(c_agents):
            for a2 in c_agents[i + 1 :]:
                paired_a: list[str] = []
                paired_b: list[str] = []
                abst_disagree = 0
                for pid in persona_ids:
                    p1 = pred_lookup.get((a1, pid))
                    p2 = pred_lookup.get((a2, pid))
                    if (
                        p1 is not None
                        and p2 is not None
                        and p1.status in ("ok", "abstained")
                        and p2.status in ("ok", "abstained")
                        and p1.choice in option_ids
                        and p2.choice in option_ids
                    ):
                        paired_a.append(str(p1.choice))
                        paired_b.append(str(p2.choice))
                        if p1.abstained != p2.abstained:
                            abst_disagree += 1
                dist_1 = [per_agent[a1]["distribution"][o] for o in option_ids]
                dist_2 = [per_agent[a2]["distribution"][o] for o in option_ids]
                agree = (
                    round(sum(1 for x, y in zip(paired_a, paired_b) if x == y) / float(len(paired_a)), 4)
                    if paired_a
                    else None
                )
                kappa = _cohens_kappa(paired_a, paired_b, option_ids) if paired_a else None
                pairwise.append({
                    "agent_a": a1,
                    "agent_b": a2,
                    "n_paired": len(paired_a),
                    "agreement_rate": agree,
                    "cohens_kappa": kappa,
                    "abstention_disagreement_count": abst_disagree,
                    "distribution_tvd": round(total_variation_distance(dist_1, dist_2), 6),
                    "distribution_jsd": round(jensen_shannon_divergence(dist_1, dist_2), 6),
                })

        by_cohort[cohort_type] = {
            "n_personas": len(persona_ids),
            "per_agent": per_agent,
            "pairwise_comparisons": pairwise,
        }

    # Experiment Type 2: same agent evaluated across distinct cohorts
    cross_cohort_sensitivity: dict[str, Any] = {}
    if len(cohorts) >= 2:
        for aid in agents:
            pairs_c: list[dict[str, Any]] = []
            for i, c1 in enumerate(cohorts):
                for c2 in cohorts[i + 1 :]:
                    g1 = by_cohort.get(c1, {}).get("per_agent", {}).get(aid)
                    g2 = by_cohort.get(c2, {}).get("per_agent", {}).get(aid)
                    if not g1 or not g2:
                        continue
                    v1 = [g1["distribution"][o] for o in option_ids]
                    v2 = [g2["distribution"][o] for o in option_ids]
                    pairs_c.append({
                        "cohort_a": c1,
                        "cohort_b": c2,
                        "tvd": round(total_variation_distance(v1, v2), 6),
                        "jsd": round(jensen_shannon_divergence(v1, v2), 6),
                        "abstention_rate_diff_pp": round((g1["abstention_rate"] - g2["abstention_rate"]) * 100.0, 2),
                        "eligible_rate_diff_pp": round((g1["eligible_rate"] - g2["eligible_rate"]) * 100.0, 2),
                    })
            if pairs_c:
                cross_cohort_sensitivity[aid] = pairs_c

    return {
        "schema_version": "paired-comparison-v1",
        "cohorts_evaluated": cohorts,
        "agents_evaluated": agents,
        "by_cohort": by_cohort,
        "cross_cohort_sensitivity": cross_cohort_sensitivity,
        "model_independence": _model_independence_audit(agent_metadata or []),
        "scientific_guardrails": {
            "agreement_is_not_ground_truth": True,
            "cohorts_kept_separate": True,
            "note": (
                "Pairwise agreement, Cohen's kappa, JSD, and TVD quantify consistency/divergence across engines and cohorts; "
                "neither inter-model agreement nor MATRAIX_REFERENCE outputs establish real Turkish human behavior."
            ),
        },
    }
