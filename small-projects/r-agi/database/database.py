"""SQLite persistence for R-AGI.

One database file, all statements parameterised, all data local. A single
connection is shared behind an RLock because chat work runs on a background
thread while the interface reads conversation lists on the GUI thread.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    pinned      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL,
    role            TEXT NOT NULL,
    content         TEXT NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'text',
    meta            TEXT NOT NULL DEFAULT '{}',
    created_at      TEXT NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation
    ON messages(conversation_id, id);

CREATE TABLE IF NOT EXISTS memories (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    fact        TEXT NOT NULL COLLATE NOCASE,
    category    TEXT NOT NULL DEFAULT 'general',
    source      TEXT NOT NULL DEFAULT 'user',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_memories_fact ON memories(fact);

CREATE TABLE IF NOT EXISTS preferences (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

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
);
"""


def utc_now() -> str:
    """Current UTC timestamp as an ISO-8601 string with seconds precision."""

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True, slots=True)
class Conversation:
    id: str
    title: str
    created_at: str
    updated_at: str
    preview: str = ""
    message_count: int = 0
    pinned: bool = False


@dataclass(frozen=True, slots=True)
class StoredMessage:
    id: int
    conversation_id: str
    role: str
    content: str
    kind: str
    created_at: str
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class MemoryFact:
    id: int
    fact: str
    category: str
    source: str
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class DocumentRecord:
    id: int
    name: str
    path: str
    kind: str
    text: str
    pages: int
    words: int
    created_at: str
    last_opened_at: str


class Database:
    """Thread-safe SQLite repository for every persisted entity."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.path), check_same_thread=False, timeout=10.0
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._initialise()

    # -- setup ------------------------------------------------------------
    def _initialise(self) -> None:
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.execute(
                "INSERT OR IGNORE INTO preferences(key, value) VALUES (?, ?)",
                ("schema_version", str(SCHEMA_VERSION)),
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO preferences(key, value) VALUES (?, ?)",
                ("created_at", utc_now()),
            )
            self._conn.commit()
        logger.info("SQLite ready at %s", self.path)

    def close(self) -> None:
        with self._lock:
            if self._conn is None:
                return
            try:
                self._conn.commit()
                self._conn.close()
            except sqlite3.Error:  # pragma: no cover - shutdown best effort
                logger.exception("Error closing database")
            finally:
                self._conn = None  # type: ignore[assignment]

    # -- conversations ----------------------------------------------------
    def create_conversation(self, title: str = "New conversation") -> Conversation:
        conversation_id = uuid.uuid4().hex
        now = utc_now()
        with self._lock:
            self._conn.execute(
                "INSERT INTO conversations(id, title, created_at, updated_at, pinned) "
                "VALUES (?, ?, ?, ?, 0)",
                (conversation_id, title or "New conversation", now, now),
            )
            self._conn.commit()
        return Conversation(
            id=conversation_id,
            title=title or "New conversation",
            created_at=now,
            updated_at=now,
        )

    def get_conversation(self, conversation_id: str) -> Conversation | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT c.*, "
                "(SELECT content FROM messages m WHERE m.conversation_id = c.id "
                " ORDER BY m.id DESC LIMIT 1) AS preview, "
                "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count "
                "FROM conversations c WHERE c.id = ?",
                (conversation_id,),
            ).fetchone()
        return _conversation_from_row(row) if row else None

    def list_conversations(self, limit: int = 100) -> list[Conversation]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT c.*, "
                "(SELECT content FROM messages m WHERE m.conversation_id = c.id "
                " ORDER BY m.id DESC LIMIT 1) AS preview, "
                "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count "
                "FROM conversations c ORDER BY c.updated_at DESC, c.created_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        return [_conversation_from_row(row) for row in rows]

    def search_conversations(self, query: str, limit: int = 100) -> list[Conversation]:
        term = f"%{query.strip()}%"
        with self._lock:
            rows = self._conn.execute(
                "SELECT c.*, "
                "(SELECT content FROM messages m WHERE m.conversation_id = c.id "
                " ORDER BY m.id DESC LIMIT 1) AS preview, "
                "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count "
                "FROM conversations c WHERE c.title LIKE ? OR EXISTS ("
                "  SELECT 1 FROM messages m WHERE m.conversation_id = c.id AND m.content LIKE ?"
                ") ORDER BY c.updated_at DESC LIMIT ?",
                (term, term, max(1, int(limit))),
            ).fetchall()
        return [_conversation_from_row(row) for row in rows]

    def rename_conversation(self, conversation_id: str, title: str) -> None:
        clean = (title or "").strip()[:120] or "Untitled conversation"
        with self._lock:
            self._conn.execute(
                "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                (clean, utc_now(), conversation_id),
            )
            self._conn.commit()

    def touch_conversation(self, conversation_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (utc_now(), conversation_id),
            )
            self._conn.commit()

    def delete_conversation(self, conversation_id: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM conversations WHERE id = ?", (conversation_id,)
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def clear_conversations(self) -> int:
        with self._lock:
            cursor = self._conn.execute("DELETE FROM conversations")
            self._conn.commit()
        return cursor.rowcount

    def conversation_count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM conversations").fetchone()
        return int(row["n"]) if row else 0

    # -- messages ---------------------------------------------------------
    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        *,
        kind: str = "text",
        meta: dict[str, Any] | None = None,
    ) -> StoredMessage:
        now = utc_now()
        payload = json.dumps(meta or {}, ensure_ascii=False)
        safe_role = role if role in {"user", "assistant", "system"} else "system"
        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO messages(conversation_id, role, content, kind, meta, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (conversation_id, safe_role, content, kind, payload, now),
            )
            self._conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )
            self._conn.commit()
            message_id = int(cursor.lastrowid)
        return StoredMessage(
            id=message_id,
            conversation_id=conversation_id,
            role=safe_role,
            content=content,
            kind=kind,
            created_at=now,
            meta=meta or {},
        )

    def messages_for(self, conversation_id: str, limit: int | None = None) -> list[StoredMessage]:
        # `limit` means "the most recent N", returned in chronological order.
        # A plain `ORDER BY id ASC LIMIT ?` would hand back the oldest N instead.
        if limit:
            sql = (
                "SELECT * FROM (SELECT * FROM messages WHERE conversation_id = ? "
                "ORDER BY id DESC LIMIT ?) ORDER BY id ASC"
            )
            params: tuple[Any, ...] = (conversation_id, max(1, int(limit)))
        else:
            sql = "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id ASC"
            params = (conversation_id,)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [_message_from_row(row) for row in rows]

    def clear_messages(self, conversation_id: str) -> int:
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM messages WHERE conversation_id = ?", (conversation_id,)
            )
            self._conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (utc_now(), conversation_id),
            )
            self._conn.commit()
        return cursor.rowcount

    def message_count(self, conversation_id: str | None = None) -> int:
        with self._lock:
            if conversation_id:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS n FROM messages WHERE conversation_id = ?",
                    (conversation_id,),
                ).fetchone()
            else:
                row = self._conn.execute("SELECT COUNT(*) AS n FROM messages").fetchone()
        return int(row["n"]) if row else 0

    def last_conversation(self) -> Conversation | None:
        conversations = self.list_conversations(limit=1)
        return conversations[0] if conversations else None

    # -- preferences ------------------------------------------------------
    def set_preference(self, key: str, value: Any) -> None:
        if isinstance(value, bool):
            stored = "true" if value else "false"
        else:
            stored = str(value)
        with self._lock:
            self._conn.execute(
                "INSERT INTO preferences(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, stored),
            )
            self._conn.commit()

    def get_preference(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM preferences WHERE key = ?", (key,)
            ).fetchone()
        return row["value"] if row else default

    def get_bool(self, key: str, default: bool = False) -> bool:
        from config import boolish

        return boolish(self.get_preference(key), default)

    def get_int(self, key: str, default: int = 0) -> int:
        try:
            return int(self.get_preference(key, default))
        except (TypeError, ValueError):
            return default

    def get_float(self, key: str, default: float = 0.0) -> float:
        try:
            return float(self.get_preference(key, default))
        except (TypeError, ValueError):
            return default

    def all_preferences(self) -> dict[str, str]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM preferences").fetchall()
        return {str(row["key"]): str(row["value"]) for row in rows}

    def delete_preference(self, key: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM preferences WHERE key = ?", (key,))
            self._conn.commit()

    # -- memories ---------------------------------------------------------
    def add_memory(
        self,
        fact: str,
        *,
        category: str = "general",
        source: str = "user",
    ) -> MemoryFact:
        now = utc_now()
        clean = fact.strip()
        with self._lock:
            # Re-saving a fact should pick up a more specific category or source
            # without letting a default overwrite something already curated.
            row = self._conn.execute(
                "INSERT INTO memories(fact, category, source, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(fact) DO UPDATE SET "
                "updated_at = excluded.updated_at, "
                "category = CASE WHEN excluded.category <> 'general' "
                "THEN excluded.category ELSE memories.category END, "
                "source = CASE WHEN excluded.source <> 'user' "
                "THEN excluded.source ELSE memories.source END "
                "RETURNING *",
                (clean, category, source, now, now),
            ).fetchone()
            self._conn.commit()
        if row is None:  # pragma: no cover - defensive
            raise sqlite3.DatabaseError("Failed to store memory")
        return _memory_from_row(row)

    def list_memories(self, limit: int = 200) -> list[MemoryFact]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM memories ORDER BY updated_at DESC, id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        return [_memory_from_row(row) for row in rows]

    def search_memories(self, query: str, limit: int = 20) -> list[MemoryFact]:
        term = f"%{query.strip()}%"
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM memories WHERE fact LIKE ? OR category LIKE ? "
                "ORDER BY updated_at DESC LIMIT ?",
                (term, term, max(1, int(limit))),
            ).fetchall()
        return [_memory_from_row(row) for row in rows]

    def find_memory(self, fact: str) -> MemoryFact | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM memories WHERE fact = ? COLLATE NOCASE", (fact.strip(),)
            ).fetchone()
        return _memory_from_row(row) if row else None

    def get_memory(self, memory_id: int) -> MemoryFact | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM memories WHERE id = ?", (int(memory_id),)
            ).fetchone()
        return _memory_from_row(row) if row else None

    def delete_memory(self, memory_id: int) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM memories WHERE id = ?", (int(memory_id),)
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def delete_memories_matching(self, query: str) -> list[MemoryFact]:
        term = f"%{query.strip()}%"
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM memories WHERE fact LIKE ?", (term,)
            ).fetchall()
            facts = [_memory_from_row(row) for row in rows]
            if facts:
                self._conn.execute("DELETE FROM memories WHERE fact LIKE ?", (term,))
                self._conn.commit()
        return facts

    def clear_memories(self) -> int:
        with self._lock:
            cursor = self._conn.execute("DELETE FROM memories")
            self._conn.commit()
        return cursor.rowcount

    def memory_count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM memories").fetchone()
        return int(row["n"]) if row else 0

    # -- documents --------------------------------------------------------
    def save_document(
        self,
        name: str,
        path: str,
        kind: str,
        text: str,
        *,
        pages: int = 0,
        words: int = 0,
    ) -> DocumentRecord:
        now = utc_now()
        with self._lock:
            self._conn.execute(
                "INSERT INTO documents(name, path, kind, text, pages, words, created_at, last_opened_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(path) DO UPDATE SET name = excluded.name, kind = excluded.kind, "
                "text = excluded.text, pages = excluded.pages, words = excluded.words, "
                "last_opened_at = excluded.last_opened_at",
                (name, path, kind, text, pages, words, now, now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM documents WHERE path = ?", (path,)
            ).fetchone()
        if row is None:  # pragma: no cover - defensive
            raise sqlite3.DatabaseError("Failed to store document")
        return _document_from_row(row)

    def list_documents(self, limit: int = 30) -> list[DocumentRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM documents ORDER BY last_opened_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        return [_document_from_row(row) for row in rows]

    def get_document(self, document_id: int) -> DocumentRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM documents WHERE id = ?", (int(document_id),)
            ).fetchone()
        return _document_from_row(row) if row else None

    def delete_document(self, document_id: int) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM documents WHERE id = ?", (int(document_id),)
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def document_count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM documents").fetchone()
        return int(row["n"]) if row else 0

    # -- aggregate --------------------------------------------------------
    def stats(self) -> dict[str, int]:
        with self._lock:
            conversations = self._conn.execute(
                "SELECT COUNT(*) AS n FROM conversations"
            ).fetchone()["n"]
            messages = self._conn.execute("SELECT COUNT(*) AS n FROM messages").fetchone()["n"]
            memories = self._conn.execute("SELECT COUNT(*) AS n FROM memories").fetchone()["n"]
            documents = self._conn.execute("SELECT COUNT(*) AS n FROM documents").fetchone()["n"]
        database_bytes = 0
        try:
            database_bytes = self.path.stat().st_size
        except OSError:
            pass
        return {
            "conversations": int(conversations),
            "messages": int(messages),
            "memories": int(memories),
            "documents": int(documents),
            "database_bytes": database_bytes,
        }


# -- row mappers -------------------------------------------------------------
def _conversation_from_row(row: sqlite3.Row) -> Conversation:
    keys = row.keys()
    return Conversation(
        id=str(row["id"]),
        title=str(row["title"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        preview=str(row["preview"]) if "preview" in keys and row["preview"] else "",
        message_count=int(row["message_count"]) if "message_count" in keys else 0,
        pinned=bool(row["pinned"]) if "pinned" in keys else False,
    )


def _message_from_row(row: sqlite3.Row) -> StoredMessage:
    try:
        meta = json.loads(row["meta"] or "{}")
    except (TypeError, ValueError):
        meta = {}
    return StoredMessage(
        id=int(row["id"]),
        conversation_id=str(row["conversation_id"]),
        role=str(row["role"]),
        content=str(row["content"]),
        kind=str(row["kind"]),
        created_at=str(row["created_at"]),
        meta=meta if isinstance(meta, dict) else {},
    )


def _memory_from_row(row: sqlite3.Row) -> MemoryFact:
    return MemoryFact(
        id=int(row["id"]),
        fact=str(row["fact"]),
        category=str(row["category"]),
        source=str(row["source"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _document_from_row(row: sqlite3.Row) -> DocumentRecord:
    return DocumentRecord(
        id=int(row["id"]),
        name=str(row["name"]),
        path=str(row["path"]),
        kind=str(row["kind"]),
        text=str(row["text"]),
        pages=int(row["pages"]),
        words=int(row["words"]),
        created_at=str(row["created_at"]),
        last_opened_at=str(row["last_opened_at"]),
    )


__all__ = [
    "Database",
    "Conversation",
    "StoredMessage",
    "MemoryFact",
    "DocumentRecord",
    "utc_now",
    "SCHEMA_VERSION",
]
