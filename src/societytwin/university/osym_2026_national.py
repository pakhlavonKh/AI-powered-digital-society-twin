"""Nationwide ÖSYM 2026 Tablo-3 (Ön Lisans) & Tablo-4 (Lisans) importer, TÜİK HE prior linker, and 2025->2026 backtest."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
import sqlite3
import statistics
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scenarios.placement.models import BarajGroup, ProgramOffering, ScoreType
from societytwin.empirical.tuik_xls import (
    normalize_bilingual_tr_label,
    parse_tuik_he_program_table,
)
from societytwin.national.geography import _BY_NAME, name_key
from societytwin.survey.metrics import spearman
from societytwin.university.db import connect, initialize_database
from societytwin.university.national_importer import COMMITTED_REGISTRY, NationalImportError

_CITY_PAREN_RE = re.compile(r"\(([^()]+)\)\s*$")
_SCHOLARSHIP_PCT_RE = re.compile(r"%\s*(\d+)")
_VALID_SCORE_TYPES = {"TYT", "SAY", "EA", "SÖZ", "DİL"}


def _int_or_none(raw: str | None) -> int | None:
    tok = (raw or "").strip()
    if tok in ("", "--", "-"):
        return None
    try:
        return int(tok)
    except ValueError:
        return None


def _float_or_none(raw: str | None) -> float | None:
    tok = (raw or "").strip().replace(",", ".")
    if tok in ("", "--", "-", "Dolmadı"):
        return None
    try:
        return float(tok)
    except ValueError:
        return None


def _infer_province(university_name: str) -> tuple[str | None, str | None]:
    match = _CITY_PAREN_RE.search(university_name or "")
    if not match:
        return None, None
    city = match.group(1).strip()
    prov = _BY_NAME.get(name_key(city))
    if prov is not None:
        return prov.code, prov.name
    return None, city


def _infer_uni_type(raw: str | None) -> str:
    txt = (raw or "").strip().upper()
    if txt == "DEVLET":
        return "state"
    if txt == "VAKIF":
        return "foundation"
    if txt == "KKTC":
        return "kktc"
    return "other"


def _infer_baraj_group(program_name: str, score_type: str) -> BarajGroup | None:
    low = name_key(program_name)
    if "tip" in low and score_type == "SAY" and "hayvan" not in low:
        return "medicine"
    if "dishekimligi" in low and score_type == "SAY":
        return "dentistry"
    if "eczacilik" in low:
        return "pharmacy"
    if "hukuk" in low and score_type == "EA":
        return "law"
    if "mimarlik" in low and score_type == "SAY":
        return "architecture"
    if "muhendislig" in low or "muhendislik" in low:
        return "engineering"
    if "ogretmenlig" in low or "rehberlikvepsikolojikdanismanlik" in low:
        return "teaching"
    return None


def _strip_program_modifiers(program_name: str) -> str:
    # Strip trailing parentheticals like "(İngilizce)", "(%50 İndirimli)", "(Burslu)", "(M.T.O.K.)"
    base = re.sub(r"\s*\([^)]*\)", "", program_name or "").strip()
    return base


def _load_he_employment_lookup(he_dir: Path | None) -> dict[tuple[str, str], dict[str, Any]]:
    """Index 2025 TÜİK 58027 Lisans/Ön Lisans employment, job search, and earnings tier by normalized key."""
    if he_dir is None or not he_dir.is_dir():
        return {}
    specs = [
        ("bachelor", "tuik_2025_he_emp_02_lisans_bolum_istihdam.csv", "emp_rate_pct_2025"),
        ("associate", "tuik_2025_he_emp_04_onlisans_bolum_istihdam.csv", "emp_rate_pct_2025"),
        ("bachelor", "tuik_2025_he_emp_06_lisans_bolum_is_bulma_suresi.csv", "job_search_months_2025"),
        ("associate", "tuik_2025_he_emp_08_onlisans_bolum_is_bulma_suresi.csv", "job_search_months_2025"),
        ("bachelor", "tuik_2025_he_emp_09_lisans_bolum_kazanc_gruplari.csv", "earnings_group_2025"),
        ("associate", "tuik_2025_he_emp_10_onlisans_bolum_kazanc_gruplari.csv", "earnings_group_2025"),
    ]
    lookup: dict[tuple[str, str], dict[str, Any]] = {}
    for level, fname, metric_key in specs:
        fpath = he_dir / fname
        if not fpath.is_file():
            continue
        for rec in parse_tuik_he_program_table(fpath):
            if rec["is_total"]:
                continue
            val = rec["values_by_year"].get(2025)
            if val is None:
                continue
            entry = lookup.setdefault((level, rec["programme_tr_key"]), {"tuik_programme_tr": rec["programme_tr"]})
            entry[metric_key] = val
    return lookup


def parse_osym_2026_csv(
    csv_path: str | Path,
    *,
    degree_level: str,
    he_employment_lookup: dict[tuple[str, str], dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Parse ``osym_2026_tablo3_onlisans.csv`` or ``osym_2026_tablo4_lisans.csv`` cleanly."""
    path = Path(csv_path)
    out: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            code = (row.get("program_kodu") or "").strip()
            if not code:
                continue
            uni_name = (row.get("universite_adi") or "").strip()
            prog_name = (row.get("program_adi") or "").strip()
            score_type = (row.get("puan_turu") or "").strip().upper()
            if score_type not in _VALID_SCORE_TYPES:
                score_type = "TYT" if degree_level == "associate" else "SAY"

            prov_code, city_name = _infer_province(uni_name)
            genel_q = _int_or_none(row.get("genel_kontenjan")) or 0
            genel_p = _int_or_none(row.get("genel_yerlesen")) or 0
            genel_lo = _float_or_none(row.get("genel_en_kucuk_puan"))
            genel_hi = _float_or_none(row.get("genel_en_buyuk_puan"))

            special_tracks = {
                "okul_birincisi": {
                    "quota": _int_or_none(row.get("okul_birincisi_kontenjan")) or 0,
                    "placed": _int_or_none(row.get("okul_birincisi_yerlesen")) or 0,
                    "min_score": _float_or_none(row.get("okul_birincisi_en_kucuk_puan")),
                },
                "women_34_plus": {
                    "quota": _int_or_none(row.get("kadin_34_ustu_kontenjan")) or 0,
                    "placed": _int_or_none(row.get("kadin_34_ustu_yerlesen")) or 0,
                    "min_score": _float_or_none(row.get("kadin_34_ustu_en_kucuk_puan")),
                },
                "sehit_gazi": {
                    "quota": _int_or_none(row.get("sehit_gazi_kontenjan")) or 0,
                    "placed": _int_or_none(row.get("sehit_gazi_yerlesen")) or 0,
                    "min_score": _float_or_none(row.get("sehit_gazi_en_kucuk_puan")),
                },
            }

            schol_pct = 0.0
            if "Burslu" in prog_name:
                schol_pct = 100.0
            elif "İndirimli" in prog_name:
                m = _SCHOLARSHIP_PCT_RE.search(prog_name)
                if m:
                    schol_pct = float(m.group(1))

            clean_key = normalize_bilingual_tr_label(_strip_program_modifiers(prog_name))
            he_prior = (he_employment_lookup or {}).get((degree_level, clean_key))

            out.append({
                "program_code": code,
                "university_type_raw": (row.get("universite_turu") or "").strip(),
                "university_type": _infer_uni_type(row.get("universite_turu")),
                "university_name": uni_name,
                "faculty": (row.get("fakulte_yuksekokul_adi") or "").strip(),
                "program_name": prog_name,
                "degree_level": degree_level,
                "score_type": score_type,
                "province_code": prov_code,
                "city_name": city_name,
                "scholarship_pct": schol_pct,
                "genel_quota": genel_q,
                "genel_placed": genel_p,
                "genel_min_score": genel_lo,
                "genel_max_score": genel_hi,
                "special_tracks": special_tracks,
                "tuik_he_prior": he_prior,
            })
    return out


def build_osym_2026_program_offerings(
    *,
    tablo3_csv: str | Path | None = None,
    tablo4_csv: str | Path | None = None,
    tuik_he_dir: str | Path | None = None,
    province_codes: set[str] | None = None,
) -> list[ProgramOffering]:
    """Convert ÖSYM 2026 Tablo-3/4 rows into ``ProgramOffering`` objects for placement runs."""
    he_lookup = _load_he_employment_lookup(Path(tuik_he_dir) if tuik_he_dir else None)
    parsed: list[dict[str, Any]] = []
    if tablo3_csv is not None:
        parsed.extend(parse_osym_2026_csv(tablo3_csv, degree_level="associate", he_employment_lookup=he_lookup))
    if tablo4_csv is not None:
        parsed.extend(parse_osym_2026_csv(tablo4_csv, degree_level="bachelor", he_employment_lookup=he_lookup))

    offerings: list[ProgramOffering] = []
    for r in parsed:
        if province_codes is not None and r["province_code"] not in province_codes:
            continue
        special_quotas = {
            k: int(v["quota"])
            for k, v in r["special_tracks"].items()
            if int(v["quota"]) > 0
        }
        uni_id = f"uni_{hashlib.sha256(r['university_name'].encode('utf-8')).hexdigest()[:10]}"
        offerings.append(
            ProgramOffering(
                program_id=r["program_code"],
                university_id=uni_id,
                university_name=r["university_name"],
                university_type=r["university_type"],
                province_code=r["province_code"],
                department_name=r["program_name"],
                degree_level=r["degree_level"],
                score_type=r["score_type"],
                baraj_group=_infer_baraj_group(r["program_name"], r["score_type"]),
                capacity=int(r["genel_quota"]),
                special_quotas=special_quotas,
                min_score=r["genel_min_score"],
                scholarship_pct=float(r["scholarship_pct"]),
            )
        )
    return offerings


def import_osym_2026_to_sqlite(
    *,
    tablo3_csv: str | Path,
    tablo4_csv: str | Path,
    database_path: str | Path,
    tuik_he_dir: str | Path | None = None,
    seed_from: str | Path | None = None,
) -> dict[str, Any]:
    """Import nationwide 2026 ÖSYM Tablo-3 & Tablo-4 into a git-ignored local SQLite registry."""
    db_path = Path(database_path)
    if db_path.resolve() == COMMITTED_REGISTRY.resolve():
        raise NationalImportError(f"Refusing to write 2026 national ÖSYM data into committed registry {COMMITTED_REGISTRY}.")

    t3_path, t4_path = Path(tablo3_csv), Path(tablo4_csv)
    he_lookup = _load_he_employment_lookup(Path(tuik_he_dir) if tuik_he_dir else None)
    rows_t3 = parse_osym_2026_csv(t3_path, degree_level="associate", he_employment_lookup=he_lookup)
    rows_t4 = parse_osym_2026_csv(t4_path, degree_level="bachelor", he_employment_lookup=he_lookup)
    all_rows = rows_t3 + rows_t4

    digest = hashlib.sha256(b"||".join((t3_path.read_bytes(), t4_path.read_bytes()))).hexdigest()
    snapshot_id = f"sha256:{digest}"
    if seed_from is not None and not db_path.exists():
        seed_p = Path(seed_from)
        if seed_p.is_file():
            db_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(seed_p, db_path)

    initialize_database(db_path)
    conn = connect(db_path)
    try:
        existing = conn.execute(
            "SELECT snapshot_id FROM source_snapshots WHERE snapshot_id = ?",
            (snapshot_id,),
        ).fetchone()
        if existing:
            return {
                "snapshot_id": snapshot_id,
                "reused_snapshot": True,
                "database": str(db_path),
                "tablo3_associate_rows": len(rows_t3),
                "tablo4_bachelor_rows": len(rows_t4),
                "total_programs": len(all_rows),
            }

        conn.execute("BEGIN IMMEDIATE")
        notes = json.dumps({
            "admission_year": 2026,
            "tables": ["osym_2026_tablo3_onlisans.csv", "osym_2026_tablo4_lisans.csv"],
            "he_prior_linked_programs": sum(1 for r in all_rows if r["tuik_he_prior"]),
        }, ensure_ascii=False)
        conn.execute(
            """
            INSERT INTO source_snapshots (
                snapshot_id, source_filename, file_sha256, imported_at, importer_version,
                source_description, source_reference, retrieved_at, verification_status, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                snapshot_id,
                "osym_2026_tablo3_onlisans.csv + osym_2026_tablo4_lisans.csv",
                digest,
                datetime.now(timezone.utc).isoformat(),
                "osym-2026-national-v1",
                f"Official ÖSYM 2026 YKS Tablo-3 ({len(rows_t3)}) + Tablo-4 ({len(rows_t4)}) national outcomes.",
                "https://www.osym.gov.tr/2026-yks-yerlestirme-sonuclarina-iliskin-sayisal-bilgiler",
                "2026-12-04",
                "unverified",
                notes,
            ),
        )
        uni_ids: dict[str, int] = {}
        for idx, rec in enumerate(all_rows, start=1):
            uname = rec["university_name"]
            ukey = name_key(uname)
            if ukey not in uni_ids:
                prefix = rec["program_code"][:4] if rec["program_code"][:4].isdigit() else None
                cur = conn.execute(
                    """
                    INSERT INTO universities (
                        snapshot_id, university_key, name_original, name_normalized,
                        official_university_code, university_type, city
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot_id,
                        ukey,
                        uname,
                        ukey,
                        prefix,
                        rec["university_type_raw"] or None,
                        rec["city_name"],
                    ),
                )
                uni_ids[ukey] = int(cur.lastrowid)
            uid = uni_ids[ukey]
            deg = "OnLisans" if rec["degree_level"] == "associate" else "Lisans"
            cur_p = conn.execute(
                """
                INSERT INTO programs (
                    snapshot_id, university_id, program_code, name_original, faculty,
                    degree_level, score_type, scholarship_original, teaching_language,
                    source_sheet, source_row
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id,
                    uid,
                    rec["program_code"],
                    rec["program_name"],
                    rec["faculty"],
                    deg,
                    rec["score_type"],
                    f"%{int(rec['scholarship_pct'])}" if rec["scholarship_pct"] else None,
                    "İngilizce" if "İngilizce" in rec["program_name"] else None,
                    rec["degree_level"],
                    idx,
                ),
            )
            pid = int(cur_p.lastrowid)
            conn.execute(
                """
                INSERT INTO annual_admissions (
                    program_id, snapshot_id, admission_year, quota, placed_students,
                    success_rank, source_sheet, source_row
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (pid, snapshot_id, 2026, rec["genel_quota"], rec["genel_placed"], None, rec["degree_level"], idx),
            )
        conn.commit()
    finally:
        conn.close()

    return {
        "snapshot_id": snapshot_id,
        "reused_snapshot": False,
        "database": str(db_path),
        "tablo3_associate_rows": len(rows_t3),
        "tablo4_bachelor_rows": len(rows_t4),
        "total_programs": len(all_rows),
        "universities": len(uni_ids),
        "he_employment_linked_programs": sum(1 for r in all_rows if r["tuik_he_prior"]),
        "degree_counts": dict(Counter(r["degree_level"] for r in all_rows)),
        "special_quota_program_counts": {
            track: sum(1 for r in all_rows if r["special_tracks"][track]["quota"] > 0)
            for track in ("okul_birincisi", "women_34_plus", "sehit_gazi")
        },
    }


def backtest_2025_to_2026_placement(
    *,
    tablo3_2026_csv: str | Path | None = None,
    tablo4_2026_csv: str | Path | None = None,
    prior_sqlite_path: str | Path = COMMITTED_REGISTRY,
    prior_year: int = 2025,
) -> dict[str, Any]:
    """Out-of-time 2025 -> 2026 comparison on matched ÖSYM program codes (persistence baseline)."""
    rows_2026: list[dict[str, Any]] = []
    if tablo3_2026_csv:
        rows_2026.extend(parse_osym_2026_csv(tablo3_2026_csv, degree_level="associate"))
    if tablo4_2026_csv:
        rows_2026.extend(parse_osym_2026_csv(tablo4_2026_csv, degree_level="bachelor"))
    by_code_2026 = {r["program_code"]: r for r in rows_2026}

    conn = sqlite3.connect(str(prior_sqlite_path))
    conn.row_factory = sqlite3.Row
    try:
        prior_rows = conn.execute(
            """
            SELECT p.program_code, a.quota, a.placed_students
            FROM annual_admissions a
            JOIN programs p ON p.program_id = a.program_id
            WHERE a.admission_year = ? AND a.quota IS NOT NULL AND a.placed_students IS NOT NULL
            """,
            (prior_year,),
        ).fetchall()
    finally:
        conn.close()

    prior_by_code = {str(r["program_code"]): (int(r["quota"]), int(r["placed_students"])) for r in prior_rows}
    matched_codes = sorted(set(prior_by_code) & set(by_code_2026))
    if not matched_codes:
        return {"matched_programs": 0, "prior_year": prior_year, "target_year": 2026}

    fill_errs: list[float] = []
    quota_errs: list[float] = []
    pred_fill_rates: list[float] = []
    obs_fill_rates: list[float] = []
    for code in matched_codes:
        q_prev, p_prev = prior_by_code[code]
        r_26 = by_code_2026[code]
        q_26, p_26 = int(r_26["genel_quota"]), int(r_26["genel_placed"])
        if q_prev <= 0 or q_26 <= 0:
            continue
        f_prev = p_prev / float(q_prev)
        f_26 = p_26 / float(q_26)
        pred_fill_rates.append(f_prev)
        obs_fill_rates.append(f_26)
        fill_errs.append(abs(f_26 - f_prev))
        quota_errs.append(abs(q_26 - q_prev))

    sp_r = spearman(pred_fill_rates, obs_fill_rates) if len(fill_errs) >= 3 else None
    return {
        "prior_year": prior_year,
        "target_year": 2026,
        "matched_programs": len(fill_errs),
        "fill_rate_mae": round(statistics.fmean(fill_errs), 4) if fill_errs else None,
        "quota_change_mae": round(statistics.fmean(quota_errs), 4) if quota_errs else None,
        "fill_rate_spearman_r": round(sp_r, 4) if sp_r is not None else None,
    }
