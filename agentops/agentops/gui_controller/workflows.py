"""AgentOpsController: dashboard, workflow runs, workflow records, readiness and recovery."""

from __future__ import annotations

import asyncio
import threading
from contextlib import suppress
from dataclasses import replace
from pathlib import Path

from ..config import require_model_support
from ..git import GitWorktreeManager
from ..state import StateStore
from ..tasks import Workflow
from .base import EventCallback
from .. import gui_controller as _ns


class WorkflowsMixin:
    """Dashboard, workflow runs, workflow records, readiness and recovery."""

    def dashboard_summary(
        self,
        directory: str | Path,
        workflow_limit: int = 8,
        event_limit: int = 15,
        failure_limit: int = 10,
        verification_limit: int = 10,
    ) -> dict[str, object]:
        """One composed read for the Dashboard.

        Everything comes from persisted state: aggregate task counts, active
        workflow counts, recent workflow rollups, verification health over the
        newest verification runs, actionable failures (retryable, repairable,
        carrying a recovery state, or belonging to a failed workflow), and
        the newest timeline events.
        """
        root = self._operation_root(directory)
        state = self._state_checkout(self._state_path(root))
        try:
            task_counts: dict[str, int] = {}
            for task in state.list_tasks():
                key = str(task.status)
                task_counts[key] = task_counts.get(key, 0) + 1
            active = {status: state.count_workflows(status) for status in ("pending", "running")}
            recent = [
                self._workflow_payload(state, workflow)
                for workflow in state.list_workflows(limit=workflow_limit)
            ]
            verifications = [
                _ns.serialize_verification_run(run)
                for run in state.list_verification_runs(limit=verification_limit)
            ]
            verification_status: dict[str, int] = {}
            for run in verifications:
                key = str(run.get("overall_status") or run.get("status") or "unknown")
                verification_status[key] = verification_status.get(key, 0) + 1
            failures = [
                _ns.serialize_failure(failure)
                for failure in state.list_failures(limit=failure_limit)
            ]
            # The retry/repair/recovery flags describe what the system can
            # still do on its own. A failure attached to a workflow that
            # ended FAILED also needs attention, because only the user can
            # resolve it (for example a HIGH-severity environment failure
            # whose recommended action is request_approval). Without this,
            # the dashboard claims "Nothing needs attention" next to a
            # failed workflow. Failures from workflows that recovered or
            # never failed stay out.
            failed_workflow_ids = {
                workflow.id for workflow in state.list_workflows(status="failed")
            }
            needs_attention = [
                failure
                for failure in failures
                if failure.get("retryable")
                or failure.get("repairable")
                or failure.get("recovery_state")
                or failure.get("workflow_id") in failed_workflow_ids
            ]
            total_events = state.count_events()
            events = [
                event.to_dict()
                for event in state.query_events(
                    limit=event_limit, offset=max(0, total_events - event_limit)
                )
            ]
            events.reverse()  # newest first for the activity feed
            return {
                "repository": root.as_posix(),
                "total_workflows": state.count_workflows(),
                "active_workflows": active,
                "task_counts": task_counts,
                "recent_workflows": recent,
                "latest_workflow_id": recent[0].get("id") if recent else None,
                "verification_status": verification_status,
                "recent_verifications": verifications,
                "failure_count": len(failures),
                "needs_attention": needs_attention,
                "recent_failures": failures,
                "recent_events": events,
            }
        finally:
            self._state_checkin(state)

    def run_task(
        self,
        description: str,
        directory: str | Path,
        callback: EventCallback,
        *,
        agent: str | None = None,
        verification_profile: str | None = None,
        confirm_nongit: bool = False,
        confirm_copy_back: bool = False,
        model: str | None = None,
    ) -> None:
        """Start a high-level task workflow on a background thread.

        ``agent`` pins the operator's explicit strategy: every standard task
        role and every configured role preference resolves to that agent
        first. Availability, role, and capability gates still apply, so an
        ineligible pinned agent falls back exactly as the router's documented
        preference behavior allows. ``verification_profile`` selects the
        verification profile for this workflow instead of the configuration
        default; an unknown profile fails the operation with a clear error
        instead of silently running different checks. ``model`` overrides the
        pinned agent's configured model for this workflow only; it requires
        an explicit ``agent`` and an agent that declares a model flag
        (``model_args``), and is refused otherwise before anything runs.

        Non-Git targets run in a throwaway sandbox (see
        ``agentops.workspace``): ``confirm_nongit`` answers the policy
        gate's confirmation tier synchronously -- a hard block/refusal or an
        unconfirmed confirmation tier raises the typed
        ``WorkspaceHardBlocked`` / ``WorkspaceHardRefused`` /
        ``WorkspaceConfirmationRequired`` here, before any thread or state
        exists, carrying the exact estimate and top-level listing for the
        GUI confirmation surface.  ``confirm_copy_back`` additionally
        authorises copying a READY sandbox's changes back into the target
        when the run finishes; without it a READY sandbox is preserved
        pending :meth:`confirm_copy_back`.
        """
        model = (str(model).strip() or None) if model is not None else None
        if model and not agent:
            raise ValueError(
                "A model override requires an explicit agent; choose an agent or clear the model."
            )
        target = Path(directory)
        if target.is_dir():
            resolution = self._workspace_resolution(target)
            if resolution.mode is _ns.WorkspaceMode.NONGIT:
                _ns.check_workspace_policy(resolution.target, confirmed=confirm_nongit)
        event = self._begin_operation()
        thread = threading.Thread(
            target=self._run_task_operation,
            args=(
                description,
                Path(directory),
                event,
                callback,
                agent,
                verification_profile,
                confirm_nongit,
                confirm_copy_back,
                model,
            ),
            daemon=True,
            name="agentops-task-run",
        )
        self._operation_thread = thread
        thread.start()

    def _run_task_operation(
        self,
        description: str,
        directory: Path,
        cancel_event: threading.Event,
        callback: EventCallback,
        agent: str | None = None,
        verification_profile: str | None = None,
        confirm_nongit: bool = False,
        confirm_copy_back: bool = False,
        model: str | None = None,
    ) -> None:
        state: StateStore | None = None
        manager: GitWorktreeManager | None = None
        worktree = None
        sandbox = None
        sandbox_pending_copy_back = False
        sandbox_preserved = False
        workspace_decision = None
        remove_worktree = False
        try:
            if not directory.is_dir():
                raise NotADirectoryError(f"Repository directory does not exist: {directory}")
            # Resolved per run for this operation's directory, so a target
            # repository change (or a repo config edit) since the previous
            # run takes effect here rather than at controller startup.
            config = self._load_config(directory)
            if model is not None:
                pinned = config.agents.get(str(agent)) if agent is not None else None
                if pinned is None:
                    raise ValueError(f"Unknown agent for model override: {agent}")
                # Fail closed before any worktree or workflow record exists, so
                # the GUI keeps the draft and no AgentRun can claim a model the
                # CLI never received.
                require_model_support(replace(pinned, model=model))
            if agent is not None:
                pinned_roles = set(config.role_preferences) | set(_ns.STANDARD_TASK_ROLES)
                config = replace(config, role_preferences={role: (agent,) for role in pinned_roles})
            root = self._operation_root(directory)
            # Non-Git mode branches here and only here: the policy gate runs
            # before any state is created under the target, then a sandbox
            # replaces the Git worktree below.  Git mode is untouched.
            resolution = self._workspace_resolution(directory)
            sandbox_target: Path | None = None
            if resolution.mode is _ns.WorkspaceMode.NONGIT:
                sandbox_target = resolution.target
                workspace_decision = _ns.check_workspace_policy(
                    sandbox_target, confirmed=confirm_nongit
                )
            logs = _ns.LogManager(root / ".agentops" / "logs")
            state = _ns.StateStore(self._state_path(root))
            registry = _ns.AgentRegistry(config)
            run_observer = state.agent_run_observer()
            runner = _ns.AgentRunner(
                logs,
                config.pass_env_names,
                config.pass_env_prefixes,
                run_observer=run_observer,
                metadata_collector=_ns.GitRunMetadataCollector(),
                systemd_run_enabled=config.systemd_run_enabled,
            )
            verifier = _ns.Verifier(
                config.verification_commands,
                pass_env_names=config.pass_env_names,
                pass_env_prefixes=config.pass_env_prefixes,
                systemd_run_enabled=config.systemd_run_enabled,
            )
            verification_kernel = _ns.VerificationKernel(
                profiles=config.verification_profiles,
                default_profile=(
                    verification_profile
                    if verification_profile is not None
                    else config.default_verification_profile
                ),
                legacy_commands=config.verification_commands,
                pass_env_names=config.pass_env_names,
                pass_env_prefixes=config.pass_env_prefixes,
                logs=logs,
                state=state,
                systemd_run_enabled=config.systemd_run_enabled,
            )
            engine = _ns.WorkflowEngine(
                config,
                state,
                registry,
                runner,
                verifier,
                run_observer=run_observer,
                metadata_collector=_ns.GitRunMetadataCollector(),
                verification_kernel=verification_kernel,
                model_override=model,
            )
            manager = _ns.GitWorktreeManager()
            if sandbox_target is not None:
                sandbox = _ns.create_sandbox(
                    sandbox_target,
                    confirmed=True,
                    estimate=(
                        workspace_decision.estimate if workspace_decision is not None else None
                    ),
                )
                # A Worktree-shaped provenance carrier: the sandbox is its
                # own Git repository (branch "main" at the snapshot commit),
                # so provenance/diff/commit machinery works unchanged.  It
                # is never merged -- there is no base repository.
                worktree = _ns.Worktree(
                    sandbox_target,
                    sandbox.path,
                    sandbox.branch,
                    sandbox.branch,
                    sandbox.base_commit,
                )
            else:
                worktree = manager.create(root, description)
            started: dict[str, object] = {
                "kind": "workflow-started",
                "worktree": str(worktree.path),
                "base_branch": worktree.base_branch,
            }
            if sandbox is not None:
                started.update(
                    {
                        "mode": "nongit",
                        "sandbox": str(sandbox.path),
                        "sandbox_id": sandbox.id,
                        "target": str(sandbox_target),
                    }
                )
            callback(started)
            result = asyncio.run(
                engine.run_high_level(description, worktree.path, cancel_event=cancel_event)
            )
            # Phase 3: persist provenance against the real workflow id so
            # retry/merge validate against stored base even after restart.
            _ns.record_worktree_provenance(state, worktree, result.workflow_id, engine.degradation)
            if sandbox is not None:
                _ns.register_sandbox_workflow(sandbox, result.workflow_id)
            if cancel_event.is_set():
                raise _ns.OperationCancelled
            changed = False
            copy_back_preview: dict[str, object] | None = None
            copy_back_result: dict[str, object] | None = None
            if sandbox is not None:
                # Non-Git finalize: checkpoint-commit inside the sandbox
                # (never a merge -- the target is not a repository).  READY
                # returns a copy-back preview state instead; the sandbox is
                # preserved pending confirmation unless the caller already
                # confirmed copy-back.  Not-READY work is not preserved
                # (unlike a Git limbo worktree): the sandbox is removed in
                # the finally below and the original stays untouched.
                if result.ready or _ns.implementation_passed(state, result.workflow_id):
                    changed = manager.commit_changes(worktree, f"agentops: {description}")
                    if result.ready:
                        preview = _ns.preview_copy_back(sandbox)
                        copy_back_preview = preview.to_dict()
                        if confirm_copy_back:
                            outcome = _ns.copy_back(sandbox, confirmed=True)
                            copy_back_result = {
                                "sandbox_removed": not outcome.refused,
                                **outcome.to_dict(),
                            }
                            if outcome.refused:
                                # Mirror the CLI: a partial copy-back keeps
                                # the sandbox for inspection; only a clean
                                # copy-back is cleaned up in the finally.
                                sandbox_preserved = True
                                _ns.register_sandbox_workflow(
                                    sandbox, result.workflow_id, status="copy_back_partial"
                                )
                        else:
                            sandbox_pending_copy_back = True
                            _ns.register_sandbox_workflow(
                                sandbox, result.workflow_id, status="awaiting_copy_back"
                            )
            elif result.ready or _ns.implementation_passed(state, result.workflow_id):
                # One authoritative rule (finalize.finalize_for_outcome): READY
                # merges, not-READY commits and preserves. Previously the GUI
                # merged only on `result.ready` while the CLI also merged on
                # implementation-passed, so identical work was finalized
                # differently depending on the entry point.
                finalization = _ns.finalize_for_outcome(
                    manager,
                    state,
                    worktree,
                    description,
                    result.workflow_id,
                    config.max_attempts,
                    ready=result.ready,
                )
                if finalization.conflict_error is not None:
                    callback(
                        {
                            "kind": "conflict",
                            "error": finalization.conflict_error,
                            "worktree": str(worktree.path),
                            "workflow_id": result.workflow_id,
                        }
                    )
                    return
                changed = finalization.merged
                remove_worktree = result.ready
            result_event: dict[str, object] = {
                "kind": "workflow-result",
                "result": result,
                "ready": result.ready,
                "workflow_id": result.workflow_id,
                "worktree": str(worktree.path),
                "merged": changed if sandbox is None else False,
            }
            if sandbox is not None:
                result_event.update(
                    {
                        "mode": "nongit",
                        "sandbox": str(sandbox.path),
                        "sandbox_id": sandbox.id,
                        "target": str(sandbox_target),
                        "copy_back_pending": sandbox_pending_copy_back,
                        "copy_back_preview": copy_back_preview,
                        "copy_back_result": copy_back_result,
                    }
                )
            callback(result_event)
        except _ns.OperationCancelled:
            callback({"kind": "cancelled"})
        except _ns.WorkspacePolicyError as error:
            callback({"kind": "error", "error": error, "workspace_policy": error.to_dict()})
        except Exception as error:
            callback({"kind": "error", "error": error})
        finally:
            if state is not None:
                state.close()
            if sandbox is not None and not sandbox_pending_copy_back and not sandbox_preserved:
                with suppress(Exception):
                    _ns.cleanup_sandbox(sandbox)
            elif worktree is not None and remove_worktree and manager is not None:
                with suppress(_ns.GitError):
                    manager.remove(worktree)
            self._end_operation(cancel_event)
            callback({"kind": "thread-finished"})

    def rename_workflow(
        self, directory: str | Path, workflow_id: str, description: str
    ) -> dict[str, object]:
        """Replace a workflow's description (its display name everywhere)."""
        text = str(description or "").strip()
        if not text:
            raise ValueError("A workflow description cannot be empty.")
        root = self._operation_root(directory)
        state = self._state_checkout(self._state_path(root))
        try:
            workflow = state.get_workflow(str(workflow_id))
            if workflow is None:
                raise KeyError(f"Unknown workflow: {workflow_id}")
            workflow.description = text
            if not state.rename_workflow(workflow.id, text):
                raise KeyError(f"Unknown workflow: {workflow_id}")
            return _ns.serialize_workflow(workflow)
        finally:
            self._state_checkin(state)

    def delete_workflow(self, directory: str | Path, workflow_id: str) -> dict[str, object]:
        """Remove a workflow and every record that belongs to it.

        Refuses live work (a running workflow or any running task). The
        on-disk worktree and its branch are deliberately left alone for
        the Worktrees surface to clean up.
        """
        root = self._operation_root(directory)
        state = self._state_checkout(self._state_path(root))
        try:
            workflow = state.get_workflow(str(workflow_id))
            if workflow is None:
                raise KeyError(f"Unknown workflow: {workflow_id}")
            if self._record_status(workflow) == "running":
                raise ValueError("A running workflow cannot be deleted.")
            live = [
                task.id
                for task in state.list_tasks(workflow.id)
                if self._task_status(task) == "running"
            ]
            if live:
                raise ValueError("A workflow with running tasks cannot be deleted.")
            artifacts = []
            offset = 0
            while True:
                page = state.list_artifacts(workflow_id=workflow.id, limit=1000, offset=offset)
                if not page:
                    break
                artifacts.extend(page)
                offset += len(page)
            if artifacts:
                store = _ns.ArtifactStore(self._artifact_root(root))
                for artifact in artifacts:
                    if artifact.rel_path:
                        store.delete(artifact)
            removed = state.delete_workflow(workflow.id)
            if not removed.get("workflows"):
                raise KeyError(f"Unknown workflow: {workflow_id}")
            return {"id": workflow.id, "description": workflow.description, "removed": removed}
        finally:
            self._state_checkin(state)

    def list_workflows(
        self,
        directory: str | Path,
        limit: int = 25,
        offset: int = 0,
        status: str | None = None,
    ) -> dict[str, object]:
        """Phase 1: StateStore returns Workflow DTOs; controller emits plain dicts."""
        root = self._operation_root(directory)
        state = self._state_checkout(self._state_path(root))
        try:
            total = state.count_workflows(status)
            workflows: list[dict[str, object]] = []
            for workflow in state.list_workflows(limit=limit, offset=offset, status=status):
                workflows.append(self._workflow_payload(state, workflow))
            return {"total": total, "limit": limit, "offset": offset, "workflows": workflows}
        finally:
            self._state_checkin(state)

    @staticmethod
    def _workflow_payload(state: StateStore, workflow: Workflow) -> dict[str, object]:
        """One workflow header plus task/run rollups for list surfaces."""
        tasks = state.list_tasks(workflow.id)
        counts: dict[str, int] = {}
        for task in tasks:
            key = str(task.status)
            counts[key] = counts.get(key, 0) + 1
        runs = state.list_agent_runs(workflow.id, limit=200)
        run_counts: dict[str, int] = {}
        for run in runs:
            key = run.status.value
            run_counts[key] = run_counts.get(key, 0) + 1
        payload = _ns.serialize_workflow(workflow)
        review_verdicts: list[dict[str, object]] = []
        for task in tasks:
            try:
                summary = _ns.verdict_summary_for_task(task)
            except Exception:
                summary = None
            if summary is not None:
                review_verdicts.append({"task_id": task.id, **summary})
        payload.update(
            {
                "task_count": len(tasks),
                "task_counts": counts,
                "run_count": len(runs),
                "run_counts": run_counts,
                "review_verdicts": review_verdicts,
            }
        )
        return payload

    def get_workflow(self, directory: str | Path, workflow_id: str) -> dict[str, object] | None:
        """Phase 1+3: DTO-backed payload with serialized tasks + stored provenance."""
        root = self._operation_root(directory)
        state = self._state_checkout(self._state_path(root))
        try:
            workflow = state.get_workflow(workflow_id)
            if workflow is None:
                return None
            tasks = [_ns.serialize_task(task) for task in state.list_tasks(workflow.id)]
            runs = [
                _ns.serialize_agent_run(run)
                for run in state.list_agent_runs(workflow.id, limit=200)
            ]
            verifications = [
                _ns.serialize_verification_run(run)
                for run in state.list_verification_runs(workflow.id, limit=50)
            ]
            failures = [
                _ns.serialize_failure(f) for f in state.list_failures(workflow.id, limit=50)
            ]
            ref = state.get_worktree_ref(workflow.id)
            payload = _ns.serialize_workflow(workflow)
            payload.update(
                {
                    "tasks": tasks,
                    "runs": runs,
                    "verifications": verifications,
                    "failures": failures,
                    "worktree_ref": _ns.serialize_worktree_ref(ref) if ref is not None else None,
                    "review_verdicts": [
                        dict(task["review_verdict"], task_id=task["id"])
                        for task in tasks
                        if task.get("review_verdict") is not None
                    ],
                }
            )
            return payload
        finally:
            self._state_checkin(state)

    def interrupted_work(self, directory: str | Path) -> dict[str, int]:
        """Read-only interrupted-work counts for the shell recovery banner.

        Mirrors :meth:`recover_interrupted` without mutating anything: the
        counts are ``StateStore.count_interrupted_work``'s read-only copy of
        the ``recover_all()`` predicates, plus their ``total`` for display.
        ``total`` sums the entity rows only; ``workflows`` overlaps them and
        is reported for information, not double-counted.
        """
        root = self._operation_root(directory)
        state = self._state_checkout(self._state_path(root))
        try:
            counts = state.count_interrupted_work()
        finally:
            self._state_checkin(state)
        total = (
            counts.get("agent_runs", 0)
            + counts.get("verification_runs", 0)
            + counts.get("tasks", 0)
        )
        return {**counts, "total": total}

    def recover_interrupted(
        self, directory: str | Path, workflow_id: str | None = None
    ) -> dict[str, object]:
        root = self._operation_root(directory)
        state = _ns.StateStore(self._state_path(root))
        try:
            # Delegate to the engine so Failure-row classification and its
            # (task, recovery_state) idempotency key are shared with the CLI.
            # Every pass honours workflow_id inside recover_incomplete:
            # scoping only the task pass would terminate another workflow's
            # live rows.
            config = self._load_config(directory)
            logs = _ns.LogManager(root / ".agentops" / "logs")
            engine = _ns.WorkflowEngine(
                config,
                state,
                _ns.AgentRegistry(config),
                _ns.AgentRunner(
                    logs,
                    config.pass_env_names,
                    config.pass_env_prefixes,
                    run_observer=state.agent_run_observer(),
                    metadata_collector=_ns.GitRunMetadataCollector(),
                    systemd_run_enabled=config.systemd_run_enabled,
                ),
                _ns.Verifier(
                    config.verification_commands,
                    pass_env_names=config.pass_env_names,
                    pass_env_prefixes=config.pass_env_prefixes,
                    systemd_run_enabled=config.systemd_run_enabled,
                ),
                run_observer=state.agent_run_observer(),
                metadata_collector=_ns.GitRunMetadataCollector(),
            )
            return dict(engine.recover_incomplete(workflow_id))
        finally:
            state.close()

    def workflow_readiness(self, directory: str | Path, workflow_id: str) -> dict[str, object]:
        """READY assessment for one workflow, as read by the GUI.

        A read-only projection of the single READY contract in
        :mod:`agentops.execution_model`, which the engine already uses to gate
        merges. The controller adds no readiness rule of its own, so a surface
        reading this can never claim a weaker or stronger merge state than the
        engine would act on.
        """
        root = self._operation_root(directory)
        state = self._state_checkout(self._state_path(root))
        try:
            readiness = _ns.assess_workflow_readiness(state.list_tasks(workflow_id), workflow_id)
        finally:
            self._state_checkin(state)
        return {
            "workflow_id": readiness.workflow_id,
            "ready": readiness.ready,
            "reasons": list(readiness.reasons),
            "verification_ok": readiness.verification_ok,
            "review_ok": readiness.review_ok,
            "evidence_present": readiness.evidence_present,
        }

    def latest_workflow(self, directory: str | Path) -> dict[str, object] | None:
        """Phase 1+3: DTO-backed latest payload with serialized tasks + provenance."""
        state = self._state_checkout(self._state_path(directory))
        try:
            workflow = state.latest_workflow()
            if workflow is None:
                return None
            tasks = [_ns.serialize_task(task) for task in state.list_tasks(workflow.id)]
            runs = [
                _ns.serialize_agent_run(run)
                for run in state.list_agent_runs(workflow.id, limit=200)
            ]
            verifications = [
                _ns.serialize_verification_run(run)
                for run in state.list_verification_runs(workflow.id, limit=50)
            ]
            ref = state.get_worktree_ref(workflow.id)
            payload = _ns.serialize_workflow(workflow)
            payload.update(
                {
                    "tasks": tasks,
                    "runs": runs,
                    "verifications": verifications,
                    "worktree_ref": _ns.serialize_worktree_ref(ref) if ref is not None else None,
                }
            )
            return payload
        finally:
            self._state_checkin(state)
