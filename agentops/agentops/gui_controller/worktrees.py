"""AgentOpsController: git worktrees, manual merge retry and worktree provenance."""

from __future__ import annotations

from pathlib import Path

from .. import gui_controller as _ns


class WorktreesMixin:
    """Git worktrees, manual merge retry and worktree provenance."""

    def list_worktrees(self, directory: str | Path) -> list[dict[str, object]]:
        root = self._operation_root(directory)
        manager = _ns.GitWorktreeManager()
        entries: list[dict[str, object]] = []
        for info in manager.list_worktrees(root):
            try:
                status = manager.worktree_status(info.path)
            except _ns.GitError:
                status = "(status unavailable)"
            entries.append(
                {
                    "repository": str(info.repository),
                    "path": str(info.path),
                    "branch": info.branch,
                    "head": info.head,
                    "managed": info.managed,
                    "status": status,
                }
            )
        return entries

    def inspect_worktree(self, directory: str | Path, path: str | Path) -> dict[str, object]:
        root = self._operation_root(directory)
        return _ns.GitWorktreeManager().inspect_worktree(root, path)

    def cleanup_worktree(
        self,
        directory: str | Path,
        path: str | Path,
        delete_unmerged_branch: bool = False,
    ) -> dict[str, object]:
        root = self._operation_root(directory)
        return _ns.GitWorktreeManager().cleanup_worktree(root, path, delete_unmerged_branch)

    def retry_merge(self, directory: str | Path, path: str | Path) -> dict[str, object]:
        """Re-attempt a merge for a preserved worktree (manual recovery path).

        This is an explicit operator action, not a readiness decision, so it
        deliberately does not run the READY contract: the workflow that
        produced the worktree may no longer exist in state, and the operator is
        choosing to merge now. The normal flow already gates merges on
        ``result.ready`` (see ``_run_operation`` and ``cli.run``).

        The safety gates here are the ones that still matter for a blind
        re-merge: the worktree must be clean, must be a managed ``agentops/*``
        branch, and must merge against the stored base branch/commit when
        provenance exists, so a moved base is still refused by ``merge()``.
        """
        root = self._operation_root(directory)
        manager = _ns.GitWorktreeManager()
        info = manager.inspect_worktree(root, path)
        if str(info.get("status", "")).strip():
            raise _ns.GitError("Refusing to retry a merge with uncommitted worktree changes.")
        branch = info.get("branch")
        if not isinstance(branch, str) or not branch.startswith("agentops/"):
            raise _ns.GitError("Retry is only supported for managed agentops/* worktree branches.")
        state = self._state_checkout(self._state_path(root))
        try:
            stored = state.find_worktree_ref_by_path(str(info["path"]))
        finally:
            self._state_checkin(state)
        if stored is not None:
            # Stored provenance wins: the retry must target the original base
            # branch/commit, not whatever HEAD happens to be now.
            worktree = _ns.Worktree(
                root, Path(str(info["path"])), stored.branch, stored.base_branch, stored.base_commit
            )
        else:
            worktree = _ns.Worktree(
                root,
                Path(str(info["path"])),
                branch,
                manager.current_branch(root),
                manager.current_commit(root),
            )
        manager.merge(worktree)
        return {
            "merged": True,
            "path": str(info["path"]),
            "branch": worktree.branch,
            "base_branch": worktree.base_branch,
            "used_stored_provenance": stored is not None,
        }

    def get_worktree_ref(self, directory: str | Path, workflow_id: str) -> dict[str, object] | None:
        """Phase 3: expose persisted provenance for one workflow."""
        root = self._operation_root(directory)
        state = self._state_checkout(self._state_path(root))
        try:
            ref = state.get_worktree_ref(workflow_id)
            return _ns.serialize_worktree_ref(ref) if ref is not None else None
        finally:
            self._state_checkin(state)

    def list_worktree_refs(
        self, directory: str | Path, workflow_id: str | None = None
    ) -> list[dict[str, object]]:
        """Phase 3: list persisted provenance records."""
        root = self._operation_root(directory)
        state = self._state_checkout(self._state_path(root))
        try:
            return [
                _ns.serialize_worktree_ref(ref) for ref in state.list_worktree_refs(workflow_id)
            ]
        finally:
            self._state_checkin(state)

    def _sandbox_for_workflow(self, directory: str | Path, workflow_id: str):
        """Registered sandbox for ``workflow_id`` under ``directory``'s target."""
        resolution = self._workspace_resolution(directory)
        target = (
            resolution.target if resolution.mode is _ns.WorkspaceMode.NONGIT else Path(directory)
        )
        # Registry lives at <target>/.agentops; _operation_root already
        # resolves a Git root, and a non-Git directory is its own target.
        return _ns.find_sandbox(self._operation_root(directory), workflow_id) or _ns.find_sandbox(
            target, workflow_id
        )

    def copy_back_preview(
        self, directory: str | Path, workflow_id: str, max_bytes: int = 262144
    ) -> dict[str, object]:
        """Copy-back preview for a READY non-Git workflow (GUI confirmation seam).

        Returns the workspace preview dict: ``entries`` (added / modified /
        deleted vs the copy-in manifest), ``files_changed``, sandbox git
        ``diff`` text vs the initial snapshot commit, and identifiers.
        Raises ``KeyError`` when no sandbox is registered for the workflow.
        """
        sandbox = self._sandbox_for_workflow(directory, workflow_id)
        if sandbox is None:
            raise KeyError(f"No registered sandbox for workflow: {workflow_id}")
        preview = _ns.preview_copy_back(sandbox, max_bytes=max_bytes)
        return {"workflow_id": workflow_id, "mode": "nongit", **preview.to_dict()}

    def confirm_copy_back(
        self, directory: str | Path, workflow_id: str, max_bytes: int = 262144
    ) -> dict[str, object]:
        """Explicitly confirm copy-back of a READY sandbox into its target.

        Per-file conflicts (target changed/missing/appeared since the
        snapshot) are refused and reported; the rest copies.  The sandbox is
        removed when nothing was refused; on a partial refusal it stays
        registered (status ``copy_back_partial``) for inspection/discard and
        ``sandbox_removed`` is False.  Raises ``KeyError`` when no sandbox
        is registered for the workflow.
        """
        sandbox = self._sandbox_for_workflow(directory, workflow_id)
        if sandbox is None:
            raise KeyError(f"No registered sandbox for workflow: {workflow_id}")
        outcome = _ns.copy_back(sandbox, confirmed=True, max_bytes=max_bytes)
        removed = False
        if not outcome.refused:
            removed = _ns.cleanup_sandbox(sandbox)
        else:
            _ns.register_sandbox_workflow(sandbox, workflow_id, status="copy_back_partial")
        return {
            "workflow_id": workflow_id,
            "mode": "nongit",
            "sandbox_removed": removed,
            "sandbox": str(sandbox.path),
            **outcome.to_dict(),
        }

    def discard_sandbox(self, directory: str | Path, workflow_id: str) -> dict[str, object]:
        """Discard a registered sandbox without copying anything back."""
        sandbox = self._sandbox_for_workflow(directory, workflow_id)
        if sandbox is None:
            raise KeyError(f"No registered sandbox for workflow: {workflow_id}")
        removed = _ns.cleanup_sandbox(sandbox)
        return {
            "workflow_id": workflow_id,
            "mode": "nongit",
            "sandbox_removed": removed,
            "sandbox": str(sandbox.path),
        }

    def workflow_diff(
        self, directory: str | Path, workflow_id: str, max_bytes: int = 262144
    ) -> dict[str, object]:
        """Read-only diff for the diff pane, from the best source still on disk.

        0. ``sandbox`` (non-Git workflows): a registered sandbox still on
           disk, so ``git -C <sandbox> diff <initial_commit>`` plus the
           manifest ``entries`` (which also list added untracked files).
        1. ``worktree``: the managed worktree is still registered, so
           ``git -C <path> diff <base_commit>`` (committed and uncommitted edits).
        2. ``branch``: the ``agentops/*`` branch still exists, so
           ``git diff <base_commit> <branch>`` at the repository root.
        3. ``stat``: the newest run that recorded changes, as its ``diff_stat``
           (or its ``files_changed`` list). Empty text when nothing was recorded.

        A recorded path outside ``.agentops/worktrees`` is refused (GitError).
        """
        if not isinstance(max_bytes, int) or max_bytes < 1:
            raise ValueError("Diff max_bytes must be a positive integer.")
        root = self._operation_root(directory)
        state = self._state_checkout(self._state_path(root))
        try:
            ref = state.get_worktree_ref(workflow_id)
            runs = state.list_agent_runs(workflow_id=workflow_id, limit=1000)
        finally:
            self._state_checkin(state)
        payload: dict[str, object] = {
            "source": "stat",
            "text": "",
            "truncated": False,
            "base_commit": ref.base_commit if ref else None,
            "branch": ref.branch if ref else None,
            "path": ref.path if ref else None,
        }
        sandbox = self._sandbox_for_workflow(directory, workflow_id)
        if sandbox is not None and sandbox.path.is_dir():
            manager = _ns.GitWorktreeManager()
            text, truncated = manager.diff_against(
                sandbox.path, sandbox.base_commit, None, max_bytes
            )
            preview = _ns.preview_copy_back(sandbox, max_bytes=max_bytes)
            return {
                **payload,
                "source": "sandbox",
                "text": text,
                "truncated": truncated,
                "base_commit": sandbox.base_commit,
                "branch": sandbox.branch,
                "path": str(sandbox.path),
                "sandbox_id": sandbox.id,
                "mode": "nongit",
                "entries": [entry.to_dict() for entry in preview.entries],
                "files_changed": [entry.path for entry in preview.entries],
            }
        if ref is not None:
            manager = _ns.GitWorktreeManager()
            if manager.managed_worktree(root, ref.path) is not None:
                text, truncated = manager.diff_against(ref.path, ref.base_commit, None, max_bytes)
                return {**payload, "source": "worktree", "text": text, "truncated": truncated}
            if ref.branch.startswith("agentops/"):
                try:
                    text, truncated = manager.diff_against(
                        root, ref.base_commit, f"refs/heads/{ref.branch}", max_bytes
                    )
                except _ns.GitError:
                    pass  # branch (or base) gone: fall back to the recorded stat
                else:
                    return {**payload, "source": "branch", "text": text, "truncated": truncated}
        run = next((r for r in reversed(runs) if r.files_changed or r.diff_stat), None)
        if run is not None:
            payload["text"] = (run.diff_stat or "").strip() or "\n".join(run.files_changed)
        return payload
