"""Versioned, transactional migrations for R-AGI's SQLite database.

The database schema grows one version per upgrade group. v1 is the original
baseline (P0). v2 is the first upgrade group and carries four tables that belong
together: knowledge overrides, imported pack files, persisted conversation
context and feedback. v3 adds the answer-gap queue: questions the assistant
refused, kept locally so they can be curated. v4 adds the conversation trash: a
soft-delete column so a deleted conversation can be restored before it is
purged. Later groups (plans, adaptation, acquisition) are not registered here
yet and therefore do not exist.

This module is the only place that is allowed to change the schema, and it
enforces four rules:

1. **Ordering.** The registry must be contiguous from version 1 with no gaps
   and no duplicates. A migration cannot be reached unless every earlier
   version is present *and* has been applied, so a later phase can never run
   its DDL against an older database.
2. **Atomicity.** Each version runs inside its own ``BEGIN IMMEDIATE``
   transaction. A failing migration rolls back completely and the recorded
   version does not move, so the database is never left half-migrated.
3. **Idempotency.** Applying the same version twice is a no-op, and a
   database that already has the tables (created by an older release that
   ran ``executescript``) upgrades cleanly because v1's DDL is additive.
4. **Safety.** Before any version is applied to an existing file, a backup is
   written with the SQLite backup API and verified (integrity check plus row
   counts per table). Concurrency is handled by the write lock: a second
   migrator blocks and then observes the finished version instead of applying
   the migration again, and raises :class:`MigrationError` if it cannot get
   the lock within its timeout.

Nothing here imports a model, a network client or the interface.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

#: Newest schema version this code knows how to produce. A migration is added
#: only when a whole upgrade group is finished and tested together.
SCHEMA_VERSION = 4

#: How long a migrator waits for the write lock before giving up.
DEFAULT_BUSY_TIMEOUT_MS = 5000

_HISTORY_TABLE = "schema_migrations"
_HISTORY_DDL = (
    f"CREATE TABLE IF NOT EXISTS {_HISTORY_TABLE} ("
    " version     INTEGER PRIMARY KEY,"
    " description TEXT NOT NULL,"
    " checksum    TEXT NOT NULL,"
    " applied_at  TEXT NOT NULL"
    ")"
)


class MigrationError(RuntimeError):
    """A migration could not be applied safely.

    Raised before any DDL runs, or after a migration has been rolled back. In
    both cases the recorded schema version is unchanged.
    """


@dataclass(frozen=True, slots=True)
class Migration:
    """One schema version.

    ``apply`` receives an open connection that is already inside an explicit
    transaction, must not commit or roll back itself, and must only add or
    extend schema objects (no destructive rewrite of existing user data).

    ``statements`` is the SQL the migration is responsible for, kept as data so
    :func:`checksum` can fingerprint the DDL itself and not only the metadata.
    ``apply`` runs exactly this SQL; both belong to the same migration and are
    changed together.
    """

    version: int
    description: str
    apply: Callable[[sqlite3.Connection], None]
    statements: tuple[str, ...] = ()


def _v1_baseline(conn: sqlite3.Connection) -> None:
    """Capture the original five tables as a migration.

    Every statement is ``IF NOT EXISTS`` so this is also the upgrade path for a
    database written by a release that created these tables at startup, and so
    re-running it can never destroy rows.
    """

    for statement in _V1_STATEMENTS:
        conn.execute(statement)


# Statements are kept as separate strings on purpose: ``executescript`` commits
# any pending transaction before it runs, which would defeat the per-migration
# rollback that this module promises.
_V1_STATEMENTS: tuple[str, ...] = (
    """
CREATE TABLE IF NOT EXISTS conversations (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    pinned      INTEGER NOT NULL DEFAULT 0
)
""",
    """
CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL,
    role            TEXT NOT NULL,
    content         TEXT NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'text',
    meta            TEXT NOT NULL DEFAULT '{}',
    created_at      TEXT NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
)
""",
    """
CREATE INDEX IF NOT EXISTS idx_messages_conversation
    ON messages(conversation_id, id)
""",
    """
CREATE TABLE IF NOT EXISTS memories (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    fact        TEXT NOT NULL COLLATE NOCASE,
    category    TEXT NOT NULL DEFAULT 'general',
    source      TEXT NOT NULL DEFAULT 'user',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
)
""",
    """
CREATE UNIQUE INDEX IF NOT EXISTS idx_memories_fact ON memories(fact)
""",
    """
CREATE TABLE IF NOT EXISTS preferences (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
""",
    """
CREATE TABLE IF NOT EXISTS documents (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    name           TEXT NOT NULL,
    path           TEXT NOT NULL UNIQUE,
    kind           TEXT NOT NULL,
    text           TEXT NOT NULL,
    pages          INTEGER NOT NULL DEFAULT 0,
    words          INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL,
    last_opened_at TEXT NOT NULL
)
""",
)

def _v2_upgrade_group(conn: sqlite3.Connection) -> None:
    """U3-U5: overrides, pack files, persisted context and feedback.

    Four tables, one transaction. They are versioned together because they were
    designed and tested together; splitting them would produce three migrations
    that have never run against real data. Every statement is additive and
    ``IF NOT EXISTS``, so re-running is safe and no existing row is touched.
    """

    for statement in _V2_STATEMENTS:
        conn.execute(statement)


_V2_STATEMENTS: tuple[str, ...] = (
    # U3: a curated entry may be replaced by an override, and the curated text is
    # kept in the row so removal restores it byte for byte.
    """
CREATE TABLE IF NOT EXISTS knowledge_overrides (
    entry_key     TEXT PRIMARY KEY,
    title         TEXT NOT NULL,
    body          TEXT NOT NULL,
    source        TEXT NOT NULL,
    verification  TEXT NOT NULL DEFAULT 'override',
    curated_title TEXT NOT NULL DEFAULT '',
    curated_body  TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    active        INTEGER NOT NULL DEFAULT 1
)
""",
    """
CREATE INDEX IF NOT EXISTS idx_overrides_active
    ON knowledge_overrides(active)
""",
    # U3: which pack files were imported, when, and whether they are enabled.
    """
CREATE TABLE IF NOT EXISTS knowledge_pack_files (
    path        TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    sha256      TEXT NOT NULL,
    entry_count INTEGER NOT NULL DEFAULT 0,
    imported_at TEXT NOT NULL,
    enabled     INTEGER NOT NULL DEFAULT 1
)
""",
    # U4: one bounded snapshot per conversation, restored when it is reopened.
    """
CREATE TABLE IF NOT EXISTS context_state (
    conversation_id TEXT PRIMARY KEY,
    state           TEXT NOT NULL,
    version         INTEGER NOT NULL DEFAULT 1,
    updated_at      TEXT NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
)
""",
    # U5: feedback is recorded, never read by an answer path.
    """
CREATE TABLE IF NOT EXISTS feedback (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL,
    message_id      INTEGER,
    question        TEXT NOT NULL DEFAULT '',
    answer_kind     TEXT NOT NULL DEFAULT '',
    target_kind     TEXT NOT NULL DEFAULT 'knowledge',
    target_key      TEXT NOT NULL DEFAULT '',
    verdict         TEXT NOT NULL,
    note            TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL
)
""",
    """
CREATE INDEX IF NOT EXISTS idx_feedback_target
    ON feedback(target_key, created_at)
""",
)

def _v3_answer_gaps(conn: sqlite3.Connection) -> None:
    """The questions the fallback refused, grouped later by frequency.

    Additive only: one table and one index. The text is the user's own question,
    so it lives behind the same local database and the same erase control as the
    rest of the data.
    """

    for statement in _V3_STATEMENTS:
        conn.execute(statement)


_V3_STATEMENTS: tuple[str, ...] = (
    """
CREATE TABLE IF NOT EXISTS answer_gaps (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    question   TEXT NOT NULL,
    intent     TEXT NOT NULL DEFAULT 'unknown',
    nearest    TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
)
""",
    """
CREATE INDEX IF NOT EXISTS idx_answer_gaps_question
    ON answer_gaps(question, created_at)
""",
)

_V4_ALTER_CONVERSATIONS = "ALTER TABLE conversations ADD COLUMN deleted_at TEXT"
_V4_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_conversations_deleted "
    "ON conversations(deleted_at)"
)
_V4_STATEMENTS: tuple[str, ...] = (_V4_ALTER_CONVERSATIONS, _V4_INDEX)

def _v4_conversation_trash(conn: sqlite3.Connection) -> None:
    """Deleted conversations move to a trash instead of vanishing.

    Additive: one nullable column and one index. Every existing conversation
    keeps ``deleted_at = NULL`` and is therefore active, so an upgrade changes
    no visible row. Purging still deletes for good, which is what the erase
    control promises.

    The column add is guarded because the module promises idempotency: a
    database written by an older release can already have the column while
    ``schema_migrations`` has no row for it, and an unconditional ``ALTER``
    would abort the whole upgrade.
    """

    if not _has_column(conn, "conversations", "deleted_at"):
        conn.execute(_V4_ALTER_CONVERSATIONS)
    conn.execute(_V4_INDEX)


#: The registry, in ascending version order. Later groups append here.
_MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=1,
        description="baseline: conversations, messages, memories, preferences, documents",
        apply=_v1_baseline,
        statements=_V1_STATEMENTS,
    ),
    Migration(
        version=2,
        description=(
            "upgrade group 1: knowledge overrides, pack files, context state, feedback"
        ),
        apply=_v2_upgrade_group,
        statements=_V2_STATEMENTS,
    ),
    Migration(
        version=3,
        description="answer gaps: refused questions kept locally for curation",
        apply=_v3_answer_gaps,
        statements=_V3_STATEMENTS,
    ),
    Migration(
        version=4,
        description="conversation trash: soft delete with restore and purge",
        apply=_v4_conversation_trash,
        statements=_V4_STATEMENTS,
    ),
)

_LOCAL_LOCK = threading.RLock()


def registry() -> tuple[Migration, ...]:
    """The registered migrations, ascending by version."""

    return _MIGRATIONS


def validate_registry(migrations: Sequence[Migration] | None = None) -> None:
    """Assert the registry is contiguous from 1, ordered and duplicate-free.

    This is the ordering guarantee: without every earlier version present, a
    later migration is unreachable. Called by :func:`migrate` on every run so a
    bad registry fails before touching the database.
    """

    items = list(_MIGRATIONS if migrations is None else migrations)
    if not items:
        raise MigrationError("migration registry is empty")
    seen: set[int] = set()
    expected = 1
    for migration in items:
        if migration.version in seen:
            raise MigrationError(f"duplicate migration version {migration.version}")
        if migration.version != expected:
            raise MigrationError(
                "migration registry has a gap: expected version "
                f"{expected}, found {migration.version}. A later schema cannot "
                "run without every earlier migration."
            )
        if not migration.description.strip():
            raise MigrationError(f"migration {migration.version} has no description")
        seen.add(migration.version)
        expected += 1


def checksum(migration: Migration) -> str:
    """Stable fingerprint of a migration, stored in the history.

    Covers the version, the description and every declared SQL statement, so
    editing a migration's DDL while keeping its metadata is still detected by
    :func:`verify_history`.
    """

    import hashlib

    payload = "\n".join(
        (
            f"migration-v2:{migration.version}:{migration.description}",
            *migration.statements,
        )
    ).encode()
    return hashlib.sha256(payload).hexdigest()[:16]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM pragma_table_info(?) WHERE name = ?", (table, column)
    ).fetchone()
    return row is not None


def ensure_history(conn: sqlite3.Connection) -> None:
    """Create the bookkeeping table if it is missing.

    The table is only created when absent, so a migrator that finds the database
    locked elsewhere fails on the lock (a clear error) instead of on an
    unrelated ``CREATE TABLE``.
    """

    if _has_table(conn, _HISTORY_TABLE):
        return
    conn.execute(_HISTORY_DDL)


def history(conn: sqlite3.Connection) -> list[tuple[int, str, str]]:
    """Applied versions as ``(version, description, applied_at)``, ascending."""

    if not _has_table(conn, _HISTORY_TABLE):
        return []
    rows = conn.execute(
        f"SELECT version, description, applied_at FROM {_HISTORY_TABLE} ORDER BY version"
    ).fetchall()
    return [(int(row[0]), str(row[1]), str(row[2])) for row in rows]


def current_version(conn: sqlite3.Connection) -> int:
    """Highest applied version, or 0 for an untouched database."""

    if not _has_table(conn, _HISTORY_TABLE):
        # A database from a pre-migration release has tables but no history.
        # Report 0 so the baseline migration still runs; it is additive, so
        # existing rows are untouched.
        return 0
    row = conn.execute(f"SELECT MAX(version) FROM {_HISTORY_TABLE}").fetchone()
    return int(row[0]) if row and row[0] is not None else 0


def pending(
    conn: sqlite3.Connection,
    target: int | None = None,
    *,
    migrations: Sequence[Migration] | None = None,
) -> tuple[Migration, ...]:
    """Migrations that still need to run, ascending."""

    items = tuple(_MIGRATIONS if migrations is None else migrations)
    validate_registry(items)
    limit = (max(m.version for m in items) if target is None else int(target))
    applied = current_version(conn)
    return tuple(
        migration for migration in items if applied < migration.version <= limit
    )


def _table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
    ).fetchall()
    for row in rows:
        name = str(row[0])
        if name.startswith("sqlite_"):
            continue
        counts[name] = int(conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0])
    return counts


def backup(path: Path, conn: sqlite3.Connection, version: int) -> Path | None:
    """Copy the database next to itself and verify the copy.

    Returns ``None`` when there is nothing to protect (a fresh file with no
    tables). Raises :class:`MigrationError` if the copy does not verify, so a
    caller can refuse to migrate rather than risk unbacked-up data.
    """

    path = Path(path)
    if not path.exists() or path.stat().st_size == 0:
        return None
    source_counts = _table_counts(conn)
    if not source_counts:
        return None

    target = path.with_name(f"{path.stem}.before-v{version}.bak")
    if target.exists():
        target.unlink()
    destination = sqlite3.connect(str(target))
    try:
        conn.commit()
        conn.backup(destination)
        check = destination.execute("PRAGMA integrity_check").fetchone()
        if not check or str(check[0]).lower() != "ok":
            raise MigrationError(f"backup {target.name} failed its integrity check")
        if _table_counts(destination) != source_counts:
            raise MigrationError(
                f"backup {target.name} does not match the source row counts"
            )
    except sqlite3.Error as error:  # pragma: no cover - disk failure
        raise MigrationError(f"could not write backup {target}: {error}") from error
    finally:
        destination.close()
    logger.info("Schema backup written to %s", target)
    return target


def _begin(conn: sqlite3.Connection, timeout_ms: int) -> None:
    if conn.in_transaction:
        raise MigrationError(
            "the connection already has an open transaction; commit or roll back "
            "before migrating"
        )
    try:
        conn.execute(f"PRAGMA busy_timeout={int(timeout_ms)}")
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as error:
        raise MigrationError(
            "another process is migrating this database; nothing was changed "
            f"({error})"
        ) from error


def _apply_one(
    conn: sqlite3.Connection, migration: Migration, timeout_ms: int
) -> bool:
    """Apply one version inside its own transaction. Returns True if it ran."""

    _begin(conn, timeout_ms)
    try:
        # Re-read under the write lock: another process may have finished this
        # very version while we were waiting for the lock.
        if current_version(conn) >= migration.version:
            conn.execute("ROLLBACK")
            return False
        migration.apply(conn)
        conn.execute(
            f"INSERT INTO {_HISTORY_TABLE}(version, description, checksum, applied_at) "
            "VALUES (?, ?, ?, ?)",
            (
                migration.version,
                migration.description,
                checksum(migration),
                _utc_now(),
            ),
        )
        if _has_table(conn, "preferences"):
            conn.execute(
                "INSERT INTO preferences(key, value) VALUES ('schema_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(migration.version),),
            )
        conn.execute("COMMIT")
    except BaseException as error:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:  # pragma: no cover - nothing left to roll back
            logger.exception("Rollback after a failed migration also failed")
        if isinstance(error, MigrationError):
            raise
        raise MigrationError(
            f"migration {migration.version} ({migration.description}) failed and was "
            f"rolled back; schema version is unchanged: {error}"
        ) from error
    return True


def migrate(
    conn: sqlite3.Connection,
    *,
    target: int | None = None,
    path: Path | None = None,
    backup_before: bool = True,
    timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    migrations: Sequence[Migration] | None = None,
) -> int:
    """Bring ``conn`` up to ``target`` (default: the newest registered version).

    ``path`` is the database file; when given and ``backup_before`` is true, a
    verified backup is written before the first migration runs. ``migrations``
    overrides the registry, which is how the migration tests exercise ordering,
    failure and concurrency rules without editing the real registry. Returns the
    resulting schema version.
    """

    items = tuple(_MIGRATIONS if migrations is None else migrations)
    validate_registry(items)
    limit = max(m.version for m in items) if target is None else int(target)
    with _LOCAL_LOCK:
        # A brand-new file has no user data to protect; only an existing schema
        # is worth backing up before it is upgraded.
        existing_schema = bool(_table_counts(conn))
        queued = pending(conn, limit, migrations=items)
        if not queued:
            ensure_history(conn)
            if not conn.in_transaction:
                conn.commit()
            return current_version(conn)
        # Back the file up before the first write, so the copy is exactly the
        # pre-upgrade state (no bookkeeping table either).
        if path is not None and backup_before and existing_schema:
            backup(Path(path), conn, queued[0].version)
        try:
            ensure_history(conn)
        except sqlite3.OperationalError as error:
            raise MigrationError(
                f"could not prepare the migration history: {error}"
            ) from error
        if not conn.in_transaction:
            conn.commit()
        for migration in queued:
            started = _apply_one(conn, migration, timeout_ms)
            if started:
                logger.info(
                    "Applied migration v%d: %s", migration.version, migration.description
                )
        return current_version(conn)


def verify_history(
    conn: sqlite3.Connection,
    *,
    migrations: Sequence[Migration] | None = None,
) -> list[str]:
    """Report applied versions whose definition no longer matches the registry.

    Used by diagnostics and tests. A version is a problem when it is no longer
    registered, when its description or checksum changed (the checksum covers
    the SQL, so an edited migration is caught), or when the history is
    internally inconsistent. An empty list means the database was built by this
    exact set of migrations. ``migrations`` overrides the registry for tests.
    """

    problems: list[str] = []
    items = tuple(_MIGRATIONS if migrations is None else migrations)
    by_version = {migration.version: migration for migration in items}
    if not _has_table(conn, _HISTORY_TABLE):
        return problems
    rows = conn.execute(
        f"SELECT version, description, checksum, applied_at "
        f"FROM {_HISTORY_TABLE} ORDER BY version"
    ).fetchall()
    for raw_version, description, stored_checksum, applied_at in rows:
        version = int(raw_version)
        migration = by_version.get(version)
        if migration is None:
            problems.append(f"v{version} applied but no longer in the registry")
            continue
        if migration.description != description:
            problems.append(
                f"v{version} description changed after it was applied "
                f"({description!r} -> {migration.description!r})"
            )
        expected = checksum(migration)
        if str(stored_checksum) != expected:
            problems.append(
                f"v{version} checksum changed after it was applied "
                f"({stored_checksum} -> {expected}): its SQL was edited"
            )
        if not applied_at:
            problems.append(f"v{version} has no applied_at timestamp")
    if rows and current_version(conn) != len(rows):
        problems.append("applied versions are not contiguous")
    return problems


__all__ = [
    "DEFAULT_BUSY_TIMEOUT_MS",
    "Migration",
    "MigrationError",
    "SCHEMA_VERSION",
    "backup",
    "checksum",
    "current_version",
    "ensure_history",
    "history",
    "migrate",
    "pending",
    "registry",
    "validate_registry",
    "verify_history",
]
