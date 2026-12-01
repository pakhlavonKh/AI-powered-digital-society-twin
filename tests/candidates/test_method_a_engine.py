from datetime import date
from societytwin.candidates.contracts_v2 import CandidateV2,CohortV2,CohortManifest,ProgramFeature,Priorities,Circumstances,Money
from societytwin.candidates.method_a_engine import MethodConfig,Scenario,run,map_subject,shared_decision_input

def sample():
    p=Priorities(interests=('engineering',),interest_affinities={'engineering':1.},weights={'subject_fit':.2,'affordability':.3,'location':.1,'selectivity':.3,'language':.1},complete=True)
    c=CandidateV2(candidate_id='x',cohort_id='c',priorities=p,circumstances=Circumstances(annual_education_budget=Money(amount=100,currency='TRY',period='annual',reference_period='2026-2027')))
    manifest=CohortManifest(cohort_id='c',generator_version='test',random_stream_version='test',seed=1,size=1,target_universe='test')
    co=CohortV2(manifest=manifest,candidates=(c,))
    def program(code,amount):
        return {'feature':ProgramFeature(program_code=code,snapshot_id='s',admission_cycle=2026,decision_date=date(2026,7,1),decision_time_provenance='fixture',university_id='u',university_name='u',program_name='x',subject='engineering',score_type='SAY',tuition=Money(amount=amount,currency='TRY',period='annual',reference_period='2026-2027') if amount is not None else None),'full_tuition':None,'university_type':'Devlet','identity_match':True}
    return co,[program('001',0),program('002',200),program('003',None)]

def test_scenarios_hard_budget_unknown_and_order():
    co,ps=sample();a,_,_=run(co,ps,Scenario(scenario_ref='base'),MethodConfig(outside_threshold=0))
    b,_,_=run(co,list(reversed(ps)),Scenario(scenario_ref='base'),MethodConfig(outside_threshold=0),batch_size=1)
    assert a==b
    assert {x.program_code for x in a[0].choices}=={'001','003'}
    c,_,_=run(co,ps,Scenario(scenario_ref='grant',additional_grant=200),MethodConfig(outside_threshold=0))
    assert {x.program_code for x in c[0].choices}=={'001','002','003'}
    assert co.candidates[0].circumstances.annual_education_budget.amount==100

def test_missing_policy_and_outside_option():
    co,ps=sample();res,stats,_=run(co,ps,Scenario(scenario_ref='s'),MethodConfig(missing_value=0,outside_threshold=1))
    assert res[0].status=='submitted_empty' and stats['submitted_empty']==1

def test_mapping_and_shared_boundary():
    assert map_subject('Bilgisayar M\u00fchendisli\u011fi')[0]=='engineering'
    assert map_subject('M\u00fchendislik Hukuk')[0] is None
    co,ps=sample();shared=shared_decision_input(co.candidates[0],ps,Scenario(scenario_ref='s'))
    assert len(shared['alternatives'])==2+1
    assert 'utility' not in str(shared)


def test_strict_mode_does_not_assert_unverified_publication():
    import pytest
    from societytwin.candidates.method_a_engine import load_features
    with pytest.raises(ValueError,match='publication timing'):
        load_features('unused','unused','s',2026,'2026-07-01','strict')


def test_stabilized_restrictions_and_bounds():
    from societytwin.candidates.method_a_stabilization import assess_restriction
    assert assess_restriction('Program (KKTC Uyruklu)','5')['status']=='applicability_unknown'
    assert assess_restriction('Program','5')['status']=='not_interpreted'
    co,ps=sample();ps[0]['restriction']=assess_restriction('Program (KKTC Uyruklu)','5')
    result,stats,examples=run(co,ps,Scenario(scenario_ref='base'),MethodConfig(outside_threshold=0,restriction_policy='exclude_specialist'))
    assert '001' not in [x.program_code for x in result[0].choices]
    assert all(x['utility_lower']<=x['utility']<=x['utility_upper'] for x in examples[0]['choices'])

def test_budget_cut_crosses_hard_financial_boundary():
    co,ps=sample(); p=ps[0]['feature']; ps[0]['feature']=p.model_copy(update={'tuition':Money(amount=80,currency='TRY',period='annual',reference_period='2026-2027')})
    baseline,_,_=run(co,ps,Scenario(scenario_ref='base'),MethodConfig(outside_threshold=0))
    cut,_,_=run(co,ps,Scenario(scenario_ref='cut',budget_change_pct=-30),MethodConfig(outside_threshold=0))
    assert '001' in [x.program_code for x in baseline[0].choices]
    assert '001' not in [x.program_code for x in cut[0].choices]


def test_expensive_preferred_program_disappears_after_budget_shock():
    co,ps=sample();candidate=co.candidates[0]
    pri=candidate.priorities.model_copy(update={'weights':{'subject_fit':.7,'affordability':.1,'location':.1,'selectivity':.05,'language':.05}})
    candidate=candidate.model_copy(update={'priorities':pri});co=co.model_copy(update={'candidates':(candidate,)})
    ps[0]['feature']=ps[0]['feature'].model_copy(update={'tuition':Money(amount=80,currency='TRY',period='annual',reference_period='2026-2027')})
    ps[2]['feature']=ps[2]['feature'].model_copy(update={'subject':'law','tuition':Money(amount=0,currency='TRY',period='annual',reference_period='2026-2027')})
    before=co.model_dump_json(); a,_,_=run(co,ps,Scenario(scenario_ref='base'),MethodConfig(outside_threshold=0)); b,_,_=run(co,ps,Scenario(scenario_ref='cut',budget_change_pct=-30),MethodConfig(outside_threshold=0))
    assert a[0].choices[0].program_code=='001' and b[0].choices[0].program_code=='003'
    assert co.model_dump_json()==before
