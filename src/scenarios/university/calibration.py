"""SMM retention-utility calibration, parameter uncertainty, and split conformal backtesting."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from scipy.optimize import minimize

from societytwin.uncertainty.bootstrap import parametric_parameter_bootstrap
from societytwin.uncertainty.conformal import (
    conformal_coverage_diagnostics,
    fit_split_conformal,
    predict_conformal_interval,
)

try:
    from ..schema import UniversityPolicyIntervention
    from .cohort import (
        build_synthetic_university_cohort,
        build_target_university_m2_cohort,
    )
    from .models import (
        CourseOffering,
        StudentAgentRecord,
        UniversityRuleset,
        UtilityWeights,
    )
    from .semester_engine import run_university_simulation
except ImportError:
    from scenarios.schema import UniversityPolicyIntervention  # type: ignore
    from scenarios.university.cohort import (  # type: ignore
        build_synthetic_university_cohort,
        build_target_university_m2_cohort,
    )
    from scenarios.university.models import (  # type: ignore
        CourseOffering,
        StudentAgentRecord,
        UniversityRuleset,
        UtilityWeights,
    )
    from scenarios.university.semester_engine import run_university_simulation  # type: ignore


RETENTION_PARAM_NAMES: tuple[str, ...] = (
    "beta_enroll_intercept",
    "beta_pause_intercept",
    "beta_net_cost",
    "beta_expected_credits",
    "beta_expected_gpa",
    "beta_personal",
)

RETENTION_PARAM_BOUNDS: tuple[tuple[float, float], ...] = (
    (0.20, 4.50),
    (-1.50, 2.50),
    (-2.50, -0.02),
    (0.01, 0.40),
    (0.05, 1.50),
    (0.20, 4.00),
)


@dataclass(frozen=True)
class RetentionMomentTarget:
    """Observed or reference cohort-semester retention & academic moment targets."""

    cohort_seed: int
    semester: int
    retention_rate: float
    dropout_rate: float
    stop_out_rate: float
    mean_gpa: float
    transfer_rate: float = 0.0


@dataclass(frozen=True)
class RetentionCohortBundle:
    """Deterministic cohort and associated moment targets for one seed."""

    cohort_seed: int
    students: list[StudentAgentRecord]
    courses: list[CourseOffering]
    targets_by_semester: dict[int, RetentionMomentTarget]
    intervention: UniversityPolicyIntervention | None = None


def _theta_from_weights(weights: UtilityWeights) -> np.ndarray:
    return np.asarray(
        [
            float(weights.beta_intercepts.get("enroll_full_load", 1.85)),
            float(weights.beta_intercepts.get("pause_stop_out", 0.35)),
            float(weights.beta_net_cost),
            float(weights.beta_expected_credits),
            float(weights.beta_expected_gpa),
            float(weights.beta_personal),
        ],
        dtype=np.float64,
    )


def _clip_theta(theta: np.ndarray) -> tuple[np.ndarray, float]:
    clipped = np.asarray(
        [max(lo, min(hi, float(v))) for v, (lo, hi) in zip(theta, RETENTION_PARAM_BOUNDS)],
        dtype=np.float64,
    )
    penalty = float(np.sum(np.square(theta - clipped))) * 10.0
    return clipped, penalty


def _weights_from_theta(
    theta: np.ndarray,
    *,
    calibrated: bool,
    note: str,
    base_weights: UtilityWeights | None = None,
) -> UtilityWeights:
    clipped, _ = _clip_theta(theta)
    enroll_b0 = round(float(clipped[0]), 4)
    pause_b0 = round(float(clipped[1]), 4)
    return UtilityWeights(
        beta_intercepts={
            "enroll_full_load": enroll_b0,
            "enroll_reduced_load": round(enroll_b0 - 0.55, 4),
            "transfer_lower_cost_program": round(enroll_b0 - 0.90, 4),
            "pause_stop_out": pause_b0,
            "withdraw": 0.0,
        },
        beta_net_cost=round(float(clipped[2]), 4),
        beta_expected_credits=round(float(clipped[3]), 4),
        beta_expected_gpa=round(float(clipped[4]), 4),
        beta_time_to_degree=float(base_weights.beta_time_to_degree) if base_weights else -0.12,
        beta_personal=round(float(clipped[5]), 4),
        coefficients_calibrated=calibrated,
        calibration_note=note,
    )


def _default_reference_weights() -> UtilityWeights:
    """Reference behavioral parameter set used when calibrating against synthetic benchmarks."""
    return UtilityWeights(
        beta_intercepts={
            "enroll_full_load": 2.10,
            "enroll_reduced_load": 1.55,
            "transfer_lower_cost_program": 1.20,
            "pause_stop_out": 0.22,
            "withdraw": 0.0,
        },
        beta_net_cost=-0.88,
        beta_expected_credits=0.075,
        beta_expected_gpa=0.52,
        beta_time_to_degree=-0.12,
        beta_personal=1.48,
        coefficients_calibrated=False,
        calibration_note="Reference benchmark regime for synthetic calibration validation.",
    )


def _extract_semester_moments(
    students: list[StudentAgentRecord],
    courses: list[CourseOffering],
    *,
    weights: UtilityWeights,
    ruleset: UniversityRuleset,
    semester_count: int,
    seed: int,
    intervention: UniversityPolicyIntervention | None = None,
) -> dict[int, RetentionMomentTarget]:
    sim = run_university_simulation(
        students,
        courses,
        ruleset=ruleset,
        weights=weights,
        intervention=intervention,
        semester_count=semester_count,
        seed=seed,
        record_decisions=False,
    )
    n_total = max(1, int(sim.final_summary["initial_students"]))
    out: dict[int, RetentionMomentTarget] = {}
    for sn in sim.semester_snapshots:
        if sn.semester == 0:
            continue
        out[int(sn.semester)] = RetentionMomentTarget(
            cohort_seed=seed,
            semester=int(sn.semester),
            retention_rate=round(float(sn.retention_rate_from_prev if sn.retention_rate_from_prev is not None else 1.0), 6),
            dropout_rate=round(float(sn.withdrawn_dropout_students) / float(n_total), 6),
            stop_out_rate=round(float(sn.paused_stop_out_students) / float(n_total), 6),
            mean_gpa=round(float(sn.mean_gpa), 6),
            transfer_rate=round(float(sn.transferred_students) / float(n_total), 6),
        )
    return out


def build_retention_cohort_bundles(
    seeds: Sequence[int],
    *,
    cohort_size: int = 60,
    semester_count: int = 3,
    ruleset: UniversityRuleset | None = None,
    reference_weights: UtilityWeights | None = None,
    target_programs: list[Any] | None = None,
    fee_scale: float = 1.0,
    observed_targets: Sequence[RetentionMomentTarget | dict[str, Any]] | None = None,
) -> tuple[list[RetentionCohortBundle], bool, Literal["empirical_panel", "synthetic_reference_benchmark"]]:
    """Assemble deterministic cohort-semester bundles from empirical targets or synthetic reference cohorts."""
    eff_ruleset = ruleset or UniversityRuleset()
    if observed_targets:
        parsed_targets = [
            t if isinstance(t, RetentionMomentTarget) else RetentionMomentTarget(**t)
            for t in observed_targets
        ]
        by_seed: dict[int, dict[int, RetentionMomentTarget]] = {}
        for item in parsed_targets:
            by_seed.setdefault(int(item.cohort_seed), {})[int(item.semester)] = item
        bundles: list[RetentionCohortBundle] = []
        for s in sorted(by_seed):
            if target_programs:
                students, courses = build_target_university_m2_cohort(
                    target_programs,
                    size=cohort_size,
                    seed=s,
                    fee_scale=fee_scale,
                )
            else:
                students, courses = build_synthetic_university_cohort(size=cohort_size, seed=s)
            bundles.append(
                RetentionCohortBundle(
                    cohort_seed=s,
                    students=students,
                    courses=courses,
                    targets_by_semester=by_seed[s],
                )
            )
        return bundles, True, "empirical_panel"

    ref_w = reference_weights or _default_reference_weights()
    bundles = []
    for s in seeds:
        if target_programs:
            students, courses = build_target_university_m2_cohort(
                target_programs,
                size=cohort_size,
                seed=int(s),
                fee_scale=fee_scale,
            )
        else:
            students, courses = build_synthetic_university_cohort(size=cohort_size, seed=int(s))
        targets = _extract_semester_moments(
            students,
            courses,
            weights=ref_w,
            ruleset=eff_ruleset,
            semester_count=semester_count,
            seed=int(s),
        )
        bundles.append(
            RetentionCohortBundle(
                cohort_seed=int(s),
                students=students,
                courses=courses,
                targets_by_semester=targets,
            )
        )
    return bundles, False, "synthetic_reference_benchmark"


def _evaluate_retention_bundles(
    theta: np.ndarray,
    bundles: list[RetentionCohortBundle],
    ruleset: UniversityRuleset,
    semester_count: int,
    *,
    note: str = "evaluation",
) -> tuple[float, list[dict[str, float]]]:
    clipped, penalty = _clip_theta(theta)
    cand_w = _weights_from_theta(clipped, calibrated=False, note=note)
    sq_errors: list[float] = []
    rows: list[dict[str, float]] = []

    for b in bundles:
        pred = _extract_semester_moments(
            b.students,
            b.courses,
            weights=cand_w,
            ruleset=ruleset,
            semester_count=semester_count,
            seed=b.cohort_seed,
            intervention=b.intervention,
        )
        for sem, target in sorted(b.targets_by_semester.items()):
            sim_m = pred.get(sem)
            if sim_m is None:
                continue
            ret_err = sim_m.retention_rate - target.retention_rate
            drop_err = sim_m.dropout_rate - target.dropout_rate
            stop_err = sim_m.stop_out_rate - target.stop_out_rate
            gpa_err = (sim_m.mean_gpa - target.mean_gpa) / 4.0
            trans_err = sim_m.transfer_rate - target.transfer_rate
            sq_errors.append(
                ret_err * ret_err
                + 1.5 * drop_err * drop_err
                + 1.2 * stop_err * stop_err
                + 0.4 * gpa_err * gpa_err
                + 0.3 * trans_err * trans_err
            )
            rows.append(
                {
                    "cohort_seed": float(b.cohort_seed),
                    "semester": float(sem),
                    "pred_retention": sim_m.retention_rate,
                    "true_retention": target.retention_rate,
                    "pred_dropout": sim_m.dropout_rate,
                    "true_dropout": target.dropout_rate,
                    "pred_stop_out": sim_m.stop_out_rate,
                    "true_stop_out": target.stop_out_rate,
                    "pred_gpa": sim_m.mean_gpa,
                    "true_gpa": target.mean_gpa,
                }
            )
    mse = (math.fsum(sq_errors) / len(sq_errors)) if sq_errors else 1.0
    return float(mse + penalty), rows


def calibrate_retention_utility_smm(
    *,
    bundles: list[RetentionCohortBundle] | None = None,
    observed_targets: Sequence[RetentionMomentTarget | dict[str, Any]] | None = None,
    initial_weights: UtilityWeights | None = None,
    reference_weights: UtilityWeights | None = None,
    target_programs: list[Any] | None = None,
    ruleset: UniversityRuleset | None = None,
    train_seeds: Sequence[int] = (101, 102, 103, 104),
    cohort_size: int = 60,
    semester_count: int = 3,
    fee_scale: float = 1.0,
    max_evals: int = 75,
    alpha: float = 0.10,
    seed: int = 42,
) -> dict[str, Any]:
    """Calibrate UtilityWeights via derivative-free Powell SMM and propagate parameter uncertainty."""
    eff_ruleset = ruleset or UniversityRuleset()
    base_weights = initial_weights or UtilityWeights()
    if bundles is not None:
        train_bundles = bundles
        empirical_grounded = observed_targets is not None
        cal_basis: Literal["empirical_panel", "synthetic_reference_benchmark"] = (
            "empirical_panel" if empirical_grounded else "synthetic_reference_benchmark"
        )
    else:
        train_bundles, empirical_grounded, cal_basis = build_retention_cohort_bundles(
            train_seeds,
            cohort_size=cohort_size,
            semester_count=semester_count,
            ruleset=eff_ruleset,
            reference_weights=reference_weights,
            target_programs=target_programs,
            fee_scale=fee_scale,
            observed_targets=observed_targets,
        )

    theta0 = _theta_from_weights(base_weights)
    init_loss, _ = _evaluate_retention_bundles(theta0, train_bundles, eff_ruleset, semester_count)
    eval_history: list[dict[str, float]] = [{"eval": 0, "loss": round(init_loss, 6)}]
    best_seen = {"theta": theta0.copy(), "loss": init_loss, "count": 1}

    def _obj(x: np.ndarray) -> float:
        loss, _ = _evaluate_retention_bundles(x, train_bundles, eff_ruleset, semester_count)
        best_seen["count"] += 1
        if loss + 1e-10 < best_seen["loss"]:
            best_seen["loss"] = loss
            best_seen["theta"], _ = _clip_theta(x)
            eval_history.append({"eval": int(best_seen["count"]), "loss": round(loss, 6)})
        return loss

    res = minimize(
        _obj,
        theta0,
        method="Powell",
        options={"maxfev": max(15, int(max_evals)), "ftol": 1e-4, "xtol": 1e-3},
    )
    opt_clipped, _ = _clip_theta(res.x)
    opt_loss, opt_rows = _evaluate_retention_bundles(opt_clipped, train_bundles, eff_ruleset, semester_count)
    if opt_loss <= best_seen["loss"]:
        best_theta = opt_clipped
        best_loss = opt_loss
    else:
        best_theta = best_seen["theta"]
        best_loss = best_seen["loss"]
        _, opt_rows = _evaluate_retention_bundles(best_theta, train_bundles, eff_ruleset, semester_count)

    # Curvature-based asymptotic parameter SE estimates via central differences
    step_sizes = np.asarray([0.20, 0.15, 0.12, 0.02, 0.10, 0.18], dtype=np.float64)
    param_se: dict[str, float] = {}
    se_vec = np.empty(len(RETENTION_PARAM_NAMES), dtype=np.float64)
    for d, name in enumerate(RETENTION_PARAM_NAMES):
        lo, hi = RETENTION_PARAM_BOUNDS[d]
        delta = float(step_sizes[d])
        up = best_theta.copy()
        dn = best_theta.copy()
        up[d] = min(hi, up[d] + delta)
        dn[d] = max(lo, dn[d] - delta)
        lu, _ = _evaluate_retention_bundles(up, train_bundles, eff_ruleset, semester_count)
        ld, _ = _evaluate_retention_bundles(dn, train_bundles, eff_ruleset, semester_count)
        curv = max(1e-3, abs((lu - 2.0 * best_loss + ld) / max(1e-6, delta * delta)))
        se_val = round(min(0.85, max(0.02, math.sqrt(max(1e-5, best_loss) / curv) * 0.35)), 4)
        se_vec[d] = se_val
        param_se[name] = se_val

    # Propagate parameter covariance to final-semester retention rate on first training cohort
    ref_bundle = train_bundles[0]
    lo_bounds = np.asarray([b[0] for b in RETENTION_PARAM_BOUNDS], dtype=np.float64)
    hi_bounds = np.asarray([b[1] for b in RETENTION_PARAM_BOUNDS], dtype=np.float64)

    def _eval_retention(theta_draw: np.ndarray) -> float:
        w = _weights_from_theta(theta_draw, calibrated=True, note="bootstrap", base_weights=base_weights)
        sim_m = _extract_semester_moments(
            ref_bundle.students,
            ref_bundle.courses,
            weights=w,
            ruleset=eff_ruleset,
            semester_count=semester_count,
            seed=ref_bundle.cohort_seed,
        )
        return float(sim_m[max(sim_m)].retention_rate) if sim_m else 1.0

    param_ci = parametric_parameter_bootstrap(
        best_theta,
        se_vec,
        _eval_retention,
        n_draws=30,
        alpha=alpha,
        seed=seed,
        lower_bounds=lo_bounds,
        upper_bounds=hi_bounds,
    )

    cal_note = (
        f"Powell SMM calibrated on {len(train_bundles)} cohort(s) x {semester_count} semesters "
        f"(basis={cal_basis}; empirical_panel_grounded={empirical_grounded}; "
        f"initial_loss={init_loss:.5f} -> final_loss={best_loss:.5f})."
    )
    calibrated_weights = _weights_from_theta(
        best_theta,
        calibrated=True,
        note=cal_note,
        base_weights=base_weights,
    )
    return {
        "calibrated_weights": calibrated_weights,
        "coefficients_calibrated": True,
        "empirical_panel_grounded": empirical_grounded,
        "calibration_basis": cal_basis,
        "parameter_estimates": {n: round(float(v), 4) for n, v in zip(RETENTION_PARAM_NAMES, best_theta)},
        "parameter_se": param_se,
        "parameter_uncertainty_ci": param_ci,
        "smm_diagnostics": {
            "optimizer": "scipy.optimize.minimize(Powell)",
            "initial_loss": round(init_loss, 6),
            "final_loss": round(best_loss, 6),
            "loss_reduction_pct": round(100.0 * (init_loss - best_loss) / max(1e-9, init_loss), 2),
            "n_evaluations": int(best_seen["count"]),
            "train_cohorts": len(train_bundles),
            "semester_count": semester_count,
            "history": eval_history[:25],
        },
        "train_predictions": opt_rows,
    }


def _collect_conformal_metric_block(
    metric_name: str,
    calib_rows: list[dict[str, float]],
    test_rows: list[dict[str, float]],
    *,
    pred_key: str,
    true_key: str,
    alpha: float,
    clip_low: float,
    clip_high: float,
) -> dict[str, Any]:
    y_cal = [r[true_key] for r in calib_rows]
    p_cal = [r[pred_key] for r in calib_rows]
    y_tst = [r[true_key] for r in test_rows]
    p_tst = [r[pred_key] for r in test_rows]

    calibrator = fit_split_conformal(
        y_cal,
        p_cal,
        alpha=alpha,
        clip_low=clip_low,
        clip_high=clip_high,
    )
    intervals = predict_conformal_interval(calibrator, p_tst)
    diag = conformal_coverage_diagnostics(
        y_tst,
        [iv["lower"] for iv in intervals],
        [iv["upper"] for iv in intervals],
        alpha=alpha,
    )
    mae = math.fsum(abs(y - p) for y, p in zip(y_tst, p_tst)) / max(1, len(y_tst))
    rmse = math.sqrt(math.fsum((y - p) ** 2 for y, p in zip(y_tst, p_tst)) / max(1, len(y_tst)))

    return {
        "metric": metric_name,
        "calibrator": calibrator.to_dict(),
        "diagnostics": diag,
        "mae": round(mae, 6),
        "rmse": round(rmse, 6),
        "intervals": [
            {
                "cohort_seed": int(r["cohort_seed"]),
                "semester": int(r["semester"]),
                "actual": r[true_key],
                **iv,
            }
            for r, iv in zip(test_rows, intervals)
        ],
    }


def backtest_university_retention(
    *,
    observed_targets: Sequence[RetentionMomentTarget | dict[str, Any]] | None = None,
    reference_weights: UtilityWeights | None = None,
    target_programs: list[Any] | None = None,
    ruleset: UniversityRuleset | None = None,
    train_seeds: Sequence[int] = (101, 102, 103),
    calib_seeds: Sequence[int] = (201, 202, 203, 204, 205),
    test_seeds: Sequence[int] = (301, 302, 303, 304),
    cohort_size: int = 60,
    semester_count: int = 3,
    fee_scale: float = 1.0,
    alpha: float = 0.10,
    max_evals: int = 65,
    seed: int = 42,
) -> dict[str, Any]:
    """Strict ex-ante retention backtest: fit on train_seeds -> conformalize on calib_seeds -> score on test_seeds."""
    eff_ruleset = ruleset or UniversityRuleset()

    if observed_targets:
        all_bundles, empirical_grounded, cal_basis = build_retention_cohort_bundles(
            [],
            cohort_size=cohort_size,
            semester_count=semester_count,
            ruleset=eff_ruleset,
            target_programs=target_programs,
            fee_scale=fee_scale,
            observed_targets=observed_targets,
        )
        if len(all_bundles) < 3:
            raise ValueError("Empirical retention backtest requires at least 3 distinct cohorts (train/calib/test).")
        n = len(all_bundles)
        n_train = max(1, n // 3)
        n_calib = max(1, (n - n_train) // 2)
        train_bundles = all_bundles[:n_train]
        calib_bundles = all_bundles[n_train : n_train + n_calib]
        test_bundles = all_bundles[n_train + n_calib :]
    else:
        train_bundles, empirical_grounded, cal_basis = build_retention_cohort_bundles(
            train_seeds,
            cohort_size=cohort_size,
            semester_count=semester_count,
            ruleset=eff_ruleset,
            reference_weights=reference_weights,
            target_programs=target_programs,
            fee_scale=fee_scale,
        )
        calib_bundles, _, _ = build_retention_cohort_bundles(
            calib_seeds,
            cohort_size=cohort_size,
            semester_count=semester_count,
            ruleset=eff_ruleset,
            reference_weights=reference_weights,
            target_programs=target_programs,
            fee_scale=fee_scale,
        )
        test_bundles, _, _ = build_retention_cohort_bundles(
            test_seeds,
            cohort_size=cohort_size,
            semester_count=semester_count,
            ruleset=eff_ruleset,
            reference_weights=reference_weights,
            target_programs=target_programs,
            fee_scale=fee_scale,
        )

    cal_out = calibrate_retention_utility_smm(
        bundles=train_bundles,
        observed_targets=observed_targets,
        ruleset=eff_ruleset,
        semester_count=semester_count,
        max_evals=max_evals,
        alpha=alpha,
        seed=seed,
    )
    cal_weights: UtilityWeights = cal_out["calibrated_weights"]
    cal_theta = _theta_from_weights(cal_weights)

    _, calib_rows = _evaluate_retention_bundles(cal_theta, calib_bundles, eff_ruleset, semester_count)
    _, test_rows = _evaluate_retention_bundles(cal_theta, test_bundles, eff_ruleset, semester_count)

    conformal = {
        "retention_rate": _collect_conformal_metric_block(
            "retention_rate",
            calib_rows,
            test_rows,
            pred_key="pred_retention",
            true_key="true_retention",
            alpha=alpha,
            clip_low=0.0,
            clip_high=1.0,
        ),
        "dropout_rate": _collect_conformal_metric_block(
            "dropout_rate",
            calib_rows,
            test_rows,
            pred_key="pred_dropout",
            true_key="true_dropout",
            alpha=alpha,
            clip_low=0.0,
            clip_high=1.0,
        ),
        "stop_out_rate": _collect_conformal_metric_block(
            "stop_out_rate",
            calib_rows,
            test_rows,
            pred_key="pred_stop_out",
            true_key="true_stop_out",
            alpha=alpha,
            clip_low=0.0,
            clip_high=1.0,
        ),
        "mean_gpa": _collect_conformal_metric_block(
            "mean_gpa",
            calib_rows,
            test_rows,
            pred_key="pred_gpa",
            true_key="true_gpa",
            alpha=alpha,
            clip_low=0.0,
            clip_high=4.0,
        ),
    }

    disclosure = (
        "EMPIRICAL PANEL RETENTION BACKTEST: calibrated and conformalized against supplied external panel trajectories."
        if empirical_grounded
        else (
            "SYNTHETIC REFERENCE RETENTION BACKTEST: Calibrated with Powell SMM and finite-sample Split Conformal "
            "against synthetic reference cohorts; behavioral transition survey/transcript panels remain UNAVAILABLE."
        )
    )
    return {
        "calibrated_weights": cal_weights,
        "coefficients_calibrated": True,
        "empirical_panel_grounded": empirical_grounded,
        "calibration_basis": cal_basis,
        "disclosure": disclosure,
        "split_sizes": {
            "train_cohorts": len(train_bundles),
            "calib_cohorts": len(calib_bundles),
            "test_cohorts": len(test_bundles),
            "calib_observations": len(calib_rows),
            "test_observations": len(test_rows),
            "semester_count": semester_count,
            "cohort_size": cohort_size,
        },
        "calibration_summary": {
            "parameter_estimates": cal_out["parameter_estimates"],
            "parameter_se": cal_out["parameter_se"],
            "parameter_uncertainty_ci": cal_out["parameter_uncertainty_ci"],
            "smm_diagnostics": cal_out["smm_diagnostics"],
        },
        "conformal": conformal,
    }
