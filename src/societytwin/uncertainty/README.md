# `societytwin.uncertainty`: authorship and provenance

**Author:** pakhlavonKh (Pakhlavon).
**Source:** branch `feature/calibration-confidence-validation`, commit `4cf001c` (2026-12-03): `__init__.py`,
`bootstrap.py`, `calibration.py`, `conformal.py`.

The four modules are included **unchanged** (byte-identical to that commit; still identical at `483fb5b`), so the
calibration branch can be merged later without conflicts in this package. Credit for this code belongs to its author.
This file is the only addition.

Used by:
- `societytwin.survey.estimator`: `mrp_poststratify` (per-option small-area model);
- `societytwin.survey.benchmarks`: `fit_split_conformal`, `predict_conformal_interval` (prediction intervals).

The package needs only `numpy`. The rest of the calibration branch (SMM calibration, QLoRA training, the multi-model
lab, the scorecard) is **not** included here; it awaits team review and its own dependencies (`scipy`, a GPU stack).
