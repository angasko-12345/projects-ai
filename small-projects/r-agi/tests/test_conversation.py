"""Tests for the static conversational content and its selection rules."""

from __future__ import annotations

import pytest

from core.personality import Personality
from engines.conversation import JOKES, RIDDLES, ConversationEngine
from engines.knowledge import KnowledgeEngine


@pytest.fixture()
def conversation() -> ConversationEngine:
    return ConversationEngine(
        Personality(3, seed=7),
        KnowledgeEngine(),
        seed=7,
    )


def test_content_counts_and_unique_ids() -> None:
    assert len(JOKES) >= 24
    assert len(RIDDLES) >= 16
    assert len({joke.id for joke in JOKES}) == len(JOKES)
    assert len({riddle.id for riddle in RIDDLES}) == len(RIDDLES)


def test_every_riddle_accepts_its_solution(conversation: ConversationEngine) -> None:
    for riddle in RIDDLES:
        assert conversation.check_riddle_answer(riddle.solution, riddle), riddle.id
        assert conversation.get_riddle(riddle.id) == riddle
        assert riddle.hint


def test_smalltalk_topics(conversation: ConversationEngine) -> None:
    assert "adenosine" in conversation.smalltalk("I love coffee")
    assert "Momentum is cheaper" in conversation.smalltalk("I have a deadline tomorrow")
    assert "someone you trust" in conversation.smalltalk("I feel lonely")
    assert "Active recall" in conversation.smalltalk("I'm learning Python")
    assert "no window" in conversation.smalltalk("It's raining")
    assert "keeps you listening" in conversation.smalltalk("This album is excellent")


def test_smalltalk_uses_whole_words(conversation: ConversationEngine) -> None:
    # "instead" contains the letters of "tea"; it must not trigger the coffee reply.
    response = conversation.smalltalk("I went instead")
    assert "adenosine" not in response


def test_capabilities_cover_new_domains(conversation: ConversationEngine) -> None:
    text = conversation.capabilities()
    for domain in ("geography", "arts", "health", "mathematics", "computing"):
        assert domain in text


def test_identity_is_explicit_about_no_model(conversation: ConversationEngine) -> None:
    identity = conversation.identity()
    assert "no language model" in identity.lower()
    assert "rule-based" in identity.lower()
