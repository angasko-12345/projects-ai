"""Autonomy regressions: real handoffs and autonomous review repair.

Two gaps made the standard flow a chain of independent agents rather than one
workflow:

1. `_prompt_with_history` built a prompt from the task description alone. A
   dependent agent never saw the result of the task it depends on, so
   `implementation` could not use the architecture plan and `review` could not
   see what it was reviewing.
2. `run_high_level` returned "Review did not pass." the moment a review failed.
   A demonstrated review rejection -- the one defect the whole chain of agents
   exists to find -- ended the run instead of being repaired, re-verified, and
   re-reviewed within the `workflows.max_review_rounds` budget.
"""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from agentops.agent_run import AgentRunMetadata
from agentops.config import AppConfig, AgentConfig
from agentops.failure import (
    Failure,
    FailureCategory,
    FailureSeverity,
    FailureSource,
    RepairAction,
)
from agentops.registry import DetectedAgent
from agentops.runner import RunResult
from agentops.state import StateStore
from agentops.tasks import Task, TaskStatus
from agentops.workflow import HANDOFF_RESULT_CHARS, WorkflowEngine


class _Harness(unittest.TestCase):
    """One engine whose fake runner records prompts and can fail chosen roles.

    Prompts are captured per task so a test can assert on what a specific
    agent was actually handed, rather than on an internal helper.
    """

    def setUp(self):
        self.config = AppConfig(
            {
                "fallback": AgentConfig(
                    "fallback",
                    "fake",
                    ("{prompt}",),
                    ("architecture", "implementation", "review", "debugging"),
                )
            },
            {
                role: ("fallback",)
                for role in ("architecture", "implementation", "review", "debugging")
            },
            (("test",),),
            max_attempts=2,
            concurrency=1,
            max_repair_cycles=getattr(self, "repair_cycles", 1),
            # Issue #12: review repair is bounded by max_review_rounds, not
            # max_repair_cycles (which still bounds verification repair).
            max_review_rounds=getattr(self, "repair_cycles", 1),
        )
        self.state = StateStore(":memory:")
        self.registry = MagicMock()
        self.registry.select.return_value = DetectedAgent(
            self.config.agents["fallback"], True, "fake"
        )
        self.prompts: dict[str, str] = {}
        self.review_calls = 0
        self.review_fails_while = lambda: False
        self.runner = MagicMock()
        self.runner.run_agent = self._run_agent
        self.verifier = MagicMock()
        # A fresh coroutine per call: a MagicMock `return_value` hands out the
        # same coroutine object every time and an awaited coroutine cannot be
        # reused, so a second verification would raise instead of running.
        self.verifier.run = MagicMock(
            side_effect=lambda *a, **k: asyncio.sleep(
                0, result=[MagicMock(succeeded=True, output="verification transcript")]
            )
        )
        self.metadata_collector = MagicMock(
            return_value=AgentRunMetadata(files_changed=("src/app.py",))
        )

    def tearDown(self):
        self.state.close()

    async def _run_agent(self, agent, prompt, directory, task_id, cancel_event=None):
        self.prompts[task_id] = prompt
        role = self.state.get_task(task_id).role
        if role == "review":
            self.review_calls += 1
            if self.review_fails_while():
                return RunResult(
                    agent.config.name,
                    ("fake",),
                    1,
                    "REVIEW_FINDING: missing error handling",
                    "",
                    0.01,
                    False,
                    Path(f"{task_id}.log"),
                )
        stdout = (
            '{"schema_version":1,"verdict":"approve","blocking":[],'
            '"non_blocking":[],"confidence":0.99}'
            if role == "review"
            else f"{role} result"
        )
        return RunResult(
            agent.config.name, ("fake",), 0, stdout, "", 0.01, False, Path(f"{task_id}.log")
        )

    def engine(self) -> WorkflowEngine:
        return WorkflowEngine(
            self.config,
            self.state,
            self.registry,
            self.runner,
            self.verifier,
            metadata_collector=self.metadata_collector,
        )

    def prompt_for(self, workflow_id: str, role: str, occurrence: int = 0) -> str:
        matching = [
            self.state.get_task(task.id)
            for task in self.state.list_tasks(workflow_id)
            if task.role == role
        ]
        task = matching[occurrence]
        return self.prompts[task.id]

    def tasks_of(self, workflow_id: str, role: str) -> list:
        return [task for task in self.state.list_tasks(workflow_id) if task.role == role]


class DependencyHandoffTests(_Harness):
    """A dependent agent must receive what its dependency produced."""

    def test_implementation_receives_the_architecture_result(self):
        result = asyncio.run(self.engine().run_high_level("Add dark mode", Path.cwd()))
        self.assertTrue(result.ready, result.summary)
        prompt = self.prompt_for(result.workflow_id, "implementation")
        self.assertIn(
            "architecture result", prompt, "implementation must receive the architecture result"
        )
        self.assertIn("Role: architecture", prompt)
        self.assertIn(
            "Plan a safe implementation for: Add dark mode",
            prompt,
            "the handoff must carry the dependency's description",
        )

    def test_review_receives_implementation_and_verification_context(self):
        result = asyncio.run(self.engine().run_high_level("Add dark mode", Path.cwd()))
        self.assertTrue(result.ready, result.summary)
        prompt = self.prompt_for(result.workflow_id, "review")
        self.assertIn("implementation result", prompt, "review must receive what it is reviewing")
        self.assertIn(
            "verification transcript", prompt, "review must receive the verification evidence"
        )

    def test_handoff_carries_one_block_per_dependency_with_a_result(self):
        # Review depends on both implementation and verification, so it gets
        # two blocks. An empty result contributes nothing: an empty "Previous
        # task" block would be context with no information in it.
        result = asyncio.run(self.engine().run_high_level("Add dark mode", Path.cwd()))
        plan = self.tasks_of(result.workflow_id, "architecture")[0]
        self.assertTrue(plan.result, "precondition: architecture produced a result")
        self.assertEqual(
            self.prompt_for(result.workflow_id, "implementation").count("Previous task:"), 1
        )
        self.assertEqual(self.prompt_for(result.workflow_id, "review").count("Previous task:"), 2)

    def test_retry_prompt_still_carries_the_previous_failure(self):
        # The handoff is additive. The existing retry contract -- a failed
        # attempt's evidence reaching the next attempt -- must survive it.
        review_only = AppConfig(
            self.config.agents,
            self.config.role_preferences,
            (("test",),),
            max_attempts=2,
            concurrency=1,
            max_repair_cycles=1,
        )

        attempts_seen: dict[str, int] = {}
        # Only `implementation` is flaky, so the retry path is exercised without
        # the review-repair cycle taking over the run.
        flaky_role = "implementation"

        async def _run_agent(agent, prompt, directory, task_id, cancel_event=None):
            attempts_seen[task_id] = attempts_seen.get(task_id, 0) + 1
            self.prompts[f"{task_id}#{attempts_seen[task_id]}"] = prompt
            role = self.state.get_task(task_id).role
            if role == flaky_role and attempts_seen[task_id] == 1:
                return RunResult(
                    agent.config.name,
                    ("fake",),
                    1,
                    "",
                    "TRANSIENT BOOM",
                    0.01,
                    False,
                    Path(f"{task_id}.log"),
                )
            stdout = (
                '{"schema_version":1,"verdict":"approve","blocking":[],'
                '"non_blocking":[],"confidence":0.99}'
                if role == "review"
                else f"{role} result"
            )
            return RunResult(
                agent.config.name, ("fake",), 0, stdout, "", 0.01, False, Path(f"{task_id}.log")
            )

        self.runner.run_agent = _run_agent
        engine = WorkflowEngine(
            review_only,
            self.state,
            self.registry,
            self.runner,
            self.verifier,
            metadata_collector=self.metadata_collector,
        )
        result = asyncio.run(engine.run_high_level("Add dark mode", Path.cwd()))
        self.assertTrue(result.ready, result.summary)
        implementation = self.tasks_of(result.workflow_id, "implementation")[0]
        self.assertEqual(attempts_seen[implementation.id], 2, "precondition: a retry happened")
        retry_prompt = self.prompts[f"{implementation.id}#2"]
        self.assertIn(
            "TRANSIENT BOOM", retry_prompt, "the retry must still inherit the previous failure"
        )
        self.assertIn(
            "architecture result",
            retry_prompt,
            "the retry must still inherit the dependency handoff",
        )

    def test_dependency_result_is_bounded(self):
        # Unbounded handoff text is how a prompt becomes larger than the agent's
        # context. The ceiling is enforced here rather than trusted.
        oversized = "x" * (HANDOFF_RESULT_CHARS * 4)

        async def _run_agent(agent, prompt, directory, task_id, cancel_event=None):
            self.prompts[task_id] = prompt
            role = self.state.get_task(task_id).role
            stdout = (
                oversized
                if role == "architecture"
                else (
                    '{"schema_version":1,"verdict":"approve","blocking":[],'
                    '"non_blocking":[],"confidence":0.99}'
                    if role == "review"
                    else f"{role} result"
                )
            )
            return RunResult(
                agent.config.name, ("fake",), 0, stdout, "", 0.01, False, Path(f"{task_id}.log")
            )

        self.runner.run_agent = _run_agent
        result = asyncio.run(self.engine().run_high_level("Add dark mode", Path.cwd()))
        self.assertTrue(result.ready, result.summary)
        prompt = self.prompt_for(result.workflow_id, "implementation")
        self.assertIn("[truncated]", prompt)
        self.assertLess(
            len(prompt),
            HANDOFF_RESULT_CHARS * 2,
            "a truncated dependency result must still fit the budget",
        )


class ReviewRepairAutonomyTests(_Harness):
    """A failed review is a demonstrated defect, so it is repaired."""

    def test_failed_review_creates_a_repair_task(self):
        self.review_fails_while = lambda: self.review_calls <= 2
        result = asyncio.run(self.engine().run_high_level("Add dark mode", Path.cwd()))
        repairs = self.tasks_of(result.workflow_id, "debugging")
        self.assertTrue(repairs, "a failed review must create a repair task")

    def test_repair_task_receives_the_review_failure(self):
        self.review_fails_while = lambda: self.review_calls <= 2
        result = asyncio.run(self.engine().run_high_level("Add dark mode", Path.cwd()))
        repair = self.tasks_of(result.workflow_id, "debugging")[0]
        self.assertIn("REVIEW_FINDING: missing error handling", repair.description)
        self.assertIn(
            "REVIEW_FINDING: missing error handling",
            self.prompts[repair.id],
            "the debugging agent must be handed the review failure itself",
        )

    def test_repair_receives_the_finding_when_the_review_exhausts_its_attempts(self):
        # Observed live: the review rejected the change, the retry found no
        # alternative agent, and `task.result` ended up holding the ROUTING
        # error rather than the finding. Repairing from `result` alone would
        # have sent the debugging agent after a nonexistent routing bug. The
        # finding is still on the review task's failure rows, so it must be
        # recovered from there.
        self.review_fails_while = lambda: self.review_calls <= 2
        fallback = DetectedAgent(self.config.agents["fallback"], True, "fake")

        def _select(role, excluded=None, required_capabilities=()):
            # A retry of the only configured agent has nowhere else to go,
            # which is what left `review.result` holding a routing error.
            if excluded:
                return None
            return fallback

        self.registry.select.side_effect = _select
        result = asyncio.run(self.engine().run_high_level("Add dark mode", Path.cwd()))
        review = self.tasks_of(result.workflow_id, "review")[0]
        self.assertIs(review.status, TaskStatus.FAILED)
        self.assertIn(
            "No installed agent supports role",
            review.result or "",
            "precondition: the exhausted review's result is the routing error",
        )
        repair = self.tasks_of(result.workflow_id, "debugging")[0]
        self.assertIn(
            "REVIEW_FINDING: missing error handling",
            repair.description,
            "the finding must be recovered from the review's failure rows",
        )

    def test_repair_is_followed_by_verification_and_re_review(self):
        self.review_fails_while = lambda: self.review_calls <= 2
        result = asyncio.run(self.engine().run_high_level("Add dark mode", Path.cwd()))
        tasks = self.state.list_tasks(result.workflow_id)
        roles = [task.role for task in tasks]
        self.assertEqual(roles[:4], ["architecture", "implementation", "verification", "review"])
        self.assertEqual(
            roles[4:],
            ["debugging", "verification", "review"],
            "a review failure must be repaired, re-verified, re-reviewed",
        )

    def test_passing_re_review_reaches_ready(self):
        # The reviewer rejects once (both attempts of its task), then accepts
        # the repaired change. Only the authoritative READY contract may
        # declare success, so this must go through assert_tasks_ready.
        self.review_fails_while = lambda: self.review_calls <= 2
        result = asyncio.run(self.engine().run_high_level("Add dark mode", Path.cwd()))
        self.assertTrue(result.ready, result.summary)
        self.assertEqual(result.summary, "READY")
        self.assertIs(self.tasks_of(result.workflow_id, "review")[-1].status, TaskStatus.PASSED)


class ReviewRepairBudgetTests(_Harness):
    """The repair loop is bounded and never invents a pass."""

    repair_cycles = 1

    def test_zero_repair_cycles_creates_no_repair_task(self):
        self.config = AppConfig(
            self.config.agents,
            self.config.role_preferences,
            (("test",),),
            max_attempts=2,
            concurrency=1,
            max_repair_cycles=0,
            max_review_rounds=0,
        )
        self.review_fails_while = lambda: True
        result = asyncio.run(self.engine().run_high_level("Add dark mode", Path.cwd()))
        self.assertFalse(result.ready)
        self.assertEqual(self.tasks_of(result.workflow_id, "debugging"), [])
        self.assertEqual(len(self.state.list_tasks(result.workflow_id)), 4)

    def test_exhausted_repair_cycles_remain_not_ready(self):
        self.review_fails_while = lambda: True
        result = asyncio.run(self.engine().run_high_level("Add dark mode", Path.cwd()))
        self.assertFalse(result.ready, "an unrepaired review rejection is not READY")
        self.assertEqual(len(self.state.list_tasks(result.workflow_id)), 4 + 3)
        self.assertIsNot(self.tasks_of(result.workflow_id, "review")[-1].status, TaskStatus.PASSED)

    def test_repair_cycles_do_not_exceed_the_configured_budget(self):
        self.config = AppConfig(
            self.config.agents,
            self.config.role_preferences,
            (("test",),),
            max_attempts=2,
            concurrency=1,
            max_repair_cycles=2,
            max_review_rounds=2,
        )
        self.review_fails_while = lambda: True
        result = asyncio.run(self.engine().run_high_level("Add dark mode", Path.cwd()))
        self.assertFalse(result.ready)
        self.assertEqual(len(self.tasks_of(result.workflow_id, "debugging")), 2)
        self.assertEqual(len(self.state.list_tasks(result.workflow_id)), 4 + 2 * 3)

    def test_blocked_review_creates_no_repair_task(self):
        # A BLOCKED review never ran, so nothing about the change was rejected
        # and a debugging task would be invented rather than warranted. This is
        # the review-side twin of the UNVERIFIED rule `run_high_level` already
        # applies to verification: an absent signal is not a failure.
        #
        # The state is assembled directly because a blocked review is not
        # reachable through a clean run -- `ready_tasks` only blocks a review
        # whose dependency failed, and `run_high_level` would have taken the
        # verification-repair branch first.
        engine = self.engine()
        workflow_id, tasks = engine.create_standard_workflow("Add dark mode")
        implementation, verification, review = tasks[1], tasks[2], tasks[3]
        for task in (implementation, verification):
            task.status = TaskStatus.PASSED
            task.result = f"{task.role} result"
            self.state.update_task(task)
        review.status = TaskStatus.BLOCKED
        review.result = "Blocked by an unsuccessful dependency."
        self.state.update_task(review)

        result = asyncio.run(
            engine._repair_failed_review(
                workflow_id, "Add dark mode", Path.cwd(), None, implementation.id, review
            )
        )
        self.assertFalse(result.ready)
        self.assertEqual(
            self.tasks_of(workflow_id, "debugging"),
            [],
            "a review that never ran must not trigger a repair",
        )

    def test_repair_that_breaks_verification_is_not_ready(self):
        # The repair cycle is opened for a review defect. If the repair breaks
        # verification, that is a different failure and must not be reported as
        # a successful repair.
        calls = {"verification": 0}
        original = self.verifier.run

        async def _verifier(*args, **kwargs):
            calls["verification"] += 1
            if calls["verification"] > 1:
                return [MagicMock(succeeded=False, output="regressed")]
            return await original(*args, **kwargs)

        self.review_fails_while = lambda: self.review_calls <= 2
        self.verifier.run = MagicMock(side_effect=_verifier)
        result = asyncio.run(self.engine().run_high_level("Add dark mode", Path.cwd()))
        self.assertFalse(result.ready)


class MixedFailureLoopSeamTests(_Harness):
    """The verify-repair and review-repair seams hand off to each other.

    Budget contract for one `run_high_level` invocation:
    `max_repair_cycles` bounds verification-origin debugging tasks and
    `max_review_rounds` bounds review-origin ones (distinct knobs), but
    the total across both seams never exceeds their sum. Pure paths keep
    their old counts: a pure verification failure spends only
    `max_repair_cycles` debugging tasks and a pure review rejection only
    `max_review_rounds`.
    """

    def _use_budgets(self, max_repair_cycles, max_review_rounds):
        self.config = AppConfig(
            self.config.agents,
            self.config.role_preferences,
            (("test",),),
            max_attempts=2,
            concurrency=1,
            max_repair_cycles=max_repair_cycles,
            max_review_rounds=max_review_rounds,
        )

    def _script_verifier(self, outcomes):
        """One outcome per verification call; the last one repeats."""
        calls = {"verification": 0}

        async def _verifier(*args, **kwargs):
            index = min(calls["verification"], len(outcomes) - 1)
            calls["verification"] += 1
            ok, output = outcomes[index]
            return [MagicMock(succeeded=ok, output=output)]

        self.verifier.run = MagicMock(side_effect=_verifier)
        return calls

    def test_verify_repair_then_review_reject_enters_review_repair(self):
        # Seam A: verification fails, the repair fixes it, re-verification
        # passes, but the final review rejects. That rejection must enter
        # the review-repair path with the remaining review budget instead
        # of ending the run after a single debugging task.
        self._use_budgets(max_repair_cycles=1, max_review_rounds=2)
        self._script_verifier(
            [
                (False, "initial verification failed"),
                (True, "repaired verification passed"),
                (True, "review-repair verification passed"),
            ]
        )
        # Both attempts of the final review after the verification repair
        # reject; the re-review after the review repair approves.
        self.review_fails_while = lambda: self.review_calls <= 2
        result = asyncio.run(self.engine().run_high_level("Add dark mode", Path.cwd()))
        self.assertTrue(result.ready, result.summary)
        debugging = self.tasks_of(result.workflow_id, "debugging")
        self.assertEqual(len(debugging), 2, "one verify repair + one review repair")
        second = debugging[1]
        self.assertIn("REVIEW_FINDING: missing error handling", second.description)
        self.assertIn(
            "REVIEW_FINDING: missing error handling",
            self.prompts[second.id],
            "the review-repair debugging task must receive the review-failure context",
        )

    def test_review_repair_verification_failure_uses_remaining_rounds(self):
        # Seam B: the review repair breaks verification. The remaining
        # review round must be spent carrying the verification-failure
        # context, not abandoned with an immediate not-ready.
        self._use_budgets(max_repair_cycles=1, max_review_rounds=2)
        self._script_verifier(
            [
                (True, "verification transcript"),
                (False, "verification regressed marker"),
                (True, "repaired verification passed"),
            ]
        )
        # The initial review's attempts reject; the final re-review approves.
        self.review_fails_while = lambda: self.review_calls <= 2
        result = asyncio.run(self.engine().run_high_level("Add dark mode", Path.cwd()))
        self.assertTrue(result.ready, result.summary)
        debugging = self.tasks_of(result.workflow_id, "debugging")
        self.assertEqual(len(debugging), 2, "the broken repair must spend a second round")
        second = debugging[1]
        self.assertIn("verification regressed marker", second.description)
        self.assertIn(
            "verification regressed marker",
            self.prompt_for(result.workflow_id, "debugging", occurrence=1),
            "round two must receive the verification-failure context",
        )

    def test_mixed_failures_never_exceed_total_budget(self):
        # Persistent mixed failures with non-default 2 + 2 budgets: the
        # verification seam spends both of its cycles (the second repair
        # finally verifies, then its final review rejects), the review
        # seam spends both of its rounds (the first breaks verification,
        # the second is rejected again), and the run ends not-ready having
        # created exactly max_repair_cycles + max_review_rounds debugging
        # tasks -- never more.
        self._use_budgets(max_repair_cycles=2, max_review_rounds=2)
        self._script_verifier(
            [
                (False, "initial verification failed"),
                (False, "first repair still fails verification"),
                (True, "second repair verifies"),
                (False, "review repair breaks verification"),
                (True, "second review repair verifies"),
            ]
        )
        self.review_fails_while = lambda: True
        result = asyncio.run(self.engine().run_high_level("Add dark mode", Path.cwd()))
        self.assertFalse(result.ready, result.summary)
        debugging = self.tasks_of(result.workflow_id, "debugging")
        self.assertEqual(len(debugging), 2 + 2)
        self.assertLessEqual(len(debugging), 4)


class RepairCycleRecordingTests(_Harness):
    """Failure rows carry the repair cycle they occurred in, not always 0.

    The index is the Phase 1 loop counter: the verify-repair loop index in
    ``run_high_level`` and the review round index in
    ``_repair_failed_review``. Failures outside any repair loop are cycle 0.
    """

    def _use_budgets(self, max_repair_cycles, max_review_rounds):
        self.config = AppConfig(
            self.config.agents,
            self.config.role_preferences,
            (("test",),),
            max_attempts=2,
            concurrency=1,
            max_repair_cycles=max_repair_cycles,
            max_review_rounds=max_review_rounds,
        )

    def _script_verifier(self, outcomes):
        calls = {"verification": 0}

        async def _verifier(*args, **kwargs):
            index = min(calls["verification"], len(outcomes) - 1)
            calls["verification"] += 1
            ok, output = outcomes[index]
            return [
                MagicMock(
                    succeeded=ok,
                    output=output,
                    timed_out=False,
                    exit_code=0 if ok else 1,
                    command=("test",),
                )
            ]

        self.verifier.run = MagicMock(side_effect=_verifier)
        return calls

    def _failure_cycles(self, workflow_id, role):
        task_ids = {task.id for task in self.tasks_of(workflow_id, role)}
        rows = [
            failure
            for failure in self.state.list_failures(workflow_id)
            if failure.task_id in task_ids
        ]
        rows.sort(key=lambda failure: failure.created_at)
        return [failure.repair_cycle for failure in rows]

    def test_verification_failures_carry_their_repair_cycle_index(self):
        self._use_budgets(max_repair_cycles=3, max_review_rounds=0)
        # Initial verification plus every repair re-verification fails:
        # persisted rows are cycle 0 (initial), 0 (first repair loop pass),
        # 1 (second pass), 2 (third pass).
        self._script_verifier([(False, "still red")] * 4)
        result = asyncio.run(self.engine().run_high_level("Add dark mode", Path.cwd()))
        self.assertFalse(result.ready, result.summary)
        self.assertEqual(self._failure_cycles(result.workflow_id, "verification"), [0, 0, 1, 2])

    def test_review_failures_carry_their_review_round_index(self):
        self._use_budgets(max_repair_cycles=1, max_review_rounds=2)
        self.review_fails_while = lambda: True
        result = asyncio.run(self.engine().run_high_level("Add dark mode", Path.cwd()))
        self.assertFalse(result.ready, result.summary)
        cycles = self._failure_cycles(result.workflow_id, "review")
        # The initial review and the first repair round are round 0; the
        # last round's rejection is round 1. The persisted rows must not
        # all read 0.
        self.assertIn(0, cycles)
        self.assertEqual(max(cycles), 1)
        self.assertTrue(all(cycle in (0, 1) for cycle in cycles))


class RetryPromptFailureHistoryTests(_Harness):
    """The retry prompt must carry the most recent failure, not the first.

    ``_prompt_with_history`` asks the state for one failure, and the failure
    query is oldest-first, so a task that failed several times was retried
    with stale context from its first attempt.
    """

    def test_retry_prompt_carries_the_latest_failure(self):
        workflow_id = self.state.create_workflow("retry history")
        task = self.state.add_task(
            Task("implement it", "implementation", workflow_id, attempts=2, max_attempts=3)
        )
        for index, (created_at, error) in enumerate(
            (
                ("2026-01-01T00:00:00+00:00", "first attempt broke the build"),
                ("2026-01-02T00:00:00+00:00", "second attempt still failing"),
            )
        ):
            self.state.create_failure(
                Failure(
                    id=f"failure-{index}",
                    workflow_id=workflow_id,
                    task_id=task.id,
                    agent_run_id=None,
                    source=FailureSource.AGENT,
                    category=FailureCategory.AGENT_ERROR,
                    severity=FailureSeverity.HIGH,
                    retryable=True,
                    repairable=True,
                    primary_error=error,
                    recommended_action=RepairAction.RETRY_SAME_AGENT,
                    created_at=created_at,
                    updated_at=created_at,
                )
            )
        with tempfile.TemporaryDirectory() as directory:
            prompt = self.engine()._prompt_with_history(task, Path(directory))
        self.assertIn(
            "second attempt still failing",
            prompt,
            "the retry prompt must describe the most recent failure",
        )


if __name__ == "__main__":
    unittest.main()
