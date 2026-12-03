"""Conversation context tracking.

The rule engine is stateless; this module supplies the thread-safe per
conversation state that makes follow-ups such as "another one" or "explain
that" coherent.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class Turn:
    """A single observed exchange."""

    role: str
    text: str
    intent: str
    at: float = field(default_factory=time.time)


@dataclass
class ConversationContext:
    """Mutable state for one conversation."""

    conversation_id: str
    turns: deque[Turn] = field(default_factory=lambda: deque(maxlen=24))
    last_intent: str = "unknown"
    last_assistant_intent: str = "unknown"
    last_reply_kind: str = "text"
    last_topic: str | None = None
    last_topic_source: str = ""
    last_question: str | None = None
    last_reply: str | None = None
    last_math_expression: str | None = None
    last_math_kind: str | None = None
    last_plot_expression: str | None = None
    joke_ids: set[int] = field(default_factory=set)
    last_joke_id: int | None = None
    riddle_answer: str | None = None
    riddle_question: str | None = None
    riddle_id: int | None = None
    riddle_attempts: int = 0
    user_name: str | None = None
    pending_follow_up: str | None = None
    pending_question: str | None = None
    pending_choices: dict[str, str] = field(default_factory=dict)
    active_document_id: int | None = None
    active_document_name: str | None = None
    noted_facts: list[str] = field(default_factory=list)
    seen_topics: set[str] = field(default_factory=set)
    last_command: str | None = None
    # Semantic dialogue state (subjects, goals, corrections). Typed as Any to
    # keep core.context free of imports from core.semantics.
    dialogue: Any = None

    def record_user(self, text: str, intent: str) -> None:
        self.turns.append(Turn("user", text, intent))
        self.last_intent = intent
        self.last_question = text
        self.pending_follow_up = None

    def record_assistant(self, text: str, intent: str, kind: str = "text") -> None:
        self.turns.append(Turn("assistant", text, intent))
        self.last_reply = text
        self.last_assistant_intent = intent
        self.last_reply_kind = kind

    def recent_user_texts(self, limit: int = 4) -> list[str]:
        items = [turn.text for turn in self.turns if turn.role == "user"]
        return items[-limit:]

    def clear(self) -> None:
        self.turns.clear()
        self.last_intent = "unknown"
        self.last_assistant_intent = "unknown"
        self.last_reply_kind = "text"
        self.last_topic = None
        self.last_topic_source = ""
        self.last_question = None
        self.last_reply = None
        self.last_math_expression = None
        self.last_math_kind = None
        self.last_plot_expression = None
        self.riddle_answer = None
        self.riddle_question = None
        self.riddle_id = None
        self.riddle_attempts = 0
        self.pending_follow_up = None
        self.pending_question = None
        self.pending_choices.clear()
        self.noted_facts.clear()
        self.seen_topics.clear()
        self.dialogue = None


class ContextStore:
    """Process-wide registry of conversation contexts."""

    def __init__(self) -> None:
        self._contexts: dict[str, ConversationContext] = {}
        self._lock = threading.RLock()

    def get(self, conversation_id: str) -> ConversationContext:
        with self._lock:
            context = self._contexts.get(conversation_id)
            if context is None:
                context = ConversationContext(conversation_id)
                self._contexts[conversation_id] = context
            return context

    def peek(self, conversation_id: str) -> ConversationContext | None:
        with self._lock:
            return self._contexts.get(conversation_id)

    def discard(self, conversation_id: str) -> None:
        with self._lock:
            self._contexts.pop(conversation_id, None)

    def clear(self) -> None:
        with self._lock:
            self._contexts.clear()

    def active_riddle(self, conversation_id: str) -> tuple[str | None, str | None]:
        with self._lock:
            context = self._contexts.get(conversation_id)
            if context is None:
                return None, None
            return context.riddle_question, context.riddle_answer

    def set_active_document(
        self,
        conversation_id: str,
        document_id: int | None,
        name: str | None = None,
    ) -> None:
        context = self.get(conversation_id)
        context.active_document_id = document_id
        context.active_document_name = name

    def note(self, conversation_id: str, key: str, value: Any) -> None:
        context = self.get(conversation_id)
        setattr(context, key, value)


__all__ = ["Turn", "ConversationContext", "ContextStore"]
