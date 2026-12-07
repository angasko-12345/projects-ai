"""Tests for the engine service graph (P1)."""

from __future__ import annotations

from pathlib import Path

from core.brain import Brain
from core.services import Services
from database.database import Database


def test_build_wires_the_engines_once(brain: Brain) -> None:
    services = brain.services
    assert services.database is brain.db
    assert services.semantics is brain.semantics
    assert services.knowledge.count() > 0
    assert brain.knowledge is services.knowledge


def test_replacing_an_engine_on_the_brain_reaches_the_services(
    brain: Brain,
) -> None:
    """P0-era call sites assign ``brain.knowledge``; that must still take effect."""

    from engines.knowledge import KnowledgeEngine

    replacement = KnowledgeEngine()
    brain.knowledge = replacement
    assert brain.services.knowledge is replacement


def test_active_document_falls_back_to_the_newest(
    brain: Brain, database: Database, tmp_path: Path
) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("Alpha is first. Beta follows it.", encoding="utf-8")
    document = brain.documents.load(path)
    record = database.save_document(
        document.name,
        document.path,
        document.kind,
        document.text,
        pages=document.pages,
        words=document.words,
    )
    conversation_id = database.create_conversation().id
    context = brain.contexts.get(conversation_id)

    found = Services.active_document(database, context)
    assert found is not None and found.id == record.id
    assert context.active_document_id == record.id


def test_active_document_is_none_when_nothing_is_loaded(
    brain: Brain, database: Database
) -> None:
    conversation_id = database.create_conversation().id
    context = brain.contexts.get(conversation_id)
    assert Services.active_document(database, context) is None


def test_saved_name_reads_memory(brain: Brain, database: Database) -> None:
    assert brain.services.saved_name() is None
    database.add_memory("my name is Ada", category="general")
    assert brain.services.saved_name() == "Ada"


def test_note_name_records_the_conversation_name(
    brain: Brain, database: Database
) -> None:
    context = brain.contexts.get(database.create_conversation().id)
    brain.services.note_name(context, "my name is Grace Hopper")
    assert context.user_name == "Grace"
