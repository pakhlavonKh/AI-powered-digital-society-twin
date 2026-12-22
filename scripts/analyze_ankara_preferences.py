"""Paired Method A diagnostics. Hybrid inputs are for sensitivity only."""
from pathlib import Path
from statistics import correlation
import sys

from run_ankara_placement import inputs, SNAPSHOT
from societytwin.candidates.contracts_v2 import CohortV2
from societytwin.candidates.method_a_engine import MethodConfig, run
from societytwin.candidates.survey_placement import CONFIG, SCENARIO, check, offerings, save
from societytwin.candidates.survey_v2 import PROBABILITY


def first(cohort, catalog, cfg):
    lists, stats, _ = run(cohort, catalog, SCENARIO, cfg)
    return [p.choices[0].program_code if p.choices else None for p in lists], stats["compatible_pairs"]


def changed(a, b):
    return sum(x != y for x, y in zip(a, b, strict=True))


def hybrid(base, survey, keys):
    candidates = []
    for a, b in zip(base.candidates, survey.candidates, strict=True):
        check(a.candidate_id == b.candidate_id, "unpaired sensitivity inputs")
        updates = {k: getattr(b.priorities, k) for k in keys}
        candidates.append(a.model_copy(update={"priorities": a.priorities.model_copy(update=updates)}))
    return base.model_copy(update={"candidates": tuple(candidates)})


def main(root, out):
    _, base, _, _, _, full, guide, _ = inputs(root)
    reduced, _, _ = offerings(full, guide, SNAPSHOT, 1000)
    cfg = MethodConfig(restriction_policy="exclude_specialist")
    ref, count = first(base, full, cfg)
    reduced_ref, _ = first(base, reduced, CONFIG)
    report = {"baseline": {"catalog_shift": changed(ref, reduced_ref), "compatible_pairs": count}}
    interests = ("interests", "interest_affinities")
    blocks = {"interests": interests, "weights": ("weights",),
              "province_language": ("preferred_province", "preferred_language"),
              "interests_weights": interests + ("weights",)}
    for arm in PROBABILITY:
        survey = CohortV2.model_validate_json((out / arm / "cohort.json").read_bytes())
        target, pairs = first(survey, full, cfg)
        check(pairs == count and target == first(survey, full, cfg)[0], "unstable ranking or pool")
        reduced_first, _ = first(survey, reduced, CONFIG)
        check([bool(x) for x in target] == [bool(x) for x in ref], "different list coverage")
        stats = dict(all_changes=changed(ref, target), compatible_pairs=pairs,
                     catalog_shift=changed(target, reduced_first), reduced_changes=changed(reduced_ref, reduced_first))
        for label, keys in blocks.items():
            swapped, size = first(hybrid(base, survey, keys), full, cfg)
            check(size == count, "changed compatible pool")
            stats[label] = changed(ref, swapped)
        stats["all_priorities_without_traits"] = changed(
            target, first(hybrid(base, survey, interests + blocks["weights"] + blocks["province_language"]), full, cfg)[0])
        report[arm] = stats
    for arm, stats in report.items():
        cohort = CohortV2.model_validate_json((out / arm / "cohort.json").read_bytes())
        budgets = [c.circumstances.annual_education_budget.amount for c in cohort.candidates]
        stats["budget_affordability_r"] = correlation(budgets, [c.priorities.weights["affordability"]
                                                                for c in cohort.candidates])
    save(out / "sensitivity.json", report)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
