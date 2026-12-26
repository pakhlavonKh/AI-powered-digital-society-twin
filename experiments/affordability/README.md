# Ankara tuition preference probe

Run from the Twin repository root on `feature/matraix-affordability-probe`. Use a Python 3.12 environment with Twin dependencies and the external [MatrAIx checkout](https://github.com/MatrAIx-ai/MatrAIx-Persona-8B/tree/3633d8dab149a9482a71b024418a49ae828cc941) and Playground installed editable. See [runtime setup](../matraix_simulation/README.md). Both repositories need Git metadata for version recording.

The PowerShell example assumes a sibling MatrAIx checkout and a local virtual environment. Adjust both paths for your machine.

~~~powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
$env:MATRAIX_ROOT = (Resolve-Path ..\MatrAIx-Persona-8B).Path
$env:SOCIETYTWIN_RUNTIME_PYTHON = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $env:SOCIETYTWIN_RUNTIME_PYTHON -B scripts/run_affordability_probe.py --output data/results/tuition-smoke
~~~

The default uses the official deterministic survey client. Both trials still use PersonaJsonSurvey, the YAML loader and Playground through the existing Twin batch worker. Check batch_report.json for two successful trials and zero provider calls. The runner checks that the actual system messages match after masking sensitivity, and that the task prompts are identical.

After checking the smoke run, configure OPENAI_API_KEY privately in your environment. Keep credentials out of the repository. To authorize the paid run in the same PowerShell session, use

~~~powershell
$env:SOCIETYTWIN_ENABLE_LIVE_EXECUTION = "1"
& $env:SOCIETYTWIN_RUNTIME_PYTHON -B scripts/run_affordability_probe.py --live-two-calls --output data/results/tuition-live
~~~

Two trials, one OpenAI gpt-4o-mini request each at temperature zero. The existing worker disables OpenAI SDK retries. No model judge or automatic rerun. A failed run may consume fewer than two calls. Inspect the batch report and logs before considering any repeat. Output directories must be new. Keep raw results local.

## Interpretation

One synthetic applicant is projected twice with separate IDs and a shared display name. Only financial sensitivity changes from 1 to 0. Both can afford both options. The registered contrast is cheaper B for c17 and indifference for c42. An arbitrary disagreement does not count. Both choosing B may reflect a general preference to save money. It does not prove the persona failed. A single fixed-order pair cannot identify order effects or measure real applicant behaviour.

The shared candidate V2 projection maps age to the native age bracket and stores exact age in metadata. The adjacent manifest.json supplies MatrAIx overlay labels for home province, diploma eligibility, tuition ceiling and financial response sensitivity. Both applicants have the same display name. The probe uses the original survey runtime with no donor responses. V2 changes the visible profile relative to the initial affordability experiment, so keep the two versions separate in comparisons.

Each output includes the copied task, runner snapshot, protocol, job settings, runtime log, batch report, evaluation, and per-candidate profile, YAML, captured prompts, raw response and upstream survey artifact. Recreate using the recorded revisions and script. Absolute job paths describe the original run. Model outputs may vary across live runs.

## Adapter V2 offline verification

On 24 December 2026, **21 tests passed with no skips** against MatrAIx `3633d8dab149a9482a71b024418a49ae828cc941`. Both survey trials used the deterministic client with zero provider calls. This verifies projection, prompt rendering and runtime compatibility. Behavioural accuracy remains untested.

To reproduce the focused checks, use the environment above and a Twin Python environment with pytest installed.

~~~powershell
$env:SOCIETYTWIN_TEST_PROJECTION_ROOT = $env:MATRAIX_ROOT
$env:SOCIETYTWIN_TEST_PROJECTION_PYTHON = $env:SOCIETYTWIN_RUNTIME_PYTHON
python -B -m pytest -p no:cacheprovider -q tests/candidates/test_affordability_probe.py tests/candidates/test_matraix_adapter_v2.py tests/candidates/test_method_b_runtime.py::test_offline_upstream_persona_runtime
~~~
