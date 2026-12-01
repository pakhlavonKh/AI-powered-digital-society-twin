"""Strict manifest-bound per-candidate storage for offline replay and resume."""
from __future__ import annotations
import hashlib,json,os,tempfile
from pathlib import Path

def canonical(value): return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def key(value): return hashlib.sha256(canonical(value).encode('utf8')).hexdigest()
def atomic_new(path,payload):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    data=canonical(payload).encode('utf8')
    # Hard-link publication fails closed if a result already exists.
    fd,tmp=tempfile.mkstemp(prefix='.pending-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f: f.write(data); f.flush(); os.fsync(f.fileno())
        os.link(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def open_run(directory,manifest,*,resume=False):
    root=Path(directory);file=root/'manifest.json'
    if resume:
        previous=json.loads(file.read_text(encoding='utf8'))
        if previous!=manifest: raise ValueError('run manifest mismatch')
    else:
        if root.exists(): raise FileExistsError('refusing existing run directory')
        root.mkdir(parents=True);atomic_new(file,manifest)
    return root

def request_identity(*,candidate,scenario,selected,persona_version,prompt_version,schema_version,model,temperature,mode,runtime_fingerprint=None):
    return key({'candidate':candidate.model_dump(mode='json'),'scenario':scenario.model_dump(mode='json'),'selected_ordered':selected,'persona_version':persona_version,'prompt_version':prompt_version,'schema_version':schema_version,'model':model,'temperature':temperature,'mode':mode,'runtime_fingerprint':runtime_fingerprint})

def save(root,candidate_id,request_hash,raw,envelope,provenance):
    if not candidate_id or any(ch not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for ch in candidate_id): raise ValueError('invalid candidate identifier')
    payload={'candidate_id':candidate_id,'request_sha256':request_hash,'raw':raw,'raw_sha256':hashlib.sha256(raw.encode('utf8')).hexdigest(),'envelope':envelope.model_dump(mode='json'),'provenance':provenance}
    atomic_new(Path(root)/'results'/f'{candidate_id}.json',payload)
    return payload

def replay(root,candidate_id,expected_request_hash,*,validator):
    payload=json.loads((Path(root)/'results'/f'{candidate_id}.json').read_text(encoding='utf8'))
    if payload['candidate_id']!=candidate_id or payload['request_sha256']!=expected_request_hash or hashlib.sha256(payload['raw'].encode('utf8')).hexdigest()!=payload['raw_sha256']: raise ValueError('replay integrity or request identity mismatch')
    envelope=validator(payload['raw'])
    if envelope.model_dump(mode='json')!=payload['envelope']: raise ValueError('replay validation mismatch')
    return envelope,dict(payload['provenance'],replay=True,new_model_calls=0)
