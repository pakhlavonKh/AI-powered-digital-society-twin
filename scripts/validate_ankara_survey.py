"""Offline Step 2 replay. Arguments: extracted archive root and new output directory."""
from collections import Counter
from pathlib import Path
from statistics import mean
import json
import sys
from hashlib import sha256
from tempfile import TemporaryDirectory

from societytwin.candidates.demographics_v2 import FILES, DemographicConfig, build_cohort
from societytwin.candidates.academic_v2 import AcademicConfig, enrich
from societytwin.candidates.economic_v2 import EconomicConfig, enrich_economics
from societytwin.candidates.intelligence_v2 import IntelligenceConfig, enrich_intelligence

from societytwin.candidates.intelligence_v2 import FACTORS
from societytwin.candidates.method_a_engine import MethodConfig, Scenario, load_features, run
from societytwin.candidates.method_a_stabilization import stabilize_catalog
from societytwin.candidates.survey_v2 import (
    CohortManifest, CohortV2, PROBABILITY, SHARES, SurveyConfig, enrich_survey, restore_baseline,
)

SNAPSHOT = "sha256:e0e6cbb3e91e4a9dce26dde346f1d8af518cc97f682f65bb13887e96ac96aada"


def read(path):
    return path.read_text(encoding="utf8")


def lines(path):
    return list(map(json.loads, read(path).splitlines()))


def regenerate(a):
    """Replay the exact V1 source frame with the checked-out engine."""
    report = json.loads(read(a / "export_report.json"))
    cfg, seed = report["configs"], report["seed"]
    with TemporaryDirectory() as tmp:
        evidence = Path(tmp)
        for filename, expected in FILES.values():
            data = (Path("tuik_province_data/osym/evidence") / filename).read_bytes()
            if sha256(data).hexdigest() != expected:
                data = data.replace(b"\r\n", b"\n")
            assert sha256(data).hexdigest() == expected, filename
            (evidence / filename).write_bytes(data)
        demo, _ = build_cohort(report["size"], seed, DemographicConfig(**cfg["demographic"]), evidence)
        academic, _ = enrich(demo, AcademicConfig(**cfg["academic"]), evidence, seed)
        economic, _ = enrich_economics(academic, EconomicConfig(**cfg["economic"]), seed)
        intelligence, _ = enrich_intelligence(economic, IntelligenceConfig(**cfg["intelligence"]), seed)
    return economic, intelligence


def verify_replay(old, new):
    """Only allow tiny numeric differences across Python/platform builds."""
    if isinstance(old, dict):
        assert old.keys() == new.keys()
        for key in old:
            verify_replay(old[key], new[key])
    elif isinstance(old, (list, tuple)):
        for a, b in zip(old, new, strict=True):
            verify_replay(a, b)
    elif isinstance(old, float):
        assert abs(old - new) <= 1e-12
    else:
        assert old == new


def compare(source, baseline, donors, donor_manifest, ids, catalog, archive, out):
    n = len(ids)
    original = {c.candidate_id: c for c in baseline.candidates}
    reference = CohortV2(manifest=baseline.manifest.model_copy(update={"size": n}),
                         candidates=tuple(original[k] for k in ids))
    report = {}
    for arm in ("baseline", *PROBABILITY):
        cohort = reference
        if arm != "baseline":
            config = SurveyConfig(scenario=arm)
            cohort, answers = enrich_survey(source, donors, config, respondent_ids=ids, donor_manifest=donor_manifest)
            repeat, repeated = enrich_survey(source, donors, config, respondent_ids=ids, donor_manifest=donor_manifest)
            assert cohort.model_dump_json() == repeat.model_dump_json() and answers == repeated
            assert [r["candidate_id"] for r in answers] == ids
            counts = Counter(r["q2_empirical_broad_group"] for r in answers)
            assert counts == {k: pct*n//100 for k, pct in SHARES.items()}
            if n == 1000:
                archived = lines(archive / f"{arm}_survey_answers.jsonl")
                for row, old in zip(answers, archived, strict=True):
                    assert all(row[k] == old[k] for k in old.keys() & row.keys())
            if arm == "independent":
                example = dict(candidate=cohort.candidates[0].model_dump(mode="json"), answer=answers[0],
                               manifest=cohort.manifest.model_dump(mode="json"))
                (out / f"example-{n}.json").write_text(json.dumps(example, indent=2, ensure_ascii=False), encoding="utf8")
        assert [c.candidate_id for c in cohort.candidates] == ids
        for c in cohort.candidates:
            b = original[c.candidate_id]
            assert (c.demographics, c.academic, c.circumstances) == (b.demographics, b.academic, b.circumstances)
        prefs, _, _ = run(cohort, catalog, Scenario(scenario_ref="baseline"),
                          MethodConfig(restriction_policy="exclude_specialist"))
        first = {p.candidate_id: p.choices[0].program_code if p.choices else None for p in prefs}
        assert set(first) == set(ids)
        if arm == "baseline":
            before = first
        report[arm] = dict(
            weight_means=[round(mean(c.priorities.weights[k] for c in cohort.candidates), 5) for k in FACTORS],
            primary=dict(Counter(c.priorities.interests[0] if c.priorities.interests else "unknown"
                                 for c in cohort.candidates)),
            broad_fields=counts if arm != "baseline" else None,
            generated=sum(v is not None for v in first.values()),
            distinct_first_choices=len(set(first.values()) - {None}),
            changed_first=sum(first[k] != before[k] for k in ids),
            changed_weights=sum(c.priorities.weights != original[c.candidate_id].priorities.weights
                                for c in cohort.candidates),
        )
    (out / f"results-{n}.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(n, "validated", flush=True)


def main(root, out):
    if not __debug__:
        raise RuntimeError("validation requires assertions enabled")
    a = root / "DST_Ankara_Candidate_Survey_Preparation"
    v = root / "DST_Synthetic_University_Survey_Pilot_V1"
    archive = root / "DST_Evidence_Constrained_University_Survey_V2/results"
    source = CohortV2(manifest=CohortManifest.model_validate_json(read(a / "economic_manifest.json")),
                      candidates=lines(a / "candidate_profiles.jsonl"))
    donors = lines(v / "survey_answers.jsonl")
    ids = json.loads(read(a / "pilot_candidate_ids.json"))["candidate_ids"]
    assert len(ids) == len(donors) == 100 and set(ids) == {r["candidate_id"] for r in donors}
    assert len(source.candidates) == 1000
    baseline = restore_baseline(source, CohortManifest.model_validate_json(read(a / "baseline_manifest.json")),
                                lines(a / "experimental_baseline.jsonl"))
    donor_manifest = CohortManifest.model_validate_json(read(v / "survey_cohort_manifest.json"))
    lineage = donor_manifest.lineage
    assert lineage["source_economic_cohort_id"] == source.manifest.cohort_id
    assert lineage["source_economic_manifest_sha256"] == sha256((a / "economic_manifest.json").read_bytes()).hexdigest()
    assert lineage["raw_answer_sha256"] == sha256((v / "raw_responses.tsv").read_bytes()).hexdigest()
    fresh, original = regenerate(a)
    for old, new in zip(baseline.candidates, original.candidates, strict=True):
        # Partial baseline export omits the intelligence-stage evidence reference list.
        exclude = {"cohort_id", "evidence_refs"}
        verify_replay(old.model_dump(exclude=exclude), new.model_dump(exclude=exclude))
    guide = "tuik_province_data/osym/ankara_kilavuz_preplacement_2019_2026.csv"
    catalog, _, _ = load_features("data/processed/university/university.sqlite3", guide, SNAPSHOT,
                                  2026, "2026-07-01", "experimental")
    catalog = stabilize_catalog(catalog, guide, 2026)
    out.mkdir(parents=True, exist_ok=False)
    for selected in (ids, [c.candidate_id for c in source.candidates]):
        compare(fresh, original, donors, donor_manifest, selected, catalog, archive, out)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
