"""Persistent user configuration for the ``python -m agent.uga`` CLI.

The config lives at ``~/.uga/config.json`` (or ``$UGA_CONFIG`` when set)
and is plain JSON so it runs on Python 3.10 with no TOML writer.  It never
stores an API key: a hand-edited ``api_key`` key is dropped on load and is
never written back by :func:`save`.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_DIR_NAME = ".uga"
DEFAULT_FILE_NAME = "config.json"
ENV_VAR = "UGA_CONFIG"
MODES = ("zero", "allow-vlm", "vlm")

_KNOWN_KEYS = (
    "mode",
    "recent",
    "model_name",
    "api_base",
    "timeout_s",
    "include_image",
    "registry",
)
_RECENT_KINDS = ("window", "url")


@dataclass
class UgaConfig:
    """User preferences persisted between ``agent.uga`` runs."""

    mode: str = "zero"
    recent: list[dict] = field(default_factory=list)
    model_name: str | None = None
    api_base: str | None = None
    timeout_s: float = 60.0
    include_image: bool = True
    registry: str | None = None


def config_path(env: Mapping[str, str] | None = None) -> Path:
    """Return the config path: ``$UGA_CONFIG`` wins, else ``~/.uga/config.json``."""
    source = os.environ if env is None else env
    override = source.get(ENV_VAR)
    if override:
        return Path(override).expanduser()
    return Path.home() / DEFAULT_DIR_NAME / DEFAULT_FILE_NAME


def describe(cfg: UgaConfig) -> dict:
    """Return a JSON-safe summary of ``cfg`` for the menu."""
    return {
        "mode": cfg.mode,
        "recent": [dict(entry) for entry in cfg.recent],
        "model_name": cfg.model_name,
        "api_base": cfg.api_base,
        "timeout_s": cfg.timeout_s,
        "include_image": cfg.include_image,
        "registry": cfg.registry,
    }


def _validate(data: object) -> UgaConfig:
    if not isinstance(data, Mapping):
        raise ValueError("config root must be a JSON object")
    cleaned: dict = {}
    for key, value in data.items():
        if key == "api_key":
            continue
        if key not in _KNOWN_KEYS:
            continue
        cleaned[key] = value

    mode = cleaned.get("mode", "zero")
    if mode not in MODES:
        raise ValueError(f"invalid mode {mode!r}")

    recent_raw = cleaned.get("recent", [])
    if not isinstance(recent_raw, list):
        raise ValueError("recent must be a list")
    recent: list[dict] = []
    for entry in recent_raw:
        if not isinstance(entry, Mapping):
            raise ValueError("recent entries must be objects")
        kind = entry.get("kind")
        value = entry.get("value")
        ts_ms = entry.get("ts_ms")
        if kind not in _RECENT_KINDS:
            raise ValueError(f"invalid recent kind {kind!r}")
        if not isinstance(value, str) or not value:
            raise ValueError("recent value must be a non-empty string")
        if isinstance(ts_ms, bool) or not isinstance(ts_ms, int):
            raise ValueError("recent ts_ms must be an int")
        recent.append({"kind": kind, "value": value, "ts_ms": int(ts_ms)})

    def _optional_str(name: str) -> str | None:
        value = cleaned.get(name)
        if value is not None and not isinstance(value, str):
            raise ValueError(f"{name} must be a string or null")
        return value

    timeout_s = cleaned.get("timeout_s", 60.0)
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)):
        raise ValueError("timeout_s must be a number")
    include_image = cleaned.get("include_image", True)
    if not isinstance(include_image, bool):
        raise ValueError("include_image must be a boolean")

    return UgaConfig(
        mode=mode,
        recent=recent,
        model_name=_optional_str("model_name"),
        api_base=_optional_str("api_base"),
        timeout_s=float(timeout_s),
        include_image=include_image,
        registry=_optional_str("registry"),
    )


def load(path: Path | None = None) -> UgaConfig:
    """Load the config at ``path`` (or the default path). Never raises.

    A missing file yields defaults silently (first run). Any unreadable or
    invalid content yields defaults plus exactly one warning on stderr.
    Unknown keys are ignored and an ``api_key`` key is dropped.
    """
    resolved = config_path() if path is None else Path(path)
    if not resolved.exists():
        return UgaConfig()
    try:
        text = resolved.read_text(encoding="utf-8")
        data = json.loads(text)
        return _validate(data)
    except Exception as exc:
        print(f"warning: could not load config {resolved} ({exc}); using defaults", file=sys.stderr)
        return UgaConfig()


def save(cfg: UgaConfig, path: Path | None = None) -> Path:
    """Persist ``cfg`` atomically and return the written path.

    Writes a sibling ``.tmp`` file then ``os.replace``s it into place, so a
    crash mid-write never leaves a torn config. Output is sorted-keys,
    2-space, ASCII-safe JSON with a trailing newline. No API key is ever
    written, even if one was attached to ``cfg`` after construction.
    """
    resolved = config_path() if path is None else Path(path)
    data = describe(cfg)
    data.pop("api_key", None)
    text = json.dumps(data, sort_keys=True, indent=2, ensure_ascii=True) + "\n"
    resolved.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = Path(str(resolved) + ".tmp")
    tmp_path.write_text(text, encoding="utf-8")
    os.replace(tmp_path, resolved)
    return resolved


def add_recent(cfg: UgaConfig, kind: str, value: str, *, limit: int = 10) -> UgaConfig:
    """Record ``value`` as the newest ``kind`` target, deduped and capped."""
    if kind not in _RECENT_KINDS:
        raise ValueError(f"kind must be one of {_RECENT_KINDS}, got {kind!r}")
    if not isinstance(value, str) or not value.strip():
        raise ValueError("value must be a non-empty string")
    cleaned_value = value.strip()
    kept = [
        dict(entry)
        for entry in cfg.recent
        if not (entry.get("kind") == kind and entry.get("value") == cleaned_value)
    ]
    entry = {"kind": kind, "value": cleaned_value, "ts_ms": int(time.time() * 1000)}
    cfg.recent = [entry, *kept][: max(0, int(limit))]
    return cfg


def remember_mode(cfg: UgaConfig, mode: str) -> UgaConfig:
    """Set ``cfg.mode``, validating against :data:`MODES`."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, got {mode!r}")
    cfg.mode = mode
    return cfg


def set_model(
    cfg: UgaConfig,
    *,
    model_name: str | None = None,
    api_base: str | None = None,
    timeout_s: float | None = None,
    include_image: bool | None = None,
    registry: str | None = None,
) -> UgaConfig:
    """Apply partial model updates; ``None`` arguments leave fields unchanged."""
    if model_name is not None:
        cfg.model_name = model_name
    if api_base is not None:
        cfg.api_base = api_base
    if timeout_s is not None:
        cfg.timeout_s = float(timeout_s)
    if include_image is not None:
        cfg.include_image = bool(include_image)
    if registry is not None:
        cfg.registry = registry
    return cfg
