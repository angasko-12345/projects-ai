"""Persist the parts of a conversation that make the next turn coherent (U4).

The live :class:`core.context.ConversationContext` is process-local: closing the
application loses \"any more?\", a pending clarification and the last topic. This
module writes a **bounded** snapshot of that state to SQLite after a turn and
restores it when the conversation is opened again.

Three rules keep it honest:

* **Bounded.** Recent turns are capped, seen topics are capped, every string is
  truncated. A snapshot is a few kilobytes, not a transcript.
* **Redacted.** If any snapshotted text looks like a credential or a card number
  the snapshot is refused whole rather than written with a hole in it. The check
  is the same one memory already uses, so there is one definition of sensitive.
* **Versioned.** A snapshot written by a future build is discarded instead of
  being interpreted against an older schema.

What is *not* snapshotted: the semantic dialogue subjects (live objects with no
stable serialisation). A restart therefore restores follow-up context but not a
pronoun chain built across the restart; that limitation is documented rather
than papered over.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

from core.context import ConversationContext
from core.memory import is_sensitive_text
from database.database import Database

__all__ = [
    "CONTEXT_STATE_VERSION",
    "ContextSnapshotStore",
    "MAX_SNAPSHOT_TURNS",
    "MAX_SNAPSHOT_TOPICS",
    "snapshot",
]

logger = logging.getLogger(__name__)

#: Bumped when the snapshot shape changes. Older payloads are still readable if
#: every key is optional; a *newer* payload is refused.
CONTEXT_STATE_VERSION = 1

MAX_SNAPSHOT_TURNS = 8
MAX_SNAPSHOT_TOPICS = 40
MAX_SNAPSHOT_TEXT = 400


def _clip(text: str, limit: int = MAX_SNAPSHOT_TEXT) -> str:
    clean = " ".join((text or "").split())
    return clean if len(clean) <= limit else clean[: limit - 1] + "\u2026"


def snapshot(context: ConversationContext) -> dict[str, Any]:
    """The persistable part of one conversation's state."""

    turns = list(context.turns)[-MAX_SNAPSHOT_TURNS:]
    return {
        "version": CONTEXT_STATE_VERSION,
        "turns": [
            {"role": turn.role, "text": _clip(turn.text), "intent": turn.intent}
            for turn in turns
        ],
        "last_intent": context.last_intent,
        "last_topic": context.last_topic,
        "last_topic_source": context.last_topic_source,
        "last_question": _clip(context.last_question or ""),
        "pending_question": _clip(context.pending_question or ""),
        "pending_choices": dict(list(context.pending_choices.items())[:6]),
        "active_document_id": context.active_document_id,
        "active_document_name": context.active_document_name,
        "seen_topics": sorted(context.seen_topics)[:MAX_SNAPSHOT_TOPICS],
        "user_name": context.user_name,
        "riddle_id": context.riddle_id,
        "riddle_question": _clip(context.riddle_question or ""),
        "riddle_attempts": context.riddle_attempts,
    }


def _payload_is_sensitive(payload: dict[str, Any]) -> str | None:
    for text in (
        payload.get("last_question", ""),
        payload.get("pending_question", ""),
        payload.get("riddle_question", ""),
        *[turn.get("text", "") for turn in payload.get("turns", [])],
    ):
        reason = is_sensitive_text(text)
        if reason:
            return reason
    return None


def restore(context: ConversationContext, payload: dict[str, Any]) -> bool:
    """Apply a snapshot to ``context``. Returns False when it was unusable."""

    version = payload.get("version")
    if not isinstance(version, int) or version > CONTEXT_STATE_VERSION:
        logger.info("Discarded a context snapshot written by a newer build")
        return False
    if _payload_is_sensitive(payload):
        logger.info("Discarded a context snapshot containing sensitive text")
        return False

    from collections import deque

    from core.context import Turn

    turns = deque(maxlen=24)
    for item in payload.get("turns", []):
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if not isinstance(text, str) or not text:
            continue
        turns.append(
            Turn(
                role=str(item.get("role", "user")),
                text=text,
                intent=str(item.get("intent", "unknown")),
            )
        )
    context.turns = turns
    context.last_intent = str(payload.get("last_intent") or "unknown")
    context.last_topic = payload.get("last_topic") or None
    context.last_topic_source = str(payload.get("last_topic_source") or "")
    context.last_question = payload.get("last_question") or None
    context.pending_question = payload.get("pending_question") or None
    choices = payload.get("pending_choices")
    context.pending_choices = (
        {str(k): str(v) for k, v in choices.items()} if isinstance(choices, dict) else {}
    )
    context.active_document_id = payload.get("active_document_id")
    context.active_document_name = payload.get("active_document_name")
    topics = payload.get("seen_topics")
    if isinstance(topics, list):
        context.seen_topics = {str(item) for item in topics}
    context.user_name = payload.get("user_name") or None
    context.riddle_id = payload.get("riddle_id")
    context.riddle_question = payload.get("riddle_question") or None
    context.riddle_attempts = int(payload.get("riddle_attempts") or 0)
    return True


@dataclass(slots=True)
class ContextSnapshotStore:
    """Save and load context snapshots, with the feature flag respected."""

    database: Database
    enabled: bool = True

    def save(self, context: ConversationContext) -> bool:
        if not self.enabled:
            return False
        payload = snapshot(context)
        reason = _payload_is_sensitive(payload)
        if reason:
            # Never write a redacted snapshot: a half-context is worse than none.
            logger.info("Skipped a context snapshot that looked like %s", reason)
            return False
        try:
            self.database.save_context_state(
                context.conversation_id,
                json.dumps(payload, ensure_ascii=False, sort_keys=True),
                version=CONTEXT_STATE_VERSION,
            )
        except Exception:  # noqa: BLE001 - continuity is a convenience, not a duty
            logger.exception("Could not persist conversation context")
            return False
        return True

    def load(self, context: ConversationContext) -> bool:
        if not self.enabled:
            return False
        stored = self.database.load_context_state(context.conversation_id)
        if stored is None:
            return False
        raw, version = stored
        try:
            payload = json.loads(raw)
        except ValueError:
            logger.info("Discarded an unreadable context snapshot")
            return False
        if not isinstance(payload, dict):
            return False
        payload.setdefault("version", version)
        return restore(context, payload)

    def forget(self, conversation_id: str) -> bool:
        return self.database.delete_context_state(conversation_id)
