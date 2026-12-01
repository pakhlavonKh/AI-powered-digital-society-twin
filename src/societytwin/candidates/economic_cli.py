"""Offline experimental economic enrichment of a v2 academic cohort."""
import argparse
import json
from pathlib import Path
from .contracts_v2 import CohortV2
from .economic_v2 import EconomicConfig, enrich_economics

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True)
    parser.add_argument('--config',required=True)
    parser.add_argument('--seed',required=True,type=int)
    parser.add_argument('--output',required=True)
    args=parser.parse_args()
    output=Path(args.output)
    if output.exists(): raise FileExistsError('refusing to overwrite: '+str(output))
    source=CohortV2.model_validate(json.loads(Path(args.input).read_text(encoding='utf8'))['cohort'])
    config=EconomicConfig.model_validate_json(Path(args.config).read_text(encoding='utf8'))
    cohort,diagnostics=enrich_economics(source,config,args.seed)
    output.parent.mkdir(parents=True,exist_ok=True)
    with output.open('x',encoding='utf8') as f:
        json.dump({'cohort':cohort.model_dump(mode='json'),'economic_configuration':config.model_dump(mode='json'),'diagnostics':diagnostics},f,sort_keys=True,ensure_ascii=False,separators=(',',':'))
        f.write('\n')
    print(json.dumps({'cohort_id':cohort.manifest.cohort_id,'source_cohort_id':source.manifest.cohort_id,'count':len(cohort.candidates),'output':str(output)}))

if __name__=='__main__': main()
