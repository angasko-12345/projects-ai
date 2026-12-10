"""Launch installed agent CLIs as child processes with an in-memory registry.

Approval gating lives in the server layer; this module is dumb. It validates
its arguments, spawns with shell=False and cwd set to the project directory,
and logs child output beside the database file. Processes are never spawned
through a shell.
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NotRequired, TypedDict

from .compat import AGENT_SPECS

logger = logging.getLogger(__name__)


class AgentSession(TypedDict):
    """Session dict returned by the launcher public functions."""

    session_id: str
    agent: str
    pid: Any
    command: list[str]
    started_at: str
    status: str
    project_dir: str
    log_path: str
    error: NotRequired[str]
    exit_code: NotRequired[Any]
    returncode: NotRequired[Any]


LAUNCHABLE: dict[str, dict[str, Any]] = {
    str(spec["name"]): {
        "binary": str(spec["launch"].get("binary") or spec["name"]),
        "args": [str(part) for part in (spec["launch"].get("args") or [])],
    }
    for spec in AGENT_SPECS
    if isinstance(spec.get("launch"), dict)
}

_SESSIONS: dict[str, dict[str, Any]] = {}
_SESSIONS_LOCK = threading.Lock()


def _posix(value: Any) -> str:
    return Path(str(value).replace("\\", "/")).as_posix()


def _public(record: dict[str, Any]) -> AgentSession:
    return dict(record["session"])


def _process_dead(process: Any) -> bool:
    poll = getattr(process, "poll", None)
    if callable(poll):
        try:
            return poll() is not None
        except Exception:  # noqa: BLE001 - a broken poll is treated as unknown
            logger.warning("could not poll launched process", exc_info=True)
            return False
    return False


def _reap_record(record: dict[str, Any]) -> bool:
    """Reap a naturally exited session. Caller holds ``_SESSIONS_LOCK``.

    Polls the child without blocking (a process that already exited
    reports its code immediately); on exit it releases the process
    handle via ``wait()``, closes the log handle, and records
    status ``exited`` plus the exit code. Returns True when reaped.
    """
    session = record.get("session") or {}
    if session.get("status") != "running":
        return False
    process = record.get("process")
    poll = getattr(process, "poll", None)
    if not callable(poll):
        return False
    try:
        code = poll()
    except Exception:  # noqa: BLE001 - a broken poll stays running
        logger.warning("could not poll launched process", exc_info=True)
        return False
    if code is None:
        return False
    wait = getattr(process, "wait", None)
    if callable(wait):
        try:
            try:
                waited = wait(timeout=0)
            except TypeError:
                waited = wait()
            if isinstance(waited, int) and not isinstance(waited, bool):
                code = waited
        except Exception:  # noqa: BLE001 - poll already confirmed exit
            pass
    session["status"] = "exited"
    session["exit_code"] = code
    session["returncode"] = code
    session.pop("error", None)
    handle = record.get("log_handle")
    record["log_handle"] = None
    if handle is not None:
        try:
            handle.close()
        except Exception:  # noqa: BLE001 - closing a log must not fail a reap
            logger.warning("closing launch log on reap failed", exc_info=True)
    return True


def _terminate_tree(process: Any) -> bool:
    """Terminate a process tree on Windows; fall back to terminate/kill.

    Returns True only when the process is confirmed dead afterwards.
    """
    pid = getattr(process, "pid", None)
    if os.name == "nt" and isinstance(process, subprocess.Popen) and pid:
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                timeout=10,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except Exception:  # noqa: BLE001 - fall back to plain termination
            logger.warning("taskkill failed for pid %s", pid, exc_info=True)
        else:
            try:
                process.wait(timeout=5)
            except Exception:  # noqa: BLE001 - checked by poll below
                pass
            if _process_dead(process):
                return True
    try:
        process.terminate()
    except Exception:  # noqa: BLE001 - a dead child is already stopped
        logger.warning("terminate failed for launched process", exc_info=True)
    try:
        process.wait(timeout=5)
        return _process_dead(process) or not callable(getattr(process, "poll", None))
    except (subprocess.TimeoutExpired, TimeoutError):
        pass
    except TypeError:
        try:
            process.wait()
        except Exception:  # noqa: BLE001 - best effort wait
            logger.warning("wait failed for launched process", exc_info=True)
        return _process_dead(process)
    except Exception:  # noqa: BLE001 - best effort wait
        logger.warning("wait failed for launched process", exc_info=True)
        return _process_dead(process)
    try:
        process.kill()
    except Exception:  # noqa: BLE001 - best effort kill
        logger.warning("kill failed for launched process", exc_info=True)
    try:
        process.wait(timeout=5)
    except Exception:  # noqa: BLE001 - best effort wait after kill
        logger.warning("wait after kill failed for launched process", exc_info=True)
    return _process_dead(process)


def launch_agent_session(
    agent: str,
    project_dir: str | Path,
    prompt: str,
    db_path: str | Path | None = None,
    popen_fn: Callable[..., Any] | None = None,
) -> AgentSession:
    """Spawn one launchable agent CLI and return its session dict."""
    agent_name = str(agent or "").strip()
    launch = LAUNCHABLE.get(agent_name)
    if launch is None:
        raise ValueError(f"agent {agent_name!r} is not launchable")
    prompt_text = str(prompt or "")
    if not prompt_text.strip():
        raise ValueError("prompt is required")
    project_path = Path(project_dir) if project_dir is not None else Path("")
    if not project_path.exists() or not project_path.is_dir():
        raise ValueError(f"project_dir {project_path.as_posix()} is not a directory")

    session_id = uuid.uuid4().hex
    if db_path is not None and str(db_path) != ":memory:":
        log_dir = Path(db_path).expanduser().parent
    else:
        log_dir = Path("agent-bridge.db").parent
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"launch-{session_id}.log"

    binary = str(launch.get("binary") or agent_name)
    launch_args = [str(part) for part in (launch.get("args") or [])]
    command = [binary, *launch_args, prompt_text]

    log_handle = open(log_path, "wb")  # noqa: SIM115 - kept open for the child
    try:
        popen = popen_fn if popen_fn is not None else subprocess.Popen
        process = popen(
            command,
            cwd=str(project_path),
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            shell=False,
        )
    except BaseException:
        log_handle.close()
        raise

    started_at = (
        datetime.now(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    session: AgentSession = {
        "session_id": session_id,
        "agent": agent_name,
        "pid": getattr(process, "pid", None),
        "command": list(command),
        "started_at": started_at,
        "status": "running",
        "project_dir": _posix(project_path),
        "log_path": _posix(log_path),
    }
    record: dict[str, Any] = {
        "session": session,
        "process": process,
        "log_handle": log_handle,
        "log_path": log_path,
    }
    with _SESSIONS_LOCK:
        _SESSIONS[session_id] = record
        for key, item in list(_SESSIONS.items()):
            if key != session_id:
                _reap_record(item)
        while len(_SESSIONS) > 100:
            oldest_stopped = next(
                (
                    key
                    for key, item in _SESSIONS.items()
                    if key != session_id
                    and item.get("session", {}).get("status") in ("stopped", "exited")
                ),
                None,
            )
            if oldest_stopped is None:
                break
            _SESSIONS.pop(oldest_stopped, None)
    return dict(session)


def get_session(session_id: str) -> AgentSession:
    """Return a copy of one session dict, raising KeyError when unknown."""
    key = str(session_id)
    with _SESSIONS_LOCK:
        record = _SESSIONS.get(key)
        if record is None:
            raise KeyError(key)
        _reap_record(record)
        return _public(record)


def read_session_output(session_id: str, max_chars: int = 8000) -> dict[str, Any]:
    """Return ``{text, status}`` with the tail of a session log file.

    Reads at most the last 32 KB of the log (seek from end) and then the
    last ``max_chars`` characters of that tail. Unknown session raises
    KeyError, consistent with ``get_session``.
    """
    key = str(session_id)
    with _SESSIONS_LOCK:
        record = _SESSIONS.get(key)
        if record is None:
            raise KeyError(key)
        _reap_record(record)
        status = str(record["session"].get("status") or "")
        exit_code = record["session"].get("exit_code")
        log_path = record.get("log_path") or record["session"].get("log_path")
    limit = max(0, int(max_chars)) if max_chars is not None else 8000
    text = ""
    if log_path is not None and limit > 0:
        try:
            with open(log_path, "rb") as handle:
                handle.seek(0, 2)
                size = handle.tell()
                handle.seek(max(0, size - 32768))
                raw = handle.read()
            text = raw.decode("utf-8", errors="replace")[-limit:]
        except OSError:
            logger.warning("could not read launch log for session %s", key, exc_info=True)
            text = ""
    return {"text": text, "status": status, "exit_code": exit_code}


def list_sessions() -> list[AgentSession]:
    """Return copies of all known session dicts."""
    with _SESSIONS_LOCK:
        for record in list(_SESSIONS.values()):
            _reap_record(record)
        return [_public(record) for record in _SESSIONS.values()]


def stop_session(session_id: str) -> AgentSession:
    """Terminate a launched session, waiting briefly before killing it."""
    key = str(session_id)
    with _SESSIONS_LOCK:
        record = _SESSIONS.get(key)
        if record is None:
            raise KeyError(key)
        if record["session"].get("status") == "stopped":
            return _public(record)
        if _reap_record(record) or record["session"].get("status") == "exited":
            return _public(record)
        process = record["process"]
        log_handle = record.get("log_handle")

    terminated_ok = _terminate_tree(process)

    if log_handle is not None:
        try:
            log_handle.close()
        except Exception:  # noqa: BLE001 - closing a log must not fail a stop
            logger.warning("closing launch log failed", exc_info=True)

    with _SESSIONS_LOCK:
        if terminated_ok:
            record["session"]["status"] = "stopped"
            record["session"].pop("error", None)
            record["log_handle"] = None
        else:
            record["session"]["status"] = "stop_failed"
            record["session"]["error"] = "process did not exit after termination attempts"
            logger.warning(
                "stop_session could not confirm process exit for %s", key
            )
        return _public(record)


# Friendly aliases; the server and tests may refer to spawning by either name.
spawn = launch_agent_session
launch_session = launch_agent_session

__all__ = [
    "AgentSession",
    "LAUNCHABLE",
    "get_session",
    "launch_agent_session",
    "launch_session",
    "list_sessions",
    "read_session_output",
    "spawn",
    "stop_session",
]
