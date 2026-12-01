"""Conservative decision-time registry extraction and experimental Method A prototype.

This module is not a placement or eligibility engine.
"""
from __future__ import annotations
import csv, hashlib, json, sqlite3, unicodedata
from collections import Counter
from datetime import date
from pathlib import Path
from .contracts_v2 import ProgramFeature, PreferenceList, PreferenceChoice
from .intelligence_v2 import FACTORS

VERSION='method-a-prototype-v0.1'
MAPPING_VERSION='subject-keywords-v1'
KEYWORDS={'engineering':('muhendislik','muhendisli'),'health':('tip','hemsirelik','eczacilik','dis hekimligi','saglik'), 'law':('hukuk',),'education':('ogretmenligi',),'business':('isletme','iktisat','muhasebe'), 'humanities':('tarih','edebiyat','felsefe','arkeoloji'), 'social_sciences':('psikoloji','sosyoloji','siyaset'), 'arts':('muzik','guzel sanatlar','resim'), 'agriculture':('ziraat','tarim'), 'technology':('programciligi','bilisim'), 'natural_sciences':('matematik','fizik','kimya','biyoloji')}
def normalize(s):
    s=s.replace('I','\u0131').replace('\u0130','i').casefold().replace('\u0131','i')
    return ''.join(c for c in unicodedata.normalize('NFKD',s) if not unicodedata.combining(c))
def subject_map(name):
    text=normalize(name); matches=[key for key,words in KEYWORDS.items() if any(w in text for w in words)]
    return (matches[0] if len(matches)==1 else None,tuple(matches))
def fingerprint(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for b in iter(lambda:f.read(1048576),b''): h.update(b)
    return h.hexdigest()
def load_catalog(db,guide,snapshot,cycle,decision_date):
    d=date.fromisoformat(decision_date)
    if d.year!=cycle: raise ValueError('decision date must be in admission cycle')
    guide_rows={}
    with open(guide,encoding='utf-8-sig',newline='') as f:
        for r in csv.DictReader(f):
            if r['kilavuz_year']!=str(cycle): continue
            code=r['program_code']
            if code in guide_rows: raise ValueError('duplicate guide program code')
            guide_rows[code]=r
    uri=Path(db).resolve().as_uri()+'?mode=ro'
    with sqlite3.connect(uri,uri=True) as conn:
        conn.row_factory=sqlite3.Row
        if conn.execute('select 1 from source_snapshots where snapshot_id=?',(snapshot,)).fetchone() is None: raise ValueError('unknown snapshot')
        rows=conn.execute('select p.program_code,p.score_type,u.university_key from programs p join universities u on u.university_id=p.university_id and u.snapshot_id=p.snapshot_id where p.snapshot_id=?',(snapshot,)).fetchall()
    programs=[]; audit=[]
    for row in rows:
        code=row['program_code']; r=guide_rows.get(code)
        if not r: continue
        score=normalize(r['score_type']).upper()
        registry_score=normalize(row['score_type'] or '').upper()
        if score not in ('TYT','SAY','EA','SOZ','DIL') or score!=registry_score: continue
        subject,matches=subject_map(r['program_name_kilavuz'])
        rank=r['prior_year_success_rank'].strip(); year=r['prior_year_ref'].strip()
        rank=int(rank) if rank.isdigit() and int(rank)>0 and year.isdigit() and int(year)<cycle else None
        p=ProgramFeature(program_code=code,snapshot_id=snapshot,admission_cycle=cycle,decision_date=d,decision_time_provenance='2026 pre-placement guide extract; publication date not independently verified',university_id=row['university_key'],university_name=r['university_name_kilavuz'],program_name=r['program_name_kilavuz'],subject=subject,faculty=r['faculty_kilavuz'] or None,campus_province='06',score_type=score,degree_level=r['degree_level'] or None,historical_admission_rank=rank,rank_reference_cycle=int(year) if rank else None,provenance={'offerings':'guide extract','taxonomy':MAPPING_VERSION},missingness={'tuition':'publication date unavailable','teaching_language':'unverified before decision date'})
        programs.append(p);audit.append({'program_code':code,'matches':matches,'subject':subject})
    programs.sort(key=lambda p:p.program_code)
    return tuple(programs),audit

def generate(candidate,programs,*,snapshot,cycle,scenario_ref='baseline',max_length=24):
    if candidate.priorities is None or not candidate.priorities.complete: return PreferenceList(cohort_id=candidate.cohort_id,candidate_id=candidate.candidate_id,snapshot_id=snapshot,decision_cycle=cycle,method='method-a-prototype',method_version=VERSION,configuration_ref='prototype-subject-only-v1',scenario_ref=scenario_ref,status='failed',diagnostics=('priority vector unavailable',))
    if not 0<=max_length<=24: raise ValueError('invalid preference length')
    allowed=candidate.circumstances.allowed_provinces
    alternatives=[]
    for p in programs:
        if p.snapshot_id!=snapshot or p.admission_cycle!=cycle: raise ValueError('catalog identity mismatch')
        state=candidate.academic.availability.get(p.score_type,'unknown')
        if state=='unavailable' or (allowed is not None and p.campus_province not in allowed): continue
        # Unknown values are explicitly neutral at .5; unknown score eligibility remains uncertain.
        subject=(candidate.priorities.interest_affinities or {}).get(p.subject,0.0) if p.subject is not None and candidate.priorities.interest_affinities else .5
        utility=sum(candidate.priorities.weights[k]*(subject if k=='subject_fit' else .5) for k in FACTORS)
        alternatives.append((utility,p.program_code,state))
    alternatives.sort(key=lambda x:(-x[0],x[1]))
    selected=alternatives[:max_length]
    status='generated' if selected else ('submitted_empty' if max_length==0 else 'no_feasible_alternatives')
    return PreferenceList(cohort_id=candidate.cohort_id,candidate_id=candidate.candidate_id,snapshot_id=snapshot,decision_cycle=cycle,method='method-a-prototype',method_version=VERSION,configuration_ref='prototype-subject-only-v1',scenario_ref=scenario_ref,status=status,choices=tuple(PreferenceChoice(program_code=x[1],position=i+1) for i,x in enumerate(selected)),diagnostics=('unknown score availability retained as uncertain','tuition, language, selectivity and geography neutral','prototype; not empirically calibrated'))
