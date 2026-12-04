"""Engine descriptors and outcomes: the contract every cognitive engine obeys.

An engine is not "a thing that can answer". It is a versioned component that
declares what it can do, what it accepts, what it returns, what limits it runs
under and which errors it raises. The coordinator may only use engines it can
describe, which is what keeps orchestration from becoming a hidden second router.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

__all__ = [
    "EngineDescriptor",
    "EngineOutcome",
    "EngineProtocol",
    "SUPPORTED_MODES",
]

#: Modes an engine may run in. ``answer`` speaks to the user; ``verify`` only
#: checks someone else's conclusion; ``diagnose`` reports on itself.
SUPPORTED_MODES = ("answer", "verify", "diagnose")


@dataclass(frozen=True, slots=True)
class EngineDescriptor:
    """A complete, checkable description of one engine."""

    id: str
    version: str
    capabilities: tuple[str, ...]
    accepts: str
    returns: str
    limits: dict[str, int | float | str] = field(default_factory=dict)
    modes: tuple[str, ...] = ("answer",)
    errors: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "version": self.version,
            "capabilities": list(self.capabilities),
            "accepts": self.accepts,
            "returns": self.returns,
            "limits": dict(self.limits),
            "modes": list(self.modes),
            "errors": list(self.errors),
        }


@dataclass(frozen=True, slots=True)
class EngineOutcome:
    """What an engine produced for one request.

    ``conclusion`` is the answer text or ``None``. ``premises`` are the rows it
    was derived from; ``evidence`` are human-readable citations. An outcome that
    has neither a conclusion nor a refusal reason is not admissible, and the
    coordinator rejects it rather than composing with it.
    """

    engine: str
    conclusion: str | None = None
    refused: bool = False
    reason: str = ""
    confidence: float = 0.0
    premises: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()
    error: str = ""

    @property
    def admissible(self) -> bool:
        """A refusal is a real answer; a bare conclusion is not."""

        if self.error:
            return True
        if self.conclusion is None:
            return self.refused and bool(self.reason)
        return bool(self.premises or self.evidence)


@runtime_checkable
class EngineProtocol(Protocol):
    """The one method a registered engine must have."""

    def describe(self) -> EngineDescriptor: ...

    def handle(self, text: str, mode: str = "answer") -> EngineOutcome: ...
