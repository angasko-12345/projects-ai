"""Persistent memory with an explicit privacy guardrail.

Only facts the user explicitly asks R-AGI to remember are stored. Anything that
looks like a credential or a financial identifier is refused and never written.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from database.database import Database, MemoryFact

logger = logging.getLogger(__name__)

MAX_FACT_LENGTH = 500

# Words too generic to identify a single memory. Forgetting is a LIKE match, so
# "forget it" would otherwise delete "metric unITs" and "my favourite edITor".
AMBIGUOUS_FORGET_TERMS = frozenset(
    {
        "it",
        "this",
        "that",
        "these",
        "those",
        "them",
        "they",
        "one",
        "ones",
        "a",
        "an",
        "the",
        "all",
        "any",
        "everything",
        "anything",
        "something",
        "nothing",
        "stuff",
        "thing",
        "things",
        "fact",
        "facts",
        "memory",
        "memories",
        "info",
        "information",
        "data",
    }
)
MIN_FORGET_CHARS = 3

_SENSITIVE_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"\b(password|passwd|passphrase|secret|api[\s_-]?key|access[\s_-]?token|"
            r"auth[\s_-]?token|private[\s_-]?key)\b",
            re.IGNORECASE,
        ),
        "a credential",
    ),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "a government identifier"),
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "a payment card number"),
    (re.compile(r"\bcvv\b|\bcvc\b|\bsecurity code\b", re.IGNORECASE), "a card security code"),
    (re.compile(r"\b(bank account|routing number|iban|swift)\b", re.IGNORECASE), "bank details"),
    (re.compile(r"\bpin\s*(?:code|number|is|:)\b", re.IGNORECASE), "a PIN"),
)


def is_sensitive_text(text: str) -> str | None:
    """Describe the sensitive content in ``text``, or return ``None``.

    One definition shared by memory, feedback notes and context snapshots, so
    "looks like a credential" cannot mean three different things in three
    modules.
    """

    for pattern, label in _SENSITIVE_RULES:
        if pattern.search(text or ""):
            return label
    return None


class MemoryError(ValueError):
    """Raised when a memory cannot be stored."""


@dataclass(frozen=True, slots=True)
class SaveResult:
    fact: MemoryFact
    created: bool


class MemoryManager:
    """High-level memory operations used by the chat brain."""

    def __init__(self, database: Database) -> None:
        self._db = database

    # -- writes -----------------------------------------------------------
    def is_sensitive(self, text: str) -> str | None:
        """Return a description of the sensitive content, if any."""

        return is_sensitive_text(text)

    def save(
        self,
        fact: str,
        *,
        category: str = "general",
        source: str = "user",
    ) -> SaveResult:
        cleaned = self._normalise(fact)
        if not cleaned:
            raise MemoryError("There was nothing in that for me to remember.")
        sensitive = self.is_sensitive(cleaned)
        if sensitive:
            logger.info("Refused to store memory that looks like %s", sensitive)
            raise MemoryError(
                f"That looks like {sensitive}, so I won't store it. "
                "Memory is for preferences and facts, not secrets."
            )
        existing = self._db.find_memory(cleaned)
        if existing is not None:
            return SaveResult(self._db.add_memory(cleaned, category=category, source=source), False)
        stored = self._db.add_memory(cleaned, category=category, source=source)
        logger.info("Stored memory #%s", stored.id)
        return SaveResult(stored, True)

    def is_ambiguous(self, query: str) -> bool:
        """True when a forget target is too generic to delete safely."""

        term = (query or "").strip()
        if term.isdigit():
            return False
        cleaned = re.sub(r"[^a-z0-9]+", " ", term.lower()).strip()
        return not cleaned or cleaned in AMBIGUOUS_FORGET_TERMS or len(cleaned) < MIN_FORGET_CHARS

    def forget(self, query: str) -> list[MemoryFact]:
        term = (query or "").strip()
        if not term:
            return []
        if term.isdigit():
            fact = self._db.get_memory(int(term))
            if fact and self._db.delete_memory(fact.id):
                return [fact]
            return []
        if self.is_ambiguous(term):
            logger.info("Refused ambiguous forget target %r", term)
            return []
        deleted = self._db.delete_memories_matching(term)
        logger.info("Forgot %d memory item(s) matching %r", len(deleted), term)
        return deleted

    def forget_id(self, memory_id: int) -> bool:
        return self._db.delete_memory(int(memory_id))

    def clear(self) -> int:
        count = self._db.clear_memories()
        logger.info("Cleared %d memory item(s)", count)
        return count

    # -- reads ------------------------------------------------------------
    def recall(self, query: str | None = None, limit: int = 20) -> list[MemoryFact]:
        if query and query.strip():
            return self._db.search_memories(query, limit=limit)
        return self._db.list_memories(limit=limit)

    def all(self, limit: int = 200) -> list[MemoryFact]:
        return self._db.list_memories(limit=limit)

    def count(self) -> int:
        return self._db.memory_count()

    def get(self, memory_id: int) -> MemoryFact | None:
        return self._db.get_memory(int(memory_id))

    # -- helpers ----------------------------------------------------------
    @staticmethod
    def _normalise(fact: str) -> str:
        cleaned = re.sub(r"\s+", " ", (fact or "").strip())
        cleaned = cleaned.strip(" .,:;-")
        if len(cleaned) > MAX_FACT_LENGTH:
            cleaned = cleaned[:MAX_FACT_LENGTH].rstrip() + "…"
        return cleaned


__all__ = [
    "MemoryManager",
    "MemoryError",
    "is_sensitive_text",
    "SaveResult",
    "MAX_FACT_LENGTH",
    "AMBIGUOUS_FORGET_TERMS",
]
