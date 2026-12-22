"""Post-freeze source reconciliation. Raw outcomes never enter fitting or prediction."""
import argparse
from pathlib import Path

import pandas as pd

from societytwin.forecasting.ankara_history import (
    KEY, MODELS, ROOT, TARGET, TEST, cluster_ranges, digest, require, summarize, verify, write,
)


def load(path, keys):
    frame = pd.read_csv(path, encoding="utf-8-sig", dtype={"program_code": str}, keep_default_na=False)
    frame = frame.rename(columns={"admission_year": "year"})
    require(not frame.duplicated(keys).any(), f"duplicate source key in {path}")
    return frame


def audit(folder, receipt, archive):
    verify(folder, receipt)
    evaluation = folder / "evaluation"
    programs = ROOT / "ankara_programs_2019_2026_validated.csv"
    tracks = ROOT / "ankara_admissions_tracks_2019_2026_validated.csv"
    prog = load(programs, KEY)
    data = load(tracks, KEY + ["quota_track"])
    general = data[data.quota_track == "genel"]
    require(len(general) == len(prog), "incomplete general track")
    raw = prog.merge(general[KEY + ["quota", "placed"]], on=KEY, validate="one_to_one")
    require(len(raw) == len(prog), "program keys differ")
    train = load(folder / "train.csv", KEY)
    predicted = load(folder / "predictions.csv", KEY)
    scored = load(evaluation / "program_errors.csv", KEY)
    ref = load(archive / "test_features_and_frozen_predictions.csv", KEY)
    reference = predicted.merge(ref[KEY + MODELS], on=KEY, suffixes=("", "_ref"), validate="one_to_one")
    require(len(reference) == len(predicted) == len(ref) and
            all((reference[m] == reference[m+"_ref"]).all() for m in MODELS), "archive prediction discrepancy")
    for frame, name in [(train, "train.csv"), (scored, "test_labels.csv")]:
        old = load(archive / name, KEY)
        compare = frame.merge(old[KEY + [TARGET]], on=KEY, suffixes=("", "_ref"), validate="one_to_one")
        require(len(compare) == len(frame) == len(old) and (compare.target_placed == compare.target_placed_ref).all(),
                "archive labels differ")
        joined = frame.merge(raw, on=KEY, validate="one_to_one", suffixes=("", "_official"))
        require(len(joined) == len(frame) and (joined.campus_city == "ANKARA").all()
                and (joined.quota == joined.general_quota).all() and (joined.placed == joined.target_placed).all(),
                "source disagreement")
    full = predicted.merge(raw[raw.year == TEST][KEY + ["quota", "placed", "university_name_official",
                           "campus_city", "verification_status"]], on=KEY, validate="one_to_one")
    require(len(full) == len(predicted) and (full.quota == full.general_quota).all()
            and (full.verification_status == "verified").all(), "2024 source discrepancy")
    local = full[full.campus_city == "ANKARA"].copy()
    local[TARGET] = local.placed
    local["registry_match"] = local.program_code.isin(scored.program_code)
    local["guide_institution"] = local.university
    local["university"] = local.university_name_official
    primary = local[local.registry_match]
    omitted = local[~local.registry_match]
    require(len(primary) == len(scored) and len(omitted) == 220, "unexpected source coverage")
    prior = set(prog[prog.year < TEST].program_code)
    debut = primary[~primary.program_code.isin(prior)]
    totals = primary.groupby("university")[[TARGET] + MODELS].sum()
    report = dict(
        source_hashes={p.name: digest(p) for p in [programs, tracks]}, archive_predictions_equal=len(reference),
        campus_counts=full.campus_city.value_counts().to_dict(), general_rows=len(general), track_rows=len(data),
        annual_ankara=prog[prog.campus_city == "ANKARA"].year.value_counts().to_dict(),
        changed_identity_codes=int((prog.drop_duplicates(["program_code", "university_name_official",
                                "degree_level", "score_type"]).groupby("program_code").size() > 1).sum()),
        changed_title_codes=int((prog.groupby("program_code").program_name_official.nunique() > 1).sum()),
        changed_scholarship_codes=int((prog.groupby("program_code").scholarship_tier.nunique() > 1).sum()),
        canonical_universities=summarize(totals), university_cluster_ranges=cluster_ranges(primary),
        omitted_ankara=summarize(omitted), full_ankara=summarize(local), first_in_raw_panel=summarize(debut))
    for m in MODELS:
        totals[m + "_error"] = totals[m] - totals[TARGET]
        local[m + "_error"] = local[m] - local[TARGET]
    totals.to_csv(evaluation / "official_university_errors.csv", mode="x")
    local.to_csv(evaluation / "expanded_ankara.csv", index=False, mode="x")
    write(evaluation / "source_audit.json", report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("receipt")
    parser.add_argument("archive_results", type=Path)
    args = parser.parse_args()
    audit(args.directory, args.receipt, args.archive_results)
