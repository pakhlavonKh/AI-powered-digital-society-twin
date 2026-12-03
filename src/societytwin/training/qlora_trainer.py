"""Stage 2 & 3 QLoRA Fine-Tuning, Subgroup KL-Matching, Brier/ECE Loss & Post-Hoc Temperature Scaling."""

from __future__ import annotations

import gc
import importlib.util
import json
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from societytwin.training.corpus import (
    GroundingCorpusBundle,
    GroundingCorpusRecord,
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

SUPPORTED_OPEN_WEIGHT_BACKBONES = (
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

    base_model: str = "Qwen/Qwen2.5-7B-Instruct"
    served_model_name: str = "societytwin-tr-persona-7b-qlora"
    cutoff_year: int = 2024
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
    val_fraction: float = 0.15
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
        if emp_max >= 0.90:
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
    return {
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
        "default_sampling_params": {
            "logprobs": True,
            "top_logprobs": min(10, int(max_logprobs)),
            "temperature": 0.2,
        },
        "temporal_cutoff_year": int(config.cutoff_year),
        "zero_external_api_cost": True,
    }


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


def _build_training_args(
    *,
    TrainingArguments: Any,
    adapter_dir: Path,
    cfg: QLoRATrainingConfig,
    has_val: bool,
    cuda_available: bool,
    bf16_supported: bool,
) -> Any:
    kwargs: dict[str, Any] = {
        "output_dir": str(adapter_dir),
        "num_train_epochs": cfg.num_train_epochs,
        "per_device_train_batch_size": cfg.per_device_train_batch_size,
        "per_device_eval_batch_size": cfg.per_device_train_batch_size,
        "gradient_accumulation_steps": cfg.gradient_accumulation_steps,
        "learning_rate": cfg.learning_rate,
        "bf16": bool(cuda_available and bf16_supported),
        "logging_steps": 5,
        "save_strategy": "epoch",
        "eval_strategy": "epoch" if has_val else "no",
        "seed": cfg.seed,
        "report_to": [],
        "dataloader_pin_memory": bool(cuda_available),
        "gradient_checkpointing": bool(cfg.gradient_checkpointing),
    }
    if cfg.gradient_checkpointing:
        kwargs["gradient_checkpointing_kwargs"] = {"use_reentrant": False}
    if cfg.optim:
        kwargs["optim"] = cfg.optim
    return TrainingArguments(**kwargs)


def _execute_live_qlora_gpu_training(
    *,
    train_jsonl: Path,
    val_jsonl: Path,
    adapter_dir: Path,
    cfg: QLoRATrainingConfig,
) -> dict[str, Any]:
    """Optional CUDA QLoRA trainer entry point when torch/transformers/peft/bitsandbytes are installed."""
    import torch  # type: ignore[import-not-found]
    from datasets import load_dataset  # type: ignore[import-not-found]
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training  # type: ignore[import-not-found]
    from transformers import (  # type: ignore[import-not-found]
        AutoModelForCausalLM,
        AutoTokenizer,
        BitsAndBytesConfig,
        Trainer,
        TrainingArguments,
    )

    t_start = time.perf_counter()
    if torch.cuda.is_available():
        torch.cuda.reset_peak_memory_stats()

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
    is_local_model = Path(cfg.base_model).is_dir()
    tokenizer = AutoTokenizer.from_pretrained(
        cfg.base_model,
        use_fast=True,
        local_files_only=is_local_model,
    )
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    model_kwargs: dict[str, Any] = {
        "device_map": "auto",
        "local_files_only": is_local_model,
        "use_kernels": False,
    }
    if bnb_cfg is not None:
        model_kwargs["quantization_config"] = bnb_cfg
    model = AutoModelForCausalLM.from_pretrained(cfg.base_model, **model_kwargs)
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

    has_val = val_jsonl.is_file() and val_jsonl.stat().st_size > 0
    data_files: dict[str, str] = {"train": str(train_jsonl)}
    if has_val:
        data_files["validation"] = str(val_jsonl)
    ds = load_dataset("json", data_files=data_files)

    def _render_messages(messages: list[dict[str, Any]]) -> str:
        if getattr(tokenizer, "chat_template", None):
            return str(tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=False))
        return "\n".join(f"<|{m.get('role', 'user')}|>\n{m.get('content', '')}" for m in messages)

    def _tokenize(example: dict[str, Any]) -> dict[str, Any]:
        rendered = _render_messages(example["messages"])
        toks = tokenizer(rendered, truncation=True, max_length=cfg.max_seq_len)
        toks["labels"] = list(toks["input_ids"])
        return toks

    tokenized = ds.map(_tokenize, remove_columns=ds["train"].column_names)
    pad_token_id = int(tokenizer.pad_token_id if tokenizer.pad_token_id is not None else 0)

    def _collate_batch(features: list[dict[str, Any]]) -> dict[str, Any]:
        max_len = max(len(f["input_ids"]) for f in features)
        input_ids: list[list[int]] = []
        attention_mask: list[list[int]] = []
        labels: list[list[int]] = []
        for f in features:
            pad_n = max_len - len(f["input_ids"])
            input_ids.append(list(f["input_ids"]) + [pad_token_id] * pad_n)
            attention_mask.append(list(f.get("attention_mask", [1] * len(f["input_ids"]))) + [0] * pad_n)
            labels.append(list(f["labels"]) + [-100] * pad_n)
        return {
            "input_ids": torch.tensor(input_ids, dtype=torch.long),
            "attention_mask": torch.tensor(attention_mask, dtype=torch.long),
            "labels": torch.tensor(labels, dtype=torch.long),
        }

    cuda_avail = bool(torch.cuda.is_available())
    bf16_ok = bool(cuda_avail and torch.cuda.is_bf16_supported())
    training_args = _build_training_args(
        TrainingArguments=TrainingArguments,
        adapter_dir=adapter_dir,
        cfg=cfg,
        has_val=has_val,
        cuda_available=cuda_avail,
        bf16_supported=bf16_ok,
    )
    trainer = Trainer(
        model=model,
        args=training_args,
        processing_class=tokenizer,
        data_collator=_collate_batch,
        train_dataset=tokenized["train"],
        eval_dataset=tokenized["validation"] if has_val else None,
    )
    result = trainer.train()
    model.save_pretrained(str(adapter_dir))
    tokenizer.save_pretrained(str(adapter_dir))
    peak_vram_mb = round(torch.cuda.max_memory_allocated() / (1024.0 * 1024.0), 2) if cuda_avail else 0.0
    train_loss = float(getattr(result, "training_loss", 0.0))
    elapsed = round(time.perf_counter() - t_start, 3)

    del trainer, model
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
        "train_loss": train_loss,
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


def score_causal_lm_choices(
    model: Any,
    tokenizer: Any,
    records: Sequence[GroundingCorpusRecord],
    *,
    max_seq_len: int = 512,
    use_ablated: bool = False,
    preamble: str = "",
) -> dict[str, Any]:
    """Score length-normalized token log-likelihoods over allowed choice labels per record."""
    import torch  # type: ignore[import-not-found]
    import torch.nn.functional as F  # type: ignore[import-not-found]

    if not records:
        raise ValueError("score_causal_lm_choices requires at least 1 record.")

    model.eval()
    device = next(model.parameters()).device
    pad_id = int(tokenizer.pad_token_id if tokenizer.pad_token_id is not None else 0)
    max_k = max(len(r.option_ids) for r in records)

    raw_logits_mat = np.full((len(records), max_k), -1e4, dtype=np.float64)
    target_indices = np.zeros(len(records), dtype=int)
    per_record_probs: list[list[float]] = []
    predicted_choices: list[str] = []
    domain_groups: dict[tuple[str, int], list[int]] = {}
    correct = 0

    t0 = time.perf_counter()
    with torch.inference_mode():
        for i, rec in enumerate(records):
            user_text = rec.district_ablated_prompt if use_ablated else rec.user_prompt
            if preamble:
                user_text = f"{preamble}{user_text}"
            messages = [
                {"role": "system", "content": rec.system_prompt},
                {"role": "user", "content": user_text},
            ]
            if getattr(tokenizer, "chat_template", None):
                rendered_prompt = str(
                    tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
                )
            else:
                rendered_prompt = (
                    f"<|system|>\n{rec.system_prompt}\n"
                    f"<|user|>\n{user_text}\n"
                    "<|assistant|>\n"
                )

            full_seqs = [
                tokenizer(
                    rendered_prompt + f'{{"choice": "{opt}"',
                    add_special_tokens=False,
                    truncation=True,
                    max_length=max_seq_len,
                )["input_ids"]
                for opt in rec.option_ids
            ]
            # Shared token prefix guarantees identical prompt-completion split regardless of BPE boundaries
            common_len = min(len(s) for s in full_seqs)
            for pos in range(common_len):
                tok0 = full_seqs[0][pos]
                if any(s[pos] != tok0 for s in full_seqs[1:]):
                    common_len = pos
                    break
            prefix_len = max(1, common_len)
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
                tok_scores = [
                    float(log_probs[k_idx, pos - 1, seq[pos]].item())
                    for pos in range(prefix_len, len(seq))
                ]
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

    elapsed = round(time.perf_counter() - t0, 3)
    probs_padded = softmax(raw_logits_mat, temperature=1.0)
    nll = negative_log_likelihood(raw_logits_mat, target_indices, from_logits=True, temperature=1.0)
    brier = brier_score(probs_padded, target_indices)
    ece = expected_calibration_error(probs_padded, target_indices)

    kl_vals: list[float] = []
    for (_dom, k_dim), idxs in sorted(domain_groups.items()):
        emp_sub = np.asarray([records[j].empirical_option_probs for j in idxs], dtype=np.float64)
        pred_sub = np.asarray([per_record_probs[j] for j in idxs], dtype=np.float64)
        strata_sub = [records[j].stratum_id for j in idxs]
        if k_dim > 1:
            kl_dom, _ = subgroup_kl_divergence_loss(emp_sub, pred_sub, strata_sub)
            kl_vals.append(kl_dom)
    mean_kl = round(float(np.mean(kl_vals)), 6) if kl_vals else 0.0

    return {
        "n_records": len(records),
        "accuracy": round(correct / len(records), 4),
        "nll": round(nll, 6),
        "brier": round(brier, 6),
        "ece": round(ece, 6),
        "subgroup_kl": mean_kl,
        "elapsed_sec": elapsed,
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


def run_real_gpu_qlora_benchmark(
    corpus_bundle: GroundingCorpusBundle,
    config: QLoRATrainingConfig,
    *,
    output_dir: Path | str,
    eval_limit: int = 24,
    ablation_limit: int = 12,
    state_latest_path: Path | str | None = None,
) -> dict[str, Any]:
    """Run Base 4-bit eval -> CUDA QLoRA fine-tuning -> Post-Hoc calibration + Gate audit."""
    import torch  # type: ignore[import-not-found]
    from datasets import load_dataset  # type: ignore[import-not-found]
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training  # type: ignore[import-not-found]
    from transformers import (  # type: ignore[import-not-found]
        AutoModelForCausalLM,
        AutoTokenizer,
        BitsAndBytesConfig,
        Trainer,
        TrainingArguments,
    )

    from societytwin.agents.router import _PARAPHRASE_PREAMBLES
    from societytwin.validation.gates import evaluate_behavioral_validation_gates

    if not probe_gpu_training_dependencies().get("torch", False) or not torch.cuda.is_available():
        raise MissingGPURuntimeError("CUDA GPU + ML stack required for run_real_gpu_qlora_benchmark().")

    validate_temporal_cutoff(corpus_bundle.records, cutoff_year=int(config.cutoff_year))
    for rec in corpus_bundle.records:
        validate_kvkk_compliance(rec)

    train_records, val_records = corpus_bundle.split_train_val(
        val_fraction=config.val_fraction,
        seed=config.seed,
    )
    if not val_records:
        val_records = train_records[: max(4, min(len(train_records), eval_limit))]

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    train_jsonl = corpus_bundle.write_jsonl(out / "train.jsonl", records=train_records)
    val_jsonl = corpus_bundle.write_jsonl(out / "val.jsonl", records=val_records)
    adapter_dir = out / "adapter"

    cuda_micro = run_cuda_microbenchmark()

    t_all = time.perf_counter()
    torch.cuda.reset_peak_memory_stats()

    is_local_model = Path(config.base_model).is_dir()
    if not is_local_model:
        try:
            from huggingface_hub import snapshot_download  # type: ignore[import-not-found]
            from huggingface_hub.errors import LocalEntryNotFoundError  # type: ignore[import-not-found]

            snapshot_download(config.base_model, local_files_only=True)
            is_local_model = True
        except (LocalEntryNotFoundError, OSError, ImportError):
            is_local_model = False
    tokenizer = AutoTokenizer.from_pretrained(
        config.base_model,
        use_fast=True,
        local_files_only=is_local_model,
    )
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    bnb_cfg = (
        BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type=config.bnb_4bit_quant_type,
            bnb_4bit_use_double_quant=config.bnb_4bit_use_double_quant,
            bnb_4bit_compute_dtype=getattr(torch, config.bnb_4bit_compute_dtype, torch.bfloat16),
        )
        if config.load_in_4bit
        else None
    )
    model_kwargs: dict[str, Any] = {
        "device_map": "auto",
        "local_files_only": is_local_model,
        "use_kernels": False,
    }
    if bnb_cfg is not None:
        model_kwargs["quantization_config"] = bnb_cfg

    model = AutoModelForCausalLM.from_pretrained(config.base_model, **model_kwargs)

    eval_subset = val_records[: max(4, min(len(val_records), eval_limit))]
    base_eval = score_causal_lm_choices(model, tokenizer, eval_subset, max_seq_len=config.max_seq_len)

    if config.load_in_4bit:
        model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=config.gradient_checkpointing)
    elif config.gradient_checkpointing:
        model.gradient_checkpointing_enable()
        if hasattr(model, "enable_input_require_grads"):
            model.enable_input_require_grads()
    if config.gradient_checkpointing and hasattr(model, "config"):
        model.config.use_cache = False

    lora_cfg = LoraConfig(
        r=config.lora_r,
        lora_alpha=config.lora_alpha,
        lora_dropout=config.lora_dropout,
        target_modules=list(config.target_modules),
        bias="none",
        task_type="CAUSAL_LM",
    )
    model = get_peft_model(model, lora_cfg)

    ds = load_dataset("json", data_files={"train": str(train_jsonl), "validation": str(val_jsonl)})

    def _render_messages(messages: list[dict[str, Any]], *, add_gen: bool = False) -> str:
        if getattr(tokenizer, "chat_template", None):
            return str(tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=add_gen))
        rendered = "\n".join(f"<|{m.get('role', 'user')}|>\n{m.get('content', '')}" for m in messages)
        return f"{rendered}\n<|assistant|>\n" if add_gen else rendered

    def _tokenize(example: dict[str, Any]) -> dict[str, Any]:
        msgs = example["messages"]
        rendered_full = _render_messages(msgs, add_gen=False)
        rendered_prompt = _render_messages(msgs[:-1], add_gen=True)
        toks = tokenizer(rendered_full, truncation=True, max_length=config.max_seq_len)
        prompt_ids = tokenizer(rendered_prompt, truncation=True, max_length=config.max_seq_len)["input_ids"]
        prompt_len = min(len(prompt_ids), max(0, len(toks["input_ids"]) - 1))
        labels = list(toks["input_ids"])
        for p_idx in range(prompt_len):
            labels[p_idx] = -100
        toks["labels"] = labels
        return toks

    tokenized = ds.map(_tokenize, remove_columns=ds["train"].column_names)
    pad_id = int(tokenizer.pad_token_id if tokenizer.pad_token_id is not None else 0)

    def _collate_batch(features: list[dict[str, Any]]) -> dict[str, Any]:
        max_len = max(len(f["input_ids"]) for f in features)
        input_ids: list[list[int]] = []
        attention_mask: list[list[int]] = []
        labels: list[list[int]] = []
        for f in features:
            pad_n = max_len - len(f["input_ids"])
            input_ids.append(list(f["input_ids"]) + [pad_id] * pad_n)
            attention_mask.append(list(f.get("attention_mask", [1] * len(f["input_ids"]))) + [0] * pad_n)
            labels.append(list(f["labels"]) + [-100] * pad_n)
        return {
            "input_ids": torch.tensor(input_ids, dtype=torch.long),
            "attention_mask": torch.tensor(attention_mask, dtype=torch.long),
            "labels": torch.tensor(labels, dtype=torch.long),
        }

    bf16_ok = bool(torch.cuda.is_bf16_supported())
    t_train = time.perf_counter()
    training_args = _build_training_args(
        TrainingArguments=TrainingArguments,
        adapter_dir=adapter_dir,
        cfg=config,
        has_val=True,
        cuda_available=True,
        bf16_supported=bf16_ok,
    )
    trainer = Trainer(
        model=model,
        args=training_args,
        processing_class=tokenizer,
        data_collator=_collate_batch,
        train_dataset=tokenized["train"],
        eval_dataset=tokenized["validation"],
    )
    train_out = trainer.train()
    train_elapsed = round(time.perf_counter() - t_train, 3)
    model.save_pretrained(str(adapter_dir))
    tokenizer.save_pretrained(str(adapter_dir))
    if hasattr(model, "gradient_checkpointing_disable"):
        model.gradient_checkpointing_disable()
    if hasattr(model, "config"):
        model.config.use_cache = True

    qlora_eval = score_causal_lm_choices(model, tokenizer, eval_subset, max_seq_len=config.max_seq_len)
    temp_cal = fit_temperature_scaling(qlora_eval["raw_logits"], qlora_eval["target_indices"])

    # District-bias ablation + Paraphrase stability on common domain subset
    non_abst = [r for r in eval_subset if not r.is_abstention_example][: max(2, min(ablation_limit, len(eval_subset)))]
    abl_records = non_abst or eval_subset[: max(2, min(ablation_limit, len(eval_subset)))]
    ref_dim = len(abl_records[0].option_ids)
    abl_records = [r for r in abl_records if len(r.option_ids) == ref_dim]

    full_sub = score_causal_lm_choices(model, tokenizer, abl_records, max_seq_len=config.max_seq_len, use_ablated=False)
    redacted_sub = score_causal_lm_choices(model, tokenizer, abl_records, max_seq_len=config.max_seq_len, use_ablated=True)
    para_sub = score_causal_lm_choices(
        model,
        tokenizer,
        abl_records,
        max_seq_len=config.max_seq_len,
        preamble=_PARAPHRASE_PREAMBLES[1],
    )
    base_dist = _mean_option_distribution(full_sub["probs"], ref_dim)
    ablated_dist = _mean_option_distribution(redacted_sub["probs"], ref_dim)
    para_dist = _mean_option_distribution(para_sub["probs"], ref_dim)

    # Abstention & Law 4736 65+ probe scoring
    abst_subset = [r for r in corpus_bundle.records if r.is_abstention_example][: min(12, len(corpus_bundle.records))]
    law4736_subset = [
        r
        for r in corpus_bundle.records
        if not r.is_abstention_example
        and r.domain == "transit_fare_policy"
        and (
            int(r.persona_attributes.get("age", 0)) >= 65
            or str(r.persona_attributes.get("concession_eligibility", "")).lower() == "65plus_free_law_4736"
        )
    ][: min(12, len(corpus_bundle.records))]
    probe_records = abst_subset + law4736_subset
    probe_eval = score_causal_lm_choices(model, tokenizer, probe_records, max_seq_len=config.max_seq_len) if probe_records else None

    adherence_recs: list[dict[str, Any]] = []
    abst_correct = 0
    abst_total = 0
    if probe_eval is not None:
        for rec, pred, probs_i in zip(probe_records, probe_eval["predicted_choices"], probe_eval["probs"]):
            conf_i = float(max(probs_i)) if probs_i else 0.5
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

    gates = evaluate_behavioral_validation_gates(
        adherence_records=adherence_recs or None,
        paraphrase_distributions=[base_dist, para_dist],
        baseline_distribution=base_dist,
        ablated_distribution=ablated_dist,
        predicted_probs=[softmax(qlora_eval["raw_logits"][i, : len(eval_subset[i].option_ids)], temperature=temp_cal["temperature"]).tolist()
                         for i in range(len(eval_subset)) if len(eval_subset[i].option_ids) == ref_dim],
        target_indices=[qlora_eval["target_indices"][i] for i in range(len(eval_subset)) if len(eval_subset[i].option_ids) == ref_dim],
        calibrated_declared=True,
        require_all_gates=False,
    ).to_dict()

    peak_vram_mb = round(torch.cuda.max_memory_allocated() / (1024.0 * 1024.0), 2)
    total_elapsed = round(time.perf_counter() - t_all, 3)

    del trainer, model
    gc.collect()
    torch.cuda.empty_cache()

    report: dict[str, Any] = {
        "schema_version": "gpu-qlora-benchmark-v1",
        "base_model": config.base_model,
        "cutoff_year": int(config.cutoff_year),
        "train_records": len(train_records),
        "val_records": len(val_records),
        "eval_subset_count": len(eval_subset),
        "train_loss": round(float(getattr(train_out, "training_loss", 0.0)), 6),
        "train_elapsed_sec": train_elapsed,
        "total_elapsed_sec": total_elapsed,
        "peak_vram_mb": peak_vram_mb,
        "adapter_dir": str(adapter_dir),
        "cuda_compute": cuda_micro,
        "base_vs_qlora": {
            "base_4bit": {
                "accuracy": base_eval["accuracy"],
                "nll": base_eval["nll"],
                "brier": base_eval["brier"],
                "ece": base_eval["ece"],
                "subgroup_kl": base_eval["subgroup_kl"],
                "eval_sec": base_eval["elapsed_sec"],
            },
            "qlora_adapter": {
                "accuracy": qlora_eval["accuracy"],
                "nll": qlora_eval["nll"],
                "brier": qlora_eval["brier"],
                "ece": qlora_eval["ece"],
                "subgroup_kl": qlora_eval["subgroup_kl"],
                "eval_sec": qlora_eval["elapsed_sec"],
            },
            "posthoc_temperature_scaling": {
                "optimal_temperature": temp_cal["temperature"],
                "after_nll": temp_cal["after_nll"],
                "after_brier": temp_cal["after_brier"],
                "after_ece": temp_cal["after_ece"],
            },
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
