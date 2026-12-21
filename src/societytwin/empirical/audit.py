"""Unified verification and summary builder for staged empirical handover datasets."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from societytwin.common import utc_now
from societytwin.empirical.eurostudent_uci import (
    get_documented_inflation_factor,
    load_uci_gazi_evaluations,
    summarize_eurostudent_student_priors,
)
from societytwin.empirical.kvkk import verify_handover_checksums
from societytwin.empirical.microdata import load_ebrd_lits4_tr_personas, load_wvs_tr_personas
from societytwin.empirical.tuik_xls import (
    parse_tuik_he_program_table,
    parse_tuik_youth_genai_2025,
    parse_tuik_youth_provincial_2025,
    parse_tuik_youth_satisfaction_series,
)
from societytwin.university.national_importer import COMMITTED_REGISTRY


def build_university_evidence_registry_2019_2026(emp_root: Path) -> dict[str, Any]:
    """Classify 2019-2026 university modeling datasets by role, campus scope, and availability."""
    handover = emp_root / "csv_handover"
    entries = [
        {
            "dataset_id": "osym_cumulative_score_distributions_2019_2026",
            "role": "training_and_development",
            "reference_years": "2019-2026",
            "campus_scope": "national",
            "population_definition": "YKS exam score-band cumulative participant counts",
            "status": "AVAILABLE" if (handover / "osym_cumulative_score_distributions_2019_2026.csv").is_file() else "UNAVAILABLE",
        },
        {
            "dataset_id": "osym_2026_tablo3_and_tablo4",
            "role": "testing",
            "reference_years": "2026",
            "campus_scope": "national_228_universities_ankara_separable",
            "population_definition": "21,493 associate & bachelor programs (Ankara campuses separated via city_name='Ankara')",
            "status": "AVAILABLE"
            if ((handover / "osym_2026_tablo3_onlisans.csv").is_file() and (handover / "osym_2026_tablo4_lisans.csv").is_file())
            else "UNAVAILABLE",
        },
        {
            "dataset_id": "eurostudent_vii_tr",
            "role": "contextual",
            "reference_years": "2018-2021",
            "campus_scope": "national_enrolled_students",
            "population_definition": "Enrolled higher-education student monthly cost/income (CPI-adjusted to 2026 TRY)",
            "status": "AVAILABLE" if (handover / "eurostudent_vii_tr").is_dir() else "UNAVAILABLE",
        },
        {
            "dataset_id": "tuik_he_employment_2025",
            "role": "contextual",
            "reference_years": "2014-2024",
            "campus_scope": "national_by_field_of_study",
            "population_definition": "Higher-education graduate employment rates & earnings by field",
            "status": "AVAILABLE" if (handover / "tuik_he_employment_2025").is_dir() else "UNAVAILABLE",
        },
        {
            "dataset_id": "historical_pre_placement_catalogs_2019_2025",
            "role": "training_and_development",
            "reference_years": "2019-2025",
            "campus_scope": "ankara_and_national",
            "population_definition": "Pre-placement published ÖSYM catalogs preserving closed/renamed/new programs",
            "status": "PARTIAL_SQLITE_ONLY",
            "note": "Covered in committed Ankara SQLite registry snapshots; full national 2019-2025 Tablo-3/4 archive not yet staged.",
        },
        {
            "dataset_id": "historical_foundation_tuition_2019_2025",
            "role": "training_and_development",
            "reference_years": "2019-2025",
            "campus_scope": "ankara_foundation_universities",
            "population_definition": "Annual published foundation university tuition schedules (price-year adjusted)",
            "status": "UNAVAILABLE",
            "priority": "P1",
            "note": "Requires manual institutional fee-archive collection per university.",
        },
        {
            "dataset_id": "individual_yks_preference_observations",
            "role": "testing",
            "reference_years": "2019-2026",
            "campus_scope": "national",
            "population_definition": "Individual anonymized 24-choice YKS applicant preference lists",
            "status": "UNAVAILABLE",
            "priority": "P2",
            "note": "Not publicly released by ÖSYM; aggregate program cutoffs and fill rates used instead.",
        },
    ]
    return {
        "schema_version": "university-evidence-registry-2019-2026-v1",
        "entries": entries,
        "available_count": sum(1 for e in entries if e["status"] == "AVAILABLE"),
        "unavailable_count": sum(1 for e in entries if e["status"] == "UNAVAILABLE"),
    }


def audit_historical_university_snapshots_2019_2026(repo_root: Path) -> dict[str, Any]:
    """Reconcile 2019-2026 SQLite admission catalogs, Ankara separability, and CPI-adjusted tuition coverage."""
    db_candidates = [
        repo_root / "data" / "processed" / "university" / "university.sqlite3",
        repo_root / "data" / "processed" / "osym_national_2026" / "university_registry.sqlite3",
    ]
    available_dbs = [p for p in db_candidates if p.is_file()]
    if not available_dbs:
        return {"status": "UNAVAILABLE", "reason": "No local university SQLite snapshots found."}

    primary_db = available_dbs[-1]
    conn = sqlite3.connect(f"file:{primary_db}?mode=ro", uri=True)
    try:
        year_rows = conn.execute(
            """
            SELECT a.admission_year,
                   COUNT(DISTINCT a.program_id) AS programs,
                   SUM(CASE WHEN UPPER(COALESCE(u.city, '')) LIKE '%ANKARA%' THEN 1 ELSE 0 END) AS ankara_rows,
                   SUM(CASE WHEN a.success_rank IS NOT NULL THEN 1 ELSE 0 END) AS ranked_rows
            FROM annual_admissions a
            JOIN programs p ON a.program_id = p.program_id
            JOIN universities u ON p.university_id = u.university_id
            WHERE a.admission_year BETWEEN 2019 AND 2026
            GROUP BY a.admission_year
            ORDER BY a.admission_year
            """
        ).fetchall()

        tuition_rows = conn.execute(
            """
            SELECT academic_year_start, COUNT(*)
            FROM annual_tuition
            WHERE academic_year_start BETWEEN 2019 AND 2026
            GROUP BY academic_year_start
            ORDER BY academic_year_start
            """
        ).fetchall()
    finally:
        conn.close()

    tuition_by_year = {int(y): int(cnt) for y, cnt in tuition_rows}
    yearly_summary: list[dict[str, Any]] = []
    for yr, progs, ank, ranked in year_rows:
        y_int = int(yr)
        t_cnt = tuition_by_year.get(y_int, 0)
        cpi_info = get_documented_inflation_factor(y_int)
        yearly_summary.append({
            "year": y_int,
            "program_count": int(progs),
            "ankara_program_count": int(ank or 0),
            "non_ankara_program_count": int(progs) - int(ank or 0),
            "ranked_program_count": int(ranked or 0),
            "rank_completeness": round(float(ranked or 0) / max(1, int(progs)), 4),
            "tuition_row_count": t_cnt,
            "tuition_status": "AVAILABLE" if t_cnt > 0 else "UNAVAILABLE",
            "cpi_to_2026_factor": cpi_info["factor"] if cpi_info else None,
        })

    return {
        "schema_version": "historical-snapshot-audit-2019-2026-v1",
        "status": "PARTIAL_AVAILABLE",
        "audited_db": str(primary_db.relative_to(repo_root)).replace("\\", "/"),
        "years": yearly_summary,
        "unavailable_gaps": [
            "annual_tuition 2019-2024 schedules are UNAVAILABLE in local SQLite snapshots.",
            "individual_yks_preference_observations 2019-2026 are UNAVAILABLE under Law 6114.",
        ],
    }


def run_empirical_bundle_audit(
    repo_root: str | Path,
    *,
    handover_dir: str | Path | None = None,
    write_report_path: str | Path | None = None,
) -> dict[str, Any]:
    """Verify checksums, inspect row counts & missingness, and compute 2025->2026 baseline metrics."""
    root = Path(repo_root)
    emp_root = root / "data" / "empirical_data"
    hdir = Path(handover_dir) if handover_dir is not None else (emp_root / "csv_handover")
    if not hdir.is_dir():
        return {
            "status": "unavailable",
            "reason": f"Empirical handover directory not present at {hdir}.",
            "generated_at": utc_now(),
        }

    checksums = verify_handover_checksums(hdir) if (hdir / "SHA256SUMS.txt").is_file() else {"passed": False, "missing": ["SHA256SUMS.txt"]}

    datasets: dict[str, Any] = {}

    wvs_path = hdir / "wvs_wave7_turkey_2018_kvkk_safe.csv"
    if wvs_path.is_file():
        wvs = load_wvs_tr_personas(wvs_path)
        datasets["wvs_wave7_tr"] = {
            "rows": len(wvs),
            "ankara_tr51_rows": sum(1 for p in wvs if p.demographics.province_code == "06"),
            "distribution_policy": "INTERNAL_TEAM_ONLY",
            "role": "national_attitudinal_baseline_2018",
        }

    ebrd_path = hdir / "ebrd_lits4_turkey_2022_2023_kvkk_safe.csv"
    if ebrd_path.is_file():
        ebrd = load_ebrd_lits4_tr_personas(ebrd_path)
        datasets["ebrd_lits4_tr"] = {
            "rows": len(ebrd),
            "nuts1_regions": len({p.demographics.region for p in ebrd if p.demographics.region}),
            "urban_rows": sum(1 for p in ebrd if p.socioeconomics.urbanicity == "urban"),
            "distribution_policy": "INTERNAL_TEAM_ONLY",
            "role": "external_oot_human_attitudinal_2022_2023",
        }

    t3_path = hdir / "osym_2026_tablo3_onlisans.csv"
    t4_path = hdir / "osym_2026_tablo4_lisans.csv"
    if t3_path.is_file() or t4_path.is_file():
        from societytwin.university.osym_2026_national import (
            backtest_2025_to_2026_placement,
            parse_osym_2026_csv,
        )

        t3 = parse_osym_2026_csv(t3_path, degree_level="associate") if t3_path.is_file() else []
        t4 = parse_osym_2026_csv(t4_path, degree_level="bachelor") if t4_path.is_file() else []
        bt_25_26 = (
            backtest_2025_to_2026_placement(
                tablo3_2026_csv=t3_path if t3_path.is_file() else None,
                tablo4_2026_csv=t4_path if t4_path.is_file() else None,
                prior_sqlite_path=root / COMMITTED_REGISTRY,
            )
            if (root / COMMITTED_REGISTRY).is_file()
            else None
        )
        datasets["osym_2026_outcomes"] = {
            "tablo3_associate_programs": len(t3),
            "tablo4_bachelor_programs": len(t4),
            "total_programs": len(t3) + len(t4),
            "persistence_backtest_2025_to_2026": bt_25_26,
            "distribution_policy": "OPEN_OFFICIAL_AGGREGATE",
        }

    he_dir = hdir / "tuik_he_employment_2025"
    if (he_dir / "tuik_2025_he_emp_02_lisans_bolum_istihdam.csv").is_file():
        he2 = parse_tuik_he_program_table(he_dir / "tuik_2025_he_emp_02_lisans_bolum_istihdam.csv")
        datasets["tuik_he_employment_2025"] = {
            "bachelor_program_rows": len([r for r in he2 if not r["is_total"]]),
            "non_suppressed_2025": sum(1 for r in he2 if not r["is_total"] and r["values_by_year"].get(2025) is not None),
            "distribution_policy": "OPEN_OFFICIAL_AGGREGATE",
        }

    youth_dir = hdir / "tuik_youth_stats_2025"
    if (youth_dir / "tuik_2025_youth_11_genc_mutluluk_duzeyi.csv").is_file():
        y11 = parse_tuik_youth_satisfaction_series(youth_dir / "tuik_2025_youth_11_genc_mutluluk_duzeyi.csv")
        y03 = (
            parse_tuik_youth_provincial_2025(youth_dir / "tuik_2025_youth_03_illere_gore_genc_nufus.csv")
            if (youth_dir / "tuik_2025_youth_03_illere_gore_genc_nufus.csv").is_file()
            else []
        )
        y18 = (
            parse_tuik_youth_genai_2025(youth_dir / "tuik_2025_youth_18_uretken_yapay_zeka_kullanimi.csv")
            if (youth_dir / "tuik_2025_youth_18_uretken_yapay_zeka_kullanimi.csv").is_file()
            else []
        )
        genai_headline = next(
            (r["shares_by_age_sex"].get("16-24", {}).get("total") for r in y18 if r["section"] == "headline"),
            None,
        )
        datasets["tuik_youth_stats_2025"] = {
            "happiness_series_rows": len(y11),
            "provincial_2025_adnks_rows": len(y03),
            "genai_16_24_usage_share_2025": genai_headline,
            "distribution_policy": "OPEN_OFFICIAL_AGGREGATE",
        }

    es_dir = hdir / "eurostudent_vii_tr"
    if es_dir.is_dir():
        datasets["eurostudent_vii_tr"] = summarize_eurostudent_student_priors(es_dir)

    uci_path = hdir / "uci_262_gazi_ankara_student_eval_2013.csv"
    if uci_path.is_file():
        datasets["uci_262_gazi_ankara"] = load_uci_gazi_evaluations(uci_path)

    ruleset_path = emp_root / "osym_ruleset" / "osym_kilavuz_ruleset_verified.yaml"
    ruleset_status = None
    if ruleset_path.is_file():
        from scenarios.placement.models import PlacementRuleset

        rs = PlacementRuleset.from_osym_yaml(ruleset_path)
        ruleset_status = {
            "ruleset_id": rs.ruleset_id,
            "osym_verified": rs.osym_verified,
            "rule_fidelity": rs.rule_fidelity,
            "tie_order": rs.tie_break_policy.tie_order,
            "overflow_mode": rs.unfilled_special_quota_overflow,
        }

    report = {
        "schema_version": "empirical-bundle-audit-v1",
        "status": "available",
        "generated_at": utc_now(),
        "checksums": checksums,
        "osym_ruleset": ruleset_status,
        "datasets": datasets,
        "university_evidence_registry_2019_2026": build_university_evidence_registry_2019_2026(emp_root),
        "historical_snapshot_audit_2019_2026": audit_historical_university_snapshots_2019_2026(root),
        "non_equivalence_disclosures": [
            "WVS Wave 7 (2018) and EBRD LiTS IV (2022-2023) do NOT provide 2025/2026 Ankara transit fare elasticities (Dataset B).",
            "EUROSTUDENT VII (2018-2021) monetary indicators are nominal NCU TRY and require 2026 inflation adjustment before budget modeling.",
            "TÜİK Youth Table 03 holds 2025 ADNKS populations; 2026 ADNKS (E1) is due Feb 2027.",
            "UCI ID 262 measures 2013 Gazi course evaluation, not YKS university preferences (D2) or OBS retention (C).",
        ],
    }

    if write_report_path is not None:
        out = Path(write_report_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return report
