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
SQLITE_BUSY_TIMEOUT_MS = 30000
PATCH_DIFF_MAX_CHARS = 60000
REMOTE_TOKEN_TTL_SECONDS = 28800
MAX_BODY_BYTES = 1000000
GIT_DIFF_DEFAULT_MAX_CHARS = 20000

__all__ = [
    "DEFAULT_COOLDOWN_SEC",
    "DEFAULT_MAX_TURNS",
    "DEFAULT_REMOTE_PORT",
    "DEFAULT_SERVER_PORT",
    "MAX_TURNS",
    "MAX_BODY_BYTES",
    "GIT_DIFF_DEFAULT_MAX_CHARS",
    "MIN_TURNS",
    "PATCH_DIFF_MAX_CHARS",
    "REMOTE_TOKEN_TTL_SECONDS",
    "SQLITE_BUSY_TIMEOUT_MS",
]
