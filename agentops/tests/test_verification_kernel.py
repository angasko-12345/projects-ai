import asyncio
import io
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

try:  # `discover -s tests` puts tests/ on sys.path; direct runs do not.
    from tests.qt_display import destroy, make_context, requires_qt, wait_until
except ModuleNotFoundError:
    from qt_display import destroy, make_context, requires_qt, wait_until

from agentops.cli import main as cli_main
from agentops.config import AppConfig, AgentConfig, load_config
from agentops.execution_model import assert_report_consistent
from agentops.gui_controller import AgentOpsController
from agentops.logging import LogManager
from agentops.persistence import DegradationRecorder, PersistencePolicy
from agentops.registry import DetectedAgent
from agentops.runner import RunResult
from agentops.state import StateStore
from agentops.tasks import Task, TaskStatus
from agentops.verification_kernel import VerificationKernel, _summarize_counts
from agentops.verification_model import (
    VerificationCheck,
    VerificationCheckClass,
    VerificationCheckSpec,
    VerificationCheckStatus,
    VerificationExecutionPolicy,
    VerificationProfile,
    VerificationProfileMode,
    VerificationReportStatus,
    VerificationRunStatus,
    parse_check_outcome,
)
from agentops.workflow import WorkflowEngine


_FLEET_CONFIG = Path(__file__).resolve().parents[1] / "examples" / "hacir-fleet.yaml"


class FakeProcess:
    def __init__(self, stdout: bytes, stderr: bytes, returncode: int | None):
        self._stdout = stdout
        self._stderr = stderr
        self.returncode = returncode
        self.pid = None
        self.killed = False

    async def communicate(self):
        return self._stdout, self._stderr

    def kill(self):
        self.killed = True


class HangingProcess:
    def __init__(self):
        self.returncode = None
        self.pid = None
        self.killed = False
        self.started = threading.Event()
        self._wake: asyncio.Event | None = None

    async def communicate(self):
        self.started.set()
        self._wake = asyncio.Event()
        if self.killed:
            self._wake.set()
        await self._wake.wait()
        return b"partial", b""

    def kill(self):
        self.killed = True
        if self._wake is not None:
            self._wake.set()


def _profile(**overrides):
    values = {
        "name": "standard",
        "mode": VerificationProfileMode.FAIL_FAST,
        "concurrency": 1,
        "default_timeout_seconds": 30,
        "checks": (),
    }
    values.update(overrides)
    return VerificationProfile(**values)


def _harness(directory, profile, **kernel_overrides):
    state = StateStore(":memory:")
    logs = LogManager(Path(directory) / "logs")
    kernel = VerificationKernel(
        profiles={profile.name: profile},
        default_profile=profile.name,
        logs=logs,
        state=state,
        systemd_run_enabled=False,
        **kernel_overrides,
    )
    return state, kernel


class ProfileConfigTests(unittest.TestCase):
    def test_valid_profiles_load(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
            json.dump(
                {
                    "agents": {},
                    "verification": {
                        "default_profile": "standard",
                        "profiles": {
                            "standard": {
                                "mode": "continue_on_failure",
                                "concurrency": 2,
                                "default_timeout_seconds": 60,
                                "checks": [
                                    {
                                        "name": "unit",
                                        "class": "tests",
                                        "command": ["python", "-m", "unittest"],
                                    },
                                    {
                                        "name": "style",
                                        "class": "formatting",
                                        "command": ["check-format"],
                                        "required": False,
                                        "policy": "parallel",
                                        "timeout_seconds": 10,
                                    },
                                ],
                            }
                        },
                    },
                },
                handle,
            )
            path = handle.name
        try:
            config = load_config(path)
            profile = config.verification_profiles["standard"]
            self.assertEqual(profile.mode, VerificationProfileMode.CONTINUE_ON_FAILURE)
            self.assertEqual(profile.concurrency, 2)
            self.assertEqual(profile.checks[1].check_class, VerificationCheckClass.FORMATTING)
            self.assertFalse(profile.checks[1].required)
            self.assertEqual(config.default_verification_profile, "standard")
        finally:
            os.unlink(path)

    def test_bundled_config_exposes_runnable_standard_profile(self):
        # U2: repo-neutral default. The old profile pinned
        # working_directory "agentops" and an AgentOps self-check, so it
        # could never pass on anyone else's repository.
        config = load_config()
        self.assertEqual(config.default_verification_profile, "standard")
        profile = config.verification_profiles["standard"]
        self.assertEqual(profile.default_timeout_seconds, 900)
        self.assertEqual(len(profile.checks), 1)
        (check,) = profile.checks
        self.assertEqual(check.command, ("python", "-m", "unittest", "discover", "-s", "tests"))
        self.assertIsNone(check.working_directory)
        self.assertTrue(check.required)
        self.assertEqual(check.timeout_seconds, 900)

    def test_bundled_profile_runs_checks_in_operation_worktree_without_shell(self):
        config = load_config()
        calls = []

        async def factory(*command, **kwargs):
            calls.append((command, kwargs))
            return FakeProcess(b"ok", b"", 0)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "tests").mkdir(parents=True)
            state, kernel = _harness(
                root,
                config.verification_profiles["standard"],
                process_factory=factory,
            )
            try:
                report = asyncio.run(kernel.run_verification(None, None, root))
            finally:
                state.close()

        self.assertEqual(report.overall_status, VerificationReportStatus.PASSED)
        self.assertEqual(
            [command for command, _ in calls],
            [
                ("python", "-m", "unittest", "discover", "-s", "tests"),
            ],
        )
        self.assertTrue(all("shell" not in kwargs for _, kwargs in calls))
        self.assertTrue(all(kwargs["cwd"] == str(root.resolve()) for _, kwargs in calls))
        self.assertEqual(
            config.verification_commands, (("python", "-m", "unittest", "discover", "-s", "tests"),)
        )

    def test_invalid_profiles_rejected(self):
        cases = [
            {
                "profiles": {
                    "dup": {
                        "checks": [
                            {"name": "a", "class": "tests", "command": ["x"]},
                            {"name": "a", "class": "tests", "command": ["x"]},
                        ]
                    }
                }
            },
            {"profiles": {"bad": {"checks": [{"name": "a", "class": "nope", "command": ["x"]}]}}},
            {
                "profiles": {
                    "one": {"checks": [{"name": "a", "class": "tests", "command": ["x"]}]},
                    "two": {"checks": [{"name": "b", "class": "tests", "command": ["x"]}]},
                }
            },
            {"profiles": {"bad": {"checks": []}}},
        ]
        for data in cases:
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
                json.dump({"agents": {}, "verification": data}, handle)
                path = handle.name
            try:
                with self.assertRaises(ValueError):
                    load_config(path)
            finally:
                os.unlink(path)


class ParseOutcomeTests(unittest.TestCase):
    def test_deterministic_mapping(self):
        self.assertEqual(
            parse_check_outcome(0, False, False, b"ok", b""), (VerificationCheckStatus.PASSED, None)
        )
        self.assertEqual(
            parse_check_outcome(2, False, False, b"boom", b""),
            (VerificationCheckStatus.FAILED, "nonzero_exit"),
        )
        self.assertEqual(
            parse_check_outcome(None, True, False, b"partial", b""),
            (VerificationCheckStatus.TIMED_OUT, "timeout"),
        )
        self.assertEqual(
            parse_check_outcome(None, False, True, b"", b""),
            (VerificationCheckStatus.CANCELLED, "cancelled"),
        )
        self.assertEqual(
            parse_check_outcome(0, False, False, b"\xff\xfe invalid", b""),
            (VerificationCheckStatus.FAILED, "malformed_output"),
        )
        first = parse_check_outcome(3, False, False, b"same", b"same")
        second = parse_check_outcome(3, False, False, b"same", b"same")
        self.assertEqual(first, second)


class KernelExecutionTests(unittest.TestCase):
    def test_fail_fast_skips_remaining_checks(self):
        calls = []

        async def factory(*command, **kwargs):
            calls.append(command)
            if len(calls) == 1:
                return FakeProcess(b"ok", b"", 0)
            return FakeProcess(b"boom", b"", 1)

        profile = _profile(
            checks=(
                VerificationCheckSpec("first", VerificationCheckClass.TESTS, ("t1",)),
                VerificationCheckSpec("second", VerificationCheckClass.LINT, ("t2",)),
                VerificationCheckSpec("third", VerificationCheckClass.BUILD, ("t3",)),
            )
        )
        with tempfile.TemporaryDirectory() as directory:
            state, kernel = _harness(directory, profile, process_factory=factory)
            try:
                report = asyncio.run(kernel.run_verification(None, None, directory))
                self.assertEqual(report.overall_status, VerificationReportStatus.FAILED)
                # 2, not 1: "second" FAILED and "third" is a required check left
                # SKIPPED by fail-fast. Both are unresolved required checks, and
                # required_failures counts every unresolved required check. The
                # report was already FAILED before this changed, so no outcome
                # differs -- only the count is now honest about the third check.
                self.assertEqual(report.required_failures, 2)
                self.assertEqual(len(calls), 2)
                statuses = {check.name: check.status for check in report.checks}
                self.assertEqual(statuses["third"], VerificationCheckStatus.SKIPPED)
            finally:
                state.close()

    def test_continue_on_failure_allows_optional_failure(self):
        async def factory(*command, **kwargs):
            if command == ("optional",):
                return FakeProcess(b"bad", b"", 1)
            return FakeProcess(b"good", b"", 0)

        profile = _profile(
            mode=VerificationProfileMode.CONTINUE_ON_FAILURE,
            checks=(
                VerificationCheckSpec(
                    "optional", VerificationCheckClass.FORMATTING, ("optional",), required=False
                ),
                VerificationCheckSpec("required", VerificationCheckClass.TESTS, ("required",)),
            ),
        )
        with tempfile.TemporaryDirectory() as directory:
            state, kernel = _harness(directory, profile, process_factory=factory)
            try:
                report = asyncio.run(kernel.run_verification(None, None, directory))
                self.assertEqual(report.overall_status, VerificationReportStatus.PASSED)
                self.assertEqual(report.failed_checks, 1)
                self.assertEqual(report.required_failures, 0)
            finally:
                state.close()

    def test_parallel_independent_checks_overlap(self):
        started = []
        both_started: asyncio.Event | None = None

        async def factory(*command, **kwargs):
            nonlocal both_started
            if both_started is None:
                both_started = asyncio.Event()
            started.append(command)
            if len(started) >= 2:
                both_started.set()
            try:
                await asyncio.wait_for(both_started.wait(), timeout=5)
            except TimeoutError:
                pass
            return FakeProcess(b"ok", b"", 0)

        profile = _profile(
            mode=VerificationProfileMode.CONTINUE_ON_FAILURE,
            concurrency=2,
            checks=(
                VerificationCheckSpec(
                    "one",
                    VerificationCheckClass.TESTS,
                    ("one",),
                    policy=VerificationExecutionPolicy.PARALLEL,
                ),
                VerificationCheckSpec(
                    "two",
                    VerificationCheckClass.LINT,
                    ("two",),
                    policy=VerificationExecutionPolicy.PARALLEL,
                ),
            ),
        )
        with tempfile.TemporaryDirectory() as directory:
            state, kernel = _harness(directory, profile, process_factory=factory)
            try:
                report = asyncio.run(kernel.run_verification(None, None, directory))
                self.assertEqual(report.overall_status, VerificationReportStatus.PASSED)
                self.assertEqual(len(started), 2)
            finally:
                state.close()

    def test_per_check_timeout(self):
        profile = _profile(
            checks=(
                VerificationCheckSpec(
                    "slow", VerificationCheckClass.TESTS, ("slow",), timeout_seconds=1
                ),
            )
        )

        async def factory(*args, **kwargs):
            return HangingProcess()

        with tempfile.TemporaryDirectory() as directory:
            state, kernel = _harness(directory, profile, process_factory=factory)
            try:
                report = asyncio.run(kernel.run_verification(None, None, directory))
                self.assertEqual(report.checks[0].status, VerificationCheckStatus.TIMED_OUT)
                self.assertEqual(report.overall_status, VerificationReportStatus.TIMED_OUT)
            finally:
                state.close()

    def test_cancel_before_start_skips_checks(self):
        calls = []

        async def factory(*command, **kwargs):
            calls.append(command)
            return FakeProcess(b"ok", b"", 0)

        profile = _profile(
            checks=(VerificationCheckSpec("one", VerificationCheckClass.TESTS, ("one",)),)
        )
        with tempfile.TemporaryDirectory() as directory:
            state, kernel = _harness(directory, profile, process_factory=factory)
            try:
                cancel_event = threading.Event()
                cancel_event.set()
                report = asyncio.run(
                    kernel.run_verification(None, None, directory, cancel_event=cancel_event)
                )
                self.assertEqual(report.overall_status, VerificationReportStatus.CANCELLED)
                self.assertEqual(calls, [])
            finally:
                state.close()

    def test_cancel_mid_run(self):
        profile = _profile(
            checks=(
                VerificationCheckSpec(
                    "slow", VerificationCheckClass.TESTS, ("slow",), timeout_seconds=30
                ),
            )
        )

        async def factory(*args, **kwargs):
            return HangingProcess()

        with tempfile.TemporaryDirectory() as directory:
            state, kernel = _harness(directory, profile, process_factory=factory)
            try:
                cancel_event = threading.Event()
                timer = threading.Timer(0.05, cancel_event.set)
                timer.start()
                try:
                    report = asyncio.run(
                        kernel.run_verification(None, None, directory, cancel_event=cancel_event)
                    )
                finally:
                    timer.cancel()
                    timer.join(timeout=5)
                self.assertEqual(report.overall_status, VerificationReportStatus.CANCELLED)
            finally:
                state.close()

    def test_malformed_output_fails(self):
        async def factory(*command, **kwargs):
            return FakeProcess(b"\xff\xfe", b"", 0)

        profile = _profile(
            checks=(VerificationCheckSpec("odd", VerificationCheckClass.TESTS, ("odd",)),)
        )
        with tempfile.TemporaryDirectory() as directory:
            state, kernel = _harness(directory, profile, process_factory=factory)
            try:
                report = asyncio.run(kernel.run_verification(None, None, directory))
                self.assertEqual(report.checks[0].failure_reason, "malformed_output")
                self.assertEqual(report.overall_status, VerificationReportStatus.FAILED)
            finally:
                state.close()

    def test_process_failure_classified(self):
        async def factory(*command, **kwargs):
            raise OSError("cannot start")

        profile = _profile(
            checks=(VerificationCheckSpec("broken", VerificationCheckClass.BUILD, ("broken",)),)
        )
        with tempfile.TemporaryDirectory() as directory:
            state, kernel = _harness(directory, profile, process_factory=factory)
            try:
                report = asyncio.run(kernel.run_verification(None, None, directory))
                self.assertIn("process_error", report.checks[0].failure_reason or "")
                self.assertEqual(report.overall_status, VerificationReportStatus.FAILED)
            finally:
                state.close()

    def test_working_directory_cannot_escape(self):
        calls = []

        async def factory(*command, **kwargs):
            calls.append(command)
            return FakeProcess(b"ok", b"", 0)

        profile = _profile(
            checks=(
                VerificationCheckSpec(
                    "escaped", VerificationCheckClass.CUSTOM, ("x",), working_directory=".."
                ),
            )
        )
        with tempfile.TemporaryDirectory() as directory:
            state, kernel = _harness(directory, profile, process_factory=factory)
            try:
                report = asyncio.run(kernel.run_verification(None, None, directory))
                self.assertEqual(calls, [])
                self.assertIn("invalid_working_directory", report.checks[0].failure_reason or "")
            finally:
                state.close()

    def test_fail_fast_parallel_pass_does_not_cancel_siblings(self):
        async def factory(*command, **kwargs):
            if command == ("slow",):
                await asyncio.sleep(0.2)
            return FakeProcess(b"ok", b"", 0)

        profile = _profile(
            concurrency=2,
            checks=(
                VerificationCheckSpec(
                    "fast",
                    VerificationCheckClass.TESTS,
                    ("fast",),
                    policy=VerificationExecutionPolicy.PARALLEL,
                ),
                VerificationCheckSpec(
                    "slow",
                    VerificationCheckClass.LINT,
                    ("slow",),
                    policy=VerificationExecutionPolicy.PARALLEL,
                ),
            ),
        )
        with tempfile.TemporaryDirectory() as directory:
            state, kernel = _harness(directory, profile, process_factory=factory)
            try:
                report = asyncio.run(kernel.run_verification(None, None, directory))
                self.assertEqual(report.overall_status, VerificationReportStatus.PASSED)
                self.assertTrue(
                    all(check.status is VerificationCheckStatus.PASSED for check in report.checks)
                )
            finally:
                state.close()

    def test_external_cancellation_finalizes_run(self):
        profile = _profile(
            checks=(VerificationCheckSpec("slow", VerificationCheckClass.TESTS, ("slow",)),)
        )

        processes: list[HangingProcess] = []
        spawned = threading.Event()

        async def factory(*args, **kwargs):
            process = HangingProcess()
            processes.append(process)
            spawned.set()
            return process

        with tempfile.TemporaryDirectory() as directory:
            state, kernel = _harness(directory, profile, process_factory=factory)
            try:

                async def go():
                    task = asyncio.create_task(kernel.run_verification(None, None, directory))
                    self.assertTrue(await asyncio.to_thread(spawned.wait, 5))
                    self.assertTrue(await asyncio.to_thread(processes[0].started.wait, 5))
                    task.cancel()
                    await task

                with self.assertRaises(asyncio.CancelledError):
                    asyncio.run(go())
                runs = state.list_verification_runs()
                self.assertEqual(len(runs), 1)
                self.assertEqual(runs[0].status, VerificationRunStatus.CANCELLED)
                self.assertEqual(runs[0].overall_status, VerificationReportStatus.CANCELLED)
            finally:
                state.close()

    def test_duplicate_check_names_rejected(self):
        profile = VerificationProfile(
            name="dup",
            checks=(
                VerificationCheckSpec("same", VerificationCheckClass.TESTS, ("a",)),
                VerificationCheckSpec("same", VerificationCheckClass.LINT, ("b",)),
            ),
        )
        with tempfile.TemporaryDirectory() as directory:
            state, kernel = _harness(directory, profile)
            try:
                with self.assertRaises(ValueError):
                    asyncio.run(kernel.run_verification(None, None, directory))
            finally:
                state.close()

    def test_duplicate_names_fail_before_persisting_a_run(self):
        async def factory(*command, **kwargs):
            return FakeProcess(b"ok", b"", 0)

        profile = VerificationProfile(
            name="dup",
            checks=(
                VerificationCheckSpec("same", VerificationCheckClass.TESTS, ("a",)),
                VerificationCheckSpec("same", VerificationCheckClass.LINT, ("b",)),
            ),
        )
        with tempfile.TemporaryDirectory() as directory:
            state, kernel = _harness(directory, profile, process_factory=factory)
            try:
                with self.assertRaises(ValueError):
                    asyncio.run(kernel.run_verification(None, None, directory))
                self.assertEqual(state.list_verification_runs(), [])
            finally:
                state.close()

    def test_fail_fast_failure_beats_cancelled_siblings(self):
        async def factory(*command, **kwargs):
            if command == ("slow",):
                await asyncio.sleep(0.2)
                return FakeProcess(b"ok", b"", 0)
            return FakeProcess(b"boom", b"", 1)

        profile = _profile(
            checks=(
                VerificationCheckSpec(
                    "fast",
                    VerificationCheckClass.TESTS,
                    ("fast",),
                    policy=VerificationExecutionPolicy.PARALLEL,
                ),
                VerificationCheckSpec(
                    "slow",
                    VerificationCheckClass.LINT,
                    ("slow",),
                    policy=VerificationExecutionPolicy.PARALLEL,
                ),
            ),
        )
        with tempfile.TemporaryDirectory() as directory:
            state, kernel = _harness(directory, profile, process_factory=factory)
            try:
                report = asyncio.run(kernel.run_verification(None, None, directory))
                self.assertEqual(report.overall_status, VerificationReportStatus.FAILED)
                statuses = {check.name: check.status for check in report.checks}
                self.assertEqual(statuses["fast"], VerificationCheckStatus.FAILED)
            finally:
                state.close()

    def test_legacy_commands_become_default_profile(self):
        async def factory(*command, **kwargs):
            return FakeProcess(b"legacy ok", b"", 0)

        with tempfile.TemporaryDirectory() as directory:
            state = StateStore(":memory:")
            logs = LogManager(Path(directory) / "logs")
            try:
                kernel = VerificationKernel(
                    legacy_commands=(("legacy-one",), ("legacy-two",)),
                    logs=logs,
                    state=state,
                    process_factory=factory,
                )
                report = asyncio.run(kernel.run_verification(None, None, directory))
                self.assertEqual(report.profile_name, "legacy")
                self.assertEqual(report.overall_status, VerificationReportStatus.PASSED)
            finally:
                state.close()

    def test_default_spawn_hides_consoles(self):
        import subprocess as stdlib_subprocess
        import sys as _sys
        from unittest.mock import AsyncMock as _AsyncMock
        from unittest.mock import patch as _patch
        from agentops.verification_kernel import _default_spawn

        with _patch(
            "agentops.verification_kernel.asyncio.create_subprocess_exec", new_callable=_AsyncMock
        ) as spawn:
            spawn.return_value = object()
            asyncio.run(_default_spawn("prog", stdout=None))
        kwargs = spawn.call_args.kwargs
        if _sys.platform == "win32":
            self.assertTrue(kwargs.get("creationflags", 0) & stdlib_subprocess.CREATE_NO_WINDOW)
        else:
            self.assertNotIn("creationflags", kwargs)

    def test_empty_profile_raises_instead_of_vacuous_pass(self):
        """A1R-[1]: zero-check profiles fail fast, never emit PASSED-for-nothing."""
        with tempfile.TemporaryDirectory() as directory:
            state = StateStore(":memory:")
            logs = LogManager(Path(directory) / "logs")
            try:
                kernel = VerificationKernel(profiles={}, legacy_commands=(), logs=logs, state=state)
                with self.assertRaises(ValueError):
                    asyncio.run(kernel.run_verification(None, None, directory))
            finally:
                state.close()


class KernelPersistenceTests(unittest.TestCase):
    def test_run_check_report_persist_and_recover(self):
        async def factory(*command, **kwargs):
            return FakeProcess(b"evidence", b"", 0)

        profile = _profile(
            checks=(VerificationCheckSpec("unit", VerificationCheckClass.TESTS, ("unit",)),)
        )
        with tempfile.TemporaryDirectory() as directory:
            state, kernel = _harness(directory, profile, process_factory=factory)
            try:
                workflow_id = state.create_workflow("verification persistence")
                report = asyncio.run(kernel.run_verification(workflow_id, "task-1", directory))
                stored = state.get_verification_run(report.run_id)
                self.assertEqual(stored.overall_status, VerificationReportStatus.PASSED)
                checks = state.list_verification_checks(report.run_id)
                self.assertEqual(len(checks), 1)
                self.assertTrue(Path(checks[0].stdout_path or "").is_file())
                persisted = state.get_verification_report_by_run(report.run_id)
                self.assertEqual(persisted.passed_checks, 1)

                stranded = state.create_verification_run(workflow_id, "task-2", profile)
                state.start_verification_run(stranded.id)
                state.close()
            except Exception:
                state.close()
                raise
            reopened = StateStore(":memory:")
            try:
                self.assertEqual(reopened.recover_verification_runs(), [])
            finally:
                reopened.close()

    def test_recover_file_database(self):
        with tempfile.TemporaryDirectory() as directory:
            database = str(Path(directory) / "state.sqlite")
            state = StateStore(database)
            try:
                workflow_id = state.create_workflow("recover verification")
                profile = _profile()
                run = state.create_verification_run(workflow_id, "task-1", profile)
                state.start_verification_run(run.id)
            finally:
                state.close()
            reopened = StateStore(database)
            try:
                recovered = reopened.recover_verification_runs()
                self.assertEqual(len(recovered), 1)
                self.assertEqual(recovered[0].status, VerificationRunStatus.FAILED)
                self.assertEqual(recovered[0].overall_status, VerificationReportStatus.FAILED)
            finally:
                reopened.close()

    def test_recovery_counts_only_required_interruptions(self):
        with tempfile.TemporaryDirectory() as directory:
            database = str(Path(directory) / "state.sqlite")
            state = StateStore(database)
            try:
                workflow_id = state.create_workflow("recovery counts")
                profile = _profile()
                run = state.create_verification_run(workflow_id, "task-1", profile)
                state.start_verification_run(run.id)
                required = state.create_verification_check(
                    run.id,
                    workflow_id,
                    "task-1",
                    profile.name,
                    "req",
                    VerificationCheckClass.TESTS.value,
                    ("req",),
                    directory,
                    30,
                    True,
                    VerificationExecutionPolicy.SEQUENTIAL.value,
                )
                optional = state.create_verification_check(
                    run.id,
                    workflow_id,
                    "task-1",
                    profile.name,
                    "opt",
                    VerificationCheckClass.LINT.value,
                    ("opt",),
                    directory,
                    30,
                    False,
                    VerificationExecutionPolicy.SEQUENTIAL.value,
                )
                state.start_verification_check(required.id)
                state.start_verification_check(optional.id)
            finally:
                state.close()
            reopened = StateStore(database)
            try:
                recovered = reopened.recover_verification_runs()
                self.assertEqual(len(recovered), 1)
                finished = reopened.get_verification_run(run.id)
                self.assertEqual(finished.failed_checks, 2)
                self.assertEqual(finished.required_failures, 1)
                reasons = {
                    check.name: check.failure_reason
                    for check in reopened.list_verification_checks(run.id)
                }
                self.assertEqual(reasons, {"req": "interrupted", "opt": "interrupted"})
            finally:
                reopened.close()

    def test_mode_rehydrated_as_enum(self):
        from agentops.verification_model import VerificationProfileMode

        state = StateStore(":memory:")
        try:
            run = state.create_verification_run(None, None, _profile())
            stored = state.get_verification_run(run.id)
            self.assertIsInstance(stored.mode, VerificationProfileMode)
        finally:
            state.close()

    def test_unknown_source_agent_run_rejected(self):
        state = StateStore(":memory:")
        try:
            with self.assertRaises(ValueError):
                state.create_verification_run(None, None, _profile(), source_agent_run_id="missing")
        finally:
            state.close()

    def test_legacy_task_table_migrates(self):
        with tempfile.TemporaryDirectory() as directory:
            database = str(Path(directory) / "legacy.sqlite")
            connection = sqlite3.connect(database)
            try:
                connection.executescript(
                    """
                    CREATE TABLE tasks (
                        id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL,
                        description TEXT NOT NULL, role TEXT NOT NULL, assigned_agent TEXT,
                        dependencies TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL,
                        max_attempts INTEGER NOT NULL, result TEXT, created_at TEXT NOT NULL,
                        started_at TEXT, finished_at TEXT, updated_at TEXT NOT NULL
                    );
                    CREATE TABLE workflows (
                        id TEXT PRIMARY KEY, description TEXT NOT NULL, status TEXT NOT NULL,
                        created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                    );
                    CREATE TABLE events (
                        id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL, task_id TEXT,
                        kind TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL
                    );
                    """
                )
                connection.commit()
            finally:
                connection.close()
            state = StateStore(database)
            try:
                workflow_id = state.create_workflow("legacy verification")
                task = state.add_task(Task("check", "verification", workflow_id, max_attempts=1))
                self.assertFalse(task.verified)
                self.assertIsNone(task.verification_run_id)
                self.assertEqual(state.list_verification_runs(workflow_id), [])
            finally:
                state.close()

    def test_concurrent_workflows_persist(self):
        profile = _profile(
            checks=(VerificationCheckSpec("unit", VerificationCheckClass.TESTS, ("unit",)),)
        )
        state = StateStore(":memory:")
        try:
            run_ids: list[str] = []
            errors: list[BaseException] = []

            def make_run(index: int):
                try:
                    workflow_id = state.create_workflow(f"workflow-{index}")
                    run = state.create_verification_run(workflow_id, f"task-{index}", profile)
                    state.start_verification_run(run.id)
                    state.finish_verification_run(
                        run.id,
                        VerificationRunStatus.COMPLETED,
                        VerificationReportStatus.PASSED,
                        1,
                        1,
                        0,
                        0,
                        0,
                        0.01,
                    )
                    run_ids.append(run.id)
                except BaseException as error:
                    errors.append(error)

            threads = [threading.Thread(target=make_run, args=(index,)) for index in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(errors, [])
            self.assertEqual(len(run_ids), 4)
        finally:
            state.close()


class WorkflowIntegrationTests(unittest.TestCase):
    def test_agent_success_does_not_verify_task(self):
        config = AppConfig(
            {
                "worker": AgentConfig(
                    "worker",
                    "fake",
                    ("{prompt}",),
                    ("architecture", "implementation", "review", "debugging"),
                )
            },
            {
                role: ("worker",)
                for role in ("architecture", "implementation", "review", "debugging")
            },
            (),
            max_attempts=1,
            concurrency=1,
            max_repair_cycles=1,
        )
        state = StateStore(":memory:")
        registry = MagicMock()
        registry.select.return_value = DetectedAgent(
            config.agents["worker"], True, "/resolved/fake"
        )
        runner = MagicMock()

        async def _run_agent(
            agent,
            prompt,
            directory,
            task_id,
            cancel_event=None,
            run_context=None,
            run_observer=None,
            metadata_collector=None,
        ):
            role = state.get_task(task_id).role
            stdout = (
                '{"schema_version":1,"verdict":"approve","blocking":[],'
                '"non_blocking":[],"confidence":0.99}'
                if role == "review"
                else "agent claims: verified: true"
            )
            return RunResult(
                agent.config.name, ("fake",), 0, stdout, "", 0.01, False, Path(f"{task_id}.log")
            )

        runner.run_agent = _run_agent
        calls = []

        async def factory(*command, **kwargs):
            calls.append(command)
            if len(calls) == 1:
                return FakeProcess(b"", b"failing test", 1)
            return FakeProcess(b"all green", b"", 0)

        with tempfile.TemporaryDirectory() as directory:
            logs = LogManager(Path(directory) / "logs")
            profile = _profile(
                checks=(VerificationCheckSpec("unit", VerificationCheckClass.TESTS, ("unit",)),)
            )
            kernel = VerificationKernel(
                profiles={profile.name: profile},
                default_profile=profile.name,
                logs=logs,
                state=state,
                process_factory=factory,
            )
            engine = WorkflowEngine(
                config, state, registry, runner, MagicMock(), verification_kernel=kernel
            )
            try:
                result = asyncio.run(engine.run_high_level("verify me", Path(directory)))
                self.assertTrue(result.ready)
                tasks = {task.role: task for task in state.list_tasks(result.workflow_id)}
                self.assertEqual(tasks["implementation"].status, TaskStatus.PASSED)
                self.assertFalse(tasks["implementation"].verified)
                verifications = [
                    task
                    for task in state.list_tasks(result.workflow_id)
                    if task.role == "verification" and task.verified
                ]
                self.assertTrue(verifications)
                self.assertTrue(all(task.verification_run_id for task in verifications))
            finally:
                state.close()


class VerificationInspectionTests(unittest.TestCase):
    def test_cli_verify_lists_and_details(self):
        async def factory(*command, **kwargs):
            return FakeProcess(b"ok", b"", 0)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = StateStore(root / ".agentops" / "state.sqlite")
            try:
                workflow_id = state.create_workflow("verify inspection")
                profile = _profile(
                    checks=(VerificationCheckSpec("unit", VerificationCheckClass.TESTS, ("unit",)),)
                )
                logs = LogManager(root / ".agentops" / "logs")
                kernel = VerificationKernel(
                    profiles={profile.name: profile},
                    default_profile=profile.name,
                    logs=logs,
                    state=state,
                    process_factory=factory,
                )
                report = asyncio.run(kernel.run_verification(workflow_id, "task-1", root))
            finally:
                state.close()
            with patch("agentops.cli.Path.cwd", return_value=root):
                output = io.StringIO()
                with redirect_stdout(output):
                    code = cli_main(["verify", "--workflow", workflow_id])
                self.assertEqual(code, 0)
                self.assertIn(report.run_id, output.getvalue())
                detail = io.StringIO()
                with redirect_stdout(detail):
                    code = cli_main(["verify", "--run", report.run_id])
                self.assertEqual(code, 0)
                self.assertIn("unit", detail.getvalue())
                status_output = io.StringIO()
                with redirect_stdout(status_output):
                    code = cli_main(["status"])
                self.assertEqual(code, 0)
                self.assertIn("verification passed", status_output.getvalue())

    def test_controller_exposes_verification(self):
        async def factory(*command, **kwargs):
            return FakeProcess(b"ok", b"", 0)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = StateStore(root / ".agentops" / "state.sqlite")
            try:
                workflow_id = state.create_workflow("controller verification")
                profile = _profile(
                    checks=(VerificationCheckSpec("unit", VerificationCheckClass.TESTS, ("unit",)),)
                )
                logs = LogManager(root / ".agentops" / "logs")
                kernel = VerificationKernel(
                    profiles={profile.name: profile},
                    default_profile=profile.name,
                    logs=logs,
                    state=state,
                    process_factory=factory,
                )
                report = asyncio.run(kernel.run_verification(workflow_id, "task-1", root))
            finally:
                state.close()
            controller = AgentOpsController(
                config=AppConfig({}, {}, (), max_attempts=1, concurrency=1)
            )
            runs = controller.list_verification_runs(root, workflow_id=workflow_id)
            self.assertEqual(len(runs), 1)
            detail = controller.get_verification_run(root, report.run_id)
            assert detail is not None
            self.assertEqual(detail["report"]["overall_status"], "passed")
            self.assertEqual(len(detail["checks"]), 1)
            workflow = controller.get_workflow(root, workflow_id)
            assert workflow is not None
            self.assertEqual(len(workflow["verifications"]), 1)


@requires_qt
class VerificationGuiTests(unittest.TestCase):
    """The task detail panel must surface the task's verification runs."""

    def test_selected_task_shows_verification(self):
        from agentops.gui.detail import TaskDetailPanel

        class Controller:
            def detect_agents(self):
                return {"demo": object()}

            def latest_workflow(self, directory):
                return None

            def list_agent_runs(
                self, directory, workflow_id=None, task_id=None, status=None, limit=50, offset=0
            ):
                return []

            def list_verification_runs(
                self, directory, workflow_id=None, task_id=None, limit=50, offset=0
            ):
                return [
                    {
                        "id": "ver-1",
                        "overall_status": "passed",
                        "profile_name": "standard",
                        "passed_checks": 2,
                        "total_checks": 2,
                        "failed_checks": 0,
                    }
                ]

            def list_failures(self, directory, workflow_id=None, task_id=None, limit=50, offset=0):
                return []

        context = make_context(Controller())
        panel = TaskDetailPanel(context)
        self.addCleanup(destroy, panel)
        panel.set_task(
            {
                "id": "verify-1",
                "role": "verification",
                "status": "passed",
                "assigned_agent": "",
                "attempts": 1,
                "dependencies": (),
                "description": "check",
                "result": "ok",
            }
        )
        wait_until(lambda: len(panel._verification_table.rows()) == 1)
        rows = panel._verification_table.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["overall_status"], "passed")
        self.assertEqual(rows[0]["profile_name"], "standard")
        self.assertEqual(rows[0]["passed_checks"], 2)
        self.assertEqual(rows[0]["total_checks"], 2)


class VacuousPassAndArtifactDegradationTests(unittest.TestCase):
    def test_fail_fast_optional_first_failure_never_produces_passed_report(self):
        calls = []

        async def factory(*command, **kwargs):
            calls.append(command)
            if len(calls) == 1:
                return FakeProcess(b"bad", b"", 1)
            return FakeProcess(b"ok", b"", 0)

        profile = _profile(
            checks=(
                VerificationCheckSpec(
                    "optional_first",
                    VerificationCheckClass.FORMATTING,
                    ("optional-first",),
                    required=False,
                ),
                VerificationCheckSpec("never_runs", VerificationCheckClass.TESTS, ("never-runs",)),
            )
        )
        with tempfile.TemporaryDirectory() as directory:
            state, kernel = _harness(directory, profile, process_factory=factory)
            try:
                report = asyncio.run(kernel.run_verification(None, None, directory))
                self.assertEqual(len(calls), 1)
                # A1: a suite with zero passed checks must never be PASSED;
                # the producer must agree with the validator.
                self.assertEqual(report.overall_status, VerificationReportStatus.FAILED)
                assert_report_consistent(report)
            finally:
                state.close()

    def test_artifact_write_failure_is_classified_not_silent(self):
        recorder = DegradationRecorder()

        async def factory(*command, **kwargs):
            return FakeProcess(b"evidence", b"", 0)

        profile = _profile(
            checks=(VerificationCheckSpec("unit", VerificationCheckClass.TESTS, ("unit",)),)
        )
        with tempfile.TemporaryDirectory() as directory:
            state, kernel = _harness(
                directory, profile, process_factory=factory, degradation=recorder
            )
            try:
                with patch.object(
                    LogManager, "write_run_artifacts", side_effect=OSError("disk full")
                ):
                    report = asyncio.run(kernel.run_verification(None, None, directory))
            finally:
                state.close()
        entries = [
            entry
            for entry in recorder.degradations
            if entry.operation == "verification_check.artifacts"
        ]
        self.assertEqual(len(entries), 1)
        self.assertIs(entries[0].policy, PersistencePolicy.SAFE_TO_DEGRADE)
        # Pointer loss must not flip or fabricate the verdict: the check
        # terminal state and transcript still carry the evidence.
        self.assertEqual(report.overall_status, VerificationReportStatus.PASSED)
        self.assertIsNone(report.checks[0].stdout_path)
        self.assertIsNone(report.checks[0].stderr_path)


class RequiredSkipInvariantTests(unittest.TestCase):
    """A verification report cannot be PASSED while a required check is unresolved.

    Regression cover for the gap Luna found: `required_failures` counted only
    FAILED/TIMED_OUT/CANCELLED, so a required check skipped as inapplicable could
    not block a PASSED report. A profile with `required tests SKIPPED` plus
    `optional lint PASSED` reported PASSED on the strength of the lint check.
    """

    @staticmethod
    def _check(name, status, required):
        return VerificationCheck(
            id="1",
            run_id="r",
            workflow_id="w",
            task_id="t",
            profile_name="p",
            name=name,
            check_class=VerificationCheckClass.CUSTOM,
            command=("x",),
            working_directory=None,
            timeout_seconds=None,
            required=required,
            policy=None,
            status=status,
            exit_code=None,
            started_at=None,
            ended_at=None,
            duration_seconds=0.0,
            stdout_path=None,
            stderr_path=None,
            failure_reason=None,
            created_at=None,
            updated_at=None,
        )

    def test_required_skip_counts_as_unresolved_requirement(self):
        counts = _summarize_counts(
            [
                self._check("tests", VerificationCheckStatus.SKIPPED, True),
                self._check("lint", VerificationCheckStatus.PASSED, False),
            ]
        )
        self.assertEqual(counts["passed"], 1)
        self.assertEqual(counts["required_failures"], 1)

    def test_optional_skip_does_not_block(self):
        counts = _summarize_counts(
            [
                self._check("tests", VerificationCheckStatus.PASSED, True),
                self._check("lint", VerificationCheckStatus.SKIPPED, False),
            ]
        )
        self.assertEqual(counts["required_failures"], 0)

    def test_all_passed_still_passes(self):
        counts = _summarize_counts(
            [
                self._check("tests", VerificationCheckStatus.PASSED, True),
                self._check("lint", VerificationCheckStatus.PASSED, False),
            ]
        )
        self.assertEqual(counts["required_failures"], 0)
        self.assertGreaterEqual(counts["passed"], 1)

    def test_required_skip_with_optional_pass_reports_unverified(self):
        # Standard profile on a tree with agentops/ but no agentops/tests:
        # the required test check is skipped as inapplicable and the optional
        # CLI check passes. The kernel used to report PASSED (passed >= 1) with
        # required_failures=1 and persist it, contradicting
        # assert_report_consistent. The old bundled profile (kept verbatim as
        # examples/hacir-fleet.yaml) has exactly this required+optional shape.
        profile = load_config(_FLEET_CONFIG).verification_profiles["standard"]

        async def factory(*command, **kwargs):
            return FakeProcess(b"ok", b"", 0)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "agentops").mkdir()
            state, kernel = _harness(root, profile, process_factory=factory)
            try:
                report = asyncio.run(kernel.run_verification(None, None, root))
                rows = state.connection.execute(
                    "select status, overall_status from verification_runs"
                ).fetchall()
            finally:
                state.close()
        statuses = {check.name: check.status for check in report.checks}
        self.assertEqual(statuses["agentops-tests"], VerificationCheckStatus.SKIPPED)
        self.assertEqual(statuses["agentops-cli-help"], VerificationCheckStatus.PASSED)
        self.assertEqual(report.required_failures, 1)
        self.assertEqual(report.overall_status, VerificationReportStatus.UNVERIFIED)
        assert_report_consistent(report)
        self.assertEqual([tuple(row) for row in rows], [("completed", "unverified")])

    def test_unverified_status_exists(self):
        self.assertEqual(VerificationReportStatus.UNVERIFIED.value, "unverified")


if __name__ == "__main__":
    unittest.main()
