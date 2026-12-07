"""Slash-command registry.

Commands are small, explicit handlers wired by the brain. The router handles
parsing, aliases, unknown commands and uniform error reporting.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CommandSpec:
    """Description of one command."""

    name: str
    usage: str
    description: str
    aliases: tuple[str, ...] = ()
    category: str = "general"
    #: Registered and callable, but left out of `/help`. The parity goldens for
    #: `/help` are immutable, so a command added later must not rewrite them.
    hidden: bool = False


@dataclass(slots=True)
class CommandResult:
    """Outcome of a command, including optional UI actions."""

    output: str = ""
    action: str | None = None
    payload: Any = None
    error: bool = False
    handled: bool = True
    persist: bool = True
    meta: dict[str, Any] = field(default_factory=dict)


CommandHandler = Callable[[str], CommandResult]


@dataclass(slots=True)
class _Registration:
    spec: CommandSpec
    handler: CommandHandler


class CommandRouter:
    """Parses `/name args` lines and dispatches to registered handlers."""

    def __init__(self) -> None:
        self._commands: dict[str, _Registration] = {}
        self._aliases: dict[str, str] = {}

    # -- registration -----------------------------------------------------
    def register(
        self,
        spec: CommandSpec,
        handler: CommandHandler,
    ) -> None:
        name = spec.name.lower().lstrip("/")
        if name in self._commands:
            raise ValueError(f"Command /{name} is already registered")
        self._commands[name] = _Registration(spec=spec, handler=handler)
        for alias in spec.aliases:
            key = alias.lower().lstrip("/")
            if key == name:
                raise ValueError(f"Command /{name} lists its own name as an alias")
            if key in self._commands:
                raise ValueError(f"Alias /{key} collides with a registered command")
            if key in self._aliases:
                raise ValueError(
                    f"Alias /{key} is already registered for /{self._aliases[key]}"
                )
            self._aliases[key] = name

    def specs(self) -> list[CommandSpec]:
        return sorted(
            (registration.spec for registration in self._commands.values()),
            key=lambda spec: (spec.category, spec.name),
        )

    def has(self, name: str) -> bool:
        return self._resolve(name) is not None

    # -- dispatch ---------------------------------------------------------
    def handle(self, line: str) -> CommandResult:
        if not line or not line.strip().startswith("/"):
            return CommandResult(handled=False, persist=False)

        body = line.strip()[1:].strip()
        if not body:
            return CommandResult(output=self.help_text())

        parts = body.split(maxsplit=1)
        requested = parts[0].lower()
        arguments = parts[1].strip() if len(parts) > 1 else ""

        name = self._resolve(requested)
        if name is None:
            hint = self._closest(requested)
            suffix = f" Did you mean `/{hint}`?" if hint else ""
            return CommandResult(
                output=(
                    f"I don't have a command called `/{requested}`.{suffix}\n\n"
                    "Type `/help` to see everything I understand."
                ),
                error=True,
                persist=False,
            )

        registration = self._commands[name]
        try:
            result = registration.handler(arguments)
        except Exception:  # handlers should catch their own errors; this is a backstop
            logger.exception("Command /%s failed", name)
            return CommandResult(
                output=(
                    f"`/{name}` hit an unexpected error. The details are in the log at "
                    "`data/logs/r-agi.log`."
                ),
                error=True,
            )
        if not isinstance(result, CommandResult):
            return CommandResult(output=str(result))
        return result

    def help_text(self) -> str:
        lines = [
            "**Commands**",
            "",
            "Every command works in the chat box. Arguments are optional unless shown.",
            "",
        ]
        current_category = ""
        for spec in self.specs():
            if spec.hidden:
                continue
            if spec.category != current_category:
                current_category = spec.category
                lines.append(f"**{current_category.title()}**")
                lines.append("")
            lines.append(f"- `{spec.usage}` — {spec.description}")
        lines.append("")
        lines.append(
            "You can also just talk: ask a question, request a calculation, or tell me "
            "to remember something."
        )
        return "\n".join(lines)

    # -- helpers ----------------------------------------------------------
    def _resolve(self, requested: str) -> str | None:
        name = requested.lower()
        if name in self._commands:
            return name
        return self._aliases.get(name)

    def _closest(self, requested: str) -> str | None:
        from difflib import get_close_matches

        names = list(self._commands) + list(self._aliases)
        matches = get_close_matches(requested, names, n=1, cutoff=0.6)
        return matches[0] if matches else None


__all__ = ["CommandSpec", "CommandResult", "CommandRouter"]
