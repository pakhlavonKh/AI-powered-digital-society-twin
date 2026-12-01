"""Offline experimental statistical preference generation."""
import argparse,hashlib,json,time
from pathlib import Path
from .contracts_v2 import CohortV2
from .method_a_v2 import fingerprint
from .method_a_engine import MethodConfig,Scenario,load_features,catalog_hash,run,VERSION

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ('input','registry','guide','snapshot','output','diagnostics'): p.add_argument('--'+arg,required=True)
    p.add_argument('--stabilized',action='store_true');p.add_argument('--config');p.add_argument('--scenario');p.add_argument('--mode',choices=('strict','experimental'),default='experimental');p.add_argument('--cycle',type=int,default=2026);p.add_argument('--decision-date',default='2026-07-01');p.add_argument('--batch-size',type=int,default=128)
    a=p.parse_args(); out=Path(a.output); diagout=Path(a.diagnostics)
    if out.exists() or diagout.exists(): raise FileExistsError('refusing overwrite')
    start=time.perf_counter(); cfg=MethodConfig.model_validate_json(Path(a.config).read_text(encoding='utf-8-sig')) if a.config else MethodConfig(); scenario=Scenario.model_validate_json(Path(a.scenario).read_text(encoding='utf-8-sig')) if a.scenario else Scenario(scenario_ref='baseline')
    source=CohortV2.model_validate(json.loads(Path(a.input).read_text(encoding='utf-8-sig'))['cohort']); sourcehash=fingerprint(a.input)
    catalog,audit,meta=load_features(a.registry,a.guide,a.snapshot,a.cycle,a.decision_date,a.mode)
    if a.stabilized:
        from .method_a_stabilization import stabilize_catalog
        catalog=stabilize_catalog(catalog,a.guide,a.cycle)
    config_json=json.dumps(cfg.model_dump(mode='json'),sort_keys=True,separators=(',',':')); config_hash=hashlib.sha256(config_json.encode()).hexdigest()
    result,stats,examples=run(source,catalog,scenario,cfg,batch_size=a.batch_size,decision_date=a.decision_date)
    manifest={'method_version':VERSION,'configuration':cfg.model_dump(mode='json'),'configuration_sha256':config_hash,'scenario':scenario.model_dump(mode='json'),'candidate_cohort':source.manifest.cohort_id,'candidate_file_sha256':sourcehash,'registry_sha256':fingerprint(a.registry),'guide_sha256':fingerprint(a.guide),'snapshot':meta,'catalog_sha256':catalog_hash(catalog),'cycle':a.cycle,'decision_date':a.decision_date,'mode':a.mode,'historical_availability_verified':False,'fee_period':f'{a.cycle}-{a.cycle+1}','taxonomy':'subject-keywords-v3' if a.stabilized else 'subject-keywords-v2','validation':'experimental modeled compatibility; not formal eligibility'}
    stats['feature_coverage']={'programs':len(catalog),'known_tuition':sum(x['feature'].tuition is not None for x in catalog),'known_language':sum(x['feature'].teaching_language is not None for x in catalog),'known_prior_rank':sum(x['feature'].historical_admission_rank is not None for x in catalog),'classified_subject':sum(x['feature'].subject is not None for x in catalog),'ambiguous_subject':sum(len(x.get('mapping_matches',()))>1 for x in catalog) if a.stabilized else sum(len(x['matches'])>1 for x in audit),'unclassified_subject':sum(x['feature'].subject is None and not x.get('mapping_matches',()) for x in catalog) if a.stabilized else sum(not x['matches'] for x in audit),'university_identity_conflicts':sum(not x['identity_match'] for x in catalog)}
    out.parent.mkdir(parents=True,exist_ok=True);diagout.parent.mkdir(parents=True,exist_ok=True)
    with out.open('x',encoding='utf8') as f: json.dump({'manifest':manifest,'preferences':[x.model_dump(mode='json') for x in result]},f,ensure_ascii=False,separators=(',',':'),sort_keys=True)
    with diagout.open('x',encoding='utf8') as f: json.dump({'manifest':manifest,'diagnostics':stats,'examples':examples,'subject_mapping':audit},f,ensure_ascii=False,indent=2)
    print(json.dumps({'output':str(out),'bytes':out.stat().st_size,'elapsed':round(time.perf_counter()-start,2),'summary':{k:stats.get(k) for k in ('candidate_count','program_count','generated','submitted_empty','no_feasible_alternatives','failed','mean_length','median_length','evaluated_pairs','runtime_seconds','feature_coverage')}}))
if __name__=='__main__': main()
