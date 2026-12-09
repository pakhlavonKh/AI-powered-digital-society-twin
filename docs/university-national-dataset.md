# Nationwide ÖSYM 2025 registry: local setup, simulation workflow and limits

This runbook covers running the University Simulation pages (Programs, Candidates, Scenario Setup, Placement Results,
Compare) against the nationwide ÖSYM 2025 YKS Table 4 data on your own machine. Read the licensing section first: the
data is local-only for now.

## 1. Licensing and provenance

| Item | Status |
|---|---|
| Official source | ÖSYM, *2025 YKS Yerleştirme Sonuçlarına İlişkin Sayısal Bilgiler*, Table 4 (`tablo4_ykd25082025.xlsx`, SHA-256 `8def915e…c055`). |
| Reuse / redistribution permission | **Not confirmed.** A request to ÖSYM is pending. |
| What this means | The prepared CSVs, the local database and the import report are git-ignored. The importer refuses to write into the committed registry. Do not commit, publish, attach or share exports or screenshots of national data until permission is confirmed. |
| Verification | The snapshot is recorded as `unverified`. The CSVs are `parsed_reconciled` against the workbook, which is not the team's manual verification. |
| Official vs synthetic | Registry rows (names, codes, score types, quotas, placed counts, scholarship tiers) are **official ÖSYM values**, stored unchanged. Applicants, their scores, preferences and all placement outcomes are **synthetic** and produced by the SocietyTwin placement engine under hypothetical simplified rules. They are **not** YKS results or ÖSYM placements. The UI labels each kind on every page. |
| Logos | Only institutions listed in `frontend/src/lib/university/logos.ts` show a logo (Wikimedia Commons PD-textlogo, identification use only). All others show the neutral fallback until reuse is confirmed. See the *University Logo Integration* board item. |

Details of the prepared files are in the git-ignored `data/processed/osym_national_2025/PROVENANCE.md`.

## 2. Installation

Requirements: Python 3.12 with the project virtualenv, Node.js 22+ and npm.

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'   # once
cd frontend && npm ci && cd ..                                  # once
```

## 3. Import the national dataset (local only)

The prepared CSVs must already be in `data/processed/osym_national_2025/`. They are not in git; get them from the data owner.

```bash
PYTHONPATH=src .venv/bin/python -m societytwin.university.national_importer
# writes data/processed/osym_national_2025/university_registry.sqlite3 (git-ignored)
#        data/processed/osym_national_2025/registry-import-report.json   (git-ignored)
```

- The new database starts as a copy of the committed registry, so the Ankara snapshots stay available next to the national
  one. Use `--no-seed` to start empty.
- Validation runs before anything is written. Any blocking error (bad program code, score type, quota, score bounds, a
  university with two codes, and so on) stops the import and writes nothing.
- Re-running with the same files reuses the existing snapshot (content-addressed `sha256:` id).
- The import report (`registry-import-report.json`, git-ignored) lists the counts and checks. Compare them with the
  preparation `validation_report.json`; they must reconcile.

## 4. Start the API and the frontend

Terminal 1, the API on the national database:

```bash
PYTHONPATH=src SOCIETYTWIN_DISABLE_DOTENV=1 \
SOCIETYTWIN_UNIVERSITY_DB="$PWD/data/processed/osym_national_2025/university_registry.sqlite3" \
.venv/bin/python -m uvicorn --factory societytwin.api.app:app_factory --host 127.0.0.1 --port 8000
```

Terminal 2, the frontend:

```bash
cd frontend
npm run dev            # http://127.0.0.1:3000/university/programs, proxies /api/v2 to 127.0.0.1:8000
```

To use another API port, set `SOCIETYTWIN_API_ORIGIN` (server-side only, never sent to the browser):

```bash
SOCIETYTWIN_API_ORIGIN=http://127.0.0.1:8811 npx next dev --hostname 127.0.0.1 --port 3000
# production build: rewrites are fixed at build time, so set the variable for both commands
SOCIETYTWIN_API_ORIGIN=http://127.0.0.1:8811 npx next build
SOCIETYTWIN_API_ORIGIN=http://127.0.0.1:8811 npx next start --hostname 127.0.0.1 --port 3210
```

Troubleshooting:

- **`⨯ Another next dev server is already running`**: Next 16 allows one `next dev` per project folder. Use the running
  server, stop it (`kill <PID>` as printed), or use `next build && next start` on another port as above.
- **`422 extra_forbidden` on `preset` / `snapshot_id`**: the API process is older than the code. Restart uvicorn.
- **The Programs page shows only Ankara snapshots**: the API is not using `SOCIETYTWIN_UNIVERSITY_DB`. Choose
  "ÖSYM 2025 Table 4 (national, local import)" in **Registry snapshot**, or check the variable.
- **Data source**: the top bar's **Data source** menu switches between the registry API (default) and the synthetic
  fixture demo (`?source=fixture`). The choice is remembered for the browser tab.

## 5. API configuration reference

| Setting | Purpose | Default |
|---|---|---|
| `SOCIETYTWIN_UNIVERSITY_DB` | Registry SQLite file read by `/api/v2/university-registry/*` and by snapshot placement runs | `data/processed/university/university.sqlite3` (committed, Ankara) |
| `SOCIETYTWIN_STATE_DIR` | Where placement runs (with their synthetic cohorts) are stored | project state folder |
| `SOCIETYTWIN_API_ORIGIN` | Frontend proxy target (Next server only) | `http://127.0.0.1:8000` |

Endpoints used by the explorer:

- `GET /api/v2/university-registry/snapshots` lists the registry snapshots.
- `GET /api/v2/university-registry/snapshots/{snapshot_id}/catalogue` returns the full snapshot (universities, programs,
  admissions, tuition, issues). It was added on this branch.
- `POST /api/v2/placement/runs` and `GET /api/v2/placement/runs[/{id}]` create, list and read runs. Optional request fields
  added on this branch: `snapshot_id`, `admission_year`, `university_keys`, `scale_quotas_to_cohort`, `label`, `preset`.
  Requests without them behave exactly as before (demo catalogue).

## 6. Simulation workflow

1. **Programs**: browse the official registry. Search (Turkish-aware), filter (year, score type, scholarship, institution
   type, university, language), sort and page. Filters live in the URL, so a view can be shared. Program details show the
   official institution name, source sheet and row, and data-quality issues.
2. **Scenario Setup**: choose a preset (Baseline, Increased quotas, Reduced quotas) and set:
   - **Selected institutions**: the programs that applicants can choose from. Pick a coherent subset (a city, a peer group).
   - **Candidate count** (20–5,000) and **cohort seed**: the synthetic applicant cohort. The cohort ID is derived from the
     dataset, year, institutions, seed and size.
   - **Program quota adjustment** (−90% to +200%) and optional per-program capacity overrides.
   - **Scale reported quotas to the synthetic cohort** (on by default): real quotas are far larger than any synthetic
     cohort, so seats are scaled to about 86% of the cohort (each open program keeps at least one seat) *before* the
     adjustment. The scale factor is recorded with the run and shown on Results.
   - A warning appears when seats would exceed candidates, because then nearly everyone is placed and quota changes show
     little effect.
3. **Run simulation**: the placement API generates the synthetic cohort, runs the engine and stores the run with its
   cohort. A scenario with identical inputs is not run twice.
4. **Placement Results**: summary metrics that reconcile to the cohort, charts by institution, program, score type and
   scholarship tier, unplaced candidates, run provenance and validation findings.
5. **Candidates**: each synthetic applicant's profile, synthetic placement score, ranked preferences with per-preference
   eligibility and outcome, and the run's placement.
6. **Compare Scenarios**: pick two runs. Comparison is allowed only when snapshot, year, cohort (same cohort ID), engine
   and seeds match. The page then shows B − A differences, then program and candidate-level changes.

## 7. Data-quality issues in the national snapshot

The importer records issues and never changes official values. Counts are in the local import report. They are not
reproduced here while reuse permission is pending.

| Code | Severity | Cause | Effect on the simulation |
|---|---|---|---|
| `placed_above_quota` | warning | ÖSYM published more placements than the general-track quota. This occurs only at state universities, usually by one to a few seats; open-education programs have the largest absolute excess. The likely cause, not verified, is ÖSYM placing every candidate tied on the last admitted score. | None on capacity: the engine uses the published **quota**, not the placed count, and never over-fills. Simulated fill cannot reproduce over-quota placements. |
| `scholarship_tier_not_published` | info | Table 4 publishes no scholarship tier for some programs, mostly at foundation universities abroad. | The program is treated as having no scholarship discount. It is still allocatable. |

Gaps that are not issues but limit accuracy (shown as findings on each run):

- **No tuition in Table 4.** Paid and discounted programs are simulated at 0 TL. As a result, the synthetic
  affordability limit never restricts them. Each run shows the `missing_tuition` warning.
- **No success ranks in Table 4.** Every program gets neutral prestige in the synthetic preference model. This is the
  `missing_success_rank` finding, and the reason the Programs page marks rows "Incomplete (1)".
- **Admission scores and special quota tracks** are validated but not stored. Schema v1 has no fields for them; see
  [university-registry-schema-v2-proposal.md](university-registry-schema-v2-proposal.md). Simulated seats are the general
  track only.
- **Some universities have no city** in the official name suffix. Their programs have no province, so they get no
  home-region preference effect.

## 8. How to check that scenarios respond correctly

These are behaviour checks to run locally. Keep their outputs local while reuse permission is pending. The illustrative
table uses **artificial numbers**, not results from the national data.

| Check | Expected behaviour | Illustrative (artificial) example |
|---|---|---|
| Quota −30% / 0% / +30% on the same institutions, cohort and seeds | Placement rate rises with seats | 55% → 75% → 88% |
| Same inputs run twice | Identical placement | identical |
| Different cohort seed | Small change in placement | 75% → 77% |
| Different tie seed | Usually no change: synthetic scores are continuous, so exact ties are rare | unchanged |
| All institutions, quota scaling off | Nearly everyone placed, because real quotas far exceed the cohort | ≈100% |
| Compare two runs with different cohorts | Comparison blocked | blocked |

Use an institution subset with quota scaling on, so seats are fewer than candidates. A national run with a few thousand
candidates takes seconds.

## 9. Tests

```bash
PYTHONPATH=src .venv/bin/python -m pytest -m "not local_fixture and not matraix and not tuik_package"   # backend, CI markers
cd frontend && npx tsc --noEmit && npx vitest run                  # types and unit/component tests
cd .. && ./scripts/e2e.sh                                          # production build and browser tests (artificial fixtures)
./scripts/check_bundle.sh                                          # client bundle check (run after the build)
```

The tests use only artificial data (`tests/university/test_national_importer.py` writes its own CSVs). One test checks that
the real national files stay git-ignored.

## 10. Known limitations and open dependencies

| Item | Owner / dependency | Status |
|---|---|---|
| ÖSYM reuse permission for the national data | Data owner / ÖSYM | Pending. Blocks committing or publishing the data. |
| Schema v2 (scores and special tracks) | Registry owner | Proposal written. Not implemented without approval. |
| Logos for institutions without verified reuse terms | University Logo Integration (in progress) | Need reuse permission. Fallback shown. |
| Tuition for paid programs | Not in Table 4. Needs another official source | Simulated at 0 TL, with a warning |
| Success ranks | Next year's ÖSYM guide (Kılavuz), not Table 4 | Neutral prestige |
| Placement rules | Placement engine owners | Hypothetical simplified rules, not ÖSYM-verified. Special-track eligibility is not modelled. |
| Scholarship and preference-change presets in Scenario Setup | Placement Studio (`/university`) | Not configurable here |
