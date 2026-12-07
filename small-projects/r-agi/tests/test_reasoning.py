"""Tests for the U6 reasoning engine: chaining, caps, refusals and citations.

The point of these tests is that a conclusion is *earned*: it has a rule, it has
premises that really are in the store, and when the premises are missing the
engine refuses instead of reporting the most plausible-sounding guess.
"""

from __future__ import annotations

import pytest

from core.answer import AssistantReply
from engines.facts import FactEngine
from engines.knowledge_graph import KnowledgeGraph
from engines.reasoning import (
    FactStore,
    Reasoner,
    ReasoningEngine,
    TypedFact,
    substitute,
    unify,
)
from engines.reasoning.explain import describe_derivation, trace_steps
from engines.reasoning.rules_builtin import BUILT_IN_RULES, INDIRECT_CAUSES, numeric_rules


@pytest.fixture(scope="module")
def engine() -> ReasoningEngine:
    return ReasoningEngine(KnowledgeGraph(), FactEngine())


# -- unification ---------------------------------------------------------
def test_unify_binds_variables_and_rejects_clashes() -> None:
    fact = TypedFact("cell", "part_of", "plant")
    assert unify(("?a", "part_of", "?b"), fact) == {"a": "cell", "b": "plant"}
    assert unify(("?a", "part_of", "?a"), fact) is None
    assert unify(("?a", "causes", "?b"), fact) is None


def test_substitute_fills_a_conclusion_pattern() -> None:
    assert substitute(("?a", "part_of", "?c"), {"a": "cell", "c": "ecology"}) == (
        "cell",
        "part_of",
        "ecology",
    )


# -- chaining ------------------------------------------------------------
def test_transitive_part_of_is_derived_with_premises() -> None:
    store = FactStore(
        [
            TypedFact("cell", "part_of", "plant", source="knowledge_graph"),
            TypedFact("plant", "part_of", "ecology", source="knowledge_graph"),
        ]
    )
    reasoner = Reasoner(store, BUILT_IN_RULES)
    derivations = reasoner.run()
    conclusions = {(d.conclusion.subject, d.conclusion.value) for d in derivations}
    assert ("cell", "ecology") in conclusions
    derived = next(d for d in derivations if d.conclusion.subject == "cell")
    assert derived.rule == "part_of.transitive"
    assert [premise.describe() for premise in derived.premises] == [
        "cell part_of plant",
        "plant part_of ecology",
    ]
    assert derived.depth == 1


def test_a_cycle_never_proves_that_a_thing_is_part_of_itself() -> None:
    store = FactStore(
        [
            TypedFact("a", "part_of", "b", source="knowledge_graph"),
            TypedFact("b", "part_of", "a", source="knowledge_graph"),
        ]
    )
    reasoner = Reasoner(store, BUILT_IN_RULES)
    reasoner.run()
    assert not any(
        derivation.conclusion.subject == derivation.conclusion.value
        for derivation in reasoner.derivations
    )


def test_causes_transitivity_keeps_a_separate_indirect_edge() -> None:
    store = FactStore(
        [
            TypedFact("war", "causes", "inflation", source="knowledge_graph"),
            TypedFact("inflation", "causes", "unrest", source="knowledge_graph"),
        ]
    )
    reasoner = Reasoner(store, BUILT_IN_RULES)
    reasoner.run()
    indirect = [d for d in reasoner.derivations if d.conclusion.attribute == INDIRECT_CAUSES]
    assert indirect and indirect[0].conclusion.subject == "war"
    assert indirect[0].conclusion.value == "unrest"


def test_the_fact_cap_truncates_and_says_so() -> None:
    seeds = [
        TypedFact(f"n{index}", "part_of", f"n{index + 1}", source="knowledge_graph")
        for index in range(12)
    ]
    store = FactStore(seeds, max_facts=15)
    reasoner = Reasoner(store, BUILT_IN_RULES)
    reasoner.run()
    assert reasoner.truncated is True
    assert len(store) <= 15


def test_the_iteration_cap_truncates_a_long_chain() -> None:
    seeds = [
        TypedFact(f"n{index}", "part_of", f"n{index + 1}", source="knowledge_graph")
        for index in range(6)
    ]
    store = FactStore(seeds)
    reasoner = Reasoner(store, BUILT_IN_RULES, max_iterations=1)
    reasoner.run()
    assert reasoner.truncated is True


def test_contradictions_are_reported_not_resolved() -> None:
    store = FactStore(
        [
            TypedFact("K2", "height_m", "8611", numeric=8611.0, source="facts"),
            TypedFact("K2", "height_m", "9000", numeric=9000.0, source="facts"),
        ]
    )
    reasoner = Reasoner(store, BUILT_IN_RULES)
    clashes = reasoner.contradictions()
    assert len(clashes) == 1
    assert {clashes[0][0].value, clashes[0][1].value} == {"8611", "9000"}


def test_multi_valued_attributes_are_not_contradictions() -> None:
    store = FactStore(
        [
            TypedFact("cell", "part_of", "plant", source="knowledge_graph"),
            TypedFact("cell", "part_of", "fungus", source="knowledge_graph"),
        ]
    )
    assert Reasoner(store, BUILT_IN_RULES).contradictions() == []


# -- answering -----------------------------------------------------------
def test_a_comparison_cites_both_numbers(engine: ReasoningEngine) -> None:
    answer = engine.answer("is Mount Everest taller than K2")
    assert answer is not None and answer.kind == "derived"
    assert answer.derivations[0].rule == "order.height_m"
    assert "8848.86" in answer.text and "8611" in answer.text
    assert answer.premises == ("Mount Everest height_m 8848.86", "K2 height_m 8611")


def test_a_false_comparison_says_no(engine: ReasoningEngine) -> None:
    answer = engine.answer("is K2 taller than Mount Everest")
    assert answer is not None and answer.text.startswith("**No.**")


def test_a_missing_attribute_is_refused(engine: ReasoningEngine) -> None:
    answer = engine.answer("is Jupiter older than Mars")
    assert answer is not None and answer.kind == "refused"
    assert answer.derivations == ()


def test_an_unknown_entity_is_not_guessed(engine: ReasoningEngine) -> None:
    answer = engine.answer("is blorptastic taller than K2")
    assert answer is not None and answer.kind == "unknown_entity"


def test_a_two_hop_chain_is_shown_step_by_step(engine: ReasoningEngine) -> None:
    answer = engine.answer("is a cell part of ecology")
    assert answer is not None and answer.kind == "derived"
    assert "cell part_of plant" in answer.text
    assert "plant part_of ecology" in answer.text


def test_related_is_not_promoted_to_causes(engine: ReasoningEngine) -> None:
    answer = engine.answer("does photosynthesis cause oxygen")
    assert answer is not None and answer.kind == "refused"


def test_a_count_is_labelled_as_a_sample(engine: ReasoningEngine) -> None:
    answer = engine.answer("how many mountains are there")
    assert answer is not None and answer.kind == "derived"
    assert "10" in answer.text and "sample" in answer.text


def test_an_unrecognised_shape_returns_none(engine: ReasoningEngine) -> None:
    assert engine.answer("what is the capital of France") is None


def test_every_derivation_can_be_explained(engine: ReasoningEngine) -> None:
    answer = engine.answer("does the industrial revolution cause climate change")
    assert answer is not None and answer.kind == "derived"
    steps = trace_steps(answer.derivations)
    assert len(steps) == len(answer.derivations)
    for (label, detail, data), derivation in zip(steps, answer.derivations, strict=True):
        assert label == derivation.rule
        assert detail == describe_derivation(derivation)
        assert data["depth"] == derivation.depth


def test_numeric_rules_only_cover_attributes_that_exist() -> None:
    rules = numeric_rules({"height_m", "not_a_number"})
    assert [rule.attribute for rule in rules] == ["height_m"]


def test_a_disabled_engine_claims_nothing(engine: ReasoningEngine) -> None:
    disabled = ReasoningEngine(engine.graph, engine.facts, enabled=False)
    assert disabled.answer("is Mount Everest taller than K2") is None


# -- routing -------------------------------------------------------------
def test_the_router_defers_on_an_unknown_entity(brain) -> None:
    reply: AssistantReply = brain.respond(
        "is blorptastic taller than K2", brain.db.create_conversation().id
    )
    assert reply.meta.get("reasoning") is None


def test_the_router_answers_and_cites_premises(brain) -> None:
    reply = brain.respond("is Mount Everest taller than K2", brain.db.create_conversation().id)
    assert reply.kind == "knowledge"
    assert reply.meta["reasoning"] == "derived"
    assert reply.meta["premises"] == ["Mount Everest height_m 8848.86", "K2 height_m 8611"]
    assert reply.trace and reply.trace[0].label == "order.height_m"
    assert any(source.name == "order.height_m" for source in reply.sources)
