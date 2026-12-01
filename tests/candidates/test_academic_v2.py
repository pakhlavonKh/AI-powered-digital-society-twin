import json
from pathlib import Path
import pytest
from pydantic import ValidationError
from societytwin.candidates.academic_v2 import TYPES, AcademicConfig, cholesky, normalize, sample_quantile, enrich
from societytwin.candidates.contracts_v2 import Academic, CohortV2, ExamResult

ROOT=Path('data/raw/candidate-v2')
DEM=Path('data/processed/candidates/v2-demographics-v23-1000.json')


def config(rho=0):
    return AcademicConfig(availability=dict(zip(TYPES,[.95,.5,.55,.45,.08])),dependency_version='fixture',
        correlation=tuple(tuple(1 if i==j else rho for j in range(5)) for i in range(5)))


def source():
    return CohortV2.model_validate(json.loads(DEM.read_text(encoding='utf8'))['cohort'])


def row(threshold, value):
    return {'threshold':threshold,'tyt_cum_candidates':value,'baraj_regime':'test'}


def test_interval_normalization_and_rank_brackets():
    dist=normalize([row(100,100),row(200,60),row(300,10)],'TYT')
    assert dist.observed_interval_count==90 and dist.upper_tail_count==10 and dist.below_lowest_count is None
    value,interval=sample_quantile(dist,0.1)
    assert 100 <= value < 200 and (interval.standing_low,interval.standing_high)==(61,100)
    value,interval=sample_quantile(dist,0.9)
    assert 200 <= value < 300 and (interval.standing_low,interval.standing_high)==(11,60)
    with pytest.raises(ValueError): normalize([row(100,5),row(200,6)],'TYT')
    with pytest.raises(ValueError): normalize([row(100,None),row(200,6)],'TYT')
    with pytest.raises(ValueError): normalize([row(100,7),row(100,6)],'TYT')
    with pytest.raises(ValueError): sample_quantile(dist,1)


def test_invalid_matrices_and_probabilities():
    assert len(cholesky(config(.4).correlation))==5
    with pytest.raises(ValidationError): config(1.1)
    matrix=[[1 if i==j else 0 for j in range(5)] for i in range(5)]
    matrix[0][1]=.4
    with pytest.raises(ValidationError): AcademicConfig(availability={k:.5 for k in TYPES},dependency_version='x',correlation=matrix)
    matrix=[[1 if i==j else -.9 for j in range(5)] for i in range(5)]
    with pytest.raises(ValidationError): AcademicConfig(availability={k:.5 for k in TYPES},dependency_version='x',correlation=matrix)
    with pytest.raises(ValidationError): AcademicConfig(availability={'SAY':2},dependency_version='x',correlation=config().correlation)


def test_score_availability_and_rank_semantics():
    with pytest.raises(ValidationError): Academic(availability={'SAY':'available'},results=())
    with pytest.raises(ValidationError): ExamResult(score_type='SAY',cycle=2026,estimated_rank_lower_bound=10)
    with pytest.raises(ValidationError): ExamResult(score_type='SAY',cycle=2026,estimated_rank_lower_bound=20,estimated_rank_upper_bound=10)


@pytest.mark.skipif(not DEM.exists() or not ROOT.exists(),reason='real input not provisioned')
def test_real_enrichment_preserves_lineage_and_is_reproducible():
    original=source()
    before=original.model_dump_json()
    a,report=enrich(original,config(.45),ROOT,42)
    b,report2=enrich(original,config(.45),ROOT,42)
    assert a.model_dump_json()==b.model_dump_json() and report==report2
    assert original.model_dump_json()==before
    assert a.manifest.lineage['source_demographic_cohort_id']==original.manifest.cohort_id
    assert a.manifest.cohort_id!=original.manifest.cohort_id
    assert report['multiple_score_count'] > 500
    assert all(x.candidate_id==y.candidate_id and x.demographics==y.demographics for x,y in zip(a.candidates,original.candidates))
    for c in a.candidates:
        assert c.behavior is None and c.priorities is None
        assert all(v=='unknown' for v in c.academic.exam_attendance.values())
        for r in c.academic.results:
            assert r.participated is None and r.exam_score is None and r.placement_score is not None
            assert r.observed_national_rank is None and r.estimated_national_rank is None
            assert r.estimated_rank_lower_bound<=r.estimated_rank_upper_bound and r.cohort_rank>0
    with pytest.raises(ValueError,match='already'): enrich(a,config(),ROOT,42)


@pytest.mark.skipif(not DEM.exists() or not ROOT.exists(),reason='real input not provisioned')
def test_independent_and_correlated_marginals_and_matched_availability():
    src=source()
    a,ra=enrich(src,config(0),ROOT,42)
    b,rb=enrich(src,config(.45),ROOT,42)
    assert ra['availability_patterns']==rb['availability_patterns']
    assert rb['pairwise']['SAY_EA']['generated_pearson'] > ra['pairwise']['SAY_EA']['generated_pearson']+.15
    for r in (ra,rb):
        for st in TYPES:
            info=r['score_types'][st]
            assert abs(sum(x['target_probability'] for x in info['bins'])-1)<1e-12
            assert max(x['absolute_deviation'] for x in info['bins']) < .13
            assert info['upper_tail_excluded_count']>0 and info['lower_tail_count'] is None


@pytest.mark.skipif(not DEM.exists() or not ROOT.exists(),reason='real input not provisioned')
def test_source_cycle_mismatch_is_not_silent():
    cfg=config().model_copy(update={'reference_cycle':2025})
    with pytest.raises(ValueError,match='reference cycles differ'):
        enrich(source(),cfg,ROOT,42)


@pytest.mark.skipif(not DEM.exists() or not ROOT.exists(),reason='real input not provisioned')
def test_different_seed_changes_results_and_rank_order():
    src=source()
    a,report=enrich(src,config(.45),ROOT,42)
    b,_=enrich(src,config(.45),ROOT,43)
    assert a.manifest.cohort_id != b.manifest.cohort_id
    assert any(x.academic.availability != y.academic.availability for x,y in zip(a.candidates,b.candidates))
    for st in TYPES:
        scored=sorted((r.placement_score,r.cohort_rank,r.estimated_rank_lower_bound,r.estimated_rank_upper_bound)
            for c in a.candidates for r in c.academic.results if r.score_type==st)
        assert len(scored)==report['score_types'][st]['cohort_rank_denominator']
        for lower,higher in zip(scored,scored[1:]):
            assert lower[1]>=higher[1]
            assert lower[2]>=higher[2] and lower[3]>=higher[3]
            if lower[0]==higher[0]: assert lower[1]==higher[1]
