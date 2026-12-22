"""LLM-backed synthetic applicant & student agent panel for University Sim."""

from __future__ import annotations

import json
import logging
import os
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

import httpx

from societytwin.agents.router import (
    _extract_http_error_detail,
    _is_reasoning_model,
    default_configured_llm_model,
)
from societytwin.national.rng import Stream

from .placement.eligibility import compute_candidate_program_financials
from .placement.models import CandidateRecord, ProgramOffering
from .schema import UniversityPolicyIntervention
from .university_query import UniversityQuerySpec

logger = logging.getLogger(__name__)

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


def strip_json_fences(text: str) -> str:
    """Strip surrounding Markdown code fences from a JSON response string."""
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        cleaned = "\n".join(
            lines[1:-1] if len(lines) >= 2 and lines[-1].strip() == "```" else lines[1:]
        ).strip()
    return cleaned


def _should_retry_without_logprobs(exc: Exception) -> bool:
    if isinstance(exc, TypeError):
        return True
    status = getattr(exc, "status_code", None)
    msg = str(exc).lower()
    if status == 400 and ("logprobs" in msg or "top_logprobs" in msg):
        return True
    return "badrequest" in type(exc).__name__.lower() and ("logprobs" in msg or "top_logprobs" in msg)


def resolve_university_llm_client_spec(model: str | None = None) -> tuple[str, str, str, str | None]:
    """Return (provider, model_name, api_key, base_url) or raise ValueError if unavailable."""
    raw = (model or default_configured_llm_model()).strip()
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
        else:
            provider = "openai"
        model_name = raw

    if provider == "google":
        provider = "gemini"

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
        base_url = (
            os.environ.get("GEMINI_API_BASE") or "https://generativelanguage.googleapis.com/v1beta/openai/"
        ).strip()
        return provider, model_name, api_key, base_url

    if provider == "anthropic":
        api_key = (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDE_API_KEY") or "").strip()
        if not api_key:
            raise ValueError("ANTHROPIC_API_KEY is not configured on the server.")
        base_url = (os.environ.get("ANTHROPIC_BASE_URL") or "https://api.anthropic.com/v1").rstrip("/")
        return provider, model_name, api_key, base_url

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
        "Select OpenAI (openai/gpt-4o-mini), Gemini (gemini/gemini-3.5-flash-lite), "
        "Anthropic (anthropic/claude-sonnet-4-5), vLLM (vllm/...), or Ollama (ollama/...)."
    )


def complete_llm_json(
    model: str | None,
    system: str,
    user: str,
    *,
    temperature: float = 0.2,
    max_tokens: int = 512,
    request_logprobs: bool = False,
    timeout_seconds: float = 45.0,
    client_factory: Callable[[str, str | None], Any] | None = None,
) -> tuple[str, int, int]:
    """Execute a single structured JSON completion across OpenAI, Gemini, Anthropic, vLLM, or Ollama."""
    provider, model_name, api_key, base_url = resolve_university_llm_client_spec(model)

    if provider == "anthropic" and client_factory is None:
        anthropic_base = (base_url or "https://api.anthropic.com/v1").rstrip("/")
        resp = httpx.post(
            f"{anthropic_base}/messages",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            json={
                "model": model_name,
                "max_tokens": max_tokens,
                "system": f"{system}\n\nReturn ONLY a valid JSON object.",
                "messages": [{"role": "user", "content": user}],
                "temperature": temperature,
            },
            timeout=timeout_seconds,
        )
        if resp.status_code >= 400:
            detail = _extract_http_error_detail(resp)
            logger.warning("LLM API error (HTTP %s) from %s/%s: %s", resp.status_code, provider, model_name, detail)
            raise RuntimeError(f"LLM API error (HTTP {resp.status_code}) from {provider}/{model_name}: {detail}")
        body = resp.json()
        blocks = body.get("content") or []
        raw = "\n".join(
            str(b.get("text", ""))
            for b in blocks
            if isinstance(b, dict) and b.get("type") == "text"
        ).strip()
        usage = body.get("usage") or {}
        return raw, int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)

    is_reasoning = _is_reasoning_model(model_name)
    call_kwargs: dict[str, Any] = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {"type": "json_object"},
    }
    if is_reasoning:
        call_kwargs["max_completion_tokens"] = max_tokens
    else:
        call_kwargs["temperature"] = temperature
        call_kwargs["max_tokens"] = max_tokens

    want_logprobs = request_logprobs and provider in ("openai", "vllm") and not is_reasoning

    use_openai_sdk = client_factory is not None
    if not use_openai_sdk:
        try:
            import openai  # noqa: F401
            use_openai_sdk = True
        except ImportError:
            use_openai_sdk = False

    if use_openai_sdk:
        make_client = client_factory or _default_client_factory
        client = make_client(api_key, base_url)
        if want_logprobs:
            try:
                resp = client.chat.completions.create(**call_kwargs, logprobs=True, top_logprobs=5)
            except Exception as exc:  # noqa: BLE001
                if not _should_retry_without_logprobs(exc):
                    raise
                logger.warning(
                    "LLM provider %s/%s rejected logprobs (%s); retrying without logprobs",
                    provider,
                    model_name,
                    exc,
                )
                resp = client.chat.completions.create(**call_kwargs)
        else:
            resp = client.chat.completions.create(**call_kwargs)
        raw = resp.choices[0].message.content or ""
        usage = getattr(resp, "usage", None)
        return raw, int(getattr(usage, "prompt_tokens", 0) or 0), int(getattr(usage, "completion_tokens", 0) or 0)

    # HTTP fallback when the optional 'openai' SDK is not installed.
    http_base = (base_url or "https://api.openai.com/v1").rstrip("/")
    payload = dict(call_kwargs)
    if want_logprobs:
        payload["logprobs"] = True
        payload["top_logprobs"] = 5
    resp = httpx.post(
        f"{http_base}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json=payload,
        timeout=timeout_seconds,
    )
    if resp.status_code == 400 and ("logprobs" in payload or "top_logprobs" in payload):
        detail = _extract_http_error_detail(resp)
        if "logprobs" in detail.lower():
            logger.warning(
                "LLM API HTTP 400 from %s/%s (%s); retrying without logprobs",
                provider,
                model_name,
                detail,
            )
            payload.pop("logprobs", None)
            payload.pop("top_logprobs", None)
            resp = httpx.post(
                f"{http_base}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=payload,
                timeout=timeout_seconds,
            )
    if resp.status_code >= 400:
        detail = _extract_http_error_detail(resp)
        logger.warning("LLM API error (HTTP %s) from %s/%s: %s", resp.status_code, provider, model_name, detail)
        raise RuntimeError(f"LLM API error (HTTP {resp.status_code}) from {provider}/{model_name}: {detail}")
    body = resp.json()
    choice0 = (body.get("choices") or [{}])[0]
    raw = str((choice0.get("message") or {}).get("content") or "")
    usage = body.get("usage") or {}
    return raw, int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)


def check_university_llm_availability(
    *,
    live_execution_enabled: bool,
    model: str | None = None,
) -> tuple[bool, str | None]:
    """Check whether live LLM university simulation can run in this environment."""
    if not live_execution_enabled:
        return False, "Live LLM execution is disabled (SOCIETYTWIN_ENABLE_LIVE_EXECUTION is not enabled)."
    effective_model = (model or "").strip() or default_configured_llm_model()
    try:
        resolve_university_llm_client_spec(effective_model)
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
            raw, in_tok, out_tok = complete_llm_json(
                f"{provider}/{model_name}",
                system_prompt,
                json.dumps(user_payload, ensure_ascii=False),
                temperature=0.2,
                max_tokens=280,
                request_logprobs=True,
                client_factory=make_client if client_factory is not None else None,
            )
            parsed = json.loads(strip_json_fences(raw))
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
            logger.warning(
                "University LLM applicant %s failed (%s/%s): %s",
                cand.candidate_id,
                provider,
                model_name,
                exc,
            )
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
