"""Offline candidate intelligence enrichment."""
import argparse,json,time
from pathlib import Path
from .contracts_v2 import CohortV2
from .intelligence_v2 import IntelligenceConfig,enrich_intelligence

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('input','config','output'): p.add_argument('--'+name,required=True)
    p.add_argument('--seed',required=True,type=int); p.add_argument('--diagnostics')
    a=p.parse_args(); out=Path(a.output)
    if out.exists() or (a.diagnostics and Path(a.diagnostics).exists()): raise FileExistsError('refusing overwrite')
    start=time.perf_counter()
    source=CohortV2.model_validate(json.loads(Path(a.input).read_text(encoding='utf8'))['cohort'])
    cfg=IntelligenceConfig.model_validate_json(Path(a.config).read_text(encoding='utf8'))
    cohort,diag=enrich_intelligence(source,cfg,a.seed)
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open('x',encoding='utf8') as f: json.dump({'cohort':cohort.model_dump(mode='json'),'intelligence_configuration':cfg.model_dump(mode='json'),'diagnostics':diag},f,sort_keys=True,ensure_ascii=False,separators=(',',':'))
    if a.diagnostics:
        with Path(a.diagnostics).open('x',encoding='utf8') as f: json.dump(diag,f,indent=2,ensure_ascii=False)
    print(json.dumps({'cohort_id':cohort.manifest.cohort_id,'source_cohort_id':source.manifest.cohort_id,'count':len(cohort.candidates),'seconds':round(time.perf_counter()-start,2),'bytes':out.stat().st_size}))
if __name__=='__main__': main()
