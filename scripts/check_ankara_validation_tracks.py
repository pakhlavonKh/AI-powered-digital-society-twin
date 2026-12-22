"""Separate synthetic replay checks from count forecasts and absent human evidence."""
from collections import Counter
import csv
import json
from pathlib import Path
import sys

from societytwin.candidates.survey_v2 import SHARES, PROBABILITY
from societytwin.forecasting.ankara_history import digest, require, verify, write


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def synthetic(first, replay):
    base = read(first / "baseline/cohort.json")["candidates"]
    require(len(base) == len({r["candidate_id"] for r in base}) == 1000, "invalid population")
    records = {}
    for arm in ("baseline", *PROBABILITY):
        for name in ("cohort", "answers", "preferences", "placement", "bridge", "config"):
            file = f"{arm}/{name}.json"
            require(digest(first / file) == digest(replay / file), f"replay mismatch {file}")
        group = first / arm
        answers = read(group / "answers.json")
        cohort = read(group / "cohort.json")["candidates"]
        lists = read(group / "preferences.json")
        results = read(group / "placement.json")
        require(results["manifest"]["invariants_passed"], "engine invariant violation")
        meta = results["aggregate_metrics"]["intervention_metadata"]
        require(meta["submitted_preferences_sha256"] == meta["consumed_preferences_sha256"]
                and not meta["preference_lists_regenerated"], "list replacement")
        for a, b, p in zip(base, cohort, lists, strict=True):
            require(all(a[k] == b[k] for k in ("candidate_id", "demographics", "academic", "circumstances"))
                    and b["demographics"]["home_province"] == "06" and p["candidate_id"] == b["candidate_id"]
                    and p["cohort_id"] == b["cohort_id"], "unpaired profile")
        if arm == "baseline":
            require(not answers, "unexpected survey")
        else:
            require(Counter(r["q2_empirical_broad_group"] for r in answers) ==
                    {k: 10*v for k, v in SHARES.items()}, "field constraint failure")
            for b, answer in zip(cohort, answers, strict=True):
                require(answer["candidate_id"] == b["candidate_id"] and answer["scenario"] == arm
                        and answer["data_origin"] == "synthetic_evidence_constrained"
                        and b["priorities"]["weights"] == {k: v/100 for k,v in answer["q1_points"].items()}
                        and b["priorities"]["interests"] == answer["q2_ranked_fields"], "survey mismatch")
        records[arm] = dict(paired=len(cohort), answers=len(answers), nonempty=sum(bool(p["choices"]) for p in lists),
                            replay_equal=True, placement_invariants=True)
    return records


def main(first, replay, template, frozen, token):
    require(first.resolve() != replay.resolve(), "two distinct runs required")
    verify(frozen, token)
    with template.open(encoding="utf-8-sig") as f:
        require(not list(csv.DictReader(f)), "human rows need independent provenance review before scoring")
    write(frozen / "tracks.json", {
        "A_synthetic_only": synthetic(first, replay),
        "B_program_counts_only": read(frozen / "evaluation/metrics.json")["all_programs"],
        "integrated_historical_comparison": {"status": "not validated", "blocked_by": [
            "missing dated origin and achievement joint distribution", "no 2024 financial catalog",
            "2026 survey evidence postdates target", "incompatible geographic and quota frames"]},
        "C_independent_human_choices": {"status": "not validated", "template_rows": 0},
    })


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:5]), sys.argv[5])
