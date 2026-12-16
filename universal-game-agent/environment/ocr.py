"""Optional local OCR for desktop frames (rapidocr-onnxruntime).

Importing this module never imports ``rapidocr_onnxruntime`` (or
onnxruntime): the package is loaded lazily inside :func:`extract` on first
use and cached for the process. When the package is missing, when the model
fails to load, or when inference fails, :func:`extract` logs one warning
line to stderr per process and returns ``None`` instead of raising, so
callers can treat OCR as an optional enhancement.

Frames are HxWx3 uint8 RGB ``numpy`` arrays, the same shape the desktop
capture backends produce. Results are plain :class:`OcrRegion` values that
callers can mine for HUD numbers (:func:`hud_numbers`) or clickable text
(:func:`click_targets`).
"""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

__all__ = [
    "OcrRegion",
    "available",
    "extract",
    "hud_numbers",
    "click_targets",
]

_MISSING_MESSAGE = "ocr: rapidocr-onnxruntime not installed; install requirements-desktop-smart.txt"

# Lazy engine singleton. ``_engine`` stays None until the first successful
# load; ``_engine_failed`` latches a load failure so extract() never retries
# (and never blocks) within a process. Tests may inject a fake engine by
# assigning to ``_engine``.
_engine: Any = None
_engine_failed = False
_warned = False

_NUMBER_RE = re.compile(r"-?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)")
_LABEL_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


@dataclass(frozen=True)
class OcrRegion:
    """One recognized text region with its axis-aligned bounding box."""

    text: str
    x: int
    y: int
    w: int
    h: int
    confidence: float

    def center(self) -> tuple[int, int]:
        """Center pixel ``(x + w // 2, y + h // 2)`` of the region."""
        return (int(self.x) + int(self.w) // 2, int(self.y) + int(self.h) // 2)


def _warn_once(message: str) -> None:
    global _warned
    if _warned:
        return
    _warned = True
    sys.stderr.write(message + "\n")


def available() -> bool:
    """True when the OCR engine can be imported, without loading a model.

    Reports the cached state when the engine was already loaded (or failed
    to load) by :func:`extract`; otherwise it only checks that
    ``rapidocr_onnxruntime`` is importable and instantiates nothing.
    """
    if _engine is not None:
        return True
    if _engine_failed:
        return False
    try:
        import rapidocr_onnxruntime  # noqa: F401 - importability check only
    except Exception:  # noqa: BLE001 - any import failure means unavailable
        return False
    return True


def _load_engine() -> Any:
    """Return the cached engine, loading it on first use. None on failure."""
    global _engine, _engine_failed
    if _engine is not None:
        return _engine
    if _engine_failed:
        return None
    try:
        import rapidocr_onnxruntime
    except Exception:  # noqa: BLE001 - missing package: warn once, stay disabled
        _engine_failed = True
        _warn_once(_MISSING_MESSAGE)
        return None
    cls = getattr(rapidocr_onnxruntime, "RapidOCR", None)
    if cls is None or not callable(cls):
        _engine_failed = True
        _warn_once(_MISSING_MESSAGE)
        return None
    try:
        _engine = cls()
    except Exception as exc:  # noqa: BLE001 - model load failure: warn once
        _engine_failed = True
        _warn_once(f"ocr: failed to load OCR engine ({exc}); OCR disabled")
        return None
    return _engine


def _parse_box(box: Any) -> tuple[int, int, int, int] | None:
    """Bounding box ``(x, y, w, h)`` from 4 points, or a flat 4-sequence."""
    points: list[tuple[float, float]] = []
    try:
        items = list(box)
    except Exception:  # noqa: BLE001 - unparseable box: skip the result
        return None
    if not items:
        return None
    # Flat [x1, y1, x2, y2] form: every item is a scalar number.
    if all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in items):
        if len(items) != 4:
            return None
        x1, y1, x2, y2 = (float(item) for item in items)
        lo_x, hi_x = min(x1, x2), max(x1, x2)
        lo_y, hi_y = min(y1, y2), max(y1, y2)
    else:
        for point in items:
            try:
                px, py = point[0], point[1]
            except Exception:  # noqa: BLE001 - unparseable point: skip result
                return None
            try:
                points.append((float(px), float(py)))
            except (TypeError, ValueError):
                return None
        if not points:
            return None
        lo_x = min(p[0] for p in points)
        hi_x = max(p[0] for p in points)
        lo_y = min(p[1] for p in points)
        hi_y = max(p[1] for p in points)
    x = int(round(lo_x))
    y = int(round(lo_y))
    return (x, y, int(round(hi_x - lo_x)), int(round(hi_y - lo_y)))


def _parse_result(item: Any) -> OcrRegion | None:
    """One ``[box, text, score]`` result -> region, or None when unparseable."""
    try:
        box, text, score = item[0], item[1], item[2]
    except Exception:  # noqa: BLE001 - deny by default: skip, never crash
        return None
    if not isinstance(text, str) or not text.strip():
        return None
    parsed = _parse_box(box)
    if parsed is None:
        return None
    try:
        confidence = float(score)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(confidence):
        return None
    x, y, w, h = parsed
    return OcrRegion(text=text, x=x, y=y, w=w, h=h, confidence=float(confidence))


def _unwrap_results(raw: Any) -> Any:
    """Accept ``(results, elapse)`` tuples and bare result lists."""
    if isinstance(raw, tuple) and len(raw) == 2:
        return raw[0]
    return raw


def extract(
    frame: Any,
    *,
    min_confidence: float = 0.5,
    max_regions: int = 200,
) -> list[OcrRegion] | None:
    """Recognize text in an HxWx3 uint8 RGB frame, or return ``None``.

    Returns ``None`` (with one warning per process) when the optional
    ``rapidocr-onnxruntime`` package is missing, the model fails to load, or
    inference fails; never raises for those. Malformed individual results
    are skipped. Regions below ``min_confidence`` are dropped and the result
    is capped at ``max_regions``.
    """
    if frame is None or not isinstance(frame, np.ndarray):
        return None
    if frame.ndim != 3 or frame.shape[2] != 3 or frame.size == 0:
        return None
    engine = _load_engine()
    if engine is None:
        return None
    try:
        raw = engine(frame)
    except Exception as exc:  # noqa: BLE001 - inference failure: warn once
        _warn_once(f"ocr: inference failed ({exc}); OCR disabled")
        return None
    results = _unwrap_results(raw)
    if results is None:
        return []
    try:
        items = list(results)
    except Exception as exc:  # noqa: BLE001 - unparseable output: deny by default
        _warn_once(f"ocr: unparseable OCR output ({exc}); OCR disabled")
        return None
    regions: list[OcrRegion] = []
    for item in items:
        region = _parse_result(item)
        if region is None:
            continue
        if region.confidence < float(min_confidence):
            continue
        regions.append(region)
        if len(regions) >= int(max_regions):
            break
    return regions


def _leading_label(text: str) -> str | None:
    """Leading alphabetic word of ``text`` (lowercased), if text starts with one."""
    stripped = text.strip()
    match = _LABEL_RE.match(stripped)
    if match is None:
        return None
    return match.group(0).lower()


def _unique_key(base: str, taken: set[str]) -> str:
    if base not in taken:
        return base
    suffix = 2
    while f"{base}{suffix}" in taken:
        suffix += 1
    return f"{base}{suffix}"


def hud_numbers(regions: Sequence[OcrRegion]) -> dict[str, float]:
    """Numeric tokens from region text, keyed by leading label in reading order.

    Regions are sorted by ``y`` then ``x``. Each numeric token (ints and
    floats, tolerating ``%``, ``:``, ``x`` and thousands separators such as
    ``1,200``) becomes a float keyed by the region's leading label word
    lowercased; a bare number with no leading label gets ``n0``, ``n1``,
    ... in reading order. Repeated labels gain a numeric suffix (``score``,
    ``score2``, ...) so every token is preserved.
    """
    ordered = sorted(regions, key=lambda region: (region.y, region.x))
    numbers: dict[str, float] = {}
    taken: set[str] = set()
    bare_index = 0
    for region in ordered:
        label = _leading_label(region.text)
        for match in _NUMBER_RE.finditer(region.text):
            token = match.group(0).replace(",", "")
            try:
                value = float(token)
            except ValueError:
                continue
            if label is not None:
                key = _unique_key(label, taken)
            else:
                key = f"n{bare_index}"
                bare_index += 1
                while key in taken:
                    key = f"n{bare_index}"
                    bare_index += 1
            taken.add(key)
            numbers[key] = value
    return numbers


def click_targets(
    regions: Sequence[OcrRegion],
    keywords: Sequence[str] = (),
) -> list[dict]:
    """Plain-dict click targets for regions matching ``keywords``.

    Matching is a case-insensitive substring test against the region text;
    empty ``keywords`` keeps every region with non-empty text. Results are
    sorted by confidence descending (stable for ties).
    """
    needles = [str(k).lower() for k in keywords if str(k).strip()]
    targets: list[dict] = []
    for region in regions:
        text = region.text
        if not isinstance(text, str) or not text.strip():
            continue
        if needles and not any(needle in text.lower() for needle in needles):
            continue
        targets.append(
            {
                "text": text,
                "x": int(region.x),
                "y": int(region.y),
                "w": int(region.w),
                "h": int(region.h),
                "_confidence": float(region.confidence),
            }
        )
    targets.sort(key=lambda target: target["_confidence"], reverse=True)
    for target in targets:
        del target["_confidence"]
    return targets
