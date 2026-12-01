import json
from pathlib import Path
import pytest
from pydantic import ValidationError
from societytwin.candidates.demographics_v2 import (DemographicConfig, Table, age_sex_distribution, province_distribution, count, load_table, build_cohort, score_thresholds)

ROOT = Path('data/raw/candidate-v2')


def test_invalid_and_missing_counts():
    for value in ('', '-1', 'abc', '1.1'):
        with pytest.raises(ValueError): count(value, 'test')
    assert count('0','test') == 0


def test_age_sex_duplicate_total_and_universe():
    cfg = DemographicConfig(allow_transfer=True)
    row = {'academic_year':'2025-2026','degree_level':'Lisans','education_modality':'Orgun','age_code':'18','male_new_entrants':'2','female_new_entrants':'3','total_new_entrants':'5'}
    other = {**row, 'degree_level':'OnLisans'}
    aggregate = {**row, 'degree_level':'Total_All_Levels', 'male_new_entrants':'1000'}
    rest = tuple({**r, 'age_code':a, 'male_new_entrants':'0','female_new_entrants':'0','total_new_entrants':'0'} for a in ['UNDER_16','65_PLUS']+[str(i) for i in range(16,65) if i != 18] for r in (row,other))
    full=(row,other,aggregate)+rest
    dist = age_sex_distribution(Table('fixture','hash',full), cfg)
    assert dist == [('18','female',6),('18','male',4)]
    with pytest.raises(ValueError, match='duplicate'): age_sex_distribution(Table('f','h',full+(row,)),cfg)
    with pytest.raises(ValueError,match='does not match'): age_sex_distribution(Table('f','h',({**row,'total_new_entrants':'6'},)+full[1:]),cfg)
    with pytest.raises(ValueError,match='unavailable'): age_sex_distribution(Table('f','h',({**row,'academic_year':'2023-2024'},)),cfg)


def test_provinces_validate_and_subset():
    cfg=DemographicConfig(allow_transfer=True,origin_scope=('06',))
    row={'graduation_academic_year':'2024-2025','nuts3_code':'TR510','province_name':'Ankara','total_hs_graduates':'5','male_hs_graduates':'2','female_hs_graduates':'3'}
    assert province_distribution(Table('fixture','hash',(row,)),cfg) == [('06',5)]
    with pytest.raises(ValueError,match='duplicate'): province_distribution(Table('f','h',(row,row)),cfg)
    with pytest.raises(ValueError,match='conflicting'): province_distribution(Table('f','h',({**row,'nuts3_code':'TR100'},)),cfg)


def test_explicit_policy_and_fallback(tmp_path):
    with pytest.raises(ValidationError): DemographicConfig()
    cfg=DemographicConfig(mode='experimental_fallback',fallback_version='fixture-v1',fallback_age_sex=((19,'female',1),(21,'male',1)),fallback_provinces=(('06',1),),missing_policy='unknown')
    first,report=build_cohort(300,42,cfg,tmp_path)
    second,_=build_cohort(300,42,cfg,tmp_path)
    other,_=build_cohort(300,43,cfg,tmp_path)
    assert first.model_dump_json() == second.model_dump_json()
    assert first.candidates[0].cohort_id != other.candidates[0].cohort_id
    assert set(report['fallbacks']) == {'age_sex','province'}
    assert first.manifest.evidence['age_sex'].classification == 'experimental'
    assert all(x.academic.results == () and x.behavior is None and x.priorities is None for x in first.candidates)
    assert abs(sum(c.demographics.sex == 'female' for c in first.candidates)/300 - .5) < .12
    assert all(c.demographics.home_province == '06' and c.demographics.applicant_status is None for c in first.candidates)
    assert 'not validation' in report['validation_scope']


def test_missing_evidence_unknown_and_invalid_scope(tmp_path):
    cfg=DemographicConfig(mode='evidence_required',missing_policy='unknown')
    cohort, diag=build_cohort(2,1,cfg,tmp_path)
    assert all(c.demographics.age is None and c.demographics.home_province is None for c in cohort.candidates)
    assert set(diag['missing_evidence']) == {'entrant_age_sex','province_graduates'}
    with pytest.raises(ValidationError): DemographicConfig(allow_transfer=True,origin_scope=('99',))


def test_hash_and_schema(tmp_path):
    (tmp_path/'yok_entrant_age_gender_2025_2026.csv').write_text('wrong,header\na,b\n',encoding='utf8')
    with pytest.raises(ValueError, match='fingerprint'): load_table(tmp_path,'entrant_age_sex')
    t=load_table(tmp_path,'entrant_age_sex',verify_hash=False)
    with pytest.raises(ValueError): age_sex_distribution(t,DemographicConfig(allow_transfer=True))


def test_score_table_monotonicity():
    rows=({'exam_year':'2026','score_kind':'raw_exam_score','score_threshold_min':'500','tyt_cum_candidates':'3','say_cum_candidates':'','soz_cum_candidates':'','ea_cum_candidates':'','dil_cum_candidates':'','baraj_regime':'new'},
    {'exam_year':'2026','score_kind':'raw_exam_score','score_threshold_min':'480','tyt_cum_candidates':'2','say_cum_candidates':'','soz_cum_candidates':'','ea_cum_candidates':'','dil_cum_candidates':'','baraj_regime':'new'})
    with pytest.raises(ValueError,match='non-monotonic'): score_thresholds(Table('f','h',rows),2026,'raw_exam_score')
    with pytest.raises(ValueError,match='unavailable'): score_thresholds(Table('f','h',rows),2025,'raw_exam_score')


@pytest.mark.skipif(not ROOT.exists(),reason='authorized evidence not provisioned')
def test_real_inputs_and_reproducibility():
    cfg=DemographicConfig(allow_transfer=True,origin_scope=('06','34'))
    a,diag=build_cohort(1000,42,cfg,ROOT)
    b,_=build_cohort(1000,42,cfg,ROOT)
    assert a.model_dump_json() == b.model_dump_json()
    assert {c.demographics.home_province for c in a.candidates} <= {'06','34'}
    assert a.manifest.evidence['age_sex'].classification == 'statistical_transfer'
    assert len(a.candidates)==1000 and len(diag['age_sex']) > 0
    assert len(score_thresholds(load_table(ROOT,'scores'),2026,'raw_exam_score')) == 21


@pytest.mark.skipif(not ROOT.exists(), reason='authorized evidence not provisioned')
def test_real_education_denominators_are_distinct():
    from societytwin.candidates.demographics_v2 import education_status_distribution, school_cohort_distribution, applicant_counts
    table=load_table(ROOT,'graduation_status')
    counts=[sum(n for _,n in education_status_distribution(table,2026,metric)) for metric in ('score_calculated','applied_for_placement','placed_total')]
    assert counts == [2187747,1279439,730854]
    with pytest.raises(ValueError,match='unavailable'): education_status_distribution(table,2025,'placed_total')
    assert sum(n for _,n in school_cohort_distribution(load_table(ROOT,'school_cohorts'),'2025-2026')) == 948369
    assert applicant_counts(load_table(ROOT,'applicants'),2026)['basvuran_aday']['tyt_count'] == 2425627
    cfg=DemographicConfig(allow_transfer=True,education_strategy='graduation_status_preference_applicants')
    cohort,diag=build_cohort(1000,42,cfg,ROOT)
    assert all(c.demographics.educational_background and c.demographics.applicant_status is None for c in cohort.candidates)
    assert cohort.manifest.evidence['education'].classification == 'statistical_transfer'
    assert len(diag['education']) == 5


def test_versioned_configurable_evidence_source(tmp_path):
    import hashlib
    raw=b'a,b\n1,2\n'
    (tmp_path/'next.csv').write_bytes(raw)
    digest=hashlib.sha256(raw).hexdigest()
    cfg=DemographicConfig(allow_transfer=True,evidence_sources={'entrant_age_sex':('next.csv',digest)})
    assert load_table(tmp_path,'entrant_age_sex',source_spec=cfg.evidence_sources['entrant_age_sex']).fingerprint == digest
    with pytest.raises(ValidationError): DemographicConfig(allow_transfer=True,evidence_sources={'entrant_age_sex':('../escape.csv',digest)})
    with pytest.raises(ValueError,match='fingerprint'): load_table(tmp_path,'entrant_age_sex',source_spec=('next.csv','0'*64))
