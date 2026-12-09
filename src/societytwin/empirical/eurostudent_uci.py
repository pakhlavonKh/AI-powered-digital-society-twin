"""Readers for EUROSTUDENT VII Türkiye student-living indicators and UCI Gazi ID 262 evaluations."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any


def load_eurostudent_topic(
    csv_path: str | Path,
    *,
    table_codes: set[str] | None = None,
    focusgroups: set[str] | None = None,
    include_sample_size_sheets: bool = False,
    inflation_factor_to_2026: float | None = None,
) -> list[dict[str, Any]]:
    """Load extracted Türkiye indicators from a EUROSTUDENT VII Topic CSV.

    Monetary rows use ``unit == "NCU"`` in 2018–2021 nominal TRY unless
    ``inflation_factor_to_2026`` is supplied explicitly.
    """
    path = Path(csv_path)
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        for raw in csv.DictReader(fh):
            is_n_sheet = str(raw.get("is_sample_size_sheet") or "").lower() == "true"
            if is_n_sheet and not include_sample_size_sheets:
                continue
            tcode = (raw.get("table_code") or "").strip()
            if table_codes and tcode not in table_codes:
                continue
            fg = (raw.get("fg_code") or "").strip()
            if focusgroups and fg not in focusgroups:
                continue
            raw_val = (raw.get("turkey_value") or "").strip()
            if raw_val == "":
                continue
            try:
                val = float(raw_val)
            except ValueError:
                continue

            unit = (raw.get("unit") or "").strip()
            adjusted_val = (
                round(val * float(inflation_factor_to_2026), 4)
                if (inflation_factor_to_2026 is not None and unit == "NCU")
                else None
            )
            rows.append({
                "table_code": tcode,
                "table_title": (raw.get("table_title") or "").strip(),
                "focusgroup": (raw.get("focusgroup") or "").strip(),
                "focusgroup_item": (raw.get("focusgroup_item") or "").strip(),
                "indicator_code": (raw.get("indicator_code") or "").strip(),
                "indicator_item": (raw.get("indicator_item") or "").strip(),
                "unit": unit,
                "turkey_value": val,
                "turkey_value_adjusted_2026": adjusted_val,
                "reference_period": "2018-2021",
                "distribution_policy": "INTERNAL_TEAM_ONLY",
            })
    return rows


def summarize_eurostudent_student_priors(
    eurostudent_dir: str | Path,
    *,
    inflation_factor_to_2026: float | None = None,
) -> dict[str, Any]:
    """Extract compact student housing, expense, income, and employment priors from Topics E–H."""
    root = Path(eurostudent_dir)
    topic_files = {
        "E": root / "eurostudent_vii_turkey_topic_e.csv",
        "F": root / "eurostudent_vii_turkey_topic_f.csv",
        "G": root / "eurostudent_vii_turkey_topic_g.csv",
        "H": root / "eurostudent_vii_turkey_topic_h.csv",
    }
    selected: dict[str, list[dict[str, Any]]] = {}
    for code, p in topic_files.items():
        if p.is_file():
            selected[code] = load_eurostudent_topic(
                p,
                focusgroups={"all_students"},
                inflation_factor_to_2026=inflation_factor_to_2026,
            )

    def _first(rows: list[dict[str, Any]], table: str, ind_item: str | None = None) -> float | None:
        for r in rows:
            if r["table_code"] == table and (ind_item is None or r["indicator_item"] == ind_item):
                return float(r["turkey_value"])
        return None

    mean_cost_ncu = _first(selected.get("F", []), "costs_all_total", "Mean: Total costs")
    median_cost_ncu = _first(selected.get("F", []), "costs_all_total", "Median: Total costs")
    mean_income_ncu = _first(selected.get("G", []), "income_all_total", "Mean: Total income")
    return {
        "dataset": "EUROSTUDENT_VII_TR",
        "reference_period": "2018-2021",
        "eurostudent_8_turkey_included": False,
        "monthly_total_costs_mean_ncu": mean_cost_ncu,
        "monthly_total_costs_median_ncu": median_cost_ncu,
        "monthly_total_income_mean_ncu": mean_income_ncu,
        "inflation_factor_to_2026": inflation_factor_to_2026,
        "monthly_total_costs_mean_2026_try": (
            round(mean_cost_ncu * inflation_factor_to_2026, 2)
            if (mean_cost_ncu is not None and inflation_factor_to_2026 is not None)
            else None
        ),
        "topic_all_students_rows": {k: len(v) for k, v in selected.items()},
        "non_equivalence_warning": (
            "National enrolled-student aggregates (2018-2021); NOT YKS 24-choice applicant preference "
            "or institutional OBS semester dropout panel data."
        ),
    }


def load_uci_gazi_evaluations(csv_path: str | Path) -> dict[str, Any]:
    """Load and summarize UCI ID 262 Gazi University (Ankara, 2013) course evaluations."""
    path = Path(csv_path)
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    n = len(rows)
    if n == 0:
        return {"rows": 0, "dataset": "uci_262_gazi_ankara_student_eval_2013"}

    repeat_rate = sum(1 for r in rows if int(r["nb.repeat"]) > 1) / float(n)
    mean_difficulty = sum(int(r["difficulty"]) for r in rows) / float(n)
    mean_attendance = sum(int(r["attendance"]) for r in rows) / float(n)
    return {
        "dataset": "uci_262_gazi_ankara_student_eval_2013",
        "license": "CC BY 4.0 (Gunduz & Fokoue 2013, DOI 10.24432/C5S02S)",
        "rows": n,
        "repeat_enrollment_share": round(repeat_rate, 4),
        "mean_perceived_difficulty_1_to_5": round(mean_difficulty, 4),
        "mean_attendance_code_0_to_4": round(mean_attendance, 4),
        "non_equivalence_warning": (
            "2013 Gazi University in-course evaluation (Q1-Q28); measures teaching/course perception, "
            "NOT YKS university choice or tuition sensitivity."
        ),
    }
