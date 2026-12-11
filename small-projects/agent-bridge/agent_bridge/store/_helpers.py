"""Shared constants, schema migrations, and pure helpers for the store.

Moved verbatim from the former agent_bridge/store.py module. The logger
keeps the historical agent_bridge.store name so log records are unchanged.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..constants import DEFAULT_MAX_TURNS, MIN_TURNS

logger = logging.getLogger("agent_bridge.store")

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
