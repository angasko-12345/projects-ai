"""BridgeStore memory mixin: Full-text search and memory pins/packs."""

from __future__ import annotations

import sqlite3
from typing import Any
from ._helpers import (
    _search_limit,
    _fts_match_query,
    _pin_now,
)

class MemoryMixin:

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
