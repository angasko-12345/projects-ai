"""Free-tier worker boundary: one turn at a time, explicit cooldown state.

A ``WorkerAdapter`` is the seam the GUI (and any future web/assistant
bridge) talks to instead of knowing how a coding-agent CLI is spawned.
It is deliberately narrower than the workflow engine: send one turn,
report status, cancel.  Multi-stage orchestration (plan, verify,
review, repair) stays in ``WorkflowEngine`` and is opt-in autonomous
mode; the default GUI flow advances a workflow one human-reviewed
turn at a time via ``WorkflowEngine.run_next_turn``.

Worker states are the three a free-tier user actually sees:

- ``ready``:    the worker can take a turn now.
- ``cooldown``: a rolling usage/message limit was hit; ``reset_at``
  (epoch seconds, when known) and ``reason`` say when to come back.
- ``error``:    the worker is unavailable or broken in a way a retry
  right now will not fix (missing binary, bridge failure, ...).

``send_turn`` never raises for an expected worker failure: a cooldown
or a dead CLI is a normal outcome the GUI must render as a pill, not a
crash.  Only programmer errors (for example calling ``send_turn`` from
inside a running event loop on the CLI adapter, where ``asyncio.run``
cannot nest) surface as an ``error`` result rather than propagating,
so a flaky transport cannot take the core app down with it.

Cross-platform by construction: paths go through ``pathlib`` and
persistence-shaped values are plain strings/numbers.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Protocol, runtime_checkable

from .failure import (
    DEFAULT_USAGE_LIMIT_PATTERNS,
    match_usage_limit,
    parse_retry_after_seconds,
)
from .logging import redact_text
from .registry import DetectedAgent


class WorkerState(StrEnum):
    READY = "ready"
    COOLDOWN = "cooldown"
    ERROR = "error"

    @property
    def label(self) -> str:
        return {"ready": "Ready", "cooldown": "Cooldown", "error": "Error"}[self.value]


@dataclass(frozen=True)
class WorkerStatus:
    """Snapshot of one worker's availability for the slot strip."""

    name: str
    state: WorkerState
    reason: str | None = None
    reset_at: float | None = None  # epoch seconds, when the worker knows

    @property
    def is_ready(self) -> bool:
        return self.state is WorkerState.READY

    @property
    def label(self) -> str:
        return self.state.label

    def reset_label(self) -> str:
        if self.reset_at is None:
            return ""
        stamp = datetime.fromtimestamp(self.reset_at, tz=timezone.utc)
        return stamp.strftime("%H:%M UTC")

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "state": self.state.value,
            "label": self.label if self.state is not WorkerState.COOLDOWN else "Cooldown",
            "reason": self.reason,
            "reset_at": self.reset_at,
            "reset_label": self.reset_label(),
        }


@dataclass(frozen=True)
class WorkerTurn:
    """One prompt turn for one worker, in one working directory."""

    prompt: str
    working_directory: str | Path
    task_id: str | None = None
    # Rendered ContextPack text for a handoff turn, when present.  Kept
    # separate from ``prompt`` so a caller can log the instruction and
    # the handed-off context distinctly.
    context: str | None = None
    cancel_event: threading.Event | None = field(default=None, repr=False)

    def effective_prompt(self) -> str:
        if self.context:
            return f"{self.prompt}\n\n{self.context}"
        return self.prompt


@dataclass(frozen=True)
class TurnResult:
    worker: str
    succeeded: bool
    status: WorkerStatus
    output: str = ""
    error: str | None = None
    exit_code: int | None = None
    duration_seconds: float = 0.0

    def to_dict(self) -> dict[str, object]:
        return {
            "worker": self.worker,
            "succeeded": self.succeeded,
            "status": self.status.to_dict(),
            "output": self.output,
            "error": self.error,
            "exit_code": self.exit_code,
            "duration_seconds": self.duration_seconds,
        }


@runtime_checkable
class WorkerAdapter(Protocol):
    """Structural contract every worker (CLI, mock, web bridge) satisfies."""

    @property
    def name(self) -> str: ...

    def send_turn(self, turn: WorkerTurn) -> TurnResult: ...

    def get_status(self) -> WorkerStatus: ...

    def cancel(self) -> bool:
        """Request cancellation of the in-flight turn; True if one was active."""
        ...


#: A cooldown lookup answers "is this worker in a persisted cooldown
#: right now" for adapters whose state lives elsewhere (the workflow
#: engine's ``agent_cooldowns`` table).  ``None`` means ready.
CooldownLookup = Callable[[str], WorkerStatus | None]


class CliWorkerAdapter:
    """``WorkerAdapter`` over one detected local CLI via ``AgentRunner``.

    The runner stays the only subprocess owner; this adapter owns the
    turn-shaped mapping (prompt/context in, status out) and the
    free-tier reading of a failed turn: output tail matching a known
    usage-limit message becomes ``cooldown`` (with the stated retry
    delay when the CLI printed one), anything else ``error``.
    """

    def __init__(
        self,
        agent: DetectedAgent,
        runner: object,
        *,
        cooldown_lookup: CooldownLookup | None = None,
        usage_limit_patterns: tuple[str, ...] = DEFAULT_USAGE_LIMIT_PATTERNS,
        clock: Callable[[], float] = time.time,
    ):
        self._agent = agent
        self._runner = runner
        self._cooldown_lookup = cooldown_lookup
        self._usage_limit_patterns = tuple(usage_limit_patterns)
        self._clock = clock
        self._active_event: threading.Event | None = None
        self._lock = threading.Lock()
        self._turn_lock = threading.Lock()

    @property
    def name(self) -> str:
        return self._agent.config.name

    @property
    def agent(self) -> DetectedAgent:
        return self._agent

    def get_status(self) -> WorkerStatus:
        config = self._agent.config
        if not getattr(config, "enabled", True):
            return WorkerStatus(self.name, WorkerState.ERROR, "agent is disabled in config")
        if not self._agent.available:
            executable = self._agent.executable or config.command
            return WorkerStatus(
                self.name, WorkerState.ERROR, f"executable not found: {executable}"
            )
        if self._cooldown_lookup is not None:
            try:
                found = self._cooldown_lookup(self.name)
            except Exception as error:  # a broken lookup must not crash routing
                return WorkerStatus(
                    self.name, WorkerState.ERROR, f"cooldown lookup failed: {error}"
                )
            if found is not None:
                if found.name != self.name:
                    found = WorkerStatus(
                        self.name, found.state, found.reason, found.reset_at
                    )
                return found
        return WorkerStatus(self.name, WorkerState.READY)

    def cancel(self) -> bool:
        with self._lock:
            event = self._active_event
        if event is None:
            return False
        event.set()
        return True

    def send_turn(self, turn: WorkerTurn) -> TurnResult:
        status = self.get_status()
        if status.state is not WorkerState.READY:
            return TurnResult(
                worker=self.name,
                succeeded=False,
                status=status,
                error=status.reason or f"worker is {status.state.value}",
            )
        if not self._turn_lock.acquire(blocking=False):
            busy = WorkerStatus(self.name, WorkerState.ERROR, "worker is busy on another turn")
            return TurnResult(
                worker=self.name, succeeded=False, status=busy, error=busy.reason
            )
        event = turn.cancel_event or threading.Event()
        with self._lock:
            self._active_event = event
        started = self._clock()
        try:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                pass
            else:
                return TurnResult(
                    worker=self.name,
                    succeeded=False,
                    status=WorkerStatus(
                        self.name,
                        WorkerState.ERROR,
                        "send_turn cannot run inside an event loop; "
                        "call it from a worker thread",
                    ),
                    error="send_turn called from a running event loop",
                )
            result = asyncio.run(
                self._runner.run_agent(  # type: ignore[attr-defined]
                    self._agent,
                    turn.effective_prompt(),
                    Path(turn.working_directory),
                    task_id=turn.task_id,
                    cancel_event=event,
                )
            )
        except Exception as error:
            message = redact_text(str(error))
            return TurnResult(
                worker=self.name,
                succeeded=False,
                status=WorkerStatus(self.name, WorkerState.ERROR, message),
                error=message,
                duration_seconds=self._clock() - started,
            )
        finally:
            with self._lock:
                if self._active_event is event:
                    self._active_event = None
            self._turn_lock.release()
        stdout = str(getattr(result, "stdout", "") or "")
        stderr = str(getattr(result, "stderr", "") or "")
        try:
            duration = float(getattr(result, "duration_seconds", 0.0) or 0.0)
        except (TypeError, ValueError):
            duration = 0.0
        succeeded = bool(getattr(result, "succeeded", False))
        # Match limits on the raw tail, but never hand unredacted agent
        # output onward: TurnResult is built to be persisted/logged.
        clean_out = redact_text(stdout)
        clean_err = redact_text(stderr)
        if succeeded:
            return TurnResult(
                worker=self.name,
                succeeded=True,
                status=WorkerStatus(self.name, WorkerState.READY),
                output=clean_out,
                exit_code=getattr(result, "exit_code", None),
                duration_seconds=duration,
            )
        combined = f"{stdout}\n{stderr}"
        matched = match_usage_limit(combined, self._usage_limit_patterns)
        if matched:
            wait = parse_retry_after_seconds(combined)
            reset_at = (self._clock() + wait) if wait else None
            reason = f"usage limit ({matched})"
            if reset_at is not None:
                reason += f"; resets in about {int(wait)}s" if wait else ""
            return TurnResult(
                worker=self.name,
                succeeded=False,
                status=WorkerStatus(
                    self.name, WorkerState.COOLDOWN, reason=reason, reset_at=reset_at
                ),
                output=clean_out,
                error=clean_err.strip() or reason,
                exit_code=getattr(result, "exit_code", None),
                duration_seconds=duration,
            )
        reason = redact_text((stderr or stdout).strip()) or "agent run failed"
        return TurnResult(
            worker=self.name,
            succeeded=False,
            status=WorkerStatus(self.name, WorkerState.ERROR, reason),
            output=clean_out,
            error=reason,
            exit_code=getattr(result, "exit_code", None),
            duration_seconds=duration,
        )


class EchoWorkerAdapter:
    """Mock worker for GUI/handoff testing with zero CLIs or API keys.

    ``send_turn`` echoes the prompt back.  With ``write_echo_file`` the
    turn also appends the prompt to ``mock-echo.txt`` in the working
    directory, so a worktree diff exists for Apply/Discard testing.
    ``cooldown_until`` / ``fail`` let tests and the slot strip exercise
    the cooldown and error pills without a real free-tier account.
    """

    def __init__(
        self,
        name: str = "mock-echo",
        *,
        cooldown_until: float | None = None,
        cooldown_reason: str | None = None,
        fail: bool = False,
        write_echo_file: bool = False,
        clock: Callable[[], float] = time.time,
    ):
        self._name = name
        self._cooldown_until = cooldown_until
        self._cooldown_reason = cooldown_reason
        self._fail = fail
        self._write_echo_file = write_echo_file
        self._clock = clock

    @property
    def name(self) -> str:
        return self._name

    def get_status(self) -> WorkerStatus:
        if self._fail:
            return WorkerStatus(self._name, WorkerState.ERROR, "mock failure enabled")
        if self._cooldown_until is not None and self._clock() < self._cooldown_until:
            return WorkerStatus(
                self._name,
                WorkerState.COOLDOWN,
                reason=self._cooldown_reason or "mock cooldown",
                reset_at=self._cooldown_until,
            )
        return WorkerStatus(self._name, WorkerState.READY)

    def cancel(self) -> bool:
        # Turns are synchronous and immediate; there is never one in flight.
        return False

    def send_turn(self, turn: WorkerTurn) -> TurnResult:
        status = self.get_status()
        if status.state is not WorkerState.READY:
            return TurnResult(
                worker=self._name,
                succeeded=False,
                status=status,
                error=status.reason or f"worker is {status.state.value}",
            )
        prompt = turn.effective_prompt()
        if self._write_echo_file:
            try:
                directory = Path(turn.working_directory)
                directory.mkdir(parents=True, exist_ok=True)
                target = directory / "mock-echo.txt"
                prefix = "" if target.exists() else ""
                with target.open("a", encoding="utf-8") as handle:
                    handle.write(f"{prefix}{redact_text(prompt)}\n")
            except OSError as error:
                return TurnResult(
                    worker=self._name,
                    succeeded=False,
                    status=WorkerStatus(self._name, WorkerState.ERROR, str(error)),
                    error=str(error),
                )
        preview = redact_text(prompt.strip().splitlines()[0] if prompt.strip() else "")
        return TurnResult(
            worker=self._name,
            succeeded=True,
            status=status,
            output=f"Echo from {self._name}: {preview}",
        )


# Friendly aliases: "mock worker" in prose, EchoWorkerAdapter in code.
MockEchoWorker = EchoWorkerAdapter
MockWorkerAdapter = EchoWorkerAdapter


def worker_for_agent(
    agent: DetectedAgent,
    runner: object,
    *,
    cooldown_lookup: CooldownLookup | None = None,
    usage_limit_patterns: tuple[str, ...] = DEFAULT_USAGE_LIMIT_PATTERNS,
    clock: Callable[[], float] = time.time,
) -> CliWorkerAdapter:
    return CliWorkerAdapter(
        agent,
        runner,
        cooldown_lookup=cooldown_lookup,
        usage_limit_patterns=usage_limit_patterns,
        clock=clock,
    )


def echo_worker(name: str = "mock-echo", **kwargs: object) -> EchoWorkerAdapter:
    return EchoWorkerAdapter(name, **kwargs)  # type: ignore[arg-type]


__all__ = [
    "CooldownLookup",
    "CliWorkerAdapter",
    "EchoWorkerAdapter",
    "MockEchoWorker",
    "MockWorkerAdapter",
    "TurnResult",
    "WorkerAdapter",
    "WorkerState",
    "WorkerStatus",
    "WorkerTurn",
    "echo_worker",
    "worker_for_agent",
]
