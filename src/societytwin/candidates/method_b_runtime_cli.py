"""Run resumable ranked tasks through the upstream MatrAIx persona boundary."""
from __future__ import annotations
import argparse,json,time
from pathlib import Path
from .contracts_v2 import CohortV2
from .method_a_engine import Scenario,load_features,catalog_hash
from .method_a_stabilization import stabilize_catalog
from .method_b_v2 import shortlist,parse,ranked_runtime_decision,RANKED_PROMPT_VERSION as PROMPT_VERSION,SCHEMA_VERSION
from .matraix_ranked_runtime import PERSONA_VERSION
from .method_b_store import open_run,request_identity,save,replay
from .method_a_v2 import fingerprint

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('input','registry','guide','snapshot','run-dir','runtime-python','matraix-root'): p.add_argument('--'+k,required=True)
    p.add_argument('--mode',choices=('offline','matraix','replay'),required=True);p.add_argument('--model');p.add_argument('--authorize-inference',action='store_true');p.add_argument('--resume',action='store_true');p.add_argument('--count',type=int,default=100);p.add_argument('--shortlist-size',type=int,default=30);p.add_argument('--seed',type=int,default=42);p.add_argument('--scenario');p.add_argument('--timeout',type=int,default=60);p.add_argument('--max-prompt-characters',type=int,default=60000)
    a=p.parse_args()
    if a.count<0: raise ValueError('negative count')
    if a.mode=='matraix' and (not a.model or not a.authorize_inference): raise ValueError('actual inference needs explicit model and authorization')
    if a.mode=='replay' and not a.resume: raise ValueError('replay requires resume')
    start=time.perf_counter();co=CohortV2.model_validate(json.loads(Path(a.input).read_text(encoding='utf8'))['cohort']);scenario=Scenario.model_validate_json(Path(a.scenario).read_text(encoding='utf-8-sig')) if a.scenario else Scenario(scenario_ref='baseline')
    cat,_,meta=load_features(a.registry,a.guide,a.snapshot,2026,'2026-07-01','experimental');cat=stabilize_catalog(cat,a.guide,2026);requested=co.candidates[:a.count]
    # Replay uses the original execution mode stored in the manifest.
    manifest_file=Path(a.run_dir)/'manifest.json'
    original_mode=json.loads(manifest_file.read_text(encoding='utf8'))['mode'] if a.mode=='replay' and manifest_file.exists() else a.mode
    runtime_root=Path(a.matraix_root).resolve()
    runtime_parts=[Path(__file__).with_name('matraix_ranked_worker.py'),Path(__file__).with_name('method_b_v2.py'),runtime_root/'environment/agents/matraix/agents/persona/loader.py',runtime_root/'environment/agents/matraix/agents/persona/templating.py',runtime_root/'environment/agents/matraix/agents/persona/templates/persona_system.md.j2',runtime_root/'packages/playground/src/playground/model_client.py']
    runtime_parts.extend([Path(__file__).with_name('matraix_ranked_runtime.py'),
                          runtime_root/'src/matraix/persona_dimension_catalog.py',
                          runtime_root/'persona/schema/dimensions.json'])
    runtime_fingerprint={str(path):fingerprint(path) for path in runtime_parts}
    manifest={'schema':'method-b-run-v1','candidate_ids':[x.candidate_id for x in requested],'cohort_sha256':fingerprint(a.input),'cohort_id':co.manifest.cohort_id,'registry_sha256':fingerprint(a.registry),'guide_sha256':fingerprint(a.guide),'catalog_sha256':catalog_hash(cat),'snapshot':a.snapshot,'scenario':scenario.model_dump(mode='json'),'size':a.shortlist_size,'seed':a.seed,'mode':original_mode,'model':a.model,'temperature':0.0,'persona':PERSONA_VERSION,'prompt':PROMPT_VERSION,'response_schema':SCHEMA_VERSION,'runtime_fingerprint':runtime_fingerprint,'runtime_python':str(Path(a.runtime_python).resolve()),'matraix_root':str(Path(a.matraix_root).resolve()),'max_prompt_characters':a.max_prompt_characters}
    root=open_run(a.run_dir,manifest,resume=a.resume);completed=0;replayed=0;failed=0;prompts=[]
    for candidate in requested:
        shared,selected,sid=shortlist(candidate,cat,scenario,size=a.shortlist_size,seed=a.seed)
        req=request_identity(candidate=candidate,scenario=scenario,selected=selected,persona_version=PERSONA_VERSION,prompt_version=PROMPT_VERSION,schema_version=SCHEMA_VERSION,model=a.model,temperature=0.0,mode=original_mode,runtime_fingerprint=runtime_fingerprint)
        validator=lambda raw, _cand=candidate, _sel=selected:parse(raw,_cand,_sel,a.snapshot,2026,scenario.scenario_ref,prompt_version=PROMPT_VERSION,method='method-b-offline-stub' if original_mode=='offline' else 'method-b-matraix-persona-runtime')
        path=root/'results'/f'{candidate.candidate_id}.json'
        try:
            if path.exists():
                envelope,prov=replay(root,candidate.candidate_id,req,validator=validator);replayed+=1
            elif a.mode=='replay': raise ValueError('missing replay result')
            else:
                envelope,prov,raw,chosen=ranked_runtime_decision(candidate,cat,scenario,python=a.runtime_python,matraix_root=a.matraix_root,mode=a.mode,size=a.shortlist_size,seed=a.seed,model=a.model,authorized=a.authorize_inference,max_prompt_characters=a.max_prompt_characters,timeout=a.timeout,workdir=root)
                if chosen!=selected: raise ValueError('shared shortlist mismatch')
                save(root,candidate.candidate_id,req,raw,envelope,prov)
                completed+=1;prompts.append(prov['prompt_characters'])
        except Exception as exc:
            failed+=1;print(json.dumps({'candidate_id':candidate.candidate_id,'status':'failed','error_type':type(exc).__name__,'error':str(exc)[:250]}),flush=True)
    print(json.dumps({'mode':a.mode,'requested':len(requested),'new_completed':completed,'replayed':replayed,'failed':failed,'actual_model_calls_validated':completed if a.mode=='matraix' else 0,'actual_model_attempts':'not tracked' if a.mode=='matraix' else 0,'elapsed_seconds':round(time.perf_counter()-start,2),'prompt_characters_min':min(prompts) if prompts else None,'prompt_characters_max':max(prompts) if prompts else None}))
if __name__=='__main__':main()
