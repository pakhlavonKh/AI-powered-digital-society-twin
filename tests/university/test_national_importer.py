"""National ÖSYM Table 4 importer, registry catalogue endpoint and snapshot-backed placement runs.

Every record here is artificial: the real national CSVs are git-ignored (ÖSYM reuse permission pending) and are never
read by tests.
"""

from __future__ import annotations

import csv
import json
import subprocess
from pathlib import Path

import pytest

from societytwin.university.db import connect, initialize_database
from societytwin.university.national_importer import (
    COMMITTED_REGISTRY,
    PARSER_VERSION,
    SOURCE_ID,
    NationalImportError,
    import_national_osym_csvs,
)
from tests.conftest import make_client

PROGRAM_HEADER = [
    "admission_year", "program_code", "university_name_official", "university_type", "faculty_official",
    "program_name_official", "degree_level", "score_type", "hq_city", "campus_city", "program_regime",
    "education_modality", "teaching_language_explicit", "scholarship_tier", "scholarship_rate_pct",
    "official_genel_success_rank_from_next_kilavuz", "source_file", "source_id", "source_row", "verification_status",
]
TRACK_HEADER = [
    "admission_year", "program_code", "quota_track", "quota", "placed", "unfilled_seats", "placed_excess_over_track_quota",
    "min_score", "max_score", "official_success_rank", "score_missingness_class", "source_file", "source_id", "verification_status",
]
UNIVERSITIES = [
    ("9001", "ÖRNEK TEKNİK ÜNİVERSİTESİ (ANKARA)", "DEVLET", "ANKARA"),
    ("9002", "DENEME VAKIF ÜNİVERSİTESİ", "VAKIF", ""),
]
SCORE_TYPES = ["SAY", "EA", "SÖZ", "DİL"]


def _rows(programs_per_university: int = 12):
    programs, tracks = [], []
    row = 2
    for prefix, name, utype, city in UNIVERSITIES:
        for i in range(programs_per_university):
            code = f"{prefix}{i + 1:05d}"
            tier = "Devlet (Katkı Payı Rejimi)" if utype == "DEVLET" else ["Burslu", "%50 İndirimli", "Ücretli", ""][i % 4]
            programs.append({
                "admission_year": "2025", "program_code": code, "university_name_official": name, "university_type": utype,
                "faculty_official": "Fakülte", "program_name_official": f"Program {i + 1}", "degree_level": "Lisans",
                "score_type": SCORE_TYPES[i % 4], "hq_city": city, "campus_city": city, "program_regime": "",
                "education_modality": "Orgun Ogretim", "teaching_language_explicit": "İngilizce" if i % 3 == 0 else "",
                "scholarship_tier": tier, "scholarship_rate_pct": "", "official_genel_success_rank_from_next_kilavuz": "",
                "source_file": "artificial.xlsx", "source_id": SOURCE_ID, "source_row": str(row), "verification_status": "parsed_reconciled",
            })
            placed = 0 if i == 5 else (6 if i == 0 else 5)  # one empty program, one placed above quota
            scores = ("", "") if placed == 0 else (f"{300 + i}.12345", f"{420 + i * 12}.5")  # max scores above 560 are allowed
            tracks.append({
                "admission_year": "2025", "program_code": code, "quota_track": "genel", "quota": "5", "placed": str(placed),
                "unfilled_seats": str(max(0, 5 - placed)), "placed_excess_over_track_quota": str(max(0, placed - 5)),
                "min_score": scores[0], "max_score": scores[1], "official_success_rank": "",
                "score_missingness_class": "complete" if placed else "genuinely_absent_zero_placed",
                "source_file": "artificial.xlsx", "source_id": SOURCE_ID, "verification_status": "parsed_reconciled",
            })
            if i % 2 == 0:
                tracks.append({**tracks[-1], "quota_track": "okul_birincisi", "quota": "1", "placed": "1", "unfilled_seats": "0",
                               "placed_excess_over_track_quota": "0", "min_score": "250.0", "max_score": "250.0",
                               "score_missingness_class": "complete"})
            row += 1
    return programs, tracks


def _write(tmp_path: Path, programs, tracks) -> tuple[Path, Path]:
    p, t = tmp_path / "programs.csv", tmp_path / "tracks.csv"
    for path, header, rows in ((p, PROGRAM_HEADER, programs), (t, TRACK_HEADER, tracks)):
        with path.open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=header)
            w.writeheader()
            w.writerows(rows)
    return p, t


def _import(tmp_path: Path, programs=None, tracks=None, **kw):
    if programs is None:
        programs, tracks = _rows()
    p, t = _write(tmp_path, programs, tracks)
    return import_national_osym_csvs(programs_csv=p, tracks_csv=t, database_path=tmp_path / "local.sqlite3", seed_from=kw.pop("seed_from", None), **kw)


def test_imports_programs_general_tracks_and_provenance(tmp_path):
    report = _import(tmp_path)
    assert report["counts"] == {"universities": 2, "programs": 24, "annual_admissions": 24, "annual_tuition": 0, "data_quality_issues": 5}
    v = report["validation"]
    assert v["errors"] == [] and v["warnings"] == {"scholarship_tier_not_published": 3}
    assert v["score_checks"]["placed_above_quota:genel"] == 2
    assert v["tracks_by_quota_track"] == {"genel": 24, "okul_birincisi": 12}
    assert set(v["general_min_score_by_score_type"]) == {"SAY", "EA", "SÖZ", "DİL"}

    conn = connect(tmp_path / "local.sqlite3")
    try:
        snap = conn.execute("SELECT * FROM source_snapshots").fetchone()
        assert snap["importer_version"] == PARSER_VERSION and snap["verification_status"] == "unverified"
        notes = json.loads(snap["notes"])
        assert notes["data_kind"] == "official" and notes["reuse_permission"].startswith("pending")
        uni = conn.execute("SELECT * FROM universities WHERE official_university_code='9001'").fetchone()
        assert uni["name_original"] == "ÖRNEK TEKNİK ÜNİVERSİTESİ (ANKARA)"  # exact official text
        assert uni["university_type"] == "Devlet" and uni["city"] == "Ankara"
        assert conn.execute("SELECT city FROM universities WHERE official_university_code='9002'").fetchone()[0] is None
        empty = conn.execute(
            "SELECT a.quota, a.placed_students, a.success_rank FROM annual_admissions a JOIN programs p USING(program_id) WHERE p.program_code='900100006'"
        ).fetchone()
        assert tuple(empty) == (5, 0, None)  # observed zero kept; rank not published -> NULL
        codes = {r[0] for r in conn.execute("SELECT issue_code FROM data_quality_issues")}
        assert codes == {"placed_above_quota", "scholarship_tier_not_published"}
        assert conn.execute("SELECT teaching_language FROM programs WHERE program_code='900100002'").fetchone()[0] is None
    finally:
        conn.close()


def test_reimport_reuses_the_snapshot(tmp_path):
    first = _import(tmp_path)
    second = _import(tmp_path)
    assert second["reused_snapshot"] is True and second["snapshot_id"] == first["snapshot_id"]
    assert second["counts"]["programs"] == 24


def test_seeds_from_an_existing_registry_and_keeps_its_snapshots(tmp_path):
    seed = tmp_path / "seed.sqlite3"
    initialize_database(seed)
    with connect(seed) as conn:
        conn.execute(
            "INSERT INTO source_snapshots(snapshot_id, source_filename, file_sha256, imported_at, importer_version) VALUES ('old', 'old.xlsx', ?, 'x', 'v')",
            ("b" * 64,),
        )
    report = _import(tmp_path, seed_from=seed)
    assert report["seeded_from_committed_registry"] is True
    with connect(tmp_path / "local.sqlite3") as conn:
        assert {r[0] for r in conn.execute("SELECT snapshot_id FROM source_snapshots")} == {"old", report["snapshot_id"]}
    with connect(seed) as conn:  # the seed itself is untouched
        assert conn.execute("SELECT count(*) FROM source_snapshots").fetchone()[0] == 1


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda p, t: p[0].update(score_type="TYT"), "unknown score type"),
        (lambda p, t: p[1].update(program_code=p[0]["program_code"]), "duplicate program code"),
        (lambda p, t: p[0].update(program_code="12345"), "9 digits"),
        (lambda p, t: p[0].update(scholarship_tier="%10 İndirimli"), "unknown scholarship tier"),
        (lambda p, t: p[13].update(university_name_official=p[0]["university_name_official"]), "spans several institution code prefixes"),
        (lambda p, t: t[0].update(min_score="500.0", max_score="400.0"), "exceeds max score"),
        (lambda p, t: t[0].update(min_score="700.0", max_score="700.0"), "plausible placement-score range"),
        (lambda p, t: t[0].update(quota="-1"), "nonnegative integers"),
        (lambda p, t: t.pop(0), "no general (genel) quota track"),
    ],
)
def test_blocking_validation_writes_nothing(tmp_path, mutate, message):
    programs, tracks = _rows()
    mutate(programs, tracks)
    with pytest.raises(NationalImportError, match="blocking validation") as exc:
        _import(tmp_path, programs, tracks)
    assert message in str(exc.value)
    assert not (tmp_path / "local.sqlite3").exists()


def test_validation_report_names_the_problem(tmp_path):
    from societytwin.university.national_importer import validate_national_csvs

    programs, tracks = _rows()
    tracks[0].update(min_score="500.0", max_score="400.0")
    v, _, _ = validate_national_csvs(list(enumerate(programs, 2)), list(enumerate(tracks, 2)))
    assert any("exceeds max score" in e for e in v.errors)


def test_refuses_to_write_into_the_committed_registry(tmp_path):
    p, t = _write(tmp_path, *_rows())
    with pytest.raises(NationalImportError, match="committed registry"):
        import_national_osym_csvs(programs_csv=p, tracks_csv=t, database_path=COMMITTED_REGISTRY, seed_from=None)


def test_catalogue_endpoint_and_snapshot_placement_run(tmp_path, make_settings):
    report = _import(tmp_path)
    sid = report["snapshot_id"]
    with make_client(make_settings(university_db_path=tmp_path / "local.sqlite3")) as c:
        snaps = c.get("/api/v2/university-registry/snapshots").json()["items"]
        assert snaps[0]["counts"] == {"universities": 2, "programs": 24, "open_quality_issues": 5, "annual_admissions": 24,
                                      "annual_tuition": 0, "data_quality_issues": 5}
        cat = c.get(f"/api/v2/university-registry/snapshots/{sid}/catalogue").json()
        assert len(cat["programs"]) == 24 and len(cat["admissions"]) == 24 and len(cat["issues"]) == 5
        assert "snapshot_id" not in cat["programs"][0]
        assert c.get("/api/v2/university-registry/snapshots/nope/catalogue").status_code == 404

        key_a = next(u["university_key"] for u in cat["universities"] if u["official_university_code"] == "9001")
        body = {"snapshot_id": sid, "admission_year": 2025, "university_keys": [key_a], "cohort_size": 40, "seed": 3,
                "compare_baseline": False, "label": "Quotas −50%", "preset": "quota_decrease",
                "intervention": {"capacity_change_pct": -50, "capacity_rounding": "nearest"}}
        res = c.post("/api/v2/placement/runs", json=body)
        assert res.status_code == 201, res.text
        result = res.json()["result"]
        assert result["catalog"]["programs_after_university_filter"] == 12 and result["catalog"]["quota_scale_factor"] == 1.0
        outcomes = result["placement_result"]["program_outcomes"]
        assert {o["program_id"][:4] for o in outcomes} == {"9001"}
        cohort = result["cohort"]
        assert cohort["data_kind"] == "synthetic" and len(cohort["candidates"]) == 40
        assert all(p[:4] == "9001" for cand in cohort["candidates"] for p in cand["preferences"])
        placed = sum(1 for o in result["placement_result"]["candidate_outcomes"] if o["placement_status"] == "placed")
        assert placed <= sum(o["effective_capacity"] for o in outcomes)

        listed = c.get("/api/v2/placement/runs").json()["items"][0]
        assert listed["request"]["snapshot_id"] == sid and listed["request"]["preset"] == "quota_decrease"

        bad = c.post("/api/v2/placement/runs", json={**body, "university_keys": ["missing"]})
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "unknown_university"
        assert c.post("/api/v2/placement/runs", json={"cohort_size": 40, "admission_year": 2025}).json()["error"]["code"] == "snapshot_required"


def test_existing_demo_placement_runs_are_unchanged(tmp_path, make_settings):
    with make_client(make_settings(university_db_path=tmp_path / "none.sqlite3")) as c:
        res = c.post("/api/v2/placement/runs", json={"cohort_size": 40, "seed": 1, "compare_baseline": False})
        assert res.status_code == 201, res.text
        assert res.json()["result"]["catalog"]["catalog_source"] == "standalone_demo_catalog"


def test_scaling_shares_real_quotas_with_a_small_cohort(tmp_path, make_settings):
    programs, tracks = _rows(programs_per_university=15)
    for t in tracks:
        if t["quota_track"] == "genel" and t["placed"] != "0":
            t.update(quota="400", placed="400", unfilled_seats="0", placed_excess_over_track_quota="0")
    report = _import(tmp_path, programs, tracks)
    with make_client(make_settings(university_db_path=tmp_path / "local.sqlite3")) as c:
        res = c.post("/api/v2/placement/runs", json={"snapshot_id": report["snapshot_id"], "admission_year": 2025, "cohort_size": 60, "seed": 2,
                                                     "compare_baseline": False, "scale_quotas_to_cohort": True})
        assert res.status_code == 201, res.text
        result = res.json()["result"]
        assert result["catalog"]["quota_scale_factor"] < 1.0
        assert sum(o["effective_capacity"] for o in result["placement_result"]["program_outcomes"]) < 400


def test_real_national_data_is_git_ignored():
    repo = Path(__file__).resolve().parents[2]
    for rel in ("data/processed/osym_national_2025/osym_national_programs_2025.csv",
                "data/processed/osym_national_2025/university_registry.sqlite3"):
        out = subprocess.run(["git", "check-ignore", "-q", rel], cwd=repo, check=False)
        assert out.returncode == 0, f"{rel} must stay git-ignored until ÖSYM reuse permission is confirmed"
