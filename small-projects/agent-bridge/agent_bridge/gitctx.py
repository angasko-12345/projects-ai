"""Bounded git context for a project directory (status and diff).

Pure-ish subprocess wrapper: every call is a fixed argv list with
``shell=False`` and a short timeout. Lockfiles, binaries, and sensitive
files (``.env``, keys, tokens, secrets) are excluded from diffs both by
pathspec magic before the diff runs and by a post-filter over the diff
hunks afterwards, so a renamed lockfile never leaks into a patch board.
"""

from __future__ import annotations

import fnmatch
import os
import queue
import shutil
import subprocess
import threading
import time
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
    if project_dir is None or (
        isinstance(project_dir, str) and not project_dir.strip()
    ):
        raise ValueError("project_dir is required")
    path = Path(project_dir)
    if not str(path).strip():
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


def _git_env() -> dict[str, str]:
    """Sanitized git environment: no inherited GIT_* redirection.

    Dropping every GIT_* variable prevents a poisoned parent env
    (GIT_DIR, GIT_WORK_TREE, GIT_EXTERNAL_DIFF, GIT_CONFIG_COUNT and
    KEY/VALUE pairs, GIT_SSH_COMMAND, and friends) from retargeting
    git at another repository or at repo/env-controlled commands.
    Only the pager and prompt settings are re-added, pinned safe.
    """
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith("GIT_")
    }
    env["GIT_PAGER"] = "cat"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _git_argv(project_path: Path, args: list[str]) -> list[str]:
    """Fixed git argv with repo-config command execution disabled.

    ``--no-pager`` plus `-c` overrides neutralize repo-controlled
    pager, external diff, credential helper, and fsmonitor settings
    even if a parent environment or repo config tries to set them;
    diff callers additionally pass --no-ext-diff/--no-textconv.
    """
    return [
        _git_exe(),
        "-C",
        str(project_path),
        "--no-pager",
        "-c",
        "core.pager=cat",
        "-c",
        "diff.external=",
        "-c",
        "credential.helper=",
        "-c",
        "core.fsmonitor=false",
        *args,
    ]


def _run_git(project_path: Path, args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    try:
        completed = subprocess.run(
            _git_argv(project_path, args),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
            env=_git_env(),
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


_DIFF_STREAM_SLACK_CHARS = 65536
_DIFF_TIMEOUT_SECONDS = 60.0


def _terminate_git_process(process: Any) -> None:
    """Best-effort bounded tree termination for a git child."""
    try:
        if process.poll() is not None:
            return
    except Exception:  # noqa: BLE001 - fall through to termination attempts
        pass
    pid = getattr(process, "pid", None)
    if os.name == "nt" and pid:
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                timeout=5,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except Exception:  # noqa: BLE001 - fall back to terminate/kill
            pass
        try:
            process.wait(timeout=2)
            return
        except Exception:  # noqa: BLE001 - fall through
            pass
    for action in ("terminate", "kill"):
        try:
            getattr(process, action)()
        except Exception:  # noqa: BLE001 - best effort
            return
        try:
            process.wait(timeout=2)
            return
        except Exception:  # noqa: BLE001 - try the next action
            continue


def _stream_git_diff(
    project_path: Path, args: list[str], limit: int, timeout: float = _DIFF_TIMEOUT_SECONDS
) -> dict[str, Any]:
    """Stream a git diff, storing at most ``limit`` kept characters.

    Total stdout read is capped at ``limit + 64KB``; past the cap the
    child tree is terminated and the result is marked truncated, so
    memory stays bounded no matter how large the underlying diff is.
    A monotonic deadline bounds wall time even if the child goes
    silent with the pipes open.
    """
    try:
        process = subprocess.Popen(
            _git_argv(project_path, args),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            env=_git_env(),
        )
    except OSError as error:
        raise RuntimeError(f"git command failed: {error}") from error

    line_queue: queue.Queue[Any] = queue.Queue(maxsize=512)

    def _reader() -> None:
        try:
            if process.stdout is not None:
                for line in process.stdout:
                    line_queue.put(line)
        except (OSError, ValueError):
            pass
        finally:
            try:
                line_queue.put(None)
            except Exception:  # noqa: BLE001 - queue may be abandoned
                pass

    stderr_parts: list[str] = []
    stderr_stored = 0

    def _stderr_reader() -> None:
        nonlocal stderr_stored
        try:
            stream = process.stderr
            if stream is None:
                return
            while True:
                chunk = stream.read(8192)
                if not chunk:
                    break
                if stderr_stored < 65536:
                    piece = str(chunk)[: 65536 - stderr_stored]
                    stderr_parts.append(piece)
                    stderr_stored += len(piece)
        except (OSError, ValueError):
            pass

    reader_thread = threading.Thread(
        target=_reader, daemon=True, name="agent-bridge-git-diff-reader"
    )
    stderr_thread = threading.Thread(
        target=_stderr_reader, daemon=True, name="agent-bridge-git-diff-stderr"
    )
    reader_thread.start()
    stderr_thread.start()

    cap = int(limit) + _DIFF_STREAM_SLACK_CHARS
    deadline = time.monotonic() + float(timeout)
    total_read = 0
    kept_total = 0
    kept_parts: list[str] = []
    kept_len = 0
    truncated = False
    timed_out = False
    cap_hit = False
    files: list[str] = []
    excluded: list[str] = []
    current_path: str | None = None
    current_kept = False

    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            break
        try:
            item = line_queue.get(timeout=min(0.25, remaining))
        except queue.Empty:
            continue
        if item is None:
            break
        line = str(item)
        total_read += len(line)
        if line.startswith("diff --git "):
            parts = line.strip().split()
            target = parts[-1] if parts else ""
            if target.startswith("b/"):
                target = target[2:]
            current_path = _unquote_path(target)
            current_kept = not _is_excluded(current_path)
            if current_kept:
                files.append(current_path)
            elif current_path not in excluded:
                excluded.append(current_path)
        if current_path is not None and current_kept:
            kept_total += len(line)
            if kept_len < limit:
                piece = line[: limit - kept_len]
                kept_parts.append(piece)
                kept_len += len(piece)
        if kept_total > limit:
            truncated = True
        if total_read > cap:
            truncated = True
            cap_hit = True
            break

    if timed_out or cap_hit:
        _terminate_git_process(process)
        drain_deadline = time.monotonic() + 1.0
        while time.monotonic() < drain_deadline:
            try:
                drained = line_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if drained is None:
                break
    else:
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _terminate_git_process(process)
            timed_out = True
        except Exception:  # noqa: BLE001 - poll below reports the code
            pass
    reader_thread.join(timeout=1)
    stderr_thread.join(timeout=1)
    for stream in (getattr(process, "stdout", None), getattr(process, "stderr", None)):
        if stream is not None:
            try:
                stream.close()
            except Exception:  # noqa: BLE001 - closing pipes is best effort
                pass

    if timed_out:
        raise RuntimeError(f"git diff timed out after {timeout:g}s")
    if not cap_hit:
        code = getattr(process, "returncode", None)
        if code is None:
            try:
                code = process.poll()
            except Exception:  # noqa: BLE001 - treat as success below
                code = 0
        if code:
            stderr_text = "".join(stderr_parts)
            if "not a git repository" in stderr_text.lower():
                raise RuntimeError("not a git repository")
            detail = stderr_text.strip().splitlines()[0][:300] if stderr_text.strip() else ""
            raise RuntimeError(
                f"git command failed: {detail}" if detail else "git command failed"
            )

    text = "".join(kept_parts)
    if truncated:
        if text and not text.endswith("\n"):
            text += "\n"
        text += "[diff truncated]\n"
    return {
        "text": text,
        "truncated": truncated,
        "files": files,
        "excluded": excluded,
    }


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
    # Streamed and capped in _stream_git_diff (limit + 64KB read cap,
    # 60s deadline): no external diff/textconv tools run.
    args = ["diff", "--no-ext-diff", "--no-textconv", "HEAD", "--", ".", *excludes]
    try:
        streamed = _stream_git_diff(project_path, args, limit)
    except RuntimeError as error:
        # A brand-new repo has no HEAD yet; diff against the empty tree.
        if "HEAD" in str(error) or "unknown revision" in str(error):
            fallback = [
                "diff", "--no-ext-diff", "--no-textconv", _EMPTY_TREE,
                "--", ".", *excludes,
            ]
            streamed = _stream_git_diff(project_path, fallback, limit)
        else:
            raise

    files = list(streamed["files"])
    excluded = list(streamed["excluded"])
    try:
        summary = _status_summary(project_path)
    except RuntimeError:
        summary = {"changed": []}
    for entry in summary.get("changed") or []:
        path = str(entry.get("path") or "")
        if path and _is_excluded(path) and path not in excluded:
            excluded.append(path)

    return {
        "text": streamed["text"],
        "truncated": streamed["truncated"],
        "files": files,
        "excluded": excluded,
    }


__all__ = [
    "git_diff_text",
    "git_status_summary",
]
