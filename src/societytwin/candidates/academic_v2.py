"""Experimental score enrichment using conditional empirical marginals."""
from __future__ import annotations
import hashlib
import json
import math
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from statistics import NormalDist, mean
from typing import Literal
from pydantic import Field, model_validator
from societytwin.common import canonical_json
from societytwin.national.rng import Stream, STREAM_VERSION, MAX_SEED
from .contracts_v2 import Academic, CohortV2, Contract, EvidenceRef, ExamResult
from .demographics_v2 import load_table, score_thresholds, applicant_counts

VERSION = 'candidate-academic-v1.2'
TYPES = ('TYT','SAY','EA','SOZ','DIL')
COLUMNS = dict(zip(TYPES, ('tyt_cum_candidates','say_cum_candidates','ea_cum_candidates','soz_cum_candidates','dil_cum_candidates')))
NORMAL = NormalDist()

def cholesky(matrix):
    n=len(TYPES)
    if len(matrix)!=n or any(len(row)!=n for row in matrix): raise ValueError('correlation matrix must be 5x5')
    if any(not math.isfinite(x) for row in matrix for x in row): raise ValueError('nonfinite correlation')
    for i in range(n):
        if abs(matrix[i][i]-1)>1e-10: raise ValueError('correlation diagonal must be one')
        for j in range(n):
            if abs(matrix[i][j])>1 or abs(matrix[i][j]-matrix[j][i])>1e-10:
                raise ValueError('correlation matrix must be symmetric in [-1,1]')
    out=[[0.0]*n for _ in range(n)]
    for i in range(n):
        for j in range(i+1):
            residual=matrix[i][j]-sum(out[i][k]*out[j][k] for k in range(j))
            if i==j:
                if residual < -1e-10: raise ValueError('correlation matrix is not positive semidefinite')
                out[i][j]=math.sqrt(max(0.0,residual))
            elif out[j][j] > 1e-12:
                out[i][j]=residual/out[j][j]
            elif abs(residual)>1e-10:
                raise ValueError('correlation matrix is not positive semidefinite')
    return out

class AcademicConfig(Contract):
    version: Literal['academic-config-v1'] = 'academic-config-v1'
    reference_cycle: int = 2026
    allow_cross_cycle_transfer: bool = False
    target_universe: Literal['experimental_synthetic_university_applicants'] = 'experimental_synthetic_university_applicants'
    score_kind: Literal['placement_score_obp_adjusted','raw_exam_score'] = 'placement_score_obp_adjusted'
    availability_model: Literal['independent_experimental'] = 'independent_experimental'
    availability: dict[str, float]
    dependency_version: str = Field(min_length=1)
    correlation: tuple[tuple[float,...],...]
    tail_policy: Literal['conditional_observed_intervals'] = 'conditional_observed_intervals'
    within_bin: Literal['uniform_experimental'] = 'uniform_experimental'
    evidence_sources: dict[str,tuple[str,str]] = Field(default_factory=dict)
    @model_validator(mode='after')
    def check_config(self):
        if set(self.availability) != set(TYPES) or any(not math.isfinite(v) or v < 0 or v > 1 for v in self.availability.values()):
            raise ValueError('availability needs one probability in [0,1] for every score type')
        if self.reference_cycle < 1900 or self.reference_cycle > 9999: raise ValueError('invalid cycle')
        if set(self.evidence_sources)-{'scores','applicants'}: raise ValueError('unknown evidence override')
        cholesky(self.correlation)
        return self

@dataclass(frozen=True)
class Interval:
    low: float
    high: float
    weight: int
    standing_low: int
    standing_high: int

@dataclass(frozen=True)
class Distribution:
    score_type: str
    intervals: tuple[Interval,...]
    observed_interval_count: int
    upper_tail_count: int
    below_lowest_count: None
    lowest_threshold_count: int
    regime: str

def normalize(rows, score_type):
    if score_type not in COLUMNS: raise ValueError('unknown score type')
    column=COLUMNS[score_type]
    if len(rows)<2: raise ValueError('at least two thresholds required')
    ordered=sorted(rows,key=lambda r:r['threshold'])
    if len({r['threshold'] for r in ordered}) != len(ordered): raise ValueError('duplicate thresholds')
    if any(r.get(column) is None for r in ordered): raise ValueError('missing score counts prevent interval normalization')
    if len({r['baraj_regime'] for r in ordered}) != 1: raise ValueError('inconsistent score regimes')
    intervals=[]
    for lo,hi in zip(ordered,ordered[1:]):
        lower=lo[column]; upper=hi[column]
        if lower < upper: raise ValueError('non-monotonic cumulative counts')
        if lower > upper:
            intervals.append(Interval(lo['threshold'], hi['threshold'], lower-upper, upper+1, lower))
    if not intervals: raise ValueError('no observed score interval mass')
    total=sum(i.weight for i in intervals)
    if total != ordered[0][column]-ordered[-1][column]: raise ValueError('inconsistent interval mass')
    return Distribution(score_type,tuple(intervals),total,ordered[-1][column],None,ordered[0][column],ordered[0]['baraj_regime'])

def sample_quantile(dist, u):
    if not 0 <= u < 1: raise ValueError('quantile outside [0,1)')
    cursor=u*dist.observed_interval_count
    for interval in dist.intervals:
        if cursor < interval.weight:
            return interval.low+(cursor/interval.weight)*(interval.high-interval.low), interval
        cursor-=interval.weight
    raise AssertionError('quantile exceeded interval mass')

def _uniform(stream):
    return (stream.next_u64()+0.5)/18446744073709551616.0

def _normal(stream):
    u=max(1e-15,min(1-1e-15,_uniform(stream)))
    return NORMAL.inv_cdf(u)

def _correlation(xs,ys):
    if len(xs)<3: return None
    mx=mean(xs); my=mean(ys)
    num=sum((x-mx)*(y-my) for x,y in zip(xs,ys))
    den=math.sqrt(sum((x-mx)**2 for x in xs)*sum((y-my)**2 for y in ys))
    return num/den if den else None

def enrich(source: CohortV2, cfg: AcademicConfig, root: Path, seed: int):
    if type(seed) is not int or not 0<=seed<=MAX_SEED: raise ValueError('invalid seed')
    if any(c.academic.results or c.academic.availability for c in source.candidates):
        raise ValueError('input cohort is already academically enriched')
    if source.manifest.target_universe != cfg.target_universe:
        raise ValueError('source and academic target universes differ')
    demographic_period = source.manifest.evidence.get('education')
    period = demographic_period.reference_period if demographic_period is not None else None
    if period and period.isdigit() and int(period) != cfg.reference_cycle and not cfg.allow_cross_cycle_transfer:
        raise ValueError('academic and demographic reference cycles differ; explicit transfer required')
    score_table=load_table(root,'scores',source_spec=cfg.evidence_sources.get('scores'))
    applicant_table=load_table(root,'applicants',source_spec=cfg.evidence_sources.get('applicants'))
    selected=[r for r in score_table.rows if r.get('exam_year') == str(cfg.reference_cycle) and r.get('score_kind') == cfg.score_kind]
    if any(r.get('level') != 'national' for r in selected):
        raise ValueError('unexpected score source universe')
    rows=score_thresholds(score_table,cfg.reference_cycle,cfg.score_kind)
    distributions={t:normalize(rows,t) for t in TYPES}
    applicants=applicant_counts(applicant_table,cfg.reference_cycle)
    config=cfg.model_dump(mode='json')
    confighash=hashlib.sha256(canonical_json(config).encode()).hexdigest()
    source_hash=hashlib.sha256(source.model_dump_json().encode('utf8')).hexdigest()
    identity=hashlib.sha256(canonical_json({'source_sha256':source_hash,'config':config,'seed':seed,'version':VERSION,'scores_sha256':score_table.fingerprint,'applicants_sha256':applicant_table.fingerprint,'stream':STREAM_VERSION}).encode()).hexdigest()
    cid='academic-v2-'+identity[:20]
    availability_stream=Stream('candidate-v2:academic-availability:v1',seed)
    latent_stream=Stream('candidate-v2:academic-latent:v1',seed)
    factor=cholesky(cfg.correlation)
    staged=[]
    values={t:[] for t in TYPES}
    patterns=Counter()
    for c in source.candidates:
        available={t: ('available' if availability_stream.random()<cfg.availability[t] else 'unavailable') for t in TYPES}
        z=[_normal(latent_stream) for _ in TYPES]
        latent=[sum(factor[i][j]*z[j] for j in range(i+1)) for i in range(len(TYPES))]
        results=[]
        for i,t in enumerate(TYPES):
            if available[t]!='available': continue
            u=max(0.0,min(math.nextafter(1.0,0.0),NORMAL.cdf(latent[i])))
            value,interval=sample_quantile(distributions[t],u)
            field='placement_score' if cfg.score_kind=='placement_score_obp_adjusted' else 'exam_score'
            results.append(ExamResult(score_type=t,cycle=cfg.reference_cycle,participated=None,
                estimated_rank_lower_bound=interval.standing_low, estimated_rank_upper_bound=interval.standing_high,
                estimated_rank_method='approximate cumulative threshold bracket; not official', **{field:value}))
            values[t].append((c.candidate_id,value))
        patterns['+'.join(t for t in TYPES if available[t]=='available') or 'none']+=1
        staged.append((c,available,results))
    rankmap={}
    for t,items in values.items():
        previous=None; rank=0
        for index,(candidate_id,score) in enumerate(sorted(items,key=lambda x:(-x[1],x[0])),1):
            if score != previous: rank=index
            rankmap[(candidate_id,t)]=rank
            previous=score
    candidates=[]
    for c,available,results in staged:
        results=tuple(r.model_copy(update={'cohort_rank':rankmap[(c.candidate_id,r.score_type)]}) for r in results)
        ac=c.academic.model_copy(update={'availability':available,'results':results,'exam_registration':{'TYT':'unknown','AYT':'unknown','YDT':'unknown'},'exam_attendance':{'TYT':'unknown','AYT':'unknown','YDT':'unknown'}})
        candidates.append(c.model_copy(update={'cohort_id':cid,'academic':ac,'evidence_refs':tuple(c.evidence_refs)+('academic_marginal','academic_availability','academic_dependency','academic_rank')}))
    evidence=dict(source.manifest.evidence)
    for key in ('academic_marginal','academic_availability','academic_dependency','academic_rank'):
        if key in evidence: raise ValueError('source evidence key collision')
    target=cfg.target_universe
    evidence.update({
      'academic_marginal':EvidenceRef(attribute=cfg.score_kind,classification='empirical_marginal',source='scores',source_universe='national candidates with calculated score, conditional on observed thresholds',target_universe=target,reference_period=str(cfg.reference_cycle),method='cumulative differences and experimental uniform within-bin interpolation',model_version=VERSION,assumptions=('exclude upper and unknown lower tails','transfer score marginals to experimental cohort'),validation_status='technical_only'),
      'academic_availability':EvidenceRef(attribute='score_availability',kind='model_assumption',classification='experimental',target_universe=target,reference_period=str(cfg.reference_cycle),method='independent Bernoulli per score type',assumptions=('not examination registration, attendance or formal eligibility',)),
      'academic_dependency':EvidenceRef(attribute='cross_score_relationship',kind='relationship',classification='experimental',target_universe=target,method='Gaussian copula with configured latent correlation matrix',model_version=cfg.dependency_version,assumptions=('not measured joint applicant scores',)),
      'academic_rank':EvidenceRef(attribute='approximate_national_standing_and_cohort_rank',classification='proxy',source='scores',source_universe='score-calculated candidates by score type',target_universe=target,reference_period=str(cfg.reference_cycle),method='threshold-based interval; separate within-cohort competition rank',assumptions=('ties and publication semantics limit rank interpretation',)),
    })
    manifest=source.manifest.model_copy(update={'cohort_id':cid,'generator_version':VERSION,'random_stream_version':STREAM_VERSION,'seed':seed,
        'evidence_fingerprints':{**source.manifest.evidence_fingerprints,'academic_scores':score_table.fingerprint,'academic_applicants':applicant_table.fingerprint},
        'configuration_refs':tuple(source.manifest.configuration_refs)+('academic-sha256:'+confighash,),
        'evidence':evidence,'experimental_assumptions':tuple(source.manifest.experimental_assumptions)+('score availability probabilities are experimental and independent','latent score correlations are experimental','within-bin score distribution is uniform','scores conditional on observed threshold interval; tails excluded') + (('cross-cycle transfer explicitly allowed',) if cfg.allow_cross_cycle_transfer else ()),
        'missing_evidence':tuple(source.manifest.missing_evidence)+('individual multi-score participation and score joint data','official individual ranks','diploma and OBP distributions','unobserved score tails'),
        'lineage':{'source_demographic_cohort_id':source.manifest.cohort_id,'source_demographic_sha256':source_hash,'source_demographic_manifest':source.manifest.model_dump(mode='json'),'academic_seed':seed,'academic_config_sha256':confighash}})
    cohort=CohortV2(manifest=manifest,candidates=tuple(candidates))
    return cohort, report(cohort,cfg,distributions,values,patterns,applicants)

def report(cohort,cfg,dists,values,patterns,applicants):
    n=len(cohort.candidates)
    bins={}
    for t in TYPES:
        d=dists[t]; scored=values[t]; count=len(scored)
        items=[]
        for interval in d.intervals:
            observed=sum(1 for _,x in scored if interval.low <= x < interval.high)
            expected=interval.weight/d.observed_interval_count
            actual=observed/count if count else None
            items.append({'low':interval.low,'high':interval.high,'source_count':interval.weight,'target_probability':expected,'observed_count':observed,'observed_probability':actual,'absolute_deviation':abs(actual-expected) if actual is not None else None,'relative_deviation':(actual-expected)/expected if actual is not None else None,'standard_error':math.sqrt(expected*(1-expected)/count) if count else None})
        bins[t]={'scored_count':count,'source_universe':'calculated scores conditional on observed threshold intervals','observed_interval_count':d.observed_interval_count,'upper_tail_excluded_count':d.upper_tail_count,'lower_tail_count':None,'lowest_threshold_count':d.lowest_threshold_count,'mean':mean(x for _,x in scored) if count else None,'bins':items,'cohort_rank_denominator':count}
    pairwise={}
    maps={t:dict(values[t]) for t in TYPES}
    for i,t in enumerate(TYPES):
        for j in range(i+1,len(TYPES)):
            u=TYPES[j]; ids=sorted(set(maps[t]) & set(maps[u])); pairwise[t+'_'+u]={'n':len(ids),'generated_pearson':_correlation([maps[t][k] for k in ids],[maps[u][k] for k in ids]),'configured_latent_correlation':cfg.correlation[i][j]}
    multi=sum(sum(r.academic.availability[t]=='available' for t in TYPES)>1 for r in cohort.candidates)
    return {'validation_status':'technical and model consistency only; applicant representativeness unestablished','candidate_count':n,'availability_patterns':dict(sorted(patterns.items())),'availability_targets':dict(cfg.availability),'multiple_score_count':multi,'multiple_score_fraction':multi/n,'score_types':bins,'pairwise':pairwise,'national_applicant_counts_context':applicants,'attendance_registration_individual':'unknown','unknown_raw_scores':cfg.score_kind!='raw_exam_score','unknown_placement_scores':cfg.score_kind!='placement_score_obp_adjusted','diploma_obp_observed_national_rank':'unknown','distribution_coverage':'conditional on published intervals; upper tail excluded and below-lowest tail unknown'}
