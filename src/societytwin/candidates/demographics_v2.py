"""Evidence-aware experimental applicant demographics, not applicant calibration."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from societytwin.common import canonical_json
from societytwin.national.geography import _BY_NAME, _ROWS, name_key
from societytwin.national.rng import Stream, STREAM_VERSION, cumulative, MAX_SEED
from .contracts_v2 import CandidateV2, CohortManifest, CohortV2, Contract, Demographics, EvidenceRef

GENERATOR_VERSION = 'candidate-demographic-v2.3'
SOURCE_COMMIT = 'de2692e0469123ef958dd1474bb3e1c89584d93a'
FILES = {
    'entrant_age_sex': ('yok_entrant_age_gender_2025_2026.csv', '698e40915069f3b398865df5b97f888fe9d3a664d3945540f8af2151c470e2b6'),
    'province_graduates': ('meb_province_hs_graduates_2024_2025.csv', '3f3d253f62b7fcb3f5f6c1df2a7d4c10aaafdb47df428bcb8201d044cb136dbc'),
    'applicants': ('osym_national_applicants_2019_2026.csv', '1aefd21595d9661476fa3c796366d00e2496373e5ae3df44a2a42c6813a5482e'),
    'scores': ('osym_cumulative_score_distributions_2019_2026.csv', 'da6fd10be34aac00c24b6df4132b5f666d45cf4d19817b4ab577727a6dcda42c'),
    'school_cohorts': ('meb_province_12th_grade_cohorts_2025_2026.csv', '02cdf9ffacd46460226c74ae95f8ec86287ce5a7a1d592b05be5c658c9f1ad0f'),
    'graduation_status': ('osym_graduation_status_placements_2021_2026.csv','2951a233db0729304d77d28222a21bb7064d0685a3a5807b0ed1b59fb97b9c64'),
    'school_type': ('osym_highschool_type_placements_2021_2026.csv','a1548a402b0e446c83876b3d679eacdd06d070bb49906bd4df1113c4b237b12a'),
    'retake': ('osym_2021_retake_count_by_score_bin.csv','94edc148fcce0034c1f61cf1c4b137c21b374f820fcc9264c517691ded0d8bd1'),
    'province_mobility': ('yok_2021_province_mobility_and_rank.csv','15d2479242f2ea7005251c57a4d9d2e0550556ff678c0c49da964461c8f6744a'),
    'regional_mobility': ('yok_2021_regional_od_matrix.csv','5a9ee4ac3519f7338ab8f6897f0b3e2ff83262d9be32de0b039522733cdd28ff'),
    'ankara_flows': ('yok_2021_ankara_od_flows.csv','db1a816140185d024584baaf9cc1bdea5d87c68496e9d22f1fb9adde8f8a3ab0'),
}
SOURCE_ROOT = 'tuik_province_data/osym/evidence/'

class DemographicConfig(Contract):
    version: Literal['demographic-transfer-v1'] = 'demographic-transfer-v1'
    reference_cycle: int = Field(default=2026, ge=1900, le=9999)
    target_universe: Literal['experimental_synthetic_university_applicants'] = 'experimental_synthetic_university_applicants'
    catalog_scope: str = 'Ankara institutions; not a complete national choice set'
    mode: Literal['evidence_required', 'statistical_transfer', 'experimental_fallback'] = 'statistical_transfer'
    allow_transfer: bool = False
    entrant_year: str = '2025-2026'
    graduate_year: str = '2024-2025'
    degree_levels: tuple[Literal['OnLisans', 'Lisans'], ...] = ('OnLisans', 'Lisans')
    modality: Literal['Orgun'] = 'Orgun'
    origin_scope: tuple[str, ...] = ()
    education_strategy: Literal['unknown', 'graduation_status_preference_applicants'] = 'unknown'
    missing_policy: Literal['error', 'unknown'] = 'error'
    fallback_age_sex: tuple[tuple[int, Literal['male','female'], int], ...] = ()
    fallback_provinces: tuple[tuple[str, int], ...] = ()
    fallback_version: str | None = None
    evidence_sources: dict[str, tuple[str, str]] = Field(default_factory=dict)

    @model_validator(mode='after')
    def check_policy(self):
        valid = {r[0] for r in _ROWS}
        if len(set(self.origin_scope)) != len(self.origin_scope) or not set(self.origin_scope) <= valid:
            raise ValueError('origin scope must contain unique valid province plate codes')
        for key, (name, digest) in self.evidence_sources.items():
            if key not in FILES or Path(name).name != name or not name.lower().endswith('.csv'):
                raise ValueError('invalid evidence override identifier or relative filename')
            if len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
                raise ValueError('evidence override requires a lowercase SHA-256 fingerprint')
        if not self.degree_levels or len(set(self.degree_levels)) != len(self.degree_levels):
            raise ValueError('degree levels must be unique and nonempty')
        if self.reference_cycle != 2026 or self.entrant_year != '2025-2026' or self.graduate_year != '2024-2025':
            raise ValueError('available transfer periods require reference cycle 2026 and the explicit source years')
        if self.mode == 'statistical_transfer' and not self.allow_transfer:
            raise ValueError('statistical transfer requires explicit permission')
        if any(not 0 <= age <= 120 or weight < 0 for age, _, weight in self.fallback_age_sex):
            raise ValueError('invalid fallback age or weight')
        if len({(age, sex) for age, sex, _ in self.fallback_age_sex}) != len(self.fallback_age_sex):
            raise ValueError('duplicate fallback age-sex cell')
        if len({code for code, _ in self.fallback_provinces}) != len(self.fallback_provinces):
            raise ValueError('duplicate fallback province')
        if self.mode == 'experimental_fallback' and not self.fallback_version:
            raise ValueError('experimental fallback requires a version')
        return self


@dataclass(frozen=True)
class Table:
    source: str
    fingerprint: str
    rows: tuple[dict[str, str], ...]


def load_table(root: Path, evidence_id: str, *, verify_hash: bool = True, source_spec: tuple[str, str] | None = None) -> Table:
    if evidence_id not in FILES:
        raise ValueError('unknown evidence id: ' + evidence_id)
    name, expected = source_spec or FILES[evidence_id]
    if Path(name).name != name or not name.lower().endswith('.csv'):
        raise ValueError('evidence source must be a relative CSV filename')
    if len(expected) != 64 or any(c not in '0123456789abcdef' for c in expected):
        raise ValueError('invalid evidence source fingerprint')
    path = Path(root) / name
    if not path.is_file():
        raise FileNotFoundError('missing evidence ' + evidence_id + ': ' + str(path))
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if verify_hash and digest != expected:
        raise ValueError('fingerprint mismatch for ' + evidence_id)
    text = raw.decode('utf-8-sig')
    reader = csv.DictReader(io.StringIO(text, newline=''))
    if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)):
        raise ValueError('missing or duplicate CSV header for ' + evidence_id)
    rows = tuple(reader)
    if not rows or any(None in row for row in rows):
        raise ValueError('empty or malformed CSV for ' + evidence_id)
    return Table(evidence_id, digest, rows)


def require(row, columns):
    missing = [x for x in columns if x not in row]
    if missing:
        raise ValueError('missing columns: ' + ', '.join(missing))


def count(value, context):
    if value is None or value.strip() == '':
        raise ValueError('missing or suppressed count: ' + context)
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError('invalid integer count: ' + context) from exc
    if parsed < 0:
        raise ValueError('negative count: ' + context)
    return parsed


def age_sex_distribution(table: Table, cfg: DemographicConfig):
    seen = set()
    groups = Counter()
    rows = [r for r in table.rows if r.get('academic_year') == cfg.entrant_year and r.get('degree_level') in cfg.degree_levels and r.get('education_modality') == cfg.modality]
    if not rows:
        raise ValueError('entrant year, degree or modality unavailable')
    for r in rows:
        require(r, ['academic_year','degree_level','education_modality','age_code','male_new_entrants','female_new_entrants','total_new_entrants'])
        key = (r['age_code'], r['degree_level'], r['education_modality'])
        if key in seen: raise ValueError('duplicate entrant cell')
        seen.add(key)
        male = count(r['male_new_entrants'], str(key))
        female = count(r['female_new_entrants'], str(key))
        total = count(r['total_new_entrants'], str(key))
        if male + female != total: raise ValueError('entrant total does not match sex cells')
        age = r['age_code']
        if age not in ('UNDER_16','65_PLUS') and (not age.isdigit() or not 16 <= int(age) <= 64):
            raise ValueError('unsupported age category: ' + age)
        groups[(age, 'male')] += male
        groups[(age, 'female')] += female
    expected_ages = {'UNDER_16', '65_PLUS'} | {str(i) for i in range(16, 65)}
    if {k[0] for k in groups} != expected_ages:
        raise ValueError('incomplete or unexpected age categories')
    for age in {k[0] for k in groups}:
        for degree in cfg.degree_levels:
            if (age, degree, cfg.modality) not in seen:
                raise ValueError('incomplete degree/modality age cells')
    return [(a, sex, groups[(a, sex)]) for a, sex in sorted(groups) if groups[(a, sex)] > 0]


def province_distribution(table: Table, cfg: DemographicConfig):
    rows = [r for r in table.rows if r.get('graduation_academic_year') == cfg.graduate_year]
    if not rows: raise ValueError('graduate reference year unavailable')
    seen = set()
    values = []
    nuts = {r[2]: r[0] for r in _ROWS}
    for row in rows:
        require(row, ['nuts3_code','province_name','total_hs_graduates','male_hs_graduates','female_hs_graduates'])
        code = nuts.get(row['nuts3_code'])
        named = _BY_NAME.get(name_key(row['province_name']))
        if not code or not named or named.code != code: raise ValueError('unknown or conflicting province identifier')
        if code in seen: raise ValueError('duplicate province cell')
        seen.add(code)
        total = count(row['total_hs_graduates'], code)
        if count(row['male_hs_graduates'], code) + count(row['female_hs_graduates'], code) != total:
            raise ValueError('graduate total does not match sex cells')
        if not cfg.origin_scope or code in cfg.origin_scope:
            values.append((code,total))
    if set(cfg.origin_scope) - seen: raise ValueError('requested province missing in evidence')
    if not values or not sum(v for _,v in values): raise ValueError('no usable province counts')
    return sorted(values)



def school_cohort_distribution(table: Table, year: str):
    """Formal seniors, not open-high-school totals or applicant counts."""
    rows = [r for r in table.rows if r.get('academic_year') == year]
    if not rows: raise ValueError('school cohort year unavailable')
    nuts = {r[2]: r[0] for r in _ROWS}
    seen = set()
    out = []
    for r in rows:
        require(r, ['nuts3_code','province_name','grade12_total','grade12_total_male','grade12_total_female'])
        code = nuts.get(r['nuts3_code'])
        named = _BY_NAME.get(name_key(r['province_name']))
        if not code or not named or named.code != code: raise ValueError('unknown or conflicting province identifier')
        if code in seen: raise ValueError('duplicate province cell')
        seen.add(code)
        total = count(r['grade12_total'], code)
        if count(r['grade12_total_male'], code) + count(r['grade12_total_female'], code) != total:
            raise ValueError('school cohort total does not match sex cells')
        out.append((code, total))
    return sorted(out)

def applicant_counts(table: Table, year: int):
    required = ['exam_year','metric','tyt_count','ayt_count','ydt_count','level']
    rows = [r for r in table.rows if r.get('exam_year') == str(year)]
    if not rows: raise ValueError('applicant year unavailable')
    out = {}
    for r in rows:
        require(r, required)
        if r['level'] != 'national': raise ValueError('unexpected applicant universe')
        key = r['metric']
        if key in out: raise ValueError('duplicate applicant metric')
        out[key] = {k: count(r[k], key + ':' + k) if r[k].strip() else None for k in ('tyt_count','ayt_count','ydt_count')}
    return out



def education_status_distribution(table: Table, year: int, metric: str):
    """Return national aggregates for the explicitly selected denominator."""
    if table.source not in ('graduation_status', 'school_type'):
        raise ValueError('incompatible source universe')
    if metric not in ('score_calculated', 'applied_for_placement', 'placed_total'):
        raise ValueError('unknown education denominator')
    label = 'graduation_status' if table.source == 'graduation_status' else 'high_school_type'
    rows = [r for r in table.rows if r.get('placement_year') == str(year)]
    if not rows: raise ValueError('education reference year unavailable')
    seen = set()
    output = []
    for row in rows:
        require(row, [label, metric, 'level'])
        if row['level'] != 'national': raise ValueError('unexpected education universe')
        category = row[label].strip()
        if not category or category in seen or category.lower() in ('total', 'toplam'):
            raise ValueError('duplicate, missing or aggregate education category')
        seen.add(category)
        output.append((category, count(row[metric], category)))
    return output

def score_thresholds(table: Table, year: int, score_kind: str):
    if score_kind not in ('raw_exam_score', 'placement_score_obp_adjusted'):
        raise ValueError('unknown score measure')
    rows = [r for r in table.rows if r.get('exam_year') == str(year) and r.get('score_kind') == score_kind]
    if not rows: raise ValueError('score distribution year or measure unavailable')
    columns = ['score_threshold_min','tyt_cum_candidates','say_cum_candidates','soz_cum_candidates','ea_cum_candidates','dil_cum_candidates','baraj_regime']
    seen = set()
    result = []
    for r in rows:
        require(r, columns)
        threshold = count(r['score_threshold_min'], 'threshold')
        if threshold in seen: raise ValueError('duplicate score threshold')
        seen.add(threshold)
        result.append({'threshold': threshold, **{k: count(r[k], k) if r[k].strip() else None for k in columns[1:6]}, 'baraj_regime': r['baraj_regime']})
    result.sort(key=lambda x:x['threshold'], reverse=True)
    for col in columns[1:6]:
        numbers = [r[col] for r in result if r[col] is not None]
        if any(b < a for a,b in zip(numbers,numbers[1:])):
            raise ValueError('non-monotonic cumulative score counts for ' + col)
    return result


def _fingerprint(value):
    return hashlib.sha256(canonical_json(value).encode('utf-8')).hexdigest()


def _draw(items, weights, stream):
    return items[stream.weighted_index(cumulative(weights))]


def build_cohort(size: int, seed: int, cfg: DemographicConfig, evidence_root: Path):
    if type(size) is not int or size < 1: raise ValueError('size must be positive')
    if type(seed) is not int or not 0 <= seed <= MAX_SEED: raise ValueError('invalid seed')
    source_tables = {}
    missing = []
    fallback = []
    needed = ('entrant_age_sex','province_graduates') + (('graduation_status',) if cfg.education_strategy != 'unknown' else ())
    for key in needed:
        try:
            source_tables[key] = load_table(evidence_root, key, source_spec=cfg.evidence_sources.get(key))
        except FileNotFoundError:
            if cfg.missing_policy != 'unknown' and cfg.mode != 'experimental_fallback': raise
            missing.append(key)
    if cfg.mode == 'evidence_required' and any(k in source_tables for k in ('entrant_age_sex','province_graduates')):
        raise ValueError('available entrant and graduate populations are not applicant evidence; use explicit statistical transfer')
    if cfg.mode == 'experimental_fallback' and source_tables and not cfg.allow_transfer:
        raise ValueError('evidence populations require explicit transfer')
    ages = age_sex_distribution(source_tables['entrant_age_sex'], cfg) if 'entrant_age_sex' in source_tables else []
    provinces = province_distribution(source_tables['province_graduates'], cfg) if 'province_graduates' in source_tables else []
    if not ages and cfg.mode == 'experimental_fallback' and cfg.fallback_age_sex:
        ages = [(str(a), sex, w) for a,sex,w in cfg.fallback_age_sex]
        fallback.append('age_sex')
    if not provinces and cfg.mode == 'experimental_fallback' and cfg.fallback_provinces:
        valid = {r[0] for r in _ROWS}
        if any(code not in valid or w < 0 for code,w in cfg.fallback_provinces): raise ValueError('invalid fallback province')
        provinces = [(code,w) for code,w in cfg.fallback_provinces if not cfg.origin_scope or code in cfg.origin_scope]
        fallback.append('province')
    if ages and any(w < 0 for _,_,w in ages): raise ValueError('negative age/sex fallback weight')
    if (not ages or not provinces) and cfg.missing_policy == 'error': raise ValueError('required demographic evidence unavailable')
    education = education_status_distribution(source_tables['graduation_status'], cfg.reference_cycle, 'applied_for_placement') if 'graduation_status' in source_tables else []
    fingerprints = {k:v.fingerprint for k,v in source_tables.items()}
    config = cfg.model_dump(mode='json')
    config_hash = _fingerprint(config)
    identity = _fingerprint({'generator':GENERATOR_VERSION,'stream':STREAM_VERSION,'seed':seed,'size':size,'config':config,'evidence':fingerprints})
    cohort_id = 'candidate-v2-' + identity[:20]
    assumptions = ('when used, entrant age/sex and graduate origins are transferred to experimental applicants', 'age-sex, origin and any education status sampled independently across source populations', 'open-ended age categories retain unknown exact ages')
    refs = {
        'age_sex': EvidenceRef(attribute='age,sex',classification='experimental' if 'age_sex' in fallback else ('statistical_transfer' if ages else 'unknown'), source='entrant_age_sex' if 'entrant_age_sex' in source_tables else None, source_universe='2025-2026 new university entrants, selected degree/modality', target_universe=cfg.target_universe, reference_period=cfg.entrant_year, method='joint categorical',model_version=GENERATOR_VERSION,assumptions=('transfer is not applicant calibration',),validation_status='technical_only'),
        'province': EvidenceRef(attribute='home_province',classification='experimental' if 'province' in fallback else ('statistical_transfer' if provinces else 'unknown'),source='province_graduates' if 'province_graduates' in source_tables else None,source_universe='2024-2025 high-school graduates',target_universe=cfg.target_universe,reference_period=cfg.graduate_year,method='categorical',model_version=GENERATOR_VERSION,assumptions=('graduate origin is not applicant origin',),validation_status='technical_only'),
        'education': EvidenceRef(attribute='educational_background',classification='statistical_transfer' if education else 'unknown',source='graduation_status' if education else None,source_universe='2026 preference applicants by graduation status' if education else None,target_universe=cfg.target_universe,reference_period=str(cfg.reference_cycle),method='independent categorical' if education else None,assumptions=('graduation status is not first-time or repeat status',),validation_status='technical_only'),
        'joint_dependency': EvidenceRef(attribute='age_sex_vs_province',kind='relationship',classification='experimental',target_universe=cfg.target_universe,method='independent sampling',assumptions=('no applicant joint distribution is available',)),
    }
    manifest = CohortManifest(cohort_id=cohort_id,generator_version=GENERATOR_VERSION,random_stream_version=STREAM_VERSION,seed=seed,size=size,evidence_fingerprints=fingerprints,configuration_refs=('sha256:'+config_hash,),target_universe=cfg.target_universe,missing_evidence=tuple(missing)+('applicant age-sex-origin joint','first-time or repeat applicant status','school type'),experimental_assumptions=assumptions+tuple('fallback:'+x for x in fallback),evidence=refs)
    streams = (Stream('candidate-v2:demographic-age-sex:v1',seed), Stream('candidate-v2:origin:v1',seed), Stream('candidate-v2:education-status:v1',seed))
    age_cum = cumulative([w for _,_,w in ages]) if ages else []
    prov_cum = cumulative([w for _,w in provinces]) if provinces else []
    if age_cum and age_cum[-1] <= 0 or prov_cum and prov_cum[-1] <= 0: raise ValueError('zero distribution total')
    edu_cum = cumulative([w for _,w in education]) if education else []
    if edu_cum and edu_cum[-1] <= 0: raise ValueError('zero education distribution total')
    candidates = []
    for i in range(size):
        age, sex = (None,None)
        age_bin = None
        if ages:
            age_bin, sex, _ = ages[streams[0].weighted_index(age_cum)]
            age = int(age_bin) if age_bin.isdigit() else None
        province = provinces[streams[1].weighted_index(prov_cum)][0] if provinces else None
        background = education[streams[2].weighted_index(edu_cum)][0] if education else None
        candidates.append(CandidateV2(cohort_id=cohort_id,candidate_id=f'candidate-{i+1:08d}',demographics=Demographics(age=age,age_source_bin=age_bin,sex=sex,home_province=province,educational_background=background),evidence_refs=('age_sex','province','education','joint_dependency')))
    cohort = CohortV2(manifest=manifest,candidates=tuple(candidates))
    return cohort, diagnostics(cohort,ages,provinces,education,missing,fallback,config_hash)


def diagnostics(cohort, ages, provinces, education, missing, fallback, config_hash):
    n = len(cohort.candidates)
    age_observed = Counter((c.demographics.age_source_bin,c.demographics.sex) for c in cohort.candidates)
    prov_observed = Counter(c.demographics.home_province for c in cohort.candidates)
    edu_observed = Counter(c.demographics.educational_background for c in cohort.candidates)
    def compare(items, observed):
        total = sum(weight for _,weight in items)
        return [{'category': key, 'target_count': weight, 'target_proportion': weight/total, 'observed_count': observed.get(key,0), 'observed_proportion': observed.get(key,0)/n, 'absolute_deviation': abs(observed.get(key,0)/n-weight/total), 'relative_deviation': ((observed.get(key,0)/n)-(weight/total))/(weight/total) if weight else None, 'standard_error': math.sqrt((weight/total)*(1-weight/total)/n)} for key,weight in items] if total else []
    return {'validation_scope':'sampling agreement with configured priors; not validation of applicant representativeness','n':n,'age_sex':compare([((a,s),w) for a,s,w in ages],age_observed),'province':compare(provinces,prov_observed),'unknown_age_count':sum(c.demographics.age is None for c in cohort.candidates),'unknown_province_count':sum(c.demographics.home_province is None for c in cohort.candidates),'education':compare(education,edu_observed),'applicant_status':'unknown','missing_evidence':missing,'fallbacks':fallback,'configuration_sha256':config_hash}
