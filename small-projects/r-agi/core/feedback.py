"""A destination for \"that's wrong\" (U5).

Recording feedback is the whole feature. **No answer path reads this table**, so
a correction can never change what the assistant says; it produces a review list
a person can act on, and nothing more. A test asserts that separation by scanning
the answer modules for a feedback import.

Two guarantees:

* Only three verdicts exist, so the review list cannot drift into free text.
* A note is checked with the same sensitive-content rules as memory: a user
  pasting a password into a correction is refused rather than stored.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from core.memory import is_sensitive_text
from database.database import Database, FeedbackRecord

__all__ = [
    "FeedbackError",
    "FeedbackStore",
    "VERDICTS",
    "VerdictGroup",
]

logger = logging.getLogger(__name__)

#: The closed verdict vocabulary.
VERDICTS = ("correct", "incorrect", "partially_correct")

MAX_NOTE = 500
MAX_QUESTION = 500


class FeedbackError(ValueError):
    """A feedback row could not be stored."""


@dataclass(frozen=True, slots=True)
class VerdictGroup:
    """One topic's feedback, grouped for review."""

    target_key: str
    verdict: str
    count: int


@dataclass(slots=True)
class FeedbackStore:
    """Write-only feedback, plus the review queries for the interface."""

    database: Database
    enabled: bool = True

    def record(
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
        """Store one verdict. Never raises for a bad note; it refuses instead."""

        normalised = (verdict or "").strip().lower().replace(" ", "_")
        if normalised not in VERDICTS:
            raise FeedbackError(
                f"verdict must be one of {', '.join(VERDICTS)}, not {verdict!r}"
            )
        clean_note = " ".join((note or "").split())[:MAX_NOTE]
        sensitive = is_sensitive_text(clean_note) or is_sensitive_text(question)
        if sensitive:
            raise FeedbackError(
                f"the note looks like {sensitive}; feedback is stored, so it will "
                "not be written"
            )
        if not self.enabled:
            raise FeedbackError("feedback is disabled by the 'feedback' feature flag")
        record = self.database.add_feedback(
            conversation_id,
            normalised,
            message_id=message_id,
            question=" ".join((question or "").split())[:MAX_QUESTION],
            answer_kind=answer_kind,
            target_kind=target_kind,
            target_key=target_key,
            note=clean_note,
        )
        logger.info("Recorded %s feedback for %r", normalised, target_key)
        return record

    # -- review ----------------------------------------------------------
    def groups(self) -> list[VerdictGroup]:
        return [
            VerdictGroup(target_key=key, verdict=verdict, count=count)
            for key, verdict, count in self.database.feedback_counts()
        ]

    def recent(self, limit: int = 50) -> list[FeedbackRecord]:
        return self.database.list_feedback(limit=limit)

    def delete(self, feedback_id: int) -> bool:
        return self.database.delete_feedback(feedback_id)

    def count(self) -> int:
        return len(self.database.list_feedback(limit=10_000))
