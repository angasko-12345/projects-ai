"""Game-agnostic adaptive explorer behind the shared Agent contract.

Probe budget is self-limiting (<=12 decisions by default), interleaved with
survival acts.  Probe disambiguation compares residual motion events against
NOOP baselines, so autonomous movers (e.g. a ball) are not mistaken for the
controlled avatar.  Real-time play tracks the controlled object and target /
hazard objects in a shift-aligned median background foreground, then servos
the controlled object toward a predicted intercept aim.
"""

from __future__ import annotations

import copy
import hashlib
import math
import random
import time
from collections import deque
from collections.abc import Callable, Mapping
from typing import Any

import numpy as np

from environment.browser_env import Action, KeyAction, MouseDelta

from .slow_planner import softmax_choice
from .web_game_agent import (
    candidate_tokens,
    dom_key,
    frame_changed,
    frame_digest,
    hud_deltas,
    hud_numbers,
    terminal_state,
    web_encoder,
)

TAP_MS = 80
HOLD_MS = 250
PROBE_MOUSE_PIXELS = 120

_RESIDUAL_THRESHOLD = 20
_CONTINUOUS_SHIFT_MIN_PX = 2
_CONTINUOUS_SHIFT_MIN_CONF = 0.3
_LOCALIZED_MAX_MOVED_FRACTION = 0.30
_LOCALIZED_MAX_BBOX_FRACTION = 0.35
_UCB_C = 1.0
_NOVELTY_BONUS = 10.0
_TOKEN_SOFTMAX_TEMPERATURE = 0.5
_ARM_STALL_JITTER = 0.35
_STATE_RING_SIZE = 14
_CYCLE_COOLDOWN_STEPS = 8
_CYCLE_PENALTY = 10.0

REALTIME_ARMS = (
    "intercept:tap",
    "intercept:hold",
    "evade:tap",
    "evade:hold",
    "jump:tap",
    "jump:hold",
    "hold:tap",
    "hold:hold",
)
_FAMILY_PRIORS = {"intercept": 0.6, "evade": 0.4, "jump": 0.5, "hold": 0.1}
_PRIOR_N0 = 2.0

_KEY_DIRECTIONS: dict[str, tuple[int, int]] = {
    "ArrowLeft": (-1, 0),
    "ArrowRight": (1, 0),
    "ArrowUp": (0, -1),
    "ArrowDown": (0, 1),
    "a": (-1, 0),
    "d": (1, 0),
    "w": (0, -1),
    "s": (0, 1),
    "Space": (0, -1),
}


def _to_gray_float(frame: Any) -> np.ndarray | None:
    if frame is None:
        return None
    array = np.asarray(frame)
    if array.ndim == 2:
        return np.asarray(array, dtype=np.float64)
    if array.ndim == 3:
        return np.asarray(array.mean(axis=2), dtype=np.float64)
    return None


def _to_gray_u8(frame: Any) -> np.ndarray | None:
    gray = _to_gray_float(frame)
    if gray is None:
        return None
    return np.clip(np.rint(gray), 0, 255).astype(np.uint8)


def _best_lag_1d(
    prev_1d: np.ndarray, cur_1d: np.ndarray, max_shift: int
) -> tuple[int, float, bool]:
    length = int(min(len(prev_1d), len(cur_1d)))
    if length < 4:
        return 0, 0.0, False
    prev = np.asarray(prev_1d[:length], dtype=np.float64)
    cur = np.asarray(cur_1d[:length], dtype=np.float64)
    if float(np.std(prev)) < 1e-12 or float(np.std(cur)) < 1e-12:
        return 0, 0.0, False
    limit = int(min(max_shift, length - 1))
    best_lag = 0
    best_corr = -2.0
    best_score = -math.inf
    for lag in range(-limit, limit + 1):
        if lag >= 0:
            left = prev[: length - lag]
            right = cur[lag:]
        else:
            left = prev[-lag:]
            right = cur[: length + lag]
        if len(left) < 4:
            continue
        left_centered = left - float(np.mean(left))
        right_centered = right - float(np.mean(right))
        denominator = float(np.linalg.norm(left_centered) * np.linalg.norm(right_centered))
        if denominator < 1e-12:
            corr = 0.0
        else:
            corr = float(np.dot(left_centered, right_centered) / denominator)
        # Penalise |lag| slightly: periodic textures (brick rows, stripes)
        # alias to large lags with near-equal correlation.
        score = corr - 0.002 * abs(lag)
        if score > best_score + 1e-12 or (
            abs(score - best_score) <= 1e-12 and abs(lag) < abs(best_lag)
        ):
            best_score = score
            best_corr = corr
            best_lag = lag
    return int(best_lag), float(max(-1.0, min(1.0, best_corr))), True


def estimate_shift(prev_gray: Any, cur_gray: Any, *, max_shift: int = 64) -> tuple[int, int, float]:
    if isinstance(max_shift, bool) or not isinstance(max_shift, int) or max_shift < 0:
        raise ValueError(f"max_shift must be a non-negative int, got {max_shift!r}")
    prev = _to_gray_float(prev_gray)
    cur = _to_gray_float(cur_gray)
    if prev is None or cur is None or prev.size == 0 or cur.size == 0:
        return 0, 0, 0.0
    height = int(min(prev.shape[0], cur.shape[0]))
    width = int(min(prev.shape[1], cur.shape[1]))
    if height < 1 or width < 1:
        return 0, 0, 0.0
    prev = prev[:height, :width]
    cur = cur[:height, :width]
    dx, dx_corr, dx_varies = _best_lag_1d(prev.mean(axis=0), cur.mean(axis=0), max_shift)
    dy, dy_corr, dy_varies = _best_lag_1d(prev.mean(axis=1), cur.mean(axis=1), max_shift)
    confidences = []
    if dx_varies:
        confidences.append(max(0.0, dx_corr))
    if dy_varies:
        confidences.append(max(0.0, dy_corr))
    confidence = float(sum(confidences) / len(confidences)) if confidences else 0.0
    return int(dx), int(dy), float(confidence)


def _parse_shift(shift: Any) -> tuple[int, int]:
    try:
        values = tuple(shift)
    except TypeError as exc:
        raise ValueError(f"shift must be a (dx, dy) pair, got {shift!r}") from exc
    if len(values) not in (2, 3):
        raise ValueError(f"shift must be a (dx, dy) pair, got {shift!r}")
    return int(values[0]), int(values[1])


def subtract_shift_signed(prev: Any, cur: Any, shift: Any) -> np.ndarray:
    """Signed residual ``cur - warp(prev, shift)`` as int16."""
    dx, dy = _parse_shift(shift)
    prev_array = np.asarray(prev)
    cur_array = np.asarray(cur)
    if prev_array.ndim == 0 or cur_array.ndim == 0:
        return np.zeros((0, 0), dtype=np.int16)
    if prev_array.ndim >= 2 and cur_array.ndim >= 2:
        height = int(min(prev_array.shape[0], cur_array.shape[0]))
        width = int(min(prev_array.shape[1], cur_array.shape[1]))
        prev_crop = prev_array[:height, :width]
        cur_crop = cur_array[:height, :width]
        warped = np.roll(prev_crop, shift=(dy, dx), axis=(0, 1))
    else:
        length = int(min(prev_array.size, cur_array.size))
        prev_crop = prev_array.reshape(-1)[:length]
        cur_crop = cur_array.reshape(-1)[:length]
        warped = np.roll(prev_crop, shift=dy if dx == 0 else dx, axis=0)
    return (cur_crop.astype(np.int32) - warped.astype(np.int32)).astype(np.int16)


def subtract_shift(prev: Any, cur: Any, shift: Any) -> np.ndarray:
    """Warp ``prev`` by ``shift`` with ``np.roll`` and return ``|cur - warped|`` uint8."""
    signed = subtract_shift_signed(prev, cur, shift)
    return np.clip(np.abs(signed.astype(np.int32)), 0, 255).astype(np.uint8)


def _label(
    mask: Any, signed: Any = None, pos_threshold: float = 20.0, neg_threshold: float = -20.0
) -> list[dict[str, Any]]:
    """Row-run union-find components: {bbox, area, centroid, velocity}.

    Velocity is centroid(pos) - centroid(neg) inside the component (0 when a
    sign is absent). Downsamples x2 when H*W > 60000.
    """
    arr = np.asarray(mask)
    if arr.ndim != 2 or arr.size == 0:
        return []
    height, width = int(arr.shape[0]), int(arr.shape[1])
    scale = 2 if height * width > 60000 else 1
    m = arr[::scale, ::scale] if scale > 1 else arr
    sgn = None
    if signed is not None:
        sa = np.asarray(signed)
        if sa.shape == arr.shape:
            sgn = sa[::scale, ::scale] if scale > 1 else sa
    parent: list[int] = []
    runs: list[tuple[int, int, int]] = []

    def find(a: int) -> int:
        root = a
        while parent[root] != root:
            root = parent[root]
        while parent[a] != root:
            nxt = parent[a]
            parent[a] = root
            a = nxt
        return root

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    prev_row: list[int] = []
    for y in range(int(m.shape[0])):
        idx = np.flatnonzero(m[y])
        cur_row: list[int] = []
        if idx.size:
            breaks = np.flatnonzero(np.diff(idx) > 1)
            starts = np.concatenate(([idx[0]], idx[breaks + 1]))
            ends = np.concatenate((idx[breaks], [idx[-1]]))
            for x0, x1 in zip(starts.tolist(), ends.tolist(), strict=True):
                ri = len(runs)
                runs.append((y, int(x0), int(x1)))
                parent.append(ri)
                cur_row.append(ri)
        pi = 0
        for ri in cur_row:
            _, cx0, cx1 = runs[ri]
            while pi < len(prev_row) and runs[prev_row[pi]][2] < cx0 - 1:
                pi += 1
            pj = pi
            while pj < len(prev_row) and runs[prev_row[pj]][1] <= cx1 + 1:
                union(ri, prev_row[pj])
                pj += 1
        prev_row = cur_row
    if not runs:
        return []
    agg: dict[int, list[float]] = {}
    for ri, (y, x0, x1) in enumerate(runs):
        root = find(ri)
        length = x1 - x0 + 1
        a = agg.get(root)
        if a is None:
            a = [
                float(x0),
                float(y),
                float(x1 + 1),
                float(y + 1),
                0.0,
                0.0,
                0.0,
                0.0,
                0.0,
                0.0,
                0.0,
                0.0,
                0.0,
            ]
            agg[root] = a
        a[0] = min(a[0], float(x0))
        a[1] = min(a[1], float(y))
        a[2] = max(a[2], float(x1 + 1))
        a[3] = max(a[3], float(y + 1))
        a[4] += length
        a[5] += (x0 + x1) * length / 2.0
        a[6] += y * length
        if sgn is not None:
            seg = sgn[y, x0 : x1 + 1]
            pos = np.flatnonzero(seg > pos_threshold)
            neg = np.flatnonzero(seg < neg_threshold)
            if pos.size:
                a[7] += float(x0 + int(pos.sum()))
                a[8] += y * int(pos.size)
                a[9] += int(pos.size)
            if neg.size:
                a[10] += float(x0 + int(neg.sum()))
                a[11] += y * int(neg.size)
                a[12] += int(neg.size)
    min_area = max(8.0, 5e-5 * height * width)
    off = 0.5 * (scale - 1)
    comps: list[dict[str, Any]] = []
    for a in agg.values():
        area_ds = a[4]
        area = area_ds * scale * scale
        if area < min_area:
            continue
        cx = (a[5] / area_ds) * scale + off
        cy = (a[6] / area_ds) * scale + off
        vx = vy = 0.0
        pos_c = neg_c = None
        if a[9] > 0:
            pos_c = ((a[7] / a[9]) * scale + off, (a[8] / a[9]) * scale + off)
        if a[12] > 0:
            neg_c = ((a[10] / a[12]) * scale + off, (a[11] / a[12]) * scale + off)
        if pos_c is not None and neg_c is not None:
            vx = pos_c[0] - neg_c[0]
            vy = pos_c[1] - neg_c[1]
        comps.append(
            {
                "bbox": (
                    int(a[0] * scale),
                    int(a[1] * scale),
                    min(width, int(a[2] * scale)),
                    min(height, int(a[3] * scale)),
                ),
                "area": int(round(area)),
                "centroid": (float(cx), float(cy)),
                "velocity": (float(vx), float(vy)),
                "pos_centroid": pos_c,
                "neg_centroid": neg_c,
                "has_pos": bool(a[9] > 0),
                "has_neg": bool(a[12] > 0),
            }
        )
    comps.sort(key=lambda c: -int(c["area"]))
    comps = comps[:4000]
    comps.sort(key=lambda c: (c["bbox"][1], c["bbox"][0]))
    return comps


def _pair_events(comps: list[dict[str, Any]], shape: tuple[int, int]) -> list[dict[str, Any]]:
    """Group residual components into motion events.

    Mixed pos/neg components keep their velocity. Pure pos and pure neg
    components (object strips / blobs) are paired greedily by centroid
    distance; the event velocity is pos-centroid minus neg-centroid.
    """
    height, width = int(shape[0]), int(shape[1])
    events: list[dict[str, Any]] = []
    pos_list: list[dict[str, Any]] = []
    neg_list: list[dict[str, Any]] = []
    for comp in comps:
        if comp.get("has_pos") and comp.get("has_neg"):
            events.append(
                {
                    "bbox": comp["bbox"],
                    "area": int(comp["area"]),
                    "centroid": comp["centroid"],
                    "velocity": comp["velocity"],
                    "pos_centroid": comp.get("pos_centroid"),
                    "neg_centroid": comp.get("neg_centroid"),
                    "pos_bbox": None,
                    "neg_bbox": None,
                    "paired": False,
                }
            )
        elif comp.get("has_pos"):
            pos_list.append(comp)
        elif comp.get("has_neg"):
            neg_list.append(comp)
        else:
            events.append(
                {
                    "bbox": comp["bbox"],
                    "area": int(comp["area"]),
                    "centroid": comp["centroid"],
                    "velocity": (0.0, 0.0),
                    "pos_centroid": None,
                    "neg_centroid": None,
                    "pos_bbox": None,
                    "neg_bbox": None,
                    "paired": False,
                }
            )
    gate = max(48.0, 0.30 * max(height, width))
    pairs: list[tuple[float, int, int]] = []
    for pi, p in enumerate(pos_list):
        for ni, n in enumerate(neg_list):
            d = math.hypot(p["centroid"][0] - n["centroid"][0], p["centroid"][1] - n["centroid"][1])
            if d <= gate:
                # Penalise area mismatch: a wide object's own pos/neg strips
                # are far apart, so cross-object pairs can win on raw
                # distance unless shape similarity is priced in.
                ratio = max(1, int(p["area"])) / max(1, min(int(p["area"]), int(n["area"])))
                cost = d * (1.0 + 2.0 * abs(math.log(max(1.0, ratio))))
                pairs.append((cost, pi, ni))
    pairs.sort()
    used_p: set[int] = set()
    used_n: set[int] = set()
    for _d, pi, ni in pairs:
        if pi in used_p or ni in used_n:
            continue
        used_p.add(pi)
        used_n.add(ni)
        p, n = pos_list[pi], neg_list[ni]
        bbox = (
            min(p["bbox"][0], n["bbox"][0]),
            min(p["bbox"][1], n["bbox"][1]),
            max(p["bbox"][2], n["bbox"][2]),
            max(p["bbox"][3], n["bbox"][3]),
        )
        area = int(p["area"]) + int(n["area"])
        cx = (p["centroid"][0] * p["area"] + n["centroid"][0] * n["area"]) / max(1, area)
        cy = (p["centroid"][1] * p["area"] + n["centroid"][1] * n["area"]) / max(1, area)
        events.append(
            {
                "bbox": bbox,
                "area": area,
                "centroid": (float(cx), float(cy)),
                "velocity": (
                    float(p["centroid"][0] - n["centroid"][0]),
                    float(p["centroid"][1] - n["centroid"][1]),
                ),
                "pos_centroid": p["centroid"],
                "neg_centroid": n["centroid"],
                "pos_bbox": p["bbox"],
                "neg_bbox": n["bbox"],
                "paired": True,
            }
        )
    for pi, p in enumerate(pos_list):
        if pi not in used_p:
            events.append(
                {
                    "bbox": p["bbox"],
                    "area": int(p["area"]),
                    "centroid": p["centroid"],
                    "velocity": (0.0, 0.0),
                    "pos_centroid": p["centroid"],
                    "neg_centroid": None,
                    "pos_bbox": p["bbox"],
                    "neg_bbox": None,
                    "paired": False,
                }
            )
    for ni, n in enumerate(neg_list):
        if ni not in used_n:
            events.append(
                {
                    "bbox": n["bbox"],
                    "area": int(n["area"]),
                    "centroid": n["centroid"],
                    "velocity": (0.0, 0.0),
                    "pos_centroid": None,
                    "neg_centroid": n["centroid"],
                    "pos_bbox": None,
                    "neg_bbox": n["bbox"],
                    "paired": False,
                }
            )
    return events


def _fold(x: float, lo: float, hi: float) -> float:
    if hi <= lo:
        return float(lo)
    span = hi - lo
    y = (x - lo) % (2.0 * span)
    if y > span:
        y = 2.0 * span - y
    return float(lo + y)


def _bbox_intersect(a: Any, b: Any) -> bool:
    return (
        a is not None
        and b is not None
        and a[0] < b[2]
        and b[0] < a[2]
        and a[1] < b[3]
        and b[1] < a[3]
    )


def _dilate_bbox(bbox: Any, pad: float, shape: Any = None) -> tuple[int, int, int, int] | None:
    if bbox is None:
        return None
    x0 = int(max(0, math.floor(bbox[0] - pad)))
    y0 = int(max(0, math.floor(bbox[1] - pad)))
    x1 = int(math.ceil(bbox[2] + pad))
    y1 = int(math.ceil(bbox[3] + pad))
    if shape is not None:
        x1 = min(x1, int(shape[1]))
        y1 = min(y1, int(shape[0]))
    return (x0, y0, x1, y1)


def _dilate_bbox_xy(
    bbox: Any, padx: float, pady: float, shape: Any = None
) -> tuple[int, int, int, int] | None:
    if bbox is None:
        return None
    x0 = int(max(0, math.floor(bbox[0] - padx)))
    y0 = int(max(0, math.floor(bbox[1] - pady)))
    x1 = int(math.ceil(bbox[2] + padx))
    y1 = int(math.ceil(bbox[3] + pady))
    if shape is not None:
        x1 = min(x1, int(shape[1]))
        y1 = min(y1, int(shape[0]))
    return (x0, y0, x1, y1)


def _key_label(key: str, hold_ms: int) -> tuple[str, str]:
    return f"key:{key}@{hold_ms}", f"key:{key}"


def _mouse_label(dx: int, dy: int, hold_ms: int) -> tuple[str, str]:
    return f"mouse:{dx},{dy}@{hold_ms}", f"mouse:{dx},{dy}"


def _probe_schedule() -> tuple[tuple[str, str, Action], ...]:
    entries: list[tuple[str, str, Action]] = []
    base_keys = ("ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Space", "a", "d")
    for key in base_keys:
        label, base = _key_label(key, TAP_MS)
        entries.append((label, base, KeyAction(keys=(key,), hold_ms=TAP_MS)))
    for dx, dy in ((PROBE_MOUSE_PIXELS, 0), (0, PROBE_MOUSE_PIXELS), (-PROBE_MOUSE_PIXELS, 0)):
        label, base = _mouse_label(dx, dy, TAP_MS)
        entries.append((label, base, MouseDelta(dx=dx, dy=dy, hold_ms=TAP_MS)))
    for key in base_keys:
        label, base = _key_label(key, HOLD_MS)
        entries.append((label, base, KeyAction(keys=(key,), hold_ms=HOLD_MS)))
    for dx, dy in ((PROBE_MOUSE_PIXELS, 0), (0, PROBE_MOUSE_PIXELS), (-PROBE_MOUSE_PIXELS, 0)):
        label, base = _mouse_label(dx, dy, HOLD_MS)
        entries.append((label, base, MouseDelta(dx=dx, dy=dy, hold_ms=HOLD_MS)))
    for key in ("w", "s"):
        label, base = _key_label(key, TAP_MS)
        entries.append((label, base, KeyAction(keys=(key,), hold_ms=TAP_MS)))
    for hold_ms in (TAP_MS, HOLD_MS):
        label, base = _mouse_label(0, -PROBE_MOUSE_PIXELS, hold_ms)
        entries.append((label, base, MouseDelta(dx=0, dy=-PROBE_MOUSE_PIXELS, hold_ms=hold_ms)))
    return tuple(entries)


def _candidate_pool() -> dict[str, Action]:
    pool: dict[str, Action] = {}
    for key in (
        "ArrowLeft",
        "ArrowRight",
        "ArrowUp",
        "ArrowDown",
        "Space",
        "a",
        "d",
        "w",
        "s",
        "Enter",
        "r",
        "R",
    ):
        _, base = _key_label(key, TAP_MS)
        pool[base] = KeyAction(keys=(key,), hold_ms=TAP_MS)
    for dx, dy in (
        (PROBE_MOUSE_PIXELS, 0),
        (-PROBE_MOUSE_PIXELS, 0),
        (0, -PROBE_MOUSE_PIXELS),
        (0, PROBE_MOUSE_PIXELS),
    ):
        _, base = _mouse_label(dx, dy, TAP_MS)
        pool[base] = MouseDelta(dx=dx, dy=dy, hold_ms=TAP_MS)
    return pool


def _ordered_candidate_bases(vertical_first: bool) -> list[str]:
    horizontal = [
        "key:ArrowLeft",
        "key:ArrowRight",
        "key:a",
        "key:d",
        "mouse:120,0",
        "mouse:-120,0",
    ]
    vertical = ["key:Space", "key:ArrowUp", "key:w", "mouse:0,-120"]
    extra = ["key:ArrowDown", "key:s", "mouse:0,120"]
    if vertical_first:
        return vertical + horizontal + extra
    return horizontal + vertical + extra


def _action_direction(action: Action, shift_dx: int = 0, shift_dy: int = 0) -> tuple[int, int]:
    if isinstance(action, KeyAction) and len(action.keys) == 1:
        return _KEY_DIRECTIONS.get(action.keys[0], (0, 0))
    if isinstance(action, MouseDelta):
        if action.dx != 0 or action.dy != 0:
            return (int(np.sign(action.dx)), int(np.sign(action.dy)))
        return (int(np.sign(shift_dx)), int(np.sign(shift_dy)))
    return (0, 0)


def _dominant_axis(vel: tuple[float, float]) -> tuple[str, int]:
    if abs(vel[0]) >= abs(vel[1]):
        return "x", (1 if vel[0] > 0 else -1 if vel[0] < 0 else 0)
    return "y", (1 if vel[1] > 0 else -1 if vel[1] < 0 else 0)


class AdaptiveExplorerAgent:
    """Probe-then-decide agent satisfying the ``agent.base.Agent`` contract."""

    def __init__(
        self,
        *,
        seed: int | None = None,
        probe_seconds: float = 3.0,
        probe_steps: int = 24,
        ocr: Callable[..., Any] | None = None,
        abort: Any = None,
        allow_vlm: bool = False,
        escalation: Callable[..., Any] | None = None,
        stall_steps: int = 8,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int)):
            raise ValueError(f"seed must be an int or None, got {seed!r}")
        if isinstance(probe_seconds, bool) or not isinstance(probe_seconds, (int, float)):
            raise ValueError(f"probe_seconds must be a number, got {probe_seconds!r}")
        if not math.isfinite(float(probe_seconds)) or float(probe_seconds) < 0:
            raise ValueError(f"probe_seconds must be finite and >= 0, got {probe_seconds!r}")
        if isinstance(probe_steps, bool) or not isinstance(probe_steps, int) or probe_steps < 0:
            raise ValueError(f"probe_steps must be a non-negative int, got {probe_steps!r}")
        if isinstance(stall_steps, bool) or not isinstance(stall_steps, int) or stall_steps < 1:
            raise ValueError(f"stall_steps must be a positive int, got {stall_steps!r}")
        if ocr is not None and not callable(ocr):
            raise ValueError("ocr must be callable or None")
        if escalation is not None and not callable(escalation):
            raise ValueError("escalation must be callable or None")
        if clock is not None and not callable(clock):
            raise ValueError("clock must be callable or None")
        if (
            abort is not None
            and not callable(abort)
            and not callable(getattr(abort, "check", None))
        ):
            raise ValueError("abort must be callable, expose check(), or be None")
        self.seed = seed
        self.probe_seconds = float(probe_seconds)
        self.probe_steps = probe_steps
        self.ocr = ocr
        self.abort = abort
        self.allow_vlm = bool(allow_vlm)
        self.escalation = escalation
        self.stall_steps = stall_steps
        self.clock = clock if clock is not None else time.monotonic
        self._probe_schedule = _probe_schedule()
        self._candidate_actions = _candidate_pool()
        self._ocr_expects_obs: bool | None = None
        self._snapshots: dict[Any, dict[str, Any]] = {}
        self.reset()

    # -- contract ------------------------------------------------------------

    def reset(self) -> None:
        self._rng = random.Random(self.seed)
        self._arm_order = list(REALTIME_ARMS)
        self._rng.shuffle(self._arm_order)
        self._phase = "probe"
        self._probe_cursor = 0
        self._probe_scored = 0
        self._probe_started_at: float | None = None
        self._probe_evidence: list[dict[str, Any]] = []
        self._classifications: dict[str, str] = {}
        self._avatar_movers: list[str] = []
        self._avatar_direction: tuple[int, int] | None = None
        self._forward_sign = 1
        self._yaw_polarity = 1
        self._pitch_polarity = 1
        self._continuous_shift_steps = 0
        self._discrete_change_steps = 0
        self._hud_seen = False
        self._dom_seen = False
        self._shift_dx_total = 0
        self._shift_steps = 0
        self._arm_counts: dict[str, int] = {arm: 0 for arm in REALTIME_ARMS}
        self._arm_reward_sums: dict[str, float] = {arm: 0.0 for arm in REALTIME_ARMS}
        self._token_counts: dict[str, int] = {}
        self._token_reward_sums: dict[str, float] = {}
        self._state_visits: dict[str, int] = {}
        self._state_action_counts: dict[tuple[str, str], int] = {}
        self._recent_states: deque[str] = deque(maxlen=_STATE_RING_SIZE)
        self._state_action_penalties: dict[tuple[str, str], int] = {}
        self._stall_counter = 0
        self._escalation_calls = 0
        self._act_count = 0
        self._prev_info: dict[str, Any] | None = None
        self._pending: dict[str, Any] | None = None
        self._last_transition: dict[str, Any] | None = None
        self._last_mask: np.ndarray | None = None
        self._last_hazard: dict[str, Any] | None = None
        self._last_info: dict[str, Any] | None = None
        # probe budget / scheduling
        self._probe_decisions_max = min(int(self.probe_steps), 12)
        self._probe_acts = 0
        self._probe_slots = 0
        self._probe_seconds_eff = float(self.probe_seconds)
        self._clock_deltas: list[float] = []
        self._last_clock_t: float | None = None
        self._probe_new_queue: list[dict[str, Any]] | None = None
        self._probe_new_idx = 0
        self._repeat_schedule: list[dict[str, Any]] = []
        self._repeat_records: dict[str, list[dict[str, Any]]] = {}
        self._base_order: list[str] = []
        self._key_table: dict[str, dict[str, Any]] = {}
        self._provisional_movers: list[str] = []
        self._first_control_confirmed = False
        self._awaiting_off: list[dict[str, Any]] = []
        self._noop_baseline_count = 0
        self._baseline_events: list[dict[str, Any]] = []
        self._baseline_low_events: list[dict[str, Any]] = []
        self._baseline_masks: list[np.ndarray] = []
        self._frozen_streak = 0
        self._frozen_finished = False
        self._reprobe_used = False
        self._in_reprobe = False
        self._confirm_mode = False
        self._probe_exit_act: int | None = None
        # tracking
        self._shift_history: list[tuple[int, int, float]] = []
        self._inferred_scroll_dx = 0.0
        self._scroll_evidence = False
        self._median_dx = 0.0
        self._median_dy = 0.0
        self._sustained_shift = False
        self._bg_ring: deque = deque(maxlen=16)
        self._bg_aligned: np.ndarray | None = None
        self._cum_dx = 0
        self._cum_dy = 0
        self._bg_shape: tuple[int, int] | None = None
        self._last_fg_comps: list[dict[str, Any]] = []
        self._ctrl: dict[str, Any] | None = None
        self._ctrl_initialized = False
        self._last_ctrl_pos: tuple[float, float] | None = None
        self._tracks: list[dict[str, Any]] = []
        self._next_track_id = 1
        self._target: dict[str, Any] | None = None
        self._hazard_track: dict[str, Any] | None = None
        self._hazard_eta: float | None = None
        self._last_aim: float | None = None
        self._error_norm = 0.0
        self._prev_error_norm = 0.0
        self._ctrl_home_y: float | None = None
        self._home_stable = 0
        self._jump_start_act: int | None = None
        self._jump_airtime = 3.0
        self._was_airborne = False
        self._jump_latch_track: int | None = None
        self._last_unconfirmed_jump_act: int | None = None
        self._ctrl_base: str | None = None
        self._ctrl_vel_history: deque = deque(maxlen=3)
        # lives / terminal
        self._initial_hud: dict[str, float] | None = None
        self._hud_max: dict[str, float] = {}
        self._terminal_acts = 0
        self._was_terminal = False
        self._snapshot_taken = False
        self._restart_idx = 0
        self._snapshots = {}
        self._pending_confirm_probe = False
        self._restore_failures = 0
        self._restore_check_armed = False

    def act(self, obs: Any) -> Action:
        if self.abort is not None:
            check = getattr(self.abort, "check", None)
            if callable(check):
                check()
            elif callable(self.abort):
                self.abort()
        self._act_count += 1
        info = self._obs_info(obs)
        self._last_info = info
        hud_reset = self._hud_reset_flag(info)
        self._note_hud(info)
        now: float | None = None
        if self._phase == "probe":
            self._probe_acts += 1
            now = float(self.clock())
            if self._last_clock_t is not None:
                self._clock_deltas.append(max(0.0, now - self._last_clock_t))
                self._clock_deltas = self._clock_deltas[-5:]
            self._last_clock_t = now
            if self._probe_started_at is None:
                self._probe_started_at = now
            self._update_probe_seconds_eff()
        transition = None
        if self._prev_info is not None:
            transition = self._analyze_transition(self._prev_info, info)
            self._last_transition = transition
            self._update_stall(transition)
            self._update_frozen(transition)
            self._score_pending(transition)
        # restore-failure confirm probe entry
        if self._pending_confirm_probe:
            self._pending_confirm_probe = False
            self._enter_confirm_probe()
        finished = False
        if self._phase == "probe":
            finished = self._maybe_finish_probe(info, now, transition, hud_reset)
        # abbreviated re-probe after a frozen finish unfreezes with no mover
        if (
            not finished
            and self._phase != "probe"
            and self._frozen_finished
            and transition is not None
            and float(transition.get("moved_fraction", 0.0)) >= 0.0005
            and not self._reprobe_used
            and info["terminal"] is None
        ):
            self._reprobe_used = True
            self._frozen_finished = False
            self._enter_reprobe()
            finished = False
        # terminal screen handling (never a probe action on a terminal screen)
        if info["terminal"] is not None:
            if not self._snapshot_taken:
                self._snapshot_learned(info)
                self._snapshot_taken = True
            self._terminal_acts += 1
            self._was_terminal = True
            if self._phase == "probe":
                self._decide_mode()
            action = self._terminal_action()
            self._pending = {"kind": "terminal", "action": action}
            self._prev_info = info
            return action
        if self._was_terminal or (hud_reset and self._snapshots):
            self._handle_new_life(info)
            self._was_terminal = False
            self._snapshot_taken = False
            self._terminal_acts = 0
        else:
            self._terminal_acts = 0
            if info["terminal"] is None:
                self._was_terminal = False
        if (
            self._stall_counter >= self.stall_steps
            and self.allow_vlm
            and self.escalation is not None
        ):
            self._stall_counter = 0
            self._escalation_calls += 1
            self._pending = {"kind": "escalation", "action": None}
            self._prev_info = info
            return self.escalation(obs)
        if self._phase == "probe":
            return self._next_probe_action(info)
        if self._phase == "real_time":
            return self._realtime_action(info)
        return self._turnbased_action(info)

    # -- observation handling --------------------------------------------------

    def _ocr_regions(self, obs: Any, frame: Any) -> list[dict[str, Any]]:
        if self.ocr is None or frame is None:
            return []
        regions: Any = None
        try:
            if self._ocr_expects_obs:
                regions = self.ocr(obs)
            else:
                regions = self.ocr(frame)
                self._ocr_expects_obs = False
        except Exception:
            if self._ocr_expects_obs:
                return []
            try:
                regions = self.ocr(obs)
                self._ocr_expects_obs = True
            except Exception:
                return []
        if regions is None:
            return []
        if hasattr(regions, "text"):
            regions = [regions]
        extracted: list[dict[str, Any]] = []
        try:
            iterator = iter(regions)
        except TypeError:
            return []
        for region in iterator:
            text = getattr(region, "text", "")
            text = text.strip() if isinstance(text, str) else str(text or "").strip()
            if not text:
                continue
            confidence = getattr(region, "confidence", None)
            conf_value = float(confidence) if isinstance(confidence, (int, float)) else None
            center_value: list[float] | None = None
            center = getattr(region, "center", None)
            if callable(center):
                try:
                    point = center()
                    center_value = [float(point[0]), float(point[1])]
                except Exception:
                    center_value = None
            extracted.append({"text": text[:120], "confidence": conf_value, "center": center_value})
            if len(extracted) >= 20:
                break
        return extracted

    def _obs_info(self, obs: Any) -> dict[str, Any]:
        if isinstance(obs, Mapping):
            dom_state: Any = obs
            frame = obs.get("frame")
        else:
            dom_state = getattr(obs, "dom_state", None)
            frame = getattr(obs, "frame", None)
        dom_mapping: Mapping[str, Any] | None = (
            dom_state if isinstance(dom_state, Mapping) else None
        )
        digest = frame_digest(frame) if frame is not None else None
        hud = hud_numbers(dom_mapping)
        ocr_regions = self._ocr_regions(obs, frame)
        ocr_texts = tuple(entry["text"] for entry in ocr_regions)
        if ocr_texts:
            ocr_hud = hud_numbers({"text": " ".join(ocr_texts)})
            for key, value in ocr_hud.items():
                hud.setdefault(key, value)
        state_dom_key = dom_key(dom_mapping)
        if digest is not None:
            digest_part = hashlib.sha256(
                np.asarray(digest, dtype=np.float32).tobytes()
            ).hexdigest()[:16]
        else:
            digest_part = ""
        hud_part = ",".join(f"{key}={hud[key]:g}" for key in sorted(hud))
        raw_key = "|".join([state_dom_key or "", digest_part, hud_part, "|".join(ocr_texts)])
        state_key = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:24]
        gray_u8 = _to_gray_u8(frame) if frame is not None else None
        gray_work = gray_u8
        work_scale = 1
        if gray_u8 is not None:
            hh, ww = int(gray_u8.shape[0]), int(gray_u8.shape[1])
            work_scale = 1
            while (hh // work_scale) * (ww // work_scale) > 60000 and work_scale < 4:
                work_scale *= 2
            if work_scale > 1:
                gray_work = gray_u8[::work_scale, ::work_scale]
        return {
            "dom_state": dom_mapping,
            "frame": frame,
            "gray_u8": gray_u8,
            "gray_work": gray_work,
            "work_scale": int(work_scale),
            "digest": digest,
            "dom_key": state_dom_key,
            "hud": dict(hud),
            "terminal": terminal_state(dom_mapping),
            "ocr_regions": ocr_regions,
            "ocr_texts": ocr_texts,
            "state_key": state_key,
        }

    def _note_hud(self, info: dict[str, Any]) -> None:
        hud = info.get("hud") or {}
        if hud and self._initial_hud is None:
            self._initial_hud = dict(hud)
        for key, value in hud.items():
            if float(value) > self._hud_max.get(key, float(value)):
                self._hud_max[key] = float(value)
            elif key not in self._hud_max:
                self._hud_max[key] = float(value)

    def _hud_reset_flag(self, info: dict[str, Any]) -> bool:
        hud = info.get("hud") or {}
        if not hud or self._initial_hud is None:
            return False
        for key, value in hud.items():
            if key in self._initial_hud:
                initial = float(self._initial_hud[key])
                seen_max = float(self._hud_max.get(key, initial))
                if float(value) == initial and seen_max > initial and float(value) < seen_max:
                    return True
        return False

    def _fingerprint(self, info: dict[str, Any]) -> Any:
        gray = info.get("gray_u8")
        shape = tuple(int(x) for x in gray.shape) if gray is not None else ()
        return (shape, tuple(sorted((info.get("hud") or {}).keys())))

    def _analyze_transition(
        self, prev_info: dict[str, Any], cur_info: dict[str, Any]
    ) -> dict[str, Any]:
        prev_gray = prev_info.get("gray_work", prev_info.get("gray_u8"))
        cur_gray = cur_info.get("gray_work", cur_info.get("gray_u8"))
        dx = dy = 0
        confidence = 0.0
        moved_fraction = 0.0
        localized = False
        mask: np.ndarray | None = None
        signed: np.ndarray | None = None
        comps: list[dict[str, Any]] = []
        events: list[dict[str, Any]] = []
        transition_low: list[dict[str, Any]] = []
        bbox_fraction = 0.0
        has_frame = prev_gray is not None and cur_gray is not None
        shape = (0, 0)
        if has_frame:
            shape = (int(cur_gray.shape[0]), int(cur_gray.shape[1]))
            dx, dy, confidence = estimate_shift(prev_gray, cur_gray)
            signed = subtract_shift_signed(prev_gray, cur_gray, (dx, dy))
            mask = np.abs(signed.astype(np.int32)) > _RESIDUAL_THRESHOLD
            if signed.size and mask.size:
                comps = _label(mask, signed)
                events = _pair_events(comps, shape)
            # Low-threshold events on NOOP baselines reveal faint scrolling
            # textures that stay below the main residual threshold.
            pending_now = self._pending or {}
            if pending_now.get("kind") == "baseline" and signed is not None and signed.size:
                low_mask = np.abs(signed.astype(np.int32)) > 4
                if low_mask.any():
                    low_comps = _label(low_mask, signed, pos_threshold=4.0, neg_threshold=-4.0)
                    transition_low = _pair_events(low_comps, shape) if low_comps else []
                else:
                    transition_low = []
            else:
                transition_low = []
            if mask is not None and mask.size:
                moved_fraction = float(np.mean(mask))
                rows = np.flatnonzero(mask.any(axis=1))
                cols = np.flatnonzero(mask.any(axis=0))
                if len(rows) and len(cols):
                    bbox_fraction = float(
                        (len(rows) * len(cols)) / float(mask.shape[0] * mask.shape[1])
                    )
            localized = bool(
                0.0005 < moved_fraction <= _LOCALIZED_MAX_MOVED_FRACTION
                and bbox_fraction <= _LOCALIZED_MAX_BBOX_FRACTION
            )
        changed_frame = frame_changed(prev_info["digest"], cur_info["digest"])
        dom_changed = bool(
            (prev_info["dom_state"] is not None or cur_info["dom_state"] is not None)
            and prev_info["dom_key"] != cur_info["dom_key"]
        )
        deltas = hud_deltas(prev_info["hud"], cur_info["hud"])
        hud_delta_sum = float(sum(float(value) for value in deltas.values()))
        changed = bool(
            changed_frame is True or dom_changed or hud_delta_sum != 0.0 or moved_fraction >= 0.0005
        )
        transition = {
            "dx": int(dx),
            "dy": int(dy),
            "confidence": float(confidence),
            "moved_fraction": float(moved_fraction),
            "localized_motion": bool(localized),
            "bbox_fraction": float(bbox_fraction),
            "changed_frame": changed_frame,
            "changed": bool(changed),
            "dom_changed": bool(dom_changed),
            "hud_deltas": {str(key): float(value) for key, value in deltas.items()},
            "hud_delta": float(hud_delta_sum),
            "has_frame": bool(has_frame),
            "terminal": cur_info["terminal"],
            "events": events,
            "low_events": transition_low,
            "components": comps,
            "mask": mask,
            "shape": shape,
        }
        self._last_mask = mask
        self._shift_history.append((int(dx), int(dy), float(confidence)))
        self._shift_history = self._shift_history[-20:]
        self._update_forward_sign()
        self._update_tracking(cur_info, transition)
        if self._hazard_track is None and self._target is None:
            self._last_transition = transition
            self._last_hazard = self._forward_info(mask, dx, dy)
        return transition

    def _update_forward_sign(self) -> None:
        hist = self._shift_history[-20:]
        if len(hist) < 2:
            self._sustained_shift = False
            return
        dxs = [float(h[0]) for h in hist]
        strong = [1.0 if (abs(h[0]) >= 2 and h[2] >= 0.3) else 0.0 for h in hist]
        self._median_dx = float(np.median(np.asarray(dxs, dtype=float)))
        self._median_dy = float(np.median(np.asarray([float(h[1]) for h in hist], dtype=float)))
        if sum(strong) / len(strong) >= 0.6 and self._median_dx != 0.0:
            self._sustained_shift = True
            self._forward_sign = -1 if self._median_dx > 0 else 1
        else:
            self._sustained_shift = False
            self._forward_sign = 1
        if not self._sustained_shift and (
            float(self._inferred_scroll_dx) != 0.0 or self._scroll_evidence
        ):
            self._sustained_shift = True
            if float(self._inferred_scroll_dx) != 0.0:
                self._median_dx = float(self._inferred_scroll_dx)
                self._forward_sign = -1 if self._median_dx > 0 else 1

    def _compute_inferred_scroll(self) -> None:
        # Faint scrolling textures can be invisible to global shift
        # estimation (static objects dominate the profile) while still
        # producing many consistent residual events / moving tracks.
        try:
            _h, width = self._frame_shape_work()
        except Exception:
            width = 0

        def majority_median(pairs: list[tuple[float, float]]) -> float:
            if not pairs:
                return 0.0
            pos = [v for v, _x in pairs if v > 0]
            neg = [v for v, _x in pairs if v < 0]
            if len(pos) >= len(neg):
                chosen, frac = pos, len(pos) / len(pairs)
            else:
                chosen, frac = neg, len(neg) / len(pairs)
            if frac < 0.75 or not chosen:
                return 0.0
            return float(np.median(np.asarray(chosen, dtype=float)))

        baseline_pairs: list[tuple[float, float]] = []
        for ev in self._baseline_events:
            vel = ev.get("velocity", (0.0, 0.0))
            vx, vy = float(vel[0]), float(vel[1])
            if abs(vx) >= 2.0 and abs(vx) >= 0.8 * abs(vy):
                cent = ev.get("centroid", (0.0, 0.0))
                baseline_pairs.append((vx, float(cent[0])))
        if len(baseline_pairs) >= 4 and width > 0:
            xs = [x for _v, x in baseline_pairs]
            if max(xs) - min(xs) >= 0.5 * width:
                # Many spread-out horizontal residual events in NOOP
                # transitions are scroll evidence even when periodic
                # pairing makes individual event signs inconsistent.
                self._scroll_evidence = True
                med = majority_median(baseline_pairs)
                if med != 0.0:
                    self._inferred_scroll_dx = med
                return
        low_pairs: list[tuple[float, float]] = []
        for ev in self._baseline_low_events:
            vel = ev.get("velocity", (0.0, 0.0))
            vx, vy = float(vel[0]), float(vel[1])
            if abs(vx) >= 2.0 and abs(vx) >= 0.8 * abs(vy):
                cent = ev.get("centroid", (0.0, 0.0))
                low_pairs.append((vx, float(cent[0])))
        if len(low_pairs) >= 4 and width > 0:
            xs = [x for _v, x in low_pairs]
            if max(xs) - min(xs) >= 0.5 * width:
                # Faint periodic texture: evidence only (sign is refined
                # later from mature tracks).
                self._scroll_evidence = True
                return
        track_pairs: list[tuple[float, float]] = []
        for track in self._tracks:
            if int(track.get("hits", 0)) < 4:
                continue
            vx, vy = float(track.get("vx", 0.0)), float(track.get("vy", 0.0))
            if abs(vx) >= 2.0 and abs(vx) >= 0.8 * abs(vy):
                track_pairs.append((vx, float(track.get("x", 0.0))))
        if len(track_pairs) >= 2:
            med = majority_median(track_pairs)
            if med != 0.0:
                self._scroll_evidence = True
                self._inferred_scroll_dx = med
                return
        if not baseline_pairs and len(track_pairs) < 2:
            # keep any previously inferred value only while evidence lasts;
            # reset when no scroll evidence has ever accumulated
            if not self._baseline_events and not self._tracks:
                self._inferred_scroll_dx = 0.0

    def _forward_info(self, mask: np.ndarray | None, dx: int, dy: int) -> dict[str, Any] | None:
        if mask is None or mask.size == 0:
            return None
        height, width = int(mask.shape[0]), int(mask.shape[1])
        if self._forward_sign >= 0:
            x0 = (2 * width) // 3
            band = mask[:, x0:]
            if not band.any():
                return None
            cols = np.flatnonzero(band.any(axis=0))
            nearest_col = x0 + int(cols[0])
            distance = float(max(0, nearest_col - width // 2))
            band_rows, band_cols = np.nonzero(band)
            centroid_x = float((np.mean(band_cols) + x0) / max(1, width))
            band_start = x0 / max(1, width)
            band_end = 1.0
        else:
            x1 = max(1, width // 3)
            band = mask[:, :x1]
            if not band.any():
                return None
            cols = np.flatnonzero(band.any(axis=0))
            nearest_col = int(cols[-1])
            distance = float(max(0, width // 2 - nearest_col))
            band_rows, band_cols = np.nonzero(band)
            centroid_x = float(np.mean(band_cols) / max(1, width))
            band_start = 0.0
            band_end = 1.0 if width == x1 else x1 / max(1, width)
        approach = float(abs(int(dx)))
        eta = float(distance / approach) if approach > 0 else None
        return {
            "distance_px": float(distance),
            "approach_px_per_step": float(approach),
            "eta_steps": eta,
            "centroid_x": float(centroid_x),
            "centroid_y": float(np.mean(band_rows) / max(1, height)),
            "forward_band": [float(band_start), float(band_end)],
            "global_dx": int(dx),
            "global_dy": int(dy),
        }

    def _update_stall(self, transition: dict[str, Any]) -> None:
        novelty = bool(
            transition["hud_delta"] != 0.0
            or transition["moved_fraction"] >= 0.001
            or transition["dom_changed"]
        )
        self._stall_counter = 0 if novelty else self._stall_counter + 1

    def _update_frozen(self, transition: dict[str, Any]) -> None:
        frozen = bool(
            float(transition.get("moved_fraction", 1.0)) < 5e-4
            and float(transition.get("hud_delta", 0.0)) == 0.0
            and not transition.get("dom_changed")
            and transition.get("has_frame")
        )
        self._frozen_streak = self._frozen_streak + 1 if frozen else 0

    def _transition_reward(
        self, prev_info: dict[str, Any], cur_info: dict[str, Any], transition: dict[str, Any]
    ) -> float:
        terminal_penalty = -1.0 if cur_info["terminal"] is not None else 0.0
        if prev_info["hud"] or cur_info["hud"]:
            return float(transition["hud_delta"] + terminal_penalty)
        return -1.0 if cur_info["terminal"] is not None else 1.0

    # -- tracking --------------------------------------------------------------

    def _ctrl_axis(self) -> str | None:
        if self._ctrl is not None and self._ctrl.get("axis") in ("x", "y"):
            return str(self._ctrl["axis"])
        for entry in self._key_table.values():
            if entry.get("axis") == "x" and not entry.get("provisional"):
                return "x"
        for entry in self._key_table.values():
            if entry.get("axis") == "x":
                return "x"
        for entry in self._key_table.values():
            if entry.get("axis") == "y":
                return "y"
        return None

    def _init_ctrl_from_entry(self, entry: dict[str, Any]) -> None:
        bbox = entry.get("bbox")
        if bbox is None:
            return
        base = None
        for cand_base, cand_entry in self._key_table.items():
            if cand_entry is entry:
                base = cand_base
                break
        if base is not None and not self._candidate_qualifies(base, entry):
            self._ctrl = None
            self._ctrl_initialized = False
            self._ctrl_base = None
            return
        height_f, width_f = self._frame_shape_work()
        frame_area = max(1.0, float(height_f * width_f))
        entry_box = tuple(int(v) for v in bbox)
        entry_frac = (
            float(max(0, entry_box[2] - entry_box[0]) * max(0, entry_box[3] - entry_box[1]))
            / frame_area
        )
        if entry_frac > 0.25:
            self._ctrl = None
            self._ctrl_initialized = False
            self._ctrl_base = None
            return
        cx = (float(bbox[0]) + float(bbox[2])) / 2.0
        cy = (float(bbox[1]) + float(bbox[3])) / 2.0
        ctrl_bbox = entry_box
        # Centre on the current foreground union overlapping the entry
        # bbox when available (accurate object centre right now), unless
        # that union is not localized (e.g. a full-width strip).
        dilated_entry = _dilate_bbox(bbox, 6.0)
        overlapping = [
            comp for comp in self._last_fg_comps if _bbox_intersect(comp["bbox"], dilated_entry)
        ]
        if overlapping:
            ux0 = min(int(c["bbox"][0]) for c in overlapping)
            uy0 = min(int(c["bbox"][1]) for c in overlapping)
            ux1 = max(int(c["bbox"][2]) for c in overlapping)
            uy1 = max(int(c["bbox"][3]) for c in overlapping)
            union_frac = float(max(0, ux1 - ux0) * max(0, uy1 - uy0)) / frame_area
            if union_frac <= 0.25:
                ctrl_bbox = (ux0, uy0, ux1, uy1)
                cx = (ux0 + ux1) / 2.0
                cy = (uy0 + uy1) / 2.0
        bw = max(1, ctrl_bbox[2] - ctrl_bbox[0])
        bh = max(1, ctrl_bbox[3] - ctrl_bbox[1])
        axis = str(entry.get("axis", "x"))
        self._ctrl = {
            "x": cx,
            "y": cy,
            "vx": 0.0,
            "vy": 0.0,
            "bbox": ctrl_bbox,
            "area": int(max(1, bw * bh)),
            "hits": 1,
            "misses": 0,
            "axis": axis,
            "full_axis_size": float(bw if axis == "x" else bh),
        }
        self._ctrl_initialized = True
        self._ctrl_base = base
        self._ctrl_vel_history.clear()
        self._ctrl_vel_history.append((0.0, 0.0))
        if entry.get("axis") == "y" and entry.get("home_cy") is not None:
            self._ctrl_home_y = float(entry["home_cy"])
        # drop tracks overlapping the controlled region
        dilated = _dilate_bbox(self._ctrl["bbox"], 6.0)
        self._tracks = [t for t in self._tracks if not _bbox_intersect(t["bbox"], dilated)]

    def _update_tracking(self, cur_info: dict[str, Any], transition: dict[str, Any]) -> None:
        work = cur_info.get("gray_work")
        if work is None:
            comps: list[dict[str, Any]] = []
            self._last_fg_comps = comps
            self._target = None
            self._hazard_track = None
            self._hazard_eta = None
            return
        shape = (int(work.shape[0]), int(work.shape[1]))
        height, width = shape
        if self._bg_shape != shape:
            self._bg_shape = shape
            self._bg_ring.clear()
            self._bg_aligned = None
            self._cum_dx = 0
            self._cum_dy = 0
            self._tracks = []
            if self._ctrl is not None and not self._ctrl_initialized:
                self._ctrl = None
        dx = int(transition.get("dx", 0))
        dy = int(transition.get("dy", 0))
        conf = float(transition.get("confidence", 0.0))
        cum_prev_dx, cum_prev_dy = self._cum_dx, self._cum_dy
        if conf >= 0.3 and (abs(dx) >= 2 or abs(dy) >= 2):
            self._cum_dx += dx
            self._cum_dy += dy
        aligned = np.roll(work, shift=(-self._cum_dy, -self._cum_dx), axis=(0, 1))
        # Keep closing hazards in a sustained scroll out of the median
        # background: paint their aligned region with the current bg so the
        # spike stays foreground instead of being absorbed.
        if self._sustained_shift and self._bg_aligned is not None:
            for track in self._tracks:
                if track.get("hits", 0) < 2:
                    continue
                vx = float(track.get("vx", 0.0))
                if vx == 0.0 or (vx > 0) != (self._median_dx > 0):
                    continue
                bbox = track["bbox"]
                bw = bbox[2] - bbox[0]
                bh = bbox[3] - bbox[1]
                # Track bbox is in previous-frame screen coordinates:
                # convert with the previous cumulative shift (the aligned
                # hazard position is invariant under the current shift).
                ax0 = int((bbox[0] - cum_prev_dx) % width)
                ay0 = int((bbox[1] - cum_prev_dy) % height)
                if ax0 + bw <= width and ay0 + bh <= height:
                    aligned[ay0 : ay0 + bh, ax0 : ax0 + bw] = self._bg_aligned[
                        ay0 : ay0 + bh, ax0 : ax0 + bw
                    ].astype(np.uint8)
        self._bg_ring.append(np.array(aligned, copy=True))
        stack = np.stack(list(self._bg_ring))
        bg_aligned = np.median(stack, axis=0).astype(np.float32)
        prev_bg = self._bg_aligned
        self._bg_aligned = bg_aligned
        bg_screen = np.roll(bg_aligned, shift=(self._cum_dy, self._cum_dx), axis=(0, 1))
        fg_mask = np.abs(work.astype(np.float32) - bg_screen) > 20
        fg_comps = _label(fg_mask) if fg_mask.any() else []
        self._last_fg_comps = fg_comps
        self._update_ctrl_track(fg_comps, shape, transition, work)
        if self._ctrl is None and self._ctrl_initialized:
            self._reacquire_ctrl(fg_comps, shape)
        self._update_target_tracks(fg_comps, shape)
        self._update_home_and_airtime(shape)
        self._compute_inferred_scroll()
        # hazard / target / error state
        self._hazard_track, self._hazard_eta = self._pick_hazard()
        self._target = self._pick_target()
        self._update_error_norm()
        self._last_hazard = self._build_hazard_info(shape)
        _ = prev_bg

    def _reacquire_ctrl(self, comps: list[dict[str, Any]], shape: tuple[int, int]) -> None:
        entry = self._preferred_ctrl_entry(include_provisional=True)
        if entry is None or entry.get("bbox") is None:
            return
        axis = str(entry.get("axis", "x"))
        ebbox = entry["bbox"]
        e_axis = float((ebbox[2] - ebbox[0]) if axis == "x" else (ebbox[3] - ebbox[1]))
        e_cross = float((ebbox[3] - ebbox[1]) if axis == "x" else (ebbox[2] - ebbox[0]))
        best = None
        best_d = None
        for comp in comps:
            cb = comp["bbox"]
            comp_axis = float((cb[2] - cb[0]) if axis == "x" else (cb[3] - cb[1]))
            comp_cross = float((cb[3] - cb[1]) if axis == "x" else (cb[2] - cb[0]))
            if comp_axis < 0.55 * e_axis or comp_cross > max(24.0, 2.5 * e_cross):
                continue
            if self._last_ctrl_pos is not None:
                d = math.hypot(
                    float(comp["centroid"][0]) - self._last_ctrl_pos[0],
                    float(comp["centroid"][1]) - self._last_ctrl_pos[1],
                )
            else:
                d = -float(comp["area"])
            if best_d is None or d < best_d:
                best_d = d
                best = comp
        if best is None:
            return
        bw = max(1, best["bbox"][2] - best["bbox"][0])
        bh = max(1, best["bbox"][3] - best["bbox"][1])
        self._ctrl = {
            "x": float(best["centroid"][0]),
            "y": float(best["centroid"][1]),
            "vx": 0.0,
            "vy": 0.0,
            "bbox": tuple(int(v) for v in best["bbox"]),
            "area": int(best["area"]),
            "hits": 1,
            "misses": 0,
            "axis": axis,
            "full_axis_size": float(bw if axis == "x" else bh),
        }
        self._ctrl_vel_history.clear()
        self._ctrl_vel_history.append((0.0, 0.0))
        if axis == "y" and entry.get("home_cy") is not None:
            self._ctrl_home_y = float(entry["home_cy"])

    def _expected_ctrl_sign(self, axis: str) -> int | None:
        pending = self._pending or {}
        action = pending.get("action")
        if isinstance(action, KeyAction) and len(action.keys) == 1:
            key = action.keys[0]
            for entry in self._key_table.values():
                if (
                    entry.get("kind") == "key"
                    and entry.get("key") == key
                    and entry.get("axis") == axis
                ):
                    return int(entry.get("sign", 0)) or None
        if isinstance(action, MouseDelta):
            for entry in self._key_table.values():
                if entry.get("kind") != "mouse" or entry.get("axis") != axis:
                    continue
                if axis == "x" and action.dx != 0:
                    return int(entry.get("sign", 0)) or None
                if axis == "y" and action.dy != 0:
                    return int(entry.get("sign", 0)) or None
        return None

    def _event_displacement(self, ev: dict[str, Any], axis: str, work: np.ndarray) -> float:
        vel = ev.get("velocity", (0.0, 0.0))
        axis_vel = float(vel[0] if axis == "x" else vel[1])
        sign = 1.0 if axis_vel > 0 else -1.0
        pos_bbox = ev.get("pos_bbox")
        if (
            ev.get("paired")
            and pos_bbox is not None
            and ev.get("pos_centroid")
            and ev.get("neg_centroid")
        ):
            pos_extent = float(
                (pos_bbox[2] - pos_bbox[0]) if axis == "x" else (pos_bbox[3] - pos_bbox[1])
            )
            # Midpoint between the pos/neg centroids: object-coloured means
            # strips of one translating object (displacement = strip width);
            # background-coloured means disjoint blobs (displacement =
            # centroid separation).
            pc = ev["pos_centroid"]
            nc = ev["neg_centroid"]
            hh, ww = int(work.shape[0]), int(work.shape[1])
            mx = int(min(ww - 1, max(0, round((float(pc[0]) + float(nc[0])) / 2.0))))
            my = int(min(hh - 1, max(0, round((float(pc[1]) + float(nc[1])) / 2.0))))
            px = int(min(ww - 1, max(0, round(float(pc[0])))))
            py = int(min(hh - 1, max(0, round(float(pc[1])))))
            mid_val = float(work[my, mx])
            pos_val = float(work[py, px])
            if abs(mid_val - pos_val) <= 25.0:
                return float(sign * pos_extent)
            return float(sign * abs(axis_vel))
        return float(axis_vel)

    def _update_ctrl_track(
        self,
        comps: list[dict[str, Any]],
        shape: tuple[int, int],
        transition: dict[str, Any],
        work: np.ndarray,
    ) -> None:
        ctrl = self._ctrl
        if ctrl is None:
            return
        height, width = shape
        prev_x, prev_y = float(ctrl["x"]), float(ctrl["y"])
        axis = str(ctrl.get("axis") or self._ctrl_axis() or "x")
        bbox = ctrl["bbox"]
        bw = max(1, bbox[2] - bbox[0])
        bh = max(1, bbox[3] - bbox[1])
        size_axis = float(bw if axis == "x" else bh)
        vel_axis = float(ctrl["vx"] if axis == "x" else ctrl["vy"])
        # --- displacement dead-reckoning from the residual event ---
        disp = 0.0
        disp_found = False
        expected_sign = self._expected_ctrl_sign(axis)
        moving = abs(vel_axis) > 1.0
        if expected_sign is not None or moving:
            core_pad = max(6.0, 0.25 * size_axis)
            core = _dilate_bbox(bbox, core_pad, shape)
            pred_x0 = prev_x + float(ctrl["vx"])
            pred_y0 = prev_y + float(ctrl["vy"])
            best_ev = None
            best_d = None
            for ev in transition.get("events") or []:
                vel = ev.get("velocity", (0.0, 0.0))
                av = float(vel[0] if axis == "x" else vel[1])
                ov = float(vel[1] if axis == "x" else vel[0])
                if av == 0.0 or abs(av) < abs(ov):
                    continue
                if expected_sign is not None and (1 if av > 0 else -1) != int(expected_sign):
                    continue
                if not _bbox_intersect(ev.get("bbox"), core):
                    continue
                d = math.hypot(
                    float(ev["centroid"][0]) - pred_x0, float(ev["centroid"][1]) - pred_y0
                )
                if best_d is None or d < best_d:
                    best_d = d
                    best_ev = ev
            if best_ev is not None:
                disp = self._event_displacement(best_ev, axis, work)
                disp_found = True
        if disp_found:
            pred_x = prev_x + (disp if axis == "x" else 0.0)
            pred_y = prev_y + (disp if axis == "y" else 0.0)
        elif axis == "y" and self._sustained_shift:
            # Ballistic runner: the object keeps moving on its own.
            pred_x = prev_x + float(ctrl["vx"])
            pred_y = prev_y + float(ctrl["vy"])
        else:
            # Key-driven objects stop when the key is released: do not
            # drift by velocity on coasted steps.
            pred_x = prev_x
            pred_y = prev_y
        # --- full-object foreground comp snap ---
        full_size = float(ctrl.get("full_axis_size", size_axis) or size_axis)
        pad = max(10.0, 0.5 * max(bw, bh))
        dil = (
            int(max(0, pred_x - bw / 2.0 - pad)),
            int(max(0, pred_y - bh / 2.0 - pad)),
            int(min(width, pred_x + bw / 2.0 + pad)),
            int(min(height, pred_y + bh / 2.0 + pad)),
        )
        match = None
        match_d = None
        gate = max(14.0, 0.4 * size_axis)
        for comp in comps:
            cb = comp["bbox"]
            comp_axis_size = float((cb[2] - cb[0]) if axis == "x" else (cb[3] - cb[1]))
            if comp_axis_size < 0.55 * full_size:
                continue
            d = math.hypot(float(comp["centroid"][0]) - pred_x, float(comp["centroid"][1]) - pred_y)
            near = d <= gate and (_bbox_intersect(cb, dil) or d <= gate)
            if near and (match_d is None or d < match_d):
                match_d = d
                match = comp
        if match is not None:
            obs_x, obs_y = float(match["centroid"][0]), float(match["centroid"][1])
            vel_obs_x = obs_x - prev_x
            vel_obs_y = obs_y - prev_y
            ctrl["x"] = 0.7 * obs_x + 0.3 * pred_x
            ctrl["y"] = 0.7 * obs_y + 0.3 * pred_y
            ctrl["vx"] = 0.5 * float(ctrl["vx"]) + 0.5 * vel_obs_x
            ctrl["vy"] = 0.5 * float(ctrl["vy"]) + 0.5 * vel_obs_y
            ctrl["bbox"] = tuple(int(v) for v in match["bbox"])
            ctrl["area"] = int(match["area"])
            ctrl["hits"] = int(ctrl.get("hits", 0)) + 1
            ctrl["misses"] = 0
        elif disp_found:
            shift = int(round(disp))
            if axis == "x":
                ctrl["x"] = pred_x
                ctrl["vx"] = 0.5 * float(ctrl["vx"]) + 0.5 * disp
                ctrl["vy"] = float(ctrl["vy"]) * 0.7
                ctrl["bbox"] = (bbox[0] + shift, bbox[1], bbox[2] + shift, bbox[3])
            else:
                ctrl["y"] = pred_y
                ctrl["vy"] = 0.5 * float(ctrl["vy"]) + 0.5 * disp
                ctrl["vx"] = float(ctrl["vx"]) * 0.7
                ctrl["bbox"] = (bbox[0], bbox[1] + shift, bbox[2], bbox[3] + shift)
            ctrl["hits"] = int(ctrl.get("hits", 0)) + 1
            ctrl["misses"] = 0
        else:
            ctrl["x"] = pred_x
            ctrl["y"] = pred_y
            decay = 0.9 if (axis == "y" and self._sustained_shift) else 0.5
            ctrl["vx"] = float(ctrl["vx"]) * decay
            ctrl["vy"] = float(ctrl["vy"]) * decay
            ctrl["misses"] = int(ctrl.get("misses", 0)) + 1
            if (
                self._restore_check_armed
                and int(ctrl["misses"]) >= 5
                and self._restore_failures < 2
            ):
                self._restore_failures += 1
                self._restore_check_armed = False
                if self._restore_failures >= 2:
                    self._pending_confirm_probe = True
            if abs(float(ctrl["vx"])) < 1.0 and abs(float(ctrl["vy"])) < 1.0:
                # A stationary object is absorbed into the median
                # background; absence of foreground is not evidence it
                # moved away, so do not let the miss counter kill it.
                ctrl["misses"] = min(int(ctrl["misses"]), 2)
            if int(ctrl["misses"]) > 10:
                self._last_ctrl_pos = (float(ctrl["x"]), float(ctrl["y"]))
                self._ctrl = None
                # keep _ctrl_initialized so describe() does not resurrect it
        if self._ctrl is not None:
            cap = 24.0
            for entry in self._key_table.values():
                if entry.get("axis") == axis:
                    cap = max(cap, 1.5 * float(entry.get("speed_hold", 0.0)) + 6.0)
            if axis == "x":
                ctrl["vx"] = float(np.clip(float(ctrl["vx"]), -cap, cap))
            else:
                ctrl["vy"] = float(np.clip(float(ctrl["vy"]), -cap, cap))
            self._ctrl_vel_history.append((float(ctrl["vx"]), float(ctrl["vy"])))

    def _smoothed_ctrl_velocity(self, axis: str) -> float:
        ctrl = self._ctrl
        if ctrl is None:
            return 0.0
        pair = (float(ctrl.get("vx", 0.0)), float(ctrl.get("vy", 0.0)))
        if not self._ctrl_vel_history or tuple(self._ctrl_vel_history[-1]) != pair:
            self._ctrl_vel_history.append(pair)
        idx = 0 if axis == "x" else 1
        vals = [float(p[idx]) for p in list(self._ctrl_vel_history)[-3:]]
        if not vals:
            return pair[idx]
        return float(sum(vals) / len(vals))

    def _ctrl_exclusion_bbox(self, shape: tuple[int, int]) -> Any:
        if self._ctrl is not None:
            bbox = self._ctrl["bbox"]
            bw = max(1, bbox[2] - bbox[0])
            bh = max(1, bbox[3] - bbox[1])
            pad = max(4.0, 0.12 * max(bw, bh))
            return _dilate_bbox(bbox, pad, shape)
        for entry in self._key_table.values():
            if entry.get("bbox") is not None:
                return _dilate_bbox(entry["bbox"], 6.0, shape)
        return None

    def _update_target_tracks(self, comps: list[dict[str, Any]], shape: tuple[int, int]) -> None:
        height, width = shape
        frame_area = float(height * width)
        excl = self._ctrl_exclusion_bbox(shape)
        eligible = []
        for comp in comps:
            area = int(comp["area"])
            if area < 40 or area > 0.30 * frame_area:
                continue
            if excl is not None and _bbox_intersect(comp["bbox"], excl):
                continue
            eligible.append(comp)
        # greedy nearest-first association on predicted positions
        pairs: list[tuple[float, int, int]] = []
        for ti, track in enumerate(self._tracks):
            px = float(track["x"]) + float(track["vx"])
            py = float(track["y"]) + float(track["vy"])
            speed = math.hypot(float(track["vx"]), float(track["vy"]))
            gate = max(24.0, 2.5 * speed + 0.05 * width)
            for ci, comp in enumerate(eligible):
                d = math.hypot(comp["centroid"][0] - px, comp["centroid"][1] - py)
                if d <= gate:
                    pairs.append((d, ti, ci))
        pairs.sort()
        used_t: set[int] = set()
        used_c: set[int] = set()
        assigned: dict[int, dict[str, Any]] = {}
        for _d, ti, ci in pairs:
            if ti in used_t or ci in used_c:
                continue
            used_t.add(ti)
            used_c.add(ci)
            assigned[ti] = eligible[ci]
        new_tracks: list[dict[str, Any]] = []
        for ti, track in enumerate(self._tracks):
            px = float(track["x"]) + float(track["vx"])
            py = float(track["y"]) + float(track["vy"])
            if ti in assigned:
                comp = assigned[ti]
                obs_x, obs_y = float(comp["centroid"][0]), float(comp["centroid"][1])
                vel_obs_x = obs_x - float(track["x"])
                vel_obs_y = obs_y - float(track["y"])
                if int(track.get("hits", 0)) <= 1:
                    track["vx"] = vel_obs_x
                    track["vy"] = vel_obs_y
                else:
                    track["vx"] = 0.6 * vel_obs_x + 0.4 * float(track["vx"])
                    track["vy"] = 0.6 * vel_obs_y + 0.4 * float(track["vy"])
                track["x"] = 0.7 * obs_x + 0.3 * px
                track["y"] = 0.7 * obs_y + 0.3 * py
                track["bbox"] = tuple(int(v) for v in comp["bbox"])
                track["area"] = int(comp["area"])
                track["hits"] = int(track.get("hits", 0)) + 1
                track["misses"] = 0
                new_tracks.append(track)
            else:
                track["x"] = px
                track["y"] = py
                track["misses"] = int(track.get("misses", 0)) + 1
                misses = int(track["misses"])
                extended = False
                if self._sustained_shift and int(track.get("hits", 0)) >= 3 and misses <= 40:
                    vx = float(track.get("vx", 0.0))
                    if vx != 0.0 and (vx > 0) == (self._median_dx > 0):
                        if -0.25 * width <= float(track["x"]) <= 1.25 * width:
                            extended = True
                if misses <= 5 or extended:
                    new_tracks.append(track)
        for ci, comp in enumerate(eligible):
            if ci in used_c:
                continue
            new_tracks.append(
                {
                    "id": self._next_track_id,
                    "x": float(comp["centroid"][0]),
                    "y": float(comp["centroid"][1]),
                    "vx": 0.0,
                    "vy": 0.0,
                    "bbox": tuple(int(v) for v in comp["bbox"]),
                    "area": int(comp["area"]),
                    "hits": 1,
                    "misses": 0,
                }
            )
            self._next_track_id += 1
        self._tracks = new_tracks

    def _update_home_and_airtime(self, shape: tuple[int, int]) -> None:
        ctrl = self._ctrl
        if ctrl is None:
            return
        height = int(shape[0])
        y_axis = any(e.get("axis") == "y" for e in self._key_table.values())
        if self._ctrl_home_y is None and y_axis:
            self._ctrl_home_y = float(ctrl["y"])
        if self._ctrl_home_y is None:
            return
        cy = float(ctrl["y"])
        vy = float(ctrl["vy"])
        airborne = abs(cy - float(self._ctrl_home_y)) >= 0.05 * height
        if airborne:
            self._was_airborne = True
            self._home_stable = 0
            return
        # First grounded act after a jump: measure airtime now (waiting
        # for stability would inflate it and jump too early next time).
        if self._jump_start_act is not None and self._was_airborne:
            self._jump_airtime = float(max(1, self._act_count - int(self._jump_start_act)))
            self._jump_start_act = None
            self._was_airborne = False
        if abs(vy) < 1.0:
            self._home_stable += 1
        else:
            self._home_stable = 0
        if self._home_stable >= 3:
            if y_axis:
                self._ctrl_home_y = cy
            self._was_airborne = False

    def _pick_target(self) -> dict[str, Any] | None:
        best = None
        best_key = None
        ctrl = self._ctrl
        for track in self._tracks:
            hits = int(track.get("hits", 0))
            if hits < 3 or int(track.get("misses", 0)) > 2:
                continue
            misses = int(track.get("misses", 0))
            if ctrl is not None:
                ctrl_axis = self._ctrl_axis()
                cbbox = ctrl["bbox"]
                tbbox = track["bbox"]
                if (
                    ctrl_axis == "x"
                    and abs(float(track.get("vy", 0.0))) < 1.0
                    and tbbox[1] < cbbox[3]
                    and cbbox[1] < tbbox[3]
                ):
                    continue
                if (
                    ctrl_axis == "y"
                    and abs(float(track.get("vx", 0.0))) < 1.0
                    and tbbox[0] < cbbox[2]
                    and cbbox[0] < tbbox[2]
                ):
                    continue
            speed = math.hypot(float(track["vx"]), float(track["vy"]))
            persistence = hits / float(hits + misses)
            score = persistence * speed
            if ctrl is not None:
                dist = math.hypot(
                    float(track["x"]) - float(ctrl["x"]), float(track["y"]) - float(ctrl["y"])
                )
            else:
                dist = 0.0
            key = (round(score, 6), -dist)
            if best_key is None or key > best_key:
                best_key = key
                best = track
        return best

    def _vertical_candidate_bases(self) -> tuple[str, ...]:
        return ("key:Space", "key:ArrowUp", "key:w", "key:W", "mouse:0,-120")

    def _best_unconfirmed_vertical_base(self) -> str:
        best_base = "key:Space"
        best_key: tuple[float, int, int] | None = None
        for idx, base in enumerate(self._vertical_candidate_bases()):
            records = self._repeat_records.get(base, [])
            score = 0.0
            for rec in records:
                try:
                    score = max(score, float(rec.get("screen_excess", 0.0) or 0.0))
                except (TypeError, ValueError):
                    continue
            cls = self._classifications.get(base)
            pref = 1 if cls in (None, "noop_like", "unknown") else 0
            key = (score, pref, -idx)
            if best_key is None or key > best_key:
                best_key = key
                best_base = base
        return best_base

    def _hazard_reference(self) -> tuple[tuple[int, int, int, int], float, float] | None:
        if self._ctrl is not None:
            cbbox = tuple(int(v) for v in self._ctrl["bbox"])
            return cbbox, float(self._ctrl["x"]), float(self._ctrl["y"])
        entry = self._preferred_ctrl_entry(include_provisional=True)
        if entry is not None and entry.get("bbox") is not None:
            cbbox = tuple(int(v) for v in entry["bbox"])
            return (
                cbbox,
                (float(cbbox[0]) + float(cbbox[2])) / 2.0,
                (float(cbbox[1]) + float(cbbox[3])) / 2.0,
            )
        bases = [self._best_unconfirmed_vertical_base()]
        for base in self._vertical_candidate_bases():
            if base not in bases:
                bases.append(base)
        for base in bases:
            records = list(self._repeat_records.get(base, []))
            records.sort(key=lambda r: float(r.get("screen_excess", 0.0) or 0.0), reverse=True)
            for rec in records:
                bbox = (rec.get("best_event") or {}).get("bbox")
                if bbox is not None:
                    cbbox = tuple(int(v) for v in bbox)
                    return (
                        cbbox,
                        (float(cbbox[0]) + float(cbbox[2])) / 2.0,
                        (float(cbbox[1]) + float(cbbox[3])) / 2.0,
                    )
        if self._last_ctrl_pos is not None:
            cx, cy = self._last_ctrl_pos
            return (int(cx - 6), int(cy - 6), int(cx + 6), int(cy + 6)), float(cx), float(cy)
        return None

    def _eta_for_track(self, track: dict[str, Any]) -> float | None:
        ctrl = self._ctrl
        bbox = track["bbox"]
        hw_haz = (bbox[2] - bbox[0]) / 2.0
        if ctrl is not None:
            cbbox = ctrl["bbox"]
            ctrl_x = float(ctrl["x"])
            ctrl_y = float(ctrl["y"])
        else:
            ref = self._hazard_reference()
            if ref is None:
                return None
            cbbox, ctrl_x, ctrl_y = ref
        hw_ctrl = (cbbox[2] - cbbox[0]) / 2.0
        if self._sustained_shift:
            ref_h = float(max(1, int(cbbox[3]) - int(cbbox[1])))
            cross_expand = 0.5 * ref_h
            if (
                float(bbox[3]) < float(cbbox[1]) - cross_expand
                or float(bbox[1]) > float(cbbox[3]) + cross_expand
            ):
                return None
            gap = self._forward_sign * (float(track["x"]) - ctrl_x) - (hw_haz + hw_ctrl)
            approach = -self._forward_sign * float(track["vx"])
            if approach < 1.0:
                return None  # not closing (e.g. a stationary strip track)
            approach = max(approach, 0.5 * abs(self._median_dx))
            if gap > 0:
                return float(gap / approach)
            if gap < -2.0 * (hw_haz + hw_ctrl):
                return None  # fully passed the controlled object
            return 0.0
        axis = self._ctrl_axis()
        if axis == "x":
            delta = ctrl_y - float(track["y"])
            vel = float(track["vy"])
            hh_haz = (bbox[3] - bbox[1]) / 2.0
            hh_ctrl = (cbbox[3] - cbbox[1]) / 2.0
        elif axis == "y":
            delta = ctrl_x - float(track["x"])
            vel = float(track["vx"])
            hw_haz2 = hw_haz
            hw_ctrl2 = hw_ctrl
            dist = abs(delta) - (hw_haz2 + hw_ctrl2)
            if vel == 0.0 or vel * delta < 0:
                return None
            return float(max(0.0, dist) / abs(vel))
        else:
            return None
        if vel == 0.0 or vel * delta < 0:
            return None
        dist = abs(delta) - (hh_haz + hh_ctrl)
        return float(max(0.0, dist) / abs(vel))

    def _pick_hazard(self) -> tuple[dict[str, Any] | None, float | None]:
        best = None
        best_eta = None
        for track in self._tracks:
            if int(track.get("hits", 0)) < 2 or int(track.get("misses", 0)) > 5:
                continue
            eta = self._eta_for_track(track)
            if eta is None:
                continue
            if best_eta is None or eta < best_eta:
                best_eta = eta
                best = track
        return best, best_eta

    def _build_hazard_info(self, shape: tuple[int, int]) -> dict[str, Any] | None:
        height, width = int(shape[0]), int(shape[1])
        track = self._hazard_track or self._target
        if track is None:
            return None
        eta = self._eta_for_track(track)
        ctrl = self._ctrl
        ref = self._hazard_reference() if ctrl is None else None
        ref_x = float(ctrl["x"]) if ctrl is not None else (ref[1] if ref else 0.0)
        ref_y = float(ctrl["y"]) if ctrl is not None else (ref[2] if ref else 0.0)
        if ctrl is not None or ref is not None:
            approach_vec_x = ref_x - float(track["x"])
            approach_vec_y = ref_y - float(track["y"])
        else:
            approach_vec_x = approach_vec_y = 0.0
        norm = math.hypot(approach_vec_x, approach_vec_y)
        if norm > 1e-9:
            approach = max(
                0.0,
                (float(track["vx"]) * approach_vec_x + float(track["vy"]) * approach_vec_y) / norm,
            )
            distance = norm
        else:
            approach = 0.0
            distance = 0.0
        if self._sustained_shift and (ctrl is not None or ref is not None):
            bbox = track["bbox"]
            cbbox = ctrl["bbox"] if ctrl is not None else ref[0]
            gap = self._forward_sign * (float(track["x"]) - ref_x) - (
                (bbox[2] - bbox[0]) / 2.0 + (cbbox[2] - cbbox[0]) / 2.0
            )
            distance = float(max(0.0, gap))
            approach = float(
                max(-self._forward_sign * float(track["vx"]), 0.5 * abs(self._median_dx))
            )
        last = self._last_transition
        return {
            "distance_px": float(distance),
            "approach_px_per_step": float(approach),
            "eta_steps": float(eta) if eta is not None else None,
            "centroid_x": float(track["x"]) / max(1, width),
            "centroid_y": float(track["y"]) / max(1, height),
            "forward_band": [2.0 / 3.0, 1.0] if self._forward_sign >= 0 else [0.0, 1.0 / 3.0],
            "global_dx": int(last["dx"]) if last else 0,
            "global_dy": int(last["dy"]) if last else 0,
            "track_id": int(track.get("id", 0)),
        }

    def _update_error_norm(self) -> None:
        ctrl = self._ctrl
        if ctrl is None or self._target is None:
            self._error_norm = 0.0
            return
        axis = self._ctrl_axis() or "x"
        aim = self._compute_aim("intercept", axis)
        if aim is None:
            self._error_norm = 0.0
            return
        size = self._ctrl_size_on_axis(axis)
        pos = float(ctrl["x"] if axis == "x" else ctrl["y"])
        vel = float(ctrl["vx"] if axis == "x" else ctrl["vy"])
        self._error_norm = float(abs(aim - (pos + vel)) / max(4.0, 0.35 * size))

    def _ctrl_size_on_axis(self, axis: str) -> float:
        ctrl = self._ctrl
        if ctrl is not None:
            bbox = ctrl["bbox"]
            return float(max(1, (bbox[2] - bbox[0]) if axis == "x" else (bbox[3] - bbox[1])))
        for entry in self._key_table.values():
            if entry.get("axis") == axis and entry.get("bbox") is not None:
                bbox = entry["bbox"]
                return float(max(1, (bbox[2] - bbox[0]) if axis == "x" else (bbox[3] - bbox[1])))
        return 10.0

    def _frame_shape_work(self) -> tuple[int, int]:
        if self._last_info is not None:
            gray = self._last_info.get("gray_work")
            if gray is not None:
                return int(gray.shape[0]), int(gray.shape[1])
        if self._last_transition is not None:
            shape = self._last_transition.get("shape")
            if shape:
                return int(shape[0]), int(shape[1])
        return (180, 240)

    def _compute_aim(self, family: str, axis: str) -> float | None:
        ctrl = self._ctrl
        if ctrl is None:
            return None
        height, width = self._frame_shape_work()
        axis_len = float(width if axis == "x" else height)
        size = self._ctrl_size_on_axis(axis)
        r = size / 2.0
        lo, hi = r, max(r, axis_len - r)
        c_pos = float(ctrl["x"] if axis == "x" else ctrl["y"])
        target = self._target
        if family == "evade":
            if target is None:
                aim = axis_len / 2.0
            else:
                t_pos = float(target["x"] if axis == "x" else target["y"])
                sign = 1.0 if t_pos >= c_pos else -1.0
                aim = c_pos - sign * 0.25 * axis_len
            return float(_fold(float(aim), lo, hi))
        # intercept
        if target is None:
            if self._last_aim is not None:
                return float(_fold(float(self._last_aim), lo, hi))
            return axis_len / 2.0
        misses = int(target.get("misses", 0))
        if misses > 5:
            if self._last_aim is not None:
                return float(_fold(float(self._last_aim), lo, hi))
            return axis_len / 2.0
        other = "y" if axis == "x" else "x"
        t_axis = float(target["x"] if axis == "x" else target["y"])
        v_axis = float(target["vx"] if axis == "x" else target["vy"])
        t_other = float(target["x"] if other == "x" else target["y"])
        v_other = float(target["vx"] if other == "x" else target["vy"])
        c_other = float(ctrl["x"] if other == "x" else ctrl["y"])
        aim: float
        if abs(v_other) > 0.5 and (
            (v_other > 0 and t_other < c_other) or (v_other < 0 and t_other > c_other)
        ):
            t_hit = float(np.clip((c_other - t_other) / v_other, 0.0, 10.0))
            aim = _fold(t_axis + v_axis * t_hit, lo, hi)
        else:
            aim = _fold(t_axis + v_axis * min(2.0, float(misses + 1)), lo, hi)
        self._last_aim = float(aim)
        return float(aim)

    # -- probe scoring / classification ----------------------------------------

    def _update_polarity(self, action: Any, transition: dict[str, Any]) -> None:
        if not isinstance(action, MouseDelta):
            return
        dx = int(transition["dx"])
        dy = int(transition["dy"])
        if action.dx != 0 and dx != 0:
            self._yaw_polarity = 1 if action.dx * dx > 0 else -1
        if action.dy != 0 and dy != 0:
            self._pitch_polarity = 1 if action.dy * dy > 0 else -1

    def _match_baseline(
        self, event: dict[str, Any], shape: tuple[int, int]
    ) -> tuple[tuple[float, float], float | None, bool]:
        if not self._baseline_events:
            return (0.0, 0.0), None, False
        gate = 0.15 * max(int(shape[0]), int(shape[1]))
        best = None
        best_d = None
        for base in self._baseline_events:
            d = math.hypot(
                float(event["centroid"][0]) - float(base["centroid"][0]),
                float(event["centroid"][1]) - float(base["centroid"][1]),
            )
            if best_d is None or d < best_d:
                best_d = d
                best = base
        if best is not None and best_d is not None and best_d <= gate:
            vel = best.get("velocity", (0.0, 0.0))
            return (float(vel[0]), float(vel[1])), float(best_d), True
        return (0.0, 0.0), (float(best_d) if best_d is not None else None), False

    def _band_median_speed(self, event: dict[str, Any], axis: str, shape: tuple[int, int]) -> float:
        if not self._baseline_events:
            return 0.0
        height, width = int(shape[0]), int(shape[1])
        bbox = event["bbox"]
        mags: list[float] = []
        for base in self._baseline_events:
            vel = base.get("velocity", (0.0, 0.0))
            mag = math.hypot(float(vel[0]), float(vel[1]))
            bx, by = float(base["centroid"][0]), float(base["centroid"][1])
            if axis == "x":
                if bbox[1] - 0.05 * height <= by <= bbox[3] + 0.05 * height:
                    mags.append(mag)
            else:
                if bbox[0] - 0.05 * width <= bx <= bbox[2] + 0.05 * width:
                    mags.append(mag)
        # No baseline motion in this band: the band threshold itself is
        # the floor (2.5px), not the global baseline speed elsewhere.
        return float(np.median(np.asarray(mags, dtype=float))) if mags else 0.0

    def _baseline_band_moved_frac(
        self, event: dict[str, Any], axis: str, shape: tuple[int, int]
    ) -> float:
        if not self._baseline_masks:
            return 0.0
        height, width = int(shape[0]), int(shape[1])
        bbox = event["bbox"]
        vals: list[float] = []
        for mask in self._baseline_masks:
            if mask.shape != (height, width):
                continue
            if axis == "x":
                y0, y1 = max(0, int(bbox[1])), min(height, int(bbox[3]))
                if y1 <= y0:
                    continue
                frac_in_band = float(np.mean(mask[y0:y1, :]))
                vals.append(frac_in_band * (y1 - y0) / max(1, height))
            else:
                x0, x1 = max(0, int(bbox[0])), min(width, int(bbox[2]))
                if x1 <= x0:
                    continue
                frac_in_band = float(np.mean(mask[:, x0:x1]))
                vals.append(frac_in_band * (x1 - x0) / max(1, width))
        return float(np.median(np.asarray(vals, dtype=float))) if vals else 0.0

    def _enrich_events(self, transition: dict[str, Any]) -> None:
        shape = transition.get("shape") or self._frame_shape_work()
        events = transition.get("events") or []
        if self._baseline_events:
            all_mags = [
                math.hypot(
                    float(e.get("velocity", (0.0, 0.0))[0]), float(e.get("velocity", (0.0, 0.0))[1])
                )
                for e in self._baseline_events
            ]
            median_noop = float(np.median(np.asarray(all_mags, dtype=float))) if all_mags else 0.0
        else:
            median_noop = 0.0
        for ev in events:
            vel = ev.get("velocity", (0.0, 0.0))
            v_base, dist, matched = self._match_baseline(ev, shape)
            v_excess = (float(vel[0]) - v_base[0], float(vel[1]) - v_base[1])
            ev["v_base"] = v_base
            ev["v_excess"] = v_excess
            ev["matched_baseline"] = bool(matched)
            ev["match_dist"] = dist
            ev["screen_excess"] = float(
                math.hypot(v_excess[0], v_excess[1])
                / max(1.0, median_noop)
                * min(1.0, float(ev.get("area", 0)) / 200.0)
            )
            # Baseline-matched events are likely autonomous movers whose
            # velocity merely changed (e.g. a bounce); prefer unmatched.
            ev["selection_score"] = float(ev["screen_excess"]) * (0.35 if matched else 1.0)

    def _apply_off_tests(self, transition: dict[str, Any]) -> None:
        if not self._awaiting_off:
            return
        shape = transition.get("shape") or self._frame_shape_work()
        gate = 0.15 * max(int(shape[0]), int(shape[1]))
        # enrich against prior baselines only (current not yet registered)
        saved = list(self._baseline_events)
        self._enrich_events(transition)
        events = transition.get("events") or []
        for rec in list(self._awaiting_off):
            best = rec.get("best_event")
            if best is None:
                rec["off_ok"] = True
                continue
            nearest = None
            nearest_d = None
            for ev in events:
                d = math.hypot(
                    float(ev["centroid"][0]) - float(best["centroid"][0]),
                    float(ev["centroid"][1]) - float(best["centroid"][1]),
                )
                if nearest_d is None or d < nearest_d:
                    nearest_d = d
                    nearest = ev
            if nearest is None or nearest_d is None or nearest_d > gate:
                rec["off_ok"] = True
                continue
            excess = nearest.get("v_excess", (0.0, 0.0))
            if math.hypot(float(excess[0]), float(excess[1])) <= 1.0:
                rec["off_ok"] = True
                continue
            rec_axis = rec.get("axis")
            if rec_axis in ("x", "y"):
                axis_idx = 0 if rec_axis == "x" else 1
                other_idx = 1 - axis_idx
                if abs(float(excess[other_idx])) > abs(float(excess[axis_idx])):
                    rec["off_ok"] = True
                    continue
            # ballistic continuation for a vertical impulse (e.g. a jump)
            if rec.get("axis") == "y":
                vel = nearest.get("velocity", (0.0, 0.0))
                rec_vel = rec.get("velocity", (0.0, 0.0))
                if (
                    (float(vel[1]) > 0) == (float(rec_vel[1]) > 0)
                    and abs(float(vel[1])) <= abs(float(rec_vel[1])) * 1.2 + 2.0
                    and abs(float(vel[1])) >= abs(float(vel[0]))
                ):
                    rec["off_ok"] = True
                    continue
            rec["off_ok"] = False
        self._baseline_events = saved
        self._awaiting_off = []

    def _register_baseline(self, transition: dict[str, Any]) -> None:
        self._apply_off_tests(transition)
        self._noop_baseline_count += 1
        for ev in transition.get("events") or []:
            self._baseline_events.append(
                {
                    "bbox": ev.get("bbox"),
                    "area": ev.get("area", 0),
                    "centroid": ev.get("centroid", (0.0, 0.0)),
                    "velocity": ev.get("velocity", (0.0, 0.0)),
                }
            )
        self._baseline_events = self._baseline_events[-240:]
        for ev in transition.get("low_events") or []:
            self._baseline_low_events.append(
                {
                    "bbox": ev.get("bbox"),
                    "area": ev.get("area", 0),
                    "centroid": ev.get("centroid", (0.0, 0.0)),
                    "velocity": ev.get("velocity", (0.0, 0.0)),
                }
            )
        self._baseline_low_events = self._baseline_low_events[-240:]
        mask = transition.get("mask")
        if mask is not None:
            self._baseline_masks.append(np.array(mask, copy=True))
            self._baseline_masks = self._baseline_masks[-6:]
        self._compute_inferred_scroll()

    def _make_repeat_record(
        self, pending: dict[str, Any], transition: dict[str, Any]
    ) -> dict[str, Any]:
        shape = transition.get("shape") or self._frame_shape_work()
        height, width = int(shape[0]), int(shape[1])
        frame_area = max(1.0, float(height * width))
        self._enrich_events(transition)
        events = transition.get("events") or []
        best = None
        for ev in events:
            if best is None or float(
                ev.get("selection_score", ev.get("screen_excess", 0.0))
            ) > float(best.get("selection_score", best.get("screen_excess", 0.0))):
                best = ev
        action = pending.get("action")
        rec: dict[str, Any] = {
            "base_label": str(pending.get("base_label", "")),
            "label": str(pending.get("label", "")),
            "action": action,
            "act": int(self._act_count),
            "hud_delta": float(transition.get("hud_delta", 0.0)),
            "moved_fraction": float(transition.get("moved_fraction", 0.0)),
            "localized_motion": bool(transition.get("localized_motion", False)),
            "best_event": None,
            "velocity": (0.0, 0.0),
            "v_excess": (0.0, 0.0),
            "axis": "x",
            "sign": 0,
            "c1": False,
            "c2": None,
            "c3": None,
            "off_ok": None,
            "c5": False,
            "speed_est": 0.0,
            "screen_excess": 0.0,
            "matched_baseline": False,
            "preliminary": "noop_like",
        }
        if best is not None:
            vel = best.get("velocity", (0.0, 0.0))
            v_excess = best.get("v_excess", (0.0, 0.0))
            axis, sign = _dominant_axis((float(v_excess[0]), float(v_excess[1])))
            if sign == 0:
                axis, sign = _dominant_axis((float(vel[0]), float(vel[1])))
            band_med = self._band_median_speed(best, axis, shape)
            mag_excess = math.hypot(float(v_excess[0]), float(v_excess[1]))
            c1 = bool(mag_excess >= max(2.5, 1.8 * band_med + 1.0))
            area_frac = float(best.get("area", 0)) / frame_area
            base_band = self._baseline_band_moved_frac(best, axis, shape)
            moved_excess = area_frac - base_band
            c5 = bool(area_frac >= 0.0008 and moved_excess >= 0.0005)
            # displacement estimate: pos-region extent along the axis
            speed_est = 0.0
            pos_bbox = best.get("pos_bbox")
            if pos_bbox is not None:
                speed_est = float(
                    (pos_bbox[2] - pos_bbox[0]) if axis == "x" else (pos_bbox[3] - pos_bbox[1])
                )
            if speed_est <= 0:
                speed_est = float(abs(float(vel[0] if axis == "x" else vel[1])))
            rec.update(
                {
                    "best_event": {
                        "bbox": best.get("bbox"),
                        "area": best.get("area", 0),
                        "centroid": best.get("centroid", (0.0, 0.0)),
                        "velocity": vel,
                        "v_excess": v_excess,
                        "pos_centroid": best.get("pos_centroid"),
                        "neg_centroid": best.get("neg_centroid"),
                        "pos_bbox": pos_bbox,
                        "neg_bbox": best.get("neg_bbox"),
                        "matched_baseline": bool(best.get("matched_baseline", False)),
                    },
                    "velocity": (float(vel[0]), float(vel[1])),
                    "v_excess": (float(v_excess[0]), float(v_excess[1])),
                    "axis": axis,
                    "sign": int(sign),
                    "c1": c1,
                    "c5": c5,
                    "speed_est": float(speed_est),
                    "screen_excess": float(best.get("screen_excess", 0.0)),
                    "matched_baseline": bool(best.get("matched_baseline", False)),
                    "matched_axis": (
                        _dominant_axis(
                            (
                                float(best.get("v_base", (0.0, 0.0))[0]),
                                float(best.get("v_base", (0.0, 0.0))[1]),
                            )
                        )[0]
                        if best.get("matched_baseline")
                        else None
                    ),
                    "area_frac": float(area_frac),
                    "moved_excess": float(moved_excess),
                }
            )
        # repeatability / band stability vs first repeat of this base
        records = self._repeat_records.get(rec["base_label"], [])
        if records:
            first = records[0]
            v1 = first.get("velocity", (0.0, 0.0))
            v2 = rec.get("velocity", (0.0, 0.0))
            m1 = math.hypot(float(v1[0]), float(v1[1]))
            m2 = math.hypot(float(v2[0]), float(v2[1]))
            if m1 > 1e-9 and m2 > 1e-9:
                cos = (float(v1[0]) * float(v2[0]) + float(v1[1]) * float(v2[1])) / (m1 * m2)
            else:
                cos = 0.0
            _, s1 = _dominant_axis((float(v1[0]), float(v1[1])))
            _, s2 = _dominant_axis((float(v2[0]), float(v2[1])))
            rec["c2"] = bool(cos > 0.7 and s1 == s2 and s1 != 0)
            rec["cos"] = float(cos)
            b1 = (first.get("best_event") or {}).get("bbox")
            b2 = (rec.get("best_event") or {}).get("bbox")
            if b1 is not None and b2 is not None:
                if rec.get("axis") == "x":
                    cy1 = (b1[1] + b1[3]) / 2.0
                    cy2 = (b2[1] + b2[3]) / 2.0
                    overlap = max(0, min(b1[3], b2[3]) - max(b1[1], b2[1]))
                    denom = max(1, min(b1[3] - b1[1], b2[3] - b2[1]))
                    rec["c3"] = bool(
                        abs(cy1 - cy2) <= max(6.0, 0.08 * height) and overlap / denom > 0.3
                    )
                else:
                    cx1 = (b1[0] + b1[2]) / 2.0
                    cx2 = (b2[0] + b2[2]) / 2.0
                    overlap = max(0, min(b1[2], b2[2]) - max(b1[0], b2[0]))
                    denom = max(1, min(b1[2] - b1[0], b2[2] - b2[0]))
                    rec["c3"] = bool(
                        abs(cx1 - cx2) <= max(6.0, 0.08 * width) and overlap / denom > 0.3
                    )
            else:
                rec["c3"] = False
        if rec["c1"] and rec["c5"]:
            rec["preliminary"] = "avatar_mover"
        elif rec["hud_delta"] != 0.0 or rec["c1"] or rec["moved_fraction"] >= 0.05:
            rec["preliminary"] = "board_changer"
        elif transition.get("has_frame"):
            rec["preliminary"] = "noop_like"
        else:
            rec["preliminary"] = "unknown"
        return rec

    def _record_passes(self, rec: dict[str, Any], index: int) -> bool:
        if not rec.get("c1") or not rec.get("c5"):
            return False
        if index > 0 and not (rec.get("c2") and rec.get("c3")):
            return False
        if rec.get("off_ok") is False:
            return False
        return True

    def _candidate_qualifies(self, base: str, entry: dict[str, Any] | None) -> bool:
        if entry is None:
            return False
        records = self._repeat_records.get(base, [])
        if not records:
            return False
        height_f, width_f = self._frame_shape_work()
        frame_area = max(1.0, float(height_f * width_f))
        bbox = entry.get("bbox")
        if bbox is None:
            boxes = [
                (r.get("best_event") or {}).get("bbox")
                for r in records
                if (r.get("best_event") or {}).get("bbox") is not None
            ]
            if not boxes:
                return False
            bbox = (
                min(int(b[0]) for b in boxes),
                min(int(b[1]) for b in boxes),
                max(int(b[2]) for b in boxes),
                max(int(b[3]) for b in boxes),
            )
        bbox_area = float(max(0, int(bbox[2]) - int(bbox[0])) * max(0, int(bbox[3]) - int(bbox[1])))
        if bbox_area / frame_area > 0.25:
            return False
        moving = 0
        for rec in records:
            vel = rec.get("velocity")
            if vel is None:
                vel = rec.get("v_excess", (0.0, 0.0))
            try:
                disp = max(abs(float(vel[0])), abs(float(vel[1])))
            except (TypeError, ValueError, IndexError):
                disp = 0.0
            if disp >= 1.0:
                moving += 1
        return moving * 2 >= len(records)

    def _enforce_key_table_invariant(self) -> None:
        table: dict[str, dict[str, Any]] = {}
        for base, entry in self._key_table.items():
            if self._classifications.get(base) != "avatar_mover":
                continue
            table[base] = entry
        self._key_table = table
        self._provisional_movers = [b for b in self._provisional_movers if b in table]
        if self._ctrl is not None and self._ctrl_base is not None:
            src = self._ctrl_base
            src_entry = self._key_table.get(src)
            if src_entry is None or not self._candidate_qualifies(src, src_entry):
                self._ctrl = None
                self._ctrl_initialized = False
                self._ctrl_base = None
                self._ctrl_home_y = None
                self._ctrl_vel_history.clear()

    def _recompute_classifications(self) -> None:
        classifications: dict[str, str] = {}
        for base in self._base_order:
            records = self._repeat_records.get(base, [])
            if not records:
                continue
            passes = [self._record_passes(rec, i) for i, rec in enumerate(records)]
            pass_count = sum(1 for p in passes if p)
            # axis/sign consistency among passing repeats
            consistent = False
            if pass_count >= 2:
                axes = [
                    (rec.get("axis"), rec.get("sign"))
                    for rec, p in zip(records, passes, strict=True)
                    if p
                ]
                consistent = len(set(axes)) == 1
            if pass_count >= 2 and pass_count > len(records) / 2.0 and consistent:
                classifications[base] = "avatar_mover"
                continue
            board_flags = [
                bool(
                    rec.get("hud_delta", 0.0) != 0.0
                    or rec.get("c1")
                    or float(rec.get("moved_fraction", 0.0)) >= 0.05
                )
                for rec in records
            ]
            board_count = sum(1 for f in board_flags if f)
            if board_count > len(records) / 2.0 or (len(records) == 1 and board_count == 1):
                classifications[base] = "board_changer"
            elif all(rec.get("preliminary") == "noop_like" for rec in records):
                classifications[base] = "noop_like"
            elif any(rec.get("preliminary") == "unknown" for rec in records) and not board_flags:
                classifications[base] = "unknown" if not any(board_flags) else "noop_like"
                if all(not f for f in board_flags):
                    # frame-less repeats with no evidence stay unknown
                    if any(rec.get("best_event") is None for rec in records):
                        classifications[base] = "unknown"
            else:
                classifications[base] = "noop_like"
        self._classifications = classifications
        self._avatar_movers = [
            base for base in self._base_order if classifications.get(base) == "avatar_mover"
        ]
        self._first_control_confirmed = bool(self._avatar_movers)
        # avatar direction (legacy describe field)
        self._avatar_direction = None
        for base in self._avatar_movers:
            records = [r for r in self._repeat_records.get(base, []) if self._record_passes(r, 0)]
            rec = (
                records[0]
                if records
                else (
                    self._repeat_records.get(base, [{}])[0]
                    if self._repeat_records.get(base)
                    else {}
                )
            )
            axis = rec.get("axis", "x")
            sign = int(rec.get("sign", 0) or 0)
            if axis == "x" and sign != 0:
                self._avatar_direction = (sign, 0)
                break
            if self._avatar_direction is None and axis == "y" and sign != 0:
                self._avatar_direction = (0, sign)
        self._build_key_table()
        self._enforce_key_table_invariant()
        if not self._ctrl_initialized and self._key_table:
            # init controlled tracker from the best confirmed entry
            entry = self._preferred_ctrl_entry()
            if entry is not None:
                self._init_ctrl_from_entry(entry)

    def _preferred_ctrl_entry(self, include_provisional: bool = False) -> dict[str, Any] | None:
        scrolling = bool(
            self._sustained_shift or float(self._inferred_scroll_dx) != 0.0 or self._scroll_evidence
        )
        axis_order = ("y", "x") if scrolling else ("x", "y")
        for axis in axis_order:
            for base in self._avatar_movers:
                entry = self._key_table.get(base)
                if (
                    entry is not None
                    and entry.get("axis") == axis
                    and self._classifications.get(base) == "avatar_mover"
                    and self._candidate_qualifies(base, entry)
                ):
                    return entry
        if include_provisional:
            for axis in axis_order:
                for base in self._provisional_movers:
                    entry = self._key_table.get(base)
                    if (
                        entry is not None
                        and entry.get("axis") == axis
                        and self._classifications.get(base) == "avatar_mover"
                        and self._candidate_qualifies(base, entry)
                    ):
                        return entry
        return None

    def _build_key_table(self) -> None:
        table: dict[str, dict[str, Any]] = {}
        shape = self._frame_shape_work()
        for base in self._avatar_movers:
            records = self._repeat_records.get(base, [])
            passing = [rec for i, rec in enumerate(records) if self._record_passes(rec, i)]
            use = passing if passing else records[:1]
            if not use:
                continue
            mvx = float(np.mean([float(r.get("v_excess", (0.0, 0.0))[0]) for r in use]))
            mvy = float(np.mean([float(r.get("v_excess", (0.0, 0.0))[1]) for r in use]))
            axis, sign = _dominant_axis((mvx, mvy))
            if sign == 0:
                axis, sign = _dominant_axis(
                    (
                        float(use[0].get("velocity", (0.0, 0.0))[0]),
                        float(use[0].get("velocity", (0.0, 0.0))[1]),
                    )
                )
            speeds = [
                float(r.get("speed_est", 0.0)) for r in use if float(r.get("speed_est", 0.0)) > 0
            ]
            speed_tap = float(np.mean(np.asarray(speeds, dtype=float))) if speeds else 0.0
            if speed_tap <= 0:
                speed_tap = float(abs(mvx if axis == "x" else mvy)) or 8.0
            # controlled bbox: union of passing event bboxes, dilated 10% + 4px
            boxes = [(r.get("best_event") or {}).get("bbox") for r in use]
            boxes = [b for b in boxes if b is not None]
            bbox = None
            if boxes:
                ux0 = min(int(b[0]) for b in boxes)
                uy0 = min(int(b[1]) for b in boxes)
                ux1 = max(int(b[2]) for b in boxes)
                uy1 = max(int(b[3]) for b in boxes)
                padx = 0.10 * (ux1 - ux0) + 4.0
                pady = 0.10 * (uy1 - uy0) + 4.0
                bbox = _dilate_bbox_xy((ux0, uy0, ux1, uy1), padx, pady, shape)
            home_cy = None
            if axis == "y":
                negs = [(r.get("best_event") or {}).get("neg_centroid") for r in use]
                negs = [n for n in negs if n is not None]
                if negs:
                    home_cy = float(np.mean([float(n[1]) for n in negs]))
            kind, key_name, mouse_dx, mouse_dy = self._parse_base(base)
            table[base] = {
                "axis": axis,
                "sign": int(sign),
                "v_excess_mean": [float(mvx), float(mvy)],
                "speed_tap": float(speed_tap),
                "speed_hold": float(speed_tap * (HOLD_MS / float(TAP_MS))),
                "bbox": bbox,
                "home_cy": home_cy,
                "kind": kind,
                "key": key_name,
                "mouse_dx": mouse_dx,
                "mouse_dy": mouse_dy,
                "provisional": False,
            }
        # Provisional best-known movers for axes with no confirmed entry:
        # at least one repeat with strong unmatched excess (c1+c5). This
        # is the E5 fallback when a repeat could not be confirmed in budget.
        confirmed_axes = {e.get("axis") for e in table.values()}
        provisional: list[str] = []
        for base in self._base_order:
            if base in table:
                continue
            records = self._repeat_records.get(base, [])
            qualifying = [
                r
                for r in records
                if r.get("c1")
                and r.get("c5")
                and (not r.get("matched_baseline") or r.get("matched_axis") != r.get("axis"))
            ]
            if not qualifying:
                continue
            axis = qualifying[0].get("axis")
            qualifying = [r for r in qualifying if r.get("axis") == axis]
            if axis in confirmed_axes:
                continue
            entry = self._entry_from_records(base, qualifying, provisional=True)
            if entry is not None:
                table[base] = entry
                provisional.append(base)
                confirmed_axes.add(axis)
        self._key_table = table
        self._provisional_movers = provisional

    def _entry_from_records(
        self, base: str, records: list[dict[str, Any]], provisional: bool
    ) -> dict[str, Any] | None:
        if not records:
            return None
        shape = self._frame_shape_work()
        mvx = float(np.mean([float(r.get("v_excess", (0.0, 0.0))[0]) for r in records]))
        mvy = float(np.mean([float(r.get("v_excess", (0.0, 0.0))[1]) for r in records]))
        axis, sign = _dominant_axis((mvx, mvy))
        if sign == 0:
            vel = records[0].get("velocity", (0.0, 0.0))
            axis, sign = _dominant_axis((float(vel[0]), float(vel[1])))
        speeds = [
            float(r.get("speed_est", 0.0)) for r in records if float(r.get("speed_est", 0.0)) > 0
        ]
        speed_tap = float(np.mean(np.asarray(speeds, dtype=float))) if speeds else 0.0
        if speed_tap <= 0:
            speed_tap = float(abs(mvx if axis == "x" else mvy)) or 8.0
        boxes = [(r.get("best_event") or {}).get("bbox") for r in records]
        boxes = [b for b in boxes if b is not None]
        bbox = None
        if boxes:
            ux0 = min(int(b[0]) for b in boxes)
            uy0 = min(int(b[1]) for b in boxes)
            ux1 = max(int(b[2]) for b in boxes)
            uy1 = max(int(b[3]) for b in boxes)
            bbox = _dilate_bbox_xy(
                (ux0, uy0, ux1, uy1),
                0.10 * (ux1 - ux0) + 4.0,
                0.10 * (uy1 - uy0) + 4.0,
                shape,
            )
        home_cy = None
        if axis == "y":
            negs = [(r.get("best_event") or {}).get("neg_centroid") for r in records]
            negs = [n for n in negs if n is not None]
            if negs:
                home_cy = float(np.mean([float(n[1]) for n in negs]))
        kind, key_name, mouse_dx, mouse_dy = self._parse_base(base)
        return {
            "axis": axis,
            "sign": int(sign),
            "v_excess_mean": [float(mvx), float(mvy)],
            "speed_tap": float(speed_tap),
            "speed_hold": float(speed_tap * (HOLD_MS / float(TAP_MS))),
            "bbox": bbox,
            "home_cy": home_cy,
            "kind": kind,
            "key": key_name,
            "mouse_dx": mouse_dx,
            "mouse_dy": mouse_dy,
            "provisional": bool(provisional),
        }

    def _parse_base(self, base: str) -> tuple[str, str | None, int, int]:
        if base.startswith("key:"):
            return "key", base[len("key:") :], 0, 0
        if base.startswith("mouse:"):
            parts = base[len("mouse:") :].split(",")
            if len(parts) == 2:
                try:
                    return "mouse", None, int(parts[0]), int(parts[1])
                except ValueError:
                    pass
            return "mouse", None, 0, 0
        return "key", base, 0, 0

    def _score_pending(self, transition: dict[str, Any]) -> None:
        pending = self._pending
        prev_info = self._prev_info
        cur_info = self._last_info
        if pending is None or prev_info is None or cur_info is None:
            self._pending = None
            self._prev_error_norm = float(self._error_norm)
            return
        self._pending = None
        shift_magnitude = abs(int(transition["dx"])) + abs(int(transition["dy"]))
        if shift_magnitude >= _CONTINUOUS_SHIFT_MIN_PX and (
            float(transition["confidence"]) >= _CONTINUOUS_SHIFT_MIN_CONF
        ):
            self._continuous_shift_steps += 1
            self._shift_dx_total += int(transition["dx"])
            self._shift_steps += 1
        if bool(transition["changed"]):
            self._discrete_change_steps += 1
        action = pending.get("action")
        self._update_polarity(action, transition)
        kind = pending.get("kind")
        if kind == "probe":
            rec = self._make_repeat_record(pending, transition)
            base = rec["base_label"]
            if base not in self._base_order:
                self._base_order.append(base)
            self._repeat_records.setdefault(base, []).append(rec)
            self._awaiting_off.append(rec)
            evidence = {
                "label": str(pending.get("label", "")),
                "base_label": base,
                "changed": bool(transition["changed_frame"])
                if transition["changed_frame"] is not None
                else bool(transition["changed"]),
                "moved_fraction": float(transition["moved_fraction"]),
                "global_shift": [int(transition["dx"]), int(transition["dy"])],
                "localized_motion": bool(transition["localized_motion"]),
                "hud_delta": float(transition["hud_delta"]),
                "hud_deltas": dict(transition["hud_deltas"]),
                "classification": str(rec.get("preliminary", "unknown")),
            }
            self._probe_evidence.append(evidence)
            self._probe_scored += 1
            self._recompute_classifications()
            self._maybe_schedule_repeat(rec, pending)
        elif kind == "baseline":
            self._register_baseline(transition)
        elif kind == "arm":
            arm = str(pending.get("arm", ""))
            if arm in self._arm_reward_sums:
                self._arm_reward_sums[arm] += self._arm_reward(cur_info, transition)
        elif kind == "token":
            token = str(pending.get("token", ""))
            if token:
                self._token_reward_sums[token] = self._token_reward_sums.get(token, 0.0) + (
                    self._transition_reward(prev_info, cur_info, transition)
                )
        self._prev_error_norm = float(self._error_norm)

    def _arm_reward(self, cur_info: dict[str, Any], transition: dict[str, Any]) -> float:
        terminal = cur_info.get("terminal") is not None
        hud = float(np.clip(float(transition.get("hud_delta", 0.0)), -2.0, 2.0))
        alive = 0.0 if terminal else 1.0
        shaping = float(
            np.clip(-(float(self._error_norm) - float(self._prev_error_norm)), -0.2, 0.2)
        )
        target_miss = 0
        if self._target is not None:
            target_miss = int(self._target.get("misses", 0))
        miss_penalty = -0.1 if target_miss > 5 else 0.0
        return float(hud + 0.02 * alive - (1.0 if terminal else 0.0) + shaping + miss_penalty)

    def _maybe_schedule_repeat(self, rec: dict[str, Any], pending: dict[str, Any]) -> None:
        if self._confirm_mode:
            return
        base = rec["base_label"]
        records = self._repeat_records.get(base, [])
        if len(records) >= 2:
            return
        if not (rec.get("c1") and rec.get("c5")):
            return
        if any(s.get("base_label") == base for s in self._repeat_schedule):
            return
        axis = rec.get("axis", "x")
        due = int(self._act_count) + (6 if axis == "y" else 2)
        best = rec.get("best_event") or {}
        home_cy = None
        neg = best.get("neg_centroid")
        if neg is not None:
            home_cy = float(neg[1])
        self._repeat_schedule.append(
            {
                "base_label": base,
                "label": str(pending.get("label", "")),
                "action": pending.get("action"),
                "due_act": due,
                "axis": axis,
                "home_cy": home_cy,
                "first_bbox": best.get("bbox"),
                "first_velocity": rec.get("velocity", (0.0, 0.0)),
                "first_act": int(rec.get("act", self._act_count)),
            }
        )

    def _repeat_ready(self, sched: dict[str, Any]) -> bool:
        if int(self._act_count) < int(sched.get("due_act", 0)):
            return False
        if sched.get("axis") != "y":
            return True
        height, _width = self._frame_shape_work()
        home = sched.get("home_cy")
        first_bbox = sched.get("first_bbox")
        if home is None or first_bbox is None:
            return True
        if int(self._act_count) >= int(sched.get("due_act", 0)) + 4:
            return True
        for comp in self._last_fg_comps:
            bbox = comp["bbox"]
            overlap_x = max(0, min(bbox[2], first_bbox[2]) - max(bbox[0], first_bbox[0]))
            denom = max(1, min(bbox[2] - bbox[0], first_bbox[2] - first_bbox[0]))
            if overlap_x / denom > 0.3:
                cy = float(comp["centroid"][1])
                return bool(abs(cy - float(home)) <= max(4.0, 0.05 * height))
        return True

    def _update_probe_seconds_eff(self) -> None:
        if self._clock_deltas:
            median_period = float(np.median(np.asarray(self._clock_deltas[-5:], dtype=float)))
            eff = min(float(self.probe_seconds), max(0.6, 12.0 * median_period))
        else:
            eff = float(self.probe_seconds)
        self._probe_seconds_eff = float(max(0.0, eff))

    def _control_identified(self) -> bool:
        x_signs: set[int] = set()
        has_y = False
        for base in self._avatar_movers:
            entry = self._key_table.get(base)
            if entry is None:
                continue
            if entry.get("axis") == "x":
                x_signs.add(int(entry.get("sign", 0)))
            elif entry.get("axis") == "y":
                has_y = True
        if -1 in x_signs and 1 in x_signs:
            return True
        if has_y and not x_signs:
            return True
        return False

    def _maybe_finish_probe(
        self, info: dict[str, Any], now: float | None, transition: Any, hud_reset: bool
    ) -> bool:
        if self._phase != "probe":
            return False
        if info["hud"]:
            self._hud_seen = True
        if info["dom_state"] is not None:
            self._dom_seen = True
        # E1 terminal / hud reset downward
        if info["terminal"] is not None or hud_reset:
            self._snapshot_learned(info)
            self._snapshot_taken = True
            self._decide_mode()
            return True
        # E2 control identified + >=2 NOOP baselines
        if self._noop_baseline_count >= 2 and self._control_identified():
            self._decide_mode()
            return True
        # E3 frozen (only after a substantive probe: early no-change may
        # simply mean the probed keys are wrong, e.g. a mouse-driven game)
        if (
            self._frozen_streak >= 3
            and int(self._probe_acts) >= 11
            and int(self._probe_scored) >= 3
        ):
            self._recompute_classifications()
            if not self._avatar_movers and not self._provisional_movers:
                self._frozen_finished = True
            self._decide_mode()
            return True
        # clock deadline (self-limiting effective budget)
        elapsed_done = bool(
            now is not None
            and self._probe_started_at is not None
            and (now - self._probe_started_at) >= float(self._probe_seconds_eff)
        )
        if elapsed_done and self._probe_acts >= 2:
            self._decide_mode()
            return True
        # E5 decision backstop
        if self._probe_acts >= int(self._probe_decisions_max):
            if self._frozen_streak >= 3:
                self._recompute_classifications()
                if not self._avatar_movers and not self._provisional_movers:
                    self._frozen_finished = True
            self._decide_mode()
            return True
        return False

    def _decide_mode(self) -> None:
        was_probe = self._phase == "probe"
        self._recompute_classifications()
        if was_probe and (
            self._sustained_shift or float(self._inferred_scroll_dx) != 0.0 or self._scroll_evidence
        ):
            self._tracks = []
            self._cum_dx = 0
            self._cum_dy = 0
            self._target = None
            self._hazard_track = None
            self._hazard_eta = None
            self._bg_ring.clear()
            work_now = (self._last_info or {}).get("gray_work")
            if work_now is not None:
                for _ in range(16):
                    self._bg_ring.append(np.array(work_now, copy=True))
                self._bg_aligned = np.median(np.stack(list(self._bg_ring)), axis=0).astype(
                    np.float32
                )
            else:
                self._bg_aligned = None
        if (
            self._continuous_shift_steps >= 2
            or self._avatar_movers
            or self._provisional_movers
            or self._sustained_shift
        ):
            self._phase = "real_time"
        elif self._discrete_change_steps >= 1 or self._hud_seen or self._dom_seen:
            self._phase = "turn_based"
        else:
            self._phase = "turn_based"
        if self._probe_exit_act is None:
            self._probe_exit_act = int(self._act_count)
        if self._ctrl is None and self._key_table:
            entry = self._preferred_ctrl_entry(include_provisional=True)
            if entry is not None:
                self._init_ctrl_from_entry(entry)

    def _ensure_probe_queue(self) -> None:
        if self._probe_new_queue is not None:
            return
        vertical = bool(
            self._sustained_shift or float(self._inferred_scroll_dx) != 0.0 or self._scroll_evidence
        )
        pool = self._candidate_actions
        queue: list[dict[str, Any]] = []
        for base in _ordered_candidate_bases(vertical):
            action = pool.get(base)
            if action is None:
                continue
            if base.startswith("key:"):
                label, _b = _key_label(base[len("key:") :], TAP_MS)
            else:
                parts = base[len("mouse:") :].split(",")
                label, _b = _mouse_label(int(parts[0]), int(parts[1]), TAP_MS)
            queue.append({"label": label, "base_label": base, "action": action})
        self._probe_new_queue = queue
        self._probe_new_idx = 0

    def _is_probe_slot(self) -> bool:
        if self._confirm_mode:
            return True
        if self._in_reprobe:
            pos = int(self._probe_acts) - 1
            return pos % 2 == 0
        if int(self._probe_acts) <= 2:
            return True  # treatments below handle baselines separately
        pos = int(self._probe_acts) - 3
        if self._first_control_confirmed:
            return pos % 4 == 0
        return pos in (0, 1) or pos % 2 == 1

    def _choose_probe_entry(self) -> dict[str, Any] | None:
        for i, sched in enumerate(list(self._repeat_schedule)):
            if self._repeat_ready(sched):
                del self._repeat_schedule[i]
                return {
                    "label": sched.get("label", ""),
                    "base_label": sched.get("base_label", ""),
                    "action": sched.get("action"),
                }
        if self._confirm_mode:
            queue = self._probe_new_queue or []
            if self._probe_new_idx < len(queue):
                entry = queue[self._probe_new_idx]
                self._probe_new_idx += 1
                return entry
            return None
        self._ensure_probe_queue()
        queue = self._probe_new_queue or []
        if self._probe_new_idx < len(queue):
            entry = queue[self._probe_new_idx]
            self._probe_new_idx += 1
            return entry
        if self._repeat_schedule:
            sched = self._repeat_schedule.pop(0)
            return {
                "label": sched.get("label", ""),
                "base_label": sched.get("base_label", ""),
                "action": sched.get("action"),
            }
        return None

    def _next_probe_action(self, info: dict[str, Any]) -> Action:
        # initial NOOP baselines (skipped in confirm / re-probe modes)
        if not self._confirm_mode and not self._in_reprobe and int(self._probe_acts) <= 2:
            if int(self._probe_decisions_max) <= 2:
                self._decide_mode()
                if self._phase == "real_time":
                    return self._realtime_action(info)
                return self._turnbased_action(info)
            action: Action = KeyAction(keys=(), hold_ms=0)
            self._pending = {"kind": "baseline", "action": action}
            self._prev_info = info
            return action
        # E4 hazard imminent: suspend probing (do not advance cursor)
        hazard_eta = self._hazard_eta
        lead = self._jump_lead_base()
        if hazard_eta is not None and hazard_eta <= max(4, lead + 1):
            action = self._survival_action(info)
            kind = "baseline" if isinstance(action, KeyAction) and not action.keys else "survival"
            self._pending = {"kind": kind, "action": action}
            self._prev_info = info
            return action
        if not self._is_probe_slot():
            action = self._survival_action(info)
            kind = "baseline" if isinstance(action, KeyAction) and not action.keys else "survival"
            self._pending = {"kind": kind, "action": action}
            self._prev_info = info
            return action
        entry = self._choose_probe_entry()
        if entry is None or entry.get("action") is None:
            self._decide_mode()
            if self._phase == "real_time":
                return self._realtime_action(info)
            return self._turnbased_action(info)
        action = entry["action"]
        self._probe_slots += 1
        self._probe_cursor = int(self._probe_slots)
        self._pending = {
            "kind": "probe",
            "label": str(entry.get("label", "")),
            "base_label": str(entry.get("base_label", "")),
            "action": action,
        }
        self._prev_info = info
        return action

    def _survival_action(self, info: dict[str, Any]) -> Action:
        # confirmed/provisional vertical mover + closing hazard -> jump rule
        y_entry = self._y_mover_entry(-1) or self._y_mover_entry(1)
        if y_entry is not None and self._hazard_eta is not None:
            if float(self._hazard_eta) <= float(self._effective_lead("tap")):
                return self._jump_press("tap")
            # Known jump key but hazard not yet at the deadline: wait.
            # (Pressing early lands exactly as the hazard arrives.)
            return KeyAction(keys=(), hold_ms=0)
        x_entries = [e for e in self._key_table.values() if e.get("axis") == "x"]
        if (
            x_entries
            and self._ctrl is not None
            and (self._target is not None or self._hazard_track is not None)
        ):
            return self._servo_action("intercept", "tap", info)
        unconfirmed = self._unconfirmed_jump_action("tap")
        if unconfirmed is not None:
            return unconfirmed
        eta_now = self._hazard_eta_value()
        if eta_now is not None and float(eta_now) <= 3.0:
            track_id = 0
            if self._hazard_track is not None:
                try:
                    track_id = int(self._hazard_track.get("id", 0) or 0)
                except (TypeError, ValueError):
                    track_id = 0
            if track_id and self._jump_latch_track == track_id:
                return KeyAction(keys=(), hold_ms=0)
            best_base = self._best_excess_base()
            if best_base is not None:
                action = self._candidate_actions.get(best_base)
                if action is not None:
                    return action
        return KeyAction(keys=(), hold_ms=0)

    def _best_excess_base(self) -> str | None:
        best_base = None
        best_score = -1.0
        for base in self._base_order:
            records = self._repeat_records.get(base, [])
            if not records:
                continue
            score = float(records[-1].get("screen_excess", 0.0))
            if score > best_score:
                best_score = score
                best_base = base
        return best_base

    # -- snapshots / new life --------------------------------------------------

    def _snapshot_learned(self, info: dict[str, Any]) -> None:
        if not self._repeat_records and not self._classifications:
            return
        fp = self._fingerprint(info)
        speeds = {
            base: [float(e.get("speed_tap", 0.0)), float(e.get("speed_hold", 0.0))]
            for base, e in self._key_table.items()
        }
        ctrl_bbox = None
        if self._ctrl is not None:
            ctrl_bbox = tuple(int(v) for v in self._ctrl["bbox"])
        else:
            entry = self._preferred_ctrl_entry()
            if entry is not None and entry.get("bbox") is not None:
                ctrl_bbox = tuple(int(v) for v in entry["bbox"])
        self._snapshots[fp] = {
            "classifications": dict(self._classifications),
            "key_table": copy.deepcopy(self._key_table),
            "speeds": speeds,
            "controlled_bbox": ctrl_bbox,
            "forward_sign": int(self._forward_sign),
            "avatar_movers": list(self._avatar_movers),
            "repeat_records": copy.deepcopy(self._repeat_records),
            "base_order": list(self._base_order),
            "probe_evidence": copy.deepcopy(self._probe_evidence),
        }

    def _clear_learned(self) -> None:
        self._classifications = {}
        self._avatar_movers = []
        self._key_table = {}
        self._provisional_movers = []
        self._repeat_records = {}
        self._base_order = []
        self._probe_evidence = []
        self._probe_scored = 0
        self._avatar_direction = None
        self._first_control_confirmed = False
        self._baseline_events = []
        self._baseline_low_events = []
        self._baseline_masks = []
        self._noop_baseline_count = 0
        self._awaiting_off = []
        self._repeat_schedule = []
        self._ctrl_base = None
        self._jump_latch_track = None
        self._last_unconfirmed_jump_act = None

    def _enter_probe_fresh(self) -> None:
        self._phase = "probe"
        self._probe_decisions_max = min(int(self.probe_steps), 12)
        self._probe_acts = 0
        self._probe_slots = 0
        self._probe_cursor = 0
        self._probe_new_queue = None
        self._probe_new_idx = 0
        self._probe_started_at = None
        self._last_clock_t = None
        self._clock_deltas = []
        self._confirm_mode = False
        self._in_reprobe = False
        self._probe_exit_act = None
        self._ctrl = None
        self._ctrl_initialized = False
        self._forward_sign = 1

    def _enter_reprobe(self) -> None:
        self._phase = "probe"
        self._in_reprobe = True
        self._confirm_mode = False
        self._probe_decisions_max = 6
        self._probe_acts = 1
        self._probe_slots = 0
        self._probe_started_at = None
        self._last_clock_t = None
        self._clock_deltas = []
        pool = self._candidate_actions
        queue: list[dict[str, Any]] = []
        for base in _ordered_candidate_bases(bool(self._sustained_shift)):
            if base in self._repeat_records:
                continue
            action = pool.get(base)
            if action is None:
                continue
            if base.startswith("key:"):
                label, _b = _key_label(base[len("key:") :], TAP_MS)
            else:
                parts = base[len("mouse:") :].split(",")
                label, _b = _mouse_label(int(parts[0]), int(parts[1]), TAP_MS)
            queue.append({"label": label, "base_label": base, "action": action})
        self._probe_new_queue = queue
        self._probe_new_idx = 0
        self._probe_exit_act = None

    def _enter_confirm_probe(self) -> None:
        self._phase = "probe"
        self._confirm_mode = True
        self._in_reprobe = False
        self._probe_decisions_max = 6
        self._probe_acts = 0
        self._probe_slots = 0
        self._probe_started_at = None
        self._last_clock_t = None
        self._clock_deltas = []
        bases: list[str] = []
        for base in self._avatar_movers:
            if base not in bases:
                bases.append(base)
        for base in self._provisional_movers:
            if base not in bases:
                bases.append(base)
        queue: list[dict[str, Any]] = []
        for base in bases[:3]:
            action = self._candidate_actions.get(base)
            if action is None:
                continue
            if base.startswith("key:"):
                label, _b = _key_label(base[len("key:") :], TAP_MS)
            elif base.startswith("mouse:"):
                parts = base[len("mouse:") :].split(",")
                try:
                    label, _b = _mouse_label(int(parts[0]), int(parts[1]), TAP_MS)
                except Exception:
                    label = base + "@80"
            else:
                label = base + "@80"
            queue.append({"label": label, "base_label": base, "action": action})
        self._probe_new_queue = queue
        self._probe_new_idx = 0
        self._repeat_schedule = []
        self._probe_exit_act = None

    def _handle_new_life(self, info: dict[str, Any]) -> None:
        fp = self._fingerprint(info)
        if fp in self._snapshots:
            snap = self._snapshots[fp]
            self._classifications = dict(snap.get("classifications", {}))
            self._key_table = copy.deepcopy(snap.get("key_table", {}))
            self._avatar_movers = list(snap.get("avatar_movers", []))
            self._forward_sign = int(snap.get("forward_sign", 1))
            self._repeat_records = copy.deepcopy(snap.get("repeat_records", {}))
            self._base_order = list(snap.get("base_order", []))
            self._probe_evidence = copy.deepcopy(snap.get("probe_evidence", []))
            self._provisional_movers = [
                b for b, e in self._key_table.items() if e.get("provisional")
            ]
            self._ctrl_base = None
            self._jump_latch_track = None
            self._last_unconfirmed_jump_act = None
            self._enforce_key_table_invariant()
            # clear transient tracking state, keep learned bandit
            self._tracks = []
            self._bg_ring.clear()
            self._bg_aligned = None
            self._cum_dx = 0
            self._cum_dy = 0
            self._ctrl = None
            self._ctrl_initialized = False
            self._target = None
            self._hazard_track = None
            self._hazard_eta = None
            self._last_aim = None
            self._prev_error_norm = 0.0
            self._error_norm = 0.0
            self._restore_check_armed = True
            self._ctrl_home_y = None
            self._jump_start_act = None
            entry = self._preferred_ctrl_entry(include_provisional=True)
            if entry is not None:
                self._init_ctrl_from_entry(entry)
            if self._avatar_movers or self._provisional_movers or self._sustained_shift:
                self._phase = "real_time"
            else:
                self._phase = "turn_based"
            if self._probe_exit_act is None:
                self._probe_exit_act = int(self._act_count)
            return
        if self._snapshots:
            # fingerprint mismatch: discard snapshot, no cross-game leak
            self._snapshots = {}
            self._clear_learned()
            self._tracks = []
            self._bg_ring.clear()
            self._bg_aligned = None
            self._cum_dx = 0
            self._cum_dy = 0
            self._ctrl = None
            self._target = None
            self._hazard_track = None
            self._hazard_eta = None
            self._enter_probe_fresh()

    def _terminal_action(self) -> Action:
        if int(self._terminal_acts) < 2:
            return KeyAction(keys=(), hold_ms=0)
        if int(self._terminal_acts) % 4 != 2:
            return KeyAction(keys=(), hold_ms=0)
        candidates: list[Action] = []
        seen: set[str] = set()
        for base, cls in self._classifications.items():
            if cls == "board_changer":
                action = self._candidate_actions.get(base)
                if action is not None and base not in seen:
                    seen.add(base)
                    candidates.append(action)
        for key in ("Space", "Enter", "r", "R"):
            base = f"key:{key}"
            if base not in seen:
                seen.add(base)
                candidates.append(KeyAction(keys=(key,), hold_ms=TAP_MS))
        if not candidates:
            return KeyAction(keys=(), hold_ms=0)
        action = candidates[int(self._restart_idx) % len(candidates)]
        self._restart_idx += 1
        return action

    # -- real-time servo ---------------------------------------------------------

    def _responsive_bases(self) -> set[str]:
        return {
            base
            for base, classification in self._classifications.items()
            if classification in ("avatar_mover", "board_changer")
        }

    def _key_entries(self, axis: str, sign: int) -> list[tuple[str, dict[str, Any]]]:
        confirmed = []
        provisional = []
        for base, entry in self._key_table.items():
            if entry.get("axis") != axis or int(entry.get("sign", 0)) != int(sign):
                continue
            if entry.get("kind") != "key":
                continue
            if entry.get("provisional"):
                provisional.append((base, entry))
            else:
                confirmed.append((base, entry))
        return confirmed + provisional

    def _mouse_entries(self, axis: str, sign: int) -> list[tuple[str, dict[str, Any]]]:
        out = []
        for base, entry in self._key_table.items():
            if entry.get("axis") != axis or int(entry.get("sign", 0)) != int(sign):
                continue
            if entry.get("kind") != "mouse":
                continue
            out.append((base, entry))
        return out

    def _y_mover_entry(self, sign: int) -> tuple[str, dict[str, Any]] | None:
        entries = self._key_entries("y", int(sign))
        if entries:
            return entries[0]
        mice = self._mouse_entries("y", int(sign))
        return mice[0] if mice else None

    def _find_key_for_direction(self, sign: int) -> str | None:
        entries = self._key_entries("x", int(sign))
        if entries:
            return str(entries[0][1].get("key") or "")
        return None

    def _responsive_mouse(self, horizontal: bool) -> bool:
        axis = "x" if horizontal else "y"
        return any(
            e.get("axis") == axis and e.get("kind") == "mouse" for e in self._key_table.values()
        )

    def _jump_lead_base(self) -> float:
        return float(min(12.0, max(2.0, math.ceil(float(self._jump_airtime) / 2.0) + 1.0)))

    def _effective_lead(self, duration: str) -> float:
        lead = self._jump_lead_base()
        eff = lead - 1.0 if duration == "tap" else lead + 1.0
        return float(min(13.0, max(1.0, eff)))

    def _hazard_eta_value(self) -> float | None:
        if self._hazard_eta is not None:
            return float(self._hazard_eta)
        last = self._last_hazard or {}
        eta = last.get("eta_steps")
        if eta is not None:
            try:
                return float(eta)
            except (TypeError, ValueError):
                return None
        return None

    def _unconfirmed_jump_action(self, duration: str = "tap") -> Action | None:
        if self._y_mover_entry(-1) is not None or self._y_mover_entry(1) is not None:
            return None
        eta = self._hazard_eta_value()
        if eta is None:
            return None
        lead = float(self._effective_lead(duration))
        if eta > lead:
            return None
        track_id = 0
        if self._hazard_track is not None:
            try:
                track_id = int(self._hazard_track.get("id", 0) or 0)
            except (TypeError, ValueError):
                track_id = 0
        if not track_id and self._last_hazard is not None:
            try:
                track_id = int(self._last_hazard.get("track_id", 0) or 0)
            except (TypeError, ValueError):
                track_id = 0
        if track_id and self._jump_latch_track == track_id:
            return None
        cooldown = max(2, int(math.ceil(lead)))
        if self._last_unconfirmed_jump_act is not None:
            if int(self._act_count) - int(self._last_unconfirmed_jump_act) < cooldown:
                return None
        if self._ctrl is not None and self._ctrl_home_y is not None:
            height_f, _width_f = self._frame_shape_work()
            if abs(float(self._ctrl["y"]) - float(self._ctrl_home_y)) <= 0.05 * float(height_f):
                return None
        base = self._best_unconfirmed_vertical_base()
        action = self._candidate_actions.get(base)
        if action is None:
            if base == "key:W":
                action = KeyAction(keys=("W",), hold_ms=TAP_MS)
            elif base.startswith("key:"):
                action = KeyAction(keys=(base[len("key:") :],), hold_ms=TAP_MS)
            elif base.startswith("mouse:"):
                parts = base[len("mouse:") :].split(",")
                try:
                    action = MouseDelta(dx=int(parts[0]), dy=int(parts[1]), hold_ms=TAP_MS)
                except (ValueError, IndexError):
                    return None
            else:
                return None
        if track_id:
            self._jump_latch_track = track_id
        self._last_unconfirmed_jump_act = int(self._act_count)
        self._jump_start_act = int(self._act_count)
        return action

    def _jump_press(self, duration: str) -> Action:
        found = self._y_mover_entry(-1) or self._y_mover_entry(1)
        if found is None:
            return KeyAction(keys=(), hold_ms=0)
        self._jump_start_act = int(self._act_count)
        _base, entry = found
        hold_ms = TAP_MS if duration == "tap" else HOLD_MS
        if entry.get("kind") == "mouse":
            return MouseDelta(
                dx=int(entry.get("mouse_dx", 0)), dy=int(entry.get("mouse_dy", 0)), hold_ms=hold_ms
            )
        key = str(entry.get("key") or "Space")
        return KeyAction(keys=(key,), hold_ms=hold_ms)

    def _jump_action(self, duration: str, info: dict[str, Any]) -> Action:
        found = self._y_mover_entry(-1) or self._y_mover_entry(1)
        if found is None:
            unconfirmed = self._unconfirmed_jump_action(duration)
            if unconfirmed is not None:
                return unconfirmed
            return KeyAction(keys=(), hold_ms=0)
        ctrl = self._ctrl
        if ctrl is None:
            return KeyAction(keys=(), hold_ms=0)
        eta = self._hazard_eta
        if eta is None or float(eta) > float(self._effective_lead(duration)):
            return KeyAction(keys=(), hold_ms=0)
        height, _width = self._frame_shape_work()
        home = self._ctrl_home_y
        grounded = True
        if home is not None:
            grounded = bool(
                abs(float(ctrl["y"]) - float(home)) < 0.05 * height and abs(float(ctrl["vy"])) < 1.0
            )
        else:
            grounded = bool(abs(float(ctrl["vy"])) < 1.0)
        if not grounded:
            return KeyAction(keys=(), hold_ms=0)
        self._jump_start_act = int(self._act_count)
        return self._jump_press(duration)

    def _hold_for_error(
        self, abs_e: float, deadband: float, entry: dict[str, Any], duration: str
    ) -> int | None:
        if duration == "tap":
            speed = float(entry.get("speed_tap", 0.0))
            ref_ms = float(TAP_MS)
            cap = TAP_MS
        else:
            speed = float(entry.get("speed_hold", 0.0))
            ref_ms = float(HOLD_MS)
            cap = 150
        if speed <= 0:
            return TAP_MS if duration == "tap" else HOLD_MS
        b = speed / ref_ms
        if b <= 0:
            return TAP_MS if duration == "tap" else HOLD_MS
        raw = (float(abs_e) - float(deadband)) / b
        if raw < 40.0:
            return None
        return int(min(cap, max(40, int(round(raw)))))

    def _servo_action(
        self, family: str, duration: str, info: dict[str, Any] | None = None
    ) -> Action:
        if family == "hold":
            return KeyAction(keys=(), hold_ms=0)
        if family == "jump":
            return self._jump_action(duration, info or self._last_info or {})
        ctrl = self._ctrl
        if ctrl is None or int(ctrl.get("misses", 0)) > 10:
            return KeyAction(keys=(), hold_ms=0)
        axis = self._ctrl_axis()
        if axis is None:
            return KeyAction(keys=(), hold_ms=0)
        if axis == "y" and self._sustained_shift:
            # Runner: vertical control is the jump impulse, handled by
            # the jump family; do not servo toward the axis centre.
            return KeyAction(keys=(), hold_ms=0)
        aim = self._compute_aim(family, axis)
        if aim is None:
            return KeyAction(keys=(), hold_ms=0)
        size = self._ctrl_size_on_axis(axis)
        deadband = max(3.0, 0.35 * size)
        if self._target is None:
            deadband *= 1.5
        if family == "evade" and self._target is not None:
            t_pos = float(self._target["x"] if axis == "x" else self._target["y"])
            c_pos0 = float(ctrl["x"] if axis == "x" else ctrl["y"])
            deadband = max(deadband, 0.5 * abs(t_pos - c_pos0))
        c_pos = float(ctrl["x"] if axis == "x" else ctrl["y"])
        v_smooth = self._smoothed_ctrl_velocity(axis)

        def _entry_for(sign_val: int) -> tuple[str, dict[str, Any]] | None:
            keys_found = self._key_entries(axis, sign_val)
            if keys_found:
                return keys_found[0]
            mice_found = self._mouse_entries(axis, sign_val)
            if mice_found:
                return mice_found[0]
            return None

        def _press_disp(entry_val: dict[str, Any]) -> float:
            if duration == "tap":
                return float(entry_val.get("speed_tap", 0.0) or 0.0)
            disp_hold = float(entry_val.get("speed_hold", 0.0) or 0.0)
            if disp_hold > 0:
                return disp_hold
            return float(entry_val.get("speed_tap", 0.0) or 0.0)

        def _capped_lead(entry_val: dict[str, Any] | None) -> float:
            if entry_val is None:
                return 0.0
            disp = _press_disp(entry_val)
            if disp <= 0:
                return 0.0
            if v_smooth == 0.0:
                return 0.0
            mag = min(abs(v_smooth), disp)
            return mag if v_smooth > 0 else -mag

        prov_sign = 1 if float(aim) - (c_pos + v_smooth) > 0 else -1
        prov_entry = _entry_for(prov_sign)
        v_lead = _capped_lead(prov_entry[1] if prov_entry else None)
        e_px = float(aim) - (c_pos + v_lead)
        if abs(e_px) <= deadband:
            return KeyAction(keys=(), hold_ms=0)
        sign = 1 if e_px > 0 else -1
        chosen = _entry_for(sign)
        if chosen is not None and (prov_entry is None or chosen[0] != prov_entry[0]):
            v_lead2 = _capped_lead(chosen[1])
            e_px2 = float(aim) - (c_pos + v_lead2)
            if abs(e_px2) > deadband:
                e_px = e_px2
                sign = 1 if e_px > 0 else -1
                chosen = _entry_for(sign) or chosen
            else:
                return KeyAction(keys=(), hold_ms=0)
        key_entries = self._key_entries(axis, sign)
        if key_entries:
            _base, entry = key_entries[0]
            key = str(entry.get("key") or "")
            if not key:
                return KeyAction(keys=(), hold_ms=0)
            hold_ms = self._hold_for_error(abs(e_px), deadband, entry, duration)
            if hold_ms is None:
                hold_ms = TAP_MS
            return KeyAction(keys=(key,), hold_ms=int(hold_ms))
        mouse_entries = self._mouse_entries(axis, sign)
        if mouse_entries:
            _base, entry = mouse_entries[0]
            speed_tap = float(entry.get("speed_tap", 0.0))
            gain = (speed_tap / float(PROBE_MOUSE_PIXELS)) if speed_tap > 0 else 0.0
            if gain <= 0.01:
                gain = 0.1
            delta = int(np.clip(round(e_px / gain), -250, 250))
            if delta == 0:
                delta = 1 if e_px > 0 else -1
            hold_ms = TAP_MS if duration == "tap" else HOLD_MS
            if axis == "x":
                return MouseDelta(dx=delta, dy=0, hold_ms=hold_ms)
            return MouseDelta(dx=0, dy=delta, hold_ms=hold_ms)
        return KeyAction(keys=(), hold_ms=0)

    def _arm_to_action(self, arm_name: str, info: dict[str, Any] | None = None) -> Action:
        family, _, duration = arm_name.partition(":")
        if duration not in ("tap", "hold"):
            duration = "tap"
        return self._servo_action(family, duration, info)

    def _family_stats(self, family: str) -> tuple[float, float, int, float]:
        pulls = 0
        reward_sum = 0.0
        for arm in REALTIME_ARMS:
            if arm.partition(":")[0] == family:
                pulls += int(self._arm_counts.get(arm, 0))
                reward_sum += float(self._arm_reward_sums.get(arm, 0.0))
        prior = float(_FAMILY_PRIORS.get(family, 0.0))
        mean = (reward_sum + _PRIOR_N0 * prior) / (float(pulls) + _PRIOR_N0)
        return mean, reward_sum, pulls, prior

    def _arm_mean(self, arm: str) -> float:
        family = arm.partition(":")[0]
        prior = float(_FAMILY_PRIORS.get(family, 0.0))
        pulls = int(self._arm_counts.get(arm, 0))
        reward_sum = float(self._arm_reward_sums.get(arm, 0.0))
        return (reward_sum + _PRIOR_N0 * prior) / (float(pulls) + _PRIOR_N0)

    def _allowed_arms(self) -> list[str]:
        y_entry = self._y_mover_entry(-1) or self._y_mover_entry(1)
        # Imminent hazard: do not waste the deadline step exploring.
        eta_now = self._hazard_eta
        if (
            eta_now is not None
            and y_entry is not None
            and float(eta_now) <= float(self._effective_lead("tap"))
        ):
            return ["jump:tap", "jump:hold"]
        if eta_now is not None and float(eta_now) <= 2.0:
            x_entries = [e for e in self._key_table.values() if e.get("axis") == "x"]
            if x_entries:
                return ["intercept:tap", "intercept:hold"]
        if (
            y_entry is None
            and self._ctrl is not None
            and self._ctrl_axis() == "x"
            and self._target is not None
            and int(self._target.get("misses", 0)) <= 5
        ):
            x_entries = [e for e in self._key_table.values() if e.get("axis") == "x"]
            if x_entries:
                return ["intercept:tap", "intercept:hold"]
        jump_allowed = bool(
            y_entry is not None and self._hazard_eta is not None and float(self._hazard_eta) < 25.0
        )
        target_lost = self._target is None or int(self._target.get("misses", 0)) > 5
        arms: list[str] = []
        for arm in REALTIME_ARMS:
            family = arm.partition(":")[0]
            if family == "jump" and not jump_allowed:
                continue
            if target_lost and family != "intercept":
                continue
            arms.append(arm)
        return arms or list(REALTIME_ARMS)

    def _choose_arm(self) -> str:
        allowed = self._allowed_arms()
        total = int(sum(self._arm_counts.values()))
        logt = math.log(max(2, total + 1))
        ranked: list[tuple[float, str]] = []
        for arm in self._arm_order:
            if arm not in allowed:
                continue
            family = arm.partition(":")[0]
            fam_mean, _rs, fam_pulls, _prior = self._family_stats(family)
            arm_mean = self._arm_mean(arm)
            arm_pulls = int(self._arm_counts.get(arm, 0))
            score = (
                fam_mean
                + 0.3 * arm_mean
                + 1.0 * math.sqrt(logt / (float(fam_pulls) + _PRIOR_N0))
                + 0.3 * math.sqrt(logt / (float(arm_pulls) + _PRIOR_N0))
            )
            ranked.append((score, arm))
        if not ranked:
            return allowed[0] if allowed else REALTIME_ARMS[0]
        ranked.sort(key=lambda item: item[0], reverse=True)
        top_score = ranked[0][0]
        tied = [arm for score, arm in ranked if score >= top_score - 1e-12]
        # Real-time tracking stays greedy while it makes progress. Only a
        # stalled/looping controller gets a subtle epsilon-jitter, so crisp
        # 2D intercepts are not blurred by needless exploration.
        if self._stall_counter >= self.stall_steps and len(ranked) > 1:
            if self._rng.random() < _ARM_STALL_JITTER:
                # Subtle: only the best two arms compete, so a stalled loop
                # nudges sideways without destroying a working intercept.
                return self._rng.choice([ranked[0][1], ranked[1][1]])
        if len(tied) == 1:
            return tied[0]
        return self._rng.choice(tied)

    def _realtime_action(self, info: dict[str, Any]) -> Action:
        if self._y_mover_entry(-1) is None and self._y_mover_entry(1) is None:
            ctrl_axis_now = self._ctrl_axis() if self._ctrl is not None else None
            x_servo_available = bool(
                self._ctrl is not None
                and ctrl_axis_now == "x"
                and any(e.get("axis") == "x" for e in self._key_table.values())
            )
            if not x_servo_available:
                unconfirmed = self._unconfirmed_jump_action("tap")
                if unconfirmed is not None:
                    self._pending = {"kind": "survival", "action": unconfirmed}
                    self._prev_info = info
                    return unconfirmed
        arm = self._choose_arm()
        self._arm_counts[arm] += 1
        family, _, duration = arm.partition(":")
        action = self._servo_action(family, duration, info)
        self._pending = {"kind": "arm", "arm": arm, "action": action}
        self._prev_info = info
        return action

    # -- turn-based mode ---------------------------------------------------------

    def _fallback_tokens(self) -> tuple[str, ...]:
        tokens: list[str] = []
        for base in self._avatar_movers:
            if base.startswith("key:") and base not in tokens:
                tokens.append(base)
            elif base.startswith("mouse:") and base not in tokens:
                tokens.append(base)
        if tokens:
            return tuple(tokens)
        return ("key:ArrowLeft", "key:ArrowRight", "key:ArrowUp", "key:ArrowDown", "key:Space")

    def _choose_token(self, info: dict[str, Any], *, avoid: str | None = None) -> str:
        tokens = candidate_tokens(info["dom_state"])
        if not tokens:
            tokens = self._fallback_tokens()
        if avoid is not None:
            # A click that selected a piece (DOM/highlight change) must not be
            # repeated immediately: that would deselect the same square. Prefer
            # a distinct target, and a target the page marks as a legal
            # destination ("move here" in its accessible text) when one exists.
            tokens = tuple(token for token in tokens if token != avoid) or tokens
            elements = (info.get("dom_state") or {}).get("elements") or ()

            def is_legal_target(token: str) -> bool:
                rest = token[len("click:") :] if token.startswith("click:") else ""
                if not rest.isdigit() or int(rest) >= len(elements):
                    return False
                entry = elements[int(rest)]
                return (
                    isinstance(entry, Mapping) and "move here" in str(entry.get("text", "")).lower()
                )

            hinted = tuple(token for token in tokens if is_legal_target(token))
            if hinted:
                tokens = hinted
        # Per-state novelty resets whenever a click mutates the DOM, so a
        # turn-based page can loop over its first few elements forever. Sweep
        # every token once before re-picking a globally tried one.
        untried = tuple(token for token in tokens if self._token_counts.get(token, 0) == 0)
        if untried:
            tokens = untried
        state_key = str(info["state_key"])
        now = int(self._act_count)
        active_penalties = {
            token
            for (penalty_state, token), expiry in self._state_action_penalties.items()
            if penalty_state == state_key and expiry > now
        }
        self._state_visits[state_key] = self._state_visits.get(state_key, 0) + 1
        total_pulls = sum(self._token_counts.values())
        scores: list[float] = []
        for token in tokens:
            state_pulls = self._state_action_counts.get((state_key, token), 0)
            global_pulls = self._token_counts.get(token, 0)
            mean_reward = (
                self._token_reward_sums.get(token, 0.0) / float(global_pulls)
                if global_pulls
                else 0.0
            )
            ucb_bonus = (
                _UCB_C * math.sqrt(math.log(max(2, total_pulls)) / float(global_pulls))
                if global_pulls
                else 0.0
            )
            novelty = _NOVELTY_BONUS if state_pulls == 0 else 1.0 / (1.0 + state_pulls)
            score = mean_reward + ucb_bonus + novelty
            if token in active_penalties:
                # Multi-step cycle (A -> B -> A): cool this edge down so the
                # explorer opens a genuinely new branch instead of oscillating.
                score -= _CYCLE_PENALTY
            scores.append(score)
        chosen = softmax_choice(scores, temperature=_TOKEN_SOFTMAX_TEMPERATURE, rng=self._rng)
        best_token = tokens[chosen]
        self._state_action_counts[(state_key, best_token)] = (
            self._state_action_counts.get((state_key, best_token), 0) + 1
        )
        self._token_counts[best_token] = self._token_counts.get(best_token, 0) + 1
        if len(self._state_action_penalties) > 64:
            self._state_action_penalties = {
                key: expiry for key, expiry in self._state_action_penalties.items() if expiry > now
            }
        return best_token

    def _token_to_action(self, token: str, info: dict[str, Any]) -> Action:
        if token.startswith("mouse:"):
            parts = token[len("mouse:") :].split(",")
            if len(parts) == 2:
                try:
                    return MouseDelta(dx=int(parts[0]), dy=int(parts[1]), hold_ms=TAP_MS)
                except ValueError:
                    return KeyAction(keys=(), hold_ms=0)
            return KeyAction(keys=(), hold_ms=0)
        try:
            obs_like = {"dom_state": info["dom_state"], "frame": info["frame"]}
            return web_encoder(_ObsLike(obs_like), token)
        except Exception:
            if token.startswith("key:"):
                name = token[len("key:") :]
                if name and name == name.strip() and not any(c.isspace() or c == "," for c in name):
                    return KeyAction(keys=(name,), hold_ms=0)
            return KeyAction(keys=(), hold_ms=0)

    def _turnbased_action(self, info: dict[str, Any]) -> Action:
        pending = self._pending or {}
        transition = self._last_transition or {}
        state_key = str(info["state_key"])
        pending_state = pending.get("state_key")
        pending_token = pending.get("token")
        if (
            pending.get("kind") == "token"
            and isinstance(pending_state, str)
            and isinstance(pending_token, str)
            and state_key != pending_state
            and state_key in self._recent_states
        ):
            # A -> B -> A (or open -> close -> open): the edge that closed the
            # loop is cooled down the next time this state comes around.
            self._state_action_penalties[(pending_state, pending_token)] = (
                self._act_count + _CYCLE_COOLDOWN_STEPS
            )
        self._recent_states.append(state_key)
        avoid = None
        if pending.get("kind") == "token" and transition.get("changed"):
            avoid = pending.get("token")
        token = self._choose_token(info, avoid=avoid)
        action = self._token_to_action(token, info)
        self._pending = {
            "kind": "token",
            "token": token,
            "action": action,
            "state_key": state_key,
        }
        self._prev_info = info
        return action

    # -- diagnostics -------------------------------------------------------------

    def describe(self) -> dict[str, Any]:
        self._recompute_classifications()
        arm_details: dict[str, dict[str, Any]] = {}
        family_pulls: dict[str, int] = {}
        for arm in REALTIME_ARMS:
            pulls = int(self._arm_counts.get(arm, 0))
            reward_sum = float(self._arm_reward_sums.get(arm, 0.0))
            family = arm.partition(":")[0]
            family_pulls[family] = int(family_pulls.get(family, 0) + pulls)
            if pulls:
                total = sum(self._arm_counts.values())
                mean_reward = reward_sum / float(pulls)
                ucb_value: float | None = float(
                    mean_reward + _UCB_C * math.sqrt(math.log(max(2, total)) / float(pulls))
                )
            else:
                mean_reward = 0.0
                ucb_value = None
            arm_details[arm] = {
                "pulls": pulls,
                "count": pulls,
                "reward_sum": float(reward_sum),
                "mean_reward": float(mean_reward),
                "ucb": ucb_value,
            }
        evidence = []
        for entry in self._probe_evidence:
            final_cls = self._classifications.get(
                str(entry["base_label"]), str(entry["classification"])
            )
            evidence.append(
                {
                    "label": str(entry["label"]),
                    "base_label": str(entry["base_label"]),
                    "changed": bool(entry["changed"]),
                    "moved_fraction": float(entry["moved_fraction"]),
                    "global_shift": [int(entry["global_shift"][0]), int(entry["global_shift"][1])],
                    "localized_motion": bool(entry["localized_motion"]),
                    "hud_delta": float(entry["hud_delta"]),
                    "hud_deltas": {
                        str(key): float(value) for key, value in entry["hud_deltas"].items()
                    },
                    "classification": str(final_cls),
                }
            )
        token_details = {
            str(token): {
                "pulls": int(self._token_counts.get(token, 0)),
                "count": int(self._token_counts.get(token, 0)),
                "mean_reward": float(
                    self._token_reward_sums.get(token, 0.0)
                    / float(self._token_counts.get(token, 1))
                )
                if self._token_counts.get(token, 0)
                else 0.0,
                "reward_sum": float(self._token_reward_sums.get(token, 0.0)),
            }
            for token in sorted(set(self._token_counts) | set(self._token_reward_sums))
        }
        last_hazard = dict(self._last_hazard) if self._last_hazard is not None else None
        if last_hazard is not None:
            built = {
                "distance_px": float(last_hazard.get("distance_px", 0.0)),
                "approach_px_per_step": float(last_hazard.get("approach_px_per_step", 0.0)),
                "eta_steps": (
                    float(last_hazard["eta_steps"])
                    if last_hazard.get("eta_steps") is not None
                    else None
                ),
                "centroid_x": float(last_hazard.get("centroid_x", 0.0)),
                "centroid_y": float(last_hazard.get("centroid_y", 0.0)),
                "forward_band": [
                    float(last_hazard.get("forward_band", [0.0, 1.0])[0]),
                    float(last_hazard.get("forward_band", [0.0, 1.0])[1]),
                ],
                "global_dx": int(last_hazard.get("global_dx", 0)),
                "global_dy": int(last_hazard.get("global_dy", 0)),
            }
            if "track_id" in last_hazard:
                built["track_id"] = int(last_hazard["track_id"])
            last_hazard = built
        ocr_regions = []
        if self._last_info is not None:
            for entry in self._last_info.get("ocr_regions", []):
                center = entry.get("center")
                ocr_regions.append(
                    {
                        "text": str(entry.get("text", "")),
                        "confidence": (
                            float(entry["confidence"])
                            if entry.get("confidence") is not None
                            else None
                        ),
                        "center": (
                            [float(center[0]), float(center[1])] if center is not None else None
                        ),
                    }
                )
        phase = self._phase
        key_table_desc: dict[str, Any] = {}
        for base, entry in sorted(self._key_table.items()):
            key_table_desc[str(base)] = {
                "axis": str(entry.get("axis", "x")),
                "sign": int(entry.get("sign", 0)),
                "speed_tap": float(entry.get("speed_tap", 0.0)),
                "speed_hold": float(entry.get("speed_hold", 0.0)),
                "provisional": bool(entry.get("provisional", False)),
                "kind": str(entry.get("kind", "key")),
                "key": (str(entry["key"]) if entry.get("key") is not None else None),
                "bbox": (
                    [int(v) for v in entry["bbox"]] if entry.get("bbox") is not None else None
                ),
            }
        controlled_desc = None
        if self._ctrl is not None:
            controlled_desc = {
                "centroid": [float(self._ctrl["x"]), float(self._ctrl["y"])],
                "velocity": [float(self._ctrl["vx"]), float(self._ctrl["vy"])],
                "bbox": [int(v) for v in self._ctrl["bbox"]],
                "hits": int(self._ctrl.get("hits", 0)),
                "misses": int(self._ctrl.get("misses", 0)),
            }
        target_desc = None
        if self._target is not None:
            target_desc = {
                "id": int(self._target.get("id", 0)),
                "centroid": [float(self._target["x"]), float(self._target["y"])],
                "velocity": [float(self._target["vx"]), float(self._target["vy"])],
                "bbox": [int(v) for v in self._target["bbox"]],
                "hits": int(self._target.get("hits", 0)),
                "misses": int(self._target.get("misses", 0)),
            }
        tracks_desc = [
            {
                "id": int(t.get("id", 0)),
                "centroid": [float(t["x"]), float(t["y"])],
                "velocity": [float(t["vx"]), float(t["vy"])],
                "hits": int(t.get("hits", 0)),
                "misses": int(t.get("misses", 0)),
            }
            for t in self._tracks
        ]
        return {
            "phase": phase,
            "mode": phase,
            "is_probe": bool(phase == "probe"),
            "is_real_time": bool(phase == "real_time"),
            "is_turn_based": bool(phase == "turn_based"),
            "decided_mode": None if phase == "probe" else phase,
            "seed": self.seed,
            "act_count": int(self._act_count),
            "probe_scored": int(self._probe_scored),
            "probe_steps": int(self.probe_steps),
            "probe_seconds": float(self.probe_seconds),
            "probe_cursor": int(self._probe_cursor),
            "probe_evidence": evidence,
            "evidence": evidence,
            "classifications": {str(k): str(v) for k, v in self._classifications.items()},
            "candidate_classifications": {str(k): str(v) for k, v in self._classifications.items()},
            "avatar_movers": list(self._avatar_movers),
            "board_changers": [
                base for base, cls in self._classifications.items() if cls == "board_changer"
            ],
            "noop_like": [
                base for base, cls in self._classifications.items() if cls == "noop_like"
            ],
            "unknown_candidates": [
                base for base, cls in self._classifications.items() if cls == "unknown"
            ],
            "yaw_polarity": int(self._yaw_polarity),
            "pitch_polarity": int(self._pitch_polarity),
            "avatar_direction": (
                [int(self._avatar_direction[0]), int(self._avatar_direction[1])]
                if self._avatar_direction is not None
                else None
            ),
            "forward_sign": int(self._forward_sign),
            "continuous_shift_steps": int(self._continuous_shift_steps),
            "discrete_change_steps": int(self._discrete_change_steps),
            "nearest_hazard": last_hazard,
            "last_shift": (
                [
                    int(self._last_transition["dx"]),
                    int(self._last_transition["dy"]),
                ]
                if self._last_transition is not None
                else None
            ),
            "last_moved_fraction": (
                float(self._last_transition["moved_fraction"])
                if self._last_transition is not None
                else 0.0
            ),
            "last_hud": (
                {str(k): float(v) for k, v in self._last_info["hud"].items()}
                if self._last_info is not None
                else {}
            ),
            "bandit": {
                "arms": arm_details,
                "arm_order": list(self._arm_order),
                "families": {str(k): int(v) for k, v in family_pulls.items()},
                "total_pulls": int(sum(self._arm_counts.values())),
                "c": float(_UCB_C),
            },
            "arms": arm_details,
            "arm_counts": {arm: int(self._arm_counts.get(arm, 0)) for arm in REALTIME_ARMS},
            "bandit_counts": {arm: int(self._arm_counts.get(arm, 0)) for arm in REALTIME_ARMS},
            "ucb_counts": {arm: int(self._arm_counts.get(arm, 0)) for arm in REALTIME_ARMS},
            "family_counts": {str(k): int(v) for k, v in family_pulls.items()},
            "token_bandit": token_details,
            "state_visits": {str(k): int(v) for k, v in self._state_visits.items()},
            "visits": {str(k): int(v) for k, v in self._state_visits.items()},
            "states_visited": int(len(self._state_visits)),
            "recent_states": list(self._recent_states),
            "state_action_penalties": {
                f"{state}|{action}": int(expiry)
                for (state, action), expiry in sorted(self._state_action_penalties.items())
                if expiry > self._act_count
            },
            "stall_counter": int(self._stall_counter),
            "stall_count": int(self._stall_counter),
            "stall_threshold": int(self.stall_steps),
            "allow_vlm": bool(self.allow_vlm),
            "escalation_calls": int(self._escalation_calls),
            "ocr_texts": (
                [str(text) for text in self._last_info["ocr_texts"]]
                if self._last_info is not None
                else []
            ),
            "ocr_regions": ocr_regions,
            # new diagnostics (existing keys above preserved)
            "probe_acts": int(self._probe_acts),
            "probe_decisions_max": int(self._probe_decisions_max),
            "probe_seconds_eff": float(self._probe_seconds_eff),
            "probe_exit_act": (
                int(self._probe_exit_act) if self._probe_exit_act is not None else None
            ),
            "provisional_movers": list(self._provisional_movers),
            "key_table": key_table_desc,
            "controlled": controlled_desc,
            "controlled_bbox": (
                [int(v) for v in self._ctrl["bbox"]] if self._ctrl is not None else None
            ),
            "target": target_desc,
            "tracks": tracks_desc,
            "hazard_eta": (float(self._hazard_eta) if self._hazard_eta is not None else None),
            "sustained_shift": bool(self._sustained_shift),
            "median_dx": float(self._median_dx),
            "median_dy": float(self._median_dy),
            "cum_shift": [int(self._cum_dx), int(self._cum_dy)],
            "jump_airtime": float(self._jump_airtime),
            "jump_lead": float(self._jump_lead_base()),
            "frozen_streak": int(self._frozen_streak),
            "noop_baselines": int(self._noop_baseline_count),
        }


class _ObsLike:
    """Minimal observation view for the reused token encoder."""

    def __init__(self, parts: Mapping[str, Any]) -> None:
        self.dom_state = parts.get("dom_state")
        self.frame = parts.get("frame")
