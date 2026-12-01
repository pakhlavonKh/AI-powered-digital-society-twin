"""Experimental persistent candidate decision profiles; no preference generation."""
from __future__ import annotations
import hashlib, math, statistics
from collections import Counter
from typing import Literal
from pydantic import Field, model_validator
from societytwin.common import canonical_json
from societytwin.national.rng import Stream, STREAM_VERSION, MAX_SEED
from .contracts_v2 import Contract, CohortV2, CandidateV2, Behavior, Priorities, EvidenceRef, Money
from .economic_v2 import EconomicScenario, _compatible

VERSION='candidate-intelligence-v1.0'
TAXONOMY='candidate-subjects-v1'
SUBJECTS=('agriculture','arts','business','education','engineering','health','humanities','law','natural_sciences','social_sciences','technology','other')
FACTORS=('subject_fit','affordability','location','selectivity','language')
TRAITS=('financial_response_sensitivity','relocation_flexibility','subject_flexibility','admission_uncertainty_tolerance')

class IntelligenceConfig(Contract):
    version: Literal['intelligence-config-v1']='intelligence-config-v1'
    reference_cycle: int = Field(default=2026,ge=1900,le=9999)
    priority_mode: Literal['conditional','unconditional','unknown']='conditional'
    behavior_distribution: Literal['beta_2_2']='beta_2_2'
    interest_mode: Literal['experimental','unknown']='experimental'
    budget_reference: float = Field(default=300000,gt=0)
    budget_currency: Literal['TRY']='TRY'
    variation: float = Field(default=.5,ge=0,le=5)
    budget_coefficient: float = Field(default=1,ge=0,le=5)
    relocation_coefficient: float = Field(default=.5,ge=0,le=5)
    subject_coefficient: float = Field(default=.5,ge=0,le=5)
    response_coefficient: float = Field(default=1,ge=0,le=5)
    intercepts: dict[str,float] = Field(default_factory=lambda:{k:0.0 for k in FACTORS})
    @model_validator(mode='after')
    def validate_config(self):
        if set(self.intercepts)!=set(FACTORS) or any(abs(x)>20 for x in self.intercepts.values()): raise ValueError('intercepts must contain the five finite factors in [-20,20]')
        return self

def _hash(value): return hashlib.sha256(value.encode('utf8')).hexdigest()
def _softmax(logits):
    maximum=max(logits.values()); v={k:math.exp(logits[k]-maximum) for k in FACTORS}; total=sum(v.values())
    return {k:v[k]/total for k in FACTORS}
def _stream(name,seed,candidate_id): return Stream('candidate-v2:intelligence:v1:'+name+':'+candidate_id,seed)
def _normal(stream):
    return statistics.NormalDist().inv_cdf(min(1-1e-15,max(1e-15,stream.random())))
def make_profile(candidate,cfg,seed):
    values={}
    for k in TRAITS:
        stream=_stream('behavior:'+k,seed,candidate.candidate_id)
        values[k]=sorted(stream.random() for _ in range(3))[1]
    behavior=Behavior(**values)
    interests=tuple(_stream('interests',seed,candidate.candidate_id).shuffle(list(SUBJECTS))[:3]) if cfg.interest_mode=='experimental' else ()
    affinities=dict(zip(interests,(1.0,.6,.3))) if interests else None
    weights=None
    if cfg.priority_mode!='unknown':
        logits={k:cfg.intercepts[k]+cfg.variation*_normal(_stream('priority:'+k,seed,candidate.candidate_id)) for k in FACTORS}
        if cfg.priority_mode=='conditional':
            budget=candidate.circumstances.annual_education_budget
            if budget is not None:
                if budget.currency!=cfg.budget_currency or budget.period!='annual' or budget.reference_period not in (str(cfg.reference_cycle),f'{cfg.reference_cycle}-{cfg.reference_cycle+1}'):
                    raise ValueError('priority budget currency or reference period mismatch')
                logits['affordability']+=cfg.budget_coefficient*max(0,min(1,1-budget.amount/cfg.budget_reference))
            logits['location']+=cfg.relocation_coefficient*(1-behavior.relocation_flexibility)
            logits['subject_fit']+=cfg.subject_coefficient*(1-behavior.subject_flexibility)
        weights=_softmax(logits)
    priorities=Priorities(interests=interests,interest_affinities=affinities,taxonomy_version=TAXONOMY,weights=weights,complete=weights is not None,model_version=VERSION,evidence_refs=('intelligence_behavior','intelligence_interests','intelligence_priorities','intelligence_unknown'),assumption_refs=('experimental-not-calibrated',))
    return behavior,priorities

def enrich_intelligence(source,cfg,seed):
    if type(seed) is not int or not 0<=seed<=MAX_SEED: raise ValueError('invalid seed')
    if not source.manifest.generator_version.startswith('candidate-economic-'): raise ValueError('requires economic cohort')
    if any(c.behavior is not None or c.priorities is not None for c in source.candidates): raise ValueError('refusing to overwrite profiles')
    if source.manifest.target_universe!='experimental_synthetic_university_applicants': raise ValueError('universe mismatch')
    sourcehash=_hash(source.model_dump_json()); config=cfg.model_dump(mode='json'); confighash=_hash(canonical_json(config))
    cid='intelligence-v2-'+_hash(canonical_json({'source_sha256':sourcehash,'config':config,'seed':seed,'version':VERSION,'stream':STREAM_VERSION}))[:20]
    refs=('intelligence_behavior','intelligence_interests','intelligence_priorities','intelligence_unknown','intelligence_response')
    evidence=dict(source.manifest.evidence)
    if set(refs)&set(evidence): raise ValueError('evidence collision')
    for key,classification,method in [('intelligence_behavior','experimental','independent beta(2,2) traits'),('intelligence_interests','experimental','uniform ordered subject draws'),('intelligence_priorities','experimental','conditional logistic normal'),('intelligence_unknown','unknown','geographic and language preference not observed'),('intelligence_response','experimental','budget shock and financial sensitivity')]:
        evidence[key]=EvidenceRef(attribute=key,classification=classification,target_universe=source.manifest.target_universe,reference_period=str(cfg.reference_cycle),method=method,model_version=VERSION,configuration_version=cfg.version,assumptions=('not calibrated to observed applicant behavior',))
    candidates=[]
    for c in source.candidates:
        b,p=make_profile(c,cfg,seed)
        candidates.append(c.model_copy(update={'cohort_id':cid,'behavior':b,'priorities':p,'evidence_refs':c.evidence_refs+refs}))
    manifest=source.manifest.model_copy(update={'cohort_id':cid,'generator_version':VERSION,'seed':seed,'random_stream_version':STREAM_VERSION,'configuration_refs':source.manifest.configuration_refs+('intelligence-sha256:'+confighash,),'evidence':evidence,'experimental_assumptions':source.manifest.experimental_assumptions+('behavior, interests, priorities and response are uncalibrated experimental assumptions',),'missing_evidence':source.manifest.missing_evidence+('individual interests, preference priorities and behavioral responses','preferred language and province'),'lineage':{'source_economic_cohort_id':source.manifest.cohort_id,'source_economic_sha256':sourcehash,'source_economic_manifest':source.manifest.model_dump(mode='json'),'intelligence_config_sha256':confighash,'behavior_version':VERSION,'interest_version':VERSION,'priority_version':VERSION,'taxonomy_version':TAXONOMY,'seed':seed,'validation_status':'structural'}})
    cohort=CohortV2(manifest=manifest,candidates=tuple(candidates))
    return cohort,diagnostics(cohort,cfg)

def _stats(vals):
    vals=sorted(vals)
    if not vals: return {'count':0}
    def q(x):
        pos=(len(vals)-1)*x; lo=int(pos); hi=min(lo+1,len(vals)-1); return vals[lo]+(vals[hi]-vals[lo])*(pos-lo)
    return {'count':len(vals),'mean':statistics.mean(vals),'median':statistics.median(vals),'min':vals[0],'max':vals[-1],'p10':q(.1),'p90':q(.9)}
def _corr(pairs):
    if len(pairs)<2: return None
    try: return statistics.correlation([a for a,b in pairs],[b for a,b in pairs])
    except statistics.StatisticsError: return None

def diagnostics(cohort,cfg):
    cs=cohort.candidates
    traits={k:{**_stats([getattr(c.behavior,k) for c in cs if c.behavior and getattr(c.behavior,k) is not None]),'missing':sum(not c.behavior or getattr(c.behavior,k) is None for c in cs),'configured':'beta(2,2), theoretical mean 0.5','evidence':'experimental'} for k in TRAITS}
    primary=Counter(c.priorities.interests[0] for c in cs if c.priorities and c.priorities.interests)
    secondary=Counter(s for c in cs if c.priorities for s in c.priorities.interests[1:])
    complete=[c for c in cs if c.priorities and c.priorities.complete]
    priorities={k:_stats([c.priorities.weights[k] for c in complete]) for k in FACTORS}
    return {'n':len(cs),'traits':traits,'interests':{'primary_counts':dict(primary),'secondary_counts':dict(secondary),'unknown':sum(not c.priorities or not c.priorities.interests for c in cs),'unique_profiles':len({c.priorities.interests for c in cs if c.priorities}),'configured_primary_probability':1/len(SUBJECTS),'affinities':[1,.6,.3]},'priorities':priorities,'complete':len(complete),'top_factor':dict(Counter(max(FACTORS,key=lambda k:c.priorities.weights[k]) for c in complete)),'associations':{'budget_affordability':_corr([(c.circumstances.annual_education_budget.amount,c.priorities.weights['affordability']) for c in complete if c.circumstances.annual_education_budget]),'relocation_location':_corr([(c.behavior.relocation_flexibility,c.priorities.weights['location']) for c in complete]),'subject_flexibility_fit':_corr([(c.behavior.subject_flexibility,c.priorities.weights['subject_fit']) for c in complete])},'unknown_preferred_province':sum(c.priorities.preferred_province is None for c in complete),'unknown_preferred_language':sum(c.priorities.preferred_language is None for c in complete),'interpretation':'experimental configuration consequences, not empirical validation'}

class DecisionInput(Contract):
    candidate: CandidateV2
    baseline_cohort_id: str
    scenario: EconomicScenario
    decision_date: str
    reference_cycle: int
    effective_budget: Money | None
    effective_priorities: Priorities | None
    response_status: str
    response_mode: Literal['circumstances_only','behavioral_response']
    configuration: IntelligenceConfig
    provenance: tuple[str,...]

def decision_input(candidate,scenario,cfg,*,decision_date,mode='behavioral_response'):
    from datetime import date
    parsed=date.fromisoformat(decision_date)
    if parsed.year>cfg.reference_cycle: raise ValueError('decision date after reference cycle')
    if scenario.tuition_change_pct or scenario.living_cost_change_pct: raise ValueError('program-specific cost changes require economic program context')
    if scenario.additional_grant and (scenario.additional_grant.period!='annual' or scenario.additional_grant.currency!=cfg.budget_currency or scenario.additional_grant.reference_period not in (str(cfg.reference_cycle), f'{cfg.reference_cycle}-{cfg.reference_cycle+1}')): raise ValueError('grant units or reference period mismatch')
    if mode not in ('circumstances_only','behavioral_response'): raise ValueError('invalid scenario mode')
    budget=candidate.circumstances.annual_education_budget
    grant=scenario.additional_grant
    if grant and budget: _compatible(budget,grant)
    support=candidate.circumstances
    funds=budget
    if support.support_in_budget=='additional':
        if budget is None or support.family_contribution is None or support.external_support is None: funds=None
        elif support.need_aid_grant is not None: raise ValueError('additional support requires need-aid reconciliation')
        else:
            _compatible(budget,support.family_contribution); _compatible(budget,support.external_support)
            funds=budget.model_copy(update={'amount':round(budget.amount+support.family_contribution.amount+support.external_support.amount,2)})
    elif support.support_in_budget=='unknown' and (support.family_contribution is not None or support.external_support is not None): funds=None
    effective=None if funds is None else funds.model_copy(update={'amount':round(funds.amount*(1+scenario.budget_change_pct/100)+(grant.amount if grant else 0),2)})
    priorities=candidate.priorities
    status='circumstances_only' if mode=='circumstances_only' else 'applied'
    if mode=='behavioral_response':
        if funds is None: status='unavailable_unknown_budget'
        elif funds.amount==0 and effective.amount>0: status='unavailable_zero_baseline_budget'
        elif not priorities or not priorities.complete or not candidate.behavior or candidate.behavior.financial_response_sensitivity is None: status='unavailable_profile'
        else:
            shock=0 if funds.amount==0 else max(-10,min(1,(funds.amount-effective.amount)/funds.amount))
            delta=cfg.response_coefficient*candidate.behavior.financial_response_sensitivity*shock
            weights=dict(priorities.weights)
            weights['affordability']*=math.exp(delta)
            total=sum(weights.values()); weights={k:weights[k]/total for k in FACTORS}
            priorities=priorities.model_copy(update={'weights':weights})
    return DecisionInput(candidate=candidate,baseline_cohort_id=candidate.cohort_id,scenario=scenario,decision_date=decision_date,reference_cycle=cfg.reference_cycle,effective_budget=effective,effective_priorities=priorities,response_status=status,response_mode=mode,configuration=cfg,provenance=('intelligence_response','experimental-not-calibrated'))
