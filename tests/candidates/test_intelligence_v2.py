import pytest
from societytwin.candidates.contracts_v2 import CandidateV2,Circumstances,Money,Demographics
from societytwin.candidates.economic_v2 import EconomicScenario
from societytwin.candidates.intelligence_v2 import IntelligenceConfig,make_profile,decision_input,FACTORS,SUBJECTS

def candidate():
    return CandidateV2(cohort_id='c',candidate_id='x',circumstances=Circumstances(annual_education_budget=Money(amount=100000,currency='TRY',period='annual',reference_period='2026-2027')))

def profile(c=None,seed=42,cfg=None):
    c=c or candidate(); b,p=make_profile(c,cfg or IntelligenceConfig(),seed)
    return c.model_copy(update={'behavior':b,'priorities':p})

def context(c,pct=0,mode='behavioral_response',cfg=None,grant=None):
    return decision_input(c,EconomicScenario(scenario_ref='s',budget_change_pct=pct,additional_grant=grant),cfg or IntelligenceConfig(),decision_date='2026-07-01',mode=mode)

def test_stable_valid_and_demographic_independent():
    c=candidate(); a=make_profile(c,IntelligenceConfig(),42)
    assert a==make_profile(c.model_copy(update={'demographics':Demographics(sex='other',home_province='34',age=48)}),IntelligenceConfig(),42)
    assert a!=make_profile(c,IntelligenceConfig(),43)
    b,p=a
    assert all(0<=x<=1 for x in b.model_dump().values())
    assert set(p.interests)<=set(SUBJECTS) and len(p.interests)==3
    assert tuple(p.weights)==FACTORS and sum(p.weights.values())==pytest.approx(1)

def test_scenario_invariants():
    c=profile(); baseline=c.model_dump_json()
    assert context(c).effective_priorities.weights==pytest.approx(c.priorities.weights)
    assert context(c,-30,'circumstances_only').effective_priorities==c.priorities
    a=context(c,-10); b=context(c,-50)
    assert b.effective_priorities.weights['affordability']>a.effective_priorities.weights['affordability']>c.priorities.weights['affordability']
    assert context(c,20).effective_priorities.weights['affordability']<c.priorities.weights['affordability']
    assert sum(b.effective_priorities.weights.values())==pytest.approx(1)
    assert c.model_dump_json()==baseline
    z=c.model_copy(update={'behavior':c.behavior.model_copy(update={'financial_response_sensitivity':0})})
    assert context(z,-50).effective_priorities.weights==pytest.approx(z.priorities.weights)

def test_unknown_zero_and_grant():
    c=profile(); grant=Money(amount=1000,currency='TRY',period='annual',reference_period='2026-2027')
    assert context(c,grant=grant).effective_budget.amount==101000
    unknown=c.model_copy(update={'circumstances':Circumstances()})
    assert context(unknown).response_status=='unavailable_unknown_budget'
    zero=c.model_copy(update={'circumstances':Circumstances(annual_education_budget=grant.model_copy(update={'amount':0}))})
    assert context(zero,grant=grant).response_status=='unavailable_zero_baseline_budget'
    assert context(zero).effective_priorities.weights==pytest.approx(zero.priorities.weights)

def test_config_and_unknown():
    with pytest.raises(ValueError): IntelligenceConfig(variation=-1)
    with pytest.raises(ValueError): IntelligenceConfig(intercepts={'bad':1})
    c=profile(cfg=IntelligenceConfig(priority_mode='unknown',interest_mode='unknown'))
    assert c.priorities.weights is None and not c.priorities.interests
    assert context(c).response_status=='unavailable_profile'
    with pytest.raises(ValueError): decision_input(c,EconomicScenario(scenario_ref='s',tuition_change_pct=20),IntelligenceConfig(),decision_date='2026-01-01')


def test_support_accounting():
    c=profile(); m=c.circumstances.annual_education_budget
    ambiguous=c.model_copy(update={'circumstances':c.circumstances.model_copy(update={'family_contribution':m})})
    assert context(ambiguous).effective_budget is None
    additional=c.model_copy(update={'circumstances':c.circumstances.model_copy(update={'support_in_budget':'additional','family_contribution':m,'external_support':m})})
    assert context(additional).effective_budget.amount==300000
