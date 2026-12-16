"""Generic external web-game Tier 1 adapter.

Offline by default: a deterministic heuristic chooses among the generic
candidate tokens derived from a page's DOM snapshot. Set ``--api-base``
and ``--model`` (with ``--image`` for screenshots) to consult any
OpenAI-compatible chat-completions endpoint that accepts image content;
invalid model tokens are retried by the generic planner and fall back to
the heuristic.

The adapter codes against the shared browser bridge only. It relies on
no page-injected game API and imports no browser automation above that
bridge.

Run an external page end to end::

    python -m agent.web_game_agent --url https://example.com/game --steps 20
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import random
import re
import sys
import urllib.request
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from environment.browser_env import (
    DEFAULT_DOM_EXTRACTOR,
    BrowserGameEnv,
    BrowserUnavailableError,
    Click,
    ClickSequence,
    KeyAction,
    Observation,
    encode_png,
)

from .chess_planner import (
    DEFAULT_TIMEOUT_S,
    OpenAICompatibleMoveModel,
    post_chat_completion,
    resolve_api_base,
    resolve_api_key,
    resolve_model_name,
)
from .slow_planner import MoveModelError, PlanContext, SlowPlannerAgent

WEB_KEYS = ("ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Enter", "Space", "Escape")
CANVAS_GRID = 4
MAX_CANDIDATES = 96
_HEURISTIC_SOFTMAX_TEMPERATURE = 0.5

_ARROW_TOKENS = frozenset(f"key:{name}" for name in WEB_KEYS[:4])
_DIALOG_ACTION_RE = re.compile(
    r"\b(?:ok|accept|agree|continue|close|start|play|new game|restart)\b",
    re.IGNORECASE,
)
_DIALOG_HINT_RE = re.compile(r"dialog|cookie|consent", re.IGNORECASE)
_CLICK_COORD_RE = re.compile(
    r"click:\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*,\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))"
)
_COORD_RE = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")
_PAIR_ELEMENT_RE = re.compile(r"click:\s*(\d+)\s*,\s*(\d+)(?![\d.])")
_PAIR_COORD_RE = re.compile(
    r"click:\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*,\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))"
    r"\s*;\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*,\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))"
)
_WEB_SYSTEM_PROMPT = (
    "You are a web-game action selector using the visual screenshot and DOM "
    "structure. Reason briefly about the visible state, then reply with exactly "
    "one token wrapped as <action>token</action>. Never choose a blocked or "
    "forbidden action. You may pair two clicks in one token: click:<i>,<j> for "
    "two elements, or click:<x1>,<y1>;<x2>,<y2> for two coordinates."
)

VOLATILE_DOM_KEYS = frozenset({"step", "ts_ms"})
TERMINAL_RE = re.compile(r"\b(game over|try again|you win|you lost|play again|solved|win!)\b", re.I)
_HUD_PAIR_RE = re.compile(
    r"(?P<name>[A-Za-z][A-Za-z _-]{0,24})\s*[:=]\s*(?P<value>-?\d+(?:\.\d+)?)"
)
_HUD_LABEL_RE = re.compile(r"[A-Za-z][A-Za-z _-]{0,19}")
_HUD_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")
_DEMOTED_CLICK_RE = re.compile(
    r"\b(?:new game|restart|undo|redo|solve|instructions|back)\b", re.IGNORECASE
)
_TERMINAL_RESTART_RE = re.compile(r"\b(?:new game|restart|play again|try again)\b", re.IGNORECASE)
_ACTION_TAG_RE = re.compile(r"<action>\s*(.*?)\s*</action>", re.IGNORECASE | re.DOTALL)
_ACTION_LINE_RE = re.compile(
    r"^\s*(?:action|move|token|choice)\s*:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE
)
_BLOCKED_SENTINEL = object()


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def candidate_tokens(
    dom_state: Mapping[str, Any] | None, keys: Sequence[str] = WEB_KEYS
) -> tuple[str, ...]:
    """Derive the generic candidate tokens for one DOM snapshot.

    Elements become ``click:<i>`` by index, each canvas contributes a
    ``CANVAS_GRID`` x ``CANVAS_GRID`` grid of ``click:<x>,<y>`` cell
    centres, and every key becomes ``key:<Name>``. Tokens are deduped in
    order and capped at ``MAX_CANDIDATES``.
    """
    if dom_state is None:
        dom: Mapping[str, Any] = {}
    elif isinstance(dom_state, Mapping):
        dom = dom_state
    else:
        raise ValueError(f"dom_state must be a mapping or None, got {type(dom_state)}")

    tokens: list[str] = []
    seen: set[str] = set()

    def add(token: str) -> None:
        if token not in seen and len(tokens) < MAX_CANDIDATES:
            seen.add(token)
            tokens.append(token)

    elements = dom.get("elements") or ()
    for index in range(len(elements)):
        add(f"click:{index}")

    for canvas in dom.get("canvases") or ():
        if not isinstance(canvas, Sequence) or isinstance(canvas, (str, bytes)):
            continue
        if len(canvas) != 4 or not all(_is_number(value) for value in canvas):
            continue
        x, y, width, height = (float(value) for value in canvas)
        for row in range(CANVAS_GRID):
            for col in range(CANVAS_GRID):
                cx = x + (col + 0.5) * width / CANVAS_GRID
                cy = y + (row + 0.5) * height / CANVAS_GRID
                add(f"click:{cx:.4f},{cy:.4f}")

    for key in keys or ():
        if isinstance(key, str) and key:
            add(f"key:{key}")

    return tuple(tokens)


def dom_key(dom_state: Any) -> str | None:
    """Canonical key for a DOM snapshot, excluding volatile top-level fields.

    Returns a compact ``json.dumps`` string with sorted keys and the
    ``VOLATILE_DOM_KEYS`` removed, or ``None`` for a non-mapping ``dom_state``.
    """
    if not isinstance(dom_state, Mapping):
        return None
    filtered = {key: value for key, value in dom_state.items() if key not in VOLATILE_DOM_KEYS}
    return json.dumps(filtered, sort_keys=True, separators=(",", ":"), default=repr)


def crop_frame(frame: Any, bbox: Sequence[float] | None) -> Any:
    """Clamp a pixel-space ``(left, top, width, height)`` crop to a frame."""
    if frame is None or bbox is None:
        return frame
    if len(bbox) != 4 or not all(_is_number(value) for value in bbox):
        raise ValueError(f"bbox must be four numbers, got {bbox!r}")
    left, top, width, height = (float(value) for value in bbox)
    if width <= 0 or height <= 0:
        raise ValueError(f"bbox needs a positive area, got {bbox!r}")
    array = np.asarray(frame)
    if array.ndim not in (2, 3):
        raise ValueError(f"frame must be 2-D or 3-D, got shape {array.shape}")
    frame_height, frame_width = array.shape[:2]
    x0 = max(0, min(int(round(left)), frame_width - 1))
    y0 = max(0, min(int(round(top)), frame_height - 1))
    x1 = max(x0 + 1, min(x0 + int(round(width)), frame_width))
    y1 = max(y0 + 1, min(y0 + int(round(height)), frame_height))
    return array[y0:y1, x0:x1]


def frame_digest(frame: Any, stride: int = 4) -> np.ndarray | None:
    """Strided grayscale float sample of ``frame``; ``None`` when frame is ``None``."""
    if isinstance(stride, bool) or not isinstance(stride, int) or stride < 1:
        raise ValueError(f"stride must be a positive int, got {stride!r}")
    if frame is None:
        return None
    array = np.asarray(frame)
    if array.ndim not in (2, 3):
        raise ValueError(f"frame must be 2-D or 3-D, got shape {array.shape}")
    sampled = array[::stride, ::stride]
    if sampled.ndim == 3:
        return np.asarray(sampled.mean(axis=2), dtype=float)
    return np.asarray(sampled, dtype=float)


SHARP_DELTA = 15.0
MIN_SHARP_FRACTION = 0.002


def frame_changed(
    before: Any,
    after: Any,
    threshold: float = 1.5,
    *,
    sharp_delta: float = SHARP_DELTA,
    min_sharp_fraction: float = MIN_SHARP_FRACTION,
) -> bool | None:
    """Whether two frame digests differ meaningfully.

    A change counts when either the global mean absolute difference reaches
    ``threshold`` or at least ``min_sharp_fraction`` of the pixels differ by
    ``sharp_delta`` or more. The second test catches a localized highlight --
    one selected chess square moves the global mean by only ~0.3, but changes
    ~0.4 % of the board sharply -- while a one-level render noise (|diff| = 1)
    can never reach ``sharp_delta``.

    Returns ``None`` when either digest is ``None`` and ``True`` when the
    digest shapes differ.
    """
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
        raise ValueError(f"threshold must be a number, got {threshold!r}")
    if not math.isfinite(float(threshold)) or float(threshold) < 0:
        raise ValueError(f"threshold must be a finite non-negative number, got {threshold!r}")
    if isinstance(sharp_delta, bool) or not isinstance(sharp_delta, (int, float)):
        raise ValueError(f"sharp_delta must be a number, got {sharp_delta!r}")
    if not math.isfinite(float(sharp_delta)) or float(sharp_delta) < 0:
        raise ValueError(f"sharp_delta must be a finite non-negative number, got {sharp_delta!r}")
    if (
        isinstance(min_sharp_fraction, bool)
        or not isinstance(min_sharp_fraction, (int, float))
        or not math.isfinite(float(min_sharp_fraction))
        or not 0.0 <= float(min_sharp_fraction) <= 1.0
    ):
        raise ValueError(
            f"min_sharp_fraction must be a number in [0, 1], got {min_sharp_fraction!r}"
        )
    if before is None or after is None:
        return None
    before_array = np.asarray(before, dtype=float)
    after_array = np.asarray(after, dtype=float)
    if before_array.shape != after_array.shape:
        return True
    if before_array.size == 0:
        return False
    difference = np.abs(after_array - before_array)
    if float(np.mean(difference)) >= float(threshold):
        return True
    sharp_fraction = float(np.mean(difference >= float(sharp_delta)))
    return bool(sharp_fraction >= float(min_sharp_fraction))


def _positioned_texts(dom_state: Mapping[str, Any]) -> list[tuple[str, float, float]]:
    """``(text, x, y)`` triples for labels and elements carrying numeric centres."""
    positioned: list[tuple[str, float, float]] = []
    for source_key in ("labels", "elements"):
        source = dom_state.get(source_key)
        if isinstance(source, (str, bytes)) or not isinstance(source, Sequence):
            continue
        for entry in source:
            if not isinstance(entry, Mapping):
                continue
            text = entry.get("text")
            if text is None:
                text_string = ""
            elif isinstance(text, str):
                text_string = text
            else:
                text_string = str(text)
            x, y = entry.get("x"), entry.get("y")
            if not _is_number(x) or not _is_number(y):
                continue
            if not (math.isfinite(float(x)) and math.isfinite(float(y))):
                continue
            positioned.append((text_string, float(x), float(y)))
    return positioned


def hud_numbers(dom_state: Any) -> dict[str, float]:
    """Named counters only from a DOM snapshot; raw board-tile numbers excluded.

    Two generic sources are recognised, capped at 12 keys: ``name: number`` /
    ``name = number`` pairs in the visible text, and a short alphabetic label
    paired with a numeric label whose centre is within ~0.08 normalized
    distance (labels that also name a button or link are chrome and skipped).
    A bare number with no named label never becomes a key.
    """
    numbers: dict[str, float] = {}
    if not isinstance(dom_state, Mapping):
        return numbers

    text = dom_state.get("text")
    if isinstance(text, str):
        for match in _HUD_PAIR_RE.finditer(text):
            key = match.group("name").strip().lower()
            if not key or key in numbers or len(numbers) >= 12:
                continue
            numbers[key] = float(match.group("value"))

    positioned = _positioned_texts(dom_state)
    numeric_labels = [
        (float(item_text.strip()), x, y)
        for item_text, x, y in positioned
        if _HUD_NUMBER_RE.fullmatch(item_text.strip())
    ]
    element_texts = {
        str(entry.get("text") or "").strip().lower()
        for entry in (dom_state.get("elements") or ())
        if isinstance(entry, Mapping)
    }
    for item_text, x, y in positioned:
        label = item_text.strip().rstrip(":").strip()
        if not _HUD_LABEL_RE.fullmatch(label):
            continue
        key = " ".join(label.split()).lower()
        if not key or key in numbers or len(numbers) >= 12:
            continue
        if key in element_texts:
            continue  # buttons and links are chrome, not HUD names
        best_value: float | None = None
        best_distance = math.inf
        for value, numeric_x, numeric_y in numeric_labels:
            distance = math.hypot(numeric_x - x, numeric_y - y)
            if distance <= 0.08 + 1e-9 and distance < best_distance:
                best_value = value
                best_distance = distance
        if best_value is not None:
            numbers[key] = best_value
    return numbers


def hud_deltas(before: Any, after: Any) -> dict[str, float]:
    """Changed counters present in both mappings, capped at 12 keys."""
    if not isinstance(before, Mapping) or not isinstance(after, Mapping):
        return {}
    deltas: dict[str, float] = {}
    for key, before_value in before.items():
        if key not in after:
            continue
        if not _is_number(before_value) or not _is_number(after[key]):
            continue
        delta = float(after[key]) - float(before_value)
        if delta != 0.0:
            deltas[str(key)] = delta
            if len(deltas) >= 12:
                break
    return deltas


def spatial_summary(
    dom_state: Any, rows: int = 3, cols: int = 3
) -> dict[tuple[int, int], dict[str, Any]]:
    """Bucket label/element centres into a ``rows`` x ``cols`` spatial grid.

    Keys are ``(row, col)`` cells; each non-empty cell maps to
    ``{"row", "col", "count", "texts"}`` with at most 3 texts of 40 chars.
    """
    if isinstance(rows, bool) or not isinstance(rows, int) or rows < 1:
        raise ValueError(f"rows must be a positive int, got {rows!r}")
    if isinstance(cols, bool) or not isinstance(cols, int) or cols < 1:
        raise ValueError(f"cols must be a positive int, got {cols!r}")
    cells: dict[tuple[int, int], dict[str, Any]] = {}
    if not isinstance(dom_state, Mapping):
        return cells
    for item_text, x, y in _positioned_texts(dom_state):
        col = min(cols - 1, max(0, int(x * cols)))
        row = min(rows - 1, max(0, int(y * rows)))
        cell = cells.get((row, col))
        if cell is None:
            cell = {"row": row, "col": col, "count": 0, "texts": []}
            cells[(row, col)] = cell
        cell["count"] = int(cell["count"]) + 1
        display_text = item_text.strip()[:40]
        if display_text and len(cell["texts"]) < 3:
            cell["texts"].append(display_text)
    return cells


def terminal_state(dom_state: Any) -> str | None:
    """Matched terminal phrase in visible text, or ``None``.

    Only the visible ``text``, ``labels[].text`` and ``elements[].text`` are
    searched, so a persistent toolbar button such as "New Game" alone (which
    matches no terminal phrase) is not terminal.
    """
    if not isinstance(dom_state, Mapping):
        return None
    texts: list[str] = []
    text = dom_state.get("text")
    if isinstance(text, str):
        texts.append(text)
    elif text is not None:
        texts.append(str(text))
    for source_key in ("labels", "elements"):
        source = dom_state.get(source_key)
        if isinstance(source, (str, bytes)) or not isinstance(source, Sequence):
            continue
        for entry in source:
            if isinstance(entry, Mapping):
                entry_text = entry.get("text")
                if isinstance(entry_text, str):
                    texts.append(entry_text)
                elif entry_text is not None:
                    texts.append(str(entry_text))
            elif isinstance(entry, str):
                texts.append(entry)
    for candidate_text in texts:
        match = TERMINAL_RE.search(candidate_text)
        if match is not None:
            return match.group(0)
    return None


def _hud_delta_text(values: Mapping[str, Any]) -> str:
    """Compact signed rendering of a HUD delta mapping for prompts and logs."""
    if not values:
        return "-"
    parts: list[str] = []
    for key, value in values.items():
        if _is_number(value):
            parts.append(f"{key}={float(value):+g}")
    return ", ".join(parts) if parts else "-"


def _blocked_tokens(blocked: Any) -> frozenset[str]:
    """Normalise a blocked-token collection (or single token) to stripped strings."""
    if blocked is None:
        return frozenset()
    if isinstance(blocked, str):
        token = blocked.strip()
        return frozenset({token}) if token else frozenset()
    tokens: set[str] = set()
    try:
        iterator = iter(blocked)  # type: ignore[arg-type]
    except TypeError:
        return frozenset()
    for token in iterator:
        if isinstance(token, str) and token.strip():
            tokens.add(token.strip())
    return frozenset(tokens)


@dataclass
class TurnRecord:
    """One executed action and whether the page observably changed."""

    step: int
    action: str
    changed: bool
    hud_deltas: dict[str, float]


def _observation_parts(obs: Any) -> tuple[Any, Any]:
    """``(dom_state, frame)`` from an observation or a bare DOM mapping."""
    if isinstance(obs, Mapping):
        return obs, None
    return getattr(obs, "dom_state", None), getattr(obs, "frame", None)


class TurnMemory:
    """Per-episode memory of no-op actions, bounded history and change baseline.

    ``record`` compares the new observation against the baseline taken by
    ``observe``/the previous ``record``: an unchanged page blocks the exact
    action token, while any DOM or frame change clears blocked actions.
    """

    def __init__(
        self,
        history_size: int = 6,
        stride: int = 4,
        frame_threshold: float = 1.5,
        frame_bbox: Sequence[float] | None = None,
        ring_size: int = 14,
        cycle_cooldown: int = 6,
    ) -> None:
        if isinstance(history_size, bool) or not isinstance(history_size, int) or history_size < 1:
            raise ValueError(f"history_size must be a positive int, got {history_size!r}")
        if isinstance(stride, bool) or not isinstance(stride, int) or stride < 1:
            raise ValueError(f"stride must be a positive int, got {stride!r}")
        if isinstance(ring_size, bool) or not isinstance(ring_size, int) or ring_size < 2:
            raise ValueError(f"ring_size must be an int >= 2, got {ring_size!r}")
        if (
            isinstance(cycle_cooldown, bool)
            or not isinstance(cycle_cooldown, int)
            or cycle_cooldown < 1
        ):
            raise ValueError(f"cycle_cooldown must be a positive int, got {cycle_cooldown!r}")
        if isinstance(frame_threshold, bool) or not isinstance(frame_threshold, (int, float)):
            raise ValueError(f"frame_threshold must be a number, got {frame_threshold!r}")
        if not math.isfinite(float(frame_threshold)) or float(frame_threshold) < 0:
            raise ValueError(
                f"frame_threshold must be a finite non-negative number, got {frame_threshold!r}"
            )
        if frame_bbox is not None:
            if (
                isinstance(frame_bbox, (str, bytes))
                or not isinstance(frame_bbox, Sequence)
                or len(frame_bbox) != 4
                or not all(_is_number(value) for value in frame_bbox)
            ):
                raise ValueError(
                    f"frame_bbox must be (left, top, width, height) numbers or None, "
                    f"got {frame_bbox!r}"
                )
            frame_bbox = tuple(float(value) for value in frame_bbox)
            if frame_bbox[2] <= 0 or frame_bbox[3] <= 0:
                raise ValueError(f"frame_bbox needs a positive area, got {frame_bbox!r}")
        self.history_size = history_size
        self.stride = stride
        self.frame_threshold = float(frame_threshold)
        self.frame_bbox = frame_bbox
        self.ring_size = ring_size
        self.cycle_cooldown = cycle_cooldown
        self._history: deque[TurnRecord] = deque(maxlen=history_size)
        self._blocked: set[str] = set()
        self._step = 0
        self._baseline_dom_key: str | None = None
        self._baseline_frame_digest: np.ndarray | None = None
        self._baseline_hud: dict[str, float] = {}
        self._recent_states: deque[str] = deque(maxlen=ring_size)
        self._state: str | None = None
        self._cycle_penalties: dict[tuple[str, str], int] = {}

    @staticmethod
    def _state_signature(
        dom_key_value: str | None, digest: np.ndarray | None, hud: Mapping[str, float]
    ) -> str:
        digest_part = (
            hashlib.sha256(np.asarray(digest, dtype=np.float32).tobytes()).hexdigest()[:12]
            if digest is not None
            else ""
        )
        hud_part = ",".join(f"{key}={hud[key]:g}" for key in sorted(hud))
        return f"{dom_key_value or ''}|{digest_part}|{hud_part}"

    def reset(self, obs: Any = None) -> None:
        """Clear history, blocked actions and step; baseline from ``obs`` if given."""
        self._history.clear()
        self._blocked.clear()
        self._step = 0
        self._baseline_dom_key = None
        self._baseline_frame_digest = None
        self._baseline_hud = {}
        self._recent_states.clear()
        self._state = None
        self._cycle_penalties.clear()
        if obs is not None:
            self.observe(obs)

    def observe(self, obs: Any) -> None:
        """Take the change-detection baseline (DOM key, frame digest, HUD) from ``obs``."""
        dom_state, frame = _observation_parts(obs)
        self._baseline_dom_key = dom_key(dom_state)
        self._baseline_frame_digest = frame_digest(
            crop_frame(frame, self.frame_bbox), stride=self.stride
        )
        self._baseline_hud = hud_numbers(dom_state)
        self._state = self._state_signature(
            self._baseline_dom_key, self._baseline_frame_digest, self._baseline_hud
        )
        self._recent_states.clear()
        self._recent_states.append(self._state)

    def record(self, action_token: str, obs: Any) -> TurnRecord:
        """Record one executed action against the baseline and advance the baseline."""
        if not isinstance(action_token, str) or not action_token:
            raise ValueError(f"action_token must be a non-empty string, got {action_token!r}")
        dom_state, frame = _observation_parts(obs)
        before_state = self._state
        after_dom_key = dom_key(dom_state)
        after_frame_digest = frame_digest(crop_frame(frame, self.frame_bbox), stride=self.stride)
        after_hud = hud_numbers(dom_state)
        after_state = self._state_signature(after_dom_key, after_frame_digest, after_hud)
        dom_changed = self._baseline_dom_key != after_dom_key
        frame_result = frame_changed(
            self._baseline_frame_digest,
            after_frame_digest,
            threshold=self.frame_threshold,
        )
        changed = bool(dom_changed or frame_result)
        deltas = hud_deltas(self._baseline_hud, after_hud)
        self._step += 1
        record = TurnRecord(
            step=self._step, action=action_token, changed=changed, hud_deltas=deltas
        )
        if changed:
            self._blocked.clear()
        else:
            self._blocked.add(action_token)
        # The page can change on every step and still oscillate A -> B -> A.
        # A one-step unchanged-transition guard cannot see that, so keep a
        # bounded ring of visited state hashes and cool down the closing edge.
        if (
            before_state is not None
            and after_state != before_state
            and after_state in self._recent_states
        ):
            self._cycle_penalties[(before_state, action_token)] = self._step + self.cycle_cooldown
        self._recent_states.append(after_state)
        self._state = after_state
        self._history.append(record)
        self._baseline_dom_key = after_dom_key
        self._baseline_frame_digest = after_frame_digest
        self._baseline_hud = dict(after_hud)
        if len(self._cycle_penalties) > 64:
            self._cycle_penalties = {
                key: expiry for key, expiry in self._cycle_penalties.items() if expiry > self._step
            }
        return record

    def _active_cycle_actions(self) -> set[str]:
        if self._state is None:
            return set()
        return {
            action
            for (state, action), expiry in self._cycle_penalties.items()
            if state == self._state and expiry > self._step
        }

    @property
    def recent_states(self) -> tuple[str, ...]:
        """Bounded ring of the last visited state hashes, oldest first."""
        return tuple(self._recent_states)

    @property
    def blocked_actions(self) -> tuple[str, ...]:
        """Sorted tokens whose last execution left the page unchanged or looped."""
        return tuple(sorted(set(self._blocked) | self._active_cycle_actions()))

    def filter_candidates(self, candidates: Any) -> tuple[str, ...]:
        """Drop blocked tokens; if blocking would empty the list, clear and keep all."""
        original = tuple(candidates) if candidates is not None else ()
        blocked = set(self.blocked_actions)
        filtered = tuple(token for token in original if token not in blocked)
        if filtered or not original:
            return filtered
        self._blocked.clear()
        self._cycle_penalties.clear()
        # Keep only the current state in the ring: otherwise the edge just
        # cleared is re-penalized on the very next record.
        self._recent_states.clear()
        if self._state is not None:
            self._recent_states.append(self._state)
        return original

    def history_records(self) -> tuple[dict[str, Any], ...]:
        """Bounded history as ``{step, action, changed, hud_deltas}`` dicts."""
        return tuple(
            {
                "step": record.step,
                "action": record.action,
                "changed": record.changed,
                "hud_deltas": dict(record.hud_deltas),
            }
            for record in self._history
        )


def _label_text(label: Any) -> str:
    if isinstance(label, Mapping):
        text = label.get("text", "")
        return text if isinstance(text, str) else str(text)
    return str(label)


def _element_line(index: int, element: Any) -> str:
    if isinstance(element, Mapping):
        detail = f"<{element.get('tag', '')}> {element.get('text', '')}".strip()
        return f"- click:{index} {detail} at ({element.get('x')}, {element.get('y')})"
    return f"- click:{index} {element}"


def web_context(
    obs: Observation,
    *,
    keys: Sequence[str] = WEB_KEYS,
    memory: TurnMemory | None = None,
) -> PlanContext:
    """Turn a web observation into planner candidates and a prompt.

    When ``memory`` is given its blocked actions filter the candidates (with
    the never-empty guard) and its history is summarised in the prompt.
    """
    dom = obs.dom_state
    if not isinstance(dom, Mapping):
        raise ValueError(f"web observation needs a DOM state mapping, got {type(dom)}")

    raw_candidates = candidate_tokens(dom, keys=keys)
    candidates = memory.filter_candidates(raw_candidates) if memory is not None else raw_candidates
    blocked_actions = memory.blocked_actions if memory is not None else ()
    history = memory.history_records() if memory is not None else ()
    hud = hud_numbers(dom)
    spatial = spatial_summary(dom)
    terminal = terminal_state(dom)
    title = dom.get("title") or ""
    url = obs.url or dom.get("url") or ""
    text = dom.get("text") or ""

    lines = [
        "Choose one action token to play this web game.",
        f"Title: {title}",
        f"URL: {url}",
        f"Visible text: {text}",
        "Labels:",
    ]
    for label in list(dom.get("labels") or ())[:80]:
        lines.append(f"- {_label_text(label)}")
    lines.append("Elements:")
    for index, element in enumerate(list(dom.get("elements") or ())[:MAX_CANDIDATES]):
        lines.append(_element_line(index, element))
    lines.append("Canvases:")
    for canvas in dom.get("canvases") or ():
        lines.append(f"- {list(canvas) if isinstance(canvas, Sequence) else canvas!r}")
    dialogs = list(dom.get("dialogs") or ())
    if dialogs:
        lines.append("Dialogs:")
        for dialog in dialogs:
            if isinstance(dialog, Mapping):
                lines.append(f"- {dialog.get('text', '')} (selector: {dialog.get('selector', '')})")
            else:
                lines.append(f"- {dialog}")
    lines.append("Spatial grid:")
    if spatial:
        for cell in sorted(spatial.values(), key=lambda item: (item["row"], item["col"])):
            lines.append(f"- row {cell['row']} col {cell['col']}: {' | '.join(cell['texts'])}")
    else:
        lines.append("- (none)")
    lines.append("HUD counters:")
    if hud:
        for hud_key, hud_value in hud.items():
            lines.append(f"- {hud_key}: {hud_value:g}")
    else:
        lines.append("- (none)")
    lines.append("Turn memory:")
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
            delta_text = (
                _hud_delta_text(record_deltas) if isinstance(record_deltas, Mapping) else "-"
            )
            lines.append(
                f"- {record_step} {record_action} changed={record_changed} hud:{delta_text}"
            )
    else:
        lines.append("- (none)")
    if blocked_actions:
        lines.append(f"Blocked (forbidden): {', '.join(blocked_actions)}")
    if terminal is not None:
        lines.append(f"Terminal: {terminal}")
    lines.append(
        "Paired actions: click:<i>,<j> clicks element i then element j in one turn "
        "(use it for a from -> to board move); click:<x1>,<y1>;<x2>,<y2> clicks two "
        "coordinates."
    )
    lines.append(f"Candidate actions: {', '.join(candidates)}")
    lines.append(
        "Reply with exactly one action token: a candidate, or a paired click composed from them."
    )

    return PlanContext(
        candidates=candidates,
        prompt="\n".join(lines),
        metadata={
            "dom_state": dict(dom),
            "frame": obs.frame,
            "url": obs.url,
            "blocked_actions": blocked_actions,
            "history": history,
            "hud": hud,
            "spatial": spatial,
            "terminal": terminal,
        },
    )


def _element_click(obs: Observation, index: int) -> ClickSequence:
    dom = obs.dom_state
    if not isinstance(dom, Mapping):
        raise ValueError(f"web observation needs a DOM state mapping, got {type(dom)}")
    elements = dom.get("elements") or ()
    if index < 0 or index >= len(elements):
        raise ValueError(f"element index {index} is out of range for {len(elements)} elements")
    element = elements[index]
    if not isinstance(element, Mapping):
        raise ValueError(f"element {index} must be a mapping, got {type(element)}")
    x, y = element.get("x"), element.get("y")
    if not _is_number(x) or not _is_number(y):
        raise ValueError(f"element {index} needs numeric x and y centres, got ({x!r}, {y!r})")
    return ClickSequence(clicks=(Click(float(x), float(y)),))


def _coordinate_click(text: str, token: str) -> Click:
    """Parse one ``x,y`` coordinate pair in [0, 1]."""
    parts = [part.strip() for part in text.split(",")]
    if len(parts) != 2:
        raise ValueError(f"malformed click token {token!r}")
    coords: list[float] = []
    for part in parts:
        if not _COORD_RE.fullmatch(part):
            raise ValueError(f"malformed click token {token!r}")
        value = float(part)
        if not math.isfinite(value) or not 0.0 <= value <= 1.0:
            raise ValueError(f"click coordinates must be in [0, 1], got {token!r}")
        coords.append(value)
    return Click(coords[0], coords[1])


def web_encoder(obs: Observation, token: str) -> ClickSequence | KeyAction:
    """Encode one candidate token as the bridge's action type.

    ``click:<i>`` clicks element ``i``; ``click:<i>,<j>`` clicks two elements
    in order (a chess from -> to move); ``click:<x>,<y>`` is one coordinate
    click and ``click:<x1>,<y1>;<x2>,<y2>`` is a coordinate pair. An all-digit
    comma pair is an element pair; write coordinates as decimals to avoid the
    ambiguity.
    """
    if not isinstance(token, str) or not token:
        raise ValueError(f"action token must be a non-empty string, got {token!r}")

    if token.startswith("key:"):
        name = token[len("key:") :]
        if not name or name != name.strip() or any(char.isspace() or char == "," for char in name):
            raise ValueError(f"malformed key token {token!r}")
        return KeyAction(keys=(name,), hold_ms=0)

    if token.startswith("click:"):
        rest = token[len("click:") :]
        if not rest:
            raise ValueError(f"malformed click token {token!r}")
        if ";" in rest:
            parts = rest.split(";")
            if len(parts) != 2:
                raise ValueError(f"malformed click token {token!r}")
            first, second = (_coordinate_click(part, token) for part in parts)
            return ClickSequence(clicks=(first, second))
        if "," in rest:
            parts = [part.strip() for part in rest.split(",")]
            if len(parts) != 2:
                raise ValueError(f"malformed click token {token!r}")
            if parts[0].isdigit() and parts[1].isdigit():
                first = _element_click(obs, int(parts[0])).clicks[0]
                second = _element_click(obs, int(parts[1])).clicks[0]
                return ClickSequence(clicks=(first, second))
            return ClickSequence(clicks=(_coordinate_click(rest, token),))
        if not rest.isdigit():
            raise ValueError(f"malformed click token {token!r}")
        return _element_click(obs, int(rest))

    raise ValueError(f"malformed action token {token!r}")


def _context_dom(context: PlanContext) -> Mapping[str, Any]:
    dom = context.metadata.get("dom_state")
    if isinstance(dom, Mapping):
        return dom
    return context.metadata if isinstance(context.metadata, Mapping) else {}


def web_fallback(context: PlanContext, rng: random.Random | None) -> str:
    """Prefer dismissing a dialog, then an arrow key, then a seeded choice."""
    candidates = context.candidates
    if not candidates:
        raise ValueError("fallback needs at least one candidate")

    dom = _context_dom(context)
    dialogs = dom.get("dialogs")
    if dialogs is None:
        dialogs = context.metadata.get("dialogs")
    if dialogs:
        elements = dom.get("elements") or ()
        for index, element in enumerate(elements):
            token = f"click:{index}"
            if token not in candidates or not isinstance(element, Mapping):
                continue
            text = element.get("text") or ""
            if isinstance(text, str) and _DIALOG_ACTION_RE.search(text):
                return token
        for candidate in candidates:
            if candidate.startswith("click:"):
                return candidate

    for candidate in candidates:
        if candidate in _ARROW_TOKENS:
            return candidate

    if rng is None:
        return candidates[0]
    return rng.choice(candidates)


@dataclass
class ScriptedMoveModel:
    """Deterministic step script: each ``propose`` call consumes one token.

    A token that is not among the current candidates is still consumed (it
    is returned as ``None``), so an invalid script entry cannot loop.
    """

    tokens: tuple[str, ...] = ()
    _cursor: int = field(default=0, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if isinstance(self.tokens, (str, bytes)) or not isinstance(self.tokens, Sequence):
            raise ValueError(f"tokens must be a sequence of token strings, got {self.tokens!r}")
        tokens = tuple(self.tokens)
        for token in tokens:
            if not isinstance(token, str) or not token:
                raise ValueError(f"tokens must be non-empty strings, got {token!r}")
        self.tokens = tokens

    def reset(self) -> None:
        self._cursor = 0

    def propose(self, prompt: str, candidates: tuple[str, ...], attempt: int) -> str | None:
        if self._cursor >= len(self.tokens):
            return None
        token = self.tokens[self._cursor]
        self._cursor += 1
        return token if token in candidates else None


def _prompt_section_has_entries(prompt: Any, heading: str) -> bool:
    """Whether a ``heading`` prompt section is followed by a ``- `` entry line."""
    if not isinstance(prompt, str):
        return False
    in_section = False
    for line in prompt.splitlines():
        stripped = line.strip()
        if stripped.startswith(heading):
            in_section = True
            continue
        if in_section:
            if stripped.startswith("-"):
                return True
            if stripped:
                in_section = False
    return False


def _click_element_text(candidate: str, elements: Any) -> str:
    """Element text for an indexed ``click:<i>`` token, else ``""``."""
    if not candidate.startswith("click:"):
        return ""
    rest = candidate[len("click:") :]
    if not rest.isdigit():
        return ""
    if isinstance(elements, (str, bytes)) or not isinstance(elements, Sequence):
        return ""
    index = int(rest)
    if index < 0 or index >= len(elements):
        return ""
    element = elements[index]
    if isinstance(element, Mapping):
        text = element.get("text")
        return text if isinstance(text, str) else "" if text is None else str(text)
    return element if isinstance(element, str) else ""


def _history_stats(history: Any) -> dict[str, tuple[int, int, int]]:
    """Per-token ``(successes, failures, positive_hud_deltas)`` from history records."""
    stats: dict[str, list[int]] = {}
    if isinstance(history, (str, bytes)) or not isinstance(history, Sequence):
        return {}
    for record in history:
        if isinstance(record, Mapping):
            action = record.get("action") or record.get("token")
            changed = record.get("changed")
            deltas = record.get("hud_deltas") or {}
        else:
            action = getattr(record, "action", None) or getattr(record, "token", None)
            changed = getattr(record, "changed", None)
            deltas = getattr(record, "hud_deltas", None) or {}
        if not isinstance(action, str) or not action:
            continue
        entry = stats.setdefault(action, [0, 0, 0])
        if changed:
            entry[0] += 1
        else:
            entry[1] += 1
        if isinstance(deltas, Mapping):
            for delta_value in deltas.values():
                if _is_number(delta_value) and float(delta_value) > 0:
                    entry[2] += 1
    return {token: (values[0], values[1], values[2]) for token, values in stats.items()}


@dataclass(frozen=True)
class HeuristicMoveModel:
    """Offline proposer; ``propose`` is attempt 0 only, never network.

    ``propose_context`` ranks candidates from the plan context alone: terminal
    restart clicks, then dialog-dismiss clicks, then canvas coordinate clicks,
    then keys, then element clicks (demoting clicks whose text looks like
    navigation unless terminal), adjusted by history bonuses from
    ``context.metadata``. Untried actions outrank a single past success and the
    most recent actions are penalised. The ranked list is consumed through a
    temperature-scaled softmax order, so equal-priority candidates (for
    example several untried keys) are sampled randomly instead of always in
    document order, while a clear score gap still wins.
    """

    rng: random.Random | None = None
    _orders: dict[tuple[Any, ...], list[str]] = field(
        default_factory=dict, compare=False, repr=False, hash=False
    )

    def propose(self, prompt: str, candidates: tuple[str, ...], attempt: int) -> str | None:
        if attempt != 0 or not candidates:
            return None
        prompt_text = prompt if isinstance(prompt, str) else ""
        if _DIALOG_HINT_RE.search(prompt_text):
            for candidate in candidates:
                if candidate.startswith("click:"):
                    return candidate
        for candidate in candidates:
            if "," in candidate and candidate.startswith("click:"):
                return candidate
        for candidate in candidates:
            if candidate.startswith("key:"):
                return candidate
        return candidates[0]

    def _softmax_order(self, scored: Sequence[tuple[int, int, str]]) -> list[str]:
        """Weighted sample without replacement, proportional to ``exp(score / T)``."""
        rng = self.rng if self.rng is not None else random
        scores = [-negative for negative, _index, _candidate in scored]
        peak = max(scores)
        weights = [math.exp((score - peak) / _HEURISTIC_SOFTMAX_TEMPERATURE) for score in scores]
        keyed: list[tuple[float, int, str]] = []
        for weight, (_negative, index, candidate) in zip(weights, scored, strict=False):
            draw = max(rng.random(), 1e-12)
            keyed.append((draw ** (1.0 / max(weight, 1e-12)), index, candidate))
        keyed.sort(key=lambda item: (item[0], -item[1]), reverse=True)
        return [candidate for _key, _index, candidate in keyed]

    def propose_context(self, context: PlanContext, attempt: int) -> str | None:
        """Return the ``attempt``-th token of a softmax-sampled ranking."""
        if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 0:
            return None
        raw_candidates = getattr(context, "candidates", ()) or ()
        candidates = tuple(raw_candidates)
        if not candidates:
            return None
        metadata_value = getattr(context, "metadata", None)
        metadata: Mapping[str, Any] = metadata_value if isinstance(metadata_value, Mapping) else {}
        dom_value = metadata.get("dom_state")
        dom: Mapping[str, Any] = dom_value if isinstance(dom_value, Mapping) else metadata
        prompt = getattr(context, "prompt", "")
        blocked = _blocked_tokens(metadata.get("blocked_actions", metadata.get("blocked")))
        terminal = (
            bool(metadata.get("terminal"))
            if "terminal" in metadata
            else terminal_state(dom) is not None
        )
        dialogs = dom.get("dialogs") or metadata.get("dialogs")
        has_dialogs = bool(dialogs) or _prompt_section_has_entries(prompt, "Dialogs:")
        canvases = dom.get("canvases") or metadata.get("canvases")
        has_canvases = bool(canvases) or _prompt_section_has_entries(prompt, "Canvases:")
        elements = dom.get("elements") or metadata.get("elements") or ()
        stats = _history_stats(metadata.get("history"))
        recent_actions: list[str] = []
        history_entries = metadata.get("history")
        if isinstance(history_entries, Sequence) and not isinstance(history_entries, (str, bytes)):
            for history_record in reversed(history_entries):
                action = (
                    history_record.get("action")
                    if isinstance(history_record, Mapping)
                    else getattr(history_record, "action", None)
                )
                if isinstance(action, str) and action:
                    recent_actions.append(action)
                if len(recent_actions) >= 3:
                    break

        scored: list[tuple[int, int, str]] = []
        for index, candidate in enumerate(candidates):
            if not isinstance(candidate, str) or not candidate or candidate in blocked:
                continue
            rest = candidate[len("click:") :] if candidate.startswith("click:") else ""
            is_element_click = candidate.startswith("click:") and rest.isdigit()
            is_coordinate_click = candidate.startswith("click:") and "," in rest
            element_text = _click_element_text(candidate, elements)
            if terminal and is_element_click and _TERMINAL_RESTART_RE.search(element_text):
                score = 400
            elif has_dialogs and is_element_click and _DIALOG_ACTION_RE.search(element_text):
                score = 300
            elif has_canvases and is_coordinate_click:
                score = 200
            elif candidate.startswith("key:"):
                score = 100
            else:
                score = 0
            if (
                candidate.startswith("click:")
                and element_text
                and not terminal
                and _DEMOTED_CLICK_RE.search(element_text)
            ):
                score -= 50
            token_stats = stats.get(candidate)
            if token_stats is None:
                score += 8  # exploration: untouched actions outrank one past success
            else:
                successes, failures, positive_deltas = token_stats
                score += 6 * min(successes, 2) - 5 * failures + 2 * min(positive_deltas, 3)
            if recent_actions:
                if candidate == recent_actions[0]:
                    score -= 10
                elif candidate in recent_actions:
                    score -= 4
            scored.append((-score, index, candidate))

        scored.sort()
        if attempt >= len(scored):
            return None
        order_key = tuple(scored)
        order = self._orders.get(order_key)
        if order is None:
            order = self._softmax_order(scored)
            if len(self._orders) >= 8:
                self._orders.clear()
            self._orders[order_key] = order
        if attempt >= len(order):
            return None
        return order[attempt]


def _extract_paired_token(text: str, candidates: Sequence[str]) -> str | None:
    """Recognize a paired click the model composed from single candidates.

    ``click:<i>,<j>`` is valid when both element tokens are in the pool;
    ``click:<x1>,<y1>;<x2>,<y2>`` is valid when every coordinate is in [0, 1].
    Pairs are intentionally not enumerated as candidates -- the model composes
    them -- so this validator is the only place they are admitted.
    """
    pool = set(candidates)
    match = _PAIR_COORD_RE.search(text)
    if match is not None:
        values = [float(group) for group in match.groups()]
        if all(math.isfinite(value) and 0.0 <= value <= 1.0 for value in values):
            x1, y1, x2, y2 = values
            token = f"click:{x1:.4f},{y1:.4f};{x2:.4f},{y2:.4f}"
            return token if token in pool or pool else None
    match = _PAIR_ELEMENT_RE.search(text)
    if match is not None:
        first, second = match.group(1), match.group(2)
        token = f"click:{first},{second}"
        if token in pool or (f"click:{first}" in pool and f"click:{second}" in pool):
            return token
    return None


def extract_candidate(text: Any, candidates: Sequence[str]) -> str | None:
    """Pull one candidate token out of free-form model text."""
    if not isinstance(text, str):
        return None
    paired = _extract_paired_token(text, candidates)
    if paired is not None:
        return paired
    pool = tuple(candidates)
    for match in _CLICK_COORD_RE.finditer(text):
        x, y = float(match.group(1)), float(match.group(2))
        if not (math.isfinite(x) and math.isfinite(y)):
            continue
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            continue
        token = f"click:{x:.4f},{y:.4f}"
        if token in pool:
            return token
    for candidate in sorted(pool, key=len, reverse=True):
        if not candidate or candidate not in text:
            continue
        if re.fullmatch(r"click:\d+", candidate):
            end = text.find(candidate) + len(candidate)
            if end < len(text) and text[end] in "0123456789.,":
                continue
        return candidate
    return None


def _resolve_reply_fragment(
    fragment: Any, candidates: Sequence[str], blocked: frozenset[str]
) -> str | object | None:
    """Resolve one reply fragment against candidates; blocked resolves to a sentinel."""
    if not isinstance(fragment, str):
        return None
    cleaned = fragment.strip()
    if not cleaned:
        return None
    resolved = extract_candidate(cleaned, candidates)
    if resolved is None:
        return _BLOCKED_SENTINEL if cleaned in blocked else None
    if resolved in blocked:
        return _BLOCKED_SENTINEL
    return resolved


def parse_model_reply(text: Any, candidates: Sequence[str], blocked: Any = ()) -> str | None:
    """Parse a model reply into one candidate token, or ``None``.

    Tries, in order: the first JSON object (``action``/``move``/``token``/
    ``choice``) after stripping code fences, an ``<action>...</action>`` tag,
    ``action:``-style lines, then a plain candidate search. Each fragment is
    resolved against ``candidates`` (coordinate tokens are normalised); a
    fragment resolving to a blocked token rejects the whole reply.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    pool = tuple(candidates) if candidates is not None else ()
    blocked_tokens = _blocked_tokens(blocked)
    cleaned = re.sub(r"```[A-Za-z0-9_-]*", "", text).strip()

    json_start = cleaned.find("{")
    if json_start >= 0:
        try:
            parsed, _ = json.JSONDecoder().raw_decode(cleaned[json_start:])
        except ValueError:
            parsed = None
        if isinstance(parsed, Mapping):
            for field_name in ("action", "move", "token", "choice"):
                if field_name not in parsed:
                    continue
                resolved = _resolve_reply_fragment(parsed.get(field_name), pool, blocked_tokens)
                if resolved is _BLOCKED_SENTINEL:
                    return None
                if isinstance(resolved, str):
                    return resolved

    tag_match = _ACTION_TAG_RE.search(cleaned)
    if tag_match is not None:
        resolved = _resolve_reply_fragment(tag_match.group(1), pool, blocked_tokens)
        if resolved is _BLOCKED_SENTINEL:
            return None
        if isinstance(resolved, str):
            return resolved

    for line_match in _ACTION_LINE_RE.finditer(cleaned):
        resolved = _resolve_reply_fragment(line_match.group(1), pool, blocked_tokens)
        if resolved is _BLOCKED_SENTINEL:
            return None
        if isinstance(resolved, str):
            return resolved

    fallback = extract_candidate(cleaned, pool)
    if fallback is None or fallback in blocked_tokens:
        return None
    return fallback


def frame_to_data_url(frame: np.ndarray) -> str:
    """Encode one frame as a ``data:image/png;base64,...`` URL."""
    encoded = base64.b64encode(encode_png(frame)).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def _retry_suffix(attempt: int) -> str:
    if attempt == 0:
        return ""
    return (
        f"\nAttempt {attempt + 1}: the previous reply was malformed, unknown, "
        "or forbidden; reply with exactly one valid token from the candidate "
        "list and nothing else."
    )


@dataclass(frozen=True)
class MultimodalMoveModel(OpenAICompatibleMoveModel):
    """OpenAI-compatible model that may attach the observation frame.

    ``propose_context`` is the planner hook: it reads the frame out of
    the plan context metadata, so screenshot capture stays the caller's
    choice. Without a frame (or with ``include_image=False``) the chat
    request is the plain text-only shape.
    """

    include_image: bool = True

    def __post_init__(self) -> None:
        super().__post_init__()
        if not isinstance(self.include_image, bool):
            raise ValueError(f"include_image must be a bool, got {self.include_image!r}")

    def propose(self, prompt: str, candidates: tuple[str, ...], attempt: int) -> str | None:
        content = self._chat(prompt + _retry_suffix(attempt))
        if not content.strip():
            raise MoveModelError("model returned empty content", reason="empty-length")
        token = parse_model_reply(content, candidates)
        if token is None:
            raise MoveModelError("model reply had no candidate token", reason="parse-fail")
        return token

    def describe_controls(self, prompt: str, frame: np.ndarray | None = None) -> str:
        """Free-form probe for onboarding (control family, playfield hints)."""
        image_data_url = frame_to_data_url(frame) if frame is not None else None
        return self._chat(prompt, image_data_url)

    def propose_context(self, context: PlanContext, attempt: int) -> str | None:
        image_data_url = None
        if self.include_image:
            frame = context.metadata.get("frame")
            if frame is not None:
                image_data_url = frame_to_data_url(frame)
        blocked = _blocked_tokens(
            context.metadata.get("blocked_actions", context.metadata.get("blocked"))
        )
        prompt_text = context.prompt
        if blocked and "Blocked (forbidden):" not in prompt_text:
            prompt_text += (
                f"\nBlocked (forbidden): {', '.join(sorted(blocked))}"
                "\nNever choose a blocked or forbidden action."
            )
        content = self._chat(prompt_text + _retry_suffix(attempt), image_data_url)
        if not content.strip():
            raise MoveModelError("model returned empty content", reason="empty-length")
        token = parse_model_reply(content, context.candidates, blocked=blocked)
        if token is None:
            raise MoveModelError("model reply had no candidate token", reason="parse-fail")
        return token

    def _chat(self, prompt: str, image_data_url: str | None = None) -> str:
        url = self.api_base.rstrip("/") + "/chat/completions"
        if image_data_url is not None:
            user_content: str | list[dict[str, Any]] = [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": image_data_url}},
            ]
        else:
            user_content = prompt
        body = {
            "model": self.model,
            "temperature": self.temperature,
            "messages": [
                {"role": "system", "content": _WEB_SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
        }
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        payload: Any = post_chat_completion(request, self.timeout_s)
        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise MoveModelError("model response has no choices[0].message.content") from exc
        return content or ""


def build_multimodal_model(
    api_base: str | None,
    model: str | None,
    api_key: str | None = None,
    timeout_s: float = 30.0,
    include_image: bool = True,
    temperature: float = 0.4,
) -> MultimodalMoveModel | None:
    """Construct the multimodal adapter only when base URL and model are set."""
    if not api_base and not model:
        return None
    if not api_base or not model:
        raise ValueError("api_base and model must be set together")
    return MultimodalMoveModel(
        api_base=api_base,
        model=model,
        api_key=api_key,
        timeout_s=timeout_s,
        include_image=include_image,
        temperature=temperature,
    )


def _positive_int(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError(f"must be a positive int, got {value!r}")
    return number


def _non_negative_int(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError(f"must be a non-negative int, got {value!r}")
    return number


def _viewport(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d+)\s*[x,]\s*(\d+)", value.strip(), re.IGNORECASE)
    if match is None:
        raise argparse.ArgumentTypeError(f"viewport must be WxH, got {value!r}")
    width, height = int(match.group(1)), int(match.group(2))
    if width <= 0 or height <= 0:
        raise argparse.ArgumentTypeError(f"viewport must be positive, got {value!r}")
    return (width, height)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Play an external web game with the Tier 1 slow planner."
    )
    parser.add_argument("--url", required=True, help="page to open")
    parser.add_argument(
        "--steps", type=_positive_int, default=20, help="maximum agent decisions before stopping"
    )
    parser.add_argument("--headed", action="store_true", help="show the browser window")
    parser.add_argument("--channel", default=None, help="browser channel, e.g. msedge or chrome")
    parser.add_argument("--executable-path", default=None, help="explicit browser executable")
    parser.add_argument(
        "--viewport",
        type=_viewport,
        default=(1280, 900),
        metavar="WxH",
        help="browser viewport as WxH or W,H (default 1280,900)",
    )
    parser.add_argument(
        "--settle-ms", type=_non_negative_int, default=0, help="wait after each action (ms)"
    )
    parser.add_argument("--focus-selector", default=None, help="selector to focus after reset")
    parser.add_argument(
        "--dismiss",
        action="append",
        default=None,
        metavar="SELECTOR",
        help="selector to dismiss after reset; repeatable",
    )
    parser.add_argument("--api-base", default=None, help="OpenAI-compatible base URL")
    parser.add_argument("--model", default=None, help="chat model name")
    parser.add_argument("--api-key", default=None, help="API key (or use an env var)")
    parser.add_argument(
        "--timeout", type=float, default=DEFAULT_TIMEOUT_S, help="model request timeout (s)"
    )
    parser.add_argument(
        "--image",
        action="store_true",
        help="capture screenshots for the multimodal model",
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=None,
        help="model sampling temperature (default: 0.4, or 0.0 when --seed is set)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="RNG seed for reproducible runs (default: OS entropy)",
    )
    parser.add_argument(
        "--max-retries",
        type=_non_negative_int,
        default=2,
        help="illegal model moves retried before the heuristic fallback",
    )
    return parser


def _page_excerpt(obs: Observation) -> str:
    dom = obs.dom_state
    text = dom.get("text") if isinstance(dom, Mapping) else None
    if not isinstance(text, str):
        return ""
    return " ".join(text.split())[:80]


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    api_base = resolve_api_base(args.api_base)
    model_name = resolve_model_name(args.model)
    api_key = resolve_api_key(args.api_key, api_base)
    temperature = args.temperature
    if temperature is None:
        temperature = 0.0 if args.seed is not None else 0.4

    try:
        multimodal_model = build_multimodal_model(
            api_base,
            model_name,
            api_key,
            args.timeout,
            include_image=args.image,
            temperature=temperature,
        )
    except ValueError as exc:
        print(f"model configuration error: {exc}", file=sys.stderr)
        return 2

    model: MultimodalMoveModel | HeuristicMoveModel = (
        multimodal_model
        if multimodal_model is not None
        else HeuristicMoveModel(rng=random.Random(args.seed) if args.seed is not None else None)
    )

    env = BrowserGameEnv(
        args.url,
        viewport=args.viewport,
        selector=None,
        capture_pixels=args.image,
        capture_dom=True,
        dom_extractor=DEFAULT_DOM_EXTRACTOR,
        headless=not args.headed,
        channel=args.channel,
        executable_path=args.executable_path,
        focus_selector=args.focus_selector,
        dismiss_selectors=tuple(args.dismiss or ()),
        settle_ms=args.settle_ms,
        reset_settle_ms=args.settle_ms,
    )
    memory = TurnMemory()

    def planner(observation: Observation) -> PlanContext:
        return web_context(observation, memory=memory)

    agent: SlowPlannerAgent[Observation, ClickSequence | KeyAction] = SlowPlannerAgent(
        planner=planner,
        encoder=web_encoder,
        model=model,
        fallback=web_fallback,
        max_retries=args.max_retries,
        seed=args.seed,
    )
    try:
        obs = env.reset()
        memory.reset(obs)
        for step in range(1, args.steps + 1):
            action = agent.act(obs)
            trace = agent.last_trace
            token = trace.token if trace is not None else "?"
            source = trace.source if trace is not None else "?"
            obs = env.step(action)
            record = memory.record(token, obs)
            print(
                f"{step:03d} {token} ({source}) changed={record.changed} "
                f"hud:{_hud_delta_text(record.hud_deltas)} {_page_excerpt(obs)}".rstrip()
            )
    except BrowserUnavailableError as exc:
        print(f"browser unavailable: {exc}", file=sys.stderr)
        return 2
    finally:
        env.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
