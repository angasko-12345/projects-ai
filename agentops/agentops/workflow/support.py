"""Shared workflow types, constants and small helpers."""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from ..agent_run import (
    AgentRun,
    AgentRunContext,
    AgentRunObserver,
    AgentRunOutcome,
)
from ..logging import redact_text


def _scrub_structured(value: object) -> object:
    """Recursively redact secret-looking strings in persisted evidence.

    Callers must still avoid putting raw prompts or credentials into evidence;
    this is defense-in-depth for token patterns in arbitrary mappings.
    """
    try:
        if isinstance(value, str):
            return redact_text(value)
        if isinstance(value, dict):
            return {key: _scrub_structured(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [_scrub_structured(item) for item in value]
    except Exception:
        return "[UNREPRESENTABLE]"
    return value


class _RecordingObserver:
    """Delegate that reports whether the runner persisted a run."""

    def __init__(self, delegate: AgentRunObserver):
        self._delegate = delegate
        self.created_run_id: str | None = None

    def create_run(self, context: AgentRunContext) -> str | AgentRun:
        created = self._delegate.create_run(context)
        self.created_run_id = created.id if isinstance(created, AgentRun) else str(created)
        return created

    def mark_starting(self, run_id: str) -> None:
        self._delegate.mark_starting(run_id)

    def mark_running(self, run_id: str) -> None:
        self._delegate.mark_running(run_id)

    def finish_run(self, run_id: str, outcome: AgentRunOutcome) -> None:
        self._delegate.finish_run(run_id, outcome)

    def fail_run(self, run_id: str, error: BaseException, classification: str) -> None:
        self._delegate.fail_run(run_id, error, classification)


@dataclass(frozen=True)
class WorkflowResult:
    workflow_id: str
    ready: bool
    summary: str


# Task roles created by create_standard_workflow, in dependency order.
# Single source of truth: the GUI controller pins explicit agent preferences
# against this tuple when an operator chooses a fixed agent for a task.
def _is_git_working_tree(path: str | Path) -> bool:
    """True when ``path`` is inside a git working tree.

    GitRunMetadataCollector reads `git status --porcelain`, which prints nothing
    outside a repository. Without this check an empty result is ambiguous
    between "nothing changed" and "there was nothing to look at".
    """
    try:
        completed = subprocess.run(
            ("git", "rev-parse", "--is-inside-work-tree"),
            cwd=str(path),
            capture_output=True,
            text=True,
            timeout=5,
            encoding="utf-8",
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except Exception:
        return False
    return completed.returncode == 0 and "true" in (completed.stdout or "").lower()


STANDARD_TASK_ROLES = ("architecture", "implementation", "verification", "review")


#: Per-dependency and total character budget for the handoff block in a
#: dependent agent's prompt. Dependency results are transcripts that grow with
#: the work, so without a ceiling each extra generation inflates the next prompt.
HANDOFF_RESULT_CHARS = 2000


HANDOFF_TOTAL_CHARS = 8000


def _is_architecture_role(role: object) -> bool:
    """Whether a task role is the planner/specification (architecture) role."""
    normalized = " ".join(
        str(role or "").strip().lower().replace("_", " ").replace("-", " ").split()
    )
    return normalized == "architecture"


def _is_architecture_bookkeeping_path(path: str) -> bool:
    """True for paths the architecture no-modify gate must ignore.

    Only documented bookkeeping is excluded, each with its justification:

    - ``.agentops/`` at the worktree root: AgentOps' own state directory
      (state DB, logs, prompt files, config). ``GitWorktreeManager`` already
      keeps the base repository's copy out of ``git status`` via the shared
      ``.git/info/exclude`` entry ``/.agentops/`` (see ``git.py``); this
      root-only match covers plain repositories and direct ``execute()``
      runs that never wrote that entry. Nested ``sub/.agentops/`` is repo
      content, not bookkeeping, and is not excluded.
    - ``__pycache__`` components and ``*.pyc``/``*.pyo`` files: Python
      bytecode caches the interpreter writes automatically when an agent
      imports target code while inspecting it. They are regenerable build
      residue (ignored by this repository's ``.gitignore``), not source the
      planner authored; target repositories without that ignore would
      otherwise false-positive every Python-inspecting planner.
    """
    normalized = path.replace("\\", "/").strip().strip('"')
    if normalized.startswith("./"):
        normalized = normalized[2:]
    if normalized == ".agentops" or normalized.startswith(".agentops/"):
        return True
    parts = [part for part in normalized.split("/") if part not in ("", ".")]
    if "__pycache__" in parts:
        return True
    return normalized.endswith((".pyc", ".pyo"))


def _architecture_worktree_snapshot(
    working_directory: str | Path,
) -> dict[str, str] | None:
    """``git status --porcelain --untracked-files=all`` as ``path -> status``.

    Returns ``None`` when the snapshot cannot be taken (no worktree path,
    git unavailable, a git error, a timeout): the caller fails open like
    the other missing-context paths, but records that enforcement was
    skipped. Paths are repository-root relative (git's porcelain output),
    ``-z`` so renames and unusual names parse without quoting surprises.
    Never raises.
    """
    try:
        completed = subprocess.run(
            ("git", "status", "--porcelain=v1", "--untracked-files=all", "-z"),
            cwd=str(working_directory),
            capture_output=True,
            timeout=15,
            encoding="utf-8",
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except Exception:
        return None
    if completed.returncode != 0:
        return None
    snapshot: dict[str, str] = {}
    tokens = [token for token in (completed.stdout or "").split("\x00")]
    index = 0
    while index < len(tokens):
        entry = tokens[index]
        index += 1
        if len(entry) < 4:
            continue
        status = entry[:2]
        path = entry[3:]
        if status[0] in "RC" or status[1] in "RC":
            # With -z a rename/copy is two NUL-separated fields, new path
            # first, then the original path (no ``->`` separator).
            original = tokens[index] if index < len(tokens) else ""
            index += 1
            if path:
                snapshot[path] = f"{status} {original}".strip()
            if original:
                snapshot[original] = f"{status} {path}".strip()
        elif path:
            snapshot[path] = status
    return snapshot


def _architecture_changed_paths(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """Paths whose git status changed between two architecture snapshots.

    Covers added, modified, deleted, and renamed paths (a path present in
    only one snapshot, or with a different status code in the other), minus
    the documented bookkeeping exclusions above. Sorted for a stable,
    bounded failure message.
    """
    _missing = object()
    changed: list[str] = []
    for path in sorted(set(before) | set(after)):
        if _is_architecture_bookkeeping_path(path):
            continue
        if before.get(path, _missing) != after.get(path, _missing):
            changed.append(path)
    return changed
