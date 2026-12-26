"""Candidate projection and actual offline MatrAIx rendering contracts."""
import json
import os
from pathlib import Path

import pytest

from scripts import run_affordability_probe as probe
from societytwin.candidates.contracts_v2 import CandidateV2
from societytwin.candidates.matraix_ranked_runtime import (
    PERSONA_VERSION, invoke, overlay_manifest, persona_document,
)
from societytwin.candidates.method_b_v2 import render
from societytwin.national.matraix_projection import ProjectionError


def applicant(**kwargs):
    return CandidateV2(candidate_id="opaque-id", cohort_id="private-cohort", **kwargs)


@pytest.mark.parametrize("age,band", [(0, "Under 5"), (5, "5-12"), (17, "13-17"),
                                      (18, "18-24"), (24, "18-24"), (25, "25-34"), (85, "85+")])
def test_native_mapping(age, band):
    person = applicant(demographics=dict(age=age, educational_background="secondary_completed",
                                         applicant_status="currently_enrolled_student"))
    doc = persona_document(person)
    assert doc["version"] == PERSONA_VERSION
    assert doc["dimensions"] == dict(age_bracket=band, highest_education="Secondary", life_stage="Student")
    assert doc["metadata"]["original_values"] == person.demographics.model_dump(exclude_none=True)
    assert overlay_manifest(doc) == {"overlay_dimensions": []}


def test_unrecognized_native_enum_fails_closed():
    catalog = {"schemaVersion": "1.0", "dimensions": [{"id": "age_bracket", "values": ["13-17"]}]}
    with pytest.raises(ProjectionError, match="age_bracket"):
        persona_document(applicant(demographics={"age": 18}), catalog=catalog)


def test_no_inference_or_metadata_passthrough():
    person = applicant(demographics=dict(sex="F", home_province="35", educational_background="final_year",
                                         applicant_status="repeat"),
                       circumstances={"household_resource_category": "low"},
                       priorities={"preferred_language": "English", "interests": ["medicine"]},
                       behavior={"financial_response_sensitivity": 0, "relocation_flexibility": 0.75},
                       legacy_metadata={"gender_identity": "private"}, evidence_refs=("private",))
    doc = persona_document(person)
    dims = doc["dimensions"]
    assert all(k.startswith("dst_") for k in dims)
    assert dims["dst_financial_sensitivity"] == "0.0"
    assert dims["dst_relocation_flexibility"] == "0.75"
    assert dims["dst_home_province"] == "İzmir (35)"
    assert dims["dst_sex"] == "F" and dims["dst_applicant_status"] == "repeat"
    assert "private" not in json.dumps(doc)
    assert {row["id"] for row in overlay_manifest(doc)["overlay_dimensions"]} == set(dims)


def test_unknowns_are_absent_and_zero_false_survive():
    empty = applicant(demographics={"age_source_bin": "unknown", "sex": "  "},
                      academic={"availability": {"TYT": "unknown"}, "legacy_achievement_proxy": {"secret": 1}},
                      priorities={"preferred_language": "not_applicable"})
    assert persona_document(empty)["dimensions"] == {}
    person = applicant(academic={"diploma_eligible": False, "results": [
        {"cycle": 2026, "score_type": "SAY", "estimated_national_rank": 357,
         "estimated_rank_method": "private"}]},
        circumstances={"household_income": {"amount": 0, "currency": "TRY", "period": "monthly"}})
    dims = persona_document(person)["dimensions"]
    assert dims["dst_diploma_eligible"] == "False"
    assert json.loads(dims["dst_household_income"]) == {"amount": 0, "currency": "TRY", "period": "monthly"}
    assert json.loads(dims["dst_results"]) == [
        {"cycle": 2026, "score_type": "SAY", "estimated_national_rank": 357}]


def test_ranked_question_keeps_scenario_effects_without_repeating_profile():
    person = applicant(priorities={"weights": {"affordability": 0.4}})
    ctx = dict(candidate=person.model_dump(), decision_date="2026-07-01", reference_cycle=2026,
               effective_budget={"amount": 100, "currency": "TRY", "period": "annual"},
               effective_priorities={"weights": {"affordability": 0.8}},
               response_status="applied", response_mode="behavioral_response")
    shared = dict(decision_context=ctx, scenario={"additional_grant": 100}, scope="estimated")
    options = [{"program": {"program_code": "123"}}]
    _, text = render(person, shared, options, "sid", external_persona=True)
    task = json.loads(text)
    assert "private-cohort" not in text and "demographics" not in text and "0.4" not in text
    assert task["persona"]["candidate_id"] == person.candidate_id
    assert task["persona"]["decision_context"]["effective_weights"] == {"affordability": 0.8}
    assert task["persona"]["decision_context"]["effective_budget"] == ctx["effective_budget"]
    assert task["alternatives"] == options and task["scenario"] == shared["scenario"]
    assert task["shortlist_id"] == "sid" and "choices" in task["schema"]
    assert "candidate" in ctx
    _, direct = render(person, shared, options, "sid")
    assert "demographics" in direct


@pytest.fixture
def upstream(monkeypatch):
    root = os.getenv("SOCIETYTWIN_TEST_PROJECTION_ROOT")
    python = os.getenv("SOCIETYTWIN_TEST_PROJECTION_PYTHON")
    if not root or not python:
        pytest.skip("External MatrAIx projection runtime not configured")
    monkeypatch.setenv("MATRAIX_ROOT", root)
    monkeypatch.setenv("SOCIETYTWIN_RUNTIME_PYTHON", python)
    monkeypatch.setenv("SOCIETYTWIN_ENABLE_LIVE_EXECUTION", "0")
    return Path(root), python


def test_upstream_ranked_template_and_catalog(upstream, tmp_path):
    root, python = upstream
    person = applicant(demographics=dict(age=19, educational_background="Secondary",
                                         applicant_status="student", home_province="35"))
    doc = persona_document(person, catalog=probe.read(root / "persona/schema/dimensions.json"))
    output = invoke(python=python, matraix_root=root, candidate=person, mode="offline",
                    task="Rank the supplied options", fixture_response={}, workdir=tmp_path)
    prompt = output["persona_system"]
    assert all(value in prompt for value in doc["dimensions"].values())
    assert "Home province: İzmir (35)" in prompt and "opaque-id" not in prompt
    assert "original_values" not in prompt and not output["provenance"]["model_invoked"]


def test_actual_affordability_survey(upstream, tmp_path):
    out = tmp_path / "pair"
    result = probe.run(out)
    assert result["behavioural_match"] is None
    assert probe.read(out / "batch_report.json")["provider_calls"] == 0
    for candidate in probe.candidates():
        folder = out / candidate.candidate_id
        doc = persona_document(candidate)
        assert probe.read(folder / "manifest.json") == overlay_manifest(doc)
        record = probe.read(folder / "trial_result.json")
        assert "Financial response sensitivity" in record["system"]
        assert "18-24" in record["system"] and "Ankara (06)" in record["system"]
        assert candidate.candidate_id not in record["system"]
        assert "180,000" in record["user"] and "120,000" in record["user"]
        assert "200000" not in record["user"]
