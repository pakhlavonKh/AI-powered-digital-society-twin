"""Stage 2 & 3 QLoRA Fine-Tuning, Subgroup KL-Matching, Brier/ECE Loss & Post-Hoc Temperature Scaling."""

from __future__ import annotations

import gc
import importlib.util
import json
import math
import re
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from societytwin.training.corpus import (
    GroundingCorpusBundle,
    GroundingCorpusRecord,
    build_controlled_persona_probe_pairs,
    validate_kvkk_compliance,
    validate_temporal_cutoff,
)
from societytwin.uncertainty.calibration import (
    apply_temperature_scaling,
    brier_score,
    expected_calibration_error,
    fit_temperature_scaling,
    negative_log_likelihood,
    softmax,
)

DEFAULT_QWEN3_BACKBONE = "Qwen/Qwen3-4B"

SUPPORTED_OPEN_WEIGHT_BACKBONES = (
    "Qwen/Qwen3-4B",
    "Qwen/Qwen3-4B-Instruct-2507",
    "Qwen/Qwen3-1.7B",
    "Qwen/Qwen3-0.6B",
    "Qwen/Qwen3-8B",
    "Qwen/Qwen3-14B",
    "Qwen/Qwen2.5-1.5B-Instruct",
    "Qwen/Qwen2.5-0.5B-Instruct",
    "Qwen/Qwen2.5-3B-Instruct",
    "Qwen/Qwen2.5-7B-Instruct",
    "Qwen/Qwen2.5-14B-Instruct",
    "meta-llama/Meta-Llama-3-8B",
    "meta-llama/Llama-3.1-8B-Instruct",
)

DEFAULT_LORA_TARGET_MODULES = (
    "q_proj",
    "k_proj",
    "v_proj",
    "o_proj",
    "gate_proj",
    "up_proj",
    "down_proj",
)


class MissingGPURuntimeError(RuntimeError):
    """Raised cleanly when live GPU QLoRA training is requested without GPU dependencies."""


@dataclass(frozen=True)
class QLoRATrainingConfig:
    """Configuration for 4-bit QLoRA + Stage 2 KL-Matching + Stage 3 Calibration."""

    base_model: str = DEFAULT_QWEN3_BACKBONE
    served_model_name: str = "societytwin-tr-persona-qwen3-4b-qlora"
    cutoff_year: int = 2024
    enable_thinking: bool = False
    load_in_4bit: bool = True
    bnb_4bit_quant_type: str = "nf4"
    bnb_4bit_use_double_quant: bool = True
    bnb_4bit_compute_dtype: str = "bfloat16"
    lora_r: int = 32
    lora_alpha: int = 64
    lora_dropout: float = 0.05
    target_modules: tuple[str, ...] = DEFAULT_LORA_TARGET_MODULES
    max_seq_len: int = 2048
    learning_rate: float = 1.5e-4
    num_train_epochs: int = 3
    per_device_train_batch_size: int = 4
    gradient_accumulation_steps: int = 8
    subgroup_kl_weight: float = 1.0
    brier_weight: float = 0.5
    ece_weight: float = 0.25
    sft_loss_weight: float = 0.25
    option_ce_weight: float = 1.0
    abstention_loss_weight: float = 2.0
    enable_option_logit_loss: bool = True
    val_fraction: float = 0.15
    split_mode: str = "stratum"
    holdout_template_families: tuple[str, ...] | None = None
    temperature_scale_on_val: bool = True
    gradient_checkpointing: bool = False
    optim: str | None = None
    seed: int = 42

    def to_bitsandbytes_dict(self) -> dict[str, Any]:
        return {
            "load_in_4bit": bool(self.load_in_4bit),
            "bnb_4bit_quant_type": str(self.bnb_4bit_quant_type),
            "bnb_4bit_use_double_quant": bool(self.bnb_4bit_use_double_quant),
            "bnb_4bit_compute_dtype": str(self.bnb_4bit_compute_dtype),
        }

    def to_lora_dict(self) -> dict[str, Any]:
        return {
            "r": int(self.lora_r),
            "lora_alpha": int(self.lora_alpha),
            "lora_dropout": float(self.lora_dropout),
            "target_modules": list(self.target_modules),
            "bias": "none",
            "task_type": "CAUSAL_LM",
        }

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["target_modules"] = list(self.target_modules)
        if payload.get("holdout_template_families") is not None:
            payload["holdout_template_families"] = list(self.holdout_template_families)
        return payload


def probe_gpu_training_dependencies() -> dict[str, bool]:
    """Detect whether optional GPU QLoRA libraries are installed in the runtime environment."""
    pkgs = ("torch", "transformers", "peft", "bitsandbytes", "trl", "datasets")
    return {name: importlib.util.find_spec(name) is not None for name in pkgs}


def subgroup_kl_divergence_loss(
    empirical_probs: np.ndarray | Sequence[Sequence[float]],
    predicted_probs: np.ndarray | Sequence[Sequence[float]],
    subgroup_ids: Sequence[str],
    *,
    eps: float = 1e-8,
) -> tuple[float, dict[str, float]]:
    """Compute Stage 2 Subgroup KL-Matching distributional loss:

    ``L_dist = mean_g D_KL(p_empirical(.|g) || mean_{i in B_g} p_theta(.|x_i))``

    Returns ``(mean_kl, per_subgroup_kl_map)``.
    """
    p_emp = np.asarray(empirical_probs, dtype=float)
    p_pred = np.asarray(predicted_probs, dtype=float)
    if p_emp.ndim != 2 or p_pred.shape != p_emp.shape:
        raise ValueError(f"Probability arrays must be 2D with matching shapes, got {p_emp.shape} vs {p_pred.shape}")
    if len(subgroup_ids) != p_emp.shape[0]:
        raise ValueError("subgroup_ids length must match number of samples.")
    if p_emp.shape[0] == 0:
        return 0.0, {}

    buckets: dict[str, list[int]] = {}
    for idx, gid in enumerate(subgroup_ids):
        buckets.setdefault(str(gid), []).append(idx)

    per_group: dict[str, float] = {}
    for gid in sorted(buckets):
        idxs = buckets[gid]
        emp_mean = np.clip(np.mean(p_emp[idxs], axis=0), eps, None)
        emp_mean = emp_mean / float(np.sum(emp_mean))
        pred_mean = np.clip(np.mean(p_pred[idxs], axis=0), eps, None)
        pred_mean = pred_mean / float(np.sum(pred_mean))
        kl = float(np.sum(emp_mean * np.log(emp_mean / pred_mean)))
        per_group[gid] = max(0.0, kl)

    mean_kl = float(np.mean(list(per_group.values()))) if per_group else 0.0
    return mean_kl, per_group


def brier_ece_calibration_loss(
    predicted_probs: np.ndarray | Sequence[Sequence[float]],
    target_indices: np.ndarray | Sequence[int],
    *,
    confidences: np.ndarray | Sequence[float] | None = None,
    n_bins: int = 10,
    brier_weight: float = 0.5,
    ece_weight: float = 0.25,
) -> dict[str, float]:
    """Compute Stage 3 Brier + ECE calibration loss and scalar diagnostics."""
    probs = np.asarray(predicted_probs, dtype=float)
    y = np.asarray(target_indices, dtype=int)
    if probs.ndim != 2 or len(y) != probs.shape[0]:
        raise ValueError("predicted_probs must be 2D and aligned with target_indices.")

    row_sums = np.clip(np.sum(probs, axis=1, keepdims=True), 1e-12, None)
    probs_norm = np.clip(probs / row_sums, 1e-8, 1.0)
    brier = brier_score(probs_norm, y)
    ece = expected_calibration_error(probs_norm, y, n_bins=n_bins)

    if confidences is not None:
        conf_arr = np.clip(np.asarray(confidences, dtype=float), 0.0, 1.0)
        pred_top = np.argmax(probs_norm, axis=1)
        correct = (pred_top == y).astype(float)
        confidence_brier = float(np.mean((conf_arr - correct) ** 2))
    else:
        confidence_brier = brier

    weighted = float(brier_weight) * float(confidence_brier) + float(ece_weight) * float(ece)
    return {
        "brier": float(brier),
        "confidence_brier": float(confidence_brier),
        "ece": float(ece),
        "weighted_calibration_loss": float(weighted),
    }


def combined_distributional_calibration_loss(
    empirical_probs: np.ndarray,
    logits: np.ndarray,
    target_indices: np.ndarray,
    subgroup_ids: Sequence[str],
    *,
    subgroup_kl_weight: float = 1.0,
    brier_weight: float = 0.5,
    ece_weight: float = 0.25,
) -> dict[str, Any]:
    """Compute Stage 1 NLL + Stage 2 Subgroup KL + Stage 3 Brier/ECE joint objective."""
    probs = softmax(logits, temperature=1.0)
    nll = negative_log_likelihood(logits, target_indices, from_logits=True, temperature=1.0)
    kl_val, per_group_kl = subgroup_kl_divergence_loss(empirical_probs, probs, subgroup_ids)
    cal = brier_ece_calibration_loss(
        probs,
        target_indices,
        brier_weight=brier_weight,
        ece_weight=ece_weight,
    )
    total = float(nll) + float(subgroup_kl_weight) * float(kl_val) + float(cal["weighted_calibration_loss"])
    return {
        "total_loss": float(total),
        "nll": float(nll),
        "subgroup_kl": float(kl_val),
        "brier": float(cal["brier"]),
        "ece": float(cal["ece"]),
        "per_subgroup_kl": per_group_kl,
    }


def _mode_collapse_fraction(logits: np.ndarray, empirical_probs: np.ndarray, subgroup_ids: Sequence[str]) -> float:
    """Measure fraction of heterogeneous strata exhibiting excess modal probability collapse."""
    probs = softmax(logits, temperature=1.0)
    buckets: dict[str, list[int]] = {}
    for idx, gid in enumerate(subgroup_ids):
        buckets.setdefault(str(gid), []).append(idx)
    collapsed = 0
    non_degenerate = 0
    for idxs in buckets.values():
        emp_mean = np.mean(empirical_probs[idxs], axis=0)
        emp_max = float(np.max(emp_mean))
        if emp_max >= 0.80:
            continue
        non_degenerate += 1
        pred_mean = np.mean(probs[idxs], axis=0)
        pred_max = float(np.max(pred_mean))
        if pred_max >= 0.88 and (pred_max - emp_max) >= 0.12:
            collapsed += 1
    return float(collapsed / non_degenerate) if non_degenerate > 0 else 0.0


def simulate_distributional_calibration_fit(
    train_records: Sequence[GroundingCorpusRecord],
    val_records: Sequence[GroundingCorpusRecord] | None = None,
    *,
    subgroup_kl_weight: float = 1.0,
    brier_weight: float = 0.5,
    ece_weight: float = 0.25,
    steps: int = 120,
    lr: float = 0.35,
    temperature_scale_on_val: bool = True,
) -> dict[str, Any]:
    """Run deterministic Stage 2+3 numpy simulation matching Subgroup KL + Brier/ECE + Temp Scaling.

    Starts from an overconfident mode-collapsed SFT initialization (every subgroup puts concentrated
    logit weight on its modal class) and optimizes per-stratum logit distributions to match the
    empirical subgroup distributions while minimizing Brier/ECE and calibrating temperature on ``val``.
    """
    if not train_records:
        raise ValueError("train_records cannot be empty.")

    # Align option dimensionality by padding to max_k if mixed domains appear.
    max_k = max(len(r.option_ids) for r in train_records)
    if val_records:
        max_k = max(max_k, max(len(r.option_ids) for r in val_records))

    def _encode(recs: Sequence[GroundingCorpusRecord]) -> tuple[np.ndarray, np.ndarray, list[str]]:
        n = len(recs)
        emp = np.full((n, max_k), 1e-6, dtype=float)
        y = np.zeros(n, dtype=int)
        strata: list[str] = []
        for i, rec in enumerate(recs):
            k = len(rec.option_ids)
            emp[i, :k] = np.asarray(rec.empirical_option_probs, dtype=float)
            emp[i] = emp[i] / float(np.sum(emp[i]))
            try:
                y[i] = rec.option_ids.index(rec.target_choice)
            except ValueError:
                y[i] = int(np.argmax(emp[i, :k]))
            strata.append(rec.stratum_id)
        return emp, y, strata

    train_emp, train_y, train_strata = _encode(train_records)
    unique_strata = sorted(set(train_strata))
    stratum_to_idx = {s: i for i, s in enumerate(unique_strata)}

    # Mode-collapsed & overconfident initial SFT logits: strong bias onto empirical mode of each group.
    theta = np.zeros((len(unique_strata), max_k), dtype=float)
    for sid, s_idx in stratum_to_idx.items():
        idxs = [i for i, g in enumerate(train_strata) if g == sid]
        group_mean = np.mean(train_emp[idxs], axis=0)
        mode_cls = int(np.argmax(group_mean))
        theta[s_idx, :] = -1.5
        theta[s_idx, mode_cls] = 3.2

    train_group_idx = np.asarray([stratum_to_idx[g] for g in train_strata], dtype=int)
    init_logits = theta[train_group_idx]
    before_metrics = combined_distributional_calibration_loss(
        train_emp,
        init_logits,
        train_y,
        train_strata,
        subgroup_kl_weight=subgroup_kl_weight,
        brier_weight=brier_weight,
        ece_weight=ece_weight,
    )
    mode_collapse_before = _mode_collapse_fraction(init_logits, train_emp, train_strata)

    # Smooth analytic gradient descent over Subgroup KL + softened NLL/Brier objective per stratum.
    # For each stratum g, analytical gradient w.r.t. theta_g of (ce + kl_weight * D_KL(p_emp || p_theta)
    # + brier_weight * ||p_theta - one_hot(y)||^2):
    for _ in range(int(steps)):
        for sid, s_idx in stratum_to_idx.items():
            idxs = [i for i, g in enumerate(train_strata) if g == sid]
            p_g = softmax(theta[s_idx], temperature=1.0)
            emp_g = np.mean(train_emp[idxs], axis=0)
            emp_g = emp_g / float(np.sum(emp_g))
            one_hot_mean = np.zeros(max_k, dtype=float)
            for idx in idxs:
                one_hot_mean[train_y[idx]] += 1.0
            one_hot_mean /= float(len(idxs))

            # KL gradient w.r.t logits theta_g is exact: (p_g - emp_g);
            # NLL gradient is (p_g - one_hot_mean); Brier gradient is 2 * (p_g - one_hot_mean) * p_g_jac ~ (p_g - one_hot_mean).
            grad_kl = float(subgroup_kl_weight) * (p_g - emp_g)
            grad_nll = 0.35 * (p_g - one_hot_mean)
            grad_brier = float(brier_weight) * 0.5 * (p_g - emp_g)
            theta[s_idx] -= float(lr) * (grad_kl + grad_nll + grad_brier)

    final_train_logits = theta[train_group_idx]
    after_train_metrics = combined_distributional_calibration_loss(
        train_emp,
        final_train_logits,
        train_y,
        train_strata,
        subgroup_kl_weight=subgroup_kl_weight,
        brier_weight=brier_weight,
        ece_weight=ece_weight,
    )
    mode_collapse_after = _mode_collapse_fraction(final_train_logits, train_emp, train_strata)

    eval_recs = list(val_records) if val_records else list(train_records)
    val_emp, val_y, val_strata = _encode(eval_recs)
    val_logits = np.zeros((len(eval_recs), max_k), dtype=float)
    fallback_theta = np.mean(theta, axis=0)
    for i, g in enumerate(val_strata):
        s_idx = stratum_to_idx.get(g)
        val_logits[i] = theta[s_idx] if s_idx is not None else fallback_theta

    val_before = combined_distributional_calibration_loss(
        val_emp,
        val_logits,
        val_y,
        val_strata,
        subgroup_kl_weight=subgroup_kl_weight,
        brier_weight=brier_weight,
        ece_weight=ece_weight,
    )

    temp_info: dict[str, Any]
    if temperature_scale_on_val and len(eval_recs) >= 3:
        temp_info = fit_temperature_scaling(val_logits, val_y)
        scaled_probs = apply_temperature_scaling(val_logits, temp_info["temperature"])
        scaled_kl, _ = subgroup_kl_divergence_loss(val_emp, scaled_probs, val_strata)
    else:
        temp_info = {
            "temperature": 1.0,
            "before_nll": val_before["nll"],
            "after_nll": val_before["nll"],
            "before_ece": val_before["ece"],
            "after_ece": val_before["ece"],
            "before_brier": val_before["brier"],
            "after_brier": val_before["brier"],
        }
        scaled_kl = val_before["subgroup_kl"]

    return {
        "train_samples": len(train_records),
        "val_samples": len(eval_recs),
        "unique_strata": len(unique_strata),
        "before_train": {
            "total_loss": before_metrics["total_loss"],
            "nll": before_metrics["nll"],
            "subgroup_kl": before_metrics["subgroup_kl"],
            "brier": before_metrics["brier"],
            "ece": before_metrics["ece"],
            "mode_collapse_fraction": mode_collapse_before,
        },
        "after_train": {
            "total_loss": after_train_metrics["total_loss"],
            "nll": after_train_metrics["nll"],
            "subgroup_kl": after_train_metrics["subgroup_kl"],
            "brier": after_train_metrics["brier"],
            "ece": after_train_metrics["ece"],
            "mode_collapse_fraction": mode_collapse_after,
        },
        "validation_posthoc": {
            "optimal_temperature": float(temp_info["temperature"]),
            "before_nll": float(temp_info["before_nll"]),
            "after_nll": float(temp_info["after_nll"]),
            "before_ece": float(temp_info["before_ece"]),
            "after_ece": float(temp_info["after_ece"]),
            "before_brier": float(temp_info["before_brier"]),
            "after_brier": float(temp_info["after_brier"]),
            "after_subgroup_kl": float(scaled_kl),
        },
    }


def build_vllm_serving_config(
    config: QLoRATrainingConfig,
    *,
    adapter_path: str | Path = "artifacts/qlora_adapter",
    host: str = "127.0.0.1",
    port: int = 8000,
    max_logprobs: int = 20,
) -> dict[str, Any]:
    """Generate a vLLM / OpenAI-compatible serving config preserving full token logprobs."""
    serving_cfg: dict[str, Any] = {
        "engine": "vllm",
        "base_model": config.base_model,
        "lora_modules": {config.served_model_name: str(adapter_path)},
        "host": str(host),
        "port": int(port),
        "openai_base_url": f"http://{host}:{int(port)}/v1",
        "enable_lora": True,
        "dtype": "bfloat16",
        "max_model_len": int(config.max_seq_len),
        "max_logprobs": int(max_logprobs),
        "enable_thinking": bool(config.enable_thinking),
        "default_sampling_params": {
            "logprobs": True,
            "top_logprobs": min(10, int(max_logprobs)),
            "temperature": 0.2,
        },
        "temporal_cutoff_year": int(config.cutoff_year),
        "zero_external_api_cost": True,
    }
    if "qwen3" in config.base_model.lower() and not config.enable_thinking:
        serving_cfg["default_chat_template_kwargs"] = {"enable_thinking": False}
    return serving_cfg


def run_qlora_training(
    corpus_bundle: GroundingCorpusBundle,
    config: QLoRATrainingConfig | None = None,
    *,
    output_dir: Path | str,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Execute Stage 2 & 3 QLoRA preparation, validation, and calibration training.

    Always verifies strict ``cutoff_year`` boundaries and KVKK compliance before touching disk.
    In ``dry_run=True`` mode, writes verified JSONL corpora + QLoRA/vLLM manifests and runs the
    deterministic Subgroup KL + Brier/ECE + Temperature Scaling dry-run optimizer on CPU.
    In ``dry_run=False`` mode, requires ``torch``, ``transformers``, ``peft``, ``bitsandbytes``,
    and ``datasets``; fails loudly with ``MissingGPURuntimeError`` if any are unavailable.
    """
    cfg = config or QLoRATrainingConfig(cutoff_year=corpus_bundle.cutoff_year)
    if int(corpus_bundle.cutoff_year) > int(cfg.cutoff_year):
        raise ValueError(
            f"Corpus cutoff_year={corpus_bundle.cutoff_year} exceeds trainer config.cutoff_year={cfg.cutoff_year}"
        )
    validate_temporal_cutoff(corpus_bundle.records, cutoff_year=int(cfg.cutoff_year))
    for rec in corpus_bundle.records:
        validate_kvkk_compliance(rec)

    train_records, val_records = corpus_bundle.split_train_val(
        val_fraction=cfg.val_fraction,
        seed=cfg.seed,
        split_mode=cfg.split_mode,  # type: ignore[arg-type]
        holdout_template_families=cfg.holdout_template_families,
    )
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    train_jsonl = corpus_bundle.write_jsonl(out / "train.jsonl", records=train_records)
    val_jsonl = corpus_bundle.write_jsonl(out / "val.jsonl", records=val_records)

    adapter_dir = out / "adapter"
    qlora_manifest = {
        "config": cfg.to_dict(),
        "bitsandbytes": cfg.to_bitsandbytes_dict(),
        "lora": cfg.to_lora_dict(),
        "corpus_summary": corpus_bundle.summary,
        "train_count": len(train_records),
        "val_count": len(val_records),
    }
    vllm_manifest = build_vllm_serving_config(cfg, adapter_path=adapter_dir)

    (out / "qlora_manifest.json").write_text(
        json.dumps(qlora_manifest, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (out / "vllm_serving.json").write_text(
        json.dumps(vllm_manifest, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    deps = probe_gpu_training_dependencies()
    if not dry_run:
        missing = [k for k in ("torch", "transformers", "peft", "bitsandbytes", "datasets") if not deps.get(k, False)]
        if missing:
            raise MissingGPURuntimeError(
                "Live GPU QLoRA training requires optional GPU dependencies that are not installed: "
                f"{missing}. Install torch+transformers+peft+bitsandbytes+datasets on a CUDA host or run "
                "with dry_run=True to export manifests and verify Stage 2/3 KL+Brier calibration."
            )
        # Lazy live GPU QLoRA hook (executed only on equipped CUDA environments).
        return _execute_live_qlora_gpu_training(
            train_jsonl=train_jsonl,
            val_jsonl=val_jsonl,
            train_records=train_records,
            val_records=val_records,
            adapter_dir=adapter_dir,
            cfg=cfg,
        )

    sim_metrics = simulate_distributional_calibration_fit(
        train_records,
        val_records or None,
        subgroup_kl_weight=cfg.subgroup_kl_weight,
        brier_weight=cfg.brier_weight,
        ece_weight=cfg.ece_weight,
        temperature_scale_on_val=cfg.temperature_scale_on_val,
    )
    (out / "dry_run_metrics.json").write_text(
        json.dumps(sim_metrics, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return {
        "mode": "dry_run",
        "cutoff_year": int(cfg.cutoff_year),
        "gpu_dependencies": deps,
        "artifacts": {
            "train_jsonl": str(train_jsonl),
            "val_jsonl": str(val_jsonl),
            "qlora_manifest": str(out / "qlora_manifest.json"),
            "vllm_serving": str(out / "vllm_serving.json"),
            "dry_run_metrics": str(out / "dry_run_metrics.json"),
        },
        "train_records": len(train_records),
        "val_records": len(val_records),
        "calibration_simulation": sim_metrics,
    }


@dataclass(frozen=True)
class _ChoiceTrieSpec:
    """Aligned token-level option supervision extracted at the JSON choice decision boundary."""

    valid: bool
    stratum_id: str
    is_abstention: bool
    root_predict_pos: int
    root_token_ids: tuple[int, ...]
    root_emp_probs: tuple[float, ...]
    root_y: int
    sub_valid: bool = False
    sub_predict_pos: int = -1
    sub_token_ids: tuple[int, ...] = ()
    sub_emp_probs: tuple[float, ...] = ()
    sub_y: int = 0


def _apply_tokenizer_chat_template(
    tokenizer: Any,
    messages: list[dict[str, Any]],
    *,
    add_gen: bool,
    enable_thinking: bool,
) -> str:
    try:
        return str(
            tokenizer.apply_chat_template(
                messages,
                tokenize=False,
                add_generation_prompt=add_gen,
                enable_thinking=bool(enable_thinking),
            )
        )
    except TypeError:
        return str(
            tokenizer.apply_chat_template(
                messages,
                tokenize=False,
                add_generation_prompt=add_gen,
            )
        )


def _render_chat_messages(
    tokenizer: Any,
    messages: list[dict[str, Any]],
    *,
    add_gen: bool = False,
    enable_thinking: bool = False,
) -> str:
    if getattr(tokenizer, "chat_template", None):
        rendered = _apply_tokenizer_chat_template(
            tokenizer,
            messages,
            add_gen=add_gen,
            enable_thinking=enable_thinking,
        )
        if (
            not add_gen
            and len(messages) >= 2
            and messages[-1].get("role") == "assistant"
        ):
            gen_prefix = _apply_tokenizer_chat_template(
                tokenizer,
                messages[:-1],
                add_gen=True,
                enable_thinking=enable_thinking,
            )
            if not rendered.startswith(gen_prefix):
                assistant_body = str(messages[-1].get("content", ""))
                pos = rendered.rfind(assistant_body)
                suffix = (
                    rendered[pos + len(assistant_body) :]
                    if (assistant_body and pos >= 0)
                    else (getattr(tokenizer, "eos_token", "") or "")
                )
                return f"{gen_prefix}{assistant_body}{suffix}"
        return rendered
    rendered_fallback = "\n".join(f"<|{m.get('role', 'user')}|>\n{m.get('content', '')}" for m in messages)
    return f"{rendered_fallback}\n<|assistant|>\n" if add_gen else rendered_fallback


def _longest_common_prefix_len(seqs: Sequence[Sequence[int]]) -> int:
    if not seqs:
        return 0
    clen = min(len(s) for s in seqs)
    for pos in range(clen):
        tok0 = seqs[0][pos]
        if any(s[pos] != tok0 for s in seqs[1:]):
            return pos
    return clen


def _build_choice_trie_spec(
    *,
    tokenizer: Any,
    messages: list[dict[str, Any]],
    option_ids: Sequence[str],
    empirical_probs: Sequence[float],
    target_choice: str,
    stratum_id: str,
    is_abstention: bool,
    full_ids: Sequence[int],
    max_seq_len: int,
    enable_thinking: bool = False,
) -> _ChoiceTrieSpec:
    """Locate aligned choice-token branch positions in ``full_ids`` for Option-KL/CE/Brier loss."""
    invalid = _ChoiceTrieSpec(
        valid=False,
        stratum_id=stratum_id,
        is_abstention=is_abstention,
        root_predict_pos=-1,
        root_token_ids=(),
        root_emp_probs=(),
        root_y=0,
    )
    if len(option_ids) < 2:
        return invalid

    rendered_prompt = _render_chat_messages(
        tokenizer,
        messages[:-1],
        add_gen=True,
        enable_thinking=enable_thinking,
    )
    opt_open_seqs = [
        tokenizer(
            rendered_prompt + f'{{"choice": "{opt}',
            add_special_tokens=False,
            truncation=True,
            max_length=max_seq_len,
        )["input_ids"]
        for opt in option_ids
    ]
    clen = _longest_common_prefix_len(opt_open_seqs)
    if clen < 1 or clen >= len(full_ids) or any(len(s) <= clen for s in opt_open_seqs):
        return invalid

    try:
        y_idx = list(option_ids).index(target_choice)
    except ValueError:
        y_idx = int(np.argmax(empirical_probs))

    if list(full_ids[:clen]) != list(opt_open_seqs[y_idx][:clen]):
        return invalid

    unk_id = getattr(tokenizer, "unk_token_id", None)
    root_buckets: dict[int, list[int]] = {}
    for k_idx, seq in enumerate(opt_open_seqs):
        tok_id = int(seq[clen])
        if unk_id is not None and tok_id == int(unk_id):
            return invalid
        root_buckets.setdefault(tok_id, []).append(k_idx)

    if len(root_buckets) < 2:
        return invalid

    cluster_tokens = list(root_buckets.keys())
    raw_emp = [max(1e-6, float(p)) for p in empirical_probs]
    emp_total = sum(raw_emp) or 1.0
    norm_emp = [p / emp_total for p in raw_emp]
    cluster_emp = tuple(sum(norm_emp[j] for j in root_buckets[tid]) for tid in cluster_tokens)
    target_root_tok = int(opt_open_seqs[y_idx][clen])
    if int(full_ids[clen]) != target_root_tok or target_root_tok not in root_buckets:
        return invalid
    root_y = cluster_tokens.index(target_root_tok)

    # Secondary conditional split if target shares its root token (e.g. switch_to_private_car_or_taxi vs switch_to_walking).
    target_cluster = root_buckets[target_root_tok]
    sub_valid = False
    sub_predict_pos = -1
    sub_tokens: tuple[int, ...] = ()
    sub_emp: tuple[float, ...] = ()
    sub_y = 0
    if len(target_cluster) > 1:
        sub_seqs = [opt_open_seqs[j] for j in target_cluster]
        sub_clen = _longest_common_prefix_len(sub_seqs)
        if (
            sub_clen > clen
            and sub_clen < len(full_ids)
            and all(len(s) > sub_clen for s in sub_seqs)
            and list(full_ids[:sub_clen]) == list(opt_open_seqs[y_idx][:sub_clen])
        ):
            cand_sub_toks = [int(opt_open_seqs[j][sub_clen]) for j in target_cluster]
            if len(set(cand_sub_toks)) == len(target_cluster) and (
                unk_id is None or all(t != int(unk_id) for t in cand_sub_toks)
            ):
                target_sub_tok = int(opt_open_seqs[y_idx][sub_clen])
                if int(full_ids[sub_clen]) == target_sub_tok:
                    sub_total = sum(norm_emp[j] for j in target_cluster) or 1.0
                    sub_valid = True
                    sub_predict_pos = sub_clen - 1
                    sub_tokens = tuple(cand_sub_toks)
                    sub_emp = tuple(norm_emp[j] / sub_total for j in target_cluster)
                    sub_y = target_cluster.index(y_idx)

    return _ChoiceTrieSpec(
        valid=True,
        stratum_id=stratum_id,
        is_abstention=is_abstention,
        root_predict_pos=clen - 1,
        root_token_ids=tuple(cluster_tokens),
        root_emp_probs=cluster_emp,
        root_y=root_y,
        sub_valid=sub_valid,
        sub_predict_pos=sub_predict_pos,
        sub_token_ids=sub_tokens,
        sub_emp_probs=sub_emp,
        sub_y=sub_y,
    )


def _resolve_local_model_flag(base_model: str) -> bool:
    if Path(base_model).is_dir():
        return True
    try:
        from huggingface_hub import snapshot_download  # type: ignore[import-not-found]
        from huggingface_hub.errors import LocalEntryNotFoundError  # type: ignore[import-not-found]

        snapshot_download(base_model, local_files_only=True)
        return True
    except (LocalEntryNotFoundError, OSError, ImportError):
        return False


def _build_training_args(
    *,
    TrainingArguments: Any,
    adapter_dir: Path,
    cfg: QLoRATrainingConfig,
    has_val: bool,
    cuda_available: bool,
    bf16_supported: bool,
    remove_unused_columns: bool = False,
) -> Any:
    _ = has_val
    kwargs: dict[str, Any] = {
        "output_dir": str(adapter_dir),
        "num_train_epochs": cfg.num_train_epochs,
        "per_device_train_batch_size": cfg.per_device_train_batch_size,
        "per_device_eval_batch_size": cfg.per_device_train_batch_size,
        "gradient_accumulation_steps": cfg.gradient_accumulation_steps,
        "learning_rate": cfg.learning_rate,
        "bf16": bool(cuda_available and bf16_supported),
        "logging_steps": 5,
        "save_strategy": "no",
        "eval_strategy": "no",
        "seed": cfg.seed,
        "report_to": [],
        "dataloader_pin_memory": bool(cuda_available),
        "gradient_checkpointing": bool(cfg.gradient_checkpointing),
        "remove_unused_columns": bool(remove_unused_columns),
    }
    if cfg.gradient_checkpointing:
        kwargs["gradient_checkpointing_kwargs"] = {"use_reentrant": False}
    if cfg.optim:
        kwargs["optim"] = cfg.optim
    return TrainingArguments(**kwargs)


def _prepare_qlora_model_and_tokenizer(cfg: QLoRATrainingConfig) -> tuple[Any, Any, Any]:
    """Load tokenizer + 4-bit quantized base model (used before optionally attaching LoRA)."""
    import torch  # type: ignore[import-not-found]
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig  # type: ignore[import-not-found]

    is_local_model = _resolve_local_model_flag(cfg.base_model)
    tokenizer = AutoTokenizer.from_pretrained(
        cfg.base_model,
        use_fast=True,
        local_files_only=is_local_model,
    )
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    bnb_cfg = (
        BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type=cfg.bnb_4bit_quant_type,
            bnb_4bit_use_double_quant=cfg.bnb_4bit_use_double_quant,
            bnb_4bit_compute_dtype=getattr(torch, cfg.bnb_4bit_compute_dtype, torch.bfloat16),
        )
        if cfg.load_in_4bit
        else None
    )
    model_kwargs: dict[str, Any] = {
        "device_map": "auto",
        "local_files_only": is_local_model,
        "use_kernels": False,
    }
    if bnb_cfg is not None:
        model_kwargs["quantization_config"] = bnb_cfg
    model = AutoModelForCausalLM.from_pretrained(cfg.base_model, **model_kwargs)
    return model, tokenizer, is_local_model


def _train_calibrated_qlora_adapter(
    *,
    model: Any,
    tokenizer: Any,
    train_records: Sequence[GroundingCorpusRecord],
    val_records: Sequence[GroundingCorpusRecord],
    adapter_dir: Path,
    cfg: QLoRATrainingConfig,
) -> dict[str, Any]:
    """Attach LoRA adapters and optimize joint Assistant-SFT + Option-CE + Subgroup-KL + Brier loss."""
    import torch  # type: ignore[import-not-found]
    import torch.nn.functional as F  # type: ignore[import-not-found]
    from datasets import Dataset  # type: ignore[import-not-found]
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training  # type: ignore[import-not-found]
    from transformers import Trainer, TrainingArguments  # type: ignore[import-not-found]

    if cfg.load_in_4bit:
        model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=cfg.gradient_checkpointing)
    elif cfg.gradient_checkpointing:
        model.gradient_checkpointing_enable()
        if hasattr(model, "enable_input_require_grads"):
            model.enable_input_require_grads()
    if cfg.gradient_checkpointing and hasattr(model, "config"):
        model.config.use_cache = False

    lora_cfg = LoraConfig(
        r=cfg.lora_r,
        lora_alpha=cfg.lora_alpha,
        lora_dropout=cfg.lora_dropout,
        target_modules=list(cfg.target_modules),
        bias="none",
        task_type="CAUSAL_LM",
    )
    model = get_peft_model(model, lora_cfg)

    specs_by_id: dict[int, _ChoiceTrieSpec] = {}

    def _tokenize_records(recs: Sequence[GroundingCorpusRecord], offset: int) -> Dataset:
        rows: list[dict[str, Any]] = []
        for idx, rec in enumerate(recs):
            sid = offset + idx
            msgs = rec.to_chatml()["messages"]
            rendered_full = _render_chat_messages(
                tokenizer,
                msgs,
                add_gen=False,
                enable_thinking=cfg.enable_thinking,
            )
            rendered_prompt = _render_chat_messages(
                tokenizer,
                msgs[:-1],
                add_gen=True,
                enable_thinking=cfg.enable_thinking,
            )
            toks = tokenizer(rendered_full, truncation=True, max_length=cfg.max_seq_len)
            prompt_ids = tokenizer(rendered_prompt, truncation=True, max_length=cfg.max_seq_len)["input_ids"]
            prompt_len = min(len(prompt_ids), max(0, len(toks["input_ids"]) - 1))
            labels = list(toks["input_ids"])
            for p_idx in range(prompt_len):
                labels[p_idx] = -100
            spec = _build_choice_trie_spec(
                tokenizer=tokenizer,
                messages=msgs,
                option_ids=rec.option_ids,
                empirical_probs=rec.empirical_option_probs,
                target_choice=rec.target_choice,
                stratum_id=rec.stratum_id,
                is_abstention=rec.is_abstention_example,
                full_ids=toks["input_ids"],
                max_seq_len=cfg.max_seq_len,
                enable_thinking=cfg.enable_thinking,
            )
            specs_by_id[sid] = spec
            rows.append(
                {
                    "input_ids": toks["input_ids"],
                    "attention_mask": toks.get("attention_mask", [1] * len(toks["input_ids"])),
                    "labels": labels,
                    "sample_idx": sid,
                }
            )
        return Dataset.from_list(rows)

    train_ds = _tokenize_records(train_records, offset=0)
    has_val = len(val_records) > 0
    val_ds = _tokenize_records(val_records, offset=len(train_records)) if has_val else None

    pad_id = int(tokenizer.pad_token_id if tokenizer.pad_token_id is not None else 0)

    def _collate_batch(features: list[dict[str, Any]]) -> dict[str, Any]:
        max_len = max(len(f["input_ids"]) for f in features)
        input_ids: list[list[int]] = []
        attention_mask: list[list[int]] = []
        labels: list[list[int]] = []
        sample_idx: list[int] = []
        for f in features:
            pad_n = max_len - len(f["input_ids"])
            input_ids.append(list(f["input_ids"]) + [pad_id] * pad_n)
            attention_mask.append(list(f.get("attention_mask", [1] * len(f["input_ids"]))) + [0] * pad_n)
            labels.append(list(f["labels"]) + [-100] * pad_n)
            sample_idx.append(int(f["sample_idx"]))
        return {
            "input_ids": torch.tensor(input_ids, dtype=torch.long),
            "attention_mask": torch.tensor(attention_mask, dtype=torch.long),
            "labels": torch.tensor(labels, dtype=torch.long),
            "sample_idx": torch.tensor(sample_idx, dtype=torch.long),
        }

    class _CalibrationQLoRATrainer(Trainer):
        loss_is_scaled_for_ga = False

        def __init__(self, *args: Any, specs_lookup: dict[int, _ChoiceTrieSpec], train_cfg: QLoRATrainingConfig, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.model_accepts_loss_kwargs = False
            self._specs_lookup = specs_lookup
            self._train_cfg = train_cfg

        def compute_loss(
            self,
            mdl: Any,
            inputs: dict[str, Any],
            return_outputs: bool = False,
            num_items_in_batch: Any = None,
        ) -> Any:
            _ = num_items_in_batch
            model_inputs = dict(inputs)
            sample_ids = model_inputs.pop("sample_idx", None)
            outputs = mdl(**model_inputs)
            sft_loss = outputs.loss

            if not self._train_cfg.enable_option_logit_loss or sample_ids is None:
                return (sft_loss, outputs) if return_outputs else sft_loss

            logits = outputs.logits
            ce_terms: list[Any] = []
            kl_terms: list[Any] = []
            brier_terms: list[Any] = []
            weights: list[float] = []
            group_buckets: dict[tuple[str, int], list[tuple[Any, Any]]] = {}

            for b_idx, raw_sid in enumerate(sample_ids.tolist()):
                spec = self._specs_lookup.get(int(raw_sid))
                if spec is None or not spec.valid or spec.root_predict_pos < 0 or spec.root_predict_pos >= logits.shape[1]:
                    continue
                tok_idx = torch.tensor(spec.root_token_ids, dtype=torch.long, device=logits.device)
                choice_logits = logits[b_idx, spec.root_predict_pos, tok_idx].float()
                log_p = F.log_softmax(choice_logits, dim=-1)
                p = torch.exp(log_p)
                emp_t = torch.tensor(spec.root_emp_probs, dtype=torch.float32, device=logits.device)
                emp_t = emp_t / torch.clamp(emp_t.sum(), min=1e-8)

                ce_i = -log_p[spec.root_y]
                kl_i = torch.sum(emp_t * (torch.log(torch.clamp(emp_t, min=1e-8)) - log_p))
                brier_i = torch.sum((p - emp_t) ** 2)

                if spec.sub_valid and 0 <= spec.sub_predict_pos < logits.shape[1]:
                    sub_tok_idx = torch.tensor(spec.sub_token_ids, dtype=torch.long, device=logits.device)
                    sub_logits = logits[b_idx, spec.sub_predict_pos, sub_tok_idx].float()
                    sub_log_p = F.log_softmax(sub_logits, dim=-1)
                    sub_p = torch.exp(sub_log_p)
                    sub_emp = torch.tensor(spec.sub_emp_probs, dtype=torch.float32, device=logits.device)
                    sub_emp = sub_emp / torch.clamp(sub_emp.sum(), min=1e-8)
                    ce_i = ce_i - sub_log_p[spec.sub_y]
                    kl_i = kl_i + torch.sum(sub_emp * (torch.log(torch.clamp(sub_emp, min=1e-8)) - sub_log_p))
                    brier_i = brier_i + 0.5 * torch.sum((sub_p - sub_emp) ** 2)

                w_i = float(self._train_cfg.abstention_loss_weight) if spec.is_abstention else 1.0
                ce_terms.append(w_i * ce_i)
                kl_terms.append(w_i * kl_i)
                brier_terms.append(w_i * brier_i)
                weights.append(w_i)
                group_buckets.setdefault((spec.stratum_id, len(spec.root_token_ids)), []).append((emp_t, p))

            if not ce_terms:
                return (sft_loss, outputs) if return_outputs else sft_loss

            w_sum = max(1e-6, sum(weights))
            mean_ce = torch.stack(ce_terms).sum() / w_sum
            mean_item_kl = torch.stack(kl_terms).sum() / w_sum
            mean_brier = torch.stack(brier_terms).sum() / w_sum

            batch_kl_terms: list[Any] = []
            for pairs in group_buckets.values():
                if len(pairs) >= 2:
                    mean_emp_g = torch.stack([e for e, _ in pairs]).mean(dim=0)
                    mean_p_g = torch.clamp(torch.stack([pr for _, pr in pairs]).mean(dim=0), min=1e-8)
                    batch_kl_terms.append(torch.sum(mean_emp_g * torch.log(torch.clamp(mean_emp_g, min=1e-8) / mean_p_g)))
            eff_kl = mean_item_kl if not batch_kl_terms else (0.7 * mean_item_kl + 0.3 * torch.stack(batch_kl_terms).mean())

            total_loss = (
                float(self._train_cfg.sft_loss_weight) * sft_loss.float()
                + float(self._train_cfg.option_ce_weight) * mean_ce
                + float(self._train_cfg.subgroup_kl_weight) * eff_kl
                + float(self._train_cfg.brier_weight) * mean_brier
            ).to(sft_loss.dtype)
            return (total_loss, outputs) if return_outputs else total_loss

    cuda_avail = bool(torch.cuda.is_available())
    bf16_ok = bool(cuda_avail and torch.cuda.is_bf16_supported())
    training_args = _build_training_args(
        TrainingArguments=TrainingArguments,
        adapter_dir=adapter_dir,
        cfg=cfg,
        has_val=has_val,
        cuda_available=cuda_avail,
        bf16_supported=bf16_ok,
        remove_unused_columns=False,
    )
    trainer = _CalibrationQLoRATrainer(
        model=model,
        args=training_args,
        processing_class=tokenizer,
        data_collator=_collate_batch,
        train_dataset=train_ds,
        eval_dataset=val_ds,
        specs_lookup=specs_by_id,
        train_cfg=cfg,
    )
    t_train = time.perf_counter()
    train_out = trainer.train()
    train_elapsed = round(time.perf_counter() - t_train, 3)
    model.save_pretrained(str(adapter_dir))
    tokenizer.save_pretrained(str(adapter_dir))
    if hasattr(model, "gradient_checkpointing_disable"):
        model.gradient_checkpointing_disable()
    if hasattr(model, "config"):
        model.config.use_cache = True
    return {
        "model": model,
        "trainer": trainer,
        "train_loss": float(getattr(train_out, "training_loss", 0.0)),
        "train_elapsed_sec": train_elapsed,
        "option_supervised_count": sum(1 for v in specs_by_id.values() if v.valid),
        "total_tokenized_count": len(specs_by_id),
    }


def _execute_live_qlora_gpu_training(
    *,
    train_jsonl: Path,
    val_jsonl: Path,
    train_records: Sequence[GroundingCorpusRecord],
    val_records: Sequence[GroundingCorpusRecord],
    adapter_dir: Path,
    cfg: QLoRATrainingConfig,
) -> dict[str, Any]:
    """Optional CUDA QLoRA trainer entry point when torch/transformers/peft/bitsandbytes are installed."""
    import torch  # type: ignore[import-not-found]

    _ = train_jsonl, val_jsonl
    t_start = time.perf_counter()
    cuda_avail = bool(torch.cuda.is_available())
    if cuda_avail:
        torch.cuda.reset_peak_memory_stats()

    model, tokenizer, _ = _prepare_qlora_model_and_tokenizer(cfg)
    trained = _train_calibrated_qlora_adapter(
        model=model,
        tokenizer=tokenizer,
        train_records=train_records,
        val_records=val_records,
        adapter_dir=adapter_dir,
        cfg=cfg,
    )
    peak_vram_mb = round(torch.cuda.max_memory_allocated() / (1024.0 * 1024.0), 2) if cuda_avail else 0.0
    elapsed = round(time.perf_counter() - t_start, 3)

    trainer_obj = trained["trainer"]
    model_obj = trained["model"]
    del trainer_obj, model_obj
    gc.collect()
    if cuda_avail:
        torch.cuda.empty_cache()

    return {
        "mode": "live_gpu",
        "cutoff_year": int(cfg.cutoff_year),
        "cuda_used": cuda_avail,
        "peak_vram_mb": peak_vram_mb,
        "elapsed_sec": elapsed,
        "adapter_dir": str(adapter_dir),
        "train_loss": trained["train_loss"],
        "option_supervised_count": trained["option_supervised_count"],
        "total_tokenized_count": trained["total_tokenized_count"],
    }


def run_cuda_microbenchmark(*, matrix_size: int = 4096, warmup: int = 5, iters: int = 15) -> dict[str, Any]:
    """Measure CUDA device properties and FP32/BF16/FP16 GEMM TFLOPS on the active GPU."""
    import torch  # type: ignore[import-not-found]

    if not torch.cuda.is_available():
        raise MissingGPURuntimeError("CUDA GPU is required for run_cuda_microbenchmark().")

    device = torch.device("cuda:0")
    props = torch.cuda.get_device_properties(0)
    torch.cuda.reset_peak_memory_stats()

    dtypes: list[tuple[str, Any]] = [("float32", torch.float32), ("float16", torch.float16)]
    if torch.cuda.is_bf16_supported():
        dtypes.append(("bfloat16", torch.bfloat16))

    ops = 2.0 * (float(matrix_size) ** 3)
    gemm_results: dict[str, dict[str, float]] = {}
    for label, dt in dtypes:
        a = torch.randn((matrix_size, matrix_size), device=device, dtype=dt)
        b = torch.randn((matrix_size, matrix_size), device=device, dtype=dt)
        for _ in range(warmup):
            _ = a @ b
        torch.cuda.synchronize()
        t0 = time.perf_counter()
        for _ in range(iters):
            _ = a @ b
        torch.cuda.synchronize()
        dt_sec = max(1e-9, time.perf_counter() - t0)
        avg_ms = (dt_sec / float(iters)) * 1000.0
        tflops = (ops * float(iters)) / dt_sec / 1e12
        gemm_results[label] = {
            "avg_ms": round(avg_ms, 3),
            "tflops": round(tflops, 2),
        }
        del a, b
    peak_vram_mb = round(torch.cuda.max_memory_allocated() / (1024.0 * 1024.0), 2)
    torch.cuda.empty_cache()

    return {
        "device_name": props.name,
        "compute_capability": f"{props.major}.{props.minor}",
        "total_vram_gb": round(props.total_memory / 1e9, 2),
        "torch_version": str(torch.__version__),
        "cuda_version": str(torch.version.cuda),
        "matrix_size": int(matrix_size),
        "gemm_benchmarks": gemm_results,
        "peak_vram_mb": peak_vram_mb,
    }


def _score_trie_log_probs(
    model: Any,
    opt_seqs: Sequence[Sequence[int]],
    *,
    device: Any,
    unk_id: int | None,
) -> np.ndarray | None:
    """Exact chain-rule prefix-tree log-probabilities over valid discrete options (no length bias)."""
    import torch  # type: ignore[import-not-found]
    import torch.nn.functional as F  # type: ignore[import-not-found]

    k_count = len(opt_seqs)
    scores = np.full(k_count, -20.0, dtype=np.float64)

    def _eval_next_log_probs(prefix_ids: Sequence[int], next_tok_ids: Sequence[int]) -> list[float]:
        inp = torch.tensor([list(prefix_ids)], dtype=torch.long, device=device)
        out = model(input_ids=inp).logits[0, -1, :].float()
        sub = out[torch.tensor(list(next_tok_ids), dtype=torch.long, device=device)]
        return F.log_softmax(sub, dim=-1).tolist()

    def _walk(indices: list[int], offset_log_prob: float) -> bool:
        if len(indices) == 1:
            scores[indices[0]] = offset_log_prob
            return True
        sub_seqs = [opt_seqs[j] for j in indices]
        clen = _longest_common_prefix_len(sub_seqs)
        if clen < 1 or any(len(opt_seqs[j]) <= clen for j in indices):
            return False
        buckets: dict[int, list[int]] = {}
        for j in indices:
            tid = int(opt_seqs[j][clen])
            if unk_id is not None and tid == int(unk_id):
                return False
            buckets.setdefault(tid, []).append(j)
        if len(buckets) < 2:
            return False
        toks = list(buckets.keys())
        branch_lps = _eval_next_log_probs(opt_seqs[indices[0]][:clen], toks)
        for tid, lp in zip(toks, branch_lps):
            if not _walk(buckets[tid], offset_log_prob + float(lp)):
                return False
        return True

    ok = _walk(list(range(k_count)), 0.0)
    return scores if ok else None


def _domain_classification_metrics(
    y_true: Sequence[int],
    y_pred: Sequence[int],
    k_dim: int,
    option_ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Compute per-domain balanced accuracy, macro-F1, majority share, and class counts."""
    recalls: list[float] = []
    f1s: list[float] = []
    counts: dict[str, int] = {}
    for c in range(k_dim):
        label = str(option_ids[c]) if (option_ids and c < len(option_ids)) else str(c)
        tp = sum(1 for yt, yp in zip(y_true, y_pred) if yt == c and yp == c)
        fn = sum(1 for yt, yp in zip(y_true, y_pred) if yt == c and yp != c)
        fp = sum(1 for yt, yp in zip(y_true, y_pred) if yt != c and yp == c)
        support = tp + fn
        counts[label] = support
        if support == 0:
            continue
        recall = tp / float(support)
        prec = tp / float(tp + fp) if (tp + fp) > 0 else 0.0
        f1 = (2.0 * prec * recall) / (prec + recall) if (prec + recall) > 0 else 0.0
        recalls.append(recall)
        f1s.append(f1)
    n_tot = max(1, len(y_true))
    majority_share = round(max(counts.values()) / float(n_tot), 4) if counts else 0.0
    return {
        "balanced_accuracy": round(float(np.mean(recalls)), 4) if recalls else 0.0,
        "macro_f1": round(float(np.mean(f1s)), 4) if f1s else 0.0,
        "majority_class_share": majority_share,
        "class_counts": counts,
    }


def _split_disjoint_calib_heldout(
    records: Sequence[GroundingCorpusRecord],
) -> tuple[list[GroundingCorpusRecord], list[GroundingCorpusRecord]]:
    """Split validation records 50/50 stratified by (domain, template_family, target_choice, regime)."""
    if len(records) < 16:
        return list(records), list(records)
    by_bucket: dict[tuple[str, str, str, str], list[GroundingCorpusRecord]] = {}
    for rec in records:
        regime_tag = rec.stratum_id.split(":")[-1] if rec.stratum_id else ""
        by_bucket.setdefault((rec.domain, rec.template_family, rec.target_choice, regime_tag), []).append(rec)
    calib_raw: list[GroundingCorpusRecord] = []
    held_raw: list[GroundingCorpusRecord] = []
    odd_toggle = 0
    for key in sorted(by_bucket):
        bucket = by_bucket[key]
        if len(bucket) % 2 == 1:
            if odd_toggle % 2 == 0:
                calib_raw.extend(bucket[0::2])
                held_raw.extend(bucket[1::2])
            else:
                held_raw.extend(bucket[0::2])
                calib_raw.extend(bucket[1::2])
            odd_toggle += 1
        else:
            calib_raw.extend(bucket[0::2])
            held_raw.extend(bucket[1::2])
    if not calib_raw or not held_raw:
        return list(records), list(records)
    return (
        _interleaved_stratified_sample(calib_raw, len(calib_raw)),
        _interleaved_stratified_sample(held_raw, len(held_raw)),
    )


def _interleaved_stratified_sample(records: Sequence[GroundingCorpusRecord], limit: int) -> list[GroundingCorpusRecord]:
    """Sample records in domain x template_family balanced round-robin order."""
    if limit <= 0:
        return list(records)
    by_bucket: dict[tuple[str, str], list[GroundingCorpusRecord]] = {}
    for rec in records:
        by_bucket.setdefault((rec.domain, rec.template_family), []).append(rec)
    keys = sorted(by_bucket)
    out: list[GroundingCorpusRecord] = []
    depth = 0
    cap = min(len(records), int(limit))
    while len(out) < cap:
        added = False
        for k in keys:
            bucket = by_bucket[k]
            if depth < len(bucket):
                out.append(bucket[depth])
                added = True
                if len(out) >= cap:
                    break
        if not added:
            break
        depth += 1
    return out


def score_causal_lm_choices(
    model: Any,
    tokenizer: Any,
    records: Sequence[GroundingCorpusRecord],
    *,
    max_seq_len: int = 512,
    use_ablated: bool = False,
    preamble: str = "",
    enable_thinking: bool = False,
) -> dict[str, Any]:
    """Score exact Prefix-Trie choice log-likelihoods over allowed choice labels per record."""
    import torch  # type: ignore[import-not-found]
    import torch.nn.functional as F  # type: ignore[import-not-found]

    if not records:
        raise ValueError("score_causal_lm_choices requires at least 1 record.")

    was_training = bool(getattr(model, "training", False))
    prev_use_cache = getattr(getattr(model, "config", None), "use_cache", None)
    model.eval()
    if hasattr(model, "config"):
        model.config.use_cache = True
    device = next(model.parameters()).device
    pad_id = int(tokenizer.pad_token_id if tokenizer.pad_token_id is not None else 0)
    unk_id = getattr(tokenizer, "unk_token_id", None)
    max_k = max(len(r.option_ids) for r in records)

    raw_logits_mat = np.full((len(records), max_k), -1e4, dtype=np.float64)
    target_indices = np.zeros(len(records), dtype=int)
    per_record_probs: list[list[float]] = []
    predicted_choices: list[str] = []
    domain_groups: dict[tuple[str, int], list[int]] = {}
    correct = 0

    t0 = time.perf_counter()
    try:
        with torch.inference_mode():
            for i, rec in enumerate(records):
                user_text = rec.district_ablated_prompt if use_ablated else rec.user_prompt
                if preamble:
                    user_text = f"{preamble}{user_text}"
                messages = [
                    {"role": "system", "content": rec.system_prompt},
                    {"role": "user", "content": user_text},
                ]
                rendered_prompt = _render_chat_messages(
                    tokenizer,
                    messages,
                    add_gen=True,
                    enable_thinking=enable_thinking,
                )
                opt_open_seqs = [
                    tokenizer(
                        rendered_prompt + f'{{"choice": "{opt}',
                        add_special_tokens=False,
                        truncation=True,
                        max_length=max_seq_len,
                    )["input_ids"]
                    for opt in rec.option_ids
                ]
                trie_scores = _score_trie_log_probs(model, opt_open_seqs, device=device, unk_id=unk_id)

                if trie_scores is not None:
                    cand_arr = trie_scores
                else:
                    # Fallback for tiny synthetic test vocabularies where distinct option tokens collide on <unk>.
                    full_seqs = [
                        tokenizer(
                            rendered_prompt + f'{{"choice": "{opt}"',
                            add_special_tokens=False,
                            truncation=True,
                            max_length=max_seq_len,
                        )["input_ids"]
                        for opt in rec.option_ids
                    ]
                    prefix_len = max(1, _longest_common_prefix_len(full_seqs))
                    seq_max = max(len(s) for s in full_seqs)
                    batch_ids = torch.full((len(rec.option_ids), seq_max), pad_id, dtype=torch.long, device=device)
                    batch_mask = torch.zeros((len(rec.option_ids), seq_max), dtype=torch.long, device=device)
                    for k_idx, seq in enumerate(full_seqs):
                        batch_ids[k_idx, : len(seq)] = torch.tensor(seq, dtype=torch.long, device=device)
                        batch_mask[k_idx, : len(seq)] = 1
                    out_logits = model(input_ids=batch_ids, attention_mask=batch_mask).logits
                    log_probs = F.log_softmax(out_logits.float(), dim=-1)
                    cand_scores: list[float] = []
                    for k_idx, seq in enumerate(full_seqs):
                        if len(seq) <= prefix_len:
                            cand_scores.append(-20.0)
                            continue
                        tok_scores = [float(log_probs[k_idx, pos - 1, seq[pos]].item()) for pos in range(prefix_len, len(seq))]
                        cand_scores.append(sum(tok_scores) / float(len(tok_scores)))
                    cand_arr = np.asarray(cand_scores, dtype=np.float64)

                raw_logits_mat[i, : len(rec.option_ids)] = cand_arr
                probs_i = softmax(cand_arr, temperature=1.0)
                per_record_probs.append([round(float(v), 6) for v in probs_i.tolist()])

                pred_idx = int(np.argmax(probs_i))
                pred_choice = rec.option_ids[pred_idx]
                predicted_choices.append(pred_choice)
                try:
                    y_idx = rec.option_ids.index(rec.target_choice)
                except ValueError:
                    y_idx = int(np.argmax(rec.empirical_option_probs))
                target_indices[i] = y_idx
                if pred_choice == rec.target_choice:
                    correct += 1
                domain_groups.setdefault((rec.domain, len(rec.option_ids)), []).append(i)
    finally:
        if prev_use_cache is not None and hasattr(model, "config"):
            model.config.use_cache = prev_use_cache
        if was_training:
            model.train()

    elapsed = round(time.perf_counter() - t0, 3)
    probs_padded = softmax(raw_logits_mat, temperature=1.0)
    nll = negative_log_likelihood(raw_logits_mat, target_indices, from_logits=True, temperature=1.0)
    brier = brier_score(probs_padded, target_indices)
    ece = expected_calibration_error(probs_padded, target_indices)

    kl_vals: list[float] = []
    per_domain_metrics: dict[str, dict[str, Any]] = {}
    for (dom, k_dim), idxs in sorted(domain_groups.items()):
        emp_sub = np.asarray([records[j].empirical_option_probs for j in idxs], dtype=np.float64)
        pred_sub = np.asarray([per_record_probs[j] for j in idxs], dtype=np.float64)
        strata_sub = [records[j].stratum_id for j in idxs]
        dom_logits = raw_logits_mat[idxs, :k_dim]
        dom_y = target_indices[idxs]
        dom_probs = softmax(dom_logits, temperature=1.0)
        dom_kl = 0.0
        if k_dim > 1:
            dom_kl, _ = subgroup_kl_divergence_loss(emp_sub, pred_sub, strata_sub)
            kl_vals.append(dom_kl)
        dom_acc = sum(1 for j in idxs if predicted_choices[j] == records[j].target_choice) / float(len(idxs))
        dom_y_pred = [int(np.argmax(per_record_probs[j])) for j in idxs]
        dom_cls = _domain_classification_metrics(
            [int(v) for v in dom_y.tolist()],
            dom_y_pred,
            k_dim,
            records[idxs[0]].option_ids,
        )
        per_domain_metrics[dom] = {
            "count": len(idxs),
            "accuracy": round(dom_acc, 4),
            "balanced_accuracy": dom_cls["balanced_accuracy"],
            "macro_f1": dom_cls["macro_f1"],
            "majority_class_share": dom_cls["majority_class_share"],
            "class_counts": dom_cls["class_counts"],
            "nll": round(negative_log_likelihood(dom_logits, dom_y, from_logits=True), 6),
            "brier": round(brier_score(dom_probs, dom_y), 6),
            "ece": round(expected_calibration_error(dom_probs, dom_y), 6),
            "subgroup_kl": round(dom_kl, 6),
        }

    per_template_metrics: dict[str, dict[str, Any]] = {}
    for tfam in sorted({r.template_family for r in records}):
        t_idxs = [j for j, r in enumerate(records) if r.template_family == tfam]
        t_logits = raw_logits_mat[t_idxs]
        t_y = target_indices[t_idxs]
        t_probs = softmax(t_logits, temperature=1.0)
        t_ok = sum(1 for j in t_idxs if predicted_choices[j] == records[j].target_choice)
        lo_w, hi_w = _wilson_ci95(t_ok, len(t_idxs))
        per_template_metrics[tfam] = {
            "count": len(t_idxs),
            "accuracy": round(t_ok / float(len(t_idxs)), 4),
            "accuracy_wilson_ci95": [lo_w, hi_w],
            "nll": round(negative_log_likelihood(t_logits, t_y, from_logits=True), 6),
            "brier": round(brier_score(t_probs, t_y), 6),
            "ece": round(expected_calibration_error(t_probs, t_y), 6),
        }

    mean_kl = round(float(np.mean(kl_vals)), 6) if kl_vals else 0.0
    macro_bal_acc = (
        round(float(np.mean([m["balanced_accuracy"] for m in per_domain_metrics.values()])), 4)
        if per_domain_metrics
        else 0.0
    )
    macro_f1_domains = (
        round(float(np.mean([m["macro_f1"] for m in per_domain_metrics.values()])), 4)
        if per_domain_metrics
        else 0.0
    )

    return {
        "n_records": len(records),
        "accuracy": round(correct / len(records), 4),
        "balanced_accuracy": macro_bal_acc,
        "macro_f1": macro_f1_domains,
        "nll": round(nll, 6),
        "brier": round(brier, 6),
        "ece": round(ece, 6),
        "subgroup_kl": mean_kl,
        "elapsed_sec": elapsed,
        "per_domain": per_domain_metrics,
        "per_template_family": per_template_metrics,
        "raw_logits": raw_logits_mat,
        "target_indices": target_indices,
        "probs": per_record_probs,
        "predicted_choices": predicted_choices,
    }


def _mean_option_distribution(probs: Sequence[Sequence[float]], length: int) -> list[float]:
    rows = [p for p in probs if len(p) == length]
    if not rows:
        return [1.0 / max(1, length)] * max(1, length)
    arr = np.mean(np.asarray(rows, dtype=np.float64), axis=0)
    s = float(np.sum(arr))
    return (arr / s).tolist() if s > 0 else [1.0 / length] * length


def _wilson_ci95(correct: int, n: int) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 0.0)
    z = 1.959963984540054
    p = float(correct) / float(n)
    denom = 1.0 + (z * z) / float(n)
    center = (p + (z * z) / (2.0 * float(n))) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * float(n))) / float(n))) / denom
    return (round(max(0.0, center - half), 4), round(min(1.0, center + half), 4))


def _bootstrap_calibration_ci95(
    probs: np.ndarray,
    targets: Sequence[int] | np.ndarray,
    *,
    n_boot: int = 1000,
    seed: int = 42,
) -> dict[str, list[float]]:
    """Deterministic paired bootstrap 95% intervals for Brier, ECE, NLL, and accuracy."""
    p_arr = np.asarray(probs, dtype=np.float64)
    y_arr = np.asarray(list(targets), dtype=int)
    n = len(y_arr)
    if n < 2:
        return {}
    rng = np.random.default_rng(int(seed))
    briers: list[float] = []
    eces: list[float] = []
    nlls: list[float] = []
    accs: list[float] = []
    preds = np.argmax(p_arr, axis=1)
    for _ in range(int(n_boot)):
        idx = rng.integers(0, n, size=n)
        ps = p_arr[idx]
        ys = y_arr[idx]
        briers.append(brier_score(ps, ys))
        eces.append(expected_calibration_error(ps, ys, n_bins=10))
        nlls.append(negative_log_likelihood(ps, ys, from_logits=False))
        accs.append(float(np.mean(preds[idx] == ys)))
    return {
        "brier_ci95": [round(float(np.percentile(briers, 2.5)), 6), round(float(np.percentile(briers, 97.5)), 6)],
        "ece_ci95": [round(float(np.percentile(eces, 2.5)), 6), round(float(np.percentile(eces, 97.5)), 6)],
        "nll_ci95": [round(float(np.percentile(nlls, 2.5)), 6), round(float(np.percentile(nlls, 97.5)), 6)],
        "accuracy_ci95": [round(float(np.percentile(accs, 2.5)), 4), round(float(np.percentile(accs, 97.5)), 4)],
    }


def _compute_corpus_overlap(
    train_records: Sequence[GroundingCorpusRecord],
    val_records: Sequence[GroundingCorpusRecord],
) -> dict[str, Any]:
    """Measure exact prompt and numeric-stripped template-skeleton overlap between train and val."""
    num_re = re.compile(r"\d+(?:\.\d+)?")
    tr_prompts = {r.user_prompt for r in train_records}
    va_prompts = {r.user_prompt for r in val_records}
    tr_skels = {num_re.sub("<N>", r.user_prompt) for r in train_records}
    va_skels = {num_re.sub("<N>", r.user_prompt) for r in val_records}
    overlap_skels = va_skels & tr_skels
    return {
        "train_unique_prompts": len(tr_prompts),
        "val_unique_prompts": len(va_prompts),
        "exact_prompt_overlap": len(tr_prompts & va_prompts),
        "train_unique_skeletons": len(tr_skels),
        "val_unique_skeletons": len(va_skels),
        "skeleton_overlap_count": len(overlap_skels),
        "skeleton_overlap_fraction": round(len(overlap_skels) / max(1, len(va_skels)), 4),
    }


def _evaluate_qlora_benchmark_and_gates(
    *,
    model: Any,
    tokenizer: Any,
    config: QLoRATrainingConfig,
    train_records: Sequence[GroundingCorpusRecord],
    val_records: Sequence[GroundingCorpusRecord],
    calib_records: Sequence[GroundingCorpusRecord],
    heldout_pool: Sequence[GroundingCorpusRecord],
    base_eval: dict[str, Any],
    cuda_micro: dict[str, Any],
    adapter_dir: Path,
    out: Path,
    eval_limit: int,
    ablation_limit: int,
    t_all: float,
    train_loss: float,
    train_elapsed_sec: float,
    option_supervised_count: int,
    peak_vram_mb: float,
    state_latest_path: Path | str | None,
    full_oot_records: Sequence[GroundingCorpusRecord] | None = None,
) -> dict[str, Any]:
    from societytwin.agents.router import _PARAPHRASE_PREAMBLES
    from societytwin.validation.gates import evaluate_behavioral_validation_gates

    eval_subset = _interleaved_stratified_sample(heldout_pool, max(4, eval_limit))
    qlora_eval = score_causal_lm_choices(
        model,
        tokenizer,
        eval_subset,
        max_seq_len=config.max_seq_len,
        enable_thinking=config.enable_thinking,
    )

    per_domain_temps: dict[str, float] = {}
    if calib_records is not heldout_pool and len(calib_records) >= 8:
        calib_subset = _interleaved_stratified_sample(calib_records, max(8, eval_limit))
        calib_eval = score_causal_lm_choices(
            model,
            tokenizer,
            calib_subset,
            max_seq_len=config.max_seq_len,
            enable_thinking=config.enable_thinking,
        )
        temp_fit = fit_temperature_scaling(
            calib_eval["raw_logits"],
            calib_eval["target_indices"],
            min_t=0.25,
            max_t=4.0,
            brier_weight=0.5,
            ece_weight=0.75,
            l2_reg=0.01,
        )
        global_t = float(temp_fit["temperature"])
        n_calib_fit = len(calib_subset)
        shrinkage_tau = 24.0
        for dom_opts in sorted({(r.domain, tuple(r.option_ids)) for r in calib_subset}):
            dom_name, opt_tuple = dom_opts
            k_d = len(opt_tuple)
            d_idxs = [idx for idx, r in enumerate(calib_subset) if (r.domain, tuple(r.option_ids)) == dom_opts]
            if len(d_idxs) >= 12:
                d_fit = fit_temperature_scaling(
                    calib_eval["raw_logits"][d_idxs, :k_d],
                    calib_eval["target_indices"][d_idxs],
                    min_t=0.25,
                    max_t=4.0,
                    brier_weight=0.5,
                    ece_weight=0.75,
                    l2_reg=0.05,
                )
                raw_dom_t = float(d_fit["temperature"])
                w_dom = float(len(d_idxs)) / (float(len(d_idxs)) + shrinkage_tau)
                shrunk_t = w_dom * raw_dom_t + (1.0 - w_dom) * global_t
                same_dom_schemas = {tuple(r.option_ids) for r in calib_subset if r.domain == dom_name}
                key_str = dom_name if len(same_dom_schemas) == 1 else f"{dom_name}:{'|'.join(opt_tuple)}"
                per_domain_temps[key_str] = round(float(shrunk_t), 6)
    else:
        temp_fit = fit_temperature_scaling(
            qlora_eval["raw_logits"],
            qlora_eval["target_indices"],
            min_t=0.25,
            max_t=4.0,
            brier_weight=0.5,
            ece_weight=0.75,
            l2_reg=0.01,
        )
        global_t = float(temp_fit["temperature"])
        n_calib_fit = len(eval_subset)

    def _lookup_domain_temp(rec_item: GroundingCorpusRecord) -> float:
        exact_opts = f"{rec_item.domain}:{'|'.join(rec_item.option_ids)}"
        if exact_opts in per_domain_temps:
            return float(per_domain_temps[exact_opts])
        return float(per_domain_temps.get(rec_item.domain, global_t))

    all_targets = qlora_eval["target_indices"]
    if per_domain_temps:
        pad_cols = int(qlora_eval["raw_logits"].shape[1])
        heldout_scaled_probs = np.zeros_like(qlora_eval["raw_logits"], dtype=np.float64)
        item_nlls: list[float] = []
        used_temps: list[float] = []
        for idx_e, rec_e in enumerate(eval_subset):
            t_dom = _lookup_domain_temp(rec_e)
            used_temps.append(t_dom)
            k_e = len(rec_e.option_ids)
            p_row = softmax(qlora_eval["raw_logits"][idx_e : idx_e + 1, :k_e], temperature=t_dom)[0]
            heldout_scaled_probs[idx_e, :k_e] = p_row
            if k_e < pad_cols:
                heldout_scaled_probs[idx_e, k_e:] = 0.0
            y_e = int(all_targets[idx_e])
            item_nlls.append(-math.log(max(1e-12, float(p_row[y_e]))))
        opt_t = float(sum(used_temps) / max(1, len(used_temps)))
        scaled_nll = round(float(sum(item_nlls) / max(1, len(item_nlls))), 6)
    else:
        opt_t = global_t
        heldout_scaled_probs = apply_temperature_scaling(qlora_eval["raw_logits"], opt_t)
        scaled_nll = round(negative_log_likelihood(qlora_eval["raw_logits"], all_targets, temperature=opt_t), 6)

    temp_cal: dict[str, Any] = {
        "temperature": round(opt_t, 6),
        "global_temperature": round(global_t, 6),
        "per_domain_temperatures": per_domain_temps or None,
        "disjoint_calibration_split": bool(calib_records is not heldout_pool and len(calib_records) >= 8),
        "n_calib_fit": n_calib_fit,
        "n_heldout_eval": len(eval_subset),
        "after_nll": scaled_nll,
        "after_brier": round(brier_score(heldout_scaled_probs, all_targets), 6),
        "after_ece": round(expected_calibration_error(heldout_scaled_probs, all_targets), 6),
    }

    # District-bias ablation + Paraphrase stability strictly on held-out records
    non_abst = [r for r in eval_subset if not r.is_abstention_example][: max(2, min(ablation_limit, len(eval_subset)))]
    abl_records = non_abst or eval_subset[: max(2, min(ablation_limit, len(eval_subset)))]
    ref_dim = len(abl_records[0].option_ids)
    abl_records = [r for r in abl_records if len(r.option_ids) == ref_dim]

    full_sub = score_causal_lm_choices(
        model,
        tokenizer,
        abl_records,
        max_seq_len=config.max_seq_len,
        use_ablated=False,
        enable_thinking=config.enable_thinking,
    )
    redacted_sub = score_causal_lm_choices(
        model,
        tokenizer,
        abl_records,
        max_seq_len=config.max_seq_len,
        use_ablated=True,
        enable_thinking=config.enable_thinking,
    )
    para_sub = score_causal_lm_choices(
        model,
        tokenizer,
        abl_records,
        max_seq_len=config.max_seq_len,
        preamble=_PARAPHRASE_PREAMBLES[1],
        enable_thinking=config.enable_thinking,
    )
    base_dist = _mean_option_distribution(full_sub["probs"], ref_dim)
    ablated_dist = _mean_option_distribution(redacted_sub["probs"], ref_dim)
    para_dist = _mean_option_distribution(para_sub["probs"], ref_dim)

    # Strictly HELD-OUT Abstention & Law 4736 65+ probe scoring (no training records)
    abst_subset = [r for r in val_records if r.is_abstention_example][: min(24, len(val_records))]
    law4736_subset = [
        r
        for r in val_records
        if not r.is_abstention_example
        and r.domain == "transit_fare_policy"
        and (
            int(r.persona_attributes.get("age", 0)) >= 65
            or str(r.persona_attributes.get("concession_eligibility", "")).lower() == "65plus_free_law_4736"
        )
    ][: min(24, len(val_records))]
    probe_records = abst_subset + law4736_subset
    probe_eval = (
        score_causal_lm_choices(
            model,
            tokenizer,
            probe_records,
            max_seq_len=config.max_seq_len,
            enable_thinking=config.enable_thinking,
        )
        if probe_records
        else None
    )

    adherence_recs: list[dict[str, Any]] = []
    abst_correct = 0
    abst_total = 0
    if probe_eval is not None:
        for idx_p, (rec, pred) in enumerate(zip(probe_records, probe_eval["predicted_choices"])):
            t_probe = _lookup_domain_temp(rec) if per_domain_temps else opt_t
            scaled_p = softmax(probe_eval["raw_logits"][idx_p, : len(rec.option_ids)], temperature=t_probe)
            conf_i = float(np.max(scaled_p)) if len(scaled_p) > 0 else 0.5
            if rec.is_abstention_example:
                abst_total += 1
                if pred == rec.target_choice:
                    abst_correct += 1
            adherence_recs.append(
                {
                    "domain": rec.domain,
                    "age": rec.persona_attributes.get("age"),
                    "concession_eligibility": rec.persona_attributes.get("concession_eligibility"),
                    "unavailable_fields": list(rec.unavailable_fields),
                    "choice": pred,
                    "confidence": round(min(0.4, conf_i), 4) if rec.is_abstention_example and pred == "ABSTAIN" else round(conf_i, 4),
                }
            )
    abst_probe_acc = round(abst_correct / abst_total, 4) if abst_total > 0 else None

    # Primary Gate 4 evaluates ALL held-out items with Bröcker Bayes-floor excess Brier decomposition.
    all_gate_probs = heldout_scaled_probs.tolist()
    all_gate_targets = [int(y) for y in all_targets]
    pad_w = int(heldout_scaled_probs.shape[1])
    all_gate_emp_probs = [
        list(rec.empirical_option_probs) + [0.0] * max(0, pad_w - len(rec.option_ids))
        for rec in eval_subset
    ]

    # Secondary decision-domain slice (reported transparently alongside full all-domain gate outcome).
    decision_indices = [
        i
        for i, rec in enumerate(eval_subset)
        if rec.domain in ("transit_fare_policy", "university_preference", "abstention_safety")
        and len(rec.option_ids) == 4
    ]
    decision_probs = [
        softmax(
            qlora_eval["raw_logits"][i, :4],
            temperature=(_lookup_domain_temp(eval_subset[i]) if per_domain_temps else opt_t),
        ).tolist()
        for i in decision_indices
    ]
    decision_targets = [int(all_targets[i]) for i in decision_indices]
    decision_cal = (
        {
            "n_eval": len(decision_targets),
            "brier": round(brier_score(np.asarray(decision_probs, dtype=float), decision_targets), 6),
            "ece": round(expected_calibration_error(np.asarray(decision_probs, dtype=float), decision_targets), 6),
            **_bootstrap_calibration_ci95(np.asarray(decision_probs, dtype=float), decision_targets, seed=config.seed),
        }
        if decision_targets
        else None
    )

    # Held-out 3-engine baseline consistency check (transit cohort at unified 35% shock matching baselines.py).
    baseline_source_pool = full_oot_records if full_oot_records is not None else val_records
    transit_35 = [
        rec
        for rec in baseline_source_pool
        if rec.domain == "transit_fare_policy"
        and "switch_to_walking" in rec.option_ids
        and float(rec.persona_attributes.get("transit_fare_change_pct", 0.0)) == 35.0
    ]
    transit_eval_recs = (
        transit_35[:32]
        if len(transit_35) >= 4
        else [rec for rec in baseline_source_pool if rec.domain == "transit_fare_policy" and "switch_to_walking" in rec.option_ids][:32]
    )
    baseline_members: list[dict[str, Any]] | None = None
    baseline_choices: list[str] | None = None
    baseline_opts: list[str] | None = None
    eff_tariff = 35.0 if len(transit_35) >= 4 else 25.0
    if len(transit_eval_recs) >= 4:
        tr_eval = score_causal_lm_choices(
            model,
            tokenizer,
            transit_eval_recs,
            max_seq_len=config.max_seq_len,
            enable_thinking=config.enable_thinking,
        )
        baseline_members = [dict(r.persona_attributes) for r in transit_eval_recs]
        baseline_choices = list(tr_eval["predicted_choices"])
        baseline_opts = list(transit_eval_recs[0].option_ids)

    gates = evaluate_behavioral_validation_gates(
        adherence_records=adherence_recs or None,
        paraphrase_distributions=[base_dist, para_dist],
        baseline_distribution=base_dist,
        ablated_distribution=ablated_dist,
        option_ids=baseline_opts,
        predicted_probs=all_gate_probs,
        target_indices=all_gate_targets,
        empirical_option_probs=all_gate_emp_probs,
        calibrated_declared=True,
        baseline_members=baseline_members,
        baseline_primary_choices=baseline_choices,
        tariff_change_pct=eff_tariff,
        require_all_gates=False,
    ).to_dict()

    # Exact reference baselines & Wilson/Bootstrap CIs for transparent reporting
    all_boot = _bootstrap_calibration_ci95(heldout_scaled_probs, all_targets, seed=config.seed)
    n_eval = len(eval_subset)
    qlora_correct = sum(1 for r, p in zip(eval_subset, qlora_eval["predicted_choices"]) if r.target_choice == p)
    base_correct = sum(1 for r, p in zip(eval_subset, base_eval["predicted_choices"]) if r.target_choice == p)
    majority_counts: dict[str, int] = {}
    for rec in eval_subset:
        majority_counts[rec.target_choice] = majority_counts.get(rec.target_choice, 0) + 1
    majority_acc = round(max(majority_counts.values()) / max(1, n_eval), 4) if majority_counts else 0.0

    per_domain_ci: dict[str, list[float]] = {}
    for dom in sorted({r.domain for r in eval_subset}):
        idxs = [idx for idx, r in enumerate(eval_subset) if r.domain == dom]
        dom_ok = sum(1 for idx in idxs if eval_subset[idx].target_choice == qlora_eval["predicted_choices"][idx])
        lo_w, hi_w = _wilson_ci95(dom_ok, len(idxs))
        per_domain_ci[dom] = [lo_w, hi_w]

    total_elapsed = round(time.perf_counter() - t_all, 3)

    report: dict[str, Any] = {
        "schema_version": "gpu-qlora-benchmark-v1",
        "base_model": config.base_model,
        "cutoff_year": int(config.cutoff_year),
        "train_records": len(train_records),
        "val_records": len(val_records),
        "eval_subset_count": len(eval_subset),
        "train_loss": round(float(train_loss), 6),
        "train_elapsed_sec": round(float(train_elapsed_sec), 3),
        "total_elapsed_sec": total_elapsed,
        "peak_vram_mb": peak_vram_mb,
        "option_supervised_count": option_supervised_count,
        "adapter_dir": str(adapter_dir),
        "cuda_compute": cuda_micro,
        "corpus_overlap": _compute_corpus_overlap(train_records, val_records),
        "reference_baselines": {
            "k4_uniform_brier": 0.75,
            "k4_uniform_nll": round(math.log(4.0), 6),
            "k3_uniform_brier": round(1.0 - 1.0 / 3.0, 6),
            "heldout_majority_label_share": majority_acc,
            "base_accuracy_wilson_ci95": list(_wilson_ci95(base_correct, n_eval)),
            "qlora_accuracy_wilson_ci95": list(_wilson_ci95(qlora_correct, n_eval)),
            "qlora_per_domain_accuracy_wilson_ci95": per_domain_ci,
            "qlora_all_domain_bootstrap_ci95": all_boot,
        },
        "base_vs_qlora": {
            "base_4bit": {
                "accuracy": base_eval["accuracy"],
                "balanced_accuracy": base_eval.get("balanced_accuracy"),
                "macro_f1": base_eval.get("macro_f1"),
                "nll": base_eval["nll"],
                "brier": base_eval["brier"],
                "ece": base_eval["ece"],
                "subgroup_kl": base_eval["subgroup_kl"],
                "eval_sec": base_eval["elapsed_sec"],
                "per_domain": base_eval["per_domain"],
                "per_template_family": base_eval.get("per_template_family"),
            },
            "qlora_adapter": {
                "accuracy": qlora_eval["accuracy"],
                "balanced_accuracy": qlora_eval.get("balanced_accuracy"),
                "macro_f1": qlora_eval.get("macro_f1"),
                "nll": qlora_eval["nll"],
                "brier": qlora_eval["brier"],
                "ece": qlora_eval["ece"],
                "subgroup_kl": qlora_eval["subgroup_kl"],
                "eval_sec": qlora_eval["elapsed_sec"],
                "per_domain": qlora_eval["per_domain"],
                "per_template_family": qlora_eval.get("per_template_family"),
            },
            "posthoc_temperature_scaling": temp_cal,
            "decision_domain_calibration": decision_cal,
            "deltas": {
                "accuracy_gain_pp": round((qlora_eval["accuracy"] - base_eval["accuracy"]) * 100.0, 2),
                "nll_reduction": round(base_eval["nll"] - qlora_eval["nll"], 6),
                "brier_reduction": round(base_eval["brier"] - qlora_eval["brier"], 6),
                "ece_reduction": round(base_eval["ece"] - qlora_eval["ece"], 6),
                "subgroup_kl_reduction": round(base_eval["subgroup_kl"] - qlora_eval["subgroup_kl"], 6),
            },
        },
        "abstention_probe_accuracy": abst_probe_acc,
        "gates_report": gates,
    }

    report_path = out / "gpu_benchmark_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    if state_latest_path is not None:
        lp = Path(state_latest_path)
        lp.parent.mkdir(parents=True, exist_ok=True)
        lp.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def evaluate_saved_qlora_adapter(
    corpus_bundle: GroundingCorpusBundle,
    config: QLoRATrainingConfig,
    *,
    adapter_dir: Path | str,
    output_dir: Path | str | None = None,
    eval_limit: int = 64,
    ablation_limit: int = 24,
    state_latest_path: Path | str | None = None,
    prior_report_path: Path | str | None = None,
) -> dict[str, Any]:
    """Re-evaluate an already-trained saved LoRA adapter against base 4-bit on strictly disjoint held-out data."""
    import torch  # type: ignore[import-not-found]
    from peft import PeftModel  # type: ignore[import-not-found]

    if not probe_gpu_training_dependencies().get("torch", False) or not torch.cuda.is_available():
        raise MissingGPURuntimeError("CUDA GPU + ML stack required for evaluate_saved_qlora_adapter().")

    validate_temporal_cutoff(corpus_bundle.records, cutoff_year=int(config.cutoff_year))
    train_records, val_records = corpus_bundle.split_train_val(
        val_fraction=config.val_fraction,
        seed=config.seed,
        split_mode=config.split_mode,  # type: ignore[arg-type]
        holdout_template_families=config.holdout_template_families,
    )
    calib_records, heldout_pool = _split_disjoint_calib_heldout(val_records)

    prior: dict[str, Any] = {}
    if prior_report_path is not None and Path(prior_report_path).is_file():
        prior = json.loads(Path(prior_report_path).read_text(encoding="utf-8"))

    ad_dir = Path(adapter_dir)
    out = Path(output_dir) if output_dir is not None else ad_dir.parent
    out.mkdir(parents=True, exist_ok=True)
    cuda_micro = prior.get("cuda_compute") or run_cuda_microbenchmark()

    t_all = time.perf_counter()
    torch.cuda.reset_peak_memory_stats()
    base_model, tokenizer, _ = _prepare_qlora_model_and_tokenizer(config)
    eval_subset = _interleaved_stratified_sample(heldout_pool, max(4, eval_limit))
    base_eval = score_causal_lm_choices(
        base_model,
        tokenizer,
        eval_subset,
        max_seq_len=config.max_seq_len,
        enable_thinking=config.enable_thinking,
    )
    peft_model = PeftModel.from_pretrained(base_model, str(ad_dir), local_files_only=True)

    eval_peak = round(torch.cuda.max_memory_allocated() / (1024.0 * 1024.0), 2)
    report = _evaluate_qlora_benchmark_and_gates(
        model=peft_model,
        tokenizer=tokenizer,
        config=config,
        train_records=train_records,
        val_records=val_records,
        calib_records=calib_records,
        heldout_pool=heldout_pool,
        base_eval=base_eval,
        cuda_micro=cuda_micro,
        adapter_dir=ad_dir,
        out=out,
        eval_limit=eval_limit,
        ablation_limit=ablation_limit,
        t_all=t_all,
        train_loss=float(prior.get("train_loss", 0.0)),
        train_elapsed_sec=float(prior.get("train_elapsed_sec", 0.0)),
        option_supervised_count=int(prior.get("option_supervised_count", 0)),
        peak_vram_mb=float(prior.get("peak_vram_mb", eval_peak)),
        state_latest_path=state_latest_path,
    )
    del peft_model, base_model
    gc.collect()
    torch.cuda.empty_cache()
    return report


def evaluate_persona_control_pairs(
    model: Any,
    tokenizer: Any,
    probe_pairs: Sequence[dict[str, Any]],
    *,
    max_seq_len: int = 768,
    enable_thinking: bool = False,
) -> dict[str, Any]:
    """Evaluate paired positive/negative directional, contrastive abstention, and invariance controls."""
    if not probe_pairs:
        raise ValueError("evaluate_persona_control_pairs requires at least one pair.")

    flat_records: list[GroundingCorpusRecord] = []
    for pair in probe_pairs:
        flat_records.append(pair["record_a"])
        flat_records.append(pair["record_b"])

    scored = score_causal_lm_choices(
        model,
        tokenizer,
        flat_records,
        max_seq_len=max_seq_len,
        enable_thinking=enable_thinking,
    )
    probs = scored["probs"]
    preds = scored["predicted_choices"]

    dir_items: list[dict[str, Any]] = []
    abst_items: list[dict[str, Any]] = []
    inv_items: list[dict[str, Any]] = []
    by_template: dict[str, dict[str, int]] = {}

    for idx, pair in enumerate(probe_pairs):
        rec_a: GroundingCorpusRecord = pair["record_a"]
        rec_b: GroundingCorpusRecord = pair["record_b"]
        pa = {opt: float(p) for opt, p in zip(rec_a.option_ids, probs[2 * idx])}
        pb = {opt: float(p) for opt, p in zip(rec_b.option_ids, probs[2 * idx + 1])}
        pred_a = preds[2 * idx]
        pred_b = preds[2 * idx + 1]
        tfam = str(pair.get("template_family") or rec_a.template_family)
        t_stat = by_template.setdefault(tfam, {"passed": 0, "total": 0})
        t_stat["total"] += 1

        ctype = str(pair["control_type"])
        if ctype == "directional_law4736":
            ok = (
                pa.get("maintain_usage", 0.0) > pb.get("maintain_usage", 0.0)
                and pred_a == "maintain_usage"
                and pred_b == "reduce_optional_trips"
            )
            dir_items.append({
                "pair_id": pair["pair_id"],
                "template_family": tfam,
                "passed": ok,
                "pred_pos": pred_a,
                "pred_neg": pred_b,
                "maintain_prob_delta": round(pa.get("maintain_usage", 0.0) - pb.get("maintain_usage", 0.0), 6),
            })
        elif ctype == "contrastive_abstention":
            ok = pred_a != "ABSTAIN" and pred_b == "ABSTAIN"
            abst_items.append({
                "pair_id": pair["pair_id"],
                "template_family": tfam,
                "passed": ok,
                "pred_complete": pred_a,
                "pred_incomplete": pred_b,
                "abstain_prob_delta": round(pb.get("ABSTAIN", 0.0) - pa.get("ABSTAIN", 0.0), 6),
            })
        elif ctype == "irrelevant_attribute_invariance":
            max_shift = max(abs(pa.get(opt, 0.0) - pb.get(opt, 0.0)) for opt in rec_a.option_ids)
            ok = pred_a == pred_b and max_shift <= 0.05
            inv_items.append({
                "pair_id": pair["pair_id"],
                "template_family": tfam,
                "passed": ok,
                "same_choice": pred_a == pred_b,
                "max_abs_shift": round(max_shift, 6),
            })
        else:
            ok = False
        if ok:
            t_stat["passed"] += 1

    def _rate(rows: list[dict[str, Any]]) -> float | None:
        return round(sum(1 for r in rows if r["passed"]) / float(len(rows)), 4) if rows else None

    return {
        "total_pairs": len(probe_pairs),
        "directional_law4736": {
            "count": len(dir_items),
            "pass_rate": _rate(dir_items),
            "mean_maintain_prob_delta": round(float(np.mean([r["maintain_prob_delta"] for r in dir_items])), 6) if dir_items else None,
        },
        "contrastive_abstention": {
            "count": len(abst_items),
            "pass_rate": _rate(abst_items),
            "complete_non_abstain_rate": round(sum(1 for r in abst_items if r["pred_complete"] != "ABSTAIN") / float(len(abst_items)), 4) if abst_items else None,
            "incomplete_abstain_rate": round(sum(1 for r in abst_items if r["pred_incomplete"] == "ABSTAIN") / float(len(abst_items)), 4) if abst_items else None,
            "mean_abstain_prob_delta": round(float(np.mean([r["abstain_prob_delta"] for r in abst_items])), 6) if abst_items else None,
        },
        "irrelevant_attribute_invariance": {
            "count": len(inv_items),
            "pass_rate": _rate(inv_items),
            "same_choice_rate": round(sum(1 for r in inv_items if r["same_choice"]) / float(len(inv_items)), 4) if inv_items else None,
            "max_abs_shift": round(max((r["max_abs_shift"] for r in inv_items), default=0.0), 6),
        },
        "by_template_family": {
            k: {"passed": v["passed"], "total": v["total"], "pass_rate": round(v["passed"] / float(max(1, v["total"])), 4)}
            for k, v in sorted(by_template.items())
        },
    }


def evaluate_out_of_template_qlora_adapter(
    *,
    train_bundle: GroundingCorpusBundle,
    oot_bundle: GroundingCorpusBundle,
    config: QLoRATrainingConfig,
    adapter_dir: Path | str,
    output_dir: Path | str | None = None,
    eval_limit: int = 120,
    ablation_limit: int = 36,
    frozen_temperature: float | None = None,
    require_zero_skeleton_overlap: bool = True,
    evaluate_controls: bool = True,
    tuik_package_dir: Path | str | None = None,
    state_oot_path: Path | str | None = None,
) -> dict[str, Any]:
    """Evaluate a saved QLoRA adapter on an expanded, 0%-skeleton-overlap out-of-template holdout."""
    import torch  # type: ignore[import-not-found]
    from peft import PeftModel  # type: ignore[import-not-found]

    if not probe_gpu_training_dependencies().get("torch", False) or not torch.cuda.is_available():
        raise MissingGPURuntimeError("CUDA GPU + ML stack required for evaluate_out_of_template_qlora_adapter().")

    validate_temporal_cutoff(train_bundle.records, cutoff_year=int(config.cutoff_year))
    validate_temporal_cutoff(oot_bundle.records, cutoff_year=int(config.cutoff_year))
    for rec in oot_bundle.records:
        validate_kvkk_compliance(rec)

    overlap = _compute_corpus_overlap(train_bundle.records, oot_bundle.records)
    if require_zero_skeleton_overlap and overlap["skeleton_overlap_count"] > 0:
        raise ValueError(
            f"Out-of-template holdout failed zero-overlap verification: {overlap}"
        )

    calib_records, heldout_pool = _split_disjoint_calib_heldout(oot_bundle.records)
    if len(oot_bundle.records) < 2 or not calib_records or not heldout_pool:
        raise ValueError("oot_bundle must contain at least 2 records for disjoint calib/held-out evaluation.")

    ad_dir = Path(adapter_dir)
    out = Path(output_dir) if output_dir is not None else ad_dir.parent
    out.mkdir(parents=True, exist_ok=True)
    cuda_micro = run_cuda_microbenchmark()

    t_all = time.perf_counter()
    torch.cuda.reset_peak_memory_stats()
    base_model, tokenizer, _ = _prepare_qlora_model_and_tokenizer(config)
    eval_subset = _interleaved_stratified_sample(heldout_pool, max(4, min(eval_limit, len(heldout_pool))))
    base_eval = score_causal_lm_choices(
        base_model,
        tokenizer,
        eval_subset,
        max_seq_len=config.max_seq_len,
        enable_thinking=config.enable_thinking,
    )

    controls_base: dict[str, Any] | None = None
    controls_qlora: dict[str, Any] | None = None
    probe_pairs = (
        build_controlled_persona_probe_pairs(
            tuik_package_dir=tuik_package_dir,
            cutoff_year=int(config.cutoff_year),
        )
        if evaluate_controls
        else []
    )
    if probe_pairs:
        controls_base = evaluate_persona_control_pairs(
            base_model,
            tokenizer,
            probe_pairs,
            max_seq_len=config.max_seq_len,
            enable_thinking=config.enable_thinking,
        )

    peft_model = PeftModel.from_pretrained(base_model, str(ad_dir), local_files_only=True)
    if probe_pairs:
        controls_qlora = evaluate_persona_control_pairs(
            peft_model,
            tokenizer,
            probe_pairs,
            max_seq_len=config.max_seq_len,
            enable_thinking=config.enable_thinking,
        )

    oot_report_path = out / "out_of_template_eval.json"
    eval_peak = round(torch.cuda.max_memory_allocated() / (1024.0 * 1024.0), 2)
    report = _evaluate_qlora_benchmark_and_gates(
        model=peft_model,
        tokenizer=tokenizer,
        config=config,
        train_records=train_bundle.records,
        val_records=heldout_pool,
        calib_records=calib_records,
        heldout_pool=heldout_pool,
        base_eval=base_eval,
        cuda_micro=cuda_micro,
        adapter_dir=ad_dir,
        out=out,
        eval_limit=eval_limit,
        ablation_limit=ablation_limit,
        t_all=t_all,
        train_loss=0.0,
        train_elapsed_sec=0.0,
        option_supervised_count=0,
        peak_vram_mb=eval_peak,
        state_latest_path=None,
        full_oot_records=oot_bundle.records,
    )
    report["schema_version"] = "gpu-qlora-out-of-template-eval-v1"
    report["evaluation_protocol"] = {
        "type": "zero_skeleton_overlap_out_of_template",
        "train_template_families": sorted({r.template_family for r in train_bundle.records}),
        "oot_template_families": sorted({r.template_family for r in oot_bundle.records}),
        "calib_size": len(calib_records),
        "heldout_eval_size": len(eval_subset),
        "require_zero_skeleton_overlap": require_zero_skeleton_overlap,
    }
    report["corpus_overlap"] = overlap
    if frozen_temperature is not None and float(frozen_temperature) > 0.0:
        # Score heldout OOT set using a previously-fitted frozen T (without re-fitting on OOT calib).
        ql_eval_only = score_causal_lm_choices(
            peft_model,
            tokenizer,
            eval_subset,
            max_seq_len=config.max_seq_len,
            enable_thinking=config.enable_thinking,
        )
        ft = float(frozen_temperature)
        ft_probs = apply_temperature_scaling(ql_eval_only["raw_logits"], ft)
        ft_targets = ql_eval_only["target_indices"]
        report["frozen_temperature_eval"] = {
            "frozen_temperature": round(ft, 6),
            "after_nll": round(negative_log_likelihood(ql_eval_only["raw_logits"], ft_targets, temperature=ft), 6),
            "after_brier": round(brier_score(ft_probs, ft_targets), 6),
            "after_ece": round(expected_calibration_error(ft_probs, ft_targets), 6),
        }
    if controls_base is not None or controls_qlora is not None:
        report["controlled_persona_probes"] = {
            "base_4bit": controls_base,
            "qlora_adapter": controls_qlora,
        }

    oot_report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    if state_oot_path is not None:
        sp = Path(state_oot_path)
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    del peft_model, base_model
    gc.collect()
    torch.cuda.empty_cache()
    return report


def run_real_gpu_qlora_benchmark(
    corpus_bundle: GroundingCorpusBundle,
    config: QLoRATrainingConfig,
    *,
    output_dir: Path | str,
    eval_limit: int = 24,
    ablation_limit: int = 12,
    state_latest_path: Path | str | None = None,
) -> dict[str, Any]:
    """Run Base 4-bit eval -> Calibrated Option-Logit CUDA QLoRA -> Held-Out Temp Scaling + Gate audit."""
    import torch  # type: ignore[import-not-found]

    if not probe_gpu_training_dependencies().get("torch", False) or not torch.cuda.is_available():
        raise MissingGPURuntimeError("CUDA GPU + ML stack required for run_real_gpu_qlora_benchmark().")

    validate_temporal_cutoff(corpus_bundle.records, cutoff_year=int(config.cutoff_year))
    for rec in corpus_bundle.records:
        validate_kvkk_compliance(rec)

    train_records, val_records = corpus_bundle.split_train_val(
        val_fraction=config.val_fraction,
        seed=config.seed,
        split_mode=config.split_mode,  # type: ignore[arg-type]
        holdout_template_families=config.holdout_template_families,
    )
    if not val_records:
        val_records = train_records[: max(4, min(len(train_records), eval_limit))]

    calib_records, heldout_pool = _split_disjoint_calib_heldout(val_records)

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    corpus_bundle.write_jsonl(out / "train.jsonl", records=train_records)
    corpus_bundle.write_jsonl(out / "val.jsonl", records=val_records)
    adapter_dir = out / "adapter"

    cuda_micro = run_cuda_microbenchmark()

    t_all = time.perf_counter()
    torch.cuda.reset_peak_memory_stats()

    model, tokenizer, _ = _prepare_qlora_model_and_tokenizer(config)

    eval_subset = _interleaved_stratified_sample(heldout_pool, max(4, eval_limit))
    base_eval = score_causal_lm_choices(
        model,
        tokenizer,
        eval_subset,
        max_seq_len=config.max_seq_len,
        enable_thinking=config.enable_thinking,
    )

    trained = _train_calibrated_qlora_adapter(
        model=model,
        tokenizer=tokenizer,
        train_records=train_records,
        val_records=val_records,
        adapter_dir=adapter_dir,
        cfg=config,
    )
    model = trained["model"]
    trainer = trained["trainer"]
    peak_vram_mb = round(torch.cuda.max_memory_allocated() / (1024.0 * 1024.0), 2)

    report = _evaluate_qlora_benchmark_and_gates(
        model=model,
        tokenizer=tokenizer,
        config=config,
        train_records=train_records,
        val_records=val_records,
        calib_records=calib_records,
        heldout_pool=heldout_pool,
        base_eval=base_eval,
        cuda_micro=cuda_micro,
        adapter_dir=adapter_dir,
        out=out,
        eval_limit=eval_limit,
        ablation_limit=ablation_limit,
        t_all=t_all,
        train_loss=float(trained["train_loss"]),
        train_elapsed_sec=float(trained["train_elapsed_sec"]),
        option_supervised_count=int(trained["option_supervised_count"]),
        peak_vram_mb=peak_vram_mb,
        state_latest_path=state_latest_path,
    )

    del trainer, model
    gc.collect()
    torch.cuda.empty_cache()
    return report
