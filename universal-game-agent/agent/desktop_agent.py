"""Generic desktop-window Tier 1 adapter.

Candidates are keyboard presses, relative mouse moves, and clicks on a
normalized grid over the captured window frame. There is no DOM state:
the screenshot in ``PlanContext.metadata["frame"]`` is the observation.
"""

from __future__ import annotations

import math
import random
import re
from collections.abc import Mapping, Sequence

from environment.browser_env import (
    Action,
    Click,
    ClickSequence,
    KeyAction,
    MouseDelta,
    Observation,
)

from .slow_planner import PlanContext
from .web_game_agent import TurnMemory

DESKTOP_KEYS = (
    "ArrowLeft",
    "ArrowRight",
    "ArrowUp",
    "ArrowDown",
    "Space",
    "Enter",
    "Escape",
    "w",
    "a",
    "s",
    "d",
)
KEY_HOLD_MS = 60
MOVE_PIXELS = 24
CLICK_GRID = 4

_ARROW_TOKENS = frozenset(
    f"key:{name}" for name in ("ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown")
)
_MOVES = (
    (-MOVE_PIXELS, 0),
    (MOVE_PIXELS, 0),
    (0, -MOVE_PIXELS),
    (0, MOVE_PIXELS),
)
_INT_RE = re.compile(r"[+-]?\d+")
_COORD_RE = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")


def _hud_delta_text(values: object) -> str:
    if not isinstance(values, Mapping) or not values:
        return "-"
    parts: list[str] = []
    for key, value in values.items():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            parts.append(f"{key}={float(value):+g}")
    return ", ".join(parts) if parts else "-"


def desktop_context(
    obs: Observation,
    *,
    keys: Sequence[str] = DESKTOP_KEYS,
    memory: TurnMemory | None = None,
) -> PlanContext:
    """Turn a desktop observation into planner candidates and a prompt."""
    frame = getattr(obs, "frame", None)
    if frame is None:
        raise ValueError("desktop observation needs a frame")
    url = getattr(obs, "url", "")

    raw: list[str] = []
    seen: set[str] = set()

    def add(token: str) -> None:
        if token not in seen:
            seen.add(token)
            raw.append(token)

    for key in keys or ():
        if isinstance(key, str) and key:
            add(f"key:{key}")
    for dx, dy in _MOVES:
        add(f"move:{dx},{dy}")
    for row in range(CLICK_GRID):
        for col in range(CLICK_GRID):
            x = (col + 0.5) / CLICK_GRID
            y = (row + 0.5) / CLICK_GRID
            add(f"click:{x:.4f},{y:.4f}")

    raw_candidates = tuple(raw)
    candidates = memory.filter_candidates(raw_candidates) if memory is not None else raw_candidates
    blocked_actions = memory.blocked_actions if memory is not None else ()
    history = memory.history_records() if memory is not None else ()

    height, width = frame.shape[:2]
    lines = [
        "Choose one action token to play this desktop window game.",
        f"Window: {url}",
        f"Frame size: {width}x{height}",
        "HUD counters: (none)",
        "Turn memory:",
    ]
    if history:
        for history_record in history[-6:]:
            if isinstance(history_record, Mapping):
                record_step = history_record.get("step")
                record_action = history_record.get("action")
                record_changed = history_record.get("changed")
                record_deltas = history_record.get("hud_deltas") or {}
            else:
                record_step = getattr(history_record, "step", None)
                record_action = getattr(history_record, "action", None)
                record_changed = getattr(history_record, "changed", None)
                record_deltas = getattr(history_record, "hud_deltas", None) or {}
            delta_text = _hud_delta_text(record_deltas)
            lines.append(
                f"- {record_step} {record_action} changed={record_changed} hud:{delta_text}"
            )
    else:
        lines.append("- (none)")
    if blocked_actions:
        lines.append(f"Blocked (forbidden): {', '.join(blocked_actions)}")
    lines.append(f"Candidate actions: {', '.join(candidates)}")
    lines.append("Reply with exactly one action token from the candidate list.")

    return PlanContext(
        candidates=candidates,
        prompt="\n".join(lines),
        metadata={
            "frame": frame,
            "url": url,
            "blocked_actions": blocked_actions,
            "history": history,
            "hud": {},
            "terminal": None,
        },
    )


def desktop_encoder(obs: Observation, token: str) -> Action:
    """Encode one candidate token as the bridge's action type."""
    if not isinstance(token, str) or not token:
        raise ValueError(f"malformed action token {token!r}")

    if token.startswith("key:"):
        name = token[len("key:") :]
        if not name or name != name.strip() or any(c.isspace() or c == "," for c in name):
            raise ValueError(f"malformed key token {token!r}")
        return KeyAction(keys=(name,), hold_ms=KEY_HOLD_MS)

    if token.startswith("move:"):
        rest = token[len("move:") :]
        parts = rest.split(",")
        if len(parts) != 2:
            raise ValueError(f"malformed move token {token!r}")
        coords: list[int] = []
        for part in parts:
            part = part.strip()
            if not _INT_RE.fullmatch(part):
                raise ValueError(f"malformed move token {token!r}")
            coords.append(int(part))
        return MouseDelta(coords[0], coords[1])

    if token.startswith("click:"):
        rest = token[len("click:") :]
        parts = rest.split(",")
        if len(parts) != 2:
            raise ValueError(f"malformed click token {token!r}")
        values: list[float] = []
        for part in parts:
            part = part.strip()
            if not _COORD_RE.fullmatch(part):
                raise ValueError(f"malformed click token {token!r}")
            value = float(part)
            if not math.isfinite(value) or not 0.0 <= value <= 1.0:
                raise ValueError(f"click coordinates must be in [0, 1], got {token!r}")
            values.append(value)
        return ClickSequence(clicks=(Click(values[0], values[1]),))

    raise ValueError(f"malformed action token {token!r}")


def desktop_fallback(context: PlanContext, rng: random.Random | None) -> str:
    """Prefer an arrow key, then a relative move, then a grid click."""
    candidates = context.candidates
    if not candidates:
        raise ValueError("fallback needs at least one candidate")

    for candidate in candidates:
        if candidate in _ARROW_TOKENS:
            return candidate
    for candidate in candidates:
        if candidate.startswith("move:"):
            return candidate
    for candidate in candidates:
        if candidate.startswith("click:"):
            return candidate

    if rng is None:
        return candidates[0]
    return rng.choice(candidates)
