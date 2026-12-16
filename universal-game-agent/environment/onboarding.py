"""Step-0 auto-onboarding for an unknown browser game.

The probe answers three generic questions before an agent plays:

* **Where is the playfield?** The largest visible canvas, else the largest
  game-like container, ignoring tiny, offscreen and ad/consent chrome.
* **Is the game turn-based or real-time?** Two NOOP checks 750 ms apart on
  the playfield crop: static means turn-based, moving means real-time.
* **Which action family works?** Keyboard keys, DOM clicks or a canvas grid,
  inferred from visible text and the DOM (an optional VLM hint may override).

It knows no game and imports no agent: the VLM hint is produced by the
caller, and the browser bridge supplies observation and input.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import numpy as np

from .game_env import GameEnv, KeyAction, Observation

MIN_PLAYFIELD_PX = 96
TEMPO_CHECK_MS = 750
TEMPO_CHECKS = 2
TEMPO_THRESHOLD = 1.5
DEFAULT_KEYS = ("ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Space", "Enter")
MAX_KEYS = 12
CANVAS_GRID = 4

_AD_HINT_RE = re.compile(
    r"(^|[-_ ])(ad|ads|advert|banner|sponsor|cookie|consent|modal|popup|footer|header|nav|menu|social)([-_ ]|$)",
    re.IGNORECASE,
)
_KEY_HINT_RE = re.compile(
    r"\b(arrow keys?|arrows|wasd|keyboard|space(?:bar)?|press (?:the )?[a-z]|use (?:the )?keys?)\b",
    re.IGNORECASE,
)
_CLICK_HINT_RE = re.compile(r"\b(click|tap|mouse|drag|swipe)\b", re.IGNORECASE)
_MOVE_COUNTER_RE = re.compile(r"\bmoves?\s*(?:count)?\s*[:=]?\s*(\d+)\b", re.IGNORECASE)

#: One JSON-serializable probe: filters chrome, scores candidates and
#: returns a stable selector plus the viewport-space bounding box.
PLAYFIELD_PROBE = r"""() => {
  const vw = window.innerWidth || 1;
  const vh = window.innerHeight || 1;
  const shown = (el) => {
    if (typeof el.checkVisibility === 'function' && !el.checkVisibility({ checkVisibilityCSS: true })) return false;
    const style = getComputedStyle(el);
    return style.display !== 'none' && style.visibility !== 'hidden'
      && style.visibility !== 'collapse' && style.opacity !== '0';
  };
  const AD = /(^|[-_ ])(ad|ads|advert|banner|sponsor|cookie|consent|modal|popup|footer|header|nav|menu|social)([-_ ]|$)/i;
  const GAME = /(game|board|play|canvas|grid|puzzle|stage|arena)/i;
  const label = (el) => [el.id, el.className, el.getAttribute('role') || '', el.getAttribute('aria-label') || ''].join(' ');
  const selectorFor = (el) => {
    if (el.id && document.querySelectorAll('#' + CSS.escape(el.id)).length === 1) return '#' + CSS.escape(el.id);
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1 && parts.length < 5) {
      if (node.id) { parts.unshift('#' + CSS.escape(node.id)); break; }
      let part = node.tagName.toLowerCase();
      const parent = node.parentElement;
      if (parent) {
        const siblings = Array.from(parent.children).filter((child) => child.tagName === node.tagName);
        if (siblings.length > 1) part += ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')';
      }
      parts.unshift(part);
      node = parent;
    }
    return parts.join(' > ');
  };
  let best = null;
  const candidates = document.querySelectorAll(
    'canvas, [role="application"], [tabindex], #game, #board, .game, .board, .grid, .game-container, .gameCanvas'
  );
  for (const el of candidates) {
    if (!shown(el)) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 96 || rect.height < 96) continue;
    if (rect.right <= 0 || rect.bottom <= 0 || rect.left >= vw || rect.top >= vh) continue;
    const text = label(el);
    if (AD.test(text)) continue;
    let score = rect.width * rect.height;
    if (el.tagName === 'CANVAS') score *= 3;
    if (GAME.test(text)) score *= 1.5;
    if (rect.top < 60) score *= 0.9;
    if (!best || score > best.score) {
      best = { score, el, rect, selector: selectorFor(el) };
    }
  }
  if (!best) return null;
  const rect = best.rect;
  const canvases = Array.from(document.querySelectorAll('canvas'))
    .filter(shown)
    .map((el) => {
      const r = el.getBoundingClientRect();
      return [r.left, r.top, r.width, r.height];
    });
  return {
    selector: best.selector,
    tag: best.el.tagName.toLowerCase(),
    id: String(best.el.id || ''),
    bbox: [rect.left, rect.top, rect.width, rect.height],
    canvases,
  };
}"""


class ActionFamily(str, Enum):
    """Initial action family inferred by the onboarding probe."""

    KEYS = "keys"
    DOM_CLICKS = "dom_clicks"
    CANVAS_GRID = "canvas_grid"


@dataclass(frozen=True)
class PlayfieldProbe:
    """The primary playable area in viewport coordinates."""

    selector: str
    bbox: tuple[float, float, float, float]
    tag: str = ""
    reason: str = ""
    canvases: tuple[tuple[float, float, float, float], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.selector, str) or not self.selector:
            raise ValueError("selector must be a non-empty string")
        if len(self.bbox) != 4 or self.bbox[2] <= 0 or self.bbox[3] <= 0:
            raise ValueError(f"bbox needs a positive area, got {self.bbox!r}")


@dataclass(frozen=True)
class ControlHints:
    """The action family and key set the agent should start with."""

    family: ActionFamily
    keys: tuple[str, ...] = DEFAULT_KEYS
    canvas_grid: int = CANVAS_GRID
    source: str = "heuristic"
    reason: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.family, ActionFamily):
            raise ValueError(f"family must be an ActionFamily, got {self.family!r}")
        keys = tuple(self.keys)
        for key in keys:
            if not isinstance(key, str) or not key:
                raise ValueError(f"keys must be non-empty strings, got {key!r}")
        object.__setattr__(self, "keys", keys)
        if isinstance(self.canvas_grid, bool) or not isinstance(self.canvas_grid, int):
            raise ValueError(f"canvas_grid must be an int, got {self.canvas_grid!r}")
        if self.canvas_grid < 1:
            raise ValueError(f"canvas_grid must be positive, got {self.canvas_grid!r}")


@dataclass(frozen=True)
class TempoReport:
    """Turn-based versus real-time, with the evidence window."""

    tempo: str  # "turn_based" | "real_time"
    deltas: tuple[float, ...]
    window_ms: int
    source: str  # "frame" | "dom"
    changed: bool

    def __post_init__(self) -> None:
        if self.tempo not in ("turn_based", "real_time"):
            raise ValueError(f"tempo must be turn_based or real_time, got {self.tempo!r}")


@dataclass(frozen=True)
class OnboardingReport:
    """Everything Step 0 learned about one page."""

    playfield: PlayfieldProbe | None
    focused: bool
    focus_mode: str
    controls: ControlHints
    tempo: TempoReport
    step0_moves_delta: int = 0
    notes: tuple[str, ...] = field(default_factory=tuple)
    ocr_text: tuple[str, ...] = ()


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if np.isfinite(number) else None


def _valid_box(value: Any) -> tuple[float, float, float, float] | None:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 4:
        return None
    numbers = tuple(_number(item) for item in value)
    if any(item is None for item in numbers):
        return None
    box = tuple(float(item) for item in numbers)  # type: ignore[arg-type]
    if box[2] <= 0 or box[3] <= 0:
        return None
    return box  # type: ignore[return-value]


def probe_playfield(env: GameEnv, *, abort: Any = None) -> PlayfieldProbe | None:
    """Run the DOM probe and return the chosen playfield, if any."""
    if abort is not None:
        abort.check()
    if not getattr(env, "supports_dom", False):
        return None
    driver = getattr(env, "driver", None)
    if driver is None or not callable(getattr(driver, "evaluate", None)):
        return None
    raw = driver.evaluate(PLAYFIELD_PROBE)
    if not isinstance(raw, Mapping):
        return None
    selector = raw.get("selector")
    bbox = _valid_box(raw.get("bbox"))
    if not isinstance(selector, str) or not selector or bbox is None:
        return None
    if bbox[2] < MIN_PLAYFIELD_PX or bbox[3] < MIN_PLAYFIELD_PX:
        return None
    canvases = []
    for entry in raw.get("canvases") or ():
        box = _valid_box(entry)
        if box is not None:
            canvases.append(box)
    return PlayfieldProbe(
        selector=selector,
        bbox=bbox,
        tag=str(raw.get("tag") or ""),
        reason="largest visible game-like area",
        canvases=tuple(canvases),
    )


def focus_playfield(env: GameEnv, probe: PlayfieldProbe) -> tuple[bool, str]:
    """Focus the playfield, preferring ``focus()`` over a pointer click.

    A canvas that refuses focus gets a corner click (4 px inside), never a
    centre click: the centre is usually a live tile or button.
    """
    if not getattr(env, "supports_dom", False):
        return False, "none"
    driver = getattr(env, "driver", None)
    if driver is None or not callable(getattr(driver, "evaluate", None)):
        return False, "none"
    expression = (
        "(() => { const el = document.querySelector("
        f"{json.dumps(probe.selector)}); "
        "if (!el) return {found: false, focused: false}; "
        "if (typeof el.focus === 'function') el.focus({preventScroll: true}); "
        "return {found: true, focused: document.activeElement === el}; })()"
    )
    result = driver.evaluate(expression)
    if isinstance(result, Mapping) and result.get("focused"):
        return True, "focus"
    if probe.tag != "canvas":
        return False, "none"
    box = driver.bounding_box(probe.selector)
    if box is None or box[2] <= 0 or box[3] <= 0:
        return False, "none"
    x = int(box[0] + min(4.0, max(1.0, box[2] / 2)))
    y = int(box[1] + min(4.0, max(1.0, box[3] / 2)))
    driver.click(x, y)
    return True, "canvas-corner-click"


def _frame_sample(frame: Any) -> np.ndarray | None:
    if frame is None:
        return None
    array = np.asarray(frame)
    if array.ndim not in (2, 3) or array.size == 0:
        return None
    sampled = array[::4, ::4]
    if sampled.ndim == 3:
        return np.asarray(sampled.mean(axis=2), dtype=float)
    return np.asarray(sampled, dtype=float)


def _mean_abs_diff(before: np.ndarray | None, after: np.ndarray | None) -> float | None:
    if before is None or after is None:
        return None
    if before.shape != after.shape:
        return float("inf")
    if before.size == 0:
        return 0.0
    return float(np.mean(np.abs(after - before)))


def _dom_fingerprint(dom_state: Any) -> str | None:
    if not isinstance(dom_state, Mapping):
        return None
    filtered = {key: value for key, value in dom_state.items() if key not in ("step", "ts_ms")}
    return json.dumps(filtered, sort_keys=True, default=repr)


def probe_tempo(
    env: GameEnv,
    *,
    checks: int = TEMPO_CHECKS,
    check_ms: int = TEMPO_CHECK_MS,
    threshold: float = TEMPO_THRESHOLD,
    abort: Any = None,
) -> TempoReport:
    """Two NOOP checks over ~1.5 s; moving frame means real-time.

    Level-1 Tetris gravity is 800 ms, so 2 x 750 ms guarantees at least one
    tick instead of racing a 1.0 s boundary.
    """
    if isinstance(checks, bool) or not isinstance(checks, int) or checks < 1:
        raise ValueError(f"checks must be a positive int, got {checks!r}")
    if isinstance(check_ms, bool) or not isinstance(check_ms, int) or check_ms < 1:
        raise ValueError(f"check_ms must be a positive int, got {check_ms!r}")
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
        raise ValueError(f"threshold must be a number, got {threshold!r}")
    if not np.isfinite(float(threshold)) or float(threshold) < 0:
        raise ValueError(f"threshold must be finite and non-negative, got {threshold!r}")

    baseline_obs = env.observe()
    baseline_frame = _frame_sample(baseline_obs.frame)
    baseline_dom = _dom_fingerprint(baseline_obs.dom_state)
    source = "frame" if baseline_frame is not None else "dom"
    deltas: list[float] = []
    changed = False
    for _ in range(checks):
        if abort is not None:
            abort.check()
        env.execute(KeyAction())
        env.wait(check_ms)
        obs = env.observe()
        if source == "frame":
            sample = _frame_sample(obs.frame)
            delta = _mean_abs_diff(baseline_frame, sample)
            if delta is None:
                delta = 0.0
            deltas.append(delta)
            if delta >= float(threshold):
                changed = True
            baseline_frame = sample
        else:
            fingerprint = _dom_fingerprint(obs.dom_state)
            differs = fingerprint != baseline_dom
            deltas.append(1.0 if differs else 0.0)
            changed = changed or differs
            baseline_dom = fingerprint
    return TempoReport(
        tempo="real_time" if changed else "turn_based",
        deltas=tuple(deltas),
        window_ms=checks * check_ms,
        source=source,
        changed=changed,
    )


def parse_control_hint(hint: Any) -> ControlHints | None:
    """Validate an optional VLM hint ({family, keys} or a short phrase)."""
    if hint is None:
        return None
    family_value: Any = None
    keys: Any = ()
    if isinstance(hint, Mapping):
        family_value = hint.get("family")
        keys = hint.get("keys") or ()
    elif isinstance(hint, str):
        lowered = hint.lower()
        if "click" in lowered or "tap" in lowered:
            family_value = ActionFamily.DOM_CLICKS.value
        elif "canvas" in lowered or "grid" in lowered:
            family_value = ActionFamily.CANVAS_GRID.value
        elif "key" in lowered or "arrow" in lowered or "wasd" in lowered:
            family_value = ActionFamily.KEYS.value
        keys = re.findall(r"\b(?:Arrow(?:Up|Down|Left|Right)|Space|Enter|[wasd])\b", hint)
    if family_value is None:
        return None
    try:
        family = ActionFamily(str(family_value).strip().lower())
    except ValueError:
        return None
    if isinstance(keys, str):
        keys = (keys,)
    if isinstance(keys, (str, bytes)) or not isinstance(keys, Sequence):
        keys = ()
    cleaned: list[str] = []
    for key in keys:
        if isinstance(key, str) and key and key not in cleaned:
            cleaned.append(key)
        if len(cleaned) >= MAX_KEYS:
            break
    return ControlHints(
        family=family,
        keys=tuple(cleaned),
        source="vlm",
        reason="validated VLM hint",
    )


def discover_controls(dom_state: Any, *, vlm_hint: Any = None) -> ControlHints:
    """Infer the initial action family from text/DOM, with an optional VLM hint."""
    hinted = parse_control_hint(vlm_hint)
    if hinted is not None:
        return hinted

    dom: Mapping[str, Any] = dom_state if isinstance(dom_state, Mapping) else {}
    text = " ".join(str(dom.get("text") or "").split())
    if not text:
        for key in ("labels", "elements"):
            entries = dom.get(key) or ()
            if isinstance(entries, Sequence) and not isinstance(entries, (str, bytes)):
                text += " " + " ".join(
                    str(entry.get("text") or "") for entry in entries if isinstance(entry, Mapping)
                )
    canvases = dom.get("canvases") or ()
    elements = dom.get("elements") or ()

    keys = list(DEFAULT_KEYS)
    if re.search(r"\bwasd\b", text, re.IGNORECASE):
        keys.extend(("w", "a", "s", "d"))

    if _KEY_HINT_RE.search(text):
        family = ActionFamily.KEYS
        reason = "text mentions keyboard controls"
    elif canvases:
        family = ActionFamily.CANVAS_GRID
        reason = "canvas present without keyboard text"
    elif elements and _CLICK_HINT_RE.search(text):
        family = ActionFamily.DOM_CLICKS
        reason = "clickable elements and click/tap text"
    elif elements:
        family = ActionFamily.DOM_CLICKS
        reason = "clickable elements present"
    else:
        family = ActionFamily.KEYS
        reason = "no canvas or clickable elements; keys are the safe default"
    deduped = tuple(dict.fromkeys(keys))
    return ControlHints(family=family, keys=deduped, reason=reason)


def _move_counter(dom_state: Any) -> int | None:
    if not isinstance(dom_state, Mapping):
        return None
    texts = [str(dom_state.get("text") or "")]
    for key in ("labels", "elements"):
        for entry in dom_state.get(key) or ():
            if isinstance(entry, Mapping):
                texts.append(str(entry.get("text") or ""))
    for text in texts:
        match = _MOVE_COUNTER_RE.search(text)
        if match is not None:
            return int(match.group(1))
    return None


def onboard(
    env: GameEnv,
    obs: Observation | None = None,
    *,
    vlm_hint: Any = None,
    tempo_checks: int = TEMPO_CHECKS,
    check_ms: int = TEMPO_CHECK_MS,
    threshold: float = TEMPO_THRESHOLD,
    probe_attempts: int = 5,
    probe_wait_ms: int = 400,
    ocr: Any = None,
    abort: Any = None,
    ocr_regions: Any = None,
) -> OnboardingReport:
    """Run the full Step-0 probe on an already-reset environment.

    The playfield probe retries briefly: WASM/canvas games often finish
    loading a second or two after ``goto`` returns.
    """
    if (
        isinstance(probe_attempts, bool)
        or not isinstance(probe_attempts, int)
        or probe_attempts < 1
    ):
        raise ValueError(f"probe_attempts must be a positive int, got {probe_attempts!r}")
    if isinstance(probe_wait_ms, bool) or not isinstance(probe_wait_ms, int) or probe_wait_ms < 0:
        raise ValueError(f"probe_wait_ms must be a non-negative int, got {probe_wait_ms!r}")
    if obs is None:
        obs = env.observe()
    notes: list[str] = []
    moves_before = _move_counter(obs.dom_state)

    playfield = probe_playfield(env, abort=abort)
    attempts = 1
    while playfield is None and attempts < probe_attempts and getattr(env, "supports_dom", False):
        env.wait(probe_wait_ms)
        playfield = probe_playfield(env, abort=abort)
        attempts += 1
    if playfield is None:
        notes.append("no playfield found; using the full viewport")
    else:
        env.observation_bbox = playfield.bbox
        scroll_into_view = getattr(env, "scroll_into_view", None)
        if callable(scroll_into_view):
            scrolled = scroll_into_view(playfield.selector)
            if scrolled is not None:
                if scrolled != playfield.bbox:
                    notes.append("playfield scrolled into view")
                playfield = PlayfieldProbe(
                    selector=playfield.selector,
                    bbox=scrolled,
                    tag=playfield.tag,
                    reason=playfield.reason,
                    canvases=playfield.canvases,
                )
                env.observation_bbox = scrolled
        # Refresh the snapshot after any scroll so element coordinates and the
        # move counter describe the settled page, not the pre-scroll layout.
        obs = env.observe()
        if attempts > 1:
            notes.append(f"playfield appeared after {attempts} probes")

    if abort is not None:
        abort.check()
    focused = False
    focus_mode = "none"
    if playfield is not None:
        focused, focus_mode = focus_playfield(env, playfield)
        if focused:
            obs = env.observe()
        if focus_mode == "canvas-corner-click":
            notes.append("canvas needed a corner click for keyboard focus")
    if abort is not None:
        abort.check()

    moves_after = _move_counter(obs.dom_state)
    step0_delta = 0
    if moves_before is not None and moves_after is not None:
        step0_delta = max(0, moves_after - moves_before)
        if step0_delta:
            notes.append(f"focus may have moved the game: moves +{step0_delta}")

    # ``ocr_regions`` is accepted for callers that pre-compute regions; the
    # default flow below only uses the ``ocr`` callable.
    _ = ocr_regions
    ocr_text: tuple[str, ...] = ()
    controls_state: Any = obs.dom_state
    if ocr is not None and obs.dom_state is None and getattr(obs, "frame", None) is not None:
        regions = ocr(obs.frame)
        if regions:
            lines = []
            for region in regions:
                text = getattr(region, "text", region)
                if isinstance(text, str) and text.strip():
                    lines.append(text)
            ocr_text = tuple(lines)
            controls_state = {"text": " ".join(ocr_text)}

    controls = discover_controls(controls_state, vlm_hint=vlm_hint)
    tempo = probe_tempo(
        env, checks=tempo_checks, check_ms=check_ms, threshold=threshold, abort=abort
    )
    return OnboardingReport(
        playfield=playfield,
        focused=focused,
        focus_mode=focus_mode,
        controls=controls,
        tempo=tempo,
        step0_moves_delta=step0_delta,
        notes=tuple(notes),
        ocr_text=ocr_text,
    )
