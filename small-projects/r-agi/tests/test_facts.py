"""Tests for the curated structured fact layer."""

from __future__ import annotations

import pytest

from core.brain import Brain
from database.database import Database
from engines.facts import FactEngine


@pytest.fixture(scope="module")
def facts() -> FactEngine:
    return FactEngine()


@pytest.mark.parametrize(
    ("query", "fragment"),
    [
        ("what is the population of France", "68,400,000"),
        ("what is the capital of Japan", "Tokyo"),
        ("what is the area of France", "551,695"),
        ("what is the currency of Canada", "Canadian dollar"),
        ("how tall is Everest", "8,848.86"),
        ("what is the diameter of Mars", "6,779"),
        ("how many moons does Saturn have", "146"),
        ("how far is Mars from the sun", "227.9"),
        ("what's the population of Canada", "41,000,000"),
    ],
)
def test_attribute_queries(facts: FactEngine, query: str, fragment: str) -> None:
    answer = facts.answer(query)
    assert answer is not None, query
    assert fragment in answer


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("which is taller, Everest or K2", "Mount Everest** taller"),
        ("which is larger, France or Spain", "France** larger"),
        ("which is smaller, France or Spain", "Spain** smaller"),
        ("which is closer, Mars or Earth", "Earth** closer"),
        ("which is bigger, Jupiter or Saturn", "Jupiter** larger"),
    ],
)
def test_comparisons(facts: FactEngine, query: str, expected: str) -> None:
    answer = facts.answer(query)
    assert answer is not None, query
    assert expected in answer


def test_compare_table_lists_shared_attributes(facts: FactEngine) -> None:
    answer = facts.answer("compare France and Japan")
    assert answer is not None
    assert "France vs Japan" in answer
    assert "Capital" in answer
    assert "Population" in answer
    assert "Paris" in answer and "Tokyo" in answer


@pytest.mark.parametrize(
    ("query", "fragment"),
    [
        ("how many people live in Nigeria", "223,000,000"),
        ("what is the population of China", "1,410,000,000"),
        ("what language is spoken in Brazil", "Portuguese"),
        ("what language does Japan speak", "Japanese"),
        ("what continent is Egypt in", "Africa"),
        ("where is Mount Everest", "Nepal and China"),
        ("where is the Nile", "Egypt, Sudan"),
        ("how deep is the Pacific", "4,280"),
        ("how long is the Nile", "6,650"),
        ("how tall is Manaslu", "8,163"),
        ("what is the mouth of the Danube", "Black Sea"),
        ("what currency is used in Norway", "Norwegian krone"),
        ("what is the depth of the Atlantic", "3,646"),
    ],
)
def test_extended_question_forms(facts: FactEngine, query: str, fragment: str) -> None:
    answer = facts.answer(query)
    assert answer is not None, query
    assert fragment in answer


@pytest.mark.parametrize(
    ("query", "fragment"),
    [
        ("what is the tallest mountain", "Mount Everest"),
        ("what is the tallest mountain in the world", "Mount Everest"),
        ("what is the deepest ocean", "Pacific Ocean"),
        ("what is the largest ocean", "165,250,000"),
        ("what is the longest river", "Nile"),
        ("which planet is closest to the sun", "Mercury"),
        ("which planet is farthest from the sun", "Neptune"),
        ("which planet has the most moons", "Saturn"),
        ("which planet has the fewest moons", "Mercury"),
        ("what is the smallest planet", "Mercury"),
        ("which country has the largest population", "India"),
        ("which country has the biggest area", "Russia"),
        ("what is the largest country in Europe", "Russia"),
        # "which <kind> is the <superlative>" must work for every kind, not only
        # the "has" word order that happened to be implemented first.
        ("which planet is the largest", "Jupiter"),
        ("which planet is the biggest", "Jupiter"),
        ("which mountain is the highest", "Mount Everest"),
        ("which ocean is the deepest", "Pacific Ocean"),
        ("which river is the longest", "Nile"),
        ("which country is the largest", "Russia"),
    ],
)
def test_superlative_queries(facts: FactEngine, query: str, fragment: str) -> None:
    answer = facts.answer(query)
    assert answer is not None, query
    assert fragment in answer
    assert "fact table" in answer


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("which is longer, the Nile or the Amazon", "Nile** longer"),
        ("which is deeper, the Pacific or the Atlantic", "Pacific Ocean** deeper"),
        ("which is more populous, China or India", "India** more populous"),
        ("which is taller, Annapurna or Manaslu", "Manaslu** taller"),
    ],
)
def test_new_comparison_metrics(facts: FactEngine, query: str, expected: str) -> None:
    answer = facts.answer(query)
    assert answer is not None, query
    assert expected in answer


@pytest.mark.parametrize(
    ("query", "fragment"),
    [
        ("how tall is Everest in feet", "29,031.7 feet"),
        ("what is the height of Everest in metres", "8,848.9 metres"),
        ("how far is Mars from the sun in miles", "141.6 million miles"),
        ("what is the area of France in square miles", "213,011 square miles"),
        ("how deep is the Pacific in feet", "14,042 feet"),
        ("how long is the Nile in miles", "4,132.1 miles"),
        ("what is the diameter of Mars in km", "6,779 kilometres"),
        ("what is the area of Australia in square kilometres", "7,692,024 square kilometres"),
        ("which is taller, Everest or K2 in feet", "29,031.7 feet vs 28,251.3 feet"),
        ("what is the tallest mountain in feet", "29,031.7 feet"),
    ],
)
def test_unit_conversions(facts: FactEngine, query: str, fragment: str) -> None:
    answer = facts.answer(query)
    assert answer is not None, query
    assert fragment in answer


def test_conversion_keeps_the_metric_it_started_with(facts: FactEngine) -> None:
    answer = facts.answer("which is taller, Everest or K2 in feet")
    assert answer is not None
    assert "feet" in answer
    assert " metres" not in answer


def test_units_that_do_not_fit_are_refused(facts: FactEngine) -> None:
    assert facts.answer("what is the population of France in feet") is None
    assert facts.answer("how many moons does Saturn have in miles") is None
    assert facts.answer("how tall is Everest in kilograms") is None


def test_no_unit_keeps_the_stored_units(facts: FactEngine) -> None:
    assert "8,848.86 m" in (facts.answer("how tall is Everest") or "")
    assert "227.9 million km" in (facts.answer("how far is Mars from the sun") or "")


def test_entity_card_lists_every_attribute(facts: FactEngine) -> None:
    card = facts.card("tell me about Norway")
    assert card is not None
    assert "Oslo" in card
    assert "385,207" in card
    assert "Norwegian krone" in card
    assert "Europe" in card


def test_bare_entity_name_returns_a_card(facts: FactEngine) -> None:
    assert "Germany" in (facts.card("Germany") or "")
    assert "Berlin" in (facts.card("germany") or "")
    assert facts.card("photosynthesis") is None


def test_table_breadth(facts: FactEngine) -> None:
    assert facts.count("country") == 20
    assert facts.count("planet") == 8
    assert facts.count("mountain") == 10
    assert facts.count("ocean") == 5
    assert facts.count("river") == 6
    assert facts.count("star") == 1
    assert facts.count() == 50


@pytest.mark.parametrize("kind", ["country", "planet", "mountain", "ocean", "river"])
def test_every_kind_in_the_table_can_be_ranked(facts: FactEngine, kind: str) -> None:
    """Adding a kind of entity does not need a parser change."""

    answer = facts.answer(f"which {kind} is the largest")
    assert answer is not None, kind
    assert "fact table" in answer


@pytest.mark.parametrize(
    "query",
    [
        # No temperature attribute exists, so the ranking must fail honestly.
        "which planet is the coldest",
        "which planet is the hottest",
        # Neither kind is in the table; naming them must not invent entities.
        "which organism is the oldest",
        "which religion is the largest",
        "which continent is the largest",
    ],
)
def test_an_untracked_metric_or_kind_is_refused(facts: FactEngine, query: str) -> None:
    assert facts.answer(query) is None


def test_rankings_stay_honest_about_a_sampled_table(facts: FactEngine) -> None:
    # The table holds a sample of countries and mountains, so a "smallest"
    # answer would be a claim about the world that the data cannot support.
    assert facts.answer("what is the smallest country") is None
    assert facts.answer("what is the smallest mountain") is None
    assert facts.answer("what is the shortest river") is None


def test_unknown_entity_or_metric_is_not_answered(facts: FactEngine) -> None:
    assert facts.answer("what is the population of Atlantis") is None
    assert facts.answer("which is nicer, France or Spain") is None
    assert facts.answer("what is the airspeed velocity of an unladen swallow") is None


def test_brain_answers_structured_facts(brain: Brain, database: Database) -> None:
    conversation_id = database.create_conversation().id
    reply = brain.respond("which is taller, Everest or K2", conversation_id)
    assert reply.kind == "knowledge"
    assert "Mount Everest" in reply.text
    assert "K2" in reply.text


def test_brain_answers_rankings(brain: Brain, database: Database) -> None:
    conversation_id = database.create_conversation().id
    reply = brain.respond("what is the deepest ocean", conversation_id)
    assert "Pacific Ocean" in reply.text


def test_brain_answers_converted_units(brain: Brain, database: Database) -> None:
    conversation_id = database.create_conversation().id
    reply = brain.respond("how tall is Everest in feet", conversation_id)
    assert "29,031.7 feet" in reply.text


def test_brain_falls_back_to_a_fact_card(brain: Brain, database: Database) -> None:
    conversation_id = database.create_conversation().id
    reply = brain.respond("tell me about Norway", conversation_id)
    assert "Oslo" in reply.text
    assert "Norwegian krone" in reply.text
