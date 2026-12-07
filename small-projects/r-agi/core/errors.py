"""Typed turn failures and the one place they become user-facing text.

The engines raise their own narrow exceptions: :class:`MathError` from the
SymPy wrapper, :class:`MemoryError` from the memory store and
:class:`DocumentError` from the document reader. Before P1 the brain caught each
one inline, in the order it happened to write them. This module holds that
mapping as data, so:

* a failure reads the same whether it arrived through the router, a command or
  the semantic pipeline;
* the mapping is testable without constructing a brain;
* adding a subsystem means adding one row, not another ``except`` branch.

:class:`RouteError` is the only exception defined here. It is raised by
:class:`core.router.Router` when no route answers a turn, which means the route
table is incomplete: a programming error, never a user error.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.answer import AssistantReply
from core.memory import MemoryError
from engines.mathematics import MathError
from features.documents import DocumentError

__all__ = [
    "DomainFailure",
    "FAILURES",
    "RouteError",
    "classify",
    "failure_reply",
    "UNEXPECTED_FAILURE_TEXT",
]


class RouteError(Exception):
    """No route answered a turn: the routing table is missing a case."""


@dataclass(frozen=True, slots=True)
class DomainFailure:
    """How one engine-level failure is shown to the user."""

    label: str
    kind: str = "error"

    def reply(self, error: BaseException) -> AssistantReply:
        return AssistantReply(f"**{self.label}**\n\n{error}", kind=self.kind)


#: Ordered so the first matching type wins. Subclasses therefore belong *before*
#: their parents if they ever need a different label.
FAILURES: tuple[tuple[type[BaseException], DomainFailure], ...] = (
    (MathError, DomainFailure("Mathematics")),
    (MemoryError, DomainFailure("Memory")),
    (DocumentError, DomainFailure("Documents")),
)

#: Shown for an exception nothing anticipated. The log keeps the detail.
UNEXPECTED_FAILURE_TEXT = (
    "Something went sideways inside my rule engine. "
    "The details are in `data/logs/r-agi.log`; your data is untouched."
)


def classify(error: BaseException) -> DomainFailure | None:
    """Return the failure record for ``error``, or ``None`` if it is unexpected."""

    for error_type, failure in FAILURES:
        if isinstance(error, error_type):
            return failure
    return None


def failure_reply(error: BaseException) -> AssistantReply | None:
    """The reply for a known engine failure, or ``None`` to fall through."""

    failure = classify(error)
    return None if failure is None else failure.reply(error)
