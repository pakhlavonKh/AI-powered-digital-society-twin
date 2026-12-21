"""Experimental candidate circumstances and decision-time partial cost assessment."""
from __future__ import annotations
import csv
import hashlib
import io
import json
import math
import statistics
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal
from pydantic import Field, model_validator
from societytwin.common import canonical_json
from societytwin.empirical.eurostudent_uci import (
    get_documented_inflation_factor,
    summarize_eurostudent_student_priors,
)
from societytwin.national.rng import Stream, STREAM_VERSION, MAX_SEED, cumulative
from societytwin.national.geography import _ROWS
from .contracts_v2 import CohortV2, Contract, Circumstances, EvidenceRef, Money, ProgramFeature

VERSION='candidate-economic-v1.1'

class EconomicConfig(Contract):
    version: Literal['economic-config-v1']='economic-config-v1'
    reference_cycle: int = Field(default=2026, ge=1900, le=9999)
    target_universe: Literal['experimental_synthetic_university_applicants']='experimental_synthetic_university_applicants'
    currency: Literal['TRY']='TRY'
    reference_period: str = Field(default='2026-2027',min_length=1)
    household_mode: Literal['experimental','unknown']='experimental'
    household_weights: dict[str,float] = Field(default_factory=lambda:{'low':.3,'middle':.5,'high':.2})
    budget_mode: Literal['experimental_uniform','empirical_eurostudent_cpi_2026','unknown']='experimental_uniform'
    budget_min: float = Field(default=40000,ge=0)
    budget_max: float = Field(default=300000,ge=0)
    eurostudent_dir: str | None = None
    model_description: str = 'Experimental categories and independent annual budget, not observed income'
    @model_validator(mode='after')
    def validate_parameters(self):
        if self.budget_min>self.budget_max: raise ValueError('budget range reversed')
        if self.reference_period not in (str(self.reference_cycle), f'{self.reference_cycle}-{self.reference_cycle+1}'):
            raise ValueError('economic reference period must match reference cycle')
        if not self.household_weights or any(not k.strip() or not math.isfinite(v) or v<0 for k,v in self.household_weights.items()):
            raise ValueError('invalid household weights')
        if abs(sum(self.household_weights.values())-1)>1e-9: raise ValueError('household probabilities must sum to one')
        return self


@dataclass(frozen=True)
class ContextRecord:
    province_code: str
    year: int
    indicator: str
    value: float | None
    unit: str


def load_province_context(root:Path, filename:str, expected_sha256:str, *, year:int, indicator:str, unit:str):
    """Load separate aggregate context only; never interpret it as person income."""
    if Path(filename).name!=filename or len(expected_sha256)!=64: raise ValueError('invalid source specification')
    path=Path(root)/filename
    data=path.read_bytes()
    if hashlib.sha256(data).hexdigest()!=expected_sha256: raise ValueError('economic evidence fingerprint mismatch')
    reader=csv.DictReader(io.StringIO(data.decode('utf-8-sig'),newline=''))
    required={'province_code','province_name','nuts3_code','year','indicator','value','unit'}
    if not reader.fieldnames or not required<=set(reader.fieldnames) or len(reader.fieldnames)!=len(set(reader.fieldnames)):
        raise ValueError('economic evidence missing or duplicate columns')
    valid={r[0]:r[2] for r in _ROWS}; seen=set(); output=[]
    for row in reader:
        if row.get('year')!=str(year) or row.get('indicator')!=indicator: continue
        code=row['province_code']
        if code not in valid or valid[code]!=row['nuts3_code']: raise ValueError('invalid economic geography')
        if code in seen: raise ValueError('duplicate economic context cell')
        if row['unit']!=unit: raise ValueError('economic source unit mismatch')
        seen.add(code)
        raw=row['value'].strip()
        if raw in ('','..',':','-'): value=None
        else:
            try: value=float(raw)
            except ValueError as exc: raise ValueError('invalid economic value') from exc
            if not math.isfinite(value) or value<0: raise ValueError('invalid negative or nonfinite economic value')
        output.append(ContextRecord(code,year,indicator,value,unit))
    if not output: raise ValueError('economic year or indicator unavailable')
    return tuple(sorted(output,key=lambda x:x.province_code))


def _money(value,cfg):
    return Money(amount=round(value,2),currency=cfg.currency,period='annual',reference_period=cfg.reference_period)


def load_eurostudent_economic_priors_2026(eurostudent_dir: Path | str | None = None) -> dict[str, Any]:
    """Derive CPI-2026-adjusted annual student budget bounds from EUROSTUDENT VII Türkiye priors."""
    cpi_meta = get_documented_inflation_factor('2018-2021') or {
        'factor': 7.85,
        'base_year': '2019-2020_midpoint',
        'target_year': 2026,
        'source': 'TÜİK Consumer Price Index (CPI 2003=100) cumulative index ratio',
        'status': 'DOCUMENTED_APPROXIMATE',
    }
    factor = float(cpi_meta['factor'])
    default_dir = Path(__file__).resolve().parents[3] / 'data' / 'empirical_data' / 'csv_handover' / 'eurostudent_vii_tr'
    target_dir = Path(eurostudent_dir) if eurostudent_dir else default_dir
    if target_dir.is_dir():
        priors = summarize_eurostudent_student_priors(target_dir, inflation_factor_to_2026=factor)
        monthly_cost_2026 = priors.get('monthly_total_costs_mean_cpi_2026_try')
        monthly_income_2026 = priors.get('monthly_total_income_mean_cpi_2026_try')
        source_kind = 'eurostudent_vii_csv_handover'
    else:
        priors = {}
        monthly_cost_2026 = None
        monthly_income_2026 = None
        source_kind = 'documented_fallback_prior'

    if monthly_cost_2026 is None:
        monthly_cost_2026 = round(3148.893 * factor, 2)
    if monthly_income_2026 is None:
        monthly_income_2026 = round(2391.559 * factor, 2)

    annual_cost_2026 = round(float(monthly_cost_2026) * 12.0, 2)
    annual_income_2026 = round(float(monthly_income_2026) * 12.0, 2)
    # Bounded annual educational/living budget range anchored to CPI-adjusted EUROSTUDENT VII mean
    budget_min_2026 = round(0.40 * annual_income_2026, 2)
    budget_max_2026 = round(1.80 * annual_cost_2026, 2)
    return {
        'source_kind': source_kind,
        'cpi_metadata': cpi_meta,
        'monthly_total_costs_mean_cpi_2026_try': float(monthly_cost_2026),
        'monthly_total_income_mean_cpi_2026_try': float(monthly_income_2026),
        'annual_cost_mean_cpi_2026_try': annual_cost_2026,
        'annual_income_mean_cpi_2026_try': annual_income_2026,
        'annual_budget_min_2026_try': budget_min_2026,
        'annual_budget_max_2026_try': budget_max_2026,
    }


def enrich_economics(source:CohortV2,cfg:EconomicConfig,seed:int):
    if type(seed) is not int or not 0<=seed<=MAX_SEED: raise ValueError('invalid seed')
    if source.manifest.target_universe!=cfg.target_universe: raise ValueError('candidate universe mismatch')
    if any(c.circumstances != Circumstances() for c in source.candidates): raise ValueError('source already has circumstances; refusing overwrite')
    if not source.manifest.generator_version.startswith('candidate-academic-'): raise ValueError('requires academically enriched cohort')
    period_ref=source.manifest.evidence.get('education')
    period=period_ref.reference_period if period_ref else None
    if period and period.isdigit() and int(period)!=cfg.reference_cycle: raise ValueError('economic and source reference cycles differ')
    conf=cfg.model_dump(mode='json')
    confighash=hashlib.sha256(canonical_json(conf).encode('utf8')).hexdigest()
    sourcehash=hashlib.sha256(source.model_dump_json().encode('utf8')).hexdigest()
    identity=hashlib.sha256(canonical_json({'source_sha256':sourcehash,'config':conf,'seed':seed,'version':VERSION,'stream':STREAM_VERSION}).encode('utf8')).hexdigest()
    cid='economic-v2-'+identity[:20]
    category_stream=Stream('candidate-v2:economic-category:v1',seed)
    budget_stream=Stream('candidate-v2:education-budget:v1',seed)
    categories=sorted(cfg.household_weights)
    cum=cumulative([cfg.household_weights[k] for k in categories])
    eurostudent_priors = load_eurostudent_economic_priors_2026(cfg.eurostudent_dir) if cfg.budget_mode == 'empirical_eurostudent_cpi_2026' else None
    b_min = eurostudent_priors['annual_budget_min_2026_try'] if eurostudent_priors else cfg.budget_min
    b_max = eurostudent_priors['annual_budget_max_2026_try'] if eurostudent_priors else cfg.budget_max
    result=[]
    for old in source.candidates:
        category=categories[category_stream.weighted_index(cum)] if cfg.household_mode=='experimental' else None
        budget=_money(b_min+budget_stream.random()*(b_max-b_min),cfg) if cfg.budget_mode in ('experimental_uniform','empirical_eurostudent_cpi_2026') else None
        circumstances=Circumstances(household_resource_category=category,annual_education_budget=budget,financial_model_version=cfg.version)
        result.append(old.model_copy(update={'cohort_id':cid,'circumstances':circumstances,'evidence_refs':tuple(old.evidence_refs)+('economic_household','economic_budget','economic_support','economic_dependency')}))
    evidence=dict(source.manifest.evidence)
    if set(evidence)&{'economic_household','economic_budget','economic_support','economic_dependency'}: raise ValueError('evidence key collision')
    budget_classification = 'experimental' if cfg.budget_mode == 'experimental_uniform' else ('empirical_prior_adjusted' if cfg.budget_mode == 'empirical_eurostudent_cpi_2026' else 'unknown')
    evidence.update({
      'economic_household':EvidenceRef(attribute='household_resource_category',classification='experimental' if cfg.household_mode=='experimental' else 'unknown',target_universe=cfg.target_universe,reference_period=cfg.reference_period,method=cfg.household_mode,model_version=VERSION,assumptions=('not an official socioeconomic classification',)),
      'economic_budget':EvidenceRef(attribute='annual_education_budget',classification=budget_classification,target_universe=cfg.target_universe,reference_period=cfg.reference_period,method=cfg.budget_mode,model_version=VERSION,assumptions=('budget does not depend on university catalog','budget and resource category are independent',)+ (('anchored to EUROSTUDENT VII 2018-2021 CPI-adjusted 2026 TRY priors',) if eurostudent_priors else ())),
      'economic_support':EvidenceRef(attribute='external_support_and_accommodation',classification='unknown',target_universe=cfg.target_universe,reference_period=cfg.reference_period,method='not generated'),
      'economic_dependency':EvidenceRef(attribute='household_budget_relationship',kind='relationship',classification='experimental',target_universe=cfg.target_universe,method='independent sampling',assumptions=('no applicant income-budget joint evidence',)),
    })
    lineage_payload = {'source_academic_cohort_id':source.manifest.cohort_id,'source_academic_sha256':sourcehash,'source_academic_manifest':source.manifest.model_dump(mode='json'),'economic_seed':seed,'economic_config_sha256':confighash,'price_reference_period':cfg.reference_period}
    if eurostudent_priors is not None:
        lineage_payload['eurostudent_cpi_2026_priors'] = eurostudent_priors
    manifest=source.manifest.model_copy(update={'cohort_id':cid,'generator_version':VERSION,'seed':seed,'random_stream_version':STREAM_VERSION,
       'configuration_refs':tuple(source.manifest.configuration_refs)+('economic-sha256:'+confighash,),
       'evidence':evidence,'experimental_assumptions':tuple(source.manifest.experimental_assumptions)+('resource category weights and budget range are experimental','household resource category and education budget are independent','baseline budget is independent of program catalog'),
       'missing_evidence':tuple(source.manifest.missing_evidence)+('applicant household income and education budgets','individual support and accommodation'),
       'lineage':lineage_payload})
    cohort=CohortV2(manifest=manifest,candidates=tuple(result))
    return cohort, economic_diagnostics(cohort,cfg)


def economic_diagnostics(cohort,cfg):
    cands=cohort.candidates
    categories=Counter(c.circumstances.household_resource_category or 'unknown' for c in cands)
    budgets=sorted(c.circumstances.annual_education_budget.amount for c in cands if c.circumstances.annual_education_budget is not None)
    def quantile(p):
        if not budgets: return None
        pos=(len(budgets)-1)*p
        lo=int(pos); hi=min(lo+1,len(budgets)-1)
        return budgets[lo]+(budgets[hi]-budgets[lo])*(pos-lo)
    groups={}
    for k in sorted(categories):
        vals=[c.circumstances.annual_education_budget.amount for c in cands if (c.circumstances.household_resource_category or 'unknown')==k and c.circumstances.annual_education_budget is not None]
        groups[k]={'count':categories[k],'target_probability':cfg.household_weights.get(k) if cfg.household_mode=='experimental' else None,'budget_mean':statistics.mean(vals) if vals else None}
    eurostudent_priors = cohort.manifest.lineage.get('eurostudent_cpi_2026_priors') if isinstance(cohort.manifest.lineage, dict) else None
    configured_min = eurostudent_priors['annual_budget_min_2026_try'] if eurostudent_priors else (cfg.budget_min if cfg.budget_mode=='experimental_uniform' else None)
    configured_max = eurostudent_priors['annual_budget_max_2026_try'] if eurostudent_priors else (cfg.budget_max if cfg.budget_mode=='experimental_uniform' else None)
    return {'validation_scope':'consistency with experimental configuration; not empirical applicant validation','n':len(cands),'resource_categories':groups,'budget':{'count':len(budgets),'missing':len(cands)-len(budgets),'mean':statistics.mean(budgets) if budgets else None,'median':statistics.median(budgets) if budgets else None,'min':budgets[0] if budgets else None,'max':budgets[-1] if budgets else None,'p10':quantile(.1),'p90':quantile(.9),'currency':cfg.currency,'reference_period':cfg.reference_period,'distribution':cfg.budget_mode,'configured_min':configured_min,'configured_max':configured_max,'eurostudent_cpi_2026_priors':eurostudent_priors},'unknown_support':sum(c.circumstances.external_support is None for c in cands),'unknown_accommodation':sum(c.circumstances.accommodation is None for c in cands),'unknown_household_income':sum(c.circumstances.household_income is None for c in cands),'practical_constraints_count':sum(bool(c.circumstances.practical_constraints or c.circumstances.relocation_constraints or c.circumstances.allowed_provinces is not None) for c in cands)}


class ProgramCosts(Contract):
    feature: ProgramFeature
    tuition_basis: Literal['net','full','unknown']='unknown'
    discount_pct: float | None = Field(default=None,ge=0,le=100)
    tuition_published_on: date | None = None
    other_costs_observed_on: date | None = None
    accommodation: Money | None = None
    living: Money | None = None
    relocation_transport: Money | None = None
    @model_validator(mode='after')
    def validate_cost(self):
        tuition=self.feature.tuition
        for cost in (tuition,self.accommodation,self.living,self.relocation_transport):
            if cost is not None and (cost.period!='annual' or cost.reference_period not in (str(self.feature.admission_cycle), f'{self.feature.admission_cycle}-{self.feature.admission_cycle+1}')):
                raise ValueError('cost must have an annual reference period matching the decision cycle')
        if tuition is None and (self.tuition_basis!='unknown' or self.discount_pct is not None): raise ValueError('unknown tuition cannot have basis or discount')
        if tuition is not None and self.tuition_basis=='unknown': raise ValueError('known tuition requires explicit basis')
        if self.tuition_basis=='net' and self.discount_pct is not None: raise ValueError('net tuition must not receive another discount')
        if any(x is not None for x in (self.accommodation,self.living,self.relocation_transport)):
            if not self.other_costs_observed_on or not self.feature.decision_date: raise ValueError('known other costs require observation and decision dates')
            if self.other_costs_observed_on>self.feature.decision_date: raise ValueError('other costs observed after decision date')
        if tuition is not None:
            if not self.tuition_published_on or not self.feature.decision_date: raise ValueError('known tuition requires publication and decision dates')
            if self.tuition_published_on>self.feature.decision_date: raise ValueError('tuition published after decision date')
        return self

class EconomicScenario(Contract):
    scenario_ref: str = Field(min_length=1)
    budget_change_pct: float = Field(default=0,ge=-100,le=1000)
    tuition_change_pct: float = Field(default=0,ge=-100,le=1000)
    living_cost_change_pct: float = Field(default=0,ge=-100,le=1000)
    additional_grant: Money | None = None

class EconomicContext(Contract):
    cohort_id: str
    candidate_id: str
    scenario_ref: str
    baseline_budget: Money | None
    effective_budget: Money | None
    baseline_costs: ProgramCosts
    effective_costs: ProgramCosts
    additional_grant: Money | None = None


def _compatible(a:Money,b:Money):
    if a.currency!=b.currency or a.period!='annual' or b.period!='annual' or not a.reference_period or a.reference_period!=b.reference_period:
        raise ValueError('incompatible currency, annual period or reference period')

def _scale(m:Money|None,pct:float):
    return None if m is None else m.model_copy(update={'amount':round(m.amount*(1+pct/100),2)})

def derive_context(candidate, costs:ProgramCosts, scenario:EconomicScenario):
    budget=candidate.circumstances.annual_education_budget
    grant=scenario.additional_grant
    if grant is not None:
        if grant.period!='annual' or not grant.reference_period: raise ValueError('scenario grant requires annual reference period')
        if budget is not None: _compatible(budget,grant)
    funds = budget
    support = candidate.circumstances
    if support.support_in_budget == 'additional':
        if budget is None or support.family_contribution is None or support.external_support is None:
            funds = None
        elif support.need_aid_grant is not None:
            raise ValueError('additional support with a separate need-aid grant requires explicit reconciliation')
        else:
            _compatible(budget,support.family_contribution)
            _compatible(budget,support.external_support)
            funds=budget.model_copy(update={'amount':round(budget.amount+support.family_contribution.amount+support.external_support.amount,2)})
    elif support.support_in_budget == 'unknown' and (support.family_contribution is not None or support.external_support is not None):
        funds = None
    effective=_scale(funds,scenario.budget_change_pct)
    if effective is not None and grant is not None: effective=effective.model_copy(update={'amount':round(effective.amount+grant.amount,2)})
    tuition=_scale(costs.feature.tuition,scenario.tuition_change_pct)
    feature=costs.feature.model_copy(update={'tuition':tuition})
    modified=costs.model_copy(update={'feature':feature,'accommodation':_scale(costs.accommodation,scenario.living_cost_change_pct),'living':_scale(costs.living,scenario.living_cost_change_pct),'relocation_transport':_scale(costs.relocation_transport,scenario.living_cost_change_pct)})
    return EconomicContext(cohort_id=candidate.cohort_id,candidate_id=candidate.candidate_id,scenario_ref=scenario.scenario_ref,baseline_budget=budget,effective_budget=effective,baseline_costs=costs,effective_costs=modified,additional_grant=grant)


def assess_affordability(candidate,context:EconomicContext,*,enabled:bool=True):
    if (candidate.cohort_id,candidate.candidate_id)!=(context.cohort_id,context.candidate_id): raise ValueError('context candidate mismatch')
    if not enabled: return {'tuition':'not_evaluated','total':'not_evaluated','known_cost':None}
    costs=context.effective_costs; tuition=costs.feature.tuition
    if tuition is not None and costs.tuition_basis=='full':
        tuition=None if costs.discount_pct is None else tuition.model_copy(update={'amount':round(tuition.amount*(1-costs.discount_pct/100),2)})
    ceiling=candidate.circumstances.tuition_ceiling
    tuition_status='unknown'
    if ceiling is not None and tuition is not None:
        _compatible(ceiling,tuition)
        tuition_status='known_affordable' if tuition.amount<=ceiling.amount else 'known_unaffordable'
    components=[tuition,costs.accommodation,costs.living,costs.relocation_transport]
    budget=context.effective_budget
    known_components=[x for x in components if x is not None]
    for item in known_components[1:]: _compatible(known_components[0],item)
    if budget is None: return {'tuition':tuition_status,'total':'unknown','known_cost':None}
    for item in components:
        if item is not None: _compatible(budget,item)
    known=round(sum(x.amount for x in components if x is not None),2)
    status='known_unaffordable' if known>budget.amount else ('known_affordable' if all(x is not None for x in components) else 'unknown')
    return {'tuition':tuition_status,'total':status,'known_cost':known if known_components else None}
