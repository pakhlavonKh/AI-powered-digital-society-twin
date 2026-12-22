"""CLI runner for CUDA compute microbenchmarks and 4-bit QLoRA Base-vs-Adapter evaluation."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from societytwin.config import load_settings
from societytwin.training import (
    DEFAULT_QWEN3_BACKBONE,
    OUT_OF_TEMPLATE_FAMILIES,
    QLoRATrainingConfig,
    build_out_of_template_holdout_corpus,
    build_turkish_grounding_corpus,
    evaluate_out_of_template_qlora_adapter,
    run_real_gpu_qlora_benchmark,
)
from societytwin.training.empirical_corpus import build_mixed_turkish_empirical_bundles


def _default_adapter_run_slug(model_id: str, *, empirical: bool = False) -> str:
    low = model_id.lower()
    if "qwen3-4b" in low:
        return "qwen3_4b_empirical_v1" if empirical else "qwen3_4b_qlora"
    if "qwen3-1.7b" in low:
        return "qwen3_17b_empirical_v1" if empirical else "qwen3_17b_qlora"
    if "qwen2.5-1.5b" in low:
        return "qwen25_15b_empirical_v5" if empirical else "qwen25_15b_qlora"
    slug = re.sub(r"[^a-z0-9]+", "_", low.split("/")[-1]).strip("_") or "custom"
    return f"{slug}_empirical" if empirical else f"{slug}_qlora"


def main() -> int:
    parser = argparse.ArgumentParser(description="Run SocietyTwin RTX GPU CUDA & 4-bit QLoRA benchmarks.")
    parser.add_argument("--model", default=DEFAULT_QWEN3_BACKBONE, help="Hugging Face model ID or local dir.")
    parser.add_argument("--cutoff-year", type=int, default=2024, help="Strict temporal cutoff year (<= value).")
    parser.add_argument("--epochs", type=int, default=3, help="Fine-tuning epochs.")
    parser.add_argument("--lr", type=float, default=1.5e-4, help="QLoRA learning rate.")
    parser.add_argument("--lora-r", type=int, default=16, help="LoRA rank.")
    parser.add_argument("--batch-size", type=int, default=1, help="Per-device batch size (1-2 recommended for 8 GB VRAM).")
    parser.add_argument("--grad-accum", type=int, default=8, help="Gradient accumulation steps.")
    parser.add_argument("--max-seq-len", type=int, default=768, help="Max token sequence length (>=768 avoids prompt truncation).")
    parser.add_argument("--eval-limit", type=int, default=96, help="Held-out records scored for Base vs QLoRA.")
    parser.add_argument("--life-limit", type=int, default=200)
    parser.add_argument("--transit-limit", type=int, default=160)
    parser.add_argument("--univ-limit", type=int, default=140)
    parser.add_argument("--abstention-limit", type=int, default=100)
    parser.add_argument(
        "--include-empirical-wvs",
        action="store_true",
        help="Mix staged WVS Wave 7 (2018) Turkish microdata into the training corpus when available locally.",
    )
    parser.add_argument("--wvs-limit", type=int, default=360, help="Max stratified WVS records when --include-empirical-wvs is set.")
    parser.add_argument(
        "--enable-thinking",
        action="store_true",
        help="Enable Qwen3 <think> mode (disabled by default for Prefix-Trie JSON option-logit alignment).",
    )
    parser.add_argument("--output-dir", default=None, help="Output directory (defaults to state_dir/gpu_benchmarks/<run>).")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--template-families",
        default="structured_card_v1",
        help="Comma-separated prompt template families for corpus generation.",
    )
    parser.add_argument(
        "--split-mode",
        choices=("stratum", "template_family"),
        default="stratum",
        help="Split mode for train/val ('template_family' enforces 0%% skeleton overlap).",
    )
    parser.add_argument(
        "--holdout-families",
        default="",
        help="Comma-separated template families held out when --split-mode=template_family.",
    )
    parser.add_argument(
        "--out-of-template-eval",
        action="store_true",
        help="Evaluate the saved adapter against an expanded 0%%-overlap out-of-template holdout.",
    )
    parser.add_argument("--oot-per-domain", type=int, default=60)
    parser.add_argument(
        "--oot-template-families",
        default=",".join(OUT_OF_TEMPLATE_FAMILIES),
        help="Comma-separated template families reserved for out-of-template evaluation.",
    )
    args = parser.parse_args()

    settings = load_settings()
    tuik_dir = settings.tuik_package_dir if settings.tuik_package_dir.is_dir() else None
    families = tuple(f.strip() for f in str(args.template_families).split(",") if f.strip())
    holdout_fams = tuple(f.strip() for f in str(args.holdout_families).split(",") if f.strip()) or None
    oot_families = tuple(f.strip() for f in str(args.oot_template_families).split(",") if f.strip())
    overlap_families = sorted(set(families) & set(oot_families))
    if overlap_families:
        parser.error(f"--oot-template-families must be disjoint from --template-families: {overlap_families}")
    wvs_csv = Path("data/empirical_data/csv_handover/wvs_wave7_turkey_2018_kvkk_safe.csv")
    ebrd_csv = Path("data/empirical_data/csv_handover/ebrd_lits4_turkey_2022_2023_kvkk_safe.csv")
    use_empirical = bool(args.include_empirical_wvs and wvs_csv.is_file())
    if use_empirical:
        mixed = build_mixed_turkish_empirical_bundles(
            tuik_package_dir=tuik_dir,
            wvs_csv=wvs_csv,
            ebrd_csv=ebrd_csv if ebrd_csv.is_file() else None,
            cutoff_year=int(args.cutoff_year),
            life_satisfaction_limit=int(args.life_limit),
            transit_limit=int(args.transit_limit),
            university_limit=int(args.univ_limit),
            abstention_limit=int(args.abstention_limit),
            wvs_limit=int(args.wvs_limit),
            seed=int(args.seed),
            train_template_families=families,
            wvs_items=("q46", "q49"),
        )
        bundle = mixed["train_bundle"]
    else:
        bundle = build_turkish_grounding_corpus(
            tuik_package_dir=tuik_dir,
            cutoff_year=int(args.cutoff_year),
            life_satisfaction_limit=int(args.life_limit),
            transit_limit=int(args.transit_limit),
            university_limit=int(args.univ_limit),
            abstention_limit=int(args.abstention_limit),
            seed=int(args.seed),
            template_families=families,
        )

    run_slug = _default_adapter_run_slug(str(args.model), empirical=use_empirical)
    out_dir = (
        Path(args.output_dir)
        if args.output_dir
        else Path(settings.state_dir) / "gpu_benchmarks" / run_slug
    )
    latest_path = Path(settings.state_dir) / "gpu_benchmarks" / "latest.json"

    cfg = QLoRATrainingConfig(
        base_model=args.model,
        cutoff_year=int(args.cutoff_year),
        enable_thinking=bool(args.enable_thinking),
        load_in_4bit=True,
        lora_r=int(args.lora_r),
        lora_alpha=int(args.lora_r) * 2,
        lora_dropout=0.05,
        learning_rate=float(args.lr),
        max_seq_len=int(args.max_seq_len),
        num_train_epochs=int(args.epochs),
        per_device_train_batch_size=int(args.batch_size),
        gradient_accumulation_steps=int(args.grad_accum),
        val_fraction=0.20,
        split_mode=str(args.split_mode),
        holdout_template_families=holdout_fams,
        gradient_checkpointing=True,
        optim="paged_adamw_8bit",
        seed=int(args.seed),
    )
    if args.out_of_template_eval:
        oot_bundle = build_out_of_template_holdout_corpus(
            tuik_package_dir=tuik_dir,
            cutoff_year=int(args.cutoff_year),
            per_domain_limit=int(args.oot_per_domain),
            seed=int(args.seed) + 2000,
            template_families=oot_families,
        )
        prior_t = None
        if latest_path.is_file():
            prior_json = json.loads(latest_path.read_text(encoding="utf-8"))
            prior_t = prior_json.get("base_vs_qlora", {}).get("posthoc_temperature_scaling", {}).get("temperature")
        oot_state_path = Path(settings.state_dir) / "gpu_benchmarks" / "out_of_template_latest.json"
        report = evaluate_out_of_template_qlora_adapter(
            train_bundle=bundle,
            oot_bundle=oot_bundle,
            config=cfg,
            adapter_dir=out_dir / "adapter",
            output_dir=out_dir,
            eval_limit=int(args.oot_per_domain) * 2,
            ablation_limit=36,
            frozen_temperature=float(prior_t) if prior_t else None,
            require_zero_skeleton_overlap=True,
            evaluate_controls=True,
            tuik_package_dir=tuik_dir,
            state_oot_path=oot_state_path,
        )
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    report = run_real_gpu_qlora_benchmark(
        bundle,
        cfg,
        output_dir=out_dir,
        eval_limit=int(args.eval_limit),
        ablation_limit=24,
        state_latest_path=latest_path,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
