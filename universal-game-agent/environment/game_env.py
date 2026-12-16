"""Shared structural contract for browser and desktop game environments.

Onboarding, planner and test code type against :class:`GameEnv` rather
than a concrete environment, so the same code can drive a browser page
or a native desktop window.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .browser_env import (
    Action,
    Click,
    ClickSequence,
    KeyAction,
    MouseDelta,
    MouseDrag,
    Observation,
    ScrollAction,
)

__all__ = [
    "GameEnv",
    "Action",
    "Click",
    "ClickSequence",
    "KeyAction",
    "MouseDelta",
    "MouseDrag",
    "Observation",
    "ScrollAction",
]


@runtime_checkable
class GameEnv(Protocol):
    """Structural contract shared by browser and desktop environments."""

    @property
    def supports_dom(self) -> bool: ...

    @property
    def url(self) -> str: ...

    def reset(self, *, seed: int | None = None) -> Observation: ...

    def observe(self) -> Observation: ...

    def execute(self, action: Action) -> None: ...

    def step(self, action: Action) -> Observation: ...

    def wait(self, milliseconds: int) -> None: ...

    def close(self) -> None: ...
