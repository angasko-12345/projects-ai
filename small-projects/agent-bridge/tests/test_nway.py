import tempfile
import threading
import unittest
from pathlib import Path

from agent_bridge.client import BridgeClient, BridgeError
from agent_bridge.routing import (
    mention_target,
    next_hub_target,
    validate_role,
    validate_routing_mode,
)
from agent_bridge.server import make_server
from agent_bridge.store import SCHEMA_VERSION, BridgeStore


class NwayStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.store.register_tab("tab:claude-1", "Claude 1", "claude.ai")
        self.store.register_tab("tab:claude-2", "Claude 2", "claude.ai")
        self.store.register_tab("tab:claude-3", "Claude 3", "claude.ai")
        self.store.register_tab("tab:claude-4", "Claude 4", "claude.ai")
        self.store.register_tab("tab:claude-5", "Claude 5", "claude.ai")
        self.store.register_tab("tab:claude-6", "Claude 6", "claude.ai")
        self.store.register_tab("tab:judge-1", "Judge", "claude.ai")

    def tearDown(self):
        self.store.close()

    def _poll_ids(self, agent):
        return [item["id"] for item in self.store.poll_messages(agent)]

    def _three_member(self, title="Three", **kwargs):
        return self.store.create_conversation(
            title,
            pair_participants=[
                "tab:claude-1",
                "tab:claude-2",
                "tab:claude-3",
            ],
            **kwargs,
        )

    def test_schema_v6_present(self):
        self.assertEqual(SCHEMA_VERSION, 8)
        conv_cols = {
            row[1]
            for row in self.store.connection.execute(
                "PRAGMA table_info(conversations)"
            ).fetchall()
        }
        self.assertIn("routing_mode", conv_cols)
        self.assertIn("judge_participant", conv_cols)
        part_cols = {
            row[1]
            for row in self.store.connection.execute(
                "PRAGMA table_info(conversation_participants)"
            ).fetchall()
        }
        self.assertIn("role", part_cols)
        conv = self.store.create_conversation("Defaults")
        self.assertEqual(conv["routing_mode"], "round_robin")
        self.assertIsNone(conv["judge_participant"])

    def test_schema_v6_reopen_file_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "bridge.db"
            store = BridgeStore(db_path)
            store.register_tab("tab:claude-1", "Claude 1", "claude.ai")
            store.close()
            reopened = BridgeStore(db_path)
            try:
                rows = reopened.connection.execute(
                    "SELECT version FROM schema_migrations ORDER BY version"
                ).fetchall()
                self.assertEqual([int(r[0]) for r in rows], [1, 2, 3, 4, 5, 6, 7, 8])
            finally:
                reopened.close()

    def test_routing_and_role_validation_errors(self):
        self.assertEqual(validate_routing_mode(" Mention "), "mention")
        self.assertEqual(validate_routing_mode("JUDGE"), "judge")
        with self.assertRaises(ValueError):
            validate_routing_mode("bogus")
        with self.assertRaises(ValueError):
            validate_routing_mode("")
        self.assertEqual(validate_role(" Critic "), "critic")
        self.assertIsNone(validate_role(None))
        with self.assertRaises(ValueError):
            validate_role("boss")
        with self.assertRaises(ValueError):
            validate_role("")
        conv = self._three_member()
        with self.assertRaises(ValueError):
            self.store.set_conversation_routing(conv["id"], routing_mode="bogus")
        with self.assertRaises(ValueError):
            self.store.create_conversation("Bad mode", routing_mode="bogus")
        with self.assertRaises(KeyError):
            self.store.set_conversation_routing(9999, routing_mode="mention")

    def test_leaf_mention_and_hub_helpers(self):
        members = [("tab:claude-1", "Claude 1"), ("tab:claude-2", "Claude 2")]
        self.assertEqual(mention_target("@claude 2 hi", members), "tab:claude-2")
        self.assertIsNone(mention_target("no mention here", members))
        self.assertIsNone(mention_target("@Claude 20 hi", members))
        self.assertEqual(
            next_hub_target(["a", "b", "c"], "b"), "a"
        )
        self.assertEqual(next_hub_target(["a", "b", "c"], "a"), "b")
        self.assertEqual(next_hub_target(["a", "b", "c"], "c"), "a")
        self.assertIsNone(next_hub_target([], "a"))
        self.assertIsNone(next_hub_target(["a"], "a"))

    def test_mention_mode_hub_both_directions(self):
        conv = self._three_member("Mention hub", routing_mode="mention")
        cid = conv["id"]
        self.assertEqual(conv["routing_mode"], "mention")
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=10)

        from_two = self.store.add_message(cid, "tab:claude-2", "hello hub")
        self.assertEqual(from_two["to_participant"], "tab:claude-1")
        self.assertEqual(from_two["recipient"], "tab:claude-1")
        self.assertIsNone(from_two["approval_state"])
        self.assertEqual(from_two["body"], "[Claude 2]: hello hub")

        from_hub = self.store.add_message(cid, "tab:claude-1", "hub replies")
        self.assertEqual(from_hub["to_participant"], "tab:claude-2")
        self.assertEqual(from_hub["recipient"], "tab:claude-2")
        self.assertIsNone(from_hub["approval_state"])

        from_three = self.store.add_message(cid, "tab:claude-3", "me too")
        self.assertEqual(from_three["to_participant"], "tab:claude-1")
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 3)

    def test_mention_override_in_mention_mode(self):
        conv = self._three_member("Mention override", routing_mode="mention")
        cid = conv["id"]
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=10)
        sent = self.store.add_message(cid, "tab:claude-2", "@CLAUDE 3 please look")
        self.assertEqual(sent["to_participant"], "tab:claude-3")
        self.assertEqual(sent["recipient"], "tab:claude-3")
        self.assertIsNone(sent["approval_state"])

    def test_mention_override_in_round_robin(self):
        conv = self._three_member("RR mention")
        cid = conv["id"]
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=10)
        sent = self.store.add_message(cid, "tab:claude-1", "@Claude 3 hi")
        self.assertEqual(sent["to_participant"], "tab:claude-3")
        self.assertEqual(sent["recipient"], "tab:claude-3")

    def test_explicit_to_participant_beats_mention(self):
        conv = self._three_member("Explicit wins", routing_mode="mention")
        cid = conv["id"]
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=10)
        sent = self.store.add_message(
            cid,
            "tab:claude-2",
            "@Claude 3 hi",
            to_participant="tab:claude-1",
        )
        self.assertEqual(sent["to_participant"], "tab:claude-1")
        self.assertEqual(sent["recipient"], "tab:claude-1")

    def test_judge_member_broadcast_no_consumption_and_judge_consumes(self):
        conv = self.store.create_conversation(
            "Judge chat",
            pair_participants=[
                "tab:claude-1",
                "tab:claude-2",
                "tab:judge-1",
            ],
            routing_mode="judge",
            judge_participant="tab:judge-1",
        )
        cid = conv["id"]
        self.assertEqual(conv["routing_mode"], "judge")
        self.assertEqual(conv["judge_participant"], "tab:judge-1")
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=10)

        first = self.store.add_message(cid, "tab:claude-1", "parallel one")
        self.assertIsNone(first["to_participant"])
        self.assertEqual(first["recipient"], "*")
        self.assertIsNone(first["approval_state"])
        self.assertEqual(first["body"], "[Claude 1]: parallel one")
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 0)
        self.assertIn(first["id"], self._poll_ids("tab:claude-2"))
        self.assertIn(first["id"], self._poll_ids("tab:judge-1"))
        self.assertNotIn(first["id"], self._poll_ids("tab:claude-1"))

        second = self.store.add_message(cid, "tab:claude-2", "parallel two")
        self.assertIsNone(second["to_participant"])
        self.assertEqual(second["recipient"], "*")
        self.assertIsNone(second["approval_state"])
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 0)
        self.assertIn(second["id"], self._poll_ids("tab:claude-1"))
        self.assertIn(second["id"], self._poll_ids("tab:judge-1"))

        synthesis = self.store.add_message(cid, "tab:judge-1", "synthesis")
        self.assertIsNone(synthesis["to_participant"])
        self.assertEqual(synthesis["recipient"], "*")
        self.assertIsNone(synthesis["approval_state"])
        self.assertEqual(synthesis["body"], "[Judge]: synthesis")
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 1)
        self.assertIn(synthesis["id"], self._poll_ids("tab:claude-1"))
        self.assertIn(synthesis["id"], self._poll_ids("tab:claude-2"))
        self.assertNotIn(synthesis["id"], self._poll_ids("tab:judge-1"))

    def test_judge_mode_requires_judge_participant(self):
        conv = self._three_member("Needs judge")
        cid = conv["id"]
        with self.assertRaises(ValueError):
            self.store.set_conversation_routing(cid, routing_mode="judge")
        with self.assertRaises(ValueError):
            self.store.set_conversation_routing(
                cid, routing_mode="judge", judge_participant=None
            )
        with self.assertRaises(ValueError):
            self.store.create_conversation("Bad judge", routing_mode="judge")
        with self.assertRaises(ValueError):
            self.store.set_conversation_routing(
                cid, routing_mode="judge", judge_participant="tab:ghost"
            )
        # Registered but not a member: error, no auto-add.
        with self.assertRaises(ValueError):
            self.store.set_conversation_routing(
                cid, routing_mode="judge", judge_participant="tab:judge-1"
            )
        self.assertEqual(
            [
                entry["participant_id"]
                for entry in self.store.list_conversation_participants(cid)
            ],
            ["tab:claude-1", "tab:claude-2", "tab:claude-3"],
        )

    def test_routing_keeps_judge_unless_explicitly_cleared(self):
        conv = self.store.create_conversation(
            "Judge keep",
            pair_participants=[
                "tab:claude-1",
                "tab:claude-2",
                "tab:judge-1",
            ],
            routing_mode="judge",
            judge_participant="tab:judge-1",
        )
        cid = conv["id"]
        switched = self.store.set_conversation_routing(
            cid, routing_mode="mention"
        )
        self.assertEqual(switched["routing_mode"], "mention")
        self.assertEqual(switched["judge_participant"], "tab:judge-1")
        cleared = self.store.set_conversation_routing(
            cid, judge_participant=None
        )
        self.assertIsNone(cleared["judge_participant"])
        self.assertEqual(cleared["routing_mode"], "mention")

    def test_prefix_three_member_and_not_two_member_round_robin(self):
        three = self._three_member("Prefix three")
        three_id = three["id"]
        self.store.set_conversation_auto(
            three_id, auto_relay=True, max_turns=10
        )
        sent = self.store.add_message(three_id, "tab:claude-1", "from one")
        self.assertEqual(sent["to_participant"], "tab:claude-2")
        self.assertEqual(sent["body"], "[Claude 1]: from one")

        already = self.store.add_message(
            three_id, "tab:claude-1", "[Claude 1]: already prefixed"
        )
        self.assertEqual(already["body"], "[Claude 1]: already prefixed")

        two = self.store.create_conversation(
            "Prefix two",
            pair_participants=["tab:claude-1", "tab:claude-2"],
        )
        two_id = two["id"]
        self.store.set_conversation_auto(two_id, auto_relay=True, max_turns=10)
        plain = self.store.add_message(two_id, "tab:claude-1", "plain two")
        self.assertEqual(plain["to_participant"], "tab:claude-2")
        self.assertEqual(plain["body"], "plain two")

    def test_roles_set_clear_and_invalid(self):
        conv = self._three_member("Roles")
        cid = conv["id"]
        self.assertEqual(
            [entry["role"] for entry in conv["participants"]],
            [None, None, None],
        )
        updated = self.store.set_participant_role(
            cid, "tab:claude-2", "critic"
        )
        by_id = {entry["participant_id"]: entry for entry in updated}
        self.assertEqual(by_id["tab:claude-2"]["role"], "critic")
        self.assertIsNone(by_id["tab:claude-1"]["role"])
        fetched = self.store.get_conversation(cid)
        roles = {
            entry["participant_id"]: entry["role"]
            for entry in fetched["participants"]
        }
        self.assertEqual(roles["tab:claude-2"], "critic")

        cleared = self.store.set_participant_role(cid, "tab:claude-2", None)
        cleared_roles = {
            entry["participant_id"]: entry["role"] for entry in cleared
        }
        self.assertIsNone(cleared_roles["tab:claude-2"])

        with self.assertRaises(ValueError):
            self.store.set_participant_role(cid, "tab:claude-2", "boss")
        with self.assertRaises(ValueError):
            self.store.set_participant_role(cid, "tab:claude-4", "coder")
        with self.assertRaises(KeyError):
            self.store.set_participant_role(9999, "tab:claude-2", "coder")

    def test_member_roles_at_create_and_add_member_role(self):
        conv = self.store.create_conversation(
            "Role create",
            pair_participants=["tab:claude-1", "tab:claude-2"],
            member_roles={
                "tab:claude-1": "architect",
                "tab:claude-2": "coder",
            },
        )
        roles = {
            entry["participant_id"]: entry["role"]
            for entry in conv["participants"]
        }
        self.assertEqual(roles["tab:claude-1"], "architect")
        self.assertEqual(roles["tab:claude-2"], "coder")

        added = self.store.add_conversation_member(
            conv["id"], "tab:claude-3", role="fact_checker"
        )
        self.assertEqual(added["role"], "fact_checker")
        self.assertEqual(added["display_label"], "Claude 3")

        with self.assertRaises(ValueError):
            self.store.add_conversation_member(
                conv["id"], "tab:claude-4", role="boss"
            )
        with self.assertRaises(ValueError):
            self.store.create_conversation(
                "Bad member role",
                pair_participants=["tab:claude-1", "tab:claude-2"],
                member_roles={"tab:claude-1": "boss"},
            )
        with self.assertRaises(ValueError):
            self.store.create_conversation(
                "Unknown member role",
                pair_participants=["tab:claude-1", "tab:claude-2"],
                member_roles={"tab:claude-4": "critic"},
            )

    def test_pair_participants_over_five_rejected(self):
        six = [
            "tab:claude-1",
            "tab:claude-2",
            "tab:claude-3",
            "tab:claude-4",
            "tab:claude-5",
            "tab:claude-6",
        ]
        with self.assertRaises(ValueError):
            self.store.create_conversation("Too many", pair_participants=six)
        self.assertEqual(self.store.list_conversations(), [])
        five = self.store.create_conversation(
            "Five ok", pair_participants=six[:5]
        )
        self.assertEqual(len(five["participants"]), 5)


class NwayServerTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.server, self.token = make_server(port=0, store=self.store)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        base = f"http://127.0.0.1:{int(self.server.server_address[1])}"
        self.client = BridgeClient(base, token=self.token)
        self.client.register_tab("tab:claude-1", "Claude 1", "claude.ai")
        self.client.register_tab("tab:claude-2", "Claude 2", "claude.ai")
        self.client.register_tab("tab:claude-3", "Claude 3", "claude.ai")
        self.client.register_tab("tab:judge-1", "Judge", "claude.ai")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.store.close()

    def test_http_routing_and_role_roundtrip(self):
        conv = self.client.create_conversation(
            "HTTP nway",
            pair_participants=[
                "tab:claude-1",
                "tab:claude-2",
                "tab:judge-1",
            ],
            routing_mode="mention",
            member_roles={"tab:claude-1": "architect"},
        )
        cid = conv["id"]
        self.assertEqual(conv["routing_mode"], "mention")
        self.assertIsNone(conv["judge_participant"])
        roles = {
            entry["participant_id"]: entry["role"]
            for entry in conv["participants"]
        }
        self.assertEqual(roles["tab:claude-1"], "architect")

        updated = self.client.set_conversation_routing(
            cid, routing_mode="judge", judge_participant="tab:judge-1"
        )
        self.assertEqual(updated["routing_mode"], "judge")
        self.assertEqual(updated["judge_participant"], "tab:judge-1")
        self.assertEqual(len(updated["participants"]), 3)

        participants = self.client.set_participant_role(
            cid, "tab:claude-2", "critic"
        )
        self.assertIsInstance(participants, list)
        by_id = {entry["participant_id"]: entry for entry in participants}
        self.assertEqual(by_id["tab:claude-2"]["role"], "critic")
        self.assertEqual(by_id["tab:claude-2"]["display_label"], "Claude 2")

        cleared = self.client.set_participant_role(cid, "tab:claude-2", None)
        cleared_by_id = {entry["participant_id"]: entry for entry in cleared}
        self.assertIsNone(cleared_by_id["tab:claude-2"]["role"])

        prompt = self.client.get_kickoff_prompt(cid)["prompt"]
        self.assertIn("Routing mode: judge", prompt)
        self.assertIn("tab:judge-1", prompt)
        self.assertIn("Claude 1", prompt)
        self.assertIn("architect", prompt)

    def test_http_routing_validation_errors(self):
        conv = self.client.create_conversation(
            "HTTP validation",
            pair_participants=["tab:claude-1", "tab:claude-2"],
        )
        cid = conv["id"]
        with self.assertRaises(BridgeError) as ctx:
            self.client.set_conversation_routing(cid, routing_mode="bogus")
        self.assertEqual(ctx.exception.status, 400)

        with self.assertRaises(BridgeError) as ctx:
            self.client.set_conversation_routing(cid, routing_mode="judge")
        self.assertEqual(ctx.exception.status, 400)

        with self.assertRaises(BridgeError) as ctx:
            self.client.set_participant_role(cid, "tab:claude-1", "boss")
        self.assertEqual(ctx.exception.status, 400)

        with self.assertRaises(BridgeError) as ctx:
            self.client.set_conversation_routing(
                9999, routing_mode="mention"
            )
        self.assertEqual(ctx.exception.status, 404)


if __name__ == "__main__":
    unittest.main()
