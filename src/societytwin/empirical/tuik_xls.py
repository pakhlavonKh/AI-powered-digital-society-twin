"""Strict normalizers for TÜİK Excel-exported bilingual CSV tables (PID 58027 & PID 58017)."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from societytwin.national.geography import name_key

_SUPPRESSED_TOKENS = frozenset({"", ".", "-", "--"})
_FOOTER_PREFIXES = (
    "TÜİK", "TurkStat", "Kaynak:", "Source:", "Tablo", "Table", "Total numbers", "(1)", "(2)", "- ",
)


def _read_csv_grid(csv_path: str | Path) -> list[list[str]]:
    path = Path(csv_path)
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.reader(fh))


def _is_footer_row(first_cell: str) -> bool:
    txt = first_cell.strip()
    return any(txt.startswith(p) for p in _FOOTER_PREFIXES)


def extract_turkish_bilingual_prefix(label: str) -> str:
    """Extract the Turkish leading phrase from a TÜİK bilingual cell like ``'Tıp Medicine'``."""
    words = label.strip().split()
    if len(words) <= 1:
        return label.strip()
    if label.strip().startswith("Toplam"):
        return "Toplam"
    # In TÜİK bilingual cells, the English translation begins at an uppercase-initial word
    # after index 0 (e.g. 'Matematik mühendisliği Mathematical engineering').
    for idx in range(1, len(words)):
        w = words[idx]
        if w[0].isupper() and not words[idx - 1].endswith(("(", "/")):
            return " ".join(words[:idx])
    return label.strip()


def _parse_float_or_none(raw: str) -> float | None:
    token = raw.strip()
    if token in _SUPPRESSED_TOKENS:
        return None
    try:
        return float(token)
    except ValueError:
        return None


def normalize_bilingual_tr_label(label: str) -> str:
    """Fold bilingual Turkish-first labels consistently for exact or partial program matching.

    TÜİK 58027 tables write labels such as ``"Tıp Medicine"`` or
    ``"Matematik mühendisliği Mathematical engineering"``. We expose lowercase ASCII/Turkish
    folded tokens so callers can match either full bilingual keys or the Turkish prefix.
    """
    return name_key(label)


def parse_tuik_he_program_table(csv_path: str | Path) -> list[dict[str, Any]]:
    """Parse TÜİK 58027 program-level tables (``he_emp_02/04/06/08/09/10``) with merged spacer cols."""
    rows = _read_csv_grid(csv_path)
    year_row_idx = next(
        (i for i, r in enumerate(rows[:6]) if r and "Bölüm" in r[0]),
        None,
    )
    if year_row_idx is None:
        raise ValueError(f"Unrecognized TÜİK HE program table layout in {csv_path}")

    header = rows[year_row_idx]
    year_cols: list[tuple[int, int]] = []
    for col_idx, cell in enumerate(header[1:], start=1):
        txt = cell.strip()
        if txt.isdigit() and 2000 <= int(txt) <= 2050:
            year_cols.append((col_idx, int(txt)))

    records: list[dict[str, Any]] = []
    for raw in rows[year_row_idx + 1:]:
        if not raw:
            continue
        label = raw[0].strip()
        if not label or _is_footer_row(label):
            continue
        tr_prefix = extract_turkish_bilingual_prefix(label)
        by_year: dict[int, float | str | None] = {}
        for col_idx, yr in year_cols:
            cell = raw[col_idx].strip() if col_idx < len(raw) else ""
            if cell in _SUPPRESSED_TOKENS:
                by_year[yr] = None
            else:
                num = _parse_float_or_none(cell)
                by_year[yr] = num if num is not None else cell
        records.append({
            "programme_label": label,
            "programme_tr": tr_prefix,
            "programme_key": normalize_bilingual_tr_label(label),
            "programme_tr_key": normalize_bilingual_tr_label(tr_prefix),
            "is_total": label.startswith("Toplam"),
            "values_by_year": by_year,
        })
    return records


def parse_tuik_he_field_table(csv_path: str | Path) -> list[dict[str, Any]]:
    """Parse TÜİK 58027 field × sex tables (``he_emp_01/03/05/07/11/12``)."""
    rows = _read_csv_grid(csv_path)
    subhdr_idx = next(
        (i for i, r in enumerate(rows[:7]) if any("Toplam Total" in c for c in r)),
        None,
    )
    if subhdr_idx is None or subhdr_idx < 1:
        raise ValueError(f"Unrecognized TÜİK HE field table layout in {csv_path}")

    year_row = rows[subhdr_idx - 1]
    sex_row = rows[subhdr_idx]
    col_specs: list[tuple[int, int, str]] = []
    current_year: int | None = None
    for col_idx in range(1, max(len(year_row), len(sex_row))):
        y_tok = year_row[col_idx].strip() if col_idx < len(year_row) else ""
        if y_tok.isdigit():
            current_year = int(y_tok)
        s_tok = sex_row[col_idx].strip() if col_idx < len(sex_row) else ""
        if current_year is None or not s_tok:
            continue
        sex_norm = "total" if "Toplam" in s_tok else "male" if "Erkek" in s_tok else "female" if "Kadın" in s_tok else s_tok
        col_specs.append((col_idx, current_year, sex_norm))

    out: list[dict[str, Any]] = []
    for raw in rows[subhdr_idx + 1:]:
        if not raw:
            continue
        label = raw[0].strip()
        if not label or _is_footer_row(label):
            continue
        metrics: dict[int, dict[str, float | None]] = {}
        for col_idx, yr, sex in col_specs:
            val = _parse_float_or_none(raw[col_idx]) if col_idx < len(raw) else None
            metrics.setdefault(yr, {})[sex] = val
        out.append({
            "field_label": label,
            "field_key": normalize_bilingual_tr_label(label),
            "is_total": label.startswith("Toplam"),
            "values_by_year_sex": metrics,
        })
    return out


def parse_tuik_youth_satisfaction_series(csv_path: str | Path) -> list[dict[str, Any]]:
    """Parse TÜİK 58017 ``youth_11/14/15/16`` hierarchical sex × age-group tables (2021–2025)."""
    rows = _read_csv_grid(csv_path)
    hdr_idx = next(
        (i for i, r in enumerate(rows[:7]) if r and any(t.isdigit() for t in r[1:])),
        None,
    )
    if hdr_idx is None:
        raise ValueError(f"Unrecognized TÜİK Youth satisfaction layout in {csv_path}")

    years = [int(c.strip()) for c in rows[hdr_idx][1:] if c.strip().isdigit()]
    current_sex = "total"
    current_age = "18+"
    out: list[dict[str, Any]] = []

    for raw in rows[hdr_idx + 1:]:
        if not raw:
            continue
        label = raw[0].strip()
        if not label or _is_footer_row(label):
            continue
        has_numbers = any(idx < len(raw) and raw[idx].strip() != "" for idx in range(1, len(years) + 1))
        if not has_numbers:
            if label.startswith("Toplam"):
                current_sex = "total"
                current_age = "18+"
            elif label.startswith("Erkek"):
                current_sex = "male"
                current_age = "18+"
            elif label.startswith("Kadın"):
                current_sex = "female"
                current_age = "18+"
            else:
                # e.g. "18-24 yaş-age", "25+ yaş-age", "18-29 yaş-age", "30+ yaş-age"
                current_age = label.split()[0]
            continue

        by_year: dict[int, float | None] = {}
        for j, yr in enumerate(years, start=1):
            raw_val = raw[j] if j < len(raw) else ""
            pct_val = _parse_float_or_none(raw_val)
            by_year[yr] = round(pct_val / 100.0, 6) if pct_val is not None else None

        out.append({
            "sex": current_sex,
            "age_band": current_age,
            "level_label": label,
            "level_key": normalize_bilingual_tr_label(label),
            "shares_by_year": by_year,
        })
    return out


def parse_tuik_youth_provincial_2025(csv_path: str | Path) -> list[dict[str, Any]]:
    """Parse TÜİK 58017 Table 03 provincial 15–24 / 15–29 youth population shares (2025 ADNKS)."""
    rows = _read_csv_grid(csv_path)
    hdr_idx = next((i for i, r in enumerate(rows[:6]) if r and "İl-Province" in r[0]), None)
    if hdr_idx is None:
        raise ValueError(f"Unrecognized TÜİK Youth Table 03 layout in {csv_path}")

    out: list[dict[str, Any]] = []
    for raw in rows[hdr_idx + 1:]:
        if not raw:
            continue
        prov = raw[0].strip()
        if not prov or _is_footer_row(prov):
            continue
        tot = _parse_float_or_none(raw[1]) if len(raw) > 1 else None
        y15_24 = _parse_float_or_none(raw[2]) if len(raw) > 2 else None
        s15_24 = _parse_float_or_none(raw[3]) if len(raw) > 3 else None
        y15_29 = _parse_float_or_none(raw[4]) if len(raw) > 4 else None
        s15_29 = _parse_float_or_none(raw[5]) if len(raw) > 5 else None
        if tot is None:
            continue
        out.append({
            "province_name": prov,
            "province_key": name_key(prov),
            "reference_year": 2025,
            "total_population": int(tot),
            "youth_15_24": int(y15_24) if y15_24 is not None else None,
            "youth_15_24_pct": s15_24,
            "youth_15_29": int(y15_29) if y15_29 is not None else None,
            "youth_15_29_pct": s15_29,
        })
    return out


def parse_tuik_youth_migration_reasons(csv_path: str | Path) -> list[dict[str, Any]]:
    """Parse TÜİK 58017 Table 08 youth interprovincial migration counts by reason (2024)."""
    rows = _read_csv_grid(csv_path)
    hdr_idx = next((i for i, r in enumerate(rows[:6]) if r and "Göç etme nedeni" in r[0]), None)
    if hdr_idx is None:
        raise ValueError(f"Unrecognized TÜİK Youth Table 08 layout in {csv_path}")

    out: list[dict[str, Any]] = []
    for raw in rows[hdr_idx + 1:]:
        if not raw:
            continue
        reason = raw[0].strip()
        if not reason or _is_footer_row(reason):
            continue
        nums = [_parse_float_or_none(c) for c in raw[1:]]
        # Keep non-empty numeric cells in order (total, male, female, optionally shares)
        vals = [v for v in nums if v is not None]
        if not vals:
            continue
        out.append({
            "reason_label": reason,
            "reason_key": normalize_bilingual_tr_label(reason),
            "is_total": reason.startswith("Toplam"),
            "numeric_cells": vals,
        })
    return out


def parse_tuik_youth_genai_2025(csv_path: str | Path) -> list[dict[str, Any]]:
    """Parse TÜİK 58017 Table 18 generative AI usage by age band × sex (2025)."""
    rows = _read_csv_grid(csv_path)
    age_row_idx = next((i for i, r in enumerate(rows[:7]) if any("16-24" in c for c in r)), None)
    if age_row_idx is None or age_row_idx + 1 >= len(rows):
        raise ValueError(f"Unrecognized TÜİK Youth Table 18 layout in {csv_path}")

    age_row = rows[age_row_idx]
    sex_row = rows[age_row_idx + 1]
    specs: list[tuple[int, str, str]] = []
    current_band = "total_16_74"
    for col_idx in range(2, max(len(age_row), len(sex_row))):
        a_tok = age_row[col_idx].strip() if col_idx < len(age_row) else ""
        if a_tok:
            current_band = a_tok
        s_tok = sex_row[col_idx].strip() if col_idx < len(sex_row) else ""
        if not s_tok:
            continue
        sex_norm = "total" if "Toplam" in s_tok else "male" if "Erkek" in s_tok else "female" if "Kadın" in s_tok else s_tok
        specs.append((col_idx, current_band, sex_norm))

    out: list[dict[str, Any]] = []
    current_section = "headline"
    for raw in rows[age_row_idx + 2:]:
        if not raw:
            continue
        col0 = raw[0].strip()
        col1 = raw[1].strip() if len(raw) > 1 else ""
        if col0 and _is_footer_row(col0):
            break
        label = col0 or col1
        if not label:
            continue
        has_any = any(idx < len(raw) and raw[idx].strip() != "" for idx, _, _ in specs)
        if not has_any:
            current_section = "use_purpose" if "kullanma amacı" in label else "non_use_reason"
            continue
        rates: dict[str, dict[str, float | None]] = {}
        for col_idx, band, sex in specs:
            val = _parse_float_or_none(raw[col_idx]) if col_idx < len(raw) else None
            rates.setdefault(band, {})[sex] = round(val / 100.0, 6) if val is not None else None
        out.append({
            "section": current_section if col1 else "headline",
            "indicator_label": label,
            "indicator_key": normalize_bilingual_tr_label(extract_turkish_bilingual_prefix(label)),
            "shares_by_age_sex": rates,
        })
    return out
