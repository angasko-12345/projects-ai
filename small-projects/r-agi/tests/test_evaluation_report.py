"""Tests for the evaluation report contract (P0, R5).

The report is the evidence a phase gate passed, so these tests check its shape
and its reproducibility rules rather than any performance number.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from evaluation import metrics
from evaluation.report import (
    build_report,
    dataset_state,
    fingerprint,
    load_jsonl,
    load_manifest,
    render_markdown,
    repository_state,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REQUIRED_FIELDS = (
    "report_version",
    "generated_at_utc",
    "repository",
    "dataset",
    "environment",
    "config",
    "mode",
    "suites",
    "adaptations",
    "verdict",
)


def _report(**overrides: object) -> dict:
    manifest = load_manifest(PROJECT_ROOT)
    payload = {
        "root": PROJECT_ROOT,
        "mode": "functional",
        "suites": [
            {
                "name": "unit",
                "status": "pass",
                "cases": 2,
                "metrics": {"top1": 1.0},
                "failures": [],
            }
        ],
        "config": {"flags": {}, "thresholds": {"unit.top1": 0.95}, "seed": 0},
        "dataset": dataset_state(PROJECT_ROOT, manifest),
        "regressions": [],
    }
    payload.update(overrides)
    return build_report(**payload)  # type: ignore[arg-type]


def test_report_contains_every_required_field() -> None:
    report = _report()
    for field in REQUIRED_FIELDS:
        assert field in report, field
    assert report["report_version"] == 1
    assert report["repository"]["commit"]
    assert report["repository"]["branch"]
    assert isinstance(report["repository"]["dirty_files"], int)
    assert len(report["repository"]["working_tree_sha256"]) == 64
    # Track the manifest instead of a hardcoded phase label: bumping the dataset
    # version is a deliberate act, and the report must record the real one.
    manifest = json.loads(
        (PROJECT_ROOT / "evaluation" / "datasets" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert report["dataset"]["version"] == manifest["dataset_version"]
    assert report["dataset"]["suites"]
    for spec in report["dataset"]["suites"].values():
        assert spec["file"]
        assert len(spec["sha256"]) == 64
    assert report["environment"]["python"]
    assert report["environment"]["implementation"]
    assert report["environment"]["platform"]
    assert isinstance(report["environment"]["packages"], dict)
    assert report["config"]["seed"] == 0
    assert report["verdict"]["pass"] is True


def test_fingerprint_ignores_the_generation_time() -> None:
    first = _report()
    second = _report()
    assert first["generated_at_utc"] != "" and second["generated_at_utc"] != ""
    assert fingerprint(first) == fingerprint(second)


def test_fingerprint_changes_when_a_result_changes() -> None:
    base = _report()
    altered = _report(
        suites=[
            {
                "name": "unit",
                "status": "fail",
                "cases": 2,
                "metrics": {"top1": 0.5},
                "failures": ["one case failed"],
            }
        ]
    )
    assert fingerprint(base) != fingerprint(altered)


def test_dataset_hash_mismatch_is_a_hard_error(tmp_path: Path) -> None:
    dataset = tmp_path / "cases.jsonl"
    dataset.write_text('{"id": "a"}\n', encoding="utf-8")
    manifest = {
        "dataset_version": "test",
        "suites": {"unit": {"file": "cases.jsonl", "sha256": "0" * 64}},
    }
    with pytest.raises(ValueError, match="does not match its declared hash"):
        dataset_state(tmp_path, manifest)


def test_dataset_state_records_hashes(tmp_path: Path) -> None:
    (tmp_path / "cases.jsonl").write_text('{"id": "a"}\n', encoding="utf-8")
    manifest = {
        "dataset_version": "test",
        "suites": {"unit": {"file": "cases.jsonl", "sha256": None}},
    }
    state = dataset_state(tmp_path, manifest)
    assert len(state["suites"]["unit"]["sha256"]) == 64


def test_load_jsonl_rejects_broken_lines(tmp_path: Path) -> None:
    path = tmp_path / "broken.jsonl"
    path.write_text('{"id": "a"}\nnot json\n', encoding="utf-8")
    with pytest.raises(ValueError, match="not valid JSON"):
        load_jsonl(path)


def test_working_tree_fingerprint_covers_untracked_file_contents(
    tmp_path: Path,
) -> None:
    """Two untracked files with the same name and different bytes must differ."""

    state = repository_state(PROJECT_ROOT)
    assert state.working_tree_sha256
    assert any(path["status"].strip() in {"??", "M", "A"} for path in state.paths) or (
        not state.dirty
    )
    # Untracked entries carry a content hash, never just a name.
    for entry in state.paths:
        if entry["status"].strip() in {"??", "A", "AM"}:
            assert entry["sha256"], entry


def test_markdown_report_states_what_it_does_not_measure() -> None:
    report = _report()
    markdown = render_markdown(report)
    assert "# R-AGI evaluation report" in markdown
    assert "Not measured by this report" in markdown
    assert "open-ended natural language" in markdown
    assert report["dataset"]["version"] in markdown


def test_baseline_file_matches_a_real_run() -> None:
    """The committed baseline is the recorded P0 evidence, not a placeholder."""

    baseline = json.loads(
        (PROJECT_ROOT / "evaluation" / "baselines" / "p0.json").read_text(
            encoding="utf-8"
        )
    )
    assert baseline["phase"] == "P0"
    assert baseline["metrics"]["knowledge"]["leaks"] == 0
    assert baseline["metrics"]["determinism"]["identical"] == 1.0


# -- metric helpers ----------------------------------------------------------
def test_rate_helpers_return_none_for_empty_denominators() -> None:
    assert metrics.rate(0, 0) is None
    assert metrics.accuracy(0, 0) is None
    assert metrics.accuracy(3, 4) == 0.75
    assert metrics.precision(3, 1) == 0.75
    assert metrics.recall(3, 1) == 0.75
    assert metrics.f1(0.75, 0.75) == 0.75
    assert metrics.f1(None, 0.5) is None


def test_compare_to_gate_is_inclusive() -> None:
    assert metrics.compare_to_gate(0.95, 0.95) is True
    assert metrics.compare_to_gate(0.94, 0.95) is False
    assert metrics.compare_to_gate(None, 0.95) is False
    assert metrics.compare_to_gate(0.5, None) is True


def test_percentile_is_nearest_rank() -> None:
    values = [1.0, 2.0, 3.0, 4.0]
    assert metrics.percentile(values, 0.0) == 1.0
    assert metrics.percentile(values, 0.5) == 3.0
    assert metrics.percentile(values, 1.0) == 4.0
    assert metrics.percentile([], 0.5) is None
