"""Retrieval recall: the coverage guard judges the question, not the top row.

An unseen phrasing often has the right topic ranked second, because the broader
host ranks first by repeating one word from the title. The guard used to look only
at the top row, so those questions were refused even when the runner-up covered
every content token. These tests pin the rescue, its limits, and its own switch.
"""

from __future__ import annotations

from engines.knowledge import (
    COVERAGE_CANDIDATES,
    COVERAGE_FLOOR,
    EXPLAINED_SCORE_SHARE,
    KnowledgeEngine,
)

#: The top row is a body-word match ("Pacific Ocean" via the sea/ocean synonym);
#: "Tides" ranks second and covers the question completely.
PARAPHRASE = "why does the sea rise and fall twice a day"


def test_a_question_is_answered_by_the_candidate_that_explains_it() -> None:
    engine = KnowledgeEngine()
    resolution = engine.resolve(PARAPHRASE)
    assert resolution.entry is not None
    assert resolution.entry.key == "tides"


def test_the_top_row_still_ranks_first_before_the_rescue() -> None:
    """The rescue is a guard decision, not a change to the ranking itself."""

    engine = KnowledgeEngine()
    ranked = engine.index.rank(engine.normalise(PARAPHRASE))
    assert ranked[0][1].key == "pacific-ocean"
    assert engine.index.coverage(ranked[0][1], engine.normalise(PARAPHRASE)) < COVERAGE_FLOOR
    assert engine.index.coverage(
        next(entry for _, entry in ranked if entry.key == "tides"),
        engine.normalise(PARAPHRASE),
    ) >= COVERAGE_FLOOR


def test_the_rescue_has_its_own_rollback_switch() -> None:
    engine = KnowledgeEngine(coverage_rescue=False)
    assert engine.resolve(PARAPHRASE).entry is None


def test_unknown_subjects_are_still_refused_with_the_rescue_on() -> None:
    engine = KnowledgeEngine()
    for query in (
        "what is the chemical formula of unobtainium",
        "the history of the atlantis empire",
        "how do you tune a glorpbox",
    ):
        assert engine.resolve(query).entry is None, query


def test_the_thresholds_are_documented_ranges() -> None:
    assert 0.0 < COVERAGE_FLOOR <= 1.0
    assert 0.0 < EXPLAINED_SCORE_SHARE <= 1.0
    assert COVERAGE_CANDIDATES >= 2


def test_a_bare_topic_word_does_not_need_the_rescue() -> None:
    engine = KnowledgeEngine()
    assert engine.resolve("tides").entry is not None
    assert engine.resolve("tides").confidence >= 0.9
