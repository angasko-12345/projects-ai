"""Tests for the frozen-holdout mechanism and the P2 semantic datasets.

The point of a holdout is that it cannot move: it is declared in the manifest,
pinned by hash, reported as `held_out` on every development run, and only
executed by a final pass. These tests check that mechanism, not the score.
"""

from __future__ import annotations

import json
from pathlib import Path

from core.semantics.types import Operation, Status
from evaluation import runner
from evaluation.report import build_report, dataset_state

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MANIFEST = runner.load_manifest(PROJECT_ROOT)


def _cases(name: str) -> list[dict]:
    path = PROJECT_ROOT / MANIFEST["suites"][name]["file"]
    text = path.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


# -- holdout mechanism -------------------------------------------------------
def test_the_holdout_is_declared_and_hash_pinned() -> None:
    spec = MANIFEST["suites"]["semantic_holdout"]
    assert spec["holdout"] is True
    assert len(spec["sha256"]) == 64
    assert MANIFEST["held_out"] is True


def test_a_development_run_does_not_measure_the_holdout() -> None:
    [result] = runner.run_suites(PROJECT_ROOT, names=["semantic_holdout"])
    assert result.held_out is True
    assert result.status == "held_out"
    assert result.metrics == {}
    assert result.gate_failures == []
    assert result.cases == MANIFEST["suites"]["semantic_holdout"]["cases"]


def test_a_final_run_executes_a_holdout(tmp_path: Path) -> None:
    """`include_holdout` runs a frozen suite - proved on a throwaway copy.

    The real holdout is deliberately never replayed from an ordinary test run:
    that would undo the freeze. A one-case suite declared as a holdout under
    ``tmp_path`` exercises the same switch: a development run reports it as
    held out, a final run measures it.
    """

    (tmp_path / "cases.jsonl").write_text(
        json.dumps(
            {
                "id": "synthetic.001",
                "turns": ["hello"],
                "expect": {"semantic": False},
                "note": "synthetic case for the holdout mechanism",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    manifest = {
        "dataset_version": "test",
        "held_out": True,
        "suites": {
            "semantic_quality": {
                "file": "cases.jsonl",
                "format": "semantic_quality_v1",
                "cases": 1,
                "holdout": True,
            }
        },
        "gates": {},
    }
    [held] = runner.run_suites(
        tmp_path, names=["semantic_quality"], manifest=manifest
    )
    assert held.held_out is True
    assert held.metrics == {}
    [result] = runner.run_suites(
        tmp_path,
        names=["semantic_quality"],
        manifest=manifest,
        include_holdout=True,
    )
    assert result.held_out is False
    assert result.cases == 1
    assert set(result.metrics) == {
        "case_accuracy",
        "claim_accuracy",
        "operation_accuracy",
        "status_accuracy",
        "refusal_correctness",
    }


def test_the_holdout_never_adds_gate_failures_to_a_development_run() -> None:
    results = runner.run_suites(PROJECT_ROOT, names=["semantic_holdout"])
    assert all(not result.gate_failures for result in results)


def test_the_verdict_ignores_a_held_out_suite() -> None:
    report = build_report(
        root=PROJECT_ROOT,
        mode="functional",
        suites=[
            {
                "name": "semantic_holdout",
                "status": "held_out",
                "cases": 40,
                "metrics": {},
                "failures": [],
                "gate_failures": [],
            }
        ],
        config={},
        dataset={"version": "test", "suites": {}},
    )
    assert report["verdict"]["pass"] is True


def test_the_report_records_which_suites_are_frozen() -> None:
    state = dataset_state(PROJECT_ROOT, MANIFEST)
    assert state["suites"]["semantic_holdout"]["holdout"] is True
    assert state["suites"]["semantic_quality"]["holdout"] is False


def test_the_development_suite_gate_is_met() -> None:
    [result] = runner.run_suites(PROJECT_ROOT, names=["semantic_quality"])
    assert result.held_out is False
    assert result.gate_failures == [], result.gate_failures
    assert result.metrics["case_accuracy"] == 1.0


# -- dataset shape -----------------------------------------------------------
def test_semantic_corpora_are_well_formed() -> None:
    for name in ("semantic_quality", "semantic_holdout"):
        cases = _cases(name)
        assert len(cases) == MANIFEST["suites"][name]["cases"], name
        ids = [case["id"] for case in cases]
        assert len(ids) == len(set(ids)), name
        for case in cases:
            assert case["turns"], case["id"]
            assert all(isinstance(turn, str) and turn.strip() for turn in case["turns"])
            expect = case.get("expect")
            assert expect, case["id"]
            assert any(
                key in expect
                for key in (
                    "semantic",
                    "operations",
                    "statuses",
                    "kind",
                    "contains",
                    "refusal",
                )
            ), f"{case['id']} asserts nothing"


def test_semantic_expectations_use_real_operations_and_statuses() -> None:
    operations = {operation.value for operation in Operation}
    statuses = {status.value for status in Status}
    for name in ("semantic_quality", "semantic_holdout"):
        for case in _cases(name):
            expect = case["expect"]
            unknown_operations = set(expect.get("operations", [])) - operations
            unknown_statuses = set(expect.get("statuses", [])) - statuses
            assert not unknown_operations, f"{case['id']}: {unknown_operations}"
            assert not unknown_statuses, f"{case['id']}: {unknown_statuses}"


def test_every_semantic_case_says_where_it_came_from() -> None:
    for name in ("semantic_quality", "semantic_holdout"):
        for case in _cases(name):
            assert case.get("source") or case.get("note"), case["id"]
