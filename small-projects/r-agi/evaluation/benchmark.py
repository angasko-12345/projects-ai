"""Performance benchmark for R-AGI (P0).

Functional tests live in `evaluation.runner` and in `tests/`; this module only
measures latency and memory, and it is never run by pytest. Results are
report-only unless ``--budget`` is passed explicitly.

    python -m evaluation.benchmark --repeat 3

Each operation is timed in-process against the real engines (and one `Brain`
turn end-to-end). Wall-clock numbers are environment-dependent by nature, which
is exactly why they are recorded in a separate report with the same
reproducibility header as the functional one.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evaluation import metrics
from evaluation.report import (
    build_report,
    dataset_state,
    fingerprint,
    load_manifest,
    write_json,
    write_markdown,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPORT = PROJECT_ROOT / "data" / "eval" / "benchmark.json"
DEFAULT_MARKDOWN = PROJECT_ROOT / "data" / "eval" / "benchmark.md"

QUERIES = (
    "what is photosynthesis",
    "how tall is Everest",
    "which is taller, Everest or K2",
    "compare Germany and France",
    "what is the capital of Japan",
)

SENTENCES = (
    "Compare Germany and France economically, and tell me which has a larger population.",
    "Tell me about Germany.",
    "What about its economy?",
    "rank the countries by population",
    "convert 3 km to miles",
    "what is 2 + 2",
    "hello there",
)


@dataclass(slots=True)
class Timing:
    """Samples for one operation."""

    name: str
    samples: list[float] = field(default_factory=list)

    def add(self, seconds: float) -> None:
        self.samples.append(seconds * 1000.0)

    def as_dict(self) -> dict[str, Any]:
        summary = metrics.latency_summary(self.samples)
        summary["stdev_ms"] = (
            round(statistics.pstdev(self.samples), 3) if len(self.samples) > 1 else 0.0
        )
        return {"operation": self.name, **summary}


def _time(operation: Callable[[], object]) -> float:
    started = time.perf_counter()
    operation()
    return time.perf_counter() - started


def run_benchmark(repeat: int = 3) -> dict[str, Any]:
    """Measure the hot paths; returns the report-ready dict."""

    import tempfile

    from core.brain import Brain
    from core.intent import IntentClassifier
    from core.semantics.parser import SemanticParser
    from core.semantics.resolve import EntityIndex
    from database.database import Database
    from engines.facts import FactEngine
    from engines.knowledge import KnowledgeEngine

    knowledge = KnowledgeEngine()
    facts = FactEngine()
    classifier = IntentClassifier()
    parser = SemanticParser(EntityIndex(facts, knowledge), facts)

    timings = {
        name: Timing(name)
        for name in (
            "knowledge.resolve",
            "facts.answer",
            "intent.classify",
            "semantics.parse",
            "brain.respond",
        )
    }

    for _ in range(max(1, repeat)):
        for query in QUERIES:
            timings["knowledge.resolve"].add(
                _time(lambda q=query: knowledge.resolve(q))
            )
            timings["facts.answer"].add(_time(lambda q=query: facts.answer(q)))
            timings["intent.classify"].add(
                _time(lambda q=query: classifier.classify(q))
            )
        for sentence in SENTENCES:
            timings["semantics.parse"].add(_time(lambda s=sentence: parser.parse(s)))

    # One end-to-end turn per sentence, on a throwaway database.
    with tempfile.TemporaryDirectory(prefix="r-agi-bench-") as directory:
        root = Path(directory)
        database = Database(root / "bench.sqlite3")
        brain = Brain(database, plot_dir=root / "plots")
        try:
            conversation = database.create_conversation("benchmark").id
            for _ in range(max(1, repeat)):
                for sentence in SENTENCES:
                    timings["brain.respond"].add(
                        _time(lambda s=sentence: brain.respond(s, conversation))
                    )
        finally:
            database.close()

    memory: dict[str, Any] = {}
    try:
        import psutil

        process = psutil.Process()
        memory = {
            "rss_mb": round(process.memory_info().rss / (1024 * 1024), 1),
            "peak_rss_mb": round(
                getattr(process.memory_info(), "peak_wset", 0) / (1024 * 1024), 1
            )
            or None,
        }
    except Exception:  # pragma: no cover - psutil is a declared dependency
        memory = {"rss_mb": None, "peak_rss_mb": None}

    return {
        "repeat": max(1, repeat),
        "operations": [timing.as_dict() for timing in timings.values()],
        "memory": memory,
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m evaluation.benchmark",
        description="Measure R-AGI's latency (report only).",
    )
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--md", type=Path, default=DEFAULT_MARKDOWN)
    parser.add_argument(
        "--budget",
        type=float,
        default=None,
        help="optional p95 budget in ms; exceed it to exit 1",
    )
    parser.add_argument("--root", type=Path, default=PROJECT_ROOT)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    root = Path(args.root).resolve()
    manifest = load_manifest(root)
    measured = run_benchmark(args.repeat)

    report = build_report(
        root=root,
        mode="benchmark",
        suites=[
            {
                "name": operation["operation"],
                "status": "pass",
                "cases": operation["count"],
                "metrics": {
                    "p50_ms": operation["p50_ms"],
                    "p95_ms": operation["p95_ms"],
                    "max_ms": operation["max_ms"],
                },
                "failures": [],
            }
            for operation in measured["operations"]
        ],
        config={
            "flags": {},
            "thresholds": {"budget_p95_ms": args.budget},
            "seed": 0,
            "repeat": measured["repeat"],
            "memory": measured["memory"],
        },
        dataset=dataset_state(root, manifest),
        notes=[
            "performance only: no functional assertion is made here",
            "wall-clock numbers depend on the machine and are never asserted in tests",
        ],
    )
    report["report_fingerprint"] = fingerprint(report)
    write_json(Path(args.report), report)
    write_markdown(Path(args.md), report)

    print(f"{'operation':22s} {'count':>5s} {'p50':>9s} {'p95':>9s} {'max':>9s}")
    over_budget: list[str] = []
    for operation in measured["operations"]:
        print(
            f"{operation['operation']:22s} {operation['count']:5d} "
            f"{operation['p50_ms']:9.3f} {operation['p95_ms']:9.3f} "
            f"{operation['max_ms']:9.3f}"
        )
        if args.budget is not None and (operation["p95_ms"] or 0) > args.budget:
            over_budget.append(operation["operation"])
    print(f"rss: {measured['memory'].get('rss_mb')} MB")
    print(f"report: {args.report}")
    if over_budget:
        print(f"over the {args.budget} ms p95 budget: {', '.join(over_budget)}")
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(main())
