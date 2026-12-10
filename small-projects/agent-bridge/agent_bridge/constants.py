"""Shared numeric defaults for agent-bridge. Pure leaf: no I/O."""

from __future__ import annotations

DEFAULT_SERVER_PORT = 6767
DEFAULT_REMOTE_PORT = 6768
DEFAULT_MAX_TURNS = 5
MIN_TURNS = 1
MAX_TURNS = 50
# Mirrors DEFAULT_COOLDOWN_SEC in extension/background.js (Python side only;
# the extension keeps its own copy and does not import this module).
DEFAULT_COOLDOWN_SEC = 8

__all__ = [
    "DEFAULT_COOLDOWN_SEC",
    "DEFAULT_MAX_TURNS",
    "DEFAULT_REMOTE_PORT",
    "DEFAULT_SERVER_PORT",
    "MAX_TURNS",
    "MIN_TURNS",
]
