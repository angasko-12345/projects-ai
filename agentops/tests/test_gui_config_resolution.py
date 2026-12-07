"""GUI controller config resolution parity with the CLI.

The desktop client must resolve its configuration exactly like the CLI:
explicit file, then the target repository's ``.agentops/config.yaml``, then
the per-user config, then the bundled defaults. Changing the target
repository re-resolves immediately, and a malformed repo or explicit file
is surfaced as an error instead of silently falling back to the defaults.

These tests are hermetic: repositories are temporary directories with a
``.git`` entry (the marker ``resolve_config_source`` walks up to), config
files are JSON-valid YAML so no PyYAML is needed, and the per-user config
location is redirected through the environment variables
``user_config_path`` already reads (``APPDATA`` on Windows,
``XDG_CONFIG_HOME`` elsewhere). The real user config is never touched.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentops.config import load_config
from agentops.gui_controller import AgentOpsController


def _config_text(agent_name: str, max_attempts: int) -> str:
    return json.dumps(
        {
            "agents": {
                agent_name: {
                    "command": "fake",
                    "args": ["{prompt}"],
                    "roles": ["implementation"],
                }
            },
            "role_preferences": {"implementation": [agent_name]},
            "runtime": {"max_attempts": max_attempts, "concurrency": 1},
        }
    )


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class ControllerConfigResolutionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        # Point the per-user config location at a hermetic directory. Both
        # variables are set so the test is platform independent: %APPDATA%
        # is read on Windows, $XDG_CONFIG_HOME elsewhere.
        self.user_home = self.root / "userhome"
        self.user_config = None
        patcher = patch.dict(
            os.environ,
            {
                "APPDATA": str(self.user_home),
                "XDG_CONFIG_HOME": str(self.user_home),
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _repo(self, name: str, *, config_text: str | None = None) -> Path:
        repo = self.root / "repos" / name
        (repo / ".git").mkdir(parents=True, exist_ok=True)
        if config_text is not None:
            _write(repo / ".agentops" / "config.yaml", config_text)
        return repo

    def _user_config(self, text: str) -> Path:
        # Windows: %APPDATA%\AgentOps\agents.yaml; elsewhere
        # $XDG_CONFIG_HOME/agentops/agents.yaml. Write both shapes so the
        # file exists whichever platform the suite runs on.
        win_path = _write(self.user_home / "AgentOps" / "agents.yaml", text)
        _write(self.user_home / "agentops" / "agents.yaml", text)
        return win_path

    def test_explicit_config_wins_over_repo_config(self):
        repo = self._repo("repo-a", config_text=_config_text("repoagent", 7))
        explicit = _write(self.root / "explicit.yaml", _config_text("explicitagent", 5))
        controller = AgentOpsController(config_path=explicit)
        controller.set_target_directory(repo)
        config = controller._load_config()
        self.assertEqual(config.max_attempts, 5)
        self.assertIn("explicitagent", config.agents)
        info = controller.config_info()
        self.assertEqual(info["kind"], "Explicit")
        self.assertEqual(info["source"], "flag")
        self.assertEqual(info["path"], explicit.as_posix())
        self.assertIsNone(info["error"])

    def test_repo_config_used_when_no_explicit(self):
        repo = self._repo("repo-a", config_text=_config_text("repoagent", 7))
        controller = AgentOpsController()
        controller.set_target_directory(repo)
        config = controller._load_config()
        self.assertEqual(config.max_attempts, 7)
        self.assertIn("repoagent", config.agents)
        info = controller.config_info()
        self.assertEqual(info["kind"], "Repo")
        self.assertEqual(info["path"], (repo / ".agentops" / "config.yaml").as_posix())
        self.assertIsNone(info["error"])

    def test_user_config_used_when_no_repo_config(self):
        repo = self._repo("repo-a")
        self._user_config(_config_text("useragent", 9))
        controller = AgentOpsController()
        controller.set_target_directory(repo)
        config = controller._load_config()
        self.assertEqual(config.max_attempts, 9)
        self.assertIn("useragent", config.agents)
        info = controller.config_info()
        self.assertEqual(info["kind"], "User")
        self.assertIsNone(info["error"])

    def test_bundled_defaults_are_last(self):
        import sys

        repo = self._repo("repo-a")
        controller = AgentOpsController()
        controller.set_target_directory(repo)
        config = controller._load_config()
        bundled = load_config(None)
        self.assertEqual(config.max_attempts, bundled.max_attempts)
        self.assertEqual(sorted(config.agents), sorted(bundled.agents))
        info = controller.config_info()
        self.assertEqual(info["kind"], "Bundled")
        self.assertIsNone(info["path"], sys.platform)
        self.assertIsNone(info["error"])

    def test_changing_target_repo_re_resolves_without_restart(self):
        repo_a = self._repo("repo-a", config_text=_config_text("agent-a", 7))
        repo_b = self._repo("repo-b", config_text=_config_text("agent-b", 3))
        controller = AgentOpsController()
        controller.set_target_directory(repo_a)
        first = controller._load_config()
        self.assertEqual(first.max_attempts, 7)
        self.assertIn("agent-a", first.agents)
        # Task options are a no-directory GUI read: they must follow the
        # newly selected repository, proving workflows and pickers started
        # afterwards see the new config rather than a startup snapshot.
        controller.set_target_directory(repo_b)
        second = controller._load_config()
        self.assertEqual(second.max_attempts, 3)
        self.assertIn("agent-b", second.agents)
        info = controller.config_info()
        self.assertEqual(info["kind"], "Repo")
        self.assertEqual(info["path"], (repo_b / ".agentops" / "config.yaml").as_posix())

    def test_per_operation_directory_re_resolves(self):
        repo_a = self._repo("repo-a", config_text=_config_text("agent-a", 7))
        repo_b = self._repo("repo-b", config_text=_config_text("agent-b", 3))
        controller = AgentOpsController()
        controller.set_target_directory(repo_a)
        self.assertEqual(controller._load_config(repo_b).max_attempts, 3)
        self.assertIn("agent-b", controller._load_config(repo_b).agents)

    def test_malformed_repo_config_surfaces_error_and_never_falls_back(self):
        repo = self._repo("repo-a", config_text="{ this is not valid json or yaml: ")
        controller = AgentOpsController()
        info = controller.set_target_directory(repo)
        self.assertEqual(info["kind"], "Repo")
        self.assertEqual(info["path"], (repo / ".agentops" / "config.yaml").as_posix())
        self.assertIsNotNone(info["error"])
        self.assertIn("config.yaml", info["error"])
        # Loading must raise, not silently substitute the bundled defaults.
        with self.assertRaises(ValueError):
            controller._load_config()
        after = controller.config_info()
        self.assertIsNotNone(after["error"])
        self.assertEqual(after["kind"], "Repo")

    def test_malformed_explicit_config_surfaces_error_and_never_falls_back(self):
        repo = self._repo("repo-a", config_text=_config_text("repoagent", 7))
        explicit = _write(self.root / "broken.yaml", "{ broken")
        controller = AgentOpsController(config_path=explicit)
        info = controller.set_target_directory(repo)
        self.assertEqual(info["kind"], "Explicit")
        self.assertEqual(info["path"], explicit.as_posix())
        self.assertIsNotNone(info["error"])
        with self.assertRaises(ValueError):
            controller._load_config()

    def test_starting_a_run_under_malformed_config_errors_visibly(self):
        repo = self._repo("repo-a", config_text="{ broken")
        controller = AgentOpsController()
        controller.set_target_directory(repo)
        events: list[dict[str, object]] = []
        cancel_event = controller._begin_operation()
        try:
            controller._run_task_operation("do the thing", repo, cancel_event, events.append)
        finally:
            pass
        errors = [event for event in events if event.get("kind") == "error"]
        self.assertEqual(len(errors), 1, events)
        self.assertIn("config.yaml", str(errors[0].get("error")))
        self.assertFalse(any(event.get("kind") == "workflow-started" for event in events))

    def test_set_explicit_config_re_resolves_over_repo(self):
        repo = self._repo("repo-a", config_text=_config_text("repoagent", 7))
        explicit = _write(self.root / "explicit.yaml", _config_text("explicitagent", 5))
        controller = AgentOpsController()
        controller.set_target_directory(repo)
        self.assertEqual(controller._load_config().max_attempts, 7)
        info = controller.set_explicit_config(explicit)
        self.assertEqual(info["kind"], "Explicit")
        self.assertEqual(controller._load_config().max_attempts, 5)
        # Clearing the explicit file falls back to the repo config again.
        controller.set_explicit_config(None)
        self.assertEqual(controller._load_config().max_attempts, 7)


if __name__ == "__main__":
    unittest.main()
