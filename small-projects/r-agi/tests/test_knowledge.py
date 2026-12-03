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


def test_alternate_phrasings_reach_the_topic(knowledge: KnowledgeEngine) -> None:
    """P3: a curated phrasing is recognised, not only the topic's own words."""

    entry = knowledge.lookup("how do plants turn sunlight into food")
    assert entry is not None and entry.title == "Photosynthesis"
    assert knowledge.lookup("why does the ground shake").title == "Earthquakes"
    assert knowledge.lookup("how do shots protect you from disease").title == "Vaccines"


def test_an_invented_subject_is_refused(knowledge: KnowledgeEngine) -> None:
    """A word no entry has ever used means the library cannot answer."""

    assert knowledge.lookup("what is the chemical formula of unobtainium") is None
    assert knowledge.lookup("what is the history of the atlantis empire") is None
    assert knowledge.lookup("what is a flibbertigibbet") is None


def test_plurals_and_case_do_not_change_the_answer(knowledge: KnowledgeEngine) -> None:
    assert knowledge.lookup("WHat are MOLECULES?").title == "Molecules"
    assert knowledge.lookup("what is a molecules").title == "Molecules"


def test_search_returns_ranked_topics(knowledge: KnowledgeEngine) -> None:
    results = knowledge.search("photosynthesis", limit=3)
    assert results
    assert results[0].title == "Photosynthesis"
    assert len(results) <= 3


def test_related_topics_exclude_the_topic_itself(knowledge: KnowledgeEngine) -> None:
    entry = knowledge.lookup("gravity")
    related = knowledge.related(entry, limit=3)
    assert related
    assert entry.key not in {candidate.key for candidate in related}


def test_is_exact_separates_a_name_from_a_mention(knowledge: KnowledgeEngine) -> None:
    assert knowledge.is_exact("gravity")
    assert knowledge.is_exact("Mars")
    # Germany is a structured-fact entity; the library only mentions it.
    assert not knowledge.is_exact("germany")


def test_negation_is_detected(knowledge: KnowledgeEngine) -> None:
    assert KnowledgeEngine.negated("gravity is not a force")
    assert not KnowledgeEngine.negated("a note about gravity")


def test_every_curated_phrasing_names_a_real_topic() -> None:
    from engines.knowledge import CURATED_ENTRIES
    from engines.knowledge_synonyms import CURATED_SYNONYMS, unknown_keys

    assert unknown_keys(CURATED_ENTRIES) == []
    for key, phrasings in CURATED_SYNONYMS.items():
        assert phrasings, key
        assert all(phrase.strip() for phrase in phrasings), key
