"""Shape tests for the parity corpus and its golden replies (P1).

The comparison itself runs in `evaluation.runner --suite parity`; these tests
guard the artefact: enough coverage, unique ids, and a golden file that covers
exactly the corpus that exists.
"""

from __future__ import annotations

import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORPUS = PROJECT_ROOT / "evaluation" / "datasets" / "parity.jsonl"
GOLDEN = PROJECT_ROOT / "evaluation" / "baselines" / "parity.json"
MANIFEST = PROJECT_ROOT / "evaluation" / "datasets" / "manifest.json"

REPLY_FIELDS = ("text", "kind", "action", "persist", "image_path", "meta")


def _corpus() -> list[dict]:
    text = CORPUS.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _golden() -> dict:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def test_corpus_has_at_least_120_utterances() -> None:
    utterances = sum(len(case["turns"]) for case in _corpus())
    assert utterances >= 120, f"parity corpus covers only {utterances} utterances"


def test_case_ids_are_unique_and_turns_are_present() -> None:
    cases = _corpus()
    ids = [case["id"] for case in cases]
    assert len(ids) == len(set(ids))
    for case in cases:
        assert case["turns"], f"{case['id']} has no turns"
        assert all(isinstance(turn, str) for turn in case["turns"])


def test_golden_covers_exactly_the_corpus() -> None:
    golden = _golden()
    assert set(golden["cases"]) == {case["id"] for case in _corpus()}


def test_golden_replies_are_complete() -> None:
    for case_id, turns in _golden()["cases"].items():
        for turn in turns:
            for name in REPLY_FIELDS:
                assert name in turn, f"{case_id} is missing {name}"


def test_golden_records_where_it_came_from() -> None:
    golden = _golden()
    assert golden["source"], "the golden file must name its source implementation"
    assert "refactor" in golden["note"].lower()
    assert golden["ignored_meta_keys"] == ["timings"]


def test_the_parity_gate_requires_perfect_identity() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert manifest["gates"]["parity"]["identical"]["min"] == 1.0
    assert manifest["gates"]["parity"]["utterances"]["min"] >= 120
    assert manifest["suites"]["parity"]["format"] == "parity_v1"
