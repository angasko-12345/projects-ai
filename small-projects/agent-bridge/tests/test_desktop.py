import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from agent_bridge import cli, desktop
from agent_bridge.client import BridgeClient
from agent_bridge.server import make_server
from agent_bridge.store import BridgeStore


def _temp_dir(test: unittest.TestCase) -> Path:
    tmp_root = Path(r"D:\tmp")
    kwargs = {"dir": str(tmp_root)} if tmp_root.is_dir() else {}
    tmp = tempfile.TemporaryDirectory(**kwargs)
    test.addCleanup(tmp.cleanup)
    return Path(tmp.name)


def _is_windows() -> bool:
    return sys.platform.startswith("win")


class ShortcutScriptTests(unittest.TestCase):
    def test_script_uses_env_placeholders_without_raw_paths(self):
        evil_target = r"C:\Users\EvilUser'; malicious-start \start-bridge.cmd"
        evil_workdir = r"C:\Users\EvilUser\work'; evil"
        script = desktop.shortcut_script(evil_target, evil_workdir, "Agent Bridge")

        for placeholder in (
            "$env:AB_SHORTCUT_TARGET",
            "$env:AB_SHORTCUT_WORKDIR",
            "$env:AB_SHORTCUT_PATH",
            "$env:AB_SHORTCUT_NAME",
            "$env:AB_SHORTCUT_CMD",
        ):
            self.assertIn(placeholder, script)
        self.assertNotIn("EvilUser", script)
        self.assertNotIn("malicious-start", script)
        self.assertNotIn(evil_target, script)
        self.assertNotIn(evil_workdir, script)
        self.assertIn("WScript.Shell", script)
        self.assertIn("CreateShortcut", script)
        self.assertIn("cmd.exe", script)
        self.assertIn("WindowStyle = 1", script)
        self.assertIn("'/c \"'", script)

    def test_non_windows_create_raises(self):
        with mock.patch.object(sys, "platform", "linux"):
            with self.assertRaises(RuntimeError) as ctx:
                desktop.create_desktop_shortcut()
        self.assertIn("only supported on Windows", str(ctx.exception))

    @unittest.skipUnless(_is_windows(), "real shortcut creation test is Windows only")
    def test_create_desktop_shortcut_invokes_powershell_with_env(self):
        desktop_dir = _temp_dir(self) / "Desktop"
        target = Path(r"D:\tmp\agent-bridge-test-target\start-bridge.cmd")
        workdir = Path(r"D:\tmp\agent-bridge-test-target")
        calls = []

        def fake_run(command, **kwargs):
            calls.append((command, kwargs))
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        with (
            mock.patch.object(desktop, "_desktop_dir", return_value=desktop_dir),
            mock.patch.object(desktop.subprocess, "run", fake_run),
        ):
            result = desktop.create_desktop_shortcut(
                name="Agent Bridge",
                target_cmd=target,
                working_dir=workdir,
            )

        expected = desktop_dir / "Agent Bridge.lnk"
        self.assertEqual(result, expected)
        self.assertEqual(len(calls), 1)
        command, kwargs = calls[0]
        self.assertEqual(command[0], "powershell")
        self.assertIn("-ExecutionPolicy", command)
        self.assertIn("Bypass", command)
        self.assertIn("-Command", command)
        self.assertEqual(kwargs.get("timeout"), 30)
        env = kwargs.get("env") or {}
        self.assertEqual(env.get("AB_SHORTCUT_TARGET"), str(target))
        self.assertEqual(env.get("AB_SHORTCUT_WORKDIR"), str(workdir))
        self.assertEqual(env.get("AB_SHORTCUT_PATH"), str(expected))
        self.assertEqual(env.get("AB_SHORTCUT_NAME"), "Agent Bridge")
        script = command[-1]
        self.assertIn("$env:AB_SHORTCUT_TARGET", script)
        self.assertNotIn(str(target), script)
        self.assertNotIn(str(workdir), script)

    @unittest.skipUnless(_is_windows(), "failure tail test is Windows only")
    def test_create_desktop_shortcut_failure_raises_with_stderr_tail(self):
        desktop_dir = _temp_dir(self) / "Desktop"

        def fake_run(command, **kwargs):
            return subprocess.CompletedProcess(command, 1, stdout="", stderr="boom from powershell")

        with (
            mock.patch.object(desktop, "_desktop_dir", return_value=desktop_dir),
            mock.patch.object(desktop.subprocess, "run", fake_run),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                desktop.create_desktop_shortcut()
        self.assertIn("boom from powershell", str(ctx.exception))


class TrayHelperTests(unittest.TestCase):
    def test_tray_available_matches_platform(self):
        result = desktop.tray_available()
        self.assertIsInstance(result, bool)
        self.assertEqual(result, _is_windows())


class LaunchFlagTests(unittest.TestCase):
    def test_launch_parser_accepts_shortcut_and_tray(self):
        parser = cli._build_parser()
        args = parser.parse_args(["launch", "--shortcut", "--tray", "--no-browser", "--no-tunnel"])
        self.assertEqual(args.command, "launch")
        self.assertTrue(args.shortcut)
        self.assertTrue(args.tray)
        self.assertTrue(args.no_browser)


class HealthStartedAtTests(unittest.TestCase):
    def test_health_includes_started_at_epoch(self):
        store = BridgeStore(":memory:")
        server, token = make_server(port=0, store=store)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        before = int(time.time())
        thread.start()
        try:
            port = int(server.server_address[1])
            body = BridgeClient(f"http://127.0.0.1:{port}", token=token).health()
            self.assertTrue(body["ok"])
            self.assertEqual(body["service"], "agent-bridge")
            self.assertIn("started_at", body)
            self.assertIsInstance(body["started_at"], int)
            self.assertEqual(body["started_at"], int(server.started_at_epoch))
            self.assertGreaterEqual(body["started_at"], before - 5)
            self.assertLessEqual(body["started_at"], int(time.time()) + 5)
        finally:
            server.shutdown()
            server.server_close()
            store.close()


if __name__ == "__main__":
    unittest.main()
