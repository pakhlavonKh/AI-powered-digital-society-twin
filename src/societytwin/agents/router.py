"""Native async LLM inference router supporting OpenAI, Gemini, Anthropic, vLLM, Ollama, logprobs, and SQLite caching."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import sqlite3
import threading
import time
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from societytwin.common import canonical_hash, redact, utc_now
from societytwin.uncertainty.calibration import softmax

logger = logging.getLogger(__name__)
ROUTER_VERSION = "native-async-router-1.0"
_RETRYABLE_STATUS_CODES = frozenset({429, 503, 504, 529})


class BehaviorFrame(BaseModel):
    """Structured behavioral response contract with confidence calibration and logprob distribution."""

    model_config = ConfigDict(extra="allow")

    choice: str | None = None
    answer: str | None = None
    other_text: str | None = None
    rationale: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    uncertainty_reason: str | None = None
    option_logprobs: dict[str, float] = Field(default_factory=dict)
    option_probs: dict[str, float] = Field(default_factory=dict)
    paraphrase_index: int = 0
    draw_index: int = 0


_PARAPHRASE_PREAMBLES: tuple[str, ...] = (
    "",
    "Evaluate the practical household trade-offs carefully from the resident's perspective.\n\n",
    "Consider budget constraints, daily routine impacts, and available local alternatives before answering.\n\n",
)


def render_paraphrased_prompts(
    system_prompt: str,
    user_prompt: str,
    *,
    paraphrase_count: int = 1,
) -> list[tuple[int, str, str]]:
    """Return m deterministic framing perturbations while holding every factual parameter fixed."""
    n = max(1, min(len(_PARAPHRASE_PREAMBLES), int(paraphrase_count)))
    return [
        (idx, system_prompt, f"{_PARAPHRASE_PREAMBLES[idx]}{user_prompt}")
        for idx in range(n)
    ]


def default_configured_llm_model() -> str:
    """Return the default provider/model string matching configured environment credentials."""
    if os.environ.get("OPENAI_API_KEY", "").strip():
        return "openai/gpt-4o-mini"
    if (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip():
        return "gemini/gemini-3.5-flash-lite"
    if (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDE_API_KEY") or "").strip():
        return "anthropic/claude-sonnet-4-5"
    if os.environ.get("VLLM_BASE_URL", "").strip():
        return "vllm/Qwen2.5-7B-Instruct"
    if os.environ.get("OLLAMA_BASE_URL", "").strip():
        return "ollama/qwen2.5:7b"
    return "openai/gpt-4o-mini"


def _is_reasoning_model(model_name: str) -> bool:
    low = model_name.lower()
    return low.startswith(("o1", "o3", "o4", "gpt-5"))


def _extract_http_error_detail(resp: httpx.Response) -> str:
    detail = ""
    try:
        body = resp.json()
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict):
                detail = str(err.get("message") or err.get("status") or err)
            elif err:
                detail = str(err)
            elif body.get("message"):
                detail = str(body["message"])
            elif body.get("detail"):
                detail = str(body["detail"])
            else:
                detail = json.dumps(body, ensure_ascii=False)
        else:
            detail = str(body)
    except Exception:  # noqa: BLE001
        detail = resp.text or resp.reason_phrase or ""
    return redact(" ".join(detail.split()), max_length=320)


def _retry_delay_seconds(resp: httpx.Response, attempt: int) -> float:
    raw = resp.headers.get("Retry-After")
    if raw:
        try:
            return max(0.1, min(6.0, float(raw.strip())))
        except ValueError:
            pass
    return min(6.0, 0.5 * (2**attempt))


def resolve_provider_endpoint(model: str | None = None) -> tuple[str, str, str, str]:
    """Resolve (provider, model_name, api_key, base_url) for OpenAI, Gemini, Anthropic, vLLM, or Ollama."""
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
        elif low.startswith(("qwen", "llama", "mistral")):
            provider = "vllm"
        else:
            provider = "openai"
        model_name = raw

    if provider == "google":
        provider = "gemini"

    if not model_name:
        raise ValueError("Model name cannot be empty.")

    if provider == "vllm":
        base_url = (os.environ.get("VLLM_BASE_URL") or "http://localhost:8000/v1").rstrip("/")
        api_key = os.environ.get("VLLM_API_KEY") or "EMPTY"
        return provider, model_name, api_key, base_url
    if provider == "ollama":
        base_url = (os.environ.get("OLLAMA_BASE_URL") or "http://localhost:11434/v1").rstrip("/")
        api_key = os.environ.get("OLLAMA_API_KEY") or "ollama"
        return provider, model_name, api_key, base_url
    if provider == "gemini":
        api_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
        base_url = (os.environ.get("GEMINI_API_BASE") or "https://generativelanguage.googleapis.com/v1beta/openai").rstrip("/")
        if not api_key:
            raise ValueError("GEMINI_API_KEY or GOOGLE_API_KEY is not configured.")
        return provider, model_name, api_key, base_url
    if provider == "anthropic":
        api_key = (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDE_API_KEY") or "").strip()
        base_url = (os.environ.get("ANTHROPIC_BASE_URL") or "https://api.anthropic.com/v1").rstrip("/")
        if not api_key:
            raise ValueError("ANTHROPIC_API_KEY is not configured.")
        return provider, model_name, api_key, base_url
    if provider == "openai":
        api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        base_url = (os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
        if not api_key:
            raise ValueError("OPENAI_API_KEY is not configured.")
        return provider, model_name, api_key, base_url
    raise ValueError(f"Unsupported provider '{provider}' for NativeAsyncRouter.")


def extract_option_logprobs(
    logprobs_payload: dict[str, Any] | None,
    option_ids: list[str],
    *,
    temperature: float = 1.0,
) -> tuple[dict[str, float], dict[str, float]]:
    """Extract normalized option probabilities and token logprobs over closed option IDs."""
    if not option_ids:
        return {}, {}
    if not isinstance(logprobs_payload, dict):
        return {}, {}

    content = logprobs_payload.get("content")
    if not isinstance(content, list):
        return {}, {}

    best_lp: dict[str, float] = {}
    cleaned_ids = {oid: oid.lower() for oid in option_ids}

    for entry in content:
        if not isinstance(entry, dict):
            continue
        candidates = entry.get("top_logprobs")
        if not isinstance(candidates, list):
            candidates = [{"token": entry.get("token"), "logprob": entry.get("logprob")}]
        # Focus on token positions that mention or prefix an option identifier
        pos_matches: dict[str, float] = {}
        for cand in candidates:
            if not isinstance(cand, dict):
                continue
            tok = str(cand.get("token") or "").strip().strip('"\':,').lower()
            lp = cand.get("logprob")
            if not tok or not isinstance(lp, (int, float)) or not math.isfinite(float(lp)):
                continue
            for oid, oid_low in cleaned_ids.items():
                if tok == oid_low or (len(tok) >= 4 and oid_low.startswith(tok)):
                    pos_matches[oid] = max(pos_matches.get(oid, -1e9), float(lp))
        if len(pos_matches) >= 2 or (len(pos_matches) == 1 and not best_lp):
            for oid, lp in pos_matches.items():
                if oid not in best_lp or lp > best_lp[oid]:
                    best_lp[oid] = round(lp, 6)
            if len(pos_matches) >= 2:
                break

    if not best_lp:
        return {}, {}

    floor_lp = min(best_lp.values()) - 6.0
    vec = np.asarray([best_lp.get(oid, floor_lp) for oid in option_ids], dtype=np.float64)
    probs = softmax(vec[None, :], temperature=max(0.05, float(temperature)))[0]
    return best_lp, {oid: round(float(p), 6) for oid, p in zip(option_ids, probs.tolist())}


class SQLitePromptCache:
    """Thread-safe SQLite response cache keyed by cryptographic request hash."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS router_cache (
                    cache_key TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def get(self, key: str) -> dict[str, Any] | None:
        with self._lock, sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT payload_json FROM router_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key: str, payload: dict[str, Any]) -> None:
        encoded = json.dumps(payload, ensure_ascii=False)
        with self._lock, sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO router_cache(cache_key, payload_json, created_at) VALUES (?, ?, ?)",
                (key, encoded, utc_now()),
            )
            conn.commit()


@dataclass
class RouterRequest:
    key: str
    system: str
    user: str
    option_ids: list[str]
    paraphrase_index: int = 0
    draw_index: int = 0


@dataclass
class RouterResponse:
    key: str
    ok: bool
    raw_text: str | None
    frame: BehaviorFrame | None
    provider_call: bool
    latency_ms: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    from_cache: bool = False
    error: str | None = None
    error_kind: str | None = None


def _parse_behavior_frame(
    text: str | None,
    option_ids: list[str],
    logprobs_payload: dict[str, Any] | None = None,
    *,
    temperature_scale: float = 1.0,
    paraphrase_index: int = 0,
    draw_index: int = 0,
) -> tuple[BehaviorFrame | None, str | None]:
    if not text or not text.strip():
        return None, "empty response"
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        cleaned = "\n".join(lines[1:-1] if len(lines) >= 2 and lines[-1].strip() == "```" else lines[1:]).strip()
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        s, e = cleaned.find("{"), cleaned.rfind("}")
        if s < 0 or e <= s:
            return None, "response is not a JSON object"
        try:
            payload = json.loads(cleaned[s : e + 1])
        except json.JSONDecodeError:
            return None, "response is not valid JSON"
    if not isinstance(payload, dict):
        return None, "response JSON is not an object"

    opt_lp, opt_probs = extract_option_logprobs(
        logprobs_payload,
        option_ids,
        temperature=temperature_scale,
    )
    conf_raw = payload.get("confidence")
    conf: float | None = None
    if isinstance(conf_raw, (int, float)) and not isinstance(conf_raw, bool):
        conf = max(0.0, min(1.0, float(conf_raw)))
    elif opt_probs and payload.get("choice") in opt_probs:
        conf = opt_probs[str(payload["choice"])]

    def _coerce_opt_str(value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            return value
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        return str(value)

    try:
        ans_raw = payload.get("answer") or payload.get("text") or payload.get("response")
        frame = BehaviorFrame(
            choice=payload.get("choice"),
            answer=_coerce_opt_str(ans_raw),
            other_text=_coerce_opt_str(payload.get("other_text")),
            rationale=_coerce_opt_str(payload.get("rationale")),
            confidence=conf,
            uncertainty_reason=_coerce_opt_str(payload.get("uncertainty_reason")),
            option_logprobs=opt_lp,
            option_probs=opt_probs,
            paraphrase_index=paraphrase_index,
            draw_index=draw_index,
        )
        return frame, None
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)


class NativeAsyncRouter:
    """Async batch router with semaphore pooling, SQLite cache, hard budget guard, and logprob capture."""

    def __init__(
        self,
        *,
        model: str = "openai/gpt-4o-mini",
        transport: str = "fake",
        temperature: float = 0.0,
        seed: int | None = 42,
        max_output_tokens: int = 512,
        max_concurrency: int = 6,
        max_cost_usd: float | None = None,
        timeout_seconds: float = 45.0,
        temperature_scale: float = 1.0,
        cache_db_path: Path | None = None,
        price_table: dict[str, dict[str, float]] | None = None,
        async_transport: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
    ):
        self.model = model
        self.transport = transport
        self.temperature = float(temperature)
        self.seed = seed
        self.max_output_tokens = int(max_output_tokens)
        self.max_concurrency = max(1, int(max_concurrency))
        self.max_cost_usd = max_cost_usd
        self.timeout_seconds = float(timeout_seconds)
        self.temperature_scale = max(0.05, float(temperature_scale))
        self.cache = SQLitePromptCache(cache_db_path) if cache_db_path is not None else None
        self.price_table = price_table or {}
        self.async_transport = async_transport
        self._spent_usd = 0.0
        self._budget_lock = threading.Lock()

    def request_cache_key(self, req: RouterRequest) -> str:
        return canonical_hash({
            "router": ROUTER_VERSION,
            "transport": self.transport,
            "model": self.model,
            "temperature": self.temperature,
            "seed": self.seed,
            "max_output_tokens": self.max_output_tokens,
            "paraphrase_index": req.paraphrase_index,
            "draw_index": req.draw_index,
            "system": req.system,
            "user": req.user,
        })

    def _estimate_cost(self, in_tok: int | None, out_tok: int | None) -> float | None:
        if self.transport == "fake":
            return 0.0
        spec = self.price_table.get(self.model)
        if not spec or in_tok is None or out_tok is None:
            return None
        return (in_tok * float(spec["input_per_mtok"]) + out_tok * float(spec["output_per_mtok"])) / 1e6

    async def _call_provider(
        self,
        client: httpx.AsyncClient | None,
        req: RouterRequest,
    ) -> dict[str, Any]:
        if self.transport == "fake":
            digest = hashlib.sha256(
                f"{req.system}\0{req.user}\0{req.draw_index}\0{req.paraphrase_index}\0{self.seed}".encode()
            ).digest()
            if req.option_ids:
                choice = req.option_ids[int.from_bytes(digest[:8], "big") % len(req.option_ids)]
                # Deterministic pseudo-logprobs for offline integration & calibration tests
                raw_lp = {
                    oid: round(-0.35 if oid == choice else -1.8 - ((idx * 3 + digest[idx % 16]) % 10) * 0.25, 4)
                    for idx, oid in enumerate(req.option_ids)
                }
                vec = np.asarray([raw_lp[oid] for oid in req.option_ids], dtype=np.float64)
                probs = softmax(vec[None, :], temperature=self.temperature_scale)[0]
                conf = round(float(probs[req.option_ids.index(choice)]), 4)
                content = json.dumps(
                    {
                        "choice": choice,
                        "confidence": conf,
                        "rationale": "Deterministic offline fake router preview.",
                    },
                    ensure_ascii=False,
                )
                top_lp = [{"token": oid, "logprob": lp} for oid, lp in raw_lp.items()]
                return {
                    "choices": [{"message": {"content": content}, "logprobs": {"content": [{"token": choice, "logprob": raw_lp[choice], "top_logprobs": top_lp}]}}],
                    "usage": {"prompt_tokens": 0, "completion_tokens": 0},
                    "_provider_call": False,
                }
            content = json.dumps(
                {
                    "answer": "Deterministic offline free-text response preview.",
                    "confidence": 0.5,
                    "rationale": "Offline fake router preview.",
                },
                ensure_ascii=False,
            )
            return {
                "choices": [{"message": {"content": content}, "logprobs": None}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0},
                "_provider_call": False,
            }

        if self.async_transport is not None:
            payload: dict[str, Any] = {
                "model": self.model.split("/", 1)[-1] if "/" in self.model else self.model,
                "messages": [
                    {"role": "system", "content": req.system},
                    {"role": "user", "content": req.user},
                ],
                "temperature": self.temperature,
                "max_tokens": self.max_output_tokens,
                "response_format": {"type": "json_object"},
                "logprobs": True,
                "top_logprobs": 5,
            }
            if self.seed is not None:
                payload["seed"] = self.seed + req.draw_index
            out = await self.async_transport(payload)
            out.setdefault("_provider_call", True)
            return out

        provider, model_name, api_key, base_url = resolve_provider_endpoint(self.model)
        assert client is not None

        if provider == "anthropic":
            url = f"{base_url}/messages"
            headers = {
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            }
            anthropic_payload: dict[str, Any] = {
                "model": model_name,
                "max_tokens": self.max_output_tokens,
                "system": f"{req.system}\n\nReturn ONLY a valid JSON object.",
                "messages": [{"role": "user", "content": req.user}],
                "temperature": self.temperature,
            }
            transient_attempts = 0
            while True:
                resp = await client.post(url, headers=headers, json=anthropic_payload)
                if resp.status_code in _RETRYABLE_STATUS_CODES and transient_attempts < 2:
                    delay = _retry_delay_seconds(resp, transient_attempts)
                    transient_attempts += 1
                    logger.warning(
                        "LLM API transient HTTP %s from %s/%s; retrying in %.1fs (attempt %d/2)",
                        resp.status_code,
                        provider,
                        model_name,
                        delay,
                        transient_attempts,
                    )
                    await asyncio.sleep(delay)
                    continue
                if resp.status_code >= 400:
                    detail = _extract_http_error_detail(resp)
                    logger.warning(
                        "LLM API error (HTTP %s) from %s/%s: %s",
                        resp.status_code,
                        provider,
                        model_name,
                        detail,
                    )
                    raise RuntimeError(f"LLM API error (HTTP {resp.status_code}) from {provider}/{model_name}: {detail}")
                break
            body = resp.json()
            blocks = body.get("content") or []
            text = "\n".join(
                str(b.get("text", ""))
                for b in blocks
                if isinstance(b, dict) and b.get("type") == "text"
            ).strip()
            usage = body.get("usage") or {}
            return {
                "choices": [{"message": {"content": text}, "logprobs": None}],
                "usage": {
                    "prompt_tokens": usage.get("input_tokens"),
                    "completion_tokens": usage.get("output_tokens"),
                },
                "_provider_call": True,
            }

        is_reasoning = _is_reasoning_model(model_name)
        payload = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": req.system},
                {"role": "user", "content": req.user},
            ],
            "response_format": {"type": "json_object"},
        }
        if is_reasoning:
            payload["max_completion_tokens"] = self.max_output_tokens
        else:
            payload["temperature"] = self.temperature
            payload["max_tokens"] = self.max_output_tokens
        if provider in ("openai", "vllm") and not is_reasoning:
            payload["logprobs"] = True
            payload["top_logprobs"] = 5
        if self.seed is not None and provider in ("openai", "vllm", "ollama"):
            payload["seed"] = self.seed + req.draw_index

        url = f"{base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        transient_attempts = 0
        param_retried = False
        while True:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code in _RETRYABLE_STATUS_CODES and transient_attempts < 2:
                delay = _retry_delay_seconds(resp, transient_attempts)
                transient_attempts += 1
                logger.warning(
                    "LLM API transient HTTP %s from %s/%s; retrying in %.1fs (attempt %d/2)",
                    resp.status_code,
                    provider,
                    model_name,
                    delay,
                    transient_attempts,
                )
                await asyncio.sleep(delay)
                continue
            if resp.status_code == 400 and not param_retried:
                detail = _extract_http_error_detail(resp)
                detail_low = detail.lower()
                stripped: list[str] = []
                if "logprobs" in detail_low or "top_logprobs" in detail_low:
                    for key in ("logprobs", "top_logprobs"):
                        if key in payload:
                            payload.pop(key)
                            stripped.append(key)
                if "seed" in detail_low and "seed" in payload:
                    payload.pop("seed")
                    stripped.append("seed")
                if "temperature" in detail_low and "temperature" in payload:
                    payload.pop("temperature")
                    stripped.append("temperature")
                if "response_format" in detail_low and "response_format" in payload:
                    payload.pop("response_format")
                    stripped.append("response_format")
                if "max_completion_tokens" in detail_low and "max_tokens" in payload:
                    payload["max_completion_tokens"] = payload.pop("max_tokens")
                    stripped.append("max_tokens->max_completion_tokens")
                if stripped:
                    param_retried = True
                    logger.warning(
                        "LLM API HTTP 400 from %s/%s (%s); retrying once adjusting %s",
                        provider,
                        model_name,
                        detail,
                        ", ".join(stripped),
                    )
                    continue
                logger.warning("LLM API error (HTTP 400) from %s/%s: %s", provider, model_name, detail)
                raise RuntimeError(f"LLM API error (HTTP 400) from {provider}/{model_name}: {detail}")
            if resp.status_code >= 400:
                detail = _extract_http_error_detail(resp)
                logger.warning("LLM API error (HTTP %s) from %s/%s: %s", resp.status_code, provider, model_name, detail)
                raise RuntimeError(f"LLM API error (HTTP {resp.status_code}) from {provider}/{model_name}: {detail}")
            break
        data = resp.json()
        data.setdefault("_provider_call", True)
        return data

    async def execute_batch_async(self, requests: list[RouterRequest]) -> list[RouterResponse]:
        if not requests:
            return []
        sem = asyncio.Semaphore(self.max_concurrency)
        need_http = self.transport == "live" and self.async_transport is None

        async def _run_one(client: httpx.AsyncClient | None, req: RouterRequest) -> RouterResponse:
            ck = self.request_cache_key(req)
            if self.cache is not None:
                hit = self.cache.get(ck)
                if hit is not None:
                    frame, err = _parse_behavior_frame(
                        hit.get("text"),
                        req.option_ids,
                        hit.get("logprobs"),
                        temperature_scale=self.temperature_scale,
                        paraphrase_index=req.paraphrase_index,
                        draw_index=req.draw_index,
                    )
                    if frame is not None and err is None and (not req.option_ids or frame.choice in req.option_ids):
                        return RouterResponse(
                            key=req.key,
                            ok=True,
                            raw_text=hit.get("text"),
                            frame=frame,
                            provider_call=False,
                            latency_ms=hit.get("latency_ms"),
                            input_tokens=hit.get("input_tokens"),
                            output_tokens=hit.get("output_tokens"),
                            cost_usd=0.0,
                            from_cache=True,
                        )

            with self._budget_lock:
                if self.max_cost_usd is not None and self._spent_usd >= self.max_cost_usd:
                    return RouterResponse(
                        key=req.key,
                        ok=False,
                        raw_text=None,
                        frame=None,
                        provider_call=False,
                        error="Router max_cost_usd budget limit reached.",
                        error_kind="budget",
                    )

            async with sem:
                started = time.perf_counter()
                try:
                    raw = await self._call_provider(client, req)
                except Exception as exc:  # noqa: BLE001
                    err_msg = redact(f"{type(exc).__name__}: {exc}", max_length=400)
                    logger.warning("NativeAsyncRouter request %s failed (%s): %s", req.key, self.model, err_msg)
                    return RouterResponse(
                        key=req.key,
                        ok=False,
                        raw_text=None,
                        frame=None,
                        provider_call=self.transport == "live",
                        latency_ms=round((time.perf_counter() - started) * 1000.0, 3),
                        error=err_msg,
                        error_kind="backend",
                    )

            latency = round((time.perf_counter() - started) * 1000.0, 3)
            choice0 = (raw.get("choices") or [{}])[0]
            msg = choice0.get("message") or {}
            text = msg.get("content")
            lp_payload = choice0.get("logprobs")
            usage = raw.get("usage") or {}
            in_tok = usage.get("prompt_tokens")
            out_tok = usage.get("completion_tokens")
            cost_usd = raw.get("cost_usd")
            if cost_usd is None:
                cost_usd = self._estimate_cost(in_tok, out_tok)
            if isinstance(cost_usd, (int, float)):
                with self._budget_lock:
                    self._spent_usd += float(cost_usd)

            frame, parse_err = _parse_behavior_frame(
                text,
                req.option_ids,
                lp_payload,
                temperature_scale=self.temperature_scale,
                paraphrase_index=req.paraphrase_index,
                draw_index=req.draw_index,
            )
            if frame is None:
                logger.warning("NativeAsyncRouter request %s parse failed (%s): %s", req.key, self.model, parse_err)
                return RouterResponse(
                    key=req.key,
                    ok=False,
                    raw_text=text,
                    frame=None,
                    provider_call=bool(raw.get("_provider_call", True)),
                    latency_ms=latency,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_usd=cost_usd,
                    error=parse_err,
                    error_kind="invalid_output",
                )

            if self.cache is not None and (not req.option_ids or frame.choice in req.option_ids):
                self.cache.put(
                    ck,
                    {
                        "text": text,
                        "logprobs": lp_payload,
                        "latency_ms": latency,
                        "input_tokens": in_tok,
                        "output_tokens": out_tok,
                    },
                )
            return RouterResponse(
                key=req.key,
                ok=True,
                raw_text=text,
                frame=frame,
                provider_call=bool(raw.get("_provider_call", True)),
                latency_ms=latency,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cost_usd=cost_usd,
            )

        if need_http:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                return list(await asyncio.gather(*(_run_one(client, r) for r in requests)))
        return list(await asyncio.gather(*(_run_one(None, r) for r in requests)))

    def execute_batch(self, requests: list[RouterRequest]) -> list[RouterResponse]:
        """Synchronously execute an async batch safely regardless of existing running event loop."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.execute_batch_async(requests))
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(lambda: asyncio.run(self.execute_batch_async(requests))).result()


class NativeRouterBackend:
    """Drop-in replacement backend for `national.runner.execute` without external MatrAIx subprocesses."""

    name = "native_async"
    label = "Native async LLM router with connection pooling, SQLite cache, and logprob capture."

    def __init__(
        self,
        definition,
        run_dir: Path | None = None,
        prices: dict | None = None,
        *,
        async_transport: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
        temperature_scale: float = 1.0,
    ):
        self.definition = definition
        m = definition.model
        ex = definition.execution
        cache_path = (run_dir / "router_cache.sqlite3") if run_dir is not None else None
        self.router = NativeAsyncRouter(
            model=m.model or "openai/gpt-4o-mini",
            transport=m.transport,
            temperature=m.temperature,
            seed=m.seed,
            max_output_tokens=m.max_output_tokens,
            max_cost_usd=ex.max_cost_usd,
            temperature_scale=temperature_scale,
            cache_db_path=cache_path,
            price_table=prices,
            async_transport=async_transport,
        )

    def run(self, requests: list[Any]) -> list[Any]:
        from societytwin.national.runner import CallResult

        option_ids = [o.id for o in self.definition.task.options]
        r_reqs = [
            RouterRequest(
                key=r.key,
                system=r.system,
                user=r.user,
                option_ids=option_ids,
                paraphrase_index=getattr(r, "paraphrase_index", 0),
                draw_index=max(0, int(getattr(r, "sample_index", 1)) - 1),
            )
            for r in requests
        ]
        resps = self.router.execute_batch(r_reqs)
        out: list[CallResult] = []
        for resp in resps:
            out.append(
                CallResult(
                    text=resp.raw_text,
                    provider_call=resp.provider_call,
                    latency_ms=resp.latency_ms,
                    input_tokens=resp.input_tokens,
                    output_tokens=resp.output_tokens,
                    cost_usd=resp.cost_usd,
                    error=resp.error,
                    error_kind=resp.error_kind,
                    from_cache=resp.from_cache,
                    attempted=resp.error_kind != "budget",
                )
            )
        return out
