# Ankara validation handover

Start from the repository root. The existing university screens cover programs, candidates, scenarios and results. No new endpoint or screen was added. The experiments write local files outside application storage.

## Changes and ownership

* Step 2 adds src/societytwin/candidates/survey_v2.py and scripts/validate_ankara_survey.py for regeneration, synthetic donor selection and archived comparison. See tests/candidates/test_survey_v2.py and [survey methods](ankara_survey_step2.md).
* Step 3 adds src/societytwin/candidates/survey_placement.py, scripts/run_ankara_placement.py and scripts/analyze_ankara_preferences.py for registry loading, Method A ranking, adapter checks, allocation and paired analysis. See tests/candidates/test_survey_placement.py and [placement](ankara_placement_step3.md).
* Step 4 adds src/societytwin/forecasting/ankara_history.py, scripts/audit_ankara_history.py and scripts/check_ankara_validation_tracks.py. See tests/university/test_ankara_history.py and [historical protocol](ankara_historical_step4.md).
* Step 5 adds this guide and the [final report](ankara_candidate_validation_final_report.md).

## Local prerequisites

Use Python 3.12 in a clean environment. Request the authorized DST_Validation_Experiments.zip from the project data custodian. Extract its nested archives to same-named directories under $r, without an extra wrapper. Required folders are DST_Ankara_Candidate_Survey_Preparation and DST_Synthetic_University_Survey_Pilot_V1. Obtain DST_Evidence_Constrained_University_Survey_V2 for archive comparison, DST_Ankara_Historical_Train_Test for the expanded audit and DST_Survey_Train_Test_Pilot for the empty template. Do not execute archived scripts.

Obtain the matching processed registry and OSYM extracts from the maintainer if absent. Restore data/processed/university/university.sqlite3 and tuik_province_data/osym/ including evidence/, ankara_programs_2019_2026_validated.csv, ankara_admissions_tracks_2019_2026_validated.csv and ankara_kilavuz_preplacement_2019_2026.csv at the repository root. Preserve original bytes. Check DB_HASH and LF-normalized GUIDE_HASH in ankara_history.py. A rebuilt or newer database requires separate review. See Step 4 for source links and coverage. A public checkout alone cannot guarantee exact replay.

## PowerShell runbook

Set ANKARA_INPUTS to the extracted root. Keep generated files outside Git. Run in order and stop on any error.

~~~powershell
python -m pip install -e ".[dev]"
python -m pip install numpy==2.4.4 pandas==3.0.2 scikit-learn==1.8.0 pytest
$env:PYTHONPATH = "$PWD/src"
$env:SOCIETYTWIN_DISABLE_DOTENV = "1"
$env:SOCIETYTWIN_ENABLE_LIVE_EXECUTION = "0"
$r = (Resolve-Path $env:ANKARA_INPUTS).Path
$o = (New-Item -ItemType Directory -Path "$env:TEMP/ankara-$(New-Guid)").FullName
python scripts/validate_ankara_survey.py $r "$o/survey"
python scripts/run_ankara_placement.py $r "$o/first"
python scripts/run_ankara_placement.py $r "$o/replay"
python scripts/analyze_ankara_preferences.py $r "$o/first"
$t = python -m societytwin.forecasting.ankara_history freeze "$o/history"
$t
python -m societytwin.forecasting.ankara_history score "$o/history" --receipt $t
python scripts/audit_ankara_history.py "$o/history" $t "$r/DST_Ankara_Historical_Train_Test/historical_train_test/results"
python scripts/check_ankara_validation_tracks.py "$o/first" "$o/replay" "$r/DST_Survey_Train_Test_Pilot/survey_train_test/real_survey_template.csv" "$o/history" $t
python -m pytest -q --tb=short
~~~

Freeze fits all four specifications and writes parameters, training rows and predictions. Archive the receipt independently before scoring. Inspect history/evaluation/metrics.json, history/tracks.json and first/comparison.json. Use fresh directories for retries. The checker expects an empty human template.

The placement CLI runs the original and all three arms. Append --smoke for the 100-person pilot only. For an experimental variant change SurveyConfig(scenario=arm, seed=20261222) at the enrichment call in a separate experiment. Choose independent, mixed or conditional and record any seed change. Keep candidate seed 42 for pairing. Never compare a modified run as an exact replay.

For frontend checks use Node 24 in frontend, then npm ci, npm test and npm run build. From the repository root on Unix with .venv and Playwright Chromium installed run bash scripts/e2e.sh for isolated fixture servers.

API owners still need versioned scenario inputs, run storage and readback with provenance. UI owners need scenario controls, paired outcome comparisons and separate synthetic and forecast labels. Keep human evaluation gated on independent consent and sampling review.
