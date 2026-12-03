# Proposal: university registry schema v2 (admission scores and quota tracks)

Status: **proposal only, not implemented.** The registry schema (`src/societytwin/university/db.py`, schema v1) belongs to the
registry owner. Nothing in this branch changes it. This document asks the owner to accept, change or reject the extension.

## Why

The nationwide ÖSYM 2025 import (`societytwin.university.national_importer`) validates two kinds of data that schema v1 has
nowhere to store:

| Data in the prepared CSVs | Validated by the importer | Where it goes in v1 |
|---|---|---|
| General track (`genel`) quota and placed count | yes | `annual_admissions.quota`, `placed_students` |
| General track minimum and maximum placement score (absent where nobody was placed) | yes, 100–600 bounds, min ≤ max | **not stored** |
| Special quota tracks: `okul_birincisi`, `kadin_34_plus`, `depremzede`, `sehit_gazi_yakini` | yes | **not stored** |
| Score missingness class (`complete`, `genuinely_absent_zero_placed`) | yes | **not stored** |

Consequences today:

- Programs Explorer cannot show the official 2025 base and ceiling scores.
- The placement engine cannot be calibrated or checked against official cut-off scores.
- Special-track seats are left out of the simulated capacity, so the simulated seats are the general quota only.

## Constraint: v1 validation is strict

`initialize_database` accepts a version-1 file only if it has exactly the six v1 tables with definitions byte-identical to
`SCHEMA`. Adding a table to a v1 file would make every existing reader reject it. The extension therefore has to be a new
version number. It cannot be done silently inside v1.

## Proposed change (additive, v1 data untouched)

1. Add one table. No existing table or column changes:

```sql
CREATE TABLE admission_tracks (
    track_id INTEGER PRIMARY KEY,
    program_id INTEGER NOT NULL,
    snapshot_id TEXT NOT NULL REFERENCES source_snapshots(snapshot_id),
    admission_year INTEGER NOT NULL CHECK (
        typeof(admission_year) = 'integer' AND admission_year BETWEEN 1900 AND 9999),
    quota_track TEXT NOT NULL CHECK (quota_track IN
        ('genel', 'okul_birincisi', 'kadin_34_plus', 'depremzede', 'sehit_gazi_yakini')),
    quota INTEGER CHECK (quota IS NULL OR (typeof(quota) = 'integer' AND quota >= 0)),
    placed_students INTEGER CHECK (placed_students IS NULL OR
        (typeof(placed_students) = 'integer' AND placed_students >= 0)),
    -- Scores kept as published text to avoid float rounding; parsed for checks only.
    min_score TEXT,
    max_score TEXT,
    score_missingness TEXT NOT NULL CHECK (score_missingness IN ('complete', 'genuinely_absent_zero_placed')),
    source_sheet TEXT NOT NULL CHECK (length(trim(source_sheet)) > 0),
    source_row INTEGER NOT NULL CHECK (typeof(source_row) = 'integer' AND source_row > 0),
    UNIQUE (snapshot_id, program_id, admission_year, quota_track),
    FOREIGN KEY (program_id, snapshot_id) REFERENCES programs(program_id, snapshot_id),
    CHECK ((score_missingness = 'complete') = (min_score IS NOT NULL AND max_score IS NOT NULL))
);
```

2. Set `SCHEMA_VERSION = 2`. `initialize_database` would then:
   - create v2 for a new empty file;
   - accept a v2 file whose seven tables match exactly;
   - leave a v1 file readable as before (all six v1 tables are unchanged), and upgrade it only through an explicit
     `upgrade_to_v2(path)` that runs the one `CREATE TABLE` and bumps `user_version` in a single transaction. No data is
     rewritten or deleted.
3. `annual_admissions` keeps the general-track quota exactly as now, so the catalogue loader, the API and the placement
   simulator need no change. The `genel` row in `admission_tracks` duplicates it and must agree with it; the importer would
   check that.
4. Existing importers (`importer.py` for Excel, `osym_importer.py`) do not write `admission_tracks`. Their snapshots simply
   have no track rows.

## What would follow once accepted (not in this branch)

- `national_importer` writes every track row and drops the "not stored in schema v1" note.
- `GET …/catalogue` returns an optional `admission_tracks` list. The OpenAPI change is additive, so current clients still work.
- Programs Explorer shows base and ceiling scores and special-track seats, labelled as official ÖSYM 2025 figures.
- A separate decision is needed on whether simulated capacity should include special-track seats. Each track has its own
  eligibility rules that the synthetic cohort does not model, so including them should not be the default.

## Questions for the registry owner

1. Should we use a new version (v2) with an explicit upgrade step, or a separate side database file?
2. Should scores be stored as published text (proposed) or as REAL?
3. Should track rows go into the committed registry, or only into the local national database while ÖSYM reuse permission is
   pending?
