"""Command line for the national pipeline.

    python -m societytwin.national build-controls
    python -m societytwin.national generate --size 10000 --seed 42 [--province 06] [--reference-year 2025]
    python -m societytwin.national list
    python -m societytwin.national validate POPULATION_ID
    python -m societytwin.national benchmark --sizes 10000 100000 [--province 06]
"""

from __future__ import annotations

import argparse
import json
import sys
import time

try:
    import resource
except ModuleNotFoundError:
    resource = None  # Unix-only; used for benchmark telemetry, not safety limits.

from societytwin.config import load_settings


def _service():
    from societytwin.agents.matraix_runtime import MatraixRuntime
    from societytwin.national.service import NationalService
    from societytwin.registry.store import Registry

    settings = load_settings()
    settings.state_dir.mkdir(parents=True, exist_ok=True)
    return NationalService(settings, Registry(settings.registry_path), MatraixRuntime(settings))


def _config(args):
    from societytwin.national.generator import GenerationConfig

    return GenerationConfig(reference_year=args.reference_year, synthetic_size=getattr(args, "size", 1), seed=args.seed,
                            provinces=tuple(args.province) if args.province else None,
                            min_records_per_province=args.min_per_province, calibrate=not args.no_calibrate)


def _compare_with_manifest(manifest_path, raw_sha256: dict) -> dict:
    """Compare raw Eurostat checksums with those recorded in data/manifest.yaml ('match', 'differs', 'not_recorded')."""
    import yaml

    recorded = {}
    try:
        for d in (yaml.safe_load(open(manifest_path, encoding="utf-8")) or {}).get("datasets", []):
            if str(d.get("id", "")).startswith("eurostat:"):
                recorded[d["id"].split(":")[1]] = str(d.get("checksum", "")).removeprefix("sha256:")
    except OSError:
        pass
    return {ds: ("not_recorded" if ds not in recorded else "match" if recorded[ds] == sha else "differs")
            for ds, sha in raw_sha256.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m societytwin.national", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("build-controls", help="Normalise available official tables into the standard control store")
    gen = sub.add_parser("generate", help="Generate (or reuse) a synthetic population and validate it")
    bench = sub.add_parser("benchmark", help="Time generation, validation, storage and queries at several sizes")
    for p in (gen, bench):
        p.add_argument("--seed", type=int, default=42)
        p.add_argument("--province", action="append", help="Plate code (repeatable); omit for every covered province")
        p.add_argument("--reference-year", type=int, default=2025)
        p.add_argument("--min-per-province", type=int, default=0)
        p.add_argument("--no-calibrate", action="store_true")
    gen.add_argument("--size", type=int, default=100_000, help="Records (100,000 recommended; see docs)")
    bench.add_argument("--sizes", type=int, nargs="+", default=[10_000, 100_000])
    seeds = sub.add_parser("build-age-seeds", help="Build the national age × sex seeds (marital, education) from Eurostat/TÜİK")
    seeds.add_argument("--download", action="store_true", help="Download the two public Eurostat tables first")
    seeds.add_argument("--calibration-year", type=int, default=2023,
                       help="Year used for the seed; later years stay reserved for development and evaluation")
    sub.add_parser("age-seeds-status", help="Show whether age calibration is active, with integrity checks")
    emp = sub.add_parser("empirical-audit", help="Verify empirical handover checksums, counts, and 2025->2026 backtest")
    emp.add_argument("--handover-dir", default=None, help="Optional override path to csv_handover/")
    emp.add_argument("--write-report", action="store_true", help="Write report to state_dir/benchmarks/empirical_bundle_latest.json")
    osym26 = sub.add_parser("import-osym-2026", help="Import ÖSYM 2026 Tablo-3/4 national CSVs into a local SQLite registry")
    osym26.add_argument("--handover-dir", default=None, help="Optional override path to csv_handover/")
    osym26.add_argument("--database", default=None, help="Target SQLite path (defaults to local git-ignored data/processed/osym_national_2026/university_registry.sqlite3)")
    osym26.add_argument("--seed-from-committed", action="store_true", help="Seed local DB copy from committed registry first")
    sub.add_parser("list", help="List generated populations")
    val = sub.add_parser("validate", help="Print the source-fit validation summary of a population")
    val.add_argument("population_id")
    args = parser.parse_args(argv)
    if args.command == "build-age-seeds":
        from societytwin.national import age_seeds

        settings = load_settings()
        raw_dir = settings.repo_root / "data" / "raw" / "eurostat"
        if args.download:
            print(json.dumps({"downloaded": age_seeds.download(raw_dir)}, indent=2))
        target = settings.age_seeds_path or settings.repo_root / "data" / "processed" / "reference" / "national_age_seeds_tr.json"
        built = age_seeds.build(raw_dir, target, args.calibration_year)
        built["manifest_checksums"] = _compare_with_manifest(settings.data_manifest, built["raw_sha256"])
        print(json.dumps(built, indent=2))
        if any(v == "differs" for v in built["manifest_checksums"].values()):
            print("WARNING: a downloaded Eurostat file differs from the checksum recorded in data/manifest.yaml "
                  "(Eurostat may have revised the series). The seed records the new checksum; update the manifest after review.")
        return 0
    if args.command == "age-seeds-status":
        from societytwin.national import age_seeds

        settings = load_settings()
        print(json.dumps(age_seeds.status(settings.age_seeds_path, settings.age_seeds_enabled,
                                          settings.repo_root / "data" / "raw" / "eurostat"), indent=2))
        return 0
    if args.command == "empirical-audit":
        from societytwin.empirical.audit import run_empirical_bundle_audit

        settings = load_settings()
        out_path = (settings.state_dir / "benchmarks" / "empirical_bundle_latest.json") if args.write_report else None
        report = run_empirical_bundle_audit(settings.repo_root, handover_dir=args.handover_dir, write_report_path=out_path)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    if args.command == "import-osym-2026":
        from societytwin.university.national_importer import COMMITTED_REGISTRY
        from societytwin.university.osym_2026_national import import_osym_2026_to_sqlite

        settings = load_settings()
        hdir = settings.repo_root / "data" / "empirical_data" / "csv_handover" if not args.handover_dir else __import__("pathlib").Path(args.handover_dir)
        db_target = __import__("pathlib").Path(args.database) if args.database else (settings.repo_root / "data" / "processed" / "osym_national_2026" / "university_registry.sqlite3")
        he_dir = hdir / "tuik_he_employment_2025"
        res = import_osym_2026_to_sqlite(
            tablo3_csv=hdir / "osym_2026_tablo3_onlisans.csv",
            tablo4_csv=hdir / "osym_2026_tablo4_lisans.csv",
            database_path=db_target,
            tuik_he_dir=he_dir if he_dir.is_dir() else None,
            seed_from=(settings.repo_root / COMMITTED_REGISTRY) if args.seed_from_committed else None,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    service = _service()

    if args.command == "build-controls":
        out = service.build_controls()
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if args.command == "generate":
        out = service.generate(_config(args))
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0
    if args.command == "list":
        for item in service.list_populations()["items"]:
            print(f"{item['population_id']}  records={item['synthetic_size']}  provinces={item['scope']['province_count']}  "
                  f"represented={item['represented_population']:.0f}  generated={item['generated_at']}")
        return 0
    if args.command == "validate":
        from societytwin.national.validation import summarize

        report = service.validation(args.population_id)
        print(json.dumps(summarize(report), indent=2))
        for scope in report["provinces"]:
            for t in scope["tables"]:
                s = t.get("summary", {})
                print(f"{scope['province_code']} {t['table_id']:<24} weighted={t.get('weighted_status', t.get('status'))} "
                      f"records={t.get('record_status', '-')} max|pp|w={s.get('max_abs_pp_error_weighted', 0):.4f} "
                      f"max|pp|r={s.get('max_abs_pp_error_records', 0):.4f} tvd_r={s.get('tvd_records', 0):.4f}")
        return 0
    if args.command == "benchmark":
        return _benchmark(service, args)
    return 1


def _peak_memory() -> dict:
    if resource is None:
        return {"peak_rss": None, "peak_rss_unit": None,
                "peak_rss_note": "Peak RSS measurement is unavailable: this platform has no resource module."}
    return {"peak_rss": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "peak_rss_unit": "bytes" if sys.platform == "darwin" else "kilobytes"}


def _benchmark(service, args) -> int:
    import dataclasses

    from societytwin.national.cohorts import CohortSampleRequest, draw
    from societytwin.national.generator import generate
    from societytwin.national.store import PopulationFilter, distribution, page
    from societytwin.national.validation import validate

    store = service.store()
    rows = []
    for size in args.sizes:
        config = dataclasses.replace(_config(args), synthetic_size=size)
        t0 = time.perf_counter()
        pop = generate(store, config)
        t1 = time.perf_counter()
        report = validate(pop.columns, pop.manifest, store)
        t2 = time.perf_counter()
        manifest, _ = service.populations.write(pop, report)
        t3 = time.perf_counter()
        service.populations._cache.clear()
        loaded = service.populations.load(manifest["population_id"])
        t4 = time.perf_counter()
        spec = PopulationFilter(adult_only=True, sexes=["female"])
        table = loaded.filtered(spec)
        for f in ("age_group", "sex", "marital_status"):
            distribution(table, f)
        t5 = time.perf_counter()
        page(table, "age", "desc", 0, 50)
        t6 = time.perf_counter()
        draw(table["synthetic_id"].to_pylist(), table["population_weight"].to_pylist(), CohortSampleRequest(size=100, seed=1))
        t7 = time.perf_counter()
        size_bytes = manifest["files"]["records.parquet"]["bytes"]
        rows.append({"size": size, "generate_s": round(t1 - t0, 3), "validate_s": round(t2 - t1, 3), "write_s": round(t3 - t2, 3),
                     "load_s": round(t4 - t3, 3), "filter_and_3_distributions_s": round(t5 - t4, 3), "sorted_page_s": round(t6 - t5, 3),
                     "pps_sample_100_s": round(t7 - t6, 3), "parquet_bytes": size_bytes, "population_id": manifest["population_id"],
                     "constraint_violations": report["constraint_violations"]})
    print(json.dumps({"rows": rows, **_peak_memory(),
                      "python": sys.version.split()[0]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
