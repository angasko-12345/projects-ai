"""U2: relationship questions answered from curated edges.

The invariant this file protects: **every relationship the assistant states is a
row in ``engines/knowledge_graph.py``**. The suite is checked here itself, so a
dataset case cannot smuggle in an edge the table does not contain, and an unknown
endpoint is refused rather than fuzzy-matched onto a real topic.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.brain import Brain
from database.database import Database
from engines.knowledge import KnowledgeEngine
from engines.knowledge_graph import KnowledgeGraph
from engines.relations import RelationshipEngine

DATASET = (
    Path(__file__).resolve().parents[1]
    / "evaluation"
    / "datasets"
    / "knowledge_relations.jsonl"
)


@pytest.fixture()
def engine() -> RelationshipEngine:
    graph = KnowledgeGraph()
    return RelationshipEngine(graph, KnowledgeEngine(graph=graph))


def _cases() -> list[dict]:
    return [
        json.loads(line)
        for line in DATASET.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_every_answer_edge_exists_in_the_curated_table(engine: RelationshipEngine) -> None:
    known = {edge.describe() for edge in engine.graph.edges}
    for case in _cases():
        answer = engine.answer(case["query"])
        assert answer is not None, case["id"]
        for edge in answer.meta.get("edges", []):
            assert edge in known, f"{case['id']} returned a fabricated edge: {edge}"


def test_the_dataset_answers_its_own_expectations(engine: RelationshipEngine) -> None:
    for case in _cases():
        answer = engine.answer(case["query"])
        expected = case["expect"]
        assert answer is not None, case["id"]
        assert answer.kind == expected["kind"], case["id"]
        for edge in expected.get("edges_include", []):
            assert edge in answer.meta.get("edges", []), case["id"]


@pytest.mark.parametrize(
    ("question", "kind"),
    [
        ("what causes tides", "answers"),
        ("what does gravity cause", "answers"),
        ("what is photosynthesis part of", "answers"),
        ("what is part of a plant", "answers"),
        ("what is related to gravity", "answers"),
        ("how are gravity and tides connected", "answers"),
    ],
)
def test_question_shapes(engine: RelationshipEngine, question: str, kind: str) -> None:
    answer = engine.answer(question)
    assert answer is not None
    assert answer.kind == kind


def test_an_unknown_endpoint_is_never_fuzzy_matched(engine: RelationshipEngine) -> None:
    # "blocs" is one letter from "black holes"; exact resolution must refuse it
    # rather than answer about a topic the user did not name.
    answer = engine.answer("what causes blocs")
    assert answer is not None
    assert answer.kind == "unknown_topic"


def test_no_edge_is_a_refusal_not_a_neighbour(engine: RelationshipEngine) -> None:
    answer = engine.answer("what causes photosynthesis")
    assert answer is not None
    assert answer.kind == "none"
    assert "no curated relationship" in answer.text.lower()
    assert answer.hops == ()


def test_two_real_topics_with_no_path_say_so(engine: RelationshipEngine) -> None:
    answer = engine.answer("how are gravity and quantum mechanics connected")
    assert answer is not None
    assert answer.kind == "no_path"


def test_the_walk_is_bounded(engine: RelationshipEngine) -> None:
    # Depth is clamped by KnowledgeGraph.MAX_DEPTH; the engine never asks for more
    # than two hops, so a distant pair cannot become a "connection".
    answer = engine.answer("how are tides and the arctic connected")
    assert answer is not None
    assert answer.kind == "no_path"


def test_a_non_relation_question_is_not_claimed(engine: RelationshipEngine) -> None:
    for question in ("what is gravity", "tell me a joke", "2+2", "what is an acid"):
        assert engine.answer(question) is None, question


def test_why_questions_are_not_hijacked(engine: RelationshipEngine) -> None:
    # The engine briefly owned every "why ..." question; it must not.
    assert engine.answer("why does the sea rise and fall twice a day") is None


def test_brain_answers_through_the_relations_route(
    brain: Brain, database: Database
) -> None:
    conversation = database.create_conversation().id
    reply = brain.respond("what causes tides", conversation)
    assert reply.kind == "knowledge"
    assert reply.meta["relations"] == "answers"
    assert "gravity causes tides" in reply.meta["edges"]
    # Provenance: the subject is cited, and every hop carries the curated row.
    assert any(source.kind == "rule" for source in reply.sources)
    assert any(source.name == "gravity causes tides" for source in reply.sources)


def test_the_route_flag_turns_it_off(brain: Brain, database: Database) -> None:
    conversation = database.create_conversation().id
    brain.services.flags["relations"] = False
    try:
        reply = brain.respond("what causes tides", conversation)
    finally:
        brain.services.flags["relations"] = True
    assert "relations" not in reply.meta


def test_a_plain_topic_question_is_untouched(brain: Brain, database: Database) -> None:
    conversation = database.create_conversation().id
    reply = brain.respond("what is gravity", conversation)
    assert reply.kind == "knowledge"
    assert "relations" not in reply.meta
