import io
import json
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_bridge import cli
from agent_bridge.compat import (
    CompatApplyError,
    CompatError,
    apply_snippet,
    build_snippet,
    parse_jsonc,
    resolve_target,
)
from agent_bridge.store import BridgeStore


def _temp_dir(test_case):
    tmp_root = Path(r"D:\tmp")
    kwargs = {"dir": str(tmp_root)} if tmp_root.is_dir() else {}
    tmp = tempfile.TemporaryDirectory(**kwargs)
    test_case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


def _ok_run(stdout="agent-bridge  http://127.0.0.1:6767\n"):
    def run(args, **kwargs):
        return SimpleNamespace(stdout=stdout, stderr="")

    return run


def _fail_run(args, **kwargs):
    return SimpleNamespace(stdout="no servers here\n", stderr="")


def _ok_handshake(calls):
    def probe(command, input_text, timeout=15):
        calls.append((command, input_text, timeout))
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "protocolVersion": "2025-11-25",
                "serverInfo": {"name": "agent-bridge", "version": "0.1.0"},
            },
        }
        return SimpleNamespace(stdout=json.dumps(payload) + "\n", stderr="")

    return probe


def _garbage_handshake(command, input_text, timeout=15):
    return SimpleNamespace(stdout="not json at all\n", stderr="")


class ParseJsoncTests(unittest.TestCase):
    def test_strips_comments_and_trailing_commas_respecting_strings(self):
        text = """{
  // line comment with https://not-a-comment.example inside
  "url": "https://example.com/a//b",
  "escaped": "a\\" // still in string",
  /* block
     comment */
  "list": [1, 2,],
  "nested": {"keep": true,},
}
"""
        parsed = parse_jsonc(text)
        self.assertEqual(parsed["url"], "https://example.com/a//b")
        self.assertEqual(parsed["escaped"], 'a" // still in string')
        self.assertEqual(parsed["list"], [1, 2])
        self.assertEqual(parsed["nested"], {"keep": True})

    def test_unparseable_raises_compat_error(self):
        with self.assertRaises(CompatError):
            parse_jsonc("{not json")


class SnippetBuilderTests(unittest.TestCase):
    def test_each_json_agent_entry_has_pythonpath(self):
        for agent in ("claude", "agy", "gemini"):
            with self.subTest(agent=agent):
                snippet = build_snippet(
                    agent, r"D:\tmp\bridge.db", r"D:\tmp\product", sys.executable
                )
                self.assertEqual(snippet["format"], "json-merge")
                root = next(iter(snippet["entry"].values()))
                inner = root["agent-bridge"]
                env = inner.get("environment") or inner.get("env")
                self.assertEqual(env["PYTHONPATH"], "D:/tmp/product")
        gemini = build_snippet("gemini", "db", "prod", "python")
        self.assertIs(gemini["entry"]["mcpServers"]["agent-bridge"]["trust"], False)
        claude = build_snippet("claude", "db", "prod", "python")
        self.assertEqual(claude["entry"]["mcpServers"]["agent-bridge"]["type"], "stdio")
        self.assertNotIn("type", build_snippet("agy", "db", "prod", "python")["entry"]["mcpServers"]["agent-bridge"])

    def test_codex_single_quote_value_raises(self):
        with self.assertRaises(CompatError):
            build_snippet(
                "codex",
                r"D:\tmp\bridge.db",
                r"D:\tmp\product",
                r"C:\Users\o'brien\python.exe",
            )

    def test_opencode_v2_golden_shape(self):
        snippet = build_snippet(
            "opencode", r"D:\tmp\bridge.db", r"D:\tmp\product", sys.executable
        )
        spawn_code = (
            f"import sys; sys.path.insert(0, {'D:/tmp/product'!r}); "
            f"from agent_bridge.mcp_server import main; "
            f"main(['--db', {'D:/tmp/bridge.db'!r}])"
        )
        expected = {
            "mcp": {
                "servers": {
                    "agent-bridge": {
                        "type": "local",
                        "command": [Path(sys.executable).as_posix(), "-c", spawn_code],
                        "disabled": False,
                    }
                }
            }
        }
        self.assertEqual(snippet["entry"], expected)
        inner = snippet["entry"]["mcp"]["servers"]["agent-bridge"]
        self.assertEqual(inner["type"], "local")
        self.assertIs(inner["disabled"], False)
        self.assertNotIn("enabled", inner)
        self.assertNotIn("environment", inner)
        command = inner["command"]
        self.assertTrue(command[0].lower().endswith(("python", "python.exe")))
        self.assertEqual(command[1], "-c")
        self.assertIn("sys.path.insert(0, 'D:/tmp/product')", command[2])
        self.assertIn("D:/tmp/bridge.db", command[2])


class ApplySnippetTests(unittest.TestCase):
    def setUp(self):
        self.root = _temp_dir(self)
        self.home = self.root / "home"
        self.home.mkdir()
        self.db = self.root / "bridge.db"
        self.product = self.root / "product"

    def test_opencode_apply_jsonc_backup_preserve_and_idempotent(self):
        target = self.home / ".config" / "opencode" / "opencode.jsonc"
        target.parent.mkdir(parents=True)
        original = (
            b'{\n  // user theme\n  "theme": "dark",\n'
            b'  "mcp": {"other": {"type": "local"}},\n}\n'
        )
        target.write_bytes(original)

        result = apply_snippet(
            "opencode", target, self.db, self.product, sys.executable,
            run_fn=_ok_run(),
        )
        self.assertTrue(result["verified"])
        self.assertFalse(result["already_current"])
        self.assertIsNotNone(result["backup_path"])
        self.assertEqual(Path(result["backup_path"]).read_bytes(), original)

        merged = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(merged["theme"], "dark")
        self.assertEqual(merged["mcp"]["other"], {"type": "local"})
        entry = merged["mcp"]["servers"]["agent-bridge"]
        self.assertNotIn("environment", entry)
        self.assertIs(entry["disabled"], False)
        self.assertEqual(entry["command"][0], Path(sys.executable).as_posix())
        self.assertEqual(entry["command"][1], "-c")
        self.assertIn(
            f"sys.path.insert(0, {self.product.as_posix()!r})", entry["command"][2]
        )
        self.assertIn(self.db.as_posix(), entry["command"][2])

        backups_before = sorted(self.home.rglob("*agent-bridge-backup*"))
        again = apply_snippet(
            "opencode", target, self.db, self.product, sys.executable,
            run_fn=_ok_run(),
        )
        self.assertTrue(again["already_current"])
        self.assertIsNone(again["backup_path"])
        self.assertEqual(sorted(self.home.rglob("*agent-bridge-backup*")), backups_before)

    def test_codex_apply_merge_replace_and_unrelated_intact(self):
        target = self.home / ".codex" / "config.toml"
        target.parent.mkdir(parents=True)
        target.write_text(
            "model = 'gpt-x'\n"
            "\n"
            "[mcp_servers.agent-bridge]\n"
            "command = 'old-python'\n"
            "\n"
            "[profiles.work]\n"
            "name = 'work-profile'\n",
            encoding="utf-8",
        )
        result = apply_snippet(
            "codex", target, self.db, self.product, sys.executable,
            run_fn=_ok_run("codex list: agent-bridge\n"),
        )
        self.assertTrue(result["verified"])
        text = target.read_text(encoding="utf-8")
        parsed = tomllib.loads(text)
        self.assertEqual(parsed["model"], "gpt-x")
        self.assertEqual(parsed["profiles"]["work"]["name"], "work-profile")
        entry = parsed["mcp_servers"]["agent-bridge"]
        self.assertEqual(entry["command"], Path(sys.executable).as_posix())
        self.assertEqual(
            entry["env"]["PYTHONPATH"], self.product.as_posix()
        )
        self.assertIn("PYTHONPATH = '", text)
        self.assertEqual(text.count("[mcp_servers.agent-bridge]\n"), 1)
        self.assertNotIn("old-python", text)

        apply_snippet(
            "codex", target, self.db, self.product, sys.executable,
            run_fn=_ok_run("agent-bridge\n"),
        )
        text2 = target.read_text(encoding="utf-8")
        self.assertEqual(text2.count("[mcp_servers.agent-bridge]\n"), 1)
        tomllib.loads(text2)

    def test_codex_single_quote_refused_no_write(self):
        target = self.home / "config.toml"
        target.write_text("model = 'x'\n", encoding="utf-8")
        with self.assertRaises(CompatError):
            apply_snippet(
                "codex", target, self.db, self.product, r"C:\o'brien\python.exe",
                run_fn=_ok_run(),
            )
        self.assertEqual(target.read_text(encoding="utf-8"), "model = 'x'\n")

    def test_verify_failure_restores_original_bytes(self):
        target = self.home / "opencode.json"
        original = b'{"theme": "dark"}\n'
        target.write_bytes(original)
        with self.assertRaises(CompatApplyError) as ctx:
            apply_snippet(
                "opencode", target, self.db, self.product, sys.executable,
                run_fn=_fail_run,
                handshake_runner=_garbage_handshake,
            )
        self.assertEqual(target.read_bytes(), original)
        self.assertFalse(ctx.exception.verified)
        self.assertEqual(ctx.exception.target, target.as_posix())
        self.assertIsNotNone(ctx.exception.backup_path)
        self.assertEqual(Path(ctx.exception.backup_path).read_bytes(), original)

    def test_opencode_merge_preserves_v1_siblings_and_reapply_current(self):
        target = self.home / "opencode.json"
        context7 = {
            "type": "remote",
            "url": "https://example.com/mcp",
            "headers": {"X-Api-Key": "keep-me"},
        }
        seeded = {
            "theme": "dark",
            "mcp": {
                "context7": context7,
                "other-local": {"type": "local", "command": ["other"]},
            },
        }
        target.write_text(json.dumps(seeded, indent=2) + "\n", encoding="utf-8")

        result = apply_snippet(
            "opencode", target, self.db, self.product, sys.executable,
            run_fn=_ok_run(),
        )
        self.assertTrue(result["verified"])
        merged = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(merged["theme"], "dark")
        self.assertEqual(merged["mcp"]["context7"], context7)
        self.assertEqual(
            merged["mcp"]["other-local"], {"type": "local", "command": ["other"]}
        )
        inner = merged["mcp"]["servers"]["agent-bridge"]
        self.assertEqual(inner["type"], "local")
        self.assertIs(inner["disabled"], False)
        self.assertNotIn("enabled", inner)
        self.assertNotIn("environment", inner)
        self.assertEqual(inner["command"][1], "-c")
        self.assertIn(
            f"sys.path.insert(0, {self.product.as_posix()!r})", inner["command"][2]
        )

        backups_before = sorted(self.home.rglob("*agent-bridge-backup*"))
        again = apply_snippet(
            "opencode", target, self.db, self.product, sys.executable,
            run_fn=_ok_run(),
        )
        self.assertTrue(again["already_current"])
        self.assertIsNone(again["backup_path"])
        self.assertEqual(sorted(self.home.rglob("*agent-bridge-backup*")), backups_before)
        merged2 = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(merged2["mcp"]["context7"], context7)

    def test_opencode_handshake_fallback_when_list_omits_local(self):
        target = self.home / "opencode.json"
        target.write_text('{"theme": "dark"}\n', encoding="utf-8")
        calls = []
        result = apply_snippet(
            "opencode", target, self.db, self.product, sys.executable,
            run_fn=_fail_run,
            handshake_runner=_ok_handshake(calls),
        )
        self.assertTrue(result["verified"])
        self.assertEqual(len(calls), 1)
        command, input_text, timeout = calls[0]
        self.assertEqual(command[0], Path(sys.executable).as_posix())
        self.assertEqual(command[1], "-c")
        self.assertIn(
            f"sys.path.insert(0, {self.product.as_posix()!r})", command[2]
        )
        self.assertIn(f"--db', {self.db.as_posix()!r}", command[2])
        request = json.loads(input_text)
        self.assertEqual(request["method"], "initialize")
        self.assertEqual(
            request["params"]["protocolVersion"], "2025-11-25"
        )
        self.assertEqual(timeout, 15)
        merged = json.loads(target.read_text(encoding="utf-8"))
        self.assertIn("agent-bridge", merged["mcp"]["servers"])

    def test_config_path_outside_home_and_project_refused(self):
        outside = self.root / "outside.json"
        with self.assertRaises(CompatError):
            resolve_target(
                "opencode",
                home=self.home,
                appdata=self.home / "Roaming",
                project=self.root / "proj",
                config_path=outside,
            )
        inside = self.home / "ok.json"
        resolved = resolve_target(
            "opencode",
            home=self.home,
            appdata=self.home / "Roaming",
            config_path=inside,
        )
        self.assertEqual(resolved, inside.resolve())


class CompatCliApplyTests(unittest.TestCase):
    def setUp(self):
        self.root = _temp_dir(self)
        self.project = self.root / "proj"
        self.project.mkdir()
        self.db = self.root / "bridge.db"
        self.target = self.project / "opencode.json"
        self.target.write_text('{"theme": "dark"}\n', encoding="utf-8")

    def _run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def _propose(self, agent="opencode"):
        code, out, err = self._run_cli(
            [
                "compat", "propose", "--agent", agent,
                "--db", str(self.db),
                "--scope", "project",
                "--project", str(self.project),
                "--config-path", str(self.target),
            ]
        )
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def _apply_argv(self, approval_id):
        return [
            "compat", "apply", "--agent", "opencode",
            "--approval-id", str(approval_id),
            "--db", str(self.db),
            "--scope", "project",
            "--project", str(self.project),
            "--config-path", str(self.target),
        ]

    def _patch_apply_with_fake_run(self):
        real_apply = cli.apply_snippet

        def wrapper(*args, **kwargs):
            kwargs["run_fn"] = _ok_run()
            return real_apply(*args, **kwargs)

        return mock.patch("agent_bridge.cli.apply_snippet", side_effect=wrapper)

    def test_propose_apply_flow_pending_rejected_then_approved(self):
        original = self.target.read_bytes()

        # Pending approval: apply refuses, file unchanged.
        approval = self._propose()
        self.assertEqual(approval["status"], "pending")
        self.assertEqual(approval["action"], "compat_apply:opencode")
        with self._patch_apply_with_fake_run():
            code, _out, err = self._run_cli(self._apply_argv(approval["id"]))
        self.assertEqual(code, 1)
        self.assertIn("not an approved", err)
        self.assertEqual(self.target.read_bytes(), original)

        # Rejected approval: apply still refuses.
        store = BridgeStore(self.db)
        try:
            store.decide_approval(approval["id"], "rejected", decided_by="tester")
        finally:
            store.close()
        with self._patch_apply_with_fake_run():
            code, _out, _err = self._run_cli(self._apply_argv(approval["id"]))
        self.assertEqual(code, 1)
        self.assertEqual(self.target.read_bytes(), original)

        # Fresh approval, approved: applies with verified true.
        approval2 = self._propose()
        store = BridgeStore(self.db)
        try:
            store.decide_approval(approval2["id"], "approved", decided_by="tester")
        finally:
            store.close()
        with self._patch_apply_with_fake_run():
            code, out, err = self._run_cli(self._apply_argv(approval2["id"]))
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertTrue(result["verified"])
        merged = json.loads(self.target.read_text(encoding="utf-8"))
        self.assertEqual(merged["theme"], "dark")
        entry = merged["mcp"]["servers"]["agent-bridge"]
        self.assertNotIn("environment", entry)
        self.assertIn(
            f"sys.path.insert(0, {cli._compat_product_dir().as_posix()!r})",
            entry["command"][2],
        )

    def test_snippet_cli_prints_json_entry(self):
        code, out, err = self._run_cli(
            ["compat", "snippet", "--agent", "claude", "--db", str(self.db)]
        )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        inner = payload["mcpServers"]["agent-bridge"]
        self.assertEqual(inner["type"], "stdio")
        self.assertIn("PYTHONPATH", inner["env"])


if __name__ == "__main__":
    unittest.main()
