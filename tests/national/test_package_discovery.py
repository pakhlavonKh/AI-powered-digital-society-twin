"""TÜİK package discovery: nested folders and sub-province (district) files are listed, never imported. Artificial data."""

from __future__ import annotations

import shutil

from tests.national.conftest import MAPPING, PACKAGE


def _audit(make_settings, tmp_path, mutate):
    from societytwin.national.sources import build_controls

    package = tmp_path / "data" / "raw" / "tuik_package"
    shutil.copytree(PACKAGE, package)
    mutate(package)
    settings = make_settings(tuik_package_dir=package, tuik_mapping_path=MAPPING)
    store, report = build_controls(settings)
    adapter = next(r for r in report if r["adapter"] == "tuik_long_format_package")
    return next(a for a in store.audits if a["adapter"] == "tuik_long_format_package"), adapter, store


def test_nested_folders_are_not_read_as_package_tables(make_settings, tmp_path):
    def add_osym(package):
        nested = package / "osym" / "evidence"
        nested.mkdir(parents=True)
        (nested / "osym_scores.csv").write_text("province_code,year,indicator,value\n06,2025,score,1\n", encoding="utf-8")
        (package / "osym" / "report.pdf").write_bytes(b"%PDF-1.4 artificial")

    baseline, _, base_store = _audit(make_settings, tmp_path / "a", lambda p: None)
    audit, adapter, store = _audit(make_settings, tmp_path / "b", add_osym)
    assert audit["files"]["ignored_subfolders"] == ["osym"]
    assert audit["files"]["total"] == baseline["files"]["total"]
    assert audit["counts"]["long_rows"] == baseline["counts"]["long_rows"]
    assert audit["counts"]["rejected_rows"] == baseline["counts"]["rejected_rows"]  # the fixture's own invalid rows only
    assert any("osym" in w for w in adapter["warnings"])
    assert set(store.tables) == set(base_store.tables)


def test_district_level_files_are_listed_not_collapsed_into_province_rows(make_settings, tmp_path):
    def add_district(package):
        rows = ["province_code,province_name,nuts3_code,district_name,year,indicator,value,unit"]
        for d in ("Çankaya", "Keçiören", "Mamak"):
            rows.append(f"06,Ankara,TR510,{d},2025,total_population,{len(d) * 1000},persons")
        (package / "ankara_district_population.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
        (package / "ankara_district_population_wide.csv").write_text(
            "province_code,province_name,nuts3_code,district_name,year,total_population\n06,Ankara,TR510,Mamak,2025,5000\n",
            encoding="utf-8")

    baseline, _, _ = _audit(make_settings, tmp_path / "a", lambda p: None)
    audit, adapter, _ = _audit(make_settings, tmp_path / "b", add_district)
    sub = audit["files"]["sub_province_datasets"]
    assert [s["file"] for s in sub] == ["ankara_district_population.csv"] and sub[0]["rows"] == 3
    assert sub[0]["wide_file"] == "ankara_district_population_wide.csv" and sub[0]["column"] == "district_name"
    # Before the fix, three districts sharing one province key produced duplicate-key rejections.
    assert audit["counts"]["rejected_rows"] == baseline["counts"]["rejected_rows"]
    assert audit["counts"]["duplicate_keys_conflicting"] == baseline["counts"]["duplicate_keys_conflicting"]
    assert audit["counts"]["long_rows"] == baseline["counts"]["long_rows"]
    assert audit["wide_files"]["mismatches"] == baseline["wide_files"]["mismatches"]
    assert any("sub-province" in w for w in adapter["warnings"])
