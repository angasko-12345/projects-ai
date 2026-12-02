"""Tests for the expanded offline knowledge base."""

from __future__ import annotations

import pytest

from engines.knowledge import KnowledgeEngine


@pytest.fixture(scope="module")
def knowledge() -> KnowledgeEngine:
    return KnowledgeEngine()


@pytest.mark.parametrize(
    ("query", "title", "fragment"),
    [
        ("what is the capital of France", "France", "Paris"),
        ("what is the capital of Australia", "Australia", "Canberra"),
        ("what is the capital of Japan", "Japan", "Tokyo"),
        ("what is the capital of the united states", "United States", "Washington"),
        ("what is the tallest mountain", "Mount Everest", "8,848.86"),
        ("what is the longest river", "The Nile", "6,650"),
        ("what is the largest ocean", "The Pacific Ocean", "Mariana Trench"),
        ("what are earthquakes", "Earthquakes", "seismic"),
        ("what is the ozone layer", "The ozone layer", "UV"),
        ("what is an atom", "Atoms", "proton"),
        ("what is the human heart", "The human heart", "four-chambered"),
        ("who was Shakespeare", "William Shakespeare", "Hamlet"),
        ("what was the holocaust", "The Holocaust", "six million"),
        ("what is the united nations", "The United Nations", "Security Council"),
        ("what is quantum computing", "Quantum computing", "qubit"),
        ("what is a VPN", "VPNs", "encrypted"),
        ("what is a normal distribution", "The normal distribution", "standard deviation"),
        ("what is correlation", "Correlation and causation", "causation"),
        ("what is the stock market", "Stocks", "ownership"),
        ("what is jazz", "Jazz", "improvisation"),
        ("what is the sun", "The Sun", "fusion"),
        ("what is water", "Water", "solvent"),
        ("what is mars", "Mars", "iron oxide"),
        ("what is the arctic", "The Arctic", "permafrost"),
        ("what are mammals", "Mammals", "mammary"),
        ("what is ecology", "Ecology", "ecosystem"),
        ("what is a molecule", "Molecules", "covalent"),
        ("what is an acid", "Acids and bases", "proton"),
        ("what was the american civil war", "The American Civil War", "1861"),
        ("what is democracy", "Democracy", "elections"),
        ("what is cybersecurity", "Cybersecurity", "phishing"),
        ("what is game theory", "Game theory", "Nash equilibrium"),
        ("who was Mozart", "Wolfgang Amadeus Mozart", "prodigy"),
        ("what is meditation", "Meditation", "mindfulness"),
        ("what is tea", "Tea", "Camellia sinensis"),
    ],
)
def test_new_topics_resolve(
    knowledge: KnowledgeEngine,
    query: str,
    title: str,
    fragment: str,
) -> None:
    entry = knowledge.lookup(query)
    assert entry is not None, query
    assert entry.title == title
    assert fragment.lower() in entry.body.lower()


def test_knowledge_base_is_broad(knowledge: KnowledgeEngine) -> None:
    assert knowledge.count() >= 200
    tags = {tag for entry in knowledge.entries for tag in entry.tags}
    for expected in (
        "geography",
        "countries",
        "science",
        "history",
        "computing",
        "math",
        "economics",
        "arts",
        "health",
    ):
        assert expected in tags


def test_entries_are_well_formed(knowledge: KnowledgeEngine) -> None:
    keys = [entry.key for entry in knowledge.entries]
    assert len(keys) == len(set(keys))
    for entry in knowledge.entries:
        assert entry.key
        assert entry.title
        assert len(entry.body) > 40
        assert entry.tags
        assert entry.all_terms()


def test_unknown_topic_returns_none(knowledge: KnowledgeEngine) -> None:
    assert knowledge.lookup("what is the airspeed velocity of an unladen swallow") is None
    assert knowledge.lookup("what is the best pizza topping") is None


def test_normalisation_strips_question_lead_ins() -> None:
    assert KnowledgeEngine.normalise("What is the capital of France?") == "capital of france"
    assert KnowledgeEngine.normalise("Tell me about photosynthesis") == "photosynthesis"
