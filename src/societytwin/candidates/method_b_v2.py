"""Offline Method B integration scaffold; stub is not MatrAIx model execution."""
from __future__ import annotations
import hashlib,json
from .contracts_v2 import PreferenceList,PreferenceChoice
from .method_a_engine import shared_decision_input

PERSONA_VERSION='university-persona-v1'
PROMPT_VERSION='university-decision-v1'
SCHEMA_VERSION='university-response-v1'
def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode('utf8')).hexdigest()

def shortlist(candidate,programs,scenario,*,size=30,seed=42,decision_date='2026-07-01'):
    if not 1<=size<=200: raise ValueError('shortlist size out of range')
    shared=shared_decision_input(candidate,programs,scenario,decision_date=decision_date)
    groups={}
    for row in shared['alternatives']:
        restriction=row['restriction']['status']
        if row['compatibility']=='incompatible' or restriction=='applicability_unknown': continue
        subject=row['program']['subject'] or 'unknown'
        groups.setdefault(subject,[]).append(row)
    for group in groups.values(): group.sort(key=lambda x:digest([seed,candidate.candidate_id,x['program']['program_code']]))
    selected=[];keys=sorted(groups)
    while len(selected)<size and any(groups[k] for k in keys):
        for k in keys:
            if groups[k] and len(selected)<size: selected.append(groups[k].pop(0))
    identity=digest({'catalog':shared['catalog_sha256'],'scenario':scenario.model_dump(mode='json'),'candidate':candidate.model_dump(mode='json'),'alternatives':selected,'seed':seed})
    return shared,selected,identity

def render(candidate,shared,selected,shortlist_id):
    # Lossless canonical candidate projection; no invented demographic dimensions.
    persona={'version':PERSONA_VERSION,'candidate':candidate.model_dump(mode='json'),'decision_context':shared['decision_context']}
    system='You are a synthetic university applicant. Rank only supplied programs. Unknown facts remain unknown; do not invent eligibility. Return JSON only.'
    user=json.dumps({'persona':persona,'scenario':shared['scenario'],'alternatives':selected,'shortlist_id':shortlist_id,'schema':{'candidate_id':'string','status':'generated or submitted_empty','choices':[{'program_code':'text','position':'one-based integer'}]}},ensure_ascii=False,sort_keys=True,separators=(',',':'))
    return system,user

def parse(raw,candidate,selected,snapshot,cycle,scenario_ref,*,method='method-b-offline-stub'):
    data=json.loads(raw)
    if not isinstance(data,dict) or set(data)!={'candidate_id','status','choices'} or data['candidate_id']!=candidate.candidate_id: raise ValueError('invalid response identity or fields')
    if data['status'] not in ('generated','submitted_empty','no_feasible_alternatives') or not isinstance(data['choices'],list): raise ValueError('invalid decision status')
    if data['status']=='no_feasible_alternatives' and selected: raise ValueError('no-feasible status conflicts with shortlist')
    if data['status']=='submitted_empty' and not selected: raise ValueError('empty shortlist requires no-feasible status')
    choices=tuple(PreferenceChoice.model_validate(x) for x in data['choices'])
    allowed={x['program']['program_code'] for x in selected}
    if len(choices)>24 or any(x.program_code not in allowed for x in choices): raise ValueError('program outside shortlist or list too long')
    return PreferenceList(cohort_id=candidate.cohort_id,candidate_id=candidate.candidate_id,snapshot_id=snapshot,decision_cycle=cycle,method=method,method_version=SCHEMA_VERSION,configuration_ref=PROMPT_VERSION,scenario_ref=scenario_ref,status=data['status'],choices=choices,diagnostics=(('artificial offline response, not model execution' if method=='method-b-offline-stub' else 'MatrAIx persona runtime; model identity recorded separately'),'special conditions remain uncertain'))

def stub(candidate,selected):
    choices=[{'program_code':x['program']['program_code'],'position':i+1} for i,x in enumerate(selected[:5])]
    return json.dumps({'candidate_id':candidate.candidate_id,'status':'generated' if choices else 'no_feasible_alternatives','choices':choices})

def offline(candidate,programs,scenario,*,size=30,seed=42):
    shared,selected,shortlist_id=shortlist(candidate,programs,scenario,size=size,seed=seed)
    system,user=render(candidate,shared,selected,shortlist_id)
    raw=stub(candidate,selected)
    envelope=parse(raw,candidate,selected,programs[0]['feature'].snapshot_id,programs[0]['feature'].admission_cycle,scenario.scenario_ref)
    provenance={'transport':'offline_stub','model_execution':False,'persona_version':PERSONA_VERSION,'prompt_version':PROMPT_VERSION,'response_schema':SCHEMA_VERSION,'shortlist_id':shortlist_id,'catalog_sha256':shared['catalog_sha256'],'prompt_sha256':digest([system,user]),'prompt_characters':len(system)+len(user)}
    return envelope,provenance


def ranked_runtime_decision(candidate,programs,scenario,*,python,matraix_root,mode='offline',size=30,seed=42,model=None,authorized=False,max_prompt_characters=60000,timeout=60,workdir=None):
    from .matraix_ranked_runtime import invoke
    shared,selected,shortlist_id=shortlist(candidate,programs,scenario,size=size,seed=seed)
    system,user=render(candidate,shared,selected,shortlist_id)
    if not selected:
        raw=stub(candidate,selected)
        envelope=parse(raw,candidate,selected,programs[0]['feature'].snapshot_id,programs[0]['feature'].admission_cycle,scenario.scenario_ref,method='method-b-offline-stub' if mode=='offline' else 'method-b-matraix-persona-runtime')
        return envelope,{'mode':'no_feasible_alternatives','model_invoked':False,'shortlist_id':shortlist_id,'catalog_sha256':shared['catalog_sha256'],'prompt_characters':0},raw,selected
    if len(system)+len(user)>max_prompt_characters: raise ValueError('context limit exceeded; select a smaller explicit shortlist')
    fixture=json.loads(stub(candidate,selected)) if mode=='offline' else None
    result=invoke(python=python,matraix_root=matraix_root,candidate=candidate,task=user,mode=mode,fixture_response=fixture,model=model,authorized=authorized,timeout=timeout,workdir=workdir,max_prompt_characters=max_prompt_characters)
    raw=json.dumps(result['response'],ensure_ascii=False)
    envelope=parse(raw,candidate,selected,programs[0]['feature'].snapshot_id,programs[0]['feature'].admission_cycle,scenario.scenario_ref,method='method-b-offline-stub' if mode=='offline' else 'method-b-matraix-persona-runtime')
    provenance=dict(result['provenance'],shortlist_id=shortlist_id,catalog_sha256=shared['catalog_sha256'],prompt_sha256=digest([result['persona_system'],user]),prompt_characters=len(result['persona_system'])+len(user),persona_version=PERSONA_VERSION,prompt_version=PROMPT_VERSION,response_schema=SCHEMA_VERSION)
    return envelope,provenance,raw,selected
