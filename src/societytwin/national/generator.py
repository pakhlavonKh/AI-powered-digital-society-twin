"""One national generator; province is a dimension.

``generate(store, config)`` builds a synthetic population for every requested province that has the
root table (province × age group × sex) for a year not after the reference year. Steps per province:

1. **Allocation** (controlled rounding). The province's record count is fixed first (proportional to
   its population, optionally with a floor so small provinces can be analysed), then split over its
   age × sex cells by the largest-remainder method. Allocation is deterministic; it does not depend on
   the seed. Cells that receive no record are collapsed into the nearest allocated band of the same
   sex for weighting, and every collapse is recorded.
2. **Exact age**: uniform within the five-year band (ASSUMED); the open 90+ band is top-coded at 90.
3. **Attributes**, in dependency order, from ``model.ATTRIBUTES`` (see that module for evidence levels):
   - Marital status & education: fitted by IPF per sex; when national age seeds are supplied (``age_seeds``)
     the IPF starts from the national age × sex × category structure instead of a flat seed.
   - Labour status: when ``age_seeds`` carries 4-way Eurostat/TÜİK HLFS seeds (``national-age-seeds-2``),
     fitted per province via 2-way IPF over ``(age_band × sex × ISCED)`` rows against the province's observed
     15+ HLFS employment, unemployment, and inactivity shares (``REGIONAL_SURVEY_INFERENCE``), and drawn
     conditionally on ``(age, sex, education_level)``.
   - Household type & household size class: when ``age_seeds`` v2 and provincial ``households_size_and_types``
     context exist, assigned jointly via quota-guided kinship roster partitioning and Iterative Proportional
     Updating (IPU) without altering raked person weights (``REGIONAL_SURVEY_INFERENCE``).
4. **Weights**: design weight = cell population ÷ cell records; then raking to every province-level
   control table used, so weighted estimates reproduce the controls up to the reported tolerance.

Randomness comes from independent SHA-256 streams per (province, attribute), so adding a province or
an attribute never changes the draws of another.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

from societytwin.common import canonical_hash, utc_now
from societytwin.national import GENERATOR_VERSION
from societytwin.national import geography as geo
from societytwin.national.age_seeds import EDUCATION_TO_ISCED, ISCED_GROUPS, LABOUR_BANDS, AgeSeeds, _labour_band
from societytwin.national.constraints import RULES, structural_zero
from societytwin.national.controls import TABLE_KINDS, ControlStore, Selection
from societytwin.national.dependencies import DependencyRegistry, RegistryError, load_registry
from societytwin.national.fitting import Margin, ipf_2d, largest_remainder, rake
from societytwin.national.marital import transferred_conditionals
from societytwin.national.model import METHOD_TEXT, NOT_MODELLED, compatibility_attributes, dependency_graph
from societytwin.national.rng import STREAM_VERSION, Stream, cumulative
from societytwin.national.vocab import AGE_GROUPS, NOT_APPLICABLE, TOP_CODE_AGE, VOCABULARIES, Evidence, band_bounds

COLUMNS = ("synthetic_id", "province_code", "province_name", "nuts1_code", "nuts2_code", "nuts3_code", "age", "age_group",
           "age_top_coded", "sex", "marital_status", "education_level", "labour_status", "household_size_class",
           "household_type", "urbanicity", "population_weight", "design_weight", "provenance_profile", "reference_year")
SEXES = VOCABULARIES["sex"].codes
MAX_SIZE = 1_000_000
# An attribute margin is imposed only if raking converges with every final weight within these multiples of its design
# weight. A margin that can only be met by shrinking a record almost to nothing (or inflating it far beyond its cell)
# is effectively unattainable at that sample size; it is reported instead of forced.
WEIGHT_RATIO_BOUNDS = (0.05, 20.0)
RAKE_MAX_ITER = 5000


class GenerationError(ValueError):
    pass


@dataclass(frozen=True)
class GenerationConfig:
    reference_year: int = 2025
    synthetic_size: int = 10_000
    seed: int = 42
    provinces: tuple[str, ...] | None = None          # plate codes; None = every province with root coverage
    min_records_per_province: int = 0                 # oversampling floor; weights correct for it
    calibrate: bool = True

    def normalized(self) -> dict:
        return {"reference_year": self.reference_year, "synthetic_size": self.synthetic_size, "seed": self.seed,
                "provinces": sorted(self.provinces) if self.provinces else None,
                "min_records_per_province": self.min_records_per_province, "calibrate": self.calibrate}


@dataclass
class GeneratedPopulation:
    columns: dict[str, list]
    manifest: dict
    profiles: dict[str, dict]
    timings: dict = field(default_factory=dict)


def _universe_fraction(band: str, min_age: int) -> float:
    low, high = band_bounds(band)
    if high is None:
        return 1.0 if TOP_CODE_AGE >= min_age else 0.0
    if high < min_age:
        return 0.0
    if low >= min_age:
        return 1.0
    return (high - min_age + 1) / (high - low + 1)  # uniform-within-band, consistent with the exact-age assumption


def _band_ages(band: str) -> list[int]:
    low, high = band_bounds(band)
    return [TOP_CODE_AGE] if high is None else list(range(low, high + 1))


def _root(store: ControlStore, p: geo.Province, year: int) -> Selection | None:
    sel = store.best("population_age_sex", p, year)
    return sel if sel and sel.geo_level == "province" else None


def _provincial_hlfs_rates(store: ControlStore, p: geo.Province, year: int) -> dict | None:
    """Latest <= year observed provincial HLFS rates from ControlStore.context (if loaded)."""
    wanted = {
        "labor_force_indicators_employment_rate": "emp",
        "labor_force_indicators_unemployment_rate": "unemp",
        "labor_force_indicators_labor_force_participation_rate": "lfpr",
    }
    latest: dict[str, tuple[int, float, str]] = {}
    for row in store.context_for(p):
        if row.geo_level != "province" or row.geo_code != p.code or row.is_projection or row.value is None:
            continue
        key = wanted.get(row.indicator_id)
        if key is None:
            continue
        yr = row.period_end
        if yr > year:
            continue
        prev = latest.get(key)
        if prev is None or yr > prev[0]:
            latest[key] = (yr, float(row.value), row.source_id)
    if "emp" not in latest or "unemp" not in latest:
        return None
    emp_pct = latest["emp"][1]
    unemp_pct = latest["unemp"][1]
    lfpr_pct = latest["lfpr"][1] if "lfpr" in latest else None
    p_emp = max(0.02, min(0.88, emp_pct / 100.0))
    if lfpr_pct is not None:
        p_unemp = max(0.002, min(0.35, (lfpr_pct / 100.0) * (unemp_pct / 100.0)))
    else:
        u_r = max(0.005, min(0.50, unemp_pct / 100.0))
        p_unemp = max(0.002, min(0.35, p_emp * (u_r / (1.0 - u_r))))
    p_nilf = max(0.02, 1.0 - p_emp - p_unemp)
    tot = p_emp + p_unemp + p_nilf
    return {
        "shares": (p_emp / tot, p_unemp / tot, p_nilf / tot),
        "employment_rate_pct": emp_pct,
        "unemployment_rate_pct": unemp_pct,
        "lfpr_pct": lfpr_pct,
        "year": latest["emp"][0],
        "source_id": latest["emp"][2],
    }


def _seeded_labour_conditionals(
    store: ControlStore,
    p: geo.Province,
    year: int,
    root_counts: dict,
    edu_info: dict,
    seeds: AgeSeeds,
) -> dict:
    """Fit 4-way ``(age_band × sex × ISCED -> labour_status)`` via IPF to provincial HLFS 15+ rates."""
    codes = VOCABULARIES["labour_status"].codes
    min_age = 15
    hlfs_ctx = _provincial_hlfs_rates(store, p, year)

    # Compute expected 15+ population mass per (labour_band, sex, isced) in province p
    edu_cond = edu_info.get("conditionals") or {}
    edu_codes = edu_info.get("codes") or VOCABULARIES["education_level"].codes
    edu_single = edu_info.get("provenance", {}).get("single_year_rows", False)

    row_keys: list[tuple[str, str, str]] = []
    row_masses: list[float] = []
    seed_matrix: list[list[float]] = []

    mass_acc: dict[tuple[str, str, str], float] = {}
    for band in AGE_GROUPS:
        if _universe_fraction(band, min_age) <= 0:
            continue
        ages = [a for a in _band_ages(band) if a >= min_age]
        if not ages:
            continue
        for sex in SEXES:
            cell_pop = root_counts.get((band, sex), 0.0)
            if cell_pop <= 0:
                continue
            per_age_pop = cell_pop / len(_band_ages(band))
            for a in ages:
                lband = _labour_band(a)
                if lband is None:
                    continue
                ew = edu_cond.get((band, sex, a) if edu_single else (band, sex))
                if ew and math.fsum(ew) > 0:
                    ew_tot = math.fsum(ew)
                    isced_shares = dict.fromkeys(ISCED_GROUPS, 0.0)
                    unk_share = 0.0
                    for c_code, w_val in zip(edu_codes, ew):
                        grp = EDUCATION_TO_ISCED.get(c_code)
                        if grp is not None:
                            isced_shares[grp] += w_val / ew_tot
                        else:
                            unk_share += w_val / ew_tot
                    known_tot = sum(isced_shares.values())
                    if known_tot > 0 and unk_share > 0:
                        for g in ISCED_GROUPS:
                            isced_shares[g] /= known_tot
                else:
                    # Fallback to national ISCED shares at age a
                    nat_edu = seeds.row("education_level", sex, a, ("primary", "upper_secondary", "higher_education")) or [0.45, 0.30, 0.25]
                    nt = sum(nat_edu) or 1.0
                    isced_shares = {"ED0-2": nat_edu[0] / nt, "ED3_4": nat_edu[1] / nt, "ED5-8": nat_edu[2] / nt}

                for g in ISCED_GROUPS:
                    mass_acc[(lband, sex, g)] = mass_acc.get((lband, sex, g), 0.0) + per_age_pop * isced_shares[g]

    def _rep_age(lb: str) -> int:
        return 78 if lb == "75+" else int(lb.split("-")[0]) + 2

    for lband in LABOUR_BANDS:
        ra = _rep_age(lband)
        for sex in SEXES:
            for g in ISCED_GROUPS:
                m_val = mass_acc.get((lband, sex, g), 0.0)
                if m_val <= 0:
                    continue
                base_probs = seeds.labour_row(sex, ra, g, codes) or [0.48, 0.05, 0.47]
                row_keys.append((lband, sex, g))
                row_masses.append(m_val)
                seed_matrix.append([max(1e-8, m_val * float(bp)) for bp in base_probs])

    total_15plus = math.fsum(row_masses)
    cond: dict[tuple, list[float]] = {}
    diagnostics: dict = {"age_seed": dict(seeds.provenance("labour_status"))}

    if hlfs_ctx is not None and total_15plus > 0 and row_keys:
        col_targets = [total_15plus * s for s in hlfs_ctx["shares"]]
        fit = ipf_2d(row_masses, col_targets, seed_matrix)
        diagnostics["ipf"] = {
            "converged": fit.converged,
            "iterations": fit.iterations,
            "max_abs_residual": fit.max_abs_residual,
            "column_scale": fit.column_scale,
            "rows": "age_band_x_sex_x_isced",
            "seed": "national_hlfs_4way_seed",
            "provincial_target_shares": {c: round(s, 6) for c, s in zip(codes, hlfs_ctx["shares"])},
        }
        fitted_rows = fit.table
    else:
        fitted_rows = seed_matrix
        diagnostics["ipf"] = {"converged": True, "iterations": 0, "max_abs_residual": 0.0, "column_scale": 1.0,
                              "rows": "age_band_x_sex_x_isced", "seed": "national_hlfs_4way_seed_unscaled"}

    by_band_sex_acc: dict[tuple[str, str], list[float]] = {}
    for (lband, sex, g), r_vec in zip(row_keys, fitted_rows):
        cond[(lband, sex, g)] = list(r_vec)
        agg = by_band_sex_acc.setdefault((lband, sex), [0.0] * len(codes))
        for j, v in enumerate(r_vec):
            agg[j] += v
    for (lband, sex), agg in by_band_sex_acc.items():
        cond[(lband, sex, None)] = agg

    # Populate missing zero-mass cells (e.g. tiny single-sex builds) directly from seed
    for lband in LABOUR_BANDS:
        ra = _rep_age(lband)
        for sex in SEXES:
            for g in ISCED_GROUPS:
                if (lband, sex, g) not in cond:
                    cond[(lband, sex, g)] = list(seeds.labour_row(sex, ra, g, codes) or [0.48, 0.05, 0.47])
            if (lband, sex, None) not in cond:
                cond[(lband, sex, None)] = list(seeds.row("labour_status", sex, ra, codes) or [0.48, 0.05, 0.47])

    limitations = [
        f"The 4-way relationship of labour status with age, sex, and educational attainment is transferred from the "
        f"national {seeds.calibration_year} Eurostat/TÜİK Household Labour Force Survey seed "
        f"({seeds.provenance('labour_status')['dataset']}).",
    ]
    if hlfs_ctx is not None:
        limitations.append(
            f"Fitted by 2-way IPF to {p.name}'s {hlfs_ctx['year']} published HLFS headline rates "
            f"(employment_rate={hlfs_ctx['employment_rate_pct']:.2f}%, unemployment_rate={hlfs_ctx['unemployment_rate_pct']:.2f}%); "
            "provincial HLFS targets are sample-survey rates with 95% CIs over non-institutional private households, not ADNKS person counts."
        )
        src_ids = [hlfs_ctx["source_id"]]
        geo_lvl, geo_cd, src_yr = "province", p.code, hlfs_ctx["year"]
    else:
        limitations.append(
            "No provincial labor_force_indicators context was loaded for this province; national HLFS age × sex × ISCED rates are used unscaled."
        )
        src_ids = []
        geo_lvl, geo_cd, src_yr = "country", "TR", seeds.calibration_year

    return {
        "selection": None,
        "seeded_custom": True,
        "conditionals": cond,
        "min_age": min_age,
        "codes": codes,
        "provenance": {
            "evidence": Evidence.REGIONAL_SURVEY_INFERENCE,
            "table_id": None,
            "method": "ipf_hlfs_age_sex_education",
            "method_text": (
                "Two-way IPF of national 4-way Eurostat/TÜİK HLFS (age × sex × ISCED × labour_status) seed against "
                "provincial fitted age × sex × ISCED population and provincial TÜİK HLFS 15+ employment/unemployment rates."
            ),
            "geo_level": geo_lvl,
            "geo_code": geo_cd,
            "source_year": src_yr,
            "source_ids": src_ids,
            "conditioning": ["age", "sex", "education_level"],
            "unobserved_joint_with": ["marital_status", "urbanicity"],
            "universe_min_age": min_age,
            "universe_note": "Residents aged 15 and over (HLFS non-institutional private-household survey inference)",
            "outside_universe": f"'{NOT_APPLICABLE}' below age {min_age} ({Evidence.RULE_CONSTRAINED})",
            "structural_zeros": False,
            "single_year_rows": False,
            "age_seed": diagnostics["age_seed"],
            "limitations": limitations,
            "diagnostics": diagnostics,
        },
    }


def _conditionals(spec, store: ControlStore, p: geo.Province, year: int, root_counts: dict,
                  seeds: AgeSeeds | None = None) -> dict:
    """For one attribute and province: chosen source, per (age_group, sex) category weights, and provenance."""
    vocab = VOCABULARIES[spec.attribute]
    for option in spec.options:
        sel = store.best(option.table_id, p, year)
        if sel is None:
            continue
        meta = sel.meta
        min_age = meta.universe_min_age
        counts = sel.counts()
        cond: dict[tuple, list[float]] = {}
        diagnostics: dict = {}
        use_seed = False
        if option.method == "conditional_age_sex":
            for band in AGE_GROUPS:
                for sex in SEXES:
                    if _universe_fraction(band, min_age) > 0:
                        cond[(band, sex)] = [counts.get((band, sex, c), 0.0) for c in vocab.codes]
            evidence = Evidence.CONDITIONAL_SOURCE
            conditioning, unobserved = ["age_group", "sex"], []
        elif option.method == "ipf_sex":
            bands = [b for b in AGE_GROUPS if _universe_fraction(b, min_age) > 0]
            diagnostics["ipf"] = {}
            use_seed = seeds is not None and seeds.supports(spec.attribute)
            # With structural zeros or an age seed the fit runs over single years of age (band population spread
            # uniformly over its ages, the same assumption as the exact-age draw), so that a zero at an exact age inside
            # a band (e.g. higher education below 18 in the 15–19 band, or widowhood at 15) is part of the fit instead of
            # removing fitted mass at draw time.
            single_year = spec.structural_zeros or use_seed
            if single_year:
                units = [(b, a) for b in bands for a in _band_ages(b) if a >= min_age]
            else:
                units = [(b, None) for b in bands]
            seed_rows_missing = 0
            for sex in SEXES:
                rows = [root_counts.get((b, sex), 0.0) * (_universe_fraction(b, min_age) if a is None else 1 / len(_band_ages(b)))
                        for b, a in units]
                cols = [counts.get((sex, c), 0.0) for c in vocab.codes]
                if sum(rows) <= 0 or sum(cols) <= 0:
                    continue
                seed = []
                for b, a in units:
                    base = seeds.row(spec.attribute, sex, a, vocab.codes) if use_seed and a is not None else None
                    if use_seed and (base is None or math.fsum(base) <= 0):
                        seed_rows_missing += 1
                        base = None
                    seed.append([(0.0 if spec.structural_zeros and structural_zero(spec.attribute, c, a)
                                  else (base[j] if base is not None else 1.0)) for j, c in enumerate(vocab.codes)])
                fit = ipf_2d(rows, cols, seed)
                diagnostics["ipf"][sex] = {"converged": fit.converged, "iterations": fit.iterations,
                                           "max_abs_residual": fit.max_abs_residual, "column_scale": fit.column_scale,
                                           "rows": "single_year_age" if single_year else "age_group",
                                           "seed": "national_age_seed" if use_seed else "flat"}
                for (b, a), row in zip(units, fit.table):
                    cond[(b, sex) if a is None else (b, sex, a)] = row
            evidence = Evidence.MARGINAL_INFERENCE
            conditioning, unobserved = ["sex"], ["age_group"]
            if use_seed:
                conditioning, unobserved = ["age", "sex"], []
                diagnostics["age_seed"] = dict(seeds.provenance(spec.attribute), rows_without_seed=seed_rows_missing)
        else:
            weights = [counts.get((c,), 0.0) for c in vocab.codes]
            for band in AGE_GROUPS:
                for sex in SEXES:
                    if _universe_fraction(band, min_age) > 0:
                        cond[(band, sex)] = list(weights)
            evidence = Evidence.MARGINAL_INFERENCE
            conditioning, unobserved = [], ["age_group", "sex"]
        limitations = list(meta.limitations)
        if option.method == "ipf_sex" and use_seed:
            limitations.append(
                f"The relationship of {spec.attribute.replace('_', ' ')} with age is taken from the national "
                f"{seeds.calibration_year} age × sex structure (Eurostat {seeds.provenance(spec.attribute)['dataset']}, "
                "supplied by TÜİK) and fitted to this province's sex × category table by IPF; the province's own age "
                "pattern is not observed and may differ from the national one.")
        if unobserved:
            readable = {"age_group": "age", "sex": "sex"}
            limitations.append(f"The joint distribution of {spec.attribute.replace('_', ' ')} with "
                               f"{' and '.join(readable[u] for u in unobserved)} is not observed; "
                               f"it is {'fitted under structural zeros' if spec.structural_zeros and option.method == 'ipf_sex' else 'assumed independent'} "
                               f"within {'sex' if conditioning else 'the province'}.")
        if sel.geo_level != "province":
            limitations.append(f"Source is published for {sel.geo_level} {sel.geo_code}; the regional distribution is applied "
                               "unchanged to every province in it.")
        if sel.year != year:
            limitations.append(f"Source year {sel.year} differs from the reference year {year}; no interpolation was applied.")
        return {
            "selection": sel, "option": option, "conditionals": cond, "min_age": min_age, "codes": vocab.codes,
            "provenance": {"evidence": evidence, "table_id": option.table_id, "method": option.method,
                           "method_text": METHOD_TEXT[option.method], "geo_level": sel.geo_level, "geo_code": sel.geo_code,
                           "source_year": sel.year, "source_ids": sel.source_ids, "conditioning": conditioning,
                           "unobserved_joint_with": unobserved, "universe_min_age": min_age, "universe_note": meta.universe_note,
                           "outside_universe": f"'{NOT_APPLICABLE}' below age {min_age} ({Evidence.RULE_CONSTRAINED})" if min_age else None,
                           "structural_zeros": spec.structural_zeros and option.method == "ipf_sex",
                           "single_year_rows": option.method == "ipf_sex" and (spec.structural_zeros or use_seed),
                           "age_seed": diagnostics.get("age_seed"),
                           "limitations": limitations, "diagnostics": diagnostics},
        }
    later = sorted({y for o in spec.options for y in store.later_years_only(o.table_id, p, year)})
    reason = (f"Only years after the reference year exist ({later}); none is used." if later
              else f"No {spec.attribute} control table is loaded for this province; related official data, if any, is "
                   "province context only (see Data Sources for the reason).")
    return {"selection": None, "provenance": {"evidence": Evidence.UNAVAILABLE, "reason": reason, "universe_min_age": None}}


def _allocate_provinces(store: ControlStore, config: GenerationConfig) -> tuple[dict, dict, list[dict]]:
    requested = config.provinces or tuple(p.code for p in geo.PROVINCES)
    roots, excluded = {}, []
    for code in requested:
        p = geo.province(code)
        sel = _root(store, p, config.reference_year)
        if sel is None:
            later = store.later_years_only("population_age_sex", p, config.reference_year)
            excluded.append({"province_code": p.code, "province_name": p.name,
                             "reason": "no root table (age × sex) for a year ≤ reference year" + (f"; only {later}" if later else "")})
            continue
        roots[p.code] = sel
    if not roots:
        raise GenerationError("No requested province has a population × age × sex control table; nothing can be generated.")
    populations = {code: math.fsum(sel.counts().values()) for code, sel in roots.items()}
    # Every covered province gets at least one record when the size allows it, so no province with source data
    # silently drops out of the represented population; the weights correct for the oversampling.
    minimum = max(config.min_records_per_province, 1 if config.synthetic_size >= len(roots) else 0)
    if minimum * len(roots) > config.synthetic_size:
        raise GenerationError("The per-province floor exceeds the requested size.")
    counts = largest_remainder(populations, config.synthetic_size, {c: minimum for c in roots} if minimum else None)
    return roots, counts, excluded


def _cell_allocation(root_counts: dict, n: int) -> tuple[dict, list[dict], dict]:
    cells = {k: v for k, v in root_counts.items() if v > 0}
    alloc = largest_remainder(cells, n)
    targets = {k: cells[k] for k in cells if alloc[k] > 0}
    collapsed = []
    for key in sorted(cells, key=lambda k: (k[1], AGE_GROUPS.index(k[0]))):
        if alloc[key] > 0:
            continue
        band, sex = key
        i = AGE_GROUPS.index(band)
        candidates = sorted((abs(AGE_GROUPS.index(b) - i), AGE_GROUPS.index(b), (b, s)) for (b, s) in targets if s == sex)
        if not candidates:  # no record of this sex at all (tiny sizes): keep the population in the nearest cell of either sex
            candidates = sorted((abs(AGE_GROUPS.index(b) - i), AGE_GROUPS.index(b), s, (b, s)) for (b, s) in targets)
            candidates = [(c[0], c[1], c[3]) for c in candidates]
        if not candidates:
            collapsed.append({"cell": list(key), "population": cells[key], "into": None})
            continue
        into = candidates[0][2]
        targets[into] += cells[key]
        collapsed.append({"cell": list(key), "population": cells[key], "into": list(into)})
    return alloc, collapsed, targets


def generate(store: ControlStore, config: GenerationConfig, *, registry: DependencyRegistry | None = None,
             age_seeds: AgeSeeds | None = None) -> GeneratedPopulation:
    if not 1 <= config.synthetic_size <= MAX_SIZE:
        raise GenerationError(f"synthetic_size must be within 1..{MAX_SIZE}")
    try:
        registry = registry if registry is not None else load_registry()
        attributes = compatibility_attributes(registry)
        registry.validate_controls(store)
        strategy = registry.marital_strategy
        strategy = strategy if strategy and strategy.enabled else None
        if strategy and (config.provinces != ('06',) or config.reference_year != 2025 or not config.calibrate):
            raise RegistryError('national_age_marital_seed_v1 requires provinces=(06,), reference_year=2025 and calibration enabled')
    except RegistryError as exc:
        raise GenerationError(str(exc)) from exc
    if strategy and age_seeds is not None:
        raise GenerationError("The opt-in Ankara marital strategy and national age seeds are alternative marital models; "
                              "use one of them.")
    started = time.perf_counter()
    roots, province_counts, excluded = _allocate_provinces(store, config)
    columns: dict[str, list] = {c: [] for c in COLUMNS}
    profiles: dict[str, dict] = {}
    allocation_report, calibration_report = [], []
    use_v2_enrichment = age_seeds is not None and age_seeds.supports("labour_status")
    ipu_household_active = False

    for code in sorted(roots):
        p = geo.province(code)
        n = province_counts[code]
        if n == 0:
            allocation_report.append({"province_code": code, "province_name": p.name, "records": 0,
                                      "population": math.fsum(roots[code].counts().values()),
                                      "note": "No record at this size (fewer records than covered provinces); its population is "
                                              "not represented."})
            continue
        root = roots[code]
        root_counts = root.counts()
        alloc, collapsed, root_targets = _cell_allocation(root_counts, n)
        if strategy and collapsed:
            raise GenerationError('Opt-in marital model requires every age/sex root cell to have records; increase population size')
        try:
            attr = {spec.attribute: (transferred_conditionals(store, p, root, config.reference_year, strategy)
                                    if strategy and spec.attribute == 'marital_status' else
                                    _conditionals(spec, store, p, config.reference_year, root_counts, age_seeds))
                    for spec in attributes}
            if use_v2_enrichment and attr["labour_status"]["selection"] is None:
                attr["labour_status"] = _seeded_labour_conditionals(
                    store, p, config.reference_year, root_counts, attr["education_level"], age_seeds
                )
        except RegistryError as exc:
            raise GenerationError(str(exc)) from exc
        profile_id = f"prov-{code}"
        profiles[profile_id] = _profile(profile_id, p, root, attr, config)
        age_stream = Stream(f"pop:{code}:age", config.seed)
        attr_streams = {a: Stream(f"pop:{code}:{a}", config.seed) for a in attr}
        attr_cum: dict[str, dict] = {}
        start = len(columns["synthetic_id"])
        seq = 0
        for band in AGE_GROUPS:
            for sex in SEXES:
                k = alloc.get((band, sex), 0)
                low, high = band_bounds(band)
                for _ in range(k):
                    seq += 1
                    age = TOP_CODE_AGE if high is None else low + age_stream.below(high - low + 1)
                    columns["synthetic_id"].append(f"ST{config.reference_year}-{code}-{seq:07d}")
                    columns["province_code"].append(code)
                    columns["province_name"].append(p.name)
                    columns["nuts1_code"].append(p.nuts1)
                    columns["nuts2_code"].append(p.nuts2)
                    columns["nuts3_code"].append(p.nuts3)
                    columns["age"].append(age)
                    columns["age_group"].append(band)
                    columns["age_top_coded"].append(high is None)
                    columns["sex"].append(sex)
                    columns["reference_year"].append(config.reference_year)
                    columns["provenance_profile"].append(profile_id)
                    drawn_record: dict[str, str | None] = {}
                    for name, info in attr.items():
                        val = _draw(name, info, band, sex, age, attr_streams[name], attr_cum, drawn_record)
                        drawn_record[name] = val
                        columns[name].append(val)
                    columns["design_weight"].append(0.0)
                    columns["population_weight"].append(0.0)
        end = len(columns["synthetic_id"])
        cal = _weights(columns, start, end, root_targets, attr, config, code)
        if (
            use_v2_enrichment
            and attr["household_type"]["selection"] is None
            and attr["household_size_class"]["selection"] is None
        ):
            from societytwin.households.ipu_linker import assign_province_household_attributes

            hh_prov = assign_province_household_attributes(
                columns, start, end, code, config.reference_year, store, config.seed
            )
            if hh_prov is not None:
                ipu_household_active = True
                profiles[profile_id]["fields"]["household_type"] = hh_prov["household_type"]
                profiles[profile_id]["fields"]["household_size_class"] = hh_prov["household_size_class"]
                for h_field in ("household_type", "household_size_class"):
                    sy = hh_prov[h_field].get("source_year")
                    if sy is not None:
                        profiles[profile_id]["source_years"][h_field] = sy
        calibration_report.append(cal)
        allocation_report.append({"province_code": code, "province_name": p.name, "records": n,
                                  "population": math.fsum(root_counts.values()), "root_year": root.year,
                                  "cells": len([k for k in alloc if alloc[k] > 0]), "collapsed_cells": collapsed})
    timings = {"generation_seconds": round(time.perf_counter() - started, 3)}
    manifest = _manifest(store, config, columns, profiles, allocation_report, calibration_report, excluded)
    if age_seeds is not None:
        identity = {"seed_version": age_seeds.data["seed_version"], "seed_sha256": age_seeds.sha256,
                    "calibration_year": age_seeds.calibration_year,
                    "datasets": {k: {"raw_sha256": v["raw_sha256"], "updated": v["updated"]}
                                 for k, v in age_seeds.data["sources"].items()}}
        manifest["source_versions"]["age_seeds"] = identity
        manifest["config"] = dict(manifest["config"], age_seeds=identity["seed_sha256"])
        manifest["generator_version"] = manifest["population_version"] = f"{GENERATOR_VERSION}+{identity['seed_version']}"
        manifest["content_sha256"] = canonical_hash({"record_content_sha256": manifest["content_sha256"], "age_seeds": identity})
        scope = manifest["scope"]["scope_code"]
        manifest["population_id"] = (f"pop-{scope}-{config.reference_year}-n{config.synthetic_size}-s{config.seed}-"
                                     f"as{age_seeds.calibration_year}-{manifest['content_sha256'][:8]}")
        seeded_nodes = ["marital_status", "education_level"] + (["labour_status"] if use_v2_enrichment else [])
        for node in manifest["dependency_model"]["nodes"]:
            if node["id"] in seeded_nodes:
                node["age_seed"] = identity
        for edge in manifest["dependency_model"]["edges"]:
            if edge["from"] == "age_group" and edge["to"] in ("marital_status", "education_level"):
                edge["basis"] = (f"National {age_seeds.calibration_year} age × sex structure (Eurostat/TÜİK) as the IPF seed; "
                                 "fitted to the province's sex × category table. Province age pattern not observed.")
        if use_v2_enrichment:
            manifest["dependency_model"]["edges"].append({
                "from": "education_level",
                "to": "labour_status",
                "basis": (f"National {age_seeds.calibration_year} 4-way Eurostat/TÜİK HLFS (age × sex × ISCED × labour_status) "
                          "seed fitted via IPF to provincial TÜİK HLFS 15+ rates."),
            })
            manifest["dependency_model"]["methods"]["ipf_hlfs_age_sex_education"] = (
                "Two-way IPF of national 4-way Eurostat/TÜİK HLFS seed against provincial fitted age × sex × ISCED population "
                "and provincial TÜİK HLFS 15+ employment/unemployment rates."
            )
        if ipu_household_active:
            manifest["dependency_model"]["edges"].extend([
                {"from": "marital_status", "to": "household_type", "basis": "Quota-guided kinship roster partitioning + IPU"},
                {"from": "household_type", "to": "household_size_class", "basis": "Joint household composition × size IPU roster"},
            ])
            manifest["dependency_model"]["methods"]["ipu_household_person_linkage"] = (
                "Quota-guided kinship household reconstruction calibrated jointly to provincial household composition, "
                "mean household size, and person-level demographic margins via Iterative Proportional Updating (IPU)."
            )
    if strategy:
        identity = {'strategy': strategy.model_dump(mode='json'), 'registry_version': registry.registry_version,
                    'registry_sha256': registry.fingerprint}
        manifest['statistical_strategy'] = identity
        manifest['config'] = dict(manifest['config'], marital_strategy=identity)
        manifest['source_versions']['marital_seed'] = {'sha256': strategy.source_sha256,
                                                       'file': strategy.source_file, 'geography': 'TR', 'year': 2025}
        manifest['generator_version'] = manifest['population_version'] = f'{GENERATOR_VERSION}+{strategy.model_version}'
        manifest['content_sha256'] = canonical_hash({'record_content_sha256': manifest['content_sha256'],
                                                    'statistical_strategy': identity})
        manifest['population_id'] = (f'pop-06-2025-n{config.synthetic_size}-s{config.seed}-'
                                     f'{strategy.model_version}-{manifest["content_sha256"][:16]}')
        graph = manifest['dependency_model']
        for node in graph['nodes']:
            if node['id'] == 'marital_status':
                node['options'] = [{'table_id': 'marital_status_sex', 'method': strategy.model_version}]
                node['evidence'] = 'MARGINAL_INFERENCE'
        for edge in graph['edges']:
            if edge['to'] == 'marital_status':
                edge['basis'] = ('Transferred national 15-24/25+ association; no observed Ankara age joint'
                                 if edge['from'] == 'age_group' else 'Observed Ankara 2025 calibration margin')
        graph['methods'] = dict(graph['methods'], **{strategy.model_version:
            'Rounding-sensitivity national broad-age seed, fitted by IPF to observed Ankara margins.'})
    return GeneratedPopulation(columns, manifest, profiles, timings)


def _draw(name: str, info: dict, band: str, sex: str, age: int, stream: Stream, cache: dict,
          drawn_record: dict[str, str | None] | None = None):
    if info.get("seeded_custom"):
        if age < info["min_age"]:
            return NOT_APPLICABLE
        lband = _labour_band(age)
        if lband is None:
            return NOT_APPLICABLE
        edu_val = (drawn_record or {}).get("education_level")
        isced = EDUCATION_TO_ISCED.get(str(edu_val or ""))
        key = (name, lband, sex, isced)
        cum = cache.get(key)
        if cum is None:
            weights = info["conditionals"].get((lband, sex, isced)) or info["conditionals"].get((lband, sex, None))
            cum = cumulative(weights) if weights and math.fsum(weights) > 0 else None
            cache[key] = cum
        if cum is None:
            return None
        return info["codes"][stream.weighted_index(cum)]
    if info["selection"] is None:
        return None
    if age < info["min_age"]:
        return NOT_APPLICABLE
    structural = info["provenance"]["structural_zeros"]
    single = info["provenance"].get("single_year_rows", structural)
    weights = info["conditionals"].get((band, sex, age) if single else (band, sex))
    if not weights:
        return None
    codes = info["codes"]
    key = (name, band, sex, age if single else None)
    cum = cache.get(key)
    if cum is None:
        w = [0.0 if structural and structural_zero(name, c, age) else weights[i] for i, c in enumerate(codes)]
        cum = cumulative(w) if math.fsum(w) > 0 else None
        cache[key] = cum
    if cum is None:
        return None
    return codes[stream.weighted_index(cum)]


def _weights(columns: dict, start: int, end: int, root_targets: dict, attr: dict, config: GenerationConfig, code: str) -> dict:
    idx = range(start, end)
    cells = sorted(root_targets, key=lambda k: (AGE_GROUPS.index(k[0]), k[1]))
    cell_index = {k: i for i, k in enumerate(cells)}
    root_membership = [cell_index[(columns["age_group"][i], columns["sex"][i])] for i in idx]
    counts = [0] * len(cells)
    for c in root_membership:
        counts[c] += 1
    design = [root_targets[cells[c]] / counts[c] for c in root_membership]
    for j, i in enumerate(idx):
        columns["design_weight"][i] = design[j]
    weights = list(design)
    margins = [Margin("population_age_sex", cells, [root_targets[k] for k in cells], root_membership)]
    used, info_of = [], {}
    for name, info in attr.items():
        sel = info.get("selection")
        if sel is None or sel.geo_level != "province":
            continue
        margin = _attribute_margin(name, info, columns, idx, root_targets)
        if margin is not None:
            margins.append(margin)
            used.append(info["option"].table_id)
            info_of[margin.name] = info
    report = {"province_code": code, "calibrated": False, "margins": ["population_age_sex", *used], "margins_not_calibrated": [],
              "weight_ratio_bounds": list(WEIGHT_RATIO_BOUNDS)}
    if config.calibrate and len(margins) > 1:
        # Margins are added in the dependency model's priority order and kept only if raking with them converges.
        # With few records in a province the margins can be jointly unattainable; raking would then oscillate and drive
        # weights towards zero. A dropped margin is reported (validation shows it as not calibrated), never forced.
        kept, best, best_rr = [margins[0]], list(weights), None
        lo_bound, hi_bound = WEIGHT_RATIO_BOUNDS
        hopeless = [d * lo_bound / 1000 for d in design]  # 1000× below the accepted range: raking for this margin is abandoned
        for margin in margins[1:]:
            trial = list(best)
            rr = rake(trial, kept + [margin], max_iter=RAKE_MAX_ITER, abandon_below=hopeless)
            provenance = info_of[margin.name]["provenance"]
            finite = all(w > 0 and math.isfinite(w) for w in trial)
            ratios = [w / d for w, d in zip(trial, design)] if finite else []
            if rr.converged and finite and lo_bound <= min(ratios) and max(ratios) <= hi_bound:
                kept.append(margin)
                best, best_rr = trial, rr
                provenance["calibration"] = {"imposed": True}
                continue
            if info_of[margin.name].get('strict_targets'):
                raise GenerationError(f'{margin.name}: opt-in calibration failed or weight bounds exceeded; target cannot be dropped')
            n = end - start
            if not (rr.converged and finite):
                why = f"raking with this margin did not converge with {n} records in the province"
            else:
                why = (f"matching it with {n} records would need weights from ×{min(ratios):.3g} to ×{max(ratios):.3g} of the "
                       f"design weights (accepted range ×{lo_bound:g}–×{hi_bound:g})")
            reason = (f"Not imposed on the weights: {why}. More records per province (e.g. --min-per-province) help.")
            report["margins_not_calibrated"].append({"margin": margin.name, "max_relative_error": rr.max_relative_error,
                                                     "records": n, "converged": rr.converged, "reason": reason})
            provenance["calibration"] = {"imposed": False, "reason": reason}
            provenance["limitations"].append(
                f"Population weights in this province are not calibrated to {margin.name} ({why}); weighted counts of this "
                "attribute follow the drawn records only.")
        weights = best
        report["margins"] = [m.name for m in kept]
        if best_rr is None:
            report.update(calibrated=False, converged=True, iterations=0, max_relative_error=0.0, unreachable_cells=[],
                          note="No attribute margin could be matched; design weights reproduce the root table exactly.")
        else:
            report.update(calibrated=True, converged=best_rr.converged, iterations=best_rr.iterations,
                          max_relative_error=best_rr.max_relative_error, unreachable_cells=best_rr.unreachable_cells)
    else:
        report.update(converged=True, iterations=0, max_relative_error=0.0, unreachable_cells=[],
                      note="Only the root table applies; design weights reproduce it exactly." if len(margins) == 1 else "Calibration disabled.")
    ratios = [w / d for w, d in zip(weights, design)]
    report["weight_ratio_min"] = min(ratios)
    report["weight_ratio_max"] = max(ratios)
    for j, i in enumerate(idx):
        columns["population_weight"][i] = weights[j]
    return report


def _attribute_margin(name: str, info: dict, columns: dict, idx: range, root_targets: dict) -> Margin | None:
    dims = TABLE_KINDS[info["option"].table_id].dims
    counts = info["selection"].counts()
    min_age = info["min_age"]
    keys = sorted(counts)
    position = {k: i for i, k in enumerate(keys)}
    membership = []
    for i in idx:
        value = columns[name][i]
        if value in (None, NOT_APPLICABLE) or columns["age"][i] < min_age:
            membership.append(None)
            continue
        parts = {"age_group": columns["age_group"][i], "sex": columns["sex"][i], "category": value}
        membership.append(position.get(tuple(parts[d] for d in dims)))
    # Scale the table to the root's universe population (per sex where the table has a sex dimension), so that
    # margins from different tables are consistent; the scale is reported in the provenance diagnostics.
    universe = {}
    for (band, sex), pop in root_targets.items():
        f = _universe_fraction(band, min_age)
        group = (sex,) if "sex" in dims else ()
        universe[group] = universe.get(group, 0.0) + pop * f
    totals = {}
    for k, v in counts.items():
        group = (k[dims.index("sex")],) if "sex" in dims else ()
        totals[group] = totals.get(group, 0.0) + v
    targets = []
    for k in keys:
        group = (k[dims.index("sex")],) if "sex" in dims else ()
        targets.append(counts[k] * universe.get(group, 0.0) / totals[group] if totals[group] > 0 else 0.0)
    # Redistribute target mass of cells that received no record over the reachable cells of the same group.
    present = [False] * len(keys)
    for c in membership:
        if c is not None:
            present[c] = True
    if info.get('strict_targets') and any(t > 0 and not ok for t, ok in zip(targets, present)):
        raise GenerationError(f'{name}: positive Ankara target has no records; opt-in model forbids target redistribution')
    groups: dict[tuple, list[int]] = {}
    for i, k in enumerate(keys):
        group = tuple(k[j] for j, d in enumerate(dims) if d != "category")
        groups.setdefault(group, []).append(i)
    redistributed = []
    for group, members in groups.items():
        lost = math.fsum(targets[i] for i in members if not present[i])
        kept = math.fsum(targets[i] for i in members if present[i])
        if lost > 0 and kept > 0:
            for i in members:
                targets[i] = targets[i] * (1 + lost / kept) if present[i] else 0.0
            redistributed.append({"group": list(group), "population": lost})
    info["provenance"]["diagnostics"]["calibration_redistributed"] = redistributed
    return Margin(info["option"].table_id, keys, targets, membership)


def _profile(profile_id: str, p: geo.Province, root: Selection, attr: dict, config: GenerationConfig) -> dict:
    root_prov = {"evidence": Evidence.DIRECT_SOURCE, "table_id": "population_age_sex", "geo_level": root.geo_level,
                 "geo_code": root.geo_code, "source_year": root.year, "source_ids": root.source_ids,
                 "method": "Controlled rounding of the record count over the province's age × sex cells."}
    fields = {
        "province_code": dict(root_prov),
        "age_group": dict(root_prov),
        "sex": dict(root_prov, note=VOCABULARIES["sex"].note),
        "age": {"evidence": Evidence.ASSUMED, "method": "Uniform within the five-year band; the open 90+ band is top-coded at 90.",
                "limitations": ["Single-year age is not observed; only the five-year band is."]},
        "nuts1_code": {"evidence": Evidence.DERIVED, "method": "From the province reference table."},
        "nuts2_code": {"evidence": Evidence.DERIVED, "method": "From the province reference table."},
        "nuts3_code": {"evidence": Evidence.DERIVED, "method": "From the province reference table."},
        "population_weight": {"evidence": Evidence.DERIVED,
                              "method": "Design weight (cell population ÷ cell records) raked to every province-level control used."},
    }
    for name, info in attr.items():
        fields[name] = info["provenance"]
    return {"profile_id": profile_id, "province_code": p.code, "province_name": p.name, "reference_year": config.reference_year,
            "fields": fields,
            "source_years": {k: v.get("source_year") for k, v in fields.items() if v.get("source_year") is not None}}


def _manifest(store: ControlStore, config: GenerationConfig, columns: dict, profiles: dict, allocation: list, calibration: list,
              excluded: list) -> dict:
    n = len(columns["synthetic_id"])
    weights = columns["population_weight"]
    mean = math.fsum(weights) / n
    cv = math.sqrt(math.fsum((w - mean) ** 2 for w in weights) / n) / mean
    content_hash = canonical_hash({c: columns[c] for c in COLUMNS if c not in ("population_weight", "design_weight")}
                                  | {"weights": [round(w, 6) for w in weights]})
    scope_code = config.provinces[0] if config.provinces and len(config.provinces) == 1 else "TR"
    population_id = f"pop-{scope_code}-{config.reference_year}-n{config.synthetic_size}-s{config.seed}-{content_hash[:8]}"
    covered = sorted({c for c in columns["province_code"]})
    used_sources = sorted({sid for prof in profiles.values() for f in prof["fields"].values() for sid in f.get("source_ids", [])})
    return {
        "population_id": population_id,
        "population_version": GENERATOR_VERSION,
        "generator_version": GENERATOR_VERSION,
        "rng_stream": STREAM_VERSION,
        "generated_at": utc_now(),
        "reference_year": config.reference_year,
        "seed": config.seed,
        "synthetic_size": n,
        "config": config.normalized(),
        "scope": {"label": (f"Türkiye — {len(covered)} of {len(geo.PROVINCES)} provinces with source data" if scope_code == "TR"
                            else geo.province(scope_code).name), "scope_code": scope_code,
                  "requested_provinces": sorted(config.provinces) if config.provinces else "all",
                  "provinces_with_records": covered, "province_count": len(covered), "province_reference_count": len(geo.PROVINCES),
                  "excluded": excluded},
        "represented_population": math.fsum(weights),
        "unrepresented_provinces": [a for a in allocation if a["records"] == 0],
        "allocation": {"method": "largest_remainder", "min_records_per_province": config.min_records_per_province,
                       "rule": "Proportional to province population; at least one record per covered province when the size allows.",
                       "provinces": allocation},
        "calibration": calibration,
        "weights": {"sum": math.fsum(weights), "mean": mean, "min": min(weights), "max": max(weights), "cv": cv,
                    "kish_design_effect": 1 + cv ** 2,
                    "definition": "population_weight = persons represented by the record. Design weight = cell population ÷ "
                                  "records in the cell (stratified, proportional allocation), then raked to the controls."},
        "source_versions": {"controls_fingerprint": store.fingerprint, "controls_built_at": store.built_at,
                            "sources": [s for s in store.sources if s["source_id"] in used_sources]},
        "dependency_model": dependency_graph(),
        "constraint_rules": [r.as_dict() for r in RULES],
        "profiles": profiles,
        "fields_not_modelled": NOT_MODELLED,
        "columns": list(COLUMNS),
        "content_sha256": content_hash,
        "label": "Synthetic population calibrated to official aggregate statistics. Fictional residents; no real person is represented.",
    }
