"""Offline, explicit v2 demographic development cohort generation."""
import argparse
import json
from pathlib import Path
from .demographics_v2 import DemographicConfig, build_cohort


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    parser.add_argument('--evidence-root', required=True)
    parser.add_argument('--size', required=True, type=int)
    parser.add_argument('--seed', required=True, type=int)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    config = DemographicConfig.model_validate_json(Path(args.config).read_text(encoding='utf-8'))
    cohort, report = build_cohort(args.size, args.seed, config, Path(args.evidence_root))
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists(): raise FileExistsError('refusing to overwrite existing output: ' + str(out))
    payload = {'cohort': cohort.model_dump(mode='json'), 'configuration': config.model_dump(mode='json'), 'diagnostics': report}
    out.write_text(json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(',', ':'))+'\n',encoding='utf-8')
    print(json.dumps({'cohort_id': cohort.manifest.cohort_id,'count': len(cohort.candidates),'output':str(out)}))


if __name__ == '__main__':
    main()
