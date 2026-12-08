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

SCHEMA_VERSION = 1

_SECRET_KEY_PARTS = ("token", "key", "secret", "password")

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
        """Apply v1. Backup-first note: callers upgrading a real file should
        back it up before first open; v1 DDL is additive IF NOT EXISTS, so
        re-running it never rewrites existing rows."""
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version INTEGER PRIMARY KEY, description TEXT NOT NULL, "
            "applied_at TEXT NOT NULL)"
        )
        row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
        applied = int(row[0]) if row and row[0] is not None else 0
        if applied >= SCHEMA_VERSION:
            return
        # Separate statements inside BEGIN IMMEDIATE: executescript would
        # commit the pending transaction and defeat rollback.
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
            if int(row[0] or 0) >= SCHEMA_VERSION:
                conn.execute("ROLLBACK")
                return
            for statement in _V1_STATEMENTS:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations(version, description, applied_at) "
                "VALUES (?, ?, ?)",
                (1, "baseline: agents, projects, conversations, messages, tasks, "
                    "approvals, context entries", _utc_now()),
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
        }
        agent["online"] = routing.presence_is_online(
            agent["last_seen_at"], now, ttl_seconds=90
        )
        return agent

    @staticmethod
    def _row_dict(row: sqlite3.Row) -> dict[str, Any]:
        return dict(row)

    # -- agents -------------------------------------------------------------

    def register_agent(
        self,
        name: str,
        kind: str = "agent",
        capabilities: Any = None,
        metadata: Any = None,
    ) -> dict[str, Any]:
        name = str(name or "").strip()
        if not name:
            raise ValueError("agent name is required")
        caps = _coerce_capabilities(capabilities)
        meta = metadata if isinstance(metadata, dict) else ({} if metadata is None else metadata)
        if not isinstance(meta, dict):
            raise ValueError("agent metadata must be an object")
        now = _utc_now()
        with self._lock:
            existing = self.connection.execute(
                "SELECT name FROM agents WHERE name = ?", (name,)
            ).fetchone()
            if existing is None:
                self.connection.execute(
                    "INSERT INTO agents(name, kind, capabilities, metadata, "
                    "last_seen_at, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (name, str(kind or "agent"), json.dumps(caps), json.dumps(meta), now, now),
                )
            else:
                self.connection.execute(
                    "UPDATE agents SET kind = ?, capabilities = ?, metadata = ?, "
                    "last_seen_at = ? WHERE name = ?",
                    (str(kind or "agent"), json.dumps(caps), json.dumps(meta), now, name),
                )
        agent = self.get_agent(name)
        assert agent is not None
        return agent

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
                "SELECT name, kind, capabilities, metadata, last_seen_at, created_at "
                "FROM agents WHERE name = ?",
                (str(name),),
            ).fetchone()
        return self._agent_dict(row, now) if row else None

    def list_agents(self, now: Any = None) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.connection.execute(
                "SELECT name, kind, capabilities, metadata, last_seen_at, created_at "
                "FROM agents ORDER BY name"
            ).fetchall()
        return [self._agent_dict(row, now) for row in rows]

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
                "SELECT id, project_id, title, channel, status, created_by, "
                "created_at, updated_at FROM conversations WHERE id = ?",
                (int(conversation_id),),
            ).fetchone()
        return self._row_dict(row) if row else None

    def list_conversations(self, status: str | None = None) -> list[dict[str, Any]]:
        query = (
            "SELECT id, project_id, title, channel, status, created_by, "
            "created_at, updated_at FROM conversations"
        )
        params: tuple[Any, ...] = ()
        if status:
            query += " WHERE status = ?"
            params = (str(status),)
        query += " ORDER BY updated_at DESC, id DESC"
        with self._lock:
            rows = self.connection.execute(query, params).fetchall()
        return [self._row_dict(row) for row in rows]

    def add_message(
        self,
        conversation_id: int,
        sender: str,
        body: str,
        recipient: str | None = None,
        kind: str = "message",
        reply_to: int | None = None,
    ) -> dict[str, Any]:
        sender_text = str(sender or "").strip()
        if not sender_text:
            raise ValueError("message sender is required")
        normalized_kind = routing.validate_message_kind(kind)
        now = _utc_now()
        with self._lock:
            conv = self.connection.execute(
                "SELECT id FROM conversations WHERE id = ?", (int(conversation_id),)
            ).fetchone()
            if conv is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            cursor = self.connection.execute(
                "INSERT INTO messages(conversation_id, sender, recipient, kind, body, "
                "reply_to, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (int(conversation_id), sender_text, recipient, normalized_kind,
                 str(body), reply_to, "sent", now),
            )
            mid = int(cursor.lastrowid)
            self.connection.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, int(conversation_id)),
            )
            row = self.connection.execute(
                "SELECT id, conversation_id, sender, recipient, kind, body, reply_to, "
                "status, created_at FROM messages WHERE id = ?",
                (mid,),
            ).fetchone()
        return self._row_dict(row)

    def list_messages(
        self, conversation_id: int, since_id: int = 0, limit: int = 100
    ) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.connection.execute(
                "SELECT id, conversation_id, sender, recipient, kind, body, reply_to, "
                "status, created_at FROM messages "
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
                "SELECT id, conversation_id, sender, recipient, kind, body, reply_to, "
                "status, created_at FROM messages "
                "WHERE id > ? AND sender != ? "
                "AND (recipient = ? OR recipient IS NULL OR recipient = '*') "
                "ORDER BY id ASC LIMIT ?",
                (int(since_id or 0), target, target, int(limit or 100)),
            ).fetchall()
        return [self._row_dict(row) for row in rows]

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
