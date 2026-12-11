"""Tests for deterministic execution of resolved semantic requests."""

from __future__ import annotations

import pytest

from core.context import ConversationContext
from core.memory import MemoryManager
from core.semantics.dialogue import DialogueManager
from core.semantics.execute import SemanticExecutor, SemanticServices
from core.semantics.parser import SemanticParser
from core.semantics.resolve import EntityIndex
from core.semantics.types import Status
from engines.facts import FactEngine
from engines.knowledge import KnowledgeEngine
from engines.mathematics import MathEngine
from features.documents import DocumentReader


@pytest.fixture()
def tools(database):
    facts = FactEngine()
    knowledge = KnowledgeEngine()
    index = EntityIndex(facts, knowledge)
    services = SemanticServices(
        facts=facts,
        knowledge=knowledge,
        documents=DocumentReader(),
        memory=MemoryManager(database),
        math=MathEngine(),
        diagnostics_snapshot=lambda: None,
        active_document=lambda context: None,
        document_records=lambda: [],
        conversation_summary=lambda context: "Conversation so far: two questions.",
    )
    return SemanticExecutor(services), DialogueManager(index), SemanticParser(index, facts)


@pytest.fixture()
def context() -> ConversationContext:
    return ConversationContext("execution-test")


def run(tools, text: str, context):
    executor, dialogue, parser = tools
    resolved = dialogue.resolve(parser.parse(text), context)
    assert resolved.ambiguity is None, resolved.ambiguity
    return executor.execute(resolved, context)


def test_compare_produces_a_table(tools, context) -> None:
    (outcome,) = run(tools, "compare Germany and France economically", context)
    assert outcome.status is Status.OK
    assert outcome.columns == ("Metric", "Germany", "France")
    labels = [row[0] for row in outcome.rows]
    assert "GDP (nominal)" in labels
    assert "Currency" in labels
    assert outcome.sources and outcome.sources[0].kind == "fact"


def test_compare_without_a_shared_metric_is_refused(tools, context) -> None:
    (outcome,) = run(tools, "compare Germany and Mount Everest", context)
    assert outcome.status is Status.UNSUPPORTED


def test_compare_missing_entity_asks(tools, context) -> None:
    (outcome,) = run(tools, "compare Germany and Narnia", context)
    assert outcome.status is Status.MISSING_INFO
    assert any("Narnia" in note for note in outcome.notes)


def test_attribute_reads_one_value(tools, context) -> None:
    (outcome,) = run(tools, "what is the population of France", context)
    assert outcome.status is Status.OK
    assert outcome.rows == (("Population", "about 68,400,000"),)


def test_attribute_not_tracked_is_reported(tools, context) -> None:
    (outcome,) = run(tools, "what is the currency of Mount Everest", context)
    assert outcome.rows[0][0] == "Currency"
    assert outcome.rows[0][1] == "not tracked"


def test_attribute_refuses_a_unit_it_cannot_convert(tools, context) -> None:
    # The fact path refuses this exact question (engines/facts.py); the
    # semantic path must not answer it while silently dropping "in feet".
    (outcome,) = run(tools, "what is the population of France in feet", context)
    assert outcome.status is Status.UNSUPPORTED
    assert outcome.rows == ()
    assert any("Population" in note and "feet" in note for note in outcome.notes)


def test_attribute_keeps_a_unit_it_can_convert(tools, context) -> None:
    (outcome,) = run(tools, "how tall is Everest in feet", context)
    assert outcome.status is Status.OK
    assert outcome.rows == (("Height", "29,031.7 feet"),)


def test_rank_two_entities(tools, context) -> None:
    (outcome,) = run(tools, "which is taller, Everest or K2", context)
    assert outcome.status is Status.OK
    assert "Mount Everest" in outcome.paragraph
    assert "K2" in outcome.paragraph
    assert outcome.bullets[0].startswith("**Mount Everest**")


def test_rank_scope_uses_the_fact_table(tools, context) -> None:
    (outcome,) = run(tools, "which country has the largest population in Europe", context)
    assert outcome.status is Status.OK
    assert outcome.bullets[0].startswith("**Russia**")


def test_conversion_reports_a_number(tools, context) -> None:
    (outcome,) = run(tools, "convert 3 km to miles", context)
    assert outcome.status is Status.OK
    assert outcome.numeric == pytest.approx(1.8641, abs=1e-3)


def test_chained_conversion_uses_the_previous_result(tools, context) -> None:
    first, second = run(tools, "convert 3 km to miles, then convert it to feet", context)
    assert first.status is Status.OK
    assert second.status is Status.OK
    assert second.numeric == pytest.approx(9842.5, abs=1.0)


def test_conversion_without_units_asks(tools, context) -> None:
    (outcome,) = run(tools, "convert km to miles", context)
    assert outcome.status is Status.MISSING_INFO


def test_list_sorted_by_metric(tools, context) -> None:
    (outcome,) = run(tools, "list the planets by size", context)
    assert outcome.status is Status.OK
    assert len(outcome.bullets) == 8
    assert outcome.bullets[0].startswith("**Jupiter**")


def test_unsupported_operation(tools, context) -> None:
    (outcome,) = run(tools, "translate this sentence", context)
    assert outcome.status is Status.UNSUPPORTED
    assert any("can't translate" in note for note in outcome.notes)


def test_recall_with_empty_memory_asks(tools, context) -> None:
    (outcome,) = run(tools, "what do you remember", context)
    assert outcome.status is Status.MISSING_INFO


def test_conversation_summary(tools, context) -> None:
    (outcome,) = run(tools, "summarize our conversation", context)
    assert outcome.status is Status.OK
    assert "Conversation so far" in outcome.paragraph


def test_calculation_uses_the_math_engine(tools, context) -> None:
    (outcome,) = run(tools, "calculate 12 * 3", context)
    assert outcome.status is Status.OK
    assert outcome.numeric == pytest.approx(36.0)


def test_negated_domain_is_excluded(tools, context) -> None:
    (outcome,) = run(tools, "compare Germany and France, not by population", context)
    assert outcome.status is Status.OK
    labels = [row[0] for row in outcome.rows]
    assert "Population" not in labels
    assert any("not" in note.lower() for note in outcome.notes)
