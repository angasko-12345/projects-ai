"""Core reasoning package for R-AGI.

Heavy modules are imported lazily so that engines can depend on individual core
modules (for example ``core.personality``) without triggering a circular import
through the brain.
"""

from __future__ import annotations

from typing import Any

__all__ = ["Brain", "AssistantReply", "MemoryManager", "MemoryError", "Personality"]


def __getattr__(name: str) -> Any:
    if name in {"Brain", "AssistantReply"}:
        from core.brain import AssistantReply, Brain

        return {"Brain": Brain, "AssistantReply": AssistantReply}[name]
    if name in {"MemoryManager", "MemoryError"}:
        from core.memory import MemoryError, MemoryManager

        return {"MemoryManager": MemoryManager, "MemoryError": MemoryError}[name]
    if name == "Personality":
        from core.personality import Personality

        return Personality
    raise AttributeError(f"module 'core' has no attribute {name!r}")
