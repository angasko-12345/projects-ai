"""Sole SQLite owner for agent-bridge.

One connection behind an RLock, WAL for files, additive migrations only.
Secrets and tokens are never stored here; approval payloads are redacted.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import routing

SCHEMA_VERSION = 3

_SECRET_KEY_PARTS = ("token", "key", "secret", "password")

_RELAY_MODE_KEY = "relay_mode"
_REMOTE_ENABLED_KEY = "remote_enabled"
_REMOTE_TUNNEL_HOST_KEY = "remote_tunnel_host"
_REMOTE_AUTO_APPROVE_KEY = "remote_auto_approve"
_UNSET: Any = object()
_MESSAGE_COLUMNS = (
    "id, conversation_id, sender, recipient, kind, body, reply_to, "
    "status, created_at, to_participant, approval_state"
)
_CONVERSATION_COLUMNS = (
    "id, project_id, title, channel, status, created_by, created_at, "
    "updated_at, auto_relay, max_turns, auto_turns_used"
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
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_json(text: Any, fallback: Any) -> Any:
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return fallback


def _redact(value: Any) -> Any:
    """Strip mappings whose key name looks secret-bearing, recursively."""
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(part in lowered for part in _SECRET_KEY_PARTS):
                continue
            cleaned[key] = _redact(item)
        return cleaned
    if isinstance(value, list):
        return [_redact(item) for item in value]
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
        self._path_text = ":memory:" if str(db_path) == ":memory:" else str(db_path)
        self._lock = threading.RLock()
        if self._path_text != ":memory:":
            Path(self._path_text).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self.connection = self._open_with_retry()

    # -- connection and migrations -----------------------------------------

    def _open_with_retry(self) -> sqlite3.Connection:
        # Concurrent first-open can hit SQLITE_LOCKED, which busy_timeout
        # does not cover. Everything here is idempotent, so retry whole open.
        attempts = 8
        delay = 0.05
        last_error: sqlite3.OperationalError | None = None
        for attempt in range(attempts):
            conn = sqlite3.connect(
                self._path_text, timeout=30, check_same_thread=False, isolation_level=None
            )
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA foreign_keys = ON")
                conn.execute("PRAGMA busy_timeout = 30000")
                conn.execute("PRAGMA synchronous = NORMAL")
                if self._path_text != ":memory:":
                    conn.execute("PRAGMA journal_mode = WAL")
                self._migrate(conn)
                return conn
            except sqlite3.OperationalError as error:
                last_error = error
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
                if attempt == attempts - 1:
                    break
                time.sleep(delay)
                delay *= 2
        assert last_error is not None
        raise last_error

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
                    conn.execute(statement)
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
        if int(used) >= int(max_turns):
            return "paused"
        return "on" if auto_relay else "off"

    @classmethod
    def _conversation_dict(cls, row: sqlite3.Row) -> dict[str, Any]:
        conversation = dict(row)
        conversation["auto_relay"] = bool(conversation.get("auto_relay"))
        conversation["max_turns"] = int(conversation.get("max_turns") or 5)
        conversation["auto_turns_used"] = int(conversation.get("auto_turns_used") or 0)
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
        stored_cwd = Path(cwd).as_posix() if cwd else None
        now = _utc_now()
        with self._lock:
            existing = self.connection.execute(
                "SELECT name FROM agents WHERE name = ?", (name,)
            ).fetchone()
            try:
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

    # -- projects -----------------------------------------------------------

    def upsert_project(
        self, name: str, root_path: str | None = None
    ) -> dict[str, Any]:
        name = str(name or "").strip()
        if not name:
            raise ValueError("project name is required")
        stored_path = Path(root_path).as_posix() if root_path else None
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

    def create_conversation(
        self,
        title: str,
        project_id: int | None = None,
        channel: str = "shared",
        created_by: str | None = None,
        status: str = "open",
    ) -> dict[str, Any]:
        title = str(title or "").strip()
        if not title:
            raise ValueError("conversation title is required")
        now = _utc_now()
        with self._lock:
            cursor = self.connection.execute(
                "INSERT INTO conversations(project_id, title, channel, status, "
                "created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (project_id, title, str(channel or "shared"), str(status or "open"),
                 created_by, now, now),
            )
            cid = int(cursor.lastrowid)
        conv = self.get_conversation(cid)
        assert conv is not None
        return conv

    def get_conversation(self, conversation_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self.connection.execute(
                f"SELECT {_CONVERSATION_COLUMNS} FROM conversations WHERE id = ?",
                (int(conversation_id),),
            ).fetchone()
        return self._conversation_dict(row) if row else None

    def list_conversations(self, status: str | None = None) -> list[dict[str, Any]]:
        query = f"SELECT {_CONVERSATION_COLUMNS} FROM conversations"
        params: tuple[Any, ...] = ()
        if status:
            query += " WHERE status = ?"
            params = (str(status),)
        query += " ORDER BY updated_at DESC, id DESC"
        with self._lock:
            rows = self.connection.execute(query, params).fetchall()
        return [self._conversation_dict(row) for row in rows]

    def set_conversation_auto(
        self,
        conversation_id: int,
        auto_relay: bool | None = None,
        max_turns: int | None = None,
        reset_turns: bool = False,
    ) -> dict[str, Any]:
        """Update Auto-Talk settings and optionally reset the turn counter."""
        if max_turns is not None:
            if isinstance(max_turns, bool) or not isinstance(max_turns, int):
                raise ValueError("max_turns must be an integer between 1 and 50")
            if not 1 <= max_turns <= 50:
                raise ValueError("max_turns must be an integer between 1 and 50")
        with self._lock:
            row = self.connection.execute(
                "SELECT auto_relay, max_turns, auto_turns_used FROM conversations "
                "WHERE id = ?",
                (int(conversation_id),),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            next_relay = (
                bool(row["auto_relay"]) if auto_relay is None else bool(auto_relay)
            )
            next_max = int(row["max_turns"]) if max_turns is None else int(max_turns)
            next_used = 0 if reset_turns else int(row["auto_turns_used"])
            self.connection.execute(
                "UPDATE conversations SET auto_relay = ?, max_turns = ?, "
                "auto_turns_used = ?, updated_at = ? WHERE id = ?",
                (1 if next_relay else 0, next_max, next_used, _utc_now(),
                 int(conversation_id)),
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
        return bool(row["auto_relay"]), int(row["max_turns"]), int(row["auto_turns_used"])

    def _consume_auto_turn_locked(
        self, conversation_id: int, sender_is_user: bool
    ) -> str:
        """Apply Auto-Talk routing under ``self._lock`` and return the decision."""
        row = self.connection.execute(
            "SELECT auto_relay, max_turns, auto_turns_used FROM conversations "
            "WHERE id = ?",
            (int(conversation_id),),
        ).fetchone()
        if row is None:
            return "gate"
        used = int(row["auto_turns_used"])
        max_turns = int(row["max_turns"])
        decision = routing.auto_turn_decision(
            bool(row["auto_relay"]), used, max_turns, True, bool(sender_is_user)
        )
        if decision == "deliver":
            next_used = used + 1
            next_relay = 0 if next_used >= max_turns else 1
            self.connection.execute(
                "UPDATE conversations SET auto_turns_used = ?, auto_relay = ? "
                "WHERE id = ?",
                (next_used, next_relay, int(conversation_id)),
            )
        elif decision == "pend":
            self.connection.execute(
                "UPDATE conversations SET auto_relay = 0 WHERE id = ?",
                (int(conversation_id),),
            )
        return decision

    def add_message(
        self,
        conversation_id: int,
        sender: str,
        body: str,
        recipient: str | None = None,
        kind: str = "message",
        reply_to: int | None = None,
        to_participant: str | None = None,
    ) -> dict[str, Any]:
        sender_text = str(sender or "").strip()
        if not sender_text:
            raise ValueError("message sender is required")
        normalized_kind = routing.validate_message_kind(kind)
        now = _utc_now()
        participant_text = str(to_participant).strip() if to_participant else ""
        with self._lock:
            conv = self.connection.execute(
                "SELECT id FROM conversations WHERE id = ?", (int(conversation_id),)
            ).fetchone()
            if conv is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            effective_recipient = recipient
            stored_to_participant: str | None = None
            approval_state: str | None = None
            if participant_text:
                agent_row = self.connection.execute(
                    "SELECT name FROM agents WHERE participant_id = ?",
                    (participant_text,),
                ).fetchone()
                if agent_row is None:
                    raise ValueError(f"unknown participant {participant_text!r}")
                stored_to_participant = participant_text
                if effective_recipient is None:
                    effective_recipient = str(agent_row["name"])
                decision = self._consume_auto_turn_locked(
                    int(conversation_id), sender_text == "user"
                )
                if decision == "deliver":
                    approval_state = None
                elif decision == "pend":
                    approval_state = "pending_approval"
                else:
                    needs_approval = routing.relay_gate(
                        self.get_relay_mode(),
                        True,
                        sender_text == "user",
                    )
                    approval_state = "pending_approval" if needs_approval else None
            cursor = self.connection.execute(
                "INSERT INTO messages(conversation_id, sender, recipient, kind, body, "
                "reply_to, status, created_at, to_participant, approval_state) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(conversation_id), sender_text, effective_recipient,
                    normalized_kind, str(body), reply_to, "sent", now,
                    stored_to_participant, approval_state,
                ),
            )
            mid = int(cursor.lastrowid)
            self.connection.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, int(conversation_id)),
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
                (int(conversation_id), int(since_id or 0), int(limit or 100)),
            ).fetchall()
        return [self._row_dict(row) for row in rows]

    def poll_messages(
        self, recipient: str, since_id: int = 0, limit: int = 100
    ) -> list[dict[str, Any]]:
        target = str(recipient or "").strip()
        if not target:
            raise ValueError("poll recipient is required")
        with self._lock:
            rows = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages "
                "WHERE id > ? AND sender != ? "
                "AND (recipient = ? OR recipient IS NULL OR recipient = '*') "
                "AND (approval_state IS NULL "
                "OR approval_state NOT IN ('pending_approval', 'rejected')) "
                "ORDER BY id ASC LIMIT ?",
                (int(since_id or 0), target, target, int(limit or 100)),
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
        with self._lock:
            row = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages WHERE id = ?",
                (int(message_id),),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown message {message_id}")
            if str(row["approval_state"] or "") != "pending_approval":
                raise ValueError(f"message {message_id} is not pending approval")
            now = _utc_now()
            if normalized == "approve":
                self.connection.execute(
                    "UPDATE messages SET approval_state = 'approved' WHERE id = ?",
                    (int(message_id),),
                )
            elif normalized == "reject":
                self.connection.execute(
                    "UPDATE messages SET approval_state = 'rejected' WHERE id = ?",
                    (int(message_id),),
                )
            else:
                self.connection.execute(
                    "UPDATE messages SET body = ?, approval_state = 'approved' "
                    "WHERE id = ?",
                    (str(body), int(message_id)),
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
        with self._lock:
            row = self.connection.execute(
                "SELECT status FROM tasks WHERE id = ?", (int(task_id),)
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown task {task_id}")
            routing.validate_task_transition(str(row["status"]), target)
            now = _utc_now()
            self.connection.execute(
                "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
                (target, now, int(task_id)),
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
        with self._lock:
            row = self.connection.execute(
                "SELECT status FROM approvals WHERE id = ?", (int(approval_id),)
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown approval {approval_id}")
            if str(row["status"]) != "pending":
                raise ValueError(f"approval {approval_id} is already decided")
            self.connection.execute(
                "UPDATE approvals SET status = ?, decided_by = ?, decided_at = ? "
                "WHERE id = ?",
                (final, decided_by, _utc_now(), int(approval_id)),
            )
        approval = self.get_approval(int(approval_id))
        assert approval is not None
        return approval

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
