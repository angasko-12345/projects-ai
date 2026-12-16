"""Shared Playwright browser-game bridge.

The bridge owns browser mechanics only: open a page, read pixels and/or a
DOM/state snapshot, and execute normalized actions. It knows no game and
imports no agent -- game adapters (``environment.browser_chess``) and
agents (``agent.slow_planner``) sit on either side of it.

Playwright is optional and imported lazily. Importing this module never
needs it; constructing a live environment without a usable browser raises
:class:`BrowserUnavailableError` with an install hint. Tests inject a
:class:`BrowserDriver` fake instead of launching anything.

Observations carry the raw frame (uint8 HxWx3 RGB) and/or a JSON-like DOM
snapshot. Actions are normalized click sequences or keyboard actions, so
an agent never touches Playwright and the same action type works for
Tier 1 planners and Tier 2 pixel policies.
"""

from __future__ import annotations

import importlib.util
import json
import os
import struct
import sys
import time
import zlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import numpy as np


class BrowserUnavailableError(RuntimeError):
    """Playwright or a usable browser binary is missing."""


class BrowserStateError(RuntimeError):
    """The page does not expose the state the bridge was asked to read."""


# -- observation -----------------------------------------------------------
def _validate_frame(frame: np.ndarray) -> np.ndarray:
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.shape[2] != 3:
        raise ValueError(
            f"frame must be an HxWx3 ndarray, got {type(frame)} {getattr(frame, 'shape', None)}"
        )
    if frame.dtype != np.uint8:
        raise ValueError(f"frame must be uint8, got {frame.dtype}")
    if frame.shape[0] <= 0 or frame.shape[1] <= 0:
        raise ValueError(f"frame must be non-empty, got {frame.shape}")
    return frame


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


@dataclass(frozen=True)
class Observation:
    """One page observation.

    ``frame`` is the rendered pixels (or the ``selector`` crop); it is
    ``None`` when pixel capture is off. ``dom_state`` is whatever the
    configured extractor returned; it is ``None`` when DOM extraction is
    off. ``ts_ms`` is a monotonic timestamp in milliseconds.
    """

    frame: np.ndarray | None = None
    dom_state: Mapping[str, Any] | None = None
    url: str = ""
    step: int = 0
    ts_ms: float = 0.0

    def __post_init__(self) -> None:
        if self.frame is not None:
            _validate_frame(self.frame)
        if self.dom_state is not None and not isinstance(self.dom_state, Mapping):
            raise ValueError(f"dom_state must be a mapping or None, got {type(self.dom_state)}")
        if not _is_int(self.step) or self.step < 0:
            raise ValueError(f"step must be a non-negative int, got {self.step!r}")
        if not _is_number(self.ts_ms) or self.ts_ms < 0:
            raise ValueError(f"ts_ms must be a non-negative number, got {self.ts_ms!r}")


# -- default DOM extractor ---------------------------------------------------
# Self-contained JS for ``page.evaluate``: a capped, JSON-serializable page
# snapshot with viewport-normalized coordinates.
DEFAULT_DOM_EXTRACTOR = r"""() => {
  const collapse = (value, max) => String(value ?? '').replace(/\s+/g, ' ').trim().slice(0, max);
  const round4 = (value) => Math.round(value * 10000) / 10000;
  const clamp01 = (value) => Math.min(1, Math.max(0, value));
  const width = window.innerWidth || 1;
  const height = window.innerHeight || 1;
  const normX = (value) => clamp01(round4(value / width));
  const normY = (value) => clamp01(round4(value / height));
  const shown = (el) => {
    const hasCheck = typeof el.checkVisibility === 'function';
    if (hasCheck && !el.checkVisibility({ checkVisibilityCSS: true })) return false;
    for (let node = el; node && node.nodeType === 1; node = node.parentElement) {
      const style = window.getComputedStyle(node);
      if (style.opacity === '0') return false;
      if (!hasCheck && (style.display === 'none' || style.visibility === 'hidden' || style.visibility === 'collapse')) return false;
    }
    return true;
  };
  const visibleRect = (el) => {
    const rect = el.getBoundingClientRect();
    const inView = rect.width > 0 && rect.height > 0 && rect.right > 0 && rect.bottom > 0 && rect.left < width && rect.top < height;
    return { rect, visible: shown(el) && inView };
  };
  const centre = (rect) => ({ x: normX(rect.left + rect.width / 2), y: normY(rect.top + rect.height / 2) });
  const title = collapse(document.title || '', 200);
  const url = String(location.href || '').slice(0, 500);
  const visibleText = () => {
    const parts = [];
    let total = 0;
    const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node && total < 4000; node = walker.nextNode()) {
      const value = (node.textContent || '').trim();
      const parent = node.parentElement;
      if (!value || !parent || !shown(parent)) continue;
      parts.push(value);
      total += value.length + 1;
    }
    return parts.join(' ');
  };
  const text = collapse(visibleText(), 4000);
  const playfield = (() => {
    let best = null;
    const candidates = 'canvas, [role="application"], #board, .board, #game, .game, .game-container, .playfield, [class*="board" i], [class*="playfield" i]';
    for (const el of document.querySelectorAll(candidates)) {
      if (!shown(el)) continue;
      const rect = el.getBoundingClientRect();
      if (rect.width < 96 || rect.height < 96) continue;
      if (rect.right <= 0 || rect.bottom <= 0 || rect.left >= width || rect.top >= height) continue;
      const score = rect.width * rect.height * (el.tagName === 'CANVAS' ? 3 : 1);
      if (!best || score > best.score) best = { score, rect };
    }
    return best ? best.rect : null;
  })();
  const inPlayfield = (rect) => {
    if (!playfield) return false;
    const cx = rect.left + rect.width / 2;
    const cy = rect.top + rect.height / 2;
    return cx >= playfield.left && cx <= playfield.right && cy >= playfield.top && cy <= playfield.bottom;
  };
  const elements = [];
  const insidePlayfield = [];
  const outsidePlayfield = [];
  const actionable = 'a[href], button, input, select, textarea, [role="button"], [role="link"], [onclick], canvas';
  const seenElements = new Set();
  for (const el of document.querySelectorAll(actionable)) {
    if (seenElements.has(el)) continue;
    seenElements.add(el);
    const { rect, visible } = visibleRect(el);
    if (!visible) continue;
    const pos = centre(rect);
    const entry = {
      tag: String(el.tagName || '').toLowerCase(),
      role: el.getAttribute('role') || '',
      text: collapse(el.getAttribute('aria-label') || el.innerText || el.title || el.value || el.getAttribute('placeholder') || el.getAttribute('data-s') || '', 120),
      id: String(el.id || '').slice(0, 80),
      x: pos.x,
      y: pos.y,
    };
    (inPlayfield(rect) ? insidePlayfield : outsidePlayfield).push(entry);
  }
  const ELEMENT_CAP = 128;
  for (const entry of insidePlayfield) {
    if (elements.length >= ELEMENT_CAP) break;
    elements.push(entry);
  }
  for (const entry of outsidePlayfield) {
    if (elements.length >= ELEMENT_CAP) break;
    elements.push(entry);
  }
  const labels = [];
  const seenLabels = new Set();
  for (const el of document.querySelectorAll('*')) {
    if (labels.length >= 80) break;
    let own = '';
    for (const node of el.childNodes) {
      if (node.nodeType === 3) own += node.textContent || '';
    }
    const trimmed = own.trim();
    if (trimmed.length < 1 || trimmed.length > 60) continue;
    const { rect, visible } = visibleRect(el);
    if (!visible) continue;
    const pos = centre(rect);
    const labelText = collapse(trimmed, 60);
    const key = labelText + '|' + pos.x + '|' + pos.y;
    if (seenLabels.has(key)) continue;
    seenLabels.add(key);
    labels.push({ text: labelText, x: pos.x, y: pos.y });
  }
  const inputs = [];
  for (const el of document.querySelectorAll('input, select, textarea')) {
    if (inputs.length >= 20) break;
    const { rect, visible } = visibleRect(el);
    if (!visible) continue;
    const pos = centre(rect);
    inputs.push({
      type: collapse(el.getAttribute('type') || el.type || el.tagName.toLowerCase(), 80),
      name: String(el.name || '').slice(0, 80),
      id: String(el.id || '').slice(0, 80),
      x: pos.x,
      y: pos.y,
    });
  }
  const canvases = [];
  for (const el of document.querySelectorAll('canvas')) {
    if (canvases.length >= 10) break;
    const { rect, visible } = visibleRect(el);
    if (!visible) continue;
    canvases.push([normX(rect.left), normY(rect.top), normX(rect.width), normY(rect.height)]);
  }
  const dialogs = [];
  const dialogSelector = '[role="dialog"], dialog[open], [class*="cookie" i], [id*="cookie" i], [class*="consent" i], [id*="consent" i], [class*="modal" i], [class*="overlay" i]';
  for (const el of document.querySelectorAll(dialogSelector)) {
    if (dialogs.length >= 10) break;
    const { visible } = visibleRect(el);
    if (!visible) continue;
    dialogs.push({
      text: collapse(el.innerText || el.textContent || '', 200),
      selector: el.id ? '#' + String(el.id) : String(el.tagName || '').toLowerCase(),
    });
  }
  return { title, url, text, elements, labels, inputs, canvases, dialogs };
}"""


# -- actions ---------------------------------------------------------------
BUTTONS = ("left", "right", "middle")


@dataclass(frozen=True)
class Click:
    """One mouse click at normalized viewport coordinates."""

    x: float
    y: float
    button: str = "left"
    delay_ms: int = 0

    def __post_init__(self) -> None:
        for name, value in (("x", self.x), ("y", self.y)):
            if not _is_number(value) or not 0.0 <= float(value) <= 1.0:
                raise ValueError(f"{name} must be a number in [0, 1], got {value!r}")
        if self.button not in BUTTONS:
            raise ValueError(f"button must be one of {BUTTONS}, got {self.button!r}")
        if not _is_int(self.delay_ms) or self.delay_ms < 0:
            raise ValueError(f"delay_ms must be a non-negative int, got {self.delay_ms!r}")


@dataclass(frozen=True)
class ClickSequence:
    """Ordered clicks; ``settle_ms`` waits once after the last one."""

    clicks: tuple[Click, ...] = ()
    settle_ms: int = 0

    def __post_init__(self) -> None:
        clicks = tuple(self.clicks)
        for click in clicks:
            if not isinstance(click, Click):
                raise ValueError(f"clicks must contain Click values, got {type(click)}")
        object.__setattr__(self, "clicks", clicks)
        if not _is_int(self.settle_ms) or self.settle_ms < 0:
            raise ValueError(f"settle_ms must be a non-negative int, got {self.settle_ms!r}")


@dataclass(frozen=True)
class KeyAction:
    """Press keys in order, hold, release in reverse.

    ``keys=()`` is a valid NOOP: it presses nothing and is never rejected.
    Keys are Playwright key names (``"a"``, ``"Enter"``, ``"ArrowLeft"``,
    ``"Control"``).
    """

    keys: tuple[str, ...] = ()
    hold_ms: int = 0

    def __post_init__(self) -> None:
        keys = tuple(self.keys)
        for key in keys:
            if not isinstance(key, str) or not key:
                raise ValueError(f"keys must be non-empty strings, got {key!r}")
        object.__setattr__(self, "keys", keys)
        if not _is_int(self.hold_ms) or self.hold_ms < 0:
            raise ValueError(f"hold_ms must be a non-negative int, got {self.hold_ms!r}")


@dataclass(frozen=True)
class MouseDrag:
    """Press, move and release the mouse between two normalized points.

    Coordinates use the same play-area frame as :class:`Click`. ``steps``
    is the number of intermediate moves Playwright interpolates, and
    ``hold_ms`` waits after the press before moving.
    """

    start_x: float
    start_y: float
    end_x: float
    end_y: float
    button: str = "left"
    steps: int = 10
    hold_ms: int = 0

    def __post_init__(self) -> None:
        for name, value in (
            ("start_x", self.start_x),
            ("start_y", self.start_y),
            ("end_x", self.end_x),
            ("end_y", self.end_y),
        ):
            if not _is_number(value) or not 0.0 <= float(value) <= 1.0:
                raise ValueError(f"{name} must be a number in [0, 1], got {value!r}")
        if self.button not in BUTTONS:
            raise ValueError(f"button must be one of {BUTTONS}, got {self.button!r}")
        if not _is_int(self.steps) or self.steps < 1:
            raise ValueError(f"steps must be a positive int, got {self.steps!r}")
        if not _is_int(self.hold_ms) or self.hold_ms < 0:
            raise ValueError(f"hold_ms must be a non-negative int, got {self.hold_ms!r}")


@dataclass(frozen=True)
class MouseDelta:
    """Relative pointer motion in viewport pixels, buttons pressed for the move."""

    dx: int = 0
    dy: int = 0
    buttons: tuple[str, ...] = ()
    hold_ms: int = 0

    def __post_init__(self) -> None:
        for name, value in (("dx", self.dx), ("dy", self.dy)):
            if not _is_int(value):
                raise ValueError(f"{name} must be an int, got {value!r}")
        if isinstance(self.buttons, (str, bytes)) or not isinstance(self.buttons, Sequence):
            raise ValueError(f"buttons must be a sequence of button names, got {self.buttons!r}")
        buttons = tuple(self.buttons)
        for button in buttons:
            if button not in BUTTONS:
                raise ValueError(f"buttons must be in {BUTTONS}, got {button!r}")
        object.__setattr__(self, "buttons", tuple(dict.fromkeys(buttons)))
        if not _is_int(self.hold_ms) or self.hold_ms < 0:
            raise ValueError(f"hold_ms must be a non-negative int, got {self.hold_ms!r}")


@dataclass(frozen=True)
class ScrollAction:
    """Scroll by ``(dx, dy)`` pixels, optionally at a normalized point."""

    dx: int = 0
    dy: int = 0
    x: float | None = None
    y: float | None = None
    settle_ms: int = 0

    def __post_init__(self) -> None:
        for name, value in (("dx", self.dx), ("dy", self.dy)):
            if not _is_int(value):
                raise ValueError(f"{name} must be an int, got {value!r}")
        for name, value in (("x", self.x), ("y", self.y)):
            if value is not None and (not _is_number(value) or not 0.0 <= float(value) <= 1.0):
                raise ValueError(f"{name} must be a number in [0, 1] or None, got {value!r}")
        if (self.x is None) != (self.y is None):
            raise ValueError("x and y must be set together")
        if not _is_int(self.settle_ms) or self.settle_ms < 0:
            raise ValueError(f"settle_ms must be a non-negative int, got {self.settle_ms!r}")


Action = ClickSequence | KeyAction | MouseDrag | ScrollAction | MouseDelta
NOOP = KeyAction()


# -- driver protocol -------------------------------------------------------
class BrowserDriver(Protocol):
    """The narrow slice of a browser the bridge needs (fakeable in tests)."""

    @property
    def url(self) -> str: ...

    def goto(self, url: str) -> None: ...

    def screenshot(self) -> np.ndarray: ...

    def evaluate(self, expression: str) -> Any: ...

    def click(self, x: int, y: int, button: str = "left") -> None: ...

    def mouse_down(self, x: int, y: int, button: str = "left") -> None: ...

    def mouse_move(self, x: int, y: int, steps: int = 1) -> None: ...

    def mouse_up(self, button: str = "left") -> None: ...

    def wheel(self, dx: int, dy: int) -> None: ...

    def key_down(self, key: str) -> None: ...

    def key_up(self, key: str) -> None: ...

    def wait(self, milliseconds: int) -> None: ...

    def bounding_box(self, selector: str) -> tuple[float, float, float, float] | None: ...

    def expose_function(self, name: str, callback: Callable[..., Any]) -> None: ...

    def add_init_script(self, script: str) -> None: ...

    def close(self) -> None: ...


# -- optional dependency ---------------------------------------------------
def playwright_available() -> bool:
    """True when the optional Playwright package can be imported."""
    return importlib.util.find_spec("playwright") is not None


def _load_playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - exercised by patching in tests
        raise BrowserUnavailableError(
            "Playwright is not installed: python -m pip install -r requirements-browser.txt"
        ) from exc
    return sync_playwright


#: Install locations Playwright or a system browser may use. Checked
#: without launching anything so tests can skip cheaply.
_KNOWN_BROWSER_PATHS = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "/usr/bin/microsoft-edge",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
)


def _browser_cache_roots() -> list[Path]:
    configured = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if configured:
        return [Path(configured)]
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        return [Path(local) / "ms-playwright"] if local else []
    if sys.platform == "darwin":
        return [Path.home() / "Library" / "Caches" / "ms-playwright"]
    return [Path.home() / ".cache" / "ms-playwright"]


def _chromium_executable_parts() -> tuple[str, ...]:
    if os.name == "nt":
        return ("chrome-win64/chrome.exe", "chrome-win/chrome.exe")
    if sys.platform == "darwin":
        return ("chrome-mac/Chromium.app/Contents/MacOS/Chromium",)
    return ("chrome-linux/chrome", "chrome-linux64/chrome")


def _has_playwright_chromium() -> bool:
    """Look for a chromium build with an actual executable, not just a dir."""
    parts = _chromium_executable_parts()
    for root in _browser_cache_roots():
        if not root.is_dir():
            continue
        for entry in root.glob("chromium-*"):
            if any((entry / part).is_file() for part in parts):
                return True
    return False


def browser_available() -> bool:
    """Cheap, launch-free check for Playwright plus some usable browser."""
    if not playwright_available():
        return False
    if _has_playwright_chromium():
        return True
    return any(Path(path).is_file() for path in _KNOWN_BROWSER_PATHS)


def launch_attempts(
    *,
    chromium_exists: bool,
    channel: str | None = None,
    executable_path: str | None = None,
) -> list[dict[str, str]]:
    """Ordered launch options: explicit choice, bundled Chromium, then channels."""
    candidates: list[dict[str, str]] = []
    if executable_path:
        candidates.append({"executable_path": executable_path})
    if channel:
        candidates.append({"channel": channel})
    if chromium_exists:
        candidates.append({})
    for name in ("msedge", "chrome"):
        candidates.append({"channel": name})
    seen: set[tuple[tuple[str, str], ...]] = set()
    ordered: list[dict[str, str]] = []
    for options in candidates:
        key = tuple(sorted(options.items()))
        if key not in seen:
            seen.add(key)
            ordered.append(options)
    return ordered


# -- PNG decoding ----------------------------------------------------------
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _png_chunks(data: bytes):
    if not data.startswith(_PNG_SIGNATURE):
        raise ValueError("not a PNG")
    position = len(_PNG_SIGNATURE)
    while position + 8 <= len(data):
        length = int.from_bytes(data[position : position + 4], "big")
        kind = data[position + 4 : position + 8]
        body = data[position + 8 : position + 8 + length]
        if len(body) != length:
            raise ValueError("truncated PNG chunk")
        yield kind, body
        position += 12 + length
        if kind == b"IEND":
            break


def _unfilter_sub(line: np.ndarray, bpp: int) -> np.ndarray:
    out = np.empty_like(line)
    for lane in range(bpp):
        # uint8 cumsum wraps modulo 256, which is exactly the PNG rule.
        out[lane::bpp] = np.cumsum(line[lane::bpp], dtype=np.uint8)
    return out


def _unfilter_average(line: np.ndarray, prev: np.ndarray, bpp: int) -> np.ndarray:
    cur = bytearray(len(line))
    for i, value in enumerate(line):
        left = cur[i - bpp] if i >= bpp else 0
        cur[i] = (int(value) + ((left + int(prev[i])) >> 1)) & 0xFF
    return np.frombuffer(bytes(cur), dtype=np.uint8)


def _unfilter_paeth(line: np.ndarray, prev: np.ndarray, bpp: int) -> np.ndarray:
    cur = bytearray(len(line))
    for i, value in enumerate(line):
        a = cur[i - bpp] if i >= bpp else 0
        b = int(prev[i])
        c = int(prev[i - bpp]) if i >= bpp else 0
        p = a + b - c
        pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
        if pa <= pb and pa <= pc:
            predictor = a
        elif pb <= pc:
            predictor = b
        else:
            predictor = c
        cur[i] = (int(value) + predictor) & 0xFF
    return np.frombuffer(bytes(cur), dtype=np.uint8)


def decode_png_numpy(data: bytes) -> np.ndarray:
    """Decode an 8-bit non-interlaced PNG to uint8 HxWx3 with numpy only."""
    width = height = bit_depth = color_type = interlace = None
    idat = bytearray()
    for kind, body in _png_chunks(data):
        if kind == b"IHDR":
            width = int.from_bytes(body[0:4], "big")
            height = int.from_bytes(body[4:8], "big")
            bit_depth, color_type, interlace = body[8], body[9], body[12]
        elif kind == b"IDAT":
            idat.extend(body)
    if width is None or height is None or width <= 0 or height <= 0:
        raise ValueError("PNG has no usable IHDR")
    if bit_depth != 8:
        raise ValueError(f"only 8-bit PNGs are supported, got {bit_depth}")
    if interlace:
        raise ValueError("interlaced PNGs are not supported")
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(color_type)
    if channels is None:
        raise ValueError(f"unsupported PNG color type {color_type}")

    raw = zlib.decompress(bytes(idat))
    stride = width * channels
    if len(raw) != height * (stride + 1):
        raise ValueError("PNG payload size does not match its header")
    rows = np.frombuffer(raw, dtype=np.uint8).reshape(height, stride + 1)
    out = np.empty((height, stride), dtype=np.uint8)
    prev = np.zeros(stride, dtype=np.uint8)
    for y in range(height):
        filter_type = int(rows[y, 0])
        line = rows[y, 1:]
        if filter_type == 0:
            cur = line.copy()
        elif filter_type == 1:
            cur = _unfilter_sub(line, channels)
        elif filter_type == 2:
            cur = line + prev  # uint8 addition wraps modulo 256
        elif filter_type == 3:
            cur = _unfilter_average(line, prev, channels)
        elif filter_type == 4:
            cur = _unfilter_paeth(line, prev, channels)
        else:
            raise ValueError(f"unknown PNG filter type {filter_type}")
        out[y] = cur
        prev = cur

    if channels == 3:
        return out.reshape(height, width, 3)
    if channels == 4:
        return out.reshape(height, width, 4)[:, :, :3].copy()
    if channels == 2:
        gray = out.reshape(height, width, 2)[:, :, 0]
        return np.repeat(gray[:, :, None], 3, axis=2)
    gray = out.reshape(height, width)
    return np.repeat(gray[:, :, None], 3, axis=2)


def decode_png(data: bytes) -> np.ndarray:
    """Decode screenshot bytes to uint8 HxWx3 RGB.

    Uses Pillow when it is installed (fast) and the numpy fallback
    otherwise, so the optional browser path has no hard image dependency.
    """
    try:
        from PIL import Image
    except ImportError:
        return decode_png_numpy(data)
    import io

    with Image.open(io.BytesIO(data)) as image:
        return np.asarray(image.convert("RGB"), dtype=np.uint8).copy()


def encode_png(frame: np.ndarray) -> bytes:
    """Encode a uint8 HxWx3 RGB frame as PNG bytes (numpy + zlib only)."""
    frame = _validate_frame(frame)
    height, width = frame.shape[:2]
    rows = np.hstack((np.zeros((height, 1), np.uint8), frame.reshape(height, width * 3)))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        _PNG_SIGNATURE
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(rows.tobytes()))
        + chunk(b"IEND", b"")
    )


# -- live driver -----------------------------------------------------------
class PlaywrightDriver:
    """Live Playwright driver (Chromium, or an installed Edge/Chrome channel)."""

    def __init__(
        self,
        url: str,
        viewport: tuple[int, int] = (1280, 900),
        *,
        headless: bool = True,
        channel: str | None = None,
        executable_path: str | None = None,
        launch_args: Sequence[str] = (),
    ):
        width, height = viewport
        if width <= 0 or height <= 0:
            raise ValueError(f"viewport must be positive, got {viewport!r}")
        self._url = url
        self._viewport = (int(width), int(height))
        self.headless = headless
        self.channel = channel
        self.executable_path = executable_path
        self.launch_args = tuple(launch_args)
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._start()

    def _start(self) -> None:
        sync_playwright = _load_playwright()
        self._playwright = sync_playwright().start()
        try:
            chromium = self._playwright.chromium
            attempts = launch_attempts(
                chromium_exists=os.path.exists(chromium.executable_path),
                channel=self.channel,
                executable_path=self.executable_path,
            )
            errors: list[str] = []
            for options in attempts:
                try:
                    self._browser = chromium.launch(
                        headless=self.headless, args=list(self.launch_args), **options
                    )
                    break
                except Exception as exc:  # noqa: BLE001 - every launch failure means try the next
                    label = ", ".join(f"{k}={v}" for k, v in options.items()) or "bundled chromium"
                    errors.append(f"{label}: {exc}")
            if self._browser is None:
                raise BrowserUnavailableError(
                    "no Playwright browser could be launched. Install one with "
                    "`python -m playwright install chromium`, or install Microsoft Edge / "
                    "Google Chrome, or pass channel/executable_path. Attempts: " + "; ".join(errors)
                )
            self._context = self._browser.new_context(
                viewport={"width": self._viewport[0], "height": self._viewport[1]}
            )
            self._page = self._context.new_page()
            self._page.goto(self._url)
        except BaseException:
            self.close()
            raise

    @property
    def url(self) -> str:
        return self._page.url if self._page is not None else self._url

    def goto(self, url: str) -> None:
        self._require_page().goto(url)
        self._url = url

    def _require_page(self):
        if self._page is None:
            raise BrowserStateError("browser page is not open")
        return self._page

    def screenshot(self) -> np.ndarray:
        return decode_png(self._require_page().screenshot(type="png"))

    def evaluate(self, expression: str) -> Any:
        return self._require_page().evaluate(expression)

    def click(self, x: int, y: int, button: str = "left") -> None:
        self._require_page().mouse.click(x, y, button=button)

    def mouse_down(self, x: int, y: int, button: str = "left") -> None:
        mouse = self._require_page().mouse
        mouse.move(x, y)
        mouse.down(button=button)

    def mouse_move(self, x: int, y: int, steps: int = 1) -> None:
        self._require_page().mouse.move(x, y, steps=steps)

    def mouse_up(self, button: str = "left") -> None:
        self._require_page().mouse.up(button=button)

    def wheel(self, dx: int, dy: int) -> None:
        self._require_page().mouse.wheel(dx, dy)

    def key_down(self, key: str) -> None:
        self._require_page().keyboard.down(key)

    def key_up(self, key: str) -> None:
        self._require_page().keyboard.up(key)

    def wait(self, milliseconds: int) -> None:
        self._require_page().wait_for_timeout(milliseconds)

    def bounding_box(self, selector: str) -> tuple[float, float, float, float] | None:
        element = self._require_page().query_selector(selector)
        if element is None:
            return None
        box = element.bounding_box()
        if box is None:
            return None
        return (box["x"], box["y"], box["width"], box["height"])

    def expose_function(self, name: str, callback: Callable[..., Any]) -> None:
        if not isinstance(name, str) or not name:
            raise ValueError("exposed function name must be a non-empty string")
        if not callable(callback):
            raise ValueError("exposed function callback must be callable")
        self._require_page().expose_function(name, callback)

    def add_init_script(self, script: str) -> None:
        if not isinstance(script, str) or not script:
            raise ValueError("init script must be a non-empty string")
        self._require_page().add_init_script(script=script)

    def close(self) -> None:
        for closer in (
            lambda: self._context.close() if self._context is not None else None,
            lambda: self._browser.close() if self._browser is not None else None,
            lambda: self._playwright.stop() if self._playwright is not None else None,
        ):
            try:
                closer()
            except Exception:  # noqa: BLE001 - teardown is best effort
                pass
        self._context = self._browser = self._playwright = self._page = None


# -- bridge -----------------------------------------------------------------
class BrowserGameEnv:
    """Game-agnostic browser environment.

    ``selector`` (optional CSS selector) defines the play area: the frame is
    cropped to it and normalized click coordinates resolve inside its
    bounding box. With ``selector=None`` both use the full viewport.

    Pixel capture and DOM extraction are independent switches. A
    ``dom_extractor`` is a JS expression or a callable receiving the driver;
    the bridge stores whatever it returns as ``Observation.dom_state``.

    ``focus_selector`` (optional) is clicked once in ``reset`` when it does
    not already hold focus; ``dismiss_selectors`` are clicked away in
    ``reset``; ``settle_ms`` waits after each ``step`` and
    ``reset_settle_ms`` waits after navigation in ``reset``.
    """

    def __init__(
        self,
        url: str,
        *,
        viewport: tuple[int, int] = (1280, 900),
        selector: str | None = None,
        observation_bbox: tuple[float, float, float, float] | None = None,
        capture_pixels: bool = True,
        capture_dom: bool = False,
        dom_extractor: str | Callable[[BrowserDriver], Any] | None = None,
        focus_selector: str | None = None,
        dismiss_selectors: Sequence[str] = (),
        settle_ms: int = 0,
        reset_settle_ms: int = 0,
        headless: bool = True,
        channel: str | None = None,
        executable_path: str | None = None,
        launch_args: Sequence[str] = (),
        driver: BrowserDriver | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        if not isinstance(url, str) or not url:
            raise ValueError("url must be a non-empty string")
        if selector is not None and (not isinstance(selector, str) or not selector):
            raise ValueError("selector must be a non-empty string or None")
        if observation_bbox is not None:
            if (
                not isinstance(observation_bbox, Sequence)
                or isinstance(observation_bbox, (str, bytes))
                or len(observation_bbox) != 4
                or not all(_is_number(value) for value in observation_bbox)
            ):
                raise ValueError(
                    "observation_bbox must be (left, top, width, height) numbers or None, "
                    f"got {observation_bbox!r}"
                )
            observation_bbox = tuple(float(value) for value in observation_bbox)
            if observation_bbox[2] <= 0 or observation_bbox[3] <= 0:
                raise ValueError(
                    f"observation_bbox needs a positive area, got {observation_bbox!r}"
                )
        if not capture_pixels and not capture_dom:
            raise ValueError("enable capture_pixels, capture_dom, or both")
        if (
            dom_extractor is not None
            and not callable(dom_extractor)
            and not isinstance(dom_extractor, str)
        ):
            raise ValueError("dom_extractor must be a JS expression string, a callable, or None")
        if not callable(clock):
            raise ValueError("clock must be callable")
        if focus_selector is not None and (
            not isinstance(focus_selector, str) or not focus_selector
        ):
            raise ValueError(
                f"focus_selector must be a non-empty string or None, got {focus_selector!r}"
            )
        if isinstance(dismiss_selectors, (str, bytes)) or not isinstance(
            dismiss_selectors, Sequence
        ):
            raise ValueError(
                f"dismiss_selectors must be a sequence of non-empty strings, "
                f"got {dismiss_selectors!r}"
            )
        dismiss_selectors = tuple(dismiss_selectors)
        for dismiss_selector in dismiss_selectors:
            if not isinstance(dismiss_selector, str) or not dismiss_selector:
                raise ValueError(
                    f"dismiss_selectors must contain non-empty strings, got {dismiss_selector!r}"
                )
        if not _is_int(settle_ms) or settle_ms < 0:
            raise ValueError(f"settle_ms must be a non-negative int, got {settle_ms!r}")
        if not _is_int(reset_settle_ms) or reset_settle_ms < 0:
            raise ValueError(f"reset_settle_ms must be a non-negative int, got {reset_settle_ms!r}")
        width, height = viewport
        if width <= 0 or height <= 0:
            raise ValueError(f"viewport must be positive, got {viewport!r}")
        self.url = url
        self.viewport = (int(width), int(height))
        self.selector = selector
        self.observation_bbox = observation_bbox
        self.capture_pixels = capture_pixels
        self.capture_dom = capture_dom
        self.dom_extractor = dom_extractor
        self.focus_selector = focus_selector
        self.dismiss_selectors = dismiss_selectors
        self.settle_ms = settle_ms
        self.reset_settle_ms = reset_settle_ms
        self.headless = headless
        self.channel = channel
        self.executable_path = executable_path
        self.launch_args = tuple(launch_args)
        self._driver = driver
        self._clock = clock
        self._step = 0
        self._closed = False
        self._pointer: tuple[int, int] | None = None

    @property
    def supports_dom(self) -> bool:
        return True

    def wait(self, milliseconds: int) -> None:
        if not _is_int(milliseconds) or milliseconds < 0:
            raise ValueError(f"milliseconds must be a non-negative int, got {milliseconds!r}")
        self.driver.wait(milliseconds)

    @property
    def driver(self) -> BrowserDriver:
        if self._closed:
            raise BrowserStateError("environment is closed")
        if self._driver is None:
            self._driver = PlaywrightDriver(
                self.url,
                self.viewport,
                headless=self.headless,
                channel=self.channel,
                executable_path=self.executable_path,
                launch_args=self.launch_args,
            )
        return self._driver

    # -- capture ---------------------------------------------------------
    def observe(self) -> Observation:
        driver = self.driver
        frame = None
        if self.capture_pixels:
            frame = _validate_frame(driver.screenshot())
            if self.selector is not None:
                box = driver.bounding_box(self.selector)
                if box is None:
                    raise BrowserStateError(
                        f"selector {self.selector!r} did not match a visible element"
                    )
                frame = self._crop(frame, box)
            elif self.observation_bbox is not None:
                frame = self._crop(frame, self.observation_bbox)

        dom_state = None
        if self.capture_dom:
            if isinstance(self.dom_extractor, str):
                dom_state = driver.evaluate(self.dom_extractor)
            elif callable(self.dom_extractor):
                dom_state = self.dom_extractor(driver)
            else:
                dom_state = None
            if dom_state is not None and not isinstance(dom_state, Mapping):
                raise BrowserStateError(
                    f"dom_extractor must return a mapping or None, got {type(dom_state)}"
                )
        return Observation(
            frame=frame,
            dom_state=dom_state,
            url=driver.url,
            step=self._step,
            ts_ms=float(self._clock()) * 1000.0,
        )

    def _crop(self, frame: np.ndarray, box: tuple[float, float, float, float]) -> np.ndarray:
        left, top, width, height = box
        if width <= 0 or height <= 0:
            raise BrowserStateError(f"play area has no area: {box!r}")
        height_px, width_px = frame.shape[:2]
        x0 = max(0, min(int(round(left)), width_px - 1))
        y0 = max(0, min(int(round(top)), height_px - 1))
        x1 = max(x0 + 1, min(x0 + int(round(width)), width_px))
        y1 = max(y0 + 1, min(y0 + int(round(height)), height_px))
        return frame[y0:y1, x0:x1].copy()

    # -- actions ---------------------------------------------------------
    def resolve_point(self, x: float, y: float) -> tuple[int, int]:
        """Map normalized coordinates to pixels inside the play area."""
        if not _is_number(x) or not 0.0 <= float(x) <= 1.0:
            raise ValueError(f"x must be a number in [0, 1], got {x!r}")
        if not _is_number(y) or not 0.0 <= float(y) <= 1.0:
            raise ValueError(f"y must be a number in [0, 1], got {y!r}")
        if self.selector is None:
            left, top = 0.0, 0.0
            width, height = self.viewport
        else:
            box = self.driver.bounding_box(self.selector)
            if box is None:
                raise BrowserStateError(
                    f"selector {self.selector!r} did not match a visible element"
                )
            left, top, width, height = box
        px = int(round(left + float(x) * width))
        py = int(round(top + float(y) * height))
        return (
            max(0, min(px, self.viewport[0] - 1)),
            max(0, min(py, self.viewport[1] - 1)),
        )

    def resolve_click(self, click: Click) -> tuple[int, int]:
        """Map normalized coordinates to pixels inside the play area."""
        if not isinstance(click, Click):
            raise ValueError(f"expected a Click, got {type(click)}")
        return self.resolve_point(click.x, click.y)

    def _box_centre(self, box: tuple[float, float, float, float]) -> tuple[int, int]:
        left, top, width, height = box
        x = int(round(left + width / 2))
        y = int(round(top + height / 2))
        return (
            max(0, min(x, self.viewport[0] - 1)),
            max(0, min(y, self.viewport[1] - 1)),
        )

    def execute(self, action: Action) -> None:
        driver = self.driver
        if isinstance(action, ClickSequence):
            for click in action.clicks:
                x, y = self.resolve_click(click)
                driver.click(x, y, click.button)
                if click.delay_ms:
                    driver.wait(click.delay_ms)
            if action.settle_ms:
                driver.wait(action.settle_ms)
            return
        if isinstance(action, MouseDrag):
            start = self.resolve_point(action.start_x, action.start_y)
            end = self.resolve_point(action.end_x, action.end_y)
            driver.mouse_down(*start, button=action.button)
            try:
                if action.hold_ms:
                    driver.wait(action.hold_ms)
                driver.mouse_move(*end, steps=action.steps)
            finally:
                driver.mouse_up(action.button)
            return
        if isinstance(action, ScrollAction):
            if action.x is not None:
                driver.mouse_move(*self.resolve_point(action.x, action.y))
            driver.wheel(action.dx, action.dy)
            if action.settle_ms:
                driver.wait(action.settle_ms)
            return
        if isinstance(action, KeyAction):
            if not action.keys:  # explicit NOOP
                return
            pressed: list[str] = []
            try:
                for key in action.keys:
                    driver.key_down(key)
                    pressed.append(key)
                if action.hold_ms:
                    driver.wait(action.hold_ms)
            finally:
                for key in reversed(pressed):  # never leave a key stuck down
                    driver.key_up(key)
            return
        if isinstance(action, MouseDelta):
            width, height = self.viewport
            if self._pointer is None:
                start_x, start_y = width // 2, height // 2
            else:
                start_x, start_y = self._pointer
            end_x = max(0, min(start_x + action.dx, width - 1))
            end_y = max(0, min(start_y + action.dy, height - 1))
            if not action.buttons:
                driver.mouse_move(end_x, end_y)
                self._pointer = (end_x, end_y)
                return
            pressed: list[str] = []
            try:
                driver.mouse_move(start_x, start_y)
                for button in action.buttons:
                    driver.mouse_down(start_x, start_y, button)
                    pressed.append(button)
                driver.mouse_move(end_x, end_y)
                if action.hold_ms:
                    driver.wait(action.hold_ms)
            finally:
                for button in reversed(pressed):
                    driver.mouse_up(button)
            self._pointer = (end_x, end_y)
            return
        raise ValueError(f"unsupported action {action!r}")

    def scroll_into_view(self, selector: str) -> tuple[float, float, float, float] | None:
        """Center ``selector`` in the viewport and return its refreshed box.

        A playfield taller or wider than the viewport (an 800x800 chess board
        in a 600 px window) otherwise loses its lower ranks: the DOM extractor
        only reports elements intersecting the viewport.
        """
        if not isinstance(selector, str) or not selector:
            raise ValueError(f"selector must be a non-empty string, got {selector!r}")
        current = self.driver.bounding_box(selector)
        if current is not None:
            left, top, width, height = current
            if (
                left >= 0
                and top >= 0
                and left + width <= self.viewport[0]
                and top + height <= self.viewport[1]
            ):
                return (float(left), float(top), float(width), float(height))
        expression = (
            "(() => { const el = document.querySelector("
            f"{json.dumps(selector)}); "
            "if (!el) return null; "
            "el.scrollIntoView({block: 'center', inline: 'center'}); "
            "const r = el.getBoundingClientRect(); "
            "return [r.left, r.top, r.width, r.height]; })()"
        )
        box = self.driver.evaluate(expression)
        if isinstance(box, (str, bytes)) or not isinstance(box, Sequence) or len(box) != 4:
            return None
        numbers = [float(value) for value in box if _is_number(value)]
        if len(numbers) != 4 or numbers[2] <= 0 or numbers[3] <= 0:
            return None
        return (numbers[0], numbers[1], numbers[2], numbers[3])

    def step(self, action: Action) -> Observation:
        self.execute(action)
        if self.settle_ms:
            self.driver.wait(self.settle_ms)
        self._step += 1
        return self.observe()

    # -- lifecycle -------------------------------------------------------
    def _url_for_seed(self, seed: int | None) -> str:
        if seed is None:
            return self.url
        parts = urlsplit(self.url)
        pairs = [
            (key, value)
            for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if key != "seed"
        ]
        pairs.append(("seed", str(int(seed))))
        return urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(pairs), parts.fragment)
        )

    def reset(self, *, seed: int | None = None) -> Observation:
        self._step = 0
        self._pointer = None
        driver = self.driver
        driver.goto(self._url_for_seed(seed))
        if self.reset_settle_ms:
            driver.wait(self.reset_settle_ms)
        if self.selector is not None:
            self.scroll_into_view(self.selector)
        dismissed = False
        for dismiss_selector in self.dismiss_selectors:
            box = driver.bounding_box(dismiss_selector)
            if box is None:
                continue
            x, y = self._box_centre(box)
            driver.click(x, y)
            dismissed = True
        if dismissed and self.settle_ms:
            driver.wait(self.settle_ms)
        if self.focus_selector is not None:
            expression = (
                f"(() => {{ const target = document.querySelector({json.dumps(self.focus_selector)}); "
                "return !target || document.activeElement === document.body "
                "|| !target.contains(document.activeElement); })()"
            )
            if driver.evaluate(expression):
                box = driver.bounding_box(self.focus_selector)
                if box is not None:
                    x, y = self._box_centre(box)
                    driver.click(x, y)
        return self.observe()

    def close(self) -> None:
        self._closed = True
        if self._driver is not None:
            self._driver.close()
            self._driver = None

    def __enter__(self) -> BrowserGameEnv:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()
