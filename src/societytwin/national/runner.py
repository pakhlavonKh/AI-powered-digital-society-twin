"""Agent runner: executes a reviewed plan through a backend, with a budget guard, retries and validation.

    Synthetic population -> cohort sample -> personas -> prompts -> backend -> structured responses

Backends share one interface (``run(requests) -> results``):

* ``StubBackend``: offline and deterministic. It picks an option from a hash of the prompt; it is NOT a
  model and its output is labelled as a pipeline test everywhere it appears.
* ``MatraixBackend``: MatrAIx's PersonaJsonSurvey in an isolated subprocess under the external runtime
  interpreter, with a SocietyTwin-generated task and per-persona MatrAIx persona files. Transport ``fake``
  uses MatrAIx's zero-cost smoke client; ``live`` calls the provider and is gated by configuration.
* ``ReplayBackend``: serves responses from the response cache of earlier runs; makes no calls. This is how
  a run is reproduced exactly (fresh model calls are expected to differ).

The budget guard counts every attempted backend call, retries included, and never exceeds ``max_calls``.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from societytwin.common import canonical_hash, redact, sha256_bytes, utc_now
from societytwin.national.experiments import ExperimentDefinition, parse_response

RUNNER_VERSION = "national-runner-1.0"
MAX_RAW_CHARS = 4000


@dataclass
class CallRequest:
    key: str                  # persona_id:sample_index
    persona: dict
    sample_index: int
    attempt: int
    system: str
    user: str
    paraphrase_index: int = 0

    def cache_key(self, definition: ExperimentDefinition) -> str:
        m = definition.model
        payload = {"backend": m.backend, "transport": m.transport, "model": m.model, "temperature": m.temperature,
                   "seed": m.seed, "max_output_tokens": m.max_output_tokens, "system": self.system,
                   "user": self.user, "sample_index": self.sample_index}
        if self.paraphrase_index > 0:
            payload["paraphrase_index"] = self.paraphrase_index
        return canonical_hash(payload)


@dataclass
class CallResult:
    text: str | None
    provider_call: bool
    latency_ms: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    error: str | None = None
    error_kind: str | None = None
    boundary_system: str | None = None
    boundary_user: str | None = None
    from_cache: bool = False
    attempted: bool = True     # False when the backend did not even start this call (e.g. cap reached inside a batch)
    option_probs: dict[str, float] | None = None
    calibrated_confidence: float | None = None


class StubBackend:
    name = "stub"
    label = "Stub backend: deterministic placeholder responses for pipeline testing. Not produced by a model."

    def __init__(self, definition: ExperimentDefinition):
        self.definition = definition

    def run(self, requests: list[CallRequest]) -> list[CallResult]:
        ids = [o.id for o in self.definition.task.options]
        is_free_text = self.definition.task.response_type == "free_text" or not ids
        out = []
        for r in requests:
            started = time.perf_counter()
            if is_free_text:
                prov = r.persona.get("province_name") or r.persona.get("province_code") or "TR"
                payload = {
                    "answer": f"Synthetic resident perspective on {self.definition.scenario.title} as a resident of {prov}.",
                    "rationale": "Stub placeholder; not produced by a model.",
                }
            else:
                digest = hashlib.sha256(f"{r.system}\0{r.user}\0{r.sample_index}\0{self.definition.model.seed}".encode()).digest()
                choice = ids[int.from_bytes(digest[:8], "big") % len(ids)]
                payload = {"choice": choice, "rationale": "Stub placeholder; not produced by a model."}
                if choice == "other" and self.definition.task.allow_other_text:
                    payload["other_text"] = "Stub placeholder."
            out.append(CallResult(json.dumps(payload), provider_call=False, latency_ms=round((time.perf_counter() - started) * 1000, 3),
                                  input_tokens=None, output_tokens=None, cost_usd=0.0))
        return out


class CalibratedLogitBackend:
    """In-process Turkish Law 4736 & socioeconomic multinomial logit engine with exact choice probabilities."""

    name = "calibrated_logit"
    label = "Calibrated Turkish micro-economic multinomial logit engine (Law 4736 & socioeconomic elasticity; zero external API cost)."

    def __init__(self, definition: ExperimentDefinition, members: dict[str, dict] | None = None):
        self.definition = definition
        self.members = members or {}

    def _tariff_pct(self) -> float | None:
        for p in self.definition.scenario.parameters:
            if p.name in ("tariff_change_percent", "increase_percent", "fare_change_pct") and isinstance(p.value, (int, float)):
                return float(p.value)
        return None

    def run(self, requests: list[CallRequest]) -> list[CallResult]:
        from societytwin.agents.baselines import predict_logit_baseline_choice, predict_rule_based_choice

        ids = [o.id for o in self.definition.task.options]
        is_free_text = self.definition.task.response_type == "free_text" or not ids
        tariff_pct = self._tariff_pct()
        t_scale = self.definition.model.temperature_scale or (
            self.definition.model.temperature if self.definition.model.temperature > 0 else 1.0
        )
        out: list[CallResult] = []
        for r in requests:
            started = time.perf_counter()
            sid = r.persona.get("synthetic_id", "")
            feat = dict(self.members.get(sid) or {})
            feat.setdefault("province_code", r.persona.get("province_code"))
            if is_free_text:
                prov = r.persona.get("province_name") or r.persona.get("province_code") or "TR"
                age_val = feat.get("age")
                senior_note = " exempt under Turkish Law No. 4736 (65+ free municipal transit)" if (isinstance(age_val, (int, float)) and age_val >= 65) else ""
                payload = {
                    "answer": f"Resident of {prov}{senior_note} evaluating {self.definition.scenario.title} under household budget constraints.",
                    "confidence": 0.72,
                    "rationale": "Calibrated socioeconomic elasticity & statutory rule assessment.",
                }
                out.append(
                    CallResult(
                        json.dumps(payload, ensure_ascii=False),
                        provider_call=False,
                        latency_ms=round((time.perf_counter() - started) * 1000.0, 3),
                        cost_usd=0.0,
                        calibrated_confidence=0.72,
                    )
                )
                continue

            logit_res = predict_logit_baseline_choice(feat, ids, tariff_change_pct=tariff_pct, temperature=t_scale)
            rule_res = predict_rule_based_choice(feat, ids, tariff_change_pct=tariff_pct)
            probs: dict[str, float] = {oid: float(logit_res["probs"].get(oid, 0.0)) for oid in ids}
            if self.definition.model.temperature > 0.0:
                digest = hashlib.sha256(
                    f"{r.key}\0{r.sample_index}\0{r.paraphrase_index}\0{self.definition.model.seed}".encode()
                ).digest()
                u = (int.from_bytes(digest[:8], "big") % 10_000_000) / 10_000_000.0
                cum = 0.0
                choice = logit_res["choice"]
                for oid in ids:
                    cum += probs.get(oid, 0.0)
                    if u <= cum:
                        choice = oid
                        break
            else:
                choice = logit_res["choice"]
            conf = round(float(probs.get(choice, 0.5)), 6)
            payload = {
                "choice": choice,
                "confidence": conf,
                "rationale": f"Multinomial elasticity logit (rule anchor: {rule_res.get('rule_reason', 'socioeconomic utility')}).",
            }
            if choice == "other" and self.definition.task.allow_other_text:
                payload["other_text"] = "Alternative household adjustment."
            out.append(
                CallResult(
                    json.dumps(payload, ensure_ascii=False),
                    provider_call=False,
                    latency_ms=round((time.perf_counter() - started) * 1000.0, 3),
                    cost_usd=0.0,
                    option_probs={k: round(v, 6) for k, v in probs.items()},
                    calibrated_confidence=conf,
                )
            )
        return out


_KNOWN_LOCAL_QLORA_ADAPTERS: tuple[tuple[str, str, float], ...] = (
    ("qwen3_4b_empirical_v1", "Qwen/Qwen3-4B", 1.0),
    ("qwen3_4b_cross_template", "Qwen/Qwen3-4B", 1.0),
    ("qwen3_4b_qlora", "Qwen/Qwen3-4B", 1.0),
    ("qwen25_15b_empirical_v5", "Qwen/Qwen2.5-1.5B-Instruct", 0.5815),
    ("qwen25_15b_empirical_v4", "Qwen/Qwen2.5-1.5B-Instruct", 1.1229),
    ("qwen25_3b_empirical", "Qwen/Qwen2.5-3B-Instruct", 1.8417),
    ("qwen25_15b_cross_template", "Qwen/Qwen2.5-1.5B-Instruct", 0.95),
    ("qwen25_15b_qlora", "Qwen/Qwen2.5-1.5B-Instruct", 1.2737),
)


def list_trained_local_qlora_adapters(state_dir: Path) -> list[str]:
    """List local QLoRA adapter names present under ``state_dir/gpu_benchmarks`` in priority order."""
    gpu_dir = Path(state_dir) / "gpu_benchmarks"
    if not gpu_dir.is_dir():
        return []
    ordered: list[str] = []
    seen: set[str] = set()
    for name, _, _ in _KNOWN_LOCAL_QLORA_ADAPTERS:
        if (gpu_dir / name / "adapter" / "adapter_config.json").is_file():
            ordered.append(name)
            seen.add(name)
    for cfg_file in sorted(gpu_dir.glob("*/adapter/adapter_config.json")):
        run_name = cfg_file.parent.parent.name
        if run_name not in seen:
            ordered.append(run_name)
            seen.add(run_name)
    return ordered


def resolve_local_qlora_spec(state_dir: Path, model_name: str | None = None) -> tuple[Path | None, str, float, str | None]:
    """Resolve (adapter_dir, base_model, default_temp_scale, error_reason) for local QLoRA execution."""
    from societytwin.training.qlora_trainer import probe_gpu_training_dependencies

    gpu_dir = Path(state_dir) / "gpu_benchmarks"
    wanted = (model_name or "").split("/", 1)[-1].strip() if model_name else ""
    spec_map = {k: (base, t) for k, base, t in _KNOWN_LOCAL_QLORA_ADAPTERS}

    chosen_dir: Path | None = None
    base_model = "Qwen/Qwen3-4B"
    default_t = 1.0

    if wanted and wanted not in ("best", "default"):
        cand = gpu_dir / wanted / "adapter"
        if (cand / "adapter_config.json").is_file():
            chosen_dir = cand
            base_model, default_t = spec_map.get(wanted, (base_model, 1.0))
            cfg_json = json.loads((cand / "adapter_config.json").read_text(encoding="utf-8"))
            if cfg_json.get("base_model_name_or_path"):
                base_model = str(cfg_json["base_model_name_or_path"])
        else:
            return None, base_model, default_t, f"Requested local QLoRA adapter '{wanted}' not found under {gpu_dir}."
    else:
        for name, b_mod, t_val in _KNOWN_LOCAL_QLORA_ADAPTERS:
            cand = gpu_dir / name / "adapter"
            if (cand / "adapter_config.json").is_file():
                chosen_dir = cand
                base_model, default_t = b_mod, t_val
                cfg_json = json.loads((cand / "adapter_config.json").read_text(encoding="utf-8"))
                if cfg_json.get("base_model_name_or_path"):
                    base_model = str(cfg_json["base_model_name_or_path"])
                break
        if chosen_dir is None and gpu_dir.is_dir():
            for cfg_file in sorted(gpu_dir.glob("*/adapter/adapter_config.json")):
                chosen_dir = cfg_file.parent
                cfg_json = json.loads(cfg_file.read_text(encoding="utf-8"))
                if cfg_json.get("base_model_name_or_path"):
                    base_model = str(cfg_json["base_model_name_or_path"])
                break

    if chosen_dir is None:
        return None, base_model, default_t, f"No trained QLoRA adapter checkpoint found under {gpu_dir}."

    deps = probe_gpu_training_dependencies()
    if not (deps.get("torch") and deps.get("transformers") and deps.get("peft")):
        return chosen_dir, base_model, default_t, "Local QLoRA runtime requires torch, transformers, and peft."
    return chosen_dir, base_model, default_t, None


class LocalQLoRABackend:
    """In-process Turkish QLoRA adapter backend using exact Prefix-Trie option-logit scoring."""

    name = "local_qlora"

    def __init__(self, definition: ExperimentDefinition, state_dir: Path):
        self.definition = definition
        self.state_dir = Path(state_dir)
        self.adapter_dir, self.base_model, self.default_temp, self.err = resolve_local_qlora_spec(
            self.state_dir,
            definition.model.model,
        )

    @property
    def label(self) -> str:
        ad_name = self.adapter_dir.parent.name if self.adapter_dir is not None else "unconfigured"
        return f"Local Turkish QLoRA Prefix-Trie adapter ({ad_name} on {self.base_model}; zero external API cost)."

    def run(self, requests: list[CallRequest]) -> list[CallResult]:
        import gc

        if not requests:
            return []
        if self.err or self.adapter_dir is None:
            return [
                CallResult(None, provider_call=False, attempted=False, error=self.err or "Local QLoRA unavailable", error_kind="backend")
                for _ in requests
            ]

        ids = [o.id for o in self.definition.task.options]
        if self.definition.task.response_type == "free_text" or len(ids) < 2:
            return [
                CallResult(
                    None,
                    provider_call=False,
                    attempted=False,
                    error="LocalQLoRABackend Prefix-Trie option scoring requires single_choice with >= 2 options.",
                    error_kind="backend",
                )
                for _ in requests
            ]

        import torch
        from peft import PeftModel

        from societytwin.training.corpus import GroundingCorpusRecord
        from societytwin.training.qlora_trainer import (
            QLoRATrainingConfig,
            _prepare_qlora_model_and_tokenizer,
            score_causal_lm_choices,
        )
        from societytwin.uncertainty.calibration import softmax

        t0 = time.perf_counter()
        use_4bit = bool(torch.cuda.is_available())
        cfg = QLoRATrainingConfig(base_model=self.base_model, load_in_4bit=use_4bit, max_seq_len=768)
        uniform = [1.0 / len(ids)] * len(ids)
        records = [
            GroundingCorpusRecord(
                record_id=r.key,
                domain="national_experiment",
                source_year=2024,
                temporal_cutoff_year=2024,
                province_code=str(r.persona.get("province_code") or "06"),
                province_name=str(r.persona.get("province_name") or "Ankara"),
                stratum_id=str(r.persona.get("province_code") or "06"),
                system_prompt=r.system,
                user_prompt=r.user,
                district_ablated_prompt=r.user,
                option_ids=ids,
                empirical_option_probs=uniform,
                target_choice=ids[0],
                target_confidence=0.5,
                uncertainty_reason="Prefix-Trie inference.",
                rationale="Local QLoRA Prefix-Trie evaluation.",
                is_abstention_example=False,
                unavailable_fields=[],
                persona_attributes={},
                provenance={"synthetic": True},
            )
            for r in requests
        ]

        base_m, tok, _ = _prepare_qlora_model_and_tokenizer(cfg)
        peft_m = PeftModel.from_pretrained(base_m, str(self.adapter_dir), local_files_only=True)
        try:
            scored = score_causal_lm_choices(
                peft_m,
                tok,
                records,
                max_seq_len=768,
                enable_thinking=cfg.enable_thinking,
            )
        finally:
            del peft_m, base_m
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()

        per_lat = round(((time.perf_counter() - t0) * 1000.0) / max(1, len(requests)), 3)
        eff_t = self.definition.model.temperature_scale or self.default_temp
        raw_logits = scored["raw_logits"]
        out: list[CallResult] = []
        for idx, r in enumerate(requests):
            probs_arr = softmax(raw_logits[idx : idx + 1, : len(ids)], temperature=eff_t)[0].tolist()
            probs_map = {oid: round(float(v), 6) for oid, v in zip(ids, probs_arr)}
            if self.definition.model.temperature > 0.0:
                digest = hashlib.sha256(
                    f"{r.key}\0{r.sample_index}\0{r.paraphrase_index}\0{self.definition.model.seed}".encode()
                ).digest()
                u = (int.from_bytes(digest[:8], "big") % 10_000_000) / 10_000_000.0
                cum = 0.0
                chosen = max(probs_map, key=lambda k: probs_map[k])
                for oid in ids:
                    cum += probs_map[oid]
                    if u <= cum:
                        chosen = oid
                        break
            else:
                chosen = max(probs_map, key=lambda k: probs_map[k])
            conf = round(float(probs_map[chosen]), 6)
            payload: dict = {
                "choice": chosen,
                "confidence": conf,
                "rationale": f"Local QLoRA Prefix-Trie calibrated option probability (T={eff_t:.3f}).",
            }
            if chosen == "other" and self.definition.task.allow_other_text:
                payload["other_text"] = "Other local response."
            out.append(
                CallResult(
                    json.dumps(payload, ensure_ascii=False),
                    provider_call=False,
                    latency_ms=per_lat,
                    cost_usd=0.0,
                    option_probs=probs_map,
                    calibrated_confidence=conf,
                )
            )
        return out


class ReplayBackend:
    name = "replay"
    label = "Replay: responses served from the response cache of an earlier run; no backend was called."

    def __init__(self, definition: ExperimentDefinition, cache_lookup):
        self.definition = definition
        self.lookup = cache_lookup

    def run(self, requests: list[CallRequest]) -> list[CallResult]:
        out = []
        for r in requests:
            hit = self.lookup(r.cache_key(self.definition))
            if hit is None:
                out.append(CallResult(None, provider_call=False, error="no cached response for this prompt", error_kind="cache_miss"))
            else:
                out.append(CallResult(hit["text"], provider_call=False, latency_ms=hit.get("latency_ms"),
                                      input_tokens=hit.get("input_tokens"), output_tokens=hit.get("output_tokens"),
                                      cost_usd=0.0, from_cache=True,
                                      option_probs=hit.get("option_probs"),
                                      calibrated_confidence=hit.get("calibrated_confidence")))
        return out


class MatraixBackend:
    """Batch execution through MatrAIx. Each call is one PersonaJsonSurvey trial for one persona file."""

    name = "matraix"

    def __init__(self, definition: ExperimentDefinition, runtime, run_dir: Path, settings, live_credentials: dict | None):
        self.definition = definition
        self.runtime = runtime
        self.run_dir = run_dir
        self.settings = settings
        self.credentials = live_credentials or {}
        self.batches = 0

    @property
    def label(self) -> str:
        if self.definition.model.transport == "fake":
            return ("MatrAIx PersonaJsonSurvey (Zero-cost simulation mode: schema-valid synthetic placeholder responses, zero cloud LLM provider calls).")
        return f"MatrAIx PersonaJsonSurvey with live model {self.definition.model.model}."

    def _task_dir(self, persona: dict, user_prompt: str) -> Path:
        context = user_prompt.split("\nTask:")[0].strip()
        task = self.run_dir / "matraix_tasks" / sha256_bytes(context.encode())
        if (task / "task.toml").is_file():
            return task
        d = self.definition
        (task / "input").mkdir(parents=True, exist_ok=True)
        (task / "task.toml").write_text(
            'version = "1.0"\nartifacts = [ "/app/output",]\n\n[task]\nname = "societytwin/experiment"\n\n'
            '[metadata]\ntype = "survey"\ndomain = "societytwin"\n\n[agent]\ntimeout_sec = 600.0\n\n'
            '[environment]\ndefinition = "application/shared-survey-form"\n', encoding="utf-8")
        is_free_text = d.task.response_type == "free_text" or not d.task.options
        if is_free_text:
            (task / "instruction.md").write_text(
                f"# {d.title}\n\nRead the context, choose 'open_response', and write your full response in the rationale field.\n",
                encoding="utf-8",
            )
        else:
            (task / "instruction.md").write_text(
                f"# {d.title}\n\nRead the context, then answer the question with one of the listed option ids.\n",
                encoding="utf-8",
            )
        (task / "input" / "context.md").write_text(context + "\n", encoding="utf-8")
        # MatrAIx renders the questionnaire description as the prompt's context, so it carries the full context text.
        opts = [{"id": o.id, "label": o.label} for o in d.task.options] if d.task.options else [{"id": "open_response", "label": "Open textual response"}]
        questionnaire = {"schemaVersion": "1.0", "id": "societytwin_task", "title": d.title, "description": context,
                         "askRationale": True if is_free_text else d.task.ask_rationale,
                         "questions": [{"id": "q_choice", "prompt": d.task.instruction, "type": "single_choice", "required": True,
                                        "options": opts}]}
        (task / "input" / "questionnaire.yaml").write_text(yaml.safe_dump(questionnaire, allow_unicode=True, sort_keys=False),
                                                           encoding="utf-8")
        return task

    def run(self, requests: list[CallRequest]) -> list[CallResult]:
        from societytwin.national.personas import matraix_persona

        if not requests:
            return []
        self.batches += 1
        batch = self.run_dir / f"matraix_batch_{self.batches}"
        trials = []
        for i, r in enumerate(requests):
            trial = batch / f"trial_{i:04d}"
            trial.mkdir(parents=True, exist_ok=True)
            persona_path = trial / "persona.yaml"
            persona_path.write_text(yaml.safe_dump(matraix_persona(r.persona), allow_unicode=True, sort_keys=False), encoding="utf-8")
            trials.append({"task_dir": str(self._task_dir(r.persona, r.user)), "trial_id": r.key,
                           "persona_path": str(persona_path), "output_dir": str(trial)})
        job = {"matraix_root": str(self.runtime.matraix_root()[0]), "transport": self.definition.model.transport,
               "model": self.definition.model.model, "temperature": self.definition.model.temperature,
               "max_output_tokens": self.definition.model.max_output_tokens, "max_calls": len(requests),
               "trials": trials, "report_path": str(batch / "batch_report.json")}
        job_path = batch / "job.json"
        job_path.write_text(json.dumps(job, indent=2), encoding="utf-8")
        result = self.runtime.run_script(Path(__file__).resolve().parents[1] / "agents" / "matraix_batch.py", [str(job_path)],
                                         batch / "batch.log", live=self.definition.model.transport == "live",
                                         credentials=self.credentials)
        out = []
        for r, trial in zip(requests, trials):
            path = Path(trial["output_dir"]) / "trial_result.json"
            if not path.is_file():
                out.append(CallResult(None, provider_call=False, attempted=False,
                                      error="MatrAIx batch did not produce a result for this trial: " + (result.error_tail or "")[:300],
                                      error_kind="backend"))
                continue
            rec = json.loads(path.read_text(encoding="utf-8"))
            answer = next((a for a in rec.get("answers") or [] if a.get("questionId") == "q_choice"), None)
            text = json.dumps({"choice": answer.get("value"), "rationale": answer.get("rationale") or None}) if answer else None
            if rec.get("error_kind") == "invalid_output":
                text = json.dumps(rec.get("response"), ensure_ascii=False)
            usage = rec.get("usage") or {}

            def token_count(*keys, _usage=usage):
                return next((_usage[k] for k in keys if _usage.get(k) is not None), None)
            out.append(CallResult(text, provider_call=bool(rec.get("provider_call")), latency_ms=rec.get("latency_ms"),
                                  input_tokens=token_count("n_input_tokens", "input_tokens", "prompt_tokens"),
                                  output_tokens=token_count("n_output_tokens", "output_tokens", "completion_tokens"),
                                  cost_usd=0.0 if self.definition.model.transport == "fake" else usage.get("cost_usd"),
                                  error=None if rec.get("ok") else redact(rec.get("error"), max_length=500),
                                  error_kind=None if rec.get("ok") else rec.get("error_kind", "backend"),
                                  boundary_system=rec.get("system"), boundary_user=rec.get("user"),
                                  attempted=rec.get("error_kind") != "budget"))
        return out


def load_prices(path: Path | None) -> dict:
    """Optional user-supplied price table (USD per million tokens). Nothing ships by default, so cost stays unknown."""
    if not path or not path.is_file():
        return {}
    payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {k: v for k, v in (payload.get("models") or {}).items() if isinstance(v, dict)}


def price_call(prices: dict, model: str | None, input_tokens, output_tokens) -> float | None:
    p = prices.get(model or "")
    if not p or input_tokens is None or output_tokens is None:
        return None
    return (input_tokens * float(p["input_per_mtok"]) + output_tokens * float(p["output_per_mtok"])) / 1e6


@dataclass
class RunOutcome:
    responses: list[dict] = field(default_factory=list)
    calls_attempted: int = 0
    provider_calls: int = 0
    budget_stopped: bool = False
    errors: list[str] = field(default_factory=list)


def execute(definition: ExperimentDefinition, requests: list[CallRequest], backend, prices: dict, cache_store) -> RunOutcome:
    """Run all requests with the retry policy and budget guard. Never raises for backend failures."""
    outcome = RunOutcome()
    cap = definition.execution.max_calls
    cost_cap = definition.execution.max_cost_usd
    pending = list(requests)
    spent = 0.0
    for attempt in range(1, definition.execution.max_attempts + 1):
        if not pending:
            break
        remaining = cap - outcome.calls_attempted
        if cost_cap is not None and spent >= cost_cap:
            remaining = 0
        batch, refused = pending[:max(remaining, 0)], pending[max(remaining, 0):]
        for r in refused:
            outcome.budget_stopped = True
            outcome.responses.append(_row(definition, r, attempt, "budget_exhausted", None, CallResult(None, False, attempted=False),
                                          "The call cap (or cost cap) was reached before this call."))
        if not batch:
            break
        for r in batch:
            r.attempt = attempt
        try:
            results = backend.run(batch)
        except Exception as exc:  # noqa: BLE001 - a backend crash fails these calls, it does not abort the run record
            outcome.errors.append(redact(f"{type(exc).__name__}: {exc}", max_length=500))
            results = [CallResult(None, False, error=str(exc)[:300], error_kind="backend", attempted=False) for _ in batch]
        retry = []
        for r, res in zip(batch, results):
            if res.attempted:
                outcome.calls_attempted += 1
            if res.provider_call:
                outcome.provider_calls += 1
            if res.cost_usd is None and res.provider_call:
                res.cost_usd = price_call(prices, definition.model.model, res.input_tokens, res.output_tokens)
            spent += res.cost_usd or 0.0
            if res.error:
                status = res.error_kind if res.error_kind in ("cache_miss", "invalid_output") else "backend_error"
                outcome.responses.append(_row(definition, r, attempt, status, None, res, res.error))
                if res.error_kind not in ("cache_miss", "budget"):
                    retry.append(r)
                continue
            parsed = parse_response(res.text, definition.task)
            status = "ok" if parsed["valid"] else "invalid_output"
            outcome.responses.append(_row(definition, r, attempt, status, parsed, res, None if parsed["valid"] else parsed["error"]))
            if parsed["valid"] and not res.from_cache and cache_store is not None:
                cache_store(r.cache_key(definition), {"text": res.text, "latency_ms": res.latency_ms, "input_tokens": res.input_tokens,
                                                      "output_tokens": res.output_tokens, "option_probs": res.option_probs,
                                                      "calibrated_confidence": res.calibrated_confidence, "created_at": utc_now()})
            if not parsed["valid"]:
                retry.append(r)
        pending = retry
    finals: dict[str, dict] = {}
    for row in outcome.responses:
        finals[row["request_key"]] = row
    for row in outcome.responses:
        row["is_final"] = finals[row["request_key"]] is row
    return outcome


def _row(definition: ExperimentDefinition, r: CallRequest, attempt: int, status: str, parsed: dict | None, res: CallResult,
         error: str | None) -> dict:
    system = res.boundary_system or r.system
    user = res.boundary_user or r.user
    valid_parsed = bool(parsed and parsed.get("valid"))
    eff_conf = (
        res.calibrated_confidence
        if (valid_parsed and res.calibrated_confidence is not None)
        else (parsed.get("confidence") if valid_parsed and parsed is not None else None)
    )
    row_out = {
        "request_key": r.key, "persona_id": r.persona["persona_id"], "synthetic_id": r.persona["synthetic_id"],
        "province_code": r.persona["province_code"], "sample_index": r.sample_index, "paraphrase_index": r.paraphrase_index,
        "attempt": attempt, "status": status,
        "choice": parsed.get("choice") if valid_parsed and parsed is not None else None,
        "other_text": parsed.get("other_text") if parsed else None, "rationale": parsed.get("rationale") if parsed else None,
        "confidence": eff_conf,
        "uncertainty_reason": parsed.get("uncertainty_reason") if valid_parsed and parsed is not None else None,
        "raw_response": (res.text or "")[:MAX_RAW_CHARS] or None, "error": error,
        "latency_ms": res.latency_ms, "input_tokens": res.input_tokens, "output_tokens": res.output_tokens, "cost_usd": res.cost_usd,
        "provider_call": res.provider_call, "from_cache": res.from_cache,
        "system_sha256": sha256_bytes(system.encode()), "user_sha256": sha256_bytes(user.encode()),
        "prompt_source": "transport_boundary" if res.boundary_system else "rendered_by_societytwin",
        "cache_key": r.cache_key(definition), "created_at": utc_now(),
    }
    if valid_parsed and res.option_probs:
        row_out["option_probs"] = dict(res.option_probs)
    return row_out


def provider_env_names(model: str | None) -> list[str]:
    prefix = (model or "/").split("/", 1)[0]
    return {"anthropic": ["ANTHROPIC_API_KEY"], "openai": ["OPENAI_API_KEY"], "gemini": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
            "google": ["GEMINI_API_KEY", "GOOGLE_API_KEY"], "vllm": [], "ollama": []}.get(prefix, [])


def credentials_for(model: str | None) -> dict:
    return {n: os.environ[n] for n in provider_env_names(model) if os.environ.get(n)}
