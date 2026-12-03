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

    # 1. Fail Law 4736 65+ adherence & missing-attribute abstention
    bad_adh = {
        **base,
        "adherence_records": [
            {"age": 72, "concession_eligibility": "65plus_free_law_4736", "choice": "switch_to_private_car_or_taxi", "confidence": 0.85, "domain": "transit_fare_policy"},
            {"age": 40, "unavailable_fields": ["car_ownership"], "choice": "switch_to_private_car_or_taxi", "confidence": 0.90, "domain": "transit_fare_policy"},
        ],
    }
    r1 = evaluate_behavioral_validation_gates(**bad_adh)
    assert r1.overall_passed is False
    assert r1.release_decision == "BLOCKED"
    g1 = next(g for g in r1.gates if g.gate_id == "attribute_adherence")
    assert g1.status == "FAIL" and len(g1.reasons) == 2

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
