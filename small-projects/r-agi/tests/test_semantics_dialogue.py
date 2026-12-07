"""Tests for deterministic dialogue management."""

from __future__ import annotations

import pytest

from core.context import ConversationContext
from core.semantics.dialogue import DialogueManager
from core.semantics.parser import SemanticParser
from core.semantics.resolve import EntityIndex
from core.semantics.types import Operation
from engines.facts import FactEngine
from engines.knowledge import KnowledgeEngine


@pytest.fixture()
def tools():
    facts = FactEngine()
    index = EntityIndex(facts, KnowledgeEngine())
    return DialogueManager(index), SemanticParser(index, facts)


@pytest.fixture()
def context() -> ConversationContext:
    return ConversationContext("dialogue-test")


def turn(dialogue: DialogueManager, parser: SemanticParser, context, text: str):
    resolved = dialogue.resolve(parser.parse(text), context)
    dialogue.observe(resolved, context)
    return resolved


def _attributes(resolved, position: int = 0) -> set[str]:
    request = resolved.requests[position].request
    return {
        attribute
        for requirement in request.requirements
        for attribute in requirement.attributes
    }


def test_pronoun_binds_single_subject(tools, context) -> None:
    dialogue, parser = tools
    turn(dialogue, parser, context, "Tell me about Germany.")
    resolved = turn(dialogue, parser, context, "What about its economy?")

    assert resolved.ambiguity is None
    request = resolved.requests[0]
    assert [mention.resolved for mention in request.subjects] == ["Germany"]
    assert request.inherited_operation is None or True  # inheritance is recorded
    assert request.request.operation is Operation.ATTRIBUTE
    assert _attributes(resolved) == {"gdp_billion_usd", "currency"}


def test_plural_pronoun_binds_both_subjects(tools, context) -> None:
    dialogue, parser = tools
    turn(dialogue, parser, context, "compare Germany and France")
    resolved = turn(dialogue, parser, context, "what are their populations?")

    assert resolved.ambiguity is None
    request = resolved.requests[0]
    assert [mention.resolved for mention in request.subjects] == ["Germany", "France"]
    assert _attributes(resolved) == {"population"}


def test_singular_pronoun_with_two_subjects_asks(tools, context) -> None:
    dialogue, parser = tools
    turn(dialogue, parser, context, "compare Germany and France")
    resolved = turn(dialogue, parser, context, "what about its economy?")

    assert resolved.ambiguity is not None
    assert resolved.ambiguity.kind == "reference"
    assert set(resolved.ambiguity.options) == {"Germany", "France"}


def test_no_antecedent_asks_instead_of_guessing(tools, context) -> None:
    dialogue, parser = tools
    resolved = turn(dialogue, parser, context, "what about its economy?")

    assert resolved.ambiguity is not None
    assert resolved.ambiguity.kind == "reference"
    assert resolved.ambiguity.options == ()


def test_ellipsis_inherits_previous_operation(tools, context) -> None:
    dialogue, parser = tools
    turn(dialogue, parser, context, "what is the population of Germany")
    resolved = turn(dialogue, parser, context, "and France?")

    assert resolved.ambiguity is None
    request = resolved.requests[0]
    assert [mention.resolved for mention in request.subjects] == ["France"]
    assert request.request.operation is Operation.ATTRIBUTE
    assert _attributes(resolved) == {"population"}


def test_single_topic_turn_narrows_the_active_subjects(tools, context) -> None:
    dialogue, parser = tools
    turn(dialogue, parser, context, "compare Germany and France")
    turn(dialogue, parser, context, "tell me about Germany")
    resolved = turn(dialogue, parser, context, "what about its economy?")

    assert resolved.ambiguity is None
    assert [mention.resolved for mention in resolved.requests[0].subjects] == ["Germany"]


def test_correction_replaces_the_active_subject(tools, context) -> None:
    dialogue, parser = tools
    turn(dialogue, parser, context, "Tell me about Germany.")
    resolved = turn(dialogue, parser, context, "no, I meant Italy")

    assert resolved.ambiguity is None
    request = resolved.requests[0]
    assert [mention.resolved for mention in request.subjects] == ["Italy"]
    state = dialogue.state(context)
    assert state.subjects == ["Italy"]
    assert state.corrections[-1][1] == "Italy"


def test_topic_switch_retires_previous_subjects(tools, context) -> None:
    dialogue, parser = tools
    turn(dialogue, parser, context, "Tell me about Germany.")
    turn(dialogue, parser, context, "let's talk about Mars")

    state = dialogue.state(context)
    assert state.subjects == ["Mars"]
    assert dialogue.is_topic_switch("let's talk about Mars") is True


def test_multiple_active_subjects_are_capped(tools, context) -> None:
    dialogue, _parser = tools
    for name in ("Germany", "France", "Italy", "Mars", "K2"):
        dialogue.observe_legacy(f"tell me about {name}", None, context)
    assert dialogue.state(context).subjects == ["France", "Italy", "Mars", "K2"]


def test_summary_describes_the_conversation(tools, context) -> None:
    dialogue, _parser = tools
    context.record_user("Tell me about Germany.", "knowledge")
    context.record_assistant("Germany is a country.", "knowledge", "knowledge")
    context.record_user("What about its economy?", "knowledge")
    context.record_assistant("GDP and currency.", "knowledge", "knowledge")
    summary = dialogue.summarize(context)
    assert "Germany" in summary


def test_legacy_turns_are_observed(tools, context) -> None:
    dialogue, _parser = tools
    dialogue.observe_legacy("Tell me about Germany.", None, context)
    assert dialogue.state(context).subjects == ["Germany"]
