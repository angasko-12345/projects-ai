"""Schema migration tests.

These cover the promises `database/migrations.py` makes: a fresh database
reaches the head version, an existing (v1-era) database upgrades without losing
rows, a failing migration rolls back completely, ordering cannot be skipped, and
a concurrent migrator never applies a version twice.

No test asserts wall-clock behaviour; the concurrency case is driven by a held
SQLite write lock and an explicit lock timeout, not by sleeping.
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
    backup,
    current_version,
    history,
    migrate,
    pending,
    validate_registry,
    verify_history,
)

BASELINE_TABLES = (
    "conversations",
    "documents",
    "memories",
    "messages",
    "preferences",
    "schema_migrations",
)


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), check_same_thread=False, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _legacy_v1_database(path: Path) -> None:
    """Write a database the way the pre-migration release did.

    No `schema_migrations` table, `schema_version` written as a preference: this
    is the shape of a real user database that must upgrade in place.
    """

    conn = _connect(path)
    try:
        conn.executescript(
            """
            CREATE TABLE conversations (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, pinned INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL,
                role TEXT NOT NULL, content TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'text',
                meta TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL,
                FOREIGN KEY (conversation_id) REFERENCES conversations(id)
            );
            CREATE TABLE memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fact TEXT NOT NULL COLLATE NOCASE,
                category TEXT NOT NULL DEFAULT 'general',
                source TEXT NOT NULL DEFAULT 'user', created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE UNIQUE INDEX idx_memories_fact ON memories(fact);
            CREATE TABLE preferences (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
                path TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, text TEXT NOT NULL,
                pages INTEGER NOT NULL DEFAULT 0, words INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL, last_opened_at TEXT NOT NULL
            );
            """
        )
        conn.execute(
            "INSERT INTO conversations VALUES ('conv-1', 'Kept', '2026-11-01', '2026-11-02', 0)"
        )
        conn.execute(
            "INSERT INTO messages(conversation_id, role, content, created_at) "
            "VALUES ('conv-1', 'user', 'remember this', '2026-11-02')"
        )
        conn.execute(
            "INSERT INTO memories(fact, created_at, updated_at) "
            "VALUES ('My dog is called Biscuit', '2026-11-02', '2026-11-02')"
        )
        conn.execute(
            "INSERT INTO documents(name, path, kind, text, pages, words, created_at, "
            "last_opened_at) VALUES ('notes.txt', 'C:/notes.txt', 'txt', 'hello', 1, 1, "
            "'2026-11-02', '2026-11-02')"
        )
        conn.execute("INSERT INTO preferences VALUES ('schema_version', '1')")
        conn.execute("INSERT INTO preferences VALUES ('theme', 'light')")
        conn.commit()
    finally:
        conn.close()


def _extra(version: int, description: str, sql: str) -> Migration:
    def apply(conn: sqlite3.Connection) -> None:
        conn.execute(sql)

    return Migration(version=version, description=description, apply=apply)


# -- fresh databases ---------------------------------------------------------
def test_fresh_database_reaches_head(tmp_path: Path) -> None:
    path = tmp_path / "fresh.sqlite3"
    conn = _connect(path)
    try:
        assert current_version(conn) == 0
        assert migrate(conn, path=path) == SCHEMA_VERSION
        names = {
            str(row[0])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert set(BASELINE_TABLES) <= names
        assert [entry[0] for entry in history(conn)] == list(
            range(1, SCHEMA_VERSION + 1)
        )
        assert verify_history(conn) == []
        # A brand-new file has nothing to protect, so no backup clutter.
        assert not list(tmp_path.glob("*.bak"))
    finally:
        conn.close()


def test_reopening_an_upgraded_database_is_a_noop(tmp_path: Path) -> None:
    path = tmp_path / "fresh.sqlite3"
    conn = _connect(path)
    try:
        first = migrate(conn, path=path)
        applied_at = history(conn)[0][2]
        second = migrate(conn, path=path)
    finally:
        conn.close()
    assert first == second
    conn = _connect(path)
    try:
        assert len(history(conn)) == SCHEMA_VERSION
        assert history(conn)[0][2] == applied_at
    finally:
        conn.close()


def test_migration_records_description_checksum_and_timestamp(tmp_path: Path) -> None:
    path = tmp_path / "fresh.sqlite3"
    conn = _connect(path)
    try:
        migrate(conn, path=path)
        row = conn.execute(
            "SELECT description, checksum, applied_at FROM schema_migrations "
            "WHERE version = 1"
        ).fetchone()
    finally:
        conn.close()
    assert row["description"].startswith("baseline:")
    assert len(row["checksum"]) == 16
    assert row["applied_at"].endswith("+00:00")


# -- existing user databases -------------------------------------------------
def test_v1_database_upgrades_and_keeps_every_row(tmp_path: Path) -> None:
    path = tmp_path / "user.sqlite3"
    _legacy_v1_database(path)

    db = Database(path)
    try:
        stats = db.stats()
        assert stats["conversations"] == 1
        assert stats["messages"] == 1
        assert stats["memories"] == 1
        assert stats["documents"] == 1
        assert db.get_preference("theme") == "light"
        assert db.get_preference("schema_version") == str(SCHEMA_VERSION)
        assert db.find_memory("my dog is called biscuit") is not None
        assert db.list_documents()[0].text == "hello"
    finally:
        db.close()

    conn = _connect(path)
    try:
        assert current_version(conn) == SCHEMA_VERSION
        assert verify_history(conn) == []
    finally:
        conn.close()


def test_upgrade_writes_a_verified_backup_before_touching_data(tmp_path: Path) -> None:
    path = tmp_path / "user.sqlite3"
    _legacy_v1_database(path)

    conn = _connect(path)
    try:
        migrate(conn, path=path)
        copies = list(tmp_path.glob("user.before-v*.bak"))
        assert len(copies) == 1
        copy = sqlite3.connect(str(copies[0]))
        try:
            assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert copy.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 1
            assert copy.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1
            # The copy is the pre-upgrade state: no migration bookkeeping yet.
            tables = {
                row[0]
                for row in copy.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            assert "schema_migrations" not in tables
        finally:
            copy.close()
    finally:
        conn.close()


def test_an_empty_file_is_not_backed_up(tmp_path: Path) -> None:
    path = tmp_path / "empty.sqlite3"
    conn = _connect(path)
    try:
        assert backup(path, conn, 1) is None
    finally:
        conn.close()


# -- failure handling --------------------------------------------------------
def test_failing_migration_rolls_back_and_leaves_the_version_unchanged(
    tmp_path: Path,
) -> None:
    path = tmp_path / "broken.sqlite3"
    conn = _connect(path)
    try:
        # Stop at v1 deliberately: this test exercises a *synthetic* registry
        # whose version 2 is the failing one, so the real v2 must not have run.
        migrate(conn, path=path, target=1)

        def explode(connection: sqlite3.Connection) -> None:
            connection.execute("CREATE TABLE half_applied (id INTEGER PRIMARY KEY)")
            raise RuntimeError("deliberate failure")

        registry = (
            _extra(1, "baseline", "CREATE TABLE IF NOT EXISTS first (id INTEGER)"),
            Migration(version=2, description="broken", apply=explode),
        )
        # v1 is already applied, so only the broken v2 is attempted.
        with pytest.raises(MigrationError) as error:
            migrate(conn, path=path, migrations=registry)
        assert "rolled back" in str(error.value)
        assert current_version(conn) == 1
        tables = {
            str(row[0])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert "half_applied" not in tables
        # The database is still usable, not wedged.
        conn.execute(
            "INSERT INTO conversations VALUES ('after', 'Still works', 'x', 'x', 0)"
        )
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 1
    finally:
        conn.close()


def test_registry_gap_is_rejected_before_any_write(tmp_path: Path) -> None:
    with pytest.raises(MigrationError, match="gap"):
        validate_registry([_extra(1, "one", "SELECT 1"), _extra(3, "three", "SELECT 1")])

    with pytest.raises(MigrationError, match="duplicate"):
        validate_registry(
            [_extra(1, "one", "SELECT 1"), _extra(1, "again", "SELECT 1")]
        )

    path = tmp_path / "gapped.sqlite3"
    conn = _connect(path)
    try:
        with pytest.raises(MigrationError):
            migrate(
                conn,
                path=path,
                migrations=(
                    _extra(1, "one", "CREATE TABLE one (id INTEGER)"),
                    _extra(3, "three", "CREATE TABLE three (id INTEGER)"),
                ),
            )
        tables = {
            str(row[0])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert "one" not in tables
        assert current_version(conn) == 0
    finally:
        conn.close()


def test_a_later_phase_receives_all_earlier_versions(tmp_path: Path) -> None:
    path = tmp_path / "ordered.sqlite3"
    conn = _connect(path)
    try:
        registry = (
            _extra(1, "baseline v1", "CREATE TABLE t1 (id INTEGER)"),
            _extra(2, "knowledge v2", "CREATE TABLE t2 (id INTEGER)"),
            _extra(3, "memory v3", "CREATE TABLE t3 (id INTEGER)"),
        )
        assert migrate(conn, path=path, migrations=registry, target=3) == 3
        assert [entry[0] for entry in history(conn)] == [1, 2, 3]
        tables = {
            str(row[0])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {"t1", "t2", "t3"} <= tables
        assert pending(conn, migrations=registry) == ()
    finally:
        conn.close()


def test_migrating_inside_an_open_transaction_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "open.sqlite3"
    conn = _connect(path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(MigrationError, match="open transaction"):
            migrate(conn, path=path)
        conn.execute("ROLLBACK")
        assert migrate(conn, path=path) == SCHEMA_VERSION
    finally:
        conn.close()


# -- concurrency -------------------------------------------------------------
def test_a_concurrent_migrator_raises_instead_of_applying_twice(
    tmp_path: Path,
) -> None:
    path = tmp_path / "locked.sqlite3"
    holder = _connect(path)
    conn = _connect(path)
    try:
        # v1 only, so the synthetic registry's version 2 is still pending below.
        migrate(conn, path=path, target=1)
        registry = (
            _extra(1, "baseline", "CREATE TABLE IF NOT EXISTS t1 (id INTEGER)"),
            _extra(2, "phase v2", "CREATE TABLE t2 (id INTEGER)"),
        )
        # Someone else holds the write lock for this database.
        holder.execute("BEGIN IMMEDIATE")
        holder.execute("INSERT INTO preferences VALUES ('race', 'held')")
        with pytest.raises(MigrationError, match="another process is migrating"):
            migrate(conn, path=path, migrations=registry, timeout_ms=50)
        assert current_version(conn) == 1

        holder.execute("ROLLBACK")
        assert migrate(conn, path=path, migrations=registry) == 2
        # The version ran once; a second attempt is a no-op.
        assert migrate(conn, path=path, migrations=registry) == 2
        assert [entry[0] for entry in history(conn)] == [1, 2]
    finally:
        conn.close()
        holder.close()
