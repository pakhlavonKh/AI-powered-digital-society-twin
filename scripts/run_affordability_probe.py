"""Paired, survey-only MatrAIx experiment. No inference by default."""
import argparse
import json
import os
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import yaml

from societytwin.agents import matraix_runtime
from societytwin.candidates.contracts_v2 import Behavior, CandidateV2
from societytwin.candidates.matraix_ranked_runtime import persona_document
from societytwin.config import load_settings

ROOT = Path(__file__).resolve().parents[1]
TASK = ROOT / "experiments/affordability/task"
MODEL = "openai/gpt-4o-mini"
SENSITIVITY = {1.0: "Very sensitive", 0.0: "Insensitive"}
EXPECTED = {"c17": "university_b", "c42": "indifferent"}


def candidates():
    first = CandidateV2(
        cohort_id="ankara-tuition-v1", candidate_id="c17",
        demographics={"age": 18, "home_province": "06"},
        academic={"diploma_eligible": True},
        circumstances={"tuition_ceiling": {"amount": 200000, "period": "annual", "currency": "TRY"}},
        behavior=Behavior(financial_response_sensitivity=1.0),
    )
    return first, first.model_copy(update={
        "candidate_id": "c42", "behavior": Behavior(financial_response_sensitivity=0.0)
    })


def project(candidate):
    doc = persona_document(candidate)
    # The default loader otherwise exposes different IDs as names in the prompt.
    doc["display_name"] = "an Ankara university applicant"
    ceiling = candidate.circumstances.tuition_ceiling
    doc["dimensions"] = {
        "dst_applicant": f"{candidate.demographics.age}-year-old university applicant living in Ankara",
        "dst_tuition_budget": f"{ceiling.currency} {ceiling.amount:,.0f} per year, both offers affordable",
        "dst_financial_sensitivity": SENSITIVITY[candidate.behavior.financial_response_sensitivity]
        + " to differences in tuition within budget",
    }
    doc["summary"] = "Synthetic university applicant."
    return doc


def save(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def revision(root):
    return subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD"], text=True
    ).strip()


def evaluate(choices, live):
    if set(choices) != set(EXPECTED) or any(
        choice not in ("university_a", "university_b", "indifferent") for choice in choices.values()
    ):
        raise ValueError("Two valid linked responses required")
    result = {"choices": choices, "different": len(set(choices.values())) == 2,
              "behavioural_match": None, "status": "offline_smoke_only"}
    if live:
        result.update(behavioural_match=choices == EXPECTED,
                      status="expected_contrast" if choices == EXPECTED else "contrast_not_observed")
    return result


def run(out, live=False):
    settings = load_settings()
    credentials = {}
    if live:
        if not settings.live_execution_enabled or not os.getenv("OPENAI_API_KEY"):
            raise ValueError("Live execution requires enabled settings and OPENAI_API_KEY")
        credentials["OPENAI_API_KEY"] = os.environ["OPENAI_API_KEY"]
    out = out.resolve()
    runtime = matraix_runtime.MatraixRuntime(replace(settings, state_dir=out))
    status = runtime.national_status()
    if not status["available"]:
        raise RuntimeError(status["reasons"])
    upstream = runtime.matraix_root()[0]
    versions = {"twin_base": revision(ROOT), "matraix": revision(upstream)}
    out.mkdir(parents=True, exist_ok=False)
    task = shutil.copytree(TASK, out / "task")
    trials = []
    pair = candidates()
    for person in pair:
        folder = out / person.candidate_id
        folder.mkdir()
        save(folder / "candidate.json", person.model_dump(mode="json"))
        path = folder / "persona.yaml"
        path.write_text(yaml.safe_dump(project(person), sort_keys=False), encoding="utf-8")
        trials.append(dict(trial_id=person.candidate_id, persona_path=str(path),
                           task_dir=str(task), output_dir=str(folder)))
    job = dict(matraix_root=str(runtime.matraix_root()[0]), trials=trials,
               model=MODEL if live else "smoke/fake", temperature=0.0,
               transport="live" if live else "fake", max_calls=2 if live else 0,
               report_path=str(out / "batch_report.json"))
    save(out / "job.json", job)
    shutil.copyfile(__file__, out / "runner_snapshot.py")
    save(out / "protocol.json", dict(expected=EXPECTED, live_model=MODEL, versions=versions,
         runtime_python=str(runtime.runtime_python()), launcher_python=sys.version,
         judge_calls=0, rule="Both choices must match. Offline responses are unscored."))
    worker = Path(matraix_runtime.__file__).with_name("matraix_batch.py")
    process = runtime.run_script(worker, [str(out / "job.json")], out / "runtime.log",
                                 live=live, credentials=credentials)
    if not process.ok:
        raise RuntimeError(f"See {out / 'runtime.log'}")
    report = read(out / "batch_report.json")
    if report["provider_calls"] != job["max_calls"]:
        raise RuntimeError("Unexpected call count")
    choices = {}
    prompts = []
    for person in pair:
        cid = person.candidate_id
        result = read(out / cid / "trial_result.json")
        if not result["ok"] or result["provider_call"] != live:
            raise RuntimeError(f"Invalid trial {cid}, inspect trial_result.json")
        dimensions = project(person)["dimensions"]
        if not all(value in result["system"] for value in dimensions.values()):
            raise RuntimeError(f"Missing rendered candidate dimensions in {cid}")
        masked = result["system"].replace(dimensions["dst_financial_sensitivity"], "<sensitivity>")
        prompts.append((masked, result["user"]))
        choices[cid] = result["answers"][0]["value"]
    if prompts[0] != prompts[1]:
        raise RuntimeError("Different survey prompts")
    evaluation = evaluate(choices, live)
    save(out / "evaluation.json", evaluation)
    return evaluation


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New run directory")
    parser.add_argument("--live-two-calls", action="store_true", help="Authorize two OpenAI persona requests")
    args = parser.parse_args()
    print(json.dumps(run(args.output, args.live_two_calls), indent=2))
