"""Run from the repository root with PYTHONPATH=src. No historical outcome inputs."""
from hashlib import sha256
import json
from pathlib import Path
import sys

from validate_ankara_survey import SNAPSHOT, lines, read, regenerate
from societytwin.candidates.method_a_engine import load_features
from societytwin.candidates.method_a_stabilization import stabilize_catalog
from societytwin.candidates.survey_v2 import PROBABILITY, SurveyConfig, enrich_survey
from societytwin.candidates.survey_placement import check, execute, offerings, save
from societytwin.candidates.contracts_v2 import CohortManifest, CohortV2


def inputs(root):
    a = root / "DST_Ankara_Candidate_Survey_Preparation"
    v = root / "DST_Synthetic_University_Survey_Pilot_V1"
    source, original = regenerate(a)
    check(source.manifest.seed == original.manifest.seed == 42, "unexpected candidate seed")
    manifest = CohortManifest.model_validate_json(read(v / "survey_cohort_manifest.json"))
    donors = lines(v / "survey_answers.jsonl")
    pilot = json.loads(read(a / "pilot_candidate_ids.json"))["candidate_ids"]
    check(len(pilot) == len(donors) == 100 and set(pilot) == {r["candidate_id"] for r in donors},
          "pilot identity mismatch")
    check(manifest.lineage["raw_answer_sha256"] == sha256((v / "raw_responses.tsv").read_bytes()).hexdigest(),
          "donor provenance mismatch")
    check(manifest.lineage["source_economic_manifest_sha256"] ==
          sha256((a / "economic_manifest.json").read_bytes()).hexdigest(), "wrong donor frame")
    db = Path("data/processed/university/university.sqlite3")
    guide = Path("tuik_province_data/osym/ankara_kilavuz_preplacement_2019_2026.csv")
    check(sha256(db.read_bytes()).hexdigest() == "737371158ae4d446b9fe0c98b63160d25f56d0cb8a72a7159e74cfb0f4a1f7cf",
          "unexpected registry vintage")
    check(sha256(guide.read_bytes().replace(b"\r\n", b"\n")).hexdigest() ==
          "83aa00f32f485df03fa758e651651c4d0f18e5f35aa7f3d76805ee0655d4e2d6", "unexpected guide vintage")
    catalog, _, _ = load_features(str(db), str(guide), SNAPSHOT, 2026, "2026-07-01", "experimental")
    catalog = stabilize_catalog(catalog, str(guide), 2026)
    return source, original, donors, manifest, pilot, catalog, guide, db


def main(root, out, smoke=False):
    if not __debug__:
        raise RuntimeError("enable assertions for evidence checks")
    source, original, donors, manifest, pilot, full, guide, db = inputs(root)
    ids = [c.candidate_id for c in source.candidates]
    check(len(ids) == 1000, "expected 1000 applicants")
    if smoke:
        ids = pilot
        selected = {c.candidate_id: c for c in original.candidates}
        key = original.manifest.cohort_id + "-pilot"
        original = CohortV2(manifest=original.manifest.model_copy(update={"size": len(ids), "cohort_id": key}),
                            candidates=tuple(selected[k].model_copy(update={"cohort_id": key}) for k in ids))
    catalog, programs, quotas = offerings(full, guide, SNAPSHOT, len(ids))
    out.mkdir(exist_ok=False)
    save(out / "inputs.json", dict(snapshot=SNAPSHOT, quotas=quotas, economic_id=source.manifest.cohort_id,
        guide_sha256=sha256(guide.read_bytes()).hexdigest(), registry_sha256=sha256(db.read_bytes()).hexdigest(),
        programs=[p.model_dump(mode="json") for p in programs],
        features=[row["feature"].model_dump(mode="json") for row in catalog]))
    report, before = {}, None
    for arm in ("baseline", *PROBABILITY):
        cohort, answers = original, ()
        if arm != "baseline":
            cohort, answers = enrich_survey(source, donors, SurveyConfig(scenario=arm),
                                            respondent_ids=ids, donor_manifest=manifest)
        for a, b in zip(original.candidates, cohort.candidates, strict=True):
            check((a.candidate_id, a.demographics, a.academic, a.circumstances) ==
                  (b.candidate_id, b.demographics, b.academic, b.circumstances), "unpaired candidates")
        metrics, pair = execute(out / arm, cohort, answers, catalog, programs, SNAPSHOT, before)
        if before is None:
            before = pair
        report[arm] = metrics
        print(arm, metrics["placed"], metrics["changed"], flush=True)
    check(len({r["compatible_pairs"] for r in report.values()}) == 1, "changed compatibility count")
    save(out / "comparison.json", report)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), "--smoke" in sys.argv[3:])
