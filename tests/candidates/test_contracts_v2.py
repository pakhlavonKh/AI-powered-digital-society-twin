import pytest
from pydantic import ValidationError
from societytwin.candidates.contracts_v2 import (Academic, CandidateV2, CohortManifest, CohortV2, EvidenceRef, ExamResult, Money, PreferenceChoice, PreferenceList, Priorities, validate_preference_list)
from societytwin.candidates.compatibility_v2 import from_v1, to_placement, to_v1_preferences


def test_v1_proxy_is_preserved_without_score_conversion():
    from societytwin.candidates import generate
    old = generate(1, 42)['candidates'][0]
    c = from_v1(old, cohort_id='legacy-build')
    assert c.candidate_id == old['candidate_id']
    assert c.academic.results == ()
    assert c.academic.legacy_achievement_proxy['achievement'] == old['achievement']
    with pytest.raises(ValueError): from_v1({**old, 'annual_budget_try': 10}, cohort_id='legacy-build')


def fixture():
    c = CandidateV2(cohort_id='build-1', candidate_id='c1', academic=Academic(results=(ExamResult(score_type='SAY', cycle=2026, placement_score=400, cohort_rank=4), ExamResult(score_type='EA', cycle=2026, placement_score=350))))
    m = CohortManifest(cohort_id='build-1', generator_version='fixture', random_stream_version='fixture', seed=1, size=1, target_universe='applicants', missing_evidence=('income',))
    p = PreferenceList(cohort_id='build-1', candidate_id='c1', snapshot_id='s1', decision_cycle=2026, method='fixture', method_version='1', configuration_ref='test', status='generated', choices=(PreferenceChoice(program_code='00123', position=1),))
    return c, CohortV2(manifest=m, candidates=(c,)), p


def test_identity_multi_score_and_projection():
    c, cohort, p = fixture()
    validate_preference_list(p, cohort, snapshot_id='s1', cycle=2026, program_codes={'00123'}, max_length=24)
    result = to_placement(c, p, cycle=2026, strict=False)
    assert result.record.candidate_id == c.candidate_id
    assert result.record.scores == {'SAY': 400, 'EA': 350}
    assert result.record.ranks == {} and result.record.liquid_budget is None
    assert result.record.preferences == ['00123'] and result.limitations
    assert to_v1_preferences(p)[0]['program_id'] == '00123'
    assert CohortV2.model_validate_json(cohort.model_dump_json()) == cohort


def test_duplicates_and_ranks():
    c, cohort, p = fixture()
    with pytest.raises(ValidationError): Academic(results=(c.academic.results[0], c.academic.results[0]))
    with pytest.raises(ValidationError): ExamResult(score_type='EA', cycle=2026, cohort_rank=True)
    with pytest.raises(ValidationError): CohortV2(manifest=cohort.manifest, candidates=(c, c))
    with pytest.raises(ValidationError): ExamResult(score_type='EA', cycle=2026, participated=False, placement_score=3)


def test_money_priority_evidence_and_immutable():
    with pytest.raises(ValidationError): Money(amount=-1, currency='TRY', period='annual')
    with pytest.raises(ValidationError): Money(amount=1, currency='try', period='annual')
    with pytest.raises(ValidationError): Priorities(complete=True, weights={'subject': 0})
    assert Priorities(weights=None).weights is None
    ev = EvidenceRef(attribute='score_relation', kind='relationship', classification='experimental', source_universe='entrants', target_universe='applicants', assumptions=('independence',))
    assert ev.kind == 'relationship' and ev.source_universe != ev.target_universe
    with pytest.raises(ValidationError): ev.classification = 'observed'


def test_preferences_fail_closed():
    c, cohort, p = fixture()
    with pytest.raises(ValidationError): PreferenceList(**{**p.model_dump(), 'choices': [{'program_code':'1','position':2}]})
    with pytest.raises(ValidationError): PreferenceList(**{**p.model_dump(), 'choices': [{'program_code':'1','position':1},{'program_code':'1','position':2}]})
    with pytest.raises(ValueError): validate_preference_list(p, cohort, snapshot_id='other', cycle=2026, program_codes={'00123'}, max_length=24)
    with pytest.raises(ValueError): validate_preference_list(p, cohort, snapshot_id='s1', cycle=2026, program_codes=set(), max_length=24)
    failed = p.model_copy(update={'status':'failed', 'choices':()})
    with pytest.raises(ValueError): to_v1_preferences(failed)
    with pytest.raises(ValueError): to_placement(c, failed, cycle=2026)


def test_deep_immutable_external_input_and_json():
    from societytwin.candidates.contracts_v2 import Priorities, CandidateV2, Academic, CohortManifest, EvidenceRef
    src = {'subject': .6, 'cost': .4}
    legacy = {'nested': {'values': [1, 2]}}
    evidence = {'joint': EvidenceRef(attribute='joint', kind='relationship', classification='experimental', target_universe='applicants')}
    priorities = Priorities(weights=src, complete=True)
    candidate = CandidateV2(cohort_id='b', candidate_id='a', priorities=priorities, academic=Academic(legacy_achievement_proxy=legacy))
    other = CandidateV2(cohort_id='b', candidate_id='b', priorities=priorities)
    manifest = CohortManifest(cohort_id='b', generator_version='v', random_stream_version='v', seed=1, size=2, target_universe='applicants', evidence=evidence)
    src['cost'] = 0
    legacy['nested']['values'].append(3)
    evidence.clear()
    assert candidate.priorities.weights['cost'] == .4
    assert candidate.academic.legacy_achievement_proxy['nested']['values'] == (1, 2)
    assert 'joint' in manifest.evidence
    with pytest.raises(TypeError): candidate.priorities.weights['cost'] = 0
    with pytest.raises(TypeError): candidate.academic.legacy_achievement_proxy['nested']['values'] = ()
    with pytest.raises(TypeError): manifest.evidence['x'] = None
    assert other.priorities.weights['cost'] == .4
    a = candidate.model_dump_json()
    assert CandidateV2.model_validate_json(a).model_dump_json() == a
    derived = candidate.model_copy(update={'priorities': {'weights': {'subject': 1}, 'complete': True}})
    assert derived.priorities.weights['subject'] == 1 and candidate.priorities.weights['subject'] == .6


def test_program_feature_and_temporal_guards():
    from societytwin.candidates.contracts_v2 import ProgramFeature
    x = ProgramFeature(program_code='001', snapshot_id='s', admission_cycle=2026,
        decision_date='2026-07-01', decision_time_provenance='fixture', university_id='u',
        university_name='Fixture U', program_name='Fixture', historical_admission_rank=1234,
        rank_reference_cycle=2025, missingness={'tuition':'unknown'})
    assert x.tuition is None and x.program_code == '001'
    with pytest.raises(TypeError): x.missingness['tuition'] = 'free'
    with pytest.raises(ValidationError): ProgramFeature(**{**x.model_dump(), 'rank_reference_cycle': 2026})


def test_legacy_roundtrip_and_strict_projection():
    from societytwin.candidates.compatibility_v2 import from_placement
    from societytwin.candidates.contracts_v2 import CohortManifest, CohortV2
    from scenarios.placement.models import CandidateRecord
    old = CandidateRecord(candidate_id='x', age=19, province_code='06',
        scores={'SAY':400, 'EA':350}, raw_scores={'SAY':360},
        ranks={'SAY':12}, preferences=['001','002'], liquid_budget=100,
        max_affordable_tuition=200, field_provenance={'scores':'ASSUMED'})
    imported = from_placement(old, cohort_id='b', cycle=2026, snapshot_id='s')
    c, p = imported.candidate, imported.preferences
    assert c.candidate_id == old.candidate_id and c.cohort_id == 'b'
    assert [i.program_code for i in p.choices] == ['001', '002']
    assert c.academic.results[1].cohort_rank is None
    assert c.legacy_metadata['unclassified_ranks']['SAY'] == 12
    assert c.academic.diploma_eligible is None and c.circumstances.need_aid_grant is None
    assert c.legacy_metadata['legacy_field_provenance']['scores'] == 'ASSUMED'
    with pytest.raises(ValueError, match='decision-critical'): to_placement(c, p, cycle=2026)
    out = to_placement(c, p, cycle=2026, strict=False)
    assert not out.approved and 'unknown diploma eligibility' in out.critical
    assert out.record.scores == old.scores and out.record.preferences == old.preferences
    assert out.record.liquid_budget == old.liquid_budget and out.record.diploma_eligible is None
    typed = from_placement(old, cohort_id='b', cycle=2026, snapshot_id='s', rank_semantics='cohort')
    assert next(r for r in typed.candidate.academic.results if r.score_type == 'SAY').cohort_rank == 12
    assert all(r.observed_national_rank is None for r in typed.candidate.academic.results)


def test_legacy_roundtrip_handles_soz_and_dil_score_types():
    from societytwin.candidates.compatibility_v2 import from_placement
    from scenarios.placement.models import CandidateRecord
    old = CandidateRecord(candidate_id='x-tr', age=19, province_code='06',
        scores={'SÖZ': 380, 'DİL': 360}, raw_scores={'SÖZ': 340, 'DİL': 325},
        ranks={'SÖZ': 10, 'DİL': 5}, preferences=['001'], diploma_eligible=True, need_aid_grant=0.0)
    imported = from_placement(old, cohort_id='b', cycle=2026, snapshot_id='s', rank_semantics='cohort')
    by_type = {r.score_type: r for r in imported.candidate.academic.results}
    assert set(by_type) == {'SOZ', 'DIL'}
    assert by_type['SOZ'].placement_score == 380 and by_type['SOZ'].exam_score == 340 and by_type['SOZ'].cohort_rank == 10
    assert by_type['DIL'].placement_score == 360 and by_type['DIL'].exam_score == 325 and by_type['DIL'].cohort_rank == 5
    out = to_placement(imported.candidate, imported.preferences, cycle=2026, strict=False)
    assert out.record.scores == old.scores and out.record.raw_scores == old.raw_scores


def test_artificial_offline_contract_smoke():
    from societytwin.candidates.contracts_v2 import (Academic, Behavior, Circumstances, Demographics, DecisionContext,
        ProgramFeature, CandidateV2, CohortManifest, CohortV2, EvidenceRef, ExamResult, Money, Priorities, PreferenceChoice, PreferenceList, validate_preference_list)
    c = CandidateV2(cohort_id='fixture-b', candidate_id='fixture-c', demographics=Demographics(age=19, home_province='06'),
        academic=Academic(diploma_eligible=True, results=(ExamResult(score_type='SAY',cycle=2026,placement_score=400), ExamResult(score_type='EA',cycle=2026,placement_score=350))),
        circumstances=Circumstances(annual_education_budget=Money(amount=100,currency='TRY',period='annual'), need_aid_grant=Money(amount=0,currency='TRY',period='annual')),
        behavior=Behavior(financial_response_sensitivity=.4), priorities=Priorities(weights={'subject':.7,'cost':.3}, complete=True), evidence_refs=('assumption',))
    m = CohortManifest(cohort_id='fixture-b', generator_version='fixture', random_stream_version='fixture', seed=1, size=1, target_universe='applicants',
        evidence={'assumption': EvidenceRef(attribute='behavior',kind='behavioral_parameter',classification='experimental',target_universe='applicants')})
    cohort = CohortV2(manifest=m, candidates=(c,))
    program = ProgramFeature(program_code='000000001',snapshot_id='fixture-s',admission_cycle=2026,decision_date='2026-07-01',decision_time_provenance='fixture',university_id='u',university_name='Artificial U',program_name='Artificial Program',missingness={'tuition':'unknown'})
    pref = PreferenceList(cohort_id='fixture-b',candidate_id='fixture-c',snapshot_id='fixture-s',decision_cycle=2026,method='fixture',method_version='1',configuration_ref='fixture',status='generated',choices=(PreferenceChoice(program_code=program.program_code,position=1),))
    before = c.model_dump_json()
    context = DecisionContext(cohort_id=c.cohort_id,candidate_id=c.candidate_id,snapshot_id=program.snapshot_id,cycle=2026,scenario_ref='fixture')
    validate_preference_list(pref,cohort,snapshot_id=context.snapshot_id,cycle=context.cycle,program_codes={program.program_code},max_length=24)
    out = to_placement(c,pref,cycle=2026,cohort=cohort,snapshot_id='fixture-s',program_codes={'000000001'})
    assert out.record.candidate_id == c.candidate_id and out.record.preferences == ['000000001']
    assert out.limitations and not out.approved
    assert c.model_dump_json() == before == CandidateV2.model_validate_json(before).model_dump_json()
