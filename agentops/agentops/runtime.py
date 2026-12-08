"""Shared local process runtime for agents and verification.

This module owns the process behaviors previously duplicated across
:class:`agentops.runner.AgentRunner`,
:class:`agentops.verification_kernel.VerificationKernel`, and
:class:`agentops.verification.Verifier`: reduced-environment construction,
unified spawn policy, cancellation-aware communication, timeouts,
process-group termination, and byte-level result capture.

The runtime never interprets command output, writes logs, touches SQLite, or
imports service modules.  Callers retain responsibility for decoding output,
classifying results, persisting runs, and emitting domain events.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import signal
import subprocess
import sys
import threading
from collections.abc import Awaitable, Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Any


logger = logging.getLogger(__name__)


class OperationCancelled(RuntimeError):
    """Raised when a running process observes a cancellation request."""


@dataclass(frozen=True)
class ProcessResult:
    """Byte-level outcome for one runtime-managed process."""

    command: tuple[str, ...]
    exit_code: int | None
    stdout: bytes
    stderr: bytes
    duration_seconds: float
    timed_out: bool = False
    cancelled: bool = False


SpawnFactory = Callable[..., Awaitable[Any]]

# Windows Job Object support (win32 only, fail-open everywhere else).
# A job created with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE kills every member
# process when the last handle is closed.  ``ProcessRuntime.run_process``
# owns one job per run for the whole run and closes it in a ``finally``, so
# descendants whose intermediate parent already exited (invisible to a
# ``taskkill /T`` tree walk from the root) still die with the run, and the
# OS closes the handle -- killing members -- even if AgentOps itself dies.
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_TERMINATE = 0x0001


def _windows_kernel32() -> Any:
    import ctypes

    return ctypes.WinDLL("kernel32", use_last_error=True)


class _WindowsJob:
    """Strongly-owned Windows Job Object handle for one run.

    The handle is held as a plain int attribute for the owner's lifetime;
    :meth:`close` is idempotent, clears the attribute before calling
    ``CloseHandle``, and is safe to call more than once (a second close is
    a no-op).  Closing the last handle kills remaining members.
    """

    __slots__ = ("_handle",)

    def __init__(self, handle: int) -> None:
        if not handle:
            raise OSError("CreateJobObjectW returned a null handle")
        self._handle: int | None = int(handle)

    @property
    def handle(self) -> int | None:
        return self._handle

    @property
    def closed(self) -> bool:
        return self._handle is None

    def assign_process(self, pid: int) -> None:
        if self._handle is None:
            raise OSError("Windows job object is closed")
        _assign_process_to_job(self._handle, pid)

    def close(self) -> None:
        handle = self._handle
        if handle is None:
            return
        self._handle = None
        try:
            import ctypes

            kernel32 = _windows_kernel32()
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_bool
            kernel32.CloseHandle(handle)
        except Exception as error:  # noqa: BLE001 - close must never break a run
            logger.warning("Failed to close Windows job object handle: %s", error)

    def __enter__(self) -> _WindowsJob:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _assign_process_to_job(handle: int, pid: int) -> None:
    """Assign ``pid`` to the job, raising OSError on any failure."""
    import ctypes

    kernel32 = _windows_kernel32()
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel32.AssignProcessToJobObject.restype = ctypes.c_bool
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_bool
    process_handle = kernel32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, pid)
    if not process_handle:
        error = ctypes.get_last_error()
        raise OSError(error, f"OpenProcess failed for pid {pid} (Win32 error {error})")
    try:
        if not kernel32.AssignProcessToJobObject(handle, process_handle):
            error = ctypes.get_last_error()
            raise OSError(
                error, f"AssignProcessToJobObject failed for pid {pid} (Win32 error {error})"
            )
    finally:
        kernel32.CloseHandle(process_handle)


def _create_windows_job() -> _WindowsJob:
    """Create a KILL_ON_JOB_CLOSE job handle, raising OSError on failure."""
    if sys.platform != "win32":
        raise OSError("Windows job objects are only available on win32")
    import ctypes

    class _BasicLimitInformation(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_uint64),
            ("PerJobUserTimeLimit", ctypes.c_uint64),
            ("LimitFlags", ctypes.c_uint32),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", ctypes.c_uint32),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", ctypes.c_uint32),
            ("SchedulingClass", ctypes.c_uint32),
        ]

    class _IoCounters(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class _ExtendedLimitInformation(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimitInformation),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = _windows_kernel32()
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    kernel32.CreateJobObjectW.restype = ctypes.c_void_p
    kernel32.SetInformationJobObject.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_uint32,
    ]
    kernel32.SetInformationJobObject.restype = ctypes.c_bool
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_bool
    handle = kernel32.CreateJobObjectW(None, None)
    if not handle:
        error = ctypes.get_last_error()
        raise OSError(error, f"CreateJobObjectW failed (Win32 error {error})")
    info = _ExtendedLimitInformation()
    info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel32.SetInformationJobObject(
        handle,
        _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
        ctypes.byref(info),
        ctypes.sizeof(info),
    ):
        error = ctypes.get_last_error()
        kernel32.CloseHandle(handle)
        raise OSError(error, f"SetInformationJobObject failed (Win32 error {error})")
    return _WindowsJob(handle)


def _try_create_windows_job() -> _WindowsJob | None:
    """Create a job fail-open: log once and return None on any failure."""
    try:
        return _create_windows_job()
    except Exception as error:  # noqa: BLE001 - restricted envs must not break runs
        logger.warning(
            "Windows job object unavailable (%s); falling back to taskkill termination",
            error,
        )
        return None


@dataclass(frozen=True)
class ProcessRuntime:
    """One injectable policy object for local subprocess execution."""

    pass_env_names: tuple[str, ...] = ()
    pass_env_prefixes: tuple[str, ...] = ()
    spawn: SpawnFactory | None = None
    cleanup_timeout_seconds: float = 10.0
    # Opt-in: cgroup isolation is a deployment choice made in agents.yaml.
    # Defaulting it on made every library caller (and every test or CI host
    # without a systemd --user manager) fail at spawn time.
    systemd_run_enabled: bool = False
    _systemd_run_available: bool | None = None

    @staticmethod
    def build_environment(
        pass_env_names: tuple[str, ...] = (),
        pass_env_prefixes: tuple[str, ...] = (),
    ) -> dict[str, str]:
        """Build the reduced environment inherited by every child process."""
        allowed = {
            "PATH",
            "PATHEXT",
            "SystemRoot",
            "WINDIR",
            "COMSPEC",
            "TEMP",
            "TMP",
            "USERPROFILE",
            "APPDATA",
            "LOCALAPPDATA",
            "HOME",
            "LANG",
            "LC_ALL",
            "DBUS_SESSION_BUS_ADDRESS",
        }
        # Windows environment variables are case-insensitive, but iterating
        # os.environ yields the parent's raw casing (e.g. SYSTEMROOT, PATH).
        # A case-sensitive allowlist check would then silently drop them and
        # launch processes without PATH or %SystemRoot%.
        fold = (lambda name: name.upper()) if os.name == "nt" else (lambda name: name)
        allowed_folded = {fold(name) for name in allowed}
        canonical = {}
        for name in allowed:
            canonical.setdefault(fold(name), name)
        pass_names_folded = {fold(name) for name in pass_env_names}
        pass_prefixes_folded = tuple(fold(prefix) for prefix in pass_env_prefixes)
        env: dict[str, str] = {}
        for name, value in os.environ.items():
            folded = fold(name)
            if folded in allowed_folded:
                env.setdefault(canonical[folded], value)
            elif folded in pass_names_folded or any(
                folded.startswith(prefix) for prefix in pass_prefixes_folded
            ):
                env.setdefault(name, value)
        if os.name == "nt":
            # Bun-based CLIs (e.g. claude) require %SystemRoot% for network
            # requests.  Fall back to the standard location when AgentOps is
            # launched from a scrubbed parent environment.
            system_root = env.get("SystemRoot") or r"C:\WINDOWS"
            env.setdefault("SystemRoot", system_root)
            env.setdefault("WINDIR", env.get("WINDIR") or system_root)
        return env

    def environment(self) -> dict[str, str]:
        """Build the runtime-configured child environment."""
        return self.build_environment(self.pass_env_names, self.pass_env_prefixes)

    @staticmethod
    def spawn_options(platform: str | None = None) -> dict[str, object]:
        """Return the unified default spawn policy for one platform."""
        current = platform or sys.platform
        if current == "win32":
            # CREATE_NO_WINDOW keeps windowed GUI builds from flashing a
            # console per child.  CREATE_NEW_PROCESS_GROUP preserves the
            # existing Windows tree-cleanup semantics.
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
                subprocess, "CREATE_NO_WINDOW", 0
            )
            return {"creationflags": flags}
        # A new POSIX session/process group lets terminate_process() use
        # killpg() against exactly this child tree, never the parent group.
        return {"start_new_session": True}

    def _probe_systemd_run(self) -> bool:
        """Probe whether systemd-run --user --scope works on this machine.

        Runs a real no-op command through systemd-run to verify the user
        systemd manager/D-Bus is functional. Caches the result.
        """
        if self._systemd_run_available is not None:
            return self._systemd_run_available
        if not shutil.which("systemd-run"):
            object.__setattr__(self, "_systemd_run_available", False)
            return False
        try:
            completed = subprocess.run(
                ("systemd-run", "--user", "--scope", "--quiet", "--", "/bin/true"),
                capture_output=True,
                timeout=10,
                check=False,
            )
            available = completed.returncode == 0
        except (OSError, subprocess.SubprocessError, subprocess.TimeoutExpired):
            available = False
        object.__setattr__(self, "_systemd_run_available", available)
        return available

    def _build_systemd_run_prefix(self) -> tuple[str, ...]:
        """Return the systemd-run argv prefix for cgroup isolation."""
        return (
            "systemd-run",
            "--user",
            "--scope",
            "--expand-environment=no",
            "-p",
            "MemoryMax=1500M",
            "-p",
            "CPUQuota=150%",
            "--",
        )

    async def spawn_process(
        self,
        *command: str,
        cwd: str | Path | None = None,
        env: dict[str, str] | None = None,
        stdout: object = asyncio.subprocess.PIPE,
        stderr: object = asyncio.subprocess.PIPE,
        stdin: object = asyncio.subprocess.DEVNULL,
    ) -> Any:
        """Spawn a child with the runtime policy unless overridden.

        Children default to reading from the null device
        (``asyncio.subprocess.DEVNULL``): agents must never hang waiting for
        input on an inherited orchestrator stdin (non-TTY agents that read
        stdin to EOF, such as ``opencode run "<prompt>"`` — anomalyco/opencode
        #52938, the AgentOps issue #4 timeout root cause).  Pass ``stdin``
        explicitly to inherit or redirect it.

        Injected factories receive exactly the caller-supplied arguments plus
        ``cwd``, ``env``, ``stdout``, ``stderr``, and ``stdin`` (with this
        default): no platform options are passed through, because existing
        factories do not accept them.  Documented degradation: custom-spawned
        children skip the unified policy (no guaranteed own process group on
        POSIX, no guaranteed console hiding on Windows) and are cleaned up
        with a direct kill rather than process-group signals.
        """
        argv = tuple(command)
        # Only wrap children this runtime spawns itself.  An injected factory
        # receives exactly the caller's argv (see docstring), so it must never
        # see a systemd-run prefix or trigger the host probe.
        if self.spawn is None and self.systemd_run_enabled and sys.platform == "linux":
            # The probe shells out with a blocking subprocess.run; keep it off
            # the event loop so it cannot stall concurrent runs for up to 10s.
            if await asyncio.to_thread(self._probe_systemd_run):
                argv = self._build_systemd_run_prefix() + argv
            else:
                raise RuntimeError(
                    "systemd_run_enabled is true but systemd --user scope is unavailable. "
                    "Either set runtime.systemd_run_enabled=false in agents.yaml or ensure "
                    "systemd --user is running and systemd-run accepts --scope."
                )
        factory = self.spawn or asyncio.create_subprocess_exec
        options = self.spawn_options() if self.spawn is None else {}
        return await factory(
            *argv,
            cwd=str(cwd) if cwd is not None else None,
            env=self.environment() if env is None else env,
            stdout=stdout,
            stderr=stderr,
            stdin=stdin,
            **options,
        )

    #: Maximum delay between cooperative-cancellation checks.  Cancellation
    #: is polled (rather than awaited on a thread) so a normal completion
    #: never leaves a worker thread blocked on an unset event.
    CANCEL_POLL_SECONDS = 0.05

    @staticmethod
    async def communicate_with_cancel(
        process: Any,
        cancel_event: threading.Event | None,
        input_bytes: bytes | None = None,
    ) -> tuple[bytes, bytes]:
        """Wait for process output while allowing a thread-owned cancel event.

        ``input_bytes`` (prompt stdin transport) is written to the child's
        stdin pipe, which ``communicate`` then closes so the child sees EOF.
        It is only forwarded when given, so process doubles whose
        ``communicate()`` takes no arguments keep working.
        """

        def _communicate() -> Any:
            if input_bytes is None:
                return process.communicate()
            return process.communicate(input_bytes)

        if cancel_event is None:
            stdout, stderr = await _communicate()
            return stdout, stderr
        if cancel_event.is_set():
            raise OperationCancelled
        communicate = asyncio.create_task(_communicate())
        try:
            while True:
                done, _ = await asyncio.wait(
                    {communicate},
                    timeout=ProcessRuntime.CANCEL_POLL_SECONDS,
                )
                if communicate in done:
                    stdout, stderr = communicate.result()
                    return stdout, stderr
                if cancel_event.is_set():
                    communicate.cancel()
                    with suppress(asyncio.CancelledError):
                        await communicate
                    raise OperationCancelled
        finally:
            if not communicate.done():
                communicate.cancel()
            with suppress(asyncio.CancelledError):
                await communicate

    async def terminate_process(
        self,
        process: Any,
        cleanup_timeout: float | None = None,
        *,
        process_group: bool = True,
        platform: str | None = None,
    ) -> tuple[bytes, bytes]:
        """Terminate a process tree and bound the final cleanup wait.

        ``process_group`` records whether the process was spawned in its own
        process group by this runtime.  Custom factories bypass the unified
        spawn policy, so their children must be killed directly: ``killpg``
        against an unknown PID could target the parent's process group.
        """
        timeout = self.cleanup_timeout_seconds if cleanup_timeout is None else cleanup_timeout
        current = platform or sys.platform
        if getattr(process, "returncode", None) is None:
            try:
                pid = getattr(process, "pid", None)
                if current == "win32" and isinstance(pid, int):
                    cleanup = await asyncio.create_subprocess_exec(
                        "taskkill",
                        "/PID",
                        str(pid),
                        "/T",
                        "/F",
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                        **self.spawn_options(platform=current),
                    )
                    await asyncio.wait_for(cleanup.wait(), timeout=timeout)
                elif current != "win32" and isinstance(pid, int) and process_group:
                    os.killpg(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
                else:
                    process.kill()
            except (ProcessLookupError, OSError, TimeoutError):
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
        # Worst case is bounded at 2x the cleanup timeout (taskkill wait +
        # final communicate wait); the synthetic stderr text keeps the byte
        # channel contract while remaining self-describing as evidence.
        try:
            return await asyncio.wait_for(process.communicate(), timeout=timeout)
        except TimeoutError:
            return b"", b"Process did not exit within the cleanup timeout."

    async def run_process(
        self,
        command: Iterable[str],
        *,
        cwd: str | Path | None,
        env: dict[str, str] | None = None,
        timeout: float,
        cancel_event: threading.Event | None = None,
        stderr: object = asyncio.subprocess.PIPE,
        stdin: object = asyncio.subprocess.DEVNULL,
        on_running: Callable[[Any], None] | None = None,
        input_bytes: bytes | None = None,
    ) -> ProcessResult:
        """Run one command with timeout, cooperative cancellation, and cleanup.

        ``input_bytes`` switches stdin to a pipe that receives exactly those
        bytes and is then closed (EOF), so a CLI reading its prompt from stdin
        can never block on it.  Without it stdin stays ``DEVNULL`` (issue #4).

        Timeouts never raise: they are reported as ``timed_out`` results with
        a ``None`` exit code (the code is unknown by design — the tree was
        killed, not reaped normally).  Cooperative cancellation returns a
        ``cancelled`` result; only external task cancellation raises.

        On win32 with a runtime-owned spawn the child is assigned to a
        KILL_ON_JOB_CLOSE Job Object owned by this wrapper (see
        :class:`_WindowsJob`); closing it in the ``finally`` kills any
        remaining descendants, including orphans whose intermediate parent
        already exited.  Creation/assignment failures are fail-open: they
        log once per run and keep the pre-existing taskkill behaviour.
        """
        argv = tuple(command)
        started = monotonic()
        if cancel_event is not None and cancel_event.is_set():
            return ProcessResult(argv, None, b"", b"", 0.0, False, True)
        owns_process_group = self.spawn is None
        if input_bytes is not None:
            stdin = asyncio.subprocess.PIPE
        # Windows Job Object (win32, runtime-owned spawns only): the job
        # handle is owned by this wrapper for the whole run and closed in
        # the finally below on every finish/cancel/timeout/error path.
        # Injected factories bypass it exactly like the unified spawn
        # policy (they may not return real processes), and any creation or
        # assignment failure logs once and falls back to the existing
        # taskkill /T termination in terminate_process().
        job: _WindowsJob | None = None
        if owns_process_group and sys.platform == "win32":
            job = _try_create_windows_job()
        try:
            process = await self.spawn_process(
                *argv,
                cwd=cwd,
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=stderr,
                stdin=stdin,
            )
            if job is not None:
                pid = getattr(process, "pid", None)
                if isinstance(pid, int) and not isinstance(pid, bool):
                    try:
                        job.assign_process(pid)
                    except Exception as error:  # noqa: BLE001 - fail-open (fast-exit race, nested jobs)
                        logger.warning(
                            "Windows job object assignment failed for pid %s (%s); "
                            "falling back to taskkill termination",
                            pid,
                            error,
                        )
            if on_running is not None:
                try:
                    on_running(process)
                except Exception:
                    # A failing observer must not orphan the spawned child.
                    with suppress(Exception):
                        await self.terminate_process(process, process_group=owns_process_group)
                    raise
            try:
                try:
                    stdout_bytes, stderr_bytes = await asyncio.wait_for(
                        self.communicate_with_cancel(process, cancel_event, input_bytes),
                        timeout=timeout,
                    )
                except TimeoutError:
                    stdout_bytes, stderr_bytes = await self.terminate_process(
                        process,
                        process_group=owns_process_group,
                    )
                    return ProcessResult(
                        argv,
                        None,
                        stdout_bytes,
                        stderr_bytes,
                        monotonic() - started,
                        True,
                        False,
                    )
                except OperationCancelled:
                    stdout_bytes, stderr_bytes = await self.terminate_process(
                        process,
                        process_group=owns_process_group,
                    )
                    return ProcessResult(
                        argv,
                        getattr(process, "returncode", None),
                        stdout_bytes,
                        stderr_bytes,
                        monotonic() - started,
                        False,
                        True,
                    )
            except asyncio.CancelledError:
                # An external task cancellation must not orphan the child: make a
                # best-effort termination attempt, then propagate cancellation.
                try:
                    await self.terminate_process(process, process_group=owns_process_group)
                except BaseException:
                    pass
                raise
            duration = monotonic() - started
            return ProcessResult(
                argv,
                getattr(process, "returncode", None),
                stdout_bytes,
                stderr_bytes,
                duration,
                False,
                False,
            )
        finally:
            if job is not None:
                job.close()


__all__ = [
    "OperationCancelled",
    "ProcessResult",
    "ProcessRuntime",
    "SpawnFactory",
]
