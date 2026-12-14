"""Handoff generation: turn the newest local session into a markdown brief.

A handoff brief is assembled from two credential-free local sources:

* the tracker DB (via :mod:`token_tracker.limits`) for the usage line, and
* the newest session file/database for a source (found by the same
  ``find_*`` locations the collectors use), parsed read-only for the
  original task, recent turns, files touched, and open TODOs.

This module never reads credential/auth files. SQLite sources are opened
with ``mode=ro``. It imports no PySide6: the ``handoff`` CLI command is
headless. Transcript parsers are tolerant by design — malformed lines or
rows are skipped, and a source with no readable text yields ``None``
(the caller renders that as ``transcript: unavailable for <source>``)
unless a working directory is known, in which case a metadata-only
transcript is returned — never a fabricated conversation.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .limits import (
    Account,
    WindowUsage,
    known_sources,
    normalize_now,
    source_totals,
    usage_in_window,
)
from .model import parse_timestamp


class HandoffError(ValueError):
    """A handoff cannot be built for the requested target."""


@dataclass
class Transcript:
    cwd: str | None = None
    first_user: str | None = None
    turns: list[tuple[str, str]] = field(default_factory=list)
    files_touched: list[str] = field(default_factory=list)
    last_assistant_todos: list[str] = field(default_factory=list)
    session_ref: str = ""
    note: str | None = None


@dataclass
class HandoffTarget:
    source: str
    account_name: str | None = None
    match_path: str | None = None
    session_dir: str | None = None
    account: Account | None = None


# --------------------------------------------------------------- target/source


def _registry_entries() -> list:
    from . import collectors

    try:
        return list(collectors.REGISTRY)
    except Exception:
        return []


def _registry_entry(source: str):
    for entry in _registry_entries():
        if getattr(entry, "source", None) == source:
            return entry
    return None


def resolve_target(
    accounts: list[Account] | None,
    *,
    account_name: str | None = None,
    source: str | None = None,
    match_path: str | None = None,
    session_dir: str | None = None,
) -> HandoffTarget:
    """Resolve ``--account`` XOR ``--source`` into a HandoffTarget."""
    if bool(account_name) == bool(source):
        raise HandoffError("exactly one of account_name and source must be given")
    account_list = list(accounts) if accounts else []
    if account_name:
        for account in account_list:
            if getattr(account, "name", None) == account_name:
                return HandoffTarget(
                    source=account.tool,
                    account_name=account.name,
                    match_path=match_path if match_path is not None else account.match_path,
                    session_dir=session_dir if session_dir is not None else account.session_dir,
                    account=account,
                )
        if not account_list:
            raise HandoffError(f"unknown account {account_name!r}: no accounts configured")
        names = ", ".join(str(getattr(a, "name", "")) for a in account_list)
        raise HandoffError(f"unknown account {account_name!r}; configured accounts: {names}")
    valid = known_sources()
    if source not in valid:
        raise HandoffError(f"unknown source {source!r}; valid sources: {', '.join(valid)}")
    return HandoffTarget(
        source=source,
        account_name=None,
        match_path=match_path,
        session_dir=session_dir,
        account=None,
    )


def detect_sources() -> list[str]:
    """Sources (REGISTRY order) whose find() locates an existing path."""
    found: list[str] = []
    for entry in _registry_entries():
        finder = getattr(entry, "find", None)
        if finder is None:
            continue
        try:
            path = finder()
        except Exception:
            continue
        if path is None:
            continue
        try:
            if Path(path).exists():
                found.append(entry.source)
        except OSError:
            continue
    return found


# --------------------------------------------------------------- newest session

_DB_FILENAMES = {
    "opencode": "opencode.db",
    "kilo": "kilo.db",
    "hermes": "state.db",
}
_FILE_PATTERNS = {
    "claude": ("*.jsonl",),
    "pi": ("*.jsonl",),
    "omp": ("*.jsonl",),
    # NOTE: collectors._codex_rollout_files(root) also scans the sibling
    # sessions/archived_sessions directory *outside* the passed root. That
    # escaping contradicts the boundary rule below (never read outside the
    # root), so codex is scoped to rollout files under the root itself.
    "codex": ("rollout-*.jsonl",),
    "copilot": ("events.jsonl",),
    "cline": ("*.messages.json",),
    "dsh": ("*.jsonl.zstd", "*.jsonl"),
}


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _first_within_root(root: Path, candidates: list[Path]) -> Path | None:
    """Newest candidate whose resolved path stays inside the resolved root."""
    ordered = sorted(candidates, key=lambda p: (_mtime(p), p.name, str(p)), reverse=True)
    for candidate in ordered:
        if _within_root(root, candidate):
            return candidate
    return None


def _within_root(root: Path, candidate: Path) -> bool:
    try:
        resolved_root = root.resolve()
        resolved_candidate = candidate.resolve()
    except (OSError, RuntimeError):
        return False
    if root.is_file():
        return resolved_candidate == resolved_root
    try:
        resolved_candidate.relative_to(resolved_root)
    except ValueError:
        return False
    return True


def _db_candidates(root: Path, source: str) -> list[Path]:
    known = _DB_FILENAMES.get(source)
    try:
        if known:
            candidates: list[Path] = []
            direct = root / known
            if direct.is_file():
                candidates.append(direct)
            for path in root.rglob(known):
                if path.is_file() and path not in candidates:
                    candidates.append(path)
            if candidates:
                return candidates
        databases = [p for p in root.rglob("*.db") if p.is_file()]
    except OSError:
        return []
    if len(databases) == 1:
        return databases
    return []


def newest_session(source: str, session_dir: str | Path | None = None) -> Path | None:
    """Newest session file (or DB file) for a source under its root.

    Raises HandoffError for a source not in known_sources(). Candidates are
    tried newest-first; a candidate whose resolved path escapes the resolved
    root (e.g. a symlink) is skipped rather than followed, and the first
    inside-root candidate is returned.
    """
    valid = known_sources()
    if source not in valid:
        raise HandoffError(f"unknown source {source!r}; valid sources: {', '.join(valid)}")
    try:
        if session_dir is not None:
            root = Path(session_dir)
        else:
            entry = _registry_entry(source)
            finder = getattr(entry, "find", None) if entry is not None else None
            if finder is None:
                return None
            try:
                found = finder()
            except Exception:
                return None
            if found is None:
                return None
            root = Path(found)
        if not root.exists():
            return None
        if root.is_file():
            return root if _within_root(root, root) else None
        if not root.is_dir():
            return None
        if source in _DB_FILENAMES:
            return _first_within_root(root, _db_candidates(root, source))
        elif source in _FILE_PATTERNS:
            try:
                matches: list[Path] = []
                for pattern in _FILE_PATTERNS[source]:
                    matches.extend(p for p in root.rglob(pattern) if p.is_file())
            except OSError:
                return None
            # Dedupe (patterns could overlap in principle) preserving order.
            seen: set[str] = set()
            unique: list[Path] = []
            for path in matches:
                key = str(path)
                if key not in seen:
                    seen.add(key)
                    unique.append(path)
            return _first_within_root(root, unique)
        else:
            return None
    except HandoffError:
        raise
    except (OSError, RuntimeError, ValueError):
        return None


# --------------------------------------------------------------- text extraction

_TOOL_BLOCK_TYPES = {
    "tool_use",
    "toolcall",
    "tool_call",
    "function_call",
    "custom_tool_call",
    "tool_result",
    "toolresult",
    "thinking",
    "reasoning",
}
_FILE_KEYS = ("file_path", "path", "filePath", "filepath", "target_file")
_ARG_KEYS = ("arguments", "input", "args", "parameters")


def _maybe_json(value: object) -> object:
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("{") or text.startswith("["):
            try:
                return json.loads(text)
            except ValueError:
                return None
    return None


def _extract_text(value: object) -> str:
    """Narrative text from str / list-of-blocks / {text|content} shapes."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        parts = [_extract_text(item) for item in value]
        return "\n".join(part for part in parts if part.strip())
    if isinstance(value, dict):
        block_type = value.get("type")
        if isinstance(block_type, str) and block_type.lower() in _TOOL_BLOCK_TYPES:
            return ""
        text = value.get("text")
        if isinstance(text, str):
            return text
        if "content" in value:
            return _extract_text(value.get("content"))
        input_text = value.get("input_text")
        if isinstance(input_text, str):
            return input_text
        return ""
    return ""


def _generic_text(value: object) -> str:
    """Tolerant text search through message/content/text/data nesting."""
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        parts = [_generic_text(item) for item in value]
        return "\n".join(part for part in parts if part.strip())
    if isinstance(value, dict):
        direct = _extract_text(value)
        if direct.strip():
            return direct
        for key in ("message", "content", "text", "data", "payload"):
            if key in value:
                found = _generic_text(value.get(key))
                if found.strip():
                    return found
        return ""
    return ""


def _text_from_fields(container: dict) -> str:
    for key in ("content", "text", "message"):
        if key not in container:
            continue
        value = container.get(key)
        text = _generic_text(value) if key == "message" else _extract_text(value)
        if text.strip():
            return text
    return ""


def _normalize_role(role: object) -> str | None:
    if not isinstance(role, str) or not role.strip():
        return None
    lowered = role.strip().lower()
    if lowered in ("user", "human"):
        return "user"
    if lowered in ("assistant", "agent", "model"):
        return "assistant"
    return lowered


def _add_turn(turns: list[tuple[str, str]], role: object, text: object) -> None:
    normalized = _normalize_role(role)
    if normalized not in ("user", "assistant"):
        return
    if not isinstance(text, str):
        text = _extract_text(text) if text is not None else ""
        if not isinstance(text, str):
            text = str(text)
    cleaned = text.strip()
    if cleaned:
        turns.append((normalized, cleaned))


def _add_file(files: list[str], seen: set[str], value: object) -> None:
    if len(files) >= 50:
        return
    if isinstance(value, str) and value.strip() and value not in seen:
        seen.add(value)
        files.append(value)


def _collect_file_keys(value: object, files: list[str], seen: set[str]) -> None:
    if len(files) >= 50:
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _FILE_KEYS:
                if isinstance(item, str):
                    _add_file(files, seen, item)
                else:
                    _collect_file_keys(item, files, seen)
            elif key in _ARG_KEYS and isinstance(item, str):
                parsed = _maybe_json(item)
                if isinstance(parsed, (dict, list)):
                    _collect_file_keys(parsed, files, seen)
            elif isinstance(item, (dict, list)):
                _collect_file_keys(item, files, seen)
            elif isinstance(item, str) and key in _ARG_KEYS:
                _collect_file_keys(item, files, seen)
    elif isinstance(value, list):
        for item in value:
            _collect_file_keys(item, files, seen)
    elif isinstance(value, str):
        parsed = _maybe_json(value)
        if isinstance(parsed, (dict, list)):
            _collect_file_keys(parsed, files, seen)


def _scan_files(value: object, files: list[str], seen: set[str]) -> None:
    """Collect file paths from tool blocks and arguments/input payloads."""
    if len(files) >= 50:
        return
    if isinstance(value, dict):
        block_type = value.get("type")
        is_tool = (isinstance(block_type, str) and block_type.lower() in _TOOL_BLOCK_TYPES) or (
            isinstance(value.get("tool"), str)
            and any(k in value for k in ("state", "input", "arguments", "args"))
        )
        if is_tool:
            _collect_file_keys(value, files, seen)
            return
        for key, item in value.items():
            if key in _ARG_KEYS:
                _collect_file_keys(item, files, seen)
            else:
                _scan_files(item, files, seen)
    elif isinstance(value, list):
        for item in value:
            _scan_files(item, files, seen)
    elif isinstance(value, str):
        parsed = _maybe_json(value)
        if isinstance(parsed, (dict, list)):
            _collect_file_keys(parsed, files, seen)


def _extract_todos(text: object) -> list[str]:
    """TODO lines, unchecked boxes, and 'Next steps:' list items from a text.

    Original lines are preserved (only surrounding whitespace is stripped),
    so a leading ``- ``/``* `` bullet and ``[ ]`` checkbox are kept.
    """
    if not isinstance(text, str) or not text.strip():
        return []
    todos: list[str] = []
    in_next_steps = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # 'Next steps:' header detection (markdown decorations tolerated).
        header_candidate = line.lstrip("#").strip().lstrip("-*").strip()
        lowered = header_candidate.lower()
        if lowered.startswith("next steps"):
            after = header_candidate[len("next steps") :].lstrip().lstrip("*")
            if not after or after.startswith(":"):
                rest = after[1:].strip() if after.startswith(":") else ""
                rest = rest.strip("*").strip().lstrip(":").strip()
                if rest:
                    todos.append(rest)
                in_next_steps = True
                continue
        if in_next_steps:
            if line.startswith(("- ", "* ", "- [ ]")):
                todos.append(line)
                continue
            in_next_steps = False
            # fall through: this line may itself be a TODO/checklist line
        if "TODO" in line:
            todos.append(line)
            continue
        if line.startswith("- [ ]"):
            todos.append(line)
            continue
    return todos


_todos_from_text = _extract_todos


def _todos_from_turns(turns: list[tuple[str, str]]) -> list[str]:
    for role, text in reversed(turns or []):
        if _normalize_role(role) == "assistant":
            return _extract_todos(text)
    return []


def _finalize(
    location: Path,
    cwd: str | None,
    turns: list[tuple[str, str]],
    files: list[str],
) -> Transcript | None:
    clean_cwd = cwd if isinstance(cwd, str) and cwd.strip() else None
    if not turns:
        if clean_cwd is None:
            return None
        return Transcript(
            cwd=clean_cwd,
            first_user=None,
            turns=[],
            files_touched=list(files[:50]),
            last_assistant_todos=[],
            session_ref=str(location),
            note="no readable message text in newest session; session metadata only",
        )
    first_user = None
    for role, text in turns:
        if role == "user":
            first_user = text
            break
    return Transcript(
        cwd=clean_cwd,
        first_user=first_user,
        turns=turns,
        files_touched=list(files[:50]),
        last_assistant_todos=_todos_from_turns(turns),
        session_ref=str(location),
        note=None,
    )


def _read_jsonl_objects(location: Path) -> list[dict]:
    try:
        text = location.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return _jsonl_objects_from_text(text)


def _jsonl_objects_from_text(text: str) -> list[dict]:
    objects: list[dict] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except ValueError:
            continue
        if isinstance(obj, dict):
            objects.append(obj)
    return objects


def _read_text(location: Path) -> str:
    try:
        return location.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _first_cwd(current: str | None, value: object) -> str | None:
    if current is None and isinstance(value, str) and value.strip():
        return value
    return current


# --------------------------------------------------------------- per-source parsers


def _extract_claude(location: Path) -> Transcript | None:
    cwd: str | None = None
    turns: list[tuple[str, str]] = []
    files: list[str] = []
    seen: set[str] = set()
    for obj in _read_jsonl_objects(location):
        cwd = _first_cwd(cwd, obj.get("cwd"))
        message = obj.get("message") if isinstance(obj.get("message"), dict) else {}
        record_type = obj.get("type")
        effective = record_type if record_type in ("user", "assistant") else message.get("role")
        if effective == "assistant":
            model = message.get("model") or obj.get("model")
            if model == "<synthetic>":
                continue
            content = message.get("content") if "content" in message else obj.get("content")
            _add_turn(turns, "assistant", _extract_text(content))
            _scan_files(obj, files, seen)
        elif effective == "user":
            if obj.get("isMeta"):
                continue
            content = message.get("content") if "content" in message else obj.get("content")
            _add_turn(turns, "user", _extract_text(content))
            _scan_files(obj, files, seen)
    return _finalize(location, cwd, turns, files)


def _extract_codex(location: Path) -> Transcript | None:
    cwd: str | None = None
    turns: list[tuple[str, str]] = []
    files: list[str] = []
    seen: set[str] = set()
    for obj in _read_jsonl_objects(location):
        kind = obj.get("type")
        payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
        if kind == "session_meta":
            cwd = _first_cwd(cwd, payload.get("cwd"))
            continue
        if kind == "turn_context":
            continue
        if kind == "event_msg":
            payload_type = payload.get("type")
            if payload_type == "user_message":
                _add_turn(turns, "user", _extract_text(payload.get("message")))
            elif payload_type == "agent_message":
                _add_turn(turns, "assistant", _extract_text(payload.get("message")))
            # token_count and other event payloads carry no narrative text.
            continue
        if kind == "response_item":
            payload_type = payload.get("type")
            if payload_type == "message":
                role = payload.get("role") or "assistant"
                _add_turn(turns, role, _extract_text(payload.get("content")))
                _scan_files(payload, files, seen)
            elif payload_type in ("function_call", "custom_tool_call"):
                _scan_files(payload, files, seen)
            continue
    return _finalize(location, cwd, turns, files)


def _extract_pi_omp(location: Path) -> Transcript | None:
    cwd: str | None = None
    turns: list[tuple[str, str]] = []
    files: list[str] = []
    seen: set[str] = set()
    for obj in _read_jsonl_objects(location):
        record_type = obj.get("type")
        if record_type == "session":
            cwd = _first_cwd(cwd, obj.get("cwd"))
            continue
        message = obj.get("message") if isinstance(obj.get("message"), dict) else {}
        is_message = record_type == "message" or (isinstance(message, dict) and "role" in message)
        if not is_message:
            continue
        role = message.get("role") or obj.get("role")
        content = message.get("content") if "content" in message else obj.get("content")
        _add_turn(turns, role, _extract_text(content))
        _scan_files(obj, files, seen)
    return _finalize(location, cwd, turns, files)


def _role_from_copilot_record(obj: dict) -> str | None:
    role = obj.get("role")
    if isinstance(role, str) and role.strip():
        return role
    for key in ("message", "data", "payload"):
        nested = obj.get(key)
        if isinstance(nested, dict) and isinstance(nested.get("role"), str):
            return nested["role"]
    record_type = obj.get("type")
    if isinstance(record_type, str):
        lowered = record_type.lower()
        if "user" in lowered:
            return "user"
        if "assistant" in lowered or "agent" in lowered:
            return "assistant"
        if "system" in lowered:
            return "system"
        if "developer" in lowered:
            return "developer"
    return None


def _extract_copilot(location: Path) -> Transcript | None:
    cwd: str | None = None
    turns: list[tuple[str, str]] = []
    files: list[str] = []
    seen: set[str] = set()
    for obj in _read_jsonl_objects(location):
        if obj.get("type") == "session.shutdown":
            continue
        cwd = _first_cwd(cwd, obj.get("cwd"))
        if cwd is None:
            for key in ("data", "message", "payload"):
                nested = obj.get(key)
                if isinstance(nested, dict):
                    cwd = _first_cwd(cwd, nested.get("cwd"))
        role = _role_from_copilot_record(obj)
        text = _generic_text(obj)
        if text.strip():
            _add_turn(turns, role or "assistant", text)
        _scan_files(obj, files, seen)
    return _finalize(location, cwd, turns, files)


def _cline_companion_cwd(location: Path) -> str | None:
    name = location.name
    suffix = ".messages.json"
    if not name.endswith(suffix):
        return None
    candidate = location.with_name(name[: -len(suffix)] + ".json")
    try:
        if not candidate.is_file() or candidate == location:
            return None
        data = json.loads(candidate.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    if isinstance(data, dict) and isinstance(data.get("cwd"), str) and data["cwd"].strip():
        return data["cwd"]
    return None


def _extract_cline(location: Path) -> Transcript | None:
    text = _read_text(location)
    if not text.strip():
        return None
    try:
        loaded = json.loads(text)
    except ValueError:
        return None
    cwd: str | None = None
    items: list = []
    if isinstance(loaded, dict):
        cwd = _first_cwd(cwd, loaded.get("cwd"))
        messages = loaded.get("messages")
        if isinstance(messages, list):
            items = messages
        elif any(k in loaded for k in ("role", "content", "text", "message")):
            items = [loaded]
    elif isinstance(loaded, list):
        items = loaded
    else:
        return None
    if cwd is None:
        cwd = _cline_companion_cwd(location)
    turns: list[tuple[str, str]] = []
    files: list[str] = []
    seen: set[str] = set()
    for item in items:
        if isinstance(item, str):
            _add_turn(turns, "assistant", item)
            continue
        if not isinstance(item, dict):
            continue
        cwd = _first_cwd(cwd, item.get("cwd"))
        role = item.get("role") or "assistant"
        _add_turn(turns, role, _text_from_fields(item))
        _scan_files(item, files, seen)
    return _finalize(location, cwd, turns, files)


def _extract_dsh(location: Path) -> Transcript | None:
    if location.name.lower().endswith(".zstd"):
        try:
            compressed = location.read_bytes()
        except OSError:
            return None
        try:
            from . import collectors

            decompress = getattr(collectors, "_decompress_zstd", None)
            if decompress is None:
                return None
            text = decompress(compressed)
        except Exception:
            return None
        if not isinstance(text, str):
            text = str(text)
        records = _jsonl_objects_from_text(text)
    else:
        records = _read_jsonl_objects(location)
    cwd: str | None = None
    turns: list[tuple[str, str]] = []
    files: list[str] = []
    seen: set[str] = set()
    for obj in records:
        record_type = obj.get("type") if isinstance(obj.get("type"), str) else ""
        data = obj.get("data") if isinstance(obj.get("data"), dict) else {}
        if record_type == "session":
            cwd = _first_cwd(cwd, data.get("cwd"))
            cwd = _first_cwd(cwd, obj.get("cwd"))
            continue
        cwd = _first_cwd(cwd, data.get("cwd"))
        cwd = _first_cwd(cwd, obj.get("cwd"))
        text = _text_from_fields(data) if data else ""
        if not text.strip():
            text = _text_from_fields(obj)
        if not text.strip():
            text = _generic_text(data) if data else ""
        role = obj.get("role") or data.get("role")
        normalized = _normalize_role(role)
        if normalized in ("user", "assistant"):
            effective = normalized
        elif normalized in ("system", "developer") or (
            normalized is not None and normalized not in ("user", "assistant")
        ):
            effective = None
        elif "user" in record_type.lower():
            effective = "user"
        elif "assistant" in record_type.lower():
            effective = "assistant"
        else:
            effective = "assistant"
        if effective is not None and text.strip():
            _add_turn(turns, effective, text)
        _scan_files(obj, files, seen)
    return _finalize(location, cwd, turns, files)


# --------------------------------------------------------------- SQLite sources


def _open_ro(location: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{location.as_posix()}?mode=ro", uri=True, timeout=10)


def _table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    try:
        rows = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    except sqlite3.Error:
        return []
    columns: list[str] = []
    for row in rows:
        try:
            name = row[1]
        except Exception:
            continue
        if isinstance(name, str):
            columns.append(name)
    return columns


def _sqlite_lookup_cwd(conn: sqlite3.Connection, table: str, key_value: object) -> str | None:
    columns = _table_columns(conn, table)
    if not columns:
        return None
    key_column = None
    for candidate in ("id", "session_id"):
        if candidate in columns:
            key_column = candidate
            break
    value_column = None
    for candidate in ("cwd", "directory", "project", "workspace"):
        if candidate in columns:
            value_column = candidate
            break
    if key_column is None or value_column is None:
        return None
    try:
        row = conn.execute(
            f'SELECT "{value_column}" FROM "{table}" WHERE "{key_column}" = ?',
            (key_value,),
        ).fetchone()
    except sqlite3.Error:
        return None
    if row is not None and isinstance(row[0], str) and row[0].strip():
        return row[0]
    return None


def _sqlite_message_rows(
    conn: sqlite3.Connection, session_id: object
) -> list[tuple[object, object]] | None:
    attempts = [
        (
            "SELECT id,data FROM message WHERE session_id = ? ORDER BY time_created ASC, id ASC",
            True,
        ),
        (
            "SELECT id,data FROM message WHERE session_id = ? ORDER BY time_created ASC",
            True,
        ),
        (
            "SELECT data FROM message WHERE session_id = ? ORDER BY time_created ASC",
            False,
        ),
    ]
    for sql, has_id in attempts:
        try:
            rows = conn.execute(sql, (session_id,)).fetchall()
        except sqlite3.Error:
            continue
        if has_id:
            return [(row[0], row[1]) for row in rows]
        return [(None, row[0]) for row in rows]
    return None


def _part_text(value: object) -> str:
    """Narrative text from one parsed part object ('' for tool/other parts)."""
    if not isinstance(value, dict):
        return ""
    block_type = value.get("type")
    lowered = block_type.lower() if isinstance(block_type, str) else ""
    if lowered in _TOOL_BLOCK_TYPES or lowered == "tool":
        return ""
    if isinstance(value.get("tool"), str) and any(
        key in value for key in ("state", "input", "arguments", "args")
    ):
        return ""
    text = value.get("text")
    if isinstance(text, str):
        return text
    content = value.get("content")
    if isinstance(content, str):
        return content
    if lowered in ("", "text") and content is not None:
        return _extract_text(content)
    return ""


def _texts_from_part_payload(payload: object, *, explicit_column: bool) -> list[str]:
    """Text pieces from one part payload; malformed JSON yields nothing."""
    if isinstance(payload, dict):
        piece = _part_text(payload)
        return [piece] if piece.strip() else []
    if isinstance(payload, list):
        pieces: list[str] = []
        for item in payload:
            pieces.extend(_texts_from_part_payload(item, explicit_column=explicit_column))
        return pieces
    if isinstance(payload, str):
        parsed = _maybe_json(payload)
        if isinstance(parsed, (dict, list)):
            return _texts_from_part_payload(parsed, explicit_column=explicit_column)
        stripped = payload.strip()
        if stripped.startswith(("{", "[")):
            return []
        return [payload] if explicit_column and stripped else []
    return []


def _load_part_table(
    conn: sqlite3.Connection,
    session_id: object,
    message_ids: list[object],
) -> tuple[dict[object, str], list[object]]:
    """Part rows for a session: text by message_id plus raw payloads in order.

    Real OpenCode/Kilo DBs store message text in ``part.data`` while
    ``message.data`` often carries role/metadata only, so callers merge the
    per-message text in when message.data has none. The raw payloads are
    returned separately so the caller can file-scan them after the message
    rows, preserving the previous scan order. A missing table/columns and
    malformed part JSON are tolerated (the row is skipped for text).
    """
    try:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'part'"
        ).fetchone()
    except sqlite3.Error:
        return {}, []
    if not exists:
        return {}, []
    columns = _table_columns(conn, "part")
    if not columns:
        return {}, []
    data_column = None
    for candidate in ("data", "content", "value", "json", "text"):
        if candidate in columns:
            data_column = candidate
            break
    where = ""
    params: list[object] = []
    if "session_id" in columns:
        where = "WHERE session_id = ?"
        params = [session_id]
    elif "message_id" in columns and message_ids:
        placeholders = ", ".join("?" for _ in message_ids)
        where = f"WHERE message_id IN ({placeholders})"
        params = list(message_ids)
    order = ""
    if "time_created" in columns:
        order = "ORDER BY time_created ASC"
        if "id" in columns:
            order += ", id ASC"
    elif "id" in columns:
        order = "ORDER BY id ASC"
    select_columns: list[str] = []
    if "message_id" in columns:
        select_columns.append('"message_id"')
    if data_column is not None:
        select_columns.append(f'"{data_column}"')
    select_sql = ", ".join(select_columns) if select_columns else "*"
    sql = f"SELECT {select_sql} FROM part"
    if where:
        sql += f" {where}"
    if order:
        sql += f" {order}"
    try:
        cursor = conn.execute(sql, params)
        col_names = [desc[0] for desc in cursor.description] if cursor.description else []
        rows = cursor.fetchall()
    except sqlite3.Error:
        return {}, []
    texts: dict[object, list[str]] = {}
    values: list[object] = []
    for row in rows:
        by_name: dict[str, object] = {}
        for name, val in zip(col_names, row, strict=False):
            by_name.setdefault(name, val)
        payloads: list[object] = (
            [by_name.get(data_column)] if data_column is not None else list(row)
        )
        values.extend(payloads)
        message_id_value = by_name.get("message_id")
        if message_id_value is None:
            continue
        for payload in payloads:
            pieces = _texts_from_part_payload(payload, explicit_column=data_column is not None)
            if pieces:
                try:
                    texts.setdefault(message_id_value, []).extend(pieces)
                except TypeError:
                    continue
    joined = {
        message_id: "\n".join(piece for piece in pieces if piece.strip())
        for message_id, pieces in texts.items()
    }
    return {mid: text for mid, text in joined.items() if text.strip()}, values


def _extract_sqlite_messages(location: Path) -> Transcript | None:
    try:
        conn = _open_ro(location)
    except (sqlite3.Error, ValueError, OSError):
        return None
    try:
        try:
            row = conn.execute(
                "SELECT session_id, MAX(time_created) AS latest FROM message "
                "GROUP BY session_id ORDER BY latest DESC, session_id DESC LIMIT 1"
            ).fetchone()
        except sqlite3.Error:
            return None
        if row is None or row[0] is None:
            return None
        session_id = row[0]
        cwd = _sqlite_lookup_cwd(conn, "session", session_id)
        message_rows = _sqlite_message_rows(conn, session_id)
        if message_rows is None:
            return None
        turns: list[tuple[str, str]] = []
        files: list[str] = []
        seen: set[str] = set()
        message_ids = [mid for mid, _data in message_rows if mid is not None]
        part_texts, part_values = _load_part_table(conn, session_id, message_ids)
        for message_id, data_raw in message_rows:
            parsed = data_raw if isinstance(data_raw, dict) else _maybe_json(data_raw)
            if not isinstance(parsed, dict):
                continue
            role = parsed.get("role")
            if not isinstance(role, str) or not role.strip():
                continue
            text = ""
            for key in ("content", "text", "parts"):
                if key in parsed:
                    candidate = _extract_text(parsed.get(key))
                    if candidate.strip():
                        text = candidate
                        break
            if not text.strip() and "message" in parsed:
                text = _generic_text(parsed.get("message"))
            if not text.strip() and message_id is not None:
                # Prefer message.data text when non-empty; only fall back to
                # part-table text so a message present in both is not doubled.
                # (Real OpenCode DBs often store role/metadata only here.)
                text = part_texts.get(message_id, "")
            _add_turn(turns, role, text)
            _scan_files(parsed, files, seen)
        for value in part_values:
            _scan_files(value, files, seen)
        return _finalize(location, cwd, turns, files)
    except sqlite3.Error:
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _extract_hermes(location: Path) -> Transcript | None:
    try:
        conn = _open_ro(location)
    except (sqlite3.Error, ValueError, OSError):
        return None
    try:
        try:
            row = conn.execute(
                "SELECT session_id, MAX(last_seen) AS latest FROM session_model_usage "
                "GROUP BY session_id ORDER BY latest DESC, session_id DESC LIMIT 1"
            ).fetchone()
        except sqlite3.Error:
            return None
        if row is None or row[0] is None:
            return None
        session_id = row[0]
        cwd = _sqlite_lookup_cwd(conn, "sessions", session_id)
        return Transcript(
            cwd=cwd,
            first_user=None,
            turns=[],
            files_touched=[],
            last_assistant_todos=[],
            session_ref=str(location),
            note="no readable message text stored (rollup-only DB); session metadata only",
        )
    except sqlite3.Error:
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def extract_transcript(source: str, location: Path) -> Transcript | None:
    """Parse the newest session location for a source. None if unreadable.

    Raises HandoffError for a source not in known_sources().
    """
    valid = known_sources()
    if source not in valid:
        raise HandoffError(f"unknown source {source!r}; valid sources: {', '.join(valid)}")
    try:
        location_path = Path(location)
        if source in ("opencode", "kilo"):
            return _extract_sqlite_messages(location_path)
        if source == "hermes":
            return _extract_hermes(location_path)
        if source == "claude":
            return _extract_claude(location_path)
        if source == "codex":
            return _extract_codex(location_path)
        if source in ("pi", "omp"):
            return _extract_pi_omp(location_path)
        if source == "copilot":
            return _extract_copilot(location_path)
        if source == "cline":
            return _extract_cline(location_path)
        if source == "dsh":
            return _extract_dsh(location_path)
        return None
    except Exception:
        return None


# --------------------------------------------------------------- git / trimming


def _short_reason(text: object) -> str:
    reason = str(text or "").strip()
    if reason:
        reason = reason.splitlines()[0].strip()
    if not reason:
        reason = "unknown error"
    if len(reason) > 120:
        reason = reason[:120].rstrip()
    return reason


def _git_unavailable(reason: object) -> str:
    return f"git: unavailable ({_short_reason(reason)})"


def git_context(cwd: str | Path | None) -> str:
    """Branch + porcelain summary for a directory. Never raises."""
    if (
        cwd is None
        or (isinstance(cwd, str) and not cwd.strip())
        or (isinstance(cwd, Path) and not str(cwd).strip())
    ):
        return "git: unavailable (no working directory known)"
    cwd_text = str(cwd)
    try:

        def _run_git(args: list[str]):
            return subprocess.run(
                ["git", "-C", cwd_text, *args],
                capture_output=True,
                text=True,
                timeout=5,
            )

        def _first_line(result) -> str:
            text = (getattr(result, "stdout", "") or "").strip()
            if not text:
                return ""
            lines = text.splitlines()
            return lines[0].strip() if lines else ""

        def _reason_of(result) -> str:
            for source in (getattr(result, "stderr", ""), getattr(result, "stdout", "")):
                if source and str(source).strip():
                    useful = [line.strip() for line in str(source).splitlines() if line.strip()]
                    if useful:
                        return _short_reason(useful[0])
            return _short_reason(f"git exited {result.returncode}")

        branch: str | None = None
        first_reason: str | None = None
        # 1) Current branch name (works on an unborn-branch repo).
        show_result = _run_git(["branch", "--show-current"])
        if show_result.returncode == 0 and _first_line(show_result):
            branch = _first_line(show_result)
        else:
            if show_result.returncode != 0 and first_reason is None:
                first_reason = _reason_of(show_result)
            # 2) Abbreviated ref (yields "HEAD" when detached).
            abbrev_result = _run_git(["rev-parse", "--abbrev-ref", "HEAD"])
            abbrev = _first_line(abbrev_result) if abbrev_result.returncode == 0 else ""
            if abbrev and abbrev != "HEAD":
                branch = abbrev
            else:
                if abbrev_result.returncode != 0 and first_reason is None:
                    first_reason = _reason_of(abbrev_result)
                # 3) Detached HEAD: report the short commit id.
                short_result = _run_git(["rev-parse", "--short", "HEAD"])
                short = _first_line(short_result) if short_result.returncode == 0 else ""
                if short:
                    branch = f"detached at {short}"
                elif first_reason is None:
                    first_reason = _reason_of(short_result)
        if branch is None:
            return _git_unavailable(first_reason or "unknown error")
        status_result = subprocess.run(
            ["git", "-C", cwd_text, "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if status_result.returncode != 0:
            reason = _short_reason(
                getattr(status_result, "stderr", "")
                or getattr(status_result, "stdout", "")
                or f"git exited {status_result.returncode}"
            )
            return _git_unavailable(reason)
        changed = [line for line in (status_result.stdout or "").splitlines() if line.strip()]
        if not changed:
            return f"branch: {branch}\nstatus: clean"
        lines = [f"branch: {branch}", f"status: {len(changed)} changed file(s)"]
        lines.extend(f"  {line}" for line in changed[:20])
        return "\n".join(lines)
    except subprocess.TimeoutExpired:
        return "git: unavailable (git timed out)"
    except FileNotFoundError:
        return "git: unavailable (git not found)"
    except Exception as exc:
        return _git_unavailable(str(exc) or type(exc).__name__)


def _trim(text: str, limit: int = 1000) -> str:
    if not isinstance(text, str):
        text = str(text)
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "\n…[trimmed]"


# --------------------------------------------------------------- handoff document


def _fallback_usage(account: Account) -> WindowUsage:
    return WindowUsage(
        account_name=account.name,
        tool=account.tool,
        window=account.window,
        state="no-data",
        window_start=None,
        resets_at=None,
        used_tokens=0,
        used_messages=0,
        limit_tokens=int(getattr(account, "limit_tokens", 0) or 0),
        limit_messages=int(getattr(account, "limit_messages", 0) or 0),
        token_pct=None,
        message_pct=None,
        pct=None,
        warn_percent=float(getattr(account, "warn_percent", 80.0)),
        critical_percent=float(getattr(account, "critical_percent", 95.0)),
        events_total=0,
        limit_is_estimate=True,
    )


def build_handoff_text(conn: sqlite3.Connection, target: HandoffTarget, now: object) -> str:
    """Assemble the markdown handoff for a resolved target.

    Raises HandoffError only when the source is unknown (defensive) or when
    no session location can be found and the target carries no match path
    (in that case there is nothing to anchor the brief to).
    """
    source = getattr(target, "source", None)
    if not isinstance(source, str) or not source or source not in known_sources():
        valid = known_sources()
        raise HandoffError(f"unknown source {source!r}; valid sources: {', '.join(valid)}")
    account = getattr(target, "account", None)
    account_name = getattr(target, "account_name", None) or getattr(account, "name", None)
    match_path = getattr(target, "match_path", None)
    session_dir = getattr(target, "session_dir", None)

    try:
        location = newest_session(source, session_dir)
    except Exception:
        location = None
    if location is None and not match_path:
        raise HandoffError(f"no session found for {source} and no match path configured")

    now_dt = normalize_now(now)
    generated = parse_timestamp(now_dt)
    window_text = (
        str(account.window)
        if account is not None and getattr(account, "window", None)
        else "not configured"
    )

    if account is not None:
        usage = _fallback_usage(account) if conn is None else usage_in_window(conn, account, now_dt)
        limit_text = (
            str(usage.limit_tokens) if usage.limit_tokens and usage.limit_tokens > 0 else "no limit"
        )
        pct_text = f"{usage.pct:.1f}%" if usage.pct is not None else "-"
        usage_line = (
            "Usage (your estimate, not provider-official): "
            f"{usage.used_tokens} tokens / {limit_text}, {usage.used_messages} messages, "
            f"state={usage.state}, pct={pct_text}, resets_at={usage.resets_at or '-'}"
        )
    else:
        if conn is None:
            events_total, tokens_total = 0, 0
        else:
            events_total, tokens_total = source_totals(conn, source, match_path)
        usage_line = f"Usage: {events_total} events, {tokens_total} tokens all-time for {source}"
        if match_path:
            usage_line += f", matching {match_path}"

    transcript: Transcript | None = None
    if location is not None:
        try:
            transcript = extract_transcript(source, Path(location))
        except Exception:
            transcript = None

    session_line = f"Session: {location}" if location is not None else "Session: unavailable"
    if transcript is None:
        transcript_line = f"transcript: unavailable for {source}"
    elif getattr(transcript, "note", None):
        transcript_line = f"transcript: {transcript.note}"
    else:
        turns_count = len(getattr(transcript, "turns", None) or [])
        ref = getattr(transcript, "session_ref", None) or (str(location) if location else "")
        transcript_line = f"transcript: {turns_count} turn(s) from {ref}"

    transcript_cwd = getattr(transcript, "cwd", None) if transcript is not None else None
    working_dir = transcript_cwd or match_path or "unknown"
    git_text = git_context(transcript_cwd or match_path)

    first_user = getattr(transcript, "first_user", None) if transcript is not None else None
    original_task = (
        first_user.strip()
        if isinstance(first_user, str) and first_user.strip()
        else "Not found in newest session file."
    )
    files_touched = (
        [str(f) for f in (getattr(transcript, "files_touched", None) or [])]
        if transcript is not None
        else []
    )
    raw_turns = list(getattr(transcript, "turns", None) or []) if transcript is not None else []
    recent_turns: list[tuple[str, str]] = []
    for turn in raw_turns[-5:]:
        if isinstance(turn, (list, tuple)) and len(turn) >= 2:
            recent_turns.append((str(turn[0]), str(turn[1])))
        else:
            recent_turns.append(("assistant", str(turn)))
    todos = (
        _todos_from_turns(
            [(str(r), str(t)) for r, t in raw_turns]  # type: ignore[arg-type]
        )
        if raw_turns
        else []
    )
    if not todos and transcript is not None:
        stored_todos = getattr(transcript, "last_assistant_todos", None) or []
        todos = [str(t) for t in stored_todos]

    lines: list[str] = []
    lines.append(f"# Handoff — {account_name or source}")
    lines.append("")
    lines.append("> Paste this into your next session to continue this task.")
    lines.append("")
    lines.append(f"Generated: {generated} · Tool: {source} · Window: {window_text}")
    lines.append("")
    lines.append(usage_line)
    lines.append("")
    lines.append(session_line)
    lines.append(transcript_line)
    lines.append("")
    lines.append(f"Working directory: {working_dir}")
    lines.append("Git:")
    lines.append(git_text)
    lines.append("")
    lines.append("## Original task")
    lines.append("")
    lines.append(original_task)
    lines.append("")
    lines.append("## Files touched")
    lines.append("")
    if files_touched:
        lines.extend(f"- {path}" for path in files_touched)
    else:
        lines.append("None found in session file.")
    lines.append("")
    lines.append("## Recent turns (last 5)")
    lines.append("")
    if recent_turns:
        for index, (role, text) in enumerate(recent_turns):
            if index:
                lines.append("")
            lines.append(f"### {role}")
            lines.append(_trim(text))
    else:
        lines.append("No readable turns in session file.")
    lines.append("")
    lines.append("## Open TODOs / next steps")
    lines.append("")
    if todos:
        for todo in todos:
            item = str(todo)
            lines.append(item if item.startswith(("- ", "* ")) else f"- {item}")
    else:
        lines.append("None found in last assistant message.")
    text = "\n".join(lines)
    return text.rstrip("\n") + "\n"


def write_handoff_atomic(path: Path, text: str) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = destination.with_name(destination.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, destination)
    return destination


def default_handoff_filename(now: object) -> str:
    date_method = getattr(now, "date", None)
    if callable(date_method):
        return f"handoff-{date_method().isoformat()}.md"
    return f"handoff-{normalize_now(now).date().isoformat()}.md"


__all__ = [
    "HandoffError",
    "HandoffTarget",
    "Transcript",
    "build_handoff_text",
    "default_handoff_filename",
    "detect_sources",
    "extract_transcript",
    "git_context",
    "newest_session",
    "resolve_target",
    "write_handoff_atomic",
]
