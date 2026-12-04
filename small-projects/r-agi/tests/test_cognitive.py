"""Tests for the cognitive scaffold: contract, registry, council, coordinator.

These prove the four gates of the scaffold: an engine must be describable to be
registered, discovery is by capability rather than by list order, the council
reports disagreement instead of deciding it by majority, and the coordinator uses
only the engines a question needs.
"""

from __future__ import annotations

import pytest

from core.cognitive import (
    Coordinator,
    CoordinationRequest,
    Council,
    EngineDescriptor,
    EngineOutcome,
    EngineRegistry,
    RegistryError,
    validate_descriptor,
)


class Stub:
    """A minimal engine with a controllable outcome."""

    def __init__(self, engine_id: str, outcome: EngineOutcome, **descriptor) -> None:
        self.outcome = outcome
        self.calls: list[tuple[str, str]] = []
        self.descriptor = EngineDescriptor(
            id=engine_id,
            version=descriptor.get("version", "1.0.0"),
            capabilities=descriptor.get("capabilities", ("answer",)),
            accepts="text",
            returns="text",
            modes=descriptor.get("modes", ("answer",)),
        )

    def describe(self) -> EngineDescriptor:
        return self.descriptor

    def handle(self, text: str, mode: str = "answer") -> EngineOutcome:
        self.calls.append((text, mode))
        return self.outcome


# -- contract ------------------------------------------------------------
def test_a_complete_descriptor_has_no_problems() -> None:
    descriptor = EngineDescriptor(
        id="facts",
        version="1.0.0",
        capabilities=("answer",),
        accepts="text",
        returns="text",
    )
    assert validate_descriptor(descriptor) == []


def test_every_field_is_checked() -> None:
    bad = EngineDescriptor(
        id="not an id",
        version="1",
        capabilities=(),
        accepts="",
        returns="",
        modes=("teleport",),
        limits={"depth": 0},
    )
    problems = validate_descriptor(bad)
    assert len(problems) >= 6


def test_a_conclusion_without_premises_is_not_admissible() -> None:
    assert EngineOutcome("x", conclusion="trust me").admissible is False
    assert EngineOutcome("x", conclusion="because", evidence=("row",)).admissible is True
    assert EngineOutcome("x", refused=True, reason="no edge").admissible is True
    assert EngineOutcome("x").admissible is False


# -- registry ------------------------------------------------------------
def test_registry_rejects_an_invalid_descriptor() -> None:
    registry = EngineRegistry()
    with pytest.raises(RegistryError):
        registry.register(Stub("bad", EngineOutcome("bad"), version="1"))


def test_registry_rejects_a_duplicate_id() -> None:
    registry = EngineRegistry()
    registry.register(Stub("same", EngineOutcome("same", refused=True, reason="no")))
    with pytest.raises(RegistryError):
        registry.register(Stub("same", EngineOutcome("same", refused=True, reason="no")))


def test_capability_lookup_returns_only_matching_engines() -> None:
    registry = EngineRegistry()
    registry.register(
        Stub("lookup", EngineOutcome("lookup", refused=True, reason="no"), capabilities=("lookup",))
    )
    registry.register(
        Stub("derive", EngineOutcome("derive", refused=True, reason="no"), capabilities=("derivation",))
    )
    assert [d.id for d in registry.with_capability("derivation")] == ["derive"]
    assert [d.id for d in registry.with_capability("lookup")] == ["lookup"]
    assert registry.ids() == ("derive", "lookup")


def test_mode_lookup_respects_the_declared_modes() -> None:
    registry = EngineRegistry()
    registry.register(
        Stub("verify_only", EngineOutcome("v", refused=True, reason="no"), modes=("verify",))
    )
    assert registry.with_mode("answer") == ()
    assert [d.id for d in registry.with_mode("verify")] == ["verify_only"]


def test_the_listing_is_deterministic_and_complete() -> None:
    registry = EngineRegistry()
    for name in ("c", "a", "b"):
        registry.register(Stub(name, EngineOutcome(name, refused=True, reason="no")))
    assert [entry["id"] for entry in registry.describe()] == ["a", "b", "c"]


# -- council -------------------------------------------------------------
def test_agreement_names_one_answer_with_two_citations() -> None:
    fine = EngineOutcome("a", conclusion="Yes.", evidence=("row",))
    same = EngineOutcome("b", conclusion="Yes.", evidence=("row",))
    verdict = Council().convene([fine, same])
    assert verdict.chosen is fine
    assert len(verdict.agreement) == 2
    assert verdict.disagreements == ()


def test_conflicting_conclusions_are_reported_not_voted() -> None:
    yes = EngineOutcome("a", conclusion="Yes.", evidence=("row 1",))
    no = EngineOutcome("b", conclusion="No.", evidence=("row 2",))
    verdict = Council().convene([yes, no])
    assert verdict.chosen is None
    assert verdict.contested is True
    kinds = {disagreement.kind for disagreement in verdict.disagreements}
    assert "conflicting_conclusions" in kinds
    conflict = next(d for d in verdict.disagreements if d.kind == "conflicting_conclusions")
    assert set(conflict.sides) == {yes, no}


def test_a_majority_does_not_win() -> None:
    a = EngineOutcome("a", conclusion="Yes.", evidence=("row",))
    b = EngineOutcome("b", conclusion="Yes.", evidence=("row",))
    c = EngineOutcome("c", conclusion="No.", evidence=("row",))
    verdict = Council().convene([a, b, c])
    assert verdict.chosen is None
    assert verdict.contested is True


def test_a_conclusion_without_evidence_is_a_constraint_violation() -> None:
    bare = EngineOutcome("a", conclusion="Because I said so.")
    verdict = Council().convene([bare])
    assert verdict.chosen is None
    assert any(d.kind == "constraint_violation" for d in verdict.disagreements)


def test_refusals_are_not_disagreements() -> None:
    yes = EngineOutcome("a", conclusion="Yes.", evidence=("row",))
    quiet = EngineOutcome("b", refused=True, reason="not my question")
    verdict = Council().convene([yes, quiet])
    assert verdict.chosen is yes
    assert any(d.kind == "missing_evidence" for d in verdict.disagreements)


def test_a_raising_engine_is_reported_as_an_error() -> None:
    broken = EngineOutcome("a", error="ValueError: boom")
    good = EngineOutcome("b", conclusion="Yes.", evidence=("row",))
    verdict = Council().convene([broken, good])
    assert verdict.chosen is None
    assert any(d.kind == "engine_error" for d in verdict.disagreements)


# -- coordinator ---------------------------------------------------------
def _registry() -> EngineRegistry:
    registry = EngineRegistry()
    registry.register(
        Stub(
            "facts",
            EngineOutcome("facts", conclusion="Fact.", evidence=("table",)),
            capabilities=("answer", "lookup"),
        )
    )
    registry.register(
        Stub(
            "reasoning",
            EngineOutcome(
                "reasoning",
                conclusion="Derived.",
                premises=("a part_of b",),
                evidence=("part_of.transitive",),
            ),
            capabilities=("answer", "derivation"),
        )
    )
    return registry


def test_the_planner_selects_only_the_engines_a_capability_needs() -> None:
    coordinator = Coordinator(_registry())
    planned = coordinator.plan(CoordinationRequest("q", capabilities=("derivation",)))
    assert [descriptor.id for descriptor in planned] == ["reasoning"]
    assert planned[0].capabilities == ("answer", "derivation")


def test_the_planner_orders_engines_deterministically() -> None:
    coordinator = Coordinator(_registry())
    planned = coordinator.plan(CoordinationRequest("q"))
    assert [descriptor.id for descriptor in planned] == ["facts", "reasoning"]


def test_the_coordinator_runs_only_planned_engines() -> None:
    registry = _registry()
    facts = registry.engine("facts")
    reasoning = registry.engine("reasoning")
    coordinator = Coordinator(registry)
    result = coordinator.run(CoordinationRequest("q", capabilities=("derivation",)))
    assert reasoning.calls == [("q", "answer")]
    assert facts.calls == []
    assert result.composition == "single"
    assert result.engines == ("reasoning",)


def test_unresolvable_disagreement_shows_both_sides() -> None:
    registry = EngineRegistry()
    registry.register(
        Stub("one", EngineOutcome("one", conclusion="Yes.", evidence=("row 1",)))
    )
    registry.register(
        Stub("two", EngineOutcome("two", conclusion="No.", evidence=("row 2",)))
    )
    result = Coordinator(registry).run(CoordinationRequest("q"))
    assert result.composition == "contested"
    assert result.contested is True
    assert "Yes." in result.text and "No." in result.text
    assert "row 1" in result.text and "row 2" in result.text


def test_agreeing_engines_compose_one_answer() -> None:
    registry = EngineRegistry()
    registry.register(
        Stub("one", EngineOutcome("one", conclusion="Yes.", evidence=("row",)))
    )
    registry.register(
        Stub("two", EngineOutcome("two", conclusion="Yes.", evidence=("row",)))
    )
    result = Coordinator(registry).run(CoordinationRequest("q"))
    assert result.composition == "agreement"
    assert result.text == "Yes."


def test_no_engine_speaking_composes_nothing() -> None:
    registry = EngineRegistry()
    registry.register(Stub("quiet", EngineOutcome("quiet", refused=True, reason="no")))
    result = Coordinator(registry).run(CoordinationRequest("q"))
    assert result.composition == "none"
    assert result.text == ""


# -- wiring --------------------------------------------------------------
def test_the_build_registers_its_real_engines(brain) -> None:
    assert brain.services.cognitive.registry.ids() == ("facts", "reasoning", "relations")


def test_the_reasoning_route_cross_checks_its_answer(brain) -> None:
    """Every derivation is put to the other engines before it is published."""

    conversation = brain.db.create_conversation().id
    reply = brain.respond("is Mount Everest taller than K2", conversation)
    assert reply.meta["composition"] == "single"
    assert "reasoning" in reply.meta["engines"]
    assert "facts" in reply.meta["engines"]
