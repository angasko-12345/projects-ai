"""Questions R-AGI refused, kept locally as a curation queue.

A refusal is the cheapest signal a curated library can get: it names a question
no topic covers, and the fallback already computed the closest topics. The queue
stores the user's own text, locally, behind the same erase control as every
other row; sensitive-looking questions are dropped rather than written.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from core.memory import is_sensitive_text
from database.database import Database

#: Longer than this is not a question worth curating; it is a pasted document.
MAX_QUESTION_CHARS = 300


@dataclass(frozen=True, slots=True)
class GapGroup:
    """One refused question and how often it was asked."""

    question: str
    count: int
    nearest: str
    last_seen: str


@dataclass(slots=True)
class GapStore:
    """Record refusals; read them back grouped for the Gaps view."""

    database: Database

    def record(
        self,
        question: str,
        *,
        intent: str = "unknown",
        suggestions: Sequence[str] = (),
    ) -> bool:
        clean = " ".join((question or "").split())[:MAX_QUESTION_CHARS]
        if not clean or is_sensitive_text(clean):
            return False
        nearest = ", ".join(list(suggestions)[:3])[:200]
        self.database.add_answer_gap(clean, intent=intent, nearest=nearest)
        return True

    def groups(self, limit: int = 50) -> list[GapGroup]:
        return [
            GapGroup(question, count, nearest, last_seen)
            for question, count, nearest, last_seen in self.database.answer_gap_groups(
                limit
            )
        ]

    def total(self) -> int:
        """Refusals recorded, not distinct questions."""

        return sum(group.count for group in self.groups(limit=10_000))

    def clear(self) -> int:
        return self.database.clear_answer_gaps()


__all__ = ["MAX_QUESTION_CHARS", "GapGroup", "GapStore"]
