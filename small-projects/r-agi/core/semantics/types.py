"""Typed intermediate representation for R-AGI's deterministic semantic layer.

The parser produces a :class:`SemanticFrame` of :class:`Request` objects. Nothing
in this module talks to an engine, a database or Qt; it is pure data.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from core.answer import SourceRef


class Operation(str, Enum):
    """What the user wants done."""

    EXPLAIN = "explain"
    DESCRIBE = "describe"
    COMPARE = "compare"
    RANK = "rank"
    ATTRIBUTE = "attribute"
    LIST = "list"
    CONVERT = "convert"
    CALCULATE = "calculate"
    SUMMARIZE = "summarize"
    SEARCH_DOCUMENTS = "search_documents"
    RECALL = "recall"
    DIAGNOSTICS = "diagnostics"
    FRAGMENT = "fragment"
    UNSUPPORTED = "unsupported"
    UNKNOWN = "unknown"


class OutputFormat(str, Enum):
    PROSE = "prose"
    TABLE = "table"
    LIST = "list"
    STEPS = "steps"
    SUMMARY = "summary"


class Polarity(str, Enum):
    POSITIVE = "positive"
    NEGATIVE = "negative"


class QuestionType(str, Enum):
    WH = "wh"
    YES_NO = "yes_no"
    IMPERATIVE = "imperative"
    FRAGMENT = "fragment"


class Status(str, Enum):
    """Outcome of executing one request."""

    OK = "ok"
    UNSUPPORTED = "unsupported"
    MISSING_INFO = "missing_info"
    AMBIGUOUS = "ambiguous"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class Mention:
    """One referring expression found in a clause."""

    text: str
    kind: str  # "entity" | "pronoun" | "description" | "unknown"
    resolved: str | None = None
    candidates: tuple[str, ...] = ()
    detail: str = ""  # kind for descriptions, source for entities


@dataclass(frozen=True, slots=True)
class Requirement:
    """A domain or attribute the user asked about."""

    domain: str
    attributes: tuple[str, ...] = ()
    supported: bool = True
    trigger: str = ""


@dataclass(frozen=True, slots=True)
class Constraint:
    """A restriction on the answer set."""

    kind: str  # "scope" | "numeric" | "superlative"
    text: str
    attribute: str | None = None
    operator: str | None = None
    value: float | None = None
    direction: str | None = None


@dataclass(frozen=True, slots=True)
class Request:
    """One clause of a message, parsed but not yet resolved against dialogue."""

    clause: str
    operation: Operation
    subjects: tuple[Mention, ...] = ()
    requirements: tuple[Requirement, ...] = ()
    output: OutputFormat = OutputFormat.PROSE
    polarity: Polarity = Polarity.POSITIVE
    question_type: QuestionType = QuestionType.IMPERATIVE
    temporal: str | None = None
    constraints: tuple[Constraint, ...] = ()
    dependency: int | None = None
    kind: str | None = None
    metric: str | None = None
    direction: str | None = None
    units: tuple[str, str] | None = None
    unit: str | None = None
    value: float | None = None
    unknown_terms: tuple[str, ...] = ()
    detail: str = ""
    action_word: str = ""


@dataclass(frozen=True, slots=True)
class Ambiguity:
    """A reference that cannot be resolved without asking."""

    request_index: int
    kind: str
    detail: str
    options: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SemanticFrame:
    """The complete structured reading of one user message."""

    text: str
    requests: tuple[Request, ...] = ()
    confidence: float = 0.0
    notes: tuple[str, ...] = ()

    @property
    def multi(self) -> bool:
        return len(self.requests) > 1

    @property
    def operations(self) -> tuple[Operation, ...]:
        return tuple(request.operation for request in self.requests)

    @property
    def subjects(self) -> tuple[str, ...]:
        names: list[str] = []
        for request in self.requests:
            for mention in request.subjects:
                if mention.resolved and mention.resolved not in names:
                    names.append(mention.resolved)
        return tuple(names)

    @property
    def empty(self) -> bool:
        return not self.requests or all(
            request.operation in {Operation.UNKNOWN} for request in self.requests
        )


@dataclass(frozen=True, slots=True)
class ResolvedRequest:
    """A request with its references bound to concrete subjects."""

    request: Request
    subjects: tuple[Mention, ...] = ()
    inherited_operation: Operation | None = None
    inherited_requirements: tuple[Requirement, ...] = ()


@dataclass(frozen=True, slots=True)
class ResolvedFrame:
    """Everything the executor needs: bound requests, or one blocking ambiguity."""

    frame: SemanticFrame
    requests: tuple[ResolvedRequest, ...] = ()
    ambiguity: Ambiguity | None = None
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Outcome:
    """Structured result of executing one request."""

    request: Request
    status: Status = Status.OK
    title: str = ""
    kind: str = "knowledge"
    columns: tuple[str, ...] = ()
    rows: tuple[tuple[str, ...], ...] = ()
    bullets: tuple[str, ...] = ()
    steps: tuple[str, ...] = ()
    paragraph: str = ""
    sources: tuple[SourceRef, ...] = ()
    notes: tuple[str, ...] = ()
    followups: tuple[str, ...] = ()
    topic: str | None = None
    numeric: float | None = None
    data: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Execution:
    """All outcomes for one message, in request order."""

    frame: SemanticFrame
    outcomes: tuple[Outcome, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def statuses(self) -> tuple[Status, ...]:
        return tuple(outcome.status for outcome in self.outcomes)

    @property
    def all_ok(self) -> bool:
        return bool(self.outcomes) and all(
            outcome.status is Status.OK for outcome in self.outcomes
        )


__all__ = [
    "Ambiguity",
    "Constraint",
    "Execution",
    "Mention",
    "Operation",
    "Outcome",
    "OutputFormat",
    "Polarity",
    "QuestionType",
    "Request",
    "Requirement",
    "ResolvedFrame",
    "ResolvedRequest",
    "SemanticFrame",
    "SourceRef",
    "Status",
]
