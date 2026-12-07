"""Tests for the inference additions: backward proofs, contradictions, metrics."""

from __future__ import annotations

from engines.facts import FactEngine
from engines.knowledge_graph import KnowledgeGraph
from engines.reasoning import FactStore, ReasoningEngine, TypedFact
from engines.reasoning.backward import BackwardReasoner
from engines.reasoning.rules_builtin import BUILT_IN_RULES, INDIRECT_CAUSES


def _chain_store() -> FactStore:
    # Deliberately *not* closed forward: this is the raw curated data.
    return FactStore(
        [
            TypedFact("cell", "part_of", "plant", source="knowledge_graph"),
            TypedFact("plant", "part_of", "ecology", source="knowledge_graph"),
        ]
    )


# -- backward chaining ------------------------------------------------------
def test_backward_proof_of_two_raw_edges() -> None:
    prover = BackwardReasoner(_chain_store(), BUILT_IN_RULES)
    proof = prover.prove("cell", "part_of", "ecology")
    assert proof is not None
    assert proof[-1].conclusion.describe() == "cell part_of ecology"
    assert proof[-1].premises[0].describe() == "cell part_of plant"
    assert proof[-1].premises[1].describe() == "plant part_of ecology"


def test_backward_proof_of_an_indirect_cause() -> None:
    store = FactStore(
        [
            TypedFact("war", "causes", "inflation", source="knowledge_graph"),
            TypedFact("inflation", "causes", "unrest", source="knowledge_graph"),
        ]
    )
    proof = BackwardReasoner(store, BUILT_IN_RULES).prove(
        "war", INDIRECT_CAUSES, "unrest"
    )
    assert proof is not None
    assert proof[-1].rule == "causes.transitive"
    assert proof[-1].premises[1].describe() == "inflation causes unrest"


def test_backward_search_refuses_a_missing_link() -> None:
    prover = BackwardReasoner(_chain_store(), BUILT_IN_RULES)
    assert prover.prove("cell", "part_of", "geology") is None


def test_backward_search_respects_its_depth_cap() -> None:
    store = FactStore(
        [
            TypedFact("a", "part_of", "b", source="knowledge_graph"),
            TypedFact("b", "part_of", "c", source="knowledge_graph"),
            TypedFact("c", "part_of", "d", source="knowledge_graph"),
        ]
    )
    assert BackwardReasoner(store, BUILT_IN_RULES, max_depth=1).prove(
        "a", "part_of", "d"
    ) is None
    assert BackwardReasoner(store, BUILT_IN_RULES, max_depth=4).prove(
        "a", "part_of", "d"
    ) is not None


def test_backward_search_terminates_on_a_cycle() -> None:
    store = FactStore(
        [
            TypedFact("a", "part_of", "b", source="knowledge_graph"),
            TypedFact("b", "part_of", "a", source="knowledge_graph"),
        ]
    )
    assert BackwardReasoner(store, BUILT_IN_RULES).prove("a", "part_of", "a") is None


# -- contradictions --------------------------------------------------------
def test_a_conflicting_fact_refuses_the_comparison() -> None:
    engine = ReasoningEngine(KnowledgeGraph(), FactEngine())
    engine.store.add(
        TypedFact("Mount Everest", "height_m", "9000", numeric=9000.0, source="facts")
    )
    answer = engine.answer("is Mount Everest taller than K2")
    assert answer is not None
    assert answer.kind == "refused"
    assert "disagree" in answer.text
    assert engine.contradictions


def test_a_consistent_engine_reports_no_contradictions() -> None:
    engine = ReasoningEngine(KnowledgeGraph(), FactEngine())
    assert engine.contradictions == []


# -- metrics ---------------------------------------------------------------
def test_metrics_describe_the_loaded_knowledge() -> None:
    engine = ReasoningEngine(KnowledgeGraph(), FactEngine())
    metrics = engine.metrics()
    assert metrics["facts"] == len(engine.store)
    assert metrics["derivations"] == len(engine.derivations)
    assert metrics["rules"] == len(BUILT_IN_RULES)
    assert metrics["contradictions"] == 0
    assert metrics["iterations"] >= 1
