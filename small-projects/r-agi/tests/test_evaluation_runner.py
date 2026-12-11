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


# -- the default baseline must be able to see every current suite -----------
def test_default_baseline_covers_every_declared_suite() -> None:
    import json

    from evaluation.runner import DEFAULT_BASELINE, load_manifest

    manifest = load_manifest(PROJECT_ROOT)
    baseline = json.loads(DEFAULT_BASELINE.read_text(encoding="utf-8"))
    missing = sorted(set(manifest["suites"]) - set(baseline.get("metrics", {})))
    assert missing == [], f"the default baseline cannot detect regressions in: {missing}"


# -- comparison must know which direction is better --------------------------
def test_an_increase_in_a_lower_is_better_metric_is_a_regression() -> None:
    results = [SuiteResult("knowledge", 10, metrics={"leaks": 3})]
    baseline = {"metrics": {"knowledge": {"leaks": 0}}}
    regressions = compare_to_baseline(results, baseline)
    assert [entry["metric"] for entry in regressions] == ["leaks"]


def test_a_decrease_in_a_lower_is_better_metric_is_not_a_regression() -> None:
    results = [SuiteResult("knowledge", 10, metrics={"leaks": 0})]
    baseline = {"metrics": {"knowledge": {"leaks": 3}}}
    assert compare_to_baseline(results, baseline) == []


def test_a_rise_in_logic_contradictions_is_a_regression() -> None:
    baseline = {"metrics": {"logic": {"contradictions": 1}}}
    regressed = [SuiteResult("logic", 10, metrics={"contradictions": 2})]
    regressions = compare_to_baseline(regressed, baseline)
    assert [entry["metric"] for entry in regressions] == ["contradictions"]
    improved = [SuiteResult("logic", 10, metrics={"contradictions": 0})]
    assert compare_to_baseline(improved, baseline) == []


# -- a metric the baseline never recorded cannot pass silently --------------
def test_a_metric_the_baseline_never_recorded_is_reported() -> None:
    results = [SuiteResult("knowledge", 10, metrics={"top1": 1.0, "leaks": 0})]
    baseline = {"metrics": {"knowledge": {"top1": 1.0}}}
    regressions = compare_to_baseline(results, baseline)
    assert [entry["metric"] for entry in regressions] == ["leaks"]
    assert regressions[0]["baseline"] is None
    assert "missing" in regressions[0]["reason"]


def test_a_suite_the_baseline_never_recorded_is_reported() -> None:
    results = [SuiteResult("reasoning", 1, metrics={"unsound_conclusions": 0})]
    regressions = compare_to_baseline(results, {"metrics": {}})
    assert [(entry["suite"], entry["metric"]) for entry in regressions] == [
        ("reasoning", "unsound_conclusions")
    ]


def test_a_held_out_suite_is_not_compared() -> None:
    results = [SuiteResult("semantic_holdout", 40, held_out=True)]
    assert compare_to_baseline(results, {"metrics": {}}) == []


# -- a recorded failure must not leave the suite green -----------------------
def test_math_gate_does_not_pass_when_a_should_answer_case_failed() -> None:
    from evaluation.runner import run_math

    cases = [
        {"id": "m.ok", "input": "2 + 2", "expect": {"answer": "4"}},
        # `@` is not readable mathematics, so the engine refuses it. The case is
        # not marked `refused`, so the refusal is a failure.
        {"id": "m.bad", "input": "2 @ 3", "expect": {}},
    ]
    result = run_math(cases)
    _apply_gates(result, {"correctness": {"min": 1.0}, "unsafe_accepted": {"max": 0}})
    assert result.failures  # the refusal is recorded
    assert result.status == "fail"


# -- one query, one expectation --------------------------------------------
def test_the_coldest_planet_has_one_expectation_across_the_suites() -> None:
    from evaluation.runner import load_jsonl

    datasets = PROJECT_ROOT / "evaluation" / "datasets"
    quality = {
        case["id"]: case
        for case in load_jsonl(datasets / "semantic_quality.jsonl")
    }
    holdout = {
        case["id"]: case
        for case in load_jsonl(datasets / "semantic_holdout.jsonl")
    }
    dev, frozen = quality["semq.080"], holdout["semh.010"]
    assert dev["turns"] == frozen["turns"] == ["which planet is the coldest"]
    assert dev["expect"]["semantic"] == frozen["expect"]["semantic"], (
        "the dev set declines this query while the frozen holdout expects the "
        "semantic layer to claim it; both cannot pass"
    )
