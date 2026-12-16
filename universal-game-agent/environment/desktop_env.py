"""Native Windows desktop driver/env sharing the browser ``Observation``/``Action`` bridge.

Importing this module is platform-free: no ``ctypes.windll`` or ``wintypes``
access happens at import time. All Win32 work lives behind cached loaders that
only run on ``sys.platform == "win32"``, so pure helpers and imports work on
Linux/macOS.

Capture uses the client area only (``GetClientRect`` + ``ClientToScreen``),
re-queried every frame, so title bars, window shadow borders and DPI scaling
are excluded. Input goes through ``SendInput`` and, for guarded emissions, is
refused unless the target window is in the foreground.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable, Sequence
from types import SimpleNamespace
from typing import Any

import numpy as np

from .browser_env import (
    Action,
    ClickSequence,
    KeyAction,
    MouseDelta,
    MouseDrag,
    Observation,
    ScrollAction,
)

__all__ = [
    "Action",
    "DesktopUnavailableError",
    "DesktopStateError",
    "ForegroundLostError",
    "DesktopWindowNotFoundError",
    "desktop_available",
    "client_rect_to_screen",
    "absolute_mouse_coords",
    "bgra_buffer_to_rgb",
    "dib_header_args",
    "scancode_for",
    "select_window",
    "DesktopDriver",
    "DesktopGameEnv",
]


class DesktopUnavailableError(RuntimeError):
    """The native desktop driver is unavailable (not running on Windows)."""


class DesktopStateError(RuntimeError):
    """The desktop window/driver is in a state that forbids the operation."""


class ForegroundLostError(DesktopStateError):
    """The target window is not the foreground window."""


class DesktopWindowNotFoundError(DesktopStateError):
    """No unique visible window matches the requested title."""


def desktop_available() -> bool:
    """True only on win32."""
    return sys.platform == "win32"


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# -- pure helpers ------------------------------------------------------------


def client_rect_to_screen(
    client: tuple[int, int, int, int], origin: tuple[int, int]
) -> tuple[int, int, int, int]:
    """``(left, top, right, bottom)`` + screen origin -> ``(x, y, width, height)``."""
    left, top, right, bottom = client
    origin_x, origin_y = origin
    return (int(origin_x), int(origin_y), int(right) - int(left), int(bottom) - int(top))


def absolute_mouse_coords(
    x: float,
    y: float,
    rect: tuple[int, int, int, int],
    virtual_desk: tuple[int, int, int, int],
) -> tuple[int, int]:
    """Map a normalized point inside ``rect`` to Win32 absolute 0..65535 coords.

    ``rect`` is ``(left, top, width, height)`` in screen pixels (see
    :func:`client_rect_to_screen`); ``virtual_desk`` is
    ``(left, top, width, height)`` of the virtual desktop, which may have a
    negative origin on multi-monitor setups. The point is clamped to the
    client rect and to the virtual desktop. Widths/heights ``<= 1`` never
    divide by zero: the pixel span collapses to the origin pixel and the
    0..65535 denominator is floored at 1.
    """
    rect_x, rect_y, rect_w, rect_h = rect
    virt_x, virt_y, virt_w, virt_h = virtual_desk
    cx = min(1.0, max(0.0, float(x)))
    cy = min(1.0, max(0.0, float(y)))
    # Last pixel inside the client rect (inclusive [0, 1] mapping).
    screen_x = rect_x + cx * max(0, rect_w - 1)
    screen_y = rect_y + cy * max(0, rect_h - 1)
    denom_x = max(1, virt_w - 1)
    denom_y = max(1, virt_h - 1)
    norm_x = min(1.0, max(0.0, (screen_x - virt_x) / denom_x))
    norm_y = min(1.0, max(0.0, (screen_y - virt_y) / denom_y))
    return (int(round(norm_x * 65535)), int(round(norm_y * 65535)))


def bgra_buffer_to_rgb(buffer: bytes, width: int, height: int) -> np.ndarray:
    """Top-down BGRA bytes -> uint8 HxWx3 RGB (first row is the window top)."""
    if not _is_int(width) or not _is_int(height) or width <= 0 or height <= 0:
        raise ValueError(f"width/height must be positive ints, got {(width, height)!r}")
    expected = width * height * 4
    if len(buffer) < expected:
        raise ValueError(f"BGRA buffer too short: {len(buffer)} bytes, need {expected}")
    pixels = np.frombuffer(buffer, dtype=np.uint8, count=expected).reshape(height, width, 4)
    return pixels[:, :, 2::-1].copy()


def dib_header_args(width: int, height: int) -> tuple[int, int, int, int]:
    """``BITMAPINFOHEADER`` args; negative height makes the DIB top-down."""
    return (int(width), -int(height), 32, 0)


_LETTER_SCANCODES = {
    "q": 0x10,
    "w": 0x11,
    "e": 0x12,
    "r": 0x13,
    "t": 0x14,
    "y": 0x15,
    "u": 0x16,
    "i": 0x17,
    "o": 0x18,
    "p": 0x19,
    "a": 0x1E,
    "s": 0x1F,
    "d": 0x20,
    "f": 0x21,
    "g": 0x22,
    "h": 0x23,
    "j": 0x24,
    "k": 0x25,
    "l": 0x26,
    "z": 0x2C,
    "x": 0x2D,
    "c": 0x2E,
    "v": 0x2F,
    "b": 0x30,
    "n": 0x31,
    "m": 0x32,
}
_DIGIT_SCANCODES = {
    "1": 0x02,
    "2": 0x03,
    "3": 0x04,
    "4": 0x05,
    "5": 0x06,
    "6": 0x07,
    "7": 0x08,
    "8": 0x09,
    "9": 0x0A,
    "0": 0x0B,
}
_NAMED_SCANCODES: dict[str, tuple[int, bool]] = {
    "escape": (0x01, False),
    "esc": (0x01, False),
    "backspace": (0x0E, False),
    "tab": (0x0F, False),
    "enter": (0x1C, False),
    "return": (0x1C, False),
    "space": (0x39, False),
    "spacebar": (0x39, False),
    "shift": (0x2A, False),
    "shiftleft": (0x2A, False),
    "shiftright": (0x36, False),
    "control": (0x1D, False),
    "ctrl": (0x1D, False),
    "controlleft": (0x1D, False),
    "controlright": (0x1D, True),
    "ctrlright": (0x1D, True),
    "alt": (0x38, False),
    "altleft": (0x38, False),
    "altright": (0x38, True),
    "capslock": (0x3A, False),
    "arrowleft": (0x4B, True),
    "left": (0x4B, True),
    "arrowright": (0x4D, True),
    "right": (0x4D, True),
    "arrowup": (0x48, True),
    "up": (0x48, True),
    "arrowdown": (0x50, True),
    "down": (0x50, True),
    "home": (0x47, True),
    "end": (0x4F, True),
    "pageup": (0x49, True),
    "pagedown": (0x51, True),
    "insert": (0x52, True),
    "delete": (0x53, True),
    "del": (0x53, True),
}


def scancode_for(key: str) -> tuple[int, bool]:
    """Hardware set-1 scan code ``(code, extended)`` for a key name/character.

    Accepts ``a``-``z``/``0``-``9`` (either case), ``" "`` as Space, named keys
    such as ``"Enter"``, ``"Escape"``, ``"ArrowLeft"`` (case-insensitive,
    ``_``/``-``/spaces ignored in names). Unknown keys raise ``ValueError``;
    the Win32 driver falls back to ``VkKeyScanW`` for single characters.
    """
    if not isinstance(key, str) or not key:
        raise ValueError(f"key must be a non-empty string, got {key!r}")
    if key == " ":
        return (0x39, False)
    if len(key) == 1:
        char = key.lower()
        if char in _LETTER_SCANCODES:
            return (_LETTER_SCANCODES[char], False)
        if char in _DIGIT_SCANCODES:
            return (_DIGIT_SCANCODES[char], False)
        raise ValueError(f"unknown key {key!r}")
    normalized = key.lower().replace(" ", "").replace("_", "").replace("-", "")
    if normalized in _NAMED_SCANCODES:
        return _NAMED_SCANCODES[normalized]
    raise ValueError(f"unknown key {key!r}")


def select_window(candidates: Sequence[tuple[int, str]], needle: str) -> int:
    """Pick a window handle from ``(hwnd, title)`` candidates by title.

    An exact title match wins; otherwise a unique case-insensitive substring
    match wins. Zero or multiple matches raise
    :class:`DesktopWindowNotFoundError` listing the matching titles (or, when
    nothing matched, a few visible titles as hints). Empty needle raises
    ``ValueError``.
    """
    if not isinstance(needle, str) or not needle:
        raise ValueError("needle must be a non-empty string")
    exact = [(hwnd, title) for hwnd, title in candidates if title == needle]
    if len(exact) == 1:
        return int(exact[0][0])
    if len(exact) > 1:
        titles = [title for _, title in exact]
        raise DesktopWindowNotFoundError(
            f"multiple visible windows exactly titled {needle!r}: {titles!r}"
        )
    lowered = needle.lower()
    matches = [(hwnd, title) for hwnd, title in candidates if lowered in title.lower()]
    if len(matches) == 1:
        return int(matches[0][0])
    if len(matches) > 1:
        titles = [title for _, title in matches]
        raise DesktopWindowNotFoundError(f"multiple visible windows match {needle!r}: {titles!r}")
    hints = [title for _, title in candidates if title][:5]
    hint_text = (
        f" Visible titles include: {hints!r}." if hints else " No titled windows are visible."
    )
    raise DesktopWindowNotFoundError(f"no visible window title matches {needle!r}.{hint_text}")


# -- Win32 loading (win32 only, cached) ---------------------------------------

_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_SCANCODE = 0x0008
_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_MIDDLEDOWN = 0x0020
_MOUSEEVENTF_MIDDLEUP = 0x0040
_MOUSEEVENTF_WHEEL = 0x0800
_MOUSEEVENTF_HWHEEL = 0x1000
_MOUSEEVENTF_ABSOLUTE = 0x8000
_MOUSEEVENTF_VIRTUALDESK = 0x4000
_PW_CLIENTONLY = 0x0001
_PW_RENDERFULLCONTENT = 0x0002
_SRCCOPY = 0x00CC0020
_DIB_RGB_COLORS = 0
_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79

_BUTTON_FLAGS = {
    ("left", True): _MOUSEEVENTF_LEFTDOWN,
    ("left", False): _MOUSEEVENTF_LEFTUP,
    ("right", True): _MOUSEEVENTF_RIGHTDOWN,
    ("right", False): _MOUSEEVENTF_RIGHTUP,
    ("middle", True): _MOUSEEVENTF_MIDDLEDOWN,
    ("middle", False): _MOUSEEVENTF_MIDDLEUP,
}

_WIN32: Any = None


def _load_win32() -> Any:
    """Cached ctypes/Win32 namespace. Raises on non-win32; never runs at import."""
    global _WIN32
    if _WIN32 is not None:
        return _WIN32
    if sys.platform != "win32":
        raise DesktopUnavailableError(
            "the desktop driver requires Windows (sys.platform == 'win32')"
        )
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    kernel32 = ctypes.windll.kernel32
    try:
        shcore = ctypes.windll.shcore
    except AttributeError:
        shcore = None

    class POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    class RECT(ctypes.Structure):
        _fields_ = [
            ("left", wintypes.LONG),
            ("top", wintypes.LONG),
            ("right", wintypes.LONG),
            ("bottom", wintypes.LONG),
        ]

    class RGBQUAD(ctypes.Structure):
        _fields_ = [
            ("rgbBlue", ctypes.c_ubyte),
            ("rgbGreen", ctypes.c_ubyte),
            ("rgbRed", ctypes.c_ubyte),
            ("rgbReserved", ctypes.c_ubyte),
        ]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", RGBQUAD * 1)]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
        ]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class INPUTUNION(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", INPUTUNION)]

    wndenumproc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _sig(func, restype, argtypes=None):
        if func is None:
            return
        try:
            if restype is not None:
                func.restype = restype
            if argtypes is not None:
                func.argtypes = argtypes
        except (AttributeError, TypeError):
            pass

    _sig(user32.IsWindowVisible, wintypes.BOOL, [wintypes.HWND])
    _sig(user32.GetWindowTextLengthW, ctypes.c_int, [wintypes.HWND])
    _sig(user32.GetWindowTextW, ctypes.c_int, [wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int])
    _sig(user32.IsWindow, wintypes.BOOL, [wintypes.HWND])
    _sig(user32.IsIconic, wintypes.BOOL, [wintypes.HWND])
    _sig(user32.GetClientRect, wintypes.BOOL, [wintypes.HWND, ctypes.POINTER(RECT)])
    _sig(user32.ClientToScreen, wintypes.BOOL, [wintypes.HWND, ctypes.POINTER(POINT)])
    _sig(user32.GetForegroundWindow, wintypes.HWND, [])
    _sig(user32.SetForegroundWindow, wintypes.BOOL, [wintypes.HWND])
    _sig(
        user32.GetWindowThreadProcessId,
        wintypes.DWORD,
        [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)],
    )
    _sig(
        user32.AttachThreadInput,
        wintypes.BOOL,
        [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL],
    )
    _sig(user32.BringWindowToTop, wintypes.BOOL, [wintypes.HWND])
    _sig(user32.SetFocus, wintypes.HWND, [wintypes.HWND])
    _sig(kernel32.GetCurrentThreadId, wintypes.DWORD, [])
    _sig(user32.GetDC, wintypes.HDC, [wintypes.HWND])
    _sig(user32.ReleaseDC, ctypes.c_int, [wintypes.HWND, wintypes.HDC])
    _sig(user32.PrintWindow, wintypes.BOOL, [wintypes.HWND, wintypes.HDC, wintypes.UINT])
    _sig(user32.GetSystemMetrics, ctypes.c_int, [ctypes.c_int])
    # SendInput deliberately keeps the proven no-argtypes array passing style
    # used by ``interface.controller``; only its count return type is fixed.
    _sig(user32.SendInput, wintypes.UINT, None)
    _sig(user32.VkKeyScanW, ctypes.c_short, [ctypes.c_wchar])
    _sig(user32.MapVirtualKeyW, wintypes.UINT, [wintypes.UINT, wintypes.UINT])
    _sig(user32.SetProcessDPIAware, wintypes.BOOL, [])
    dpi_context = getattr(user32, "SetProcessDpiAwarenessContext", None)
    # No argtypes here: the -4 handle is passed as an explicit c_void_p.
    _sig(dpi_context, wintypes.BOOL, None)
    _sig(gdi32.CreateCompatibleDC, wintypes.HDC, [wintypes.HDC])
    _sig(gdi32.DeleteDC, wintypes.BOOL, [wintypes.HDC])
    _sig(
        gdi32.CreateDIBSection,
        wintypes.HBITMAP,
        [
            wintypes.HDC,
            ctypes.POINTER(BITMAPINFO),
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p),
            wintypes.HANDLE,
            wintypes.DWORD,
        ],
    )
    _sig(gdi32.SelectObject, wintypes.HGDIOBJ, [wintypes.HDC, wintypes.HGDIOBJ])
    _sig(gdi32.DeleteObject, wintypes.BOOL, [wintypes.HGDIOBJ])
    _sig(
        gdi32.BitBlt,
        wintypes.BOOL,
        [
            wintypes.HDC,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HDC,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.DWORD,
        ],
    )
    if shcore is not None:
        _sig(getattr(shcore, "SetProcessDpiAwareness", None), ctypes.c_long, [ctypes.c_int])

    _WIN32 = SimpleNamespace(
        ctypes=ctypes,
        wintypes=wintypes,
        user32=user32,
        gdi32=gdi32,
        kernel32=kernel32,
        shcore=shcore,
        POINT=POINT,
        RECT=RECT,
        BITMAPINFO=BITMAPINFO,
        BITMAPINFOHEADER=BITMAPINFOHEADER,
        KEYBDINPUT=KEYBDINPUT,
        MOUSEINPUT=MOUSEINPUT,
        INPUTUNION=INPUTUNION,
        INPUT=INPUT,
        WNDENUMPROC=wndenumproc,
    )
    return _WIN32


_DPI_AWARENESS_DONE = False


def _enable_dpi_awareness() -> None:
    """One best-effort DPI-awareness attempt per process (win32 only)."""
    global _DPI_AWARENESS_DONE
    if _DPI_AWARENESS_DONE or sys.platform != "win32":
        return
    _DPI_AWARENESS_DONE = True
    win = _load_win32()
    ctypes = win.ctypes
    # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 == (HANDLE)-4.
    try:
        func = getattr(win.user32, "SetProcessDpiAwarenessContext", None)
        if func is not None and func(ctypes.c_void_p(-4)):
            return
    except Exception:  # noqa: BLE001 - fall through to the next strategy
        pass
    try:
        if win.shcore is not None and win.shcore.SetProcessDpiAwareness(2) == 0:
            return
    except Exception:  # noqa: BLE001 - fall through to the next strategy
        pass
    try:
        win.user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001 - best effort only
        pass


def _clamp_int16(value: int) -> int:
    return max(-32768, min(32767, int(value)))


# -- real driver ---------------------------------------------------------------


class DesktopDriver:
    """Win32 backend: window attach/capture plus ``SendInput`` input.

    ``guarded=False`` is for releases only (key-up / mouse-up): a release
    can never click or type, and skipping it would leave the user's
    keyboard or mouse stuck. Pressing with ``guarded=False`` raises
    ``ValueError``.
    """

    def __init__(self, title: str, *, capture_backend: str = "auto"):
        if not isinstance(title, str) or not title:
            raise ValueError("title must be a non-empty string")
        if capture_backend not in ("auto", "printwindow", "gdi", "mss"):
            raise ValueError(
                f"capture_backend must be one of 'auto', 'printwindow', 'gdi', 'mss', "
                f"got {capture_backend!r}"
            )
        if sys.platform != "win32":
            raise DesktopUnavailableError(
                "DesktopDriver requires Windows (sys.platform == 'win32')"
            )
        self._title = title
        self._capture_backend = capture_backend
        self._hwnd: int | None = None
        self._mss = None
        self._held_keys: list[str] = []
        self._held_buttons: list[str] = []
        _enable_dpi_awareness()

    @property
    def title(self) -> str:
        return self._title

    @property
    def capture_backend(self) -> str:
        return self._capture_backend

    @property
    def hwnd(self) -> int | None:
        """Attached window handle, or ``None`` before ``attach()``/after ``close()``."""
        return self._hwnd

    # -- window ------------------------------------------------------------
    def attach(self) -> int:
        """Bind to the unique visible window matching ``title``; return its hwnd."""
        _enable_dpi_awareness()
        win = _load_win32()
        ctypes = win.ctypes
        user32 = win.user32
        candidates: list[tuple[int, str]] = []

        @win.WNDENUMPROC
        def collect(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, ctypes.cast(buffer, ctypes.c_wchar_p), length + 1)
            title = buffer.value
            if title:
                candidates.append((int(hwnd), title))
            return True

        user32.EnumWindows(collect, 0)
        self._hwnd = select_window(candidates, self._title)
        return self._hwnd

    def _require_hwnd(self) -> int:
        win = _load_win32()
        if self._hwnd is None:
            raise DesktopStateError("desktop driver is not attached to a window")
        if not win.user32.IsWindow(self._hwnd):
            raise DesktopStateError(f"target window {self._hwnd} is gone")
        return self._hwnd

    def focus(self) -> bool:
        """Bring the target window to the foreground; False if that fails.

        Windows blocks ``SetForegroundWindow`` from a process that does not
        own the foreground, so the call is made while attached to the current
        foreground thread's input queue (the standard workaround). Only called
        from :meth:`DesktopGameEnv.reset` when ``refocus=True``.
        """
        hwnd = getattr(self, "_hwnd", None)
        if hwnd is None:
            return False
        try:
            win = _load_win32()
            user32, kernel32 = win.user32, win.kernel32
            if not user32.IsWindow(hwnd):
                return False
            foreground = user32.GetForegroundWindow() or 0
            if foreground == hwnd:
                return True
            foreground_thread = (
                user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
            )
            current_thread = kernel32.GetCurrentThreadId()
            attached = False
            if foreground_thread and foreground_thread != current_thread:
                attached = bool(user32.AttachThreadInput(foreground_thread, current_thread, True))
            try:
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
                user32.SetFocus(hwnd)
            finally:
                if attached:
                    user32.AttachThreadInput(foreground_thread, current_thread, False)
            return (user32.GetForegroundWindow() or 0) == hwnd
        except Exception:  # noqa: BLE001 - focus is a bool query, never a raise
            return False

    def client_rect(self) -> tuple[int, int, int, int]:
        """Current client area as screen ``(x, y, width, height)``; re-queried."""
        win = _load_win32()
        ctypes = win.ctypes
        user32 = win.user32
        hwnd = self._require_hwnd()
        rect = win.RECT()
        if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
            raise DesktopStateError("GetClientRect failed for the target window")
        origin = win.POINT(0, 0)
        if not user32.ClientToScreen(hwnd, ctypes.byref(origin)):
            raise DesktopStateError("ClientToScreen failed for the target window")
        return client_rect_to_screen(
            (rect.left, rect.top, rect.right, rect.bottom), (origin.x, origin.y)
        )

    # -- capture -----------------------------------------------------------
    def _capture_dib(
        self, hwnd: int, rect: tuple[int, int, int, int], *, printwindow: bool
    ) -> np.ndarray:
        win = _load_win32()
        ctypes = win.ctypes
        user32 = win.user32
        gdi32 = win.gdi32
        width, height = rect[2], rect[3]
        window_dc = None
        mem_dc = None
        bitmap = None
        old_object = None
        try:
            window_dc = user32.GetDC(hwnd)
            if not window_dc:
                raise DesktopStateError("GetDC failed for the target window")
            mem_dc = gdi32.CreateCompatibleDC(window_dc)
            if not mem_dc:
                raise DesktopStateError("CreateCompatibleDC failed")
            dib_width, dib_height, bit_count, compression = dib_header_args(width, height)
            info = win.BITMAPINFO()
            header = info.bmiHeader
            header.biSize = ctypes.sizeof(win.BITMAPINFOHEADER)
            header.biWidth = dib_width
            header.biHeight = dib_height
            header.biPlanes = 1
            header.biBitCount = bit_count
            header.biCompression = compression
            header.biSizeImage = width * height * 4
            bits = ctypes.c_void_p()
            bitmap = gdi32.CreateDIBSection(
                mem_dc, ctypes.byref(info), _DIB_RGB_COLORS, ctypes.byref(bits), None, 0
            )
            if not bitmap or not bits.value:
                raise DesktopStateError("CreateDIBSection failed")
            old_object = gdi32.SelectObject(mem_dc, bitmap)
            if not old_object:
                raise DesktopStateError("SelectObject failed")
            if printwindow:
                ok = user32.PrintWindow(hwnd, mem_dc, _PW_CLIENTONLY | _PW_RENDERFULLCONTENT)
                if not ok:
                    raise DesktopStateError("PrintWindow failed")
            else:
                ok = gdi32.BitBlt(mem_dc, 0, 0, width, height, window_dc, 0, 0, _SRCCOPY)
                if not ok:
                    raise DesktopStateError("BitBlt failed")
            buffer = ctypes.string_at(bits.value, width * height * 4)
            return bgra_buffer_to_rgb(buffer, width, height)
        finally:
            if mem_dc and old_object:
                try:
                    gdi32.SelectObject(mem_dc, old_object)
                except Exception:  # noqa: BLE001 - cleanup is best effort
                    pass
            if bitmap:
                try:
                    gdi32.DeleteObject(bitmap)
                except Exception:  # noqa: BLE001 - cleanup is best effort
                    pass
            if mem_dc:
                try:
                    gdi32.DeleteDC(mem_dc)
                except Exception:  # noqa: BLE001 - cleanup is best effort
                    pass
            if window_dc:
                try:
                    user32.ReleaseDC(hwnd, window_dc)
                except Exception:  # noqa: BLE001 - cleanup is best effort
                    pass

    def _capture_printwindow(self, hwnd: int, rect: tuple[int, int, int, int]) -> np.ndarray:
        return self._capture_dib(hwnd, rect, printwindow=True)

    def _capture_gdi(self, hwnd: int, rect: tuple[int, int, int, int]) -> np.ndarray:
        return self._capture_dib(hwnd, rect, printwindow=False)

    def _capture_mss(self, rect: tuple[int, int, int, int]) -> np.ndarray:
        if self._mss is None:
            import mss

            factory = getattr(mss, "MSS", None) or mss.mss
            self._mss = factory()
        x, y, width, height = (int(v) for v in rect)
        shot = self._mss.grab({"left": x, "top": y, "width": width, "height": height})
        pixels = np.asarray(shot, dtype=np.uint8)
        if pixels.size != width * height * 4:
            raise DesktopStateError(
                f"mss capture returned {pixels.shape}, expected {(height, width, 4)}"
            )
        return bgra_buffer_to_rgb(pixels.tobytes(), width, height)

    def capture(self) -> np.ndarray:
        """Client-area pixels as uint8 HxWx3 RGB.

        Backends are tried in order (auto: printwindow, GDI BitBlt, mss);
        the first non-all-black frame wins. If every backend succeeds but
        yields black, the last successful frame is returned as-is.
        """
        win = _load_win32()
        user32 = win.user32
        hwnd = self._require_hwnd()
        if user32.IsIconic(hwnd):
            raise DesktopStateError("target window is minimized; cannot capture it")
        rect = self.client_rect()
        if rect[2] <= 0 or rect[3] <= 0:
            raise DesktopStateError(f"target window client area is empty: {rect!r}")
        # Foreground fast path: when this window is in the foreground and mss
        # is importable, a screen grab (~5-15 ms) usually beats PrintWindow.
        # Any failure (or an all-black frame) falls through unchanged to the
        # printwindow -> gdi -> mss chain below; never raises from here.
        try:
            get_foreground = getattr(user32, "GetForegroundWindow", None)
            is_foreground = get_foreground is not None and (get_foreground() or 0) == hwnd
        except Exception:  # noqa: BLE001 - the fast path must never raise
            is_foreground = False
        if is_foreground:
            try:
                import mss  # noqa: F401 - fast path requires mss to import
            except Exception:  # noqa: BLE001 - fall through to the chain below
                pass
            else:
                try:
                    fast_frame = self._capture_mss(rect)
                    if (
                        isinstance(fast_frame, np.ndarray)
                        and fast_frame.ndim == 3
                        and fast_frame.shape[2] == 3
                        and fast_frame.dtype == np.uint8
                        and fast_frame.shape[0] == rect[3]
                        and fast_frame.shape[1] == rect[2]
                        and fast_frame.any()
                    ):
                        return fast_frame
                except Exception:  # noqa: BLE001 - fall through to the chain below
                    pass
        order = (
            ["printwindow", "gdi", "mss"]
            if self._capture_backend == "auto"
            else [self._capture_backend]
        )
        backends = {
            "printwindow": lambda: self._capture_printwindow(hwnd, rect),
            "gdi": lambda: self._capture_gdi(hwnd, rect),
            "mss": lambda: self._capture_mss(rect),
        }
        errors: list[str] = []
        last_frame: np.ndarray | None = None
        for name in order:
            try:
                frame = backends[name]()
                if (
                    not isinstance(frame, np.ndarray)
                    or frame.ndim != 3
                    or frame.shape[2] != 3
                    or frame.dtype != np.uint8
                    or frame.shape[0] != rect[3]
                    or frame.shape[1] != rect[2]
                ):
                    raise DesktopStateError(
                        f"{name} capture returned unexpected frame "
                        f"{getattr(frame, 'shape', type(frame))}"
                    )
            except Exception as exc:  # noqa: BLE001 - try the next backend
                errors.append(f"{name}: {exc}")
                continue
            if frame.any():
                return frame
            last_frame = frame
        if last_frame is not None:
            return last_frame
        raise DesktopStateError(
            "all capture backends failed for window "
            f"{self._title!r}: " + ("; ".join(errors) or "no backend available")
        )

    # -- input -------------------------------------------------------------
    def _check_foreground(self) -> int:
        win = _load_win32()
        hwnd = self._require_hwnd()
        foreground = win.user32.GetForegroundWindow() or 0
        if foreground != hwnd:
            raise ForegroundLostError(
                f"target window {hwnd} is not in the foreground "
                f"(foreground={foreground}); refusing to send input"
            )
        return hwnd

    def _send(self, inputs: list) -> None:
        win = _load_win32()
        ctypes = win.ctypes
        count = len(inputs)
        array = (win.INPUT * count)(*inputs)
        sent = win.user32.SendInput(count, array, ctypes.sizeof(win.INPUT))
        if sent != count:
            raise OSError(f"SendInput delivered {sent} of {count} inputs")

    def _key_input(self, key: str, up: bool):
        win = _load_win32()
        try:
            scan, extended = scancode_for(key)
        except ValueError:
            if len(key) != 1:
                raise
            user32 = win.user32
            vk_scan = user32.VkKeyScanW(key)
            if vk_scan == -1:
                raise ValueError(f"unknown key {key!r}") from None
            scan = user32.MapVirtualKeyW(vk_scan & 0xFF, 0) & 0xFF
            if not scan:
                raise ValueError(f"unknown key {key!r}") from None
            extended = False
        flags = _KEYEVENTF_SCANCODE
        if extended:
            flags |= _KEYEVENTF_EXTENDEDKEY
        if up:
            flags |= _KEYEVENTF_KEYUP
        keyboard = win.KEYBDINPUT(wVk=0, wScan=int(scan), dwFlags=flags, time=0, dwExtraInfo=None)
        return win.INPUT(type=1, u=win.INPUTUNION(ki=keyboard))

    def _mouse_input(self, dx: int, dy: int, flags: int, mouse_data: int = 0):
        win = _load_win32()
        mouse = win.MOUSEINPUT(
            dx=int(dx),
            dy=int(dy),
            mouseData=int(mouse_data),
            dwFlags=int(flags),
            time=0,
            dwExtraInfo=None,
        )
        return win.INPUT(type=0, u=win.INPUTUNION(mi=mouse))

    def _virtual_desktop(self) -> tuple[int, int, int, int]:
        user32 = _load_win32().user32
        return (
            int(user32.GetSystemMetrics(_SM_XVIRTUALSCREEN)),
            int(user32.GetSystemMetrics(_SM_YVIRTUALSCREEN)),
            int(user32.GetSystemMetrics(_SM_CXVIRTUALSCREEN)),
            int(user32.GetSystemMetrics(_SM_CYVIRTUALSCREEN)),
        )

    def _absolute_input(self, x: float, y: float):
        absolute_x, absolute_y = absolute_mouse_coords(
            float(x), float(y), self.client_rect(), self._virtual_desktop()
        )
        return self._mouse_input(
            absolute_x,
            absolute_y,
            _MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK,
        )

    def wait(self, ms: int) -> None:
        if not _is_int(ms) or ms < 0:
            raise ValueError(f"ms must be a non-negative int, got {ms!r}")
        if ms:
            time.sleep(ms / 1000.0)

    def _held_list(self, name: str) -> list:
        held = getattr(self, name, None)
        if held is None:
            held = []
            try:
                setattr(self, name, held)
            except Exception:  # noqa: BLE001 - tracking is best effort only
                pass
        return held

    def _track_press(self, name: str, value: str) -> None:
        held = self._held_list(name)
        if value not in held:
            held.append(value)

    def _track_release(self, name: str, value: str) -> None:
        held = self._held_list(name)
        if value in held:
            held.remove(value)

    def key_down(self, key: str) -> None:
        if not isinstance(key, str) or not key:
            raise ValueError(f"key must be a non-empty string, got {key!r}")
        self._check_foreground()
        self._send([self._key_input(key, False)])
        self._track_press("_held_keys", key)

    def key_up(self, key: str, *, guarded: bool = True) -> None:
        """Release ``key``. ``guarded=False`` skips the foreground check (cleanup only)."""
        if not isinstance(key, str) or not key:
            raise ValueError(f"key must be a non-empty string, got {key!r}")
        if guarded:
            self._check_foreground()
        self._send([self._key_input(key, True)])
        self._track_release("_held_keys", key)

    def mouse_move_relative(self, dx: int, dy: int) -> None:
        if not _is_int(dx) or not _is_int(dy):
            raise ValueError(f"dx/dy must be ints, got {(dx, dy)!r}")
        self._check_foreground()
        self._send([self._mouse_input(dx, dy, _MOUSEEVENTF_MOVE)])

    def mouse_move_absolute(self, x: float, y: float) -> None:
        if not _is_number(x) or not _is_number(y):
            raise ValueError(f"x/y must be numbers, got {(x, y)!r}")
        self._check_foreground()
        self._send([self._absolute_input(float(x), float(y))])

    def mouse_button(self, button: str, down: bool, *, guarded: bool = True) -> None:
        """Press/release a button. ``guarded=False`` is cleanup releases only."""
        flag = _BUTTON_FLAGS.get((button, bool(down)))
        if flag is None:
            raise ValueError(f"button must be 'left', 'right' or 'middle', got {button!r}")
        if guarded:
            self._check_foreground()
        elif down:
            raise ValueError(
                "guarded=False is only for cleanup releases; it can never click or type"
            )
        self._send([self._mouse_input(0, 0, flag)])
        if down:
            self._track_press("_held_buttons", button)
        else:
            self._track_release("_held_buttons", button)

    def mouse_click(self, x: float, y: float, button: str = "left") -> None:
        """Absolute move + press + release in ONE ``SendInput`` call."""
        if not _is_number(x) or not _is_number(y):
            raise ValueError(f"x/y must be numbers, got {(x, y)!r}")
        down_flag = _BUTTON_FLAGS.get((button, True))
        up_flag = _BUTTON_FLAGS.get((button, False))
        if down_flag is None or up_flag is None:
            raise ValueError(f"button must be 'left', 'right' or 'middle', got {button!r}")
        self._check_foreground()
        move = self._absolute_input(float(x), float(y))
        self._send(
            [
                move,
                self._mouse_input(0, 0, down_flag),
                self._mouse_input(0, 0, up_flag),
            ]
        )

    def mouse_wheel(self, dx: int, dy: int) -> None:
        """Wheel with browser sign conventions: ``mouseData=-dy`` / ``dx``."""
        if not _is_int(dx) or not _is_int(dy):
            raise ValueError(f"dx/dy must be ints, got {(dx, dy)!r}")
        if not dx and not dy:
            return
        self._check_foreground()
        inputs = []
        if dy:
            inputs.append(self._mouse_input(0, 0, _MOUSEEVENTF_WHEEL, _clamp_int16(-dy)))
        if dx:
            inputs.append(self._mouse_input(0, 0, _MOUSEEVENTF_HWHEEL, _clamp_int16(dx)))
        self._send(inputs)

    def release_all(self) -> None:
        """Best-effort release of every key/button this driver currently holds.

        Mirrors the unguarded releases in :meth:`DesktopGameEnv.execute`:
        keys and buttons come up in reverse press order with
        ``guarded=False`` so a lost foreground cannot leave input stuck.
        Never raises; safe when nothing is held, and a no-op off Windows.
        """
        if sys.platform != "win32":
            return
        try:
            keys = list(getattr(self, "_held_keys", None) or [])
            buttons = list(getattr(self, "_held_buttons", None) or [])
        except Exception:  # noqa: BLE001 - release_all must never raise
            return
        try:
            self._held_keys = []
        except Exception:  # noqa: BLE001 - release_all must never raise
            pass
        try:
            self._held_buttons = []
        except Exception:  # noqa: BLE001 - release_all must never raise
            pass
        for key in reversed(keys):
            try:
                self.key_up(key, guarded=False)
            except Exception:  # noqa: BLE001 - each release is best effort
                pass
        for button in reversed(buttons):
            try:
                self.mouse_button(button, False, guarded=False)
            except Exception:  # noqa: BLE001 - each release is best effort
                pass

    def close(self) -> None:
        self._hwnd = None
        mss = getattr(self, "_mss", None)
        self._mss = None
        if mss is not None:
            try:
                close = getattr(mss, "close", None)
                if callable(close):
                    close()
            except Exception:  # noqa: BLE001 - teardown is best effort
                pass

    def __enter__(self) -> DesktopDriver:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()


# -- env bridge ----------------------------------------------------------------


class DesktopGameEnv:
    """``BrowserGameEnv``-shaped bridge over a live window via :class:`DesktopDriver`.

    ``seed`` in :meth:`reset` is accepted for API compatibility and ignored:
    a live window cannot be reseeded. Observations always carry a frame and
    ``dom_state=None``; input is never refocused implicitly -- :meth:`reset`
    is the only place ``driver.focus()`` runs, and only with ``refocus=True``.
    """

    def __init__(
        self,
        title: str,
        *,
        driver: Any = None,
        settle_ms: int = 0,
        reset_settle_ms: int = 0,
        refocus: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ):
        if not isinstance(title, str) or not title:
            raise ValueError("title must be a non-empty string")
        if not _is_int(settle_ms) or settle_ms < 0:
            raise ValueError(f"settle_ms must be a non-negative int, got {settle_ms!r}")
        if not _is_int(reset_settle_ms) or reset_settle_ms < 0:
            raise ValueError(f"reset_settle_ms must be a non-negative int, got {reset_settle_ms!r}")
        if not callable(clock):
            raise ValueError("clock must be callable")
        self._title = title
        self.settle_ms = settle_ms
        self.reset_settle_ms = reset_settle_ms
        self.refocus = bool(refocus)
        self._clock = clock
        self._driver = driver
        self._attached = False
        self._step = 0
        self._closed = False

    @property
    def title(self) -> str:
        return self._title

    @property
    def url(self) -> str:
        return f"window:{self._title}"

    @property
    def supports_dom(self) -> bool:
        return False

    @property
    def driver(self) -> Any:
        if self._closed:
            raise DesktopStateError("environment is closed")
        if self._driver is None:
            created = DesktopDriver(self._title)
            created.attach()
            self._driver = created
            self._attached = True
        return self._driver

    def _ensure_attached(self) -> Any:
        driver = self.driver
        if not self._attached:
            attach = getattr(driver, "attach", None)
            if callable(attach):
                attach()
            self._attached = True
        return driver

    def observe(self) -> Observation:
        driver = self._ensure_attached()
        frame = driver.capture()
        return Observation(
            frame=frame,
            dom_state=None,
            url=self.url,
            step=self._step,
            ts_ms=float(self._clock()) * 1000.0,
        )

    def execute(self, action: Action) -> None:
        if isinstance(action, KeyAction):
            if not action.keys:  # explicit NOOP: emits nothing, needs no foreground
                return
            driver = self.driver
            pressed: list[str] = []
            try:
                for key in action.keys:
                    driver.key_down(key)
                    pressed.append(key)
                if action.hold_ms:
                    driver.wait(action.hold_ms)
            finally:
                for key in reversed(pressed):  # never leave a key stuck down
                    driver.key_up(key, guarded=False)
            return
        if isinstance(action, ClickSequence):
            if action.clicks or action.settle_ms:
                driver = self.driver
                for click in action.clicks:
                    driver.mouse_click(click.x, click.y, click.button)
                    if click.delay_ms:
                        driver.wait(click.delay_ms)
                if action.settle_ms:
                    driver.wait(action.settle_ms)
            return
        if isinstance(action, MouseDelta):
            driver = self.driver
            buttons = tuple(action.buttons)
            pressed_buttons: list[str] = []
            try:
                for button in buttons:
                    driver.mouse_button(button, True)
                    pressed_buttons.append(button)
                driver.mouse_move_relative(action.dx, action.dy)
                if pressed_buttons and action.hold_ms:
                    driver.wait(action.hold_ms)
            finally:
                for button in reversed(pressed_buttons):
                    driver.mouse_button(button, False, guarded=False)
            return
        if isinstance(action, MouseDrag):
            driver = self.driver
            driver.mouse_move_absolute(action.start_x, action.start_y)
            pressed = False
            try:
                driver.mouse_button(action.button, True)
                pressed = True
                if action.hold_ms:
                    driver.wait(action.hold_ms)
                for index in range(1, action.steps + 1):
                    if index == action.steps:
                        x, y = action.end_x, action.end_y
                    else:
                        fraction = index / action.steps
                        x = action.start_x + (action.end_x - action.start_x) * fraction
                        y = action.start_y + (action.end_y - action.start_y) * fraction
                    driver.mouse_move_absolute(x, y)
            finally:
                if pressed:
                    driver.mouse_button(action.button, False, guarded=False)
            return
        if isinstance(action, ScrollAction):
            driver = self.driver
            if action.x is not None:
                driver.mouse_move_absolute(action.x, action.y)
            driver.mouse_wheel(action.dx, action.dy)
            if action.settle_ms:
                driver.wait(action.settle_ms)
            return
        raise ValueError(f"unsupported action {action!r}")

    def step(self, action: Action) -> Observation:
        driver = self._ensure_attached()
        self.execute(action)
        if self.settle_ms:
            driver.wait(self.settle_ms)
        self._step += 1
        return self.observe()

    def wait(self, ms: int) -> None:
        if not _is_int(ms) or ms < 0:
            raise ValueError(f"ms must be a non-negative int, got {ms!r}")
        self.driver.wait(ms)

    def release_all(self) -> None:
        """Release held keys/buttons on the current driver, if one exists.

        Delegates without attaching or creating a driver, without any
        foreground check, and never raises.
        """
        try:
            driver = getattr(self, "_driver", None)
            if driver is None:
                return
            release = getattr(driver, "release_all", None)
            if callable(release):
                release()
        except Exception:  # noqa: BLE001 - release_all must never raise
            pass

    def reset(self, *, seed: int | None = None) -> Observation:
        """Start a new episode on the live window. ``seed`` is ignored (see class doc)."""
        self._step = 0
        driver = self._ensure_attached()
        if self.refocus:
            focus = getattr(driver, "focus", None)
            focused = bool(focus()) if callable(focus) else False
            if not focused:
                raise ForegroundLostError(
                    f"window {self._title!r} could not be brought to the foreground"
                )
        if self.reset_settle_ms:
            driver.wait(self.reset_settle_ms)
        return self.observe()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._attached = False
        if self._driver is not None:
            try:
                self._driver.close()
            finally:
                self._driver = None

    def __enter__(self) -> DesktopGameEnv:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()
