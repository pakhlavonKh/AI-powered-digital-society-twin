"""Method A stabilization helpers; restriction codes are not an eligibility decoder."""
from __future__ import annotations
import csv,re
from .method_a_v2 import normalize
from .method_a_engine import map_subject

EXACT={'tip':'health','agiz ve dis sagligi':'health','biyomedikal cihaz teknolojisi':'health','ergoterapi':'health','eczane hizmetleri':'health','yasli bakimi':'health','patoloji laboratuvar teknikleri':'health','elektronorofizyoloji':'health','optisyenlik':'health','diyaliz':'health','odyometri':'health','makine':'technology','ucak teknolojisi':'technology','elektrik':'technology','mekatronik':'technology','buyuk veri analistligi':'technology','hibrid ve elektrikli tasitlar teknolojisi':'technology','kaynak teknolojisi':'technology','mahkeme buro hizmetleri':'law','cografya':'natural_sciences','ascilik':'business','hava lojistigi':'business','sivil havacilik kabin hizmetleri':'business'}
SPECIAL=('kktc uyruklu','yabanci uyruklu','sehit yakini','gazi yakini','depremzede','milli sporcu','ozel kosullu','tubitak')
def assess_restriction(name,conditions):
    title=normalize(name)
    terms=[x for x in SPECIAL if x in title]
    if terms: return {'status':'applicability_unknown','description':terms,'condition_codes':conditions,'source':'preplacement guide program title and BK codes'}
    return {'status':'not_interpreted' if conditions else 'no_identified_special_restriction','description':[],'condition_codes':conditions,'source':'preplacement guide; codes not decoded'}

def stabilize_catalog(programs,guide,cycle):
    with open(guide,encoding='utf-8-sig',newline='') as f: rows={r['program_code']:r for r in csv.DictReader(f) if r['kilavuz_year']==str(cycle)}
    out=[]
    for item in programs:
        p=item['feature']; r=rows[p.program_code]; subject,hits,title=map_subject(p.program_name)
        if subject is None and not hits and title in EXACT: subject=EXACT[title]
        feature=p.model_copy(update={'subject':subject,'provenance':dict(p.provenance,taxonomy='subject-keywords-v3')})
        out.append(dict(item,feature=feature,restriction=assess_restriction(p.program_name,r['bk_special_conditions']),mapping_matches=hits,mapping_title=title))
    return out
