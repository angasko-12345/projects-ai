import threading
import unittest

from agent_bridge.client import BridgeClient, BridgeError
from agent_bridge.server import make_server
from agent_bridge.store import BridgeStore


class WebToWebStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.store.register_tab("tab:claude-1", "Claude 1", "claude.ai")
        self.store.register_tab("tab:claude-2", "Claude 2", "claude.ai")

    def tearDown(self):
        self.store.close()

    def _poll_ids(self, agent):
        return [item["id"] for item in self.store.poll_messages(agent)]

    def test_plain_exchange_auto_targets_until_budget_then_pends(self):
        conv = self.store.create_conversation(
            "Web to web",
            pair_participants=["tab:claude-1", "tab:claude-2"],
        )
        self.assertEqual(
            conv["participants"],
            [
                {"participant_id": "tab:claude-1", "display_label": "Claude 1", "role": None},
                {"participant_id": "tab:claude-2", "display_label": "Claude 2", "role": None},
            ],
        )
        cid = conv["id"]
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=4)

        first = self.store.add_message(cid, "tab:claude-1", "hello two")
        self.assertEqual(first["to_participant"], "tab:claude-2")
        self.assertEqual(first["recipient"], "tab:claude-2")
        self.assertIsNone(first["approval_state"])
        self.assertIn(first["id"], self._poll_ids("tab:claude-2"))
        self.assertNotIn(first["id"], self._poll_ids("tab:claude-1"))

        second = self.store.add_message(cid, "tab:claude-2", "hello one")
        self.assertEqual(second["to_participant"], "tab:claude-1")
        self.assertEqual(second["recipient"], "tab:claude-1")
        self.assertIsNone(second["approval_state"])

        third = self.store.add_message(cid, "tab:claude-1", "again two")
        fourth = self.store.add_message(cid, "tab:claude-2", "again one")
        self.assertEqual(third["to_participant"], "tab:claude-2")
        self.assertEqual(fourth["to_participant"], "tab:claude-1")
        spent = self.store.get_conversation(cid)
        self.assertEqual(spent["auto_turns_used"], 4)
        self.assertEqual(spent["auto_state"], "paused")

        held = self.store.add_message(cid, "tab:claude-1", "over budget")
        self.assertEqual(held["approval_state"], "pending_approval")
        self.assertEqual(held["to_participant"], "tab:claude-2")
        self.assertEqual(held["recipient"], "tab:claude-2")
        paused = self.store.get_conversation(cid)
        self.assertEqual(paused["auto_turns_used"], 4)
        self.assertEqual(paused["auto_state"], "paused")
        self.assertNotIn(held["id"], self._poll_ids("tab:claude-2"))
        pending_ids = [item["id"] for item in self.store.list_pending_relay()]
        self.assertIn(held["id"], pending_ids)

        resumed = self.store.set_conversation_auto(
            cid, auto_relay=True, reset_turns=True
        )
        self.assertEqual(resumed["auto_turns_used"], 0)
        self.assertEqual(resumed["auto_state"], "on")
        delivered = self.store.add_message(cid, "tab:claude-2", "after continue")
        self.assertIsNone(delivered["approval_state"])
        self.assertEqual(delivered["to_participant"], "tab:claude-1")
        self.assertEqual(delivered["recipient"], "tab:claude-1")
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 1)

    def test_stop_clears_auto_and_preserves_counter(self):
        conv = self.store.create_conversation(
            "Stop web",
            pair_participants=["tab:claude-1", "tab:claude-2"],
        )
        cid = conv["id"]
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=4)
        self.store.add_message(cid, "tab:claude-1", "one")
        stopped = self.store.set_conversation_auto(cid, auto_relay=False)
        self.assertFalse(stopped["auto_relay"])
        self.assertEqual(stopped["auto_turns_used"], 1)
        plain = self.store.add_message(cid, "tab:claude-1", "after stop")
        self.assertIsNone(plain["to_participant"])
        self.assertIsNone(plain["recipient"])
        self.assertIsNone(plain["approval_state"])
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 1)

    def test_three_member_round_robin(self):
        self.store.register_tab("tab:claude-3", "Claude 3", "claude.ai")
        conv = self.store.create_conversation(
            "Three tabs",
            pair_participants=["tab:claude-1", "tab:claude-2", "tab:claude-3"],
        )
        cid = conv["id"]
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=10)
        targets = []
        for sender in ("tab:claude-1", "tab:claude-2", "tab:claude-3"):
            sent = self.store.add_message(cid, sender, f"from {sender}")
            targets.append(sent["to_participant"])
            self.assertEqual(sent["recipient"], sent["to_participant"])
            self.assertIsNone(sent["approval_state"])
        self.assertEqual(
            targets, ["tab:claude-2", "tab:claude-3", "tab:claude-1"]
        )

    def test_membership_auto_join_on_first_targeted_message(self):
        conv = self.store.create_conversation("Auto join")
        cid = conv["id"]
        self.assertEqual(conv["participants"], [])
        self.store.add_message(
            cid, "tab:claude-1", "hi two", to_participant="tab:claude-2"
        )
        expected = [
            {"participant_id": "tab:claude-1", "display_label": "Claude 1", "role": None},
            {"participant_id": "tab:claude-2", "display_label": "Claude 2", "role": None},
        ]
        self.assertEqual(self.store.list_conversation_participants(cid), expected)
        self.assertEqual(self.store.get_conversation(cid)["participants"], expected)
        again = self.store.add_conversation_member(cid, "tab:claude-2")
        self.assertEqual(
            again, {"participant_id": "tab:claude-2", "display_label": "Claude 2", "role": None}
        )
        self.store.add_conversation_member(cid, "tab:claude-1")
        self.assertEqual(self.store.list_conversation_participants(cid), expected)

    def test_sender_agent_name_resolves_to_member_participant(self):
        self.store.register_agent(
            "agent-a", kind="opencode", participant_id="opencode-A"
        )
        self.store.register_agent(
            "agent-b", kind="opencode", participant_id="opencode-B"
        )
        conv = self.store.create_conversation(
            "Named agents", pair_participants=["opencode-A", "opencode-B"]
        )
        cid = conv["id"]
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=3)
        sent = self.store.add_message(cid, "agent-a", "plain from name")
        self.assertEqual(sent["to_participant"], "opencode-B")
        self.assertEqual(sent["recipient"], "agent-b")

    def test_user_plain_send_broadcasts_when_kickoff_first_off_by_default(self):
        conv = self.store.create_conversation(
            "User plain",
            pair_participants=["tab:claude-1", "tab:claude-2"],
        )
        self.assertFalse(conv["kickoff_first"])
        cid = conv["id"]
        stored = self.store.set_conversation_auto(
            cid, auto_relay=True, max_turns=4
        )
        self.assertFalse(stored["kickoff_first"])
        self.assertFalse(self.store.get_conversation(cid)["kickoff_first"])
        sent = self.store.add_message(cid, "user", "broadcast please")
        self.assertIsNone(sent["to_participant"])
        self.assertIsNone(sent["recipient"])
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 0)
        self.assertEqual(len(self.store.list_conversation_participants(cid)), 2)

    def test_user_kickoff_first_targets_first_member_without_consuming_turn(self):
        conv = self.store.create_conversation(
            "User kickoff",
            pair_participants=["tab:claude-1", "tab:claude-2"],
        )
        cid = conv["id"]
        stored = self.store.set_conversation_auto(
            cid, auto_relay=True, max_turns=5, kickoff_first=True
        )
        self.assertTrue(stored["kickoff_first"])
        sent = self.store.add_message(cid, "user", "hello first")
        self.assertEqual(sent["to_participant"], "tab:claude-1")
        self.assertEqual(sent["recipient"], "tab:claude-1")
        self.assertIsNone(sent["approval_state"])
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 0)
        self.assertIn(sent["id"], self._poll_ids("tab:claude-1"))
        self.assertNotIn(sent["id"], self._poll_ids("tab:claude-2"))

    def test_user_kickoff_first_second_send_targets_same_starter(self):
        conv = self.store.create_conversation(
            "User kickoff twice",
            pair_participants=["tab:claude-1", "tab:claude-2"],
        )
        cid = conv["id"]
        self.store.set_conversation_auto(
            cid, auto_relay=True, max_turns=5, kickoff_first=True
        )
        first = self.store.add_message(cid, "user", "first prompt")
        second = self.store.add_message(cid, "user", "second prompt")
        self.assertEqual(first["to_participant"], "tab:claude-1")
        self.assertEqual(second["to_participant"], "tab:claude-1")
        self.assertEqual(second["recipient"], "tab:claude-1")
        self.assertIsNone(second["approval_state"])
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 0)

    def test_user_plain_send_broadcasts_when_auto_off_with_kickoff_first(self):
        conv = self.store.create_conversation(
            "User plain auto off",
            pair_participants=["tab:claude-1", "tab:claude-2"],
        )
        cid = conv["id"]
        stored = self.store.set_conversation_auto(
            cid, auto_relay=False, max_turns=5, kickoff_first=True
        )
        self.assertTrue(stored["kickoff_first"])
        self.assertFalse(stored["auto_relay"])
        sent = self.store.add_message(cid, "user", "broadcast please")
        self.assertIsNone(sent["to_participant"])
        self.assertIsNone(sent["recipient"])
        self.assertIsNone(sent["approval_state"])
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 0)

    def test_user_explicit_recipient_unchanged_by_kickoff_first(self):
        conv = self.store.create_conversation(
            "User explicit",
            pair_participants=["tab:claude-1", "tab:claude-2"],
        )
        cid = conv["id"]
        self.store.set_conversation_auto(
            cid, auto_relay=True, max_turns=5, kickoff_first=True
        )
        sent = self.store.add_message(
            cid, "user", "for two", recipient="tab:claude-2"
        )
        self.assertIsNone(sent["to_participant"])
        self.assertEqual(sent["recipient"], "tab:claude-2")
        self.assertIsNone(sent["approval_state"])
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 0)

    def test_kickoff_then_first_member_reply_auto_targets_second(self):
        conv = self.store.create_conversation(
            "Kickoff loop",
            pair_participants=["tab:claude-1", "tab:claude-2"],
        )
        cid = conv["id"]
        self.store.set_conversation_auto(
            cid, auto_relay=True, max_turns=5, kickoff_first=True
        )
        kickoff = self.store.add_message(cid, "user", "hello first")
        self.assertEqual(kickoff["to_participant"], "tab:claude-1")
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 0)
        reply = self.store.add_message(cid, "tab:claude-1", "reply for two")
        self.assertEqual(reply["to_participant"], "tab:claude-2")
        self.assertEqual(reply["recipient"], "tab:claude-2")
        self.assertIsNone(reply["approval_state"])
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 1)
        self.assertIn(reply["id"], self._poll_ids("tab:claude-2"))
        self.assertNotIn(reply["id"], self._poll_ids("tab:claude-1"))

    def test_non_member_sender_broadcasts_then_joins(self):
        self.store.register_tab("tab:claude-3", "Claude 3", "claude.ai")
        conv = self.store.create_conversation(
            "Outsider",
            pair_participants=["tab:claude-1", "tab:claude-2"],
        )
        cid = conv["id"]
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=4)
        sent = self.store.add_message(cid, "tab:claude-3", "crashing in")
        self.assertIsNone(sent["to_participant"])
        self.assertIsNone(sent["recipient"])
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 0)
        self.assertEqual(
            [
                entry["participant_id"]
                for entry in self.store.list_conversation_participants(cid)
            ],
            ["tab:claude-1", "tab:claude-2", "tab:claude-3"],
        )

    def test_poll_matches_to_participant_beyond_recipient(self):
        conv = self.store.create_conversation(
            "Poll participant",
            pair_participants=["tab:claude-1", "tab:claude-2"],
        )
        cid = conv["id"]
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=5)
        sent = self.store.add_message(
            cid,
            "tab:claude-1",
            "targeted",
            recipient="someone-else",
            to_participant="tab:claude-2",
        )
        # F3: a stored target owns delivery, so the caller recipient string
        # is overwritten with the target agent name (here the tab id itself).
        self.assertEqual(sent["recipient"], "tab:claude-2")
        self.assertIn(sent["id"], self._poll_ids("tab:claude-2"))
        self.assertNotIn(sent["id"], self._poll_ids("tab:claude-1"))

    def test_pair_participants_must_be_registered(self):
        with self.assertRaises(ValueError):
            self.store.create_conversation(
                "Ghost pair", pair_participants=["tab:claude-1", "tab:ghost"]
            )
        with self.assertRaises(ValueError):
            self.store.create_conversation(
                "Bad pair", pair_participants="tab:claude-1"
            )
        self.assertEqual(self.store.list_conversations(), [])

    def test_register_tab_validation_and_upsert(self):
        for bad in ("claude-1", "tab:", "tab:Bad", "tab:-bad", "tab:bad_one"):
            with self.subTest(participant_id=bad):
                with self.assertRaises(ValueError):
                    self.store.register_tab(bad, "Bad", "claude.ai")
        updated = self.store.register_tab(
            "tab:claude-1", "Claude Uno", "chatgpt.com"
        )
        self.assertEqual(updated["name"], "tab:claude-1")
        self.assertEqual(updated["participant_id"], "tab:claude-1")
        self.assertEqual(updated["kind"], "browser")
        self.assertEqual(updated["display_label"], "Claude Uno")
        self.assertEqual(updated["capabilities"], ["chatgpt.com"])
        fallback = self.store.register_tab("tab:no-label")
        self.assertEqual(fallback["display_label"], "tab:no-label")
        self.assertEqual(fallback["capabilities"], [])


class WebToWebServerTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.server, self.token = make_server(port=0, store=self.store)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        base = f"http://127.0.0.1:{int(self.server.server_address[1])}"
        self.client = BridgeClient(base, token=self.token)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.store.close()

    def test_tabs_register_http_and_validation(self):
        agent = self.client.register_tab("tab:claude-1", "Claude 1", "claude.ai")
        self.assertEqual(agent["participant_id"], "tab:claude-1")
        self.assertEqual(agent["name"], "tab:claude-1")
        self.assertEqual(agent["kind"], "browser")
        self.assertEqual(agent["display_label"], "Claude 1")
        self.assertEqual(agent["capabilities"], ["claude.ai"])

        updated = self.client.register_tab(
            "tab:claude-1", "Claude Uno", "claude.ai"
        )
        self.assertEqual(updated["display_label"], "Claude Uno")

        for bad in ("bad-id", "tab:Bad_One", "tab:-bad"):
            with self.subTest(participant_id=bad):
                with self.assertRaises(BridgeError) as ctx:
                    self.client.register_tab(bad, "Bad", "claude.ai")
                self.assertEqual(ctx.exception.status, 400)

    def test_create_with_pair_participants_http(self):
        self.client.register_tab("tab:claude-1", "Claude 1", "claude.ai")
        self.client.register_tab("tab:claude-2", "Claude 2", "claude.ai")
        conv = self.client.create_conversation(
            "HTTP pair",
            pair_participants=["tab:claude-1", "tab:claude-2"],
        )
        expected = [
            {"participant_id": "tab:claude-1", "display_label": "Claude 1", "role": None},
            {"participant_id": "tab:claude-2", "display_label": "Claude 2", "role": None},
        ]
        self.assertEqual(conv["participants"], expected)
        self.assertEqual(
            self.client.get_conversation(conv["id"])["participants"], expected
        )
        listed = self.client.list_conversations()["conversations"]
        self.assertEqual(listed[0]["participants"], expected)

        with self.assertRaises(BridgeError) as ctx:
            self.client.create_conversation(
                "Ghost pair", pair_participants=["tab:ghost"]
            )
        self.assertEqual(ctx.exception.status, 400)

    def test_kickoff_first_auto_endpoint_http(self):
        self.client.register_tab("tab:claude-1", "Claude 1", "claude.ai")
        self.client.register_tab("tab:claude-2", "Claude 2", "claude.ai")
        conv = self.client.create_conversation(
            "HTTP kickoff first",
            pair_participants=["tab:claude-1", "tab:claude-2"],
        )
        self.assertFalse(conv["kickoff_first"])
        cid = conv["id"]
        updated = self.client.set_conversation_auto(
            cid, auto_relay=True, max_turns=5, kickoff_first=True
        )
        self.assertTrue(updated["kickoff_first"])
        self.assertTrue(updated["auto_relay"])
        self.assertEqual(updated["max_turns"], 5)
        self.assertTrue(self.client.get_conversation(cid)["kickoff_first"])
        listed = self.client.list_conversations()["conversations"]
        self.assertTrue(listed[0]["kickoff_first"])

        with self.assertRaises(BridgeError) as ctx:
            self.client.set_conversation_auto(cid, kickoff_first="yes")
        self.assertEqual(ctx.exception.status, 400)

        sent = self.client.send_message(cid, "user", "hello first")
        self.assertEqual(sent["to_participant"], "tab:claude-1")
        self.assertEqual(sent["recipient"], "tab:claude-1")
        self.assertIsNone(sent["approval_state"])
        self.assertEqual(
            self.client.get_conversation(cid)["auto_turns_used"], 0
        )

    def test_delete_conversation_http(self):
        conv = self.client.create_conversation("Delete HTTP")
        cid = conv["id"]
        self.client.set_conversation_auto(cid, auto_relay=True, max_turns=5)
        deleted = self.client.delete_conversation(cid)
        self.assertEqual(deleted["status"], "deleted")
        self.assertFalse(deleted["auto_relay"])
        self.assertEqual(self.client.get_conversation(cid)["status"], "deleted")
        open_ids = [
            item["id"]
            for item in self.client.list_conversations(status="open")["conversations"]
        ]
        self.assertNotIn(cid, open_ids)

        with self.assertRaises(BridgeError) as ctx:
            self.client.delete_conversation(9999)
        self.assertEqual(ctx.exception.status, 404)

    def test_http_exchange_poll_and_stop(self):
        self.client.register_tab("tab:claude-1", "Claude 1", "claude.ai")
        self.client.register_tab("tab:claude-2", "Claude 2", "claude.ai")
        conv = self.client.create_conversation(
            "HTTP exchange",
            pair_participants=["tab:claude-1", "tab:claude-2"],
        )
        cid = conv["id"]
        self.client.set_conversation_auto(cid, auto_relay=True, max_turns=4)
        sent = self.client.send_message(cid, "tab:claude-1", "hello two")
        self.assertEqual(sent["to_participant"], "tab:claude-2")
        self.assertEqual(sent["recipient"], "tab:claude-2")

        polled_two = [item["id"] for item in self.client.poll("tab:claude-2")["messages"]]
        polled_one = [item["id"] for item in self.client.poll("tab:claude-1")["messages"]]
        self.assertIn(sent["id"], polled_two)
        self.assertNotIn(sent["id"], polled_one)

        stopped = self.client.stop_conversation(cid)
        self.assertFalse(stopped["auto_relay"])
        self.assertEqual(stopped["auto_turns_used"], 1)
        self.assertEqual(
            stopped["participants"],
            [
                {"participant_id": "tab:claude-1", "display_label": "Claude 1", "role": None},
                {"participant_id": "tab:claude-2", "display_label": "Claude 2", "role": None},
            ],
        )


if __name__ == "__main__":
    unittest.main()
