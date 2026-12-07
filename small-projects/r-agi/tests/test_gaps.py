"""A refusal becomes a local curation row, never a network call."""

from __future__ import annotations

from core.brain import Brain


def test_a_refusal_is_recorded_with_the_topics_it_offered(brain: Brain) -> None:
    conversation = brain.db.create_conversation().id

    reply = brain.respond("qwertyuiop asdfghjkl zxcvbnm", conversation)

    assert reply.kind == "fallback"
    groups = brain.services.gaps.groups()
    assert groups
    assert groups[0].question == "qwertyuiop asdfghjkl zxcvbnm"


def test_a_knowledge_shaped_refusal_is_recorded_once(brain: Brain) -> None:
    """The knowledge route refuses too; that is where ordinary misses land.

    Recording only in the last-resort route left the Gaps page empty for the
    questions users actually typed.
    """

    conversation = brain.db.create_conversation().id

    reply = brain.respond("How do quasars form in the early universe?", conversation)

    assert reply.kind == "fallback"
    assert brain.services.gaps.total() == 1
    group = brain.services.gaps.groups()[0]
    assert group.question == "How do quasars form in the early universe?"
    assert group.nearest


def test_repeats_are_grouped_and_counted(brain: Brain) -> None:
    store = brain.services.gaps

    assert store.record("How do quasars form", suggestions=["Astronomy", "Light"])
    assert store.record("How do quasars form", suggestions=["Astronomy"])

    assert store.total() == 2
    group = store.groups()[0]
    assert group.count == 2
    assert "Astronomy" in group.nearest


def test_a_sensitive_question_is_not_written(brain: Brain) -> None:
    assert not brain.services.gaps.record("my password is hunter2")

    assert brain.services.gaps.total() == 0


def test_clear_empties_the_queue(brain: Brain) -> None:
    brain.services.gaps.record("Who invented the trebuchet")

    removed = brain.services.gaps.clear()

    assert removed == 1
    assert brain.services.gaps.groups() == []
