import hashlib
import json
from pathlib import Path
import pytest
from pydantic import ValidationError
from societytwin.candidates.contracts_v2 import CandidateV2, Circumstances, CohortV2, Money, ProgramFeature
from societytwin.candidates.economic_v2 import EconomicConfig, EconomicScenario, ProgramCosts, assess_affordability, derive_context, enrich_economics, load_province_context

ACADEMIC=Path('data/processed/candidates/v2-academic-v12-correlated-1000.json')

def money(value,currency='TRY',period='annual',year='2026-2027'):
    return Money(amount=value,currency=currency,period=period,reference_period=year)

def candidate(budget=100,ceiling=80):
    return CandidateV2(cohort_id='c',candidate_id='x',circumstances=Circumstances(annual_education_budget=money(budget) if budget is not None else None,tuition_ceiling=money(ceiling) if ceiling is not None else None))

def program(tuition=None):
    return ProgramFeature(program_code='000000001',snapshot_id='fixture',admission_cycle=2026,decision_date='2026-07-01',decision_time_provenance='artificial',university_id='u',university_name='Artificial U',program_name='Fixture',tuition=money(tuition) if tuition is not None else None)

def costs(tuition=None,**kw):
    return ProgramCosts(feature=program(tuition),tuition_basis='net' if tuition is not None else 'unknown',tuition_published_on='2026-06-01' if tuition is not None else None,**kw)

def test_unknown_and_zero_and_partial():
    c=candidate()
    scenario=EconomicScenario(scenario_ref='baseline')
    unknown=assess_affordability(c,derive_context(c,costs(),scenario))
    assert unknown['tuition']=='unknown' and unknown['total']=='unknown' and unknown['known_cost'] is None
    zero=assess_affordability(c,derive_context(c,costs(0),scenario))
    assert zero['tuition']=='known_affordable' and zero['total']=='unknown'
    assert assess_affordability(c,derive_context(c,costs(110),scenario))['total']=='known_unaffordable'
    complete=costs(50,accommodation=money(10),living=money(20),relocation_transport=money(10),other_costs_observed_on='2026-06-01')
    assert assess_affordability(c,derive_context(c,complete,scenario))['total']=='known_affordable'
    assert assess_affordability(c,derive_context(c,complete,scenario),enabled=False)['total']=='not_evaluated'

def test_scenario_isolation_and_no_double_counting():
    c=candidate(); original=c.model_dump_json(); pc=costs(70)
    zero=derive_context(c,pc,EconomicScenario(scenario_ref='zero'))
    assert zero.effective_budget==zero.baseline_budget and zero.effective_costs==pc
    sc=EconomicScenario(scenario_ref='shock',budget_change_pct=-20,tuition_change_pct=20,additional_grant=money(10))
    ctx=derive_context(c,pc,sc)
    assert ctx.effective_budget.amount==90 and ctx.effective_costs.feature.tuition.amount==84
    assert assess_affordability(c,ctx)['tuition']=='known_unaffordable'
    assert c.model_dump_json()==original and ctx.baseline_costs==pc
    unknown=derive_context(candidate(None),pc,EconomicScenario(scenario_ref='grant',additional_grant=money(10)))
    assert unknown.effective_budget is None
    with pytest.raises(ValidationError): EconomicScenario(scenario_ref='bad',budget_change_pct=-101)
    with pytest.raises(ValidationError): ProgramCosts(feature=program(100),tuition_basis='net',discount_pct=50,tuition_published_on='2026-06-01')

def test_currency_period_temporal_and_full_fee():
    c=candidate(); pc=ProgramCosts(feature=program(100),tuition_basis='full',discount_pct=50,tuition_published_on='2026-06-01')
    assert assess_affordability(c,derive_context(c,pc,EconomicScenario(scenario_ref='x')))['tuition']=='known_affordable'
    with pytest.raises(ValidationError): ProgramCosts(feature=program(100),tuition_basis='net',tuition_published_on='2026-08-01')
    with pytest.raises(ValidationError): costs(10,accommodation=money(5),other_costs_observed_on='2026-08-01')
    mixed=costs(10,accommodation=money(3,'EUR'),other_costs_observed_on='2026-06-01')
    with pytest.raises(ValueError,match='incompatible'): assess_affordability(c,derive_context(c,mixed,EconomicScenario(scenario_ref='x')))
    with pytest.raises(ValueError,match='incompatible'): derive_context(c,pc,EconomicScenario(scenario_ref='x',additional_grant=money(1,year='2025')))

def test_context_loader_verification_and_missing(tmp_path):
    body=b'province_code,province_name,nuts3_code,year,indicator,value,unit\n06,Ankara,TR510,2023,ses_average_score,,score\n'
    p=tmp_path/'context.csv'; p.write_bytes(body); digest=hashlib.sha256(body).hexdigest()
    rows=load_province_context(tmp_path,p.name,digest,year=2023,indicator='ses_average_score',unit='score')
    assert len(rows)==1 and rows[0].value is None
    with pytest.raises(ValueError,match='fingerprint'): load_province_context(tmp_path,p.name,'0'*64,year=2023,indicator='ses_average_score',unit='score')
    with pytest.raises(ValueError,match='unit'): load_province_context(tmp_path,p.name,digest,year=2023,indicator='ses_average_score',unit='TRY')
    negative=body.replace(b',,score',b',-5,score'); p.write_bytes(negative)
    with pytest.raises(ValueError,match='negative'): load_province_context(tmp_path,p.name,hashlib.sha256(negative).hexdigest(),year=2023,indicator='ses_average_score',unit='score')
    duplicated=body+body.splitlines(keepends=True)[1]; p.write_bytes(duplicated)
    with pytest.raises(ValueError,match='duplicate'): load_province_context(tmp_path,p.name,hashlib.sha256(duplicated).hexdigest(),year=2023,indicator='ses_average_score',unit='score')

@pytest.mark.skipif(not ACADEMIC.exists(),reason='academic fixture not provisioned')
def test_economic_enrichment_lineage_reproducibility_and_catalog_independence():
    source=CohortV2.model_validate(json.loads(ACADEMIC.read_text(encoding='utf8'))['cohort']); before=source.model_dump_json()
    cfg=EconomicConfig(); a,report=enrich_economics(source,cfg,42); b,report2=enrich_economics(source,cfg,42); c,_=enrich_economics(source,cfg,43)
    assert a.model_dump_json()==b.model_dump_json() and report==report2 and source.model_dump_json()==before
    assert any(x.circumstances.annual_education_budget!=y.circumstances.annual_education_budget for x,y in zip(a.candidates,c.candidates))
    assert all(x.candidate_id==y.candidate_id and x.demographics==y.demographics and x.academic==y.academic for x,y in zip(a.candidates,source.candidates))
    assert all(x.circumstances.external_support is None and x.circumstances.household_income is None and x.circumstances.accommodation is None for x in a.candidates)
    assert a.manifest.lineage['source_academic_cohort_id']==source.manifest.cohort_id
    assert a.manifest.evidence['economic_budget'].classification=='experimental'
    assert 'catalog' not in __import__('inspect').signature(enrich_economics).parameters
    low,_=enrich_economics(source,cfg.model_copy(update={'budget_max':150000}),42)
    assert all(x.circumstances.annual_education_budget.amount <= 150000 for x in low.candidates)
    with pytest.raises(ValueError,match='already'): enrich_economics(a,cfg,42)


def test_explicit_practical_constraints_and_cost_period():
    x=Circumstances(allowed_provinces=('06','34'))
    assert x.allowed_provinces == ('06','34')
    assert Circumstances().allowed_provinces is None
    with pytest.raises(ValidationError): Circumstances(allowed_provinces=('99',))
    with pytest.raises(ValidationError): EconomicConfig(reference_cycle=2026,reference_period='2024')
    bad=program(10).model_copy(update={'tuition':money(10,year='2027-2028')})
    with pytest.raises(ValidationError): ProgramCosts(feature=bad,tuition_basis='net',tuition_published_on='2026-06-01')


def test_explicit_additional_support_is_not_double_counted():
    c=CandidateV2(cohort_id='c',candidate_id='x',circumstances=Circumstances(annual_education_budget=money(100),family_contribution=money(20),external_support=money(30),support_in_budget='additional'))
    ctx=derive_context(c,costs(120),EconomicScenario(scenario_ref='base',additional_grant=money(10)))
    assert ctx.baseline_budget.amount==100 and ctx.effective_budget.amount==160
    included=c.model_copy(update={'circumstances':c.circumstances.model_copy(update={'support_in_budget':'included'})})
    assert derive_context(included,costs(120),EconomicScenario(scenario_ref='base')).effective_budget.amount==100
    ambiguous=c.model_copy(update={'circumstances':c.circumstances.model_copy(update={'support_in_budget':'unknown'})})
    assert derive_context(ambiguous,costs(120),EconomicScenario(scenario_ref='base')).effective_budget is None
    missing=c.model_copy(update={'circumstances':c.circumstances.model_copy(update={'external_support':None})})
    assert derive_context(missing,costs(120),EconomicScenario(scenario_ref='base')).effective_budget is None


def test_eurostudent_cpi_2026_economic_priors_loader():
    from societytwin.candidates.economic_v2 import load_eurostudent_economic_priors_2026
    priors = load_eurostudent_economic_priors_2026()
    assert priors['cpi_metadata']['target_year'] == 2026
    assert priors['cpi_metadata']['factor'] > 1.0
    assert priors['annual_budget_min_2026_try'] < priors['annual_budget_max_2026_try']
    assert priors['monthly_total_costs_mean_cpi_2026_try'] > 20000.0
    cfg = EconomicConfig(budget_mode='empirical_eurostudent_cpi_2026')
    assert cfg.budget_mode == 'empirical_eurostudent_cpi_2026'
