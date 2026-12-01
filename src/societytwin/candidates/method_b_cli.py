"""Offline Method B scaffold; never calls a model or silently substitutes a provider."""
import argparse,json,time
from pathlib import Path
from .contracts_v2 import CohortV2
from .method_a_engine import load_features,Scenario
from .method_a_stabilization import stabilize_catalog
from .method_b_v2 import offline

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('input','registry','guide','snapshot','output'): p.add_argument('--'+key,required=True)
    p.add_argument('--count',type=int,default=100);p.add_argument('--shortlist-size',type=int,default=30);p.add_argument('--seed',type=int,default=42);p.add_argument('--scenario');p.add_argument('--mode',choices=['offline'],required=True)
    a=p.parse_args();out=Path(a.output)
    if out.exists(): raise FileExistsError('refusing overwrite')
    start=time.perf_counter();co=CohortV2.model_validate(json.loads(Path(a.input).read_text(encoding='utf8'))['cohort']);scenario=Scenario.model_validate_json(Path(a.scenario).read_text(encoding='utf-8-sig')) if a.scenario else Scenario(scenario_ref='baseline')
    catalog,_,_=load_features(a.registry,a.guide,a.snapshot,2026,'2026-07-01','experimental');catalog=stabilize_catalog(catalog,a.guide,2026)
    completed=0;failed=0;lengths=[];out.parent.mkdir(parents=True,exist_ok=True)
    with out.open('x',encoding='utf8') as f:
        for c in co.candidates[:a.count]:
            try:
                envelope,provenance=offline(c,catalog,scenario,size=a.shortlist_size,seed=a.seed);record={'status':'complete','envelope':envelope.model_dump(mode='json'),'provenance':provenance};completed+=1;lengths.append(provenance['prompt_characters'])
            except Exception as exc:
                record={'status':'failed','candidate_id':c.candidate_id,'error_type':type(exc).__name__,'message':str(exc)};failed+=1
            f.write(json.dumps(record,ensure_ascii=False,separators=(',',':'))+'\n');f.flush()
    print(json.dumps({'transport':'offline_stub','actual_model_calls':0,'requested':min(a.count,len(co.candidates)),'completed':completed,'failed':failed,'prompt_characters_min':min(lengths) if lengths else None,'prompt_characters_max':max(lengths) if lengths else None,'seconds':round(time.perf_counter()-start,2),'output_bytes':out.stat().st_size}))
if __name__=='__main__':main()
