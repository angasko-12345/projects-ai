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

from database.migrations import SCHEMA_VERSION, migrate

logger = logging.getLogger(__name__)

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
    #: Set only for rows in the trash; active conversations leave it empty.
    deleted_at: str = ""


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
class AnswerGap:
    """One question the fallback refused, with the closest topics it offered."""

    id: int
    question: str
    intent: str
    nearest: str
    created_at: str


@dataclass(frozen=True, slots=True)
class KnowledgeOverride:
    """A curated entry replaced by a user-supplied body, with the original kept."""

    entry_key: str
    title: str
    body: str
    source: str
    verification: str
    curated_title: str
    curated_body: str
    created_at: str
    active: bool = True


@dataclass(frozen=True, slots=True)
class PackFile:
    """One imported JSON knowledge pack, as recorded in the database."""

    path: str
    name: str
    sha256: str
    entry_count: int
    imported_at: str
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class FeedbackRecord:
    """One recorded verdict about one answer. Never read by an answer path."""

    id: int
    conversation_id: str
    message_id: int | None
    question: str
    answer_kind: str
    target_kind: str
    target_key: str
    verdict: str
    note: str
    created_at: str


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
            # The schema is owned by database/migrations.py. It applies only the
            # versions this release does not have yet, each in its own
            # transaction, and backs the file up first.
            version = migrate(self._conn, path=self.path)
            self._conn.execute(
                "INSERT OR IGNORE INTO preferences(key, value) VALUES (?, ?)",
                ("created_at", utc_now()),
            )
            self._conn.commit()
        logger.info("SQLite ready at %s (schema v%d)", self.path, version)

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
                "FROM conversations c WHERE c.id = ? AND c.deleted_at IS NULL",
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
                "FROM conversations c WHERE c.deleted_at IS NULL "
                "ORDER BY c.updated_at DESC, c.created_at DESC LIMIT ?",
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
                "FROM conversations c WHERE c.deleted_at IS NULL AND ("
                "c.title LIKE ? OR EXISTS ("
                "  SELECT 1 FROM messages m WHERE m.conversation_id = c.id AND m.content LIKE ?"
                ")) ORDER BY c.updated_at DESC LIMIT ?",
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
        """Move one conversation to the trash; nothing is erased yet."""

        with self._lock:
            cursor = self._conn.execute(
                "UPDATE conversations SET deleted_at = ? "
                "WHERE id = ? AND deleted_at IS NULL",
                (utc_now(), conversation_id),
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def restore_conversation(self, conversation_id: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE conversations SET deleted_at = NULL, updated_at = ? "
                "WHERE id = ? AND deleted_at IS NOT NULL",
                (utc_now(), conversation_id),
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def trash_conversations(self, limit: int = 100) -> list[Conversation]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT c.*, "
                "(SELECT content FROM messages m WHERE m.conversation_id = c.id "
                " ORDER BY m.id DESC LIMIT 1) AS preview, "
                "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count "
                "FROM conversations c WHERE c.deleted_at IS NOT NULL "
                "ORDER BY c.deleted_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        return [_conversation_from_row(row) for row in rows]

    def purge_conversation(self, conversation_id: str) -> bool:
        """Erase one trashed conversation for good. Active rows are refused.

        The conversation's feedback rows are erased with it: ``feedback`` has
        no foreign key to ``conversations`` (it predates the trash), so the
        cascade that covers messages and context snapshots has to be done by
        hand here.
        """

        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM conversations WHERE id = ? AND deleted_at IS NOT NULL",
                (conversation_id,),
            )
            purged = cursor.rowcount > 0
            if purged:
                self._conn.execute(
                    "DELETE FROM feedback WHERE conversation_id = ?",
                    (conversation_id,),
                )
            self._conn.commit()
        return purged

    def empty_trash(self) -> int:
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM conversations WHERE deleted_at IS NOT NULL"
            )
            removed = cursor.rowcount
            # Also sweeps feedback orphaned by an older release, which deleted
            # conversations without deleting their feedback.
            self._conn.execute(
                "DELETE FROM feedback WHERE conversation_id NOT IN "
                "(SELECT id FROM conversations)"
            )
            self._conn.commit()
        return removed

    def clear_conversations(self) -> int:
        with self._lock:
            cursor = self._conn.execute("DELETE FROM conversations")
            removed = cursor.rowcount
            # Every feedback row points at a conversation; with none left they
            # would all be orphans.
            self._conn.execute("DELETE FROM feedback")
            self._conn.commit()
        return removed

    def conversation_count(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM conversations WHERE deleted_at IS NULL"
            ).fetchone()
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
        # Trace extras are ordinary values, but a future step may carry a Path or
        # an enum; serialising defensively keeps one odd value from turning a
        # persisted answer into a failed turn.
        payload = json.dumps(meta or {}, ensure_ascii=False, default=str)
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

    def list_memories(self, limit: int | None = 200) -> list[MemoryFact]:
        """The newest memories first. ``limit=None`` returns every row.

        Callers that page the UI keep the bounded default; whole-database
        readers (the archive export) must ask for everything explicitly.
        """
        query = "SELECT * FROM memories ORDER BY updated_at DESC, id DESC"
        with self._lock:
            if limit is None:
                rows = self._conn.execute(query).fetchall()
            else:
                rows = self._conn.execute(
                    query + " LIMIT ?", (max(1, int(limit)),)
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

    def document_path_exists(self, path: str) -> bool:
        """Whether a document already claims this path (the table's unique key)."""

        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM documents WHERE path = ? LIMIT 1", (str(path),)
            ).fetchone()
        return row is not None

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

    def rename_document(self, document_id: int, name: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE documents SET name = ? WHERE id = ?",
                (name, int(document_id)),
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def document_count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM documents").fetchone()
        return int(row["n"]) if row else 0

    # -- knowledge overrides (schema v2) ----------------------------------
    def save_override(
        self,
        entry_key: str,
        title: str,
        body: str,
        *,
        source: str,
        verification: str = "override",
        curated_title: str = "",
        curated_body: str = "",
    ) -> KnowledgeOverride:
        """Apply an override, keeping the curated text for exact restoration.

        Re-overriding an entry preserves the *first* curated copy, so removing the
        override at any point restores what the library shipped with rather than
        whatever an earlier override replaced.
        """

        now = utc_now()
        with self._lock:
            row = self._conn.execute(
                "INSERT INTO knowledge_overrides(entry_key, title, body, source, "
                "verification, curated_title, curated_body, created_at, active) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1) "
                "ON CONFLICT(entry_key) DO UPDATE SET "
                "title = excluded.title, body = excluded.body, "
                "source = excluded.source, verification = excluded.verification, "
                "active = 1, created_at = excluded.created_at, "
                "curated_title = CASE WHEN knowledge_overrides.curated_title <> '' "
                "THEN knowledge_overrides.curated_title ELSE excluded.curated_title END, "
                "curated_body = CASE WHEN knowledge_overrides.curated_body <> '' "
                "THEN knowledge_overrides.curated_body ELSE excluded.curated_body END "
                "RETURNING *",
                (
                    entry_key,
                    title,
                    body,
                    source,
                    verification,
                    curated_title,
                    curated_body,
                    now,
                ),
            ).fetchone()
            self._conn.commit()
        if row is None:  # pragma: no cover - defensive
            raise sqlite3.DatabaseError("Failed to store knowledge override")
        return _override_from_row(row)

    def list_overrides(self, *, active_only: bool = True) -> list[KnowledgeOverride]:
        sql = "SELECT * FROM knowledge_overrides"
        if active_only:
            sql += " WHERE active = 1"
        sql += " ORDER BY entry_key"
        with self._lock:
            rows = self._conn.execute(sql).fetchall()
        return [_override_from_row(row) for row in rows]

    def get_override(self, entry_key: str) -> KnowledgeOverride | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM knowledge_overrides WHERE entry_key = ?",
                (entry_key,),
            ).fetchone()
        return _override_from_row(row) if row else None

    def set_override_active(self, entry_key: str, active: bool) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE knowledge_overrides SET active = ? WHERE entry_key = ?",
                (1 if active else 0, entry_key),
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def delete_override(self, entry_key: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM knowledge_overrides WHERE entry_key = ?", (entry_key,)
            )
            self._conn.commit()
        return cursor.rowcount > 0

    # -- imported pack files (schema v2) ----------------------------------
    def record_pack_file(
        self,
        path: str,
        name: str,
        sha256: str,
        entry_count: int,
    ) -> PackFile:
        now = utc_now()
        with self._lock:
            row = self._conn.execute(
                "INSERT INTO knowledge_pack_files(path, name, sha256, entry_count, "
                "imported_at, enabled) VALUES (?, ?, ?, ?, ?, 1) "
                "ON CONFLICT(path) DO UPDATE SET name = excluded.name, "
                "sha256 = excluded.sha256, entry_count = excluded.entry_count, "
                "imported_at = excluded.imported_at, enabled = 1 RETURNING *",
                (path, name, sha256, int(entry_count), now),
            ).fetchone()
            self._conn.commit()
        if row is None:  # pragma: no cover - defensive
            raise sqlite3.DatabaseError("Failed to record a knowledge pack")
        return _pack_from_row(row)

    def list_pack_files(self) -> list[PackFile]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM knowledge_pack_files ORDER BY name"
            ).fetchall()
        return [_pack_from_row(row) for row in rows]

    def set_pack_enabled(self, path: str, enabled: bool) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE knowledge_pack_files SET enabled = ? WHERE path = ?",
                (1 if enabled else 0, path),
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def delete_pack_file(self, path: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM knowledge_pack_files WHERE path = ?", (path,)
            )
            self._conn.commit()
        return cursor.rowcount > 0

    # -- persisted conversation context (schema v2) -----------------------
    def save_context_state(
        self, conversation_id: str, state: str, *, version: int = 1
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO context_state(conversation_id, state, version, updated_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(conversation_id) DO UPDATE SET "
                "state = excluded.state, version = excluded.version, "
                "updated_at = excluded.updated_at",
                (conversation_id, state, int(version), utc_now()),
            )
            self._conn.commit()

    def load_context_state(self, conversation_id: str) -> tuple[str, int] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT state, version FROM context_state WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
        if row is None:
            return None
        return str(row["state"]), int(row["version"])

    def delete_context_state(self, conversation_id: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM context_state WHERE conversation_id = ?",
                (conversation_id,),
            )
            self._conn.commit()
        return cursor.rowcount > 0

    # -- feedback (schema v2) ---------------------------------------------
    def add_feedback(
        self,
        conversation_id: str,
        verdict: str,
        *,
        message_id: int | None = None,
        question: str = "",
        answer_kind: str = "",
        target_kind: str = "knowledge",
        target_key: str = "",
        note: str = "",
    ) -> FeedbackRecord:
        now = utc_now()
        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO feedback(conversation_id, message_id, question, "
                "answer_kind, target_kind, target_key, verdict, note, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    conversation_id,
                    message_id,
                    question,
                    answer_kind,
                    target_kind,
                    target_key,
                    verdict,
                    note,
                    now,
                ),
            )
            self._conn.commit()
            feedback_id = int(cursor.lastrowid)
        return FeedbackRecord(
            id=feedback_id,
            conversation_id=conversation_id,
            message_id=message_id,
            question=question,
            answer_kind=answer_kind,
            target_kind=target_kind,
            target_key=target_key,
            verdict=verdict,
            note=note,
            created_at=now,
        )

    def list_feedback(self, limit: int = 200) -> list[FeedbackRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM feedback ORDER BY id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        return [_feedback_from_row(row) for row in rows]

    def feedback_counts(self) -> list[tuple[str, str, int]]:
        """``(target_key, verdict, count)`` grouped for the review list."""

        with self._lock:
            rows = self._conn.execute(
                "SELECT target_key, verdict, COUNT(*) AS n FROM feedback "
                "GROUP BY target_key, verdict ORDER BY n DESC, target_key"
            ).fetchall()
        return [(str(row["target_key"]), str(row["verdict"]), int(row["n"])) for row in rows]

    # -- answer gaps (schema v3) ------------------------------------------
    def add_answer_gap(
        self, question: str, *, intent: str = "unknown", nearest: str = ""
    ) -> AnswerGap:
        now = utc_now()
        with self._lock:
            cursor = self._conn.execute(
                "INSERT INTO answer_gaps(question, intent, nearest, created_at) "
                "VALUES (?, ?, ?, ?)",
                (question, intent, nearest, now),
            )
            self._conn.commit()
            gap_id = int(cursor.lastrowid)
        return AnswerGap(
            id=gap_id,
            question=question,
            intent=intent,
            nearest=nearest,
            created_at=now,
        )

    def answer_gap_groups(self, limit: int = 50) -> list[tuple[str, int, str, str]]:
        """``(question, count, nearest, last_seen)``, most frequent first."""

        with self._lock:
            rows = self._conn.execute(
                "SELECT question, COUNT(*) AS n, MAX(nearest) AS nearest, "
                "MAX(created_at) AS last_seen FROM answer_gaps "
                "GROUP BY question ORDER BY n DESC, last_seen DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        return [
            (
                str(row["question"]),
                int(row["n"]),
                str(row["nearest"] or ""),
                str(row["last_seen"]),
            )
            for row in rows
        ]

    def clear_answer_gaps(self) -> int:
        with self._lock:
            cursor = self._conn.execute("DELETE FROM answer_gaps")
            self._conn.commit()
        return max(0, int(cursor.rowcount))

    def delete_feedback(self, feedback_id: int) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM feedback WHERE id = ?", (int(feedback_id),)
            )
            self._conn.commit()
        return cursor.rowcount > 0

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
        deleted_at=(
            str(row["deleted_at"])
            if "deleted_at" in keys and row["deleted_at"]
            else ""
        ),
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


def _override_from_row(row: sqlite3.Row) -> KnowledgeOverride:
    return KnowledgeOverride(
        entry_key=str(row["entry_key"]),
        title=str(row["title"]),
        body=str(row["body"]),
        source=str(row["source"]),
        verification=str(row["verification"]),
        curated_title=str(row["curated_title"]),
        curated_body=str(row["curated_body"]),
        created_at=str(row["created_at"]),
        active=bool(row["active"]),
    )


def _pack_from_row(row: sqlite3.Row) -> PackFile:
    return PackFile(
        path=str(row["path"]),
        name=str(row["name"]),
        sha256=str(row["sha256"]),
        entry_count=int(row["entry_count"]),
        imported_at=str(row["imported_at"]),
        enabled=bool(row["enabled"]),
    )


def _feedback_from_row(row: sqlite3.Row) -> FeedbackRecord:
    message_id = row["message_id"]
    return FeedbackRecord(
        id=int(row["id"]),
        conversation_id=str(row["conversation_id"]),
        message_id=int(message_id) if message_id is not None else None,
        question=str(row["question"]),
        answer_kind=str(row["answer_kind"]),
        target_kind=str(row["target_kind"]),
        target_key=str(row["target_key"]),
        verdict=str(row["verdict"]),
        note=str(row["note"]),
        created_at=str(row["created_at"]),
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
    "KnowledgeOverride",
    "PackFile",
    "FeedbackRecord",
    "utc_now",
    "SCHEMA_VERSION",
]
