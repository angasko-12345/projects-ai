import threading
import unittest

from agent_bridge.client import BridgeClient, BridgeError
from agent_bridge.routing import is_done_sentinel, validate_routing_mode
from agent_bridge.server import make_server
from agent_bridge.store import BridgeStore


class ConsensusStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.store.register_tab("tab:claude-1", "Claude 1", "claude.ai")
        self.store.register_tab("tab:claude-2", "Claude 2", "claude.ai")
        self.store.register_tab("tab:claude-3", "Claude 3", "claude.ai")
        self.store.register_tab("tab:judge-1", "Judge", "claude.ai")

    def tearDown(self):
        self.store.close()

    def _consensus(self, title="Consensus", auto=True):
        conv = self.store.create_conversation(
            title,
            channel="consensus-chan",
            pair_participants=[
                "tab:claude-1",
                "tab:claude-2",
                "tab:judge-1",
            ],
            routing_mode="consensus",
            judge_participant="tab:judge-1",
            max_turns=10,
        )
        if auto:
            self.store.set_conversation_auto(
                conv["id"], auto_relay=True, max_turns=10
            )
        return conv

    def test_consensus_validation_requires_judge(self):
        self.assertEqual(validate_routing_mode(" Consensus "), "consensus")
        self.assertTrue(is_done_sentinel("[DONE]"))
        self.assertTrue(is_done_sentinel("  [DONE] nothing more"))
        self.assertTrue(is_done_sentinel("[Claude 1]: [DONE]"))
        self.assertFalse(is_done_sentinel("[done]"))
        self.assertFalse(is_done_sentinel("almost [DONE]"))

        with self.assertRaises(ValueError):
            self.store.create_conversation(
                "No judge",
                pair_participants=["tab:claude-1", "tab:claude-2"],
                routing_mode="consensus",
            )
        with self.assertRaises(ValueError):
            self.store.create_conversation(
                "Judge not member",
                pair_participants=["tab:claude-1", "tab:claude-2"],
                routing_mode="consensus",
                judge_participant="tab:judge-1",
            )

        conv = self.store.create_conversation(
            "Round robin start",
            pair_participants=["tab:claude-1", "tab:claude-2"],
        )
        cid = conv["id"]
        with self.assertRaises(ValueError):
            self.store.set_conversation_routing(
                cid, routing_mode="consensus"
            )
        self.store.add_conversation_member(cid, "tab:judge-1")
        updated = self.store.set_conversation_routing(
            cid, routing_mode="consensus", judge_participant="tab:judge-1"
        )
        self.assertEqual(updated["routing_mode"], "consensus")
        self.assertEqual(updated["judge_participant"], "tab:judge-1")
        with self.assertRaises(KeyError):
            self.store.set_conversation_routing(
                9999, routing_mode="consensus", judge_participant="tab:judge-1"
            )

    def test_member_broadcasts_free_and_sentinel_tracking(self):
        conv = self._consensus()
        cid = conv["id"]

        plain = self.store.add_message(cid, "tab:claude-1", "parallel one")
        self.assertEqual(plain["recipient"], "*")
        self.assertIsNone(plain["to_participant"])
        self.assertIsNone(plain["approval_state"])
        self.assertEqual(plain["body"], "[Claude 1]: parallel one")
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 0)
        self.assertFalse(self.store.consensus_complete(cid))

        lower = self.store.add_message(cid, "tab:claude-1", "[done]")
        self.assertEqual(lower["recipient"], "*")
        self.assertEqual(lower["body"], "[Claude 1]: [done]")
        self.assertFalse(self.store.consensus_complete(cid))

        vote_two = self.store.add_message(cid, "tab:claude-2", "[DONE]")
        self.assertEqual(vote_two["recipient"], "*")
        self.assertIsNone(vote_two["approval_state"])
        self.assertEqual(vote_two["body"], "[Claude 2]: [DONE]")
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 0)
        self.assertFalse(self.store.consensus_complete(cid))

        vote_one = self.store.add_message(
            cid, "tab:claude-1", "[DONE] nothing more"
        )
        self.assertEqual(vote_one["body"], "[Claude 1]: [DONE] nothing more")
        self.assertTrue(self.store.consensus_complete(cid))

    def test_judge_before_completion_consumes_like_judge_mode(self):
        conv = self._consensus("Early judge")
        cid = conv["id"]
        early = self.store.add_message(cid, "tab:judge-1", "early note")
        self.assertEqual(early["recipient"], "*")
        self.assertIsNone(early["approval_state"])
        self.assertEqual(early["body"], "[Judge]: early note")
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 1)
        self.assertFalse(self.store.consensus_complete(cid))

    def test_late_reply_pends_and_synthesis_stops_auto(self):
        conv = self._consensus("Close out")
        cid = conv["id"]
        self.store.add_message(cid, "tab:claude-1", "[DONE]")
        self.store.add_message(cid, "tab:claude-2", "[DONE]")
        self.assertTrue(self.store.consensus_complete(cid))

        late = self.store.add_message(cid, "tab:claude-1", "late thought")
        self.assertEqual(late["approval_state"], "pending_approval")
        self.assertEqual(late["recipient"], "*")
        self.assertIsNone(late["to_participant"])
        self.assertEqual(late["body"], "late thought")
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 0)

        synthesis = self.store.add_message(
            cid, "tab:judge-1", "final synthesis"
        )
        self.assertEqual(synthesis["recipient"], "*")
        self.assertIsNone(synthesis["approval_state"])
        self.assertEqual(synthesis["body"], "[Judge]: final synthesis")
        after = self.store.get_conversation(cid)
        self.assertEqual(after["auto_turns_used"], 1)
        self.assertFalse(after["auto_relay"])
        self.assertEqual(after["auto_state"], "off")

        after_synthesis = self.store.add_message(
            cid, "tab:claude-2", "too late"
        )
        self.assertEqual(
            after_synthesis["approval_state"], "pending_approval"
        )
        self.assertEqual(
            self.store.get_conversation(cid)["auto_turns_used"], 1
        )

    def test_votes_reset_and_activation_reset(self):
        conv = self._consensus("Resettable")
        cid = conv["id"]
        self.store.add_message(cid, "tab:claude-1", "[DONE]")
        self.store.add_message(cid, "tab:claude-2", "[DONE]")
        self.assertTrue(self.store.consensus_complete(cid))

        self.store.consensus_votes_reset(cid)
        self.assertFalse(self.store.consensus_complete(cid))
        again = self.store.add_message(cid, "tab:claude-1", "new round")
        self.assertIsNone(again["approval_state"])
        self.assertEqual(again["recipient"], "*")

        judge_conv = self.store.create_conversation(
            "Judge then consensus",
            pair_participants=[
                "tab:claude-1",
                "tab:claude-2",
                "tab:judge-1",
            ],
            routing_mode="judge",
            judge_participant="tab:judge-1",
        )
        jid = judge_conv["id"]
        self.store.add_message(jid, "tab:claude-1", "[DONE]")
        self.store.add_message(jid, "tab:claude-2", "[DONE]")
        switched = self.store.set_conversation_routing(
            jid, routing_mode="consensus", judge_participant="tab:judge-1"
        )
        self.assertEqual(switched["routing_mode"], "consensus")
        self.assertFalse(self.store.consensus_complete(jid))

        with self.assertRaises(KeyError):
            self.store.consensus_complete(9999)
        with self.assertRaises(KeyError):
            self.store.consensus_votes_reset(9999)


class ForkStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.store.register_tab("tab:claude-1", "Claude 1", "claude.ai")
        self.store.register_tab("tab:claude-2", "Claude 2", "claude.ai")
        self.store.register_tab("tab:judge-1", "Judge", "claude.ai")

    def tearDown(self):
        self.store.close()

    def _fork_source(self):
        conv = self.store.create_conversation(
            "Fork source",
            channel="fork-chan",
            pair_participants=[
                "tab:claude-1",
                "tab:claude-2",
                "tab:judge-1",
            ],
            routing_mode="judge",
            judge_participant="tab:judge-1",
            member_roles={
                "tab:claude-1": "architect",
                "tab:claude-2": "coder",
                "tab:judge-1": "judge",
            },
            max_turns=7,
        )
        cid = conv["id"]
        self.store.set_conversation_auto(
            cid, auto_relay=False, max_turns=7, kickoff_first=True
        )
        first = self.store.add_message(
            cid,
            "tab:claude-1",
            "targeted first",
            to_participant="tab:claude-2",
        )
        second = self.store.add_message(
            cid,
            "tab:claude-2",
            "reply second",
            to_participant="tab:claude-1",
            reply_to=first["id"],
        )
        third = self.store.add_message(cid, "tab:claude-1", "third hidden")
        return conv, [first, second, third]

    def test_fork_copies_upto_only_with_roles_and_auto_off(self):
        conv, messages = self._fork_source()
        cid = conv["id"]
        original = self.store.list_messages(cid, limit=100)
        self.assertEqual(original[0]["approval_state"], "pending_approval")

        fork = self.store.fork_conversation(cid, messages[1]["id"])
        self.assertNotEqual(fork["id"], cid)
        self.assertEqual(fork["title"], "Fork source (fork)")
        self.assertEqual(fork["channel"], "fork-chan")
        self.assertEqual(fork["routing_mode"], "judge")
        self.assertEqual(fork["judge_participant"], "tab:judge-1")
        self.assertTrue(fork["kickoff_first"])
        self.assertEqual(fork["max_turns"], 7)
        self.assertFalse(fork["auto_relay"])
        self.assertEqual(fork["auto_turns_used"], 0)
        self.assertEqual(fork["auto_state"], "off")
        self.assertEqual(
            [entry["participant_id"] for entry in fork["participants"]],
            ["tab:claude-1", "tab:claude-2", "tab:judge-1"],
        )
        self.assertEqual(
            [entry["role"] for entry in fork["participants"]],
            ["architect", "coder", "judge"],
        )

        copied = self.store.list_messages(fork["id"], limit=100)
        self.assertEqual(len(copied), 2)
        self.assertEqual(
            [msg["body"] for msg in copied],
            [msg["body"] for msg in original[:2]],
        )
        self.assertEqual(
            [msg["kind"] for msg in copied],
            [msg["kind"] for msg in original[:2]],
        )
        self.assertEqual(
            [msg["to_participant"] for msg in copied],
            ["tab:claude-2", "tab:claude-1"],
        )
        # Audit v3: pending copies keep their gate in the fork instead
        # of laundering to delivered (None).
        self.assertEqual(
            [msg["approval_state"] for msg in copied],
            ["pending_approval", "pending_approval"],
        )
        self.assertEqual(copied[1]["reply_to"], copied[0]["id"])
        self.assertNotIn(
            messages[2]["body"], [msg["body"] for msg in copied]
        )

    def test_fork_clamps_beyond_last_and_keeps_single_suffix(self):
        conv, messages = self._fork_source()
        cid = conv["id"]
        fork = self.store.fork_conversation(cid, 999999)
        self.assertEqual(
            len(self.store.list_messages(fork["id"], limit=100)), 3
        )
        first_fork_message = self.store.list_messages(fork["id"], limit=1)[0]
        refork = self.store.fork_conversation(
            fork["id"], first_fork_message["id"]
        )
        self.assertEqual(refork["title"], "Fork source (fork)")
        self.assertEqual(
            len(self.store.list_messages(refork["id"], limit=100)), 1
        )
        self.assertEqual(len(self.store.list_messages(cid, limit=100)), 3)

    def test_fork_errors(self):
        conv, messages = self._fork_source()
        cid = conv["id"]
        with self.assertRaises(KeyError):
            self.store.fork_conversation(9999, messages[0]["id"])
        with self.assertRaises(ValueError):
            self.store.fork_conversation(cid, messages[0]["id"] - 1)
        with self.assertRaises(ValueError):
            self.store.fork_conversation(cid, True)
        with self.assertRaises(ValueError):
            self.store.fork_conversation(cid, "1")  # type: ignore[arg-type]

        empty = self.store.create_conversation("Empty fork")
        with self.assertRaises(ValueError):
            self.store.fork_conversation(empty["id"], 1)


class MetricsStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.store.register_tab("tab:claude-1", "Claude 1", "claude.ai")
        self.store.register_tab("tab:claude-2", "Claude 2", "claude.ai")
        self.store.register_tab("tab:judge-1", "Judge", "claude.ai")

    def tearDown(self):
        self.store.close()

    def _set_time(self, message_id, stamp):
        self.store.connection.execute(
            "UPDATE messages SET created_at = ? WHERE id = ?",
            (stamp, message_id),
        )

    def test_metrics_counts_and_gaps(self):
        conv = self.store.create_conversation(
            "Metrics",
            pair_participants=[
                "tab:claude-1",
                "tab:claude-2",
                "tab:judge-1",
            ],
            member_roles={"tab:judge-1": "judge"},
        )
        cid = conv["id"]
        self.store.set_conversation_auto(
            cid, auto_relay=True, max_turns=10
        )
        m1 = self.store.add_message(
            cid, "tab:claude-1", "q1", to_participant="tab:claude-2"
        )
        m2 = self.store.add_message(
            cid, "tab:claude-2", "a1", to_participant="tab:claude-1"
        )
        m3 = self.store.add_message(
            cid, "tab:claude-1", "q2", to_participant="tab:claude-2"
        )
        m4 = self.store.add_message(
            cid, "tab:claude-2", "a2", to_participant="tab:claude-1"
        )
        self._set_time(m1["id"], "2026-01-01T00:00:00Z")
        self._set_time(m2["id"], "2026-01-01T00:00:10Z")
        self._set_time(m3["id"], "2026-01-01T00:00:20Z")
        self._set_time(m4["id"], "2026-01-01T00:00:50Z")

        metrics = self.store.participant_metrics(cid)
        by_id = {entry["participant_id"]: entry for entry in metrics}
        self.assertEqual(
            [entry["participant_id"] for entry in metrics],
            ["tab:claude-1", "tab:claude-2", "tab:judge-1"],
        )
        self.assertEqual(
            set(by_id["tab:claude-1"].keys()),
            {
                "participant_id",
                "display_label",
                "role",
                "message_count",
                "last_reply_at",
                "avg_reply_gap_seconds",
                "last_gap_seconds",
            },
        )

        one = by_id["tab:claude-1"]
        self.assertEqual(one["display_label"], "Claude 1")
        self.assertIsNone(one["role"])
        self.assertEqual(one["message_count"], 2)
        self.assertEqual(one["last_reply_at"], "2026-01-01T00:00:20Z")
        self.assertEqual(one["avg_reply_gap_seconds"], 10.0)
        self.assertEqual(one["last_gap_seconds"], 10.0)

        two = by_id["tab:claude-2"]
        self.assertEqual(two["message_count"], 2)
        self.assertEqual(two["last_reply_at"], "2026-01-01T00:00:50Z")
        self.assertEqual(two["avg_reply_gap_seconds"], 20.0)
        self.assertEqual(two["last_gap_seconds"], 30.0)

        judge = by_id["tab:judge-1"]
        self.assertEqual(judge["role"], "judge")
        self.assertEqual(judge["message_count"], 0)
        self.assertIsNone(judge["last_reply_at"])
        self.assertIsNone(judge["avg_reply_gap_seconds"])
        self.assertIsNone(judge["last_gap_seconds"])

        with self.assertRaises(KeyError):
            self.store.participant_metrics(9999)


class Pr2ServerTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.server, self.token = make_server(port=0, store=self.store)
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True
        )
        self.thread.start()
        base = f"http://127.0.0.1:{int(self.server.server_address[1])}"
        self.client = BridgeClient(base, token=self.token)
        self.client.register_tab("tab:claude-1", "Claude 1", "claude.ai")
        self.client.register_tab("tab:claude-2", "Claude 2", "claude.ai")
        self.client.register_tab("tab:judge-1", "Judge", "claude.ai")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.store.close()

    def test_http_consensus_roundtrip_and_kickoff(self):
        conv = self.client.create_conversation(
            "HTTP consensus",
            pair_participants=[
                "tab:claude-1",
                "tab:claude-2",
                "tab:judge-1",
            ],
        )
        cid = conv["id"]
        updated = self.client.set_conversation_routing(
            cid, routing_mode="consensus", judge_participant="tab:judge-1"
        )
        self.assertEqual(updated["routing_mode"], "consensus")
        self.assertEqual(updated["judge_participant"], "tab:judge-1")

        prompt = self.client.get_kickoff_prompt(cid)["prompt"]
        self.assertIn("Routing mode: consensus", prompt)
        self.assertIn(
            "Reply normally; end your message with [DONE] when you "
            "have nothing more to add.",
            prompt,
        )

        with self.assertRaises(BridgeError) as ctx:
            self.client.set_conversation_routing(
                cid, routing_mode="consensus", judge_participant=None
            )
        self.assertEqual(ctx.exception.status, 400)

    def test_http_fork_and_metrics(self):
        conv = self.client.create_conversation(
            "HTTP fork metrics",
            pair_participants=[
                "tab:claude-1",
                "tab:claude-2",
                "tab:judge-1",
            ],
        )
        cid = conv["id"]
        first = self.store.add_message(cid, "tab:claude-1", "first body")
        second = self.store.add_message(cid, "tab:claude-2", "second body")

        fork = self.client.fork_conversation(cid, first["id"])
        self.assertEqual(fork["title"], "HTTP fork metrics (fork)")
        self.assertFalse(fork["auto_relay"])
        self.assertEqual(fork["auto_turns_used"], 0)
        fork_messages = self.client.list_messages(fork["id"])["messages"]
        self.assertEqual(len(fork_messages), 1)
        self.assertEqual(fork_messages[0]["body"], first["body"])

        payload = self.client.get_conversation_metrics(cid)
        participants = payload["participants"]
        by_id = {entry["participant_id"]: entry for entry in participants}
        self.assertEqual(by_id["tab:claude-1"]["message_count"], 1)
        self.assertEqual(by_id["tab:claude-2"]["message_count"], 1)
        self.assertEqual(by_id["tab:judge-1"]["message_count"], 0)
        self.assertIsNotNone(by_id["tab:claude-1"]["last_reply_at"])

        with self.assertRaises(BridgeError) as ctx:
            self.client.fork_conversation(9999, second["id"])
        self.assertEqual(ctx.exception.status, 404)

        with self.assertRaises(BridgeError) as ctx:
            self.client.fork_conversation(cid, first["id"] - 1)
        self.assertEqual(ctx.exception.status, 400)

        with self.assertRaises(BridgeError) as ctx:
            self.client.get_conversation_metrics(9999)
        self.assertEqual(ctx.exception.status, 404)


if __name__ == "__main__":
    unittest.main()
