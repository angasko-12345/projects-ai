"""U4: conversation context survives a restart.

The interesting cases are not \"does JSON round-trip\". They are: does the next
turn behave differently because the context came back, does a sensitive
conversation write nothing, and is a snapshot from a future build ignored rather
than misinterpreted.
"""

from __future__ import annotations

from pathlib import Path

from core.brain import Brain
from core.context import ConversationContext
from core.context_state import (
    CONTEXT_STATE_VERSION,
    ContextSnapshotStore,
    restore,
    snapshot,
)
from database.database import Database


def test_a_follow_up_works_after_a_restart(tmp_path: Path) -> None:
    """The continuity property, measured against the un-restarted behaviour.

    "any more?" legitimately answers with a *related* topic, so the assertion is
    not "the reply names gravity". It is that the reply is the same one the
    conversation would have produced had the process never closed - which is
    exactly what restoring last_topic has to achieve.
    """

    straight = Brain(Database(tmp_path / "straight.sqlite3"))
    straight_conversation = straight.db.create_conversation().id
    straight.respond("gravity", straight_conversation)
    expected = straight.respond("any more?", straight_conversation).text
    straight.db.close()

    path = tmp_path / "restart.sqlite3"
    first = Brain(Database(path))
    conversation = first.db.create_conversation().id
    opening = first.respond("gravity", conversation)
    assert opening.kind == "knowledge"
    first.db.close()

    # Same file, same conversation, brand new process state.
    second = Brain(Database(path))
    try:
        continued = second.respond("any more?", conversation)
        assert continued.kind == "knowledge"
        assert continued.text == expected
    finally:
        second.db.close()


def test_a_pending_clarification_survives(tmp_path: Path) -> None:
    context = ConversationContext("c1")
    context.pending_question = "what is shared"
    context.pending_choices = {"Alpha": "alpha", "Beta": "beta"}
    context.last_topic = "Alpha"
    payload = snapshot(context)

    revived = ConversationContext("c1")
    assert restore(revived, payload) is True
    assert revived.pending_choices == {"Alpha": "alpha", "Beta": "beta"}
    assert revived.pending_question == "what is shared"
    assert revived.last_topic == "Alpha"


def test_a_sensitive_snapshot_writes_nothing(tmp_path: Path) -> None:
    database = Database(tmp_path / "sensitive.sqlite3")
    try:
        conversation = database.create_conversation().id
        context = ConversationContext(conversation)
        context.record_user("my password is hunter2", "unknown")
        store = ContextSnapshotStore(database)

        assert store.save(context) is False
        assert database.load_context_state(conversation) is None
    finally:
        database.close()


def test_a_snapshot_from_a_newer_build_is_discarded() -> None:
    context = ConversationContext("c1")
    payload = snapshot(context)
    payload["version"] = CONTEXT_STATE_VERSION + 1
    assert restore(ConversationContext("c1"), payload) is False


def test_snapshots_are_bounded() -> None:
    context = ConversationContext("c1")
    for index in range(50):
        context.record_user(f"question {index} " + "x" * 600, "unknown")
        context.seen_topics.add(f"topic-{index}")
    payload = snapshot(context)
    assert len(payload["turns"]) <= 8
    assert len(payload["seen_topics"]) <= 40
    assert all(len(turn["text"]) <= 400 for turn in payload["turns"])


def test_purging_a_conversation_deletes_its_snapshot(tmp_path: Path) -> None:
    database = Database(tmp_path / "cascade.sqlite3")
    try:
        conversation = database.create_conversation().id
        database.save_context_state(conversation, "{}", version=1)
        # Moving to trash keeps the snapshot so a restore keeps follow-up context.
        database.delete_conversation(conversation)
        assert database.load_context_state(conversation) is not None
        # Purging from trash erases the row and cascades to context_state.
        database.purge_conversation(conversation)
        assert database.load_context_state(conversation) is None
    finally:
        database.close()
