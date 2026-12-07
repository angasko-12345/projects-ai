"""The canonical answer contract for R-AGI.

This module is a leaf: it imports only the Python standard library, so any
other package may depend on it without risking an import cycle. It owns the
three types that describe one assistant turn:

* :class:`AssistantReply` - everything the interface needs to display a turn.
* :class:`SourceRef` - where a claim came from (knowledge, fact, document...).
* :class:`TraceStep` - one inspectable step of a derivation or a task.

Compatibility: ``from core.brain import AssistantReply`` keeps working, because
``core.brain`` re-exports these names. ``core.semantics.types`` re-exports
:class:`SourceRef` from here for the same reason.

The extra fields (``sources``, ``trace``, ``confidence``) default to empty
values, so every existing construction site is source-compatible. They are
populated by later phases (P2 confidence, P9 provenance UI); nothing is
invented here - an empty ``sources`` tuple means "no source was recorded",
never "no source exists".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "AssistantReply",
    "SourceRef",
    "TraceStep",
    "SOURCE_KINDS",
    "DEFAULT_CONFIDENCE",
]

#: Kinds a :class:`SourceRef` may carry. Kept closed so the interface can pick an
#: icon and a colour without guessing, and so a typo is a test failure.
SOURCE_KINDS: frozenset[str] = frozenset(
    {
        "knowledge",
        "fact",
        "document",
        "memory",
        "math",
        "rule",
        "diagnostics",
        "acquisition",
        "task",
    }
)

#: A reply that carries no measured confidence reports 1.0 for "the answer is
#: exactly what the engines returned". This is deliberately *not* a probability:
#: it is the deterministic status of the computation, explained in
#: ``docs/architecture/SEMANTIC_CORE.md``.
DEFAULT_CONFIDENCE = 1.0


@dataclass(frozen=True, slots=True)
class SourceRef:
    """Where an answer came from.

    ``kind`` names the subsystem (see :data:`SOURCE_KINDS`), ``name`` is the
    human-readable label shown in the interface, ``locator`` is a stable handle
    inside that subsystem (a topic key, a page number, an expression) and
    ``score`` is whatever relevance metric produced it (0.0 when unranked).
    """

    kind: str
    name: str
    locator: str = ""
    score: float = 0.0


@dataclass(frozen=True, slots=True)
class TraceStep:
    """One inspectable step of a derivation, calculation or task plan.

    ``label`` is the short verb phrase ("Transitivity"), ``detail`` is the
    sentence shown under it and ``data`` holds structured extras (premises,
    rule ids, step numbers) that later phases read instead of re-parsing text.
    """

    label: str
    detail: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AssistantReply:
    """Everything the interface needs to display one assistant turn."""

    text: str
    kind: str = "text"
    action: str | None = None
    payload: Any = None
    image_path: str | None = None
    persist: bool = True
    meta: dict[str, Any] = field(default_factory=dict)
    sources: tuple[SourceRef, ...] = ()
    trace: tuple[TraceStep, ...] = ()
    confidence: float = DEFAULT_CONFIDENCE
