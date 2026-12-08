"""Compact handoff packs for switching workers mid-task.

When a free-tier worker hits a rolling limit, the next worker needs
enough context to continue without redoing completed work, and no
more.  ``ContextPacker`` turns the pieces a thread already has (the
goal, the files a worktree diff touches, a short excerpt of that
diff, and the last limit/error note) into one bounded, redacted
prompt block.

Leaf module: pure text in, text out.  No git, subprocess, SQLite or
GUI I/O here; callers pass in a diff they already read.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from .logging import redact_text

_DIFF_GIT_RE = re.compile(r"^diff --git a/(.+?) b/(.+)$", re.MULTILINE)
_DIFF_PLUS_RE = re.compile(r"^\+\+\+ b/(.+)$", re.MULTILINE)
_MAX_FILES_DEFAULT = 50


def files_from_diff(diff_text: str) -> tuple[str, ...]:
    """Files a unified diff touches, in first-seen order."""
    seen: list[str] = []
    for match in _DIFF_GIT_RE.finditer(diff_text or ""):
        path = (match.group(2) or match.group(1)).strip()
        if path and path != "/dev/null" and path not in seen:
            seen.append(path)
    for match in _DIFF_PLUS_RE.finditer(diff_text or ""):
        path = match.group(1).strip()
        if path and path != "/dev/null" and path not in seen:
            seen.append(path)
    return tuple(seen)


_DIFF_STAT_RE = re.compile(r"^\s*(.+?)\s*\|\s*\d+", re.MULTILINE)


def files_from_diff_stat(stat_text: str) -> tuple[str, ...]:
    """Files named by ``git diff --stat`` per-file lines."""
    seen: list[str] = []
    for match in _DIFF_STAT_RE.finditer(stat_text or ""):
        path = match.group(1).strip()
        if path and path not in seen and "files changed" not in path:
            seen.append(path)
    return tuple(seen)


def diff_stats(diff_text: str) -> tuple[int, int]:
    """(added, removed) line counts of a unified diff, headers excluded."""
    added = removed = 0
    for line in (diff_text or "").splitlines():
        if line.startswith(("+", "-")) and not line.startswith(("+++", "---")):
            if line.startswith("+"):
                added += 1
            else:
                removed += 1
    return added, removed


@dataclass(frozen=True)
class ContextPack:
    goal: str
    touched_files: tuple[str, ...]
    diff_summary: str
    last_limit_error: str | None = None
    diff_excerpt: str = ""
    # Files beyond the packer's cap, counted here instead of polluting
    # touched_files with a sentinel path.
    omitted_files: int = 0

    def render(self) -> str:
        """The prompt block handed to the next worker."""
        lines = ["# Handoff context", f"Goal: {self.goal}"]
        if self.touched_files:
            lines.append("Touched files:")
            lines.extend(f"- {path}" for path in self.touched_files)
            if self.omitted_files:
                lines.append(f"- (+{self.omitted_files} more)")
        else:
            lines.append("Touched files: none recorded")
        lines.append(f"Diff summary: {self.diff_summary}")
        if self.last_limit_error:
            lines.append(f"Last limit/error: {self.last_limit_error}")
        if self.diff_excerpt:
            lines.append("Diff excerpt:")
            lines.append("```diff")
            lines.append(self.diff_excerpt)
            lines.append("```")
        lines.append(
            "Continue the task from this context. Do not redo completed work; "
            "build on the touched files and diff above."
        )
        return "\n".join(lines)

    # The pack itself is the prompt; ``to_prompt`` reads better at call sites.
    def to_prompt(self) -> str:
        return self.render()

    def to_dict(self) -> dict[str, object]:
        return {
            "goal": self.goal,
            "touched_files": list(self.touched_files),
            "diff_summary": self.diff_summary,
            "last_limit_error": self.last_limit_error,
            "diff_excerpt": self.diff_excerpt,
            "omitted_files": self.omitted_files,
            "prompt": self.render(),
        }


class ContextPacker:
    """Builds bounded, redacted :class:`ContextPack` objects."""

    def __init__(
        self,
        *,
        max_diff_chars: int = 4000,
        max_files: int = _MAX_FILES_DEFAULT,
    ):
        if max_diff_chars < 0:
            raise ValueError("max_diff_chars must be zero or greater.")
        if max_files < 1:
            raise ValueError("max_files must be at least one.")
        self.max_diff_chars = max_diff_chars
        self.max_files = max_files

    def pack(
        self,
        *,
        goal: str,
        touched_files: Iterable[str] = (),
        diff_text: str = "",
        diff_summary: str | None = None,
        last_limit_error: str | None = None,
        last_error: str | None = None,
    ) -> ContextPack:
        files: list[str] = []
        for path in touched_files or ():
            cleaned = str(path).replace("\\", "/").strip()
            if cleaned and cleaned not in files:
                files.append(cleaned)
        for path in files_from_diff(diff_text):
            if path not in files:
                files.append(path)
        shown = tuple(files[: self.max_files])
        omitted = max(0, len(files) - len(shown))
        if diff_summary is None:
            added, removed = diff_stats(diff_text)
            diff_summary = (
                f"{len(files)} file(s) changed, +{added}/-{removed} lines"
                if diff_text
                else "no diff recorded"
            )
        error = last_limit_error or last_error
        excerpt = ""
        if diff_text and self.max_diff_chars:
            excerpt = redact_text(diff_text)[: self.max_diff_chars].rstrip()
            if len(diff_text) > self.max_diff_chars:
                excerpt += "\n[... diff excerpt truncated ...]"
        return ContextPack(
            goal=redact_text(str(goal)),
            touched_files=shown,
            diff_summary=redact_text(str(diff_summary)),
            last_limit_error=redact_text(error) if error else None,
            diff_excerpt=excerpt,
            omitted_files=omitted,
        )

    def pack_from_records(
        self,
        *,
        goal: str,
        tasks: Iterable[Mapping[str, object]] = (),
        runs: Iterable[Mapping[str, object]] = (),
        failures: Iterable[Mapping[str, object]] = (),
        diff_text: str = "",
    ) -> ContextPack:
        """Pack from serialized task/run/failure rows (GUI-shaped dicts).

        Files come from run records when present, else from the diff.
        The newest failure's primary error (or category) becomes the
        last-limit/error note, so a handoff after a quota wall names it.
        """
        files: list[str] = []
        for run in runs or ():
            for key in ("files_changed", "changed_files"):
                for path in run.get(key) or ():
                    cleaned = str(path).replace("\\", "/").strip()
                    if cleaned and cleaned not in files:
                        files.append(cleaned)
            stat = run.get("diff_stat")
            if stat and not files:
                files.extend(
                    files_from_diff_stat(str(stat)) or files_from_diff(str(stat))
                )
        error_note: str | None = None
        # StateStore.list_failures is oldest-first, so the LAST note is the
        # newest failure; taking the first would resurrect a stale error.
        for failure in failures or ():
            note = (
                str(failure.get("primary_error") or "").strip()
                or str(failure.get("error") or "").strip()
                or str(failure.get("category") or "").strip()
            )
            if note:
                error_note = note
        if error_note is None:
            for task in reversed(list(tasks or ())):
                result = str(task.get("result") or "")
                for line in result.splitlines():
                    if "limit" in line.lower() or "error" in line.lower():
                        error_note = line.strip()
                        break
                if error_note:
                    break
        return self.pack(
            goal=goal,
            touched_files=files,
            diff_text=diff_text,
            last_limit_error=error_note,
        )


def pack_context(**kwargs: object) -> ContextPack:
    """One-shot convenience wrapper around :class:`ContextPacker`."""
    return ContextPacker().pack(**kwargs)  # type: ignore[arg-type]


__all__ = [
    "ContextPack",
    "ContextPacker",
    "diff_stats",
    "files_from_diff",
    "files_from_diff_stat",
    "pack_context",
]
