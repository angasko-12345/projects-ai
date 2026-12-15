"""Local registry mapping a game page to a Tier 2 fast-policy checkpoint.

The registry is deliberately small and local: ``checkpoints/skills.json``
sits beside the (gitignored) weights. Built-in matchers know the two shipped
local games, and ``uga skills register`` adds an entry for anything else.

An entry stores the checkpoint path plus the primitive action map, so a
checkpoint without embedded ``action_keys`` metadata is still playable.
"""

from __future__ import annotations

import fnmatch
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from environment.browser_breakout import (
    ACTION_KEYS as BREAKOUT_ACTION_KEYS,
    ACTION_NAMES as BREAKOUT_ACTION_NAMES,
)
from environment.browser_tetris import (
    ACTION_KEYS as TETRIS_ACTION_KEYS,
    ACTION_NAMES as TETRIS_ACTION_NAMES,
)

PRODUCT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REGISTRY_PATH = PRODUCT_ROOT / "checkpoints" / "skills.json"
REGISTRY_VERSION = 1


def _string_tuple(value: object, field_name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{field_name} must be a sequence of strings, got {value!r}")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item:
            raise ValueError(f"{field_name} must contain non-empty strings, got {item!r}")
        items.append(item)
    return tuple(items)


def _action_map(value: object) -> tuple[tuple[str, ...], ...]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"action_map must be a sequence of key sequences, got {value!r}")
    entries: list[tuple[str, ...]] = []
    for entry in value:
        entries.append(_string_tuple(entry, "action_map entry"))
    return tuple(entries)


@dataclass(frozen=True)
class SkillEntry:
    """One game -> checkpoint mapping."""

    name: str
    checkpoint: str
    patterns: tuple[str, ...] = ()
    titles: tuple[str, ...] = ()
    url_prefixes: tuple[str, ...] = ()
    keys: tuple[str, ...] = ()
    action_map: tuple[tuple[str, ...], ...] = ()
    action_names: tuple[str, ...] = ()
    source: str = "registry"

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("name must be a non-empty string")
        if not isinstance(self.checkpoint, str) or not self.checkpoint:
            raise ValueError("checkpoint must be a non-empty string")
        for field_name in ("patterns", "titles", "url_prefixes", "keys", "action_names"):
            object.__setattr__(
                self, field_name, _string_tuple(getattr(self, field_name), field_name)
            )
        object.__setattr__(self, "action_map", _action_map(self.action_map))
        if self.action_names and self.action_map and len(self.action_names) != len(self.action_map):
            raise ValueError("action_names and action_map must have the same length")

    @property
    def checkpoint_path(self) -> Path:
        path = Path(self.checkpoint)
        return path if path.is_absolute() else PRODUCT_ROOT / path

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "checkpoint": self.checkpoint,
            "patterns": list(self.patterns),
            "titles": list(self.titles),
            "url_prefixes": list(self.url_prefixes),
            "keys": list(self.keys),
            "action_map": [list(entry) for entry in self.action_map],
            "action_names": list(self.action_names),
        }

    @classmethod
    def from_dict(cls, data: object) -> SkillEntry:
        if not isinstance(data, dict):
            raise ValueError(f"skill entry must be an object, got {type(data)}")
        return cls(
            name=str(data.get("name") or ""),
            checkpoint=str(data.get("checkpoint") or ""),
            patterns=_string_tuple(data.get("patterns"), "patterns"),
            titles=_string_tuple(data.get("titles"), "titles"),
            url_prefixes=_string_tuple(data.get("url_prefixes"), "url_prefixes"),
            keys=_string_tuple(data.get("keys"), "keys"),
            action_map=_action_map(data.get("action_map")),
            action_names=_string_tuple(data.get("action_names"), "action_names"),
        )


BUILTIN_SKILLS: tuple[SkillEntry, ...] = (
    SkillEntry(
        name="tetris",
        checkpoint="checkpoints/tetris_fast.pt",
        patterns=("tetris.html", "*tetris*"),
        titles=("tetris",),
        keys=("ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", " "),
        action_map=TETRIS_ACTION_KEYS,
        action_names=TETRIS_ACTION_NAMES,
        source="builtin",
    ),
    SkillEntry(
        name="breakout",
        checkpoint="checkpoints/breakout_fast.pt",
        patterns=("breakout.html", "*breakout*"),
        titles=("breakout",),
        keys=("ArrowLeft", "ArrowRight"),
        action_map=BREAKOUT_ACTION_KEYS,
        action_names=BREAKOUT_ACTION_NAMES,
        source="builtin",
    ),
)


@dataclass(frozen=True)
class SkillsRegistry:
    """Merged view of built-in and locally registered skills."""

    entries: tuple[SkillEntry, ...] = BUILTIN_SKILLS
    path: Path | None = DEFAULT_REGISTRY_PATH

    def by_name(self, name: str) -> SkillEntry | None:
        for entry in self.entries:
            if entry.name == name:
                return entry
        return None


def _merge(entries: Sequence[SkillEntry]) -> tuple[SkillEntry, ...]:
    merged: dict[str, SkillEntry] = {entry.name: entry for entry in BUILTIN_SKILLS}
    for entry in entries:
        merged[entry.name] = entry
    return tuple(merged.values())


def _read_payload(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"skill registry {path} is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"skill registry {path} must contain a JSON object")
    version = payload.get("version", REGISTRY_VERSION)
    if version != REGISTRY_VERSION:
        raise ValueError(
            f"skill registry {path} has version {version!r}, expected {REGISTRY_VERSION}"
        )
    skills = payload.get("skills", [])
    if isinstance(skills, (str, bytes)) or not isinstance(skills, list):
        raise ValueError(f"skill registry {path} 'skills' must be a list")
    return payload


def load_registry(path: str | Path | None = DEFAULT_REGISTRY_PATH) -> SkillsRegistry:
    """Load the local registry and merge it over the built-in matchers."""
    path = DEFAULT_REGISTRY_PATH if path is None else Path(path)
    if not path.is_file():
        return SkillsRegistry(entries=BUILTIN_SKILLS, path=path)
    payload = _read_payload(path)
    entries = [SkillEntry.from_dict(item) for item in payload.get("skills", [])]
    return SkillsRegistry(entries=_merge(entries), path=path)


def _write_registry(entries: Sequence[SkillEntry], path: Path) -> Path:
    payload = {
        "version": REGISTRY_VERSION,
        "skills": [entry.to_dict() for entry in entries],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _custom_entries(path: Path) -> list[SkillEntry]:
    if not path.is_file():
        return []
    payload = _read_payload(path)
    return [SkillEntry.from_dict(item) for item in payload.get("skills", [])]


def register_skill(
    entry: SkillEntry,
    path: str | Path = DEFAULT_REGISTRY_PATH,
    *,
    replace: bool = True,
) -> Path:
    """Add or replace one skill in the local registry file."""
    if not isinstance(entry, SkillEntry):
        raise ValueError(f"entry must be a SkillEntry, got {type(entry)}")
    path = Path(path)
    entries = _custom_entries(path)
    for index, existing in enumerate(entries):
        if existing.name == entry.name:
            if not replace:
                raise ValueError(f"skill {entry.name!r} is already registered in {path}")
            entries[index] = entry
            break
    else:
        entries.append(entry)
    return _write_registry(entries, path)


def remove_skill(name: str, path: str | Path = DEFAULT_REGISTRY_PATH) -> bool:
    """Remove a locally registered skill; built-ins cannot be removed."""
    if not isinstance(name, str) or not name:
        raise ValueError("name must be a non-empty string")
    path = Path(path)
    entries = _custom_entries(path)
    kept = [entry for entry in entries if entry.name != name]
    if len(kept) == len(entries):
        if any(entry.name == name for entry in BUILTIN_SKILLS):
            raise ValueError(f"{name!r} is a built-in skill and cannot be removed")
        return False
    _write_registry(kept, path)
    return True


def match_skill(
    url: str,
    title: str = "",
    registry: SkillsRegistry | None = None,
) -> SkillEntry | None:
    """Best matching skill: URL prefix > path/title glob > title substring."""
    if not isinstance(url, str):
        url = str(url or "")
    registry = registry or load_registry()
    path = urlsplit(url).path
    url_lower = url.lower()
    path_lower = path.lower()
    basename_lower = path.rsplit("/", 1)[-1].lower()
    title_lower = (title or "").lower()
    best: SkillEntry | None = None
    best_score = 0
    for entry in registry.entries:
        score = 0
        for prefix in entry.url_prefixes:
            if url_lower.startswith(prefix.lower()):
                score = max(score, 4)
        for pattern in entry.patterns:
            pattern_lower = pattern.lower()
            if (
                fnmatch.fnmatch(url_lower, pattern_lower)
                or fnmatch.fnmatch(path_lower, pattern_lower)
                or fnmatch.fnmatch(basename_lower, pattern_lower)
                or fnmatch.fnmatch(title_lower, pattern_lower)
            ):
                score = max(score, 3)
        for title_pattern in entry.titles:
            if title_pattern.lower() in title_lower:
                score = max(score, 2)
        if score > best_score:
            best, best_score = entry, score
    return best
