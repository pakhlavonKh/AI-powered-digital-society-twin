from collections import Counter
from datetime import date

import pytest

from societytwin.candidates.contracts_v2 import (
    CandidateV2, Circumstances, CohortManifest, CohortV2, Demographics, Money, ProgramFeature,
)
from societytwin.candidates.intelligence_v2 import FACTORS, TRAITS
from societytwin.candidates.method_a_engine import MethodConfig, Scenario, run
from societytwin.candidates.survey_v2 import (
    PilotAnswer, SHARES, SOURCE, SurveyConfig, enrich_survey, restore_baseline,
)


def frame(n=100):
    manifest = CohortManifest(cohort_id="econ", generator_version="candidate-economic-fixture", random_stream_version="v1",
                              size=n, seed=42, target_universe="experimental_synthetic_university_applicants", lineage={"parent": "demo"})
    candidates = tuple(CandidateV2(
        cohort_id="econ", candidate_id=str(i), demographics=Demographics(home_province="06", age=18),
        circumstances=Circumstances(annual_education_budget=Money(
            amount=i+1, currency="TRY", period="annual", reference_period="2026-2027")))
        for i in range(n))
    return CohortV2(manifest=manifest, candidates=candidates)


def answer(i):
    return dict(candidate_id=str(i), data_origin="chatgpt_synthetic_survey",
                empirical_validation="not_validated", q1_points=dict.fromkeys(FACTORS, 20),
                q2_ranked_fields=["law", "health"], q2_status="specified",
                q3_province_answer="06", q4_language_answer="English",
                q5_to_q8_ratings=dict.fromkeys(TRAITS, 2))


@pytest.mark.parametrize("arm", ["independent", "mixed", "conditional"])
def test_offline_identity_constraints_and_replay(arm, monkeypatch):
    monkeypatch.setattr("socket.socket.connect", lambda *_: pytest.fail("network access"))
    source = frame()
    raw = source.model_dump_json()
    assert enrich_survey(source)[0] is source
    donors = [answer(i) for i in range(100)]
    cfg = SurveyConfig(scenario=arm)
    result, answers = enrich_survey(source, donors, cfg)
    assert (result, answers) == enrich_survey(source, donors, cfg)
    assert answers != enrich_survey(source, donors, SurveyConfig(scenario=arm, seed=1))[1]
    assert source.model_dump_json() == raw
    assert CohortV2.model_validate_json(result.model_dump_json()) == result
    assert Counter(a["q2_empirical_broad_group"] for a in answers) == SHARES
    assert result.manifest.lineage["parent"] == "demo"
    assert result.manifest.evidence["survey_v2_field_group"].source == SOURCE
    for old, new, a in zip(source.candidates, result.candidates, answers, strict=True):
        assert old.candidate_id == new.candidate_id == a["candidate_id"] == a["persona_id"]
        assert a["synthetic_donor_candidate_id"] != new.candidate_id
        if arm == "conditional":
            assert int(a["synthetic_donor_candidate_id"])//25 == int(new.candidate_id)//25
        assert (old.demographics, old.academic, old.circumstances) == (
            new.demographics, new.academic, new.circumstances)
        assert new.behavior.financial_response_sensitivity == .5
        assert new.priorities.preferred_language == "İngilizce"
        assert new.priorities.weights["subject_fit"] == .2
        assert bool(new.priorities.interests) == (a["q2_empirical_broad_group"] != "other_unspecified")
        assert a["empirical_validation"] == "not_validated"


@pytest.mark.parametrize("bad", [
    {"q1_points": {}}, {"q1_points": dict(zip(FACTORS, [21, 19, 20, 20, 20]))},
    {"q2_ranked_fields": ["law", "law"]}, {"q2_ranked_fields": ["invalid"]},
    {"q3_province_answer": "82"}, {"q4_language_answer": "no_preference"},
    {"q5_to_q8_ratings": dict.fromkeys(TRAITS, 5)}, {"data_origin": "human"},
    {"q5_to_q8_ratings": dict.fromkeys(TRAITS, True)},
])
def test_invalid_answers(bad):
    with pytest.raises(ValueError):
        PilotAnswer.model_validate(answer(0) | bad)


def test_missing_and_unknown():
    missing = answer(0)
    del missing["q1_points"]
    with pytest.raises(ValueError):
        PilotAnswer.model_validate(missing)
    source = frame(2)
    for donors in ([], [answer(0)], [answer(1), answer(1)], [answer(0), answer(2)]):
        with pytest.raises(ValueError):
            enrich_survey(source, donors, SurveyConfig())
    donor = answer(1) | dict(q3_province_answer="undecided", q4_language_answer="other")
    cohort, rows = enrich_survey(source, [donor], SurveyConfig(), respondent_ids=["0"])
    assert rows[0]["q4_language_answer"] == "other"
    assert cohort.candidates[0].priorities.preferred_language is None
    assert cohort.candidates[0].priorities.preferred_province is None


def test_baseline_adapter_and_method_a():
    source = frame(2)
    cohort, _ = enrich_survey(source, [answer(0), answer(1)], SurveyConfig())
    manifest = cohort.manifest.model_copy(update={"lineage": {"source_economic_cohort_id": "econ"}})
    rows = [c.model_dump(include={"candidate_id", "cohort_id", "behavior", "priorities"}) |
            dict(source_economic_cohort_id="econ", evidence_classification="experimental_not_validated")
            for c in cohort.candidates]
    restored = restore_baseline(source, manifest, reversed(rows))
    assert restored.candidates[0].priorities == cohort.candidates[0].priorities
    assert restored.manifest.lineage["export_metadata"]["0"]["source_economic_cohort_id"] == "econ"
    with pytest.raises(ValueError):
        restore_baseline(source, manifest, [rows[0], rows[0]])
    with pytest.raises(ValueError):
        restore_baseline(source, manifest, [rows[0], rows[1] | {"demographics": {}}])
    feature = ProgramFeature(program_code="001", snapshot_id="s", admission_cycle=2026,
                             decision_date=date(2026, 7, 1), decision_time_provenance="fixture",
                             university_id="u", university_name="u", program_name="x",
                             subject="engineering", score_type="SAY")
    programs = [dict(feature=feature, full_tuition=None, university_type="Devlet", identity_match=True)]
    prefs, _, _ = run(cohort, programs, Scenario(scenario_ref="test"), MethodConfig(outside_threshold=0))
    assert [p.candidate_id for p in prefs] == ["0", "1"]
