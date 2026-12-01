"""Offline academic enrichment of an existing v2 demographic cohort."""
import argparse
import json
from pathlib import Path
from .contracts_v2 import CohortV2
from .academic_v2 import AcademicConfig, enrich


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True)
    parser.add_argument('--config',required=True)
    parser.add_argument('--evidence-root',required=True)
    parser.add_argument('--seed',required=True,type=int)
    parser.add_argument('--output',required=True)
    args=parser.parse_args()
    out=Path(args.output)
    if out.exists(): raise FileExistsError('refusing to overwrite: '+str(out))
    source=CohortV2.model_validate(json.loads(Path(args.input).read_text(encoding='utf8'))['cohort'])
    cfg=AcademicConfig.model_validate_json(Path(args.config).read_text(encoding='utf8'))
    cohort,diagnostics=enrich(source,cfg,Path(args.evidence_root),args.seed)
    payload={'cohort':cohort.model_dump(mode='json'),'academic_configuration':cfg.model_dump(mode='json'),'diagnostics':diagnostics}
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open('x',encoding='utf8') as f:
        json.dump(payload,f,sort_keys=True,ensure_ascii=False,separators=(',',':'))
        f.write('\n')
    print(json.dumps({'cohort_id':cohort.manifest.cohort_id,'source_cohort_id':source.manifest.cohort_id,'count':len(cohort.candidates),'output':str(out)}))


if __name__=='__main__':
    main()
