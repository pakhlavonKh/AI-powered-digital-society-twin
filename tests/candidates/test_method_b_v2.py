import json
import pytest
from test_method_a_engine import sample
from societytwin.candidates.method_a_engine import Scenario
from societytwin.candidates.method_b_v2 import shortlist,offline,parse

def test_offline_and_order_invariance():
    co,ps=sample(); c=co.candidates[0];scenario=Scenario(scenario_ref='base')
    a,provenance=offline(c,ps,scenario,size=2)
    assert provenance['transport']=='offline_stub' and provenance['model_execution'] is False
    assert a.candidate_id==c.candidate_id and a.status=='generated'
    _,x,h1=shortlist(c,ps,scenario,size=2);_,y,h2=shortlist(c,list(reversed(ps)),scenario,size=2)
    assert h1==h2
    assert [z['program']['program_code'] for z in x]==[z['program']['program_code'] for z in y]

def test_invalid_responses_are_rejected():
    co,ps=sample();c=co.candidates[0];_,selected,_=shortlist(c,ps,Scenario(scenario_ref='base'),size=2)
    for obj in ({'candidate_id':'bad','status':'submitted_empty','choices':[]},{'candidate_id':'x','status':'generated','choices':[{'program_code':'unknown','position':1}]},{'candidate_id':'x','status':'generated','choices':[{'program_code':selected[0]['program']['program_code'],'position':2}]}):
        with pytest.raises(ValueError): parse(json.dumps(obj),c,selected,'s',2026,'base')
    with pytest.raises(ValueError): parse('not json',c,selected,'s',2026,'base')
