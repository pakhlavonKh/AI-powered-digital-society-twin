"""LLM-backed synthetic applicant & student agent panel for University Sim."""

from __future__ import annotations

import json
import os
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from societytwin.national.rng import Stream

from .placement.eligibility import compute_candidate_program_financials
from .placement.models import CandidateRecord, ProgramOffering
from .schema import UniversityPolicyIntervention
from .university_query import UniversityQuerySpec

PLACEMENT_ACTIONS = (
    "apply_target_first_choice",
    "list_target_as_option",
    "prefer_rival_university",
    "not_apply",
)
RETENTION_ACTIONS = (
    "enroll_full_load",
    "enroll_reduced_load",
    "transfer_lower_cost_program",
    "pause_stop_out",
    "withdraw",
)
TARGET_POSITIVE_PLACEMENT = {"apply_target_first_choice", "list_target_as_option"}
TARGET_POSITIVE_RETENTION = {"enroll_full_load", "enroll_reduced_load"}


def resolve_university_llm_client_spec(model: str | None = None) -> tuple[str, str, str, str | None]:
    """Return (provider, model_name, api_key, base_url) or raise ValueError if unavailable."""
    raw = (model or "openai/gpt-4o-mini").strip()
    if "/" in raw:
        provider, _, model_name = raw.partition("/")
        provider = provider.lower().strip()
        model_name = model_name.strip()
    else:
        low = raw.lower()
        if low.startswith("gemini"):
            provider = "gemini"
        elif low.startswith("claude"):
            provider = "anthropic"
        elif low.startswith(("qwen", "llama", "mistral", "gemma")):
            provider = "vllm"
        else:
            provider = "openai"
        model_name = raw

    if not model_name:
        raise ValueError("LLM model name cannot be empty.")

    if provider == "openai":
        api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not api_key:
            raise ValueError("OPENAI_API_KEY is not configured on the server.")
        base_url = os.environ.get("OPENAI_BASE_URL", "").strip() or None
        return provider, model_name, api_key, base_url

    if provider == "gemini":
        api_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
        if not api_key:
            raise ValueError("GEMINI_API_KEY or GOOGLE_API_KEY is not configured on the server.")
        return provider, model_name, api_key, "https://generativelanguage.googleapis.com/v1beta/openai/"

    if provider == "vllm":
        base_url = (os.environ.get("VLLM_BASE_URL") or "http://localhost:8000/v1").rstrip("/")
        api_key = os.environ.get("VLLM_API_KEY") or "EMPTY"
        return provider, model_name, api_key, base_url

    if provider == "ollama":
        base_url = (os.environ.get("OLLAMA_BASE_URL") or "http://localhost:11434/v1").rstrip("/")
        api_key = os.environ.get("OLLAMA_API_KEY") or "ollama"
        return provider, model_name, api_key, base_url

    raise ValueError(
        f"Provider '{provider}' is not supported for University Sim LLM execution. "
        "Select OpenAI (openai/gpt-4o-mini), Gemini (gemini/gemini-2.5-flash), vLLM (vllm/...), or Ollama (ollama/...)."
    )


def check_university_llm_availability(
    *,
    live_execution_enabled: bool,
    model: str | None = None,
) -> tuple[bool, str | None]:
    """Check whether live LLM university simulation can run in this environment."""
    if not live_execution_enabled:
        return False, "Live LLM execution is disabled (SOCIETYTWIN_ENABLE_LIVE_EXECUTION is not enabled)."
    try:
        import openai  # noqa: F401
    except ImportError:
        return False, "The 'openai' Python package is not installed in the backend environment."
    try:
        resolve_university_llm_client_spec(model)
    except ValueError as exc:
        return False, str(exc)
    return True, None


def _default_client_factory(api_key: str, base_url: str | None):
    from openai import OpenAI  # type: ignore

    return OpenAI(api_key=api_key, base_url=base_url) if base_url else OpenAI(api_key=api_key)


def select_llm_sample_candidates(
    candidates: list[CandidateRecord],
    target_programs: list[ProgramOffering],
    *,
    sample_size: int,
    seed: int,
) -> list[CandidateRecord]:
    """Deterministically sample synthetic candidates prioritizing score-type eligibility for target programs."""
    if sample_size <= 0 or not candidates:
        return []
    target_types = {p.score_type for p in target_programs if p.status == "open" and p.capacity > 0}
    ordered = sorted(candidates, key=lambda c: c.candidate_id)
    eligible = [c for c in ordered if any(c.scores.get(st) is not None for st in target_types)] if target_types else ordered
    pool = eligible if len(eligible) >= sample_size else ordered

    stream = Stream("university:llm_panel_sample", seed)
    indices = list(range(len(pool)))
    for i in range(len(indices) - 1, 0, -1):
        j = stream.below(i + 1)
        indices[i], indices[j] = indices[j], indices[i]
    chosen = [pool[idx] for idx in indices[: min(sample_size, len(pool))]]
    chosen.sort(key=lambda c: c.candidate_id)
    return chosen


def _summarize_target_for_candidate(
    candidate: CandidateRecord,
    target_programs: list[ProgramOffering],
    rival_programs: list[ProgramOffering],
    intervention: UniversityPolicyIntervention,
) -> dict[str, Any]:
    cand_types = {st for st, val in candidate.scores.items() if val is not None}
    matching_target = [p for p in target_programs if p.status == "open" and p.capacity > 0 and p.score_type in cand_types]
    if not matching_target:
        matching_target = [p for p in target_programs if p.status == "open" and p.capacity > 0]
    matching_target.sort(key=lambda p: (p.published_net_tuition_before_aid(), -(p.prestige_score or 0.5), p.program_id))

    base_fees: list[float] = []
    pol_fees: list[float] = []
    sample_progs: list[dict[str, Any]] = []
    base_int = UniversityPolicyIntervention()
    for p in matching_target:
        bf = compute_candidate_program_financials(candidate, p, base_int).net_tuition
        pf = compute_candidate_program_financials(candidate, p, intervention).net_tuition
        base_fees.append(bf)
        pol_fees.append(pf)
        if len(sample_progs) < 5:
            sample_progs.append({
                "department": p.department_name,
                "score_type": p.score_type,
                "baseline_net_tuition_try": bf,
                "policy_net_tuition_try": pf,
                "scholarship_pct": p.scholarship_pct,
                "university_rank": p.university_rank,
            })

    matching_rivals = [
        p for p in rival_programs if p.status == "open" and p.capacity > 0 and p.score_type in cand_types
    ]
    matching_rivals.sort(key=lambda p: (-(p.effective_prestige_score()), p.published_net_tuition_before_aid(), p.program_id))
    rival_samples = [
        {
            "university_name": p.university_name,
            "university_type": p.university_type,
            "department": p.department_name,
            "score_type": p.score_type,
            "net_tuition_try": compute_candidate_program_financials(candidate, p, base_int).net_tuition,
            "university_rank": p.university_rank,
        }
        for p in matching_rivals[:5]
    ]

    return {
        "matching_program_count": len(matching_target),
        "baseline_net_tuition_range_try": [min(base_fees), max(base_fees)] if base_fees else None,
        "policy_net_tuition_range_try": [min(pol_fees), max(pol_fees)] if pol_fees else None,
        "sample_target_programs": sample_progs,
        "sample_fixed_rival_programs": rival_samples,
    }


def run_llm_applicant_panel(
    *,
    query_spec: UniversityQuerySpec,
    candidates: list[CandidateRecord],
    programs: list[ProgramOffering],
    target_program_ids: set[str],
    intervention: UniversityPolicyIntervention,
    sample_size: int = 15,
    seed: int = 42,
    model: str | None = None,
    max_agents_per_run: int = 200,
    client_factory: Callable[[str, str | None], Any] | None = None,
) -> dict[str, Any]:
    """Evaluate a deterministic sample of synthetic applicants/students through the configured LLM."""
    started = time.perf_counter()
    provider, model_name, api_key, base_url = resolve_university_llm_client_spec(model)
    effective_sample = max(1, min(sample_size, max_agents_per_run, len(candidates)))

    target_programs = [p for p in programs if p.program_id in target_program_ids] or programs
    rival_programs = [p for p in programs if p.program_id not in target_program_ids]
    sampled = select_llm_sample_candidates(candidates, target_programs, sample_size=effective_sample, seed=seed)

    is_retention = query_spec.simulation_mode in ("retention", "both") or query_spec.intent == "retention_impact"
    mode = "retention" if is_retention else "placement"
    allowed_actions = RETENTION_ACTIONS if is_retention else PLACEMENT_ACTIONS
    positive_set = TARGET_POSITIVE_RETENTION if is_retention else TARGET_POSITIVE_PLACEMENT

    target_label = query_spec.focus_university_name or (target_programs[0].university_name if target_programs else "Target University")
    policy_levers = intervention.model_dump(mode="json", exclude_none=True)

    system_prompt = (
        "You simulate one synthetic Turkish university applicant/student persona for an academic policy experiment. "
        "Base your decision strictly on the candidate's scores, household income band, liquid budget, maximum affordable "
        "tuition, and the baseline vs. counterfactual policy attributes of the target university and fixed rivals. "
        "Return ONLY valid JSON with keys:\n"
        f"- baseline_action: one of {list(allowed_actions)}\n"
        f"- policy_action: one of {list(allowed_actions)}\n"
        "- chosen_program: short department/program name string or null\n"
        "- confidence: float in [0.0, 1.0] reflecting decision certainty\n"
        "- rationale: 1-2 concise first-person sentences explaining how the policy affected your decision."
    )

    make_client = client_factory or _default_client_factory

    def _run_one_agent(cand: CandidateRecord) -> dict[str, Any]:
        primary_st = next((st for st in ("SAY", "EA", "SÖZ", "DİL", "TYT") if cand.scores.get(st) is not None), None)
        primary_score = cand.scores.get(primary_st) if primary_st else None
        context = _summarize_target_for_candidate(cand, target_programs, rival_programs, intervention)
        user_payload = {
            "question": query_spec.original_prompt,
            "mode": mode,
            "target_university_name": target_label,
            "policy_levers": policy_levers,
            "applicant": {
                "candidate_id": cand.candidate_id,
                "province_code": cand.province_code,
                "age": cand.age,
                "income_band": cand.income_band,
                "liquid_budget_try": cand.liquid_budget,
                "max_affordable_tuition_try": cand.max_affordable_tuition,
                "need_aid_grant_try": cand.need_aid_grant,
                "scores": cand.scores,
            },
            "options_summary": context,
        }
        try:
            client = make_client(api_key, base_url)
            call_kwargs: dict[str, Any] = {
                "model": model_name,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
                ],
                "response_format": {"type": "json_object"},
                "temperature": 0.2,
                "max_tokens": 280,
            }
            if provider == "vllm" and "qwen3" in model_name.lower():
                call_kwargs["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
            try:
                resp = client.chat.completions.create(**call_kwargs, logprobs=True, top_logprobs=5)
            except TypeError:
                call_kwargs.pop("extra_body", None)
                resp = client.chat.completions.create(**call_kwargs)
            raw = (resp.choices[0].message.content or "").strip()
            raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
            if raw.startswith("```"):
                lines = raw.splitlines()
                raw = "\n".join(lines[1:-1] if len(lines) >= 2 and lines[-1].strip() == "```" else lines[1:]).strip()
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                s_idx, e_idx = raw.find("{"), raw.rfind("}")
                if s_idx < 0 or e_idx <= s_idx:
                    raise
                parsed = json.loads(raw[s_idx : e_idx + 1])
            b_act = str(parsed.get("baseline_action") or "").strip()
            p_act = str(parsed.get("policy_action") or "").strip()
            if b_act not in allowed_actions or p_act not in allowed_actions:
                raise ValueError(f"Invalid LLM action values: baseline={b_act!r}, policy={p_act!r}")
            rationale = str(parsed.get("rationale") or "").strip()[:500]
            chosen = parsed.get("chosen_program")
            conf_raw = parsed.get("confidence")
            confidence = (
                round(max(0.0, min(1.0, float(conf_raw))), 4)
                if isinstance(conf_raw, (int, float)) and not isinstance(conf_raw, bool)
                else None
            )
            usage = getattr(resp, "usage", None)
            in_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
            out_tok = int(getattr(usage, "completion_tokens", 0) or 0)
            return {
                "ok": True,
                "candidate_id": cand.candidate_id,
                "province_code": cand.province_code,
                "income_band": cand.income_band,
                "liquid_budget": cand.liquid_budget,
                "max_affordable_tuition": cand.max_affordable_tuition,
                "primary_score_type": primary_st,
                "primary_score": primary_score,
                "baseline_action": b_act,
                "policy_action": p_act,
                "chosen_program": str(chosen)[:120] if chosen else None,
                "confidence": confidence,
                "rationale": rationale,
                "error": None,
                "input_tokens": in_tok,
                "output_tokens": out_tok,
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "candidate_id": cand.candidate_id,
                "province_code": cand.province_code,
                "income_band": cand.income_band,
                "liquid_budget": cand.liquid_budget,
                "max_affordable_tuition": cand.max_affordable_tuition,
                "primary_score_type": primary_st,
                "primary_score": primary_score,
                "baseline_action": None,
                "policy_action": None,
                "chosen_program": None,
                "confidence": None,
                "rationale": None,
                "error": str(exc)[:240],
                "input_tokens": 0,
                "output_tokens": 0,
            }

    workers = min(8, max(1, len(sampled)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        agent_rows = list(pool.map(_run_one_agent, sampled))

    completed = [r for r in agent_rows if r["ok"]]
    failed = [r for r in agent_rows if not r["ok"]]
    baseline_counts = Counter(r["baseline_action"] for r in completed)
    policy_counts = Counter(r["policy_action"] for r in completed)

    base_pos = sum(1 for r in completed if r["baseline_action"] in positive_set)
    pol_pos = sum(1 for r in completed if r["policy_action"] in positive_set)
    switched_away = sum(
        1 for r in completed if r["baseline_action"] in positive_set and r["policy_action"] not in positive_set
    )
    newly_attracted = sum(
        1 for r in completed if r["baseline_action"] not in positive_set and r["policy_action"] in positive_set
    )

    total_in = sum(r["input_tokens"] for r in agent_rows)
    total_out = sum(r["output_tokens"] for r in agent_rows)
    elapsed = round(time.perf_counter() - started, 2)

    return {
        "enabled": True,
        "mode": mode,
        "provider": provider,
        "model": f"{provider}/{model_name}",
        "sample_size": len(sampled),
        "completed_agents": len(completed),
        "failed_agents": len(failed),
        "allowed_actions": list(allowed_actions),
        "baseline_counts": {act: baseline_counts.get(act, 0) for act in allowed_actions},
        "policy_counts": {act: policy_counts.get(act, 0) for act in allowed_actions},
        "target_support_baseline": base_pos,
        "target_support_policy": pol_pos,
        "target_support_delta": pol_pos - base_pos,
        "switched_away_count": switched_away,
        "newly_attracted_count": newly_attracted,
        "usage": {
            "input_tokens": total_in,
            "output_tokens": total_out,
            "total_tokens": total_in + total_out,
            "elapsed_seconds": elapsed,
        },
        "agents": [
            {k: v for k, v in r.items() if k not in ("ok", "input_tokens", "output_tokens")}
            for r in agent_rows
        ],
    }


def run_local_qlora_applicant_panel(
    *,
    query_spec: UniversityQuerySpec,
    candidates: list[CandidateRecord],
    programs: list[ProgramOffering],
    target_program_ids: set[str],
    intervention: UniversityPolicyIntervention,
    adapter_dir: str,
    base_model: str,
    temperature: float,
    sample_size: int = 15,
    seed: int = 42,
    max_agents_per_run: int = 200,
    model: str,
) -> dict[str, Any]:
    """Score baseline/policy applicant actions locally without generated text."""
    from societytwin.training.corpus import GroundingCorpusRecord
    from societytwin.training.qlora_inference import LocalQLoRAChoiceScorer

    started = time.perf_counter()
    effective_sample = max(1, min(sample_size, max_agents_per_run, len(candidates)))
    target_programs = [p for p in programs if p.program_id in target_program_ids] or programs
    rival_programs = [p for p in programs if p.program_id not in target_program_ids]
    sampled = select_llm_sample_candidates(candidates, target_programs, sample_size=effective_sample, seed=seed)

    is_retention = query_spec.simulation_mode in ("retention", "both") or query_spec.intent == "retention_impact"
    mode = "retention" if is_retention else "placement"
    allowed_actions = RETENTION_ACTIONS if is_retention else PLACEMENT_ACTIONS
    positive_set = TARGET_POSITIVE_RETENTION if is_retention else TARGET_POSITIVE_PLACEMENT
    target_label = query_spec.focus_university_name or (
        target_programs[0].university_name if target_programs else "Target University"
    )
    policy_levers = intervention.model_dump(mode="json", exclude_none=True)
    records: list[GroundingCorpusRecord] = []
    record_contexts: list[tuple[CandidateRecord, str, str | None, str | None, str | None]] = []

    for candidate in sampled:
        primary_st = next((st for st in ("SAY", "EA", "SÖZ", "DİL", "TYT") if candidate.scores.get(st) is not None), None)
        primary_score = candidate.scores.get(primary_st) if primary_st else None
        context = _summarize_target_for_candidate(candidate, target_programs, rival_programs, intervention)
        applicant = {
            "candidate_id": candidate.candidate_id,
            "province_code": candidate.province_code,
            "age": candidate.age,
            "income_band": candidate.income_band,
            "liquid_budget_try": candidate.liquid_budget,
            "max_affordable_tuition_try": candidate.max_affordable_tuition,
            "need_aid_grant_try": candidate.need_aid_grant,
            "scores": candidate.scores,
        }
        for phase in ("baseline", "policy"):
            payload = {
                "question": query_spec.original_prompt,
                "mode": mode,
                "phase": phase,
                "target_university_name": target_label,
                "policy_levers": policy_levers,
                "applicant": applicant,
                "options_summary": context,
                "instruction": (
                    f"Choose exactly one {phase} action from the allowed option IDs. "
                    "Return only the JSON choice field; do not generate rationale."
                ),
            }
            records.append(
                GroundingCorpusRecord(
                    record_id=f"{candidate.candidate_id}:{phase}",
                    domain=f"university_{mode}_action",
                    source_year=2026,
                    temporal_cutoff_year=2026,
                    province_code=candidate.province_code or "00",
                    province_name="Unknown",
                    stratum_id=f"university:{candidate.candidate_id}",
                    system_prompt=(
                        "You are scoring a finite choice for a synthetic university applicant. "
                        f"Choose only one allowed action from {list(allowed_actions)}. "
                        'Return JSON with a single "choice" field and no prose.'
                    ),
                    user_prompt=json.dumps(payload, ensure_ascii=False, sort_keys=True),
                    district_ablated_prompt=json.dumps(payload, ensure_ascii=False, sort_keys=True),
                    option_ids=list(allowed_actions),
                    empirical_option_probs=[1.0 / len(allowed_actions)] * len(allowed_actions),
                    target_choice=allowed_actions[0],
                    target_confidence=0.5,
                    uncertainty_reason="Uncalibrated local QLoRA university action score.",
                    rationale="No generated rationale in local QLoRA discrete-choice mode.",
                    is_abstention_example=False,
                    provenance={"synthetic": True, "phase": phase, "model": model},
                    template_family="university_action_qlora_v1",
                )
            )
            record_contexts.append((candidate, phase, primary_st, primary_score, target_label))

    with LocalQLoRAChoiceScorer(
        adapter_dir=adapter_dir,
        base_model=base_model,
        temperature=temperature,
    ) as scorer:
        probabilities = scorer.score(records) if records else []

    results_by_candidate: dict[str, dict[str, Any]] = {}
    for (candidate, phase, primary_st, primary_score, _), action_probs in zip(record_contexts, probabilities):
        chosen = max(allowed_actions, key=lambda action: action_probs[action])
        row = results_by_candidate.setdefault(
            candidate.candidate_id,
            {
                "ok": True,
                "candidate_id": candidate.candidate_id,
                "province_code": candidate.province_code,
                "income_band": candidate.income_band,
                "liquid_budget": candidate.liquid_budget,
                "max_affordable_tuition": candidate.max_affordable_tuition,
                "primary_score_type": primary_st,
                "primary_score": primary_score,
                "baseline_action": None,
                "policy_action": None,
                "baseline_action_probability": None,
                "policy_action_probability": None,
                "chosen_program": None,
                "confidence": None,
                "rationale": None,
                "error": None,
                "input_tokens": None,
                "output_tokens": None,
            },
        )
        row[f"{phase}_action"] = chosen
        row[f"{phase}_action_probability"] = round(float(action_probs[chosen]), 6)

    agent_rows = list(results_by_candidate.values())
    completed = agent_rows
    baseline_counts = Counter(row["baseline_action"] for row in completed)
    policy_counts = Counter(row["policy_action"] for row in completed)
    base_positive = sum(1 for row in completed if row["baseline_action"] in positive_set)
    policy_positive = sum(1 for row in completed if row["policy_action"] in positive_set)
    return {
        "enabled": True,
        "mode": mode,
        "provider": "local",
        "model": model,
        "transport": "local_qlora_choice_scoring",
        "output_kind": "discrete_choices_without_generated_rationale",
        "sample_size": len(sampled),
        "completed_agents": len(completed),
        "failed_agents": 0,
        "actual_model_calls": len(records),
        "allowed_actions": list(allowed_actions),
        "baseline_counts": {action: baseline_counts.get(action, 0) for action in allowed_actions},
        "policy_counts": {action: policy_counts.get(action, 0) for action in allowed_actions},
        "target_support_baseline": base_positive,
        "target_support_policy": policy_positive,
        "target_support_delta": policy_positive - base_positive,
        "switched_away_count": sum(
            1 for row in completed
            if row["baseline_action"] in positive_set and row["policy_action"] not in positive_set
        ),
        "newly_attracted_count": sum(
            1 for row in completed
            if row["baseline_action"] not in positive_set and row["policy_action"] in positive_set
        ),
        "usage": {
            "input_tokens": None,
            "output_tokens": None,
            "total_tokens": None,
            "elapsed_seconds": round(time.perf_counter() - started, 2),
        },
        "agents": [
            {key: value for key, value in row.items() if key != "ok"}
            for row in agent_rows
        ],
    }
