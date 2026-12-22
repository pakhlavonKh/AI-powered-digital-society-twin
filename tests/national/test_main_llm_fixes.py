"""End-to-end regression tests for main-path LLM execution across OpenAI, Gemini, Anthropic, and local endpoints."""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from scenarios.summary import generate_result_text_summary
from societytwin.agents.router import NativeAsyncRouter, RouterRequest, resolve_provider_endpoint
from societytwin.config import load_settings
from societytwin.experiments.multi_model_lab import build_lab_agents
from societytwin.national.candidates_v2_service import _run_method_b_live_llm
from societytwin.national.experiments import example_fare_definition
from societytwin.national.runner import credentials_for
from tests.conftest import make_client


class _MockProviderServer:
    def __init__(self):
        self.requests: list[tuple[str, dict, dict]] = []
        self.fail_mode: dict[str, tuple[int, dict]] = {}
        self.invalid_choice_once: bool = False
        self.retry_429_once: bool = False
        self._429_sent: bool = False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def _send(self, code: int, payload: dict, extra_headers: dict[str, str] | None = None):
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                if extra_headers:
                    for k, v in extra_headers.items():
                        self.send_header(k, v)
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode("utf-8"))

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                hdrs = {k.lower(): v for k, v in self.headers.items()}
                outer.requests.append((self.path, hdrs, body))

                if self.path in outer.fail_mode:
                    code, err_payload = outer.fail_mode[self.path]
                    self._send(code, err_payload)
                    return

                if outer.retry_429_once and not outer._429_sent:
                    outer._429_sent = True
                    self._send(429, {"error": {"message": "Rate limit hit"}}, {"Retry-After": "0.1"})
                    return

                # Gemini OpenAI-compat endpoint strictly rejects logprobs/top_logprobs.
                if self.path.startswith("/gemini/") and ("logprobs" in body or "top_logprobs" in body):
                    self._send(
                        400,
                        {"error": {"code": 400, "message": "Unknown name 'logprobs'", "status": "INVALID_ARGUMENT"}},
                    )
                    return

                # Generic OpenAI-compat endpoint that rejects logprobs once to test 400 retry fallback.
                if self.path.startswith("/strip-logprobs/") and ("logprobs" in body or "top_logprobs" in body):
                    self._send(
                        400,
                        {"error": {"message": "Unsupported parameter: 'logprobs' is not supported for this model."}},
                    )
                    return

                sys_prompt = ""
                if self.path.startswith("/anthropic/"):
                    sys_prompt = str(body.get("system") or "")
                    user_prompt = str((body.get("messages") or [{}])[0].get("content") or "")
                else:
                    msgs = body.get("messages") or []
                    sys_prompt = str(msgs[0].get("content") if msgs else "")
                    user_prompt = str(msgs[-1].get("content") if msgs else "")

                if "ScenarioConfig" in sys_prompt:
                    content = json.dumps({
                        "scenario_id": "llm_ankara_transit",
                        "version": "1.0.0",
                        "name": "Ankara Transit Fare Shift",
                        "description": "Hypothetical fare policy scenario compiled by mock LLM.",
                        "location": {"province_code": "06", "province_name": "Ankara"},
                        "metadata": {"hypothetical": True, "source_note": "Mock LLM"},
                        "policy": {
                            "category": "transportation",
                            "type": "fare_increase",
                            "parameters": {
                                "baseline_fare": 20.0,
                                "new_fare": 30.0,
                                "increase_percentage": 50.0,
                                "currency": "TL",
                                "policy_summary": "Fare rises from 20 TL to 30 TL.",
                            },
                        },
                        "target_population": {"minimum_age": 18, "adult_only": True, "province_codes": ["06"]},
                        "questions": [
                            {
                                "id": "q_mode",
                                "text": "How would you adjust your travel?",
                                "type": "single_choice",
                                "options": [
                                    {"id": "keep_transit", "label": "Continue using transit"},
                                    {"id": "walk_more", "label": "Walk or cycle more"},
                                ],
                                "ask_rationale": True,
                            }
                        ],
                    })
                elif "executive policy advisor" in sys_prompt.lower():
                    content = json.dumps({
                        "headline": "Mock LLM Executive Summary Headline",
                        "key_findings": ["Finding 1 from LLM", "Finding 2 from LLM", "Finding 3 from LLM"],
                        "summary_markdown": "# Executive Policy Result Summary\n\nGenerated by mock LLM.",
                        "representative_quotes": [],
                    })
                elif "EXACTLY 3 top-level keys" in sys_prompt:
                    m_cand = re.search(r"candidate_id' \(must equal '([^']+)'\)", sys_prompt)
                    cand_id = m_cand.group(1) if m_cand else "c1"
                    user_json = json.loads(user_prompt)
                    alts = user_json.get("alternatives") or []
                    choices = [
                        {"program_code": a["program"]["program_code"], "position": i + 1}
                        for i, a in enumerate(alts[:2])
                    ]
                    content = json.dumps({
                        "candidate_id": cand_id,
                        "status": "generated" if choices else "no_feasible_alternatives",
                        "choices": choices,
                    })
                elif outer.invalid_choice_once:
                    outer.invalid_choice_once = False
                    content = json.dumps({
                        "choice": "not_a_real_option",
                        "confidence": 0.5,
                        "rationale": "Bad option id.",
                    })
                elif '"answer": "<your open-ended textual answer>"' in user_prompt:
                    content = json.dumps({
                        "response": "I would combine metro trips with walking to save money.",
                        "confidence": 0.72,
                        "rationale": "Budget trade-off under higher fare.",
                    })
                else:
                    # Extract first allowed option id from user prompt Options list
                    m = re.search(r"^- ([a-z][a-z0-9_]*):", user_prompt, re.MULTILINE)
                    choice = m.group(1) if m else "continue"
                    content = json.dumps({
                        "choice": choice,
                        "confidence": 0.85,
                        "rationale": "Generated by mock live LLM provider.",
                    })

                if self.path.startswith("/anthropic/"):
                    self._send(200, {
                        "id": "msg_mock",
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "text", "text": content}],
                        "usage": {"input_tokens": 25, "output_tokens": 18},
                    })
                else:
                    self._send(200, {
                        "id": "chatcmpl-mock",
                        "object": "chat.completion",
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": content},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {"prompt_tokens": 20, "completion_tokens": 15, "total_tokens": 35},
                    })

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"


@pytest.fixture
def mock_llm():
    srv = _MockProviderServer().start()
    yield srv
    srv.stop()


def test_load_settings_auto_enables_unpriced_live_and_local_llm(monkeypatch, tmp_path):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("SOCIETYTWIN_DISABLE_DOTENV", "1")
    monkeypatch.setenv("SOCIETYTWIN_REPO_ROOT", str(Path(__file__).resolve().parents[2]))
    monkeypatch.setenv("SOCIETYTWIN_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("SOCIETYTWIN_ALLOW_UNPRICED_LIVE", raising=False)
    monkeypatch.delenv("SOCIETYTWIN_MAX_COST_USD", raising=False)

    monkeypatch.setenv("GEMINI_API_KEY", "dummy-gem-key")
    s = load_settings()
    assert s.live_execution_enabled is True
    assert s.allow_unpriced_live_runs is True

    monkeypatch.setenv("SOCIETYTWIN_ALLOW_UNPRICED_LIVE", "0")
    assert load_settings().allow_unpriced_live_runs is False

    monkeypatch.delenv("SOCIETYTWIN_ALLOW_UNPRICED_LIVE", raising=False)
    monkeypatch.setenv("SOCIETYTWIN_MAX_COST_USD", "2.5")
    s_cap = load_settings()
    assert s_cap.max_cost_usd_per_run == 2.5

    # Local LLM endpoint also enables live mode without a cloud key.
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1")
    s_local = load_settings()
    assert s_local.live_execution_enabled is True
    assert s_local.allow_unpriced_live_runs is True


def test_resolve_provider_endpoint_supports_google_and_anthropic(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "gem-dummy")
    monkeypatch.setenv("GEMINI_API_BASE", "http://127.0.0.1:9999/gemini/")
    p, m, k, b = resolve_provider_endpoint("google/gemini-3.5-flash-lite")
    assert (p, m, k, b) == ("gemini", "gemini-3.5-flash-lite", "gem-dummy", "http://127.0.0.1:9999/gemini")

    monkeypatch.setenv("ANTHROPIC_API_KEY", "ant-dummy")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:9999/anthropic/")
    p2, m2, k2, b2 = resolve_provider_endpoint("anthropic/claude-sonnet-4-5")
    assert (p2, m2, k2, b2) == ("anthropic", "claude-sonnet-4-5", "ant-dummy", "http://127.0.0.1:9999/anthropic")

    # credentials_for returns empty dict when key missing even if base URL is set.
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:9999/openai/v1")
    assert credentials_for("openai/gpt-4o-mini") == {}


def _create_adult_cohort(client, population_id: str) -> str:
    r = client.post(
        "/api/v2/cohorts",
        json={"name": "Ankara Adults", "population_id": population_id, "filters": {"adult_only": True}},
    )
    assert r.status_code == 201, r.text
    return r.json()["cohort_id"]


def test_native_async_live_e2e_openai_gemini_anthropic(national_settings, monkeypatch, mock_llm):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-dummy")
    monkeypatch.setenv("OPENAI_BASE_URL", f"{mock_llm.base}/openai/v1")
    monkeypatch.setenv("GEMINI_API_KEY", "gem-dummy")
    monkeypatch.setenv("GEMINI_API_BASE", f"{mock_llm.base}/gemini/openai")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ant-dummy")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"{mock_llm.base}/anthropic/v1")
    monkeypatch.setenv("SOCIETYTWIN_ALLOW_LLM_SUMMARY", "1")

    live_settings = national_settings.with_overrides(
        live_execution_enabled=True,
        allow_unpriced_live_runs=True,
    )
    with make_client(live_settings) as c:
        assert c.post("/api/v2/controls/build").status_code == 200
        pop = c.post("/api/v2/populations", json={"synthetic_size": 300, "seed": 42}).json()["population"]
        cid = _create_adult_cohort(c, pop["population_id"])

        caps = c.get("/api/v2/capabilities").json()
        assert caps["backends"]["native_async_live"]["available"] is True

        for model_name, expected_prefix in [
            ("openai/gpt-4o-mini", "/openai/v1/chat/completions"),
            ("gemini/gemini-3.5-flash-lite", "/gemini/openai/chat/completions"),
            ("anthropic/claude-sonnet-4-5", "/anthropic/v1/messages"),
        ]:
            mock_llm.requests.clear()
            d = example_fare_definition(cid)
            d["environment"]["province_code"] = None
            d["cohort"]["sample_size"] = 2
            d["execution"]["max_calls"] = 4
            d["model"] = {
                "backend": "native_async",
                "transport": "live",
                "model": model_name,
                "temperature": 0.0,
                "seed": 42,
                "max_output_tokens": 256,
                "paraphrase_variants": 1,
            }
            exp = c.post("/api/v2/experiments", json=d)
            assert exp.status_code == 201, exp.text
            exp_id = exp.json()["experiment_id"]

            plan = c.post(f"/api/v2/experiments/{exp_id}/plan")
            assert plan.status_code == 201, plan.text
            plan_data = plan.json()
            assert plan_data["executable"] is True, plan_data["blockers"]

            run_resp = c.post(
                f"/api/v2/experiments/{exp_id}/runs",
                json={
                    "plan_hash": plan_data["plan_hash"],
                    "idempotency_key": f"live-{re.sub(r'[^A-Za-z0-9_-]', '-', model_name)}",
                    "confirm": True,
                },
            )
            assert run_resp.status_code == 202, run_resp.text
            run = run_resp.json()["run"]
            assert run["state"] == "completed", run
            assert run["valid_responses"] == 2
            assert run["provider_calls"] == 2

            resps = c.get(f"/api/v2/runs/{run['run_id']}/responses").json()
            assert resps["total"] == 2
            assert all(r["status"] == "ok" for r in resps["items"])

            agg = c.get(f"/api/v2/runs/{run['run_id']}/aggregate", params={"min_group": 1}).json()
            assert agg["overall"]["responses"] == 2

            summary = c.get(f"/api/v2/runs/{run['run_id']}/text-summary").json()
            assert summary["generated_by"] == "llm", summary
            assert summary["headline"] == "Mock LLM Executive Summary Headline"

            paths = [p for p, _, _ in mock_llm.requests]
            assert any(p == expected_prefix for p in paths), paths
            if model_name.startswith("gemini/"):
                gem_bodies = [b for p, _, b in mock_llm.requests if p == expected_prefix]
                assert all("logprobs" not in b and "top_logprobs" not in b for b in gem_bodies)

        # Free-text task reading payload["response"]
        ft = example_fare_definition(cid)
        ft["environment"]["province_code"] = None
        ft["cohort"]["sample_size"] = 2
        ft["execution"]["max_calls"] = 2
        ft["task"] = {
            "instruction": "Share your open-ended opinion on the fare change.",
            "response_type": "free_text",
            "options": [],
            "allow_other_text": False,
            "ask_rationale": True,
            "adult_only": True,
        }
        ft["model"] = {
            "backend": "native_async",
            "transport": "live",
            "model": "openai/gpt-4o-mini",
            "temperature": 0.0,
            "seed": 42,
            "max_output_tokens": 256,
        }
        ft_exp = c.post("/api/v2/experiments", json=ft).json()
        ft_plan = c.post(f"/api/v2/experiments/{ft_exp['experiment_id']}/plan").json()
        ft_run = c.post(
            f"/api/v2/experiments/{ft_exp['experiment_id']}/runs",
            json={"plan_hash": ft_plan["plan_hash"], "idempotency_key": "live-ft-1", "confirm": True},
        ).json()["run"]
        assert ft_run["state"] == "completed" and ft_run["valid_responses"] == 2
        ft_resps = c.get(f"/api/v2/runs/{ft_run['run_id']}/responses").json()["items"]
        assert all("walking" in (r.get("choice") or "").lower() for r in ft_resps)


def test_router_strips_logprobs_on_400_retries_429_and_surfaces_error_detail(monkeypatch, mock_llm, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-dummy")
    monkeypatch.setenv("OPENAI_BASE_URL", f"{mock_llm.base}/strip-logprobs/v1")

    router = NativeAsyncRouter(model="openai/gpt-4o-mini", transport="live", cache_db_path=tmp_path / "cache.sqlite3")
    mock_llm.retry_429_once = True
    resps = router.execute_batch([RouterRequest(key="k1", system="sys", user="- continue: ok", option_ids=["continue", "stop"])])
    assert resps[0].ok is True
    assert resps[0].frame is not None and resps[0].frame.choice == "continue"

    # Error detail from HTTP 400/401 is preserved and NOT replaced by hardcoded 401 text in summary.
    mock_llm.fail_mode["/strip-logprobs/v1/chat/completions"] = (
        400,
        {"error": {"message": "Custom quota exceeded detail"}},
    )
    err_resps = router.execute_batch([RouterRequest(key="k2", system="sys2", user="usr2", option_ids=["continue", "stop"])])
    assert err_resps[0].ok is False
    assert "HTTP 400" in (err_resps[0].error or "")
    assert "Custom quota exceeded detail" in (err_resps[0].error or "")

    summary = generate_result_text_summary(
        {"title": "Err Test", "model": {"backend": "native_async", "transport": "live", "model": "openai/gpt-4o-mini"}, "task": {"response_type": "single_choice", "options": [{"id": "continue", "label": "Continue"}]}},
        [{"status": "backend_error", "error": err_resps[0].error}],
        allow_llm=True,
    )
    assert "Custom quota exceeded detail" in summary["key_findings"][2]
    assert "HTTP 401" not in summary["key_findings"][2]


def test_router_does_not_cache_invalid_option_choice(monkeypatch, mock_llm, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-dummy")
    monkeypatch.setenv("OPENAI_BASE_URL", f"{mock_llm.base}/openai/v1")
    cache_path = tmp_path / "router_cache.sqlite3"
    router = NativeAsyncRouter(model="openai/gpt-4o-mini", transport="live", cache_db_path=cache_path)

    mock_llm.invalid_choice_once = True
    req = RouterRequest(key="k1", system="sys", user="- continue: ok", option_ids=["continue", "stop"])
    first = router.execute_batch([req])[0]
    assert first.frame is not None and first.frame.choice == "not_a_real_option"

    second = router.execute_batch([req])[0]
    assert second.from_cache is False
    assert second.frame is not None and second.frame.choice == "continue"


def test_scenario_from_prompt_uses_live_llm_for_openai_and_gemini(national_settings, monkeypatch, mock_llm):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-dummy")
    monkeypatch.setenv("OPENAI_BASE_URL", f"{mock_llm.base}/openai/v1")
    monkeypatch.setenv("GEMINI_API_KEY", "gem-dummy")
    monkeypatch.setenv("GEMINI_API_BASE", f"{mock_llm.base}/gemini/openai")

    live_settings = national_settings.with_overrides(live_execution_enabled=True, allow_unpriced_live_runs=True)
    with make_client(live_settings) as c:
        for model in ("openai/gpt-4o-mini", "gemini/gemini-3.5-flash-lite"):
            r = c.post(
                "/api/v2/scenarios/from-prompt",
                json={"prompt": "Simulate Ankara transit fare rising from 20 to 30 TL", "model": model, "save": False},
            )
            assert r.status_code == 201, r.text
            details = r.json()["policy"]["parameters"]["custom_details"]
            assert details["compiler_source"] == "llm"
            assert r.json()["scenario_id"] == "llm_ankara_transit"


def test_gemini_only_candidates_v2_status_method_b_and_lab_agent(national_settings, monkeypatch, mock_llm):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "gem-dummy")
    monkeypatch.setenv("GEMINI_API_BASE", f"{mock_llm.base}/gemini/openai")

    live_settings = national_settings.with_overrides(live_execution_enabled=True, allow_unpriced_live_runs=True)
    with make_client(live_settings) as c:
        status = c.get("/api/v2/candidates-v2/status").json()
        assert status["method_b_llm"]["available"] is True

        caps = c.get("/api/v2/capabilities").json()
        assert caps["university_llm"]["available"] is True
        assert caps["backends"]["native_async_live"]["available"] is True

    agents = build_lab_agents(live_settings)
    assert agents["foundation_llm_v1"].model_name == "gemini/gemini-3.5-flash-lite"

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ant-dummy")
    agents_ant = build_lab_agents(live_settings)
    assert agents_ant["foundation_llm_v1"].model_name == "anthropic/claude-sonnet-4-5"

    # Method B live LLM helper executes through unified complete_llm_json on Anthropic too
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"{mock_llm.base}/anthropic/v1")
    mock_llm.requests.clear()
    from societytwin.candidates.contracts_v2 import (
        Academic,
        CandidateV2,
        Circumstances,
        Demographics,
        Money,
        ProgramFeature,
    )
    from societytwin.candidates.method_a_engine import Scenario

    cand = CandidateV2(
        cohort_id="coh_1",
        candidate_id="cand_1",
        demographics=Demographics(age=18, sex="female", home_province="06"),
        academic=Academic(),
        circumstances=Circumstances(),
    )
    program = {
        "feature": ProgramFeature(
            program_code="PROG_001",
            snapshot_id="snap_1",
            admission_cycle=2026,
            decision_time_provenance="mock_test",
            university_id="uni_1",
            university_name="Mock University",
            program_name="Computer Engineering",
            subject="engineering",
            campus_province="06",
            score_type="SAY",
            tuition=Money(amount=10000.0, currency="TRY", period="annual", reference_period="2026-2027"),
        ),
        "full_tuition": 20000.0,
        "university_type": "vakif",
        "restriction": {"status": "none"},
    }
    envelopes, rows, meta = _run_method_b_live_llm(
        candidates=(cand,),
        programs=[program],
        scenario=Scenario(scenario_ref="base"),
        snapshot_id="snap_1",
        shortlist_size=5,
        seed=42,
        model="anthropic/claude-sonnet-4-5",
    )
    assert len(envelopes) == 1 and len(rows) == 1
    assert rows[0]["model_called"] is True, rows[0]
    assert envelopes[0].status == "generated", envelopes[0]
    assert envelopes[0].choices[0].program_code == "PROG_001"
    assert meta["model"] == "anthropic/claude-sonnet-4-5"
    assert any(p == "/anthropic/v1/messages" for p, _, _ in mock_llm.requests)


def test_paraphrase_variants_schema_location(national_settings, population_id, national_client):
    cid = _create_adult_cohort(national_client, population_id)
    good = example_fare_definition(cid)
    good["model"]["paraphrase_variants"] = 2
    assert national_client.post("/api/v2/experiments", json=good).status_code == 201

    bad = example_fare_definition(cid)
    bad["execution"]["paraphrase_variants"] = 2
    r = national_client.post("/api/v2/experiments", json=bad)
    assert r.status_code == 422
    assert any("paraphrase_variants" in str(d.get("loc")) for d in r.json()["error"]["details"])
