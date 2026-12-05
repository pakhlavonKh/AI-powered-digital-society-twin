"""National age-structure seeds for the IPF of attributes that are published by province only by sex.

Problem fixed (audit 2026-12-04): marital status and education are published per province by sex only. IPF from a flat
seed then reduces to "independent of age within sex", which produced e.g. ~60% married at every age from 15–19 to 90+.

Method: the province × sex IPF keeps the same margins (root age × sex counts and the province's sex × category table),
but starts from a *seed* carrying the national age × sex × category structure. IPF returns the maximum-entropy table
closest (in Kullback–Leibler divergence) to the seed that matches the province margins. The national age pattern
(odds ratios between ages and categories) is kept; the province level is fitted exactly. Zero cells in the national
register stay zero.

Sources (official, public; Eurostat reuse policy: Commission Decision 2011/833/EU, reuse with acknowledgement):

* ``demo_pjanmarsta``: population on 1 January by single year of age, sex and legal marital status, Türkiye. Supplied
  to Eurostat by TÜİK from the address-based register (ADNKS).
* ``lfsa_pgaed``: population in private households by educational attainment (ISCED 2011 groups 0–2, 3–4, 5–8), sex
  and five-year age group, Türkiye. Supplied by TÜİK from the Household Labour Force Survey.

Calibration-year discipline: the seed is built from ONE calibration year (default 2023). Later years of the same series
are kept for development (2024) and final evaluation (2025) and must not be used to build the seed.

Files are data and are git-ignored (``data/raw/eurostat/`` for raw downloads, ``data/processed/reference/`` for the
seed); this module and ``data/manifest.yaml`` carry the code and metadata. If the seed file is absent the generator
falls back to the flat seed and records that in provenance.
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
EUROSTAT_API = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/{dataset}?geo=TR&sinceTimePeriod={since}"
DATASETS = ("demo_pjanmarsta", "lfsa_pgaed")
MARITAL_CODES = {"SIN": "never_married", "MAR": "married", "DIV": "divorced", "WID": "widowed"}
ISCED_GROUPS = ("ED0-2", "ED3_4", "ED5-8")
# Education categories of the national vocabulary -> ISCED 2011 attainment group (TÜİK/Eurostat correspondence).
EDUCATION_TO_ISCED = {
    "illiterate": "ED0-2", "literate_no_diploma": "ED0-2", "primary": "ED0-2", "basic_8yr": "ED0-2",
    "lower_secondary": "ED0-2", "upper_secondary": "ED3_4", "higher_education": "ED5-8", "masters": "ED5-8",
    "doctorate": "ED5-8",
}
LFS_BANDS = ("15-19", "20-24", "25-29", "30-34", "35-39", "40-44", "45-49", "50-54", "55-59", "60-64", "65-69")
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
    """Download the two Eurostat tables for Türkiye (public API). Returns {dataset: sha256}."""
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
    pos = {k: i for i, k in enumerate(dims)}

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


def build(raw_dir: Path, out_path: Path, calibration_year: int = 2023) -> dict:
    files = {ds: raw_dir / f"{ds}_TR.json" for ds in DATASETS}
    missing = [str(p) for p in files.values() if not p.is_file()]
    if missing:
        raise AgeSeedError(f"Raw Eurostat files missing: {missing}. Run with --download first.")
    raw = {ds: p.read_bytes() for ds, p in files.items()}
    payload = {ds: json.loads(b) for ds, b in raw.items()}
    year = str(calibration_year)
    for ds, p in payload.items():
        if year not in p["dimension"]["time"]["category"]["index"]:
            raise AgeSeedError(f"{ds} has no {year} data")
    marital = _marital(payload["demo_pjanmarsta"], year)
    education, notes = _education(payload["lfsa_pgaed"], year)
    seed = {
        "seed_version": SEED_VERSION,
        "calibration_year": calibration_year,
        "geography": "TR (national)",
        "role": "calibration seed only. Later years of these series are development/evaluation data; never use them here.",
        "sources": {ds: {"dataset": ds, "provider": "Eurostat (data supplied by TÜİK)", "updated": payload[ds].get("updated"),
                         "label": payload[ds].get("label"), "raw_sha256": hashlib.sha256(raw[ds]).hexdigest(),
                         "url": EUROSTAT_API.format(dataset=ds, since=2018),
                         "licence": "Eurostat reuse policy (Commission Decision 2011/833/EU): reuse with acknowledgement"}
                    for ds in DATASETS},
        "marital_status": {"unit": "persons, 1 January", "rows": "single year of age 15..90 (90 = 90+)", "by_sex": marital,
                           "note": "Legal marital status. 'Separated' and 'unknown' are zero for Türkiye."},
        "education_level": {"unit": "thousand persons, private households", "rows": "five-year age band",
                            "groups": list(ISCED_GROUPS), "category_to_group": EDUCATION_TO_ISCED, "by_sex": education,
                            "notes": notes},
    }
    body = json.dumps(seed, ensure_ascii=False, indent=1, sort_keys=True).encode()
    seed_sha = hashlib.sha256(body).hexdigest()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(body)
    return {"path": str(out_path), "sha256": seed_sha, "calibration_year": calibration_year,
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
        ds = "demo_pjanmarsta" if attribute == "marital_status" else "lfsa_pgaed"
        src = self.data["sources"][ds]
        block = self.data[attribute]
        return {"seed_version": self.data["seed_version"], "seed_sha256": self.sha256, "dataset": ds,
                "provider": src["provider"], "source_updated": src["updated"], "raw_sha256": src["raw_sha256"],
                "calibration_year": self.calibration_year, "geography": self.data["geography"],
                "rows": block["rows"], "notes": block.get("notes") or [block.get("note")]}

    def supports(self, attribute: str) -> bool:
        return attribute in ("marital_status", "education_level") and attribute in self.data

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
        return None


def _lfs_band(age: int) -> str | None:
    if age < 15:
        return None
    if age >= 70:
        return "70-74"  # 75+ carries the 70-74 shape (ASSUMED, documented in the seed notes)
    low = age // 5 * 5
    return f"{low}-{low + 4}"


def load(path: Path | None) -> AgeSeeds | None:
    if path is None or not Path(path).is_file():
        return None
    body = Path(path).read_bytes()
    data = json.loads(body)
    if data.get("seed_version") != SEED_VERSION:
        raise AgeSeedError(f"Unsupported age seed version {data.get('seed_version')!r}")
    for sex in ("male", "female"):
        if sex not in data["marital_status"]["by_sex"] or sex not in data["education_level"]["by_sex"]:
            raise AgeSeedError(f"Age seed lacks {sex}")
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
            "calibration_year": seeds.calibration_year, "raw_files": checks,
            "message": ("Age calibration active (national age × sex seed, calibration year "
                        f"{seeds.calibration_year})." if not mismatched else
                        f"Raw files {mismatched} differ from the checksums recorded in the seed; rebuild the seed.")}


def population_calibration(manifest: dict) -> dict:
    """How a generated population was calibrated, from its manifest (old manifests: flat seed)."""
    seeds = manifest.get("source_versions", {}).get("age_seeds")
    if seeds:
        return {"mode": "national_age_seeds", "calibrated": True, "calibration_year": seeds.get("calibration_year"),
                "seed_sha256": seeds.get("seed_sha256"),
                "label": f"Age-calibrated (national {seeds.get('calibration_year')} age seed)"}
    if manifest.get("statistical_strategy"):
        return {"mode": "ankara_marital_transfer", "calibrated": True, "calibration_year": 2025, "seed_sha256": None,
                "label": "Experimental Ankara broad-age marital transfer"}
    return {"mode": "flat_seed", "calibrated": False, "calibration_year": None, "seed_sha256": None,
            "label": "Not age-calibrated (former generator)",
            "warning": ("Marital status and education are independent of age within sex in this population; held-out "
                        "accuracy is poor (see Validation). Rebuild the age seed and generate a new population.")}

