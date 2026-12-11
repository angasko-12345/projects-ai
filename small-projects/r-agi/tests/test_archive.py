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


def test_importing_two_documents_with_the_same_name_keeps_both(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A restore must not silently replace one same-named document with another."""

    import config

    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    database = Database(tmp_path / "target.sqlite3")
    try:
        import_archive(
            database,
            {
                "format": ARCHIVE_FORMAT,
                "version": 1,
                "documents": [
                    {"name": "notes.txt", "kind": "text", "text": "first"},
                    {"name": "notes.txt", "kind": "text", "text": "second"},
                ],
            },
        )
        assert sorted(record.text for record in database.list_documents()) == [
            "first",
            "second",
        ]
    finally:
        database.close()


def test_export_carries_every_memory_not_only_the_first_page(
    tmp_path: Path,
) -> None:
    """The archive is the user-facing backup, so it must not stop at 200 rows."""

    database = Database(tmp_path / "source.sqlite3")
    try:
        for index in range(201):
            database.add_memory(f"fact number {index:03d}")
        archive = export_archive(database)
    finally:
        database.close()
    assert len(archive["memories"]) == 201
    assert {item["fact"] for item in archive["memories"]} == {
        f"fact number {index:03d}" for index in range(201)
    }


def test_round_trip_keeps_two_documents_with_the_same_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exporting and restoring must keep every same-named document, not one."""

    import config

    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    source = Database(tmp_path / "source.sqlite3")
    try:
        source.save_document(
            "notes.txt", str(tmp_path / "one" / "notes.txt"), "text", "first"
        )
        source.save_document(
            "notes.txt", str(tmp_path / "two" / "notes.txt"), "text", "second"
        )
        archive = export_archive(source)
    finally:
        source.close()

    target = Database(tmp_path / "target.sqlite3")
    try:
        import_archive(target, archive)
        records = target.list_documents()
        assert sorted(record.text for record in records) == ["first", "second"]
        assert [record.name for record in records] == ["notes.txt", "notes.txt"]
    finally:
        target.close()


def test_reimporting_the_same_archive_copies_documents_instead_of_overwriting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An import is a merge: running it twice must add rows, not replace them."""

    import config

    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    archive = {
        "format": ARCHIVE_FORMAT,
        "version": 1,
        "documents": [
            {"name": "notes.txt", "kind": "text", "text": "first"},
            {"name": "notes.txt", "kind": "text", "text": "second"},
        ],
    }
    database = Database(tmp_path / "target.sqlite3")
    try:
        import_archive(database, archive)
        import_archive(database, archive)
        assert sorted(record.text for record in database.list_documents()) == [
            "first",
            "first",
            "second",
            "second",
        ]
    finally:
        database.close()
