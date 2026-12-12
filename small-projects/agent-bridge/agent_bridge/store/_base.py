"""BridgeStore _base mixin: Connection, migrations, meta storage, and shared row helpers."""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from .. import routing
from ..constants import SQLITE_BUSY_TIMEOUT_MS
from ._helpers import (
    SCHEMA_VERSION,
    _MIGRATIONS,
    _utc_now,
    _parse_json,
    _effective_max,
    _clamp_limit,
)

class BridgeStoreBase:
    """Connection setup, migrations, and shared helpers."""
    def __init__(self, db_path: str | Path = "agent-bridge.db") -> None:
        self._path_text = (
            ":memory:"
            if str(db_path) == ":memory:"
            else str(Path(db_path).expanduser())
        )
        self._lock = threading.RLock()
        if self._path_text != ":memory:":
            Path(self._path_text).parent.mkdir(parents=True, exist_ok=True)
        self.connection = self._open_with_retry()

    # Alias so callers can ask about the effective turn cap consistently.
    _effective_max = staticmethod(_effective_max)
    _clamp_limit = staticmethod(_clamp_limit)

    def _open_with_retry(self) -> sqlite3.Connection:
        # Concurrent first-open can hit SQLITE_LOCKED, which busy_timeout
        # does not cover. Everything here is idempotent, so retry whole open,
        # but only for locked/busy errors; anything else fails fast.
        attempts = 8
        delay = 0.05
        last_error: sqlite3.OperationalError | None = None
        for attempt in range(attempts):
            conn = None
            try:
                conn = sqlite3.connect(
                    self._path_text, timeout=30, check_same_thread=False, isolation_level=None
                )
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA foreign_keys = ON")
                conn.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
                conn.execute("PRAGMA synchronous = NORMAL")
                if self._path_text != ":memory:":
                    conn.execute("PRAGMA journal_mode = WAL")
                self._migrate(conn)
                self._ensure_fts_integrity(conn)
                self._verify_schema(conn)
                return conn
            except sqlite3.DatabaseError as error:
                # A garbage file surfaces here, not as a lock to retry.
                if conn is not None:
                    try:
                        conn.close()
                    except sqlite3.Error:
                        pass
                message = str(error).lower()
                if isinstance(error, sqlite3.OperationalError) and (
                    "locked" in message or "busy" in message
                ):
                    last_error = error
                    if attempt == attempts - 1:
                        break
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise sqlite3.DatabaseError(
                    f"database at {self._path_text} is not readable ({error}); "
                    "back up the file and inspect/restore"
                ) from error
            except sqlite3.Error:
                if conn is not None:
                    try:
                        conn.close()
                    except sqlite3.Error:
                        pass
                raise
        assert last_error is not None
        raise last_error

    @staticmethod
    def _add_column_if_missing(
        conn: sqlite3.Connection, statement: str
    ) -> bool:
        """Run an ALTER ... ADD COLUMN only when the column is absent."""
        match = re.match(
            r"\s*ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+(\w+)\b",
            statement,
            flags=re.IGNORECASE,
        )
        if match is None:
            conn.execute(statement)
            return True
        table, column = match.group(1), match.group(2)
        existing = {
            str(row[1])
            for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column in existing:
            return False
        conn.execute(statement)
        return True

    @contextmanager
    def _immediate(self):
        """Run the block in BEGIN IMMEDIATE, committing or rolling back.

        Cross-process safety needs the write lock before the read so a
        validate-then-update sequence cannot interleave with another
        process sharing the same file. Nested use inside an already open
        transaction simply joins that transaction.
        """
        if self.connection.in_transaction:
            yield
            return
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            try:
                self.connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        else:
            self.connection.execute("COMMIT")

    @staticmethod
    def _fts_state_ok(conn: sqlite3.Connection) -> bool:
        try:
            names = {
                str(row[0])
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE name IN "
                    "('messages_fts', 'trg_messages_fts_ai', "
                    "'trg_messages_fts_au', 'trg_messages_fts_ad')"
                ).fetchall()
            }
            if names != {
                "messages_fts",
                "trg_messages_fts_ai",
                "trg_messages_fts_au",
                "trg_messages_fts_ad",
            }:
                return False
            message_count = int(
                conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            )
            fts_count = int(
                conn.execute("SELECT COUNT(*) FROM messages_fts").fetchone()[0]
            )
            if message_count != fts_count:
                return False
            # Queryable probe: a MATCH against a quoted phrase must run.
            conn.execute(
                "SELECT rowid FROM messages_fts WHERE messages_fts MATCH ? LIMIT 1",
                ('"bridge"',),
            ).fetchone()
            return True
        except sqlite3.Error:
            return False

    def _repair_fts(self, conn: sqlite3.Connection) -> None:
        conn.execute("BEGIN IMMEDIATE")
        try:
            for trigger in (
                "trg_messages_fts_ai",
                "trg_messages_fts_au",
                "trg_messages_fts_ad",
            ):
                conn.execute(f"DROP TRIGGER IF EXISTS {trigger}")
            conn.execute("DROP TABLE IF EXISTS messages_fts")
            conn.execute(
                "CREATE VIRTUAL TABLE messages_fts USING fts5("
                "body, sender, tokenize='porter unicode61')"
            )
            conn.execute(
                "INSERT INTO messages_fts(rowid, body, sender) "
                "SELECT id, body, sender FROM messages"
            )
            conn.execute(
                "CREATE TRIGGER trg_messages_fts_ai "
                "AFTER INSERT ON messages BEGIN "
                "INSERT INTO messages_fts(rowid, body, sender) "
                "VALUES (NEW.id, NEW.body, NEW.sender); "
                "END"
            )
            conn.execute(
                "CREATE TRIGGER trg_messages_fts_au "
                "AFTER UPDATE OF body, sender ON messages BEGIN "
                "DELETE FROM messages_fts WHERE rowid = OLD.id; "
                "INSERT INTO messages_fts(rowid, body, sender) "
                "VALUES (NEW.id, NEW.body, NEW.sender); "
                "END"
            )
            conn.execute(
                "CREATE TRIGGER trg_messages_fts_ad "
                "AFTER DELETE ON messages BEGIN "
                "DELETE FROM messages_fts WHERE rowid = OLD.id; "
                "END"
            )
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise

    def _ensure_fts_integrity(self, conn: sqlite3.Connection) -> None:
        if self._fts_state_ok(conn):
            return
        try:
            self._repair_fts(conn)
        except sqlite3.Error as error:
            raise RuntimeError(
                "messages full-text index is missing or corrupt and could "
                f"not be repaired ({error}); restore the database from backup"
            ) from error
        if not self._fts_state_ok(conn):
            raise RuntimeError(
                "messages full-text index repair failed verification; "
                "restore the database from backup"
            )

    def _verify_schema(self, conn: sqlite3.Connection) -> None:
        expected: dict[str, set[str]] = {
            "agents": {"participant_id"},
            "conversations": {
                "routing_mode",
                "kickoff_first",
                "max_turns",
                "auto_relay",
            },
            "messages": {"to_participant", "approval_state"},
            "conversation_participants": {"role"},
        }
        missing: list[str] = []
        for table, columns in expected.items():
            present = {
                str(row[1])
                for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
            }
            for column in sorted(columns):
                if column not in present:
                    missing.append(f"{table}.{column}")
        try:
            row = conn.execute(
                "SELECT MAX(version) FROM schema_migrations"
            ).fetchone()
            applied = int(row[0]) if row and row[0] is not None else 0
        except sqlite3.Error:
            applied = 0
            missing.append("schema_migrations.version")
        if applied > SCHEMA_VERSION:
            missing.append(f"schema_migrations version {applied} > {SCHEMA_VERSION}")
        if missing:
            raise RuntimeError(
                "database schema verification failed; missing: "
                + ", ".join(missing)
            )

    def _migrate(self, conn: sqlite3.Connection) -> None:
        """Apply pending migrations in order. Backup-first note: callers
        upgrading a real file should back it up before first open; every
        migration here is additive, so re-running never rewrites rows."""
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version INTEGER PRIMARY KEY, description TEXT NOT NULL, "
            "applied_at TEXT NOT NULL)"
        )
        # Separate statements inside BEGIN IMMEDIATE per version:
        # executescript would commit the pending transaction and defeat
        # rollback.
        for version, description, statements in _MIGRATIONS:
            row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
            applied = int(row[0]) if row and row[0] is not None else 0
            if applied >= version:
                continue
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT MAX(version) FROM schema_migrations"
                ).fetchone()
                if int(row[0] or 0) >= version:
                    conn.execute("ROLLBACK")
                    continue
                for statement in statements:
                    self._add_column_if_missing(conn, statement)
                conn.execute(
                    "INSERT INTO schema_migrations(version, description, applied_at) "
                    "VALUES (?, ?, ?)",
                    (version, description, _utc_now()),
                )
                conn.execute("COMMIT")
            except BaseException:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise

    def close(self) -> None:
        with self._lock:
            self.connection.close()

    @staticmethod
    def _agent_dict(row: sqlite3.Row, now: Any = None) -> dict[str, Any]:
        agent = {
            "name": row["name"],
            "kind": row["kind"],
            "capabilities": _parse_json(row["capabilities"], []),
            "metadata": _parse_json(row["metadata"], {}),
            "last_seen_at": row["last_seen_at"],
            "created_at": row["created_at"],
            "participant_id": row["participant_id"],
            "display_label": row["display_label"],
            "role": row["role"],
            "cwd": row["cwd"],
            "branch": row["branch"],
        }
        agent["online"] = routing.presence_is_online(
            agent["last_seen_at"], now, ttl_seconds=90
        )
        return agent

    @staticmethod
    def _row_dict(row: sqlite3.Row) -> dict[str, Any]:
        return dict(row)

    @staticmethod
    def _auto_state(auto_relay: bool, used: int, max_turns: int) -> str:
        """Derive Auto-Talk state without storing it."""
        effective = _effective_max(max_turns)
        try:
            used_value = int(used or 0)
        except (TypeError, ValueError):
            used_value = 0
        if used_value >= effective:
            return "paused"
        return "on" if auto_relay else "off"

    @classmethod
    def _conversation_dict(cls, row: sqlite3.Row) -> dict[str, Any]:
        conversation = dict(row)
        conversation["auto_relay"] = bool(conversation.get("auto_relay"))
        conversation["max_turns"] = _effective_max(conversation.get("max_turns"))
        conversation["auto_turns_used"] = int(conversation.get("auto_turns_used") or 0)
        conversation["kickoff_first"] = bool(conversation.get("kickoff_first"))
        conversation["routing_mode"] = str(
            conversation.get("routing_mode") or routing.DEFAULT_ROUTING_MODE
        )
        judge_value = conversation.get("judge_participant")
        judge_text = str(judge_value).strip() if judge_value else ""
        conversation["judge_participant"] = judge_text or None
        conversation["auto_state"] = cls._auto_state(
            conversation["auto_relay"],
            conversation["auto_turns_used"],
            conversation["max_turns"],
        )
        conversation["auto_send"] = bool(
            os.environ.get("AGENT_BRIDGE_BROWSER_AUTO_SEND") == "1"
            and conversation["auto_relay"]
            and conversation["auto_state"] == "on"
        )
        return conversation

    def _get_meta(self, key: str) -> str | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT value FROM meta WHERE key = ?", (key,)
            ).fetchone()
        return str(row["value"]) if row is not None else None

    def _set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self.connection.execute(
                "INSERT INTO meta(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )

    def _delete_meta(self, key: str) -> None:
        with self._lock:
            self.connection.execute("DELETE FROM meta WHERE key = ?", (key,))

    def dashboard(self, now: Any = None) -> dict[str, Any]:
        agents = self.list_agents(now)
        with self._lock:
            conv_rows = self.connection.execute(
                "SELECT c.id, c.project_id, c.title, c.channel, c.status, "
                "c.created_by, c.created_at, c.updated_at, "
                "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) "
                "AS message_count, "
                "(SELECT COUNT(*) FROM tasks t WHERE t.conversation_id = c.id "
                "AND t.status NOT IN ('done', 'cancelled')) AS pending_count "
                "FROM conversations c ORDER BY c.updated_at DESC, c.id DESC"
            ).fetchall()
            pending_row = self.connection.execute(
                "SELECT COUNT(*) AS n FROM approvals WHERE status = 'pending'"
            ).fetchone()
            task_rows = self.connection.execute(
                "SELECT status, COUNT(*) AS n FROM tasks GROUP BY status"
            ).fetchall()
            unread_rows = self.connection.execute(
                "SELECT recipient, COUNT(*) AS n FROM messages "
                "WHERE recipient IS NOT NULL AND recipient != '' AND recipient != '*' "
                "GROUP BY recipient ORDER BY recipient"
            ).fetchall()
        tasks_by_status = {name: 0 for name in sorted(routing.TASK_STATUSES)}
        for row in task_rows:
            tasks_by_status[str(row["status"])] = int(row["n"])
        return {
            "agents": agents,
            "conversations": [self._row_dict(row) for row in conv_rows],
            "pending_approvals": int(pending_row["n"]) if pending_row else 0,
            "tasks_by_status": tasks_by_status,
            "unread_by_recipient": {str(r["recipient"]): int(r["n"]) for r in unread_rows},
        }
