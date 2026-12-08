"""Launch the built ``AgentOps.exe`` and verify it works as a desktop application.

Usage from the ``agentops/`` product directory::

    python scripts/smoke_windows_exe.py [--exe dist/AgentOps.exe] [--timeout 90]

A successful PyInstaller build is not evidence of a working bundle. This script
double-click-equivalents the executable in two phases and asserts that it starts
with no Python on ``PATH`` and no ``PYTHONHOME``/``PYTHONPATH``, from an
unrelated working directory, with an isolated ``APPDATA`` so the developer's own
settings are never touched; that a real ``AgentOps`` main window appears; that
the launcher wrote its log; that the onefile extraction (``_MEI*``) lands in the
system temp directory named by ``TEMP``/``TMP`` and never in the working
directory; and that closing the window exits the process cleanly:

1. Copied-exe phase: a copy of the exe in a fresh temp workspace (the copy
   carries no integrity label from the build tree, so this phase exercises the
   frozen runtime generally).
2. In-place phase: the ORIGINAL ``dist/AgentOps.exe`` launched where it sits,
   with a fresh temp working directory outside the repo and a different fresh
   temp directory as ``TEMP``/``TMP``. This phase is what catches a Low
   mandatory label inherited from the build tree: a Low-labelled exe runs its
   bootloader at Low integrity, which cannot write up into a Medium system
   temp directory, so extraction fails before any window appears. The build
   script strips that label to Medium (see ``build_windows_exe.py``); this
   smoke NEVER relabels the exe itself -- if the in-place launch fails, it
   FAILs and names the exe's mandatory label as the likely cause.

Closing: during the first second or so of startup Qt recreates the main
window's native platform window more than once (successive visible
``AgentOps`` windows with different HWNDs). A ``WM_CLOSE`` posted to one of
those transient HWNDs can be lost when the native window is destroyed, which
made this smoke flake ~1 run in 15: the real (later) window stayed visible
and the process never exited. So the close sequence first waits for a
*stable* window (the same HWND visible across consecutive polls), posts
``WM_CLOSE``, and -- if the process is still alive -- re-finds the current
visible window and posts again, exactly as a user clicking the recreated
window's close button would. A PASS still requires the genuine process exit
code 0 within the bound; ``taskkill`` is only a backstop in ``finally``.

Cleanup: after a confirmed exit the temp workspace is deleted with retries
(a lingering ``_MEI`` payload handle must never mask the PASS/FAIL result
with a ``PermissionError`` from ``TemporaryDirectory``).
"""

from __future__ import annotations

import argparse
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EXE = ROOT / "dist" / "AgentOps.exe"
WINDOW_TITLE = "AgentOps"
WM_CLOSE = 0x0010
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
CLOSE_EXIT_TIMEOUT_SECONDS = 30.0
CLOSE_REPOST_INTERVAL_SECONDS = 4.0
STABLE_WINDOW_SECONDS = 2.0

_IS_WINDOWS = sys.platform == "win32"
# WINFUNCTYPE exists only on Windows; callbacks built from it are only ever
# invoked there, so fall back to CFUNCTYPE off-Windows to keep importable.
_WINFUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
WNDENUMPROC = _WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

# Handles are pointers: without explicit prototypes ctypes truncates them to
# 32 bits on x64 and the wrong window (or none) gets matched.
user32 = ctypes.WinDLL("user32", use_last_error=True) if _IS_WINDOWS else None
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True) if _IS_WINDOWS else None
if _IS_WINDOWS:
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL


def window_image_name(hwnd: int) -> str:
    """File name of the executable owning ``hwnd``, or an empty string."""
    process_id = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, process_id.value)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(512)
        buffer = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return Path(buffer.value).name
        return ""
    finally:
        kernel32.CloseHandle(handle)


def find_main_window(title: str, executable: str) -> int | None:
    """Return the handle of a visible top-level window of ``executable``, else ``None``."""
    found: list[int] = []

    def collect(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        if buffer.value == title and window_image_name(hwnd) == executable:
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(WNDENUMPROC(collect), 0)
    return found[0] if found else None


def python_free_environment(appdata: Path, temp: Path | None = None) -> dict[str, str]:
    """A copy of the environment with no Python reachable and an isolated APPDATA.

    When ``temp`` is given it becomes both ``TEMP`` and ``TMP`` -- the
    directories the PyInstaller bootloader extracts the onefile bundle into
    (``sys._MEIPASS``), which is exactly what the in-place phase asserts on.
    """
    env = {
        key: value for key, value in os.environ.items() if key not in ("PYTHONHOME", "PYTHONPATH")
    }
    kept = [
        entry
        for entry in env.get("PATH", "").split(os.pathsep)
        if not (Path(entry or ".") / "python.exe").exists()
    ]
    env["PATH"] = os.pathsep.join(kept)
    env["APPDATA"] = str(appdata)
    if temp is not None:
        env["TEMP"] = str(temp)
        env["TMP"] = str(temp)
    return env


def wait_for_window(executable: str, timeout: float) -> int | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        handle = find_main_window(WINDOW_TITLE, executable)
        if handle:
            return handle
        time.sleep(0.5)
    return None


def wait_for_stable_window(
    executable: str,
    timeout: float,
    stable_for: float = STABLE_WINDOW_SECONDS,
    find: Callable[[str, str], int | None] = find_main_window,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> int | None:
    """Wait until the same visible window HWND persists for ``stable_for`` seconds.

    Qt recreates the main window's native platform window during startup, so
    the first visible ``AgentOps`` window is often a transient HWND that is
    destroyed ~a second later. Posting ``WM_CLOSE`` to such an HWND loses the
    close (measured: ~1 in 15 immediate closes). Requiring the same HWND to
    stay visible across polls spanning ``stable_for`` seconds means the
    window that gets closed is the settled one. ``find``/``sleep``/``monotonic``
    are seams for tests.
    """
    deadline = monotonic() + timeout
    stable_handle: int | None = None
    stable_since = 0.0
    while monotonic() < deadline:
        handle = find(WINDOW_TITLE, executable)
        now = monotonic()
        if handle is None:
            stable_handle = None
        elif handle != stable_handle:
            stable_handle = handle
            stable_since = now
        elif now - stable_since >= stable_for:
            return handle
        sleep(0.25)
    return None


def close_window_and_wait(
    process: subprocess.Popen,
    executable: str,
    first_handle: int,
    timeout: float = CLOSE_EXIT_TIMEOUT_SECONDS,
    repost_interval: float = CLOSE_REPOST_INTERVAL_SECONDS,
) -> tuple[int | None, int]:
    """Post ``WM_CLOSE`` and wait for genuine exit; re-post to the current window.

    Returns ``(exit_code, posts)``; ``exit_code`` is ``None`` on timeout. If
    the process is still alive one interval after posting (e.g. the native
    window was recreated and the message was lost with the old HWND), the
    current visible window is re-found and posted to again -- as a user would
    click the recreated window's close button. Exit is always the real
    process exit; this helper never kills.
    """
    handle = first_handle
    user32.PostMessageW(handle, WM_CLOSE, 0, 0)
    posts = 1
    last_post = time.monotonic()
    deadline = last_post + timeout
    while time.monotonic() < deadline:
        code = process.poll()
        if code is not None:
            return code, posts
        if time.monotonic() - last_post >= repost_interval:
            current = find_main_window(WINDOW_TITLE, executable)
            target = current if current is not None else handle
            user32.PostMessageW(target, WM_CLOSE, 0, 0)
            handle = target
            posts += 1
            last_post = time.monotonic()
        time.sleep(0.25)
    return None, posts


def read_log(appdata: Path) -> str:
    log = appdata / "AgentOps" / "logs" / "agentops.log"
    try:
        return log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def mei_dirs(directory: Path) -> list[Path]:
    """``_MEI*`` extraction directories directly under ``directory``."""
    try:
        return sorted(p for p in directory.glob("_MEI*") if p.is_dir())
    except OSError:
        return []


def mandatory_label_lines(exe: Path) -> list[str]:
    """``icacls`` mandatory-label lines for ``exe`` (diagnostic aid, Windows only)."""
    if not _IS_WINDOWS:
        return []
    try:
        result = subprocess.run(["icacls", str(exe)], capture_output=True, text=True, check=False)
    except OSError:
        return []
    return [line.strip() for line in result.stdout.splitlines() if "Mandatory Label" in line]


def remove_temp_tree(
    path: Path,
    attempts: int = 10,
    rmtree: Callable = shutil.rmtree,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """Delete ``path`` with retries; never raises. Returns True when gone.

    A just-exited onefile process can keep its ``_MEI`` payload files locked
    for a beat (antivirus/handle teardown). Retrying tolerantly keeps that
    transient lock from masking the phase's real PASS/FAIL result the way a
    ``TemporaryDirectory`` cleanup ``PermissionError`` used to; a tree that
    still refuses to go is reported by the caller as a warning only.
    """
    for attempt in range(attempts):
        try:
            rmtree(path)
        except (OSError, FileNotFoundError):
            pass
        if not path.exists():
            return True
        if attempt + 1 < attempts:
            sleep(0.5 * (attempt + 1))
    return not path.exists()


def terminate(process: subprocess.Popen) -> None:
    """Never leave a stranded AgentOps.exe behind (backstop only)."""
    if process.poll() is not None:
        return
    subprocess.run(
        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
        capture_output=True,
        check=False,
    )
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        pass


def run_phase(label: str, exe: Path, timeout: float, copy_exe: bool) -> int:
    """Run one smoke phase; ``label`` is ``copied`` or ``in-place``.

    With ``copy_exe`` a copy of the exe is launched from inside the fresh
    workspace cwd; otherwise the original exe at ``exe`` is launched in
    place from an unrelated fresh temp cwd.
    """
    workspace = Path(tempfile.mkdtemp(prefix=f"agentops-smoke-{label}-"))
    result = 1
    process: subprocess.Popen | None = None
    try:
        cwd = workspace / "arbitrary-cwd"
        appdata = workspace / "appdata"
        tempdir = workspace / "system-temp"
        for directory in (cwd, appdata, tempdir):
            directory.mkdir()
        env = python_free_environment(appdata, temp=tempdir)

        launch_exe = cwd / exe.name if copy_exe else exe
        if copy_exe:
            shutil.copy2(exe, launch_exe)

        print(f"--- phase: {label} ---")
        print(f"Executable  {launch_exe} ({exe.stat().st_size:,} bytes)")
        print(f"Working dir {cwd}")
        print(f"TEMP/TMP    {tempdir} (onefile _MEI extraction must land here)")
        print(f"APPDATA     {appdata} (isolated from the developer's own settings)")
        print(
            f"PATH        {len([e for e in env['PATH'].split(os.pathsep) if e])} entries, none containing python.exe"
        )

        started = time.monotonic()
        process = subprocess.Popen([str(launch_exe)], cwd=str(cwd), env=env)
        handle = wait_for_stable_window(exe.name, timeout)
        elapsed = time.monotonic() - started
        log_text = read_log(appdata)

        if handle is None:
            print(
                f"FAIL[{label}]: no stable visible '{WINDOW_TITLE}' window within {timeout:.0f}s."
            )
            if label == "in-place":
                labels = mandatory_label_lines(exe)
                print(f"       exe mandatory label: {labels or 'not reported'}")
                print(
                    "       A Low mandatory label makes the bootloader run at Low"
                    " integrity, unable to write up into this Medium temp"
                    " directory, so extraction fails before any window. Build"
                    " with scripts/build_windows_exe.py (it strips Low to"
                    " Medium); this smoke never relabels the exe itself."
                )
            print("--- agentops.log ---")
            print(log_text or "(no log written)")
            return 1
        print(
            f"PASS[{label}]: stable window '{WINDOW_TITLE}' visible after {elapsed:.1f}s (hwnd={handle})"
        )

        if "Traceback" in log_text:
            print(f"FAIL[{label}]: launcher log contains a traceback.")
            print(log_text)
            return 1
        if "starting" not in log_text:
            print(f"FAIL[{label}]: launcher log is missing its startup line.")
            print(log_text or "(no log written)")
            return 1
        print(f"PASS[{label}]: launcher log written ({len(log_text.strip().splitlines())} line(s))")

        in_temp = mei_dirs(tempdir)
        in_cwd = mei_dirs(cwd)
        if not in_temp:
            print(
                f"FAIL[{label}]: no _MEI extraction under TEMP/TMP ({tempdir}); "
                f"_MEI in cwd: {[p.name for p in in_cwd]}."
            )
            return 1
        if in_cwd:
            print(
                f"FAIL[{label}]: _MEI extraction went to the working directory: "
                f"{[p.name for p in in_cwd]} (runtime_tmpdir must be None, not '')."
            )
            return 1
        print(f"PASS[{label}]: _MEI extraction under TEMP/TMP ({[p.name for p in in_temp]})")

        code, posts = close_window_and_wait(process, exe.name, handle)
        if code is None:
            print(
                f"FAIL[{label}]: process did not exit within "
                f"{CLOSE_EXIT_TIMEOUT_SECONDS:.0f}s of closing the window ({posts} WM_CLOSE posts)."
            )
            return 1
        if code != 0:
            print(f"FAIL[{label}]: process exited with code {code}.")
            return 1
        print(
            f"PASS[{label}]: closed the window ({posts} WM_CLOSE post(s)) and the process exited with code 0"
        )

        ignored = {launch_exe.name} if launch_exe.parent == cwd else set()
        leftover = sorted(item.name for item in cwd.iterdir() if item.name not in ignored)
        if leftover:
            print(f"FAIL[{label}]: executable wrote into its working directory: {leftover}")
            return 1
        print(f"PASS[{label}]: working directory stayed empty; resources resolved from the bundle")
        result = 0
        return result
    finally:
        if process is not None:
            terminate(process)
        if not remove_temp_tree(workspace):
            print(
                f"WARNING[{label}]: could not fully delete temp workspace {workspace} after retries."
            )


def smoke(exe: Path, timeout: float) -> int:
    if not exe.exists():
        print(f"ERROR: executable not found: {exe}")
        print("       Build it first: python scripts/build_windows_exe.py")
        return 1
    if not _IS_WINDOWS:
        print("ERROR: this smoke test exercises the Windows executable and needs Windows.")
        return 1

    copied_status = run_phase("copied", exe, timeout=timeout, copy_exe=True)
    if copied_status != 0:
        return copied_status
    in_place_status = run_phase("in-place", exe, timeout=timeout, copy_exe=False)
    if in_place_status != 0:
        return in_place_status
    print("OK: AgentOps.exe launches the GUI from an arbitrary directory (both phases).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Launch AgentOps.exe and verify the GUI starts.")
    parser.add_argument("--exe", type=Path, default=DEFAULT_EXE, help="executable to launch")
    parser.add_argument(
        "--timeout", type=float, default=90.0, help="seconds to wait for the window"
    )
    args = parser.parse_args(argv)
    return smoke(args.exe.resolve(), args.timeout)


if __name__ == "__main__":
    raise SystemExit(main())
