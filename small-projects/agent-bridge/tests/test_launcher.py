import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from agent_bridge.client import BridgeClient
from agent_bridge.launcher import (
    LAUNCHABLE,
    get_session,
    launch_agent_session,
    list_sessions,
    stop_session,
)
from agent_bridge.server import make_server
from agent_bridge.store import BridgeStore


def _temp_dir(test_case):
    tmp_root = Path(r"D:\tmp")
    kwargs = {"dir": str(tmp_root)} if tmp_root.is_dir() else {}
    tmp = tempfile.TemporaryDirectory(**kwargs)
    test_case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


class _FakeProcess:
    def __init__(self, pid=4242):
        self.pid = pid
        self.terminated = False
        self.killed = False
        self.returncode = None

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode if self.returncode is not None else 0

    def poll(self):
        return self.returncode


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.root = _temp_dir(self)
        self.project = self.root / "proj"
        self.project.mkdir()
        self.db = self.root / "bridge.db"

    def _launch_with_fake_popen(self, agent, prompt="hello prompt"):
        fake = _FakeProcess()
        calls = []

        def fake_popen(command, **kwargs):
            calls.append((list(command), dict(kwargs)))
            return fake

        with mock.patch(
            "agent_bridge.launcher.subprocess.Popen", side_effect=fake_popen
        ):
            session = launch_agent_session(
                agent, self.project, prompt, db_path=self.db
            )
        return session, fake, calls

    def test_launchable_specs(self):
        self.assertIn("codex", LAUNCHABLE)
        self.assertIn("opencode", LAUNCHABLE)
        self.assertEqual(
            LAUNCHABLE["codex"]["args"],
            ["exec", "--skip-git-repo-check", "--approve-for-me"],
        )
        self.assertEqual(LAUNCHABLE["opencode"]["args"], ["run"])

    def test_launch_codex_spawn_args_cwd_prompt_last(self):
        session, fake, calls = self._launch_with_fake_popen(
            "codex", prompt="do the thing"
        )
        self.assertEqual(session["agent"], "codex")
        self.assertEqual(session["status"], "running")
        self.assertEqual(session["pid"], 4242)
        self.assertEqual(len(session["session_id"]), 32)
        self.assertEqual(len(calls), 1)
        command, kwargs = calls[0]
        self.assertEqual(command[0], "codex")
        self.assertIn("--skip-git-repo-check", command)
        self.assertEqual(command[-1], "do the thing")
        self.assertEqual(session["command"], command)
        self.assertEqual(kwargs["cwd"], str(self.project))
        self.assertFalse(kwargs["shell"])
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stderr"], subprocess.STDOUT)
        self.assertTrue(Path(session["log_path"]).parent.is_dir())

        stopped = stop_session(session["session_id"])
        self.assertEqual(stopped["status"], "stopped")
        self.assertTrue(fake.terminated)
        self.assertEqual(
            get_session(session["session_id"])["status"], "stopped"
        )
        self.assertIn(
            session["session_id"],
            {item["session_id"] for item in list_sessions()},
        )

    def test_launch_opencode_args(self):
        session, _fake, calls = self._launch_with_fake_popen(
            "opencode", prompt="build it"
        )
        command, _kwargs = calls[0]
        self.assertEqual(command[0], "opencode")
        self.assertEqual(command[1], "run")
        self.assertEqual(command[-1], "build it")
        stop_session(session["session_id"])

    def test_non_launchable_agent_value_error(self):
        with self.assertRaises(ValueError):
            launch_agent_session("claude", self.project, "hi", db_path=self.db)
        with self.assertRaises(ValueError):
            launch_agent_session("nope", self.project, "hi", db_path=self.db)

    def test_missing_dir_and_empty_prompt_value_error(self):
        with self.assertRaises(ValueError):
            launch_agent_session(
                "codex", self.root / "missing", "hi", db_path=self.db
            )
        a_file = self.root / "a-file.txt"
        a_file.write_text("x", encoding="utf-8")
        with self.assertRaises(ValueError):
            launch_agent_session("codex", a_file, "hi", db_path=self.db)
        with self.assertRaises(ValueError):
            launch_agent_session("codex", self.project, "  ", db_path=self.db)

    def test_stop_unknown_session_key_error(self):
        with self.assertRaises(KeyError):
            stop_session("no-such-session")
        with self.assertRaises(KeyError):
            get_session("no-such-session")


class LaunchHttpTests(unittest.TestCase):
    def setUp(self):
        self.root = _temp_dir(self)
        self.project = self.root / "proj"
        self.project.mkdir()
        self.store = BridgeStore(":memory:")
        self.server, self.token = make_server(port=0, store=self.store)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.client = BridgeClient(f"http://127.0.0.1:{self.port}", token=self.token)
        self.conversation = self.store.create_conversation("Launch test conv")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.store.close()

    def test_launch_propose_creates_pending_without_spawning(self):
        fake_session = {
            "session_id": "abc123",
            "agent": "codex",
            "pid": 4242,
            "command": ["codex", "exec", "prompt"],
            "started_at": "2026-12-10T00:00:00Z",
            "status": "running",
        }
        with mock.patch(
            "agent_bridge.launcher.launch_agent_session",
            return_value=fake_session,
        ) as spawn_mock:
            approval = self.client.propose_launch(
                "codex", self.project, self.conversation["id"]
            )
            self.assertEqual(approval["status"], "pending")
            self.assertEqual(approval["action"], "launch_agent")
            self.assertEqual(approval["payload"]["agent"], "codex")
            self.assertEqual(
                approval["payload"]["project_dir"], str(self.project)
            )
            self.assertEqual(
                approval["payload"]["conversation_id"], self.conversation["id"]
            )
            spawn_mock.assert_not_called()

            outcome = self.client.decide_launch(approval["id"], "approved")
        self.assertEqual(outcome["approval"]["status"], "approved")
        self.assertEqual(outcome["session"], fake_session)
        spawn_mock.assert_called_once()
        args, kwargs = spawn_mock.call_args
        self.assertEqual(args[0], "codex")
        self.assertEqual(args[1], str(self.project))
        self.assertIn(
            f'conversation {self.conversation["id"]}', args[2].lower()
        )
        self.assertIn("db_path", kwargs)

    def test_launch_decide_reject_does_not_spawn(self):
        approval = self.client.propose_launch(
            "codex", self.project, self.conversation["id"]
        )
        with mock.patch(
            "agent_bridge.launcher.launch_agent_session"
        ) as spawn_mock:
            outcome = self.client.decide_launch(approval["id"], "rejected")
        self.assertEqual(outcome["approval"]["status"], "rejected")
        self.assertIsNone(outcome["session"])
        spawn_mock.assert_not_called()

    def test_launch_stop_via_http(self):
        stopped = {
            "session_id": "abc123",
            "agent": "codex",
            "pid": 4242,
            "command": ["codex"],
            "started_at": "2026-12-10T00:00:00Z",
            "status": "stopped",
        }
        with mock.patch(
            "agent_bridge.launcher.stop_session", return_value=stopped
        ) as stop_mock:
            result = self.client.stop_launch("abc123")
        self.assertEqual(result, stopped)
        stop_mock.assert_called_once_with("abc123")


if __name__ == "__main__":
    unittest.main()
