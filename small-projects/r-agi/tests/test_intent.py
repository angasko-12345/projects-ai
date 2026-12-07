"""Tests for the rule-based intent classifier."""

from __future__ import annotations

import pytest

from core.intent import Intent, IntentClassifier, detect_sentiment


@pytest.fixture(scope="module")
def classifier() -> IntentClassifier:
    return IntentClassifier()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("hello there", Intent.GREETING),
        ("good morning", Intent.GREETING),
        ("bye", Intent.FAREWELL),
        ("thanks!", Intent.THANKS),
        ("sorry about that", Intent.APOLOGY),
        ("how are you?", Intent.HOW_ARE_YOU),
        ("who are you?", Intent.IDENTITY),
        ("what can you do", Intent.CAPABILITIES),
        ("help", Intent.HELP),
        ("tell me a joke", Intent.JOKE),
        ("tell me something funny", Intent.JOKE),
        ("another joke", Intent.JOKE),
        ("give me a riddle", Intent.RIDDLE),
        ("what is 2 + 2", Intent.MATH),
        ("solve 2x + 3 = 7", Intent.MATH),
        ("5!", Intent.MATH),
        ("plot sin(x)", Intent.PLOT),
        ("any more?", Intent.FOLLOW_UP),
        ("anything else", Intent.FOLLOW_UP),
        ("what is photosynthesis", Intent.KNOWLEDGE),
        ("what time is it", Intent.TIME),
        ("what is today's date", Intent.DATE),
        ("show me system diagnostics", Intent.DIAGNOSTICS),
        ("/help", Intent.COMMAND),
        ("remember that I prefer dark coffee", Intent.MEMORY_SAVE),
        ("what do you remember about coffee", Intent.MEMORY_RECALL),
        ("forget coffee", Intent.MEMORY_FORGET),
        ("forget everything", Intent.MEMORY_CLEAR),
        ("summarize the document", Intent.DOCUMENT_SUMMARY),
        ("search the document for gravity", Intent.DOCUMENT_SEARCH),
        ("tell me more", Intent.FOLLOW_UP),
        ("I'm learning Python", Intent.SMALLTALK),
        ("I feel lonely", Intent.SMALLTALK),
        ("I'm alone", Intent.SMALLTALK),
        ("it's raining", Intent.SMALLTALK),
        ("I have a deadline tomorrow", Intent.SMALLTALK),
        ("you are great", Intent.COMPLIMENT),
        ("asdfghjkl", Intent.UNKNOWN),
    ],
)
def test_intent_mapping(classifier: IntentClassifier, text: str, expected: Intent) -> None:
    match = classifier.classify(text)
    assert match.intent is expected, f"{text!r} -> {match.intent} ({match.matched_rule})"


def test_command_has_full_confidence(classifier: IntentClassifier) -> None:
    match = classifier.classify("/math 2+2")
    assert match.intent is Intent.COMMAND
    assert match.confidence == 1.0


def test_memory_fact_extraction(classifier: IntentClassifier) -> None:
    match = classifier.classify("remember that I prefer dark coffee")
    assert match.entity("fact").lower() == "i prefer dark coffee"


def test_document_query_extraction(classifier: IntentClassifier) -> None:
    match = classifier.classify("search the document for gravity")
    assert match.entity("query") == "gravity"


def test_math_entity_extraction(classifier: IntentClassifier) -> None:
    match = classifier.classify("calculate 12 * 3")
    assert match.intent is Intent.MATH
    assert "12" in match.entity("expression")


def test_fuzzy_greeting(classifier: IntentClassifier) -> None:
    assert classifier.classify("helo").intent is Intent.GREETING


def test_sentiment_detection() -> None:
    assert detect_sentiment("this is broken and I am stuck") == "frustrated"
    assert detect_sentiment("thank you, that was great") == "positive"
    assert detect_sentiment("what is a prime number") == "neutral"


def test_math_does_not_swallow_knowledge(classifier: IntentClassifier) -> None:
    assert classifier.classify("what is the capital of France").intent is Intent.KNOWLEDGE
    assert classifier.classify("what is a prime number").intent is Intent.KNOWLEDGE


@pytest.mark.parametrize(
    "text",
    ["what is 5G", "what is COVID-19", "what is a 10-year bond"],
)
def test_names_with_digits_are_not_arithmetic(
    classifier: IntentClassifier, text: str
) -> None:
    assert classifier.classify(text).intent is not Intent.MATH


def test_plain_arithmetic_still_reaches_math(classifier: IntentClassifier) -> None:
    assert classifier.classify("what is 2+2").intent is Intent.MATH


def test_empty_input(classifier: IntentClassifier) -> None:
    match = classifier.classify("   ")
    assert match.intent is Intent.UNKNOWN
    assert match.confidence == 0.0
