"""U1: the curated specificity tie-break.

The rule this file protects is narrow on purpose. A near-tie between two topics
may be settled by a curated edge *only* when the edge type itself states which
end is the general case. A relation that does not say that (`related`,
`causes`, `used_for`) can never reorder an answer, and a fabricated hierarchy is
therefore impossible: the code has nowhere to get one from.
"""

from __future__ import annotations

from engines.knowledge import SPECIFICITY_MARGIN, KnowledgeEngine
from engines.knowledge_graph import (
    GENERAL_ENDPOINT,
    RELATION_TYPES,
    Edge,
    KnowledgeGraph,
)

#: The question the tie-break exists for. It ranked "Password security" first and
#: "Hashing" second by a few percent, so the coverage guard refused the question.
NEAR_TIE = "how do websites store your password safely"


def test_every_relation_type_declares_its_direction() -> None:
    assert set(GENERAL_ENDPOINT) == set(RELATION_TYPES)


def test_only_directional_types_carry_a_specificity_claim() -> None:
    # The three excluded types are excluded for different reasons, and the test
    # names them so a future edit has to argue with the reason, not just the list.
    assert Edge("a", "related", "b").specificity() is None
    assert Edge("a", "causes", "b").specificity() is None
    assert Edge("a", "used_for", "b").specificity() is None


def test_direction_is_read_the_right_way_round() -> None:
    # "star broader sun" -> the star is the general case.
    assert Edge("star", "broader", "sun").specificity() == ("star", "sun")
    # "photosynthesis part_of plant" -> the plant is the whole.
    assert Edge("photosynthesis", "part_of", "plant").specificity() == (
        "plant",
        "photosynthesis",
    )
    # "hashing narrower password-security" -> hashing is the narrow one.
    assert Edge("hashing", "narrower", "password-security").specificity() == (
        "password-security",
        "hashing",
    )


def test_general_edge_only_matches_the_declared_direction() -> None:
    graph = KnowledgeGraph(
        edges=(
            Edge("star", "broader", "sun"),
            Edge("a", "related", "b"),
        )
    )
    assert graph.is_general_of("star", "sun") is True
    assert graph.is_general_of("sun", "star") is False
    # A `related` edge never establishes a hierarchy, in either direction.
    assert graph.is_general_of("a", "b") is False
    assert graph.is_general_of("b", "a") is False


def test_the_tie_break_prefers_the_curated_specific_topic() -> None:
    engine = KnowledgeEngine()
    resolution = engine.resolve(NEAR_TIE)
    assert resolution.entry is not None
    assert resolution.entry.title == "Hashing"
    # The preference must be visible, not silent.
    assert "ranked over a broader topic" in resolution.specificity
    assert "Password security" in resolution.specificity
    assert "hashing narrower password-security" in resolution.specificity


def test_disabling_the_flag_restores_the_previous_behaviour() -> None:
    # The coverage rescue is a separate switch (see `test_knowledge_recall.py`);
    # it is turned off here so this test measures the tie-break's own rollback and
    # nothing else.
    engine = KnowledgeEngine(specificity_tiebreak=False, coverage_rescue=False)
    resolution = engine.resolve(NEAR_TIE)
    # Without the flag the near-tie is not resolved: the previous build refused it.
    assert resolution.entry is None or resolution.entry.title != "Hashing"
    assert resolution.specificity == ""


def test_the_two_resolution_policies_roll_back_independently() -> None:
    """Turning off the tie-break must not turn off the coverage rescue."""

    rescue_only = KnowledgeEngine(specificity_tiebreak=False)
    neither = KnowledgeEngine(specificity_tiebreak=False, coverage_rescue=False)
    resolution = rescue_only.resolve(NEAR_TIE)
    assert resolution.entry is not None
    assert resolution.entry.title == "Hashing"
    # No curated-edge provenance, because no edge decided it.
    assert resolution.specificity == ""
    assert neither.resolve(NEAR_TIE).entry is None


def test_the_margin_is_a_fraction_not_a_magic_number() -> None:
    assert 0 < SPECIFICITY_MARGIN < 0.5


def test_no_graph_means_no_preference() -> None:
    # A custom entry set with a graph that does not mention it must never be
    # reordered. This is the guard that keeps synthetic corpora deterministic.
    engine = KnowledgeEngine(graph=KnowledgeGraph(edges=()))
    resolution = engine.resolve(NEAR_TIE)
    assert resolution.specificity == ""


def test_specificity_never_invents_an_edge() -> None:
    # Every key the decision can name must be an endpoint of a real curated edge.
    engine = KnowledgeEngine()
    assert engine.graph is not None
    known = set()
    for edge in engine.graph.edges:
        known.update((edge.source, edge.target))
    resolution = engine.resolve(NEAR_TIE)
    assert resolution.entry is not None
    assert resolution.entry.key in known
