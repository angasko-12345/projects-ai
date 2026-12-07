"""End-to-end tests for the semantic layer inside the brain."""

from __future__ import annotations

import pytest

from core.brain import Brain
from database.database import Database


@pytest.fixture()
def conversation(database: Database):
    return database.create_conversation().id


def ask(brain: Brain, conversation_id: str, text: str):
    return brain.respond(text, conversation_id)


def test_required_example_is_fully_answered(brain: Brain, conversation) -> None:
    reply = ask(
        brain,
        conversation,
        "Compare Germany and France economically, and tell me which has a larger population.",
    )
    text = " ".join(reply.text.split())
    assert reply.meta.get("semantic") is True
    assert reply.meta.get("operations") == ["compare", "rank"]
    assert "Germany vs France" in text
    assert "$4,660 billion" in text
    assert "Population ranking" in text
    assert "Germany" in text.split("Population ranking")[1]


def test_pronoun_follow_up(brain: Brain, conversation) -> None:
    ask(brain, conversation, "Tell me about Germany.")
    reply = ask(brain, conversation, "What about its economy?")
    assert reply.meta.get("semantic") is True
    assert "GDP (nominal)" in reply.text
    assert "Population" not in reply.text.split("|")[2]


def test_correction_replaces_the_topic(brain: Brain, conversation) -> None:
    ask(brain, conversation, "Tell me about Germany.")
    reply = ask(brain, conversation, "no, I meant Italy")
    assert "Italy" in reply.text
    assert "Rome" in reply.text


def test_ambiguity_asks_instead_of_choosing(brain: Brain, conversation) -> None:
    ask(brain, conversation, "compare Germany and France")
    reply = ask(brain, conversation, "what about its economy?")
    assert reply.kind == "clarification"
    assert "Germany" in reply.text and "France" in reply.text


def test_secondary_request_is_not_dropped(brain: Brain, conversation) -> None:
    reply = ask(brain, conversation, "Tell me about Germany and convert 3 km to miles")
    assert "Germany" in reply.text
    assert "miles" in reply.text
    assert reply.meta.get("requests") == 2


def test_misspelled_request_still_resolves(brain: Brain, conversation) -> None:
    reply = ask(brain, conversation, "compair Germny and Fance")
    assert reply.meta.get("semantic") is True
    assert "GDP (nominal)" in reply.text


def test_unknown_entity_is_refused_not_invented(brain: Brain, conversation) -> None:
    reply = ask(brain, conversation, "compare Germany and Narnia")
    assert reply.kind == "fallback"
    assert "Narnia" in reply.text
    assert "won't guess" in reply.text


def test_a_name_that_extends_a_known_one_is_refused(brain: Brain, conversation) -> None:
    """"Amazonia" is not a misspelling of the Amazon; it must be named, not bound."""

    reply = ask(brain, conversation, "compare Mexico and Amazonia")
    assert reply.kind == "fallback"
    assert "Amazonia" in reply.text
    assert reply.meta.get("statuses") == ["missing_info"]


def test_document_summary_belongs_to_the_documents_route(
    brain: Brain, conversation
) -> None:
    """A guarded intent keeps its own handler, even with an explicit format."""

    reply = ask(brain, conversation, "summarize the document")
    assert reply.meta.get("semantic") is None
    assert reply.kind == "document"
    assert "No document is loaded" in reply.text


def test_a_topic_that_only_mentions_a_fact_name_does_not_answer_for_it(
    brain: Brain, conversation
) -> None:
    """"Germany" is a fact entity; the Berlin Wall entry merely mentions Germany."""

    reply = ask(brain, conversation, "Tell me about Germany.")
    assert reply.meta.get("fact_card") is True
    assert "Capital" in reply.text


def test_a_multi_word_topic_name_is_answered(
    brain: Brain, conversation
) -> None:
    """A bare topic phrase is not a sentence, so it must not fall through."""

    reply = ask(brain, conversation, "acids and bases")
    assert reply.kind == "knowledge"
    assert "Brønsted" in reply.text


def test_unsupported_operation_is_refused(brain: Brain, conversation) -> None:
    reply = ask(brain, conversation, "write me a poem")
    assert reply.kind == "fallback"
    assert "can't write" in reply.text


def test_topic_switch_moves_the_conversation(brain: Brain, conversation) -> None:
    ask(brain, conversation, "Tell me about Germany.")
    reply = ask(brain, conversation, "let's talk about Mars")
    assert "Mars" in reply.text
    assert "Germany" not in reply.text


def test_conversation_summary(brain: Brain, conversation) -> None:
    ask(brain, conversation, "Tell me about Germany.")
    ask(brain, conversation, "what is photosynthesis")
    reply = ask(brain, conversation, "summarize our conversation")
    assert "Conversation so far" in reply.text
    assert reply.kind == "text"


@pytest.mark.parametrize(
    "text",
    [
        "hello",
        "what is photosynthesis",
        "2+2",
        "/help",
        "what is the deepest ocean",
        "which is taller, Everest or K2",
        "how tall is Everest in feet",
        "tell me about Norway",
        "tell me a joke",
        "give me a riddle",
        "remember that I like tea",
        "what do you remember",
        "forget everything",
        "any more?",
    ],
)
def test_legacy_routes_are_untouched(brain: Brain, conversation, text: str) -> None:
    reply = ask(brain, conversation, text)
    assert reply.meta.get("semantic") is None


def test_legacy_answers_keep_their_content(brain: Brain, conversation) -> None:
    tallest = ask(brain, conversation, "which is taller, Everest or K2")
    assert "Mount Everest" in tallest.text and "K2" in tallest.text

    ocean = ask(brain, conversation, "what is the deepest ocean")
    assert "Pacific Ocean" in ocean.text

    feet = ask(brain, conversation, "how tall is Everest in feet")
    assert "29,031.7 feet" in feet.text

    norway = ask(brain, conversation, "tell me about Norway")
    assert "Oslo" in norway.text and "krone" in norway.text


def test_memory_save_still_works(brain: Brain, conversation) -> None:
    saved = ask(brain, conversation, "remember that I like tea")
    assert saved.kind == "memory"
    recalled = ask(brain, conversation, "what do you remember")
    assert "tea" in recalled.text.lower()
