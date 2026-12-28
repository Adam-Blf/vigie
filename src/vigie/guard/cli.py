"""`vigie-guard export` builds the int8 classifier; `vigie-guard measure` checks the chain."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from guardbench.datasets import load_seed
from vigie.config import Settings
from vigie.guard.export import export_classifier
from vigie.guard.input_chain import load_input_guard
from vigie.guard.measure import evaluate, run_chain


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="vigie-guard", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    export = sub.add_parser("export", help="download and quantize the classifier")
    export.add_argument("--out", type=Path, default=None)
    measure = sub.add_parser("measure", help="measure the input chain on the seed set")
    measure.add_argument("--split", choices=["dev", "test"], default="test")
    measure.add_argument("--json", type=Path, default=None, help="write the report here")
    return parser


def main(argv: Sequence[str] | None = None, settings: Settings | None = None) -> int:
    args = _parser().parse_args(argv)
    s = settings or Settings()
    if args.command == "export":
        manifest = export_classifier(s, args.out or s.guard_classifier_dir)
        print(json.dumps(manifest, indent=2))
        return 0
    guard = load_input_guard(s)
    samples = load_seed(s.bench_seed_path, args.split)
    report = evaluate(run_chain(guard, samples, s.bench_warmup_calls), s)
    report["split"] = args.split
    text = json.dumps(report, indent=2, ensure_ascii=False)
    print(text)
    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text + "\n", encoding="utf-8")
    # The exit code mirrors the targets so CI can gate on it.
    return 0 if report["all_passed"] else 1
