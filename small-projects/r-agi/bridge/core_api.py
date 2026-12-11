"""Routes' other half: plain Python methods over the existing core.

Each method returns JSON-ready data. No HTML, no Qt, no second implementation of
an answer path: the chat turn is ``Brain.respond`` and the reply text is exactly
what the desktop client shows.
"""

from __future__ import annotations

import base64
import logging
import sqlite3
import threading
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import config
import settings_registry
from core.answer import AssistantReply
from core.brain import Brain
from database.database import Database
from design import tokens
from engines.knowledge_packs import import_pack, pack_digest
from features.codeintel import CodeintelService
from core.archive import export_archive, import_archive
from core.transcript import conversation_markdown
from features.documents import DocumentError, DocumentReader, page_text
from features.voice import VoiceService

logger = logging.getLogger(__name__)

#: A single upload may not exceed this. The reader has its own limit; this is the
#: transport's guard so a bridge request cannot exhaust memory first.
MAX_UPLOAD_BYTES = 20 * 1024 * 1024

UPLOAD_SUFFIXES: frozenset[str] = frozenset(
    {
        ".txt", ".md", ".markdown", ".csv", ".json", ".log", ".rst",
        ".pdf", ".docx", ".html", ".htm",
    }
)

#: Preferences the Settings page may write. Anything else is refused rather than
#: silently stored, so a typo cannot create a preference nothing reads. The set
#: comes from the one registry both clients render, so the API and the controls
#: cannot disagree about a key.
_SETTINGS_DEFAULTS: dict[str, Any] = settings_registry.defaults()

EDITABLE_SETTINGS: frozenset[str] = settings_registry.SETTING_KEYS


class ApiError(Exception):
    """A request the bridge refuses, with the status the client should show."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _jsonable(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    return str(value)


def _conversation(conversation: Any) -> dict[str, Any]:
    return {
        "id": conversation.id,
        "title": conversation.title,
        "created_at": conversation.created_at,
        "updated_at": conversation.updated_at,
        "preview": conversation.preview,
        "message_count": conversation.message_count,
    }


def _message(message: Any) -> dict[str, Any]:
    meta = dict(message.meta or {})
    return {
        "id": message.id,
        "role": message.role,
        "content": message.content,
        "kind": message.kind,
        "created_at": message.created_at,
        "meta": _jsonable(meta),
    }


def _document(record: Any) -> dict[str, Any]:
    return {
        "id": record.id,
        "name": record.name,
        "path": record.path,
        "kind": record.kind,
        "pages": record.pages,
        "words": record.words,
        "created_at": record.created_at,
        "last_opened_at": record.last_opened_at,
        "characters": len(record.text),
        "first_line": next(
            (line.strip()[:160] for line in record.text.splitlines() if line.strip()), ""
        ),
    }


#: What SQLite's ltrim() strips to find a document's first line: the ASCII
#: whitespace Python's str.strip() also removes.
_LINE_WHITESPACE = " \t\n\r\v\f"

#: Document metadata without the text column. ``Database.list_documents``
#: selects the whole row, so listing a page of large PDFs would load every
#: document body just to report its length and first line; this projection
#: reads those two facts from SQLite instead.
_DOCUMENT_SUMMARY_SQL = (
    "SELECT id, name, path, kind, pages, words, created_at, last_opened_at, "
    "length(text) AS characters, "
    "substr(ltrim(text, ?), 1, 160) AS first_line_head "
    "FROM documents ORDER BY last_opened_at DESC LIMIT ?"
)


def _document_summaries(database: Database, limit: int = 30) -> list[dict[str, Any]]:
    """Describe stored documents without materialising their text.

    The query runs on a short-lived read-only connection to the same database
    file, so the repository's own connection and lock are untouched and WAL
    readers still see the committed data.
    """

    uri = f"{Path(database.path).resolve().as_uri()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=5.0)
    try:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            _DOCUMENT_SUMMARY_SQL, (_LINE_WHITESPACE, max(1, int(limit)))
        ).fetchall()
    finally:
        connection.close()

    summaries: list[dict[str, Any]] = []
    for row in rows:
        first_line = ""
        for line in str(row["first_line_head"] or "").splitlines():
            clean = line.strip()
            if clean:
                first_line = clean[:160]
                break
        summaries.append(
            {
                "id": row["id"],
                "name": row["name"],
                "path": row["path"],
                "kind": row["kind"],
                "pages": row["pages"],
                "words": row["words"],
                "created_at": row["created_at"],
                "last_opened_at": row["last_opened_at"],
                "characters": row["characters"],
                "first_line": first_line,
            }
        )
    return summaries


def reply_payload(reply: AssistantReply) -> dict[str, Any]:
    """Everything the transcript renders, from the same reply Qt renders."""

    return {
        "text": reply.text,
        "kind": reply.kind,
        "action": reply.action,
        "image_url": f"/api/files/plots/{Path(reply.image_path).name}"
        if reply.image_path
        else None,
        "sources": [
            {"kind": source.kind, "name": source.name, "locator": source.locator, "score": source.score}
            for source in reply.sources
        ],
        "trace": [
            {"label": step.label, "detail": step.detail, "data": _jsonable(step.data)}
            for step in reply.trace
        ],
        "confidence": reply.confidence,
        "timings": _jsonable(reply.meta.get("timings", {})),
    }


class Core:
    """The process-wide state one bridge serves."""

    def __init__(
        self,
        database_path: Path | None = None,
        *,
        project_root: Path | None = None,
        upload_dir: Path | None = None,
        enable_voice: bool = True,
    ) -> None:
        self.project_root = Path(project_root or config.PROJECT_ROOT).resolve()
        self.db = Database(Path(database_path or config.DATABASE_PATH))
        self.brain = Brain(self.db)
        if self.project_root != Path(config.PROJECT_ROOT).resolve():
            # A test or an alternate checkout analyses its own tree; nothing else
            # about the engine graph changes.
            self.brain.services.analyst = CodeintelService(self.project_root)
        self.uploads = Path(upload_dir or (config.DATA_DIR / "uploads"))
        self.uploads.mkdir(parents=True, exist_ok=True)
        self.reader = DocumentReader()
        self.voice = VoiceService() if enable_voice else None
        # One turn at a time per conversation, not one per process: a slow SymPy
        # or document query in one tab must not stall every other conversation.
        self._chat_locks: dict[str, threading.Lock] = {}
        self._chat_locks_guard = threading.Lock()
        self._report: Any = None

    def close(self) -> None:
        self.db.close()

    # -- bootstrap ---------------------------------------------------------
    def bootstrap(self) -> dict[str, Any]:
        capabilities = (
            self.voice.capabilities(model_path=str(self.db.get_preference("vosk_model_path", "") or ""))
            if self.voice is not None
            else None
        )
        return {
            "app": {
                "name": config.APP_NAME,
                "full_name": config.APP_FULL_NAME,
                "version": config.APP_VERSION,
                "build": config.APP_BUILD,
                "tagline": config.APP_TAGLINE,
                "description": config.APP_DESCRIPTION,
                "disclaimer": config.DISCLAIMER,
                "project_root": str(self.project_root),
                "data_dir": str(config.DATA_DIR),
                "started_at": config.STARTED_AT_UTC.isoformat(timespec="seconds"),
            },
            "settings": self.settings(),
            "conversations": [_conversation(item) for item in self.db.list_conversations()],
            "capabilities": {
                "tts": bool(capabilities and capabilities.tts),
                "stt": bool(capabilities and capabilities.stt),
                "voice_detail": capabilities.detail if capabilities else "Voice is disabled in this process",
            },
        }

    # -- conversations -----------------------------------------------------
    def conversations(self) -> list[dict[str, Any]]:
        return [_conversation(item) for item in self.db.list_conversations()]

    def create_conversation(self, title: str = "New conversation") -> dict[str, Any]:
        conversation = self.db.create_conversation(str(title or "New conversation")[:120])
        return {"conversation": _conversation(conversation), "messages": []}

    def conversation_detail(self, conversation_id: str) -> dict[str, Any]:
        conversation = self.db.get_conversation(conversation_id)
        if conversation is None:
            raise ApiError(404, "That conversation no longer exists.")
        return {
            "conversation": _conversation(conversation),
            "messages": [_message(item) for item in self.db.messages_for(conversation_id)],
        }

    def rename_conversation(self, conversation_id: str, title: str) -> dict[str, Any]:
        clean = str(title or "").strip()
        if not clean:
            raise ApiError(400, "A conversation needs a title.")
        if self.db.get_conversation(conversation_id) is None:
            raise ApiError(404, "That conversation no longer exists.")
        self.db.rename_conversation(conversation_id, clean[:120])
        return self.conversation_detail(conversation_id)

    def delete_conversation(self, conversation_id: str) -> dict[str, Any]:
        if self.db.get_conversation(conversation_id) is None:
            raise ApiError(404, "That conversation no longer exists.")
        self.db.delete_conversation(conversation_id)
        self.brain.contexts.discard(conversation_id)
        return {
            "deleted": conversation_id,
            "conversations": self.conversations(),
            "trash": self.trash(),
        }

    # -- trash and backups -------------------------------------------------
    def trash(self) -> list[dict[str, Any]]:
        return [
            {
                **_conversation(conversation),
                "deleted_at": conversation.deleted_at,
            }
            for conversation in self.db.trash_conversations()
        ]

    def restore_conversation(self, conversation_id: str) -> dict[str, Any]:
        if not self.db.restore_conversation(conversation_id):
            raise ApiError(404, "That conversation is not in the trash.")
        self.brain.contexts.discard(conversation_id)
        return {
            "conversation": _conversation(self.db.get_conversation(conversation_id)),
            "conversations": self.conversations(),
            "trash": self.trash(),
        }

    def purge_conversation(self, conversation_id: str) -> dict[str, Any]:
        if not self.db.purge_conversation(conversation_id):
            raise ApiError(404, "That conversation is not in the trash.")
        return {"purged": conversation_id, "trash": self.trash()}

    def empty_trash(self) -> dict[str, Any]:
        return {"removed": self.db.empty_trash(), "trash": []}

    def export_archive(self) -> dict[str, Any]:
        """A complete JSON backup, assembled from the live database."""

        return export_archive(self.db)

    def import_archive(self, payload: Any) -> dict[str, Any]:
        from core.archive import ArchiveError

        archive = payload.get("archive") if isinstance(payload, dict) else None
        try:
            counts = import_archive(self.db, archive if archive is not None else payload)
        except ArchiveError as error:
            raise ApiError(400, str(error)) from error
        return {"imported": counts, "conversations": self.conversations()}

    def export_conversation(self, conversation_id: str) -> dict[str, Any]:
        """A Markdown transcript, assembled locally from stored turns."""

        conversation = self.db.get_conversation(conversation_id)
        if conversation is None:
            raise ApiError(404, "That conversation no longer exists.")
        filename, markdown = conversation_markdown(self.db, conversation)
        return {
            "filename": filename,
            "markdown": markdown,
            "messages": len(self.db.messages_for(conversation_id)),
        }

    # -- chat --------------------------------------------------------------
    def chat(self, conversation_id: str, message: str) -> dict[str, Any]:
        clean = str(message or "").strip()
        if not clean:
            raise ApiError(400, "The message is empty.")
        if self.db.get_conversation(conversation_id) is None:
            raise ApiError(404, "That conversation no longer exists.")
        # One turn at a time keeps the conversation context from interleaving when
        # two tabs are open on the same conversation.
        with self._lock_for(conversation_id):
            reply = self.brain.respond(clean, conversation_id, source="web")
        return {
            "reply": reply_payload(reply),
            "conversation": _conversation(self.db.get_conversation(conversation_id)),
            "messages": [_message(item) for item in self.db.messages_for(conversation_id)],
        }

    def _lock_for(self, conversation_id: str) -> threading.Lock:
        """The lock guarding one conversation's turns."""

        with self._chat_locks_guard:
            lock = self._chat_locks.get(conversation_id)
            if lock is None:
                lock = threading.Lock()
                self._chat_locks[conversation_id] = lock
            return lock

    def speak(self, text: str) -> dict[str, Any]:
        if self.voice is None:
            raise ApiError(503, "Voice is disabled in this process.")
        clean = str(text or "").strip()
        if not clean:
            raise ApiError(400, "There is nothing to read aloud.")
        if not self.voice.capabilities().tts:
            raise ApiError(503, "Text-to-speech needs the optional pyttsx3 package.")
        rate = self.db.get_int("tts_rate", 175)
        threading.Thread(
            target=self.voice.tts.speak,
            args=(clean,),
            kwargs={"rate": rate},
            name="r-agi-web-tts",
            daemon=True,
        ).start()
        return {"speaking": True}

    def stop_speaking(self) -> dict[str, Any]:
        if self.voice is not None:
            self.voice.tts.stop()
        return {"speaking": False}

    # -- documents ---------------------------------------------------------
    def documents(self) -> list[dict[str, Any]]:
        return _document_summaries(self.db)

    def import_document(self, name: str, data: bytes) -> dict[str, Any]:
        safe_name = Path(str(name or "")).name
        if not safe_name:
            raise ApiError(400, "The upload has no file name.")
        suffix = Path(safe_name).suffix.lower()
        if suffix not in UPLOAD_SUFFIXES:
            raise ApiError(400, f"{suffix or 'That file type'} is not readable. Text, Markdown, CSV, JSON, "
            "LOG, RST, HTML, DOCX and PDF work.")
        if not data:
            raise ApiError(400, "The uploaded file is empty.")
        if len(data) > MAX_UPLOAD_BYTES:
            raise ApiError(413, f"The file is larger than {MAX_UPLOAD_BYTES // 1_048_576} MB.")
        target = self.uploads / safe_name
        counter = 2
        while target.exists():
            target = self.uploads / f"{Path(safe_name).stem}-{counter}{suffix}"
            counter += 1
        target.write_bytes(data)
        try:
            loaded = self.reader.load(target)
        except DocumentError as exc:
            target.unlink(missing_ok=True)
            raise ApiError(400, str(exc)) from exc
        record = self.db.save_document(
            loaded.name,
            loaded.path,
            loaded.kind,
            loaded.text,
            pages=loaded.pages,
            words=loaded.words,
        )
        return {"document": _document(record), "documents": self.documents()}

    def delete_document(self, document_id: int) -> dict[str, Any]:
        record = self.db.get_document(document_id)
        if record is None:
            raise ApiError(404, "That document is already gone.")
        self.db.delete_document(document_id)
        # Only remove the file when the bridge itself wrote it; a document imported
        # from a path the user chose stays on disk.
        path = Path(record.path)
        if path.parent.resolve() == self.uploads.resolve():
            path.unlink(missing_ok=True)
        return {"documents": self.documents()}

    def activate_document(self, conversation_id: str, document_id: int) -> dict[str, Any]:
        record = self.db.get_document(document_id)
        if record is None:
            raise ApiError(404, "That document is gone.")
        if self.db.get_conversation(conversation_id) is None:
            raise ApiError(404, "That conversation no longer exists.")
        self.brain.set_active_document(conversation_id, document_id, record.name)
        return {"active_document": _document(record), "conversation_id": conversation_id}

    def _document_record(self, document_id: int) -> Any:
        record = self.db.get_document(document_id)
        if record is None:
            raise ApiError(404, "That document is gone.")
        return record

    def search_document(self, document_id: int, query: str) -> dict[str, Any]:
        record = self._document_record(document_id)
        clean = str(query or "").strip()
        if not clean:
            raise ApiError(400, "Type something to search for.")
        matches = self.reader.search(record.text, clean, limit=30)
        return {
            "query": clean,
            "matches": [
                {"line": match.line, "position": match.position, "snippet": match.snippet}
                for match in matches
            ],
        }

    def summarize_document(self, document_id: int, sentences: int = 5) -> dict[str, Any]:
        record = self._document_record(document_id)
        count = max(1, min(12, int(sentences or 5)))
        return {"summary": self.reader.summarize(record.text, sentences=count)}

    def document_text(self, document_id: int, page: int = 1) -> dict[str, Any]:
        record = self._document_record(document_id)
        chunk, current, total = page_text(record.text, page)
        return {
            "id": record.id,
            "name": record.name,
            "text": chunk,
            "pages": record.pages,
            "page": current,
            "text_pages": total,
            "characters": len(record.text),
            "truncated": total > 1,
        }

    def rename_document(self, document_id: int, name: str) -> dict[str, Any]:
        record = self._document_record(document_id)
        clean = " ".join(str(name or "").split())
        if not clean:
            raise ApiError(400, "A document needs a name.")
        if len(clean) > 160:
            raise ApiError(400, "Keep a document name under 160 characters.")
        self.db.rename_document(document_id, clean)
        updated = self.db.get_document(document_id) or record
        return {"document": _document(updated), "documents": self.documents()}

    # -- knowledge ---------------------------------------------------------
    def knowledge_summary(self) -> dict[str, Any]:
        entries = self.brain.knowledge.entries
        by_verification: dict[str, int] = {}
        for entry in entries:
            by_verification[entry.verification] = by_verification.get(entry.verification, 0) + 1
        graph = self.brain.services.graph
        return {
            "entries": len(entries),
            "edges": graph.count(),
            "edge_relations": graph.count_by_relation(),
            "by_verification": by_verification,
            "topics": [
                {
                    "key": entry.key,
                    "title": entry.title,
                    "verification": entry.verification,
                    "source": entry.source,
                    "tags": list(entry.tags),
                }
                for entry in sorted(entries, key=lambda item: item.title.lower())
            ],
        }

    def knowledge_topic(self, key: str) -> dict[str, Any]:
        entry = next((item for item in self.brain.knowledge.entries if item.key == key), None)
        if entry is None:
            raise ApiError(404, "No topic has that key.")
        graph = self.brain.services.graph
        related = [
            {"key": link.key, "relation": link.relation, "note": link.note, "inverse": link.inverse}
            for link in graph.links(key)
        ]
        override = self.db.get_override(key)
        return {
            "key": entry.key,
            "title": entry.title,
            "body": entry.body,
            "keywords": list(entry.keywords),
            "aliases": list(entry.aliases),
            "synonyms": list(entry.synonyms),
            "tags": list(entry.tags),
            "source": entry.source,
            "updated": entry.updated,
            "verification": entry.verification,
            "provenance": entry.provenance(),
            "related": related,
            "override": {
                "title": override.title,
                "body": override.body,
                "source": override.source,
                "created_at": override.created_at,
                "active": override.active,
            }
            if override is not None
            else None,
        }

    def knowledge_packs(self) -> dict[str, Any]:
        return {
            "packs": [
                {
                    "path": record.path,
                    "name": record.name,
                    "sha256": record.sha256,
                    "entry_count": record.entry_count,
                    "imported_at": record.imported_at,
                    "enabled": record.enabled,
                }
                for record in self.db.list_pack_files()
            ],
            "problems": list(self.brain.knowledge.pack_problems),
        }

    def import_pack_bytes(self, name: str, data: bytes) -> dict[str, Any]:
        safe_name = Path(str(name or "")).name
        if not safe_name.lower().endswith(".json"):
            raise ApiError(400, "A knowledge pack is a JSON file.")
        if not data:
            raise ApiError(400, "The pack file is empty.")
        if len(data) > MAX_UPLOAD_BYTES:
            raise ApiError(413, "That pack is too large.")
        staging = self.uploads / f"pack-{safe_name}"
        staging.write_bytes(data)
        try:
            target, entries = import_pack(staging, config.KNOWLEDGE_PACK_DIR)
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        finally:
            staging.unlink(missing_ok=True)
        self.db.record_pack_file(str(target), target.name, pack_digest(target), len(entries))
        self.brain.reload_knowledge()
        return {"imported": target.name, "entries": len(entries), **self.knowledge_packs()}

    def set_pack_enabled(self, path: str, enabled: bool) -> dict[str, Any]:
        if not self.db.set_pack_enabled(str(path), bool(enabled)):
            raise ApiError(404, "That pack is not recorded.")
        self.brain.reload_knowledge()
        return self.knowledge_packs()

    def delete_pack(self, path: str) -> dict[str, Any]:
        record = next((item for item in self.db.list_pack_files() if item.path == str(path)), None)
        if record is None:
            raise ApiError(404, "That pack is not recorded.")
        self.db.delete_pack_file(str(path))
        Path(record.path).unlink(missing_ok=True)
        self.brain.reload_knowledge()
        return self.knowledge_packs()

    def save_override(self, entry_key: str, title: str, body: str, source: str = "user") -> dict[str, Any]:
        entry = next((item for item in self.brain.knowledge.entries if item.key == entry_key), None)
        if entry is None:
            raise ApiError(404, "Overrides replace an existing topic; that key does not exist.")
        clean_body = str(body or "").strip()
        if not clean_body:
            raise ApiError(400, "An override needs a body.")
        existing = self.db.get_override(entry_key)
        self.db.save_override(
            entry_key,
            str(title or "").strip() or entry.title,
            clean_body,
            source=str(source or "user"),
            curated_title=existing.curated_title if existing is not None else entry.title,
            curated_body=existing.curated_body if existing is not None else entry.body,
        )
        self.brain.reload_knowledge()
        return self.knowledge_topic(entry_key)

    def delete_override(self, entry_key: str) -> dict[str, Any]:
        self.db.delete_override(entry_key)
        self.brain.reload_knowledge()
        return {"deleted": entry_key}

    # -- code intelligence -------------------------------------------------
    def analyze_code(self) -> dict[str, Any]:
        report = self.brain.services.analyst.analyze(self.project_root)
        self._report = report
        return {
            "counts": report.counts(),
            "modules": [
                {
                    "path": module.relative,
                    "package": module.package,
                    "is_test": module.is_test,
                    "classes": list(module.classes),
                    "functions": list(module.functions),
                    "definitions": module.definition_count,
                }
                for module in report.modules
            ],
            "findings": [
                {
                    "kind": finding.kind,
                    "certainty": finding.certainty,
                    "detail": finding.detail,
                    "modules": list(finding.modules),
                    "symbols": list(finding.symbols),
                }
                for finding in report.findings
            ],
            "cycles": [list(cycle) for cycle in report.cycles],
            "analyzed_at": _now(),
        }

    def code_impact(self, module: str) -> dict[str, Any]:
        try:
            impact = self.brain.services.analyst.impact(module)
        except ValueError as exc:
            raise ApiError(409, str(exc)) from exc
        return {
            "module": impact.module,
            "importers": list(impact.importers),
            "transitive_importers": list(impact.transitive_importers),
            "callers": list(impact.callers),
        }

    def code_proposals(self, module: str | None = None) -> dict[str, Any]:
        try:
            proposals = self.brain.services.analyst.proposals(module, limit=5)
        except ValueError as exc:
            raise ApiError(409, str(exc)) from exc
        return {"proposals": list(proposals)}

    def save_code_report(self) -> dict[str, Any]:
        if self._report is None:
            raise ApiError(409, "Run the analysis before saving a report.")
        markdown, structured = self.brain.services.analyst.save(self._report)
        return {"markdown": str(markdown), "json": str(structured)}

    # -- diagnostics -------------------------------------------------------
    def diagnostics(self) -> dict[str, Any]:
        snapshot = self.brain.diagnostics.snapshot(self.db.stats())
        payload = asdict(snapshot)
        payload["uptime_seconds"] = config.uptime_seconds()
        payload["uptime"] = config.format_duration(config.uptime_seconds())
        return payload

    # -- settings and data -------------------------------------------------
    def settings(self) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for key, default in _SETTINGS_DEFAULTS.items():
            if isinstance(default, bool):
                values[key] = self.db.get_bool(key, default)
            elif isinstance(default, int):
                values[key] = self.db.get_int(key, default)
            elif isinstance(default, float):
                values[key] = self.db.get_float(key, default)
            else:
                values[key] = self.db.get_preference(key, default)
        return values

    def settings_schema(self) -> dict[str, Any]:
        """The controls a client may render, from the same registry as the values."""

        return {"settings": settings_registry.schema()}

    def update_settings(self, changes: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(changes, dict) or not changes:
            raise ApiError(400, "No settings were sent.")
        unknown = sorted(set(changes) - EDITABLE_SETTINGS)
        if unknown:
            raise ApiError(400, f"Unknown setting: {', '.join(unknown)}")
        for key, raw in changes.items():
            default = _SETTINGS_DEFAULTS[key]
            if isinstance(default, bool):
                value: Any = bool(raw)
            elif isinstance(default, int):
                try:
                    value = int(raw)
                except (TypeError, ValueError) as exc:
                    raise ApiError(400, f"{key} must be a whole number.") from exc
            elif isinstance(default, float):
                try:
                    value = float(raw)
                except (TypeError, ValueError) as exc:
                    raise ApiError(400, f"{key} must be a number.") from exc
            else:
                value = str(raw)
            if key == "theme" and value not in tokens.PALETTES:
                raise ApiError(400, "Unknown theme.")
            if key == "font_scale":
                value = min(1.35, max(0.85, float(value)))
            self.db.set_preference(key, value)
        if "theme" in changes:
            self.brain.set_theme(str(changes["theme"]))
        if "sarcasm_level" in changes:
            self.brain.set_sarcasm_level(int(changes["sarcasm_level"]))
        if "document_citations" in changes:
            self.brain.set_document_citations(bool(changes["document_citations"]))
        self._apply_feature_changes(changes)
        return {"settings": self.settings()}

    def _apply_feature_changes(self, changes: dict[str, Any]) -> None:
        """Apply changed flag preferences to the running engines, at once.

        ``Brain.apply_feature_flags`` is the same call the desktop settings page
        makes, so the two clients switch behaviour through one path. No restart
        is needed: the flags are read per turn and the affected engines are
        updated in place.
        """

        prefix = config.FEATURE_PREFERENCE_PREFIX
        flags = {
            key[len(prefix) :]: bool(value)
            for key, value in changes.items()
            if key.startswith(prefix) and key[len(prefix) :] in config.FEATURES
        }
        self.brain.apply_feature_flags(flags)

    def data_action(self, action: str) -> dict[str, Any]:
        name = str(action or "")
        if name == "clear-conversations":
            removed = self.db.clear_conversations()
            return {"removed": removed, "conversations": self.conversations()}
        if name == "clear-memory":
            removed = self.db.clear_memories()
            return {"removed": removed}
        if name == "reset-settings":
            for key, default in _SETTINGS_DEFAULTS.items():
                self.db.set_preference(key, default)
            self.brain.set_theme(str(self.db.get_preference("theme", "dark")))
            self._apply_feature_changes(dict(_SETTINGS_DEFAULTS))
            return {"settings": self.settings()}
        raise ApiError(400, f"Unknown data action: {name or '(empty)'}")

    def answer_gaps(self) -> dict[str, Any]:
        """Refused questions, most frequent first. Local data only."""

        gaps = self.brain.services.gaps
        return {
            "gaps": [
                {
                    "question": group.question,
                    "count": group.count,
                    "nearest": group.nearest,
                    "last_seen": group.last_seen,
                }
                for group in gaps.groups()
            ],
            "total": gaps.total(),
        }

    def clear_answer_gaps(self) -> dict[str, Any]:
        removed = self.brain.services.gaps.clear()
        return {"removed": removed, "gaps": [], "total": 0}

    def memories(self) -> list[dict[str, Any]]:
        return [
            {
                "id": fact.id,
                "fact": fact.fact,
                "category": fact.category,
                "source": fact.source,
                "created_at": fact.created_at,
                "updated_at": fact.updated_at,
            }
            for fact in self.db.list_memories()
        ]

    def delete_memory(self, memory_id: int) -> dict[str, Any]:
        if not self.db.delete_memory(memory_id):
            raise ApiError(404, "That memory is already gone.")
        return {"memories": self.memories()}

    # -- static files ------------------------------------------------------
    def plot_path(self, name: str) -> Path:
        safe = Path(str(name or "")).name
        candidate = (config.PLOT_DIR / safe).resolve()
        plots = config.PLOT_DIR.resolve()
        if not candidate.is_relative_to(plots) or not candidate.is_file():
            raise ApiError(404, "No such plot.")
        return candidate


__all__ = ["ApiError", "Core", "MAX_UPLOAD_BYTES", "reply_payload"]


def decode_upload(payload: dict[str, Any]) -> tuple[str, bytes]:
    """Read the ``{name, data}`` shape the web client posts for an upload."""

    name = str(payload.get("name") or "")
    encoded = payload.get("data")
    if not isinstance(encoded, str) or not encoded:
        raise ApiError(400, "The upload carries no data.")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, base64.binascii.Error) as exc:
        raise ApiError(400, "The upload is not valid base64.") from exc
    return name, data
