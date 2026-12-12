import threading
import time
import unittest
from unittest import mock

from agent_bridge import auto_talk, channels
from agent_bridge.client import BridgeClient, BridgeError
from agent_bridge.server import make_server
from agent_bridge.store import BridgeStore


def _wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


class AutoTalkStoreTests(unittest.TestCase):
    def setUp(self):
        with auto_talk._scheduled_lock:
            auto_talk._scheduled_ids.clear()
        self.store = BridgeStore(":memory:")
        self.store.register_agent(
            "agent-a", kind="opencode", participant_id="opencode-A"
        )
        self.store.register_agent(
            "agent-b", kind="opencode", participant_id="opencode-B"
        )
        self.conversation = self.store.create_conversation("Auto chat")

    def tearDown(self):
        self.store.close()

    def _send(self, sender="agent-a", body="hello"):
        return self.store.add_message(
            self.conversation["id"], sender, body, to_participant="opencode-B"
        )

    def _auto(self, **kwargs):
        return self.store.set_conversation_auto(self.conversation["id"], **kwargs)

    def test_turn_budget_delivers_then_pends_and_pauses(self):
        self._auto(auto_relay=True, max_turns=2)
        first = self._send(body="one")
        second = self._send(body="two")
        self.assertIsNone(first["approval_state"])
        self.assertIsNone(second["approval_state"])
        spent = self.store.get_conversation(self.conversation["id"])
        self.assertEqual(spent["auto_turns_used"], 2)
        self.assertFalse(spent["auto_relay"])
        self.assertEqual(spent["auto_state"], "paused")

        third = self._send(body="three")
        self.assertEqual(third["approval_state"], "pending_approval")

    def test_budget_spent_while_on_pends_and_turns_off(self):
        self._auto(auto_relay=True, max_turns=1)
        self._send()
        paused = self._auto(auto_relay=True)
        self.assertEqual(paused["auto_state"], "paused")

        held = self._send(body="over budget")
        self.assertEqual(held["approval_state"], "pending_approval")
        conversation = self.store.get_conversation(self.conversation["id"])
        self.assertFalse(conversation["auto_relay"])
        self.assertEqual(conversation["auto_turns_used"], 1)

    def test_user_messages_never_consume_a_turn(self):
        self._auto(auto_relay=True, max_turns=2)
        for index in range(3):
            sent = self._send(sender="user", body=f"user {index}")
            self.assertIsNone(sent["approval_state"])
        conversation = self.store.get_conversation(self.conversation["id"])
        self.assertEqual(conversation["auto_turns_used"], 0)
        self.assertTrue(conversation["auto_relay"])
        self.assertEqual(conversation["auto_state"], "on")

    def test_reset_turns_resumes_paused_conversation(self):
        self._auto(auto_relay=True, max_turns=1)
        self._send()
        paused = self.store.get_conversation(self.conversation["id"])
        self.assertEqual(paused["auto_state"], "paused")

        resumed = self._auto(auto_relay=True, reset_turns=True)
        self.assertEqual(resumed["auto_turns_used"], 0)
        self.assertEqual(resumed["auto_state"], "on")

        delivered = self._send(body="after reset")
        self.assertIsNone(delivered["approval_state"])
        self.assertEqual(
            self.store.get_conversation(self.conversation["id"])["auto_turns_used"], 1
        )

    def test_stop_turns_auto_off_and_keeps_counter(self):
        self._auto(auto_relay=True, max_turns=3)
        self._send()
        stopped = self.store.set_conversation_auto(
            self.conversation["id"], auto_relay=False
        )
        self.assertFalse(stopped["auto_relay"])
        self.assertEqual(stopped["auto_turns_used"], 1)
        self.assertEqual(stopped["auto_state"], "off")

        held = self._send(body="after stop")
        self.assertEqual(held["approval_state"], "pending_approval")
        self.assertEqual(
            self.store.get_conversation(self.conversation["id"])["auto_turns_used"], 1
        )

    def test_auto_state_values(self):
        fresh = self.store.get_conversation(self.conversation["id"])
        self.assertEqual(fresh["auto_state"], "off")
        self.assertEqual(fresh["max_turns"], 5)
        self.assertEqual(fresh["auto_turns_used"], 0)

        on = self._auto(auto_relay=True, max_turns=2)
        self.assertEqual(on["auto_state"], "on")

        self._auto(reset_turns=True, max_turns=1)
        self._send()
        paused = self.store.get_conversation(self.conversation["id"])
        self.assertEqual(paused["auto_state"], "paused")

        self._auto(reset_turns=True, auto_relay=False)
        off = self.store.get_conversation(self.conversation["id"])
        self.assertEqual(off["auto_state"], "off")

    def test_auto_send_defaults_off_without_env(self):
        self._auto(auto_relay=True, max_turns=5)
        with mock.patch.dict("os.environ", {}, clear=True):
            conv = self.store.get_conversation(self.conversation["id"])
            self.assertTrue(conv["auto_relay"])
            self.assertEqual(conv["auto_state"], "on")
            self.assertFalse(conv["auto_send"])
        with mock.patch.dict(
            "os.environ", {"AGENT_BRIDGE_BROWSER_AUTO_SEND": "yes"}, clear=True
        ):
            conv = self.store.get_conversation(self.conversation["id"])
            self.assertFalse(conv["auto_send"])

    def test_auto_send_on_requires_env_and_auto_relay_and_not_paused(self):
        with mock.patch.dict(
            "os.environ", {"AGENT_BRIDGE_BROWSER_AUTO_SEND": "1"}, clear=True
        ):
            off = self.store.get_conversation(self.conversation["id"])
            self.assertFalse(off["auto_send"])

            self._auto(auto_relay=True, max_turns=1)
            on = self.store.get_conversation(self.conversation["id"])
            self.assertEqual(on["auto_state"], "on")
            self.assertTrue(on["auto_send"])

            self._send(body="spend the one turn")
            paused = self.store.get_conversation(self.conversation["id"])
            self.assertEqual(paused["auto_state"], "paused")
            self.assertFalse(paused["auto_send"])

    def test_conversation_auto_budget_reports_fields(self):
        self._auto(auto_relay=True, max_turns=4)
        self._send()
        self.assertEqual(
            self.store.conversation_auto_budget(self.conversation["id"]),
            (True, 4, 1),
        )
        with self.assertRaises(KeyError):
            self.store.conversation_auto_budget(9999)

    def test_remote_propose_auto_delivers_under_budget(self):
        self._auto(auto_relay=True, max_turns=2)
        first = self.store.propose_remote_message(self.conversation["id"], "one")
        second = self.store.propose_remote_message(self.conversation["id"], "two")
        self.assertEqual(first["approval_state"], "approved")
        self.assertEqual(second["approval_state"], "approved")

        conversation = self.store.get_conversation(self.conversation["id"])
        self.assertEqual(conversation["auto_turns_used"], 2)
        self.assertEqual(conversation["auto_state"], "paused")

        third = self.store.propose_remote_message(self.conversation["id"], "three")
        self.assertEqual(third["approval_state"], "pending_approval")
        self.assertEqual(
            self.store.get_conversation(self.conversation["id"])["auto_turns_used"], 2
        )

    def test_remote_propose_keeps_auto_approve_fallback(self):
        other = self.store.create_conversation("Remote fallback")
        self.store.set_remote_settings(auto_approve=True)
        message = self.store.propose_remote_message(other["id"], "fallback")
        self.assertEqual(message["approval_state"], "approved")
        self.assertEqual(
            self.store.get_conversation(other["id"])["auto_turns_used"], 0
        )

    def test_auto_reply_schedules_once_and_posts_response(self):
        calls = []

        def fake_send(provider, prompt, **kwargs):
            calls.append((provider, prompt))
            return channels.ChannelResult("reply text", provider, "test-model", 200)

        self._auto(auto_relay=True, max_turns=5)
        message = self._send(body="hello there")
        conversation = self.store.get_conversation(self.conversation["id"])
        self.assertTrue(auto_talk.should_autoreply(conversation))

        with mock.patch.object(channels, "send_via_provider", side_effect=fake_send):
            thread = auto_talk.schedule_autoreply(
                self.store, message, conversation, "openai"
            )
            duplicate = auto_talk.schedule_autoreply(
                self.store, message, conversation, "openai"
            )
            self.assertIsNone(duplicate)
            self.assertIsNotNone(thread)
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())

        self.assertEqual(len(calls), 1)
        provider, prompt = calls[0]
        self.assertEqual(provider, "openai")
        self.assertIn("Reply as openai", prompt)
        self.assertIn("agent-a: hello there", prompt)

        responses = [
            item
            for item in self.store.list_messages(self.conversation["id"])
            if item["kind"] == "response"
        ]
        self.assertEqual(len(responses), 1)
        self.assertEqual(responses[0]["sender"], "openai")
        self.assertEqual(responses[0]["body"], "reply text")

    def test_should_autoreply_off_when_auto_relay_false(self):
        conversation = self.store.get_conversation(self.conversation["id"])
        self.assertFalse(auto_talk.should_autoreply(conversation))
        self.assertFalse(auto_talk.should_autoreply(None))

    def test_auto_reply_failure_posts_status_and_pauses(self):
        self._auto(auto_relay=True, max_turns=5)
        message = self._send(body="trigger failure")
        conversation = self.store.get_conversation(self.conversation["id"])

        def failing_send(provider, prompt, **kwargs):
            raise channels.ChannelError("network down for provider")

        with mock.patch.object(channels, "send_via_provider", side_effect=failing_send):
            thread = auto_talk.schedule_autoreply(
                self.store, message, conversation, "openai"
            )
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())

        statuses = [
            item
            for item in self.store.list_messages(self.conversation["id"])
            if item["kind"] == "status"
        ]
        self.assertEqual(len(statuses), 1)
        self.assertEqual(statuses[0]["sender"], "system")
        self.assertTrue(statuses[0]["body"].startswith("Auto reply failed:"))
        self.assertIn("network down", statuses[0]["body"])
        self.assertNotIn("Authorization", statuses[0]["body"])
        self.assertFalse(
            self.store.get_conversation(self.conversation["id"])["auto_relay"]
        )

    def test_resolve_provider(self):
        self.assertEqual(auto_talk.resolve_provider("api:openai"), "openai")
        self.assertEqual(auto_talk.resolve_provider(" API:Anthropic "), "anthropic")
        self.assertEqual(auto_talk.resolve_provider("api:gemini"), "gemini")
        self.assertIsNone(auto_talk.resolve_provider("api:bogus"))
        self.assertIsNone(auto_talk.resolve_provider("agent-b"))
        self.assertIsNone(auto_talk.resolve_provider(""))
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertIsNone(auto_talk.resolve_provider("llama.cpp"))
        with mock.patch.dict(
            "os.environ",
            {"AGENT_BRIDGE_OPENAI_BASE_URL": "http://127.0.0.1:8080/v1"},
            clear=True,
        ):
            self.assertEqual(auto_talk.resolve_provider("llama.cpp"), "openai")
            self.assertEqual(auto_talk.resolve_provider("Ollama"), "openai")
            self.assertEqual(auto_talk.resolve_provider("local"), "openai")


class AutoTalkServerTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.server, self.token = make_server(port=0, store=self.store)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        base = f"http://127.0.0.1:{int(self.server.server_address[1])}"
        self.client = BridgeClient(base, token=self.token)
        self.store.register_agent(
            "agent-a", kind="opencode", participant_id="opencode-A"
        )
        self.store.register_agent(
            "agent-b", kind="opencode", participant_id="opencode-B"
        )

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.store.close()

    def test_auto_endpoint_returns_full_conversation(self):
        conv = self.client.create_conversation("Auto endpoint")
        updated = self.client.set_conversation_auto(
            conv["id"], auto_relay=True, max_turns=4
        )
        self.assertTrue(updated["auto_relay"])
        self.assertEqual(updated["max_turns"], 4)
        self.assertEqual(updated["auto_turns_used"], 0)
        self.assertEqual(updated["auto_state"], "on")
        self.assertEqual(updated["title"], "Auto endpoint")
        self.assertEqual(updated["channel"], "shared")
        self.assertEqual(updated["id"], conv["id"])

        listed = self.client.list_conversations()["conversations"][0]
        self.assertTrue(listed["auto_relay"])
        self.assertEqual(listed["auto_state"], "on")

    def test_auto_endpoint_validation_errors(self):
        conv = self.client.create_conversation("Validation")
        bad_payloads = [
            {"max_turns": 0},
            {"max_turns": 51},
            {"max_turns": "5"},
            {"max_turns": 5.5},
            {"max_turns": True},
            {"auto_relay": "yes"},
            {"reset_turns": "yes"},
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(BridgeError) as ctx:
                    self.client.set_conversation_auto(conv["id"], **payload)
                self.assertEqual(ctx.exception.status, 400)

        with self.assertRaises(BridgeError) as ctx:
            self.client.set_conversation_auto(9999, auto_relay=True)
        self.assertEqual(ctx.exception.status, 404)

    def test_stop_endpoint_keeps_turn_counter(self):
        conv = self.client.create_conversation("Stop chat")
        self.client.set_conversation_auto(conv["id"], auto_relay=True, max_turns=3)
        sent = self.client.send_message(
            conv["id"], "agent-a", "one", to_participant="opencode-B"
        )
        self.assertIsNone(sent["approval_state"])

        stopped = self.client.stop_conversation(conv["id"])
        self.assertFalse(stopped["auto_relay"])
        self.assertEqual(stopped["auto_turns_used"], 1)
        self.assertEqual(stopped["auto_state"], "off")
        self.assertEqual(
            self.client.get_conversation(conv["id"])["auto_turns_used"], 1
        )

    def test_kickoff_endpoint_contains_id_and_max_turns(self):
        conv = self.client.create_conversation("Kickoff chat")
        self.client.set_conversation_auto(conv["id"], max_turns=7)
        body = self.client.get_kickoff_prompt(conv["id"])
        prompt = body["prompt"]
        self.assertIn(str(conv["id"]), prompt)
        self.assertIn("7", prompt)
        self.assertIn("Kickoff chat", prompt)
        self.assertIn("shared", prompt)
        self.assertIn("bridge_read_messages", prompt)
        self.assertIn("bridge_send_message", prompt)
        self.assertIn("bridge_wait_for_message", prompt)
        self.assertIn("auto_relay", prompt)
        self.assertNotIn("{", prompt)

        with self.assertRaises(BridgeError) as ctx:
            self.client.get_kickoff_prompt(9999)
        self.assertEqual(ctx.exception.status, 404)


if __name__ == "__main__":
    unittest.main()
