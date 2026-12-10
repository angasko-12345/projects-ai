"""Pure text parsing helpers for config snippets.

Leaf module: no I/O imports. ``compat`` re-exports ``parse_jsonc`` and
``CompatError`` so existing imports from ``agent_bridge.compat`` keep
working with identical behavior.
"""

from __future__ import annotations

import json
from typing import Any


class CompatError(RuntimeError):
    """A compat snippet or apply operation cannot be done safely.

    Defined here so ``parse_jsonc`` can raise it without a circular import;
    ``agent_bridge.compat`` imports and re-exports the same class object.
    """


# Friendly alias for callers importing directly from this leaf.
TextParseError = CompatError


def parse_jsonc(text: str) -> dict[str, Any]:
    """Parse JSON-with-comments: strip // and /* */ comments and trailing
    commas outside strings, then parse as standard JSON."""
    stripped: list[str] = []
    i = 0
    in_string = False
    escaped = False
    while i < len(text):
        char = text[i]
        if in_string:
            stripped.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            i += 1
            continue
        if char == '"':
            in_string = True
            stripped.append(char)
            i += 1
        elif char == "/" and i + 1 < len(text) and text[i + 1] == "/":
            newline = text.find("\n", i)
            i = len(text) if newline < 0 else newline
        elif char == "/" and i + 1 < len(text) and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            if end < 0:
                raise CompatError("unterminated block comment in JSONC input")
            i = end + 2
        else:
            stripped.append(char)
            i += 1
    cleaned = "".join(stripped)

    # Remove trailing commas outside strings.
    out: list[str] = []
    in_string = False
    escaped = False
    for index, char in enumerate(cleaned):
        if in_string:
            out.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
            out.append(char)
        elif char == ",":
            lookahead = index + 1
            while lookahead < len(cleaned) and cleaned[lookahead] in " \t\r\n":
                lookahead += 1
            if lookahead >= len(cleaned) or cleaned[lookahead] not in "}]":
                out.append(char)
        else:
            out.append(char)
    try:
        parsed = json.loads("".join(out))
    except RecursionError as error:
        raise CompatError(
            "unparseable JSONC input: input is too deeply nested"
        ) from error
    except json.JSONDecodeError as error:
        raise CompatError(f"unparseable JSONC input: {error}") from error
    if not isinstance(parsed, dict):
        raise CompatError("JSONC top level must be a JSON object")
    return parsed


def _remove_codex_section(text: str) -> str:
    kept: list[str] = []
    removing = False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("["):
            end = stripped.find("]")
            header = stripped[1:end].strip() if end > 0 else ""
            removing = header in (
                "mcp_servers.agent-bridge",
                "mcp_servers.agent-bridge.env",
            )
            if removing:
                continue
        if not removing:
            kept.append(line)
    return "".join(kept)


__all__ = [
    "CompatError",
    "TextParseError",
    "parse_jsonc",
]
