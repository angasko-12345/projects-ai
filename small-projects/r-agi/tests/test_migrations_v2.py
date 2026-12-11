"""Schema v2: the first upgrade group.

The migration framework existed before this work but had never been exercised on
a real second version. These tests use a genuine v1 database file: create it at
v1, write rows, reopen through :class:`database.database.Database`, and check
that the upgrade preserved every row and can be rolled back.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from database.database import Database
from database.migrations import (
    SCHEMA_VERSION,
    Migration,
    MigrationError,
    current_version,
    history,
    migrate,
    registry,
    validate_registry,
)

V2_TABLES = {
    "knowledge_overrides",
    "knowledge_pack_files",
    "context_state",
    "feedback",
}


def _v1_database(path: Path) -> None:
    """A database as the previous release left it: v1, with real rows."""

    connection = sqlite3.connect(path)
    try:
        migrate(connection, target=1)
        connection.execute(
            "INSERT INTO conversations(id, title, created_at, updated_at, pinned) "
            "VALUES ('c1', 'Old conversation', '2026-01-01T00:00:00+00:00', "
            "'2026-01-01T00:00:00+00:00', 0)"
        )
        connection.execute(
            "INSERT INTO messages(conversation_id, role, content, kind, meta, created_at) "
            "VALUES ('c1', 'user', 'hello', 'text', '{}', '2026-01-01T00:00:00+00:00')"
        )
        connection.commit()
    finally:
        connection.close()


def test_the_registry_is_contiguous_and_current() -> None:
    validate_registry()
    assert [migration.version for migration in registry()] == list(
        range(1, SCHEMA_VERSION + 1)
    )


def test_a_real_v1_database_upgrades_and_keeps_its_rows(tmp_path: Path) -> None:
    path = tmp_path / "v1.sqlite3"
    _v1_database(path)

    database = Database(path)
    try:
        tables = {
            row[0]
            for row in database._conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert V2_TABLES <= tables
        assert database.conversation_count() == 1
        assert database.message_count() == 1
        assert [version for version, _, _ in history(database._conn)] == list(
            range(1, SCHEMA_VERSION + 1)
        )
        assert current_version(database._conn) == SCHEMA_VERSION
        assert "answer_gaps" in tables
        # A backup of the *pre-upgrade* file must exist next to it, named after
        # the version it was taken before.
        assert (tmp_path / "v1.before-v2.bak").exists()
    finally:
        database.close()


def test_the_upgrade_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "v1.sqlite3"
    _v1_database(path)
    first = Database(path)
    first.close()
    second = Database(path)
    try:
        assert [version for version, _, _ in history(second._conn)] == list(
            range(1, SCHEMA_VERSION + 1)
        )
    finally:
        second.close()


def test_a_failing_upgrade_rolls_back_completely(tmp_path: Path) -> None:
    path = tmp_path / "v1.sqlite3"
    _v1_database(path)

    def explode(_connection: sqlite3.Connection) -> None:
        raise RuntimeError("simulated failure after DDL")

    broken = (
        registry()[0],
        Migration(version=2, description="broken", apply=explode),
    )
    connection = sqlite3.connect(path)
    try:
        with pytest.raises(MigrationError):
            migrate(connection, path=path, migrations=broken)
        assert current_version(connection) == 1
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert not (V2_TABLES & tables)
        # The data is still there.
        assert connection.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 1
    finally:
        connection.close()


def test_new_tables_round_trip(tmp_path: Path) -> None:
    database = Database(tmp_path / "fresh.sqlite3")
    try:
        override = database.save_override(
            "gravity",
            "Gravity (edited)",
            "An override body that is long enough to be plausible.",
            source="user edit",
            curated_title="Gravity",
            curated_body="The curated gravity body.",
        )
        assert override.entry_key == "gravity"
        assert database.get_override("gravity") is not None
        assert database.set_override_active("gravity", False) is True
        assert database.list_overrides() == []
        assert database.list_overrides(active_only=False)[0].entry_key == "gravity"

        pack = database.record_pack_file("/tmp/pack.json", "pack.json", "abc", 3)
        assert pack.enabled is True
        assert database.set_pack_enabled("/tmp/pack.json", False) is True
        assert database.list_pack_files()[0].enabled is False

        conversation = database.create_conversation().id
        database.save_context_state(conversation, '{"version": 1}', version=1)
        assert database.load_context_state(conversation) == ('{"version": 1}', 1)
        database.delete_context_state(conversation)
        assert database.load_context_state(conversation) is None

        record = database.add_feedback(conversation, "incorrect", target_key="Gravity")
        assert record.id > 0
        assert database.feedback_counts() == [("Gravity", "incorrect", 1)]

        gap = database.add_answer_gap("What is dark matter made of", intent="question")
        assert gap.id > 0
        assert database.answer_gap_groups() == [("What is dark matter made of", 1, "", gap.created_at)]
        assert database.clear_answer_gaps() == 1
    finally:
        database.close()


def test_context_state_requires_a_real_conversation(tmp_path: Path) -> None:
    # The foreign key is on, so a snapshot cannot outlive the conversation it
    # describes. This is what stops a deleted conversation from resurrecting.
    database = Database(tmp_path / "fk.sqlite3")
    try:
        with pytest.raises(sqlite3.IntegrityError):
            database.save_context_state("missing-conversation", "{}", version=1)
    finally:
        database.close()


def test_feedback_does_not_outlive_the_conversation_it_was_left_on(
    tmp_path: Path,
) -> None:
    # `feedback` has no foreign key to `conversations`, so each deletion path
    # has to erase the rows itself. Soft delete must keep them: the trash is
    # restorable.
    database = Database(tmp_path / "feedback-lifecycle.sqlite3")
    try:
        kept = database.create_conversation("Kept").id
        trashed = database.create_conversation("Trashed").id
        purged = database.create_conversation("Purged").id
        for conversation_id in (kept, trashed, purged):
            database.add_feedback(conversation_id, "incorrect", target_key="Gravity")

        def feedback_conversations() -> set[str]:
            return {record.conversation_id for record in database.list_feedback()}

        database.delete_conversation(trashed)
        assert feedback_conversations() == {kept, trashed, purged}
        assert database.restore_conversation(trashed)

        database.delete_conversation(purged)
        assert database.purge_conversation(purged)
        assert feedback_conversations() == {kept, trashed}

        # An active conversation cannot be purged, so its feedback stays.
        assert not database.purge_conversation(kept)
        assert feedback_conversations() == {kept, trashed}

        database.delete_conversation(trashed)
        assert database.empty_trash() == 1
        assert feedback_conversations() == {kept}

        assert database.clear_conversations() == 1
        assert database.list_feedback() == []
    finally:
        database.close()


def test_emptying_the_trash_sweeps_feedback_of_missing_conversations(
    tmp_path: Path,
) -> None:
    # A row left behind by an older release (conversation already gone) is an
    # orphan too; emptying the trash removes every feedback row whose
    # conversation no longer exists.
    database = Database(tmp_path / "feedback-orphans.sqlite3")
    try:
        trashed = database.create_conversation("Trashed").id
        database.add_feedback(trashed, "correct", target_key="Tides")
        database.add_feedback("long-gone", "incorrect", target_key="Gravity")
        database.delete_conversation(trashed)

        assert database.empty_trash() == 1
        assert database.list_feedback() == []

        # Even with an empty trash, a dangling row is swept the next time.
        database.add_feedback("still-gone", "correct", target_key="Tides")
        assert database.empty_trash() == 0
        assert database.list_feedback() == []
    finally:
        database.close()
