import json
import os
from pathlib import Path
import pytest
from test_method_a_engine import sample
from societytwin.candidates.method_a_engine import Scenario
from societytwin.candidates.method_b_v2 import shortlist,stub,parse,ranked_runtime_decision,PERSONA_VERSION,PROMPT_VERSION,SCHEMA_VERSION
from societytwin.candidates.method_b_store import open_run,request_identity,save,replay

def test_resume_and_replay_integrity(tmp_path):
    co,ps=sample();c=co.candidates[0];sc=Scenario(scenario_ref='base');_,selected,_=shortlist(c,ps,sc,size=2)
    manifest={'run':'test','candidates':[c.candidate_id]};root=open_run(tmp_path/'run',manifest)
    req=request_identity(candidate=c,scenario=sc,selected=selected,persona_version=PERSONA_VERSION,prompt_version=PROMPT_VERSION,schema_version=SCHEMA_VERSION,model=None,temperature=0.,mode='offline')
    raw=stub(c,selected);validator=lambda x:parse(x,c,selected,'s',2026,'base');envelope=validator(raw)
    save(root,c.candidate_id,req,raw,envelope,{'mode':'offline_fixture'})
    root=open_run(root,manifest,resume=True);again,prov=replay(root,c.candidate_id,req,validator=validator)
    assert again==envelope and prov['replay'] and prov['new_model_calls']==0
    with pytest.raises(ValueError): replay(root,c.candidate_id,'different',validator=validator)
    with pytest.raises(ValueError): open_run(root,{'run':'changed'},resume=True)
    with pytest.raises(FileExistsError): save(root,c.candidate_id,req,raw,envelope,{})
    changed=request_identity(candidate=c,scenario=Scenario(scenario_ref='cut',budget_change_pct=-30),selected=selected,persona_version=PERSONA_VERSION,prompt_version=PROMPT_VERSION,schema_version=SCHEMA_VERSION,model=None,temperature=0.,mode='offline')
    assert req!=changed

def test_no_implicit_actual_inference():
    from societytwin.candidates.matraix_ranked_runtime import invoke
    co,_=sample()
    with pytest.raises(ValueError):invoke(python='missing',matraix_root='missing',candidate=co.candidates[0],task='task',mode='matraix')

def test_offline_upstream_persona_runtime(tmp_path):
    root_setting=os.environ.get('SOCIETYTWIN_TEST_PROJECTION_ROOT')
    python_setting=os.environ.get('SOCIETYTWIN_TEST_PROJECTION_PYTHON')
    if not root_setting or not python_setting: pytest.skip('local upstream runtime not configured')
    root=Path(root_setting);python=Path(python_setting)
    if not root.is_dir() or not python.is_file(): pytest.skip('configured upstream runtime not available')
    co,ps=sample();result,provenance,raw,selected=ranked_runtime_decision(co.candidates[0],ps,Scenario(scenario_ref='base'),python=python,matraix_root=root,mode='offline',size=2,workdir=tmp_path)
    assert result.status=='generated' and not provenance['model_invoked'] and json.loads(raw)['candidate_id']==co.candidates[0].candidate_id


def test_cache_identity_changes_with_model_and_program():
    co,ps=sample();c=co.candidates[0];sc=Scenario(scenario_ref='base');_,selected,_=shortlist(c,ps,sc,size=2)
    def h(rows,model): return request_identity(candidate=c,scenario=sc,selected=rows,persona_version=PERSONA_VERSION,prompt_version=PROMPT_VERSION,schema_version=SCHEMA_VERSION,model=model,temperature=0,mode='matraix')
    changed=json.loads(json.dumps(selected));changed[0]['program']['program_name']='Changed'
    assert h(selected,'a')!=h(selected,'b') and h(selected,'a')!=h(changed,'a')

def test_full_catalog_vs_shortlist_comparison():
    from societytwin.candidates.method_a_engine import run,MethodConfig
    from societytwin.candidates.method_b_comparison import evaluate
    co,ps=sample();sc=Scenario(scenario_ref='base');full,_,_=run(co,ps,sc,MethodConfig(restriction_policy='exclude_specialist'))
    stats=evaluate(co,ps,sc,full,size=2)
    assert stats['requested']==1 and stats['a1_vs_a2']['comparable_nonempty']==1
