"""Offline integration of Candidate V2, the service serializer and real deferred acceptance."""
from datetime import date
import json

import pytest

from scenarios.placement.models import PlacementResult, PlacementRuleset
from societytwin.candidates.contracts_v2 import (
    Academic, CandidateV2, Circumstances, CohortManifest, CohortV2, Demographics, ExamResult,
    Money, PreferenceList, ProgramFeature,
)
from societytwin.candidates.intelligence_v2 import FACTORS, TRAITS, IntelligenceConfig, enrich_intelligence
from societytwin.candidates.survey_v2 import SurveyConfig, enrich_survey
from societytwin.candidates.survey_placement import execute, handoff, offerings


def money(amount):
    return Money(amount=amount, currency="TRY", period="annual", reference_period="2026-2027")


def sample(tmp_path):
    manifest = CohortManifest(cohort_id="demo", generator_version="candidate-economic-fixture",
        random_stream_version="v1", seed=42, size=5, target_universe="experimental_synthetic_university_applicants")
    candidates, donors = [], []
    for i, score in enumerate([490, 490, 420, 300, None]):
        cid = str(i)
        result = () if not score else (ExamResult(score_type="SAY", cycle=2026, placement_score=score,
            estimated_rank_lower_bound=1, estimated_rank_upper_bound=500000 if i == 3 else 1000),)
        candidates.append(CandidateV2(candidate_id=cid, cohort_id="demo",
            demographics=Demographics(home_province="06", age=19),
            academic=Academic(results=result, availability={"SAY": "available" if score else "unavailable"}),
            circumstances=Circumstances(annual_education_budget=money(100))))
        donors.append(dict(candidate_id=cid, q1_points={k: 100 if k == "affordability" else 0 for k in FACTORS},
            q2_ranked_fields=["health"], q2_status="specified", q3_province_answer="06",
            q4_language_answer="undecided", q5_to_q8_ratings=dict.fromkeys(TRAITS, 2),
            data_origin="chatgpt_synthetic_survey", empirical_validation="not_validated"))
    source = CohortV2(manifest=manifest, candidates=tuple(candidates))
    guide = tmp_path / "guide.csv"
    guide.write_text("kilavuz_year,program_code,preplacement_genel_quota,target_placed\n"
                     "2024,A,999,999\n2026,A,1,999\n2026,B,1,999\n2026,C,0,999\n2026,D,1,999\n")
    rows = []
    for code in "ABCD":
        feature = ProgramFeature(program_code=code, university_id="u", university_name="U",
            campus_province="06", program_name="Tıp", subject="health", score_type="SAY",
            tuition=money(200 if code == "D" else 0), snapshot_id="snap", admission_cycle=2026,
            decision_date=date(2026, 7, 1), decision_time_provenance="fixture")
        rows.append(dict(feature=feature, university_type="Devlet", full_tuition=None, identity_match=True))
    catalog, programs, _ = offerings(rows, guide, "snap", 5)
    return source, donors, catalog, programs


def test_real_engine_identity_ranks_budgets_ties_and_quota(tmp_path):
    source, donors, catalog, programs = sample(tmp_path)
    cohort, answers = enrich_survey(source, donors, SurveyConfig())
    folder = tmp_path / "independent"
    metrics, (assigned, first) = execute(folder, cohort, answers, catalog, programs, "snap")
    assert assigned == {"0": "A", "1": "B", "2": None, "3": None, "4": None}
    assert first["4"] is None and metrics["empty"] == 1
    assert metrics["audits"]["RANK_THRESHOLD_NOT_MET"] == 2
    assert metrics["placed"] == 2 and metrics["seats"] == 3
    assert metrics["preference_audit"]["preference_lists_regenerated"] is False
    result = PlacementResult.model_validate_json((folder / "placement.json").read_bytes())
    assert len({o.candidate_id for o in result.candidate_outcomes}) == 5
    prefs = json.loads((folder / "preferences.json").read_bytes())
    assert [x["program_code"] for x in prefs[0]["choices"]] == ["A", "B"]
    with pytest.raises(FileExistsError):
        execute(folder, cohort, answers, catalog, programs, "snap")


def test_original_path_isolated_and_repeatable(tmp_path):
    source, donors, catalog, programs = sample(tmp_path)
    baseline, _ = enrich_intelligence(source, IntelligenceConfig(), 42)
    assert enrich_survey(baseline)[0] is baseline
    args = baseline, (), catalog, programs, "snap"
    one = execute(tmp_path / "one", *args)
    enriched, answers = enrich_survey(source, donors, SurveyConfig())
    execute(tmp_path / "independent", enriched, answers, catalog, programs, "snap", one[1])
    assert one == execute(tmp_path / "two", *args)
    assert (tmp_path / "one/preferences.json").read_bytes() == (tmp_path / "two/preferences.json").read_bytes()
    assert (tmp_path / "one/answers.json").read_bytes() == b"[]"
    with pytest.raises(ValueError, match="missing or unexpected"):
        execute(tmp_path / "missing", enriched, (), catalog, programs, "snap")
    with pytest.raises(ValueError, match="wrong survey arm"):
        execute(tmp_path / "mixed", enriched, answers, catalog, programs, "snap")


def test_reject_duplicate_foreign_and_unavailable_choices(tmp_path):
    source, donors, catalog, programs = sample(tmp_path)
    cohort, answers = enrich_survey(source, donors, SurveyConfig())
    folder = tmp_path / "independent"
    execute(folder, cohort, answers, catalog, programs, "snap")
    prefs = [PreferenceList.model_validate(p) for p in json.loads((folder / "preferences.json").read_bytes())]
    args = programs, "snap", PlacementRuleset(), catalog
    with pytest.raises(ValueError, match="identity"):
        handoff(cohort, prefs + prefs[:1], *args)
    for changes in ({"cohort_id": "other"}, {"snapshot_id": "future"}, {"decision_cycle": 2024}):
        with pytest.raises(ValueError, match="mismatch"):
            handoff(cohort, [prefs[0].model_copy(update=changes), *prefs[1:]], *args)
    with pytest.raises(ValueError, match="unavailable"):
        handoff(cohort, prefs, programs[1:], *args[1:])


def test_preplacement_quota_ignores_historical_and_target_columns(tmp_path):
    _, _, catalog, programs = sample(tmp_path)
    assert {p.program_id: p.capacity for p in programs} == {"A": 1, "B": 1, "D": 1}
    guide = tmp_path / "guide.csv"
    guide.write_text(guide.read_text().replace("999", "0"))
    assert offerings(catalog, guide, "snap", 5)[1] == programs
    with pytest.raises(ValueError, match="snapshot"):
        offerings(catalog, guide, "other", 5)
