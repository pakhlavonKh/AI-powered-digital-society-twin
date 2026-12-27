"""National age-structure seeds for the IPF of attributes that are published by province only as margins or rates.

Problem fixed (audit 2026-12-04 & 2026-12-26):
1. Marital status and education are published per province by sex only. IPF from a flat seed reduced to "independent of
   age within sex", producing ~60% married at ages 15–19.
2. Labour-force status (``labour_status``) was completely unseeded (``None``) across all 81 provinces because provincial
   HLFS publishes headline rates (``employment_rate``, ``unemployment_rate``, ``labor_force_participation_rate``) rather
   than age × sex × education person tables, causing ``socioeconomic.py`` to misclassify 100% of working-age adults
   (26–64) as ``not_in_labour_force``.

Method:
* Marital status and education keep the province × sex IPF margins (root age × sex counts and the province's sex ×
  category table), starting from the national calibration-year age × sex × category seed (KL-divergence I-projection).
* Labour status starts from the 4-way national HLFS seed ``sex × five-year age band × ISCED education × ILO labour
  status`` (with ages 70–74 and 75+ anchored directly to ``lfsa_pganws``) and is fitted per province via 2-way IPF to
  the province's fitted ``age × sex × ISCED`` population rows and the province's observed 15+ HLFS employment,
  unemployment, and inactivity shares from ``labor_force_indicators.csv`` (tagged ``REGIONAL_SURVEY_INFERENCE``).

Sources (official, public; Eurostat reuse policy: Commission Decision 2011/833/EU, reuse with acknowledgement):

* ``demo_pjanmarsta``: population on 1 January by single year of age, sex and legal marital status, Türkiye (ADNKS).
* ``lfsa_pgaed``: population in private households by educational attainment (ISCED 2011 groups 0–2, 3–4, 5–8), sex
  and five-year age group, Türkiye (TÜİK HLFS).
* ``lfsa_egaed``: employed persons in private households by educational attainment (ISCED 0–2, 3–4, 5–8), sex and
  five-year age group, Türkiye (TÜİK HLFS).
* ``lfsa_agaed``: active labour force (employed + unemployed) by educational attainment (ISCED 0–2, 3–4, 5–8), sex
  and five-year age group, Türkiye (TÜİK HLFS).
* ``lfsa_pganws``: population in private households by sex, five-year age group (including ``70-74`` and ``75+``) and
  ILO working status (``POP``, ``EMP``, ``UNE``, ``INAC``), Türkiye (TÜİK HLFS).

Calibration-year discipline: the seed is built from ONE calibration year (default 2023). Later years of the same series
are kept strictly for development (2024) and held-out final evaluation (2025) and must never be used to build the seed.
"""

from __future__ import annotations

import hashlib
import json
import math
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from societytwin.national.vocab import TOP_CODE_AGE

SEED_VERSION = "national-age-seeds-1"
SEED_VERSION_V2 = "national-age-seeds-2"
SUPPORTED_SEED_VERSIONS = (SEED_VERSION, SEED_VERSION_V2)

EUROSTAT_API = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/{dataset}?geo=TR&sinceTimePeriod={since}"
CORE_DATASETS = ("demo_pjanmarsta", "lfsa_pgaed")
LABOUR_DATASETS = ("lfsa_egaed", "lfsa_agaed", "lfsa_pganws")
DATASETS = CORE_DATASETS + LABOUR_DATASETS

MARITAL_CODES = {"SIN": "never_married", "MAR": "married", "DIV": "divorced", "WID": "widowed"}
LABOUR_CODES = ("employed", "unemployed", "not_in_labour_force")
ISCED_GROUPS = ("ED0-2", "ED3_4", "ED5-8")
# Education categories of the national vocabulary -> ISCED 2011 attainment group (TÜİK/Eurostat correspondence).
EDUCATION_TO_ISCED = {
    "illiterate": "ED0-2", "literate_no_diploma": "ED0-2", "primary": "ED0-2", "basic_8yr": "ED0-2",
    "lower_secondary": "ED0-2", "upper_secondary": "ED3_4", "higher_education": "ED5-8", "masters": "ED5-8",
    "doctorate": "ED5-8",
}
LFS_BANDS = ("15-19", "20-24", "25-29", "30-34", "35-39", "40-44", "45-49", "50-54", "55-59", "60-64", "65-69")
LABOUR_BANDS = LFS_BANDS + ("70-74", "75+")
SEX_CODES = {"M": "male", "F": "female"}


class AgeSeedError(ValueError):
    pass


# ------------------------------------------------------------------------------------------------ JSON-stat reader
def _jsonstat(payload: dict) -> tuple[list[str], dict[tuple, float]]:
    dims = payload["id"]
    cats = []
    for k in dims:
        idx = payload["dimension"][k]["category"]["index"]
        cats.append(sorted(idx, key=lambda c: idx[c]))
    strides = []
    s = 1
    for size in reversed(payload["size"]):
        strides.insert(0, s)
        s *= size
    out = {}
    for flat, v in payload["value"].items():
        flat = int(flat)
        key = []
        for stride, c in zip(strides, cats):
            key.append(c[flat // stride])
            flat %= stride
        out[tuple(key)] = float(v) if v is not None else 0.0
    return dims, out


def download(raw_dir: Path, since: int = 2018) -> dict:
    """Download the official Eurostat/TÜİK tables for Türkiye (public API). Returns {dataset: sha256}."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    out = {}
    for ds in DATASETS:
        req = urllib.request.Request(EUROSTAT_API.format(dataset=ds, since=since), headers={"User-Agent": "societytwin"})
        with urllib.request.urlopen(req, timeout=120) as r:  # noqa: S310 - fixed https host
            body = r.read()
        payload = json.loads(body)
        if "error" in payload:
            raise AgeSeedError(f"{ds}: {payload['error']}")
        (raw_dir / f"{ds}_TR.json").write_bytes(body)
        out[ds] = hashlib.sha256(body).hexdigest()
    return out


# ------------------------------------------------------------------------------------------------ build
def _marital(payload: dict, year: str) -> dict:
    dims, vals = _jsonstat(payload)
    pos = {k: i for i, k in enumerate(dims)}
    out: dict = {sex: {} for sex in SEX_CODES.values()}
    for key, v in vals.items():
        if key[pos["time"]] != year or key[pos["sex"]] not in SEX_CODES or key[pos["marsta"]] not in MARITAL_CODES:
            continue
        age_code = key[pos["age"]]
        if age_code == "Y_OPEN":
            age = TOP_CODE_AGE
        elif age_code.startswith("Y") and age_code[1:].isdigit():
            age = min(int(age_code[1:]), TOP_CODE_AGE)
        else:
            continue
        if age < 15:
            continue
        cell = out[SEX_CODES[key[pos["sex"]]]].setdefault(str(age), {c: 0.0 for c in MARITAL_CODES.values()})
        cell[MARITAL_CODES[key[pos["marsta"]]]] += v
    if not all(len(out[s]) == TOP_CODE_AGE - 15 + 1 for s in out):
        raise AgeSeedError(f"demo_pjanmarsta: incomplete single-year ages for {year}")
    return out


def _education(payload: dict, year: str) -> tuple[dict, list[str]]:
    dims, vals = _jsonstat(payload)

    def get(sex: str, age: str, isced: str) -> float | None:
        key = {"freq": "A", "unit": "THS_PER", "sex": sex, "age": age, "isced11": isced, "geo": "TR", "time": year}
        return vals.get(tuple(key[d] for d in dims))

    out: dict = {}
    notes = []
    for code, sex in SEX_CODES.items():
        bands = {}
        for band in LFS_BANDS:
            row = {g: get(code, f"Y{band}", g) for g in ISCED_GROUPS}
            if any(v is None for v in row.values()):
                raise AgeSeedError(f"lfsa_pgaed: missing {band} {sex} {year}")
            bands[band] = row
        # 70-74 = 50-74 minus the published 50-54 … 65-69 bands (counts are additive)
        row = {}
        for g in ISCED_GROUPS:
            total = get(code, "Y50-74", g)
            parts = [get(code, f"Y{b}", g) for b in ("50-54", "55-59", "60-64", "65-69")]
            if total is None or any(p is None for p in parts):
                raise AgeSeedError(f"lfsa_pgaed: cannot derive 70-74 for {sex} {year}")
            row[g] = max(total - sum(parts), 0.0)
        bands["70-74"] = row
        out[sex] = bands
    notes.append("70-74 derived as Y50-74 minus Y50-54..Y65-69 (additive thousands).")
    notes.append("75+ is not covered by the LFS table: the 70-74 attainment shape is carried to 75-79 ... 90+ (ASSUMED). "
                 "This overstates attainment for the oldest ages; province margins correct the level, not the age shape.")
    return out, notes


def _labour(
    pgaed_payload: dict,
    egaed_payload: dict,
    agaed_payload: dict,
    pganws_payload: dict,
    year: str,
) -> tuple[dict, dict, list[str]]:
    """Build 4-way (sex × age_band × ISCED × labour_status) and 3-way (sex × age_band × labour_status) HLFS seeds."""
    dims_p, vals_p = _jsonstat(pgaed_payload)
    dims_e, vals_e = _jsonstat(egaed_payload)
    dims_a, vals_a = _jsonstat(agaed_payload)
    dims_w, vals_w = _jsonstat(pganws_payload)

    def _ea(vals: dict, dims: list[str], sex: str, age: str, isced: str) -> float:
        key = {"freq": "A", "unit": "THS_PER", "sex": sex, "age": age, "isced11": isced, "geo": "TR", "time": year}
        v = vals.get(tuple(key[d] for d in dims))
        return max(float(v), 0.0) if v is not None else 0.0

    def _ws(sex: str, age: str, wstatus: str) -> float:
        key = {"freq": "A", "unit": "THS_PER", "sex": sex, "citizen": "TOTAL", "age": age, "wstatus": wstatus,
               "geo": "TR", "time": year}
        v = vals_w.get(tuple(key[d] for d in dims_w))
        return max(float(v), 0.0) if v is not None else 0.0

    by_sex_age: dict[str, dict[str, dict[str, float]]] = {}
    by_sex_age_isced: dict[str, dict[str, dict[str, dict[str, float]]]] = {}

    for code, sex in SEX_CODES.items():
        sa_bands: dict[str, dict[str, float]] = {}
        sai_bands: dict[str, dict[str, dict[str, float]]] = {}

        # 1. Direct 3-way age × sex × labour_status from lfsa_pganws (covers 15-19..70-74 AND Y_GE75 directly!)
        for band in LABOUR_BANDS:
            age_code = "Y_GE75" if band == "75+" else f"Y{band}"
            pop = _ws(code, age_code, "POP")
            emp = min(pop, _ws(code, age_code, "EMP"))
            ina = min(max(pop - emp, 0.0), _ws(code, age_code, "INAC"))
            une_obs = _ws(code, age_code, "UNE")
            une = une_obs if une_obs > 0 else max(pop - emp - ina, 0.0)
            tot = emp + une + ina
            if tot <= 0:
                raise AgeSeedError(f"lfsa_pganws: missing {band} {sex} {year}")
            sa_bands[band] = {
                "employed": round(emp, 4),
                "unemployed": round(une, 4),
                "not_in_labour_force": round(max(pop - emp - une, 0.0) if tot <= 0 else ina, 4),
            }

        # 2. 4-way age × sex × ISCED × labour_status from lfsa_pgaed, lfsa_egaed, lfsa_agaed
        for band in LFS_BANDS:
            isced_cells: dict[str, dict[str, float]] = {}
            for g in ISCED_GROUPS:
                pop = _ea(vals_p, dims_p, code, f"Y{band}", g)
                act = min(pop, _ea(vals_a, dims_a, code, f"Y{band}", g))
                emp = min(act, _ea(vals_e, dims_e, code, f"Y{band}", g))
                une = max(act - emp, 0.0)
                ina = max(pop - act, 0.0)
                if emp + une + ina <= 0:
                    # Fallback to age × sex marginal rate if an ISCED cell is suppressed in HLFS (e.g. 15-19 ED5-8)
                    base_sa = sa_bands[band]
                    isced_cells[g] = dict(base_sa)
                else:
                    isced_cells[g] = {
                        "employed": round(emp, 4),
                        "unemployed": round(une, 4),
                        "not_in_labour_force": round(ina, 4),
                    }
            sai_bands[band] = isced_cells

        # 70-74 derived as Y50-74 minus Y50-54..Y65-69 across pgaed, egaed, agaed
        cells_70_74: dict[str, dict[str, float]] = {}
        for g in ISCED_GROUPS:
            pop = max(_ea(vals_p, dims_p, code, "Y50-74", g) - sum(_ea(vals_p, dims_p, code, f"Y{b}", g) for b in ("50-54", "55-59", "60-64", "65-69")), 0.0)
            act = min(pop, max(_ea(vals_a, dims_a, code, "Y50-74", g) - sum(_ea(vals_a, dims_a, code, f"Y{b}", g) for b in ("50-54", "55-59", "60-64", "65-69")), 0.0))
            emp = min(act, max(_ea(vals_e, dims_e, code, "Y50-74", g) - sum(_ea(vals_e, dims_e, code, f"Y{b}", g) for b in ("50-54", "55-59", "60-64", "65-69")), 0.0))
            une = max(act - emp, 0.0)
            ina = max(pop - act, 0.0)
            cells_70_74[g] = (
                {"employed": round(emp, 4), "unemployed": round(une, 4), "not_in_labour_force": round(ina, 4)}
                if (emp + une + ina) > 0
                else dict(sa_bands["70-74"])
            )
        sai_bands["70-74"] = cells_70_74

        # 75+ uses directly observed lfsa_pganws Y_GE75 shares (not assumed 70-74 levels!), modulated softly by 70-74 ISCED odds
        sa_75 = sa_bands["75+"]
        sa_70 = sa_bands["70-74"]
        tot_75 = sum(sa_75.values())
        tot_70 = sum(sa_70.values())
        emp_ratio_75_vs_70 = ((sa_75["employed"] / tot_75) / max(sa_70["employed"] / tot_70, 1e-6)) if (tot_75 > 0 and tot_70 > 0) else 0.45
        une_share_75 = (sa_75["unemployed"] / tot_75) if tot_75 > 0 else 0.0
        cells_75_plus: dict[str, dict[str, float]] = {}
        for g in ISCED_GROUPS:
            c70 = cells_70_74[g]
            t70 = sum(c70.values())
            p_emp_70 = (c70["employed"] / t70) if t70 > 0 else (sa_75["employed"] / max(tot_75, 1.0))
            p_emp_75 = min(0.60, max(0.0, p_emp_70 * emp_ratio_75_vs_70))
            p_une_75 = min(max(0.0, 1.0 - p_emp_75), une_share_75)
            p_ina_75 = max(0.0, 1.0 - p_emp_75 - p_une_75)
            cells_75_plus[g] = {
                "employed": round(p_emp_75 * 100.0, 4),
                "unemployed": round(p_une_75 * 100.0, 4),
                "not_in_labour_force": round(p_ina_75 * 100.0, 4),
            }
        sai_bands["75+"] = cells_75_plus

        by_sex_age[sex] = sa_bands
        by_sex_age_isced[sex] = sai_bands

    notes = [
        "15-19..65-69 4-way counts observed directly from Eurostat/TÜİK HLFS lfsa_pgaed, lfsa_egaed, and lfsa_agaed (unemployed = active - employed; inactive = population - active).",
        "70-74 4-way counts derived as Y50-74 minus Y50-54..Y65-69 across lfsa_pgaed, lfsa_egaed, and lfsa_agaed.",
        "75+ employment, unemployment, and inactivity levels observed directly from Eurostat/TÜİK lfsa_pganws (Y_GE75), with within-75+ ISCED differentiation transferred from 70-74 odds.",
        "When raked per province via IPF against labor_force_indicators.csv (15+ employment_rate, unemployment_rate, labor_force_participation_rate), person-level draws carry REGIONAL_SURVEY_INFERENCE evidence because HLFS targets are sample-survey rates with 95% CIs over private households.",
    ]
    return by_sex_age, by_sex_age_isced, notes


def build(raw_dir: Path, out_path: Path, calibration_year: int = 2023) -> dict:
    core_files = {ds: raw_dir / f"{ds}_TR.json" for ds in CORE_DATASETS}
    missing = [str(p) for p in core_files.values() if not p.is_file()]
    if missing:
        raise AgeSeedError(f"Raw Eurostat files missing: {missing}. Run with --download first.")

    labour_files = {ds: raw_dir / f"{ds}_TR.json" for ds in LABOUR_DATASETS}
    include_labour = all(p.is_file() for p in labour_files.values())
    active_datasets = CORE_DATASETS + (LABOUR_DATASETS if include_labour else ())
    files = {ds: raw_dir / f"{ds}_TR.json" for ds in active_datasets}

    raw = {ds: p.read_bytes() for ds, p in files.items()}
    payload = {ds: json.loads(b) for ds, b in raw.items()}
    year = str(calibration_year)
    for ds, p in payload.items():
        if year not in p["dimension"]["time"]["category"]["index"]:
            raise AgeSeedError(f"{ds} has no {year} data")
    marital = _marital(payload["demo_pjanmarsta"], year)
    education, notes = _education(payload["lfsa_pgaed"], year)

    seed_ver = SEED_VERSION_V2 if include_labour else SEED_VERSION
    seed: dict = {
        "seed_version": seed_ver,
        "calibration_year": calibration_year,
        "geography": "TR (national)",
        "role": "calibration seed only. Later years of these series are development/evaluation data; never use them here.",
        "sources": {ds: {"dataset": ds, "provider": "Eurostat (data supplied by TÜİK)", "updated": payload[ds].get("updated"),
                         "label": payload[ds].get("label"), "raw_sha256": hashlib.sha256(raw[ds]).hexdigest(),
                         "url": EUROSTAT_API.format(dataset=ds, since=2018),
                         "licence": "Eurostat reuse policy (Commission Decision 2011/833/EU): reuse with acknowledgement"}
                    for ds in active_datasets},
        "marital_status": {"unit": "persons, 1 January", "rows": "single year of age 15..90 (90 = 90+)", "by_sex": marital,
                           "note": "Legal marital status. 'Separated' and 'unknown' are zero for Türkiye."},
        "education_level": {"unit": "thousand persons, private households", "rows": "five-year age band",
                            "groups": list(ISCED_GROUPS), "category_to_group": EDUCATION_TO_ISCED, "by_sex": education,
                            "notes": notes},
    }
    if include_labour:
        by_sa, by_sai, lab_notes = _labour(
            payload["lfsa_pgaed"],
            payload["lfsa_egaed"],
            payload["lfsa_agaed"],
            payload["lfsa_pganws"],
            year,
        )
        seed["labour_status"] = {
            "unit": "thousand persons, private households",
            "rows": "five-year age band (15-19..70-74) and 75+ × ISCED group",
            "categories": list(LABOUR_CODES),
            "groups": list(ISCED_GROUPS),
            "category_to_group": EDUCATION_TO_ISCED,
            "by_sex_age": by_sa,
            "by_sex_age_isced": by_sai,
            "notes": lab_notes,
        }

    body = json.dumps(seed, ensure_ascii=False, indent=1, sort_keys=True).encode()
    seed_sha = hashlib.sha256(body).hexdigest()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(body)
    return {"path": str(out_path), "sha256": seed_sha, "seed_version": seed_ver, "calibration_year": calibration_year,
            "includes_labour_status": include_labour,
            "raw_sha256": {ds: s["raw_sha256"] for ds, s in seed["sources"].items()}}


# ------------------------------------------------------------------------------------------------ use
@dataclass(frozen=True)
class AgeSeeds:
    data: dict
    sha256: str
    path: str

    @property
    def calibration_year(self) -> int:
        return int(self.data["calibration_year"])

    def provenance(self, attribute: str) -> dict:
        if attribute == "marital_status":
            ds = "demo_pjanmarsta"
            extra_ds = ["demo_pjanmarsta"]
        elif attribute == "education_level":
            ds = "lfsa_pgaed"
            extra_ds = ["lfsa_pgaed"]
        elif attribute == "labour_status":
            ds = "lfsa_egaed"
            extra_ds = [d for d in ("lfsa_pgaed", "lfsa_egaed", "lfsa_agaed", "lfsa_pganws") if d in self.data["sources"]]
        else:
            raise KeyError(f"Unsupported seeded attribute {attribute!r}")
        src = self.data["sources"][ds]
        block = self.data[attribute]
        return {
            "seed_version": self.data["seed_version"],
            "seed_sha256": self.sha256,
            "dataset": "+".join(extra_ds) if len(extra_ds) > 1 else ds,
            "datasets": extra_ds,
            "provider": src["provider"],
            "source_updated": src["updated"],
            "raw_sha256": src["raw_sha256"],
            "calibration_year": self.calibration_year,
            "geography": self.data["geography"],
            "rows": block["rows"],
            "notes": block.get("notes") or [block.get("note")],
        }

    def supports(self, attribute: str) -> bool:
        return attribute in ("marital_status", "education_level", "labour_status") and attribute in self.data

    def row(self, attribute: str, sex: str, age: int, codes: tuple[str, ...]) -> list[float] | None:
        """Seed weights over ``codes`` for one exact age (national shares; None if the seed has no row)."""
        if attribute == "marital_status":
            cell = self.data["marital_status"]["by_sex"].get(sex, {}).get(str(min(age, TOP_CODE_AGE)))
            if not cell:
                return None
            total = math.fsum(cell.values())
            return [cell.get(c, 0.0) / total if total > 0 else 0.0 for c in codes]
        if attribute == "education_level":
            block = self.data["education_level"]
            bands = block["by_sex"].get(sex, {})
            band = _lfs_band(age)
            cell = bands.get(band) if band else None
            if not cell:
                return None
            total = math.fsum(cell.values())
            shares = {g: cell[g] / total for g in cell} if total > 0 else {}
            mapping = block["category_to_group"]
            # Categories outside the ISCED mapping (e.g. 'unknown') get a constant seed: no age pattern is imposed.
            return [shares.get(mapping[c], 0.0) if c in mapping else 1.0 for c in codes]
        if attribute == "labour_status" and "labour_status" in self.data:
            band = _labour_band(age)
            if band is None:
                return None
            cell = self.data["labour_status"]["by_sex_age"].get(sex, {}).get(band)
            if not cell:
                return None
            total = math.fsum(cell.values())
            return [cell.get(c, 0.0) / total if total > 0 else 0.0 for c in codes]
        return None

    def labour_row(
        self,
        sex: str,
        age: int,
        education_or_isced: str | None,
        codes: tuple[str, ...] = LABOUR_CODES,
    ) -> list[float] | None:
        """4-way HLFS conditional seed weights ``P(labour_status | sex, age, education)`` over ``codes``."""
        if "labour_status" not in self.data or age < 15:
            return None
        band = _labour_band(age)
        if band is None:
            return None
        block = self.data["labour_status"]
        mapping = block.get("category_to_group", EDUCATION_TO_ISCED)
        isced = (
            education_or_isced
            if education_or_isced in ISCED_GROUPS
            else mapping.get(str(education_or_isced or ""))
        )
        cell = None
        if isced is not None:
            cell = block.get("by_sex_age_isced", {}).get(sex, {}).get(band, {}).get(isced)
        if not cell:
            cell = block.get("by_sex_age", {}).get(sex, {}).get(band)
        if not cell:
            return None
        total = math.fsum(cell.values())
        return [cell.get(c, 0.0) / total if total > 0 else 0.0 for c in codes]


def _lfs_band(age: int) -> str | None:
    if age < 15:
        return None
    if age >= 70:
        return "70-74"  # 75+ carries the 70-74 shape for education (ASSUMED, documented in the seed notes)
    low = age // 5 * 5
    return f"{low}-{low + 4}"


def _labour_band(age: int) -> str | None:
    if age < 15:
        return None
    if age >= 75:
        return "75+"  # Directly observed Y_GE75 in lfsa_pganws
    low = age // 5 * 5
    return f"{low}-{low + 4}"


def load(path: Path | None) -> AgeSeeds | None:
    if path is None or not Path(path).is_file():
        return None
    body = Path(path).read_bytes()
    data = json.loads(body)
    if data.get("seed_version") not in SUPPORTED_SEED_VERSIONS:
        raise AgeSeedError(f"Unsupported age seed version {data.get('seed_version')!r}")
    for sex in ("male", "female"):
        if sex not in data["marital_status"]["by_sex"] or sex not in data["education_level"]["by_sex"]:
            raise AgeSeedError(f"Age seed lacks {sex}")
        if "labour_status" in data and (
            sex not in data["labour_status"].get("by_sex_age", {})
            or sex not in data["labour_status"].get("by_sex_age_isced", {})
        ):
            raise AgeSeedError(f"Age seed labour_status lacks {sex}")
    return AgeSeeds(data, hashlib.sha256(body).hexdigest(), str(path))


def verify(seeds: AgeSeeds, raw_dir: Path) -> dict:
    """Integrity check: recompute the raw files' SHA-256 and compare with the checksums recorded in the seed."""
    out = {}
    for ds, src in seeds.data["sources"].items():
        path = Path(raw_dir) / f"{ds}_TR.json"
        if not path.is_file():
            out[ds] = {"status": "raw_absent", "recorded_sha256": src["raw_sha256"]}
            continue
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        out[ds] = {"status": "match" if actual == src["raw_sha256"] else "mismatch", "recorded_sha256": src["raw_sha256"],
                   "actual_sha256": actual}
    return out


def status(path: Path | None, enabled: bool, raw_dir: Path) -> dict:
    """Visible calibration status for the API/UI: available, missing, disabled or invalid (never silent)."""
    instructions = ("Build it with: PYTHONPATH=src python -m societytwin.national build-age-seeds --download "
                    "(public Eurostat data supplied by TÜİK; see docs/statistical-accuracy-and-validation.md).")
    if not enabled:
        return {"status": "disabled", "calibrated_generation": False,
                "message": "Age calibration is disabled (SOCIETYTWIN_AGE_SEEDS=none): new populations use the former flat seed."}
    if path is None or not Path(path).is_file():
        return {"status": "missing", "calibrated_generation": False,
                "message": "No national age seed file: new populations are generated WITHOUT age calibration (marital "
                           "status and education independent of age within sex). " + instructions}
    try:
        seeds = load(path)
    except (AgeSeedError, ValueError, KeyError) as exc:
        return {"status": "invalid", "calibrated_generation": False, "message": f"Age seed file is invalid: {exc}. " + instructions}
    checks = verify(seeds, raw_dir)
    mismatched = [k for k, v in checks.items() if v["status"] == "mismatch"]
    return {"status": "available" if not mismatched else "integrity_warning", "calibrated_generation": True,
            "seed_version": seeds.data["seed_version"], "seed_sha256": seeds.sha256,
            "calibration_year": seeds.calibration_year,
            "supports_labour_status": seeds.supports("labour_status"),
            "raw_files": checks,
            "message": ("Age & HLFS calibration active (national age × sex × education × labour seed, calibration year "
                        f"{seeds.calibration_year})." if not mismatched else
                        f"Raw files {mismatched} differ from the checksums recorded in the seed; rebuild the seed.")}


def population_calibration(manifest: dict) -> dict:
    """How a generated population was calibrated, from its manifest (old manifests: flat seed)."""
    seeds = manifest.get("source_versions", {}).get("age_seeds")
    if seeds:
        return {"mode": "national_age_seeds", "calibrated": True, "calibration_year": seeds.get("calibration_year"),
                "seed_version": seeds.get("seed_version"),
                "seed_sha256": seeds.get("seed_sha256"),
                "label": f"Age-calibrated (national {seeds.get('calibration_year')} age seed)"}
    if manifest.get("statistical_strategy"):
        return {"mode": "ankara_marital_transfer", "calibrated": True, "calibration_year": 2025, "seed_sha256": None,
                "label": "Experimental Ankara broad-age marital transfer"}
    return {"mode": "flat_seed", "calibrated": False, "calibration_year": None, "seed_sha256": None,
            "label": "Not age-calibrated (former generator)",
            "warning": ("Marital status and education are independent of age within sex in this population; held-out "
                        "accuracy is poor (see Validation). Rebuild the age seed and generate a new population.")}
