"""Pre-attach safety gate for desktop game targets (Windows only).

Before the agent attaches to a window it classifies the target by title
and owning process image name. Kernel anti-cheat targets are refused
outright -- there is no bypass parameter, no env var override, and no
"force" escape hatch anywhere in this module, by design. Live multiplayer
clients need an explicit interactive confirmation (or ``allow_live``).
Everything else attaches silently.

The module imports cleanly on any platform; Win32 calls happen only
behind lazy imports, and :func:`process_image_name` never raises.
"""

from __future__ import annotations

import inspect
import os
import sys
from dataclasses import dataclass

KERNEL_ANTI_CHEAT = ("valorant", "vanguard", "easyanticheat", "battleye")
LIVE_MULTIPLAYER = ("robloxplayerbeta", "robloxplayer")
SAFE_LOCAL = ("robloxstudiobeta", "robloxstudio")

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


class AttachRefusedError(RuntimeError):
    """The target may not be attached to."""


class AntiCheatRefusal(AttachRefusedError):
    """The target is protected by a kernel anti-cheat. Never attach."""


class LiveMultiplayerRefusal(AttachRefusedError):
    """The target is a live multiplayer client and was not confirmed."""


@dataclass(frozen=True)
class AttachVerdict:
    allowed: bool
    requires_confirmation: bool
    reason: str
    title: str
    process_name: str | None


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
    """Return the real ``user32`` with process-id lookup declared."""
    if os.name != "nt":
        raise OSError(f"process lookup needs Windows (os.name={os.name!r})")
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    _sig(
        user32.GetWindowThreadProcessId,
        wintypes.DWORD,
        [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)],
    )
    return user32


def _load_kernel32():
    """Return the real ``kernel32`` with process-image lookup declared."""
    if os.name != "nt":
        raise OSError(f"process lookup needs Windows (os.name={os.name!r})")
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    _sig(
        kernel32.OpenProcess,
        wintypes.HANDLE,
        [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD],
    )
    _sig(
        kernel32.QueryFullProcessImageNameW,
        wintypes.BOOL,
        [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)],
    )
    _sig(kernel32.CloseHandle, wintypes.BOOL, [wintypes.HANDLE])
    return kernel32


def process_image_name(hwnd, *, user32=None, kernel32=None) -> str | None:
    """Lowercased owning process image basename for ``hwnd``, or None.

    Chain: ``GetWindowThreadProcessId`` ->
    ``OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)`` ->
    ``QueryFullProcessImageNameW`` -> basename, lowercased. Returns None
    (never raises) on any failure: bad or non-positive handle, non-Windows,
    access denied on protected processes, or a failed query. A handle that
    was opened is always closed, success or failure.
    """
    try:
        if hwnd is None or isinstance(hwnd, bool):
            return None
        try:
            hwnd_value = int(hwnd)
        except (TypeError, ValueError):
            return None
        if hwnd_value <= 0:
            return None

        import ctypes

        user32_obj = user32 if user32 is not None else _load_user32()
        kernel32_obj = kernel32 if kernel32 is not None else _load_kernel32()

        pid = ctypes.c_ulong(0)
        user32_obj.GetWindowThreadProcessId(hwnd_value, ctypes.byref(pid))
        pid_value = int(pid.value)
        if pid_value <= 0:
            return None

        handle = kernel32_obj.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid_value)
        if not handle:
            return None
        try:
            buffer = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_ulong(len(buffer))
            ok = kernel32_obj.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size))
            if not ok:
                return None
            path = buffer.value
            if not path:
                return None
            name = path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
            if not name:
                return None
            return name.lower()
        finally:
            if handle:
                try:
                    kernel32_obj.CloseHandle(handle)
                except Exception:
                    pass
    except Exception:
        return None


def _matches_any(needles, haystacks) -> bool:
    return any(needle in haystack for needle in needles for haystack in haystacks)


def _normalized(text: str) -> str:
    """Lowercase alphanumeric-only form, so "Roblox Player" still matches."""
    return "".join(char for char in text.lower() if char.isalnum())


def classify_attach(title: str, process_name: str | None = None) -> AttachVerdict:
    """Classify a target by lowercase-substring match on title and process.

    Matching runs against the lowercased text and an alphanumeric-only
    normalization, so spaced titles such as "Roblox Player" match the
    compact process names. Match order matters. A kernel anti-cheat match
    refuses the attach; then a live-multiplayer match requires
    confirmation; anything else is allowed silently. ``SAFE_LOCAL`` names
    (Roblox Studio) are never classified as live multiplayer, even though
    they contain "roblox".
    """
    title_text = title or ""
    lowered = (title_text.lower(), (process_name or "").lower())
    normalized = tuple(_normalized(text) for text in lowered)
    haystacks = lowered + normalized

    if _matches_any(KERNEL_ANTI_CHEAT, haystacks):
        return AttachVerdict(False, False, "kernel anti-cheat target", title_text, process_name)

    is_safe_local = _matches_any(SAFE_LOCAL, haystacks)
    if not is_safe_local and _matches_any(LIVE_MULTIPLAYER, haystacks):
        return AttachVerdict(True, True, "live multiplayer client", title_text, process_name)

    return AttachVerdict(True, False, "", title_text, process_name)


def _target_label(verdict: AttachVerdict) -> str:
    label = repr(verdict.title)
    if verdict.process_name:
        label += f" (process {verdict.process_name!r})"
    return label


def _call_confirm(confirm, prompt):
    """Call an injected confirm with the prompt if it accepts one."""
    try:
        parameters = list(inspect.signature(confirm).parameters.values())
    except (TypeError, ValueError):
        try:
            return confirm(prompt)
        except TypeError:
            return confirm()
    takes_positional = any(
        parameter.kind
        in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.VAR_POSITIONAL,
        )
        for parameter in parameters
    )
    if takes_positional:
        return confirm(prompt)
    return confirm()


def _is_tty(isatty) -> bool:
    if isatty is None:
        try:
            return bool(sys.stdin.isatty())
        except Exception:
            return False
    if callable(isatty):
        try:
            return bool(isatty())
        except Exception:
            return False
    return bool(isatty)


def guard_attach(
    title,
    *,
    hwnd=None,
    allow_live=False,
    confirm=None,
    stream=None,
    isatty=None,
    user32=None,
    kernel32=None,
    process_name=None,
) -> AttachVerdict:
    """Gate an attach. Returns the verdict, or raises a refusal.

    Kernel anti-cheat targets raise :class:`AntiCheatRefusal` with a
    zero-bypass policy: no override exists. Live multiplayer verdicts
    return immediately when ``allow_live`` is set; otherwise one warning
    line is written to ``stream`` (default ``sys.stderr``), non-tty runs
    raise :class:`LiveMultiplayerRefusal` telling the operator to re-run
    with ``--allow-live``, and tty runs prompt via ``confirm`` (default
    ``input()``), accepting only y/yes.
    """
    resolved_name = process_name
    if resolved_name is None and hwnd is not None:
        resolved_name = process_image_name(hwnd, user32=user32, kernel32=kernel32)

    verdict = classify_attach(title, resolved_name)
    label = _target_label(verdict)

    if not verdict.allowed:
        raise AntiCheatRefusal(
            f"refusing to attach to kernel anti-cheat target {label}: "
            "zero-bypass policy -- no override, env var, or force flag "
            "can attach to this target"
        )

    if not verdict.requires_confirmation:
        return verdict

    if allow_live:
        return verdict

    stream_out = stream if stream is not None else sys.stderr
    stream_out.write(
        f"WARNING: {label} appears to be a live multiplayer client; "
        "attaching risks account penalties and live-session interference.\n"
    )

    if not _is_tty(isatty):
        raise LiveMultiplayerRefusal(
            f"refusing to attach to live multiplayer client {label} "
            "without confirmation in a non-interactive session; "
            "re-run with --allow-live to acknowledge the risk"
        )

    prompt = f"Attach to live multiplayer client {label} anyway? [y/N] "
    try:
        if confirm is None:
            answer = input(prompt)
        else:
            answer = _call_confirm(confirm, prompt)
    except EOFError:
        raise LiveMultiplayerRefusal(
            f"refusing to attach to live multiplayer client {label}: "
            "confirmation closed (EOF); re-run with --allow-live to "
            "acknowledge the risk"
        ) from None

    accepted = answer is True or (
        isinstance(answer, str) and answer.strip().lower() in ("y", "yes")
    )
    if not accepted:
        raise LiveMultiplayerRefusal(
            f"refusing to attach to live multiplayer client {label}: "
            "not confirmed; re-run with --allow-live to acknowledge the risk"
        )
    return verdict
