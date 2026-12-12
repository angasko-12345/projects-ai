"""Windows desktop integration: shortcut creation and system tray icon.

Standard library only. Shortcut paths travel to PowerShell through
environment variables, never through string interpolation into the script,
so a path containing quotes or PowerShell metacharacters cannot inject
commands. The tray loop is a blocking Win32 message loop; callers run it
on a daemon thread.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import os
import re
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Any

from .constants import DEFAULT_SERVER_PORT

__all__ = [
    "create_desktop_shortcut",
    "shortcut_script",
    "tray_available",
    "tray_main",
]

_TRAY_CALLBACK = 0x0414  # WM_USER + 20
_CMD_OPEN_GUI = 1001
_CMD_TUNNEL_STATUS = 1002
_CMD_QUIT = 1003
_NIM_ADD = 0x00000000
_NIM_DELETE = 0x00000002
_NIF_MESSAGE = 0x00000001
_NIF_ICON = 0x00000002
_NIF_TIP = 0x00000004
_WM_DESTROY = 0x0002
_WM_COMMAND = 0x0111
_WM_CONTEXTMENU = 0x007B
_WM_LBUTTONDBLCLK = 0x0203
_WM_RBUTTONUP = 0x0205
_IDI_APPLICATION = 32512
_TPM_RIGHTBUTTON = 0x0002
_MF_STRING = 0x0000
_MF_SEPARATOR = 0x0800


def _product_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def _desktop_dir() -> Path:
    return Path.home() / "Desktop"


def tray_available() -> bool:
    """True when this platform can show a Win32 tray icon."""
    return sys.platform.startswith("win")


def shortcut_script(target: Any = None, workdir: Any = None, name: Any = None) -> str:
    """Return the PowerShell text used to create the shortcut.

    The ``target``, ``workdir`` and ``name`` arguments are deliberately not
    interpolated into the returned text. ``create_desktop_shortcut`` passes
    the real values through the ``AB_SHORTCUT_*`` environment variables and
    the script reads them back with ``$env:``, so no caller supplied path
    can break out of a quoted string or inject PowerShell. Every literal
    in the script is a fixed single quoted string.
    """
    del target, workdir, name  # values travel via env vars, see docstring
    lines = [
        "$ErrorActionPreference = 'Stop'",
        "$shell = New-Object -ComObject WScript.Shell",
        "$shortcut = $shell.CreateShortcut($env:AB_SHORTCUT_PATH)",
        "$cmdExe = $env:AB_SHORTCUT_CMD",
        "if (-not $cmdExe) { $cmdExe = 'cmd.exe' }",
        "$shortcut.TargetPath = $cmdExe",
        "$shortcut.Arguments = '/c \"' + $env:AB_SHORTCUT_TARGET + '\"'",
        "$shortcut.WorkingDirectory = $env:AB_SHORTCUT_WORKDIR",
        "if ($env:AB_SHORTCUT_NAME) { $shortcut.Description = $env:AB_SHORTCUT_NAME }",
        "$shortcut.WindowStyle = 1",
        "$shortcut.Save()",
    ]
    return "; ".join(lines)


def _safe_shortcut_name(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]', "_", str(name or "")).strip().rstrip(".")
    return cleaned or "Agent Bridge"


def create_desktop_shortcut(
    name: str = "Agent Bridge",
    target_cmd: str | Path | None = None,
    working_dir: str | Path | None = None,
) -> Path:
    """Create a Desktop shortcut that launches the bridge via cmd.exe.

    Windows only. Raises RuntimeError on other platforms, when PowerShell
    cannot be run, or when it exits nonzero. Returns the shortcut path.
    """
    if not tray_available():
        raise RuntimeError("desktop shortcuts are only supported on Windows")

    product_dir = _product_dir()
    workdir = Path(working_dir).expanduser() if working_dir else product_dir
    target = Path(target_cmd).expanduser() if target_cmd else product_dir / "start-bridge.cmd"
    desktop_dir = _desktop_dir()
    desktop_dir.mkdir(parents=True, exist_ok=True)
    shortcut_path = desktop_dir / f"{_safe_shortcut_name(name)}.lnk"

    cmd_exe = (
        os.environ.get("ComSpec")
        or shutil.which("cmd")
        or str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "cmd.exe")
    )
    env = dict(os.environ)
    env.update(
        {
            "AB_SHORTCUT_TARGET": str(target),
            "AB_SHORTCUT_WORKDIR": str(workdir),
            "AB_SHORTCUT_PATH": str(shortcut_path),
            "AB_SHORTCUT_NAME": str(name),
            "AB_SHORTCUT_CMD": str(cmd_exe),
        }
    )
    script = shortcut_script(target, workdir, name)
    command = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        script,
    ]
    try:
        result = subprocess.run(
            command,
            env=env,
            timeout=30,
            capture_output=True,
            text=True,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("timed out creating desktop shortcut after 30 seconds") from exc
    except OSError as exc:
        raise RuntimeError(f"could not run PowerShell to create shortcut: {exc}") from exc
    if int(getattr(result, "returncode", 1) or 0) != 0:
        tail = (
            str(getattr(result, "stderr", "") or "") or str(getattr(result, "stdout", "") or "")
        ).strip()[-1000:]
        raise RuntimeError(f"failed to create desktop shortcut: {tail or 'unknown error'}")
    return shortcut_path


try:

    class _Point(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    class _Msg(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("message", wintypes.UINT),
            ("wParam", wintypes.WPARAM),
            ("lParam", wintypes.LPARAM),
            ("time", wintypes.DWORD),
            ("pt", _Point),
            ("lPrivate", wintypes.DWORD),
        ]

    class _NotifyIconDataW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", ctypes.c_void_p),
            ("szTip", ctypes.c_wchar * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", ctypes.c_wchar * 256),
            ("uVersion", wintypes.UINT),
            ("szInfoTitle", ctypes.c_wchar * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", ctypes.c_byte * 16),
            ("hBalloonIcon", ctypes.c_void_p),
        ]

    _WndProcType = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    )

    class _WndClassW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", _WndProcType),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", ctypes.c_void_p),
            ("hIcon", ctypes.c_void_p),
            ("hCursor", ctypes.c_void_p),
            ("hbrBackground", ctypes.c_void_p),
            ("lpszMenuName", ctypes.c_wchar_p),
            ("lpszClassName", ctypes.c_wchar_p),
        ]
except AttributeError:  # non-Windows ctypes has no WINFUNCTYPE/wintypes HWND
    _Point = _Msg = _NotifyIconDataW = _WndClassW = object  # type: ignore[assignment]
    _WndProcType = object  # type: ignore[assignment]


def tray_main(
    on_quit: Any = None,
    gui_url: str = f"http://127.0.0.1:{DEFAULT_SERVER_PORT}/",
    bootstrap_code: str = "",
) -> int:
    """Run a blocking Windows tray message loop. Returns 0 on clean quit.

    On non-Windows platforms this prints guidance and returns 1 without
    touching any GUI API. ``on_quit`` (if given) is invoked when the user
    picks Quit, after the tray icon has been deleted, before the loop ends.
    """
    if not tray_available():
        print(
            "system tray is only supported on Windows; "
            "run 'agent-bridge launch' without --tray on this platform",
            flush=True,
        )
        return 1

    url = str(gui_url or f"http://127.0.0.1:{DEFAULT_SERVER_PORT}/")
    code_text = bootstrap_code if isinstance(bootstrap_code, str) else ""
    if code_text and "bootstrap=" not in url:
        url = url + ("&" if "?" in url else "?") + "bootstrap=" + code_text
    class_name = "AgentBridgeTrayWindow"
    state: dict[str, Any] = {"hwnd": None, "added": False, "quitting": False}
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetModuleHandleW.restype = ctypes.c_void_p
    kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    user32.LoadIconW.restype = ctypes.c_void_p
    user32.LoadIconW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]

    def open_gui() -> None:
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001 - opening a browser is best effort
            pass

    def delete_tray_icon() -> None:
        if state.get("added") and state.get("hwnd"):
            nid = _NotifyIconDataW()
            nid.cbSize = ctypes.sizeof(_NotifyIconDataW)
            nid.hWnd = state["hwnd"]
            nid.uID = 1
            shell32.Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(nid))
            state["added"] = False

    def quit_tray() -> None:
        if state.get("quitting"):
            return
        state["quitting"] = True
        delete_tray_icon()
        if state.get("hwnd"):
            user32.DestroyWindow(state["hwnd"])
        if on_quit is not None:
            try:
                on_quit()
            except Exception:  # noqa: BLE001 - quit must still complete
                pass
        user32.PostQuitMessage(0)

    def show_menu(hwnd: Any) -> None:
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        try:
            user32.AppendMenuW(menu, _MF_STRING, _CMD_OPEN_GUI, "Open GUI")
            user32.AppendMenuW(menu, _MF_STRING, _CMD_TUNNEL_STATUS, "Tunnel Status")
            user32.AppendMenuW(menu, _MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, _MF_STRING, _CMD_QUIT, "Quit")
            point = _Point()
            user32.GetCursorPos(ctypes.byref(point))
            user32.SetForegroundWindow(hwnd)
            user32.TrackPopupMenu(
                menu,
                0x0100 | _TPM_RIGHTBUTTON,  # TPM_RIGHTALIGN | TPM_RIGHTBUTTON
                point.x,
                point.y,
                0,
                hwnd,
                None,
            )
        finally:
            user32.DestroyMenu(menu)

    def wnd_proc(hwnd: Any, msg: int, w_param: Any, l_param: Any) -> int:
        if msg == _TRAY_CALLBACK:
            mouse_msg = int(l_param) & 0xFFFF
            if mouse_msg in (_WM_RBUTTONUP, _WM_CONTEXTMENU):
                show_menu(hwnd)
            elif mouse_msg == _WM_LBUTTONDBLCLK:
                open_gui()
            return 0
        if msg == _WM_CONTEXTMENU:
            show_menu(hwnd)
            return 0
        if msg == _WM_COMMAND:
            cmd_id = int(w_param) & 0xFFFF
            if cmd_id in (_CMD_OPEN_GUI, _CMD_TUNNEL_STATUS):
                open_gui()
            elif cmd_id == _CMD_QUIT:
                quit_tray()
            return 0
        if msg == _WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, w_param, l_param)

    proc = _WndProcType(wnd_proc)
    hinstance = kernel32.GetModuleHandleW(None)
    wc = _WndClassW()
    wc.lpfnWndProc = proc
    wc.hInstance = hinstance
    wc.lpszClassName = class_name
    atom = user32.RegisterClassW(ctypes.byref(wc))
    if not atom and ctypes.get_last_error() != 1410:  # ERROR_CLASS_ALREADY_EXISTS
        print("error: could not register tray window class", flush=True)
        return 1

    hwnd = user32.CreateWindowExW(
        0,
        class_name,
        "Agent Bridge",
        0,
        0,
        0,
        0,
        0,
        ctypes.c_void_p(-3),  # HWND_MESSAGE
        None,
        hinstance,
        None,
    )
    if not hwnd:
        print("error: could not create tray window", flush=True)
        return 1
    state["hwnd"] = hwnd

    nid = _NotifyIconDataW()
    nid.cbSize = ctypes.sizeof(_NotifyIconDataW)
    nid.hWnd = hwnd
    nid.uID = 1
    nid.uFlags = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP
    nid.uCallbackMessage = _TRAY_CALLBACK
    try:
        nid.hIcon = user32.LoadIconW(None, ctypes.cast(_IDI_APPLICATION, ctypes.c_wchar_p))
    except Exception:  # noqa: BLE001 - default icon fallback is acceptable
        nid.hIcon = None
    nid.szTip = "Agent Bridge"
    try:
        if not shell32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(nid)):
            print("error: could not add tray icon", flush=True)
            return 1
        state["added"] = True
        msg = _Msg()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        return 0
    except Exception as exc:  # noqa: BLE001 - report, then clean up below
        print(f"error: tray loop failed: {exc}", flush=True)
        return 1
    finally:
        try:
            delete_tray_icon()
        finally:
            if state.get("hwnd") and not state.get("quitting"):
                try:
                    user32.DestroyWindow(state["hwnd"])
                except Exception:  # noqa: BLE001 - cleanup is best effort
                    pass
            try:
                user32.UnregisterClassW(class_name, hinstance)
            except Exception:  # noqa: BLE001 - cleanup is best effort
                pass
