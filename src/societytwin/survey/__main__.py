"""python -m societytwin.survey: accuracy report and pre-registration (no model calls).

  report      regenerate populations in memory (flat seed vs national age seeds), evaluate them, write
              <state_dir>/benchmarks/latest.json (git-ignored) for the Validation page
  prereg      freeze the pre-registered real-model evaluation spec (with SHA-256) and print the call/token plan
"""

from __future__ import annotations

import argparse
import json

from societytwin.config import load_settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m societytwin.survey", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    rep = sub.add_parser("report", help="Build the accuracy report")
    rep.add_argument("--sizes", type=int, nargs="+", default=[10_000, 100_000])
    rep.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    rep.add_argument("--hybrid-sizes", type=int, nargs="*", default=[1000, 5000])
    rep.add_argument("--splits", type=int, default=50)
    rep.add_argument("--download-eval", action="store_true", help="Download the Eurostat evaluation tables first")
    pre = sub.add_parser("prereg", help="Freeze the pre-registration spec")
    pre.add_argument("--input-tokens", type=int, default=300)
    pre.add_argument("--output-tokens", type=int, default=40)
    args = parser.parse_args(argv)
    settings = load_settings()

    if args.command == "prereg":
        from societytwin.national.runner import load_prices
        from societytwin.survey import preregistration as pr

        frozen = pr.freeze(settings.state_dir / "benchmarks" / "preregistration.json")
        prices = load_prices(settings.model_price_table)
        print(json.dumps({"sha256": frozen["sha256"], "call_plan": pr.call_plan(),
                          "stages": [pr.stage_call_plan(k) for k in (1, 2)],
                          "cost_per_model": {m: pr.estimate_cost(args.input_tokens, args.output_tokens, p)
                                             for m, p in prices.items()} or
                          pr.estimate_cost(args.input_tokens, args.output_tokens, None)}, indent=2))
        return 0

    from societytwin.national.controls import read_store
    from societytwin.national.dependencies import DEFAULT_REGISTRY_PATH, load_registry
    from societytwin.survey import report as rp

    if args.download_eval:
        print(json.dumps(rp.download_evaluation_data(settings.repo_root / "data" / "raw" / "eurostat"), indent=2))
    store = read_store(settings.national_controls_dir)
    registry = load_registry(settings.dependency_registry_path or DEFAULT_REGISTRY_PATH)
    report = rp.build_report(settings, store, registry, sizes=tuple(args.sizes), seeds=tuple(args.seeds),
                             hybrid_sizes=tuple(args.hybrid_sizes), n_splits=args.splits)
    print(rp.write_report(report, settings.state_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
