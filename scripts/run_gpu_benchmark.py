"""CLI runner for CUDA compute microbenchmarks and 4-bit QLoRA Base-vs-Adapter evaluation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from societytwin.config import load_settings
from societytwin.training import (
    QLoRATrainingConfig,
    build_turkish_grounding_corpus,
    run_real_gpu_qlora_benchmark,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run SocietyTwin RTX GPU CUDA & 4-bit QLoRA benchmarks.")
    parser.add_argument("--model", default="Qwen/Qwen2.5-1.5B-Instruct", help="Hugging Face model ID or local dir.")
    parser.add_argument("--cutoff-year", type=int, default=2024, help="Strict temporal cutoff year (<= value).")
    parser.add_argument("--epochs", type=int, default=3, help="Fine-tuning epochs.")
    parser.add_argument("--lr", type=float, default=2e-4, help="QLoRA learning rate.")
    parser.add_argument("--batch-size", type=int, default=1, help="Per-device batch size (1 recommended for 8 GB VRAM).")
    parser.add_argument("--grad-accum", type=int, default=4, help="Gradient accumulation steps.")
    parser.add_argument("--max-seq-len", type=int, default=512, help="Max token sequence length.")
    parser.add_argument("--eval-limit", type=int, default=32, help="Held-out records scored for Base vs QLoRA.")
    parser.add_argument("--output-dir", default=None, help="Output directory (defaults to state_dir/gpu_benchmarks/<run>).")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    settings = load_settings()
    tuik_dir = settings.tuik_package_dir if settings.tuik_package_dir.is_dir() else None
    bundle = build_turkish_grounding_corpus(
        tuik_package_dir=tuik_dir,
        cutoff_year=int(args.cutoff_year),
        life_satisfaction_limit=120,
        transit_limit=60,
        university_limit=40,
        abstention_limit=60,
        seed=int(args.seed),
    )

    out_dir = (
        Path(args.output_dir)
        if args.output_dir
        else Path(settings.state_dir) / "gpu_benchmarks" / "qwen25_15b_qlora"
    )
    latest_path = Path(settings.state_dir) / "gpu_benchmarks" / "latest.json"

    cfg = QLoRATrainingConfig(
        base_model=args.model,
        cutoff_year=int(args.cutoff_year),
        load_in_4bit=True,
        lora_r=16,
        lora_alpha=32,
        lora_dropout=0.05,
        learning_rate=float(args.lr),
        max_seq_len=int(args.max_seq_len),
        num_train_epochs=int(args.epochs),
        per_device_train_batch_size=int(args.batch_size),
        gradient_accumulation_steps=int(args.grad_accum),
        gradient_checkpointing=True,
        optim="paged_adamw_8bit",
        seed=int(args.seed),
    )
    report = run_real_gpu_qlora_benchmark(
        bundle,
        cfg,
        output_dir=out_dir,
        eval_limit=int(args.eval_limit),
        ablation_limit=12,
        state_latest_path=latest_path,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
