"""Versioned ranked task adapter to the local MatrAIx persona runtime."""
from __future__ import annotations
import json,os,subprocess
from pathlib import Path

class RuntimeErrorDetail(RuntimeError): pass

def persona_document(candidate):
    # Applicant facts that do not fit the upstream schema remain in the task.
    return {'persona_id':candidate.candidate_id,'version':'candidate-university-persona-v1','dimensions':{},'summary':'Synthetic university applicant; authoritative candidate data are in the task context.'}

def invoke(*,python,matraix_root,candidate,task,mode,fixture_response=None,model=None,temperature=0.0,authorized=False,timeout=60,workdir=None,max_prompt_characters=60000):
    if mode not in ('offline','matraix'): raise ValueError('explicit supported runtime mode required')
    if mode=='matraix' and (not authorized or not model): raise ValueError('actual inference requires explicit authorization and model identity')
    root=Path(matraix_root).resolve();exe=Path(python).resolve();worker=Path(__file__).with_name('matraix_ranked_worker.py').resolve()
    if not (root/'environment/agents/matraix/agents/persona/loader.py').is_file() or not exe.is_file(): raise RuntimeErrorDetail('MatrAIx checkout or interpreter unavailable')
    job={'matraix_root':str(root),'mode':mode,'persona':persona_document(candidate),'task':task,'fixture_response':fixture_response,'model':model,'temperature':temperature,'authorized':authorized,'max_prompt_characters':max_prompt_characters}
    env={k:v for k,v in os.environ.items() if k in ('SYSTEMROOT','WINDIR','PATH','TEMP','TMP','USERPROFILE')}
    if workdir: env.update(TEMP=str(Path(workdir).resolve()),TMP=str(Path(workdir).resolve()))
    if mode=='offline': env.update(HTTP_PROXY='http://127.0.0.1:9',HTTPS_PROXY='http://127.0.0.1:9',ALL_PROXY='http://127.0.0.1:9')
    if mode=='matraix':
        for k in ('OPENAI_API_KEY','OPENAI_BASE_URL','ANTHROPIC_API_KEY','OPENROUTER_API_KEY','DASHSCOPE_API_KEY','GEMINI_API_KEY','GOOGLE_API_KEY','MATRIX_PERSONA_MODEL'):
            if k in os.environ: env[k]=os.environ[k]
    try:
        proc=subprocess.run([str(exe),'-I','-B','-X','utf8',str(worker)],input=json.dumps(job,ensure_ascii=False),text=True,encoding='utf8',capture_output=True,timeout=timeout,env=env,cwd=root)
    except subprocess.TimeoutExpired as exc: raise RuntimeErrorDetail('MatrAIx runtime timeout') from exc
    if proc.returncode: raise RuntimeErrorDetail('MatrAIx worker failed' + (': '+proc.stderr[-1200:] if mode=='offline' else ' (details suppressed to protect credentials)'))
    try: return json.loads(proc.stdout)
    except json.JSONDecodeError as exc: raise RuntimeErrorDetail('MatrAIx worker returned invalid output') from exc
