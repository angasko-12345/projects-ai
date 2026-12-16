"""Operator abort poller (Ctrl+F12, Windows only).

The operator can stop a run at any time by holding Ctrl and F12 together.
Detection uses ``GetAsyncKeyState`` and applies a strict high-bit rule:
a key counts as down only when the high bit (``DOWN_MASK``, 0x8000) of the
returned SHORT is set. The low bit (0x0001, "pressed since the last call")
never counts as down, and bare F12 without Ctrl never counts as an abort.
The module imports cleanly on any platform; the Win32 call happens only
behind a lazy import inside :func:`ctrl_f12_down`, and every failure there
degrades to "not pressed" instead of raising.
"""

from __future__ import annotations

import os

VK_CONTROL = 0x11
VK_F12 = 0x7B
DOWN_MASK = 0x8000


class UserAbortError(RuntimeError):
    """Raised when the operator pressed Ctrl+F12."""


def _sig(func, restype, argtypes=None):
    """Best-effort signature declaration for a real ctypes function."""
    if func is None:
        return
    try:
        if restype is not None:
            func.restype = restype
        if argtypes is not None:
            func.argtypes = argtypes
    except (AttributeError, TypeError):
        pass


def _load_user32():
    """Return the real ``user32`` with ``GetAsyncKeyState`` declared.

    Raises ``OSError`` off Windows; callers that must never raise catch it.
    """
    if os.name != "nt":
        raise OSError(f"GetAsyncKeyState needs Windows (os.name={os.name!r})")
    import ctypes

    user32 = ctypes.windll.user32
    _sig(user32.GetAsyncKeyState, ctypes.c_short, [ctypes.c_int])
    return user32


def ctrl_f12_down(user32=None) -> bool:
    """True only when Ctrl and F12 are both physically down right now.

    Strict high-bit rule: both ``GetAsyncKeyState(VK_CONTROL)`` and
    ``GetAsyncKeyState(VK_F12)`` must have the high bit (``DOWN_MASK``,
    0x8000) set. The 0x0001 "pressed since last call" bit alone never
    counts, so a stale press or a bare F12 tap is not an abort.

    Any failure -- non-Windows, a missing function, an exception from the
    driver -- returns False. This function never raises.
    """
    try:
        if user32 is None:
            user32 = _load_user32()
        ctrl = user32.GetAsyncKeyState(VK_CONTROL)
        f12 = user32.GetAsyncKeyState(VK_F12)
        return bool((int(ctrl) & DOWN_MASK) != 0 and (int(f12) & DOWN_MASK) != 0)
    except Exception:
        return False


class AbortController:
    """Pollable Ctrl+F12 check for run loops. ``poll`` never raises."""

    def __init__(self, *, user32=None, poller=None) -> None:
        self._user32 = user32
        self._poller = poller

    def poll(self) -> bool:
        """True when the abort chord is down. Never raises.

        Uses the injected ``poller`` callable when one was given, else
        :func:`ctrl_f12_down`. Every exception is swallowed as False,
        applying the same strict high-bit rule as ``ctrl_f12_down``.
        """
        try:
            if self._poller is not None:
                return bool(self._poller())
            return bool(ctrl_f12_down(self._user32))
        except Exception:
            return False

    def check(self) -> None:
        """Raise :class:`UserAbortError` when the abort chord is down."""
        if self.poll():
            raise UserAbortError("aborted by Ctrl+F12")
