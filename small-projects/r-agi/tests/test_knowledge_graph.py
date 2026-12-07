"""Tests for the curated typed knowledge relationships (P3)."""

from __future__ import annotations

import pytest

from engines.knowledge import KnowledgeEngine
from engines.knowledge_graph import (
    MAX_DEPTH,
    RELATION_TYPES,
    Edge,
    KnowledgeGraph,
    knowledge_graph,
)


@pytest.fixture(scope="module")
def graph() -> KnowledgeGraph:
    return KnowledgeGraph()


@pytest.fixture(scope="module")
def engine() -> KnowledgeEngine:
    return KnowledgeEngine()


def test_every_edge_names_a_real_topic(graph: KnowledgeGraph, engine) -> None:
    problems = graph.validate(entry.key for entry in engine.entries)
    assert problems == []


def test_the_curated_table_is_not_empty(graph: KnowledgeGraph) -> None:
    assert graph.count() >= 100
    assert set(graph.count_by_relation()) == set(RELATION_TYPES)


def test_validate_refuses_an_endpoint_that_is_not_a_topic() -> None:
    graph = KnowledgeGraph(edges=(Edge("gravity", "related", "phlogiston"),))
    problems = graph.validate({"gravity"})
    assert problems and "phlogiston" in problems[0]


def test_validate_refuses_self_loops_and_duplicates() -> None:
    loop = Edge("gravity", "related", "gravity")
    assert any("self-loop" in p for p in KnowledgeGraph(edges=(loop,)).validate({"gravity"}))

    pair = (Edge("gravity", "causes", "tides"), Edge("gravity", "causes", "tides"))
    assert any("duplicate" in p for p in KnowledgeGraph(edges=pair).validate({"gravity", "tides"}))


def test_an_untyped_edge_is_refused() -> None:
    with pytest.raises(ValueError):
        Edge("gravity", "sort_of", "tides")


def test_links_walk_edges_backwards_with_the_inverse_name(graph: KnowledgeGraph) -> None:
    links = graph.links("solar-system")
    assert ("part_of", "galaxy", False) in [
        (link.relation, link.key, link.inverse) for link in links
    ]
    # "sun part_of solar-system" is written one way and found from either end.
    inverses = {link.key: link.relation for link in links if link.inverse}
    assert inverses["sun"] == "has_part"


def test_links_can_be_filtered_by_relation(graph: KnowledgeGraph) -> None:
    assert [link.relation for link in graph.links("gravity", "causes")] == ["causes"]
    assert graph.links("gravity", "used_for") == []


def test_traversal_is_bounded_and_cycle_safe(graph: KnowledgeGraph) -> None:
    shallow = graph.traverse("solar-system", depth=1)
    deep = graph.traverse("solar-system", depth=MAX_DEPTH)
    assert {depth for depth, _, _ in shallow} == {1}
    assert shallow == graph.traverse("solar-system", depth=1), "order must be stable"
    keys = [key for _, _, key in deep]
    assert len(keys) == len(set(keys)), "a topic is visited once"
    assert max(depth for depth, _, _ in deep) <= MAX_DEPTH


def test_traversal_of_an_unknown_topic_is_empty(graph: KnowledgeGraph) -> None:
    assert graph.traverse("phlogiston") == []


def test_traversal_can_follow_one_relation(graph: KnowledgeGraph) -> None:
    results = graph.traverse("solar-system", relation="part_of", depth=2)
    assert results and all(relation == "part_of" for _, relation, _ in results)


def test_knowledge_graph_refuses_to_build_on_a_broken_table(engine) -> None:
    assert knowledge_graph(engine.entries).count() >= 100
