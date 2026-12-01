"""API v2 & SQLite Migration 5 tests for Candidate Population v2 staged pipeline."""

from __future__ import annotations

import json
import sys
import types

from tests.conftest import REPO, make_client


def test_candidates_v2_fails_closed_when_evidence_missing(national_client):
    c = national_client

    status = c.get("/api/v2/candidates-v2/status")
    assert status.status_code == 200, status.text
    st = status.json()
    assert st["available"] is False
    assert len(st["reasons"]) >= 1

    run_resp = c.post("/api/v2/candidates-v2/runs", json={"size": 25, "seed": 42})
    assert run_resp.status_code == 503, run_resp.text
    assert run_resp.json()["error"]["code"] == "candidate_v2_evidence_unavailable"


def test_candidates_v2_staged_pipeline_method_a_b_and_persistence(make_settings, tmp_path):
    settings = make_settings(
        repo_root=REPO,
        university_db_path=REPO / "data" / "processed" / "university" / "university.sqlite3",
        state_dir=tmp_path / "state",
    )
    with make_client(settings) as client:
        st_resp = client.get("/api/v2/candidates-v2/status")
        assert st_resp.status_code == 200, st_resp.text
        st = st_resp.json()
        assert st["available"] is True
        assert st["default_snapshot_id"] is not None
        assert any(f["verified"] for f in st["evidence_files"])

        run_resp = client.post(
            "/api/v2/candidates-v2/runs",
            json={
                "size": 30,
                "seed": 42,
                "origin_scope": ["06"],
                "academic_preset": "correlated",
                "economic_preset": "reference",
                "intelligence_preset": "reference",
                "method_a_preset": "stabilized",
                "scenario_preset": "tuition_increase",
                "run_method_b": True,
                "method_b_mode": "offline",
                "method_b_count": 5,
                "method_b_shortlist_size": 20,
            },
        )
        assert run_resp.status_code == 201, run_resp.text
        run = run_resp.json()
        assert run["size"] == 30
        assert run["seed"] == 42
        assert run["manifest"]["evidence_verified"] is True
        assert run["summary"]["cohort"]["distinct_provinces"] == 1
        assert run["summary"]["cohort"]["top_provinces"][0]["province_code"] == "06"
        assert run["summary"]["method_a"]["program_count"] == 1814
        assert run["summary"]["method_a"]["generated"] > 0
        assert run["summary"]["baseline_comparison"] is not None
        assert run["summary"]["method_b"]["transport"] == "offline_stub"
        assert run["summary"]["method_b"]["actual_model_calls"] == 0
        assert run["summary"]["compatibility"]["approved_count"] == 0
        assert "unknown diploma eligibility" in run["summary"]["compatibility"]["critical_reason_counts"]

        cands_resp = client.get(f"/api/v2/candidates-v2/runs/{run['run_id']}/candidates?has_method_b=true")
        assert cands_resp.status_code == 200, cands_resp.text
        cands_page = cands_resp.json()
        assert cands_page["total"] == 5
        assert len(cands_page["items"]) == 5
        assert cands_page["items"][0]["method_b"] is not None

        empty_404 = client.get("/api/v2/candidates-v2/runs/cv2-missing")
        assert empty_404.status_code == 404

    # Migration 5 persistence across app restart
    with make_client(settings) as restarted:
        listed = restarted.get("/api/v2/candidates-v2/runs").json()
        assert any(item["run_id"] == run["run_id"] for item in listed["items"])
        fetched = restarted.get(f"/api/v2/candidates-v2/runs/{run['run_id']}")
        assert fetched.status_code == 200
        assert fetched.json()["cohort_id"] == run["cohort_id"]


def test_candidates_v2_method_b_llm_fail_closed_and_mocked_execution(make_settings, tmp_path, monkeypatch):
    base_settings = make_settings(
        repo_root=REPO,
        university_db_path=REPO / "data" / "processed" / "university" / "university.sqlite3",
        state_dir=tmp_path / "state",
    )
    with make_client(base_settings) as client:
        fail_resp = client.post(
            "/api/v2/candidates-v2/runs",
            json={
                "size": 20,
                "seed": 42,
                "run_method_b": True,
                "method_b_mode": "llm",
                "method_b_count": 3,
                "method_b_shortlist_size": 15,
            },
        )
        assert fail_resp.status_code == 503
        assert fail_resp.json()["error"]["code"] == "candidate_v2_llm_unavailable"

    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    llm_calls = {"count": 0}

    class _FakeMsg:
        def __init__(self, content: str):
            self.content = content

    class _FakeChoice:
        def __init__(self, content: str):
            self.message = _FakeMsg(content)

    class _FakeUsage:
        prompt_tokens = 250
        completion_tokens = 60

    class _FakeResp:
        def __init__(self, content: str):
            self.choices = [_FakeChoice(content)]
            self.usage = _FakeUsage()

    class _FakeCompletions:
        def create(self, *, model, messages, **kwargs):
            llm_calls["count"] += 1
            payload = json.loads(messages[1]["content"])
            cid = payload["persona"]["candidate"]["candidate_id"]
            alts = payload["alternatives"]
            choices = [
                {"program_code": a["program"]["program_code"], "position": idx + 1}
                for idx, a in enumerate(alts[:3])
            ]
            return _FakeResp(
                json.dumps(
                    {
                        "candidate_id": cid,
                        "status": "generated" if choices else "submitted_empty",
                        "choices": choices,
                    }
                )
            )

    class _FakeChat:
        def __init__(self):
            self.completions = _FakeCompletions()

    class _FakeOpenAI:
        def __init__(self, api_key=None, base_url=None):
            self.chat = _FakeChat()

    fake_openai = types.ModuleType("openai")
    fake_openai.OpenAI = _FakeOpenAI  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "openai", fake_openai)

    live_settings = make_settings(
        repo_root=REPO,
        university_db_path=REPO / "data" / "processed" / "university" / "university.sqlite3",
        state_dir=tmp_path / "state2",
        live_execution_enabled=True,
    )
    with make_client(live_settings) as client:
        st = client.get("/api/v2/candidates-v2/status").json()
        assert st["method_b_llm"]["available"] is True

        resp = client.post(
            "/api/v2/candidates-v2/runs",
            json={
                "size": 20,
                "seed": 42,
                "run_method_b": True,
                "method_b_mode": "llm",
                "method_b_model": "openai/gpt-4o-mini",
                "method_b_count": 3,
                "method_b_shortlist_size": 15,
            },
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        mb = data["summary"]["method_b"]
        assert mb["transport"] == "live_llm_api"
        assert mb["model"] == "openai/gpt-4o-mini"
        assert mb["completed"] == 3
        assert llm_calls["count"] == mb["actual_model_calls"]
