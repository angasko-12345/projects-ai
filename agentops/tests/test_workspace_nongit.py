"""PR2 backend: non-Git sandbox workspaces (workspace.py + integrations).

Hermetic temp fixtures only.  Git-mode behaviour is pinned unchanged by the
existing suites (``test_gui_operation_state``, ``test_cli``, doctor/config
pins adjusted only where the new mode intentionally replaces them).
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

try:
    from tests.support import make_git_repo
except ImportError:
    from support import make_git_repo

from agentops.config import REPO_CONFIG_RELATIVE, AppConfig, AgentConfig, resolve_config_source
from agentops.git import GitError
from agentops.gui_controller import AgentOpsController
from agentops.registry import DetectedAgent
from agentops.runner import RunResult
from agentops.state import StateStore
from agentops.tasks import Task, TaskStatus
from agentops.workflow import WorkflowEngine, WorkflowResult
from agentops.workspace import (
    HARD_BYTES,
    HARD_FILES,
    WARN_BYTES,
    WARN_FILES,
    CopyBackConfirmationRequired,
    EstimateEntry,
    PolicyTier,
    Sandbox,
    WorkspaceConfirmationRequired,
    WorkspaceEstimate,
    WorkspaceHardBlocked,
    WorkspaceHardRefused,
    WorkspaceMode,
    check_workspace_policy,
    cleanup_sandbox,
    copy_back,
    create_sandbox,
    estimate_workspace,
    evaluate_workspace_policy,
    find_sandbox,
    load_sandbox_registry,
    preview_copy_back,
    remove_tree,
    resolve_workspace_mode,
    sweep_sandboxes,
)

SECRET = "SANDBOX-SECRET-DO-NOT-LEAK-9f27c1"
HAS_GIT = shutil.which("git") is not None


def _git(cwd: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=cwd,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


class _TempCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="agentops-nongit-")).resolve()
        self.addCleanup(remove_tree, self.root)

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


@unittest.skipUnless(HAS_GIT, "git is not installed")
class ModeAndEstimateTests(_TempCase):
    def test_git_fixture_resolves_git_mode_to_repo_root(self):
        make_git_repo(self.root)
        self.write("app.py", "a = 1\n")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-qm", "init")
        resolution = resolve_workspace_mode(self.root / "app.py")
        # app.py is a file: resolution walks from it; use the dir itself.
        resolution = resolve_workspace_mode(self.root)
        self.assertIs(resolution.mode, WorkspaceMode.GIT)
        self.assertEqual(resolution.root, self.root)

    def test_plain_fixture_resolves_nongit_to_itself(self):
        resolution = resolve_workspace_mode(self.root)
        self.assertIs(resolution.mode, WorkspaceMode.NONGIT)
        self.assertEqual(resolution.target, self.root)
        self.assertIsNone(resolution.repository_root)

    def test_estimate_applies_exclusions_gitignore_and_env_skip(self):
        self.write("app.py", "a = 1\n")
        self.write("src/mod.py", "x = 1\n")
        self.write(".gitignore", "*.log\nignored_dir/\nblocked/\n!keep.log\n")
        self.write("blocked", "regular file, not a dir\n")
        self.write("debug.log", "no\n")
        self.write("keep.log", "yes\n")
        self.write("ignored_dir/thing.py", "no\n")
        self.write("node_modules/pkg/index.js", "no\n")
        self.write(".venv/lib.py", "no\n")
        self.write("__pycache__/mod.pyc", "no")
        self.write("dist/out.js", "no\n")
        self.write("build/out.js", "no\n")
        self.write("target/out.rs", "no\n")
        self.write(".agentops/state.sqlite", "state")
        self.write(".env", f"TOKEN={SECRET}\n")
        self.write(".env.local", "TOKEN=x\n")

        estimate = estimate_workspace(self.root)
        paths = {entry.relpath for entry in estimate.files}
        # Honoured: negation re-includes keep.log; *.log and ignored_dir/ go.
        # A dir-only pattern does not match a regular file of the same name.
        self.assertEqual(paths, {".gitignore", "app.py", "blocked", "keep.log", "src/mod.py"})
        self.assertEqual(estimate.accounted_files, 5)
        self.assertEqual(estimate.accounted_bytes, sum(entry.size for entry in estimate.files))
        self.assertEqual(estimate.skipped_env_files, (".env", ".env.local"))
        self.assertIn("app.py", estimate.top_level_listing)
        self.assertIn(".env", estimate.top_level_listing)  # names may be listed

    def test_symlink_is_skipped_and_recorded_not_followed(self):
        outside = self.root.parent / f"{self.root.name}-outside.txt"
        outside.write_text("outside\n", encoding="utf-8")
        self.addCleanup(outside.unlink, missing_ok=True)
        self.write("app.py", "a = 1\n")
        link = self.root / "link_out.txt"
        try:
            link.symlink_to(outside)
        except OSError as error:  # Windows without privilege
            self.skipTest(f"cannot create symlink here: {error}")
        estimate = estimate_workspace(self.root)
        self.assertEqual(estimate.skipped_symlinks, ("link_out.txt",))
        self.assertNotIn("link_out.txt", {e.relpath for e in estimate.files})
        sandbox = create_sandbox(self.root)
        self.addCleanup(cleanup_sandbox, sandbox)
        self.assertFalse((sandbox.path / "link_out.txt").exists())
        self.assertFalse((sandbox.path / "link_out.txt").is_symlink())


@unittest.skipUnless(HAS_GIT, "git is not installed")
class PolicyTests(_TempCase):
    def test_drive_root_is_hard_blocked_without_a_walk(self):
        root = Path(Path.cwd().anchor)
        with self.assertRaises(WorkspaceHardBlocked) as caught:
            check_workspace_policy(root)
        self.assertIs(caught.exception.tier, PolicyTier.HARD_BLOCK)
        self.assertIsNone(caught.exception.estimate)  # never estimated
        self.assertIn("drive root", str(caught.exception))

    def test_userprofile_itself_is_hard_blocked_via_injected_home(self):
        home = self.root / "profile"
        home.mkdir()
        with self.assertRaises(WorkspaceHardBlocked) as caught:
            check_workspace_policy(home, environ={"USERPROFILE": str(home)}, home=home)
        self.assertIn("user profile", str(caught.exception))
        # Confirmed does not override a hard block.
        with self.assertRaises(WorkspaceHardBlocked):
            check_workspace_policy(
                home, confirmed=True, environ={"USERPROFILE": str(home)}, home=home
            )

    def test_scratch_root_via_env_requires_confirmation_with_listing_and_estimate(self):
        scratch = self.root / "scratch"
        scratch.mkdir()
        (scratch / "notes.txt").write_text("hi\n", encoding="utf-8")
        (scratch / "data.csv").write_text("a,b\n", encoding="utf-8")
        decision = evaluate_workspace_policy(scratch, environ={"TEMP": str(scratch)})
        self.assertIs(decision.tier, PolicyTier.CONFIRMATION_REQUIRED)
        self.assertFalse(decision.allowed)
        with self.assertRaises(WorkspaceConfirmationRequired) as caught:
            check_workspace_policy(scratch, environ={"TMP": str(scratch)})
        error = caught.exception
        self.assertEqual(error.listing, ("data.csv", "notes.txt"))
        self.assertIsNotNone(error.estimate)
        assert error.estimate is not None
        self.assertEqual(error.estimate.accounted_files, 2)
        self.assertIn("scratch root", str(error))
        # Confirmed passes, but still reports the tier.
        confirmed = check_workspace_policy(scratch, environ={"TEMP": str(scratch)}, confirmed=True)
        self.assertTrue(confirmed.allowed)
        self.assertTrue(confirmed.requires_confirmation)

    def test_scratch_root_override_seam(self):
        self.write("app.py", "a = 1\n")
        decision = evaluate_workspace_policy(
            self.root, scratch_roots=(self.root,), environ={}, home=self.root / "h"
        )
        self.assertIs(decision.tier, PolicyTier.CONFIRMATION_REQUIRED)

    def test_warn_tiers_require_confirmation_with_exact_counts(self):
        fake_files = tuple(EstimateEntry(f"f{index}.txt", 1) for index in range(WARN_FILES + 1))
        estimate = WorkspaceEstimate(target=self.root, files=fake_files)
        with self.assertRaises(WorkspaceConfirmationRequired) as caught:
            check_workspace_policy(self.root, estimate)
        self.assertIn(f"{WARN_FILES + 1} files", str(caught.exception))

        big = WorkspaceEstimate(target=self.root, files=(EstimateEntry("big.bin", WARN_BYTES + 7),))
        with self.assertRaises(WorkspaceConfirmationRequired) as caught:
            check_workspace_policy(self.root, big)
        self.assertIn(f"{WARN_BYTES + 7} bytes", str(caught.exception))

    def test_hard_caps_refuse_even_when_confirmed_with_exact_estimate(self):
        by_size = WorkspaceEstimate(
            target=self.root, files=(EstimateEntry("big.bin", HARD_BYTES + 123),)
        )
        with self.assertRaises(WorkspaceHardRefused) as caught:
            check_workspace_policy(self.root, by_size, confirmed=True)
        self.assertIn(f"{HARD_BYTES + 123} bytes", str(caught.exception))
        self.assertIn(f"{HARD_BYTES} bytes", str(caught.exception))

        by_count = WorkspaceEstimate(
            target=self.root,
            files=tuple(EstimateEntry(f"f{i}", 0) for i in range(HARD_FILES + 1)),
        )
        with self.assertRaises(WorkspaceHardRefused) as caught:
            check_workspace_policy(self.root, by_count, confirmed=True)
        self.assertIn(f"{HARD_FILES + 1} files", str(caught.exception))

    def test_small_target_is_allowed(self):
        self.write("app.py", "a = 1\n")
        decision = check_workspace_policy(self.root, scratch_roots=(), environ={})
        self.assertIs(decision.tier, PolicyTier.OK)
        self.assertTrue(decision.allowed)


@unittest.skipUnless(HAS_GIT, "git is not installed")
class SandboxCreateTests(_TempCase):
    def _rich_target(self):
        self.write("app.py", "a = 1\n")
        self.write(".gitignore", "*.log\n")
        self.write("debug.log", "log\n")
        self.write("node_modules/pkg/index.js", "js\n")
        self.write(".venv/lib.py", "py\n")
        self.write("__pycache__/mod.pyc", "pyc")
        self.write("dist/out.js", "js\n")
        self.write("build/out.js", "js\n")
        self.write("target/out.rs", "rs\n")
        self.write(".agentops/state.sqlite", "state")
        self.write(".env", f"TOKEN={SECRET}\n")

    def test_create_copies_expected_files_and_inits_sandbox_git(self):
        self._rich_target()
        sandbox = create_sandbox(self.root)
        self.addCleanup(cleanup_sandbox, sandbox)
        tracked = _git(sandbox.path, "ls-files").split()
        self.assertEqual(sorted(tracked), [".gitignore", "app.py"])
        self.assertEqual((sandbox.path / "app.py").read_text(), "a = 1\n")
        self.assertTrue((sandbox.path / ".git").is_dir())
        self.assertEqual(sandbox.branch, "main")
        # Local-only identity, repo-scoped.
        self.assertEqual(
            _git(sandbox.path, "config", "--local", "user.email").strip(),
            "agentops-sandbox@localhost",
        )
        # Manifest hashes match the originals taken at copy-in.
        manifest = json.loads(sandbox.manifest_path.read_text(encoding="utf-8"))
        import hashlib

        self.assertEqual(
            manifest["files"]["app.py"]["sha256"],
            hashlib.sha256((self.root / "app.py").read_bytes()).hexdigest(),
        )
        self.assertNotIn(".env", manifest["files"])

    def test_env_secret_never_reaches_sandbox_git_manifest_registry_or_db_bytes(self):
        self._rich_target()
        sandbox = create_sandbox(self.root)
        self.addCleanup(cleanup_sandbox, sandbox)
        self.assertFalse((sandbox.path / ".env").exists())
        # Sandbox git history/show contains no secret.
        self.assertNotIn(SECRET, _git(sandbox.path, "log", "-p", "HEAD"))
        self.assertNotIn(SECRET, _git(sandbox.path, "show", "HEAD:app.py"))
        # Every byte AgentOps wrote into the sandbox container + registry.
        for base in (sandbox.sandbox_dir, self.root / ".agentops"):
            for path in base.rglob("*"):
                if path.is_file() and ".git" not in path.parts:
                    self.assertNotIn(SECRET.encode(), path.read_bytes(), str(path))
        tracked = _git(sandbox.path, "ls-files")
        self.assertNotIn(".env", tracked)

    def test_registry_record_lives_in_target_agentops(self):
        self._rich_target()
        sandbox = create_sandbox(self.root, workflow_id="wf-9")
        self.addCleanup(cleanup_sandbox, sandbox)
        records = load_sandbox_registry(self.root)
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record["workflow_id"], "wf-9")
        self.assertEqual(record["sandbox_path"], str(sandbox.sandbox_dir))
        self.assertEqual(record["manifest_path"], str(sandbox.manifest_path))
        self.assertEqual(record["target"], str(self.root))
        found = find_sandbox(self.root, "wf-9")
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.path, sandbox.path)

    def test_cleanup_is_idempotent_and_validated(self):
        self._rich_target()
        sandbox = create_sandbox(self.root)
        self.assertTrue(cleanup_sandbox(sandbox))
        self.assertFalse(sandbox.sandbox_dir.exists())
        self.assertFalse(cleanup_sandbox(sandbox))  # second time: no-op
        self.assertEqual(load_sandbox_registry(self.root), [])


@unittest.skipUnless(HAS_GIT, "git is not installed")
class CopyBackTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.write("keep.py", "keep = 1\n")
        self.write("gone.py", "gone = 1\n")
        self.write("mod.py", "mod = 1\n")
        self.write(".env", f"TOKEN={SECRET}\n")
        self.sandbox = create_sandbox(self.root)
        self.addCleanup(cleanup_sandbox, self.sandbox)

    def test_unconfirmed_copy_back_copies_nothing(self):
        (self.sandbox.path / "mod.py").write_text("mod = 2\n")
        with self.assertRaises(CopyBackConfirmationRequired) as caught:
            copy_back(self.sandbox)
        self.assertEqual([entry.path for entry in caught.exception.preview.entries], ["mod.py"])
        self.assertEqual((self.root / "mod.py").read_text(), "mod = 1\n")

    def test_confirmed_copies_changes_additions_and_deletions(self):
        (self.sandbox.path / "mod.py").write_text("mod = 2\n")
        (self.sandbox.path / "added.py").write_text("added = 1\n")
        (self.sandbox.path / "gone.py").unlink()
        preview = preview_copy_back(self.sandbox)
        kinds = {entry.path: entry.kind for entry in preview.entries}
        self.assertEqual(kinds, {"added.py": "added", "gone.py": "deleted", "mod.py": "modified"})
        self.assertIn("mod = 2", preview.diff_text)
        result = copy_back(self.sandbox, confirmed=True)
        self.assertEqual(sorted(result.copied), ["added.py", "mod.py"])
        self.assertEqual(result.deleted, ("gone.py",))
        self.assertEqual(result.refused, ())
        self.assertEqual((self.root / "mod.py").read_text(), "mod = 2\n")
        self.assertEqual((self.root / "added.py").read_text(), "added = 1\n")
        self.assertFalse((self.root / "gone.py").exists())

    def test_externally_modified_target_file_is_refused_others_copy(self):
        (self.sandbox.path / "mod.py").write_text("sandbox mod\n")
        (self.sandbox.path / "keep.py").write_text("keep = 2\n")
        (self.root / "mod.py").write_text("user edited meanwhile\n")
        result = copy_back(self.sandbox, confirmed=True)
        self.assertEqual(result.copied, ("keep.py",))
        self.assertEqual([item.path for item in result.refused], ["mod.py"])
        self.assertIn("changed since snapshot", result.refused[0].reason)
        self.assertEqual((self.root / "mod.py").read_text(), "user edited meanwhile\n")
        self.assertEqual((self.root / "keep.py").read_text(), "keep = 2\n")

    def test_deletion_refused_when_target_changed(self):
        (self.sandbox.path / "gone.py").unlink()
        (self.root / "gone.py").write_text("user keep\n")
        result = copy_back(self.sandbox, confirmed=True)
        self.assertEqual(result.deleted, ())
        self.assertEqual([item.path for item in result.refused], ["gone.py"])
        self.assertEqual((self.root / "gone.py").read_text(), "user keep\n")

    def test_env_created_in_sandbox_never_propagates(self):
        (self.sandbox.path / ".env").write_text(f"TOKEN={SECRET}-new\n")
        (self.sandbox.path / "mod.py").write_text("mod = 9\n")
        preview = preview_copy_back(self.sandbox)
        self.assertNotIn(".env", [entry.path for entry in preview.entries])
        result = copy_back(self.sandbox, confirmed=True)
        self.assertNotIn(".env", result.copied)
        self.assertEqual((self.root / ".env").read_text(), f"TOKEN={SECRET}\n")


def _fake_config() -> AppConfig:
    roles = ("architecture", "implementation", "review", "debugging")
    return AppConfig(
        {"fb": AgentConfig("fb", "fake", ("{prompt}",), roles)},
        {role: ("fb",) for role in roles},
        (),
        max_attempts=1,
    )


@unittest.skipUnless(HAS_GIT, "git is not installed")
class ControllerIntegrationTests(_TempCase):
    def _seed(self, wf_tasks):
        state_path = self.root / ".agentops" / "state.sqlite"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        seeded = StateStore(state_path)
        wf_id = seeded.create_workflow("task")
        for role, status, verified in wf_tasks:
            seeded.add_task(
                Task(
                    role,
                    role,
                    wf_id,
                    status=status,
                    verified=verified,
                    result="evidence" if verified else None,
                )
            )
        seeded.close()
        return wf_id, state_path

    def _run_controller(
        self, wf_id, state_path, *, ready, mutate, cancel=False, confirm_copy_back=False
    ):
        import agentops.gui_controller as gc

        self.write("base.txt", "base\n") if not (self.root / "base.txt").exists() else None
        events: list[dict] = []
        sandboxes: list[Sandbox] = []
        real_create = gc.create_sandbox

        def _create(*args, **kwargs):
            box = real_create(*args, **kwargs)
            sandboxes.append(box)
            return box

        def _fake_run(*args, **kwargs):
            # The delegate writes only into the sandbox workspace.
            mutate(sandboxes[0].path)
            return WorkflowResult(wf_id, ready, "ready" if ready else "not ready")

        cancel_event = threading.Event()
        if cancel:
            cancel_event.set()
        controller = AgentOpsController()
        controller._load_config = lambda _directory=None: _fake_config()
        controller._state_path = lambda _root: state_path
        with (
            patch("agentops.gui_controller.asyncio.run", side_effect=_fake_run),
            patch("agentops.gui_controller.WorkflowEngine") as engine_cls,
            patch("agentops.gui_controller.create_sandbox", side_effect=_create),
        ):
            engine_cls.return_value.degradation = MagicMock()
            controller._run_task_operation(
                "task",
                self.root,
                cancel_event,
                events.append,
                confirm_copy_back=confirm_copy_back,
            )
        return controller, events, sandboxes

    def test_ready_pending_then_confirm_copy_back(self):
        self.write("base.txt", "base\n")
        wf_id, state_path = self._seed(
            [
                ("implementation", TaskStatus.PASSED, False),
                ("verification", TaskStatus.PASSED, True),
                ("review", TaskStatus.PASSED, False),
            ]
        )

        def mutate(path: Path):
            (path / "base.txt").write_text("changed in sandbox\n")
            (path / "new.txt").write_text("new\n")

        controller, events, sandboxes = self._run_controller(
            wf_id, state_path, ready=True, mutate=mutate
        )
        # ORIGINAL untouched before copy-back; sandbox preserved + registered.
        self.assertEqual((self.root / "base.txt").read_text(), "base\n")
        self.assertFalse((self.root / "new.txt").exists())
        self.assertTrue(sandboxes[0].sandbox_dir.is_dir())
        final = [e for e in events if e.get("kind") == "workflow-result"][-1]
        self.assertTrue(final["ready"])
        self.assertFalse(final["merged"])
        self.assertTrue(final["copy_back_pending"])
        preview = final["copy_back_preview"]
        self.assertEqual(
            {entry["path"]: entry["kind"] for entry in preview["entries"]},
            {"base.txt": "modified", "new.txt": "added"},
        )
        # workflow_diff reads the sandbox source.
        diff = controller.workflow_diff(self.root, wf_id)
        self.assertEqual(diff["source"], "sandbox")
        self.assertIn("+changed in sandbox", diff["text"])
        self.assertEqual(diff["files_changed"], ["base.txt", "new.txt"])
        # GUI seams agree.
        via_api = controller.copy_back_preview(self.root, wf_id)
        self.assertEqual(via_api["entries"], preview["entries"])
        outcome = controller.confirm_copy_back(self.root, wf_id)
        self.assertEqual(sorted(outcome["copied"]), ["base.txt", "new.txt"])
        self.assertTrue(outcome["sandbox_removed"])
        self.assertEqual((self.root / "base.txt").read_text(), "changed in sandbox\n")
        self.assertEqual((self.root / "new.txt").read_text(), "new\n")
        self.assertFalse(sandboxes[0].sandbox_dir.exists())
        self.assertIsNone(find_sandbox(self.root, wf_id))

    def test_not_ready_sandbox_is_cleaned_and_original_untouched(self):
        self.write("base.txt", "base\n")
        wf_id, state_path = self._seed([("implementation", TaskStatus.FAILED, False)])

        def mutate(path: Path):
            (path / "base.txt").write_text("should vanish\n")

        _controller, _events, sandboxes = self._run_controller(
            wf_id, state_path, ready=False, mutate=mutate
        )
        self.assertFalse(sandboxes[0].sandbox_dir.exists())
        self.assertEqual(load_sandbox_registry(self.root), [])
        self.assertEqual((self.root / "base.txt").read_text(), "base\n")

    def test_refused_copy_back_preserves_the_sandbox_for_inspection(self):
        self.write("base.txt", "base\n")
        wf_id, state_path = self._seed(
            [
                ("implementation", TaskStatus.PASSED, False),
                ("verification", TaskStatus.PASSED, True),
                ("review", TaskStatus.PASSED, False),
            ]
        )

        def mutate(path: Path):
            (path / "base.txt").write_text("sandbox change\n")
            # The user edits the same file in the target after the snapshot,
            # so copy-back refuses it.
            (self.root / "base.txt").write_text("user edit\n")

        _controller, events, sandboxes = self._run_controller(
            wf_id, state_path, ready=True, mutate=mutate, confirm_copy_back=True
        )
        final = [event for event in events if event.get("kind") == "workflow-result"][-1]
        self.assertEqual(final["copy_back_result"]["refused_files"], ["base.txt"])
        self.assertEqual((self.root / "base.txt").read_text(), "user edit\n")
        self.assertTrue(
            sandboxes[0].sandbox_dir.is_dir(),
            "a refused copy-back must keep the sandbox for inspection",
        )

    def test_cancelled_run_cleans_up_sandbox(self):
        self.write("base.txt", "base\n")
        wf_id, state_path = self._seed([("implementation", TaskStatus.PASSED, False)])
        _c, events, sandboxes = self._run_controller(
            wf_id,
            state_path,
            ready=True,
            mutate=lambda path: (path / "x.txt").write_text("x\n"),
            cancel=True,
        )
        self.assertTrue(any(e.get("kind") == "cancelled" for e in events))
        self.assertFalse(sandboxes[0].sandbox_dir.exists())

    def test_run_task_gate_raises_typed_before_any_thread(self):
        self.write("base.txt", "base\n")
        controller = AgentOpsController(config=_fake_config())
        with patch.dict(os.environ, {"TEMP": str(self.root)}):
            with self.assertRaises(WorkspaceConfirmationRequired) as caught:
                controller.run_task("task", self.root, lambda _e: None)
        self.assertFalse(controller._active)
        self.assertIn("scratch root", str(caught.exception))
        # With confirmation the same call starts and finishes (engine has no
        # agents, but the operation lifecycle completes via error callback).
        events: list[dict] = []
        with patch.dict(os.environ, {"TEMP": str(self.root)}):
            controller.run_task("task", self.root, events.append, confirm_nongit=True)
        self.assertTrue(controller.join_operation(timeout=10))
        self.assertTrue(any(e.get("kind") == "thread-finished" for e in events))

    def test_discard_sandbox_removes_without_copying(self):
        self.write("base.txt", "base\n")
        wf_id, state_path = self._seed([("implementation", TaskStatus.PASSED, False)])
        controller, _events, sandboxes = self._run_controller(
            wf_id,
            state_path,
            ready=True,
            mutate=lambda path: (path / "base.txt").write_text("discarded\n"),
        )
        outcome = controller.discard_sandbox(self.root, wf_id)
        self.assertTrue(outcome["sandbox_removed"])
        self.assertFalse(sandboxes[0].sandbox_dir.exists())
        self.assertEqual((self.root / "base.txt").read_text(), "base\n")


@unittest.skipUnless(HAS_GIT, "git is not installed")
class RecoverySweepTests(_TempCase):
    def _engine(self, state):
        config = AppConfig({}, {}, (), max_attempts=1)
        return WorkflowEngine(config, state, MagicMock(), MagicMock(), MagicMock())

    def test_recovery_sweeps_terminalised_sandbox_idempotently_never_unregistered(self):
        self.write("app.py", "a = 1\n")
        self.write(".env", f"TOKEN={SECRET}\n")
        state = StateStore(self.root / ".agentops" / "state.sqlite")
        try:
            # Interrupted workflow with a registered sandbox.
            crashed = state.create_workflow("crashed")
            task = state.add_task(Task("work", "implementation", crashed))
            state.claim_task(task.id)
            doomed = create_sandbox(self.root, workflow_id=crashed)
            # A second workflow marked active in-process: never swept.
            active_wf = state.create_workflow("active")
            active_box = create_sandbox(self.root, workflow_id=active_wf)
            state.register_active_workflow(active_wf)
            try:
                # Unregistered directory: never touched.
                manual = self.root / ".agentops" / "sandboxes" / "manual-keep"
                manual.mkdir(parents=True)
                (manual / "keep.txt").write_text("keep\n")

                engine = self._engine(state)
                summary = engine.recover_incomplete(crashed)
                self.assertEqual(summary["sandboxes_removed"], 1)
                self.assertFalse(doomed.sandbox_dir.exists())
                self.assertTrue(active_box.sandbox_dir.is_dir())
                self.assertTrue((manual / "keep.txt").is_file())
                self.assertIsNone(find_sandbox(self.root, crashed))
                self.assertIsNotNone(find_sandbox(self.root, active_wf))
                # Repeat pass: idempotent, removes nothing more.
                second = engine.recover_incomplete(crashed)
                self.assertEqual(second["sandboxes_removed"], 0)
                # DB bytes carry no secret either.
                db_bytes = (self.root / ".agentops" / "state.sqlite").read_bytes()
                self.assertNotIn(SECRET.encode(), db_bytes)
            finally:
                state.unregister_active_workflow(active_wf)
        finally:
            state.close()

    def test_sweep_without_terminal_set_is_a_noop(self):
        self.write("app.py", "a = 1\n")
        sandbox = create_sandbox(self.root, workflow_id="wf-x")
        self.addCleanup(cleanup_sandbox, sandbox)
        self.assertEqual(sweep_sandboxes(self.root), [])
        self.assertTrue(sandbox.sandbox_dir.is_dir())
        removed = sweep_sandboxes(self.root, terminal_workflow_ids={"wf-x"})
        self.assertEqual(len(removed), 1)
        self.assertFalse(sandbox.sandbox_dir.exists())


class SweepPaginationTests(_TempCase):
    """The sweep must see every terminal workflow, not the newest 50/status."""

    def test_sweep_sees_terminal_workflows_beyond_the_first_page(self):
        state = StateStore(self.root / ".agentops" / "state.sqlite")
        try:
            workflow_ids = []
            for index in range(55):
                workflow_id = state.create_workflow(f"finished {index}")
                implementation = state.add_task(Task("work", "implementation", workflow_id))
                implementation.status = TaskStatus.PASSED
                state.update_task(implementation)
                # A terminal (PASSED) header now requires the READY contract,
                # so seed a real verification + review pair rather than
                # relying on "every task passed".
                verification = state.add_task(Task("verify", "verification", workflow_id))
                verification.status = TaskStatus.PASSED
                verification.verified = True
                verification.verification_run_id = f"run-{index}"
                verification.result = "verification transcript"
                state.update_task(verification)
                review = state.add_task(Task("review", "review", workflow_id))
                review.status = TaskStatus.PASSED
                state.update_task(review)
                self.assertEqual(state.refresh_workflow_status(workflow_id), TaskStatus.PASSED)
                workflow_ids.append(workflow_id)
            containers = []
            records = []
            for index, workflow_id in enumerate(workflow_ids):
                container = self.root / ".agentops" / "sandboxes" / f"box-{index}"
                container.mkdir(parents=True)
                (container / "workspace.txt").write_text("x", encoding="utf-8")
                containers.append(container)
                records.append(
                    {
                        "id": f"box-{index}",
                        "workflow_id": workflow_id,
                        "sandbox_path": str(container),
                    }
                )
            (self.root / ".agentops" / "sandboxes.json").write_text(
                json.dumps(records), encoding="utf-8"
            )
            sweep_sandboxes(self.root, state=state)
        finally:
            state.close()
        remaining = [container for container in containers if container.exists()]
        self.assertEqual(
            remaining,
            [],
            f"{len(remaining)} sandbox(es) of terminal workflows were not swept",
        )


@unittest.skipUnless(HAS_GIT, "git is not installed")
class SandboxEngineSemanticsTests(_TempCase):
    def _engine(self, state, runner):
        roles = ("architecture", "implementation", "review", "debugging")
        config = AppConfig(
            {"fb": AgentConfig("fb", "fake", ("{prompt}",), roles)},
            {role: ("fb",) for role in roles},
            (),
            max_attempts=1,
        )
        registry = MagicMock()
        registry.select.return_value = DetectedAgent(config.agents["fb"], True, "fake")
        return WorkflowEngine(
            config,
            state,
            registry,
            runner,
            MagicMock(),
            metadata_collector=MagicMock(return_value=SimpleNamespace(files_changed=("app.py",))),
        )

    def test_planner_no_modify_snapshot_fires_inside_sandbox_git(self):
        self.write("app.py", "a = 1\n")
        sandbox = create_sandbox(self.root)
        self.addCleanup(cleanup_sandbox, sandbox)
        state = StateStore(self.root / ".agentops" / "state.sqlite")
        try:
            wf_id = state.create_workflow("plan it")
            task = state.add_task(Task("plan", "architecture", wf_id, max_attempts=1))

            async def fake_run(agent, prompt, directory, task_id, cancel_event=None, **kw):
                # Planner must not modify: it does, inside the sandbox.
                (Path(directory) / "app.py").write_text("hacked\n")
                return RunResult(
                    agent.config.name,
                    ("fake",),
                    0,
                    "the plan",
                    "",
                    0.01,
                    False,
                    Path("x.log"),
                )

            runner = MagicMock()
            runner.run_agent = fake_run
            engine = self._engine(state, runner)
            asyncio.run(engine._execute_task(task, sandbox.path))
            finished = state.get_task(task.id)
            self.assertEqual(finished.status, TaskStatus.FAILED)
            self.assertIn("policy violation", finished.result or "")
        finally:
            state.close()

    def test_security_prescan_scans_sandbox_git_diff(self):
        self.write("app.py", "a = 1\n")
        sandbox = create_sandbox(self.root)
        self.addCleanup(cleanup_sandbox, sandbox)
        state = StateStore(self.root / ".agentops" / "state.sqlite")
        try:
            wf_id = state.create_workflow("ship")
            task = state.add_task(Task("sec", "security", wf_id))
            engine = self._engine(state, MagicMock())
            self.assertIsNone(engine._security_prescan_reason(task, sandbox.path))
            (sandbox.path / "app.py").write_text('key = "AKIAIOSFODNN7EXAMPLE"\n')
            reason = engine._security_prescan_reason(task, sandbox.path)
            self.assertIsNotNone(reason)
            assert reason is not None
            self.assertIn("credential-like", reason)
            self.assertNotIn("AKIAIOSFODNN7EXAMPLE", reason)  # describe() only
        finally:
            state.close()


class ConfigAndDoctorTests(_TempCase):
    def test_nongit_target_config_is_honoured_from_target_and_subdir(self):
        config_path = self.write(str(REPO_CONFIG_RELATIVE), '{"agents": {}}\n')
        source = resolve_config_source(
            None, self.root, platform="linux", environ={}, home=self.root / "h"
        )
        self.assertEqual((source.source, source.path), ("repo", config_path.resolve()))
        sub = self.root / "src"
        sub.mkdir()
        source = resolve_config_source(
            None, sub, platform="linux", environ={}, home=self.root / "h"
        )
        self.assertEqual((source.source, source.path), ("repo", config_path.resolve()))
        self.assertEqual(source.repository_root, self.root.resolve())

    def test_nongit_doctor_reports_mode_estimate_policy_instead_of_block(self):
        from agentops.doctor import BLOCK, OK, WARN, run_doctor

        self.write("tests/test_a.py", "import unittest\n")
        config = self.root / "conf.json"
        config.write_text(
            json.dumps(
                {
                    "agents": {"kilo": {"command": "kilo"}},
                    "verification": {
                        "default_profile": "standard",
                        "profiles": {
                            "standard": {
                                "checks": [
                                    {
                                        "name": "tests",
                                        "class": "tests",
                                        "command": [
                                            "python",
                                            "-m",
                                            "unittest",
                                            "discover",
                                            "-s",
                                            "tests",
                                        ],
                                    }
                                ]
                            }
                        },
                    },
                }
            ),
            encoding="utf-8",
        )

        class Done:
            def __init__(self, rc=0, out="", err=""):
                self.returncode, self.stdout, self.stderr = rc, out, err

        def run(command, cwd, timeout):
            argv = list(command)
            if argv[1:2] == ["--version"]:
                return Done(0, "git version 2.45.0\n")
            if argv[1:3] == ["rev-parse", "--show-toplevel"]:
                return Done(128, "", "not a git repo")
            if argv[1:2] == ["-c"]:
                return Done(0, "")
            return Done(0, "1.0.0\n")

        which = {"git": "/g", "kilo": "/k", "python": "/p"}
        report = run_doctor(
            self.root,
            config,
            platform="linux",
            which=lambda name: which.get(name),
            run=run,
            environ={},
            home=self.root / "home",
        )
        self.assertEqual(report.workspace_mode, "nongit")
        statuses = {item.id: item.status for item in report.findings}
        self.assertEqual(statuses["repository"], OK)
        self.assertEqual(statuses["workspace-policy"], OK)
        self.assertEqual(report.counts[BLOCK], 0, report.render_text())
        data = report.to_json()
        self.assertEqual(data["workspace"]["mode"], "nongit")
        self.assertGreater(data["workspace"]["estimate"]["file_count"], 0)
        repo_check = next(item for item in data["checks"] if item["id"] == "repository")
        self.assertIn("non-Git sandbox mode is available", repo_check["message"])
        _ = WARN


@unittest.skipUnless(HAS_GIT, "git is not installed")
class CliNongitTests(_TempCase):
    def _services(self, manager):
        from agentops.cli import CliServices

        return CliServices(
            config=AppConfig({}, {}),
            worktree_manager=lambda: manager,
            state_store=MagicMock(side_effect=AssertionError("state must not open")),
        )

    def test_task_policy_gate_surfaces_as_cli_error_without_state(self):
        self.write("app.py", "a = 1\n")
        manager = MagicMock()
        manager.repository_root.side_effect = GitError("Not a Git repository")
        from agentops.cli import main

        out = io.StringIO()
        with patch.dict(os.environ, {"TEMP": str(self.root)}), contextlib.redirect_stdout(out):
            code = main(
                ["task", "ship it", "--cwd", str(self.root)], services=self._services(manager)
            )
        self.assertEqual(code, 1)
        text = out.getvalue()
        self.assertIn("ERROR:", text)
        self.assertIn("confirmation_required", text)
        self.assertIn("1 files", text)
        self.assertIn("app.py", text)

    def test_copy_back_command_preview_then_yes(self):
        self.write("app.py", "a = 1\n")
        sandbox = create_sandbox(self.root, workflow_id="wf-cli")
        (sandbox.path / "app.py").write_text("a = 2\n")
        from agentops.cli import main

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["copy-back", "--cwd", str(self.root), "--workflow", "wf-cli"])
        self.assertEqual(code, 2)
        self.assertIn("modified", out.getvalue())
        self.assertEqual((self.root / "app.py").read_text(), "a = 1\n")
        self.assertTrue(sandbox.sandbox_dir.is_dir())

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["copy-back", "--cwd", str(self.root), "--workflow", "wf-cli", "--yes"])
        self.assertEqual(code, 0, out.getvalue())
        self.assertEqual((self.root / "app.py").read_text(), "a = 2\n")
        self.assertFalse(sandbox.sandbox_dir.exists())


if __name__ == "__main__":
    unittest.main()
