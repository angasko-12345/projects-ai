"""A backup carries conversations, messages, documents, memories and settings."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.archive import ARCHIVE_FORMAT, ArchiveError, export_archive, import_archive
from database.database import Database


def test_export_then_import_rebuilds_the_same_data(tmp_path: Path) -> None:
    source = Database(tmp_path / "source.sqlite3")
    conversation = source.create_conversation("Trip planning")
    source.add_message(conversation.id, "user", "What should I pack?")
    source.add_message(conversation.id, "assistant", "Layers.", kind="text")
    trashed = source.create_conversation("Old idea")
    source.delete_conversation(trashed.id)
    source.add_memory("I prefer tea", category="food")
    source.save_document("notes.txt", str(tmp_path / "notes.txt"), "text", "Packing list.")
    source.add_answer_gap("How do quasars form?", nearest="Astronomy")
    source.set_preference("theme", "light")

    archive = export_archive(source)
    source.close()

    assert archive["format"] == ARCHIVE_FORMAT
    assert len(archive["conversations"]) == 1
    assert len(archive["trash"]) == 1

    target = Database(tmp_path / "target.sqlite3")
    counts = import_archive(target, archive)

    assert counts["conversations"] == 2
    assert counts["messages"] == 2
    assert counts["documents"] == 1
    assert counts["memories"] == 1
    conversations = target.list_conversations()
    assert [item.title for item in conversations] == ["Trip planning"]
    assert [message.content for message in target.messages_for(conversations[0].id)] == [
        "What should I pack?",
        "Layers.",
    ]
    assert target.trash_conversations()[0].title == "Old idea"
    assert [fact.fact for fact in target.list_memories()] == ["I prefer tea"]
    assert [record.name for record in target.list_documents()] == ["notes.txt"]
    assert target.get_preference("theme", "dark") == "light"
    target.close()


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {},
        {"format": "something-else", "version": 1},
        {"format": ARCHIVE_FORMAT, "version": 99},
    ],
)
def test_an_unusable_file_is_refused(database: Database, payload) -> None:
    with pytest.raises(ArchiveError):
        import_archive(database, payload)
