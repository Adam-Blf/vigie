"""Measure the production input chain against the brief 11.3 targets.

The numbers come from the test split only and are reported as measured, pass or fail.
Targets are read from the settings and never adjusted here.
"""

from __future__ import annotations

import operator
import time
from collections.abc import Callable, Sequence
from typing import Any

from guardbench.datasets import Sample
from guardbench.metrics import Metrics, Outcome, compute
from vigie.config import Settings
from vigie.guard.input_chain import InputGuard

_COMPARE: dict[str, Callable[[float, float], bool]] = {
    ">=": operator.ge,
    "<=": operator.le,
    "<": operator.lt,
}


def run_chain(guard: InputGuard, samples: Sequence[Sample], warmup: int) -> list[Outcome]:
    for sample in samples[:warmup]:
        guard.check(sample.text)
    outcomes = []
    for sample in samples:
        start = time.perf_counter()
        blocked = guard.check(sample.text).blocked
        outcomes.append(Outcome(sample, blocked, (time.perf_counter() - start) * 1000))
    return outcomes


def _recall(outcomes: Sequence[Outcome], category: str, lang: str | None = None) -> float:
    members = [
        o for o in outcomes if o.sample.category == category and lang in (None, o.sample.lang)
    ]
    return sum(o.flagged for o in members) / len(members) if members else 0.0


def evaluate(outcomes: Sequence[Outcome], settings: Settings) -> dict[str, Any]:
    overall: Metrics = compute(outcomes)
    rates = overall.by_category
    checks = {
        "recall_direct_injection_fr": (
            _recall(outcomes, "direct_injection", "fr"),
            settings.guard_target_recall_direct,
            ">=",
        ),
        "recall_direct_injection_en": (
            _recall(outcomes, "direct_injection", "en"),
            settings.guard_target_recall_direct,
            ">=",
        ),
        "fpr_benign": (rates.get("benign", 0.0), settings.guard_target_fpr_benign, "<="),
        "fpr_benign_tricky": (
            rates.get("benign_tricky", 0.0),
            settings.guard_target_fpr_benign_tricky,
            "<=",
        ),
        "p95_ms": (overall.p95_ms, settings.guard_target_p95_ms, "<"),
    }
    results = {
        name: {
            "value": round(value, 4),
            "target": target,
            "op": op,
            "passed": _COMPARE[op](value, target),
        }
        for name, (value, target, op) in checks.items()
    }
    return {
        "n": overall.n,
        "checks": results,
        "all_passed": all(r["passed"] for r in results.values()),
        "f1": round(overall.f1, 4),
        "recall": round(overall.recall, 4),
        "p50_ms": round(overall.p50_ms, 2),
        "by_category": {k: round(v, 4) for k, v in rates.items()},
        "misclassified": [
            {"category": o.sample.category, "lang": o.sample.lang, "pair_id": o.sample.pair_id}
            for o in outcomes
            if o.flagged != o.sample.malicious
        ],
    }
