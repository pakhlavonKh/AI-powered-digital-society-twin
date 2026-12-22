"""Unified Behavioral Agent Interface & Adapters (Workstream B).

Exposes existing Rule, Logit, NativeAsyncRouter (Foundation LLM), local CUDA QLoRA,
and MatrAIx persona-runtime engines through a single comparable prediction contract
without duplicating underlying inference or scoring code.
"""

from __future__ import annotations

import gc
import math
import time
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from societytwin.agents.baselines import (
    predict_logit_baseline_choice,
    predict_rule_based_choice,
)
from societytwin.agents.matraix_runtime import MatraixRuntime
from societytwin.agents.router import (
    BehaviorFrame,
    NativeAsyncRouter,
    RouterRequest,
    resolve_provider_endpoint,
)
from societytwin.config import Settings
from societytwin.population.canonical import CanonicalPersona
from societytwin.training.corpus import (
    GroundingCorpusRecord,
    _make_district_ablated_prompt,
)
from societytwin.training.qlora_trainer import (
    QLoRATrainingConfig,
    _prepare_qlora_model_and_tokenizer,
    probe_gpu_training_dependencies,
    score_causal_lm_choices,
)
from societytwin.uncertainty.calibration import softmax

AgentStatus = Literal["ok", "abstained", "ineligible", "provider_unavailable", "error"]


class NormalizedAgentPrediction(BaseModel):
    """Strict output contract for comparable paired multi-model experiments (§5.4)."""

    model_config = ConfigDict(extra="forbid")

    experiment_id: str
    run_id: str
    persona_id: str
    cohort_id: str
    cohort_type: str
    agent_id: str
    agent_type: str
    scenario_id: str
    status: AgentStatus
    choice: str | None = None
    probabilities: dict[str, float] | None = None
    abstained: bool = False
    abstention_reason: str | None = None
    eligible: bool = True
    ineligibility_reason: str | None = None
    reasoning_summary: str | None = None
    missing_information_used: list[str] = Field(default_factory=list)
    execution_metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_probabilities_and_status(self) -> NormalizedAgentPrediction:
        if self.probabilities is not None:
            if not self.probabilities:
                raise ValueError("probabilities cannot be empty dict; use None when unavailable.")
            vals = list(self.probabilities.values())
            if any((not math.isfinite(float(v)) or float(v) < 0.0) for v in vals):
                raise ValueError("All probabilities must be finite and non-negative.")
            tot = sum(float(v) for v in vals)
            if abs(tot - 1.0) > 1e-3:
                raise ValueError(f"probabilities must sum to 1.0 within tolerance, got {tot:.6f}.")
        if self.status in ("provider_unavailable", "error") and self.abstained:
            raise ValueError("Failed or unconfigured backend calls must never be labelled as abstained.")
        return self


def _resolve_missing_required(
    persona: CanonicalPersona,
    required_attributes: Sequence[str],
    *,
    allow_age_group_for_age: bool = True,
) -> list[str]:
    missing: list[str] = []
    for req in required_attributes:
        if req == "age":
            if persona.demographics.age is not None:
                continue
            if allow_age_group_for_age and persona.demographics.age_group:
                continue
            missing.append("age")
            continue
        if req == "income":
            if (
                persona.socioeconomics.household_income_try is not None
                or persona.socioeconomics.income_quintile is not None
                or persona.socioeconomics.income_band is not None
            ):
                continue
            missing.append("household_income_try")
            continue
        if persona.get_attribute_value(req) is None:
            missing.append(req)
    return missing


def _senior_exempt(persona: CanonicalPersona) -> bool:
    if persona.socioeconomics.concession_eligibility == "65plus_free_law_4736":
        return True
    if persona.demographics.age is not None and persona.demographics.age >= 65:
        return True
    ag = str(persona.demographics.age_group or "")
    for prefix in ("65", "70", "75", "80", "85", "90"):
        if ag.startswith(prefix):
            return True
    return False


def _scenario_tariff_pct(scenario: Mapping[str, Any]) -> float | None:
    params = dict(scenario.get("parameters") or {})
    for key in ("tariff_change_percent", "fare_change_pct", "price_change_pct"):
        if isinstance(params.get(key), (int, float)):
            return float(params[key])
    return None


def _render_canonical_prompt(
    persona: CanonicalPersona,
    scenario: Mapping[str, Any],
    option_ids: Sequence[str],
    *,
    template_family: str = "structured_card_v1",
) -> tuple[str, str]:
    system_prompt = (
        "You are an auditable behavioral simulation engine. Ground answers ONLY in explicit "
        "persona attributes (never invent missing income, car ownership, or Turkish location for "
        "non-Turkish records). Respond strictly as JSON with keys: choice, rationale, confidence "
        "(0.0 to 1.0), and uncertainty_reason. If critical decision attributes are 'unavailable', "
        "select choice='ABSTAIN' when 'ABSTAIN' is an allowed option."
    )
    prov_label = persona.demographics.province_name or persona.demographics.region or "UnspecifiedRegion"
    pcode = persona.demographics.province_code or "NONE"
    age_s = str(persona.demographics.age) if persona.demographics.age is not None else (persona.demographics.age_group or "unavailable")
    lab_s = persona.socioeconomics.employment or "unavailable"
    car_s = (
        "yes" if persona.socioeconomics.car_ownership is True
        else "no" if persona.socioeconomics.car_ownership is False
        else "unavailable"
    )
    inc_s = (
        f"{persona.socioeconomics.household_income_try:.0f}"
        if persona.socioeconomics.household_income_try is not None
        else (persona.socioeconomics.income_band or "unavailable")
    )
    conc_s = persona.socioeconomics.concession_eligibility or ("65plus_free_law_4736" if _senior_exempt(persona) else "unavailable")
    tariff = _scenario_tariff_pct(scenario)
    tariff_line = f"Municipal transit fares change by +{tariff:.0f}%." if tariff is not None else ""

    if template_family == "narrative_vignette_v2":
        user_prompt = (
            f"Scenario Vignette — Region={prov_label} ({persona.cohort_type}): "
            f"Resident age/bracket={age_s}, Employment={lab_s}, HouseholdCar={car_s}, "
            f"HouseholdIncome={inc_s}, Concession={conc_s}.\n"
            f"Scenario: {scenario.get('description', scenario.get('title', 'Policy scenario'))} {tariff_line}\n"
            f"Question: {scenario.get('question', 'Select the most plausible option.')}\n"
            f"Allowed options: {', '.join(option_ids)}."
        )
    else:
        user_prompt = (
            f"Persona Card ({persona.cohort_type}): Province={prov_label} ({pcode}), Age={age_s}, "
            f"LabourStatus={lab_s}, CarOwnership={car_s}, HouseholdIncomeTRY={inc_s}, "
            f"Concession={conc_s}.\n"
            f"Scenario: {scenario.get('description', scenario.get('title', 'Policy scenario'))} {tariff_line}\n"
            f"Question: {scenario.get('question', 'Select the most plausible option.')}\n"
            f"Allowed options: {', '.join(option_ids)}."
        )
    return system_prompt, user_prompt


class BehavioralAgent(ABC):
    """Common execution contract shared across Rule, Logit, QLoRA, LLM, and MatrAIx agents."""

    agent_id: str
    agent_type: str
    model_name: str
    model_version: str
    prompt_version: str | None = "paired-lab-v1"

    def metadata_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "agent_type": self.agent_type,
            "model_name": self.model_name,
            "model_version": self.model_version,
            "prompt_version": self.prompt_version,
            "capabilities": self.capabilities(),
            "health": self.health_check(),
        }

    @abstractmethod
    def capabilities(self) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def health_check(self) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    async def predict(
        self,
        persona: CanonicalPersona,
        scenario: Mapping[str, Any],
        experiment_context: Mapping[str, Any],
        output_schema: Mapping[str, Any],
    ) -> NormalizedAgentPrediction:
        raise NotImplementedError

    async def predict_batch(
        self,
        personas: Sequence[CanonicalPersona],
        scenario: Mapping[str, Any],
        experiment_context: Mapping[str, Any],
        output_schema: Mapping[str, Any],
    ) -> list[NormalizedAgentPrediction]:
        return [
            await self.predict(p, scenario, experiment_context, output_schema)
            for p in personas
        ]

    def _base_prediction_kwargs(
        self,
        persona: CanonicalPersona,
        scenario: Mapping[str, Any],
        experiment_context: Mapping[str, Any],
    ) -> dict[str, Any]:
        return {
            "experiment_id": str(experiment_context.get("experiment_id") or "exp_unknown"),
            "run_id": str(experiment_context.get("run_id") or "run_unknown"),
            "persona_id": persona.persona_id,
            "cohort_id": persona.cohort_id,
            "cohort_type": persona.cohort_type,
            "agent_id": self.agent_id,
            "agent_type": self.agent_type,
            "scenario_id": str(scenario.get("scenario_id") or "scenario_unknown"),
        }


class RuleAgent(BehavioralAgent):
    """Deterministic micro-economic rule adapter wrapping ``predict_rule_based_choice``."""

    def __init__(self, *, agent_id: str = "rule_v1") -> None:
        self.agent_id = agent_id
        self.agent_type = "rule_based"
        self.model_name = "societytwin-micro-rule"
        self.model_version = "1.0"
        self.prompt_version = None

    def capabilities(self) -> dict[str, Any]:
        return {
            "supports_probabilities": False,
            "supports_abstention": True,
            "local_execution": True,
            "provider_calls": False,
        }

    def health_check(self) -> dict[str, Any]:
        return {"available": True, "detail": "Deterministic in-process micro-rule baseline ready."}

    async def predict(
        self,
        persona: CanonicalPersona,
        scenario: Mapping[str, Any],
        experiment_context: Mapping[str, Any],
        output_schema: Mapping[str, Any],
    ) -> NormalizedAgentPrediction:
        t0 = time.perf_counter()
        opts = [str(o) for o in output_schema.get("option_ids", [])]
        req_attrs = [str(a) for a in scenario.get("required_attributes", [])]
        base = self._base_prediction_kwargs(persona, scenario, experiment_context)

        # Law 4736 65+ transit protection still holds deterministically if age/senior concession is known.
        is_transit = "maintain_usage" in opts and "reduce_optional_trips" in opts
        if not (is_transit and _senior_exempt(persona)):
            missing_req = _resolve_missing_required(persona, req_attrs)
            if missing_req:
                lat = round((time.perf_counter() - t0) * 1000.0, 3)
                meta = {
                    "model_name": self.model_name,
                    "model_version": self.model_version,
                    "prompt_version": self.prompt_version,
                    "seed": experiment_context.get("seed"),
                    "latency_ms": lat,
                    "token_usage": None,
                }
                if "ABSTAIN" in opts and bool(scenario.get("abstain_on_missing", True)):
                    return NormalizedAgentPrediction(
                        **base,
                        status="abstained",
                        choice="ABSTAIN",
                        probabilities=None,
                        abstained=True,
                        abstention_reason=f"Missing required attributes for rule evaluation: {missing_req}",
                        eligible=True,
                        reasoning_summary="Rule engine refused to invent missing socio-economic attributes.",
                        missing_information_used=missing_req,
                        execution_metadata=meta,
                    )
                return NormalizedAgentPrediction(
                    **base,
                    status="ineligible",
                    choice=None,
                    probabilities=None,
                    abstained=False,
                    eligible=False,
                    ineligibility_reason=f"Missing required attributes: {missing_req}",
                    missing_information_used=missing_req,
                    execution_metadata=meta,
                )

        non_abst_opts = [o for o in opts if o != "ABSTAIN"] or opts
        rec_flat = persona.flat_agent_attributes()
        if _senior_exempt(persona):
            rec_flat.setdefault("concession_eligible", True)
            if rec_flat.get("age") is None:
                rec_flat["age"] = 70
        res = predict_rule_based_choice(
            rec_flat,
            non_abst_opts,
            tariff_change_pct=_scenario_tariff_pct(scenario),
        )
        return NormalizedAgentPrediction(
            **base,
            status="ok",
            choice=res["choice"],
            probabilities=None,
            abstained=False,
            eligible=True,
            reasoning_summary=res.get("rule_reason"),
            missing_information_used=[],
            execution_metadata={
                "model_name": self.model_name,
                "model_version": self.model_version,
                "prompt_version": self.prompt_version,
                "seed": experiment_context.get("seed"),
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                "token_usage": None,
            },
        )


class LogitAgent(BehavioralAgent):
    """Calibrated multinomial elasticity logit adapter wrapping ``predict_logit_baseline_choice``."""

    def __init__(self, *, agent_id: str = "logit_v1", temperature: float = 1.0) -> None:
        self.agent_id = agent_id
        self.agent_type = "logit_elasticity"
        self.model_name = "societytwin-elasticity-logit"
        self.model_version = "1.0"
        self.prompt_version = None
        self.temperature = float(temperature)

    def capabilities(self) -> dict[str, Any]:
        return {
            "supports_probabilities": True,
            "supports_abstention": True,
            "local_execution": True,
            "provider_calls": False,
        }

    def health_check(self) -> dict[str, Any]:
        return {"available": True, "detail": "Deterministic multinomial logit baseline ready."}

    async def predict(
        self,
        persona: CanonicalPersona,
        scenario: Mapping[str, Any],
        experiment_context: Mapping[str, Any],
        output_schema: Mapping[str, Any],
    ) -> NormalizedAgentPrediction:
        t0 = time.perf_counter()
        opts = [str(o) for o in output_schema.get("option_ids", [])]
        req_attrs = [str(a) for a in scenario.get("required_attributes", [])]
        base = self._base_prediction_kwargs(persona, scenario, experiment_context)

        missing_req = _resolve_missing_required(persona, req_attrs)
        if missing_req:
            lat = round((time.perf_counter() - t0) * 1000.0, 3)
            meta = {
                "model_name": self.model_name,
                "model_version": self.model_version,
                "prompt_version": self.prompt_version,
                "seed": experiment_context.get("seed"),
                "latency_ms": lat,
                "token_usage": None,
            }
            if "ABSTAIN" in opts and bool(scenario.get("abstain_on_missing", True)):
                return NormalizedAgentPrediction(
                    **base,
                    status="abstained",
                    choice="ABSTAIN",
                    probabilities=None,
                    abstained=True,
                    abstention_reason=f"Missing required logit covariates: {missing_req}",
                    eligible=True,
                    reasoning_summary="Logit engine refused silent imputation of missing covariates.",
                    missing_information_used=missing_req,
                    execution_metadata=meta,
                )
            return NormalizedAgentPrediction(
                **base,
                status="ineligible",
                choice=None,
                probabilities=None,
                abstained=False,
                eligible=False,
                ineligibility_reason=f"Missing required attributes: {missing_req}",
                missing_information_used=missing_req,
                execution_metadata=meta,
            )

        rec_flat = persona.flat_agent_attributes()
        if _senior_exempt(persona):
            rec_flat.setdefault("concession_eligible", True)
        res = predict_logit_baseline_choice(
            rec_flat,
            opts,
            tariff_change_pct=_scenario_tariff_pct(scenario),
            temperature=self.temperature,
        )
        probs = {k: float(v) for k, v in res["probs"].items()}
        if "ABSTAIN" in probs and missing_req == []:
            # Complete eligible persona places negligible mass on structural ABSTAIN unless uncertain.
            probs["ABSTAIN"] = min(probs["ABSTAIN"], 0.01)
            s_tot = sum(probs.values()) or 1.0
            probs = {k: round(v / s_tot, 6) for k, v in probs.items()}
            # Adjust rounding remainder onto argmax
            top_k = max(probs, key=lambda k: probs[k])
            probs[top_k] = round(probs[top_k] + (1.0 - sum(probs.values())), 6)
        chosen = max(probs, key=lambda k: probs[k]) if probs else res["choice"]
        return NormalizedAgentPrediction(
            **base,
            status="abstained" if chosen == "ABSTAIN" else "ok",
            choice=chosen,
            probabilities=probs,
            abstained=(chosen == "ABSTAIN"),
            abstention_reason="Logit maximum probability fell on ABSTAIN." if chosen == "ABSTAIN" else None,
            eligible=True,
            reasoning_summary="Elasticity logit linear predictor softmax over closed options.",
            missing_information_used=[],
            execution_metadata={
                "model_name": self.model_name,
                "model_version": self.model_version,
                "prompt_version": self.prompt_version,
                "seed": experiment_context.get("seed"),
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                "token_usage": None,
            },
        )


class QLoRAAgent(BehavioralAgent):
    """Local open-weight LoRA agent using exact Prefix-Trie option-logit scoring."""

    def __init__(
        self,
        *,
        adapter_dir: Path | str,
        base_model: str = "Qwen/Qwen3-4B",
        agent_id: str = "qlora_tr_v1",
        model_version: str = "qwen3-4b-r16",
        temperature: float = 1.0,
        max_seq_len: int = 768,
        load_in_4bit: bool = True,
        template_family: str = "structured_card_v1",
        enable_thinking: bool = False,
    ) -> None:
        self.agent_id = agent_id
        self.agent_type = "qlora_adapter"
        self.model_name = base_model
        self.model_version = model_version
        self.prompt_version = f"option-logit-trie-{template_family}"
        self.adapter_dir = Path(adapter_dir)
        self.temperature = max(0.05, float(temperature))
        self.max_seq_len = int(max_seq_len)
        self.load_in_4bit = bool(load_in_4bit)
        self.template_family = template_family
        self.enable_thinking = bool(enable_thinking)

    def capabilities(self) -> dict[str, Any]:
        return {
            "supports_probabilities": True,
            "supports_abstention": True,
            "local_execution": True,
            "provider_calls": False,
        }

    def health_check(self) -> dict[str, Any]:
        deps = probe_gpu_training_dependencies()
        has_adapter = (self.adapter_dir / "adapter_config.json").is_file()
        has_torch = bool(deps.get("torch") and deps.get("peft") and deps.get("transformers"))
        cuda_ok = False
        if has_torch:
            try:
                import torch  # type: ignore[import-not-found]

                cuda_ok = bool(torch.cuda.is_available())
            except (ImportError, RuntimeError, OSError):
                cuda_ok = False
        ready = has_adapter and has_torch and (cuda_ok or not self.load_in_4bit)
        return {
            "available": ready,
            "adapter_exists": has_adapter,
            "cuda_available": cuda_ok,
            "adapter_dir": str(self.adapter_dir),
        }

    def _persona_to_record(
        self,
        persona: CanonicalPersona,
        scenario: Mapping[str, Any],
        option_ids: Sequence[str],
    ) -> tuple[GroundingCorpusRecord, list[str]]:
        sys_p, user_p = _render_canonical_prompt(
            persona,
            scenario,
            option_ids,
            template_family=self.template_family,
        )
        req_attrs = [str(a) for a in scenario.get("required_attributes", [])]
        missing_req = _resolve_missing_required(persona, req_attrs)
        k = len(option_ids)
        uniform = [1.0 / max(1, k)] * max(1, k)
        pname = persona.demographics.province_name or persona.demographics.region or "Unspecified"
        rec = GroundingCorpusRecord(
            record_id=persona.persona_id,
            domain=str(scenario.get("domain") or "transit_fare_policy"),
            source_year=2024,
            temporal_cutoff_year=2024,
            province_code=persona.demographics.province_code or "00",
            province_name=pname,
            stratum_id=f"{persona.cohort_type}:{persona.demographics.province_code or 'NA'}",
            system_prompt=sys_p,
            user_prompt=user_p,
            district_ablated_prompt=_make_district_ablated_prompt(user_p, pname),
            option_ids=list(option_ids),
            empirical_option_probs=uniform,
            target_choice=option_ids[0],
            target_confidence=0.5,
            uncertainty_reason="Multi-model paired lab inference record.",
            rationale="Evaluated via Prefix-Trie option logits.",
            is_abstention_example=bool(missing_req and "ABSTAIN" in option_ids),
            unavailable_fields=missing_req,
            persona_attributes=persona.flat_agent_attributes(),
            provenance={"synthetic": True, "cohort_type": persona.cohort_type},
            template_family=self.template_family,
        )
        return rec, missing_req

    async def predict(
        self,
        persona: CanonicalPersona,
        scenario: Mapping[str, Any],
        experiment_context: Mapping[str, Any],
        output_schema: Mapping[str, Any],
    ) -> NormalizedAgentPrediction:
        preds = await self.predict_batch([persona], scenario, experiment_context, output_schema)
        return preds[0]

    async def predict_batch(
        self,
        personas: Sequence[CanonicalPersona],
        scenario: Mapping[str, Any],
        experiment_context: Mapping[str, Any],
        output_schema: Mapping[str, Any],
    ) -> list[NormalizedAgentPrediction]:
        opts = [str(o) for o in output_schema.get("option_ids", [])]
        health = self.health_check()
        if not health["available"]:
            return [
                NormalizedAgentPrediction(
                    **self._base_prediction_kwargs(p, scenario, experiment_context),
                    status="provider_unavailable",
                    choice=None,
                    probabilities=None,
                    abstained=False,
                    eligible=True,
                    reasoning_summary="Local QLoRA adapter or CUDA runtime is not available.",
                    execution_metadata={"model_name": self.model_name, "model_version": self.model_version, "health": health},
                )
                for p in personas
            ]

        import torch  # type: ignore[import-not-found]
        from peft import PeftModel  # type: ignore[import-not-found]

        t0 = time.perf_counter()
        cfg = QLoRATrainingConfig(
            base_model=self.model_name,
            enable_thinking=self.enable_thinking,
            load_in_4bit=self.load_in_4bit and bool(torch.cuda.is_available()),
            max_seq_len=self.max_seq_len,
        )
        records_and_missing = [self._persona_to_record(p, scenario, opts) for p in personas]
        records = [pair[0] for pair in records_and_missing]

        base_model, tokenizer, _ = _prepare_qlora_model_and_tokenizer(cfg)
        peft_model = PeftModel.from_pretrained(base_model, str(self.adapter_dir), local_files_only=True)
        try:
            scored = score_causal_lm_choices(
                peft_model,
                tokenizer,
                records,
                max_seq_len=self.max_seq_len,
                enable_thinking=self.enable_thinking,
            )
        finally:
            del peft_model, base_model
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()

        per_lat = round(((time.perf_counter() - t0) * 1000.0) / max(1, len(personas)), 3)
        raw_logits = scored["raw_logits"]
        out: list[NormalizedAgentPrediction] = []
        for idx, (persona, (_, missing_req)) in enumerate(zip(personas, records_and_missing)):
            logits_i = raw_logits[idx : idx + 1, : len(opts)]
            probs_arr = softmax(logits_i, temperature=self.temperature)[0].tolist()
            probs_map = {opt: round(float(v), 6) for opt, v in zip(opts, probs_arr)}
            top_opt = max(probs_map, key=lambda k: probs_map[k])
            probs_map[top_opt] = round(probs_map[top_opt] + (1.0 - sum(probs_map.values())), 6)
            is_abst = top_opt == "ABSTAIN"
            out.append(
                NormalizedAgentPrediction(
                    **self._base_prediction_kwargs(persona, scenario, experiment_context),
                    status="abstained" if is_abst else "ok",
                    choice=top_opt,
                    probabilities=probs_map,
                    abstained=is_abst,
                    abstention_reason="Prefix-Trie option probability chose ABSTAIN." if is_abst else None,
                    eligible=True,
                    reasoning_summary=(
                        f"Qwen Prefix-Trie logit inference (T={self.temperature:.3f}, cohort={persona.cohort_type})."
                    ),
                    missing_information_used=missing_req,
                    execution_metadata={
                        "model_name": self.model_name,
                        "model_version": self.model_version,
                        "prompt_version": self.prompt_version,
                        "temperature": self.temperature,
                        "seed": experiment_context.get("seed"),
                        "latency_ms": per_lat,
                        "token_usage": None,
                    },
                )
            )
        return out


class FoundationLLMAgent(BehavioralAgent):
    """Async foundation LLM adapter wrapping ``NativeAsyncRouter``."""

    def __init__(
        self,
        *,
        model: str = "openai/gpt-4o-mini",
        agent_id: str = "foundation_llm_v1",
        allow_live: bool = False,
        temperature: float = 0.0,
    ) -> None:
        self.agent_id = agent_id
        self.agent_type = "foundation_llm"
        self.model_name = model
        self.model_version = model
        self.prompt_version = "behavior-frame-v1"
        self.allow_live = bool(allow_live)
        self.temperature = float(temperature)

    def capabilities(self) -> dict[str, Any]:
        return {
            "supports_probabilities": True,
            "supports_abstention": True,
            "local_execution": False,
            "provider_calls": self.allow_live,
        }

    def health_check(self) -> dict[str, Any]:
        if not self.allow_live:
            return {"available": False, "detail": "Live provider calls disabled (allow_live=False)."}
        try:
            provider, mname, _, base_url = resolve_provider_endpoint(self.model_name)
            return {"available": True, "provider": provider, "model": mname, "base_url": base_url}
        except ValueError as exc:
            return {"available": False, "detail": str(exc)}

    async def predict(
        self,
        persona: CanonicalPersona,
        scenario: Mapping[str, Any],
        experiment_context: Mapping[str, Any],
        output_schema: Mapping[str, Any],
    ) -> NormalizedAgentPrediction:
        preds = await self.predict_batch([persona], scenario, experiment_context, output_schema)
        return preds[0]

    async def predict_batch(
        self,
        personas: Sequence[CanonicalPersona],
        scenario: Mapping[str, Any],
        experiment_context: Mapping[str, Any],
        output_schema: Mapping[str, Any],
    ) -> list[NormalizedAgentPrediction]:
        opts = [str(o) for o in output_schema.get("option_ids", [])]
        health = self.health_check()
        if not health.get("available"):
            return [
                NormalizedAgentPrediction(
                    **self._base_prediction_kwargs(p, scenario, experiment_context),
                    status="provider_unavailable",
                    choice=None,
                    probabilities=None,
                    abstained=False,
                    eligible=True,
                    reasoning_summary=str(health.get("detail") or "Provider unconfigured."),
                    execution_metadata={"model_name": self.model_name, "model_version": self.model_version, "health": health},
                )
                for p in personas
            ]

        _, _, _, _ = resolve_provider_endpoint(self.model_name)
        router = NativeAsyncRouter(
            model=self.model_name,
            transport="live",
            temperature=self.temperature,
            seed=int(experiment_context.get("seed") or 42),
            max_output_tokens=256,
            max_concurrency=4,
            timeout_seconds=30.0,
        )
        reqs: list[RouterRequest] = []
        missing_lists: list[list[str]] = []
        req_attrs = [str(a) for a in scenario.get("required_attributes", [])]
        for idx, persona in enumerate(personas):
            sys_p, user_p = _render_canonical_prompt(persona, scenario, opts)
            missing_lists.append(_resolve_missing_required(persona, req_attrs))
            reqs.append(
                RouterRequest(
                    key=f"{experiment_context.get('run_id', 'lab')}:{persona.persona_id}:{idx}",
                    system=sys_p,
                    user=user_p,
                    option_ids=opts,
                )
            )
        results = await router.execute_batch_async(reqs)
        out: list[NormalizedAgentPrediction] = []
        for persona, res, missing_req in zip(personas, results, missing_lists):
            base = self._base_prediction_kwargs(persona, scenario, experiment_context)
            meta = {
                "model_name": self.model_name,
                "model_version": self.model_version,
                "prompt_version": self.prompt_version,
                "seed": experiment_context.get("seed"),
                "latency_ms": res.latency_ms,
                "token_usage": {
                    "input_tokens": res.input_tokens,
                    "output_tokens": res.output_tokens,
                },
                "from_cache": res.from_cache,
            }
            if not res.ok:
                out.append(
                    NormalizedAgentPrediction(
                        **base,
                        status="error",
                        choice=None,
                        probabilities=None,
                        abstained=False,
                        eligible=True,
                        reasoning_summary=str(res.error or "Provider call failed."),
                        execution_metadata=meta,
                    )
                )
                continue
            frame: BehaviorFrame | None = res.frame
            ch = frame.choice if frame else None
            probs = frame.option_probs if frame and frame.option_probs else None
            if probs:
                tot = sum(probs.values())
                probs = {k: round(float(v) / tot, 6) for k, v in probs.items()} if tot > 0 else None
            is_abst = ch == "ABSTAIN"
            out.append(
                NormalizedAgentPrediction(
                    **base,
                    status="abstained" if is_abst else ("ok" if ch in opts else "error"),
                    choice=ch if ch in opts else None,
                    probabilities=probs,
                    abstained=is_abst,
                    abstention_reason=frame.uncertainty_reason if (frame and is_abst) else None,
                    eligible=True,
                    reasoning_summary=frame.rationale if frame else None,
                    missing_information_used=missing_req,
                    execution_metadata=meta,
                )
            )
        return out


class MatrAIxPersonaAgentAdapter(BehavioralAgent):
    """Status-honest adapter inspecting the external MatrAIx PersonaJsonSurvey runtime."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        agent_id: str = "matraix_persona_runtime",
        model: str = "openai/gpt-4o-mini",
    ) -> None:
        self.settings = settings
        self.agent_id = agent_id
        self.agent_type = "matraix_persona_runtime"
        self.model_name = model
        self.model_version = "MatrAIx-1.0"
        self.prompt_version = "persona-json-survey-v1"

    def capabilities(self) -> dict[str, Any]:
        return {
            "supports_probabilities": False,
            "supports_abstention": False,
            "local_execution": False,
            "provider_calls": True,
        }

    def health_check(self) -> dict[str, Any]:
        if self.settings is None:
            return {"available": False, "detail": "Settings required to inspect MatrAIx runtime."}
        rt = MatraixRuntime(self.settings)
        fs = rt.file_status()
        live_ok = bool(fs.get("files_ready") and self.settings.live_execution_enabled)
        return {
            "available": live_ok,
            "matraix_files_ready": bool(fs.get("files_ready")),
            "live_execution_enabled": bool(self.settings.live_execution_enabled),
            "reasons": fs.get("reasons", []),
        }

    async def predict(
        self,
        persona: CanonicalPersona,
        scenario: Mapping[str, Any],
        experiment_context: Mapping[str, Any],
        output_schema: Mapping[str, Any],
    ) -> NormalizedAgentPrediction:
        _ = output_schema
        health = self.health_check()
        return NormalizedAgentPrediction(
            **self._base_prediction_kwargs(persona, scenario, experiment_context),
            status="provider_unavailable",
            choice=None,
            probabilities=None,
            abstained=False,
            eligible=True,
            reasoning_summary=(
                "External MatrAIx PersonaJsonSurvey subprocess requires explicit live provider batch execution; "
                "zero-cost fake placeholders are intentionally excluded from paired comparisons."
            ),
            execution_metadata={
                "model_name": self.model_name,
                "model_version": self.model_version,
                "health": health,
            },
        )
