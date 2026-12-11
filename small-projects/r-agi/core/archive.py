"""A portable JSON backup of everything this app stores.

The database file already backs itself up before a migration, but that copy is
only usable by this app on this machine. This archive is the user-facing one:
conversations (including the trash), messages, documents, memories and
preferences, written as one readable JSON document that can be imported into a
fresh install. Nothing leaves the machine unless the user moves the file.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import config
import settings_registry
from database.database import Database

ARCHIVE_FORMAT = "r-agi-archive"
ARCHIVE_VERSION = 1

#: A backup is not a place to hide unbounded text. These caps keep a corrupt or
#: hostile file from becoming a memory problem.
MAX_CONVERSATIONS = 10_000
MAX_DOCUMENTS = 10_000
MAX_MEMORIES = 100_000


class ArchiveError(ValueError):
    """A file that is not a usable R-AGI archive."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _conversation_payload(database: Database, conversation: Any) -> dict[str, Any]:
    return {
        "title": conversation.title,
        "created_at": conversation.created_at,
        "updated_at": conversation.updated_at,
        "messages": [
            {
                "role": message.role,
                "content": message.content,
                "kind": message.kind,
                "meta": message.meta,
                "created_at": message.created_at,
            }
            for message in database.messages_for(conversation.id)
        ],
    }


def export_archive(database: Database) -> dict[str, Any]:
    """Everything worth carrying to another machine, as JSON-ready data."""

    preferences = {}
    for key, _default in sorted(settings_registry.defaults().items()):
        raw = database.get_preference(key, None)
        if raw is not None:
            preferences[key] = str(raw)
    return {
        "format": ARCHIVE_FORMAT,
        "version": ARCHIVE_VERSION,
        "exported_at": _now(),
        "conversations": [
            _conversation_payload(database, conversation)
            for conversation in database.list_conversations(limit=MAX_CONVERSATIONS)
        ],
        "trash": [
            _conversation_payload(database, conversation)
            for conversation in database.trash_conversations(limit=MAX_CONVERSATIONS)
        ],
        "documents": [
            {
                "name": record.name,
                "kind": record.kind,
                "text": record.text,
                "pages": record.pages,
                "words": record.words,
            }
            for record in database.list_documents(limit=MAX_DOCUMENTS)
        ],
        "memories": [
            {"fact": fact.fact, "category": fact.category, "source": fact.source}
            for fact in database.list_memories(limit=None)
        ][:MAX_MEMORIES],
        "gaps": [
            {"question": question, "nearest": nearest, "count": count}
            for question, count, nearest, _last_seen in database.answer_gap_groups(
                limit=10_000
            )
        ],
        "preferences": preferences,
    }


def _text(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _require_list(payload: dict[str, Any], key: str) -> list[Any]:
    value = payload.get(key, [])
    if value is None:
        return []
    if not isinstance(value, list):
        raise ArchiveError(f"'{key}' must be a list.")
    return value


def import_archive(database: Database, payload: Any) -> dict[str, int]:
    """Merge an archive into this database. Returns what was written."""

    if not isinstance(payload, dict):
        raise ArchiveError("The backup is not a JSON object.")
    if payload.get("format") != ARCHIVE_FORMAT:
        raise ArchiveError("That file is not an R-AGI backup.")
    version = payload.get("version")
    if version != ARCHIVE_VERSION:
        raise ArchiveError(
            f"Backup version {version!r} is not supported (expected {ARCHIVE_VERSION})."
        )

    counts = {"conversations": 0, "messages": 0, "documents": 0, "memories": 0, "settings": 0}
    for key, deleted in (("conversations", False), ("trash", True)):
        for item in _require_list(payload, key):
            if not isinstance(item, dict):
                continue
            conversation = database.create_conversation(
                _text(item.get("title"), 120) or "Imported conversation"
            )
            for message in item.get("messages") or []:
                if not isinstance(message, dict):
                    continue
                role = str(message.get("role") or "user")
                if role not in {"user", "assistant"}:
                    continue
                meta = message.get("meta")
                database.add_message(
                    conversation.id,
                    role,
                    str(message.get("content") or ""),
                    kind=_text(message.get("kind"), 40) or "text",
                    meta=meta if isinstance(meta, dict) else {},
                )
                counts["messages"] += 1
            if deleted:
                database.delete_conversation(conversation.id)
            counts["conversations"] += 1

    for item in _require_list(payload, "documents"):
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "")
        if not text:
            continue
        name = _text(item.get("name"), 160) or "Imported document"
        base = Path(name.replace("\\", "/")).name
        suffix = re.sub(r"[^A-Za-z0-9.]", "", Path(base).suffix) or ".txt"
        stem = re.sub(r"[^A-Za-z0-9._-]", "_", Path(base).stem).strip("._") or "document"
        path = config.DATA_DIR / f"{stem}{suffix}"
        counter = 2
        # The documents table is unique on path, so a free path must be free
        # both on disk (a real file) and in the database (an earlier import).
        # Otherwise a second same-named document is upserted over the first.
        while path.exists() or database.document_path_exists(str(path)):
            path = config.DATA_DIR / f"{stem}-{counter}{suffix}"
            counter += 1
        database.save_document(
            name,
            str(path),
            _text(item.get("kind"), 20) or "text",
            text,
            pages=int(item.get("pages") or 0),
            words=int(item.get("words") or 0),
        )
        counts["documents"] += 1

    for item in _require_list(payload, "memories"):
        if not isinstance(item, dict):
            continue
        fact = _text(item.get("fact"), 500)
        if not fact:
            continue
        database.add_memory(
            fact,
            category=_text(item.get("category"), 40) or "general",
            source=_text(item.get("source"), 40) or "import",
        )
        counts["memories"] += 1

    for item in _require_list(payload, "gaps"):
        if not isinstance(item, dict):
            continue
        question = _text(item.get("question"), 300)
        if not question:
            continue
        for _ in range(max(1, min(int(item.get("count") or 1), 100))):
            database.add_answer_gap(
                question,
                intent="unknown",
                nearest=_text(item.get("nearest"), 200),
            )

    preferences = payload.get("preferences")
    if isinstance(preferences, dict):
        for key, value in preferences.items():
            if key not in settings_registry.SETTING_KEYS:
                continue
            database.set_preference(str(key), str(value))
            counts["settings"] += 1
    return counts


__all__ = ["ARCHIVE_FORMAT", "ARCHIVE_VERSION", "ArchiveError", "export_archive", "import_archive"]
