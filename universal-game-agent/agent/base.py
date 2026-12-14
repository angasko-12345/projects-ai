"""Agent contract: one observation in, one action out.

The contract is generic over both sides so it never imports a bridge, a
game, or Playwright. Tier 1 planners (slow: search, a model, a heuristic)
and Tier 2 policies (fast: a network over pixels) both satisfy it
structurally; the browser bridge only ever sees the returned action.
"""

from __future__ import annotations

from typing import Protocol, TypeVar, runtime_checkable

ObsT = TypeVar("ObsT")
ActT = TypeVar("ActT")


@runtime_checkable
class Agent(Protocol[ObsT, ActT]):
    """Minimal agent interface shared by every tier."""

    def act(self, obs: ObsT) -> ActT:
        """Choose exactly one action for an observation."""

    def reset(self) -> None:
        """Drop per-episode state before a new episode."""
