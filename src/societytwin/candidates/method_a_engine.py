"""Experimental registry-backed preferences; not an eligibility or placement model."""
from __future__ import annotations
import hashlib,json,sqlite3,statistics,time
from collections import Counter
from pathlib import Path
from typing import Literal
import numpy as np
from pydantic import Field
from .contracts_v2 import Contract,Money,PreferenceList,PreferenceChoice
from .intelligence_v2 import FACTORS,IntelligenceConfig,decision_input
from .economic_v2 import EconomicScenario
from .method_a_v2 import load_catalog,normalize
VERSION='method-a-v1.0'
MAPPING='subject-keywords-v2'
PATTERNS={
 'engineering':('muhendisli','muhendislik','mimarlik','pilotaj','ucak bakim'),
 'health':('hemsire','ebelik','hekim','eczacilik','saglik','fizyoterapi','odyoloji','beslenme','diyetetik','anestezi','tibbi','protez','radyoterapi','ilk ve acil','ameliyathane'),
 'law':('hukuk','adalet'), 'education':('ogretmenligi','ogretmenlik','cocuk gelisimi','ozel egitim'),
 'business':('isletme','iktisat','muhasebe','finans','bankacilik','sigortacilik','lojistik','pazarlama','ticaret','yonetim','turizm','ekonomi','ekonometri','maliye'),
 'humanities':('tarih','edebiyat','felsefe','arkeoloji','ilahiyat','dilbilim','mutercim','tercuman','kultur','dili ve','dil ve'),
 'social_sciences':('psikoloji','sosyoloji','siyaset','uluslararasi iliskiler','sosyal hizmet','iletisim','gazetecilik','halkla iliskiler','antropoloji','radyo televizyon','medya'),
 'arts':('muzik','guzel sanatlar','resim','grafik','tasarim','sinema','tiyatro','moda','animasyon','fotograf','seramik','konservatuvar'),
 'agriculture':('ziraat','tarim','bahce bitkileri','bitki koruma','peyzaj','gida teknolojisi'),
 'technology':('programciligi','bilisim','bilgisayar teknolojisi','elektronik teknolojisi','otomotiv teknolojisi','makine teknolojisi','web tasarimi','siber guvenlik','yapay zeka'),
 'natural_sciences':('matematik','fizik','kimya','biyoloji','istatistik','astronomi','jeoloji','molekuler')}
def map_subject(name):
    import re
    text=normalize(name); text=re.sub(r'\([^)]*\)',' ',text); text=re.sub(r'[^a-z0-9]+',' ',text).strip()
    hits=[k for k,words in PATTERNS.items() if any(w in text for w in words)]
    return (hits[0] if len(hits)==1 else None,tuple(hits),text)
class MethodConfig(Contract):
    version: Literal['method-a-config-v1']='method-a-config-v1'
    missing_value: float=Field(default=.5,ge=0,le=1)
    missing_policy: Literal['impute_constant','penalize_by_coverage','exclude_unknown_tuition']='impute_constant'
    tie_policy: Literal['program_code_asc','program_code_desc','candidate_seeded_hash']='program_code_asc'
    max_length: int=Field(default=24,ge=0,le=24)
    outside_threshold: float=Field(default=.45,ge=0,le=1)
    hard_budget: bool=True
    restriction_policy: Literal['allow_uncertain','exclude_specialist']='allow_uncertain'
    max_utility_gap: float | None=Field(default=None,ge=0,le=1)
    reference_rank: dict[str,int]=Field(default_factory=lambda:{'TYT':3000000,'SAY':1500000,'EA':2000000,'SOZ':1000000,'DIL':200000})
class Scenario(Contract):
    scenario_ref: str=Field(min_length=1)
    budget_change_pct: float=Field(default=0,ge=-100,le=1000)
    tuition_change_pct: float=Field(default=0,ge=-100,le=1000)
    tuition_target: Literal['foundation','all']='foundation'
    additional_grant: float=Field(default=0,ge=0)
    response_mode: Literal['circumstances_only','behavioral_response']='circumstances_only'
def load_features(db,guide,snapshot,cycle,decision_date,mode):
    if mode not in ('strict','experimental'): raise ValueError('unknown evidence mode')
    if mode=='strict': raise ValueError('guide publication timing is not independently verified; strict historical catalog unavailable')
    base,audit=load_catalog(db,guide,snapshot,cycle,decision_date)
    with sqlite3.connect(Path(db).resolve().as_uri()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row
        meta=dict(c.execute('select snapshot_id,retrieved_at,verification_status from source_snapshots where snapshot_id=?',(snapshot,)).fetchone())
        sql='SELECT p.program_code,p.name_original,p.teaching_language,p.scholarship_original,u.name_original university_name,u.university_type,t.net_amount_minor,t.full_amount_minor,t.currency,t.fee_basis FROM programs p JOIN universities u ON u.university_id=p.university_id AND u.snapshot_id=p.snapshot_id LEFT JOIN annual_tuition t ON t.program_id=p.program_id AND t.snapshot_id=p.snapshot_id AND t.academic_year_start=? WHERE p.snapshot_id=?'
        rows=c.execute(sql,(cycle,snapshot)).fetchall()
    lookup={r['program_code']:r for r in rows}; out=[]; mapping=[]
    for p in base:
        row=lookup[p.program_code]; import re; guide_university=re.sub(r'\s*\([^)]*\)\s*$', '', normalize(p.university_name)).strip(); uni_match=guide_university==normalize(row['university_name']).strip()
        subject,hits,title=map_subject(p.program_name); tuition=None; full=None; language=None
        if mode=='experimental':
            amount=row['net_amount_minor']; curr=row['currency']; basis=json.loads(row['fee_basis'] or '{}')
            if amount is not None and amount>=0 and curr=='TRY' and basis.get('academic_year')==f'{cycle}-{cycle+1}': tuition=amount/100
            if row['full_amount_minor'] is not None and row['full_amount_minor']>=0 and curr=='TRY' and basis.get('academic_year')==f'{cycle}-{cycle+1}': full=row['full_amount_minor']/100
            language=row['teaching_language']
        if tuition is not None and full is not None and tuition>full: tuition=None
        if not uni_match: tuition=full=None; language=None
        feature=p.model_copy(update={'subject':subject,'teaching_language':language,'scholarship':row['scholarship_original'] if mode=='experimental' and uni_match else None,'tuition':Money(amount=tuition,currency='TRY',period='annual',reference_period=f'{cycle}-{cycle+1}') if tuition is not None else None,'provenance':{'offerings':'preplacement guide extract, publication timing unverified','taxonomy':MAPPING,'net_tuition':'registry snapshot, source-derived, not independently dated' if tuition is not None else 'unknown'},'missingness':{'tuition':'known' if tuition is not None else 'unknown or conflicting','teaching_language':'known' if language else 'unknown','university_identity':'matched' if uni_match else 'conflict'}})
        out.append({'feature':feature,'full_tuition':full,'university_type':row['university_type'],'identity_match':uni_match})
        mapping.append({'program_code':p.program_code,'title':p.program_name,'normalized':title,'subject':subject,'matches':hits,'university_identity_match':uni_match,'registry_title':row['name_original']})
    out.sort(key=lambda x:x['feature'].program_code)
    return out,mapping,meta
def catalog_hash(programs):
    raw=json.dumps([{'feature':x['feature'].model_dump(mode='json'),'full_tuition':x['full_tuition'],'university_type':x['university_type'],'restriction':x.get('restriction')} for x in sorted(programs,key=lambda z:z['feature'].program_code)],sort_keys=True,ensure_ascii=False,separators=(',',':'))
    return hashlib.sha256(raw.encode()).hexdigest()
def prepare(programs,scenario,cfg):
    features=[x['feature'] for x in programs]
    if len({p.program_code for p in features})!=len(features): raise ValueError('duplicate program codes')
    tuition=np.array([p.tuition.amount if p.tuition else np.nan for p in features],float)
    target=np.array([scenario.tuition_target=='all' or normalize(x['university_type'] or '')=='vakif' for x in programs])
    tuition=np.where(target,tuition*(1+scenario.tuition_change_pct/100),tuition)
    denom=np.array([cfg.reference_rank.get(p.score_type,0) for p in features],float); ranks=np.array([p.historical_admission_rank or np.nan for p in features],float)
    select=np.clip(1-np.log1p(ranks)/np.log1p(np.where(denom>0,denom,np.nan)),0,1)
    return features,tuition,select
def run(cohort,programs,scenario,cfg,*,batch_size=128,decision_date='2026-07-01'):
    if batch_size<1: raise ValueError('invalid batch size')
    start=time.perf_counter(); features,tuition,select=prepare(programs,scenario,cfg)
    if not features: raise ValueError('empty catalog')
    snapshot=features[0].snapshot_id; cycle=features[0].admission_cycle
    if any(p.snapshot_id!=snapshot or p.admission_cycle!=cycle for p in features): raise ValueError('mixed catalog')
    codes=np.array([p.program_code for p in features]); subjects=np.array([p.subject or '' for p in features]); scores=np.array([p.score_type or '' for p in features]); provinces=np.array([p.campus_province or '' for p in features]); languages=np.array([normalize(p.teaching_language) if p.teaching_language else '' for p in features]); keys=FACTORS
    econ=EconomicScenario(scenario_ref=scenario.scenario_ref,budget_change_pct=scenario.budget_change_pct,additional_grant=Money(amount=scenario.additional_grant,currency='TRY',period='annual',reference_period=f'{cycle}-{cycle+1}') if scenario.additional_grant else None)
    profiles=[]; stats=Counter(); first=Counter(); lengths=[]; examples=[]; priority=[]; coverage_sum=0.; kept_aff=Counter(); subjects_first=Counter(); universities_first=Counter(); scholarships_first=Counter(); first_tuition=[]
    for offset in range(0,len(cohort.candidates),batch_size):
      for candidate in cohort.candidates[offset:offset+batch_size]:
        ctx=decision_input(candidate,econ,IntelligenceConfig(reference_cycle=cycle),decision_date=decision_date,mode=scenario.response_mode); pri=ctx.effective_priorities
        if not pri or not pri.complete:
            profiles.append(PreferenceList(cohort_id=candidate.cohort_id,candidate_id=candidate.candidate_id,snapshot_id=snapshot,decision_cycle=cycle,method='statistical',method_version=VERSION,configuration_ref='method-a-config-v1',scenario_ref=scenario.scenario_ref,status='failed',diagnostics=('missing complete priority vector',)));stats['failed']+=1;continue
        budget=ctx.effective_budget.amount if ctx.effective_budget else None; w=np.array([pri.weights[k] for k in keys]); priority.append(w[1]); matrix=np.full((5,len(features)),np.nan)
        if pri.interest_affinities: matrix[0]=np.array([pri.interest_affinities.get(s,0) if s else np.nan for s in subjects])
        if budget is not None: matrix[1]=np.where(np.isnan(tuition),np.nan,np.where(tuition==0,1,np.maximum(0,1-tuition/max(budget,1e-300))))
        if pri.preferred_province: matrix[2]=np.where(provinces=='',np.nan,(provinces==pri.preferred_province).astype(float))
        matrix[3]=select
        if pri.preferred_language: matrix[4]=np.where(languages=='',np.nan,(languages==normalize(pri.preferred_language)).astype(float))
        known=~np.isnan(matrix); coverage=np.sum(w[:,None]*known,axis=0); lower=w@np.where(known,matrix,0); upper=lower+(1-coverage)
        eff_fill = 0.0 if cfg.missing_policy=='penalize_by_coverage' else cfg.missing_value
        utility=np.round(w@np.where(known,matrix,eff_fill),12)
        compatible=np.ones(len(features),dtype=bool)
        for score in ('TYT','SAY','EA','SOZ','DIL'):
            if candidate.academic.availability.get(score,'unknown')=='unavailable': compatible &= scores!=score
        if candidate.circumstances.allowed_provinces is not None: compatible &= np.isin(provinces,candidate.circumstances.allowed_provinces)
        if cfg.missing_policy=='exclude_unknown_tuition': compatible &= ~np.isnan(tuition)
        if cfg.hard_budget and budget is not None: compatible &= np.isnan(tuition) | (tuition<=budget)
        ceiling=candidate.circumstances.tuition_ceiling
        if ceiling and ceiling.currency=='TRY' and ceiling.period=='annual' and ceiling.reference_period==f'{cycle}-{cycle+1}': compatible &= np.isnan(tuition) | (tuition<=ceiling.amount)
        if cfg.restriction_policy=='exclude_specialist': compatible &= np.array([x.get('restriction',{}).get('status')!='applicability_unknown' for x in programs])
        viable=np.flatnonzero(compatible); eligible=viable[utility[viable]>=cfg.outside_threshold]
        if cfg.max_utility_gap is not None and len(eligible): eligible=eligible[utility[eligible]>=max(utility[eligible])-cfg.max_utility_gap]
        if cfg.tie_policy=='program_code_asc':
            order=np.lexsort((codes[eligible],-utility[eligible]))
        elif cfg.tie_policy=='program_code_desc':
            elig_codes=[str(c) for c in codes[eligible]]
            elig_utils=[float(u) for u in utility[eligible]]
            order=np.asarray(sorted(range(len(eligible)),key=lambda idx:(-elig_utils[idx],elig_codes[idx]),reverse=False),dtype=int)
            # Reverse tie order among identical utilities while keeping descending utility
            grouped_order: list[int]=[]
            pos_i=0
            while pos_i<len(order):
                pos_j=pos_i+1
                while pos_j<len(order) and elig_utils[order[pos_j]]==elig_utils[order[pos_i]]: pos_j+=1
                grouped_order.extend(reversed(order[pos_i:pos_j].tolist()))
                pos_i=pos_j
            order=np.asarray(grouped_order,dtype=int)
        else:
            tie_keys=np.asarray([hashlib.sha256(f"{candidate.candidate_id}:{codes[idx]}".encode('utf-8')).hexdigest() for idx in eligible])
            order=np.lexsort((tie_keys,-utility[eligible]))
        selected=eligible[order[:cfg.max_length]]
        status='generated' if len(selected) else ('no_feasible_alternatives' if not len(viable) else 'submitted_empty')
        choices=tuple(PreferenceChoice(program_code=str(codes[j]),position=i+1) for i,j in enumerate(selected))
        profiles.append(PreferenceList(cohort_id=candidate.cohort_id,candidate_id=candidate.candidate_id,snapshot_id=snapshot,decision_cycle=cycle,method='statistical',method_version=VERSION,configuration_ref='method-a-config-v1',scenario_ref=scenario.scenario_ref,status=status,choices=choices,diagnostics=('modeled compatibility, not formal eligibility','unknown total living costs','unknown features use configured value')))
        stats[status]+=1;stats['compatible_pairs']+=len(viable);stats['evaluated_pairs']+=len(features);lengths.append(len(selected))
        if len(selected):
            stats['lists_at_max']+=int(len(selected)==cfg.max_length); stats['top_interval_robust']+=int(len(viable)==1 or lower[selected[0]]>max(upper[j] for j in viable if j!=selected[0]));
            top=selected[0];first[str(codes[top])]+=1;subjects_first[str(subjects[top]) or 'unknown']+=1;universities_first[features[top].university_name]+=1;scholarships_first[features[top].scholarship or 'unknown']+=1
            if not np.isnan(tuition[top]): first_tuition.append(float(tuition[top]))
            kept_aff['known_tuition']+=int(np.count_nonzero(~np.isnan(tuition[selected])));kept_aff['unknown_tuition']+=int(np.count_nonzero(np.isnan(tuition[selected])));coverage_sum+=float(np.sum(coverage[selected]))
            if len(examples)<5: examples.append({'candidate_id':candidate.candidate_id,'budget':budget,'interests':list(pri.interests),'choices':[{'code':str(codes[j]),'program':features[j].program_name,'tuition':None if np.isnan(tuition[j]) else float(tuition[j]),'features':{k:(None if not known[i,j] else float(matrix[i,j])) for i,k in enumerate(keys)},'utility':float(utility[j]),'coverage':float(coverage[j]),'utility_lower':float(lower[j]),'utility_upper':float(upper[j]),'restriction':programs[j].get('restriction',{'status':'not_assessed'})} for j in selected[:3]]})
    n_feat=max(1,len(features))
    field_missingness={
        'subject':{'missing_count':int(np.sum(subjects=='')),'missing_rate':round(float(np.sum(subjects==''))/n_feat,4)},
        'tuition':{'missing_count':int(np.sum(np.isnan(tuition))),'missing_rate':round(float(np.sum(np.isnan(tuition)))/n_feat,4)},
        'campus_province':{'missing_count':int(np.sum(provinces=='')),'missing_rate':round(float(np.sum(provinces==''))/n_feat,4)},
        'historical_admission_rank':{'missing_count':int(np.sum(np.isnan(select))),'missing_rate':round(float(np.sum(np.isnan(select)))/n_feat,4)},
        'teaching_language':{'missing_count':int(np.sum(languages=='')),'missing_rate':round(float(np.sum(languages==''))/n_feat,4)},
    }
    stats=dict(stats)
    stats.update({'candidate_count':len(profiles),'program_count':len(features),'field_missingness':field_missingness,'missing_policy':cfg.missing_policy,'tie_policy':cfg.tie_policy,'mean_length':statistics.mean(lengths) if lengths else None,'median_length':statistics.median(lengths) if lengths else None,'first_choice_program':dict(first),'first_choice_subject':dict(subjects_first),'first_choice_university':dict(universities_first),'first_choice_scholarship':dict(scholarships_first),'mean_first_tuition_known':statistics.mean(first_tuition) if first_tuition else None,'first_tuition_known_count':len(first_tuition),'retained_tuition':dict(kept_aff),'mean_retained_weighted_coverage':coverage_sum/sum(lengths) if sum(lengths) else None,'mean_affordability_priority':statistics.mean(priority) if priority else None,'runtime_seconds':round(time.perf_counter()-start,3)})
    return profiles,dict(stats),examples


def evaluate_preference_sensitivity(cohort,programs,scenario,base_cfg:MethodConfig,*,base_profiles=None,sample_limit:int=250,decision_date='2026-07-01'):
    """Measure first-choice and list-length sensitivity to missing-feature imputation and tie-break ordering."""
    if len(cohort.candidates)>sample_limit:
        sub_cands=cohort.candidates[:sample_limit]
        sub_cohort=cohort.model_copy(update={'manifest':cohort.manifest.model_copy(update={'size':len(sub_cands)}),'candidates':sub_cands})
        ref_profiles=base_profiles[:sample_limit] if base_profiles is not None else run(sub_cohort,programs,scenario,base_cfg,decision_date=decision_date)[0]
    else:
        sub_cohort=cohort
        ref_profiles=base_profiles if base_profiles is not None else run(sub_cohort,programs,scenario,base_cfg,decision_date=decision_date)[0]

    variants={
        'tie_program_code_desc':base_cfg.model_copy(update={'tie_policy':'program_code_desc'}),
        'tie_candidate_seeded_hash':base_cfg.model_copy(update={'tie_policy':'candidate_seeded_hash'}),
        'missing_penalize_by_coverage':base_cfg.model_copy(update={'missing_policy':'penalize_by_coverage','missing_value':0.0}),
        'missing_exclude_unknown_tuition':base_cfg.model_copy(update={'missing_policy':'exclude_unknown_tuition'}),
    }
    ref_first=[p.choices[0].program_code if p.choices else None for p in ref_profiles]
    ref_top3=[{c.program_code for c in p.choices[:3]} for p in ref_profiles]
    n_eval=max(1,len(ref_profiles))
    out_variants={}
    for label,v_cfg in variants.items():
        v_prof,v_stats,_=run(sub_cohort,programs,scenario,v_cfg,decision_date=decision_date)
        v_first=[p.choices[0].program_code if p.choices else None for p in v_prof]
        v_top3=[{c.program_code for c in p.choices[:3]} for p in v_prof]
        first_changed=sum(a!=b for a,b in zip(ref_first,v_first))
        jaccards=[
            (len(a&b)/len(a|b)) if (a or b) else 1.0
            for a,b in zip(ref_top3,v_top3)
        ]
        out_variants[label]={
            'first_choice_changed_count':int(first_changed),
            'first_choice_change_rate':round(first_changed/n_eval,4),
            'top3_jaccard_mean':round(statistics.mean(jaccards),4) if jaccards else None,
            'generated':int(v_stats.get('generated',0)),
            'mean_length':round(float(v_stats['mean_length']),3) if v_stats.get('mean_length') is not None else None,
            'lists_at_max':int(v_stats.get('lists_at_max',0)),
            'top_interval_robust':int(v_stats.get('top_interval_robust',0)),
        }
    return {
        'evaluated_candidates':len(ref_profiles),
        'reference_missing_policy':base_cfg.missing_policy,
        'reference_missing_value':base_cfg.missing_value,
        'reference_tie_policy':base_cfg.tie_policy,
        'variants':out_variants,
    }


def shared_decision_input(candidate,programs,scenario,*,decision_date='2026-07-01'):
    """Method-independent candidate, scenario and complete catalog; no utility or shortlist."""
    if not programs: raise ValueError('empty catalog')
    cycle=programs[0]['feature'].admission_cycle
    econ=EconomicScenario(scenario_ref=scenario.scenario_ref,budget_change_pct=scenario.budget_change_pct,additional_grant=Money(amount=scenario.additional_grant,currency='TRY',period='annual',reference_period=f'{cycle}-{cycle+1}') if scenario.additional_grant else None)
    ctx=decision_input(candidate,econ,IntelligenceConfig(reference_cycle=cycle),decision_date=decision_date,mode=scenario.response_mode)
    alternatives=[]
    for x in programs:
        p=x['feature']; availability=candidate.academic.availability.get(p.score_type,'unknown'); known_score=availability=='available'; absent=availability=='unavailable'
        geo=candidate.circumstances.allowed_provinces is None or p.campus_province in candidate.circumstances.allowed_provinces
        amount=p.tuition.amount if p.tuition else None
        if amount is not None and (scenario.tuition_target=='all' or normalize(x['university_type'] or '')=='vakif'): amount*=1+scenario.tuition_change_pct/100
        budget=ctx.effective_budget.amount if ctx.effective_budget else None
        unaffordable=amount is not None and budget is not None and amount>budget
        ceiling=candidate.circumstances.tuition_ceiling
        if ceiling and ceiling.currency=='TRY' and ceiling.period=='annual' and ceiling.reference_period==f'{cycle}-{cycle+1}' and amount is not None: unaffordable=unaffordable or amount>ceiling.amount
        score_result=next((r for r in candidate.academic.results if r.score_type==p.score_type and r.cycle==cycle),None)
        restriction=x.get('restriction',{'status':'not_assessed'})
        state='incompatible' if absent or not geo or unaffordable else ('uncertain' if restriction['status'] in ('applicability_unknown','not_interpreted','not_assessed') else ('compatible' if known_score and amount is not None and budget is not None else 'uncertain'))
        alternatives.append({'program':p.model_dump(mode='json'),'university_type':x['university_type'],'effective_net_tuition':amount,'compatibility':state,'restriction':restriction,'score_availability':availability,'total_affordability':'unknown_living_costs','standing_interval':[score_result.estimated_rank_lower_bound,score_result.estimated_rank_upper_bound] if score_result else None})
    return {'decision_context':ctx.model_dump(mode='json'),'scenario':scenario.model_dump(mode='json'),'catalog_sha256':catalog_hash(programs),'alternatives':alternatives,'scope':'shared facts and modeled compatibility; not formal eligibility'}
