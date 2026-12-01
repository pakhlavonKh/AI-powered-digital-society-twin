from datetime import date
import pytest
from societytwin.candidates.contracts_v2 import CandidateV2,Academic,Priorities,ProgramFeature
from societytwin.candidates.method_a_v2 import subject_map,generate

def p(code,score='SAY',subject='engineering'):
    return ProgramFeature(program_code=code,snapshot_id='s',admission_cycle=2026,decision_date=date(2026,7,1),decision_time_provenance='fixture',university_id='u',university_name='University',program_name='Program',score_type=score,subject=subject)

def c():
    return CandidateV2(cohort_id='c',candidate_id='x',academic=Academic(availability={'SAY':'unavailable','EA':'unknown'}),priorities=Priorities(interests=('engineering',),interest_affinities={'engineering':1},weights={'subject_fit':.2,'affordability':.2,'location':.2,'selectivity':.2,'language':.2},complete=True))

def test_mapping():
    assert subject_map('Bilgisayar M\u00fchendisli\u011fi')[0]=='engineering'
    assert subject_map('M\u00fchendislik Hukuk')[0] is None
    assert subject_map('Tan\u0131ms\u0131z')[0] is None

def test_order_identity_and_uncertainty():
    a=generate(c(),(p('002','EA'),p('001','EA'),p('003','SAY')),snapshot='s',cycle=2026)
    b=generate(c(),(p('003','SAY'),p('001','EA'),p('002','EA')),snapshot='s',cycle=2026)
    assert a==b and [x.program_code for x in a.choices]==['001','002']
    assert [x.position for x in a.choices]==[1,2]
    assert any('uncertain' in x for x in a.diagnostics)
    with pytest.raises(ValueError): generate(c(),(p('1'),),snapshot='different',cycle=2026)

def test_empty_and_failed():
    assert generate(c(),(p('1'),),snapshot='s',cycle=2026).status=='no_feasible_alternatives'
    assert generate(c(),(),snapshot='s',cycle=2026,max_length=0).status=='submitted_empty'
    empty=CandidateV2(cohort_id='c',candidate_id='x')
    assert generate(empty,(),snapshot='s',cycle=2026).status=='failed'
