"""The R-AGI brain: turn orchestration, persistence and configuration.

This module contains no Qt and no network code, which keeps it testable from
plain Python and safe to run on a worker thread. The interface calls
:meth:`Brain.respond` and renders the returned :class:`AssistantReply`.

What one turn does:

1. Persist the user message and classify its intent.
2. Hand the turn to :class:`core.router.Router`, which applies the documented
   precedence table (pending clarification, riddle, facts, semantics, commands,
   then one route per intent, then the fallback).
3. Persist the reply, update the conversation context, let the semantic
   pipeline observe the turn, and attach diagnostic stage timings.

Since P1 this module owns no dispatch logic and no engine construction: the
engines live in :class:`core.services.Services` and the routing in
:class:`core.router.Router`. ``Brain`` is the owner they share, and it exposes
the engines as read/write properties so existing call sites keep working.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

from core.answer import AssistantReply, SourceRef, TraceStep
from core.context import ContextStore
from core.errors import UNEXPECTED_FAILURE_TEXT, failure_reply
from core.intent import IntentClassifier
from core.pipeline import TurnTimer
from core.router import Router, Turn
from core.services import Services
from database.database import Database

logger = logging.getLogger(__name__)

MAX_INPUT_CHARS = 4000


def _engine(name: str) -> property:
    """A brain attribute that reads and writes ``Services.<name>``.

    P0-era call sites do ``brain.knowledge`` and one test replaces it with a
    small corpus; both keep working, and the router (which reads ``services`` at
    call time) sees the replacement.
    """

    def get(self: Brain) -> Any:
        return getattr(self.services, name)

    def set(self: Brain, value: Any) -> None:
        setattr(self.services, name, value)

    return property(get, set, doc=f"Alias for `Services.{name}`.")


class Brain:
    """Rule-based assistant orchestrator."""

    knowledge = _engine("knowledge")
    facts = _engine("facts")
    math = _engine("math")
    memory = _engine("memory")
    documents = _engine("documents")
    diagnostics = _engine("diagnostics")
    personality = _engine("personality")
    conversation = _engine("conversation")
    responses = _engine("responses")
    semantics = _engine("semantics")
    commands = _engine("commands")
    plot_dir = _engine("plot_dir")
    theme = _engine("theme")
    document_citations = _engine("document_citations")

    def __init__(
        self,
        database: Database,
        *,
        plot_dir: Path | None = None,
    ) -> None:
        self.db = database
        self.services = Services.build(database, plot_dir=plot_dir)
        self.intents = IntentClassifier()
        self.contexts = ContextStore()
        self._local = threading.local()
        # Services resolved the flags when it built the engines, so the brain and
        # the engines can never disagree about which one is on.
        self.features = dict(self.services.flags)
        if not self.features.get("router", True):
            logger.warning(
                "feature 'router' is disabled in preferences, but this build has no "
                "legacy dispatch chain; routing stays on. Revert to the pre-P1 commit "
                "to roll dispatch back."
            )
        self.router = Router(self.services, self)
        #: Conversations whose persisted snapshot has already been restored. A
        #: process restart starts empty, which is exactly when continuity is wanted.
        self._restored: set[str] = set()
        logger.info(
            "Brain ready: %d knowledge entries, %d commands, %d routes",
            self.services.knowledge.count(),
            len(self.services.commands.specs()),
            len(self.router.routes),
        )

    # -- configuration ----------------------------------------------------
    def set_sarcasm_level(self, level: int) -> None:
        self.personality.level = level
        self.db.set_preference("sarcasm_level", self.personality.level)

    def set_theme(self, mode: str) -> None:
        self.services.theme = "light" if str(mode).lower() == "light" else "dark"

    def set_document_citations(self, enabled: bool) -> None:
        """Enable or disable cross-document Q&A with citations."""

        self.services.document_citations = bool(enabled)
        self.db.set_preference("document_citations", self.services.document_citations)

    def set_active_document(
        self,
        conversation_id: str,
        document_id: int | None,
        name: str | None = None,
    ) -> None:
        self.contexts.set_active_document(conversation_id, document_id, name)

    # -- main entry point -------------------------------------------------
    def respond(
        self,
        text: str,
        conversation_id: str,
        *,
        source: str = "chat",
    ) -> AssistantReply:
        """Process one user turn and persist the exchange."""

        clean = (text or "").strip()
        if not clean:
            return AssistantReply("Say something and I'll have a go at answering it.")
        if len(clean) > MAX_INPUT_CHARS:
            clean = clean[:MAX_INPUT_CHARS]

        timer = TurnTimer()
        self._local.conversation_id = conversation_id
        context = self.contexts.get(conversation_id)
        if conversation_id not in self._restored:
            # First turn in this process for this conversation: bring back the
            # pending clarification, last topic and recent turns it had before.
            self._restored.add(conversation_id)
            self.services.snapshots.load(context)

        self._store_message(conversation_id, "user", clean)
        match = self.intents.classify(clean)
        timer.mark("classify")
        context.record_user(clean, match.intent.value)
        self._ensure_title(conversation_id, clean)

        turn = Turn(text=clean, match=match, context=context)
        reply = self._safe_dispatch(turn, timer)

        if reply.persist and reply.text.strip():
            self._store_message(
                conversation_id,
                "assistant",
                reply.text,
                kind=reply.kind,
                meta={
                    "image_path": reply.image_path,
                    "action": reply.action,
                    "intent": match.intent.value,
                    "source": source,
                },
            )
        timer.mark("persist")
        context.record_assistant(reply.text, match.intent.value, reply.kind)
        # Track subjects for turns answered by the classic dispatch path so that
        # follow-ups such as "what about its economy?" have something to bind to.
        self.semantics.observe(clean, reply, context)
        # Continuity is written after the reply so a crash mid-turn cannot persist
        # a context that never produced an answer.
        self.services.snapshots.save(context)
        # Diagnostic only: no behaviour reads these numbers.
        reply.meta["timings"] = timer.timings()
        return reply

    def reload_knowledge(self) -> None:
        """Rebuild the engines after a knowledge change.

        Importing a pack, disabling one, applying an override or removing one all
        change the library state the engines were built from. Rebuilding through
        :meth:`Services.build` is the only path that keeps *every* consumer in
        step (the retriever, the relationship engine and the semantic pipeline),
        so no page can answer from a stale library.
        """

        plot_dir = self.services.plot_dir
        self.services = Services.build(self.db, plot_dir=plot_dir)
        self.router = Router(self.services, self)
        logger.info("Knowledge reloaded: %d entries", self.knowledge.count())

    def _store_message(
        self,
        conversation_id: str,
        role: str,
        text: str,
        *,
        kind: str = "text",
        meta: dict[str, Any] | None = None,
    ) -> bool:
        """Persist one message, tolerating a conversation deleted mid-turn.

        A background worker can outlive the conversation it belongs to: the user
        may delete it while SymPy or a PDF import is still running. The foreign
        key then rejects the insert, which must not escape as a crash.
        """

        try:
            self.db.add_message(conversation_id, role, text, kind=kind, meta=meta or {})
            return True
        except sqlite3.DatabaseError:
            logger.info(
                "Conversation %s no longer exists; dropped one %s message",
                conversation_id,
                role,
            )
            return False

    def _safe_dispatch(self, turn: Turn, timer: TurnTimer) -> AssistantReply:
        """Route the turn, turning every failure into a reply instead of a crash."""

        try:
            return self.router.dispatch(turn, timer)
        except Exception as exc:  # noqa: BLE001 - the UI must never see a crash
            known = failure_reply(exc)
            if known is not None:
                logger.info("Engine rejected %r: %s", turn.text, exc)
                return known
            logger.exception("Unhandled failure while responding to %r", turn.text)
            return AssistantReply(UNEXPECTED_FAILURE_TEXT, kind="error")

    # -- helpers ----------------------------------------------------------
    def current_conversation(self) -> str | None:
        return getattr(self._local, "conversation_id", None)

    def _current_conversation(self) -> str | None:
        return self.current_conversation()

    def _ensure_title(self, conversation_id: str, first_message: str) -> None:
        conversation = self.db.get_conversation(conversation_id)
        if conversation is None:
            return
        if conversation.title not in {"New conversation", "Untitled conversation", ""}:
            return
        title = _make_title(first_message)
        if title:
            self.db.rename_conversation(conversation_id, title)


def _make_title(text: str) -> str:
    clean = text.strip()
    if clean.startswith("/"):
        clean = clean[1:] + " command"
    clean = re.sub(r"```.*?```", " ", clean, flags=re.DOTALL)
    clean = re.sub(r"[*_`#>]+", "", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    if not clean:
        return "New conversation"
    words = clean.split()
    title = " ".join(words[:8])
    if len(title) > 56:
        title = title[:55].rstrip() + "…"
    return title[:1].upper() + title[1:]


__all__ = ["Brain", "AssistantReply", "SourceRef", "TraceStep"]
