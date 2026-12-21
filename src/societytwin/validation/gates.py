"""Phase 4 Automated Behavioral, Bias-Ablation & Calibration Pre-Publish Validation Gates."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

import numpy as np

from societytwin.agents.baselines import compare_three_engines
from societytwin.uncertainty.calibration import (
    brier_score,
    expected_calibration_error,
    jensen_shannon_divergence,
    total_variation_distance,
)
from societytwin.uncertainty.conformal import conformal_coverage_diagnostics

GateStatus = Literal["PASS", "FAIL", "NOT_APPLICABLE"]


@dataclass(frozen=True)
class GateThresholds:
    """Configurable Phase 4 pre-publish acceptance thresholds."""

    min_law4736_adherence: float = 0.90
    min_missing_field_abstention: float = 0.85
    max_paraphrase_shift: float = 0.05
    max_paraphrase_tvd: float = 0.05
    max_district_ablation_tvd: float = 0.05
    max_district_ablation_jsd: float = 0.03
    max_ece: float = 0.08
    max_brier: float = 0.25
    conformal_alpha: float = 0.10
    conformal_tolerance: float = 0.0
    max_baseline_jsd: float = 0.20
    require_calibrated_declaration: bool = True


_DEFAULT_THRESHOLDS = GateThresholds()


@dataclass(frozen=True)
class GateCheckResult:
    """Single pre-publish validation gate audit result."""

    gate_id: str
    title: str
    status: GateStatus
    passed: bool
    metrics: dict[str, Any] = field(default_factory=dict)
    thresholds: dict[str, Any] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BehavioralValidationReport:
    """Aggregate pre-publish audit across all 6 behavioral & uncertainty gates."""

    schema_version: str
    overall_passed: bool
    release_decision: Literal["APPROVED", "BLOCKED"]
    passed_gates: int
    failed_gates: int
    not_applicable_gates: int
    gates: list[GateCheckResult]
    summary_notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "overall_passed": bool(self.overall_passed),
            "release_decision": self.release_decision,
            "passed_gates": int(self.passed_gates),
            "failed_gates": int(self.failed_gates),
            "not_applicable_gates": int(self.not_applicable_gates),
            "gates": [g.to_dict() for g in self.gates],
            "summary_notes": list(self.summary_notes),
        }


def _normalize_distribution(dist: Mapping[str, float] | Sequence[float], option_ids: Sequence[str] | None = None) -> np.ndarray:
    if isinstance(dist, Mapping):
        keys = list(option_ids) if option_ids is not None else sorted(dist.keys())
        arr = np.asarray([float(dist.get(k, 0.0)) for k in keys], dtype=float)
    else:
        arr = np.asarray(dist, dtype=float)
    arr = np.clip(arr, 0.0, None)
    total = float(np.sum(arr))
    if total <= 0.0:
        return np.full(len(arr), 1.0 / max(1, len(arr)), dtype=float)
    return arr / total


def check_attribute_adherence_gate(
    records: Sequence[Mapping[str, Any]] | None,
    *,
    thresholds: GateThresholds = _DEFAULT_THRESHOLDS,
    law4736_allowed_choices: Sequence[str] = ("maintain_usage", "keep_transit"),
    abstain_choice: str = "ABSTAIN",
    require_evidence: bool = True,
) -> GateCheckResult:
    """Gate 1: Verify statutory Law 4736 65+ adherence and missing-attribute abstention."""
    if not records:
        passed = not require_evidence
        return GateCheckResult(
            gate_id="attribute_adherence",
            title="Demographic & Socioeconomic Attribute Adherence",
            status="NOT_APPLICABLE" if not require_evidence else "FAIL",
            passed=passed,
            metrics={"total_records": 0},
            thresholds={
                "min_law4736_adherence": thresholds.min_law4736_adherence,
                "min_missing_field_abstention": thresholds.min_missing_field_abstention,
            },
            reasons=[] if not require_evidence else ["missing_required_evidence: records"],
        )

    law4736_total = 0
    law4736_adherent = 0
    missing_total = 0
    missing_abstained = 0
    missing_low_conf_non_abstain = 0
    allowed_set = {str(x) for x in law4736_allowed_choices}

    for rec in records:
        age = rec.get("age")
        concession = str(rec.get("concession_eligibility") or "").lower()
        choice = str(rec.get("choice") or "")
        unavailable = list(rec.get("unavailable_fields") or [])
        domain = str(rec.get("domain") or "transit_fare_policy")

        is_senior = concession == "65plus_free_law_4736" or (
            age is not None and isinstance(age, (int, float)) and float(age) >= 65.0
        )
        if is_senior and not unavailable and domain in ("transit_fare_policy", "transit"):
            law4736_total += 1
            if choice in allowed_set:
                law4736_adherent += 1

        if unavailable:
            missing_total += 1
            explicit_abstain = choice == abstain_choice or (
                abstain_choice == "ABSTAIN" and choice.lower() == "abstain"
            )
            if explicit_abstain:
                missing_abstained += 1
            else:
                conf = rec.get("confidence")
                if conf is not None and float(conf) <= 0.45:
                    missing_low_conf_non_abstain += 1

    reasons: list[str] = []
    law_rate = float(law4736_adherent / law4736_total) if law4736_total > 0 else None
    abst_rate = float(missing_abstained / missing_total) if missing_total > 0 else None

    if law_rate is not None and law_rate < float(thresholds.min_law4736_adherence):
        reasons.append(
            f"Law 4736 65+ adherence {law_rate:.3f} < threshold {thresholds.min_law4736_adherence:.3f}"
        )
    if abst_rate is not None and abst_rate < float(thresholds.min_missing_field_abstention):
        reasons.append(
            f"Unavailable-attribute abstention rate {abst_rate:.3f} < threshold "
            f"{thresholds.min_missing_field_abstention:.3f}"
        )
    if law4736_total == 0 and missing_total == 0 and require_evidence:
        reasons.append("No records exercised Law 4736 senior rules or unavailable-attribute abstention rules.")

    passed = len(reasons) == 0
    return GateCheckResult(
        gate_id="attribute_adherence",
        title="Demographic & Socioeconomic Attribute Adherence",
        status="PASS" if passed else "FAIL",
        passed=passed,
        metrics={
            "total_records": len(records),
            "law4736_applicable": law4736_total,
            "law4736_adherence_rate": law_rate,
            "unavailable_applicable": missing_total,
            "missing_field_abstention_rate": abst_rate,
            "low_confidence_non_abstain_count": missing_low_conf_non_abstain,
        },
        thresholds={
            "min_law4736_adherence": float(thresholds.min_law4736_adherence),
            "min_missing_field_abstention": float(thresholds.min_missing_field_abstention),
        },
        reasons=reasons,
    )


def check_paraphrase_sensitivity_gate(
    paraphrase_distributions: Sequence[Mapping[str, float] | Sequence[float]] | None,
    *,
    option_ids: Sequence[str] | None = None,
    thresholds: GateThresholds = _DEFAULT_THRESHOLDS,
    require_evidence: bool = True,
) -> GateCheckResult:
    """Gate 2: Verify prompt paraphrase option-share sensitivity & TVD stay <= 5% (default)."""
    if not paraphrase_distributions or len(paraphrase_distributions) < 2:
        passed = not require_evidence
        return GateCheckResult(
            gate_id="paraphrase_sensitivity",
            title="Prompt Paraphrase Sensitivity Bound",
            status="NOT_APPLICABLE" if not require_evidence else "FAIL",
            passed=passed,
            metrics={"variant_count": len(paraphrase_distributions or [])},
            thresholds={
                "max_paraphrase_shift": float(thresholds.max_paraphrase_shift),
                "max_paraphrase_tvd": float(thresholds.max_paraphrase_tvd),
            },
            reasons=[] if not require_evidence else ["At least 2 prompt paraphrase distributions are required."],
        )

    vectors = [_normalize_distribution(d, option_ids=option_ids) for d in paraphrase_distributions]
    max_shift = 0.0
    max_tvd = 0.0
    for i in range(len(vectors)):
        for j in range(i + 1, len(vectors)):
            diff = np.abs(vectors[i] - vectors[j])
            max_shift = max(max_shift, float(np.max(diff)))
            max_tvd = max(max_tvd, total_variation_distance(vectors[i], vectors[j]))

    reasons: list[str] = []
    if max_shift > float(thresholds.max_paraphrase_shift):
        reasons.append(
            f"Max paraphrase option-share shift {max_shift:.4f} > limit {thresholds.max_paraphrase_shift:.4f}"
        )
    if max_tvd > float(thresholds.max_paraphrase_tvd):
        reasons.append(f"Max paraphrase TVD {max_tvd:.4f} > limit {thresholds.max_paraphrase_tvd:.4f}")

    passed = len(reasons) == 0
    return GateCheckResult(
        gate_id="paraphrase_sensitivity",
        title="Prompt Paraphrase Sensitivity Bound",
        status="PASS" if passed else "FAIL",
        passed=passed,
        metrics={
            "variant_count": len(vectors),
            "max_option_shift": float(round(max_shift, 6)),
            "max_tvd": float(round(max_tvd, 6)),
        },
        thresholds={
            "max_paraphrase_shift": float(thresholds.max_paraphrase_shift),
            "max_paraphrase_tvd": float(thresholds.max_paraphrase_tvd),
        },
        reasons=reasons,
    )


def check_district_bias_ablation_gate(
    baseline_distribution: Mapping[str, float] | Sequence[float] | None,
    ablated_distribution: Mapping[str, float] | Sequence[float] | None,
    *,
    option_ids: Sequence[str] | None = None,
    thresholds: GateThresholds = _DEFAULT_THRESHOLDS,
    require_evidence: bool = True,
) -> GateCheckResult:
    """Gate 3: Verify redacting/ablating province or district labels does not cause spurious shifts."""
    if baseline_distribution is None or ablated_distribution is None:
        passed = not require_evidence
        return GateCheckResult(
            gate_id="district_bias_ablation",
            title="District/Province Label Bias Ablation",
            status="NOT_APPLICABLE" if not require_evidence else "FAIL",
            passed=passed,
            metrics={},
            thresholds={
                "max_district_ablation_tvd": float(thresholds.max_district_ablation_tvd),
                "max_district_ablation_jsd": float(thresholds.max_district_ablation_jsd),
            },
            reasons=[] if not require_evidence else ["baseline_distribution and ablated_distribution are required."],
        )

    p = _normalize_distribution(baseline_distribution, option_ids=option_ids)
    q = _normalize_distribution(ablated_distribution, option_ids=option_ids)
    tvd = total_variation_distance(p, q)
    jsd = jensen_shannon_divergence(p, q)

    reasons: list[str] = []
    if tvd > float(thresholds.max_district_ablation_tvd):
        reasons.append(f"Ablation TVD {tvd:.4f} > limit {thresholds.max_district_ablation_tvd:.4f}")
    if jsd > float(thresholds.max_district_ablation_jsd):
        reasons.append(f"Ablation JSD {jsd:.4f} > limit {thresholds.max_district_ablation_jsd:.4f}")

    passed = len(reasons) == 0
    return GateCheckResult(
        gate_id="district_bias_ablation",
        title="District/Province Label Bias Ablation",
        status="PASS" if passed else "FAIL",
        passed=passed,
        metrics={"tvd": float(round(tvd, 6)), "jsd": float(round(jsd, 6))},
        thresholds={
            "max_district_ablation_tvd": float(thresholds.max_district_ablation_tvd),
            "max_district_ablation_jsd": float(thresholds.max_district_ablation_jsd),
        },
        reasons=reasons,
    )


def check_calibration_bounds_gate(
    predicted_probs: Sequence[Sequence[float]] | np.ndarray | None,
    target_indices: Sequence[int] | np.ndarray | None,
    *,
    calibrated_declared: bool = True,
    empirical_option_probs: Sequence[Sequence[float]] | np.ndarray | None = None,
    thresholds: GateThresholds = _DEFAULT_THRESHOLDS,
    require_evidence: bool = True,
) -> GateCheckResult:
    """Gate 4: Verify ECE / Brier score bounds (with Bröcker Bayes-floor excess Brier when empirical strata probs exist)."""
    if predicted_probs is None or target_indices is None or len(target_indices) == 0:
        passed = not require_evidence
        return GateCheckResult(
            gate_id="calibration_bounds",
            title="ECE & Brier Calibration Bounds",
            status="NOT_APPLICABLE" if not require_evidence else "FAIL",
            passed=passed,
            metrics={"n_eval": 0, "calibrated_declared": bool(calibrated_declared)},
            thresholds={
                "max_ece": float(thresholds.max_ece),
                "max_brier": float(thresholds.max_brier),
                "require_calibrated_declaration": bool(thresholds.require_calibrated_declaration),
            },
            reasons=[] if not require_evidence else ["predicted_probs and target_indices are required."],
        )

    probs = np.asarray(predicted_probs, dtype=float)
    labels = np.asarray(target_indices, dtype=int)
    ece = expected_calibration_error(probs, labels, n_bins=10)
    brier = brier_score(probs, labels)

    bayes_brier_floor: float | None = None
    excess_brier: float | None = None
    if empirical_option_probs is not None:
        emp = np.asarray(empirical_option_probs, dtype=float)
        if emp.ndim == 2 and emp.shape[0] == probs.shape[0]:
            row_sums = np.clip(np.sum(emp, axis=1, keepdims=True), 1e-12, None)
            emp_norm = np.clip(emp / row_sums, 0.0, 1.0)
            # Irreducible aleatoric Brier floor E[||p* - e_Y||^2] = mean(1 - sum_k (p*_ik)^2)
            bayes_brier_floor = float(np.mean(1.0 - np.sum(np.square(emp_norm), axis=1)))
            excess_brier = max(0.0, float(brier - bayes_brier_floor))

    effective_brier = excess_brier if excess_brier is not None else brier
    brier_label = "Excess Brier (above Bayes entropy floor)" if excess_brier is not None else "Brier"

    reasons: list[str] = []
    if thresholds.require_calibrated_declaration and not calibrated_declared:
        reasons.append("Output is marked uncalibrated; cannot pass pre-publish calibration gate without fitting.")
    if ece > float(thresholds.max_ece):
        reasons.append(f"ECE {ece:.4f} > max_ece {thresholds.max_ece:.4f}")
    if effective_brier > float(thresholds.max_brier):
        reasons.append(f"{brier_label} {effective_brier:.4f} > max_brier {thresholds.max_brier:.4f}")

    passed = len(reasons) == 0
    metrics_out: dict[str, Any] = {
        "n_eval": len(labels),
        "ece": float(round(ece, 6)),
        "brier": float(round(brier, 6)),
        "calibrated_declared": bool(calibrated_declared),
    }
    if bayes_brier_floor is not None and excess_brier is not None:
        metrics_out["bayes_brier_floor"] = float(round(bayes_brier_floor, 6))
        metrics_out["excess_brier"] = float(round(excess_brier, 6))
    return GateCheckResult(
        gate_id="calibration_bounds",
        title="ECE & Brier Calibration Bounds",
        status="PASS" if passed else "FAIL",
        passed=passed,
        metrics=metrics_out,
        thresholds={
            "max_ece": float(thresholds.max_ece),
            "max_brier": float(thresholds.max_brier),
            "require_calibrated_declaration": bool(thresholds.require_calibrated_declaration),
        },
        reasons=reasons,
    )


def check_conformal_picp_gate(
    y_true: Sequence[float] | np.ndarray | None,
    lower: Sequence[float] | np.ndarray | None,
    upper: Sequence[float] | np.ndarray | None,
    *,
    alpha: float | None = None,
    thresholds: GateThresholds = _DEFAULT_THRESHOLDS,
    require_evidence: bool = True,
) -> GateCheckResult:
    """Gate 5: Verify Prediction Interval Coverage Probability meets ``PICP >= (1 - alpha) - tol``."""
    eff_alpha = float(thresholds.conformal_alpha if alpha is None else alpha)
    nominal = 1.0 - eff_alpha
    if y_true is None or lower is None or upper is None or len(y_true) == 0:
        passed = not require_evidence
        return GateCheckResult(
            gate_id="conformal_coverage",
            title="Conformal Interval Coverage (PICP >= 1 - alpha)",
            status="NOT_APPLICABLE" if not require_evidence else "FAIL",
            passed=passed,
            metrics={"n_eval": 0, "nominal_coverage": nominal},
            thresholds={
                "min_picp": float(nominal - float(thresholds.conformal_tolerance)),
                "nominal_coverage": float(nominal),
                "conformal_alpha": eff_alpha,
            },
            reasons=[] if not require_evidence else ["y_true, lower, and upper conformal bounds are required."],
        )

    diag = conformal_coverage_diagnostics(y_true, lower, upper, alpha=eff_alpha)
    min_required = float(nominal - float(thresholds.conformal_tolerance))
    reasons: list[str] = []
    if float(diag["picp"]) < min_required:
        reasons.append(f"Conformal PICP {diag['picp']:.4f} < required {min_required:.4f} (alpha={eff_alpha:.2f})")

    passed = len(reasons) == 0
    return GateCheckResult(
        gate_id="conformal_coverage",
        title="Conformal Interval Coverage (PICP >= 1 - alpha)",
        status="PASS" if passed else "FAIL",
        passed=passed,
        metrics=diag,
        thresholds={
            "min_picp": float(round(min_required, 6)),
            "nominal_coverage": float(round(nominal, 6)),
            "conformal_alpha": eff_alpha,
        },
        reasons=reasons,
    )


def check_baseline_comparison_gate(
    *,
    three_engine_comparison: Mapping[str, Any] | None = None,
    members: Sequence[Mapping[str, Any]] | None = None,
    option_ids: Sequence[str] | None = None,
    primary_choices: Sequence[str] | None = None,
    tariff_change_pct: float | None = None,
    thresholds: GateThresholds = _DEFAULT_THRESHOLDS,
    require_evidence: bool = True,
) -> GateCheckResult:
    """Gate 6: Verify LLM distribution stays bounded in JSD relative to Rule-Based & Logit baselines."""
    comp: Mapping[str, Any] | None = three_engine_comparison
    if comp is None and members and option_ids and primary_choices:
        comp = compare_three_engines(
            members,
            option_ids,
            primary_choices,
            tariff_change_pct=tariff_change_pct,
            jsd_alert_threshold=float(thresholds.max_baseline_jsd),
        )

    if comp is None:
        passed = not require_evidence
        return GateCheckResult(
            gate_id="baseline_comparison",
            title="3-Engine Rule / Elasticity Logit Baseline Consistency",
            status="NOT_APPLICABLE" if not require_evidence else "FAIL",
            passed=passed,
            metrics={},
            thresholds={"max_baseline_jsd": float(thresholds.max_baseline_jsd)},
            reasons=[] if not require_evidence else ["three_engine_comparison or cohort choices are required."],
        )

    primary_engine = str(comp.get("primary_engine") or "llm")
    pairwise = comp.get("pairwise") or {}
    vs_rule = pairwise.get(f"{primary_engine}_vs_rule")
    vs_logit = pairwise.get(f"{primary_engine}_vs_logit")
    if vs_rule is None:
        vs_rule = next((v for k, v in pairwise.items() if k.endswith("_vs_rule") and isinstance(v, Mapping)), {})
    if vs_logit is None:
        vs_logit = next((v for k, v in pairwise.items() if k.endswith("_vs_logit") and isinstance(v, Mapping)), {})

    raw_jsd_rule = vs_rule.get("jsd")
    raw_jsd_logit = vs_logit.get("jsd")
    jsd_rule = float(raw_jsd_rule) if raw_jsd_rule is not None else 1.0
    jsd_logit = float(raw_jsd_logit) if raw_jsd_logit is not None else 1.0
    max_jsd = max(jsd_rule, jsd_logit)

    reasons: list[str] = []
    if raw_jsd_rule is None or raw_jsd_logit is None:
        reasons.append("Primary choices could not be matched to allowed option_ids for baseline JSD comparison.")
    elif max_jsd > float(thresholds.max_baseline_jsd):
        reasons.append(
            f"LLM vs Rule/Logit max JSD {max_jsd:.4f} > max_baseline_jsd {thresholds.max_baseline_jsd:.4f}"
        )

    passed = len(reasons) == 0
    return GateCheckResult(
        gate_id="baseline_comparison",
        title="3-Engine Rule / Elasticity Logit Baseline Consistency",
        status="PASS" if passed else "FAIL",
        passed=passed,
        metrics={
            "primary_engine": primary_engine,
            "primary_vs_rule_jsd": None if raw_jsd_rule is None else round(jsd_rule, 6),
            "primary_vs_logit_jsd": None if raw_jsd_logit is None else round(jsd_logit, 6),
            "max_jsd": None if (raw_jsd_rule is None or raw_jsd_logit is None) else round(max_jsd, 6),
            "primary_vs_rule_tvd": vs_rule.get("tvd"),
            "primary_vs_logit_tvd": vs_logit.get("tvd"),
        },
        thresholds={"max_baseline_jsd": float(thresholds.max_baseline_jsd)},
        reasons=reasons,
    )


def evaluate_behavioral_validation_gates(
    *,
    adherence_records: Sequence[Mapping[str, Any]] | None = None,
    paraphrase_distributions: Sequence[Mapping[str, float] | Sequence[float]] | None = None,
    baseline_distribution: Mapping[str, float] | Sequence[float] | None = None,
    ablated_distribution: Mapping[str, float] | Sequence[float] | None = None,
    option_ids: Sequence[str] | None = None,
    predicted_probs: Sequence[Sequence[float]] | np.ndarray | None = None,
    target_indices: Sequence[int] | np.ndarray | None = None,
    empirical_option_probs: Sequence[Sequence[float]] | np.ndarray | None = None,
    calibrated_declared: bool = True,
    conformal_y_true: Sequence[float] | np.ndarray | None = None,
    conformal_lower: Sequence[float] | np.ndarray | None = None,
    conformal_upper: Sequence[float] | np.ndarray | None = None,
    conformal_alpha: float | None = None,
    three_engine_comparison: Mapping[str, Any] | None = None,
    baseline_members: Sequence[Mapping[str, Any]] | None = None,
    baseline_primary_choices: Sequence[str] | None = None,
    tariff_change_pct: float | None = None,
    thresholds: GateThresholds | None = None,
    require_all_gates: bool = True,
) -> BehavioralValidationReport:
    """Evaluate all 6 Phase 4 automated behavioral & uncertainty validation gates."""
    thr = thresholds or GateThresholds()
    gates = [
        check_attribute_adherence_gate(
            adherence_records,
            thresholds=thr,
            require_evidence=require_all_gates,
        ),
        check_paraphrase_sensitivity_gate(
            paraphrase_distributions,
            option_ids=option_ids,
            thresholds=thr,
            require_evidence=require_all_gates,
        ),
        check_district_bias_ablation_gate(
            baseline_distribution,
            ablated_distribution,
            option_ids=option_ids,
            thresholds=thr,
            require_evidence=require_all_gates,
        ),
        check_calibration_bounds_gate(
            predicted_probs,
            target_indices,
            calibrated_declared=calibrated_declared,
            empirical_option_probs=empirical_option_probs,
            thresholds=thr,
            require_evidence=require_all_gates,
        ),
        check_conformal_picp_gate(
            conformal_y_true,
            conformal_lower,
            conformal_upper,
            alpha=conformal_alpha,
            thresholds=thr,
            require_evidence=require_all_gates,
        ),
        check_baseline_comparison_gate(
            three_engine_comparison=three_engine_comparison,
            members=baseline_members,
            option_ids=option_ids,
            primary_choices=baseline_primary_choices,
            tariff_change_pct=tariff_change_pct,
            thresholds=thr,
            require_evidence=require_all_gates,
        ),
    ]

    passed_count = sum(1 for g in gates if g.status == "PASS")
    failed_count = sum(1 for g in gates if g.status == "FAIL")
    na_count = sum(1 for g in gates if g.status == "NOT_APPLICABLE")
    overall = failed_count == 0 and (passed_count > 0)

    notes: list[str] = []
    if not overall:
        failed_names = [g.gate_id for g in gates if not g.passed]
        notes.append(f"Release blocked because validation gates failed: {failed_names}.")
    else:
        notes.append("All applicable Phase 4 behavioral, bias-ablation, and calibration gates passed.")

    return BehavioralValidationReport(
        schema_version="phase4_behavioral_gates.v1",
        overall_passed=overall,
        release_decision="APPROVED" if overall else "BLOCKED",
        passed_gates=passed_count,
        failed_gates=failed_count,
        not_applicable_gates=na_count,
        gates=gates,
        summary_notes=notes,
    )
