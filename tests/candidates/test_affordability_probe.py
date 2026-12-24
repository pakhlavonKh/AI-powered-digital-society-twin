import pytest

from scripts import run_affordability_probe as probe


def test_matched_candidates():
    high, low = probe.candidates()
    assert high.candidate_id != low.candidate_id
    assert high.behavior.financial_response_sensitivity == 1
    assert low.behavior.financial_response_sensitivity == 0
    omit = {"candidate_id": True, "behavior": {"financial_response_sensitivity"}}
    assert high.model_dump(exclude=omit) == low.model_dump(exclude=omit)


@pytest.mark.parametrize("a,b,expected", [
    ("university_b", "indifferent", True),
    ("university_b", "university_b", False),
    ("indifferent", "university_b", False),
    ("university_b", "university_a", False),
])
def test_contrast(a, b, expected):
    choices = {"c17": a, "c42": b}
    assert probe.evaluate(choices, live=True)["behavioural_match"] is expected
    assert probe.evaluate(choices, live=False)["behavioural_match"] is None


def test_missing_outcome():
    with pytest.raises(ValueError):
        probe.evaluate({"c42": "indifferent"}, live=True)


def test_live_job_contract_without_inference(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "dummy-credential")
    monkeypatch.setenv("SOCIETYTWIN_ENABLE_LIVE_EXECUTION", "1")
    runtime = probe.matraix_runtime.MatraixRuntime
    schema = tmp_path / "persona/schema"
    schema.mkdir(parents=True)
    probe.save(schema / "dimensions.json", {
        "schemaVersion": "1.0", "dimensions": [{"id": "age_bracket", "values": ["18-24"]}]
    })
    monkeypatch.setattr(runtime, "matraix_root", lambda self: (tmp_path, "fixture"))
    monkeypatch.setattr(runtime, "national_status", lambda self: {"available": True})
    monkeypatch.setattr(probe, "revision", lambda root: "test")

    class StopBeforeLaunch(Exception):
        pass

    def inspect(self, script, args, log_path, *, live, credentials):
        job = probe.read(probe.Path(args[0]))
        assert live and job["transport"] == "live"
        assert job["max_calls"] == len(job["trials"]) == 2
        assert job["model"] == probe.MODEL
        assert "dummy-credential" not in str(job)
        raise StopBeforeLaunch

    monkeypatch.setattr(runtime, "run_script", inspect)
    with pytest.raises(StopBeforeLaunch):
        probe.run(tmp_path / "prepared", live=True)
