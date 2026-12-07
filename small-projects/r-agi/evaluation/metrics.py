"""Metric helpers for the evaluation runner.

Every function here is pure and deterministic: rates, ratios and percentile
helpers that never look at the clock unless a caller hands them measured
durations (the benchmark suite does; the functional suite does not).

A rate whose denominator is zero returns ``None`` rather than ``0.0``, so a
report can say "not measured" instead of inventing a number.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any


def rate(numerator: float, denominator: float) -> float | None:
    """``numerator / denominator`` rounded to six places, or None when empty."""

    if denominator <= 0:
        return None
    return round(float(numerator) / float(denominator), 6)


def accuracy(hits: int, total: int) -> float | None:
    """Share of cases answered correctly."""

    return rate(hits, total)


def precision(true_positives: int, false_positives: int) -> float | None:
    """Positive predictive value."""

    return rate(true_positives, true_positives + false_positives)


def recall(true_positives: int, false_negatives: int) -> float | None:
    """Sensitivity."""

    return rate(true_positives, true_positives + false_negatives)


def f1(precision_score: float | None, recall_score: float | None) -> float | None:
    """Harmonic mean, or None when either input is missing."""

    if precision_score is None or recall_score is None:
        return None
    if precision_score + recall_score == 0:
        return 0.0
    return round(2 * precision_score * recall_score / (precision_score + recall_score), 6)


def refusal_precision(refusals_correct: int, refusals_total: int) -> float | None:
    """How often a refusal was the right answer."""

    return rate(refusals_correct, refusals_total)


def percentile(values: Sequence[float], fraction: float) -> float | None:
    """Nearest-rank percentile. ``fraction`` is in [0, 1]."""

    if not values:
        return None
    ordered = sorted(float(value) for value in values)
    if len(ordered) == 1:
        return round(ordered[0], 6)
    clamped = min(max(float(fraction), 0.0), 1.0)
    index = int(round(clamped * (len(ordered) - 1)))
    return round(ordered[index], 6)


def latency_summary(samples: Iterable[float]) -> dict[str, Any]:
    """Count plus p50/p95/max in milliseconds for benchmark output only."""

    ordered = sorted(float(sample) for sample in samples)
    if not ordered:
        return {"count": 0, "p50_ms": None, "p95_ms": None, "max_ms": None}
    return {
        "count": len(ordered),
        "p50_ms": percentile(ordered, 0.50),
        "p95_ms": percentile(ordered, 0.95),
        "max_ms": percentile(ordered, 1.0),
    }


def determinism(identical: int, total: int) -> float | None:
    """Share of repeated runs that produced identical output."""

    return rate(identical, total)


def compare_to_gate(value: float | None, gate: float | None) -> bool:
    """A gate passes when the metric is present and at least the threshold."""

    if value is None:
        return False
    if gate is None:
        return True
    return float(value) + 1e-12 >= float(gate)


def delta(value: float | None, baseline: float | None) -> float | None:
    """``value - baseline`` rounded, or None when either side is missing."""

    if value is None or baseline is None:
        return None
    return round(float(value) - float(baseline), 6)


__all__ = [
    "accuracy",
    "compare_to_gate",
    "delta",
    "determinism",
    "f1",
    "latency_summary",
    "percentile",
    "precision",
    "rate",
    "recall",
    "refusal_precision",
]
