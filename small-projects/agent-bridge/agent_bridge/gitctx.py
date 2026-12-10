"""Bounded git context for a project directory (status and diff).

Pure-ish subprocess wrapper: every call is a fixed argv list with
``shell=False`` and a short timeout. Lockfiles, binaries, and sensitive
files (``.env``, keys, tokens, secrets) are excluded from diffs both by
pathspec magic before the diff runs and by a post-filter over the diff
hunks afterwards, so a renamed lockfile never leaks into a patch board.
"""

from __future__ import annotations

import fnmatch
import shutil
import subprocess
from pathlib import Path
from typing import Any

_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"

_LOCKFILE_NAMES = frozenset(
    {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "cargo.lock",
    }
)

_BINARY_EXTENSIONS = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".pdf",
    ".zip",
    ".gz",
    ".exe",
    ".dll",
    ".so",
    ".dylib",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".mp3",
    ".mp4",
    ".bin",
    ".dat",
)

_SENSITIVE_PATTERNS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*token*",
    "*secret*",
    "id_rsa*",
    "credentials*",
)


def _validate_project_dir(project_dir: str | Path) -> Path:
    path = Path(project_dir) if project_dir is not None else Path("")
    if not str(path):
        raise ValueError("project_dir is required")
    if not path.exists():
        raise ValueError(f"project_dir does not exist: {path.as_posix()}")
    if not path.is_dir():
        raise ValueError(f"project_dir is not a directory: {path.as_posix()}")
    return path


def _git_exe() -> str:
    exe = shutil.which("git")
    if not exe:
        raise RuntimeError("git executable not found on PATH")
    return exe


def _run_git(project_path: Path, args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    exe = _git_exe()
    try:
        completed = subprocess.run(
            [exe, "-C", str(project_path), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"git {' '.join(args[:1])} timed out after {timeout}s") from error
    except OSError as error:
        raise RuntimeError(f"git command failed: {error}") from error
    if completed.returncode != 0:
        stderr = str(completed.stderr or "")
        if "not a git repository" in stderr.lower():
            raise RuntimeError("not a git repository")
        detail = stderr.strip().splitlines()[0][:300] if stderr.strip() else ""
        raise RuntimeError(f"git command failed: {detail}" if detail else "git command failed")
    return completed


def _unquote_path(raw: str) -> str:
    text = raw.strip()
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        text = text[1:-1]
    return text.replace("\\", "/")


def _parse_status(text: str) -> tuple[str | None, list[dict[str, str]]]:
    branch: str | None = None
    changed: list[dict[str, str]] = []
    for line in str(text or "").splitlines():
        if line.startswith("## "):
            header = line[3:].strip()
            if header.startswith("No commits yet on "):
                branch = header[len("No commits yet on ") :].strip() or None
            elif header.startswith("HEAD"):
                branch = "HEAD"
            else:
                branch = header.split("...", 1)[0].split()[0] if header.split() else None
            continue
        if len(line) < 4:
            continue
        status = line[:2]
        raw_path = line[3:]
        if " -> " in raw_path:
            raw_path = raw_path.rsplit(" -> ", 1)[-1]
        changed.append({"path": _unquote_path(raw_path), "status": status})
    return branch, changed


def _is_excluded(path: str) -> bool:
    posix = str(path or "").replace("\\", "/").strip().lstrip("/")
    base = posix.rsplit("/", 1)[-1].lower()
    if base in _LOCKFILE_NAMES or base.endswith(".lock"):
        return True
    if base.endswith(_BINARY_EXTENSIONS):
        return True
    for pattern in _SENSITIVE_PATTERNS:
        lowered = pattern.lower()
        if fnmatch.fnmatch(base, lowered) or fnmatch.fnmatch(posix.lower(), lowered):
            return True
    return False


def _exclude_pathspecs() -> list[str]:
    patterns: list[str] = []
    seen: set[str] = set()

    def _add(pattern: str) -> None:
        for candidate in (pattern, f"**/{pattern}"):
            if candidate not in seen:
                seen.add(candidate)
                patterns.append(candidate)

    for name in sorted(_LOCKFILE_NAMES):
        _add(name)
    _add("*.lock")
    for extension in _BINARY_EXTENSIONS:
        _add(f"*{extension}")
    for pattern in _SENSITIVE_PATTERNS:
        _add(pattern)
    return [f":(exclude){pattern}" for pattern in patterns]


def _status_summary(project_path: Path) -> dict[str, Any]:
    completed = _run_git(project_path, ["status", "--porcelain=v1", "-b"], timeout=10)
    branch, changed = _parse_status(completed.stdout or "")
    staged = sum(
        1 for entry in changed if entry["status"][:1] not in (" ", "?", "")
    )
    untracked = sum(1 for entry in changed if entry["status"] == "??")
    return {
        "branch": branch,
        "changed": changed,
        "staged": staged,
        "untracked": untracked,
        "clean": not changed,
    }


def git_status_summary(project_dir: str | Path) -> dict[str, Any]:
    """Return ``{branch, changed, staged, untracked, clean}`` for a repo."""
    return _status_summary(_validate_project_dir(project_dir))


def _diff_segments(text: str) -> list[tuple[str, str]]:
    segments: list[tuple[str, str]] = []
    current_path: str | None = None
    current_lines: list[str] = []
    for line in str(text or "").splitlines(keepends=True):
        if line.startswith("diff --git "):
            if current_path is not None:
                segments.append((current_path, "".join(current_lines)))
            parts = line.strip().split()
            # "diff --git a/<old> b/<new>"
            target = parts[-1] if parts else ""
            if target.startswith("b/"):
                target = target[2:]
            current_path = _unquote_path(target)
            current_lines = [line]
        elif current_path is not None:
            current_lines.append(line)
    if current_path is not None:
        segments.append((current_path, "".join(current_lines)))
    return segments


def git_diff_text(
    project_dir: str | Path, max_chars: int = 20000
) -> dict[str, Any]:
    """Return ``{text, truncated, files, excluded}`` for ``diff HEAD``.

    Exclusions are applied as ``:(exclude)`` pathspecs before the diff and
    again as a post-filter over ``diff --git`` segments. ``excluded`` also
    lists changed paths (from status) that match an exclusion pattern even
    when the pathspec kept them out of the diff entirely.
    """
    project_path = _validate_project_dir(project_dir)
    try:
        limit = int(max_chars)
    except (TypeError, ValueError) as error:
        raise ValueError("max_chars must be an integer") from error
    if limit < 0:
        raise ValueError("max_chars must not be negative")

    excludes = _exclude_pathspecs()
    args = ["diff", "HEAD", "--", ".", *excludes]
    try:
        completed = _run_git(project_path, args, timeout=15)
    except RuntimeError as error:
        # A brand-new repo has no HEAD yet; diff against the empty tree.
        if "HEAD" in str(error) or "unknown revision" in str(error):
            fallback = ["diff", _EMPTY_TREE, "--", ".", *excludes]
            completed = _run_git(project_path, fallback, timeout=15)
        else:
            raise

    files: list[str] = []
    excluded: list[str] = []
    kept: list[str] = []
    for path, segment in _diff_segments(completed.stdout or ""):
        if _is_excluded(path):
            if path not in excluded:
                excluded.append(path)
            continue
        files.append(path)
        kept.append(segment)

    try:
        summary = _status_summary(project_path)
    except RuntimeError:
        summary = {"changed": []}
    for entry in summary.get("changed") or []:
        path = str(entry.get("path") or "")
        if path and _is_excluded(path) and path not in excluded:
            excluded.append(path)

    text = "".join(kept)
    truncated = len(text) > limit
    if truncated:
        text = text[:limit]
        if text and not text.endswith("\n"):
            text += "\n"
        text += "[diff truncated]\n"
    return {
        "text": text,
        "truncated": truncated,
        "files": files,
        "excluded": excluded,
    }


__all__ = [
    "git_diff_text",
    "git_status_summary",
]
