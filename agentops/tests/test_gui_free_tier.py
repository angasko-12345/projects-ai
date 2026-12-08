"""Free-tier GUI controller surface: worker slots, badges, handoff.

Non-Qt tests: the controller methods the slot strip and Handoff button
call, plus the badge derivation the thread list paints.
"""

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from agentops.config import AppConfig, AgentConfig
from agentops.failure import (
    Failure,
    FailureCategory,
    FailureSeverity,
    FailureSource,
    RecoveryState,
    RepairAction,
)
from agentops.git import WorktreeRef
from agentops.gui import derive
from agentops.gui_controller.controller import AgentOpsController
from agentops.state import StateStore
from agentops.tasks import Task


def _git_repo(root: Path) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    for cmd in (
        ["git", "init", "-q"],
        ["git", "config", "user.email", "free-tier@test.invalid"],
        ["git", "config", "user.name", "Free Tier Test"],
    ):
        subprocess.run(cmd, cwd=root, check=True, env=env, capture_output=True)
    (root / "app.py").write_text("value = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True, env=env, capture_output=True)
    subprocess.run(
        ["git", "commit", "-qm", "base"], cwd=root, check=True, env=env, capture_output=True
    )
    completed = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, check=True, env=env, capture_output=True, text=True
    )
    return completed.stdout.strip()


def _controller() -> AgentOpsController:
    config = AppConfig(
        {
            "fake": AgentConfig(
                "fake",
                sys.executable,
                ("{prompt}",),
                roles=("implementation", "review"),
            )
        },
        {"implementation": ("fake",), "review": ("fake",)},
        (),
        max_attempts=1,
        concurrency=1,
    )
    return AgentOpsController(config=config)


class WorkerStatusTests(unittest.TestCase):
    def test_available_worker_is_ready_and_mock_offered_when_none_ready(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = _controller()
            rows = controller.worker_statuses(Path(directory))
            by_name = {row["name"]: row for row in rows}
            self.assertEqual(by_name["fake"]["state"], "ready")
            self.assertEqual(by_name["fake"]["label"], "Ready")

    def test_persisted_cooldown_renders_as_cooldown(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            controller = _controller()
            state = StateStore(controller._state_path(root))
            try:
                state.set_agent_cooldown(
                    "fake", time.time() + 3600, "usage limit reached"
                )
            finally:
                state.close()
            rows = controller.worker_statuses(root)
            by_name = {row["name"]: row for row in rows}
            self.assertEqual(by_name["fake"]["state"], "cooldown")
            self.assertEqual(by_name["fake"]["label"], "Cooldown")
            self.assertGreater(by_name["fake"]["reset_at"], time.time())
            # The mock slot appears because no real worker is ready now.
            self.assertEqual(by_name["mock-echo"]["state"], "ready")
            self.assertTrue(by_name["mock-echo"]["mock"])


class HandoffTests(unittest.TestCase):
    def _seed(self, root: Path) -> str:
        head = _git_repo(root)
        worktree = root / ".agentops" / "worktrees" / "wt"
        worktree.mkdir(parents=True)
        controller = _controller()
        state = StateStore(controller._state_path(root))
        try:
            workflow_id = state.create_workflow("add the feature")
            task = state.add_task(Task("implement it", "implementation", workflow_id))
            state.create_failure(
                Failure(
                    id="failure-handoff",
                    workflow_id=workflow_id,
                    task_id=task.id,
                    agent_run_id=None,
                    source=FailureSource.AGENT,
                    category=FailureCategory.USAGE_LIMIT,
                    severity=FailureSeverity.MEDIUM,
                    retryable=True,
                    repairable=False,
                    evidence="usage limit reached",
                    primary_error="usage limit reached",
                    recommended_action=RepairAction.RETRY_DIFFERENT_AGENT,
                    recovery_state=RecoveryState.RECOVERED_FAILED,
                )
            )
            state.record_worktree_ref(
                WorktreeRef(
                    id="ref-handoff",
                    workflow_id=workflow_id,
                    path=str(worktree),
                    branch="agentops/feature",
                    base_branch="main",
                    base_commit=head,
                )
            )
        finally:
            state.close()
        return workflow_id

    def test_handoff_to_mock_packs_context_runs_turn_and_records_event(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workflow_id = self._seed(root)
            controller = _controller()
            result = controller.handoff_workflow(root, workflow_id, to_agent="mock-echo")
            self.assertEqual(result["target"], "mock-echo")
            self.assertTrue(result["turn"]["succeeded"])
            pack = result["pack"]
            self.assertEqual(pack["goal"], "add the feature")
            self.assertIn("usage limit", pack["last_limit_error"] or "")
            echo_file = root / ".agentops" / "worktrees" / "wt" / "mock-echo.txt"
            self.assertIn("Handoff context", echo_file.read_text(encoding="utf-8"))
            state = StateStore(controller._state_path(root))
            try:
                events = state.list_events(workflow_id)
            finally:
                state.close()
            self.assertTrue(
                any("handoff" in str(row).lower() for row in events),
                f"expected a handoff event, got {events}",
            )

    def test_handoff_to_cooled_worker_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workflow_id = self._seed(root)
            controller = _controller()
            state = StateStore(controller._state_path(root))
            try:
                state.set_agent_cooldown("fake", time.time() + 3600, "quota")
            finally:
                state.close()
            with self.assertRaises(ValueError):
                controller.handoff_workflow(root, workflow_id, to_agent="fake")


class BadgeTests(unittest.TestCase):
    def test_rate_limited_from_newest_failure_category(self):
        # Real producers: usage-limit truth is the newest Failure row's
        # category (surfaced as latest_failure_category), not a run field.
        workflow = {
            "status": "failed",
            "task_counts": {"failed": 1},
            "latest_failure_category": "USAGE_LIMIT",
        }
        self.assertEqual(
            derive.free_tier_badge(workflow, {}),
            {"label": "Rate-Limited", "key": "rate_limited"},
        )

    def test_running_outranks_an_old_rate_limit(self):
        workflow = {
            "status": "running",
            "task_counts": {"running": 1},
            "latest_failure_category": "USAGE_LIMIT",
        }
        self.assertEqual(derive.free_tier_badge(workflow, {})["label"], "Running")

    def test_turn_complete_waits_for_review(self):
        workflow = {"status": "passed", "task_counts": {"passed": 1, "pending": 3}}
        self.assertEqual(derive.free_tier_badge(workflow, {})["label"], "Needs Review")
        mid = {"status": "pending", "task_counts": {"passed": 1, "pending": 2}}
        self.assertEqual(derive.free_tier_badge(mid, {})["key"], "needs_review")

    def test_merged_and_plain_statuses(self):
        self.assertEqual(
            derive.free_tier_badge({"status": "merged"}, {})["label"], "Merged"
        )
        self.assertEqual(
            derive.free_tier_badge({"status": "blocked"}, {})["label"], "Blocked"
        )


if __name__ == "__main__":
    unittest.main()
