"""Sole SQLite owner for agent-bridge.

One connection behind an RLock, WAL for files, additive migrations only.
Secrets and tokens are never stored here; approval payloads are redacted.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import routing, site_catalog
from .constants import DEFAULT_MAX_TURNS, MAX_TURNS, MIN_TURNS

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 8

TAB_PARTICIPANT_RE = re.compile(r"^tab:[a-z0-9][a-z0-9-]*$")

_SECRET_KEY_PARTS = ("token", "key", "secret", "password")

_RELAY_MODE_KEY = "relay_mode"
_REMOTE_ENABLED_KEY = "remote_enabled"
_REMOTE_TUNNEL_HOST_KEY = "remote_tunnel_host"
_REMOTE_AUTO_APPROVE_KEY = "remote_auto_approve"
_UNSET: Any = object()


def _posix_path(value: Any) -> str:
    return Path(str(value).replace("\\", "/")).as_posix()


_MESSAGE_COLUMNS = (
    "id, conversation_id, sender, recipient, kind, body, reply_to, "
    "status, created_at, to_participant, approval_state"
)
_CONVERSATION_COLUMNS = (
    "id, project_id, title, channel, status, created_by, created_at, "
    "updated_at, auto_relay, max_turns, auto_turns_used, kickoff_first, "
    "routing_mode, judge_participant"
)

_V1_STATEMENTS: tuple[str, ...] = (
    """
CREATE TABLE IF NOT EXISTS agents (
    name TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    capabilities TEXT NOT NULL DEFAULT '[]',
    metadata TEXT NOT NULL DEFAULT '{}',
    last_seen_at TEXT NOT NULL,
    created_at TEXT NOT NULL
)
""",
    """
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    root_path TEXT,
    created_at TEXT NOT NULL
)
""",
    """
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER REFERENCES projects(id),
    title TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT 'shared',
    status TEXT NOT NULL DEFAULT 'open',
    created_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
""",
    """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id),
    sender TEXT NOT NULL,
    recipient TEXT,
    kind TEXT NOT NULL DEFAULT 'message',
    body TEXT NOT NULL,
    reply_to INTEGER REFERENCES messages(id),
    status TEXT NOT NULL DEFAULT 'sent',
    created_at TEXT NOT NULL
)
""",
    """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER REFERENCES projects(id),
    conversation_id INTEGER REFERENCES conversations(id),
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    assigned_to TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    priority INTEGER NOT NULL DEFAULT 0,
    required_capability TEXT,
    created_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
""",
    """
CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    summary TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    requested_by TEXT,
    decided_by TEXT,
    created_at TEXT NOT NULL,
    decided_at TEXT
)
""",
    """
CREATE TABLE IF NOT EXISTS context_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    author TEXT,
    key TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
)
""",
    "CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_messages_recipient ON messages(recipient, status, id)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_status_assigned ON tasks(status, assigned_to)",
)

_V2_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE agents ADD COLUMN participant_id TEXT",
    "ALTER TABLE agents ADD COLUMN display_label TEXT",
    "ALTER TABLE agents ADD COLUMN role TEXT",
    "ALTER TABLE agents ADD COLUMN cwd TEXT",
    "ALTER TABLE agents ADD COLUMN branch TEXT",
    "ALTER TABLE messages ADD COLUMN to_participant TEXT",
    "ALTER TABLE messages ADD COLUMN approval_state TEXT",
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "UPDATE agents SET participant_id = name WHERE participant_id IS NULL",
    "CREATE INDEX IF NOT EXISTS idx_messages_approval_state ON messages(approval_state)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_agents_participant_id "
    "ON agents(participant_id) WHERE participant_id IS NOT NULL",
)

_V3_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE conversations ADD COLUMN auto_relay INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE conversations ADD COLUMN max_turns INTEGER NOT NULL DEFAULT 5",
    "ALTER TABLE conversations ADD COLUMN auto_turns_used INTEGER NOT NULL DEFAULT 0",
)

_V4_STATEMENTS: tuple[str, ...] = (
    "CREATE TABLE IF NOT EXISTS conversation_participants ("
    "conversation_id INTEGER NOT NULL REFERENCES conversations(id), "
    "participant_id TEXT NOT NULL, "
    "position INTEGER NOT NULL, "
    "joined_at TEXT NOT NULL, "
    "PRIMARY KEY (conversation_id, participant_id))",
    "CREATE INDEX IF NOT EXISTS idx_conversation_participants_position "
    "ON conversation_participants(conversation_id, position)",
)

_V5_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE conversations ADD COLUMN kickoff_first INTEGER NOT NULL DEFAULT 0",
)

_V6_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE conversations ADD COLUMN routing_mode TEXT NOT NULL "
    "DEFAULT 'round_robin'",
    "ALTER TABLE conversations ADD COLUMN judge_participant TEXT",
    "ALTER TABLE conversation_participants ADD COLUMN role TEXT",
)

_V7_STATEMENTS: tuple[str, ...] = (
    "CREATE TABLE IF NOT EXISTS site_profiles ("
    "host TEXT PRIMARY KEY, "
    "selectors TEXT NOT NULL, "
    "source TEXT NOT NULL DEFAULT 'teach', "
    "updated_at TEXT NOT NULL)",
)

_V8_STATEMENTS: tuple[str, ...] = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5("
    "body, sender, tokenize='porter unicode61')",
    "CREATE TABLE IF NOT EXISTS memory_pins ("
    "message_id INTEGER PRIMARY KEY, "
    "pack_name TEXT NOT NULL, "
    "pinned_at TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS idx_memory_pins_pack "
    "ON memory_pins(pack_name)",
    "INSERT INTO messages_fts(rowid, body, sender) "
    "SELECT id, body, sender FROM messages",
    "CREATE TRIGGER IF NOT EXISTS trg_messages_fts_ai "
    "AFTER INSERT ON messages BEGIN "
    "INSERT INTO messages_fts(rowid, body, sender) "
    "VALUES (NEW.id, NEW.body, NEW.sender); "
    "END",
    "CREATE TRIGGER IF NOT EXISTS trg_messages_fts_au "
    "AFTER UPDATE OF body, sender ON messages BEGIN "
    "DELETE FROM messages_fts WHERE rowid = OLD.id; "
    "INSERT INTO messages_fts(rowid, body, sender) "
    "VALUES (NEW.id, NEW.body, NEW.sender); "
    "END",
    "CREATE TRIGGER IF NOT EXISTS trg_messages_fts_ad "
    "AFTER DELETE ON messages BEGIN "
    "DELETE FROM messages_fts WHERE rowid = OLD.id; "
    "END",
)

_MIGRATIONS: tuple[tuple[int, str, tuple[str, ...]], ...] = (
    (
        1,
        "baseline: agents, projects, conversations, messages, tasks, "
        "approvals, context entries",
        _V1_STATEMENTS,
    ),
    (
        2,
        "participant relay: agent participant fields, message approval_state, meta",
        _V2_STATEMENTS,
    ),
    (
        3,
        "auto talk: conversation auto_relay, max_turns, auto_turns_used",
        _V3_STATEMENTS,
    ),
    (
        4,
        "conversation participants: conversation_participants membership table",
        _V4_STATEMENTS,
    ),
    (
        5,
        "kickoff first: conversation kickoff_first",
        _V5_STATEMENTS,
    ),
    (
        6,
        "n-way routing: conversation routing_mode and judge_participant, "
        "participant role",
        _V6_STATEMENTS,
    ),
    (
        7,
        "site profiles: site_profiles teach overrides keyed by host",
        _V7_STATEMENTS,
    ),
    (
        8,
        "fts memory: messages_fts full-text index with sync triggers, "
        "memory_pins packs",
        _V8_STATEMENTS,
    ),
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_json(text: Any, fallback: Any) -> Any:
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        logger.warning("failed to parse stored JSON value; using fallback")
        return fallback


def _parse_timestamp(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _effective_max(value: Any) -> int:
    """Legacy rows may carry max_turns 0 or NULL; treat those as 5."""
    try:
        effective = int(value or 0)
    except (TypeError, ValueError):
        return DEFAULT_MAX_TURNS
    return effective if effective >= MIN_TURNS else DEFAULT_MAX_TURNS


def _clamp_limit(limit: Any) -> int:
    """0 or negative means the documented default 100; cap at 1000."""
    try:
        value = int(limit or 0)
    except (TypeError, ValueError):
        return 100
    if value <= 0:
        return 100
    return min(value, 1000)


def _search_limit(limit: Any) -> int:
    """Search limit: missing, invalid, 0 or negative means 20; cap at 100."""
    try:
        value = int(limit or 20)
    except (TypeError, ValueError):
        return 20
    if value <= 0:
        return 20
    return min(value, 100)


def _fts_match_query(query: Any) -> str:
    """Quote each whitespace token as an FTS5 phrase, doubling inner quotes."""
    tokens = str(query or "").split()[:16]
    return " ".join(
        '"' + token.replace('"', '""') + '"' for token in tokens
    )


def _pin_now() -> str:
    """Pin timestamp with microsecond precision so pin order is stable."""
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )


def _sanitize_display_label(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).replace("[", " ").replace("]", " ").replace("\r", " ").replace("\n", " ")
    cleaned = " ".join(text.split())
    return cleaned or None


def _redact(value: Any, _depth: int = 0) -> Any:
    """Strip mappings whose key name looks secret-bearing, recursively."""
    if _depth > 32:
        return "[truncated]"
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(part in lowered for part in _SECRET_KEY_PARTS):
                continue
            cleaned[key] = _redact(item, _depth + 1)
        return cleaned
    if isinstance(value, list):
        return [_redact(item, _depth + 1) for item in value]
    return value


def _coerce_capabilities(capabilities: Any) -> list[str]:
    if capabilities is None:
        return []
    if isinstance(capabilities, str):
        text = capabilities.strip()
        if text.startswith("["):
            parsed = _parse_json(text, [])
            if isinstance(parsed, list):
                return [str(item) for item in parsed]
            return []
        return [part.strip() for part in text.split(",") if part.strip()]
    if isinstance(capabilities, (list, tuple, set, frozenset)):
        return [str(item) for item in capabilities]
    return [str(capabilities)]


class BridgeStore:
    """SQLite persistence for agents, projects, conversations, and more."""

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

    # -- connection and migrations -----------------------------------------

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
                conn.execute("PRAGMA busy_timeout = 30000")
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

    # -- row helpers --------------------------------------------------------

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
        return conversation

    # -- agents -------------------------------------------------------------

    def register_agent(
        self,
        name: str,
        kind: str = "agent",
        capabilities: Any = None,
        metadata: Any = None,
        participant_id: str | None = None,
        display_label: str | None = None,
        role: str | None = None,
        cwd: str | None = None,
        branch: str | None = None,
    ) -> dict[str, Any]:
        name = str(name or "").strip()
        if not name:
            raise ValueError("agent name is required")
        caps = _coerce_capabilities(capabilities)
        meta = metadata if isinstance(metadata, dict) else ({} if metadata is None else metadata)
        if not isinstance(meta, dict):
            raise ValueError("agent metadata must be an object")
        participant = str(participant_id).strip() if participant_id else name
        display_label = _sanitize_display_label(display_label)
        stored_cwd = _posix_path(cwd) if cwd else None
        now = _utc_now()
        with self._lock:
            try:
                with self._immediate():
                    owner = self.connection.execute(
                        "SELECT name FROM agents WHERE participant_id = ? "
                        "AND name != ?",
                        (participant, name),
                    ).fetchone()
                    if owner is not None:
                        raise ValueError(
                            f"participant_id {participant!r} is already in use"
                        )
                    existing = self.connection.execute(
                        "SELECT name FROM agents WHERE name = ?", (name,)
                    ).fetchone()
                    if existing is None:
                        self.connection.execute(
                            "INSERT INTO agents(name, kind, capabilities, metadata, "
                            "last_seen_at, created_at, participant_id, display_label, "
                            "role, cwd, branch) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                name, str(kind or "agent"), json.dumps(caps),
                                json.dumps(meta), now, now, participant,
                                display_label, role, stored_cwd, branch,
                            ),
                        )
                    else:
                        self.connection.execute(
                            "UPDATE agents SET kind = ?, capabilities = ?, metadata = ?, "
                            "last_seen_at = ?, participant_id = ?, display_label = ?, "
                            "role = ?, cwd = ?, branch = ? WHERE name = ?",
                            (
                                str(kind or "agent"), json.dumps(caps), json.dumps(meta),
                                now, participant, display_label, role, stored_cwd,
                                branch, name,
                            ),
                        )
            except sqlite3.IntegrityError as error:
                raise ValueError(
                    f"participant_id {participant!r} is already in use"
                ) from error
        agent = self.get_agent(name)
        assert agent is not None
        return agent

    def register_tab(
        self,
        participant_id: str,
        label: str | None = None,
        site: str | None = None,
    ) -> dict[str, Any]:
        """Register or update a browser tab participant.

        Idempotent upsert keyed by participant_id: the agent name is the
        participant_id, kind is "browser", display_label is the label (or
        the participant_id when no label is given), and capabilities holds
        the site when one is given.
        """
        participant = str(participant_id or "").strip()
        if not TAB_PARTICIPANT_RE.match(participant):
            raise ValueError(
                "participant_id must match tab:[a-z0-9][a-z0-9-]* "
                f"(got {participant!r})"
            )
        display = str(label).strip() if label and str(label).strip() else participant
        site_text = str(site).strip() if site and str(site).strip() else ""
        capabilities = [site_text] if site_text else []
        return self.register_agent(
            participant,
            kind="browser",
            capabilities=capabilities,
            participant_id=participant,
            display_label=display,
        )

    def get_agent_by_participant(
        self, participant_id: str, now: Any = None
    ) -> dict[str, Any] | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT name, kind, capabilities, metadata, last_seen_at, created_at, "
                "participant_id, display_label, role, cwd, branch "
                "FROM agents WHERE participant_id = ?",
                (str(participant_id),),
            ).fetchone()
        return self._agent_dict(row, now) if row else None

    def heartbeat(self, name: str) -> dict[str, Any]:
        now = _utc_now()
        with self._lock:
            cursor = self.connection.execute(
                "UPDATE agents SET last_seen_at = ? WHERE name = ?", (now, str(name))
            )
            if cursor.rowcount == 0:
                raise KeyError(f"unknown agent {name!r}")
        agent = self.get_agent(str(name))
        assert agent is not None
        return agent

    def get_agent(self, name: str, now: Any = None) -> dict[str, Any] | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT name, kind, capabilities, metadata, last_seen_at, created_at, "
                "participant_id, display_label, role, cwd, branch "
                "FROM agents WHERE name = ?",
                (str(name),),
            ).fetchone()
        return self._agent_dict(row, now) if row else None

    def list_agents(self, now: Any = None) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.connection.execute(
                "SELECT name, kind, capabilities, metadata, last_seen_at, created_at, "
                "participant_id, display_label, role, cwd, branch "
                "FROM agents ORDER BY name"
            ).fetchall()
        return [self._agent_dict(row, now) for row in rows]

    # -- relay mode -----------------------------------------------------------

    def get_relay_mode(self) -> str:
        with self._lock:
            row = self.connection.execute(
                "SELECT value FROM meta WHERE key = ?", (_RELAY_MODE_KEY,)
            ).fetchone()
        if row is None:
            return routing.DEFAULT_RELAY_MODE
        return routing.validate_relay_mode(str(row["value"]))

    def set_relay_mode(self, mode: str) -> str:
        normalized = routing.validate_relay_mode(mode)
        with self._lock:
            self.connection.execute(
                "INSERT INTO meta(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (_RELAY_MODE_KEY, normalized),
            )
        return normalized

    # -- tiny meta get/set helpers over the existing meta table ---------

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

    @staticmethod
    def _consensus_reset_key(conversation_id: int) -> str:
        return f"consensus_reset:{int(conversation_id)}"

    @staticmethod
    def _consensus_synthesized_key(conversation_id: int) -> str:
        return f"consensus_synthesized:{int(conversation_id)}"

    def _consensus_reset_after_id_locked(self, conversation_id: int) -> int:
        raw = self._get_meta(self._consensus_reset_key(conversation_id))
        try:
            return int(raw or 0)
        except (TypeError, ValueError):
            return 0

    def _consensus_synthesized_after_id_locked(self, conversation_id: int) -> int:
        raw = self._get_meta(self._consensus_synthesized_key(conversation_id))
        try:
            return int(raw or 0)
        except (TypeError, ValueError):
            return 0

    def _set_consensus_state_locked(
        self,
        conversation_id: int,
        reset_after_id: int | None = None,
        synthesized_after_id: int | None = None,
    ) -> None:
        if reset_after_id is not None:
            if int(reset_after_id) > 0:
                self._set_meta(
                    self._consensus_reset_key(conversation_id),
                    str(int(reset_after_id)),
                )
            else:
                self._delete_meta(self._consensus_reset_key(conversation_id))
        if synthesized_after_id is not None:
            if int(synthesized_after_id) > 0:
                self._set_meta(
                    self._consensus_synthesized_key(conversation_id),
                    str(int(synthesized_after_id)),
                )
            else:
                self._delete_meta(
                    self._consensus_synthesized_key(conversation_id)
                )

    def _max_message_id_locked(self, conversation_id: int) -> int:
        row = self.connection.execute(
            "SELECT COALESCE(MAX(id), 0) AS max_id FROM messages "
            "WHERE conversation_id = ?",
            (int(conversation_id),),
        ).fetchone()
        return int(row["max_id"] or 0)

    def consensus_votes_reset(self, conversation_id: int) -> dict[str, Any]:
        """Reset consensus votes for a conversation.

        Only sentinel messages with an id greater than the current
        maximum message id count from now on, and any delivered
        synthesis marker is cleared. Returns the conversation dict.
        Raises KeyError for an unknown conversation.
        """
        cid = int(conversation_id)
        with self._lock:
            row = self.connection.execute(
                "SELECT id FROM conversations WHERE id = ?", (cid,)
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            self._set_consensus_state_locked(
                cid,
                reset_after_id=self._max_message_id_locked(cid),
                synthesized_after_id=0,
            )
        conversation = self.get_conversation(cid)
        assert conversation is not None
        return conversation

    def _is_consensus_complete_locked(
        self,
        conversation_id: int,
        members: list[str],
        judge_participant: str | None,
    ) -> bool:
        voters = [
            member
            for member in members
            if member != "user" and member != judge_participant
        ]
        if not voters:
            return False
        voter_set = set(voters)
        reset_after = self._consensus_reset_after_id_locked(
            int(conversation_id)
        )
        rows = self.connection.execute(
            "SELECT id, sender, body FROM messages "
            "WHERE conversation_id = ? AND id > ? ORDER BY id ASC",
            (int(conversation_id), reset_after),
        ).fetchall()
        voted: set[str] = set()
        for row in rows:
            if voted >= voter_set:
                break
            if not routing.is_done_sentinel(row["body"]):
                continue
            sender_text = str(row["sender"] or "")
            voter: str | None = None
            if sender_text in voter_set:
                voter = sender_text
            else:
                resolved = self._resolve_sender_participant_locked(sender_text)
                if resolved in voter_set:
                    voter = resolved
            if voter is not None:
                voted.add(voter)
        return voted >= voter_set

    def consensus_complete(self, conversation_id: int) -> bool:
        """True when every current non-judge member has voted [DONE].

        Votes are sentinel messages stored after the last reset point
        (see ``consensus_votes_reset``). Returns False for conversations
        that are not in consensus mode. Raises KeyError for an unknown
        conversation.
        """
        cid = int(conversation_id)
        with self._lock:
            row = self.connection.execute(
                "SELECT routing_mode, judge_participant FROM conversations "
                "WHERE id = ?",
                (cid,),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            try:
                mode = routing.validate_routing_mode(
                    row["routing_mode"] or routing.DEFAULT_ROUTING_MODE
                )
            except ValueError:
                mode = routing.DEFAULT_ROUTING_MODE
            if mode != "consensus":
                return False
            members = [
                entry["participant_id"]
                for entry in self._list_participants_locked(cid)
            ]
            judge_value = row["judge_participant"]
            judge_text = (
                str(judge_value).strip() if judge_value else None
            ) or None
            return self._is_consensus_complete_locked(cid, members, judge_text)

    # -- remote MCP settings ----------------------------------------------------

    def get_remote_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = self.connection.execute(
                "SELECT key, value FROM meta WHERE key IN (?, ?, ?)",
                (_REMOTE_ENABLED_KEY, _REMOTE_TUNNEL_HOST_KEY, _REMOTE_AUTO_APPROVE_KEY),
            ).fetchall()
        values = {str(row["key"]): str(row["value"]) for row in rows}
        tunnel = values.get(_REMOTE_TUNNEL_HOST_KEY, "").strip()
        return {
            "enabled": values.get(_REMOTE_ENABLED_KEY) == "true",
            "tunnel_host": tunnel or None,
            "auto_approve": values.get(_REMOTE_AUTO_APPROVE_KEY) == "true",
        }

    def set_remote_settings(
        self,
        enabled: bool | None = None,
        tunnel_host: Any = _UNSET,
        auto_approve: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if enabled is not None:
                self.connection.execute(
                    "INSERT INTO meta(key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (_REMOTE_ENABLED_KEY, "true" if enabled else "false"),
                )
            if tunnel_host is not _UNSET:
                if tunnel_host is None:
                    self.connection.execute(
                        "DELETE FROM meta WHERE key = ?", (_REMOTE_TUNNEL_HOST_KEY,)
                    )
                else:
                    self.connection.execute(
                        "INSERT INTO meta(key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (_REMOTE_TUNNEL_HOST_KEY, str(tunnel_host).strip()),
                    )
            if auto_approve is not None:
                self.connection.execute(
                    "INSERT INTO meta(key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (_REMOTE_AUTO_APPROVE_KEY, "true" if auto_approve else "false"),
                )
        return self.get_remote_settings()

    # -- site profiles ----------------------------------------------------------

    @staticmethod
    def _site_host_text(host: Any) -> str:
        return str(host or "").strip().lower().rstrip(".")

    def get_site_profile(self, host: Any) -> dict[str, Any] | None:
        host_text = self._site_host_text(host)
        if not host_text:
            return None
        with self._lock:
            row = self.connection.execute(
                "SELECT host, selectors, source, updated_at "
                "FROM site_profiles WHERE host = ?",
                (host_text,),
            ).fetchone()
        if row is None:
            return None
        selectors = _parse_json(row["selectors"], {})
        if not isinstance(selectors, dict):
            selectors = {}
        return {
            "host": str(row["host"]),
            "selectors": selectors,
            "source": str(row["source"]),
            "updated_at": row["updated_at"],
        }

    def set_site_profile(
        self, host: Any, selectors: Any, source: str = "teach"
    ) -> dict[str, Any]:
        """Store a taught selector profile for a host, merged over the catalog.

        Partial profiles are accepted: any of the six selector fields not
        supplied is filled from the catalog entry for the host when one
        exists. Fields still missing after that merge, supplied fields
        that are not non-empty lists of non-empty strings, unknown field
        names, and empty hosts all raise ValueError.
        """
        if not isinstance(host, str) or not host.strip():
            raise ValueError("host is required and must be a non-empty string")
        host_text = self._site_host_text(host)
        if not host_text:
            raise ValueError("host is required and must be a non-empty string")
        if not isinstance(selectors, dict):
            raise ValueError("selectors must be an object")
        unknown = [
            str(field)
            for field in selectors
            if field not in site_catalog.SELECTOR_FIELDS
        ]
        if unknown:
            raise ValueError(
                f"unknown selector fields: {', '.join(sorted(unknown))}"
            )
        catalog_entry = site_catalog.get_site(host_text)
        catalog_selectors = (
            catalog_entry["selectors"] if catalog_entry is not None else {}
        )
        merged: dict[str, list[str]] = {}
        missing: list[str] = []
        for field in site_catalog.SELECTOR_FIELDS:
            if field in selectors:
                value = selectors[field]
                if not isinstance(value, list) or not value:
                    raise ValueError(
                        f"selectors.{field} must be a non-empty list "
                        "of non-empty strings"
                    )
                cleaned: list[str] = []
                for item in value:
                    if not isinstance(item, str) or not item.strip():
                        raise ValueError(
                            f"selectors.{field} must be a non-empty list "
                            "of non-empty strings"
                        )
                    cleaned.append(item.strip())
                merged[field] = cleaned
            elif field in catalog_selectors:
                merged[field] = [str(item) for item in catalog_selectors[field]]
            else:
                missing.append(field)
        if missing:
            raise ValueError(
                f"missing selector fields for {host_text}: {', '.join(missing)}"
            )
        source_text = str(source or "teach").strip() or "teach"
        now = _utc_now()
        with self._lock:
            self.connection.execute(
                "INSERT INTO site_profiles(host, selectors, source, updated_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(host) DO UPDATE SET selectors = excluded.selectors, "
                "source = excluded.source, updated_at = excluded.updated_at",
                (host_text, json.dumps(merged), source_text, now),
            )
        profile = self.get_site_profile(host_text)
        assert profile is not None
        return profile

    def delete_site_profile(self, host: Any) -> bool:
        host_text = self._site_host_text(host)
        if not host_text:
            return False
        with self._lock:
            cursor = self.connection.execute(
                "DELETE FROM site_profiles WHERE host = ?", (host_text,)
            )
        return cursor.rowcount > 0

    def propose_remote_message(
        self,
        conversation_id: int,
        body: str,
        sender_label: str | None = None,
    ) -> dict[str, Any]:
        """Insert a remote-MCP proposal.

        Auto-Talk delivers and spends a turn when it is on with budget left.
        Otherwise the proposal falls back to the remote auto-approve setting.
        """
        label = str(sender_label).strip() if sender_label else ""
        sender = f"remote-mcp:{label}" if label else "remote-mcp"
        with self._lock:
            decision = self._consume_auto_turn_locked(int(conversation_id), False)
            message = self.add_message(
                int(conversation_id),
                sender,
                str(body),
                kind="message",
                _auto_decision=decision,
            )
            if decision == "deliver":
                state = "approved"
            elif decision == "pend":
                state = "pending_approval"
            else:
                state = "approved" if self.get_remote_settings()["auto_approve"] else (
                    "pending_approval"
                )
            self.connection.execute(
                "UPDATE messages SET approval_state = ? WHERE id = ?",
                (state, int(message["id"])),
            )
            row = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages WHERE id = ?",
                (int(message["id"]),),
            ).fetchone()
        return self._row_dict(row)

    def propose_patch(
        self,
        conversation_id: int,
        sender: str,
        title: str,
        diff: str,
    ) -> dict[str, Any]:
        """Insert a patch proposal mirroring ``propose_remote_message``.

        The body is the JSON string ``{"title": ..., "diff": ...}`` with
        kind ``"patch"`` so readers can distinguish it from a plain
        message. Approval follows the same auto-turn / remote auto-approve
        logic as a remote proposal.
        """
        diff_text = str(diff or "")
        if len(diff_text) > 60000:
            raise ValueError("diff exceeds 60000 character limit")
        body = json.dumps({"title": str(title or ""), "diff": diff_text})
        with self._lock:
            decision = self._consume_auto_turn_locked(int(conversation_id), False)
            message = self.add_message(
                int(conversation_id),
                str(sender or ""),
                body,
                kind="patch",
                _auto_decision=decision,
            )
            if decision == "deliver":
                state = "approved"
            elif decision == "pend":
                state = "pending_approval"
            else:
                state = "approved" if self.get_remote_settings()["auto_approve"] else (
                    "pending_approval"
                )
            self.connection.execute(
                "UPDATE messages SET approval_state = ? WHERE id = ?",
                (state, int(message["id"])),
            )
            row = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages WHERE id = ?",
                (int(message["id"]),),
            ).fetchone()
        return self._row_dict(row)

    def get_message(self, message_id: int) -> dict[str, Any] | None:
        """Return one message by id, or None when unknown."""
        with self._lock:
            row = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages WHERE id = ?",
                (int(message_id),),
            ).fetchone()
        return self._row_dict(row) if row else None

    # -- projects -----------------------------------------------------------

    def upsert_project(
        self, name: str, root_path: str | None = None
    ) -> dict[str, Any]:
        name = str(name or "").strip()
        if not name:
            raise ValueError("project name is required")
        stored_path = _posix_path(root_path) if root_path else None
        now = _utc_now()
        with self._lock:
            self.connection.execute(
                "INSERT INTO projects(name, root_path, created_at) VALUES (?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET root_path = "
                "COALESCE(excluded.root_path, projects.root_path)",
                (name, stored_path, now),
            )
            row = self.connection.execute(
                "SELECT id, name, root_path, created_at FROM projects WHERE name = ?",
                (name,),
            ).fetchone()
        return self._row_dict(row)

    def get_project(self, name: str) -> dict[str, Any] | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT id, name, root_path, created_at FROM projects WHERE name = ?",
                (str(name),),
            ).fetchone()
        return self._row_dict(row) if row else None

    def list_projects(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.connection.execute(
                "SELECT id, name, root_path, created_at FROM projects ORDER BY name"
            ).fetchall()
        return [self._row_dict(row) for row in rows]

    # -- conversations and messages ----------------------------------------

    # -- conversation participants ----------------------------------------

    def _list_participants_locked(self, conversation_id: int) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT cp.participant_id AS participant_id, "
            "a.display_label AS display_label, cp.role AS role "
            "FROM conversation_participants cp "
            "LEFT JOIN agents a ON a.participant_id = cp.participant_id "
            "WHERE cp.conversation_id = ? "
            "ORDER BY cp.position ASC, cp.joined_at ASC, cp.participant_id ASC",
            (int(conversation_id),),
        ).fetchall()
        participants: list[dict[str, Any]] = []
        for row in rows:
            participant_id = str(row["participant_id"])
            label = row["display_label"]
            role_value = row["role"]
            participants.append(
                {
                    "participant_id": participant_id,
                    "display_label": str(label) if label else participant_id,
                    "role": str(role_value) if role_value else None,
                }
            )
        return participants

    def list_conversation_participants(
        self, conversation_id: int
    ) -> list[dict[str, Any]]:
        """Return conversation members in join order.

        Each entry is ``{"participant_id": ..., "display_label": ...,
        "role": ...}`` where role is a per-conversation role or None.
        """
        with self._lock:
            return self._list_participants_locked(int(conversation_id))

    def _add_conversation_member_locked(
        self,
        conversation_id: int,
        participant_id: str,
        role: str | None = None,
    ) -> None:
        existing = self.connection.execute(
            "SELECT participant_id FROM conversation_participants "
            "WHERE conversation_id = ? AND participant_id = ?",
            (int(conversation_id), participant_id),
        ).fetchone()
        if existing is not None:
            if role is not None:
                self.connection.execute(
                    "UPDATE conversation_participants SET role = ? "
                    "WHERE conversation_id = ? AND participant_id = ?",
                    (role, int(conversation_id), participant_id),
                )
            return
        row = self.connection.execute(
            "SELECT COALESCE(MAX(position), -1) AS max_position "
            "FROM conversation_participants WHERE conversation_id = ?",
            (int(conversation_id),),
        ).fetchone()
        position = int(row["max_position"]) + 1
        self.connection.execute(
            "INSERT INTO conversation_participants(conversation_id, "
            "participant_id, position, joined_at, role) VALUES (?, ?, ?, ?, ?)",
            (int(conversation_id), participant_id, position, _utc_now(), role),
        )

    def add_conversation_member(
        self,
        conversation_id: int,
        participant_id: str,
        role: str | None = None,
    ) -> dict[str, Any]:
        """Join a participant to a conversation, preserving first position."""
        participant = str(participant_id or "").strip()
        if not participant:
            raise ValueError("participant_id is required")
        validated_role = routing.validate_role(role) if role is not None else None
        with self._lock, self._immediate():
            conv = self.connection.execute(
                "SELECT id FROM conversations WHERE id = ?", (int(conversation_id),)
            ).fetchone()
            if conv is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            self._add_conversation_member_locked(
                int(conversation_id), participant, validated_role
            )
            participants = self._list_participants_locked(int(conversation_id))
        for entry in participants:
            if entry["participant_id"] == participant:
                return entry
        return {
            "participant_id": participant,
            "display_label": participant,
            "role": validated_role,
        }

    def set_participant_role(
        self, conversation_id: int, participant_id: str, role: Any = None
    ) -> list[dict[str, Any]]:
        """Set or clear a member's per-conversation role.

        Returns the updated participants list in join order. Passing
        ``role=None`` clears the role. Raises KeyError for an unknown
        conversation and ValueError for a non-member or invalid role.
        """
        participant = str(participant_id or "").strip()
        if not participant:
            raise ValueError("participant_id is required")
        validated_role = routing.validate_role(role)
        with self._lock:
            conv = self.connection.execute(
                "SELECT id FROM conversations WHERE id = ?", (int(conversation_id),)
            ).fetchone()
            if conv is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            member = self.connection.execute(
                "SELECT participant_id FROM conversation_participants "
                "WHERE conversation_id = ? AND participant_id = ?",
                (int(conversation_id), participant),
            ).fetchone()
            if member is None:
                raise ValueError(
                    f"participant {participant!r} is not a member of "
                    f"conversation {conversation_id}"
                )
            self.connection.execute(
                "UPDATE conversation_participants SET role = ? "
                "WHERE conversation_id = ? AND participant_id = ?",
                (validated_role, int(conversation_id), participant),
            )
            return self._list_participants_locked(int(conversation_id))

    def set_conversation_routing(
        self,
        conversation_id: int,
        routing_mode: Any = None,
        judge_participant: Any = _UNSET,
    ) -> dict[str, Any]:
        """Update a conversation's routing mode and judge participant.

        Omitting ``routing_mode`` (or passing None) keeps the current
        mode. Omitting ``judge_participant`` keeps the stored judge;
        passing None explicitly clears it. Judge and consensus modes
        require a non-null judge who is a registered participant and
        a member of the conversation. Switching into consensus resets
        its done votes to messages stored afterwards.
        """
        with self._lock:
            row = self.connection.execute(
                "SELECT routing_mode, judge_participant FROM conversations "
                "WHERE id = ?",
                (int(conversation_id),),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            if routing_mode is None:
                next_mode = routing.validate_routing_mode(
                    row["routing_mode"] or routing.DEFAULT_ROUTING_MODE
                )
            else:
                next_mode = routing.validate_routing_mode(routing_mode)
            if judge_participant is _UNSET:
                stored_judge = row["judge_participant"]
                next_judge = str(stored_judge).strip() if stored_judge else None
            elif judge_participant is None:
                next_judge = None
            else:
                judge_text = str(judge_participant).strip()
                next_judge = judge_text or None
            if next_judge is not None:
                agent_row = self.connection.execute(
                    "SELECT name FROM agents WHERE participant_id = ?",
                    (next_judge,),
                ).fetchone()
                if agent_row is None:
                    raise ValueError(f"unknown participant {next_judge!r}")
                member = self.connection.execute(
                    "SELECT participant_id FROM conversation_participants "
                    "WHERE conversation_id = ? AND participant_id = ?",
                    (int(conversation_id), next_judge),
                ).fetchone()
                if member is None:
                    raise ValueError(
                        f"judge participant {next_judge!r} is not a member "
                        f"of conversation {conversation_id}"
                    )
            if next_mode in ("judge", "consensus") and next_judge is None:
                raise ValueError(
                    "judge_participant is required for "
                    f"{next_mode} routing mode"
                )
            try:
                previous_mode = routing.validate_routing_mode(
                    row["routing_mode"] or routing.DEFAULT_ROUTING_MODE
                )
            except ValueError:
                previous_mode = routing.DEFAULT_ROUTING_MODE
            stored_judge = row["judge_participant"]
            previous_judge = (
                str(stored_judge).strip() if stored_judge else None
            ) or None
            self.connection.execute(
                "UPDATE conversations SET routing_mode = ?, "
                "judge_participant = ?, updated_at = ? WHERE id = ?",
                (next_mode, next_judge, _utc_now(), int(conversation_id)),
            )
            if next_mode == "consensus" and (
                previous_mode != "consensus" or previous_judge != next_judge
            ):
                self._set_consensus_state_locked(
                    int(conversation_id),
                    reset_after_id=self._max_message_id_locked(
                        int(conversation_id)
                    ),
                    synthesized_after_id=0,
                )
        conversation = self.get_conversation(int(conversation_id))
        assert conversation is not None
        return conversation

    def _resolve_sender_participant_locked(self, sender_text: str) -> str | None:
        """Resolve a sender string to a registered participant_id, if any."""
        row = self.connection.execute(
            "SELECT participant_id FROM agents WHERE participant_id = ?",
            (sender_text,),
        ).fetchone()
        if row is not None:
            return str(row["participant_id"])
        row = self.connection.execute(
            "SELECT participant_id FROM agents WHERE name = ?", (sender_text,)
        ).fetchone()
        if row is not None and row["participant_id"]:
            return str(row["participant_id"])
        row = self.connection.execute(
            "SELECT participant_id FROM agents WHERE display_label = ?",
            (sender_text,),
        ).fetchone()
        if row is not None and row["participant_id"]:
            return str(row["participant_id"])
        return None

    def create_conversation(
        self,
        title: str,
        project_id: int | None = None,
        channel: str = "shared",
        created_by: str | None = None,
        status: str = "open",
        pair_participants: Any = None,
        routing_mode: Any = "round_robin",
        judge_participant: Any = None,
        member_roles: Any = None,
        max_turns: Any = DEFAULT_MAX_TURNS,
    ) -> dict[str, Any]:
        title = str(title or "").strip()
        if not title:
            raise ValueError("conversation title is required")
        if isinstance(max_turns, bool) or not isinstance(max_turns, int) or not MIN_TURNS <= max_turns <= MAX_TURNS:
            raise ValueError("max_turns must be an integer between 1 and 50")
        if routing_mode is None:
            routing_mode = routing.DEFAULT_ROUTING_MODE
        normalized_routing = routing.validate_routing_mode(routing_mode)
        judge_text = (
            str(judge_participant).strip() if judge_participant else None
        )
        if judge_text == "":
            judge_text = None
        normalized_member_roles: dict[str, str | None] = {}
        if member_roles is not None:
            if not isinstance(member_roles, dict):
                raise ValueError("member_roles must be an object")
            for raw_pid, raw_role in member_roles.items():
                pid_text = str(raw_pid or "").strip()
                if not pid_text:
                    raise ValueError(
                        "member_roles keys must be non-empty participant ids"
                    )
                normalized_member_roles[pid_text] = routing.validate_role(raw_role)
        now = _utc_now()
        with self._lock:
            pair_list: list[str] = []
            if pair_participants is not None:
                if not isinstance(pair_participants, (list, tuple)):
                    raise ValueError("pair_participants must be a list")
                if len(pair_participants) > 5:
                    raise ValueError(
                        "pair_participants must contain at most 5 participants"
                    )
                for raw in pair_participants:
                    participant = str(raw or "").strip()
                    if not participant:
                        raise ValueError(
                            "pair_participants entries must be non-empty"
                        )
                    agent_row = self.connection.execute(
                        "SELECT name FROM agents WHERE participant_id = ?",
                        (participant,),
                    ).fetchone()
                    if agent_row is None:
                        raise ValueError(f"unknown participant {participant!r}")
                    pair_list.append(participant)
            for pid_text in normalized_member_roles:
                if pid_text not in pair_list:
                    raise ValueError(
                        f"unknown participant {pid_text!r} in member_roles"
                    )
            if normalized_routing in ("judge", "consensus") and judge_text is None:
                raise ValueError(
                    "judge_participant is required for "
                    f"{normalized_routing} routing mode"
                )
            if judge_text is not None:
                agent_row = self.connection.execute(
                    "SELECT name FROM agents WHERE participant_id = ?",
                    (judge_text,),
                ).fetchone()
                if agent_row is None:
                    raise ValueError(f"unknown participant {judge_text!r}")
                if judge_text not in pair_list:
                    raise ValueError(
                        f"judge participant {judge_text!r} is not a member "
                        "of the conversation"
                    )
            cursor = self.connection.execute(
                "INSERT INTO conversations(project_id, title, channel, status, "
                "created_by, created_at, updated_at, routing_mode, "
                "judge_participant, max_turns) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (project_id, title, str(channel or "shared"), str(status or "open"),
                 created_by, now, now, normalized_routing, judge_text, int(max_turns)),
            )
            cid = int(cursor.lastrowid)
            for participant in pair_list:
                self._add_conversation_member_locked(
                    cid, participant, normalized_member_roles.get(participant)
                )
        conv = self.get_conversation(cid)
        assert conv is not None
        return conv

    def get_conversation(self, conversation_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self.connection.execute(
                f"SELECT {_CONVERSATION_COLUMNS} FROM conversations WHERE id = ?",
                (int(conversation_id),),
            ).fetchone()
            if row is None:
                return None
            conversation = self._conversation_dict(row)
            conversation["participants"] = self._list_participants_locked(
                int(conversation_id)
            )
        return conversation

    def list_conversations(self, status: str | None = None) -> list[dict[str, Any]]:
        query = f"SELECT {_CONVERSATION_COLUMNS} FROM conversations"
        params: tuple[Any, ...] = ()
        if status:
            query += " WHERE status = ?"
            params = (str(status),)
        query += " ORDER BY updated_at DESC, id DESC"
        conversations: list[dict[str, Any]] = []
        with self._lock:
            rows = self.connection.execute(query, params).fetchall()
            for row in rows:
                conversation = self._conversation_dict(row)
                conversation["participants"] = self._list_participants_locked(
                    int(row["id"])
                )
                conversations.append(conversation)
        return conversations

    def fork_conversation(
        self, conversation_id: int, upto_message_id: int
    ) -> dict[str, Any]:
        """Fork a conversation at ``upto_message_id`` and return the copy.

        Copies title (with `` (fork)`` appended unless already present),
        channel, project, status, routing mode, judge, kickoff flag,
        max turns, members with roles and positions, and messages with
        id up to the fork point. Copied messages keep sender, recipient,
        kind, status, body, timestamps, and to_participant; approval
        state is preserved except already-delivered copies normalize to
        None, and reply_to is remapped into the fork.
        The fork starts with auto_relay off and zero turns used, and a
        consensus fork starts a fresh vote round. An upto id beyond the
        last message clamps to the last message.

        Raises KeyError for an unknown conversation and ValueError when
        upto_message_id is not an integer, the conversation has no
        messages, or it precedes the first message.
        """
        if isinstance(upto_message_id, bool) or not isinstance(
            upto_message_id, int
        ):
            raise ValueError("upto_message_id must be an integer")
        cid = int(conversation_id)
        with self._lock:
            conv = self.connection.execute(
                f"SELECT {_CONVERSATION_COLUMNS} FROM conversations WHERE id = ?",
                (cid,),
            ).fetchone()
            if conv is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            if str(conv["status"] or "") == "deleted":
                raise ValueError("conversation is deleted")
            message_rows = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages "
                "WHERE conversation_id = ? ORDER BY id ASC",
                (cid,),
            ).fetchall()
            if not message_rows:
                raise ValueError(
                    "conversation has no messages to fork from "
                    f"(upto_message_id {upto_message_id})"
                )
            first_id = int(message_rows[0]["id"])
            last_id = int(message_rows[-1]["id"])
            if upto_message_id < first_id:
                raise ValueError(
                    f"upto_message_id {upto_message_id} precedes the first "
                    f"message {first_id} of conversation {cid}"
                )
            effective_upto = min(int(upto_message_id), last_id)
            copied_rows = [
                row for row in message_rows if int(row["id"]) <= effective_upto
            ]
            member_rows = self.connection.execute(
                "SELECT participant_id, position, joined_at, role "
                "FROM conversation_participants WHERE conversation_id = ? "
                "ORDER BY position ASC, joined_at ASC, participant_id ASC",
                (cid,),
            ).fetchall()
            title_text = str(conv["title"] or "")
            if not title_text.endswith(" (fork)"):
                title_text = f"{title_text} (fork)"
            try:
                routing_mode_value = routing.validate_routing_mode(
                    conv["routing_mode"] or routing.DEFAULT_ROUTING_MODE
                )
            except ValueError:
                routing_mode_value = routing.DEFAULT_ROUTING_MODE
            judge_value = conv["judge_participant"]
            judge_text = (
                str(judge_value).strip() if judge_value else None
            ) or None
            status_text = str(conv["status"] or "open")
            now = _utc_now()
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = self.connection.execute(
                    "INSERT INTO conversations(project_id, title, channel, "
                    "status, created_by, created_at, updated_at, auto_relay, "
                    "max_turns, auto_turns_used, kickoff_first, routing_mode, "
                    "judge_participant) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, 0, ?, ?, ?)",
                    (
                        conv["project_id"],
                        title_text,
                        str(conv["channel"] or "shared"),
                        status_text,
                        conv["created_by"],
                        now,
                        now,
                        _effective_max(conv["max_turns"]),
                        1 if conv["kickoff_first"] else 0,
                        routing_mode_value,
                        judge_text,
                    ),
                )
                new_id = int(cursor.lastrowid)
                for member in member_rows:
                    self.connection.execute(
                        "INSERT INTO conversation_participants("
                        "conversation_id, participant_id, position, "
                        "joined_at, role) VALUES (?, ?, ?, ?, ?)",
                        (
                            new_id,
                            str(member["participant_id"]),
                            int(member["position"]),
                            str(member["joined_at"] or now),
                            member["role"],
                        ),
                    )
                id_map: dict[int, int] = {}
                for row in copied_rows:
                    old_id = int(row["id"])
                    old_reply = row["reply_to"]
                    new_reply = (
                        id_map.get(int(old_reply))
                        if old_reply is not None
                        else None
                    )
                    copied_state = row["approval_state"]
                    if copied_state in (None, "approved"):
                        # Already delivered: None-equivalent in the fork.
                        # Pending and rejected copies keep their state so
                        # a fork cannot launder a gated message to visible.
                        copied_state = None
                    message_cursor = self.connection.execute(
                        "INSERT INTO messages(conversation_id, sender, "
                        "recipient, kind, body, reply_to, status, "
                        "created_at, to_participant, approval_state) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            new_id,
                            row["sender"],
                            row["recipient"],
                            row["kind"],
                            row["body"],
                            new_reply,
                            row["status"],
                            row["created_at"],
                            row["to_participant"],
                            copied_state,
                        ),
                    )
                    id_map[old_id] = int(message_cursor.lastrowid)
                if routing_mode_value == "consensus" and copied_rows:
                    self._set_consensus_state_locked(
                        new_id,
                        reset_after_id=id_map[int(copied_rows[-1]["id"])],
                        synthesized_after_id=0,
                    )
                self.connection.execute("COMMIT")
            except BaseException:
                try:
                    self.connection.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
        fork = self.get_conversation(new_id)
        assert fork is not None
        return fork

    def participant_metrics(self, conversation_id: int) -> list[dict[str, Any]]:
        """Return per-member message metrics in join order.

        Each entry has participant_id, display_label, role,
        message_count, last_reply_at, avg_reply_gap_seconds, and
        last_gap_seconds. A reply gap pairs a message addressed to the
        participant (to_participant or recipient naming them) with
        their next message in the conversation; both gaps are None
        when there is no such pair. Raises KeyError for an unknown
        conversation.
        """
        cid = int(conversation_id)
        with self._lock:
            conv = self.connection.execute(
                "SELECT id FROM conversations WHERE id = ?", (cid,)
            ).fetchone()
            if conv is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            participants = self._list_participants_locked(cid)
            member_ids = [
                entry["participant_id"] for entry in participants
            ]
            member_set = set(member_ids)
            rows = self.connection.execute(
                "SELECT id, sender, recipient, created_at, to_participant "
                "FROM messages WHERE conversation_id = ? ORDER BY id ASC",
                (cid,),
            ).fetchall()
            own: dict[str, list[tuple[int, str]]] = {
                pid: [] for pid in member_ids
            }
            incoming: dict[str, list[tuple[int, Any]]] = {
                pid: [] for pid in member_ids
            }
            for row in rows:
                message_id = int(row["id"])
                sender_text = str(row["sender"] or "")
                sender_pid: str | None = None
                if sender_text in member_set:
                    sender_pid = sender_text
                else:
                    resolved = self._resolve_sender_participant_locked(
                        sender_text
                    )
                    if resolved in member_set:
                        sender_pid = resolved
                if sender_pid is not None:
                    own[sender_pid].append(
                        (message_id, str(row["created_at"]))
                    )
                targets: set[str] = set()
                to_value = row["to_participant"]
                to_text = str(to_value).strip() if to_value else ""
                if to_text in member_set:
                    targets.add(to_text)
                recipient_value = row["recipient"]
                recipient_text = (
                    str(recipient_value).strip() if recipient_value else ""
                )
                if recipient_text and recipient_text != "*":
                    if recipient_text in member_set:
                        targets.add(recipient_text)
                    else:
                        resolved_recipient = (
                            self._resolve_sender_participant_locked(
                                recipient_text
                            )
                        )
                        if resolved_recipient in member_set:
                            targets.add(resolved_recipient)
                for target in targets:
                    incoming[target].append(
                        (message_id, row["created_at"])
                    )
            metrics: list[dict[str, Any]] = []
            for entry in participants:
                pid = entry["participant_id"]
                own_rows = own.get(pid, [])
                pairs: list[tuple[int, int, float]] = []
                for incoming_id, incoming_at in incoming.get(pid, []):
                    incoming_time = _parse_timestamp(incoming_at)
                    if incoming_time is None:
                        continue
                    for own_id, own_at in own_rows:
                        if own_id <= incoming_id:
                            continue
                        own_time = _parse_timestamp(own_at)
                        if own_time is not None:
                            pairs.append(
                                (
                                    own_id,
                                    incoming_id,
                                    (own_time - incoming_time).total_seconds(),
                                )
                            )
                        break
                pairs_sorted = sorted(pairs, key=lambda p: (p[0], p[1]))
                if pairs_sorted:
                    avg_gap: float | None = sum(
                        gap for _, _, gap in pairs_sorted
                    ) / len(pairs_sorted)
                    last_gap: float | None = pairs_sorted[-1][2]
                else:
                    avg_gap = None
                    last_gap = None
                metrics.append(
                    {
                        "participant_id": pid,
                        "display_label": entry["display_label"],
                        "role": entry["role"],
                        "message_count": len(own_rows),
                        "last_reply_at": (
                            own_rows[-1][1] if own_rows else None
                        ),
                        "avg_reply_gap_seconds": avg_gap,
                        "last_gap_seconds": last_gap,
                    }
                )
            return metrics

    def delete_conversation(self, conversation_id: int) -> dict | None:
        """Soft-delete a conversation, keeping its rows for recovery."""
        with self._lock:
            row = self.connection.execute(
                "SELECT id FROM conversations WHERE id = ?",
                (int(conversation_id),),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            self.connection.execute(
                "UPDATE conversations SET status = ?, auto_relay = 0, "
                "updated_at = ? WHERE id = ?",
                ("deleted", _utc_now(), int(conversation_id)),
            )
        return self.get_conversation(int(conversation_id))

    def set_conversation_auto(
        self,
        conversation_id: int,
        auto_relay: bool | None = None,
        max_turns: int | None = None,
        reset_turns: bool = False,
        kickoff_first: bool | None = None,
    ) -> dict[str, Any]:
        """Update Auto-Talk settings and optionally reset the turn counter."""
        if kickoff_first is not None and not isinstance(kickoff_first, bool):
            raise ValueError("kickoff_first must be a boolean")
        if max_turns is not None:
            if isinstance(max_turns, bool) or not isinstance(max_turns, int):
                raise ValueError("max_turns must be an integer between 1 and 50")
            if not MIN_TURNS <= max_turns <= MAX_TURNS:
                raise ValueError("max_turns must be an integer between 1 and 50")
        with self._lock, self._immediate():
            row = self.connection.execute(
                "SELECT auto_relay, routing_mode FROM conversations WHERE id = ?",
                (int(conversation_id),),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            next_relay = (
                bool(row["auto_relay"]) if auto_relay is None else bool(auto_relay)
            )
            # Field-only update: untouched columns are never rewritten
            # from a stale read, so a concurrent turn spend or another
            # settings change between read and write cannot be undone.
            assignments: list[str] = []
            params: list[Any] = []
            if auto_relay is not None:
                assignments.append("auto_relay = ?")
                params.append(1 if bool(auto_relay) else 0)
            if max_turns is not None:
                assignments.append("max_turns = ?")
                params.append(int(max_turns))
            if reset_turns:
                assignments.append("auto_turns_used = 0")
            if kickoff_first is not None:
                assignments.append("kickoff_first = ?")
                params.append(1 if bool(kickoff_first) else 0)
            assignments.append("updated_at = ?")
            params.append(_utc_now())
            params.append(int(conversation_id))
            self.connection.execute(
                "UPDATE conversations SET " + ", ".join(assignments)
                + " WHERE id = ?",
                tuple(params),
            )
            if reset_turns and next_relay:
                try:
                    current_mode = routing.validate_routing_mode(
                        row["routing_mode"] or routing.DEFAULT_ROUTING_MODE
                    )
                except ValueError:
                    current_mode = routing.DEFAULT_ROUTING_MODE
                if current_mode == "consensus":
                    # A Continue that restarts Auto-Talk with a fresh
                    # turn counter also starts a fresh consensus round.
                    self._set_consensus_state_locked(
                        int(conversation_id),
                        reset_after_id=self._max_message_id_locked(
                            int(conversation_id)
                        ),
                        synthesized_after_id=0,
                    )
        conversation = self.get_conversation(int(conversation_id))
        assert conversation is not None
        return conversation

    def conversation_auto_budget(self, conversation_id: int) -> tuple[bool, int, int]:
        """Return ``(auto_relay, max_turns, auto_turns_used)`` for a conversation."""
        with self._lock:
            row = self.connection.execute(
                "SELECT auto_relay, max_turns, auto_turns_used FROM conversations "
                "WHERE id = ?",
                (int(conversation_id),),
            ).fetchone()
        if row is None:
            raise KeyError(f"unknown conversation {conversation_id}")
        return (
            bool(row["auto_relay"]),
            _effective_max(row["max_turns"]),
            int(row["auto_turns_used"] or 0),
        )

    def _consume_auto_turn_locked(
        self, conversation_id: int, sender_is_user: bool
    ) -> str:
        """Apply Auto-Talk routing under ``self._lock`` and return the decision.

        The read, decision, and update happen inside BEGIN IMMEDIATE so
        separate processes sharing one file cannot both spend the last
        turn. A spent budget pends even when auto_relay has flipped off;
        only a never-enabled conversation (used below the cap, auto off)
        reaches the relay gate.
        """
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            row = self.connection.execute(
                "SELECT auto_relay, max_turns, auto_turns_used FROM conversations "
                "WHERE id = ?",
                (int(conversation_id),),
            ).fetchone()
            if row is None:
                self.connection.execute("COMMIT")
                return "gate"
            used = int(row["auto_turns_used"] or 0)
            max_turns = _effective_max(row["max_turns"])
            auto_on = bool(row["auto_relay"])
            if bool(sender_is_user):
                decision = "gate"
            elif auto_on:
                decision = routing.auto_turn_decision(
                    True, used, max_turns, True, False
                )
            elif used >= max_turns:
                decision = "pend"
            else:
                decision = "gate"
            if decision == "deliver":
                cursor = self.connection.execute(
                    "UPDATE conversations SET auto_turns_used = auto_turns_used + 1, "
                    "auto_relay = CASE WHEN auto_turns_used + 1 >= ? THEN 0 ELSE auto_relay END "
                    "WHERE id = ? AND auto_turns_used < ?",
                    (max_turns, int(conversation_id), max_turns),
                )
                if cursor.rowcount == 0:
                    self.connection.execute(
                        "UPDATE conversations SET auto_relay = 0 WHERE id = ?",
                        (int(conversation_id),),
                    )
                    decision = "pend"
            elif decision == "pend":
                self.connection.execute(
                    "UPDATE conversations SET auto_relay = 0 WHERE id = ?",
                    (int(conversation_id),),
                )
            self.connection.execute("COMMIT")
            return decision
        except BaseException:
            try:
                self.connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise

    def add_message(
        self,
        conversation_id: int,
        sender: str,
        body: str,
        recipient: str | None = None,
        kind: str = "message",
        reply_to: int | None = None,
        to_participant: str | None = None,
        _auto_decision: str | None = None,
    ) -> dict[str, Any]:
        sender_text = str(sender or "").strip()
        if not sender_text:
            raise ValueError("message sender is required")
        normalized_kind = routing.validate_message_kind(kind)
        if normalized_kind == "patch":
            if isinstance(body, dict):
                patch_payload: Any = body
                body = json.dumps(body)
            else:
                try:
                    patch_payload = json.loads(str(body or ""))
                except (TypeError, ValueError) as error:
                    raise ValueError(
                        "patch body must be valid JSON with title and diff"
                    ) from error
            if not isinstance(patch_payload, dict):
                raise ValueError(
                    "patch body must be a JSON object with title and diff"
                )
            patch_title = patch_payload.get("title")
            patch_diff = patch_payload.get("diff")
            if not isinstance(patch_title, str) or not isinstance(patch_diff, str):
                raise ValueError("patch title and diff must be strings")
            if len(patch_diff) > 60000:
                raise ValueError("diff exceeds 60000 character limit")
        now = _utc_now()
        participant_text = str(to_participant).strip() if to_participant else ""
        with self._lock:
            conv = self.connection.execute(
                "SELECT id, auto_relay, max_turns, auto_turns_used, kickoff_first, "
                "routing_mode, judge_participant, status "
                "FROM conversations WHERE id = ?",
                (int(conversation_id),),
            ).fetchone()
            if conv is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            if str(conv["status"] or "") == "deleted":
                raise ValueError("conversation is deleted")
            try:
                routing_mode_value = routing.validate_routing_mode(
                    conv["routing_mode"] or routing.DEFAULT_ROUTING_MODE
                )
            except ValueError:
                routing_mode_value = routing.DEFAULT_ROUTING_MODE
            judge_value = conv["judge_participant"]
            judge_participant_value = (
                str(judge_value).strip() if judge_value else None
            ) or None
            effective_recipient = recipient
            stored_to_participant: str | None = None
            approval_state: str | None = None
            is_user = sender_text == "user"
            participants_before = self._list_participants_locked(
                int(conversation_id)
            )
            members_before = [
                entry["participant_id"] for entry in participants_before
            ]
            sender_resolvable: str | None = None
            if not is_user:
                sender_resolvable = self._resolve_sender_participant_locked(
                    sender_text
                )
            sender_member: str | None = None
            if not is_user:
                if sender_resolvable is not None and (
                    sender_resolvable in members_before
                ):
                    sender_member = sender_resolvable
                elif sender_text in members_before:
                    sender_member = sender_text
            is_consensus = routing_mode_value == "consensus"
            consensus_synthesizer = judge_participant_value
            if is_consensus and consensus_synthesizer is None and members_before:
                consensus_synthesizer = members_before[0]
            is_judge_sender = bool(
                routing_mode_value in ("judge", "consensus")
                and judge_participant_value
                and sender_member == judge_participant_value
            ) or bool(
                is_consensus
                and judge_participant_value is None
                and consensus_synthesizer
                and sender_member == consensus_synthesizer
            )
            is_done_sentinel = bool(
                is_consensus
                and not is_user
                and sender_member is not None
                and routing.is_done_sentinel(body)
            )
            consensus_complete_before = bool(
                is_consensus
                and self._is_consensus_complete_locked(
                    int(conversation_id),
                    members_before,
                    judge_participant_value,
                )
            )
            synthesis_already_delivered = bool(
                is_consensus
                and self._consensus_synthesized_after_id_locked(
                    int(conversation_id)
                )
                > self._consensus_reset_after_id_locked(int(conversation_id))
                and self._consensus_synthesized_after_id_locked(
                    int(conversation_id)
                )
                > 0
            )
            recipient_participant: str | None = None
            recipient_text = (
                str(effective_recipient).strip()
                if isinstance(effective_recipient, str)
                else ""
            )
            if (
                routing_mode_value in ("judge", "consensus")
                and not participant_text
                and recipient_text
                and recipient_text != "*"
                and sender_member is not None
            ):
                resolved_recipient = self._resolve_sender_participant_locked(
                    recipient_text
                )
                if resolved_recipient is not None and (
                    resolved_recipient in members_before
                ):
                    recipient_participant = resolved_recipient
                elif recipient_text in members_before:
                    recipient_participant = recipient_text
            judge_auto_active = bool(conv["auto_relay"]) or (
                int(conv["auto_turns_used"] or 0)
                >= _effective_max(conv["max_turns"])
            )
            # Provider/channel replies (for example "openai" or a
            # "llama:<slot>" label) arrive with no resolvable registered
            # participant and keep the judge-plain consume path. A
            # registered outsider is resolvable but not a member: it
            # must neither enroll nor act as a judge/synthesizer.
            is_judge_nonmember_plain = bool(
                routing_mode_value in ("judge", "consensus")
                and not is_user
                and not participant_text
                and sender_member is None
                and sender_resolvable is None
                and judge_auto_active
                and normalized_kind != "status"
                and not sender_text.startswith("remote-mcp")
            )
            is_judge_member_broadcast = bool(
                routing_mode_value in ("judge", "consensus")
                and not is_user
                and not participant_text
                and sender_member is not None
                and not is_judge_sender
                and recipient_participant is None
            )
            is_judge_plain = bool(
                routing_mode_value in ("judge", "consensus")
                and not is_user
                and not participant_text
                and recipient_participant is None
                and (is_judge_sender or is_judge_nonmember_plain)
            )
            is_consensus_late_member = bool(
                is_consensus
                and not is_user
                and not participant_text
                and sender_member is not None
                and not is_judge_sender
                and recipient_participant is None
                and not is_done_sentinel
                and consensus_complete_before
            )
            consensus_synthesis_delivered = False
            effective_target = recipient_participant or participant_text
            if (
                not effective_target
                and not is_user
                and not is_judge_member_broadcast
                and not is_judge_plain
            ):
                # Auto-target plain messages while Auto-Talk is on, and also
                # while paused at the turn budget: _consume_auto_turn_locked
                # flips auto_relay off when the budget is spent, and an
                # over-budget plain message must pend exactly like an
                # explicit target instead of broadcasting.
                max_turns = _effective_max(conv["max_turns"])
                used_turns = int(conv["auto_turns_used"] or 0)
                auto_active = bool(conv["auto_relay"]) or (
                    used_turns >= max_turns
                )
                if auto_active and members_before:
                    if sender_member is not None:
                        mentioned: str | None = None
                        if routing_mode_value in ("mention", "round_robin"):
                            mentioned = routing.mention_target(
                                str(body),
                                [
                                    (
                                        entry["participant_id"],
                                        entry["display_label"],
                                    )
                                    for entry in participants_before
                                ],
                            )
                        if mentioned is not None and mentioned != sender_member:
                            effective_target = mentioned
                        elif routing_mode_value == "mention":
                            hub_target = routing.next_hub_target(
                                members_before, sender_member
                            )
                            if hub_target is not None:
                                effective_target = hub_target
                        elif routing_mode_value == "round_robin":
                            auto = routing.auto_target(
                                members_before, sender_member
                            )
                            if auto is not None:
                                effective_target = auto
            is_kickoff = False
            if (
                is_user
                and not participant_text
                and not effective_target
                and (effective_recipient is None or (
                    isinstance(effective_recipient, str)
                    and not effective_recipient.strip()
                ))
                and bool(conv["auto_relay"])
                and bool(conv["kickoff_first"])
                and members_before
            ):
                effective_target = members_before[0]
                is_kickoff = True
            if is_consensus_late_member:
                # A non-sentinel member reply after consensus completed
                # is a late reply: hold it for approval, spend no turn.
                stored_to_participant = None
                approval_state = "pending_approval"
                recipient_empty = effective_recipient is None or (
                    isinstance(effective_recipient, str)
                    and not effective_recipient.strip()
                )
                if recipient_empty:
                    effective_recipient = "*"
            elif is_judge_member_broadcast:
                stored_to_participant = None
                approval_state = None
                recipient_empty = effective_recipient is None or (
                    isinstance(effective_recipient, str)
                    and not effective_recipient.strip()
                )
                if recipient_empty:
                    effective_recipient = "*"
            elif is_judge_plain:
                if (
                    is_consensus
                    and consensus_complete_before
                    and synthesis_already_delivered
                ):
                    # A second plain judge message after the synthesis
                    # for this round was delivered pends, spends no turn,
                    # and does not re-deliver a synthesis.
                    approval_state = "pending_approval"
                else:
                    decision = (
                        _auto_decision
                        if _auto_decision is not None
                        else self._consume_auto_turn_locked(
                            int(conversation_id), is_user
                        )
                    )
                    if decision == "deliver":
                        approval_state = None
                    elif decision == "pend":
                        approval_state = "pending_approval"
                    else:
                        needs_approval = routing.relay_gate(
                            self.get_relay_mode(),
                            True,
                            is_user,
                        )
                        approval_state = (
                            "pending_approval" if needs_approval else None
                        )
                    if (
                        is_consensus
                        and is_judge_sender
                        and consensus_complete_before
                        and approval_state is None
                    ):
                        consensus_synthesis_delivered = True
                stored_to_participant = None
                recipient_empty = effective_recipient is None or (
                    isinstance(effective_recipient, str)
                    and not effective_recipient.strip()
                )
                if recipient_empty:
                    effective_recipient = "*"
            if effective_target:
                agent_row = self.connection.execute(
                    "SELECT name FROM agents WHERE participant_id = ?",
                    (effective_target,),
                ).fetchone()
                if participant_text and agent_row is None:
                    raise ValueError(f"unknown participant {participant_text!r}")
                stored_to_participant = effective_target
                recipient_empty = effective_recipient is None or (
                    isinstance(effective_recipient, str)
                    and not effective_recipient.strip()
                )
                # A stored target owns delivery; a caller-supplied recipient
                # string must not reroute the message elsewhere.
                if agent_row:
                    effective_recipient = str(agent_row["name"])
                elif recipient_empty:
                    effective_recipient = effective_target
                if is_kickoff:
                    approval_state = None
                else:
                    decision = (
                        _auto_decision
                        if _auto_decision is not None
                        else self._consume_auto_turn_locked(
                            int(conversation_id), is_user
                        )
                    )
                    if decision == "deliver":
                        approval_state = None
                    elif decision == "pend":
                        approval_state = "pending_approval"
                    else:
                        needs_approval = routing.relay_gate(
                            self.get_relay_mode(),
                            True,
                            is_user,
                        )
                        approval_state = (
                            "pending_approval" if needs_approval else None
                        )
            body_text = str(body)
            stored_body = body_text
            if (
                normalized_kind != "patch"
                and approval_state is None
                and (
                    stored_to_participant is not None or effective_recipient == "*"
                )
            ):
                member_count = len(members_before)
                if routing_mode_value == "round_robin":
                    prefix_applies = member_count >= 3
                else:
                    prefix_applies = member_count >= 2
                if prefix_applies:
                    sender_display = sender_text
                    member_entry = next(
                        (
                            entry
                            for entry in participants_before
                            if entry["participant_id"] == sender_member
                        ),
                        None,
                    )
                    if member_entry is not None:
                        sender_display = str(member_entry["display_label"])
                    elif not is_user:
                        display_candidate = sender_resolvable or sender_text
                        agent_row = self.connection.execute(
                            "SELECT display_label, participant_id FROM agents "
                            "WHERE participant_id = ?",
                            (display_candidate,),
                        ).fetchone()
                        if agent_row is None:
                            agent_row = self.connection.execute(
                                "SELECT display_label, participant_id FROM agents "
                                "WHERE name = ?",
                                (sender_text,),
                            ).fetchone()
                        if agent_row is not None:
                            label_value = agent_row["display_label"]
                            if label_value and str(label_value).strip():
                                sender_display = str(label_value)
                            elif agent_row["participant_id"]:
                                sender_display = str(agent_row["participant_id"])
                        elif sender_resolvable:
                            sender_display = sender_resolvable
                    sender_display = (
                        _sanitize_display_label(sender_display)
                        or str(sender_member or sender_resolvable or sender_text)
                    )
                    prefix = f"[{sender_display}]: "
                    if not body_text.startswith(prefix):
                        stored_body = prefix + body_text
            cursor = self.connection.execute(
                "INSERT INTO messages(conversation_id, sender, recipient, kind, body, "
                "reply_to, status, created_at, to_participant, approval_state) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(conversation_id), sender_text, effective_recipient,
                    normalized_kind, stored_body, reply_to, "sent", now,
                    stored_to_participant, approval_state,
                ),
            )
            mid = int(cursor.lastrowid)
            if sender_resolvable and not (
                routing_mode_value in ("judge", "consensus")
                and sender_member is None
                and sender_resolvable != judge_participant_value
            ):
                # In judge/consensus modes a non-member sender does not
                # enroll by sending; round_robin/mention keep auto-join.
                self._add_conversation_member_locked(
                    int(conversation_id), sender_resolvable
                )
            if stored_to_participant:
                self._add_conversation_member_locked(
                    int(conversation_id), stored_to_participant
                )
            self.connection.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, int(conversation_id)),
            )
            if consensus_synthesis_delivered:
                self.connection.execute(
                    "UPDATE conversations SET auto_relay = 0 WHERE id = ?",
                    (int(conversation_id),),
                )
                self._set_consensus_state_locked(
                    int(conversation_id), synthesized_after_id=mid
                )
            row = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages WHERE id = ?",
                (mid,),
            ).fetchone()
        return self._row_dict(row)

    def list_messages(
        self, conversation_id: int, since_id: int = 0, limit: int = 100
    ) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages "
                "WHERE conversation_id = ? AND id > ? ORDER BY id ASC LIMIT ?",
                (int(conversation_id), int(since_id or 0), _clamp_limit(limit)),
            ).fetchall()
        return [self._row_dict(row) for row in rows]

    def poll_messages(
        self, recipient: str, since_id: int = 0, limit: int = 100
    ) -> list[dict[str, Any]]:
        target = str(recipient or "").strip()
        if not target:
            raise ValueError("poll recipient is required")
        with self._lock:
            # A tab sender is stored under its participant_id while the
            # poller may use the agent name (and vice versa), so exclude
            # every identity spelling of the poller from their own mail.
            identities = [target]

            def _add_identity(value: Any) -> None:
                text = str(value).strip() if value else ""
                if text and text not in identities:
                    identities.append(text)

            row = self.connection.execute(
                "SELECT participant_id FROM agents WHERE name = ?", (target,)
            ).fetchone()
            if row is not None:
                _add_identity(row["participant_id"])
            row = self.connection.execute(
                "SELECT name FROM agents WHERE participant_id = ?", (target,)
            ).fetchone()
            if row is not None:
                _add_identity(row["name"])
            sender_placeholders = ", ".join("?" for _ in identities)
            to_placeholders = ", ".join("?" for _ in identities)
            rows = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages "
                f"WHERE id > ? AND sender NOT IN ({sender_placeholders}) "
                "AND (recipient = ? OR recipient IS NULL OR recipient = '*' "
                f"OR to_participant IN ({to_placeholders})) "
                "AND (approval_state IS NULL "
                "OR approval_state NOT IN ('pending_approval', 'rejected')) "
                "AND NOT EXISTS (SELECT 1 FROM conversations c "
                "WHERE c.id = messages.conversation_id AND c.status = 'deleted') "
                "ORDER BY id ASC LIMIT ?",
                (
                    int(since_id or 0),
                    *identities,
                    target,
                    *identities,
                    _clamp_limit(limit),
                ),
            ).fetchall()
        return [self._row_dict(row) for row in rows]

    def wait_for_messages(
        self,
        recipient_agent: str,
        timeout_seconds: float = 25,
        since_id: int = 0,
        poll_interval: float = 0.25,
    ) -> dict[str, Any]:
        timeout = float(timeout_seconds)
        if timeout < 0:
            raise ValueError("timeout_seconds must not be negative")
        if poll_interval <= 0:
            raise ValueError("poll_interval must be positive")
        effective = min(timeout, 30.0)
        deadline = time.monotonic() + effective
        while True:
            messages = self.poll_messages(recipient_agent, since_id=since_id)
            if messages:
                return {"messages": messages, "timed_out": False}
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {"messages": [], "timed_out": True}
            time.sleep(min(float(poll_interval), remaining))

    def list_pending_relay(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages "
                "WHERE approval_state = 'pending_approval' ORDER BY id ASC"
            ).fetchall()
        return [self._row_dict(row) for row in rows]

    def decide_relay(
        self,
        message_id: int,
        decision: str,
        body: str | None = None,
        guidance: str | None = None,
        decided_by: str | None = None,
    ) -> dict[str, Any]:
        normalized = str(decision or "").strip().lower()
        if normalized not in ("approve", "reject", "edit"):
            raise ValueError("decision must be 'approve', 'reject', or 'edit'")
        if normalized == "edit" and not str(body or "").strip():
            raise ValueError("edit decision requires a non-empty body")
        with self._lock, self._immediate():
            row = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages WHERE id = ?",
                (int(message_id),),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown message {message_id}")
            if str(row["approval_state"] or "") != "pending_approval":
                raise ValueError(f"message {message_id} is not pending approval")
            now = _utc_now()
            cursor: sqlite3.Cursor
            if normalized == "approve":
                cursor = self.connection.execute(
                    "UPDATE messages SET approval_state = 'approved' "
                    "WHERE id = ? AND approval_state = 'pending_approval'",
                    (int(message_id),),
                )
            elif normalized == "reject":
                cursor = self.connection.execute(
                    "UPDATE messages SET approval_state = 'rejected' "
                    "WHERE id = ? AND approval_state = 'pending_approval'",
                    (int(message_id),),
                )
            else:
                cursor = self.connection.execute(
                    "UPDATE messages SET body = ?, approval_state = 'approved' "
                    "WHERE id = ? AND approval_state = 'pending_approval'",
                    (str(body), int(message_id)),
                )
            if cursor.rowcount != 1:
                raise ValueError(
                    f"message {message_id} is not pending approval"
                )
            guidance_message: dict[str, Any] | None = None
            if guidance is not None and str(guidance).strip():
                cursor = self.connection.execute(
                    "INSERT INTO messages(conversation_id, sender, recipient, kind, "
                    "body, reply_to, status, created_at, to_participant, "
                    "approval_state) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        int(row["conversation_id"]), "user", row["recipient"],
                        "guidance", str(guidance), int(message_id), "sent", now,
                        None, None,
                    ),
                )
                guidance_row = self.connection.execute(
                    f"SELECT {_MESSAGE_COLUMNS} FROM messages WHERE id = ?",
                    (int(cursor.lastrowid),),
                ).fetchone()
                guidance_message = self._row_dict(guidance_row)
            updated_row = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages WHERE id = ?",
                (int(message_id),),
            ).fetchone()
        return {"message": self._row_dict(updated_row), "guidance_message": guidance_message}

    # -- tasks --------------------------------------------------------------

    def create_task(
        self,
        title: str,
        body: str = "",
        assigned_to: str | None = None,
        required_capability: str | None = None,
        project_id: int | None = None,
        conversation_id: int | None = None,
        priority: int = 0,
        created_by: str | None = None,
    ) -> dict[str, Any]:
        title_text = str(title or "").strip()
        if not title_text:
            raise ValueError("task title is required")
        assignee = assigned_to
        if assignee is None:
            assignee = routing.choose_task_assignee(
                self.list_agents(), required_capability=required_capability
            )
        now = _utc_now()
        with self._lock:
            if project_id is not None:
                found = self.connection.execute(
                    "SELECT id FROM projects WHERE id = ?", (int(project_id),)
                ).fetchone()
                if found is None:
                    raise KeyError(f"unknown project {project_id}")
            if conversation_id is not None:
                found = self.connection.execute(
                    "SELECT id FROM conversations WHERE id = ?",
                    (int(conversation_id),),
                ).fetchone()
                if found is None:
                    raise KeyError(f"unknown conversation {conversation_id}")
            cursor = self.connection.execute(
                "INSERT INTO tasks(project_id, conversation_id, title, body, "
                "assigned_to, status, priority, required_capability, created_by, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (project_id, conversation_id, title_text, str(body or ""), assignee,
                 "open", int(priority or 0), required_capability, created_by, now, now),
            )
            tid = int(cursor.lastrowid)
        task = self.get_task(tid)
        assert task is not None
        return task

    def get_task(self, task_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT id, project_id, conversation_id, title, body, assigned_to, "
                "status, priority, required_capability, created_by, created_at, "
                "updated_at FROM tasks WHERE id = ?",
                (int(task_id),),
            ).fetchone()
        return self._row_dict(row) if row else None

    def list_tasks(
        self, status: str | None = None, assigned_to: str | None = None
    ) -> list[dict[str, Any]]:
        query = (
            "SELECT id, project_id, conversation_id, title, body, assigned_to, "
            "status, priority, required_capability, created_by, created_at, "
            "updated_at FROM tasks"
        )
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(str(status))
        if assigned_to:
            clauses.append("assigned_to = ?")
            params.append(str(assigned_to))
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY priority DESC, id ASC"
        with self._lock:
            rows = self.connection.execute(query, tuple(params)).fetchall()
        return [self._row_dict(row) for row in rows]

    def set_task_status(
        self, task_id: int, status: str, actor: str | None = None
    ) -> dict[str, Any]:
        target = str(status or "").strip().lower()
        with self._lock, self._immediate():
            row = self.connection.execute(
                "SELECT status FROM tasks WHERE id = ?", (int(task_id),)
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown task {task_id}")
            current_status = str(row["status"])
            routing.validate_task_transition(current_status, target)
            now = _utc_now()
            cursor = self.connection.execute(
                "UPDATE tasks SET status = ?, updated_at = ? "
                "WHERE id = ? AND status = ?",
                (target, now, int(task_id), current_status),
            )
            if cursor.rowcount != 1:
                raise ValueError(
                    f"task cannot move from {current_status!r} to {target!r}"
                )
        task = self.get_task(int(task_id))
        assert task is not None
        return task

    # -- context ------------------------------------------------------------

    def add_context(
        self,
        project_id: int,
        key: str,
        body: str,
        author: str | None = None,
    ) -> dict[str, Any]:
        key_text = str(key or "").strip()
        if not key_text:
            raise ValueError("context key is required")
        now = _utc_now()
        with self._lock:
            cursor = self.connection.execute(
                "INSERT INTO context_entries(project_id, author, key, body, "
                "created_at) VALUES (?, ?, ?, ?, ?)",
                (int(project_id), author, key_text, str(body), now),
            )
            eid = int(cursor.lastrowid)
            row = self.connection.execute(
                "SELECT id, project_id, author, key, body, created_at "
                "FROM context_entries WHERE id = ?",
                (eid,),
            ).fetchone()
        return self._row_dict(row)

    def list_context(self, project_id: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.connection.execute(
                "SELECT id, project_id, author, key, body, created_at "
                "FROM context_entries WHERE project_id = ? ORDER BY id ASC",
                (int(project_id),),
            ).fetchall()
        return [self._row_dict(row) for row in rows]

    # -- approvals ----------------------------------------------------------

    def create_approval(
        self,
        action: str,
        summary: str,
        payload: Any = None,
        requested_by: str | None = None,
    ) -> dict[str, Any]:
        action_text = str(action or "").strip()
        if not action_text:
            raise ValueError("approval action is required")
        try:
            if payload is None:
                stored_payload: Any = {}
            elif isinstance(payload, dict):
                stored_payload = _redact(payload)
            elif isinstance(payload, str):
                parsed = _parse_json(payload, payload)
                stored_payload = _redact(parsed) if isinstance(parsed, dict) else parsed
            else:
                stored_payload = _redact(payload)
            payload_text = stored_payload if isinstance(stored_payload, str) else json.dumps(
                stored_payload, ensure_ascii=False
            )
        except RecursionError as error:
            raise ValueError("approval payload is too deeply nested") from error
        now = _utc_now()
        with self._lock:
            cursor = self.connection.execute(
                "INSERT INTO approvals(action, summary, payload, status, "
                "requested_by, decided_by, created_at, decided_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (action_text, str(summary or ""), payload_text, "pending",
                 requested_by, None, now, None),
            )
            aid = int(cursor.lastrowid)
        approval = self.get_approval(aid)
        assert approval is not None
        return approval

    def get_approval(self, approval_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT id, action, summary, payload, status, requested_by, "
                "decided_by, created_at, decided_at FROM approvals WHERE id = ?",
                (int(approval_id),),
            ).fetchone()
        if row is None:
            return None
        result = self._row_dict(row)
        result["payload"] = _parse_json(result["payload"], {})
        return result

    def list_approvals(self, status: str | None = None) -> list[dict[str, Any]]:
        query = (
            "SELECT id, action, summary, payload, status, requested_by, "
            "decided_by, created_at, decided_at FROM approvals"
        )
        params: tuple[Any, ...] = ()
        if status:
            query += " WHERE status = ?"
            params = (str(status),)
        query += " ORDER BY id DESC"
        with self._lock:
            rows = self.connection.execute(query, params).fetchall()
        approvals = []
        for row in rows:
            item = self._row_dict(row)
            item["payload"] = _parse_json(item["payload"], {})
            approvals.append(item)
        return approvals

    def decide_approval(
        self, approval_id: int, decision: str, decided_by: str | None = None
    ) -> dict[str, Any]:
        normalized = str(decision or "").strip().lower()
        mapping = {
            "approved": "approved",
            "approve": "approved",
            "rejected": "rejected",
            "reject": "rejected",
        }
        if normalized not in mapping:
            raise ValueError("decision must be 'approved' or 'rejected'")
        final = mapping[normalized]
        with self._lock, self._immediate():
            row = self.connection.execute(
                "SELECT status FROM approvals WHERE id = ?", (int(approval_id),)
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown approval {approval_id}")
            if str(row["status"]) != "pending":
                raise ValueError(f"approval {approval_id} is already decided")
            cursor = self.connection.execute(
                "UPDATE approvals SET status = ?, decided_by = ?, decided_at = ? "
                "WHERE id = ? AND status = 'pending'",
                (final, decided_by, _utc_now(), int(approval_id)),
            )
            if cursor.rowcount != 1:
                raise ValueError(f"approval {approval_id} is already decided")
        approval = self.get_approval(int(approval_id))
        assert approval is not None
        return approval

    # -- search and memory pins ----------------------------------------------

    def search_messages(self, query: Any, limit: Any = 20) -> list[dict[str, Any]]:
        """Full-text search over message bodies and senders.

        Returns ``[{message_id, conversation_id, title, sender, snippet,
        created_at}]`` for conversations whose status is not ``deleted``.
        The query is sanitized by quoting each whitespace token as an FTS5
        phrase, so FTS operators in user input cannot change semantics or
        crash the query. Empty queries return ``[]``.
        """
        match_query = _fts_match_query(query)
        if not match_query:
            return []
        effective_limit = _search_limit(limit)
        plain_sql = (
            "SELECT m.id AS message_id, m.conversation_id AS conversation_id, "
            "c.title AS title, m.sender AS sender, m.body AS _body, "
            "m.created_at AS created_at "
            "FROM messages_fts "
            "JOIN messages m ON m.id = messages_fts.rowid "
            "JOIN conversations c ON c.id = m.conversation_id "
            "WHERE messages_fts MATCH ? AND c.status != 'deleted' "
            "AND (m.approval_state IS NULL OR m.approval_state NOT IN "
            "('pending_approval', 'rejected')) "
            "ORDER BY m.created_at DESC, m.id DESC "
            "LIMIT ?"
        )
        snippet_sql = (
            "SELECT m.id AS message_id, m.conversation_id AS conversation_id, "
            "c.title AS title, m.sender AS sender, "
            "snippet(messages_fts, 0, '[', ']', '...', 16) AS snippet, "
            "m.body AS _body, m.created_at AS created_at "
            "FROM messages_fts "
            "JOIN messages m ON m.id = messages_fts.rowid "
            "JOIN conversations c ON c.id = m.conversation_id "
            "WHERE messages_fts MATCH ? AND c.status != 'deleted' "
            "AND (m.approval_state IS NULL OR m.approval_state NOT IN "
            "('pending_approval', 'rejected')) "
            "ORDER BY m.created_at DESC, m.id DESC "
            "LIMIT ?"
        )
        with self._lock:
            rows = None
            try:
                rows = self.connection.execute(
                    snippet_sql, (match_query, effective_limit)
                ).fetchall()
            except sqlite3.Error:
                try:
                    rows = self.connection.execute(
                        plain_sql, (match_query, effective_limit)
                    ).fetchall()
                except sqlite3.Error:
                    return []
            results: list[dict[str, Any]] = []
            for row in rows or []:
                body_text = str(row["_body"] or "")
                snippet_value = row["snippet"] if "snippet" in row.keys() else None
                snippet_text = (
                    str(snippet_value)
                    if snippet_value
                    else body_text[:160]
                )
                results.append(
                    {
                        "message_id": int(row["message_id"]),
                        "conversation_id": int(row["conversation_id"]),
                        "title": row["title"],
                        "sender": row["sender"],
                        "snippet": snippet_text,
                        "created_at": row["created_at"],
                    }
                )
            return results

    @staticmethod
    def _pin_pack_name(pack_name: Any) -> str:
        pack_text = str(pack_name or "").strip()
        if not 1 <= len(pack_text) <= 60:
            raise ValueError("pack_name must be 1..60 characters")
        if "/" in pack_text or "\\" in pack_text or ".." in pack_text:
            raise ValueError(
                "pack_name must be 1..60 characters without slashes"
            )
        return pack_text

    def pin_message(self, message_id: Any, pack_name: Any) -> dict[str, Any]:
        """Pin a message into a named pack, one pin per message globally.

        Pinning to the same pack again returns the existing pin unchanged.
        Pinning to a different pack moves the single pin row. Raises
        ValueError for an invalid pack name and KeyError for an unknown
        message.
        """
        pack_text = self._pin_pack_name(pack_name)
        try:
            mid = int(message_id)
        except (TypeError, ValueError) as exc:
            raise KeyError(f"unknown message {message_id}") from exc
        with self._lock:
            message = self.connection.execute(
                "SELECT id FROM messages WHERE id = ?", (mid,)
            ).fetchone()
            if message is None:
                raise KeyError(f"unknown message {message_id}")
            existing = self.connection.execute(
                "SELECT message_id, pack_name, pinned_at FROM memory_pins "
                "WHERE message_id = ?",
                (mid,),
            ).fetchone()
            if existing is not None:
                if str(existing["pack_name"]) == pack_text:
                    return {
                        "message_id": int(existing["message_id"]),
                        "pack_name": str(existing["pack_name"]),
                        "pinned_at": existing["pinned_at"],
                    }
                moved_at = _pin_now()
                self.connection.execute(
                    "UPDATE memory_pins SET pack_name = ?, pinned_at = ? "
                    "WHERE message_id = ?",
                    (pack_text, moved_at, mid),
                )
                return {
                    "message_id": mid,
                    "pack_name": pack_text,
                    "pinned_at": moved_at,
                }
            pinned_at = _pin_now()
            self.connection.execute(
                "INSERT INTO memory_pins(message_id, pack_name, pinned_at) "
                "VALUES (?, ?, ?)",
                (mid, pack_text, pinned_at),
            )
            return {
                "message_id": mid,
                "pack_name": pack_text,
                "pinned_at": pinned_at,
            }

    def unpin_message(self, message_id: Any) -> bool:
        """Remove any pin for a message. Returns True when a pin existed."""
        try:
            mid = int(message_id)
        except (TypeError, ValueError):
            return False
        with self._lock:
            cursor = self.connection.execute(
                "DELETE FROM memory_pins WHERE message_id = ?", (mid,)
            )
        return cursor.rowcount > 0

    def list_memory_packs(self) -> list[dict[str, Any]]:
        """Return ``[{pack_name, count, updated_at}]`` ordered by pack name."""
        with self._lock:
            rows = self.connection.execute(
                "SELECT pack_name, COUNT(*) AS count, "
                "MAX(pinned_at) AS updated_at FROM memory_pins "
                "GROUP BY pack_name ORDER BY pack_name ASC"
            ).fetchall()
        return [
            {
                "pack_name": str(row["pack_name"]),
                "count": int(row["count"]),
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    def get_memory_pack(self, pack_name: Any) -> dict[str, Any] | None:
        """Return one pack with live message items, or None when unknown.

        Items are ``[{message_id, conversation_id, sender, body,
        created_at}]`` ordered by ``pinned_at``. Pins survive conversation
        soft-deletion, so deleted conversations are not filtered here.
        """
        pack_text = str(pack_name or "").strip()
        if not pack_text:
            return None
        with self._lock:
            exists = self.connection.execute(
                "SELECT pack_name FROM memory_pins WHERE pack_name = ? LIMIT 1",
                (pack_text,),
            ).fetchone()
            if exists is None:
                return None
            rows = self.connection.execute(
                "SELECT p.message_id AS message_id, "
                "m.conversation_id AS conversation_id, m.sender AS sender, "
                "m.body AS body, m.created_at AS created_at "
                "FROM memory_pins p "
                "JOIN messages m ON m.id = p.message_id "
                "WHERE p.pack_name = ? "
                "ORDER BY p.pinned_at ASC, p.message_id ASC",
                (pack_text,),
            ).fetchall()
        items = [
            {
                "message_id": int(row["message_id"]),
                "conversation_id": int(row["conversation_id"]),
                "sender": row["sender"],
                "body": row["body"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]
        return {"pack_name": pack_text, "items": items}

    def delete_memory_pack(self, pack_name: Any) -> bool:
        """Delete every pin in a pack. Returns True when any pin existed."""
        pack_text = str(pack_name or "").strip()
        if not pack_text:
            return False
        with self._lock:
            cursor = self.connection.execute(
                "DELETE FROM memory_pins WHERE pack_name = ?", (pack_text,)
            )
        return cursor.rowcount > 0

    # -- dashboard ----------------------------------------------------------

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


__all__ = ["SCHEMA_VERSION", "BridgeStore"]
