"""Fixed-set evaluation for knowledge resolution quality."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engines.knowledge import KnowledgeEngine, KnowledgeEntry, LookupResult

_DATA = Path(__file__).parent / "data" / "knowledge_eval.json"


@pytest.fixture(scope="module")
def knowledge() -> KnowledgeEngine:
    return KnowledgeEngine()


@pytest.fixture(scope="module")
def evaluation() -> dict[str, list[dict[str, str]] | list[str]]:
    return json.loads(_DATA.read_text(encoding="utf-8"))


def test_known_question_accuracy(
    knowledge: KnowledgeEngine,
    evaluation: dict[str, list[dict[str, str]] | list[str]],
) -> None:
    questions = evaluation["known"]
    hits = 0
    misses: list[str] = []
    for item in questions:
        assert isinstance(item, dict)
        result = knowledge.resolve(item["query"])
        if result.entry is not None and result.entry.title == item["expected"]:
            hits += 1
        else:
            title = result.entry.title if result.entry else None
            misses.append(f"{item['query']!r}: expected {item['expected']!r}, got {title!r}")

    accuracy = hits / len(questions)
    print(f"knowledge top-1 accuracy: {hits}/{len(questions)} ({accuracy:.1%})")
    assert accuracy >= 0.95, "\n".join(misses)


def test_unknown_questions_fall_back(
    knowledge: KnowledgeEngine,
    evaluation: dict[str, list[dict[str, str]] | list[str]],
) -> None:
    unknown = 0
    leaks: list[str] = []
    for question in evaluation["unknown"]:
        result = knowledge.resolve(question)
        if result.entry is None:
            unknown += 1
        else:
            leaks.append(f"{question!r}: incorrectly matched {result.entry.title!r}")
    print(f"unknown rejection: {unknown}/{len(evaluation['unknown'])}")
    assert not leaks, "\n".join(leaks)


def test_exact_topic_has_full_confidence(knowledge: KnowledgeEngine) -> None:
    result = knowledge.resolve("photosynthesis")
    assert isinstance(result, LookupResult)
    assert result.entry is not None
    assert result.entry.title == "Photosynthesis"
    assert result.confidence == 1.0
    assert not result.ambiguous


def test_ambiguous_query_exposes_close_choices() -> None:
    entries = (
        KnowledgeEntry("alpha", "Alpha", "Alpha is one test topic.", ("shared",), ("test",)),
        KnowledgeEntry("beta", "Beta", "Beta is another test topic.", ("shared",), ("test",)),
    )
    result = KnowledgeEngine(entries=entries).resolve("what is shared")
    assert result.entry is not None
    assert result.ambiguous
    assert result.confidence <= 0.55
    assert {entry.key for entry in result.alternatives} == {"beta"}
