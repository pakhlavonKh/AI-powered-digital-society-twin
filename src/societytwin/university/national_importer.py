"""Validate and import the nationwide ÖSYM 2025 YKS Table 4 CSVs into a LOCAL university SQLite registry.

The national CSVs (``data/processed/osym_national_2025/``) are prepared from ÖSYM's published Table 4 workbook.
ÖSYM reuse permission has not been confirmed, so:

* the CSVs and every database this importer writes stay out of git (both default paths are git-ignored);
* the importer refuses to write into the committed registry ``data/processed/university/university.sqlite3``;
* the snapshot is recorded as ``unverified`` (the files are ``parsed_reconciled`` against the workbook, which is not
  the team's manual verification) and its notes carry the permission status and the official source.

By default the local database starts as a byte copy of the committed registry, so the existing snapshots (Ankara
2019-2026 and the original workbook) stay available next to the national one. Point the API at it with
``SOCIETYTWIN_UNIVERSITY_DB``.

Run with ``python -m societytwin.university.national_importer --help``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import re
import shutil
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .db import connect, initialize_database
from .importer import _json

PARSER_VERSION = "osym-national-t4-csv-v1"
SOURCE_ID = "SRC-OSYM-T4-2025-NATIONAL"
SOURCE_URL = "https://www.osym.gov.tr/2025yks-yerlestirme-sonuclarina-iliskin-sayisal-bilgiler"
SOURCE_WORKBOOK = "tablo4_ykd25082025.xlsx"
REUSE_PERMISSION = "pending: ÖSYM reuse permission not confirmed; local use only, do not commit or publish"

DEFAULT_DIR = Path("data/processed/osym_national_2025")
DEFAULT_PROGRAMS_CSV = DEFAULT_DIR / "osym_national_programs_2025.csv"
DEFAULT_TRACKS_CSV = DEFAULT_DIR / "osym_national_admissions_tracks_2025.csv"
DEFAULT_DATABASE = DEFAULT_DIR / "university_registry.sqlite3"
DEFAULT_REPORT = DEFAULT_DIR / "registry-import-report.json"
COMMITTED_REGISTRY = Path("data/processed/university/university.sqlite3")

PROGRAM_COLUMNS = (
    "admission_year", "program_code", "university_name_official", "university_type", "faculty_official",
    "program_name_official", "degree_level", "score_type", "hq_city", "teaching_language_explicit",
    "scholarship_tier", "source_row", "source_id",
)
TRACK_COLUMNS = (
    "admission_year", "program_code", "quota_track", "quota", "placed", "min_score", "max_score",
    "score_missingness_class", "source_id",
)
SCORE_TYPES = ("SAY", "EA", "SÖZ", "DİL")
QUOTA_TRACKS = ("genel", "okul_birincisi", "kadin_34_plus", "depremzede", "sehit_gazi_yakini")
UNIVERSITY_TYPES = {
    "DEVLET": "Devlet", "VAKIF": "Vakıf", "KKTC": "KKTC",
    "YURTDISI KAMU": "Yurtdışı Kamu", "YURTDISI VAKIF": "Yurtdışı Vakıf",
}
SCHOLARSHIP_TIERS = re.compile(r"^(Devlet \(Katkı Payı Rejimi\)|Burslu|Ücretli|%(25|50|75) İndirimli)$")
# Plausible bounds for a published placement score. Top programs publish maxima above 560, so the upper
# bound matches the placement model's ProgramOffering.min_score limit (600); outside these is a parsing error.
SCORE_BOUNDS = (100.0, 600.0)
_PROGRAM_CODE = re.compile(r"^\d{9}$")
_TR_LOWER = str.maketrans({"İ": "i", "I": "ı"})


class NationalImportError(ValueError):
    """The national CSVs failed a blocking validation check; nothing was written."""


@dataclass
class _Validation:
    errors: list[str] = field(default_factory=list)
    warnings: Counter = field(default_factory=Counter)
    checks: dict = field(default_factory=dict)

    def error(self, message: str) -> None:
        if len(self.errors) < 50:
            self.errors.append(message)
        self.checks["error_count"] = self.checks.get("error_count", 0) + 1


def _read(path: Path, required: tuple[str, ...]) -> tuple[bytes, list[tuple[int, dict[str, str]]]]:
    raw = path.read_bytes()
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    missing = [c for c in required if c not in (reader.fieldnames or [])]
    if missing:
        raise NationalImportError(f"{path.name} is missing required columns: {', '.join(missing)}")
    return raw, [(idx, {k: (v or "").strip() for k, v in row.items()}) for idx, row in enumerate(reader, start=2)]


def _blank(value: str) -> bool:
    return value == "" or value == "--"


def _int(value: str) -> int | None:
    if _blank(value):
        return None
    if not re.fullmatch(r"\d+", value):
        raise ValueError(value)
    return int(value)


def _score(value: str) -> float | None:
    if _blank(value):
        return None
    return float(value)


def _city_title(city: str) -> str | None:
    if not city:
        return None
    words = []
    for word in city.split():
        low = word.translate(_TR_LOWER).lower()
        words.append(low[:1].replace("i", "İ").upper() + low[1:])
    return " ".join(words)


def validate_national_csvs(
    program_rows: list[tuple[int, dict[str, str]]],
    track_rows: list[tuple[int, dict[str, str]]],
    *,
    admission_year: int = 2025,
) -> tuple[_Validation, dict[str, dict], dict[str, dict[str, dict]]]:
    """Check names, codes, score types, quotas, scholarship tiers and scores. Returns findings and indexed rows."""
    v = _Validation()
    programs: dict[str, dict] = {}
    prefix_by_university: dict[str, set[str]] = defaultdict(set)
    universities_by_prefix: dict[str, set[str]] = defaultdict(set)
    type_by_university: dict[str, set[str]] = defaultdict(set)

    for row_num, rec in program_rows:
        code = rec["program_code"]
        where = f"programs row {row_num} ({code or 'no code'})"
        if not _PROGRAM_CODE.fullmatch(code):
            v.error(f"{where}: program code must be 9 digits")
            continue
        if code in programs:
            v.error(f"{where}: duplicate program code")
            continue
        if rec["admission_year"] != str(admission_year):
            v.error(f"{where}: admission year {rec['admission_year']!r}, expected {admission_year}")
        if not rec["university_name_official"]:
            v.error(f"{where}: university name is blank")
        if not rec["program_name_official"]:
            v.error(f"{where}: program name is blank")
        if rec["score_type"] not in SCORE_TYPES:
            v.error(f"{where}: unknown score type {rec['score_type']!r}")
        if rec["university_type"] not in UNIVERSITY_TYPES:
            v.error(f"{where}: unknown university type {rec['university_type']!r}")
        tier = rec["scholarship_tier"]
        if tier and not SCHOLARSHIP_TIERS.fullmatch(tier):
            v.error(f"{where}: unknown scholarship tier {tier!r}")
        if not tier:
            v.warnings["scholarship_tier_not_published"] += 1
        if rec["source_id"] != SOURCE_ID:
            v.error(f"{where}: source id {rec['source_id']!r}, expected {SOURCE_ID}")
        try:
            if _int(rec["source_row"]) is None:
                raise ValueError
        except ValueError:
            v.error(f"{where}: source row must be a positive integer")
        programs[code] = {"row": row_num, **rec}
        name = rec["university_name_official"]
        prefix_by_university[name].add(code[:4])
        universities_by_prefix[code[:4]].add(name)
        type_by_university[name].add(rec["university_type"])

    for name, prefixes in prefix_by_university.items():
        if len(prefixes) > 1:
            v.error(f"university {name!r} spans several institution code prefixes {sorted(prefixes)}")
    for prefix, names in universities_by_prefix.items():
        if len(names) > 1:
            v.error(f"institution code prefix {prefix} is shared by {sorted(names)}")
    for name, types in type_by_university.items():
        if len(types) > 1:
            v.error(f"university {name!r} has conflicting types {sorted(types)}")

    tracks: dict[str, dict[str, dict]] = defaultdict(dict)
    scores_by_type: dict[str, list[float]] = defaultdict(list)
    score_checks = Counter()
    for row_num, rec in track_rows:
        code, track = rec["program_code"], rec["quota_track"]
        where = f"tracks row {row_num} ({code}/{track})"
        if code not in programs:
            v.error(f"{where}: program code not in the programs file")
            continue
        if track not in QUOTA_TRACKS:
            v.error(f"{where}: unknown quota track")
            continue
        if track in tracks[code]:
            v.error(f"{where}: duplicate quota track")
            continue
        if rec["admission_year"] != str(admission_year):
            v.error(f"{where}: admission year {rec['admission_year']!r}, expected {admission_year}")
        try:
            quota, placed = _int(rec["quota"]), _int(rec["placed"])
        except ValueError as exc:
            v.error(f"{where}: quota/placed must be nonnegative integers (got {exc})")
            continue
        if quota is None or placed is None:
            v.error(f"{where}: quota and placed are required")
            continue
        try:
            lo, hi = _score(rec["min_score"]), _score(rec["max_score"])
        except ValueError:
            v.error(f"{where}: scores must be numbers")
            continue
        if (lo is None) != (hi is None):
            v.error(f"{where}: only one of min/max score is present")
        if lo is not None and hi is not None:
            score_checks["min_le_max_checked"] += 1
            if lo > hi:
                v.error(f"{where}: min score {lo} exceeds max score {hi}")
            if not (SCORE_BOUNDS[0] <= lo <= SCORE_BOUNDS[1] and SCORE_BOUNDS[0] <= hi <= SCORE_BOUNDS[1]):
                v.error(f"{where}: score outside the plausible placement-score range {SCORE_BOUNDS}")
            if placed == 0:
                v.error(f"{where}: scores published for a track with nobody placed")
            if track == "genel":
                scores_by_type[programs[code]["score_type"]].append(lo)
        elif placed > 0:
            # Table 4 leaves scores blank for some placed tracks; keep them as missing, never invent a value.
            score_checks["placed_without_scores"] += 1
        missing_class = rec["score_missingness_class"]
        expected_class = "complete" if lo is not None else ("genuinely_absent_zero_placed" if placed == 0 else None)
        if expected_class and missing_class != expected_class:
            v.error(f"{where}: missingness class {missing_class!r} does not match the published values")
        if placed > quota:
            score_checks[f"placed_above_quota:{track}"] += 1
        tracks[code][track] = {"row": row_num, "quota": quota, "placed": placed, "min_score": lo, "max_score": hi}

    without_genel = [c for c in programs if "genel" not in tracks.get(c, {})]
    if without_genel:
        v.error(f"{len(without_genel)} program(s) have no general (genel) quota track, e.g. {without_genel[:5]}")

    v.checks.update({
        "program_rows": len(program_rows),
        "unique_program_codes": len(programs),
        "track_rows": len(track_rows),
        "universities": len(prefix_by_university),
        "universities_by_type": dict(Counter(next(iter(t)) for t in type_by_university.values())),
        "programs_by_score_type": dict(Counter(p["score_type"] for p in programs.values())),
        "programs_by_scholarship_tier": dict(Counter(p["scholarship_tier"] or "(not published)" for p in programs.values())),
        "tracks_by_quota_track": dict(Counter(t for per in tracks.values() for t in per)),
        "general_quota_total": sum(per["genel"]["quota"] for per in tracks.values() if "genel" in per),
        "general_placed_total": sum(per["genel"]["placed"] for per in tracks.values() if "genel" in per),
        "score_checks": dict(score_checks),
        "general_min_score_by_score_type": {
            st: {"programs_with_score": len(vals), "lowest": min(vals), "median": round(statistics.median(vals), 5), "highest": max(vals)}
            for st, vals in sorted(scores_by_type.items())
        },
    })
    return v, programs, tracks


def _seed_database(database: Path, seed_from: Path | None) -> bool:
    """Start a new local database as a copy of the committed registry. Never overwrites an existing file."""
    if database.exists() or seed_from is None:
        return False
    if not seed_from.is_file():
        raise NationalImportError(f"Seed registry {seed_from} does not exist (pass --no-seed to start empty).")
    database.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(seed_from, database)
    return True


def import_national_osym_csvs(
    *,
    programs_csv: str | Path = DEFAULT_PROGRAMS_CSV,
    tracks_csv: str | Path = DEFAULT_TRACKS_CSV,
    database_path: str | Path = DEFAULT_DATABASE,
    seed_from: str | Path | None = COMMITTED_REGISTRY,
    admission_year: int = 2025,
) -> dict:
    """Validate the national CSVs and import them as one snapshot. Blocking findings raise; nothing is written then."""
    p_path, t_path, database = Path(programs_csv), Path(tracks_csv), Path(database_path)
    if database.resolve() == COMMITTED_REGISTRY.resolve():
        raise NationalImportError(
            f"Refusing to write the national data into the committed registry {COMMITTED_REGISTRY}: "
            "ÖSYM reuse permission is pending, so it must stay in a git-ignored local database."
        )
    p_raw, p_rows = _read(p_path, PROGRAM_COLUMNS)
    t_raw, t_rows = _read(t_path, TRACK_COLUMNS)
    validation, programs, tracks = validate_national_csvs(p_rows, t_rows, admission_year=admission_year)
    report: dict = {
        "parser_version": PARSER_VERSION,
        "source": {"source_id": SOURCE_ID, "url": SOURCE_URL, "workbook": SOURCE_WORKBOOK, "reuse_permission": REUSE_PERMISSION},
        "inputs": {
            p_path.name: hashlib.sha256(p_raw).hexdigest(),
            t_path.name: hashlib.sha256(t_raw).hexdigest(),
        },
        "validation": {**validation.checks, "errors": validation.errors, "warnings": dict(validation.warnings)},
    }
    if validation.errors:
        raise NationalImportError(
            f"{validation.checks.get('error_count', len(validation.errors))} blocking validation error(s); first: {validation.errors[0]}"
        )

    digest = hashlib.sha256(b"||".join((p_raw, t_raw))).hexdigest()
    snapshot_id = f"sha256:{digest}"
    seeded = _seed_database(database, Path(seed_from) if seed_from is not None else None)
    initialize_database(database)
    conn = connect(database)
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute("SELECT snapshot_id, importer_version FROM source_snapshots WHERE file_sha256=?", (digest,)).fetchone()
        if existing:
            if existing["importer_version"] != PARSER_VERSION:
                raise NationalImportError(
                    f"Snapshot {existing['snapshot_id']} was imported by {existing['importer_version']}; re-importing with "
                    f"{PARSER_VERSION} needs an explicit migration."
                )
            conn.commit()
            return {**report, "snapshot_id": existing["snapshot_id"], "database": str(database), "seeded_from_committed_registry": seeded,
                    "reused_snapshot": True, "counts": _counts(conn, existing["snapshot_id"])}

        notes = {
            "data_kind": "official",
            "official_source_id": SOURCE_ID,
            "official_workbook": SOURCE_WORKBOOK,
            "reuse_permission": REUSE_PERMISSION,
            "preparation_status": "parsed_reconciled (machine reconciliation against the workbook, not manual verification)",
            "admission_year": admission_year,
            "stored_quota_track": "genel only (one admission row per program and year in schema v1)",
            "not_stored_in_schema_v1": "min/max placement scores and the special quota tracks (validated, reported in the import report)",
            "success_rank": "not published in Table 4; left NULL",
            "inputs": report["inputs"],
        }
        conn.execute(
            """
            INSERT INTO source_snapshots (snapshot_id, source_filename, file_sha256, imported_at, importer_version,
                source_description, source_reference, retrieved_at, verification_status, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                snapshot_id, f"{SOURCE_WORKBOOK} (ÖSYM 2025 YKS Table 4, national CSVs)", digest,
                datetime.now(timezone.utc).isoformat(), PARSER_VERSION,
                f"Official ÖSYM {admission_year} YKS Table 4: every undergraduate program placing students nationwide "
                f"({len(programs):,} programs). Local import; reuse permission pending.",
                SOURCE_URL, None, "unverified", _json(notes),
            ),
        )

        def issue(code: str, message: str, *, program_id: int, sheet: str, row: int, column: str, raw: object, severity: str = "warning") -> None:
            conn.execute(
                """
                INSERT INTO data_quality_issues (snapshot_id, issue_key, severity, issue_code, message, source_sheet,
                    source_row, source_column, raw_value, program_id, related_year)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (snapshot_id, _json([sheet, row, column, code, admission_year]), severity, code, message, sheet, row, column,
                 _json(raw), program_id, admission_year),
            )

        university_ids: dict[str, int] = {}
        program_ids: dict[str, int] = {}
        counts = Counter()
        for code in sorted(programs):
            rec = programs[code]
            name = rec["university_name_official"]
            if name not in university_ids:
                university_ids[name] = conn.execute(
                    """
                    INSERT INTO universities (snapshot_id, university_key, name_original, name_normalized,
                        official_university_code, university_type, city)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (snapshot_id, "name-sha256:" + hashlib.sha256(name.encode("utf-8")).hexdigest(), name, name,
                     code[:4], UNIVERSITY_TYPES[rec["university_type"]], _city_title(rec["hq_city"])),
                ).lastrowid
            pid = conn.execute(
                """
                INSERT INTO programs (snapshot_id, university_id, program_code, name_original, faculty, degree_level,
                    score_type, scholarship_original, teaching_language, source_sheet, source_row)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (snapshot_id, university_ids[name], code, rec["program_name_official"], rec["faculty_official"] or None,
                 rec["degree_level"] or None, rec["score_type"], rec["scholarship_tier"] or None,
                 rec["teaching_language_explicit"] or None, p_path.name, rec["row"]),
            ).lastrowid
            program_ids[code] = pid
            if not rec["scholarship_tier"]:
                issue("scholarship_tier_not_published", "Table 4 publishes no scholarship tier for this program; left missing.",
                      program_id=pid, sheet=p_path.name, row=rec["row"], column="scholarship_tier", raw="", severity="info")
                counts["issues"] += 1
            genel = tracks[code]["genel"]
            conn.execute(
                """
                INSERT INTO annual_admissions (program_id, snapshot_id, admission_year, quota, placed_students, success_rank,
                    source_sheet, source_row)
                VALUES (?, ?, ?, ?, ?, NULL, ?, ?)
                """,
                (pid, snapshot_id, admission_year, genel["quota"], genel["placed"], t_path.name, genel["row"]),
            )
            counts["annual_admissions"] += 1
            if genel["placed"] > genel["quota"]:
                issue("placed_above_quota",
                      f"Placed count ({genel['placed']}) exceeds the general quota ({genel['quota']}) as published; preserved unchanged.",
                      program_id=pid, sheet=t_path.name, row=genel["row"], column="placed", raw=genel["placed"])
                counts["issues"] += 1

        ic = [row[0] for row in conn.execute("PRAGMA integrity_check")]
        fk = [tuple(row) for row in conn.execute("PRAGMA foreign_key_check")]
        if ic != ["ok"] or fk:
            raise NationalImportError(f"Integrity checks failed: ic={ic}, fk={fk}")
        conn.commit()
        return {
            **report, "snapshot_id": snapshot_id, "database": str(database), "seeded_from_committed_registry": seeded,
            "reused_snapshot": False,
            "counts": {"universities": len(university_ids), "programs": len(program_ids),
                       "annual_admissions": counts["annual_admissions"], "annual_tuition": 0, "data_quality_issues": counts["issues"]},
            "integrity_check": ic, "foreign_key_check": fk,
        }
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def _counts(conn, snapshot_id: str) -> dict:
    return {
        tbl: conn.execute(f"SELECT count(*) FROM {tbl} WHERE snapshot_id=?", (snapshot_id,)).fetchone()[0]
        for tbl in ("universities", "programs", "annual_admissions", "annual_tuition", "data_quality_issues")
    }


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--programs-csv", type=Path, default=DEFAULT_PROGRAMS_CSV)
    parser.add_argument("--tracks-csv", type=Path, default=DEFAULT_TRACKS_CSV)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE,
                        help="Local, git-ignored registry to write (default: %(default)s).")
    parser.add_argument("--seed-from", type=Path, default=COMMITTED_REGISTRY,
                        help="Registry copied into a new --database first, keeping its snapshots (default: %(default)s).")
    parser.add_argument("--no-seed", action="store_true", help="Start the local database empty instead.")
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args(argv)
    try:
        report = import_national_osym_csvs(
            programs_csv=args.programs_csv, tracks_csv=args.tracks_csv, database_path=args.database,
            seed_from=None if args.no_seed else args.seed_from,
        )
    except NationalImportError as exc:
        raise SystemExit(f"National import refused: {exc}") from exc
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(_json(report) + "\n", encoding="utf-8")
    print(_json({k: report[k] for k in ("snapshot_id", "database", "reused_snapshot", "counts")}))
    print(f"Full validation report: {args.report}")


if __name__ == "__main__":
    main()
