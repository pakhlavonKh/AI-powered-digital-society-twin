"""Versioned ranked task adapter to the local MatrAIx persona runtime."""
from __future__ import annotations
import json,os,subprocess
from pathlib import Path

from societytwin.national.geography import BY_CODE
from societytwin.national.matraix_projection import ProjectionError, validate_catalog_dimensions

PERSONA_VERSION = "candidate-university-persona-v2"
# Reviewed against MatrAIx 3633d8d. Graduation status alone does not establish
# completed schooling, and applicant status alone does not imply enrolment.
AGE_BANDS = ((4, "Under 5"), (12, "5-12"), (17, "13-17"), (24, "18-24"),
             (34, "25-34"), (44, "35-44"), (54, "45-54"), (64, "55-64"),
             (74, "65-74"), (84, "75-84"), (120, "85+"))
EDUCATION = {level: level for level in (
    "No formal", "Primary", "Secondary", "Vocational / cert", "Some college",
    "Associate's", "Bachelor's", "Master's", "Doctorate", "Postdoc",
)}
EDUCATION["secondary_completed"] = "Secondary"
LABELS = {
    "dst_sex": "Administrative sex",
    "dst_financial_sensitivity": "Financial response sensitivity (0 = insensitive, 1 = very sensitive)",
    "dst_interests": "Ranked academic interests",
    "dst_weights": "Baseline preference weights",
    "dst_results": "Exam results by cycle and score type",
}


def _known(value):
    """Filter missing values recursively without losing zero or false."""
    if isinstance(value, str) and value.strip().casefold() in {
        "", "unknown", "not_applicable", "unspecified", "none", "null", "n/a"
    }:
        return None
    if isinstance(value, dict):
        return {k: v for k, raw in value.items() if (v := _known(raw)) is not None} or None
    if isinstance(value, (list, tuple)):
        return [v for raw in value if (v := _known(raw)) is not None] or None
    return value


def _extension(dims, key, value):
    value = _known(value)
    if value is None:
        return
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    dims["dst_" + key] = str(value)


def overlay_manifest(document):
    """MatrAIx reads these study labels from manifest.json beside persona.yaml."""
    return {"overlay_dimensions": [
        {"id": key, "label": LABELS.get(key, key[4:].replace("_", " ").capitalize()),
         "values": [value]}
        for key, value in document["dimensions"].items() if key.startswith("dst_")
    ]}


class RuntimeErrorDetail(RuntimeError): pass

def persona_document(candidate, *, catalog=None):
    """Project only reviewed CandidateV2 fields. No implicit defaults or metadata passthrough."""
    demo = candidate.demographics
    dims, originals = {}, {}
    if demo.age is not None:
        dims["age_bracket"] = next(label for limit, label in AGE_BANDS if demo.age <= limit)
        originals["age"] = demo.age
    else:
        _extension(dims, "age_source_bin", demo.age_source_bin)
    if demo.educational_background in EDUCATION:
        dims["highest_education"] = EDUCATION[demo.educational_background]
        originals["educational_background"] = demo.educational_background
    else:
        _extension(dims, "educational_background", demo.educational_background)
    if demo.applicant_status in ("student", "Student", "currently_enrolled_student"):
        dims["life_stage"] = "Student"
        originals["applicant_status"] = demo.applicant_status
    else:
        _extension(dims, "applicant_status", demo.applicant_status)
    if catalog is not None:
        check = validate_catalog_dimensions({"dimensions": dims}, catalog)
        if check["findings"]:
            raise ProjectionError("; ".join(check["findings"]))

    province = BY_CODE.get(demo.home_province)
    _extension(dims, "home_province", f"{province.name} ({province.code})" if province else demo.home_province)
    _extension(dims, "sex", demo.sex)
    # Keep exact money units, reference periods and estimated vs observed ranks.
    for section, keys in (
        (candidate.academic, ("diploma_eligible", "diploma_grade", "obp_contribution",
                              "exam_registration", "exam_attendance", "availability", "results")),
        (candidate.circumstances, ("household_resource_category", "household_income",
            "accessible_resources", "family_contribution", "support_in_budget",
            "annual_education_budget", "tuition_ceiling", "external_support", "need_aid_grant",
            "liquid_budget", "accommodation", "allowed_provinces", "relocation_constraints",
            "practical_constraints")),
        (candidate.behavior, ("financial_response_sensitivity", "relocation_flexibility",
                              "subject_flexibility", "admission_uncertainty_tolerance")),
        (candidate.priorities, ("interests", "interest_affinities", "preferred_province",
                                "preferred_language", "weights")),
    ):
        if section is None:
            continue
        fields = section.model_dump(mode="json", include=set(keys), exclude_none=True)
        for key, value in fields.items():
            if key == "results":
                for result in value:
                    result.pop("estimated_rank_method", None)
            name = "financial_sensitivity" if key == "financial_response_sensitivity" else key
            _extension(dims, name, value)
    return {"persona_id": candidate.candidate_id, "version": PERSONA_VERSION,
            "display_name": "a university applicant", "dimensions": dims,
            "metadata": {"original_values": originals}}

def invoke(*,python,matraix_root,candidate,task,mode,fixture_response=None,model=None,temperature=0.0,authorized=False,timeout=60,workdir=None,max_prompt_characters=60000):
    if mode not in ('offline','matraix'): raise ValueError('explicit supported runtime mode required')
    if mode=='matraix' and (not authorized or not model): raise ValueError('actual inference requires explicit authorization and model identity')
    root=Path(matraix_root).resolve();exe=Path(python).resolve();worker=Path(__file__).with_name('matraix_ranked_worker.py').resolve()
    if not (root/'environment/agents/matraix/agents/persona/loader.py').is_file() or not exe.is_file(): raise RuntimeErrorDetail('MatrAIx checkout or interpreter unavailable')
    job={'matraix_root':str(root),'mode':mode,'persona':persona_document(candidate),'task':task,'fixture_response':fixture_response,'model':model,'temperature':temperature,'authorized':authorized,'max_prompt_characters':max_prompt_characters}
    job["manifest"] = overlay_manifest(job["persona"])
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
