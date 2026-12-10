"""Launch installed agent CLIs as child processes with an in-memory registry.

Approval gating lives in the server layer; this module is dumb. It validates
its arguments, spawns with shell=False and cwd set to the project directory,
and logs child output beside the database file. Processes are never spawned
through a shell.
"""

from __future__ import annotations

import subprocess
import threading
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .compat import AGENT_SPECS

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


def _public(record: dict[str, Any]) -> dict[str, Any]:
    return dict(record["session"])


def launch_agent_session(
    agent: str,
    project_dir: str | Path,
    prompt: str,
    db_path: str | Path | None = None,
    popen_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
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
    session: dict[str, Any] = {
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
    return dict(session)


def get_session(session_id: str) -> dict[str, Any]:
    """Return a copy of one session dict, raising KeyError when unknown."""
    key = str(session_id)
    with _SESSIONS_LOCK:
        record = _SESSIONS.get(key)
        if record is None:
            raise KeyError(key)
        return _public(record)


def list_sessions() -> list[dict[str, Any]]:
    """Return copies of all known session dicts."""
    with _SESSIONS_LOCK:
        return [_public(record) for record in _SESSIONS.values()]


def stop_session(session_id: str) -> dict[str, Any]:
    """Terminate a launched session, waiting briefly before killing it."""
    key = str(session_id)
    with _SESSIONS_LOCK:
        record = _SESSIONS.get(key)
        if record is None:
            raise KeyError(key)
        if record["session"].get("status") == "stopped":
            return _public(record)
        process = record["process"]
        log_handle = record.get("log_handle")

    try:
        process.terminate()
    except Exception:  # noqa: BLE001 - a dead child is already stopped
        pass
    try:
        process.wait(timeout=5)
    except (subprocess.TimeoutExpired, TimeoutError):
        try:
            process.kill()
        except Exception:  # noqa: BLE001 - best effort kill
            pass
        try:
            process.wait(timeout=5)
        except Exception:  # noqa: BLE001 - best effort wait after kill
            pass
    except TypeError:
        try:
            process.wait()
        except Exception:  # noqa: BLE001 - best effort wait
            pass
    except Exception:  # noqa: BLE001 - best effort wait
        pass

    if log_handle is not None:
        try:
            log_handle.close()
        except Exception:  # noqa: BLE001 - closing a log must not fail a stop
            pass

    with _SESSIONS_LOCK:
        record["session"]["status"] = "stopped"
        record["log_handle"] = None
        return _public(record)


# Friendly aliases; the server and tests may refer to spawning by either name.
spawn = launch_agent_session
launch_session = launch_agent_session

__all__ = [
    "LAUNCHABLE",
    "get_session",
    "launch_agent_session",
    "launch_session",
    "list_sessions",
    "spawn",
    "stop_session",
]
