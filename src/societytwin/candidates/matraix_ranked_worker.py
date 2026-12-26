"""Subprocess worker using MatrAIx's real persona loader, template and JSON client."""
import importlib,json,sys,tempfile
from pathlib import Path

def main():
    job=json.load(sys.stdin); root=Path(job['matraix_root']).resolve()
    sys.path[:0]=[str(root),str(root/'src'),str(root/'environment/agents'),str(root/'packages/playground/src')]
    import yaml
    load_persona=importlib.import_module('matraix.agents.persona.loader').load_persona
    templating=importlib.import_module('matraix.agents.persona.templating')
    render_persona_template,default_templates_dir=templating.render_persona_template,templating.default_templates_dir
    with tempfile.TemporaryDirectory(prefix='method-b-persona-') as tmp:
        path=Path(tmp)/'persona.yaml';path.write_text(yaml.safe_dump(job['persona'],allow_unicode=True,sort_keys=False),encoding='utf8')
        path.with_name('manifest.json').write_text(json.dumps(job['manifest']), encoding='utf8')
        persona=load_persona(path)
        system=render_persona_template(default_templates_dir()/'persona_system.md.j2',persona)
        user=job['task']
        if len(system)+len(user)>job.get('max_prompt_characters',60000): raise ValueError('context character limit exceeded')
        if job['mode']=='offline':
            result=job['fixture_response']; provenance={'mode':'offline_fixture','model_invoked':False,'model':None}
        elif job['mode']=='matraix':
            if not job.get('model') or not job.get('authorized'): raise ValueError('explicit model and inference authorization required')
            build_json_client=importlib.import_module('playground.model_client').build_json_client
            client=build_json_client(job['model'],temperature=job['temperature'])
            result=client.complete_json(system,user)
            provenance={'mode':'matraix_upstream_json_client','model_invoked':True,'model':job['model']}
        else: raise ValueError('invalid runtime mode')
        print(json.dumps({'response':result,'provenance':provenance,'persona_system':system},ensure_ascii=False))
if __name__=='__main__': main()
