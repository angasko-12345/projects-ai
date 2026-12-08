"""Tests for NL-to-SymPy upgrades and deterministic compositional turns.

The held-out benchmark in ``evaluation/datasets/symbolic_compositional_holdout.jsonl``
is deliberately *not* declared in ``evaluation/datasets/manifest.json``: it
is not a runner suite, its cases must not be added to the knowledge base or
to any code constant, and this test reads the dataset only, running every
case through the public ``Brain.respond`` path. Expected values were
verified independently with SymPy while authoring (exact solutions,
solution sets and clause answers), then hardcoded in the dataset.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.compositional import split_clauses
from core.intent import Intent, IntentClassifier
from engines.mathematics import MathEngine, MathError

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BENCHMARK = (
    PROJECT_ROOT
    / "evaluation"
    / "datasets"
    / "symbolic_compositional_holdout.jsonl"
)


def _benchmark_cases() -> list[dict]:
    return [
        json.loads(line)
        for line in BENCHMARK.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


@pytest.fixture(scope="module")
def engine() -> MathEngine:
    return MathEngine()


# -- NL-to-SymPy phrasings ----------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("solve 2x + 1 = 5", "x = 2"),
        ("solve x^2 - 4 = 0", "x = -2, x = 2"),
        ("what is x if 3x = 12", "x = 4"),
        ("find x if x + 9 = 4", "x = -5"),
        ("solve x + y = 3 and x - y = 1", "x = 2, y = 1"),
        ("2x + y = 4, x - y = 1", "x = 5/3, y = 2/3"),
        ("evaluate 2x + 1 > 2", "x > 1/2"),
        ("solve 2x + 1 > 2", "x > 1/2"),
        ("solve x^2 - 4 <= 0", "-2 ≤ x ≤ 2"),
        ("evaluate 3 > 5", "That statement is false."),
        ("solve 5 >= 5", "That statement is true."),
        (
            "solve x + 1 = x + 1",
            "All real numbers are solutions (x ∈ ℝ): both sides are identical.",
        ),
        (
            "solve x + 1 = x + 2",
            "No solution — the solution set is empty (∅): "
            "the two sides always differ by -1.",
        ),
    ],
)
def test_symbolic_phrasings(engine: MathEngine, text: str, expected: str) -> None:
    assert engine.calculate(text).answer == expected


@pytest.mark.parametrize(
    "text",
    [
        "solve x + y > 3",
        "evaluate x + y > 2",
        "solve x + y = 3",
        "solve 2x =",
        "what is x if x + y = 3",
    ],
)
def test_ambiguous_math_is_refused_not_guessed(engine: MathEngine, text: str) -> None:
    with pytest.raises(MathError):
        engine.calculate(text)


def test_bare_system_is_routed_to_math() -> None:
    classifier = IntentClassifier()
    assert classifier.classify("2x + y = 4, x - y = 1").intent is Intent.MATH
    assert classifier.classify("what is x if 3x = 12").intent is Intent.MATH


# -- compositional splitter ---------------------------------------------------


def test_splitter_joins_on_and_and_semicolon_only_at_top_level() -> None:
    assert split_clauses("compute 2+3*4 and sqrt(16)") == (
        "compute 2+3*4",
        "sqrt(16)",
    )
    assert split_clauses("compute 2+3*4; sqrt(16)") == (
        "compute 2+3*4",
        "sqrt(16)",
    )
    # Commas and brackets inside a matrix are never a clause boundary.
    assert split_clauses("determinant of [[1, 2], [3, 4]] and compute 2+2") == (
        "determinant of [[1, 2], [3, 4]]",
        "compute 2+2",
    )


def test_splitter_declines_pronouns_dependents_and_runaway_counts() -> None:
    # A pronoun binds across the join, so the clause cannot stand alone.
    assert split_clauses("compute 2+2 and multiply it by 3") is None
    assert split_clauses("compute 2+2; then double the result") is None
    assert split_clauses("compute 2+2; then sqrt(16)") is None
    # Bounded: five parts is a paragraph, not a compound request.
    five = " and ".join(f"compute {n}" for n in range(5))
    assert split_clauses(five) is None
    # Unbalanced brackets and single requests are not decomposed.
    assert split_clauses("compute (2+2 and sqrt(16)") is None
    assert split_clauses("compute 2+2") is None


# -- brain-level compositional behaviour --------------------------------------


def test_system_joined_by_and_is_not_decomposed(brain, database) -> None:
    conversation_id = database.create_conversation().id
    reply = brain.respond("solve x + y = 3 and x - y = 1", conversation_id)
    assert reply.kind == "math"
    assert reply.meta.get("math_kind") == "solve_system"
    assert "compositional" not in reply.meta
    assert "x = 2, y = 1" in reply.text


def test_compound_math_turn_keeps_per_clause_provenance(brain, database) -> None:
    conversation_id = database.create_conversation().id
    reply = brain.respond("compute 2+3*4 and sqrt(16)", conversation_id)
    assert reply.kind == "math"
    assert reply.meta.get("clause_kinds") == ["math", "math"]
    assert [source.kind for source in reply.sources] == ["math", "math"]
    assert "14" in reply.text and "4" in reply.text


def test_pronoun_compound_turn_is_not_decomposed(brain, database) -> None:
    conversation_id = database.create_conversation().id
    reply = brain.respond("compute 2+2 and multiply it by 3", conversation_id)
    assert reply.kind == "error"
    assert "compositional" not in reply.meta


# -- held-out benchmark -------------------------------------------------------


def test_benchmark_dataset_is_well_formed() -> None:
    cases = _benchmark_cases()
    assert cases, "benchmark dataset is empty"
    ids = [case["id"] for case in cases]
    assert len(ids) == len(set(ids))
    for case in cases:
        assert case["input"].strip(), case["id"]
        expect = case["expect"]
        assert expect.get("contains"), f"{case['id']} asserts nothing"
        if expect.get("refused"):
            assert expect.get("kind_in"), f"{case['id']} refusal names no kinds"


def test_symbolic_compositional_holdout(brain, database) -> None:
    """Every held-out case through the public answer path, exactly as scored."""

    failures: list[str] = []
    for case in _benchmark_cases():
        expect = case["expect"]
        conversation_id = database.create_conversation().id
        reply = brain.respond(case["input"], conversation_id)
        label = f"{case['id']} ({case['input']!r})"
        if expect.get("refused"):
            if reply.kind not in expect["kind_in"]:
                failures.append(
                    f"{label}: kind {reply.kind!r} not in {expect['kind_in']!r}: "
                    f"{reply.text[:200]!r}"
                )
                continue
        elif expect.get("kind") is not None and reply.kind != expect["kind"]:
            failures.append(
                f"{label}: kind {reply.kind!r} != {expect['kind']!r}: "
                f"{reply.text[:200]!r}"
            )
            continue
        for fragment in expect.get("contains", []):
            if fragment not in reply.text:
                failures.append(f"{label}: reply is missing {fragment!r}")
        for key, value in expect.get("meta", {}).items():
            if reply.meta.get(key) != value:
                failures.append(
                    f"{label}: meta[{key!r}] = {reply.meta.get(key)!r} != {value!r}"
                )
        source_kinds = [source.kind for source in reply.sources]
        for wanted in expect.get("sources_include", []):
            if wanted not in source_kinds:
                failures.append(
                    f"{label}: sources {source_kinds!r} lack kind {wanted!r}"
                )
    assert failures == [], "\n".join(failures)
