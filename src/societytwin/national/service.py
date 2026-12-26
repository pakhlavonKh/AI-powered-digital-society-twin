"""Application service for the national pipeline. The API calls this; business rules live in the domain modules.

Flow: controls -> population (generate/load) -> cohort definition -> cohort sample -> personas
-> experiment definition -> reviewed plan (counts, calls, cost, warnings, blockers) -> run -> responses -> aggregates.
"""

from __future__ import annotations

import json
import math
import os
import threading
from pathlib import Path

from societytwin.common import canonical_hash, new_id, redact, sha256_bytes, utc_now
from societytwin.agents.baselines import compare_three_engines
from societytwin.agents.router import NativeRouterBackend, render_paraphrased_prompts
from societytwin.enrichment.budget_ledger import compute_personal_budget_shock
from societytwin.enrichment.master_persona import (
    ENRICHED_FILTER_VOCABULARIES,
    MASTER_SCHEMA_VERSION,
    build_ankara_districts_atlas,
    enrich_master_persona,
    master_persona_schema_catalog,
    resolve_tuik_data_dir,
)
from societytwin.enrichment.socioeconomic import (
    enrich_resident_socioeconomic,
    load_provincial_socioeconomic_table,
    province_economic_prompt_context,
)
from societytwin.errors import conflict, invalid, not_found, unavailable
from societytwin.national import GENERATOR_VERSION
from societytwin.national import geography as geo
from societytwin.national.cohorts import (CohortDefinitionRequest, CohortSampleRequest, SamplingError, definition_hash,
                                          draw)
from societytwin.national.age_seeds import AgeSeedError, population_calibration
from societytwin.national.age_seeds import load as load_age_seeds
from societytwin.national.age_seeds import status as age_seed_status
from societytwin.national.constraints import ADULT_AGE, RULES
from societytwin.national.controls import ControlsError, ControlStore, read_store, write_store
from societytwin.national.dependencies import DEFAULT_REGISTRY_PATH, RegistryError, load_registry
from societytwin.national.environment import coverage_summary, province_environment
from societytwin.national.experiments import (DEFINITION_VERSION, PROMPT_TEMPLATE_VERSION, ExperimentDefinition,
                                              render_prompts, scenario_parameter_issues, scenario_scope_issues)
from societytwin.national.generator import GenerationConfig, GenerationError, generate
from societytwin.national.model import dependency_graph
from societytwin.national.persona_selection import experiment_persona_builder
from societytwin.national.personas import DEFAULT_VISIBLE, PERSON_FIELDS, TEMPLATE_VERSION, build_persona
from societytwin.national.registry import NationalRegistry
from societytwin.national.results import GROUPABLE, aggregate, build_target_poststrat_frame
from societytwin.national.runner import (RUNNER_VERSION, CalibratedLogitBackend, CallRequest, LocalQLoRABackend,
                                         MatraixBackend, ReplayBackend, StubBackend, credentials_for, execute,
                                         list_trained_local_qlora_adapters, load_prices, provider_env_names,
                                         resolve_local_qlora_spec)
from societytwin.national.sources import BUILDER_VERSION, build_controls
from societytwin.national.store import PopulationFilter, PopulationStore, distribution, dumps, page, province_breakdown, pyramid
from societytwin.national.validation import ValidationTolerances, summarize, validate, validate_heldout_tables
from societytwin.national.vocab import VOCABULARIES, Evidence

SUMMARY_FIELDS = ("age_group", "sex", "marital_status", "education_level", "labour_status", "household_size_class",
                  "household_type", "urbanicity")
STUB_NOTICE = "Stub backend: deterministic placeholder responses for pipeline testing. Not produced by a model; not results."


def code_version(repo_root: Path) -> dict:
    git = repo_root / ".git"
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref: "):
            return {"commit": head, "ref": None, "note": "Detached HEAD. Uncommitted changes are not detected."}
        ref = head[5:]
        path = git / ref
        commit = path.read_text(encoding="utf-8").strip() if path.is_file() else None
        if commit is None and (git / "packed-refs").is_file():
            for line in (git / "packed-refs").read_text(encoding="utf-8").splitlines():
                if line.endswith(" " + ref):
                    commit = line.split(" ", 1)[0]
        return {"commit": commit, "ref": ref, "note": "Commit of the checkout; uncommitted changes are not detected."}
    except OSError:
        return {"commit": None, "ref": None, "note": "No git metadata available."}


def _age_seeded(profiles: dict) -> bool:
    """True when the population's marital/education fields were fitted from national age seeds."""
    return any(p["fields"].get("marital_status", {}).get("age_seed") for p in profiles.values())


class NationalService:
    def __init__(self, settings, registry, runtime):
        self.settings = settings
        self.db = NationalRegistry(registry)
        self.runtime = runtime
        self.populations = PopulationStore(settings.populations_dir)
        self._store: tuple[str, ControlStore] | None = None
        self._lock = threading.Lock()
        self._run_lock = threading.Lock()

    # ================================================================ controls
    def store(self) -> ControlStore:
        directory = self.settings.national_controls_dir
        manifest = directory / "manifest.json"
        if not manifest.is_file():
            raise unavailable("controls_not_built", "Control tables have not been built. Build them from the Data Sources page "
                                                    "or run: python -m societytwin.national build-controls")
        signature = sha256_bytes(manifest.read_bytes())
        with self._lock:
            if self._store and self._store[0] == signature:
                return self._store[1]
        try:
            store = read_store(directory)
        except (ControlsError, ValueError, KeyError) as exc:
            raise unavailable("controls_invalid", f"Control tables cannot be read: {exc}") from exc
        with self._lock:
            self._store = (signature, store)
        return store

    def build_controls(self) -> dict:
        try:
            store, report = build_controls(self.settings)
        except ControlsError as exc:
            raise invalid("controls_build_failed", str(exc)) from exc
        manifest = write_store(self.settings.national_controls_dir, store)
        return {"manifest": self._controls_summary(manifest), "adapters": report}

    def _controls_summary(self, manifest: dict) -> dict:
        return {k: manifest[k] for k in ("store_version", "built_at", "row_counts", "fingerprint", "warnings")} | {
            "tables": [t["table_id"] for t in manifest["tables"]], "sources": len(manifest["sources"])}

    def controls_status(self) -> dict:
        try:
            store = self.store()
        except Exception as exc:  # noqa: BLE001 - reported as a status
            code = getattr(exc, "code", "controls_unavailable")
            return {"status": "not_built" if code == "controls_not_built" else "invalid", "detail": getattr(exc, "message", str(exc)),
                    "package_dir_present": self.settings.tuik_package_dir.is_dir(), "builder_version": BUILDER_VERSION}
        tables = []
        for tid, meta in store.tables.items():
            covered = store.provinces_with(tid)
            years = sorted({r.year for r in store.rows if r.table_id == tid})
            tables.append({**meta.as_dict(), "province_coverage": len(covered), "provinces": covered, "years": years,
                           "rows": sum(1 for r in store.rows if r.table_id == tid)})
        indicators = store.indicators()
        domains: dict[str, int] = {}
        for info in indicators.values():
            domains[info["theme"]] = domains.get(info["theme"], 0) + 1
        return {"status": "built", "built_at": store.built_at, "fingerprint": store.fingerprint, "tables": tables,
                "sources": store.sources, "inputs": store.inputs, "warnings": store.warnings[:200],
                "context_indicators": len(indicators), "context_observations": len(store.context),
                "context_domains": dict(sorted(domains.items())),
                "multi_year_observations": sum(1 for c in store.context if c.is_multi_year),
                "projection_observations": sum(1 for c in store.context if c.is_projection),
                "audits": store.audits,
                "package_dir_present": self.settings.tuik_package_dir.is_dir(), "builder_version": BUILDER_VERSION}

    # ================================================================ geography / environment
    def ankara_districts(self, reference_year: int = 2025, population_id: str | None = None) -> dict:
        counts: dict[str, tuple[int, float]] = {}
        ref_yr = reference_year
        if population_id:
            loaded = self._load(population_id)
            ref_yr = int(loaded.manifest.get("reference_year") or reference_year)
            ank_table = loaded.filtered(
                PopulationFilter(province_codes=["06"]),
                tuik_package_dir=self.settings.tuik_package_dir,
                repo_root=self.settings.repo_root,
            )
            for row in ank_table.to_pylist():
                dname = loaded.enriched_tags_for_row(
                    row,
                    tuik_package_dir=self.settings.tuik_package_dir,
                    repo_root=self.settings.repo_root,
                ).get("district_name") or "unavailable"
                prev_n, prev_w = counts.get(dname, (0, 0.0))
                counts[dname] = (prev_n + 1, prev_w + float(row.get("population_weight") or 0.0))
        return build_ankara_districts_atlas(
            tuik_package_dir=self.settings.tuik_package_dir,
            repo_root=self.settings.repo_root,
            reference_year=ref_yr,
            district_record_counts=counts,
        )

    def geography(self, reference_year: int = 2025, population_id: str | None = None) -> dict:
        try:
            store = self.store()
            coverage = coverage_summary(store, reference_year)
            status = "built"
        except Exception:  # noqa: BLE001
            coverage = [{**p.as_dict(), "has_population_controls": False, "control_tables": [], "context_indicators": 0}
                        for p in geo.PROVINCES]
            status = "controls_not_built"
        records = {}
        if population_id:
            loaded = self._load(population_id)
            records = {r["province_code"]: r for r in province_breakdown(loaded.table)}
        for c in coverage:
            r = records.get(c["province_code"])
            c["records"] = r["records"] if r else 0
            c["represented_population"] = r["weighted"] if r else None
        return {"classification": geo.CLASSIFICATION, "provinces": coverage, "controls_status": status,
                "provinces_with_population_controls": sum(1 for c in coverage if c["has_population_controls"]),
                "province_count": len(geo.PROVINCES)}

    def environment(self, province_code: str, reference_year: int) -> dict:
        try:
            code = geo.normalize_code(province_code)
        except geo.UnknownProvince as exc:
            raise not_found("unknown_province", str(exc)) from exc
        return province_environment(self.store(), code, reference_year)

    # ================================================================ populations
    def list_populations(self) -> dict:
        items = [self._population_summary(m) for m in self.populations.manifests()]
        return {"items": items, "default_population_id": items[0]["population_id"] if items else None}

    def _population_summary(self, m: dict) -> dict:
        return {"population_id": m["population_id"], "generated_at": m["generated_at"], "reference_year": m["reference_year"],
                "seed": m["seed"], "synthetic_size": m["synthetic_size"],
                "scope": {**{k: v for k, v in m["scope"].items() if k != "excluded"}, "excluded_count": len(m["scope"]["excluded"])},
                "represented_population": m["represented_population"], "generator_version": m["generator_version"],
                "weights": m["weights"], "timings": m.get("timings"), "label": m["label"],
                "controls_fingerprint": m["source_versions"]["controls_fingerprint"],
                "calibration": population_calibration(m)}

    def generate(self, config: GenerationConfig) -> dict:
        store = self.store()
        try:
            registry = load_registry(self.settings.dependency_registry_path or DEFAULT_REGISTRY_PATH)
            seeds = None
            if registry.marital_strategy is None or not registry.marital_strategy.enabled:
                seeds = load_age_seeds(self.settings.age_seeds_path) if self.settings.age_seeds_enabled else None
            pop = generate(store, config, registry=registry, age_seeds=seeds)
        except (GenerationError, RegistryError, AgeSeedError) as exc:
            raise invalid("generation_failed", str(exc)) from exc
        warnings = []
        if seeds is None and not pop.manifest.get("statistical_strategy"):
            warnings.append(self.age_seeds_status()["message"])
        report = validate(pop.columns, pop.manifest, store)
        manifest, created = self.populations.write(pop, report)
        return {"population": self._population_summary(manifest), "created": created,
                "validation_summary": summarize(report), "warnings": warnings}

    def age_seeds_status(self) -> dict:
        return age_seed_status(self.settings.age_seeds_path, self.settings.age_seeds_enabled,
                               self.settings.repo_root / "data" / "raw" / "eurostat")

    def _load(self, population_id: str):
        try:
            return self.populations.load(population_id)
        except KeyError as exc:
            raise not_found("unknown_population", f"No population {population_id}") from exc
        except ValueError as exc:
            raise conflict("population_changed", str(exc)) from exc

    def population(self, population_id: str) -> dict:
        m = self._load(population_id).manifest
        return {**self._population_summary(m), "excluded_provinces": m["scope"]["excluded"], "allocation": m["allocation"], "calibration": m["calibration"],
                "profiles": m["profiles"], "dependency_model": m["dependency_model"], "constraint_rules": m["constraint_rules"],
                "fields_not_modelled": m["fields_not_modelled"], "source_versions": m["source_versions"],
                "content_sha256": m["content_sha256"], "files": m["files"], "config": m["config"]}

    def summary(self, population_id: str, spec: PopulationFilter) -> dict:
        loaded = self._load(population_id)
        table = loaded.filtered(spec, tuik_package_dir=self.settings.tuik_package_dir, repo_root=self.settings.repo_root)
        m = loaded.manifest
        return {
            "population_id": population_id, "filters": spec.normalized(), "records": table.num_rows,
            "total_records": loaded.table.num_rows,
            "represented_population": float(sum(table["population_weight"].to_pylist())) if table.num_rows else 0.0,
            "reference_year": m["reference_year"], "provinces": province_breakdown(table),
            "distributions": [distribution(table, f) for f in SUMMARY_FIELDS], "pyramid": pyramid(table),
            "scope": m["scope"], "source_years": _source_years(m, spec.province_codes),
            "weighting": "Weighted counts use population_weight (persons represented). Record shares are unweighted.",
            "label": m["label"],
        }

    def records(self, population_id: str, spec: PopulationFilter, sort: str, direction: str, offset: int, limit: int) -> dict:
        loaded = self._load(population_id)
        table = loaded.filtered(spec, tuik_package_dir=self.settings.tuik_package_dir, repo_root=self.settings.repo_root)
        try:
            items = page(table, sort, direction, offset, limit)
        except ValueError as exc:
            raise invalid("invalid_page", str(exc)) from exc
        return {"items": items, "total_matching": table.num_rows, "offset": offset, "limit": limit, "sort": sort,
                "direction": direction, "filters": spec.normalized(), "label": loaded.manifest["label"]}

    def persona_budget_shock(self, population_id: str, synthetic_id: str, parameters: list[dict], category: str | None = None, title: str = "", description: str = "") -> dict:
        loaded = self._load(population_id)
        rec = loaded.record(synthetic_id)
        if rec is None:
            raise not_found("unknown_record", f"No record {synthetic_id} in {population_id}")
        master = enrich_master_persona(
            rec,
            tuik_package_dir=self.settings.tuik_package_dir,
            repo_root=self.settings.repo_root,
            reference_year=loaded.manifest["reference_year"],
            seed=loaded.manifest["seed"],
        )
        return compute_personal_budget_shock(
            master["values"],
            parameters=parameters,
            category=category,
            title=title,
            description=description,
        )

    def persona_schema(self) -> dict:
        return master_persona_schema_catalog()

    def copula_diagnostics(self) -> dict:
        from societytwin.empirical.copula_calibration import fit_empirical_turkish_copula

        return fit_empirical_turkish_copula(str(self.settings.repo_root))

    def linked_households(self, population_id: str, offset: int = 0, limit: int = 25) -> dict:
        from societytwin.households.linked_synthesis import get_population_linked_households

        loaded = self._load(population_id)
        synth = get_population_linked_households(
            loaded,
            tuik_package_dir=self.settings.tuik_package_dir,
            repo_root=self.settings.repo_root,
        )
        items = synth["households"][offset:offset + limit]
        return {
            "schema_version": synth["schema_version"],
            "population_id": population_id,
            "total_residents": synth["total_residents"],
            "total_households": synth["total_households"],
            "mean_household_size": synth["mean_household_size"],
            "minors_living_alone": synth["minors_living_alone"],
            "type_distribution": synth["type_distribution"],
            "offset": offset,
            "limit": limit,
            "items": items,
        }

    def record(self, population_id: str, synthetic_id: str, visible_fields: list[str] | None = None) -> dict:
        from societytwin.households.linked_synthesis import get_population_linked_households

        loaded = self._load(population_id)
        rec = loaded.record(synthetic_id)
        if rec is None:
            raise not_found("unknown_record", f"No record {synthetic_id} in {population_id}")
        try:
            persona = build_persona(rec, loaded.manifest, visible_fields)
        except ValueError as exc:
            raise invalid("invalid_persona_fields", str(exc)) from exc
        profile = loaded.manifest["profiles"][rec["provenance_profile"]]
        master = enrich_master_persona(
            rec,
            tuik_package_dir=self.settings.tuik_package_dir,
            repo_root=self.settings.repo_root,
            reference_year=loaded.manifest["reference_year"],
            seed=loaded.manifest["seed"],
        )
        hh_synth = get_population_linked_households(
            loaded,
            tuik_package_dir=self.settings.tuik_package_dir,
            repo_root=self.settings.repo_root,
        )
        linked_hh = hh_synth["by_member"].get(synthetic_id)
        return {"record": rec, "persona": persona, "master_persona": master, "linked_household": linked_hh,
                "profile": profile, "evidence_levels": Evidence.DESCRIPTIONS, "label": loaded.manifest["label"]}

    def accuracy_report(self) -> dict:
        """Latest locally generated accuracy report (git-ignored), condensed for the Validation page."""
        from societytwin.survey.report import summarize_for_ui

        emp_bundle = self.empirical_bundle_report(refresh=False)
        path = self.settings.state_dir / "benchmarks" / "latest.json"
        if not path.is_file():
            out: dict = {
                "status": "unavailable",
                "reason": "No accuracy report has been generated on this machine. Run: "
                          "PYTHONPATH=src python -m societytwin.survey report (writes a git-ignored file).",
            }
            if emp_bundle.get("status") == "available":
                out["empirical_handover"] = emp_bundle
            return out
        try:
            res = summarize_for_ui(json.loads(path.read_text(encoding="utf-8")))
            if emp_bundle.get("status") == "available":
                res["empirical_handover"] = emp_bundle
            return res
        except (KeyError, ValueError, TypeError) as exc:
            return {"status": "unavailable", "reason": f"The local accuracy report could not be read ({type(exc).__name__})."}

    def empirical_bundle_report(self, *, refresh: bool = False) -> dict:
        """Return empirical data bundle checksums, sample sizes, and 2025->2026 backtest metrics."""
        from societytwin.empirical.audit import run_empirical_bundle_audit

        cache_path = self.settings.state_dir / "benchmarks" / "empirical_bundle_latest.json"
        if cache_path.is_file() and not refresh:
            try:
                loaded = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and loaded.get("schema_version") == "empirical-bundle-audit-v1":
                    return loaded
            except (OSError, ValueError):
                pass
        return run_empirical_bundle_audit(
            self.settings.repo_root,
            write_report_path=cache_path if refresh else None,
        )

    def validation(self, population_id: str, province_code: str | None = None) -> dict:
        loaded = self._load(population_id)
        report = loaded.validation
        if report is None:
            report = validate(loaded.columns(), loaded.manifest, self.store())
        report = dict(report)
        if province_code:
            try:
                code = geo.normalize_code(province_code)
            except geo.UnknownProvince as exc:
                raise not_found("unknown_province", str(exc)) from exc
            report["provinces"] = [p for p in report["provinces"] if p["province_code"] == code]
        if "dependency_validation" not in report and loaded.table.num_rows > 0:
            report["dependency_validation"] = self._dependency_validation(loaded)
        return json.loads(dumps(report))

    def heldout_validation(
        self,
        population_id: str,
        *,
        target_reference_year: int | None = None,
        province_code: str | None = None,
    ) -> dict:
        loaded = self._load(population_id)
        provinces: list[str] | None = None
        if province_code:
            try:
                provinces = [geo.normalize_code(province_code)]
            except geo.UnknownProvince as exc:
                raise not_found("unknown_province", str(exc)) from exc
        report = validate_heldout_tables(
            loaded.columns(),
            loaded.manifest,
            self.store(),
            target_reference_year=target_reference_year,
            province_codes=provinces,
        )
        return json.loads(dumps(report))

    def _dependency_validation(self, loaded) -> dict:
        from societytwin.validation.dependencies import validate_dependencies

        dep = validate_dependencies(
            {"columns": loaded.columns(), "manifest": loaded.manifest},
            include_marginal_report=False,
            repo_root=self.settings.repo_root,
            tuik_package_dir=self.settings.tuik_package_dir,
        )
        raw = dep.model_dump(mode="json")
        return {
            "report_schema_version": raw["report_schema_version"],
            "validator_version": raw["validator_version"],
            "geography_code": raw["geography_code"],
            "overall_status": raw["overall_status"],
            "status_counts": raw["status_counts"],
            "summary_reason": raw["summary_reason"],
            "supported_joint_checks": raw["supported_joint_checks"],
            "unverified_relationships": raw["unverified_relationships"],
            "documented_discrepancies": raw["documented_discrepancies"],
        }

    def optional_modules_status(self) -> dict:
        data_dir = self.settings.repo_root / "data"
        dep_path = self.settings.dependency_registry_path or DEFAULT_REGISTRY_PATH
        marital_info: dict = {"configured": False, "enabled": False, "strategy": None, "seed_present": False}
        if dep_path.is_file():
            dep = load_registry(dep_path)
            ms = dep.marital_strategy
            marital_info = {
                "configured": True,
                "registry_version": dep.registry_version,
                "enabled": bool(ms and ms.enabled),
                "strategy": ms.model_version if ms else None,
                "seed_present": bool(ms and (self.settings.repo_root / ms.source_file).is_file()),
            }

        ext_path = data_dir / "resident_extension_registry.yaml"
        enrichment_info: dict = {"configured": False, "enabled": False, "attributes": [], "sources_present": {}}
        if ext_path.is_file():
            from societytwin.enrichment.registry import load_registry as load_ext

            ext = load_ext(ext_path)
            enrichment_info = {
                "configured": True,
                "registry_version": ext.registry_version,
                "enabled": any(m.enabled for m in ext.modules.values()),
                "attributes": sorted(ext.attributes),
                "sources_present": {
                    k: (self.settings.repo_root / a.source.path).is_file()
                    for k, a in ext.attributes.items()
                },
            }

        hh_path = data_dir / "household_registry.yaml"
        hht_path = data_dir / "household_type_size_registry.yaml"
        hh_link_path = data_dir / "household_linkage_evidence.yaml"
        households_info: dict = {
            "configured": hh_path.is_file() or hht_path.is_file(),
            "size_enabled": False,
            "type_size_enabled": False,
            "linkage_supported": False,
            "linkage_evidence_present": hh_link_path.is_file(),
            "sources_present": {},
        }
        if hh_path.is_file():
            from societytwin.households.registry import load_registry as load_hh

            hh = load_hh(hh_path)
            households_info["size_enabled"] = bool(hh.module.enabled)
            households_info["sources_present"]["household_size"] = (self.settings.repo_root / hh.source.source_file).is_file()
        if hht_path.is_file():
            from societytwin.households.type_size_registry import load_type_size_registry

            hht = load_type_size_registry(hht_path)
            households_info["type_size_enabled"] = bool(hht.enabled)
            households_info["sources_present"]["household_type_size_national"] = (
                self.settings.repo_root / hht.national.path
            ).is_file()
            households_info["sources_present"]["household_type_ankara"] = (
                self.settings.repo_root / hht.ankara_types.path
            ).is_file()

        district_csv = self.settings.tuik_package_dir / "ankara_district_population_and_growth.csv"
        k2_manifest = data_dir / "reference_package_k2_v1" / "manifest.json"
        k1_k7_info = {
            "district_csv_present": district_csv.is_file(),
            "built_reference_package_present": k2_manifest.is_file(),
            "joint_dependency_checks_active": True,
            "note": (
                "K4 joint dependency checks run live in /api/v2/populations/{id}/validation; "
                "K3 full 14-table reference bundle requires ankara_district_population_and_growth.csv."
            ),
        }
        return {
            "marital_strategy": marital_info,
            "resident_enrichment": enrichment_info,
            "households": households_info,
            "k1_k7_validation": k1_k7_info,
        }

    # ================================================================ cohorts
    def preview_cohort(self, population_id: str, spec: PopulationFilter) -> dict:
        loaded = self._load(population_id)
        table = loaded.filtered(spec, tuik_package_dir=self.settings.tuik_package_dir, repo_root=self.settings.repo_root)
        minors = sum(1 for a in table["age"].to_pylist() if a < ADULT_AGE)
        return {"population_id": population_id, "filters": spec.normalized(), "eligible_records": table.num_rows,
                "eligible_weighted_population": float(sum(table["population_weight"].to_pylist())) if table.num_rows else 0.0,
                "minors": minors, "provinces": province_breakdown(table),
                "distributions": [distribution(table, f) for f in ("sex", "age_group", "marital_status")],
                "note": "Preview only: nothing is saved."}

    def create_cohort(self, request: CohortDefinitionRequest) -> dict:
        preview = self.preview_cohort(request.population_id, request.filters)
        if preview["eligible_records"] == 0:
            raise invalid("empty_cohort", "No records match these filters; a saved cohort must be nonempty.")
        loaded = self._load(request.population_id)
        cohort = {"cohort_id": new_id("cht"), "name": request.name, "description": request.description,
                  "population_id": request.population_id, "population_content_sha256": loaded.manifest["content_sha256"],
                  "filters": request.filters.normalized(), "definition_hash": definition_hash(request.population_id, request.filters),
                  "created_at": utc_now()}
        self.db.insert_cohort(cohort)
        return self.cohort(cohort["cohort_id"])

    def cohort(self, cohort_id: str) -> dict:
        c = self.db.cohort(cohort_id)
        if c is None:
            raise not_found("unknown_cohort", f"No cohort {cohort_id}")
        status, detail, preview = "valid", "The population this cohort was defined on is unchanged.", None
        try:
            loaded = self._load(c["population_id"])
            if loaded.manifest["content_sha256"] != c["population_content_sha256"]:
                status, detail = "population_changed", "The population's content differs from when the cohort was defined."
            else:
                preview = self.preview_cohort(c["population_id"], PopulationFilter(**c["filters"]))
        except Exception as exc:  # noqa: BLE001
            status, detail = "population_unavailable", getattr(exc, "message", str(exc))
        return {**c, "status": status, "status_detail": detail,
                "eligible_records": preview["eligible_records"] if preview else None,
                "eligible_weighted_population": preview["eligible_weighted_population"] if preview else None,
                "minors": preview["minors"] if preview else None,
                "samples": [{k: s[k] for k in ("sample_id", "config", "selected", "created_at")} for s in self.db.samples_for(cohort_id)]}

    def cohorts(self) -> dict:
        items = [self.cohort(c["cohort_id"]) for c in self.db.cohorts()]
        return {"items": items, "total": len(items)}

    def draw_sample(self, cohort_id: str, request: CohortSampleRequest) -> dict:
        c = self.cohort(cohort_id)
        if c["status"] != "valid":
            raise conflict("stale_cohort", c["status_detail"])
        loaded = self._load(c["population_id"])
        table = loaded.filtered(
            PopulationFilter(**c["filters"]),
            tuik_package_dir=self.settings.tuik_package_dir,
            repo_root=self.settings.repo_root,
        )
        config = request.model_dump()
        config_hash = canonical_hash({"cohort": c["definition_hash"], "population": c["population_content_sha256"], **config})
        existing = self.db.sample_by_config(cohort_id, config_hash)
        if existing:
            return existing
        ids = table["synthetic_id"].to_pylist()
        weights = table["population_weight"].to_pylist()
        if request.strata_field:
            if request.strata_field in table.column_names:
                strata = table[request.strata_field].to_pylist()
            else:
                strata = [
                    loaded.enriched_tags_for_row(
                        row,
                        tuik_package_dir=self.settings.tuik_package_dir,
                        repo_root=self.settings.repo_root,
                    ).get(request.strata_field)
                    for row in table.to_pylist()
                ]
        else:
            strata = None
        try:
            result = draw(ids, weights, request, strata)
        except SamplingError as exc:
            raise invalid(exc.code, str(exc)) from exc
        sample = {"sample_id": new_id("smp"), "cohort_id": cohort_id, "population_id": c["population_id"],
                  "config": config, "config_hash": config_hash, **result,
                  "members_sha256": canonical_hash([m["synthetic_id"] for m in result["members"]]), "created_at": utc_now()}
        return self.db.insert_sample(sample)

    def sample(self, sample_id: str) -> dict:
        s = self.db.sample(sample_id)
        if s is None:
            raise not_found("unknown_sample", f"No sample {sample_id}")
        return s

    def sample_personas(self, sample_id: str, offset: int, limit: int, visible_fields: list[str] | None = None) -> dict:
        s = self.sample(sample_id)
        loaded = self._load(s["population_id"])
        members = s["members"][offset:offset + limit]
        personas = []
        schema_meta = master_persona_schema_catalog()
        for m in members:
            rec = loaded.record(m["synthetic_id"])
            if rec is None:
                continue
            try:
                p = build_persona(rec, loaded.manifest, visible_fields)
            except ValueError as exc:
                raise invalid("invalid_persona_fields", str(exc)) from exc
            master = enrich_master_persona(
                rec,
                tuik_package_dir=self.settings.tuik_package_dir,
                repo_root=self.settings.repo_root,
                reference_year=loaded.manifest["reference_year"],
                seed=loaded.manifest["seed"],
            )
            personas.append({**{k: p[k] for k in ("persona_id", "synthetic_id", "province_code", "province_name", "model_visible",
                                                  "eligibility", "persona_card_sha256")},
                             "attributes": {a["field"]: a["display"] for a in p["attributes"]},
                             "master_highlights": master["highlights"],
                             "master_populated_parameters": master["populated_parameters"],
                             "master_total_parameters": master["total_parameters"],
                             "inclusion_probability": m["inclusion_probability"], "analysis_weight": m["analysis_weight"]})
        return {"sample_id": sample_id, "population_id": s["population_id"], "total": len(s["members"]), "offset": offset,
                "limit": limit, "items": personas, "template_version": TEMPLATE_VERSION,
                "master_schema": {
                    "schema_version": MASTER_SCHEMA_VERSION,
                    "total_parameters": schema_meta["total_parameters"],
                    "layer_counts": schema_meta["layer_counts"],
                    "domain_parameter_counts": schema_meta["domain_parameter_counts"],
                }}

    # ================================================================ experiments
    def create_experiment(self, definition: ExperimentDefinition) -> dict:
        if self.db.cohort(definition.cohort.cohort_id) is None:
            raise invalid("unknown_cohort", f"No cohort {definition.cohort.cohort_id}")
        if definition.environment.province_code:
            try:
                geo.normalize_code(definition.environment.province_code)
            except geo.UnknownProvince as exc:
                raise invalid("unknown_province", str(exc)) from exc
        if definition.persona.visible_fields is not None:
            bad = [f for f in definition.persona.visible_fields if f not in PERSON_FIELDS]
            if bad:
                raise invalid("invalid_persona_fields", f"Unknown persona fields: {bad}")
        exp = {"experiment_id": new_id("nex"), "definition": definition.model_dump(), "definition_hash": definition.definition_hash(),
               "definition_version": DEFINITION_VERSION, "created_at": utc_now()}
        self.db.insert_experiment(exp)
        return self.experiment(exp["experiment_id"])

    def experiment(self, experiment_id: str) -> dict:
        exp = self.db.experiment(experiment_id)
        if exp is None:
            raise not_found("unknown_experiment", f"No experiment {experiment_id}")
        plans = self.db.plans_for(experiment_id)
        return {**exp, "plans": [{k: p[k] for k in ("plan_hash", "created_at", "blockers", "warnings", "calls", "active_personas")}
                                 for p in plans],
                "runs": [self._run_view(r) for r in self.db.runs(experiment_id)]}

    def experiments(self) -> dict:
        items = []
        for exp in self.db.experiments():
            runs = self.db.runs(exp["experiment_id"])
            items.append({"experiment_id": exp["experiment_id"], "title": exp["definition"]["title"], "created_at": exp["created_at"],
                          "backend": exp["definition"]["model"]["backend"], "transport": exp["definition"]["model"]["transport"],
                          "model": exp["definition"]["model"]["model"], "cohort_id": exp["definition"]["cohort"]["cohort_id"],
                          "sample_size": exp["definition"]["cohort"]["sample_size"],
                          "latest_run": self._run_view(runs[0]) if runs else None, "run_count": len(runs)})
        return {"items": items, "total": len(items)}

    def _definition(self, experiment_id: str) -> tuple[dict, ExperimentDefinition]:
        exp = self.db.experiment(experiment_id)
        if exp is None:
            raise not_found("unknown_experiment", f"No experiment {experiment_id}")
        return exp, ExperimentDefinition(**exp["definition"])

    def _context(self, store: ControlStore | None, code: str, year: int, wanted: list[str]) -> tuple[list[dict], list[str]]:
        if not wanted:
            return [], []
        if store is None:
            return [], [f"Context indicators {wanted} are unavailable: control tables are not built."]
        env = province_environment(store, code, year)
        found = {e["indicator_id"]: e for entries in env["domains"].values() for e in entries}
        out, missing = [], []
        for ind in wanted:
            e = found.get(ind)
            if e and e["value"] is not None and e["value_status"] == "OBSERVED":
                out.append({"indicator_id": ind, "label": e["label"], "value": e["value"], "unit": e["unit"], "source_year": e["source_year"],
                            "source_period": e.get("source_period"), "source_ref": e["source_ref"]})
            else:
                missing.append(ind)
        notes = [f"{geo.province(code).name}: indicator(s) {missing} not available; omitted from the prompt (never invented)."] if missing else []
        return out, notes

    def _prepare_persona_prompt(self, d: ExperimentDefinition, rec: dict, p: dict, code: str, loaded, store: ControlStore | None) -> tuple[dict, str, str, list[str], dict]:
        """Prepare optional socioeconomic or 4-layer master persona card and merged environment context."""
        context, notes = self._context(store, code, loaded.manifest["reference_year"], d.environment.context_indicators)
        member_extra: dict = {}
        persona_out = p
        master_dom = getattr(d.persona, "master_domain", None)
        use_ledger = bool(getattr(d.persona, "include_budget_ledger", False))
        resolved_tuik = resolve_tuik_data_dir(self.settings.tuik_package_dir, self.settings.repo_root)
        active_tuik_dir = resolved_tuik or self.settings.tuik_package_dir
        master_obj: dict | None = None
        if master_dom or use_ledger:
            master_obj = enrich_master_persona(
                rec,
                tuik_package_dir=active_tuik_dir,
                repo_root=self.settings.repo_root,
                reference_year=loaded.manifest["reference_year"],
                seed=loaded.manifest["seed"],
            )
        if master_dom and master_obj is not None:
            mvals = master_obj["values"]
            member_extra = {
                "income_quintile": mvals.get("income_quintile"),
                "income_band": mvals.get("income_band"),
                "ses_score": mvals.get("ses_score"),
                "car_ownership": mvals.get("car_ownership"),
                "occupation_or_student_status": (
                    "retired_senior"
                    if mvals.get("concession_eligibility") == "65plus_free_law_4736"
                    else ("student" if mvals.get("student_status") != "not_student" else mvals.get("labour_status"))
                ),
                "concession_eligible": mvals.get("concession_eligibility") in ("65plus_free_law_4736", "student_concession"),
                "district_name": mvals.get("district_name"),
                "primary_commute_mode": mvals.get("primary_commute_mode"),
                "price_sensitivity": mvals.get("price_sensitivity"),
            }
            card = master_obj["domain_cards"].get(master_dom) or master_obj["domain_cards"]["transit_mobility"]
            persona_out = {**p, "socioeconomic_card": card}
        elif getattr(d.persona, "include_socioeconomic", False):
            se_table = load_provincial_socioeconomic_table(
                str(active_tuik_dir),
                reference_year=loaded.manifest["reference_year"],
            )
            prov_stats = se_table.get(str(code).zfill(2))
            enriched = enrich_resident_socioeconomic(rec, prov_stats=prov_stats, seed=loaded.manifest["seed"])
            member_extra = {
                k: enriched.get(k)
                for k in (
                    "income_quintile",
                    "income_band",
                    "ses_score",
                    "car_ownership",
                    "occupation_or_student_status",
                    "concession_eligible",
                )
            }
            card = "\n".join([
                "Socioeconomic & mobility context (REGIONAL_SURVEY_INFERENCE / rule-constrained, province-anchored):",
                f"- Income quintile: Q{enriched['income_quintile']} ({enriched['income_band']}, est. {enriched['estimated_monthly_disposable_income_try']:,.0f} TRY/mo)",
                f"- Socioeconomic index (SES): {enriched['ses_score']:.1f}",
                f"- Occupation / status: {enriched['occupation_or_student_status']}",
                f"- Household car access: {'Yes' if enriched['car_ownership'] else 'No'}",
                f"- Transit concession: {enriched['concession_reason']}",
            ])
            persona_out = {**p, "socioeconomic_card": card}
            econ_ctx = province_economic_prompt_context(
                active_tuik_dir,
                code,
                reference_year=loaded.manifest["reference_year"],
            )
            seen_ids = {c["indicator_id"] for c in context}
            context = [*context, *(c for c in econ_ctx if c["indicator_id"] not in seen_ids)]
        if use_ledger and master_obj is not None:
            ledger = compute_personal_budget_shock(
                master_obj["values"],
                parameters=[sp.model_dump() for sp in d.scenario.parameters],
                title=d.scenario.title,
                description=d.scenario.description,
            )
            member_extra["budget_shock_try"] = ledger["monthly_delta_try"]
            member_extra["budget_burden_pct"] = ledger["disposable_income_burden_pct"]
            existing_extra = persona_out.get("socioeconomic_card")
            merged_card = f"{existing_extra}\n\n{ledger['prompt_ledger_block']}" if existing_extra else ledger["prompt_ledger_block"]
            persona_out = {**persona_out, "socioeconomic_card": merged_card}
        system, user = render_prompts(d, persona_out, context, geo.province(code).name)
        return persona_out, system, user, notes, member_extra

    def plan(self, experiment_id: str) -> dict:
        exp, d = self._definition(experiment_id)
        cohort = self.cohort(d.cohort.cohort_id)
        blockers, warnings = [], []

        def block(code, message):
            blockers.append({"code": code, "message": message})

        if cohort["status"] != "valid":
            raise conflict("stale_cohort", cohort["status_detail"])
        sample = self.draw_sample(d.cohort.cohort_id, CohortSampleRequest(size=d.cohort.sample_size, method=d.cohort.sampling_method,
                                                                          seed=d.cohort.seed, strata_field=d.cohort.strata_field))
        loaded = self._load(cohort["population_id"])
        try:
            store = self.store()
        except Exception:  # noqa: BLE001
            store = None
        personas, ctx_notes, prompt_hashes, chars = [], [], [], 0
        first_prompt = None
        minors = 0
        unavailable_counts: dict[str, int] = {}
        ref = d.scenario_ref
        scope_counts: dict[str, int] = {}
        outside_provinces: set[str] = set()
        build_selected = experiment_persona_builder(loaded, d.persona)
        for m in sample["members"]:
            rec = loaded.record(m["synthetic_id"])
            p = build_selected(m["synthetic_id"])
            if not p["eligibility"]["adult"]:
                minors += 1
            for a in p["attributes"]:
                if a["status"] == "unavailable" and (d.persona.visible_fields is None or a["field"] in d.persona.visible_fields) \
                        and a["field"] in DEFAULT_VISIBLE:
                    unavailable_counts[a["field"]] = unavailable_counts.get(a["field"], 0) + 1
            if ref is not None:
                for issue in scenario_scope_issues(ref, rec):
                    scope_counts[issue] = scope_counts.get(issue, 0) + 1
                    if issue == "province_outside_scope":
                        outside_provinces.add(rec["province_code"])
            code = d.environment.province_code or rec["province_code"]
            p, system, user, notes, _ = self._prepare_persona_prompt(d, rec, p, code, loaded, store)
            ctx_notes.extend(n for n in notes if n not in ctx_notes)
            paraphrase_variants = getattr(d.model, "paraphrase_variants", 1)
            variants = render_paraphrased_prompts(system, user, paraphrase_count=paraphrase_variants)
            chars += sum(len(vs) + len(vu) for _, vs, vu in variants)
            hash_entry = {
                "synthetic_id": rec["synthetic_id"],
                "system_sha256": sha256_bytes(system.encode()),
                "user_sha256": sha256_bytes(user.encode()),
            }
            if paraphrase_variants > 1:
                hash_entry["paraphrase_hashes"] = [
                    {"paraphrase_index": p_idx, "system_sha256": sha256_bytes(vs.encode()), "user_sha256": sha256_bytes(vu.encode())}
                    for p_idx, vs, vu in variants
                ]
            prompt_hashes.append(hash_entry)
            if first_prompt is None:
                first_prompt = {"synthetic_id": rec["synthetic_id"], "system": system, "user": user}
            personas.append({"persona_id": p["persona_id"], "synthetic_id": rec["synthetic_id"], "province_code": rec["province_code"],
                             "age_group": rec["age_group"], "sex": rec["sex"], "adult": p["eligibility"]["adult"],
                             "model_visible_fields": p["model_visible_fields"], "analysis_weight": m["analysis_weight"]})
            if d.environment.province_code and rec["province_code"] != d.environment.province_code:
                note = (f"Environment is {geo.province(d.environment.province_code).name}, but some personas live in other provinces.")
                if note not in warnings:
                    warnings.append(note)
        n = len(personas)
        if ref is not None:
            scope = ", ".join(f"{geo.province(c).name} ({c})" for c in ref.province_codes or []) or "any province"
            if scope_counts.get("province_outside_scope"):
                found = ", ".join(f"{geo.province(c).name} ({c})" for c in sorted(outside_provinces))
                block("scenario_province_mismatch",
                      f"Scenario '{ref.scenario_id}' applies to {scope}, but {scope_counts['province_outside_scope']} sampled "
                      f"persona(s) live in {found}. Restrict the cohort to the scenario's provinces.")
            if d.environment.province_code and ref.province_codes and d.environment.province_code not in ref.province_codes:
                block("scenario_environment_mismatch",
                      f"Environment province {d.environment.province_code} is outside scenario '{ref.scenario_id}' scope ({scope}).")
            if scope_counts.get("age_outside_scope"):
                block("scenario_age_mismatch",
                      f"{scope_counts['age_outside_scope']} sampled persona(s) are outside the scenario's age range "
                      f"({ref.minimum_age if ref.minimum_age is not None else 0}-{ref.maximum_age if ref.maximum_age is not None else 'any'}).")
            for missing in ("province_missing", "age_missing"):
                if scope_counts.get(missing):
                    block(f"scenario_{missing}", f"{scope_counts[missing]} sampled persona(s) lack the value needed to check "
                                                 f"scenario scope ({missing.split('_')[0]}); they are never assumed eligible.")
            for ref_attr, label in (
                ("sexes", "sex"),
                ("marital_statuses", "marital_status"),
                ("education_levels", "education_level"),
                ("urbanicities", "urbanicity"),
            ):
                allowed_vals = getattr(ref, ref_attr, None)
                if scope_counts.get(f"{label}_outside_scope"):
                    block(
                        f"scenario_{label}_mismatch",
                        f"Scenario '{ref.scenario_id}' restricts {label} to {allowed_vals}, "
                        f"but {scope_counts[f'{label}_outside_scope']} sampled persona(s) are outside scope.",
                    )
                if scope_counts.get(f"{label}_missing"):
                    block(
                        f"scenario_{label}_missing",
                        f"{scope_counts[f'{label}_missing']} sampled persona(s) lack {label} needed to check "
                        f"scenario scope; they are never assumed eligible.",
                    )
            missing_req_attrs = sorted(
                issue.split(":", 1)[1]
                for issue in scope_counts
                if issue.startswith("required_attribute_missing:") and scope_counts[issue] > 0
            )
            if missing_req_attrs:
                counts_desc = ", ".join(
                    f"{attr} ({scope_counts[f'required_attribute_missing:{attr}']} persona(s))"
                    for attr in missing_req_attrs
                )
                block(
                    "scenario_required_attribute_missing",
                    f"Scenario '{ref.scenario_id}' requires attribute(s) missing or unavailable in the sampled cohort: "
                    f"{counts_desc}. Missing required attributes are never assumed eligible.",
                )
            if ref.unenforced_filters:
                block("scenario_filters_unenforced",
                      f"Scenario '{ref.scenario_id}' targets {ref.unenforced_filters}, which this runtime cannot enforce.")
        param_issues = scenario_parameter_issues(d)
        if param_issues:
            block("scenario_parameter_inconsistency", " ".join(param_issues))
        paraphrase_variants = getattr(d.model, "paraphrase_variants", 1)
        planned_calls = n * d.execution.repetitions * paraphrase_variants
        max_calls = planned_calls * d.execution.max_attempts
        if n > self.settings.max_agents_per_run:
            block("too_many_agents", f"{n} active personas exceed this installation's limit of {self.settings.max_agents_per_run} per run "
                                     "(SOCIETYTWIN_MAX_AGENTS, at most 1000).")
        if min(d.execution.max_calls, max_calls) > self.settings.max_calls_per_run:
            block("calls_exceed_installation_limit",
                  f"This run may make up to {min(d.execution.max_calls, max_calls)} backend calls; the installation allows "
                  f"{self.settings.max_calls_per_run} per run (SOCIETYTWIN_MAX_CALLS).")
        if d.execution.max_calls < planned_calls:
            block("call_cap_below_plan", f"The call cap ({d.execution.max_calls}) is below the {planned_calls} calls needed without retries.")
        elif d.execution.max_calls < max_calls:
            warnings.append(f"Retries can need up to {max_calls} calls; the run stops at the cap of {d.execution.max_calls}.")
        if d.task.adult_only and minors:
            block("minors_in_adult_task", f"{minors} sampled record(s) are under {ADULT_AGE}. Add 'adult_only' (or an age minimum ≥ "
                                          f"{ADULT_AGE}) to the cohort filters; children are never used for adult tasks.")
        backend = d.model.backend
        live = backend in ("matraix", "native_async") and d.model.transport == "live"
        is_local_free_model = bool(
            backend == "native_async"
            and d.model.model
            and d.model.model.split("/", 1)[0].lower() in ("vllm", "ollama")
        )
        prices = load_prices(self.settings.model_price_table)
        tokens_in = math.ceil(chars / 4) if n else 0
        if backend == "stub":
            cost, cost_basis = 0.0, "No provider calls (stub backend)."
            warnings.append(STUB_NOTICE)
        elif backend == "calibrated_logit":
            cost, cost_basis = 0.0, "No external provider calls (in-process calibrated Turkish multinomial logit backend)."
        elif backend == "local_qlora":
            cost, cost_basis = 0.0, "Zero external API cost (in-process local Turkish QLoRA Prefix-Trie adapter)."
            _, _, _, ql_err = resolve_local_qlora_spec(self.settings.state_dir, d.model.model)
            if ql_err:
                block("local_qlora_unavailable", ql_err)
            if d.task.response_type == "free_text" or len(d.task.options) < 2:
                block("local_qlora_task_unsupported", "local_qlora Prefix-Trie scoring requires a single_choice task with >= 2 options.")
        elif not live:
            if backend == "native_async":
                cost, cost_basis = 0.0, "No provider calls (native async fake transport)."
                warnings.append("Native async fake transport: offline deterministic structured preview, not a model prediction.")
            else:
                cost, cost_basis = 0.0, "No provider calls (MatrAIx fake transport)."
                warnings.append("MatrAIx fake transport: answers are MatrAIx's schema-valid placeholders, identical for every persona.")
        else:
            price = prices.get(d.model.model or "")
            if price:
                cost = (tokens_in * d.execution.repetitions * price["input_per_mtok"]
                        + planned_calls * d.model.max_output_tokens * price["output_per_mtok"]) / 1e6
                cost_basis = (f"Upper bound from the configured price table ({price.get('source', 'source not stated')}, "
                              f"{price.get('as_of', 'date not stated')}): input ≈ characters ÷ 4, output = max_output_tokens per call.")
                if d.execution.max_cost_usd is not None and cost > d.execution.max_cost_usd:
                    block("cost_cap_exceeded",
                          f"Estimated upper-bound cost (${cost:.4f}) exceeds max_cost_usd (${d.execution.max_cost_usd:.4f}).")
            elif is_local_free_model:
                cost = 0.0
                cost_basis = "Zero external API cost (local vLLM / Ollama OpenAI-compatible inference server)."
            else:
                cost, cost_basis = None, "Unknown: no verified price for this model is configured (SOCIETYTWIN_MODEL_PRICES)."
                if d.execution.max_cost_usd is not None:
                    block("cost_cap_unenforceable", "A cost cap is set but the cost cannot be estimated without a configured price table.")
                elif not self.settings.allow_unpriced_live_runs:
                    # Paid calls of unknown cost need an explicit installation opt-in; a warning alone is not a safeguard.
                    block("price_unknown_for_live_run",
                          "No verified price for this model is configured, so the provider cost cannot be bounded. Configure "
                          "SOCIETYTWIN_MODEL_PRICES, or opt in explicitly with SOCIETYTWIN_ALLOW_UNPRICED_LIVE=1.")
                else:
                    warnings.append("No cost cap and no price table: the provider cost of this run is unknown in advance.")
            installation_cap = self.settings.max_cost_usd_per_run
            if installation_cap is not None:
                if cost is None:
                    block("installation_cost_cap_unenforceable",
                          f"The installation caps runs at ${installation_cap:.2f} (SOCIETYTWIN_MAX_COST_USD) but this run's cost "
                          "cannot be estimated without a price for the model.")
                elif cost > installation_cap:
                    block("installation_cost_cap_exceeded",
                          f"Estimated upper-bound cost (${cost:.4f}) exceeds the installation cap (${installation_cap:.2f}).")
        if backend == "matraix":
            status = self.runtime.national_status()
            if not status["available"]:
                block("runtime_unavailable", "; ".join(status["reasons"]))
        if live:
            if not self.settings.live_execution_enabled:
                block("live_execution_disabled", "Live provider execution is disabled (SOCIETYTWIN_ENABLE_LIVE_EXECUTION is not set).")
            req_envs = provider_env_names(d.model.model)
            if req_envs and not credentials_for(d.model.model):
                block("credentials_missing", f"No key for this provider in the API server's environment ({', '.join(req_envs)}).")
        for field, count in sorted(unavailable_counts.items()):
            warnings.append(f"{field} has no source for {count} of {n} personas; it is not shown to the model for them.")
        profiles = loaded.manifest["profiles"]
        for method in sorted({p["fields"].get("marital_status", {}).get("method", "") for p in profiles.values()
                              if p["fields"].get("marital_status", {}).get("evidence") == Evidence.MARGINAL_INFERENCE}):
            if _age_seeded(profiles):
                warnings.append("Marital status and education follow the national age × sex structure (age seed, calibration "
                                "year {}), fitted to each province's official margins; province-specific age patterns are not "
                                "observed.".format(loaded.manifest.get("source_versions", {}).get("age_seeds", {}).get("calibration_year")))
                break
            if method == "national_age_marital_seed_v1":
                warnings.append("Experimental marital model: national broad-age (15-24 / 25+) associations are transferred "
                                "to Ankara and fitted to official margins. Finer age relationships and Ankara joint realism "
                                "are unverified; nearest-tenth rounding is assumed, not confirmed.")
            else:
                warnings.append("This population is NOT age-calibrated: marital status and education are inferred conditional "
                                "on sex only, so their relationship with age is lost (held-out error is large; see Validation). "
                                "Generate a new population after building the national age seed.")
        if d.execution.repetitions > 1 and d.model.temperature == 0:
            warnings.append("Repetitions at temperature 0 may return identical answers; repetition variance is not informative then.")
        warnings.extend(ctx_notes)
        plan = {
            "experiment_id": experiment_id, "definition_hash": exp["definition_hash"],
            "population_id": loaded.population_id, "population_content_sha256": loaded.manifest["content_sha256"],
            "cohort_id": cohort["cohort_id"], "cohort_definition_hash": cohort["definition_hash"],
            "sample_id": sample["sample_id"], "sample_members_sha256": sample["members_sha256"],
            "eligible_records": sample["eligible_records"], "eligible_weighted_population": sample["eligible_weighted_population"],
            "selected_records": sample["selected"], "active_personas": n, "minors_in_sample": minors,
            "calls": {"planned": planned_calls, "maximum_with_retries": max_calls, "cap": d.execution.max_calls,
                      "provider_calls_expected": planned_calls if live else 0},
            "tokens": {"input_estimate_per_repetition": tokens_in, "method": "Characters ÷ 4 heuristic over rendered prompts; not a tokenizer.",
                       "max_output_tokens_per_call": d.model.max_output_tokens},
            "cost": {"estimate_usd": cost, "basis": cost_basis, "cap_usd": d.execution.max_cost_usd},
            "installation_limits": {"max_agents_per_run": self.settings.max_agents_per_run,
                                    "max_calls_per_run": self.settings.max_calls_per_run,
                                    "max_cost_usd_per_run": self.settings.max_cost_usd_per_run,
                                    "unpriced_live_runs_allowed": self.settings.allow_unpriced_live_runs},
            "backend": {"backend": backend, "transport": d.model.transport, "model": d.model.model, "temperature": d.model.temperature,
                        "seed": d.model.seed},
            "personas": personas, "prompt_hashes": prompt_hashes, "example_prompt": first_prompt,
            "persona_template_version": TEMPLATE_VERSION, "prompt_template_version": PROMPT_TEMPLATE_VERSION,
            "visible_fields_policy": (d.persona.field_selection.required + d.persona.field_selection.optional
                                      if d.persona.field_selection is not None
                                      else d.persona.visible_fields or list(DEFAULT_VISIBLE)),
            "blockers": blockers, "warnings": warnings, "executable": not blockers,
        }
        if ref is not None:
            plan["scenario_ref"] = ref.model_dump()
        plan["plan_hash"] = canonical_hash(plan)
        plan["created_at"] = utc_now()
        self.db.insert_plan(plan)
        return plan

    # ================================================================ runs
    def start_run(self, experiment_id: str, plan_hash: str, idempotency_key: str) -> dict:
        exp, d = self._definition(experiment_id)
        plan = self.db.plan(plan_hash)
        if plan is None or plan["experiment_id"] != experiment_id:
            raise not_found("unknown_plan", "No such reviewed plan for this experiment.")
        if plan["blockers"]:
            raise conflict("plan_blocked", "This plan has blockers and cannot run.", {"blockers": plan["blockers"]})
        if plan["definition_hash"] != exp["definition_hash"]:
            raise conflict("stale_plan", "The experiment definition differs from the reviewed plan.")
        try:
            run, created = self.db.create_run({"run_id": new_id("run"), "experiment_id": experiment_id, "plan_hash": plan_hash,
                                               "kind": "execute", "idempotency_key": idempotency_key})
        except ValueError as exc:
            raise conflict("plan_already_ran", str(exc)) from exc
        if created and d.model.backend in ("stub", "calibrated_logit", "local_qlora", "native_async"):
            self.execute_run(run["run_id"], worker_id="inline")  # executes offline/async natively in request
        return {"run": self._run_view(self.db.run(run["run_id"])), "created": created}

    def replay(self, run_id: str, idempotency_key: str) -> dict:
        source = self.db.run(run_id)
        if source is None:
            raise not_found("unknown_run", f"No run {run_id}")
        if source["state"] not in ("completed", "completed_with_errors"):
            raise conflict("not_replayable", "Only completed runs can be replayed from the cache.")
        run, created = self.db.create_run({"run_id": new_id("run"), "experiment_id": source["experiment_id"], "plan_hash": source["plan_hash"],
                                           "kind": "replay", "replay_of": run_id, "idempotency_key": idempotency_key})
        if created:
            self.execute_run(run["run_id"], worker_id="inline")
        return {"run": self._run_view(self.db.run(run["run_id"])), "created": created}

    def claim_and_run(self, worker_id: str) -> bool:
        run = self.db.claim_next(worker_id)
        if run is None:
            return False
        self._execute_claimed(run, worker_id)
        return True

    def execute_run(self, run_id: str, worker_id: str) -> None:
        if not self.db.claim(run_id, worker_id):
            return
        self._execute_claimed(self.db.run(run_id), worker_id)

    def _execute_claimed(self, run: dict, worker_id: str) -> None:
        run_id = run["run_id"]
        try:
            with self._run_lock:
                self._execute(run)
        except Exception as exc:  # noqa: BLE001 - every failure is recorded on the run
            self.db.finish(run_id, "failed", None, "run_error", redact(f"{type(exc).__name__}: {getattr(exc, 'message', exc)}", max_length=600))

    def _execute(self, run: dict) -> None:
        exp, d = self._definition(run["experiment_id"])
        plan = self.db.plan(run["plan_hash"])
        loaded = self._load(plan["population_id"])
        if loaded.manifest["content_sha256"] != plan["population_content_sha256"]:
            raise RuntimeError("The population changed after the plan was reviewed.")
        sample = self.sample(plan["sample_id"])
        if sample["members_sha256"] != plan["sample_members_sha256"]:
            raise RuntimeError("The cohort sample differs from the reviewed plan.")
        try:
            store = self.store()
        except Exception:  # noqa: BLE001
            store = None
        run_dir = self.settings.national_runs_dir / run["run_id"]
        run_dir.mkdir(parents=True, exist_ok=False)
        requests, members = [], {}
        build_selected = experiment_persona_builder(loaded, d.persona)
        paraphrase_variants = getattr(d.model, "paraphrase_variants", 1)
        for m in sample["members"]:
            rec = loaded.record(m["synthetic_id"])
            p = build_selected(m["synthetic_id"])
            code = d.environment.province_code or rec["province_code"]
            p, system, user, _, member_extra = self._prepare_persona_prompt(d, rec, p, code, loaded, store)
            if d.scenario_ref is not None:
                issues = scenario_scope_issues(d.scenario_ref, rec)
                if issues or d.scenario_ref.unenforced_filters:
                    raise RuntimeError(f"Scenario '{d.scenario_ref.scenario_id}' scope violated during execution: {issues or d.scenario_ref.unenforced_filters}")
            param_issues = scenario_parameter_issues(d)
            if param_issues:
                raise RuntimeError(f"Scenario parameter inconsistency during execution: {' '.join(param_issues)}")
            etags = loaded.enriched_tags_for_row(
                rec,
                tuik_package_dir=self.settings.tuik_package_dir,
                repo_root=self.settings.repo_root,
            )
            members[rec["synthetic_id"]] = {
                **etags,
                **{f: rec.get(f, etags.get(f)) for f in GROUPABLE},
                "age": rec.get("age"),
                **member_extra,
                "analysis_weight": m["analysis_weight"],
            }
            variants = render_paraphrased_prompts(system, user, paraphrase_count=paraphrase_variants)
            for k in range(1, d.execution.repetitions + 1):
                for p_idx, vs, vu in variants:
                    req_key = f"{p['persona_id']}:{k}" if paraphrase_variants == 1 else f"{p['persona_id']}:{k}:p{p_idx}"
                    requests.append(CallRequest(req_key, p, k, 1, vs, vu, paraphrase_index=p_idx))
        hashes = {h["synthetic_id"]: h for h in plan["prompt_hashes"]}
        for r in requests:
            h = hashes.get(r.persona["synthetic_id"])
            if not h:
                raise RuntimeError("Rendered prompts differ from the reviewed plan (inputs changed); review a new plan.")
            if r.paraphrase_index == 0:
                exp_sys, exp_usr = h["system_sha256"], h["user_sha256"]
            else:
                ph = next((x for x in (h.get("paraphrase_hashes") or []) if x["paraphrase_index"] == r.paraphrase_index), None)
                if ph is None:
                    raise RuntimeError("Rendered paraphrase prompt missing from reviewed plan.")
                exp_sys, exp_usr = ph["system_sha256"], ph["user_sha256"]
            if exp_sys != sha256_bytes(r.system.encode()) or exp_usr != sha256_bytes(r.user.encode()):
                raise RuntimeError("Rendered prompts differ from the reviewed plan (inputs changed); review a new plan.")
        prices = load_prices(self.settings.model_price_table)
        if run["kind"] == "replay":
            backend = ReplayBackend(d, self.db.cache_get)
        elif d.model.backend == "stub":
            backend = StubBackend(d)
        elif d.model.backend == "calibrated_logit":
            backend = CalibratedLogitBackend(d, members=members)
        elif d.model.backend == "local_qlora":
            backend = LocalQLoRABackend(d, state_dir=self.settings.state_dir)
        elif d.model.backend == "native_async":
            live = d.model.transport == "live"
            if live and not self.settings.live_execution_enabled:
                raise RuntimeError("Live execution is disabled.")
            req_envs = provider_env_names(d.model.model)
            if live and req_envs and not credentials_for(d.model.model):
                raise RuntimeError("Provider credentials are missing.")
            backend = NativeRouterBackend(
                d,
                run_dir=run_dir,
                prices=prices,
                temperature_scale=d.model.temperature_scale or 1.0,
            )
        else:
            live = d.model.transport == "live"
            if live and not self.settings.live_execution_enabled:
                raise RuntimeError("Live execution is disabled.")
            creds = credentials_for(d.model.model) if live else {}
            if live and not creds:
                raise RuntimeError("Provider credentials are missing.")
            backend = MatraixBackend(d, self.runtime, run_dir, self.settings, creds)
        outcome = execute(d, requests, backend, prices,
                          None if run["kind"] == "replay" else self.db.cache_put)
        self.db.insert_responses(run["run_id"], outcome.responses)
        finals = [r for r in outcome.responses if r["is_final"]]
        option_ids = [o.id for o in d.task.options]
        eff_reps = max(1, d.execution.repetitions * paraphrase_variants)
        epistemic_conf = None
        if d.scenario_ref is not None:
            try:
                from scenarios.adapter import get_scenario, scenario_dirs_for_state
                from scenarios.compiler import assess_prompt_confidence

                search_dirs, _ = scenario_dirs_for_state(self.settings.state_dir)
                sc_obj = get_scenario(d.scenario_ref.scenario_id, custom_dirs=search_dirs)
                epistemic_conf = (
                    sc_obj.policy.parameters.custom_details.get("confidence_assessment")
                    or assess_prompt_confidence(sc_obj)
                )
            except (KeyError, OSError, ValueError):
                epistemic_conf = None
        cohort_row = self.db.cohort(plan["cohort_id"])
        poststrat_frame = (
            build_target_poststrat_frame(
                loaded.filtered(
                    PopulationFilter(**cohort_row["filters"]),
                    tuik_package_dir=self.settings.tuik_package_dir,
                    repo_root=self.settings.repo_root,
                )
            )
            if cohort_row is not None
            else None
        )
        agg = aggregate(
            finals,
            members,
            option_ids,
            eff_reps,
            scenario_id=d.scenario_ref.scenario_id if d.scenario_ref else None,
            epistemic_confidence=epistemic_conf,
            poststrat_frame=poststrat_frame,
        )
        three_engine_cmp = None
        if d.task.response_type == "single_choice" and option_ids:
            # Pair modal/first final choice per member with Rule and Logit baselines on identical cohort
            by_sid: dict[str, str | None] = {}
            for row in finals:
                if row["status"] == "ok" and row["synthetic_id"] not in by_sid:
                    by_sid[row["synthetic_id"]] = row.get("choice")
            ordered_sids = list(members.keys())
            tariff_pct = next((p.value for p in d.scenario.parameters if p.name == "tariff_change_percent" and isinstance(p.value, (int, float))), None)
            three_engine_cmp = compare_three_engines(
                [members[sid] for sid in ordered_sids],
                option_ids,
                [by_sid.get(sid) for sid in ordered_sids],
                tariff_change_pct=float(tariff_pct) if tariff_pct is not None else None,
                engine_label=backend.name,
                temperature=d.model.temperature_scale or 1.0,
            )
        ok = agg["valid_responses"]
        state = ("budget_stopped" if outcome.budget_stopped else "completed" if ok == len(finals) and finals
                 else "completed_with_errors" if ok else "failed")
        usage = {"input_tokens": _sum(r["input_tokens"] for r in outcome.responses),
                 "output_tokens": _sum(r["output_tokens"] for r in outcome.responses),
                 "cost_usd": _sum(r["cost_usd"] for r in outcome.responses),
                 "latency_ms_mean": _mean([r["latency_ms"] for r in outcome.responses if r["latency_ms"] is not None])}
        summary = {"backend": backend.name, "backend_label": backend.label, "calls_attempted": outcome.calls_attempted,
                   "provider_calls": outcome.provider_calls, "personas": len(members), "final_responses": len(finals),
                   "valid_responses": ok, "status_counts": agg["status_counts"], "usage": usage, "errors": outcome.errors[:20],
                   "overall": agg["overall"], "three_engine_comparison": three_engine_cmp}
        manifest = self._run_manifest(run, exp, d, plan, loaded, sample, backend, summary, store)
        (run_dir / "manifest.json").write_text(dumps(manifest, indent=1) + "\n", encoding="utf-8")
        with (run_dir / "responses.jsonl").open("w", encoding="utf-8") as handle:
            for row in outcome.responses:
                handle.write(dumps(row) + "\n")
        summary["manifest_rel"] = (run_dir / "manifest.json").relative_to(self.settings.state_dir).as_posix()
        if state == "completed":
            self.db.finish(run["run_id"], state, summary)
        else:
            detail = f"{len(finals) - ok} of {len(finals)} final responses are not valid." if finals else "No responses were produced."
            self.db.finish(run["run_id"], state, summary, state, detail)

    def _run_manifest(self, run, exp, d, plan, loaded, sample, backend, summary, store) -> dict:
        m = loaded.manifest
        return {
            "run_id": run["run_id"], "kind": run["kind"], "replay_of": run.get("replay_of"), "experiment_id": exp["experiment_id"],
            "created_at": run["created_at"], "finished_at": utc_now(), "runner_version": RUNNER_VERSION,
            "code_version": code_version(self.settings.repo_root),
            "population": {"population_id": m["population_id"], "content_sha256": m["content_sha256"], "seed": m["seed"],
                           "generator_version": m["generator_version"], "reference_year": m["reference_year"],
                           "synthetic_size": m["synthetic_size"]},
            "cohort": self.db.cohort(plan["cohort_id"]), "sample": {k: sample[k] for k in ("sample_id", "config", "members_sha256",
                                                                                         "eligible_records", "selected", "algorithm_version")},
            "persona_template_version": TEMPLATE_VERSION, "prompt_template_version": PROMPT_TEMPLATE_VERSION,
            "experiment_definition": exp["definition"], "definition_hash": exp["definition_hash"], "plan_hash": plan["plan_hash"],
            "scenario_ref": d.scenario_ref.model_dump() if d.scenario_ref is not None else None,
            "model": d.model.model_dump(), "backend": backend.name, "backend_label": backend.label,
            "source_versions": {"controls_fingerprint": store.fingerprint if store else None,
                                "sources": m["source_versions"]["sources"]},
            "reference_years": {"population": m["reference_year"],
                                "source_years": {p: prof.get("source_years") for p, prof in m["profiles"].items()}},
            "summary": summary,
            "reproduction": "Replay serves the cached responses of this run for identical prompts (exact). A fresh run with the same "
                            "definition re-draws the same sample and prompts; model outputs may differ.",
        }

    def _run_view(self, run: dict | None) -> dict | None:
        if run is None:
            return None
        summary = run.get("summary") or {}
        return {k: run.get(k) for k in ("run_id", "experiment_id", "plan_hash", "kind", "replay_of", "state", "created_at",
                                        "started_at", "finished_at", "error_code", "error_message")} | {
            "backend": summary.get("backend"), "backend_label": summary.get("backend_label"),
            "personas": summary.get("personas"), "valid_responses": summary.get("valid_responses"),
            "final_responses": summary.get("final_responses"), "calls_attempted": summary.get("calls_attempted"),
            "provider_calls": summary.get("provider_calls"), "usage": summary.get("usage"),
            "status_counts": summary.get("status_counts")}

    def run(self, run_id: str) -> dict:
        run = self.db.run(run_id)
        if run is None:
            raise not_found("unknown_run", f"No run {run_id}")
        exp, d = self._definition(run["experiment_id"])
        plan = self.db.plan(run["plan_hash"])
        manifest = None
        rel = (run.get("summary") or {}).get("manifest_rel")
        if rel and (self.settings.state_dir / rel).is_file():
            manifest = json.loads((self.settings.state_dir / rel).read_text(encoding="utf-8"))
        cohort = self.db.cohort(d.cohort.cohort_id)
        return {"run": self._run_view(run), "title": d.title, "definition": exp["definition"], "cohort": cohort,
                "plan": {k: plan[k] for k in ("plan_hash", "active_personas", "eligible_records", "eligible_weighted_population",
                                             "calls", "cost", "warnings", "population_id", "sample_id", "visible_fields_policy",
                                             "persona_template_version", "prompt_template_version")},
                "manifest": manifest, "is_stub": (run.get("summary") or {}).get("backend") == "stub",
                "is_placeholder": d.model.transport == "fake" and d.model.backend not in ("calibrated_logit", "local_qlora"),
                "label": "Synthetic personas and AI-generated responses. Not real people. Not a prediction of real behaviour."}

    def run_responses(self, run_id: str, final_only: bool, offset: int, limit: int) -> dict:
        if self.db.run(run_id) is None:
            raise not_found("unknown_run", f"No run {run_id}")
        rows = self.db.responses(run_id, final_only)
        return {"run_id": run_id, "total": len(rows), "offset": offset, "limit": limit, "items": rows[offset:offset + limit]}

    def run_text_summary(self, run_id: str) -> dict:
        run = self.db.run(run_id)
        if run is None:
            raise not_found("unknown_run", f"No run {run_id}")
        exp, d = self._definition(run["experiment_id"])
        rows = self.db.responses(run_id, final_only=True)
        agg = None
        try:
            agg = self.run_aggregate(run_id, [], 10)
        except Exception:
            pass
        from scenarios.summary import generate_result_text_summary
        is_live_exp = d.model.transport == "live" and d.model.backend in ("matraix", "native_async")
        allow_llm = bool(self.settings.live_execution_enabled and is_live_exp)
        return generate_result_text_summary(exp["definition"], rows, agg, allow_llm=allow_llm)

    def run_aggregate(self, run_id: str, group_by: list[str], min_group: int) -> dict:
        run = self.db.run(run_id)
        if run is None:
            raise not_found("unknown_run", f"No run {run_id}")
        _, d = self._definition(run["experiment_id"])
        plan = self.db.plan(run["plan_hash"])
        sample = self.sample(plan["sample_id"])
        loaded = self._load(plan["population_id"])
        members = {}
        for m in sample["members"]:
            rec = loaded.record(m["synthetic_id"])
            etags = loaded.enriched_tags_for_row(
                rec,
                tuik_package_dir=self.settings.tuik_package_dir,
                repo_root=self.settings.repo_root,
            )
            members[m["synthetic_id"]] = {
                **etags,
                **{f: rec.get(f, etags.get(f)) for f in GROUPABLE},
                "analysis_weight": m["analysis_weight"],
            }
        finals = self.db.responses(run_id, final_only=True)
        eff_reps = max(1, d.execution.repetitions * getattr(d.model, "paraphrase_variants", 1))
        cohort_row = self.db.cohort(plan["cohort_id"])
        poststrat_frame = (
            build_target_poststrat_frame(
                loaded.filtered(
                    PopulationFilter(**cohort_row["filters"]),
                    tuik_package_dir=self.settings.tuik_package_dir,
                    repo_root=self.settings.repo_root,
                )
            )
            if cohort_row is not None
            else None
        )
        try:
            out = aggregate(
                finals,
                members,
                [o.id for o in d.task.options],
                eff_reps,
                group_by,
                min_group,
                scenario_id=d.scenario_ref.scenario_id if d.scenario_ref else None,
                poststrat_frame=poststrat_frame,
            )
        except ValueError as exc:
            raise invalid("invalid_group_by", str(exc)) from exc
        out["options"] = [o.model_dump() for o in d.task.options]
        out["is_stub"] = (run.get("summary") or {}).get("backend") == "stub"
        out["is_placeholder"] = d.model.transport == "fake" and d.model.backend not in ("calibrated_logit", "local_qlora")
        out["three_engine_comparison"] = (run.get("summary") or {}).get("three_engine_comparison")
        return out

    def runs(self) -> dict:
        items = []
        for r in self.db.runs():
            exp = self.db.experiment(r["experiment_id"])
            items.append({**self._run_view(r), "title": exp["definition"]["title"] if exp else None})
        return {"items": items, "total": len(items)}

    def recover(self) -> list[str]:
        return self.db.recover_interrupted()

    # ================================================================ overview / capabilities
    def overview(self) -> dict:
        controls = self.controls_status()
        pops = self.list_populations()
        latest = self.runs()["items"][:1]
        cohorts = self.db.cohorts()
        personas = sum((r.get("personas") or 0) for r in self.runs()["items"] if r["state"] in ("completed", "completed_with_errors"))
        geo_info = self.geography(population_id=pops["default_population_id"]) if pops["default_population_id"] else self.geography()
        return {"controls": {"status": controls["status"], "built_at": controls.get("built_at"),
                             "tables": [t["table_id"] for t in controls.get("tables", [])]},
                "populations": pops["items"][:5], "default_population_id": pops["default_population_id"],
                "provinces_with_population_controls": geo_info["provinces_with_population_controls"],
                "province_count": geo_info["province_count"], "saved_cohorts": len(cohorts),
                "experiments": len(self.db.experiments()), "personas_used_in_completed_runs": personas,
                "latest_run": latest[0] if latest else None}

    def capabilities(self) -> dict:
        from scenarios.university_llm import check_university_llm_availability

        status = self.runtime.national_status()
        live_reasons = []
        if not self.settings.live_execution_enabled:
            live_reasons.append("Disabled (SOCIETYTWIN_ENABLE_LIVE_EXECUTION is not set).")
        if not status["available"]:
            live_reasons.extend(status["reasons"])
        keys = {p: any(os.environ.get(n) for n in provider_env_names(f"{p}/x")) for p in ("anthropic", "openai", "gemini")}
        local_providers = {p: bool(os.environ.get(f"{p.upper()}_BASE_URL")) for p in ("vllm", "ollama")}
        model_provider_configured = {**keys, "google": keys["gemini"], **local_providers}
        native_live_reasons = ([] if self.settings.live_execution_enabled else ["Disabled (SOCIETYTWIN_ENABLE_LIVE_EXECUTION is not set)."])
        local_qlora_state_dir = Path(self.settings.state_dir)
        local_qlora_adapters = list_trained_local_qlora_adapters(local_qlora_state_dir)
        _, _, _, local_qlora_reason = resolve_local_qlora_spec(local_qlora_state_dir)
        uni_llm_ok, uni_llm_reason = check_university_llm_availability(
            live_execution_enabled=self.settings.live_execution_enabled,
            model="gemini/gemini-2.5-flash" if (keys.get("gemini") and not keys.get("openai")) else "openai/gpt-4o-mini",
        )
        return {"backends": {"stub": {"available": True, "reasons": [], "note": STUB_NOTICE},
                             "calibrated_logit": {"available": True, "reasons": [],
                                                  "note": "In-process calibrated Turkish Law 4736 & socioeconomic multinomial logit engine (zero API cost)."},
                             "native_async_fake": {"available": True, "reasons": []},
                             "native_async_live": {"available": self.settings.live_execution_enabled and (any(keys.values()) or any(local_providers.values())),
                                                   "reasons": native_live_reasons + ([] if (any(keys.values()) or any(local_providers.values())) else ["Configure an API key or a local model endpoint in VLLM_BASE_URL / OLLAMA_BASE_URL."])},
                             "local_qlora": {"available": bool(local_qlora_adapters) and local_qlora_reason is None,
                                             "adapters": local_qlora_adapters,
                                             "reasons": [local_qlora_reason] if local_qlora_reason else []},
                             "matraix_fake": {"available": status["available"], "reasons": status["reasons"]},
                             "matraix_live": {"available": not live_reasons and any(keys.values()), "reasons": live_reasons
                                              + ([] if any(keys.values()) else ["No provider key in the server environment."])}},
                "university_llm": {"available": uni_llm_ok, "reasons": [uni_llm_reason] if uni_llm_reason else []},
                "provider_key_present": keys, "model_provider_configured": model_provider_configured,
                "max_agents_per_run": self.settings.max_agents_per_run,
                "price_table_configured": bool(load_prices(self.settings.model_price_table)),
                "generator_version": GENERATOR_VERSION, "age_seeds": self.age_seeds_status(),
                "max_calls_per_run": self.settings.max_calls_per_run, "max_cost_usd_per_run": self.settings.max_cost_usd_per_run,
                "constraint_rules": [r.as_dict() for r in RULES],
                "dependency_model": dependency_graph(), "tolerances": ValidationTolerances().__dict__,
                "tolerance_justification": ValidationTolerances().justification(),
                "vocabularies": {**{k: v.as_dict() for k, v in VOCABULARIES.items()}, **ENRICHED_FILTER_VOCABULARIES},
                "evidence_levels": Evidence.DESCRIPTIONS,
                "persona_fields": {"all": list(PERSON_FIELDS), "default_visible": list(DEFAULT_VISIBLE)},
                "groupable": list(GROUPABLE)}

    # ================================================================ university placement & policy simulations
    def placement_programs(self) -> dict:
        from societytwin.national.university_service import placement_programs_catalog

        return placement_programs_catalog()

    def run_placement_simulation(self, req) -> dict:
        from societytwin.national.university_service import run_placement_workbench

        return run_placement_workbench(self, req)

    def list_placement_runs(self) -> dict:
        from societytwin.national.university_service import list_placement_runs_workbench

        return list_placement_runs_workbench(self)

    def get_placement_run(self, run_id: str) -> dict:
        from societytwin.national.university_service import get_placement_run_workbench

        return get_placement_run_workbench(self, run_id)

    def compare_placement_runs(self, req) -> dict:
        from societytwin.national.university_service import compare_placement_runs_workbench

        return compare_placement_runs_workbench(self, req)

    def run_university_simulation_job(self, req) -> dict:
        from societytwin.national.university_service import run_university_workbench

        return run_university_workbench(self, req)

    def list_university_runs(self) -> dict:
        from societytwin.national.university_service import list_university_runs_workbench

        return list_university_runs_workbench(self)

    def get_university_run(self, run_id: str) -> dict:
        from societytwin.national.university_service import get_university_run_workbench

        return get_university_run_workbench(self, run_id)

    def run_university_sweep(self, req) -> dict:
        from societytwin.national.university_service import run_university_sweep_workbench

        return run_university_sweep_workbench(self, req)

    def plan_university_query(self, req) -> dict:
        from societytwin.national.university_service import plan_university_query_workbench

        return plan_university_query_workbench(self, req)

    def run_university_query(self, req) -> dict:
        from societytwin.national.university_service import execute_university_query_workbench

        return execute_university_query_workbench(self, req)

    def calibrate_university_model(self, req) -> dict:
        from societytwin.national.university_service import calibrate_university_workbench

        return calibrate_university_workbench(self, req)

    def backtest_university_model(self, req) -> dict:
        from societytwin.national.university_service import backtest_university_workbench

        return backtest_university_workbench(self, req)

    def benchmark_candidate_v2_placement(self, req) -> dict:
        from societytwin.national.university_service import benchmark_candidate_v2_placement_workbench

        return benchmark_candidate_v2_placement_workbench(self, req)

    def backtest_demographic_forecast(self, req) -> dict:
        from societytwin.national.university_service import backtest_demographics_workbench

        return backtest_demographics_workbench(self, req)

    def evaluate_behavioral_gates(self, req) -> dict:
        from societytwin.national.university_service import evaluate_behavioral_gates_workbench

        return evaluate_behavioral_gates_workbench(self, req)

    def list_university_query_runs(self) -> dict:
        from societytwin.national.university_service import list_university_query_runs_workbench

        return list_university_query_runs_workbench(self)

    def calibrate_university_retention(self, req) -> dict:
        from societytwin.national.university_service import run_university_retention_calibrate_workbench

        return run_university_retention_calibrate_workbench(self, req)

    def backtest_university_retention(self, req) -> dict:
        from societytwin.national.university_service import run_university_retention_backtest_workbench

        return run_university_retention_backtest_workbench(self, req)

    def register_prospective_forecast(self, req) -> dict:
        from societytwin.national.university_service import register_prospective_forecast_workbench

        return register_prospective_forecast_workbench(self, req)

    def list_prospective_forecasts(self, domain: str | None = None, status: str | None = None) -> dict:
        from societytwin.national.university_service import list_prospective_forecasts_workbench

        return list_prospective_forecasts_workbench(self, domain=domain, status=status)

    def score_prospective_forecast(self, record_id: str, req) -> dict:
        from societytwin.national.university_service import score_prospective_forecast_workbench

        return score_prospective_forecast_workbench(self, record_id, req)

    def project_confidence_scorecard(self, population_id: str | None = None) -> dict:
        from societytwin.national.university_service import get_project_confidence_scorecard_workbench

        return get_project_confidence_scorecard_workbench(self, population_id=population_id)

    def get_university_query_run(self, run_id: str) -> dict:
        from societytwin.national.university_service import get_university_query_run_workbench

        return get_university_query_run_workbench(self, run_id)

    def _extra_university_db_paths(self) -> tuple[Path, ...]:
        primary = self.settings.university_db_path
        all_paths = self.settings.university_registry_db_paths()
        if primary is None:
            return all_paths
        resolved_primary = primary.resolve() if primary.exists() else primary
        return tuple(p for p in all_paths if (p.resolve() if p.exists() else p) != resolved_primary)

    def resolve_university_db_path(self, snapshot_id: str | None = None) -> Path:
        from societytwin.university.service import resolve_university_snapshot_db

        return resolve_university_snapshot_db(
            self.settings.university_db_path,
            snapshot_id,
            extra_db_paths=self._extra_university_db_paths(),
        )

    def list_university_registry_universities(self, snapshot_id: str) -> dict:
        from societytwin.university.service import list_snapshot_universities

        return list_snapshot_universities(self.resolve_university_db_path(snapshot_id), snapshot_id)

    # ================================================================ read-only university SQLite registry & candidates
    def university_registry_status(self) -> dict:
        from societytwin.university.service import university_registry_status

        return university_registry_status(
            self.settings.university_db_path,
            extra_db_paths=self._extra_university_db_paths(),
        )

    def list_university_registry_snapshots(self) -> dict:
        from societytwin.university.service import list_university_snapshots

        return list_university_snapshots(
            self.settings.university_db_path,
            extra_db_paths=self._extra_university_db_paths(),
        )

    def query_university_registry_programs(
        self,
        snapshot_id: str,
        university_key: str | None = None,
        score_type: str | None = None,
        degree_level: str | None = None,
        q: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> dict:
        from societytwin.university.service import query_university_programs

        return query_university_programs(
            self.resolve_university_db_path(snapshot_id),
            snapshot_id,
            university_key,
            score_type,
            degree_level,
            q,
            offset,
            limit,
        )

    def get_university_registry_catalogue(self, snapshot_id: str) -> dict:
        from societytwin.university.service import get_university_catalogue

        return get_university_catalogue(self.resolve_university_db_path(snapshot_id), snapshot_id)

    def get_university_registry_program(self, snapshot_id: str, program_code: str) -> dict:
        from societytwin.university.service import get_university_program

        return get_university_program(self.resolve_university_db_path(snapshot_id), snapshot_id, program_code)

    def list_university_registry_issues(
        self, snapshot_id: str, severity: str | None = None, review_status: str | None = None, offset: int = 0, limit: int = 100
    ) -> dict:
        from societytwin.university.service import list_university_issues

        return list_university_issues(
            self.resolve_university_db_path(snapshot_id), snapshot_id, severity, review_status, offset, limit
        )

    def preview_university_candidates(self, seed: int = 42, size: int = 50, snapshot_id: str | None = None) -> dict:
        from societytwin.university.service import preview_candidates

        db_path = self.resolve_university_db_path(snapshot_id) if snapshot_id is not None else self.settings.university_db_path
        return preview_candidates(db_path, seed=seed, size=size, snapshot_id=snapshot_id)

    # ================================================================ Candidate Population v2 pipeline
    def get_candidates_v2_status(self) -> dict:
        from societytwin.national.candidates_v2_service import get_v2_pipeline_status

        return get_v2_pipeline_status(self)

    def run_candidates_v2_pipeline(self, req) -> dict:
        from societytwin.national.candidates_v2_service import run_v2_pipeline_workbench

        return run_v2_pipeline_workbench(self, req)

    def list_candidates_v2_runs(self) -> dict:
        from societytwin.national.candidates_v2_service import list_v2_runs_workbench

        return list_v2_runs_workbench(self)

    def get_candidates_v2_run(self, run_id: str) -> dict:
        from societytwin.national.candidates_v2_service import get_v2_run_workbench

        return get_v2_run_workbench(self, run_id)

    def query_candidates_v2_run_candidates(
        self,
        run_id: str,
        *,
        score_type: str | None = None,
        resource_category: str | None = None,
        status: str | None = None,
        has_method_b: bool = False,
        q: str | None = None,
        offset: int = 0,
        limit: int = 25,
    ) -> dict:
        from societytwin.national.candidates_v2_service import query_v2_run_candidates_workbench

        return query_v2_run_candidates_workbench(
            self,
            run_id,
            score_type=score_type,
            resource_category=resource_category,
            status=status,
            has_method_b=has_method_b,
            q=q,
            offset=offset,
            limit=limit,
        )

    # ================================================================ multi-model lab
    def _lab_runs_dir(self) -> Path:
        return Path(self.settings.state_dir) / "multi_model_lab" / "runs"

    def lab_overview(self, *, seed: int = 42) -> dict:
        from societytwin.experiments.multi_model_lab import (
            LAB_SCENARIOS,
            build_lab_agents,
            build_lab_cohorts,
            list_lab_experiments,
        )

        cohorts = build_lab_cohorts(self.settings, seed=seed)
        agents = build_lab_agents(self.settings)
        return {
            "cohorts": [entry["profile"] for entry in cohorts.values()],
            "agents": [agent.metadata_dict() for agent in agents.values()],
            "scenarios": list(LAB_SCENARIOS.values()),
            "recent_experiments": list_lab_experiments(self._lab_runs_dir()),
        }

    def lab_cohorts(self, *, seed: int = 42) -> dict:
        from societytwin.experiments.multi_model_lab import build_lab_cohorts

        cohorts = build_lab_cohorts(self.settings, seed=seed)
        return {"items": [entry["profile"] for entry in cohorts.values()]}

    def lab_agents(self) -> dict:
        from societytwin.experiments.multi_model_lab import build_lab_agents

        agents = build_lab_agents(self.settings)
        return {"items": [agent.metadata_dict() for agent in agents.values()]}

    def lab_run_experiment(self, req) -> dict:
        from societytwin.experiments.multi_model_lab import (
            execute_paired_multi_model_experiment,
        )

        try:
            return execute_paired_multi_model_experiment(
                req,
                settings=self.settings,
                persist_dir=self._lab_runs_dir(),
            )
        except (KeyError, ValueError) as exc:
            raise invalid("invalid_lab_experiment", str(exc)) from exc

    def lab_list_experiments(self) -> dict:
        from societytwin.experiments.multi_model_lab import list_lab_experiments

        return {"items": list_lab_experiments(self._lab_runs_dir())}

    def lab_get_experiment(self, experiment_id: str) -> dict:
        from societytwin.experiments.multi_model_lab import get_lab_experiment

        doc = get_lab_experiment(self._lab_runs_dir(), experiment_id)
        if doc is None:
            raise not_found("unknown_lab_experiment", f"Unknown multi-model lab experiment '{experiment_id}'.")
        return doc


def _sum(values) -> float | None:
    values = list(values)
    if not values or any(v is None for v in values):
        return None
    return float(math.fsum(values))


def _mean(values: list) -> float | None:
    return math.fsum(values) / len(values) if values else None


def _source_years(manifest: dict, provinces: list[str] | None) -> list[dict]:
    out = []
    for pid, prof in sorted(manifest["profiles"].items()):
        if provinces and prof["province_code"] not in provinces:
            continue
        out.append({"province_code": prof["province_code"], "province_name": prof["province_name"],
                    "reference_year": prof["reference_year"], "source_years": prof["source_years"]})
    return out
