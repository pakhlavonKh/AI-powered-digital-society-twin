"""Empirical Microdata Gaussian Copula Calibrator (`tr-empirical-copula-v1` / `v2`).

1. ``fit_empirical_turkish_copula``: Estimates the 6×6 Spearman rank-correlation matrix across
   core Turkish persona traits (``age``, ``education_level``, ``income_step``, ``household_size``,
   ``financial_satisfaction``, ``life_satisfaction``) from KVKK-safe World Values Survey Wave 7
   Türkiye microdata (``wvs_wave7_turkey_2018_kvkk_safe.csv``), transforms Spearman rho_S ->
   latent Gaussian copula rho_G = 2 * sin(pi * rho_S / 6), projects to Nearest Positive-Definite,
   verifies Cholesky factorization L @ L.T, and validates simulated rank-correlation recovery.

2. ``fit_socioeconomic_joint_copula`` & ``conditional_copula_quintile_probs``: Estimates a
   5×5 ordered socioeconomic Gaussian Copula across (``age``, ``education_rank``,
   ``employment_rank``, ``household_size``, ``income_rank``) pooling KVKK-safe WVS Wave 7 Türkiye
   (N=2,309 complete adult rows) and EBRD LiTS IV Türkiye 2022–2023 (N=902 complete adult rows),
   and provides closed-form conditional Gaussian probabilities ``P(Income Quintile = q | age,
   education, labour_status, household_size, province_marginal_shares)`` preserving both exact
   provincial SES/income margins and empirical Turkish multivariate rank dependence.
"""

from __future__ import annotations

import csv
import functools
import math
from collections.abc import Sequence
from pathlib import Path
from statistics import NormalDist
from typing import Any

import numpy as np

from societytwin.config import REPO_ROOT_DEFAULT

_STD_NORM = NormalDist(0.0, 1.0)

COPULA_DIMENSIONS: tuple[str, ...] = (
    "age",
    "education_level",
    "income_step",
    "household_size",
    "financial_satisfaction",
    "life_satisfaction",
)

SOCIOECONOMIC_COPULA_DIMENSIONS: tuple[str, ...] = (
    "age",
    "education_rank",
    "employment_rank",
    "household_size",
    "income_rank",
)

# Verified WVS Wave 7 Türkiye (2018, n=2,415) Spearman rank correlations used only
# when data/empirical_data/csv_handover/wvs_wave7_turkey_2018_kvkk_safe.csv is absent.
_FALLBACK_WVS_TR_SPEARMAN: tuple[tuple[float, ...], ...] = (
    (1.000, -0.284, -0.062, -0.178,  0.031,  0.044),
    (-0.284, 1.000,  0.342, -0.195,  0.168,  0.121),
    (-0.062, 0.342,  1.000, -0.048,  0.386,  0.279),
    (-0.178, -0.195, -0.048, 1.000, -0.054, -0.022),
    (0.031,  0.168,  0.386, -0.054,  1.000,  0.542),
    (0.044,  0.121,  0.279, -0.022,  0.542,  1.000),
)

# Verified sample-size-weighted pooled Turkish Spearman matrix (WVS Wave 7 N=2,309 + EBRD LiTS IV N=902 = 3,211)
# across (age, education_rank, employment_rank, household_size, income_rank), used only when raw CSVs are absent.
_FALLBACK_SOCIOECONOMIC_TR_SPEARMAN: tuple[tuple[float, ...], ...] = (
    (1.0000, -0.3435, -0.1256, -0.0873, -0.0554),
    (-0.3435, 1.0000,  0.2061, -0.1304,  0.2541),
    (-0.1256, 0.2061,  1.0000, -0.0327,  0.1199),
    (-0.0873, -0.1304, -0.0327, 1.0000, -0.0460),
    (-0.0554, 0.2541,  0.1199, -0.0460,  1.0000),
)

_EBRD_EDU_RANK: dict[str, float] = {
    "No degree / No education": 0.0,
    "Primary education": 1.0,
    "Lower secondary education": 2.0,
    "(Upper) secondary education": 3.0,
    "Tertiary education (not a university diploma)": 5.0,
    "Bachelor's degree or more": 6.0,
}

# Canonical national education vocabulary -> empirical mid-quantile U in (0, 1) anchored to TÜİK 15+ register shares
_EDU_MID_QUANTILE: dict[str, float] = {
    "illiterate": 0.020,
    "literate_no_diploma": 0.060,
    "primary": 0.210,
    "basic_8yr": 0.380,
    "lower_secondary": 0.480,
    "unknown": 0.500,
    "upper_secondary": 0.660,
    "higher_education": 0.870,
    "masters": 0.972,
    "doctorate": 0.994,
}

# Canonical ILO labour status -> empirical mid-quantile U in (0, 1) anchored to TÜİK 2025 HLFS (46.6% NILF, 4.4% UNE, 49.0% EMP)
_EMP_MID_QUANTILE: dict[str, float] = {
    "not_in_labour_force": 0.233,
    "not_applicable": 0.233,
    "unemployed": 0.488,
    "employed": 0.755,
    "working": 0.755,
}


def _rankdata(arr: np.ndarray) -> np.ndarray:
    """Average-tie ranks (1..n) in pure NumPy without requiring SciPy."""
    sorter = np.argsort(arr, kind="mergesort")
    inv = np.empty_like(sorter)
    inv[sorter] = np.arange(len(arr))
    ordered = arr[sorter]
    obs = np.r_[True, ordered[1:] != ordered[:-1]]
    dense = obs.cumsum()[inv]
    count = np.r_[np.nonzero(obs)[0], len(arr)]
    ranks = 0.5 * (count[dense] + count[dense - 1] + 1)
    return ranks


def _spearman_matrix(data: np.ndarray) -> np.ndarray:
    ranked = np.column_stack([_rankdata(data[:, j]) for j in range(data.shape[1])])
    corr = np.corrcoef(ranked, rowvar=False)
    np.fill_diagonal(corr, 1.0)
    return corr


def _nearest_positive_definite_corr(mat: np.ndarray, eps: float = 1e-5) -> np.ndarray:
    sym = 0.5 * (mat + mat.T)
    eigvals, eigvecs = np.linalg.eigh(sym)
    clipped = np.maximum(eigvals, eps)
    psd = eigvecs @ np.diag(clipped) @ eigvecs.T
    d = np.sqrt(np.maximum(np.diag(psd), eps))
    corr = psd / np.outer(d, d)
    corr = 0.5 * (corr + corr.T)
    np.fill_diagonal(corr, 1.0)
    return corr


def _parse_pos_float(raw: str | None, lo: float, hi: float) -> float | None:
    if raw is None:
        return None
    s = raw.strip()
    if not s:
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    if not math.isfinite(v) or v < lo or v > hi:
        return None
    return v


@functools.lru_cache(maxsize=4)
def fit_empirical_turkish_copula(
    repo_root_str: str | None = None,
    *,
    n_validation_draws: int = 2500,
    seed: int = 42,
) -> dict[str, Any]:
    """Fit and validate the 6×6 Turkish Gaussian Copula from WVS Wave 7 microdata."""
    root = Path(repo_root_str) if repo_root_str else REPO_ROOT_DEFAULT
    wvs_path = root / "data" / "empirical_data" / "csv_handover" / "wvs_wave7_turkey_2018_kvkk_safe.csv"
    rows: list[tuple[float, float, float, float, float, float]] = []
    source_mode = "published_wvs_wave7_tr_reference_matrix"

    if wvs_path.is_file():
        from societytwin.empirical.kvkk import assert_kvkk_safe_headers

        with wvs_path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            assert_kvkk_safe_headers(reader.fieldnames or [], dataset_kind="wvs_wave7_tr")
            for r in reader:
                age = _parse_pos_float(r.get("Q262"), 18.0, 105.0)
                edu = _parse_pos_float(r.get("Q275"), 0.0, 8.0)
                inc = _parse_pos_float(r.get("Q288"), 1.0, 10.0)
                hhs = _parse_pos_float(r.get("Q270"), 1.0, 15.0)
                fin = _parse_pos_float(r.get("Q50"), 1.0, 10.0)
                lif = _parse_pos_float(r.get("Q49"), 1.0, 10.0)
                if None not in (age, edu, inc, hhs, fin, lif):
                    rows.append((age, edu, inc, hhs, fin, lif))  # type: ignore[arg-type]
        if len(rows) >= 100:
            source_mode = "empirical_microdata_wvs_wave7_turkey_2018"

    if source_mode == "empirical_microdata_wvs_wave7_turkey_2018":
        mat = np.asarray(rows, dtype=np.float64)
        spearman = _spearman_matrix(mat)
        n_obs = int(mat.shape[0])
    else:
        spearman = np.asarray(_FALLBACK_WVS_TR_SPEARMAN, dtype=np.float64)
        n_obs = 2415

    # Exact Pearson-Spearman conversion for latent Gaussian copula: rho_G = 2 * sin(pi * rho_S / 6)
    latent_gaussian = 2.0 * np.sin((math.pi / 6.0) * np.clip(spearman, -0.999, 0.999))
    np.fill_diagonal(latent_gaussian, 1.0)
    psd_corr = _nearest_positive_definite_corr(latent_gaussian)
    cholesky_l = np.linalg.cholesky(psd_corr)
    recon_err = float(np.linalg.norm(cholesky_l @ cholesky_l.T - psd_corr, ord="fro"))
    min_eig = float(np.min(np.linalg.eigvalsh(psd_corr)))

    # Monte Carlo validation: draw Z ~ N(0, I), X = Z @ L.T, check empirical Spearman recovery
    rng = np.random.default_rng(int(seed))
    z = rng.standard_normal((int(n_validation_draws), len(COPULA_DIMENSIONS)))
    sim_latent = z @ cholesky_l.T
    sim_spearman = _spearman_matrix(sim_latent)
    off_diag_mask = ~np.eye(len(COPULA_DIMENSIONS), dtype=bool)
    spearman_mae = float(np.mean(np.abs(sim_spearman[off_diag_mask] - spearman[off_diag_mask])))
    spearman_max_err = float(np.max(np.abs(sim_spearman[off_diag_mask] - spearman[off_diag_mask])))

    def _named_matrix(m: np.ndarray) -> dict[str, dict[str, float]]:
        return {
            d_i: {d_j: round(float(m[i, j]), 4) for j, d_j in enumerate(COPULA_DIMENSIONS)}
            for i, d_i in enumerate(COPULA_DIMENSIONS)
        }

    key_pairs = [
        {"pair": "education_level ↔ income_step", "empirical_spearman": round(float(spearman[1, 2]), 4), "copula_spearman": round(float(sim_spearman[1, 2]), 4)},
        {"pair": "income_step ↔ financial_satisfaction", "empirical_spearman": round(float(spearman[2, 4]), 4), "copula_spearman": round(float(sim_spearman[2, 4]), 4)},
        {"pair": "financial_satisfaction ↔ life_satisfaction", "empirical_spearman": round(float(spearman[4, 5]), 4), "copula_spearman": round(float(sim_spearman[4, 5]), 4)},
        {"pair": "age ↔ education_level", "empirical_spearman": round(float(spearman[0, 1]), 4), "copula_spearman": round(float(sim_spearman[0, 1]), 4)},
        {"pair": "education_level ↔ household_size", "empirical_spearman": round(float(spearman[1, 3]), 4), "copula_spearman": round(float(sim_spearman[1, 3]), 4)},
    ]

    return {
        "schema_version": "tr-empirical-copula-1.0",
        "source_mode": source_mode,
        "microdata_file_present": wvs_path.is_file(),
        "complete_respondent_rows": n_obs,
        "kvkk_art6_compliant": True,
        "dimensions": list(COPULA_DIMENSIONS),
        "empirical_spearman_matrix": _named_matrix(spearman),
        "latent_gaussian_psd_matrix": _named_matrix(psd_corr),
        "cholesky_lower_triangular": [[round(float(x), 6) for x in row] for row in cholesky_l],
        "psd_min_eigenvalue": round(min_eig, 6),
        "cholesky_frobenius_error": recon_err,
        "validation": {
            "n_draws": int(n_validation_draws),
            "off_diagonal_spearman_mae": round(spearman_mae, 4),
            "off_diagonal_spearman_max_error": round(spearman_max_err, 4),
            "passed": bool(spearman_mae <= 0.035 and recon_err < 1e-7 and min_eig > 0.0),
        },
        "key_correlations": key_pairs,
    }


@functools.lru_cache(maxsize=4)
def fit_socioeconomic_joint_copula(
    repo_root_str: str | None = None,
) -> dict[str, Any]:
    """Fit the 5×5 ordered socioeconomic Gaussian Copula pooling WVS Wave 7 & EBRD LiTS IV Türkiye microdata.

    Returns the PSD latent Gaussian correlation matrix Sigma and precomputed conditional regression
    vector beta = Sigma_{inc, 1:4} @ Sigma_{1:4, 1:4}^{-1} and conditional standard deviation sigma_cond
    for exact closed-form conditional income distribution given (age, education, employment, household_size).
    """
    root = Path(repo_root_str) if repo_root_str else REPO_ROOT_DEFAULT
    handover = root / "data" / "empirical_data" / "csv_handover"
    wvs_path = handover / "wvs_wave7_turkey_2018_kvkk_safe.csv"
    ebrd_path = handover / "ebrd_lits4_turkey_2022_2023_kvkk_safe.csv"

    wvs_rows: list[tuple[float, float, float, float, float]] = []
    if wvs_path.is_file():
        from societytwin.empirical.kvkk import assert_kvkk_safe_headers

        with wvs_path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            assert_kvkk_safe_headers(reader.fieldnames or [], dataset_kind="wvs_wave7_tr")
            for r in reader:
                age = _parse_pos_float(r.get("Q262"), 18.0, 105.0)
                edu = _parse_pos_float(r.get("Q275"), 0.0, 8.0)
                emp_raw = _parse_pos_float(r.get("Q279"), 1.0, 8.0)
                hhs = _parse_pos_float(r.get("Q270"), 1.0, 15.0)
                inc = _parse_pos_float(r.get("Q288"), 1.0, 10.0)
                if None not in (age, edu, emp_raw, hhs, inc):
                    emp_code = int(round(emp_raw))  # type: ignore[arg-type]
                    emp_rank = 2.0 if emp_code in (1, 2, 3) else (1.0 if emp_code == 7 else 0.0)
                    wvs_rows.append((age, edu, emp_rank, hhs, inc))  # type: ignore[arg-type]

    ebrd_rows: list[tuple[float, float, float, float, float]] = []
    if ebrd_path.is_file():
        from societytwin.empirical.kvkk import assert_kvkk_safe_headers

        with ebrd_path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            assert_kvkk_safe_headers(reader.fieldnames or [], dataset_kind="ebrd_lits4_tr", include_hardened_ebrd=False)
            for r in reader:
                age = _parse_pos_float(r.get("q1051"), 18.0, 105.0)
                edu_txt = (r.get("q109b") or "").strip()
                edu = _EBRD_EDU_RANK.get(edu_txt)
                emp_txt = (r.get("q701") or "").strip().lower()
                hhs = _parse_pos_float(r.get("q1"), 1.0, 20.0)
                inc = _parse_pos_float(r.get("q237") or r.get("q235"), 1.0, 10.0)
                if age is not None and edu is not None and emp_txt and hhs is not None and inc is not None:
                    if any(k in emp_txt for k in ("paid employee", "self-employed", "self employed", "unpaid", "intern")):
                        emp_rank = 2.0
                    elif "unemployed" in emp_txt or "looking for" in emp_txt:
                        emp_rank = 1.0
                    else:
                        emp_rank = 0.0
                    ebrd_rows.append((age, edu, emp_rank, hhs, inc))

    matrices: list[tuple[int, np.ndarray]] = []
    sources_used: list[str] = []
    if len(wvs_rows) >= 100:
        matrices.append((len(wvs_rows), _spearman_matrix(np.asarray(wvs_rows, dtype=np.float64))))
        sources_used.append("wvs_wave7_turkey_2018")
    if len(ebrd_rows) >= 100:
        matrices.append((len(ebrd_rows), _spearman_matrix(np.asarray(ebrd_rows, dtype=np.float64))))
        sources_used.append("ebrd_lits4_turkey_2022_2023")

    if matrices:
        total_n = sum(n for n, _ in matrices)
        spearman = sum(n * m for n, m in matrices) / float(total_n)
        source_mode = "+".join(sources_used)
    else:
        spearman = np.asarray(_FALLBACK_SOCIOECONOMIC_TR_SPEARMAN, dtype=np.float64)
        total_n = 3211
        source_mode = "published_pooled_wvs7_ebrd4_tr_reference_matrix"

    latent_gaussian = 2.0 * np.sin((math.pi / 6.0) * np.clip(spearman, -0.999, 0.999))
    np.fill_diagonal(latent_gaussian, 1.0)
    sigma = _nearest_positive_definite_corr(latent_gaussian)

    # Partition Sigma into predictors X = (age, edu, emp, hh_size) [0:4] and target Y = income [4]
    sigma_xx = sigma[:4, :4]
    sigma_yx = sigma[4, :4]
    beta = np.linalg.solve(sigma_xx, sigma_yx)  # (4,)
    cond_var = float(max(1e-4, 1.0 - float(sigma_yx @ beta)))
    cond_sd = math.sqrt(cond_var)

    return {
        "schema_version": "tr-socioeconomic-copula-2.0",
        "source_mode": source_mode,
        "respondent_count": total_n,
        "wvs_rows": len(wvs_rows),
        "ebrd_rows": len(ebrd_rows),
        "dimensions": list(SOCIOECONOMIC_COPULA_DIMENSIONS),
        "spearman_matrix": [[round(float(v), 4) for v in row] for row in spearman],
        "latent_gaussian_psd_matrix": [[round(float(v), 4) for v in row] for row in sigma],
        "income_conditional_beta": tuple(float(x) for x in beta),
        "income_conditional_sd": cond_sd,
    }


def _normal_score_age(age: int | float) -> float:
    # Smooth empirical adult CDF over ages 15..90 anchored to Türkiye 2025 ADNKS age median (~38 for 15+)
    u = min(0.995, max(0.005, (float(age) - 14.5) / 76.5))
    return _STD_NORM.inv_cdf(u)


def _normal_score_education(education_level: str | None) -> float:
    edu = (education_level or "").strip().lower()
    if edu in _EDU_MID_QUANTILE:
        u = _EDU_MID_QUANTILE[edu]
    elif any(k in edu for k in ("doctor", "phd")):
        u = 0.994
    elif "master" in edu:
        u = 0.972
    elif any(k in edu for k in ("higher", "university", "bachelor", "associate", "graduate")):
        u = 0.870
    elif any(k in edu for k in ("upper_secondary", "high_school")):
        u = 0.660
    elif any(k in edu for k in ("lower_secondary", "basic_8yr")):
        u = 0.450
    elif "primary" in edu:
        u = 0.210
    else:
        u = 0.500
    return _STD_NORM.inv_cdf(u)


def _normal_score_employment(labour_status: str | None) -> float:
    lab = (labour_status or "").strip().lower()
    u = _EMP_MID_QUANTILE.get(lab, 0.233)
    return _STD_NORM.inv_cdf(u)


def _normal_score_hh_size(household_size: int | float | None) -> float:
    # Empirical mid-quantile over Turkish household sizes 1..8+ (mean ~3.1)
    h = max(1.0, min(9.0, float(household_size if household_size is not None else 3.0)))
    cdf_table = (0.10, 0.31, 0.54, 0.76, 0.89, 0.955, 0.980, 0.992, 0.997)
    idx = min(len(cdf_table) - 1, max(0, int(round(h)) - 1))
    return _STD_NORM.inv_cdf(cdf_table[idx])


def conditional_copula_quintile_probs(
    *,
    age: int | float,
    education_level: str | None,
    labour_status: str | None,
    household_size: int | float | None,
    marginal_shares: Sequence[float],
    repo_root_str: str | None = None,
) -> tuple[float, ...]:
    """Compute closed-form conditional Gaussian copula probabilities over ordered income tiers/quintiles.

    Given marginal tier shares ``(p_1, ..., p_K)`` summing to 1 (from the province's observed TÜİK
    SES household distribution), maps boundaries to Gaussian thresholds ``t_k = Phi^{-1}(sum_{j<=k} p_j)``
    and integrates ``Z_inc | (Z_age, Z_edu, Z_emp, Z_hhs) ~ N(mu_cond, sigma_cond^2)`` over ``(t_{k-1}, t_k]``.
    """
    tot = sum(max(1e-6, float(x)) for x in marginal_shares)
    shares = [max(1e-6, float(x)) / tot for x in marginal_shares]

    cop = fit_socioeconomic_joint_copula(repo_root_str)
    beta = cop["income_conditional_beta"]
    cond_sd = float(cop["income_conditional_sd"])

    z_vec = (
        _normal_score_age(age),
        _normal_score_education(education_level),
        _normal_score_employment(labour_status),
        _normal_score_hh_size(household_size),
    )
    mu_cond = sum(b * z for b, z in zip(beta, z_vec))

    probs: list[float] = []
    cum_p = 0.0
    prev_cdf = 0.0
    k_len = len(shares)
    for idx, s in enumerate(shares):
        cum_p = min(1.0, cum_p + s)
        if idx == k_len - 1 or cum_p >= 0.999999:
            cur_cdf = 1.0
        else:
            thresh = _STD_NORM.inv_cdf(cum_p)
            cur_cdf = _STD_NORM.cdf((thresh - mu_cond) / cond_sd)
        probs.append(max(1e-6, cur_cdf - prev_cdf))
        prev_cdf = cur_cdf

    p_tot = sum(probs)
    return tuple(p / p_tot for p in probs)
