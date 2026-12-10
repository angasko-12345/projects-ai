"""Compatibility doctor and guarded MCP config apply for installed CLIs.

Adapter module (I/O allowed, not a leaf). The doctor only resolves binary
names, runs each binary with --version, and stats candidate config paths.
apply_snippet is the only writing path here: it backs up first, merges
only the agent-bridge entry, writes atomically, and verifies.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

WhichFn = Callable[[str], str | None]


def _posix_path(value: Any) -> str:
    return Path(str(value).replace("\\", "/")).as_posix()


_VERSION_RE = re.compile(r"\d+\.\d+\.\d+")
OPENCODE_VERSION_FLOOR = (1, 18, 33)
LOOPBACK_SHIM_SUFFIXES = (".cmd", ".exe", ".bat")

# Candidate tuple: (base, relative path, scope). Base is "home" (joined to
# the home dir), "appdata" (joined to the roaming appdata dir), or
# "project" (joined to the project dir, only when one is given).
AGENT_SPECS: tuple[dict[str, Any], ...] = (
    {
        "name": "opencode",
        "display_name": "OpenCode",
        "binary": "opencode",
        "version_args": ["--version"],
        "snippet_kind": "opencode_v2",
        "root_key": "mcp",
        "verify": {"mode": "handshake"},
        "launch": {"binary": "opencode", "args": ["run"]},
        "notes": [],
        "config_candidates": (
            ("home", ".config/opencode/opencode.json", "user"),
            ("home", ".config/opencode/opencode.jsonc", "user"),
            ("project", "opencode.json", "project"),
            ("project", "opencode.jsonc", "project"),
            ("project", ".opencode/opencode.json", "project"),
            ("project", ".opencode/opencode.jsonc", "project"),
        ),
    },
    {
        "name": "codex",
        "display_name": "Codex",
        "binary": "codex",
        "version_args": ["--version"],
        "snippet_kind": "toml",
        "verify": {"mode": "mcp_list"},
        "launch": {
            "binary": "codex",
            "args": ["exec", "--skip-git-repo-check", "--approve-for-me"],
        },
        "notes": [],
        "config_candidates": (
            ("home", ".codex/config.toml", "user"),
            ("project", ".codex/config.toml", "project"),
        ),
    },
    {
        "name": "agy",
        "display_name": "Antigravity CLI",
        "binary": "agy",
        "version_args": ["--version"],
        "snippet_kind": "json_std",
        "root_key": "mcpServers",
        "verify": {"mode": "mcp_list"},
        "notes": [],
        "config_candidates": (
            ("home", ".gemini/config/mcp_config.json", "user"),
            ("home", ".gemini/antigravity/mcp_config.json", "user-legacy-app"),
            ("home", ".gemini/antigravity-ide/mcp_config.json", "user-legacy-ide"),
            ("appdata", "Antigravity/User/mcp_config.json", "user-legacy-roaming"),
            ("project", ".agents/mcp_config.json", "project"),
        ),
    },
    {
        "name": "claude",
        "display_name": "Claude Code",
        "binary": "claude",
        "version_args": ["--version"],
        "snippet_kind": "json_std",
        "root_key": "mcpServers",
        "verify": {"mode": "mcp_list"},
        "notes": [],
        "inner_extra": {"type": "stdio"},
        "config_candidates": (
            ("home", ".claude.json", "user"),
            ("project", ".mcp.json", "project"),
        ),
    },
    {
        "name": "gemini",
        "display_name": "Gemini CLI",
        "binary": "gemini",
        "version_args": ["--version"],
        "snippet_kind": "json_trust",
        "root_key": "mcpServers",
        "verify": {"mode": "mcp_list"},
        "notes": [],
        "config_candidates": (
            ("home", ".gemini/settings.json", "user"),
            ("project", ".gemini/settings.json", "project"),
        ),
    },
    {
        "name": "cursor",
        "display_name": "Cursor",
        "binary": "cursor",
        "version_args": ["--version"],
        "snippet_kind": "json_std",
        "root_key": "mcpServers",
        "verify": {"mode": "file_contains"},
        "notes": [],
        "config_candidates": (
            ("home", ".cursor/mcp.json", "user"),
            ("project", ".cursor/mcp.json", "project"),
        ),
    },
    {
        "name": "windsurf",
        "display_name": "Windsurf",
        "binary": "windsurf",
        "version_args": ["--version"],
        "snippet_kind": "json_std",
        "root_key": "mcpServers",
        "verify": {"mode": "file_contains"},
        "notes": [],
        "config_candidates": (
            ("home", ".codeium/windsurf/mcp_config.json", "user"),
        ),
    },
    {
        "name": "cline",
        "display_name": "Cline",
        "binary": "cline",
        "version_args": ["--version"],
        "snippet_kind": "json_std",
        "root_key": "mcpServers",
        "verify": {"mode": "file_contains"},
        "notes": [],
        "config_candidates": (
            (
                "home",
                ".config/Code/User/globalStorage/saoudrizwan.claude-dev/settings/cline_mcp_settings.json",
                "user",
            ),
        ),
    },
    {
        "name": "roo",
        "display_name": "Roo Code",
        "binary": "roo-code",
        "binary_fallback": "roo",
        "version_args": ["--version"],
        "snippet_kind": "json_std",
        "root_key": "mcpServers",
        "verify": {"mode": "file_contains"},
        "notes": [],
        "config_candidates": (
            (
                "home",
                ".config/Code/User/globalStorage/rooveterinaryinc.roo-cline/settings/mcp_settings.json",
                "user",
            ),
        ),
    },
    {
        "name": "kilo",
        "display_name": "Kilo",
        "binary": "kilo",
        "version_args": ["--version"],
        "snippet_kind": "json_std",
        "root_key": "mcpServers",
        "verify": {"mode": "file_contains"},
        "notes": [],
        "config_candidates": (
            ("home", ".config/kilo/kilo.jsonc", "user"),
            ("project", "kilo.jsonc", "project"),
        ),
    },
    {
        "name": "goose",
        "display_name": "Goose",
        "binary": "goose",
        "version_args": ["--version"],
        "snippet_kind": "none",
        "verify": {"mode": "file_contains"},
        "notes": ["manual YAML entry needed"],
        "config_candidates": (
            ("home", ".config/goose/config.yaml", "user"),
        ),
    },
    {
        "name": "copilot-cli",
        "display_name": "Copilot CLI",
        "binary": "copilot",
        "version_args": ["--version"],
        "snippet_kind": "none",
        "verify": {"mode": "file_contains"},
        "notes": ["Copilot CLI MCP config format unverified; manual setup"],
        "config_candidates": (
            ("home", ".config/github-copilot/config.json", "user"),
            ("home", ".copilot/config.json", "user"),
        ),
    },
    {
        "name": "copilot-vscode",
        "display_name": "Copilot (VS Code)",
        "binary": "code",
        "version_args": ["--version"],
        "snippet_kind": "json_std",
        "root_key": "servers",
        "verify": {"mode": "file_contains"},
        "notes": [],
        "config_candidates": (
            ("appdata", "Code/User/mcp.json", "user"),
        ),
    },
    {
        "name": "antigravity-ide",
        "display_name": "Antigravity IDE",
        "binary": "antigravity",
        "version_args": ["--version"],
        "snippet_kind": "json_std",
        "root_key": "mcpServers",
        "verify": {"mode": "file_contains"},
        "notes": [],
        "config_candidates": (
            ("appdata", "Antigravity IDE/User/mcp_config.json", "user"),
            ("home", ".gemini/antigravity-ide/mcp_config.json", "user"),
        ),
    },
)


def resolve_binary(name: str, which_fn: WhichFn = shutil.which) -> dict[str, Any]:
    """Resolve a binary name, unwrapping a PowerShell .ps1 shim when possible."""
    raw = which_fn(name)
    if not raw:
        return {
            "found": False,
            "binary_path": None,
            "resolved_path": None,
            "shim_resolved": False,
            "notes": [],
        }
    raw_path = Path(str(raw))
    result: dict[str, Any] = {
        "found": True,
        "binary_path": _posix_path(raw),
        "resolved_path": _posix_path(raw),
        "shim_resolved": False,
        "notes": [],
    }
    if raw_path.suffix.lower() == ".ps1":
        for suffix in LOOPBACK_SHIM_SUFFIXES:
            sibling = raw_path.with_suffix(suffix)
            if sibling.exists():
                result["resolved_path"] = _posix_path(sibling)
                result["shim_resolved"] = True
                break
        else:
            result["notes"] = ["ps1-shim-unresolved"]
    return result


def probe_version(
    path: str | Path, run_fn: Callable[..., Any] | None = None, timeout: float = 5
) -> tuple[str | None, str]:
    """Run ``path --version`` and return (semver token or None, first raw line)."""
    args = [str(path), "--version"]
    try:
        if run_fn is not None:
            completed = run_fn(
                args, capture_output=True, text=True, timeout=timeout, shell=False
            )
        else:
            completed = subprocess.run(
                args, capture_output=True, text=True, timeout=timeout, shell=False
            )
    except (OSError, subprocess.TimeoutExpired):
        return None, ""
    stdout = str(getattr(completed, "stdout", "") or "")
    stderr = str(getattr(completed, "stderr", "") or "")
    primary = stdout if stdout.strip() else stderr
    raw_first = primary.splitlines()[0][:200] if primary.splitlines() else ""
    match = _VERSION_RE.search(stdout)
    if match is None and stderr.splitlines():
        match = _VERSION_RE.search(stderr.splitlines()[0])
    return (match.group(0) if match else None), raw_first


def _version_tuple(version: str | None) -> tuple[int, ...] | None:
    if not version:
        return None
    try:
        return tuple(int(part) for part in version.split("."))
    except ValueError:
        return None


def doctor(
    home: str | Path | None = None,
    project: str | Path | None = None,
    appdata: str | Path | None = None,
    which_fn: WhichFn = shutil.which,
    run_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Inspect installed CLIs and candidate configs. Creates no files."""
    home_path = Path(home).expanduser() if home is not None else Path.home()
    if appdata is not None:
        appdata_path = Path(appdata)
    elif os.environ.get("APPDATA"):
        appdata_path = Path(os.environ["APPDATA"])
    else:
        appdata_path = home_path / "AppData" / "Roaming"
    project_path = Path(project) if project is not None else None
    bases = {"home": home_path, "appdata": appdata_path}

    agents: list[dict[str, Any]] = []
    for spec in AGENT_SPECS:
        resolved = resolve_binary(spec["binary"], which_fn=which_fn)
        if not resolved["found"] and spec.get("binary_fallback"):
            fallback = resolve_binary(
                str(spec["binary_fallback"]), which_fn=which_fn
            )
            if fallback["found"]:
                resolved = fallback
        notes: list[str] = list(resolved["notes"]) + list(spec.get("notes") or [])
        version: str | None = None
        version_raw: str | None = None
        probe_path = resolved["resolved_path"] or resolved["binary_path"]
        if probe_path:
            parsed, raw_first = probe_version(probe_path, run_fn=run_fn)
            version = parsed
            version_raw = raw_first or None

        candidates: list[dict[str, Any]] = []
        for base_name, relative, scope in spec["config_candidates"]:
            if base_name == "project":
                if project_path is None:
                    continue
                candidate_path = project_path / relative
            else:
                candidate_path = bases[base_name] / relative
            candidates.append(
                {
                    "path": _posix_path(candidate_path),
                    "scope": scope,
                    "exists": candidate_path.exists(),
                }
            )

        agent: dict[str, Any] = {
            "name": spec["name"],
            "display_name": spec.get("display_name") or spec["name"],
            "snippet_kind": spec.get("snippet_kind") or "none",
            "launchable": bool(spec.get("launch")),
            "found": resolved["found"],
            "binary_path": resolved["binary_path"],
            "resolved_path": resolved["resolved_path"],
            "shim_resolved": resolved["shim_resolved"],
            "version": version,
            "version_raw": version_raw,
            "config_candidates": candidates,
            "notes": notes,
            "version_floor_ok": None,
            "code_mode": None,
        }
        if spec["name"] == "opencode":
            parsed_tuple = _version_tuple(version)
            if parsed_tuple is None:
                agent["version_floor_ok"] = None
                notes.append("version-unparsed")
            else:
                agent["version_floor_ok"] = parsed_tuple >= OPENCODE_VERSION_FLOOR
                if parsed_tuple[0] >= 2:
                    notes.append("opencode-2x-detected")
            # --version alone can never prove Code Mode is active.
            agent["code_mode"] = "unknown"
        agents.append(agent)

    generated_at = (
        datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    )
    return {"agents": agents, "generated_at": generated_at}


class CompatError(RuntimeError):
    """A compat snippet or apply operation cannot be done safely."""


class CompatApplyError(CompatError):
    """Verification failed after apply; the original file was restored."""

    def __init__(
        self,
        message: str,
        target: str | None = None,
        backup_path: str | None = None,
    ) -> None:
        super().__init__(message)
        self.target = target
        self.backup_path = backup_path
        self.verified = False


_SPEC_NAMES = {spec["name"]: spec for spec in AGENT_SPECS}
_ROOT_KEYS = {
    spec["name"]: str(spec["root_key"])
    for spec in AGENT_SPECS
    if spec.get("root_key")
}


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
    except json.JSONDecodeError as error:
        raise CompatError(f"unparseable JSONC input: {error}") from error
    if not isinstance(parsed, dict):
        raise CompatError("JSONC top level must be a JSON object")
    return parsed


def build_snippet(
    agent: str, db_path: str | Path, product_dir: str | Path, python_exe: str | Path
) -> dict[str, Any]:
    """Build the MCP config snippet for one agent. All paths rendered posix."""
    if agent not in _SPEC_NAMES:
        raise CompatError(f"unknown agent {agent!r}")
    db_posix = _posix_path(db_path)
    product_posix = _posix_path(product_dir)
    python_posix = _posix_path(python_exe)
    args = ["-m", "agent_bridge.mcp_server", "--db", db_posix]
    spec = _SPEC_NAMES[agent]
    snippet_kind = str(spec.get("snippet_kind") or "none")
    if snippet_kind == "none":
        raise CompatError(
            f"no known snippet format for {agent}; manual setup only"
        )
    if snippet_kind == "opencode_v2":
        # Match the rea schema opencode debug config resolves: a
        # self-contained spawn-proof command, disabled flag, no env block.
        spawn_code = (
            f"import sys; sys.path.insert(0, {product_posix!r}); "
            f"from agent_bridge.mcp_server import main; "
            f"main(['--db', {db_posix!r}])"
        )
        entry = {
            "type": "local",
            "command": [python_posix, "-c", spawn_code],
            "disabled": False,
        }
        return {
            "agent": agent,
            "format": "json-merge",
            "entry": {"mcp": {"servers": {"agent-bridge": entry}}},
        }
    if snippet_kind == "toml":
        for value in (python_posix, db_posix, product_posix):
            if "'" in value:
                raise CompatError(
                    "codex snippet value contains a single quote; refusing to hand-escape"
                )
        text = (
            "[mcp_servers.agent-bridge]\n"
            f"command = '{python_posix}'\n"
            f"args = ['-m', 'agent_bridge.mcp_server', '--db', '{db_posix}']\n"
            "\n"
            "[mcp_servers.agent-bridge.env]\n"
            f"PYTHONPATH = '{product_posix}'\n"
        )
        return {"agent": agent, "format": "toml-block", "text": text}
    if snippet_kind not in ("json_std", "json_trust"):
        raise CompatError(
            f"no known snippet format for {agent}; manual setup only"
        )
    inner: dict[str, Any] = {}
    inner_extra = spec.get("inner_extra")
    if isinstance(inner_extra, dict):
        inner.update(inner_extra)
    inner["command"] = python_posix
    inner["args"] = args
    inner["env"] = {"PYTHONPATH": product_posix}
    if snippet_kind == "json_trust":
        inner["trust"] = False
    root_key = str(spec.get("root_key") or "mcpServers")
    return {
        "agent": agent,
        "format": "json-merge",
        "entry": {root_key: {"agent-bridge": inner}},
    }


def resolve_target(
    agent: str,
    home: str | Path,
    appdata: str | Path | None,
    project: str | Path | None = None,
    scope: str = "user",
    config_path: str | Path | None = None,
) -> Path:
    """Resolve the config file to edit for an agent and scope."""
    if agent not in _SPEC_NAMES:
        raise CompatError(f"unknown agent {agent!r}")
    home_path = Path(home).expanduser()
    if appdata is not None:
        appdata_path = Path(appdata)
    elif os.environ.get("APPDATA"):
        appdata_path = Path(os.environ["APPDATA"])
    else:
        appdata_path = home_path / "AppData" / "Roaming"
    project_path = Path(project) if project is not None else None

    if config_path is not None:
        candidate = Path(config_path).expanduser().resolve()
        allowed = [home_path.resolve()]
        if project_path is not None:
            allowed.append(project_path.resolve())
        if not any(candidate.is_relative_to(base) for base in allowed):
            raise CompatError(
                f"config path {candidate.as_posix()} is outside home and project"
            )
        return candidate

    if scope == "project" and project_path is None:
        raise CompatError("project scope requires a project directory")
    bases = {"home": home_path, "appdata": appdata_path, "project": project_path}
    paths: list[Path] = []
    for base_name, relative, candidate_scope in _SPEC_NAMES[agent][
        "config_candidates"
    ]:
        if candidate_scope != scope:
            continue
        base = bases[base_name]
        if base is None:
            continue
        paths.append(Path(base) / relative)
    if not paths:
        raise CompatError(f"no {scope} config candidate for agent {agent!r}")
    for path in paths:
        if path.exists():
            return path
    return paths[0]


def _atomic_write(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp", delete=False
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(data)
        os.replace(temp_path, target)
        temp_path = None
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink()


def _handshake_probe(
    command: list[str],
    runner: Callable[..., Any] | None = None,
    timeout: float = 15,
) -> bool:
    """Run an MCP initialize handshake; pass on serverInfo.name agent-bridge.

    Runner protocol: runner(command, input_text, timeout) returning a
    completed-process-like object with stdout, or a plain string.
    """
    payload = (
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-11-25"},
            }
        )
        + "\n"
    )
    try:
        if runner is not None:
            completed = runner(command, payload, timeout)
        else:
            completed = subprocess.run(
                command,
                input=payload,
                capture_output=True,
                text=True,
                timeout=timeout,
                shell=False,
            )
    except Exception:  # noqa: BLE001 - any probe failure is a verification failure
        return False
    stdout = completed if isinstance(completed, str) else getattr(completed, "stdout", "")
    if isinstance(stdout, bytes):
        stdout = stdout.decode("utf-8", errors="replace")
    for line in str(stdout or "").splitlines():
        if not line.strip():
            continue
        try:
            parsed = json.loads(line)
        except ValueError:
            return False
        if not isinstance(parsed, dict):
            return False
        result = parsed.get("result")
        if not isinstance(result, dict):
            return False
        server_info = result.get("serverInfo")
        return isinstance(server_info, dict) and server_info.get("name") == "agent-bridge"
    return False


def _verify_agent(
    agent: str,
    run_fn: Callable[..., Any] | None,
    snippet_command: list[str] | None = None,
    handshake_runner: Callable[..., Any] | None = None,
    target_path: str | Path | None = None,
) -> bool:
    spec = _SPEC_NAMES[agent]
    verify_spec = spec.get("verify") if isinstance(spec.get("verify"), dict) else {}
    verify_mode = str((verify_spec or {}).get("mode") or "mcp_list")
    if verify_mode == "file_contains":
        if target_path is None:
            return False
        try:
            text = Path(target_path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        return "agent-bridge" in text
    resolved = resolve_binary(spec["binary"])
    executable = resolved["resolved_path"] or resolved["binary_path"] or spec["binary"]
    args = [executable, "mcp", "list"]
    try:
        if run_fn is not None:
            completed = run_fn(
                args, capture_output=True, text=True, timeout=30, shell=False
            )
        else:
            completed = subprocess.run(
                args, capture_output=True, text=True, timeout=30, shell=False
            )
    except Exception:  # noqa: BLE001 - any run failure is a verification failure
        completed = None
    output = ""
    if completed is not None:
        output = str(getattr(completed, "stdout", "") or "") + str(
            getattr(completed, "stderr", "") or ""
        )
    if "agent-bridge" in output:
        return True
    # opencode 2.x omits local servers from `mcp list`; fall back to a real
    # initialize handshake against the exact snippet command.
    if snippet_command and (agent == "opencode" or verify_mode == "handshake"):
        return _handshake_probe(snippet_command, runner=handshake_runner)
    return False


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


def apply_snippet(
    agent: str,
    target_path: str | Path,
    db_path: str | Path,
    product_dir: str | Path,
    python_exe: str | Path,
    run_fn: Callable[..., Any] | None = None,
    verify: bool = True,
    handshake_runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Merge the agent-bridge MCP entry into a config file, with backup+verify."""
    if agent not in _SPEC_NAMES:
        raise CompatError(f"unknown agent {agent!r}")
    target = Path(target_path)
    snippet = build_snippet(agent, db_path, product_dir, python_exe)
    existed = target.exists()
    original_bytes = target.read_bytes() if existed else None

    already_current = False
    snippet_command: list[str] | None = None
    spec = _SPEC_NAMES[agent]
    snippet_kind = str(spec.get("snippet_kind") or "none")
    if snippet_kind == "toml":
        existing_text = original_bytes.decode("utf-8") if existed else ""
        if existed:
            try:
                tomllib.loads(existing_text)
            except tomllib.TOMLDecodeError as error:
                raise CompatError(f"existing TOML is unparseable: {error}") from error
        stripped = _remove_codex_section(existing_text)
        if stripped.strip():
            merged_text = stripped.rstrip("\n") + "\n\n" + snippet["text"]
        else:
            merged_text = snippet["text"]
        try:
            tomllib.loads(merged_text)
        except tomllib.TOMLDecodeError as error:
            raise CompatError(f"merged TOML is invalid: {error}") from error
        already_current = bool(existed and merged_text == existing_text)
        new_bytes = merged_text.encode("utf-8")
    else:
        if snippet_kind == "opencode_v2":
            path_parts = ("mcp", "servers", "agent-bridge")
        else:
            root_key = str(
                spec.get("root_key") or _ROOT_KEYS.get(agent) or "mcpServers"
            )
            path_parts = (root_key, "agent-bridge")
        inner: Any = snippet["entry"]
        for part in path_parts:
            inner = inner[part]
        inner = copy.deepcopy(inner)
        if isinstance(inner, dict) and isinstance(inner.get("command"), list):
            snippet_command = [str(part) for part in inner["command"]]
        if existed:
            existing_text = (original_bytes or b"").decode("utf-8")
            if target.suffix.lower() == ".jsonc":
                data = parse_jsonc(existing_text)
            else:
                try:
                    data = json.loads(existing_text)
                except json.JSONDecodeError as error:
                    raise CompatError(f"unparseable JSON config: {error}") from error
                if not isinstance(data, dict):
                    raise CompatError("config top level must be a JSON object")
        else:
            data = {}
        # Walk the existing entry path; every pre-existing level must be an
        # object, and sibling entries at every level stay untouched.
        existing_inner: Any = None
        cursor: Any = data
        for part in path_parts[:-1]:
            if cursor is None:
                break
            if not isinstance(cursor, dict):
                raise CompatError(f"existing {part} value is not an object")
            cursor = cursor.get(part)
            if cursor is not None and not isinstance(cursor, dict):
                raise CompatError(f"existing {part} value is not an object")
        if isinstance(cursor, dict):
            existing_inner = cursor.get(path_parts[-1])
        merged = copy.deepcopy(data)
        merged_cursor: dict[str, Any] = merged
        for part in path_parts[:-1]:
            merged_cursor = merged_cursor.setdefault(part, {})
        merged_cursor[path_parts[-1]] = inner
        rendered = json.dumps(merged, indent=2) + "\n"
        existing_canonical = json.dumps(data, indent=2) + "\n" if existed else None
        already_current = bool(
            existed
            and existing_inner == inner
            and rendered == existing_canonical
        )
        new_bytes = rendered.encode("utf-8")

    if already_current:
        return {
            "agent": agent,
            "target": _posix_path(target),
            "backup_path": None,
            "already_current": True,
            "verified": None,
        }

    backup_path: Path | None = None
    if existed and original_bytes is not None:
        stamp = datetime.now().strftime("%Y%m%d%H%M%S")
        backup_path = target.with_name(f"{target.name}.agent-bridge-backup-{stamp}")
        backup_path.write_bytes(original_bytes)

    # Write via a same-directory temp file; restore original bytes on any
    # failure before the write completed is handled by the verify path below.
    _atomic_write(target, new_bytes)

    verified: bool | None = None
    if verify:
        if _verify_agent(
            agent,
            run_fn,
            snippet_command=snippet_command,
            handshake_runner=handshake_runner,
            target_path=target,
        ):
            verified = True
        else:
            if existed and original_bytes is not None:
                _atomic_write(target, original_bytes)
            elif target.exists():
                target.unlink()
            raise CompatApplyError(
                f"verification failed for {agent}: agent-bridge not found in list output",
                target=_posix_path(target),
                backup_path=_posix_path(backup_path) if backup_path else None,
            )

    return {
        "agent": agent,
        "target": _posix_path(target),
        "backup_path": _posix_path(backup_path) if backup_path else None,
        "already_current": False,
        "verified": verified,
    }


def apply_batch(
    agents: list[str],
    target_paths: dict[str, Path | str] | None = None,
    db_path: str | Path = "agent-bridge.db",
    product_dir: str | Path = ".",
    python_exe: str | Path | None = None,
    scope: str = "user",
    project: str | Path | None = None,
    home: str | Path | None = None,
    appdata: str | Path | None = None,
    verify: bool = True,
    run_fn: Callable[..., Any] | None = None,
    handshake_runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Apply snippets for several agents; one failure never stops the batch.

    Unknown agents and ``none`` snippet kinds produce ``ok=False`` entries
    and are never written. ``target_paths`` overrides are used as given.
    """
    if python_exe is None:
        python_exe = sys.executable
    overrides: dict[str, Path | str] = dict(target_paths or {})
    home_path = Path(home).expanduser() if home is not None else Path.home()
    results: list[dict[str, Any]] = []
    for raw_agent in list(agents or []):
        agent = str(raw_agent)
        override = overrides.get(agent)
        target_obj = Path(override) if override is not None else None
        spec = _SPEC_NAMES.get(agent)
        if spec is None:
            results.append(
                {
                    "agent": agent,
                    "ok": False,
                    "already_current": False,
                    "verified": False,
                    "target": _posix_path(target_obj) if target_obj else None,
                    "backup_path": None,
                    "error": f"unknown agent {agent!r}",
                }
            )
            continue
        if str(spec.get("snippet_kind") or "none") == "none":
            reported = target_obj
            if reported is None:
                try:
                    reported = resolve_target(
                        agent,
                        home=home_path,
                        appdata=appdata,
                        project=project,
                        scope=scope,
                    )
                except CompatError:
                    reported = None
            results.append(
                {
                    "agent": agent,
                    "ok": False,
                    "already_current": False,
                    "verified": False,
                    "target": _posix_path(reported) if reported else None,
                    "backup_path": None,
                    "error": (
                        f"no known snippet format for {agent}; "
                        "manual setup only"
                    ),
                }
            )
            continue
        try:
            if target_obj is None:
                target_obj = resolve_target(
                    agent,
                    home=home_path,
                    appdata=appdata,
                    project=project,
                    scope=scope,
                )
            applied = apply_snippet(
                agent,
                target_obj,
                db_path=db_path,
                product_dir=product_dir,
                python_exe=python_exe,
                run_fn=run_fn,
                verify=verify,
                handshake_runner=handshake_runner,
            )
        except CompatApplyError as error:
            results.append(
                {
                    "agent": agent,
                    "ok": False,
                    "already_current": False,
                    "verified": False,
                    "target": error.target
                    or (_posix_path(target_obj) if target_obj else None),
                    "backup_path": error.backup_path,
                    "error": str(error),
                }
            )
        except CompatError as error:
            results.append(
                {
                    "agent": agent,
                    "ok": False,
                    "already_current": False,
                    "verified": False,
                    "target": _posix_path(target_obj) if target_obj else None,
                    "backup_path": None,
                    "error": str(error),
                }
            )
        except Exception as error:  # noqa: BLE001 - batch must not stop on one agent
            results.append(
                {
                    "agent": agent,
                    "ok": False,
                    "already_current": False,
                    "verified": False,
                    "target": _posix_path(target_obj) if target_obj else None,
                    "backup_path": None,
                    "error": str(error) or error.__class__.__name__,
                }
            )
        else:
            results.append(
                {
                    "agent": agent,
                    "ok": True,
                    "already_current": bool(applied.get("already_current")),
                    "verified": applied.get("verified"),
                    "target": applied.get("target"),
                    "backup_path": applied.get("backup_path"),
                    "error": None,
                }
            )
    return {"results": results}


__all__ = [
    "AGENT_SPECS",
    "CompatApplyError",
    "CompatError",
    "apply_batch",
    "apply_snippet",
    "build_snippet",
    "doctor",
    "parse_jsonc",
    "probe_version",
    "resolve_binary",
    "resolve_target",
]
