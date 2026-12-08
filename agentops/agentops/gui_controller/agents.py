"""AgentOpsController: agent discovery, ad-hoc agent runs and AgentRun records."""

from __future__ import annotations

import asyncio
import os
import threading
import time
from pathlib import Path

from ..state import StateStore
from .base import EventCallback
from .. import gui_controller as _ns


class AgentsMixin:
    """Agent discovery, ad-hoc agent runs and AgentRun records."""

    def detect_agents(self, refresh: bool = False) -> dict[str, object]:
        """Serializable detection summary: available ids plus configured count.

        Reads go through the cached registry for the resolved config, so
        repeated reads reuse one probe round; ``refresh=True`` (the
        Re-detect action) forces a fresh probe.  The registry lock
        serializes concurrent reads so parallel bridge workers coalesce
        onto a single probe instead of each spawning one.
        """
        with self._registry_lock:
            detected = self._cached_registry().detect(refresh=refresh)
        return {
            "available": [
                name for name, agent in detected.items() if getattr(agent, "available", False)
            ],
            "configured": len(detected),
        }

    def list_agent_profiles(self) -> list[dict[str, object]]:
        """Capability-rich agent profiles for the Agents surface (read-only)."""
        with self._registry_lock:
            profiles = self._cached_registry().profiles()
        return [profile.to_dict() for profile in profiles.values()]

    def worker_statuses(self, directory: str | Path | None = None) -> list[dict[str, object]]:
        """Free-tier slot states for every configured worker (GUI slot strip).

        Detection reuses the cached registry for the controller's target
        repository, so the strip's poll costs one probe round per config,
        not one per tick.  A persisted usage-limit cooldown (the
        ``agent_cooldowns`` table) renders as ``cooldown`` with its reset
        time.  The mock-echo worker appears when ``AGENTOPS_MOCK_ECHO`` is
        set or when no real CLI is available, so the strip, cooldown
        pill, and handoff flow stay testable with zero installed agents.
        """
        target = self._target_directory
        same_target = directory is None or target is None
        if not same_target:
            try:
                same_target = Path(directory).resolve() == Path(target).resolve()
            except OSError:
                same_target = False
        if same_target:
            registry = self._cached_registry()
            config = registry.config
            root_directory = directory if directory is not None else target
        else:
            config = self._load_config(directory)
            registry = _ns.AgentRegistry(config)
            root_directory = directory
        with self._registry_lock:
            detected = registry.detect()
        cooldowns: dict[str, dict[str, object]] = {}
        if root_directory is not None:
            state_path = Path(self._state_path(root_directory))
            if state_path.is_file():
                state = self._state_checkout(state_path)
                try:
                    cooldowns = state.active_agent_cooldowns(time.time())
                except Exception:
                    cooldowns = {}
                finally:
                    self._state_checkin(state)

        def cooldown_lookup(name: str):
            row = cooldowns.get(name)
            if not row:
                return None
            until = row.get("until_epoch")
            return _ns.WorkerStatus(
                name,
                _ns.WorkerState.COOLDOWN,
                reason=str(row.get("reason") or "usage limit cooldown"),
                reset_at=float(until) if isinstance(until, (int, float)) else None,
            )

        usage_patterns = config.usage_limits.patterns_for(None) if config.usage_limits else ()
        rows: list[dict[str, object]] = []
        any_ready = False
        for _name, agent in detected.items():
            adapter = _ns.CliWorkerAdapter(
                agent,
                runner=None,
                cooldown_lookup=cooldown_lookup,
                usage_limit_patterns=usage_patterns or (),
            )
            status = adapter.get_status()
            any_ready = any_ready or status.is_ready
            rows.append({**status.to_dict(), "mock": False})
        mock_wanted = os.environ.get("AGENTOPS_MOCK_ECHO", "").strip().lower() in {
            "1",
            "true",
            "yes",
        }
        if mock_wanted or not any_ready:
            mock_status = _ns.EchoWorkerAdapter().get_status()
            rows.append({**mock_status.to_dict(), "mock": True})
        if os.environ.get("AGENTOPS_WEB_BRIDGE", "").strip().lower() in {"1", "true", "yes"}:
            bridge_status = self._bridge_adapter().get_status()
            rows.append({**bridge_status.to_dict(), "mock": False, "bridge": True})
        return rows

    def task_options(self) -> dict[str, object]:
        """Config-derived choices offered by the New Task flow."""
        config = self._load_config()
        return {
            "routing_enabled": bool(config.routing_enabled),
            "verification_profiles": sorted(config.verification_profiles),
            "default_verification_profile": config.default_verification_profile,
        }

    def run_agent(
        self,
        agent_name: str,
        prompt: str,
        directory: str | Path,
        callback: EventCallback,
    ) -> None:
        event = self._begin_operation()
        thread = threading.Thread(
            target=self._run_agent_operation,
            args=(agent_name, prompt, Path(directory), event, callback),
            daemon=True,
            name="agentops-agent-run",
        )
        self._operation_thread = thread
        thread.start()

    def _run_agent_operation(
        self,
        agent_name: str,
        prompt: str,
        directory: Path,
        cancel_event: threading.Event,
        callback: EventCallback,
    ) -> None:
        try:
            if not directory.is_dir():
                raise NotADirectoryError(f"Repository directory does not exist: {directory}")
            config = self._load_config(directory)
            agent = _ns.AgentRegistry(config).get(agent_name)
            root = self._operation_root(directory)
            logs = _ns.LogManager(root / ".agentops" / "logs")
            state: StateStore | None = None
            try:
                state = _ns.StateStore(self._state_path(root))
                observer = state.agent_run_observer()
            except Exception:
                state = None
                observer = None
            try:
                runner = _ns.AgentRunner(
                    logs,
                    config.pass_env_names,
                    config.pass_env_prefixes,
                    run_observer=observer,
                    systemd_run_enabled=config.systemd_run_enabled,
                )
                result = asyncio.run(
                    runner.run_agent(agent, prompt, directory, cancel_event=cancel_event)
                )
            finally:
                if state is not None:
                    state.close()
            callback(
                {
                    "kind": "result",
                    "agent": result.agent,
                    "succeeded": result.succeeded,
                    "timed_out": result.timed_out,
                    "exit_code": result.exit_code,
                    "stdout": result.stdout,
                    "stderr": result.stderr,
                    "duration_seconds": result.duration_seconds,
                    "log_path": str(result.log_path),
                    "run_id": result.run_id,
                    "run_status": (
                        _ns.AgentRunStatus.COMPLETED.value
                        if result.succeeded
                        else _ns.AgentRunStatus.TIMED_OUT.value
                        if result.timed_out
                        else _ns.AgentRunStatus.TERMINATED.value
                        if result.terminated
                        else _ns.AgentRunStatus.FAILED.value
                    ),
                }
            )
        except _ns.OperationCancelled:
            callback({"kind": "cancelled"})
        except Exception as error:
            callback({"kind": "error", "error": error})
        finally:
            self._end_operation(cancel_event)
            callback({"kind": "thread-finished"})

    def delete_agent_run(self, directory: str | Path, run_id: str) -> dict[str, object]:
        """Remove an agent run with its linked verification runs.

        Failure rows keep plain-text references and stay readable. Refuses
        live runs and runs that follow-up runs still reference.
        """
        root = self._operation_root(directory)
        state = self._state_checkout(self._state_path(root))
        try:
            run = state.get_agent_run(str(run_id))
            if self._record_status(run) in ("pending", "starting", "running"):
                raise ValueError("A live agent run cannot be deleted.")
            if not state.delete_agent_run(run.id):
                raise ValueError("This run has follow-up runs; delete those first.")
            return {"id": run.id, "workflow_id": run.workflow_id, "task_id": run.task_id}
        finally:
            self._state_checkin(state)

    def list_agent_runs(
        self,
        directory: str | Path,
        workflow_id: str | None = None,
        task_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, object]]:
        root = self._operation_root(directory)
        state = self._state_checkout(self._state_path(root))
        try:
            run_status = _ns.AgentRunStatus(status) if status else None
            return [
                _ns.serialize_agent_run(run)
                for run in state.list_agent_runs(workflow_id, task_id, run_status, limit, offset)
            ]
        finally:
            self._state_checkin(state)

    def list_recent_agent_runs(
        self,
        directory: str | Path,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, object]]:
        """Newest agent runs first, windowed from the end of history.

        ``state.list_agent_runs`` stores rows oldest-first; the Runs surface
        wants the newest window without paging through the whole table.
        ``offset`` steps further back into older history.
        """
        if not isinstance(limit, int) or limit < 1 or not isinstance(offset, int) or offset < 0:
            raise ValueError("Run list limit must be positive and offset non-negative.")
        root = self._operation_root(directory)
        state = self._state_checkout(self._state_path(root))
        try:
            total = state.count_agent_runs()
            start = max(0, total - limit - offset)
            read_limit = min(limit, max(0, total - offset))
            rows = state.list_agent_runs(limit=read_limit, offset=start)
            rows.reverse()
            return [_ns.serialize_agent_run(run) for run in rows]
        finally:
            self._state_checkin(state)

    def get_agent_run(self, directory: str | Path, run_id: str) -> dict[str, object] | None:
        root = self._operation_root(directory)
        state = self._state_checkout(self._state_path(root))
        try:
            try:
                return _ns.serialize_agent_run(state.get_agent_run(run_id))
            except KeyError:
                return None
        finally:
            self._state_checkin(state)
