"""Phase 2 tests: conformal prediction, Rao-Wu/MRP/PPI bootstraps, temperature scaling, SMM placement calibration, CQR demographic forecasting, and held-out validation."""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

import numpy as np
import pytest

from scenarios.placement.calibration import (
    backtest_university_placement,
    calibrate_preference_smm,
)
from societytwin.forecasting import (
    forecast_tuik_demographics_backtest,
    load_tuik_demographic_panel,
    project_cohort_component,
)
from societytwin.national.generator import GenerationConfig, generate
from societytwin.national.results import aggregate
from societytwin.national.validation import validate_heldout_tables
from societytwin.uncertainty import (
    apply_temperature_scaling,
    conformal_coverage_diagnostics,
    expected_calibration_error,
    fit_cqr_calibrator,
    fit_split_conformal,
    fit_temperature_scaling,
    jensen_shannon_divergence,
    mrp_poststratify,
    parametric_parameter_bootstrap,
    pinball_loss,
    predict_conformal_interval,
    predict_cqr_interval,
    prediction_powered_inference,
    rao_wu_bootstrap_ci,
    total_variation_distance,
)
from societytwin.university.db import initialize_database


def test_split_and_cqr_conformal_coverage_and_clipping() -> None:
    rng = np.random.default_rng(7)
    n_cal, n_test = 200, 300
    x_cal = rng.uniform(0.0, 1.0, size=n_cal)
    x_test = rng.uniform(0.0, 1.0, size=n_test)

    y_cal = np.clip(0.3 + 0.4 * x_cal + rng.normal(0.0, 0.08, size=n_cal), 0.0, 1.0)
    yp_cal = 0.3 + 0.4 * x_cal
    y_test = np.clip(0.3 + 0.4 * x_test + rng.normal(0.0, 0.08, size=n_test), 0.0, 1.0)
    yp_test = 0.3 + 0.4 * x_test

    cal = fit_split_conformal(y_cal, yp_cal, alpha=0.10, clip_low=0.0, clip_high=1.0)
    ivs = predict_conformal_interval(cal, yp_test)
    assert all(0.0 <= iv["lower"] <= iv["upper"] <= 1.0 for iv in ivs)
    diag = conformal_coverage_diagnostics(
        y_test, [iv["lower"] for iv in ivs], [iv["upper"] for iv in ivs], alpha=0.10
    )
    assert diag["picp"] >= 0.85

    # Heteroskedastic CQR preserves coverage near nominal 90%
    sc_cal = 0.04 + 0.10 * x_cal
    sc_test = 0.04 + 0.10 * x_test
    yc2 = 2.0 * x_cal + rng.normal(0.0, sc_cal)
    yt2 = 2.0 * x_test + rng.normal(0.0, sc_test)
    cqr = fit_cqr_calibrator(yc2, 2.0 * x_cal - sc_cal, 2.0 * x_cal + sc_cal, alpha=0.10)
    cqr_ivs = predict_cqr_interval(cqr, 2.0 * x_test - sc_test, 2.0 * x_test + sc_test, q_med_pred=2.0 * x_test)
    cqr_diag = conformal_coverage_diagnostics(
        yt2, [iv["lower"] for iv in cqr_ivs], [iv["upper"] for iv in cqr_ivs], alpha=0.10
    )
    assert cqr_diag["picp"] >= 0.85


def test_rao_wu_mrp_ppi_and_parameter_bootstrap() -> None:
    rng = np.random.default_rng(42)
    n = 120
    strata = ["06"] * 60 + ["34"] * 59 + ["35"]  # includes a singleton stratum to verify pooling
    weights = np.full(n, 100.0)
    base_y = (rng.random(n) < 0.6).astype(float)

    # Multi-draw LLM stochasticity and paraphrase perturbations widen total SE cleanly
    m_draws = np.clip(base_y[:, None] + rng.normal(0.0, 0.25, size=(n, 5)), 0.0, 1.0)
    p_draws = np.clip(base_y[:, None] + rng.normal(0.0, 0.15, size=(n, 3)), 0.0, 1.0)

    rw = rao_wu_bootstrap_ci(
        base_y,
        weights,
        strata,
        model_draws=m_draws,
        paraphrase_draws=p_draws,
        n_boot=250,
        seed=42,
    )
    assert rw["ci_lower"] < rw["point_estimate"] < rw["ci_upper"]
    assert rw["total_se"] > rw["sampling_se"]
    assert rw["model_se"] > 0.0 and rw["paraphrase_se"] > 0.0
    assert abs(sum(rw["variance_shares"].values()) - 1.0) < 1e-3

    # MRP debiasing when sample oversamples group 0 relative to 50/50 target cells
    X_s = np.asarray([[0.0]] * 80 + [[1.0]] * 20)
    y_s = np.asarray([0.2] * 80 + [0.8] * 20)
    w_s = np.ones(100)
    X_t = np.asarray([[0.0], [1.0]])
    w_t = np.asarray([500.0, 500.0])
    mrp = mrp_poststratify(X_s, y_s, w_s, X_t, w_t, ridge_alpha=0.1)
    assert mrp["raw_weighted_estimate"] == pytest.approx(0.32, abs=1e-4)
    assert mrp["poststratified_estimate"] == pytest.approx(0.50, abs=0.02)

    # Prediction-Powered Inference rectifies biased proxy (+0.15 constant shift + noise)
    true_mu = 0.65
    f_synth = rng.normal(true_mu - 0.15, 0.12, size=2000)
    y_real = rng.normal(true_mu, 0.12, size=80)
    f_real = y_real - 0.15 + rng.normal(0.0, 0.02, size=80)
    ppi = prediction_powered_inference(f_synth, y_real, f_real, alpha=0.05)
    assert abs(ppi["ppi_estimate"] - true_mu) < 0.05
    assert ppi["ci_lower"] <= true_mu <= ppi["ci_upper"]
    assert ppi["bias_rectifier"] > 0.10
    assert ppi["variance_reduction_ratio"] < 0.5

    # Parametric parameter bootstrap
    pboot = parametric_parameter_bootstrap(
        np.asarray([1.0, 2.0]),
        np.asarray([0.2, 0.3]),
        lambda th: float(th[0] + 0.5 * th[1]),
        n_draws=120,
        seed=9,
    )
    assert pboot["ci_lower"] < pboot["point"] < pboot["ci_upper"]


def test_temperature_scaling_and_divergences() -> None:
    rng = np.random.default_rng(12)
    # Overconfident logits (scale=4.0) should learn T > 1.0 and lower ECE & NLL
    true_logits = rng.normal(0.0, 1.0, size=(300, 3))
    probs_true = np.exp(true_logits) / np.sum(np.exp(true_logits), axis=1, keepdims=True)
    labels = [int(rng.choice(3, p=p)) for p in probs_true]
    overconfident_logits = true_logits * 4.0

    fit = fit_temperature_scaling(overconfident_logits, labels)
    assert fit["temperature"] > 1.5
    assert fit["after_nll"] < fit["before_nll"]
    assert fit["after_ece"] < fit["before_ece"]

    cal_probs = apply_temperature_scaling(overconfident_logits, fit["temperature"])
    assert expected_calibration_error(cal_probs, labels) == pytest.approx(fit["after_ece"], abs=1e-5)
    assert pinball_loss([1.0, 2.0], [1.0, 2.0], 0.5) == 0.0
    assert 0.0 < jensen_shannon_divergence([0.8, 0.2], [0.3, 0.7]) <= 1.0
    assert total_variation_distance([0.8, 0.2], [0.3, 0.7]) == pytest.approx(0.5)


def _create_backtest_sqlite_snapshot(db_path: Path, snapshot_id: str = "snap-bt") -> None:
    initialize_database(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO source_snapshots(snapshot_id, source_filename, file_sha256, imported_at, importer_version, verification_status) "
            "VALUES (?, 'bt.csv', ?, '2026-01-01T00:00:00Z', 'osym-validated-csv-v1', 'verified')",
            (snapshot_id, "b" * 64),
        )
        for u_idx, (uid, utype) in enumerate([("uni_state", "Devlet"), ("uni_found", "Vakıf")], start=1):
            conn.execute(
                "INSERT INTO universities(university_id, snapshot_id, university_key, name_original, name_normalized, university_type, city) "
                "VALUES (?, ?, ?, ?, ?, ?, 'Ankara')",
                (u_idx, snapshot_id, uid, f"Test {uid}", f"Test {uid}", utype),
            )
        progs = [
            (1, 1, "3001001", "Bilgisayar Mühendisliği", "SAY", "Devlet (Ücretsiz)", 40),
            (2, 1, "3001002", "Hukuk", "EA", "Devlet (Ücretsiz)", 35),
            (3, 2, "3002001", "Endüstri Mühendisliği", "SAY", "%50 İndirimli", 20),
            (4, 2, "3002002", "İktisat", "EA", "%50 İndirimli", 25),
        ]
        for pid, uid, code, name, st, schol, _ in progs:
            conn.execute(
                "INSERT INTO programs(program_id, snapshot_id, university_id, program_code, name_original, degree_level, score_type, scholarship_original, source_sheet, source_row) "
                "VALUES (?, ?, ?, ?, ?, 'Lisans', ?, ?, 'prog', ?)",
                (pid, snapshot_id, uid, code, name, st, schol, pid + 1),
            )
            for yr in (2022, 2023, 2024, 2025):
                rk = 15000 + pid * 12000 + (yr - 2022) * 1500
                conn.execute(
                    "INSERT INTO annual_admissions(program_id, snapshot_id, admission_year, quota, placed_students, success_rank, source_sheet, source_row) "
                    "VALUES (?, ?, ?, ?, ?, ?, 'adm', ?)",
                    (pid, snapshot_id, yr, 30 + pid * 5, 28 + pid * 4, rk, pid + 1),
                )
            for yr_s in (2022, 2023, 2024):
                if uid == 2:
                    conn.execute(
                        "INSERT INTO annual_tuition(program_id, snapshot_id, academic_year_start, full_amount_minor, net_amount_minor, currency, source_sheet, source_row) "
                        "VALUES (?, ?, ?, ?, ?, 'TRY', 'tuit', ?)",
                        (pid, snapshot_id, yr_s, 36000000, 18000000, pid + 1),
                    )
        conn.commit()


def test_smm_calibration_and_ex_ante_backtest_api(national_client, national_settings) -> None:
    db_path = national_settings.university_db_path
    _create_backtest_sqlite_snapshot(db_path, "snap-bt")

    cal_res = calibrate_preference_smm(
        db_path,
        "snap-bt",
        [2022, 2023],
        cohort_size=80,
        seed=42,
        max_evals=16,
    )
    assert cal_res["calibrated_config"].coefficients_calibrated is True
    assert cal_res["smm_diagnostics"]["final_loss"] <= cal_res["smm_diagnostics"]["initial_loss"]
    assert all(se > 0.0 for se in cal_res["parameter_se"].values())

    bt_res = backtest_university_placement(
        db_path,
        "snap-bt",
        train_years=[2022, 2023],
        calibration_year=2024,
        test_year=2025,
        cohort_size=80,
        seed=42,
        alpha=0.10,
        max_evals=12,
    )
    assert bt_res["temporal_protocol"]["test_year"] == 2025
    assert bt_res["temporal_protocol"]["test_as_of_year"] == 2024
    assert bt_res["temporal_protocol"]["future_leakage_prevented"] is True
    assert bt_res["test_metrics"]["fill_rate"]["conformal"] is not None

    # Verify HTTP API /university/calibrate and /university/backtest endpoints
    http_cal = national_client.post(
        "/api/v2/university/calibrate",
        json={"snapshot_id": "snap-bt", "train_years": [2022, 2023], "cohort_size": 80, "max_evals": 12},
    )
    assert http_cal.status_code == 200, http_cal.text
    assert http_cal.json()["calibrated_config"]["coefficients_calibrated"] is True

    http_bt = national_client.post(
        "/api/v2/university/backtest",
        json={
            "snapshot_id": "snap-bt",
            "train_years": [2022, 2023],
            "calibration_year": 2024,
            "test_year": 2025,
            "cohort_size": 80,
            "max_evals": 12,
        },
    )
    assert http_bt.status_code == 200, http_bt.text
    assert http_bt.json()["temporal_protocol"]["future_leakage_prevented"] is True


def _write_synthetic_tuik_forecast_dir(base_dir: Path) -> None:
    base_dir.mkdir(parents=True, exist_ok=True)
    years = list(range(2016, 2026))
    provinces = [(f"{i:02d}", f"Prov{i}", f"TR10{i}") for i in range(1, 13)]
    bands = [
        "0_4", "5_9", "10_14", "15_19", "20_24", "25_29", "30_34",
        "35_39", "40_44", "45_49", "50_54", "55_59", "60_64",
        "65_69", "70_74", "75_79", "80_84", "85_89", "90_plus",
    ]
    with (base_dir / "population_by_age_sex.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["province_code", "province_name", "nuts3_code", "year", "indicator", "value", "unit"])
        for i, (code, name, nuts) in enumerate(provinces):
            base_pop = 400_000 + i * 50_000
            rate = 0.008 + (i % 4) * 0.003
            for yr in years:
                tot = base_pop * ((1.0 + rate) ** (yr - 2016))
                w.writerow([code, name, nuts, yr, "pop_age_total_total", round(tot, 1), "person"])
                per_cell = tot / (len(bands) * 2)
                for b in bands:
                    for sex in ("male", "female"):
                        w.writerow([code, name, nuts, yr, f"pop_age_{b}_{sex}", round(per_cell, 1), "person"])

    with (base_dir / "vital_fertility_and_birth_indicators.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["province_code", "province_name", "nuts3_code", "year", "indicator", "value", "unit"])
        for code, name, nuts in provinces:
            for yr in years:
                w.writerow([code, name, nuts, yr, "crude_birth_rate", 13.0, "per_thousand"])
                w.writerow([code, name, nuts, yr, "total_fertility_rate", 1.75, "children_per_woman"])

    with (base_dir / "vital_mortality_and_life_expectancy.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["province_code", "province_name", "nuts3_code", "year", "indicator", "value", "unit"])
        for code, name, nuts in provinces:
            for yr in years:
                w.writerow([code, name, nuts, yr, "crude_death_rate", 5.5, "per_thousand"])

    with (base_dir / "internal_migration_and_place_of_birth.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["province_code", "province_name", "nuts3_code", "year", "indicator", "value", "unit"])
        for i, (code, name, nuts) in enumerate(provinces):
            for yr in years:
                w.writerow([code, name, nuts, yr, "internal_net_migration", (i % 4) * 1200.0, "person"])
                w.writerow([code, name, nuts, yr, "internal_net_migration_rate", (i % 4) * 2.0, "per_thousand"])


def test_demographic_cohort_component_and_cqr_backtest(tmp_path: Path, national_client) -> None:
    syn_dir = tmp_path / "tuik_syn"
    _write_synthetic_tuik_forecast_dir(syn_dir)

    panel_2024 = load_tuik_demographic_panel(syn_dir, as_of_year=2024)
    assert 2025 not in panel_2024.years
    assert 2024 in panel_2024.years

    proj = project_cohort_component(panel_2024, "01", 2024, horizon=1)
    assert proj["target_year"] == 2025
    assert proj["projected_total"] > 0.0
    assert abs(sum(proj["age_sex_shares"]) - 1.0) < 1e-6

    bt = forecast_tuik_demographics_backtest(
        syn_dir,
        train_end_year=2023,
        calibration_year=2024,
        test_year=2025,
        alpha=0.10,
    )
    assert bt["temporal_protocol"]["test_year"] == 2025
    assert bt["temporal_protocol"]["future_leakage_prevented"] is True
    assert bt["test_metrics"]["n_provinces"] == 12
    assert bt["test_metrics"]["picp"] >= 0.80
    assert bt["test_metrics"]["mape_pct"] < 2.0
    assert "naive_baselines" in bt["test_metrics"]
    assert set(bt["test_metrics"]["naive_baselines"]) == {"locf", "prev_growth", "cohort_component_only"}
    assert "beats_locf_mape" in bt["test_metrics"]["beats_baselines"]

    # Real data verification when data/raw/tuik_package is present
    real_dir = Path("data/raw/tuik_package")
    if (real_dir / "population_by_age_sex.csv").is_file():
        from societytwin.forecasting import forecast_tuik_demographics_rolling_backtest

        real_bt = forecast_tuik_demographics_backtest(
            real_dir, train_end_year=2023, calibration_year=2024, test_year=2025, alpha=0.10
        )
        assert real_bt["test_metrics"]["n_provinces"] == 81
        assert real_bt["test_metrics"]["picp"] >= 0.85
        assert real_bt["test_metrics"]["mape_pct"] < 3.0
        rolling = forecast_tuik_demographics_rolling_backtest(real_dir, test_years=(2022, 2023, 2024, 2025))
        assert rolling["origin_count"] == 4
        assert len(rolling["origins"]) == 4

    # Test API validation on insufficient fixture range (expect clean 422 / 400 when artificial package lacks multi-year age/sex CSVs)
    api_bt = national_client.post(
        "/api/v2/forecasting/demographics/backtest",
        json={"train_end_year": 2023, "calibration_year": 2024, "test_year": 2025},
    )
    assert api_bt.status_code in (200, 422), api_bt.text


def test_heldout_validation_and_rao_wu_in_aggregate(store, national_client, population_id: str) -> None:
    pop = generate(store, GenerationConfig(synthetic_size=1500, seed=42))
    # Force an uncalibrated margin by building minimal manifest or running held-out validator across dropped/cross-year tables
    report = validate_heldout_tables(
        pop.columns,
        {**pop.manifest, "calibration": []},
        store,
    )
    assert report["heldout_table_count"] >= 1
    assert report["summary"]["mean_tvd_weighted"] is not None
    assert report["summary"]["mean_jsd_weighted"] is not None

    http_held = national_client.get(f"/api/v2/populations/{population_id}/heldout-validation")
    assert http_held.status_code == 200, http_held.text
    assert http_held.json()["evaluation_mode"] == "uncalibrated_margins_heldout"

    # Verify aggregate() emits rao_wu_ci95, rao_wu_se, variance_shares alongside wilson ci95
    members = {f"P_{i:02d}": {"province_code": "06" if i < 15 else "34", "analysis_weight": 50.0} for i in range(30)}
    finals = [{"synthetic_id": f"P_{i:02d}", "status": "ok", "choice": "yes" if i % 2 == 0 else "no"} for i in range(30)]
    agg = aggregate(finals, members, ["yes", "no"], repetitions=1, group_by=[])
    yes_opt = next(o for o in agg["overall"]["options"] if o["option_id"] == "yes")
    assert yes_opt["ci95"] is not None
    assert "rao_wu_ci95" in yes_opt and len(yes_opt["rao_wu_ci95"]) == 2
    assert yes_opt["rao_wu_se"] > 0.0
    assert abs(sum(yes_opt["variance_shares"].values()) - 1.0) < 1e-3
