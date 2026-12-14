"""PR 3: model selection reaches the CLI, or is refused.

Covers the config contract (``model_args``), argv placement for every verified
agent, both prompt-transport paths, the runner's fail-closed boundary, and the
workflow's effective-model seam.  GUI surfaces live in the Qt test modules.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import threading
import unittest
import warnings
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

try:
    from tests.support import async_returning
except ImportError:
    from support import async_returning

from agentops.agent_adapter import adapter_for
from agentops.agent_run import AgentRunMetadata
from agentops.config import AgentConfig, AppConfig, load_config
from agentops.gui_controller import AgentOpsController
from agentops.logging import LogManager
from agentops.prompt_transport import (
    PromptTransportError,
    prepare_prompt_delivery,
)
from agentops.registry import DetectedAgent
from agentops.runner import AgentRunner, RunResult
from agentops.state import StateStore
from agentops.workflow import WorkflowEngine

VARIANT = "provider/model#thinking-high"
ROLES = ("architecture", "implementation", "review", "debugging")

# Verified flags (probe evidence): what each agent's args template looks like.
ARGS = {
    "opencode": ("run", "{prompt}"),
    "codex": ("exec", "--sandbox", "workspace-write", "{prompt}"),
    "pi": ("--print", "{prompt}"),
    "omp": ("-p", "{prompt}"),
    "claude": ("-p", "{prompt}"),
    "copilot": ("-p", "{prompt}"),
    "kilo": ("run", "{prompt}"),
}

EXPECTED = {
    "opencode": ("run", "--model", VARIANT, "PROMPT"),
    "codex": ("exec", "--sandbox", "workspace-write", "--model", VARIANT, "PROMPT"),
    "pi": ("--model", VARIANT, "--print", "PROMPT"),
    "omp": ("--model", VARIANT, "-p", "PROMPT"),
    "claude": ("--model", VARIANT, "-p", "PROMPT"),
    "copilot": ("--model", VARIANT, "-p", "PROMPT"),
    "kilo": ("run", "--model", VARIANT, "PROMPT"),
}


def _config(name: str, args=("{prompt}",), **overrides) -> AgentConfig:
    values = {
        "name": name,
        "command": name,
        "args": tuple(args),
        "roles": ROLES,
    }
    values.update(overrides)
    return AgentConfig(**values)


def _load_raw(agent: dict) -> AgentConfig:
    data = {"agents": {"a": {"command": "a", **agent}}, "role_preferences": {}}
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "agents.yaml"
        path.write_text(json.dumps(data), encoding="utf-8")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return load_config(path).agents["a"]


class ModelArgsConfigTests(unittest.TestCase):
    def test_parses_a_valid_template(self):
        agent = _load_raw({"model": "m", "model_args": ["--model", "{model}"]})
        self.assertEqual(agent.model_args, ("--model", "{model}"))

    def test_invalid_templates_are_load_errors(self):
        bad = [
            {"model_args": "--model {model}"},
            {"model_args": []},
            {"model_args": ["--model", 3]},
            {"model_args": ["--prompt", "{prompt}", "{model}"]},
            {"model_args": ["--file", "{prompt_file}", "{model}"]},
            {"model_args": ["--model"]},
            {"model_args": ["{model}", "--other", "{model}"]},
        ]
        for raw in bad:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                _load_raw(raw)

    def test_bundled_templates_only_for_verified_agents(self):
        agents = load_config().agents
        verified = {"opencode", "codex", "pi", "omp", "claude", "copilot", "kilo"}
        unverified = {"fcc-claude", "antigravity", "hermes-agent"}
        for name in verified:
            self.assertEqual(agents[name].model_args, ("--model", "{model}"), name)
        for name in unverified:
            self.assertIsNone(agents[name].model_args, name)

    def test_example_fleet_matches_the_bundled_templates(self):
        path = Path(__file__).resolve().parent.parent / "examples" / "hacir-fleet.yaml"
        agents = load_config(path).agents
        verified = {"opencode", "codex", "pi", "omp", "claude", "copilot", "kilo"}
        for name in verified:
            self.assertEqual(agents[name].model_args, ("--model", "{model}"), name)
        for name in {"fcc-claude", "antigravity", "hermes-agent"}:
            self.assertIsNone(agents[name].model_args, name)


class AdapterModelArgTests(unittest.TestCase):
    def test_exact_placement_for_every_verified_agent(self):
        for name, args in ARGS.items():
            with self.subTest(agent=name):
                adapter = adapter_for(
                    _config(name, args=args, model=VARIANT, model_args=("--model", "{model}")),
                    f"/bin/{name}",
                )
                self.assertEqual(adapter.build_command("PROMPT"), (f"/bin/{name}", *EXPECTED[name]))

    def test_unset_model_leaves_argv_byte_identical(self):
        for name, args in ARGS.items():
            with self.subTest(agent=name), warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                adapter = adapter_for(
                    _config(name, args=args, model_args=("--model", "{model}")), f"/bin/{name}"
                )
                self.assertEqual(
                    adapter.build_command("PROMPT"),
                    (f"/bin/{name}", *(item.replace("{prompt}", "PROMPT") for item in args)),
                )
                self.assertTrue(
                    any("no model is configured" in str(item.message) for item in caught)
                )

    def test_variant_passes_through_unmodified(self):
        adapter = adapter_for(
            _config(
                "opencode",
                args=("run", "{prompt}"),
                model=VARIANT,
                model_args=("--model", "{model}"),
            )
        )
        self.assertIn(VARIANT, adapter.build_command("PROMPT"))

    def test_malformed_template_is_refused_at_the_boundary_too(self):
        adapter = adapter_for(_config("demo", model="m", model_args=("--model",)))
        with self.assertRaises(ValueError):
            adapter.build_command("PROMPT")

    def test_model_without_template_is_refused(self):
        adapter = adapter_for(_config("demo", model="m"))
        with self.assertRaises(ValueError) as caught:
            adapter.build_command("PROMPT")
        message = str(caught.exception)
        self.assertIn("does not declare a supported model flag", message)
        self.assertIn("unset the model or add model_args", message)


class PromptTransportModelTests(unittest.TestCase):
    def _deliver(self, args=("run", "{prompt}"), **kwargs):
        return prepare_prompt_delivery(
            name="agent",
            executable="/usr/bin/agent",
            args=args,
            prompt="PROMPT",
            platform="linux",
            model=VARIANT,
            model_args=("--model", "{model}"),
            **kwargs,
        )

    def test_argv_path(self):
        self.assertEqual(
            self._deliver().argv, ("/usr/bin/agent", "run", "--model", VARIANT, "PROMPT")
        )

    def test_variant_with_slashes_colons_and_hash_is_not_rewritten(self):
        delivery = self._deliver()
        self.assertEqual(delivery.argv[-2], VARIANT)

    def test_stdin_path_appends_after_stdin_args(self):
        delivery = self._deliver(
            args=("exec", "{prompt}"),
            transport="stdin",
            stdin_args=("exec", "-"),
        )
        self.assertEqual(delivery.transport, "stdin")
        self.assertEqual(delivery.argv, ("/usr/bin/agent", "exec", "-", "--model", VARIANT))
        self.assertEqual(delivery.stdin_bytes, b"PROMPT")

    def test_file_path_inserts_before_the_prompt_file_option(self):
        delivery = self._deliver(
            args=("--print", "{prompt_file}"),
            transport="file",
            prompt_file="/tmp/p.prompt.txt",
        )
        self.assertEqual(
            delivery.argv,
            ("/usr/bin/agent", "--model", VARIANT, "--print", "/tmp/p.prompt.txt"),
        )

    def test_cmd_shim_accepts_a_variant_without_refusing(self):
        delivery = prepare_prompt_delivery(
            name="opencode",
            executable=r"C:\npm\opencode.cmd",
            args=("run", "{prompt}"),
            prompt="single line prompt",
            platform="win32",
            exists=lambda _path: False,
            read_text=lambda _path: "",
            which=lambda _name: None,
            machine="AMD64",
            model=VARIANT,
            model_args=("--model", "{model}"),
        )
        self.assertIn(VARIANT, delivery.argv)

    def test_cmd_shim_refuses_an_unsafe_model_value(self):
        with self.assertRaises(PromptTransportError):
            prepare_prompt_delivery(
                name="codex",
                executable=r"C:\npm\codex.cmd",
                args=("exec", "{prompt}"),
                prompt="single line prompt",
                platform="win32",
                transport="stdin",
                stdin_args=("exec", "-"),
                exists=lambda _path: False,
                read_text=lambda _path: "",
                which=lambda _name: None,
                machine="AMD64",
                model="bad&model",
                model_args=("--model", "{model}"),
            )


class _Process:
    def __init__(self) -> None:
        self.returncode = 0

    async def communicate(self, *args):
        return b"ok\n", b""


class RunnerModelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.logs = LogManager(Path(self.tmp.name) / "logs")

    def test_real_child_receives_the_expanded_model_argument(self):
        script = "import json, sys; print(json.dumps(sys.argv[1:]))"
        agent = DetectedAgent(
            _config(
                "py",
                args=("-c", script, "{prompt}"),
                command=sys.executable,
                model=VARIANT,
                model_args=("--model", "{model}"),
            ),
            True,
            sys.executable,
        )
        result = asyncio.run(
            AgentRunner(self.logs).run_agent(agent, "hello", self.tmp.name, "task-1")
        )
        self.assertEqual(result.exit_code, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), ["--model", VARIANT, "hello"])

    def test_model_without_template_creates_no_agent_run(self):
        observer = MagicMock()
        agent = DetectedAgent(_config("demo", model="m"), True, sys.executable)
        with self.assertRaises(ValueError):
            asyncio.run(
                AgentRunner(self.logs, run_observer=observer).run_agent(
                    agent, "p", self.tmp.name, "task-1"
                )
            )
        observer.create_run.assert_not_called()

    @patch("agentops.runner.asyncio.create_subprocess_exec", new_callable=AsyncMock)
    def test_agent_run_records_the_model_that_was_passed(self, create_process):
        create_process.return_value = _Process()
        state = StateStore(":memory:")
        self.addCleanup(state.close)
        runner = AgentRunner(self.logs, run_observer=state.agent_run_observer())
        agent = DetectedAgent(
            _config("demo", model=VARIANT, model_args=("--model", "{model}")),
            True,
            sys.executable,
        )
        result = asyncio.run(runner.run_agent(agent, "p", self.tmp.name, "task-1"))
        run = state.get_agent_run(result.run_id)
        self.assertEqual(run.model, VARIANT)
        self.assertIn("--model", result.command)

    @patch("agentops.runner.asyncio.create_subprocess_exec", new_callable=AsyncMock)
    def test_agent_run_model_stays_none_when_unset(self, create_process):
        create_process.return_value = _Process()
        state = StateStore(":memory:")
        self.addCleanup(state.close)
        runner = AgentRunner(self.logs, run_observer=state.agent_run_observer())
        agent = DetectedAgent(
            _config("demo", model_args=("--model", "{model}")), True, sys.executable
        )
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            result = asyncio.run(runner.run_agent(agent, "p", self.tmp.name, "task-1"))
        self.assertIsNone(state.get_agent_run(result.run_id).model)


class ControllerModelTests(unittest.TestCase):
    def test_model_without_an_agent_is_rejected_synchronously(self):
        controller = AgentOpsController(config=AppConfig({}, {}, ()))
        with self.assertRaises(ValueError):
            controller.run_task("do it", Path.cwd(), lambda _event: None, model="m")

    def test_unsupported_model_is_refused_before_any_workflow_starts(self):
        config = AppConfig({"fcc-claude": _config("fcc-claude", args=("-p", "{prompt}"))}, {}, ())
        controller = AgentOpsController(config=config)
        events: list[dict] = []
        with tempfile.TemporaryDirectory() as directory:
            controller._run_task_operation(
                "do it",
                Path(directory),
                threading.Event(),
                events.append,
                agent="fcc-claude",
                model="m",
            )
        kinds = [event.get("kind") for event in events]
        self.assertNotIn("workflow-started", kinds)
        error = next(event for event in events if event.get("kind") == "error")
        self.assertIn("does not declare a supported model flag", str(error.get("error")))
        self.assertEqual(kinds[-1], "thread-finished")


class WorkflowModelSeamTests(unittest.TestCase):
    def setUp(self):
        self.config = AppConfig(
            {
                "fallback": AgentConfig(
                    "fallback",
                    "fake",
                    ("{prompt}",),
                    ROLES,
                    model_args=("--model", "{model}"),
                )
            },
            {role: ("fallback",) for role in ROLES},
            (("test",),),
            max_attempts=2,
            concurrency=1,
        )
        self.state = StateStore(":memory:")
        self.addCleanup(self.state.close)
        self.registry = MagicMock()
        self.registry.select.return_value = DetectedAgent(
            self.config.agents["fallback"], True, "fake"
        )
        self.seen: list[str | None] = []

        async def run_agent(agent, prompt, directory, task_id, cancel_event=None):
            self.seen.append(agent.config.model)
            role = self.state.get_task(task_id).role
            stdout = (
                '{"schema_version":1,"verdict":"approve","blocking":[],'
                '"non_blocking":[],"confidence":0.99}'
                if role == "review"
                else "done"
            )
            return RunResult(
                agent.config.name, ("fake",), 0, stdout, "", 0.01, False, Path("t.log")
            )

        self.runner = MagicMock()
        self.runner.run_agent = run_agent
        self.verifier = MagicMock()
        self.verifier.run = async_returning([MagicMock(succeeded=True, output="ok")])

    def _engine(self, **kwargs) -> WorkflowEngine:
        return WorkflowEngine(
            self.config,
            self.state,
            self.registry,
            self.runner,
            self.verifier,
            metadata_collector=MagicMock(
                return_value=AgentRunMetadata(files_changed=("src/app.py",))
            ),
            **kwargs,
        )

    def test_override_reaches_every_agent_run(self):
        result = asyncio.run(
            self._engine(model_override=VARIANT).run_high_level("do work", Path.cwd())
        )
        self.assertTrue(result.ready)
        self.assertTrue(self.seen)
        self.assertEqual(set(self.seen), {VARIANT})

    def test_without_override_the_configured_model_is_untouched(self):
        config = replace(
            self.config,
            agents={"fallback": replace(self.config.agents["fallback"], model="configured")},
        )
        self.config = config
        self.registry.select.return_value = DetectedAgent(config.agents["fallback"], True, "fake")
        asyncio.run(self._engine().run_high_level("do work", Path.cwd()))
        self.assertEqual(set(self.seen), {"configured"})


if __name__ == "__main__":
    unittest.main()
