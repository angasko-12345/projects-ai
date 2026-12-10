import json
import unittest

from agent_bridge.mcp_server import handle_message
from agent_bridge.store import BridgeStore


class McpTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")

    def tearDown(self):
        self.store.close()

    def _call_tool(self, name, arguments, req_id=2):
        return handle_message(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
            self.store,
        )

    def _tool_result(self, response):
        self.assertIn("result", response)
        result = response["result"]
        self.assertFalse(result["isError"], result)
        text = result["content"][0]["text"]
        return json.loads(text)

    def test_initialize(self):
        response = handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-01-01"},
            },
            self.store,
        )
        self.assertEqual(response["id"], 1)
        self.assertEqual(response["result"]["protocolVersion"], "2025-01-01")
        self.assertEqual(response["result"]["serverInfo"]["name"], "agent-bridge")
        self.assertIn("tools", response["result"]["capabilities"])

    def test_initialize_default_protocol(self):
        response = handle_message(
            {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}},
            self.store,
        )
        self.assertEqual(response["id"], 0)
        self.assertEqual(response["result"]["protocolVersion"], "2025-11-25")

    def test_notification_returns_none(self):
        self.assertIsNone(
            handle_message(
                {"jsonrpc": "2.0", "method": "notifications/initialized"}, self.store
            )
        )

    def test_ping(self):
        response = handle_message(
            {"jsonrpc": "2.0", "id": 9, "method": "ping"}, self.store
        )
        self.assertEqual(response["result"], {})

    def test_optional_methods_return_empty_results(self):
        cases = [
            ("prompts/list", {"prompts": []}),
            ("resources/list", {"resources": []}),
            ("logging/setLevel", {}),
        ]
        for method, expected in cases:
            with self.subTest(method=method):
                response = handle_message(
                    {"jsonrpc": "2.0", "id": 7, "method": method, "params": {}},
                    self.store,
                )
                self.assertNotIn("error", response)
                self.assertEqual(response["id"], 7)
                self.assertEqual(response["result"], expected)

    def test_tools_list(self):
        response = handle_message(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, self.store
        )
        names = [tool["name"] for tool in response["result"]["tools"]]
        self.assertEqual(
            names,
            [
                "bridge_register_agent",
                "bridge_send_message",
                "bridge_poll_messages",
                "bridge_list_agents",
                "bridge_create_task",
                "bridge_list_tasks",
                "bridge_add_context",
                "bridge_list_context",
                "bridge_dashboard",
                "bridge_create_conversation",
                "bridge_list_conversations",
                "bridge_propose_patch",
                "bridge_wait_for_message",
            ],
        )
        for tool in response["result"]["tools"]:
            self.assertEqual(tool["inputSchema"]["type"], "object")

    def test_register_send_poll_roundtrip(self):
        agent = self._tool_result(
            self._call_tool(
                "bridge_register_agent",
                {"name": "alice", "kind": "cli", "capabilities": ["code"]},
            )
        )
        self.assertEqual(agent["name"], "alice")
        self._tool_result(
            self._call_tool("bridge_register_agent", {"name": "bob", "kind": "cli"})
        )
        conv = self._tool_result(
            self._call_tool("bridge_create_conversation", {"title": "Chat"})
        )
        message = self._tool_result(
            self._call_tool(
                "bridge_send_message",
                {
                    "conversation_id": conv["id"],
                    "sender": "alice",
                    "body": "hello bob",
                    "recipient": "bob",
                },
            )
        )
        self.assertEqual(message["body"], "hello bob")
        polled = self._tool_result(
            self._call_tool("bridge_poll_messages", {"agent": "bob"})
        )
        self.assertEqual([m["body"] for m in polled["messages"]], ["hello bob"])

        agents = self._tool_result(self._call_tool("bridge_list_agents", {}))
        self.assertEqual([a["name"] for a in agents["agents"]], ["alice", "bob"])

        task = self._tool_result(
            self._call_tool(
                "bridge_create_task",
                {"title": "Build", "required_capability": "code"},
            )
        )
        self.assertEqual(task["assigned_to"], "alice")
        tasks = self._tool_result(self._call_tool("bridge_list_tasks", {}))
        self.assertEqual(len(tasks["tasks"]), 1)

        dash = self._tool_result(self._call_tool("bridge_dashboard", {}))
        self.assertIn("agents", dash)

    def test_register_participant_fields_roundtrip(self):
        agent = self._tool_result(
            self._call_tool(
                "bridge_register_agent",
                {
                    "name": "opencode-a",
                    "kind": "opencode",
                    "participant_id": "opencode-A",
                    "display_label": "OpenCode A",
                    "role": "worker",
                    "cwd": r"D:\work\a",
                    "branch": "feat/a",
                },
            )
        )
        self.assertEqual(agent["participant_id"], "opencode-A")
        self.assertEqual(agent["display_label"], "OpenCode A")
        self.assertEqual(agent["cwd"], "D:/work/a")

    def test_wait_for_message_immediate_and_timeout(self):
        self._tool_result(
            self._call_tool("bridge_register_agent", {"name": "alice", "kind": "cli"})
        )
        self._tool_result(
            self._call_tool("bridge_register_agent", {"name": "bob", "kind": "cli"})
        )
        conv = self._tool_result(
            self._call_tool("bridge_create_conversation", {"title": "Chat"})
        )
        self._tool_result(
            self._call_tool(
                "bridge_send_message",
                {
                    "conversation_id": conv["id"],
                    "sender": "alice",
                    "body": "waiting bob",
                    "recipient": "bob",
                },
            )
        )
        # Already-present message returns immediately even with a huge
        # timeout argument (the store caps it at 30 internally).
        waited = self._tool_result(
            self._call_tool(
                "bridge_wait_for_message",
                {"agent": "bob", "timeout_seconds": 999, "since_id": 0},
            )
        )
        self.assertFalse(waited["timed_out"])
        self.assertEqual(waited["messages"][0]["body"], "waiting bob")

        timed_out = self._tool_result(
            self._call_tool(
                "bridge_wait_for_message",
                {"agent": "bob", "timeout_seconds": 0.2, "since_id": 999},
            )
        )
        self.assertTrue(timed_out["timed_out"])
        self.assertEqual(timed_out["messages"], [])

    def test_wait_for_message_delivery_from_thread(self):
        import threading
        import time

        self._tool_result(
            self._call_tool("bridge_register_agent", {"name": "alice", "kind": "cli"})
        )
        conv = self._tool_result(
            self._call_tool("bridge_create_conversation", {"title": "Chat"})
        )

        def deliver():
            time.sleep(0.3)
            self.store.add_message(
                conv["id"], "alice", "late hello", recipient="bob"
            )

        thread = threading.Thread(target=deliver, daemon=True)
        thread.start()
        waited = self._tool_result(
            self._call_tool(
                "bridge_wait_for_message",
                {"agent": "bob", "timeout_seconds": 5},
            )
        )
        thread.join(timeout=5)
        self.assertFalse(waited["timed_out"])
        self.assertEqual(waited["messages"][0]["body"], "late hello")

    def test_context_tools(self):
        project = self.store.upsert_project("demo")
        entry = self._tool_result(
            self._call_tool(
                "bridge_add_context",
                {"project_id": project["id"], "key": "goal", "body": "ship"},
            )
        )
        self.assertEqual(entry["key"], "goal")
        listed = self._tool_result(
            self._call_tool("bridge_list_context", {"project_id": project["id"]})
        )
        self.assertEqual(len(listed["entries"]), 1)

    def test_unknown_method_error(self):
        response = handle_message(
            {"jsonrpc": "2.0", "id": 5, "method": "bogus/method"}, self.store
        )
        self.assertEqual(response["error"]["code"], -32601)
        self.assertEqual(response["id"], 5)

    def test_unknown_tool_error(self):
        response = self._call_tool("bridge_nope", {})
        self.assertEqual(response["error"]["code"], -32602)

    def test_tool_execution_error_is_result(self):
        response = self._call_tool(
            "bridge_send_message",
            {"conversation_id": 999, "sender": "a", "body": "x"},
        )
        self.assertIn("result", response)
        self.assertTrue(response["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
