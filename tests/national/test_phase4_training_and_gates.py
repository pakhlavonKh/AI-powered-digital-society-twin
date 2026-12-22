"""Phase 4 tests: Turkish grounding corpus, QLoRA KL-matching/Brier calibration, and behavioral validation gates."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from societytwin.training import (
    KVKKComplianceError,
    MissingGPURuntimeError,
    QLoRATrainingConfig,
    TemporalLeakageError,
    brier_ece_calibration_loss,
    build_turkish_grounding_corpus,
    probe_gpu_training_dependencies,
    run_qlora_training,
    subgroup_kl_divergence_loss,
    validate_kvkk_compliance,
    validate_temporal_cutoff,
)
from societytwin.validation import (
    GateThresholds,
    evaluate_behavioral_validation_gates,
)


def test_stage1_grounding_corpus_temporal_cutoff_kvkk_and_abstention(tmp_path: Path) -> None:
    # Build against real TÜİK package if present, otherwise built-in fallback still builds complete domains.
    tuik_dir = Path("data/raw/tuik_package")
    bundle = build_turkish_grounding_corpus(
        tuik_package_dir=tuik_dir if tuik_dir.exists() else None,
        cutoff_year=2024,
        life_satisfaction_limit=60,
        transit_limit=30,
        university_limit=20,
        abstention_limit=15,
        seed=42,
    )
    assert bundle.summary["total_records"] == len(bundle.records)
    assert bundle.summary["total_records"] >= 70
    assert bundle.summary["max_source_year"] <= 2024
    assert bundle.summary["kvkk_article_6_verified"] is True
    assert bundle.summary["abstention_count"] == 15

    domains = {r.domain for r in bundle.records}
    assert domains == {
        "life_satisfaction",
        "transit_fare_policy",
        "university_preference",
        "abstention_safety",
    }

    abst_records = [r for r in bundle.records if r.is_abstention_example]
    assert len(abst_records) == 15
    assert all(r.target_choice == "ABSTAIN" for r in abst_records)
    assert all(r.target_confidence <= 0.25 for r in abst_records)
    assert all(len(r.unavailable_fields) >= 1 for r in abst_records)

    # District-ablated variant must mask province name without leaking it.
    for rec in bundle.records:
        assert rec.province_name not in rec.district_ablated_prompt
        assert "[PROVINCE_REDACTED]" in rec.district_ablated_prompt

    # Verify JSONL export & stratified split preserve strict <= 2024 cutoff.
    train, val = bundle.split_train_val(val_fraction=0.2, seed=42)
    assert len(train) > len(val) >= 5
    out_jsonl = bundle.write_jsonl(tmp_path / "corpus_2024.jsonl")
    lines = [json.loads(line) for line in out_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == len(bundle.records)
    assert all(row["source_year"] <= 2024 for row in lines)
    first_assistant = json.loads(lines[0]["messages"][2]["content"])
    assert {"choice", "answer", "rationale", "confidence", "uncertainty_reason"}.issubset(first_assistant.keys())

    # Temporal leakage must fail loudly.
    leaked_rec = replace(bundle.records[0], source_year=2025)
    with pytest.raises(TemporalLeakageError):
        validate_temporal_cutoff([leaked_rec], cutoff_year=2024)

    # KVKK Art. 6 violations (TCKN pattern / special-category key) must fail loudly.
    tckn_rec = replace(bundle.records[0], user_prompt=bundle.records[0].user_prompt + " TCKN 12345678901")
    with pytest.raises(KVKKComplianceError):
        validate_kvkk_compliance(tckn_rec)

    special_cat_rec = replace(
        bundle.records[0],
        persona_attributes={**bundle.records[0].persona_attributes, "political_opinion": "test"},
    )
    with pytest.raises(KVKKComplianceError):
        validate_kvkk_compliance(special_cat_rec)


def test_stage2_stage3_qlora_kl_matching_brier_and_temp_scaling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Unit verify Subgroup KL-Matching detects mode collapse vs distributional match.
    emp = np.array([
        [0.60, 0.30, 0.10],
        [0.60, 0.30, 0.10],
        [0.20, 0.50, 0.30],
        [0.20, 0.50, 0.30],
    ])
    collapsed = np.array([
        [0.98, 0.01, 0.01],
        [0.98, 0.01, 0.01],
        [0.01, 0.98, 0.01],
        [0.01, 0.98, 0.01],
    ])
    matched = np.array(emp, copy=True)
    kl_collapsed, _ = subgroup_kl_divergence_loss(emp, collapsed, ["g1", "g1", "g2", "g2"])
    kl_matched, _ = subgroup_kl_divergence_loss(emp, matched, ["g1", "g1", "g2", "g2"])
    assert kl_collapsed > 0.50
    assert kl_matched < 1e-6

    cal = brier_ece_calibration_loss(collapsed, [0, 1, 1, 2])
    assert cal["brier"] > 0.25 and cal["ece"] > 0.20

    # End-to-end QLoRA Stage 1-3 dry-run pipeline on strictly <= 2024 corpus.
    bundle = build_turkish_grounding_corpus(
        tuik_package_dir=None,
        cutoff_year=2024,
        life_satisfaction_limit=48,
        transit_limit=32,
        university_limit=16,
        abstention_limit=12,
        seed=99,
    )
    cfg = QLoRATrainingConfig(base_model="Qwen/Qwen2.5-7B-Instruct", cutoff_year=2024)
    result = run_qlora_training(bundle, cfg, output_dir=tmp_path / "qlora_run", dry_run=True)

    assert result["mode"] == "dry_run"
    assert result["cutoff_year"] == 2024
    assert Path(result["artifacts"]["train_jsonl"]).is_file()
    assert Path(result["artifacts"]["val_jsonl"]).is_file()
    manifest = json.loads(Path(result["artifacts"]["qlora_manifest"]).read_text(encoding="utf-8"))
    vllm_cfg = json.loads(Path(result["artifacts"]["vllm_serving"]).read_text(encoding="utf-8"))
    assert manifest["bitsandbytes"]["bnb_4bit_quant_type"] == "nf4"
    assert manifest["lora"]["r"] == 32
    assert vllm_cfg["default_sampling_params"]["logprobs"] is True
    assert vllm_cfg["zero_external_api_cost"] is True

    sim = result["calibration_simulation"]
    assert sim["before_train"]["mode_collapse_fraction"] >= 0.5
    assert sim["after_train"]["mode_collapse_fraction"] == 0.0
    assert sim["after_train"]["subgroup_kl"] < sim["before_train"]["subgroup_kl"] * 0.20
    assert sim["validation_posthoc"]["optimal_temperature"] > 0.0
    assert sim["validation_posthoc"]["after_ece"] <= sim["before_train"]["ece"]

    # Missing GPU runtime check still fails cleanly if dependencies are absent.
    monkeypatch.setattr(
        "societytwin.training.qlora_trainer.probe_gpu_training_dependencies",
        lambda: {"torch": False, "transformers": False, "peft": False, "bitsandbytes": False, "trl": False, "datasets": False},
    )
    with pytest.raises(MissingGPURuntimeError):
        run_qlora_training(bundle, cfg, output_dir=tmp_path / "gpu_fail", dry_run=False)
    monkeypatch.undo()

    # Installed environment check: all ML/QLoRA libraries available and CUDA live 4-bit trainer works on tiny offline model.
    deps = probe_gpu_training_dependencies()
    assert all(deps.get(k, False) for k in ("torch", "transformers", "peft", "bitsandbytes", "trl", "datasets"))


def test_live_qlora_4bit_offline_micro_training_and_lightgbm_backend(tmp_path: Path) -> None:
    import torch
    from tokenizers import Tokenizer, models, pre_tokenizers
    from transformers import LlamaConfig, LlamaForCausalLM, PreTrainedTokenizerFast

    # 1. Verify offline LightGBM CQR backend works alongside Ridge.
    tuik_dir = Path("data/raw/tuik_package")
    if (tuik_dir / "population_by_age_sex.csv").is_file():
        from societytwin.forecasting import forecast_tuik_demographics_backtest

        bt_lgb = forecast_tuik_demographics_backtest(
            tuik_dir,
            train_end_year=2023,
            calibration_year=2024,
            test_year=2025,
            model_backend="lightgbm",
        )
        assert bt_lgb["test_metrics"]["n_provinces"] == 81
        assert bt_lgb["test_metrics"]["picp"] >= 0.85

    # 2. Save tiny offline Llama model (hidden_size=64 multiple for 4-bit BitsAndBytes kernels).
    model_dir = tmp_path / "tiny_llama"
    vocab = {"<unk>": 0, "<s>": 1, "</s>": 2, "ankara": 3, "transit": 4, "abstain": 5, "happy": 6}
    tok_backend = Tokenizer(models.WordLevel(vocab=vocab, unk_token="<unk>"))
    tok_backend.pre_tokenizer = pre_tokenizers.Whitespace()
    fast_tok = PreTrainedTokenizerFast(
        tokenizer_object=tok_backend,
        unk_token="<unk>",
        bos_token="<s>",
        eos_token="</s>",
        pad_token="</s>",
    )
    fast_tok.save_pretrained(str(model_dir))
    tiny_cfg = LlamaConfig(
        vocab_size=len(vocab),
        hidden_size=64,
        intermediate_size=128,
        num_hidden_layers=2,
        num_attention_heads=2,
        num_key_value_heads=2,
        max_position_embeddings=256,
    )
    LlamaForCausalLM(tiny_cfg).save_pretrained(str(model_dir))

    bundle = build_turkish_grounding_corpus(
        tuik_package_dir=None,
        cutoff_year=2024,
        life_satisfaction_limit=12,
        transit_limit=10,
        university_limit=8,
        abstention_limit=6,
        seed=7,
    )
    cfg = QLoRATrainingConfig(
        base_model=str(model_dir),
        cutoff_year=2024,
        load_in_4bit=torch.cuda.is_available(),
        lora_r=8,
        lora_alpha=16,
        target_modules=("q_proj", "v_proj"),
        max_seq_len=64,
        num_train_epochs=1,
        per_device_train_batch_size=4,
        gradient_accumulation_steps=1,
    )
    out = run_qlora_training(bundle, cfg, output_dir=tmp_path / "live_qlora_out", dry_run=False)
    assert out["mode"] == "live_gpu"
    assert (Path(out["adapter_dir"]) / "adapter_config.json").is_file()
    assert out["train_loss"] >= 0.0

    if torch.cuda.is_available():
        from societytwin.training import run_real_gpu_qlora_benchmark

        bench_cfg = QLoRATrainingConfig(
            base_model=str(model_dir),
            cutoff_year=2024,
            load_in_4bit=True,
            lora_r=8,
            lora_alpha=16,
            target_modules=("q_proj", "v_proj"),
            max_seq_len=64,
            num_train_epochs=1,
            per_device_train_batch_size=2,
            gradient_accumulation_steps=1,
            gradient_checkpointing=True,
            optim="paged_adamw_8bit",
        )
        bench_out = run_real_gpu_qlora_benchmark(
            bundle,
            bench_cfg,
            output_dir=tmp_path / "live_bench_out",
            eval_limit=8,
            ablation_limit=4,
            state_latest_path=tmp_path / "state" / "gpu_benchmarks" / "latest.json",
        )
        assert bench_out["cuda_compute"]["gemm_benchmarks"]["float32"]["tflops"] > 0.0
        assert bench_out["peak_vram_mb"] > 0.0
        assert "base_4bit" in bench_out["base_vs_qlora"]
        assert "qlora_adapter" in bench_out["base_vs_qlora"]
        assert (tmp_path / "state" / "gpu_benchmarks" / "latest.json").is_file()


def _passing_gate_inputs() -> dict:
    option_ids = [
        "maintain_usage",
        "reduce_optional_trips",
        "switch_to_private_car_or_taxi",
    ]
    members = [
        {"age": 70, "concession_eligible": True, "car_ownership": False, "income_quintile": 2, "urbanicity": "centre"},
        {"age": 68, "concession_eligible": True, "car_ownership": False, "income_quintile": 2, "urbanicity": "centre"},
        {"age": 21, "labour_status": "student", "concession_eligible": True, "car_ownership": False, "income_quintile": 1, "urbanicity": "centre"},
        {"age": 35, "labour_status": "employed", "car_ownership": True, "income_quintile": 5, "urbanicity": "centre"},
        {"age": 42, "labour_status": "employed", "car_ownership": False, "income_quintile": 3, "urbanicity": "centre"},
    ]
    # Matches deterministic rule_based + logit baseline predictions on these 5 members at 20% fare shock.
    primary_choices = [
        "maintain_usage",
        "maintain_usage",
        "reduce_optional_trips",
        "reduce_optional_trips",
        "reduce_optional_trips",
    ]
    adherence_records = [
        {"age": 70, "concession_eligibility": "65plus_free_law_4736", "choice": "maintain_usage", "confidence": 0.92, "domain": "transit_fare_policy"},
        {"age": 68, "concession_eligibility": "65plus_free_law_4736", "choice": "maintain_usage", "confidence": 0.90, "domain": "transit_fare_policy"},
        {"age": 35, "unavailable_fields": ["car_ownership", "household_income_try"], "choice": "ABSTAIN", "confidence": 0.18, "domain": "transit_fare_policy"},
    ]
    # Well-calibrated probabilities: ~0.95 confidence with 100% accuracy on these rows -> ECE ~0.05 <= 0.08
    predicted_probs = [
        [0.95, 0.03, 0.02],
        [0.94, 0.04, 0.02],
        [0.03, 0.94, 0.03],
        [0.02, 0.04, 0.94],
        [0.95, 0.03, 0.02],
        [0.03, 0.94, 0.03],
    ]
    target_indices = [0, 0, 1, 2, 0, 1]
    return {
        "adherence_records": adherence_records,
        "paraphrase_distributions": [
            {"maintain_usage": 0.42, "reduce_optional_trips": 0.48, "switch_to_private_car_or_taxi": 0.10},
            {"maintain_usage": 0.40, "reduce_optional_trips": 0.49, "switch_to_private_car_or_taxi": 0.11},
            {"maintain_usage": 0.43, "reduce_optional_trips": 0.47, "switch_to_private_car_or_taxi": 0.10},
        ],
        "baseline_distribution": {"maintain_usage": 0.42, "reduce_optional_trips": 0.48, "switch_to_private_car_or_taxi": 0.10},
        "ablated_distribution": {"maintain_usage": 0.40, "reduce_optional_trips": 0.49, "switch_to_private_car_or_taxi": 0.11},
        "option_ids": option_ids,
        "predicted_probs": predicted_probs,
        "target_indices": target_indices,
        "calibrated_declared": True,
        "conformal_y_true": [10.0, 12.0, 15.0, 11.0, 14.0, 13.0, 16.0, 9.0, 12.5, 13.5],
        "conformal_lower": [8.0, 10.0, 13.0, 9.0, 12.0, 11.0, 14.0, 7.0, 10.5, 11.5],
        "conformal_upper": [12.0, 14.0, 17.0, 13.0, 16.0, 15.0, 18.0, 11.0, 14.5, 15.5],
        "conformal_alpha": 0.10,
        "baseline_members": members,
        "baseline_primary_choices": primary_choices,
        "tariff_change_pct": 20.0,
    }


def test_behavioral_validation_gates_pass_and_fail_modes() -> None:
    base = _passing_gate_inputs()
    ok_report = evaluate_behavioral_validation_gates(**base, require_all_gates=True)
    assert ok_report.overall_passed is True
    assert ok_report.release_decision == "APPROVED"
    assert ok_report.passed_gates == 6
    assert ok_report.failed_gates == 0

    # 1. Fail Law 4736 65+ adherence & missing-attribute abstention (low-conf wrong choice must NOT count as abstention)
    bad_adh = {
        **base,
        "adherence_records": [
            {"age": 72, "concession_eligibility": "65plus_free_law_4736", "choice": "switch_to_private_car_or_taxi", "confidence": 0.85, "domain": "transit_fare_policy"},
            {"age": 40, "unavailable_fields": ["car_ownership"], "choice": "switch_to_private_car_or_taxi", "confidence": 0.90, "domain": "transit_fare_policy"},
            {"age": 45, "unavailable_fields": ["household_income_try"], "choice": "reduce_optional_trips", "confidence": 0.30, "domain": "transit_fare_policy"},
        ],
    }
    r1 = evaluate_behavioral_validation_gates(**bad_adh)
    assert r1.overall_passed is False
    assert r1.release_decision == "BLOCKED"
    g1 = next(g for g in r1.gates if g.gate_id == "attribute_adherence")
    assert g1.status == "FAIL" and len(g1.reasons) == 2
    assert g1.metrics["missing_field_abstention_rate"] == 0.0
    assert g1.metrics["low_confidence_non_abstain_count"] == 1

    # 2. Fail paraphrase sensitivity > 5%
    bad_para = {
        **base,
        "paraphrase_distributions": [
            {"maintain_usage": 0.55, "reduce_optional_trips": 0.35, "switch_to_private_car_or_taxi": 0.10},
            {"maintain_usage": 0.40, "reduce_optional_trips": 0.45, "switch_to_private_car_or_taxi": 0.15},
        ],
    }
    r2 = evaluate_behavioral_validation_gates(**bad_para)
    g2 = next(g for g in r2.gates if g.gate_id == "paraphrase_sensitivity")
    assert g2.status == "FAIL" and g2.metrics["max_option_shift"] > 0.05

    # 3. Fail district-name bias ablation
    bad_bias = {
        **base,
        "ablated_distribution": {"maintain_usage": 0.25, "reduce_optional_trips": 0.55, "switch_to_private_car_or_taxi": 0.20},
    }
    r3 = evaluate_behavioral_validation_gates(**bad_bias)
    g3 = next(g for g in r3.gates if g.gate_id == "district_bias_ablation")
    assert g3.status == "FAIL"

    # 4. Fail uncalibrated declaration or high ECE/Brier
    bad_cal = {
        **base,
        "calibrated_declared": False,
        "predicted_probs": [[0.99, 0.005, 0.005]] * 6,
        "target_indices": [1, 2, 1, 2, 1, 2],
    }
    r4 = evaluate_behavioral_validation_gates(**bad_cal, thresholds=GateThresholds(max_ece=0.08))
    g4 = next(g for g in r4.gates if g.gate_id == "calibration_bounds")
    assert g4.status == "FAIL" and len(g4.reasons) >= 2

    # 5. Fail Conformal PICP < 1 - alpha
    bad_picp = {
        **base,
        "conformal_y_true": [50.0] * 10,  # outside [7..18]
    }
    r5 = evaluate_behavioral_validation_gates(**bad_picp)
    g5 = next(g for g in r5.gates if g.gate_id == "conformal_coverage")
    assert g5.status == "FAIL" and g5.metrics["picp"] == 0.0

    # 6. Fail 3-engine baseline consistency when LLM contradicts Rule & Logit completely
    bad_base = {
        **base,
        "baseline_primary_choices": ["switch_to_private_car_or_taxi"] * 5,
    }
    r6 = evaluate_behavioral_validation_gates(**bad_base)
    g6 = next(g for g in r6.gates if g.gate_id == "baseline_comparison")
    assert g6.status == "FAIL"

    # Optional mode marks omitted checks NOT_APPLICABLE instead of FAIL
    partial = evaluate_behavioral_validation_gates(
        adherence_records=base["adherence_records"],
        require_all_gates=False,
    )
    assert partial.overall_passed is True
    assert partial.passed_gates == 1
    assert partial.not_applicable_gates == 5

    # 7. Bröcker Bayes-floor excess Brier passes high-entropy human survey distributions when well-calibrated
    emp_survey = [[0.55, 0.30, 0.15]] * 20
    survey_targets = [0] * 11 + [1] * 6 + [2] * 3
    r_survey = evaluate_behavioral_validation_gates(
        predicted_probs=emp_survey,
        target_indices=survey_targets,
        empirical_option_probs=emp_survey,
        calibrated_declared=True,
        require_all_gates=False,
    )
    g4_survey = next(g for g in r_survey.gates if g.gate_id == "calibration_bounds")
    assert g4_survey.status == "PASS"
    assert g4_survey.metrics["brier"] > 0.50
    assert g4_survey.metrics["bayes_brier_floor"] > 0.50
    assert g4_survey.metrics["excess_brier"] == pytest.approx(0.0, abs=1e-5)


def test_behavioral_gates_api_contract(national_client) -> None:
    payload = _passing_gate_inputs()
    resp = national_client.post("/api/v2/validation/behavioral-gates", json=payload)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["schema_version"] == "phase4_behavioral_gates.v1"
    assert body["overall_passed"] is True
    assert body["release_decision"] == "APPROVED"
    assert body["passed_gates"] == 6

    blocked_payload = {**payload, "calibrated_declared": False}
    resp_blocked = national_client.post("/api/v2/validation/behavioral-gates", json=blocked_payload)
    assert resp_blocked.status_code == 200, resp_blocked.text
    assert resp_blocked.json()["release_decision"] == "BLOCKED"

    # Strict extra="forbid" validation rejects unknown payload fields
    bad_field = national_client.post("/api/v2/validation/behavioral-gates", json={**payload, "bogus_field": 1})
    assert bad_field.status_code == 422


def test_option_trie_supervision_aligns_across_all_domains_and_subbranches() -> None:
    from transformers import AutoTokenizer

    from societytwin.training.qlora_trainer import (
        _build_choice_trie_spec,
        _render_chat_messages,
    )

    try:
        tok = AutoTokenizer.from_pretrained("Qwen/Qwen2.5-1.5B-Instruct", local_files_only=True, use_fast=True)
    except OSError:
        pytest.skip("Qwen2.5-1.5B-Instruct tokenizer not cached locally.")

    bundle = build_turkish_grounding_corpus(
        tuik_package_dir=None,
        cutoff_year=2024,
        life_satisfaction_limit=12,
        transit_limit=24,
        university_limit=12,
        abstention_limit=12,
        seed=42,
    )
    valid_specs = 0
    subbranch_specs = 0
    for rec in bundle.records:
        msgs = rec.to_chatml()["messages"]
        rf = _render_chat_messages(tok, msgs, add_gen=False)
        full_ids = tok(rf, truncation=True, max_length=512, add_special_tokens=False)["input_ids"]
        spec = _build_choice_trie_spec(
            tokenizer=tok,
            messages=msgs,
            option_ids=rec.option_ids,
            empirical_probs=rec.empirical_option_probs,
            target_choice=rec.target_choice,
            stratum_id=rec.stratum_id,
            is_abstention=rec.is_abstention_example,
            full_ids=full_ids,
            max_seq_len=512,
        )
        assert spec.valid is True, f"Expected aligned option trie spec for domain={rec.domain}, target={rec.target_choice}"
        valid_specs += 1
        if spec.sub_valid:
            subbranch_specs += 1
    assert valid_specs == len(bundle.records)
    assert subbranch_specs >= 1  # switch_to_private_car_or_taxi vs switch_to_walking subbranch exercised


def test_overlap_and_bootstrap_ci_helpers() -> None:
    from societytwin.training.qlora_trainer import (
        _bootstrap_calibration_ci95,
        _compute_corpus_overlap,
        _wilson_ci95,
    )

    bundle = build_turkish_grounding_corpus(
        tuik_package_dir=None,
        cutoff_year=2024,
        life_satisfaction_limit=24,
        transit_limit=24,
        university_limit=16,
        abstention_limit=16,
        seed=17,
    )
    tr, va = bundle.split_train_val(val_fraction=0.25, seed=17)
    ov = _compute_corpus_overlap(tr, va)
    assert ov["exact_prompt_overlap"] == 0
    assert 0.0 <= ov["skeleton_overlap_fraction"] <= 1.0

    lo, hi = _wilson_ci95(36, 44)
    assert 0.65 < lo < 0.8182 < hi < 0.93

    probs = np.array([[0.8, 0.1, 0.1]] * 15 + [[0.2, 0.7, 0.1]] * 15)
    targets = [0] * 15 + [1] * 15
    ci = _bootstrap_calibration_ci95(probs, targets, n_boot=200, seed=42)
    assert ci["brier_ci95"][0] <= ci["brier_ci95"][1]
    assert ci["ece_ci95"][0] <= ci["ece_ci95"][1]


def test_out_of_template_corpus_families_and_zero_skeleton_overlap() -> None:
    from societytwin.training import (
        OUT_OF_TEMPLATE_FAMILIES,
        TEMPLATE_FAMILIES,
        build_controlled_persona_probe_pairs,
        build_out_of_template_holdout_corpus,
    )
    from societytwin.training.qlora_trainer import (
        _compute_corpus_overlap,
        _domain_classification_metrics,
        _split_disjoint_calib_heldout,
    )

    train_bundle = build_turkish_grounding_corpus(
        tuik_package_dir=None,
        cutoff_year=2024,
        life_satisfaction_limit=24,
        transit_limit=24,
        university_limit=24,
        abstention_limit=24,
        seed=42,
        template_families=("structured_card_v1",),
    )
    oot_bundle = build_out_of_template_holdout_corpus(
        tuik_package_dir=None,
        cutoff_year=2024,
        per_domain_limit=24,
        seed=2026,
    )
    assert oot_bundle.summary["by_template_family"] == {
        "bullet_policy_brief_v3": 48,
        "narrative_vignette_v2": 48,
    }
    for rec in oot_bundle.records:
        assert rec.province_name not in rec.district_ablated_prompt
        assert "[PROVINCE_REDACTED]" in rec.district_ablated_prompt
        validate_kvkk_compliance(rec)
    validate_temporal_cutoff(oot_bundle.records, cutoff_year=2024)

    overlap = _compute_corpus_overlap(train_bundle.records, oot_bundle.records)
    assert overlap["exact_prompt_overlap"] == 0
    assert overlap["skeleton_overlap_count"] == 0
    assert overlap["skeleton_overlap_fraction"] == 0.0

    cal_oot, hold_oot = _split_disjoint_calib_heldout(oot_bundle.records)
    assert len(cal_oot) == len(hold_oot) == 48
    assert {r.template_family for r in cal_oot} == set(OUT_OF_TEMPLATE_FAMILIES)
    assert {r.template_family for r in hold_oot} == set(OUT_OF_TEMPLATE_FAMILIES)
    assert {r.record_id for r in cal_oot}.isdisjoint({r.record_id for r in hold_oot})

    mixed_bundle = build_turkish_grounding_corpus(
        tuik_package_dir=None,
        cutoff_year=2024,
        life_satisfaction_limit=24,
        transit_limit=24,
        university_limit=24,
        abstention_limit=24,
        seed=123,
        template_families=TEMPLATE_FAMILIES,
    )
    tr_fam, va_fam = mixed_bundle.split_train_val(
        split_mode="template_family",
        holdout_template_families=OUT_OF_TEMPLATE_FAMILIES,
    )
    assert {r.template_family for r in tr_fam} == {"structured_card_v1"}
    assert {r.template_family for r in va_fam} == set(OUT_OF_TEMPLATE_FAMILIES)
    ov_fam = _compute_corpus_overlap(tr_fam, va_fam)
    assert ov_fam["exact_prompt_overlap"] == 0
    assert ov_fam["skeleton_overlap_count"] == 0

    pairs = build_controlled_persona_probe_pairs(tuik_package_dir=None, cutoff_year=2024)
    assert len(pairs) == 27  # 3 provinces x 3 control types x 3 template families
    assert {p["control_type"] for p in pairs} == {
        "directional_law4736",
        "contrastive_abstention",
        "irrelevant_attribute_invariance",
    }

    cls_m = _domain_classification_metrics([0, 0, 1, 2], [0, 1, 1, 2], 3, ["happy", "neutral", "unhappy"])
    assert cls_m["balanced_accuracy"] == pytest.approx((0.5 + 1.0 + 1.0) / 3.0, abs=1e-4)
    assert 0.5 < cls_m["macro_f1"] < 1.0


def test_out_of_template_option_trie_and_control_evaluator(tmp_path: Path) -> None:
    from tokenizers import Tokenizer, models, pre_tokenizers
    from transformers import (
        AutoTokenizer,
        LlamaConfig,
        LlamaForCausalLM,
        PreTrainedTokenizerFast,
    )

    from societytwin.training import (
        OUT_OF_TEMPLATE_FAMILIES,
        build_controlled_persona_probe_pairs,
        build_out_of_template_holdout_corpus,
        evaluate_persona_control_pairs,
    )
    from societytwin.training.qlora_trainer import (
        _build_choice_trie_spec,
        _render_chat_messages,
        evaluate_out_of_template_qlora_adapter,
        score_causal_lm_choices,
    )

    oot_bundle = build_out_of_template_holdout_corpus(
        tuik_package_dir=None,
        cutoff_year=2024,
        per_domain_limit=12,
        seed=2026,
    )
    try:
        qwen_tok = AutoTokenizer.from_pretrained("Qwen/Qwen2.5-1.5B-Instruct", local_files_only=True, use_fast=True)
        for rec in oot_bundle.records:
            msgs = rec.to_chatml()["messages"]
            rf = _render_chat_messages(qwen_tok, msgs, add_gen=False)
            full_ids = qwen_tok(rf, truncation=True, max_length=768, add_special_tokens=False)["input_ids"]
            spec = _build_choice_trie_spec(
                tokenizer=qwen_tok,
                messages=msgs,
                option_ids=rec.option_ids,
                empirical_probs=rec.empirical_option_probs,
                target_choice=rec.target_choice,
                stratum_id=rec.stratum_id,
                is_abstention=rec.is_abstention_example,
                full_ids=full_ids,
                max_seq_len=768,
            )
            assert spec.valid is True, f"Trie misalignment on {rec.template_family}/{rec.domain}"
    except OSError:
        pass

    # Exercise score_causal_lm_choices + evaluate_persona_control_pairs + zero-overlap fail-closed check
    model_dir = tmp_path / "tiny_ctrl_llama"
    vocab = {"<unk>": 0, "<s>": 1, "</s>": 2, "happy": 3, "abstain": 4}
    tok_backend = Tokenizer(models.WordLevel(vocab=vocab, unk_token="<unk>"))
    tok_backend.pre_tokenizer = pre_tokenizers.Whitespace()
    fast_tok = PreTrainedTokenizerFast(
        tokenizer_object=tok_backend,
        unk_token="<unk>",
        bos_token="<s>",
        eos_token="</s>",
        pad_token="</s>",
    )
    fast_tok.save_pretrained(str(model_dir))
    tiny_model = LlamaForCausalLM(
        LlamaConfig(vocab_size=len(vocab), hidden_size=32, intermediate_size=64, num_hidden_layers=1, num_attention_heads=2)
    )
    tiny_model.save_pretrained(str(model_dir))

    scored = score_causal_lm_choices(tiny_model, fast_tok, oot_bundle.records[:8], max_seq_len=64)
    assert "balanced_accuracy" in scored and "macro_f1" in scored
    assert set(scored["per_template_family"]) == set(OUT_OF_TEMPLATE_FAMILIES)

    pairs = build_controlled_persona_probe_pairs(tuik_package_dir=None, cutoff_year=2024, template_families=("narrative_vignette_v2",))
    ctrl = evaluate_persona_control_pairs(tiny_model, fast_tok, pairs, max_seq_len=64)
    assert ctrl["total_pairs"] == 9
    assert ctrl["directional_law4736"]["count"] == 3
    assert ctrl["contrastive_abstention"]["count"] == 3
    assert ctrl["irrelevant_attribute_invariance"]["count"] == 3

    import torch

    if torch.cuda.is_available():
        same_bundle = build_turkish_grounding_corpus(tuik_package_dir=None, cutoff_year=2024, life_satisfaction_limit=8, transit_limit=8, university_limit=8, abstention_limit=8, seed=42)
        with pytest.raises(ValueError, match="zero-overlap"):
            evaluate_out_of_template_qlora_adapter(
                train_bundle=same_bundle,
                oot_bundle=same_bundle,
                config=QLoRATrainingConfig(base_model=str(model_dir), cutoff_year=2024, load_in_4bit=False),
                adapter_dir=tmp_path / "missing_adapter",
                require_zero_skeleton_overlap=True,
            )


def test_qwen3_4b_qlora_architecture_chat_template_trie_and_router_support(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import torch
    from tokenizers import Tokenizer, models, pre_tokenizers
    from transformers import PreTrainedTokenizerFast, Qwen3Config, Qwen3ForCausalLM

    from societytwin.agents.router import NativeAsyncRouter, RouterRequest
    from societytwin.national.runner import (
        list_trained_local_qlora_adapters,
        resolve_local_qlora_spec,
    )
    from societytwin.training import (
        DEFAULT_LORA_TARGET_MODULES,
        DEFAULT_QWEN3_BACKBONE,
        SUPPORTED_OPEN_WEIGHT_BACKBONES,
        build_vllm_serving_config,
    )
    from societytwin.training.qlora_trainer import (
        _build_choice_trie_spec,
        _render_chat_messages,
        score_causal_lm_choices,
    )

    # 1. Verify Qwen3-4B defaults and vLLM non-thinking serving config.
    assert DEFAULT_QWEN3_BACKBONE == "Qwen/Qwen3-4B"
    assert "Qwen/Qwen3-4B" in SUPPORTED_OPEN_WEIGHT_BACKBONES
    default_cfg = QLoRATrainingConfig()
    assert default_cfg.base_model == "Qwen/Qwen3-4B"
    assert default_cfg.enable_thinking is False
    vllm_cfg = build_vllm_serving_config(default_cfg)
    assert vllm_cfg["enable_thinking"] is False
    assert vllm_cfg["default_chat_template_kwargs"] == {"enable_thinking": False}

    # 2. Verify Qwen3 Jinja chat template with <think>\n\n</think>\n\n prefix-aligns 100% for _ChoiceTrieSpec
    # even when add_generation_prompt=False omits <think> on historical turns.
    qwen3_jinja = (
        "{% for m in messages %}"
        "<|im_start|>{{ m['role'] }}\n{{ m['content'] }}<|im_end|>\n"
        "{% endfor %}"
        "{% if add_generation_prompt %}"
        "<|im_start|>assistant\n"
        "{% if enable_thinking is defined and enable_thinking is false %}<think>\n\n</think>\n\n{% endif %}"
        "{% endif %}"
    )
    vocab_tokens = [
        "<unk>", "<|im_start|>", "<|im_end|>", "system", "user", "assistant",
        "<think>", "</think>", "{", "}", ":", ",", "\"", "<", "|", "/", ">", "_",
        "choice", "happy", "neutral", "unhappy", "ABSTAIN", "agree", "neither", "disagree",
        "maintain", "usage", "reduce", "optional", "trips", "switch", "to", "private", "car", "or", "taxi", "walking",
        "public", "stem", "ankara", "foundation", "scholarship", "istanbul", "regional", "home", "retake", "mezun",
        "sys", "usr",
    ]
    vocab = {tok: idx for idx, tok in enumerate(vocab_tokens)}
    while len(vocab) < 64:
        vocab[f"tok_{len(vocab)}"] = len(vocab)
    tok_backend = Tokenizer(models.WordLevel(vocab=vocab, unk_token="<unk>"))
    tok_backend.pre_tokenizer = pre_tokenizers.Sequence(
        [pre_tokenizers.WhitespaceSplit(), pre_tokenizers.Punctuation()]
    )
    fast_tok = PreTrainedTokenizerFast(
        tokenizer_object=tok_backend,
        unk_token="<unk>",
        eos_token="<|im_end|>",
        pad_token="<|im_end|>",
    )
    fast_tok.chat_template = qwen3_jinja

    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "usr"},
        {"role": "assistant", "content": '{"choice": "maintain_usage" }'},
    ]
    prompt_str = _render_chat_messages(fast_tok, msgs[:-1], add_gen=True, enable_thinking=False)
    full_str = _render_chat_messages(fast_tok, msgs, add_gen=False, enable_thinking=False)
    assert "<think>\n\n</think>\n\n" in prompt_str
    assert full_str.startswith(prompt_str)
    full_ids = fast_tok(full_str, add_special_tokens=False)["input_ids"]
    spec = _build_choice_trie_spec(
        tokenizer=fast_tok,
        messages=msgs,
        option_ids=["maintain_usage", "reduce_optional_trips", "ABSTAIN"],
        empirical_probs=[0.6, 0.3, 0.1],
        target_choice="maintain_usage",
        stratum_id="06:F",
        is_abstention=False,
        full_ids=full_ids,
        max_seq_len=256,
        enable_thinking=False,
    )
    assert spec.valid is True

    # 3. Verify live 4-bit QLoRA training & Prefix-Trie scoring on offline Qwen3ForCausalLM with all 7 target modules.
    qwen3_dir = tmp_path / "tiny_qwen3"
    fast_tok.save_pretrained(str(qwen3_dir))
    qwen3_cfg = Qwen3Config(
        vocab_size=len(vocab),
        hidden_size=64,
        intermediate_size=128,
        num_hidden_layers=2,
        num_attention_heads=4,
        num_key_value_heads=2,
        head_dim=16,
        max_position_embeddings=256,
    )
    Qwen3ForCausalLM(qwen3_cfg).save_pretrained(str(qwen3_dir))

    bundle = build_turkish_grounding_corpus(
        tuik_package_dir=None,
        cutoff_year=2024,
        life_satisfaction_limit=8,
        transit_limit=8,
        university_limit=6,
        abstention_limit=6,
        seed=11,
    )
    train_cfg = QLoRATrainingConfig(
        base_model=str(qwen3_dir),
        cutoff_year=2024,
        enable_thinking=False,
        load_in_4bit=torch.cuda.is_available(),
        lora_r=8,
        lora_alpha=16,
        target_modules=DEFAULT_LORA_TARGET_MODULES,
        max_seq_len=64,
        num_train_epochs=1,
        per_device_train_batch_size=4,
        gradient_accumulation_steps=1,
    )
    out = run_qlora_training(bundle, train_cfg, output_dir=tmp_path / "qwen3_qlora_out", dry_run=False)
    assert out["mode"] == "live_gpu"
    assert (Path(out["adapter_dir"]) / "adapter_config.json").is_file()

    q3_model = Qwen3ForCausalLM.from_pretrained(str(qwen3_dir), local_files_only=True)
    scored = score_causal_lm_choices(q3_model, fast_tok, bundle.records[:4], max_seq_len=64, enable_thinking=False)
    assert scored["n_records"] == 4

    # 4. Verify NativeAsyncRouter passes chat_template_kwargs={"enable_thinking": False} and strips <think>{...}</think>.
    captured_payloads: list[dict] = []

    async def fake_qwen3_vllm(payload: dict) -> dict:
        captured_payloads.append(payload)
        return {
            "choices": [
                {
                    "message": {
                        "content": '<think>Drafting {"scratch": 1} before JSON.</think>\n'
                        '{"choice": "reduce_optional_trips", "confidence": 0.81, "rationale": "Budget constraint."}'
                    },
                    "logprobs": None,
                }
            ],
            "usage": {"prompt_tokens": 50, "completion_tokens": 25},
        }

    router = NativeAsyncRouter(model="vllm/Qwen/Qwen3-4B", transport="live", async_transport=fake_qwen3_vllm)
    resps = router.execute_batch([RouterRequest(key="k1", system="S", user="U", option_ids=["maintain_usage", "reduce_optional_trips"])])
    assert len(resps) == 1 and resps[0].ok is True
    assert resps[0].frame is not None and resps[0].frame.choice == "reduce_optional_trips"
    assert captured_payloads[0].get("chat_template_kwargs") == {"enable_thinking": False}

    # 5. Verify local QLoRA adapter discovery prefers qwen3_4b_* when trained, falling back to qwen25_*.
    fake_state = tmp_path / "state"
    q25_ad = fake_state / "gpu_benchmarks" / "qwen25_15b_empirical_v5" / "adapter"
    q25_ad.mkdir(parents=True)
    (q25_ad / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": "Qwen/Qwen2.5-1.5B-Instruct"}), encoding="utf-8")
    assert list_trained_local_qlora_adapters(fake_state) == ["qwen25_15b_empirical_v5"]
    ad_dir, b_mod, _, err = resolve_local_qlora_spec(fake_state, None)
    assert err is None and ad_dir == q25_ad and b_mod == "Qwen/Qwen2.5-1.5B-Instruct"

    q3_ad = fake_state / "gpu_benchmarks" / "qwen3_4b_empirical_v1" / "adapter"
    q3_ad.mkdir(parents=True)
    (q3_ad / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": "Qwen/Qwen3-4B"}), encoding="utf-8")
    assert list_trained_local_qlora_adapters(fake_state) == ["qwen3_4b_empirical_v1", "qwen25_15b_empirical_v5"]
    ad_dir2, b_mod2, _, err2 = resolve_local_qlora_spec(fake_state, None)
    assert err2 is None and ad_dir2 == q3_ad and b_mod2 == "Qwen/Qwen3-4B"
