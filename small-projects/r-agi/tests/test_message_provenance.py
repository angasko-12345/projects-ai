"""Provenance is part of the conversation, not just the live reply.

The web client renders a "Why?" section for every assistant message, which is
only honest if the trace and sources were stored with the turn. These tests read
the stored messages back, which is what a reload does.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from bridge.core_api import Core
from core.brain import Brain
from database.database import Database


@pytest.fixture()
def brain(tmp_path: Path) -> Brain:
    database = Database(tmp_path / "provenance.sqlite3")
    instance = Brain(database)
    try:
        yield instance
    finally:
        database.close()


def _assistant_meta(db: Database, conversation_id: str) -> dict:
    messages = db.messages_for(conversation_id)
    assistant = [message for message in messages if message.role == "assistant"]
    assert assistant, "the turn produced no assistant message"
    return assistant[-1].meta


def test_a_sourced_answer_persists_its_source(brain: Brain) -> None:
    conversation = brain.db.create_conversation("Provenance")
    reply = brain.respond("What is photosynthesis?", conversation.id)

    assert reply.sources, "a knowledge answer records where it came from"
    meta = _assistant_meta(brain.db, conversation.id)
    assert meta["support"] == "sourced"
    assert meta["sources"][0]["kind"] == "knowledge"
    assert meta["sources"][0]["name"]
    assert meta["trace"] == []


def test_a_derived_answer_persists_its_steps(brain: Brain) -> None:
    conversation = brain.db.create_conversation("Derivation")
    reply = brain.respond("is Mount Everest taller than K2", conversation.id)

    assert reply.trace, "a reasoning answer records its derivation"
    meta = _assistant_meta(brain.db, conversation.id)
    assert meta["support"] == "derived"
    assert meta["trace"], "the steps are stored with the message"
    assert any(source["kind"] == "rule" for source in meta["sources"])
    assert all(isinstance(step["label"], str) for step in meta["trace"])


def test_a_plain_answer_still_records_the_keys(brain: Brain) -> None:
    conversation = brain.db.create_conversation("Plain")
    brain.respond("hello", conversation.id)

    meta = _assistant_meta(brain.db, conversation.id)
    # The keys exist for every turn, so the client never has to guess whether a
    # missing section means "no evidence" or "an older build".
    assert meta["support"] in {"direct", "sourced", "derived"}
    assert isinstance(meta["sources"], list)
    assert isinstance(meta["trace"], list)


def test_the_bridge_returns_the_persisted_provenance(tmp_path: Path) -> None:
    core = Core(tmp_path / "bridge.sqlite3", enable_voice=False)
    try:
        conversation = core.create_conversation("Bridge provenance")
        result = core.chat(conversation["conversation"]["id"], "What is photosynthesis?")
        assistant = [
            message for message in result["messages"] if message["role"] == "assistant"
        ][-1]
        assert assistant["meta"]["support"] == "sourced"
        assert assistant["meta"]["sources"]
        # The live payload and the stored message agree.
        assert result["reply"]["sources"]
    finally:
        core.close()
