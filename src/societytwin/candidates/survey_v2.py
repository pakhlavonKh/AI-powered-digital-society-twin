"""Opt-in 2026 Ankara survey stage. No provider, observed survey or outcome inputs."""
from __future__ import annotations

import hashlib
import json
import random
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from .contracts_v2 import Behavior, CandidateV2, CohortManifest, CohortV2, EvidenceRef, Priorities
from .intelligence_v2 import FACTORS, SUBJECTS, TAXONOMY, TRAITS
from .matraix_ranked_runtime import persona_document

# Tengilimoglu et al., Figure 3. Preserve the package's allocation order.
SHARES = dict(engineering=16, health=14, social_humanities=10, natural_sciences=9,
              education=10, law=13, arts=9, other_unspecified=19)
SOURCE = "https://doi.org/10.63556/ankad.v10i2.452"
VERSION = "survey-v2-donor-bootstrap-2026"
PROBABILITY = {"independent": 0.0, "mixed": 0.5, "conditional": 1.0}
LANGUAGE = {"Turkish": "Türkçe", "English": "İngilizce"}


class SurveyConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    seed: StrictInt = Field(default=20261222, ge=0)
    scenario: Literal["independent", "mixed", "conditional"] = "independent"


class PilotAnswer(BaseModel):
    """Only the archived V1 synthetic response format is eligible for resampling."""
    model_config = ConfigDict(extra="forbid", strict=True, revalidate_instances="always")
    candidate_id: str = Field(min_length=1)
    q1_points: dict[str, int]
    q2_ranked_fields: list[str]
    q2_status: Literal["specified", "undecided"]
    q3_province_answer: str = Field(pattern=r"^(0[1-9]|[1-7][0-9]|8[01]|no_preference|undecided)$")
    q4_language_answer: Literal["Turkish", "English", "other", "no_preference", "undecided"]
    q5_to_q8_ratings: dict[str, int]
    data_origin: Literal["chatgpt_synthetic_survey"]
    empirical_validation: Literal["not_validated"]

    @model_validator(mode="after")
    def check_answers(self):
        points, ranks, ratings = self.q1_points, self.q2_ranked_fields, self.q5_to_q8_ratings
        if (set(points) != set(FACTORS) or sum(points.values()) != 100
                or any(n < 0 or n % 5 for n in points.values())):
            raise ValueError("Q1 requires 100 points in five-point increments")
        if (len(ranks) > 3 or len(set(ranks)) != len(ranks) or not set(ranks) <= set(SUBJECTS)
                or bool(ranks) != (self.q2_status == "specified")):
            raise ValueError("invalid Q2 ranking or status")
        for answer, key in [(self.q3_province_answer, "location"), (self.q4_language_answer, "language")]:
            if answer == "no_preference" and points[key]:
                raise ValueError(f"no preference requires zero {key} points")
        if set(ratings) != set(TRAITS) or any(not 0 <= n <= 4 for n in ratings.values()):
            raise ValueError("Q5–Q8 must all be integers from 0 to 4")
        return self


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def restore_baseline(source: CohortV2, manifest: CohortManifest, rows) -> CohortV2:
    """Join partial intelligence exports. Keep export-only metadata in lineage."""
    expected = manifest.lineage.get("source_economic_sha256")
    if expected and hashlib.sha256(source.model_dump_json().encode()).hexdigest() != expected:
        raise ValueError("baseline source digest mismatch")
    if manifest.lineage.get("source_economic_cohort_id") != source.manifest.cohort_id:
        raise ValueError("baseline source mismatch")
    profiles = {c.candidate_id: c for c in source.candidates}
    restored = {}
    metadata = {}
    for raw in rows:
        row = dict(raw)
        cid = row.get("candidate_id")
        if (cid not in profiles or cid in restored or row.get("cohort_id") != manifest.cohort_id
                or row.get("source_economic_cohort_id") != source.manifest.cohort_id
                or row.get("evidence_classification") != "experimental_not_validated"):
            raise ValueError("invalid baseline identity or evidence")
        metadata[cid] = {k: row.pop(k) for k in ("source_economic_cohort_id", "evidence_classification")}
        if set(row) != {"candidate_id", "cohort_id", "priorities", "behavior"} or not all(row.values()):
            raise ValueError("expected partial baseline row")
        restored[cid] = CandidateV2.model_validate({**profiles[cid].model_dump(), **row})
    if restored.keys() != profiles.keys():
        raise ValueError("incomplete baseline")
    lineage = {**manifest.lineage, "export_metadata": metadata}
    return CohortV2(manifest=manifest.model_copy(update={"lineage": lineage}),
                    candidates=tuple(restored[k] for k in profiles))


def _labels(n, seed):
    # Largest remainders give exact counts at multiples of 100.
    counts = {key: n * pct // 100 for key, pct in SHARES.items()}
    order = sorted(SHARES, key=lambda key: n * SHARES[key] % 100, reverse=True)
    for key in order[:n - sum(counts.values())]:
        counts[key] += 1
    labels = [k for k, count in counts.items() for _ in range(count)]
    random.Random(seed).shuffle(labels)
    return labels


def enrich_survey(source: CohortV2, donors=(), config: SurveyConfig | None = None,
                  *, respondent_ids=None, donor_manifest: CohortManifest | None = None) -> tuple[CohortV2, tuple[dict, ...]]:
    """Pass through by default. When enabled use the full economic frame for quartiles."""
    if config is None:
        return source, ()
    seed, scenario = config.seed, config.scenario
    probability = PROBABILITY[scenario]
    if (not source.manifest.generator_version.startswith("candidate-economic-")
            or source.manifest.target_universe != "experimental_synthetic_university_applicants"):
        raise ValueError("expected a Candidate V2 economic cohort")
    if donor_manifest is not None and (
        donor_manifest.generator_version != "chatgpt-survey-pilot-v1"
        or not donor_manifest.lineage.get("source_economic_cohort_id")
    ):
        raise ValueError("unsupported donor manifest")
    rows = [PilotAnswer.model_validate(row) for row in donors]
    if donor_manifest is not None and donor_manifest.size != len(rows):
        raise ValueError("donor count mismatch")
    profiles = {c.candidate_id: c for c in source.candidates}
    ids = list(profiles if respondent_ids is None else respondent_ids)
    if not ids or len(set(ids)) != len(ids) or not set(ids) <= profiles.keys():
        raise ValueError("invalid respondent IDs")
    donor_ids = {r.candidate_id for r in rows}
    if not rows or len(donor_ids) != len(rows) or not donor_ids <= profiles.keys():
        raise ValueError("missing, duplicate or foreign donors")
    budgets = {}
    for cid, candidate in profiles.items():
        if (candidate.demographics.home_province != "06" or candidate.priorities is not None
                or candidate.behavior is not None):
            raise ValueError("expected pre-intelligence Ankara economic cohort")
        money = candidate.circumstances.annual_education_budget
        if money is not None:
            if money.currency != "TRY" or money.period != "annual":
                raise ValueError("expected annual TRY budget")
            budgets[cid] = money.amount
    if probability and len(budgets) != len(profiles):
        raise ValueError("budget conditioning requires complete budgets")
    values = sorted(budgets.values())
    cuts = [values[(len(values)*q - 1)//4] for q in (1, 2, 3)] if values else []
    bands = {cid: sum(amount > cut for cut in cuts) for cid, amount in budgets.items()}
    parent = source.manifest
    lineage = dict(source_economic_cohort_id=parent.cohort_id, source_seed=parent.seed,
                   donor_source=(donor_manifest.lineage if donor_manifest else
                                 {"source_economic_cohort_id": parent.cohort_id}),
                   source_sha256=_digest(source.model_dump(mode="json")),
                   donor_sha256=_digest([r.model_dump() for r in rows]),
                   respondent_ids_sha256=_digest(ids), scenario=scenario, survey_seed=seed,
                   budget_cuts=cuts, conditional_probability=probability, shares=SHARES,
                   donor_origin="chatgpt_synthetic_survey", empirical_validation="not_validated")
    cohort_id = f"{VERSION}-{_digest(lineage)[:20]}"
    common = dict(target_universe=parent.target_universe, model_version=VERSION)
    evidence = {
        "survey_v2_field_group": EvidenceRef(**common, attribute="broad intended academic field",
            classification="statistical_transfer", source=SOURCE, reference_period="2026 publication",
            source_universe="1367 Ankara candidates, Figure 3", validation_status="source_fit_only",
            method="rounded shares, largest remainders, seeded shuffle independent of attributes",
            limitations=("No observed individual choices or joint distribution", "No historical transfer")),
        "survey_v2_detail": EvidenceRef(**common, attribute="specific interests", classification="experimental",
            method="equal social/humanities draw, donor secondaries, unspecified unresolved",
            validation_status="not_validated"),
        "survey_v2_other_questions": EvidenceRef(**common, attribute="Q1 and Q3–Q8",
            classification="experimental", method=f"V1 AI donor blocks, budget conditioning probability {probability}",
            validation_status="not_validated"),
    }
    if evidence.keys() & parent.evidence.keys() or "survey" in parent.lineage:
        raise ValueError("survey evidence already present")
    answers, candidates = [], []
    for cid, group in zip(ids, _labels(len(ids), seed)):
        c = profiles[cid]
        rng = random.Random(f"{seed}|{cid}|donor")
        local = rng.random() < probability
        pool = [r for r in rows if r.candidate_id != cid and
                (not local or bands[r.candidate_id] == bands[cid])]
        if not pool:
            raise ValueError(f"no eligible non-self donor for {cid}")
        donor = rng.choice(pool)
        fields = []
        if group != "other_unspecified":
            primary = group
            if group == "social_humanities":
                primary = random.Random(f"{seed}|{cid}|subject").choice(["social_sciences", "humanities"])
            fields = list(dict.fromkeys([primary, *donor.q2_ranked_fields[1:]]))
        province = donor.q3_province_answer
        pri = Priorities(interests=tuple(fields), taxonomy_version=TAXONOMY,
            interest_affinities=dict(zip(fields, (1., .6, .3))) or None,
            preferred_province=province if province.isdigit() else None,
            preferred_language=LANGUAGE.get(donor.q4_language_answer),
            weights={k: donor.q1_points[k]/100 for k in FACTORS}, complete=True,
            model_version=VERSION, evidence_refs=tuple(evidence),
            assumption_refs=("aggregate-transfer-2026", "donor-bootstrap-not-empirically-calibrated"))
        behavior = Behavior(**{k: v/4 for k, v in donor.q5_to_q8_ratings.items()})
        candidates.append(CandidateV2.model_validate({**c.model_dump(), "cohort_id": cohort_id,
            "priorities": pri, "behavior": behavior, "evidence_refs": c.evidence_refs + tuple(evidence)}))
        answers.append(dict(candidate_id=cid, persona_id=persona_document(c)["persona_id"],
            survey_version=VERSION, scenario=scenario, synthetic_donor_candidate_id=donor.candidate_id,
            donor_selection_conditional=local, donor_origin=donor.data_origin,
            data_origin="synthetic_evidence_constrained", empirical_validation="not_validated",
            q1_points=donor.q1_points.copy(), q2_empirical_broad_group=group, q2_ranked_fields=fields,
            q3_province_answer=province, q4_language_answer=donor.q4_language_answer,
            q5_to_q8_ratings=donor.q5_to_q8_ratings.copy()))
    manifest = CohortManifest.model_validate({**parent.model_dump(), "cohort_id": cohort_id,
        "size": len(ids), "seed": seed, "generator_version": VERSION,
        "random_stream_version": "python-random-v1", "evidence": {**parent.evidence, **evidence},
        "lineage": {**parent.lineage, "survey": lineage},
        "experimental_assumptions": parent.experimental_assumptions + (
            "2026 aggregate transfer only. Donor bootstrap and ordinal proxies are unvalidated.",)})
    return CohortV2(manifest=manifest, candidates=tuple(candidates)), tuple(answers)
