import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from agent_bridge.client import BridgeClient
from agent_bridge.compat import (
    AGENT_SPECS,
    CompatError,
    apply_batch,
    build_snippet,
    doctor,
)
from agent_bridge.server import make_server
from agent_bridge.store import BridgeStore

EXPECTED_NAMES = {
    "opencode",
    "codex",
    "agy",
    "claude",
    "gemini",
    "cursor",
    "windsurf",
    "cline",
    "roo",
    "kilo",
    "goose",
    "copilot-cli",
    "copilot-vscode",
    "antigravity-ide",
    "aider",
}

JSON_STD_AGENTS = ("cursor", "windsurf", "cline", "roo", "kilo", "antigravity-ide")


def _temp_dir(test_case):
    tmp_root = Path(r"D:\tmp")
    kwargs = {"dir": str(tmp_root)} if tmp_root.is_dir() else {}
    tmp = tempfile.TemporaryDirectory(**kwargs)
    test_case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


class SpecTableTests(unittest.TestCase):
    def test_spec_table_covers_all_names(self):
        names = {spec["name"] for spec in AGENT_SPECS}
        self.assertEqual(names, EXPECTED_NAMES)
        # The task text says 13 but lists 5 existing plus 9 new names.
        self.assertEqual(len(names), 15)

    def test_each_spec_has_data_driven_fields(self):
        for spec in AGENT_SPECS:
            with self.subTest(agent=spec["name"]):
                self.assertIn(
                    spec["snippet_kind"],
                    ("opencode_v2", "toml", "json_std", "json_trust", "none"),
                )
                self.assertIn("display_name", spec)
                self.assertIn("binary", spec)
                self.assertIn("version_args", spec)
                self.assertIn("config_candidates", spec)
                self.assertIn("notes", spec)
                self.assertIsInstance(spec["notes"], list)
                mode = (spec.get("verify") or {}).get("mode")
                self.assertIn(mode, ("mcp_list", "handshake", "file_contains"))

    def test_doctor_gains_snippet_kind_and_launchable(self):
        home = _temp_dir(self)
        result = doctor(
            home=home, appdata=home / "Roaming", which_fn=lambda name: None
        )
        by_name = {agent["name"]: agent for agent in result["agents"]}
        self.assertEqual(set(by_name), EXPECTED_NAMES)
        self.assertEqual(by_name["opencode"]["snippet_kind"], "opencode_v2")
        self.assertTrue(by_name["opencode"]["launchable"])
        self.assertTrue(by_name["codex"]["launchable"])
        self.assertFalse(by_name["claude"]["launchable"])
        self.assertEqual(by_name["cursor"]["snippet_kind"], "json_std")
        self.assertEqual(by_name["copilot-vscode"]["snippet_kind"], "json_std")
        self.assertEqual(by_name["goose"]["snippet_kind"], "none")
        self.assertIn("manual YAML entry needed", by_name["goose"]["notes"])
        self.assertEqual(by_name["copilot-cli"]["snippet_kind"], "none")
        self.assertTrue(
            any("unverified" in note for note in by_name["copilot-cli"]["notes"])
        )
        for agent in result["agents"]:
            self.assertIn("snippet_kind", agent)
            self.assertIn("launchable", agent)


class BuildSnippetBatchTests(unittest.TestCase):
    def test_json_std_agents_root_and_inner_shape(self):
        for agent in JSON_STD_AGENTS:
            with self.subTest(agent=agent):
                snippet = build_snippet(
                    agent, r"D:\tmp\bridge.db", r"D:\tmp\product", sys.executable
                )
                self.assertEqual(snippet["format"], "json-merge")
                self.assertEqual(list(snippet["entry"].keys()), ["mcpServers"])
                inner = snippet["entry"]["mcpServers"]["agent-bridge"]
                self.assertEqual(
                    inner,
                    {
                        "command": Path(sys.executable).as_posix(),
                        "args": [
                            "-m",
                            "agent_bridge.mcp_server",
                            "--db",
                            "D:/tmp/bridge.db",
                        ],
                        "env": {"PYTHONPATH": "D:/tmp/product"},
                    },
                )

    def test_copilot_vscode_uses_servers_root(self):
        snippet = build_snippet(
            "copilot-vscode", "db", "prod", "python"
        )
        self.assertEqual(list(snippet["entry"].keys()), ["servers"])
        inner = snippet["entry"]["servers"]["agent-bridge"]
        self.assertEqual(inner["command"], "python")
        self.assertEqual(inner["env"], {"PYTHONPATH": "prod"})

    def test_none_agents_raise_manual_setup_only(self):
        for agent in ("goose", "copilot-cli"):
            with self.subTest(agent=agent):
                with self.assertRaises(CompatError) as ctx:
                    build_snippet(agent, "db", "prod", "python")
                self.assertEqual(
                    str(ctx.exception),
                    f"no known snippet format for {agent}; manual setup only",
                )

    def test_existing_five_kinds(self):
        kinds = {spec["name"]: spec["snippet_kind"] for spec in AGENT_SPECS}
        self.assertEqual(kinds["opencode"], "opencode_v2")
        self.assertEqual(kinds["codex"], "toml")
        self.assertEqual(kinds["claude"], "json_std")
        self.assertEqual(kinds["agy"], "json_std")
        self.assertEqual(kinds["gemini"], "json_trust")


class ApplyBatchTests(unittest.TestCase):
    def setUp(self):
        self.root = _temp_dir(self)
        self.home = self.root / "home"
        self.home.mkdir()
        self.db = self.root / "bridge.db"
        self.product = self.root / "product"

    def test_apply_batch_preserves_sibling_and_creates_backup(self):
        target = self.home / ".cursor" / "mcp.json"
        target.parent.mkdir(parents=True)
        original = {
            "keep": 123,
            "mcpServers": {"other": {"command": "other-cmd"}},
        }
        target.write_text(json.dumps(original, indent=2) + "\n", encoding="utf-8")
        original_bytes = target.read_bytes()

        outcome = apply_batch(
            ["cursor"],
            {"cursor": target},
            db_path=self.db,
            product_dir=self.product,
            python_exe=sys.executable,
            home=self.home,
        )
        self.assertEqual(len(outcome["results"]), 1)
        result = outcome["results"][0]
        self.assertTrue(result["ok"], result)
        self.assertIsNone(result["error"])
        self.assertTrue(result["verified"])
        self.assertFalse(result["already_current"])
        self.assertIsNotNone(result["backup_path"])
        self.assertEqual(Path(result["backup_path"]).read_bytes(), original_bytes)

        merged = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(merged["keep"], 123)
        self.assertEqual(
            merged["mcpServers"]["other"], {"command": "other-cmd"}
        )
        inner = merged["mcpServers"]["agent-bridge"]
        self.assertEqual(inner["env"]["PYTHONPATH"], self.product.as_posix())

    def test_apply_batch_unknown_and_none_do_not_stop_others(self):
        target = self.home / ".cursor" / "mcp.json"
        target.parent.mkdir(parents=True)
        target.write_text('{"keep": true}\n', encoding="utf-8")
        goose_target = self.home / ".config" / "goose" / "config.yaml"
        goose_target.parent.mkdir(parents=True)
        goose_target.write_text("goose: original\n", encoding="utf-8")

        outcome = apply_batch(
            ["no-such-agent", "cursor", "goose"],
            {"cursor": target, "goose": goose_target},
            db_path=self.db,
            product_dir=self.product,
            python_exe=sys.executable,
            home=self.home,
        )
        by_agent = {item["agent"]: item for item in outcome["results"]}
        self.assertFalse(by_agent["no-such-agent"]["ok"])
        self.assertIn("unknown agent", by_agent["no-such-agent"]["error"])
        self.assertTrue(by_agent["cursor"]["ok"], by_agent["cursor"])
        self.assertFalse(by_agent["goose"]["ok"])
        self.assertIn("manual setup only", by_agent["goose"]["error"])
        self.assertEqual(
            goose_target.read_text(encoding="utf-8"), "goose: original\n"
        )
        merged = json.loads(target.read_text(encoding="utf-8"))
        self.assertTrue(merged["keep"])
        self.assertIn("agent-bridge", merged["mcpServers"])

    def test_apply_batch_resolves_targets_under_home(self):
        outcome = apply_batch(
            ["cursor"],
            None,
            db_path=self.db,
            product_dir=self.product,
            python_exe=sys.executable,
            home=self.home,
            appdata=self.home / "Roaming",
        )
        result = outcome["results"][0]
        self.assertTrue(result["ok"], result)
        expected = self.home / ".cursor" / "mcp.json"
        self.assertEqual(result["target"], expected.as_posix())
        merged = json.loads(expected.read_text(encoding="utf-8"))
        self.assertIn("agent-bridge", merged["mcpServers"])


class BatchHttpTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.server, self.token = make_server(port=0, store=self.store)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.client = BridgeClient(f"http://127.0.0.1:{self.port}", token=self.token)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.store.close()

    def test_batch_propose_creates_pending_approval(self):
        approval = self.client.propose_compat_batch(
            ["cursor"], scope="user", requested_by="tester"
        )
        self.assertEqual(approval["status"], "pending")
        self.assertEqual(approval["action"], "compat_apply_batch")
        self.assertEqual(approval["requested_by"], "tester")
        self.assertEqual(approval["payload"]["agents"], ["cursor"])
        self.assertEqual(approval["payload"]["scope"], "user")
        self.assertIn("project", approval["payload"])

    def test_batch_decide_reject_returns_no_results(self):
        approval = self.client.propose_compat_batch(["cursor"])
        outcome = self.client.decide_compat_batch(approval["id"], "rejected")
        self.assertEqual(outcome["approval"]["status"], "rejected")
        self.assertEqual(outcome["results"], [])

    def test_batch_decide_approve_applies_via_server_apply_batch(self):
        approval = self.client.propose_compat_batch(["cursor", "goose"])
        fake_results = [
            {
                "agent": "cursor",
                "ok": True,
                "already_current": False,
                "verified": True,
                "target": "D:/tmp/fake/mcp.json",
                "backup_path": None,
                "error": None,
            }
        ]
        with mock.patch(
            "agent_bridge.server.apply_batch",
            return_value={"results": fake_results},
        ) as apply_mock:
            outcome = self.client.decide_compat_batch(approval["id"], "approved")
        self.assertEqual(outcome["approval"]["status"], "approved")
        self.assertEqual(outcome["results"], fake_results)
        apply_mock.assert_called_once()
        args, kwargs = apply_mock.call_args
        self.assertEqual(args[0], ["cursor", "goose"])
        self.assertEqual(kwargs["scope"], "user")
        self.assertEqual(Path(kwargs["product_dir"]).name, "agent-bridge")
        self.assertEqual(kwargs["python_exe"], sys.executable)


if __name__ == "__main__":
    unittest.main()
