"""Tests for the evaluation runner's gate and baseline logic (P0).

Only the cheap suites are executed here (`intent`, `math`, `documents`): the point
is that the runner wires datasets, gates and baselines correctly, not that it
re-runs the whole evaluation on every test run. Full runs are a command, not a
test.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from evaluation.runner import (
    SuiteResult,
    _apply_gates,
    compare_to_baseline,
    run_suites,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_declared_datasets_pass_their_gates() -> None:
    results = run_suites(PROJECT_ROOT, names=["intent", "math", "documents"])
    # Manifest order decides, which is what the report presents.
    assert [result.name for result in results] == ["intent", "documents", "math"]
    for result in results:
        assert result.cases > 0
        assert result.status == "pass", result.gate_failures
        assert result.metrics


def test_a_gate_failure_is_reported_per_metric() -> None:
    result = SuiteResult("unit", 4, metrics={"top1": 0.5, "leaks": 2})
    _apply_gates(
        result,
        {"top1": {"min": 0.9}, "leaks": {"max": 0}},
    )
    assert result.status == "fail"
    assert any("top1" in failure for failure in result.gate_failures)
    assert any("leaks" in failure for failure in result.gate_failures)


def test_a_missing_metric_cannot_pass() -> None:
    result = SuiteResult("unit", 1, metrics={})
    _apply_gates(result, {"top1": {"min": 0.9}})
    assert result.status == "fail"
    assert "not measured" in result.gate_failures[0]


def test_regressions_are_detected_against_a_baseline() -> None:
    results = [SuiteResult("knowledge", 10, metrics={"top1": 0.9, "leaks": 0})]
    baseline = {"metrics": {"knowledge": {"top1": 0.95, "leaks": 0}}}
    regressions = compare_to_baseline(results, baseline)
    assert [entry["metric"] for entry in regressions] == ["top1"]
    assert regressions[0]["baseline"] == 0.95


def test_improvement_is_not_a_regression() -> None:
    results = [SuiteResult("knowledge", 10, metrics={"top1": 1.0})]
    baseline = {"metrics": {"knowledge": {"top1": 0.95}}}
    assert compare_to_baseline(results, baseline) == []


def test_unknown_suite_name_is_rejected() -> None:
    with pytest.raises(SystemExit, match="unknown suite"):
        run_suites(PROJECT_ROOT, names=["nope"])


def test_brain_suites_do_not_touch_the_project_database(tmp_path: Path) -> None:
    """A semantics/determinism run uses a temporary database, never data/."""

    from evaluation.runner import _BrainHarness

    project_db = PROJECT_ROOT / "data" / "r_agi.sqlite3"
    before = project_db.stat().st_mtime if project_db.exists() else None
    with _BrainHarness() as harness:
        conversation = harness.conversation()
        harness.brain.respond("hello", conversation)
    after = project_db.stat().st_mtime if project_db.exists() else None
    assert before == after
