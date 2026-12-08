"""WorkerAdapter, ContextPacker, and single-turn execution contracts."""

import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from agentops.agent_run import AgentRunMetadata
from agentops.config import AppConfig, AgentConfig, load_config
from agentops.context_pack import ContextPacker, files_from_diff, pack_context
from agentops.registry import DetectedAgent
from agentops.runner import OperationCancelled, RunResult
from agentops.state import StateStore
from agentops.tasks import TaskStatus
from agentops.worker_adapter import (
    CliWorkerAdapter,
    EchoWorkerAdapter,
    WorkerState,
    WorkerTurn,
    echo_worker,
)
from agentops.workflow import WorkflowEngine

ROLES = ("architecture", "implementation", "review", "debugging")


def _agent_config(name="fallback", enabled=True):
    return AgentConfig(
        name, "fake", ("{prompt}",), roles=ROLES, enabled=enabled
    )


def _detected(name="fallback", available=True, enabled=True):
    return DetectedAgent(_agent_config(name, enabled), available, "fake" if available else None)


def _fake_result(stdout="", stderr="", exit_code=0, succeeded=True):
    return SimpleNamespace(
        stdout=stdout,
        stderr=stderr,
        exit_code=exit_code,
        duration_seconds=0.01,
        succeeded=succeeded,
    )


class EchoWorkerTests(unittest.TestCase):
    def test_ready_and_echoes_first_line(self):
        worker = EchoWorkerAdapter()
        self.assertEqual(worker.get_status().state, WorkerState.READY)
        result = worker.send_turn(WorkerTurn("hello there\nextra", "."))
        self.assertTrue(result.succeeded)
        self.assertIn("hello there", result.output)
        self.assertFalse(worker.cancel())  # synchronous: nothing in flight

    def test_cooldown_status_and_turn_refusal(self):
        now = [1000.0]
        worker = EchoWorkerAdapter(cooldown_until=1900.0, clock=lambda: now[0])
        status = worker.get_status()
        self.assertEqual(status.state, WorkerState.COOLDOWN)
        self.assertEqual(status.reset_at, 1900.0)
        self.assertEqual(status.label, "Cooldown")
        result = worker.send_turn(WorkerTurn("hi", "."))
        self.assertFalse(result.succeeded)
        self.assertEqual(result.status.state, WorkerState.COOLDOWN)
        now[0] = 2000.0
        self.assertEqual(worker.get_status().state, WorkerState.READY)

    def test_error_status(self):
        worker = echo_worker("mock-echo", fail=True)
        self.assertEqual(worker.get_status().state, WorkerState.ERROR)
        self.assertFalse(worker.send_turn(WorkerTurn("hi", ".")).succeeded)

    def test_write_echo_file_creates_diffable_file(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = EchoWorkerAdapter(write_echo_file=True)
            result = worker.send_turn(WorkerTurn("make the thing", directory))
            self.assertTrue(result.succeeded)
            written = Path(directory, "mock-echo.txt").read_text(encoding="utf-8")
            self.assertIn("make the thing", written)


class CliWorkerAdapterTests(unittest.TestCase):
    def _adapter(self, run_agent, **kwargs):
        runner = SimpleNamespace(run_agent=run_agent)
        return CliWorkerAdapter(_detected(), runner, clock=lambda: 1000.0, **kwargs)

    def test_unavailable_and_disabled_are_errors(self):
        runner = SimpleNamespace(run_agent=None)
        missing = CliWorkerAdapter(
            DetectedAgent(_agent_config(), False, None), runner
        )
        self.assertEqual(missing.get_status().state, WorkerState.ERROR)
        disabled = CliWorkerAdapter(_detected(enabled=False), runner)
        self.assertEqual(disabled.get_status().state, WorkerState.ERROR)
        self.assertFalse(disabled.send_turn(WorkerTurn("hi", ".")).succeeded)

    def test_successful_turn_maps_result(self):
        seen = {}

        async def run_agent(agent, prompt, directory, task_id=None, cancel_event=None):
            seen.update(prompt=prompt, task_id=task_id)
            return _fake_result(stdout="all done")

        adapter = self._adapter(run_agent)
        result = adapter.send_turn(
            WorkerTurn("do it", ".", task_id="t1", context="prior context")
        )
        self.assertTrue(result.succeeded)
        self.assertEqual(result.output, "all done")
        self.assertIn("prior context", seen["prompt"])
        self.assertEqual(seen["task_id"], "t1")

    def test_usage_limit_output_becomes_cooldown_with_reset(self):
        async def run_agent(agent, prompt, directory, task_id=None, cancel_event=None):
            return _fake_result(
                stdout="",
                stderr="rate limit exceeded; try again in 20 minutes",
                exit_code=1,
                succeeded=False,
            )

        adapter = self._adapter(run_agent)
        result = adapter.send_turn(WorkerTurn("do it", "."))
        self.assertFalse(result.succeeded)
        self.assertEqual(result.status.state, WorkerState.COOLDOWN)
        self.assertEqual(result.status.reset_at, 1000.0 + 20 * 60)

    def test_runner_exception_becomes_error_result_not_raise(self):
        async def run_agent(agent, prompt, directory, task_id=None, cancel_event=None):
            raise RuntimeError("binary exploded")

        adapter = self._adapter(run_agent)
        result = adapter.send_turn(WorkerTurn("do it", "."))
        self.assertFalse(result.succeeded)
        self.assertEqual(result.status.state, WorkerState.ERROR)
        self.assertIn("binary exploded", result.error or "")

    def test_persisted_cooldown_lookup_wins_over_ready(self):
        async def run_agent(agent, prompt, directory, task_id=None, cancel_event=None):
            raise AssertionError("must not be called while in cooldown")

        from agentops.worker_adapter import WorkerStatus

        def lookup(name):
            return WorkerStatus(name, WorkerState.COOLDOWN, "quota", reset_at=9999.0)

        adapter = self._adapter(run_agent, cooldown_lookup=lookup)
        self.assertEqual(adapter.get_status().reset_at, 9999.0)
        self.assertFalse(adapter.send_turn(WorkerTurn("hi", ".")).succeeded)

    def test_output_and_errors_are_redacted_before_return(self):
        secret = "AKIA" + "IOSFODNN7EXAMPLE"

        async def run_agent(agent, prompt, directory, task_id=None, cancel_event=None):
            return _fake_result(stdout=f"key is {secret}", succeeded=True)

        adapter = self._adapter(run_agent)
        result = adapter.send_turn(WorkerTurn("hi", "."))
        self.assertTrue(result.succeeded)
        self.assertNotIn(secret, result.output)

    def test_send_turn_inside_event_loop_returns_error_result(self):
        async def run_agent(agent, prompt, directory, task_id=None, cancel_event=None):
            return _fake_result(stdout="unreachable")

        adapter = self._adapter(run_agent)

        async def call():
            return adapter.send_turn(WorkerTurn("hi", "."))

        result = asyncio.run(call())
        self.assertFalse(result.succeeded)
        self.assertIn("event loop", result.error or "")

    def test_cancel_reaches_in_flight_turn(self):
        started = threading.Event()

        async def run_agent(agent, prompt, directory, task_id=None, cancel_event=None):
            started.set()
            for _ in range(500):
                if cancel_event is not None and cancel_event.is_set():
                    break
                await asyncio.sleep(0.01)
            return _fake_result(
                stdout="", stderr="cancelled", exit_code=-1, succeeded=False
            )

        adapter = self._adapter(run_agent)
        outcome = {}

        def run():
            outcome["result"] = adapter.send_turn(WorkerTurn("slow", "."))

        thread = threading.Thread(target=run)
        thread.start()
        self.assertTrue(started.wait(timeout=5))
        self.assertTrue(adapter.cancel())
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive())
        self.assertFalse(outcome["result"].succeeded)

    def test_cooldown_lookup_failure_is_error_not_crash(self):
        def broken(name):
            raise RuntimeError("store down")

        adapter = CliWorkerAdapter(
            _detected(), SimpleNamespace(run_agent=None), cooldown_lookup=broken
        )
        status = adapter.get_status()
        self.assertEqual(status.state, WorkerState.ERROR)
        self.assertIn("store down", status.reason or "")


class ContextPackerTests(unittest.TestCase):
    DIFF = (
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1 +1 @@\n"
        "+new line\n"
        "-old line\n"
        "diff --git a/README.md b/README.md\n"
        "+++ b/README.md\n"
        "+docs\n"
    )

    def test_files_and_stats_from_diff(self):
        self.assertEqual(files_from_diff(self.DIFF), ("src/app.py", "README.md"))
        pack = ContextPacker().pack(goal="Ship it", diff_text=self.DIFF)
        self.assertEqual(pack.touched_files, ("src/app.py", "README.md"))
        self.assertIn("+2/-1", pack.diff_summary)

    def test_render_includes_goal_files_error_and_continue(self):
        pack = pack_context(
            goal="Add dark mode",
            diff_text=self.DIFF,
            last_limit_error="usage limit reached; resets in 20 minutes",
        )
        text = pack.render()
        self.assertIn("Goal: Add dark mode", text)
        self.assertIn("- src/app.py", text)
        self.assertIn("Last limit/error: usage limit reached", text)
        self.assertIn("Do not redo completed work", text)

    def test_diff_excerpt_is_bounded_and_redacted(self):
        secret = "AKIA" + "IOSFODNN7EXAMPLE"
        diff = self.DIFF + f"+key = {secret}\n" + ("+padding line\n" * 500)
        pack = ContextPacker(max_diff_chars=200).pack(goal="x", diff_text=diff)
        self.assertNotIn(secret, pack.render())
        self.assertLessEqual(len(pack.diff_excerpt), 260)

    def test_pack_from_records_uses_newest_failure(self):
        pack = ContextPacker().pack_from_records(
            goal="Continue",
            runs=[{"files_changed": ["a.py"], "diff_stat": ""}],
            failures=[{"primary_error": "usage limit reached", "category": "USAGE_LIMIT"}],
            diff_text=self.DIFF,
        )
        self.assertEqual(pack.last_limit_error, "usage limit reached")
        self.assertEqual(pack.touched_files[0], "a.py")

    def test_pack_from_records_takes_last_failure_in_store_order(self):
        # StateStore.list_failures is oldest-first: the newest failure wins.
        pack = ContextPacker().pack_from_records(
            goal="Continue",
            failures=[
                {"primary_error": "oldest failure"},
                {"primary_error": "usage limit reached just now"},
            ],
        )
        self.assertEqual(pack.last_limit_error, "usage limit reached just now")

    def test_pack_from_records_parses_diff_stat_files(self):
        pack = ContextPacker().pack_from_records(
            goal="Continue",
            runs=[
                {
                    "files_changed": [],
                    "diff_stat": " src/app.py | 12 ++++++------\n README.md | 2 +-\n",
                }
            ],
        )
        self.assertEqual(pack.touched_files, ("src/app.py", "README.md"))

    def test_max_files_overflow_counts_outside_touched_files(self):
        pack = ContextPacker(max_files=1).pack(
            goal="x", touched_files=["a.py", "b.py", "c.py"]
        )
        self.assertEqual(pack.touched_files, ("a.py",))
        self.assertEqual(pack.omitted_files, 2)
        self.assertIn("(+2 more)", pack.render())


class ExecutionModeConfigTests(unittest.TestCase):
    def _write_config(self, directory, runtime):
        data = {
            "agents": {
                "fallback": {
                    "command": "fake",
                    "args": ["{prompt}"],
                    "roles": list(ROLES),
                }
            },
            "role_preferences": {role: ["fallback"] for role in ROLES},
            "runtime": runtime,
        }
        path = Path(directory, "agents.json")
        path.write_text(json.dumps(data), encoding="utf-8")
        return load_config(path)

    def test_aliases_normalize_and_invalid_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self._write_config(directory, {"execution_mode": "human-in-the-loop"})
            self.assertEqual(config.execution_mode, "single_turn")
            config = self._write_config(directory, {"execution_mode": "autonomous"})
            self.assertEqual(config.execution_mode, "autonomous")
            with self.assertRaises(ValueError):
                self._write_config(directory, {"execution_mode": "warp"})

    def test_missing_key_keeps_legacy_autonomous_default(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self._write_config(directory, {})
            self.assertEqual(config.execution_mode, "autonomous")

    def test_bundled_default_is_single_turn(self):
        self.assertEqual(load_config().execution_mode, "single_turn")


class SingleTurnEngineTests(unittest.TestCase):
    def setUp(self):
        self.config = AppConfig(
            {"fallback": _agent_config()},
            {role: ("fallback",) for role in ROLES},
            (("test",),),
            max_attempts=1,
            concurrency=1,
            execution_mode="single_turn",
        )
        self.state = StateStore(":memory:")
        self.registry = MagicMock()
        self.registry.select.return_value = _detected()
        self.calls = []
        self.runner = MagicMock()
        self.runner.run_agent = self._run_agent
        self.verifier = MagicMock()
        self.metadata_collector = MagicMock(
            return_value=AgentRunMetadata(files_changed=("src/app.py",))
        )

    def tearDown(self):
        self.state.close()

    async def _run_agent(self, agent, prompt, directory, task_id, cancel_event=None):
        role = self.state.get_task(task_id).role
        self.calls.append(role)
        stdout = (
            '{"schema_version":1,"verdict":"approve","blocking":[],'
            '"non_blocking":[],"confidence":0.99}'
            if role == "review"
            else "done"
        )
        return RunResult(
            agent.config.name, ("fake",), 0, stdout, "", 0.01, False, Path(f"{task_id}.log")
        )

    def _engine(self, config=None):
        return WorkflowEngine(
            config or self.config,
            self.state,
            self.registry,
            self.runner,
            self.verifier,
            metadata_collector=self.metadata_collector,
        )

    def test_run_high_level_single_turn_stops_after_one_turn(self):
        engine = self._engine()
        result = asyncio.run(engine.run_high_level("Add dark mode", Path.cwd()))
        self.assertFalse(result.ready)
        self.assertIn("waiting for review or handoff", result.summary)
        self.assertEqual(self.calls, ["architecture"])
        tasks = self.state.list_tasks(result.workflow_id)
        by_role = {task.role: task for task in tasks}
        self.assertEqual(by_role["architecture"].status, TaskStatus.PASSED)
        self.assertEqual(by_role["implementation"].status, TaskStatus.PENDING)
        self.assertEqual(by_role["verification"].status, TaskStatus.PENDING)

    def test_run_next_turn_advances_exactly_one_more_task(self):
        engine = self._engine()
        result = asyncio.run(engine.run_high_level("Add dark mode", Path.cwd()))
        passed_check = MagicMock(succeeded=True, output="tests passed")
        self.verifier.run = MagicMock(
            return_value=asyncio.sleep(0, result=[passed_check])
        )
        second = asyncio.run(
            engine.run_next_turn(result.workflow_id, Path.cwd())
        )
        self.assertFalse(second.ready)
        self.assertEqual(self.calls, ["architecture", "implementation"])
        verification = asyncio.run(
            engine.run_next_turn(result.workflow_id, Path.cwd())
        )
        self.assertIn("verification", verification.summary)
        self.assertEqual(self.calls, ["architecture", "implementation"])

    def test_single_turn_workflow_can_be_driven_to_ready(self):
        passed_check = MagicMock(succeeded=True, output="tests passed")
        self.verifier.run = MagicMock(
            return_value=asyncio.sleep(0, result=[passed_check])
        )
        engine = self._engine()
        result = asyncio.run(engine.run_high_level("Add dark mode", Path.cwd()))
        for _ in range(3):
            result = asyncio.run(engine.run_next_turn(result.workflow_id, Path.cwd()))
        self.assertTrue(result.ready)
        self.assertIn("READY", result.summary)
        self.assertEqual(
            self.calls, ["architecture", "implementation", "review"]
        )

    def test_run_next_turn_cancel_before_claim_is_terminal_failed(self):
        engine = self._engine()
        result = asyncio.run(engine.run_high_level("Add dark mode", Path.cwd()))
        cancel_event = threading.Event()
        cancel_event.set()
        with self.assertRaises(OperationCancelled):
            asyncio.run(
                engine.run_next_turn(result.workflow_id, Path.cwd(), cancel_event)
            )
        workflow = self.state.get_workflow(result.workflow_id)
        self.assertEqual(str(workflow.status), "failed")


if __name__ == "__main__":
    unittest.main()
