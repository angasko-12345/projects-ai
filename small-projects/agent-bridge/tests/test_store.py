import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from agent_bridge.store import BridgeStore


def _iso(moment):
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "bridge.db"
        self.store = BridgeStore(self.db_path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_register_and_heartbeat_and_presence(self):
        agent = self.store.register_agent(
            "alpha", kind="cli", capabilities=["code"], metadata={"x": 1}
        )
        self.assertEqual(agent["name"], "alpha")
        self.assertEqual(agent["capabilities"], ["code"])
        self.assertTrue(agent["online"])
        updated = self.store.register_agent("alpha", kind="cli2", capabilities=["docs"])
        self.assertEqual(updated["kind"], "cli2")
        self.assertEqual(updated["created_at"], agent["created_at"])
        self.assertEqual(len(self.store.list_agents()), 1)

        beat = self.store.heartbeat("alpha")
        self.assertTrue(beat["online"])
        with self.assertRaises(KeyError):
            self.store.heartbeat("ghost")

    def test_presence_expiry_with_injected_now(self):
        agent = self.store.register_agent("timed")
        seen = datetime.fromisoformat(agent["last_seen_at"].replace("Z", "+00:00"))
        self.assertTrue(self.store.list_agents(now=seen + timedelta(seconds=30))[0]["online"])
        self.assertFalse(self.store.list_agents(now=seen + timedelta(seconds=200))[0]["online"])
        self.assertFalse(self.store.get_agent("timed", now=_iso(seen + timedelta(seconds=200)))["online"])

    def test_conversation_message_ordering_and_since(self):
        conv = self.store.create_conversation("Chat")
        self.store.register_agent("a")
        self.store.register_agent("b")
        m1 = self.store.add_message(conv["id"], "a", "first")
        m2 = self.store.add_message(conv["id"], "b", "second", recipient="a")
        m3 = self.store.add_message(conv["id"], "a", "third", reply_to=m1["id"], kind="note")
        listing = self.store.list_messages(conv["id"])
        self.assertEqual([m["id"] for m in listing], [m1["id"], m2["id"], m3["id"]])
        after = self.store.list_messages(conv["id"], since_id=m1["id"])
        self.assertEqual([m["id"] for m in after], [m2["id"], m3["id"]])
        limited = self.store.list_messages(conv["id"], limit=1)
        self.assertEqual([m["id"] for m in limited], [m1["id"]])
        self.assertEqual(m3["reply_to"], m1["id"])
        refreshed = self.store.get_conversation(conv["id"])
        self.assertGreaterEqual(refreshed["updated_at"], m1["created_at"])

    def test_gui_compose_kinds_accepted_end_to_end(self):
        conv = self.store.create_conversation("Compose")
        question = self.store.add_message(conv["id"], "a", "why?", kind="question")
        proposal = self.store.add_message(conv["id"], "b", "ship it", kind="proposal")
        listing = self.store.list_messages(conv["id"])
        self.assertEqual(
            [(m["id"], m["kind"]) for m in listing],
            [(question["id"], "question"), (proposal["id"], "proposal")],
        )

    def test_add_message_validates_kind_and_conversation(self):
        conv = self.store.create_conversation("Chat")
        with self.assertRaises(ValueError):
            self.store.add_message(conv["id"], "a", "hi", kind="shout")
        with self.assertRaises(KeyError):
            self.store.add_message(9999, "a", "hi")

    def test_poll_broadcast_directed_and_own_excluded(self):
        conv = self.store.create_conversation("Chat")
        for name in ("a", "b", "c"):
            self.store.register_agent(name)
        self.store.add_message(conv["id"], "a", "for b", recipient="b")
        self.store.add_message(conv["id"], "a", "for all", recipient="*")
        self.store.add_message(conv["id"], "b", "shared", recipient=None)
        self.store.add_message(conv["id"], "b", "to a", recipient="a")

        for_b = self.store.poll_messages("b")
        bodies_b = [m["body"] for m in for_b]
        self.assertIn("for b", bodies_b)
        self.assertIn("for all", bodies_b)
        self.assertNotIn("shared", bodies_b)  # b's own message excluded
        self.assertNotIn("to a", bodies_b)  # directed elsewhere

        for_a = self.store.poll_messages("a")
        bodies_a = [m["body"] for m in for_a]
        self.assertIn("to a", bodies_a)
        self.assertIn("shared", bodies_a)
        self.assertNotIn("for b", bodies_a)
        self.assertNotIn("for all", bodies_a)  # a's own broadcast is excluded

        since = self.store.poll_messages("b", since_id=for_b[0]["id"])
        self.assertNotIn("for b", [m["body"] for m in since])

    def test_task_routing_picks_online_capable(self):
        self.store.register_agent("coder", capabilities=["code"])
        self.store.register_agent("writer", capabilities=["docs"])
        task = self.store.create_task("Build it", required_capability="code")
        self.assertEqual(task["assigned_to"], "coder")
        self.assertEqual(task["status"], "open")
        explicit = self.store.create_task("Other", assigned_to="writer")
        self.assertEqual(explicit["assigned_to"], "writer")

    def test_task_transition_validation(self):
        task = self.store.create_task("Ship", assigned_to="someone")
        moved = self.store.set_task_status(task["id"], "in_progress", actor="boss")
        self.assertEqual(moved["status"], "in_progress")
        with self.assertRaises(ValueError):
            self.store.set_task_status(task["id"], "nope")
        done = self.store.set_task_status(task["id"], "done")
        self.assertEqual(done["status"], "done")
        with self.assertRaises(ValueError):
            self.store.set_task_status(task["id"], "open")
        with self.assertRaises(KeyError):
            self.store.set_task_status(9999, "open")

    def test_context_roundtrip(self):
        project = self.store.upsert_project("proj", root_path="C:\\work\\proj")
        self.assertEqual(project["root_path"], "C:/work/proj")
        again = self.store.upsert_project("proj")
        self.assertEqual(again["id"], project["id"])
        self.assertEqual(again["root_path"], "C:/work/proj")
        entry = self.store.add_context(project["id"], "goal", "ship it", author="a")
        listing = self.store.list_context(project["id"])
        self.assertEqual([e["id"] for e in listing], [entry["id"]])
        self.assertEqual(listing[0]["key"], "goal")

    def test_approval_lifecycle_and_redaction(self):
        approval = self.store.create_approval(
            "api_send:openai",
            "Send via openai",
            payload={
                "provider": "openai",
                "api_token": "sk-secret",
                "nested": {"password": "hunter2", "keep": 1},
                "items": [{"secret_key": "x", "v": 2}],
            },
            requested_by="a",
        )
        self.assertEqual(approval["status"], "pending")
        self.assertNotIn("api_token", approval["payload"])
        self.assertEqual(approval["payload"]["nested"], {"keep": 1})
        self.assertEqual(approval["payload"]["items"], [{"v": 2}])
        decided = self.store.decide_approval(approval["id"], "approved", decided_by="boss")
        self.assertEqual(decided["status"], "approved")
        self.assertEqual(decided["decided_by"], "boss")
        self.assertIsNotNone(decided["decided_at"])
        with self.assertRaises(ValueError):
            self.store.decide_approval(approval["id"], "rejected")
        with self.assertRaises(ValueError):
            self.store.decide_approval(9999, "bogus")
        with self.assertRaises(KeyError):
            self.store.decide_approval(9999, "approved")

    def test_dashboard_counts(self):
        self.store.register_agent("a")
        self.store.register_agent("b")
        conv = self.store.create_conversation("Chat")
        self.store.add_message(conv["id"], "a", "hi b", recipient="b")
        self.store.add_message(conv["id"], "a", "broadcast")
        task = self.store.create_task("Work", conversation_id=conv["id"], assigned_to="a")
        self.store.create_approval("api_send:openai", "send")
        dash = self.store.dashboard()
        self.assertEqual(len(dash["agents"]), 2)
        self.assertEqual(dash["conversations"][0]["message_count"], 2)
        self.assertEqual(dash["conversations"][0]["pending_count"], 1)
        self.assertEqual(dash["pending_approvals"], 1)
        self.assertEqual(dash["tasks_by_status"]["open"], 1)
        self.assertEqual(dash["tasks_by_status"]["done"], 0)
        self.assertEqual(dash["unread_by_recipient"], {"b": 1})
        self.store.set_task_status(task["id"], "done")
        self.assertEqual(self.store.dashboard()["conversations"][0]["pending_count"], 0)

    def test_reopen_migration_idempotent(self):
        self.store.register_agent("keeper")
        project = self.store.upsert_project("p1")
        self.store.close()
        reopened = BridgeStore(self.db_path)
        try:
            self.assertEqual([a["name"] for a in reopened.list_agents()], ["keeper"])
            self.assertEqual(reopened.list_projects()[0]["id"], project["id"])
            rows = reopened.connection.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            ).fetchall()
            self.assertEqual([int(r[0]) for r in rows], [1, 2, 3, 4, 5, 6, 7, 8])
            keeper = reopened.get_agent("keeper")
            self.assertEqual(keeper["participant_id"], "keeper")
        finally:
            reopened.close()
        # setUp tearDown closes the original again; closing twice is fine in sqlite3

    def _register_pair(self):
        self.store.register_agent(
            "agent-a", kind="opencode", participant_id="opencode-A",
            display_label="Agent A", role="worker", cwd=r"D:\work\a",
            branch="feat/a",
        )
        self.store.register_agent(
            "agent-b", kind="opencode", participant_id="opencode-B",
            display_label="Agent B", role="reviewer", cwd=r"D:\work\b",
            branch="feat/b",
        )

    def test_participant_fields_and_duplicate(self):
        self._register_pair()
        found = self.store.get_agent_by_participant("opencode-A")
        self.assertEqual(found["name"], "agent-a")
        self.assertEqual(found["display_label"], "Agent A")
        self.assertEqual(found["role"], "worker")
        self.assertEqual(found["cwd"], "D:/work/a")
        self.assertEqual(found["branch"], "feat/a")
        self.assertIsNone(self.store.get_agent_by_participant("ghost"))
        with self.assertRaises(ValueError):
            self.store.register_agent("agent-c", participant_id="opencode-A")
        plain = self.store.register_agent("plain")
        self.assertEqual(plain["participant_id"], "plain")
        self.assertIsNone(plain["display_label"])

    def test_relay_pending_then_approve_delivers(self):
        self._register_pair()
        conv = self.store.create_conversation("Relay")
        sent = self.store.add_message(
            conv["id"], "agent-a", "hello B", to_participant="opencode-B"
        )
        self.assertEqual(sent["recipient"], "agent-b")
        self.assertEqual(sent["to_participant"], "opencode-B")
        self.assertEqual(sent["approval_state"], "pending_approval")
        self.assertEqual(self.store.poll_messages("agent-b"), [])
        pending = self.store.list_pending_relay()
        self.assertEqual([m["id"] for m in pending], [sent["id"]])
        decided = self.store.decide_relay(sent["id"], "approve", decided_by="user")
        self.assertEqual(decided["message"]["approval_state"], "approved")
        self.assertIsNone(decided["guidance_message"])
        polled = self.store.poll_messages("agent-b")
        self.assertEqual([m["id"] for m in polled], [sent["id"]])
        self.assertEqual(self.store.list_pending_relay(), [])

    def test_relay_edit_replaces_body(self):
        self._register_pair()
        conv = self.store.create_conversation("Relay")
        sent = self.store.add_message(
            conv["id"], "agent-a", "rough draft", to_participant="opencode-B"
        )
        decided = self.store.decide_relay(sent["id"], "edit", body="polished draft")
        self.assertEqual(decided["message"]["body"], "polished draft")
        self.assertEqual(decided["message"]["approval_state"], "approved")
        polled = self.store.poll_messages("agent-b")
        self.assertEqual(polled[0]["body"], "polished draft")
        with self.assertRaises(ValueError):
            self.store.decide_relay(sent["id"], "edit", body="")

    def test_relay_guidance_creates_user_message(self):
        self._register_pair()
        conv = self.store.create_conversation("Relay")
        sent = self.store.add_message(
            conv["id"], "agent-a", "check this", to_participant="opencode-B"
        )
        decided = self.store.decide_relay(
            sent["id"], "approve", guidance="Focus on the rollout section."
        )
        guidance = decided["guidance_message"]
        self.assertIsNotNone(guidance)
        self.assertEqual(guidance["sender"], "user")
        self.assertEqual(guidance["recipient"], "agent-b")
        self.assertEqual(guidance["kind"], "guidance")
        self.assertIsNone(guidance["approval_state"])
        polled_bodies = [m["body"] for m in self.store.poll_messages("agent-b")]
        self.assertIn("Focus on the rollout section.", polled_bodies)

    def test_relay_reject_hides_forever_and_cannot_redecide(self):
        self._register_pair()
        conv = self.store.create_conversation("Relay")
        sent = self.store.add_message(
            conv["id"], "agent-a", "no thanks", to_participant="opencode-B"
        )
        self.store.decide_relay(sent["id"], "reject")
        self.assertEqual(self.store.poll_messages("agent-b"), [])
        with self.assertRaises(ValueError):
            self.store.decide_relay(sent["id"], "approve")
        listed = self.store.list_messages(conv["id"])
        self.assertEqual(listed[0]["approval_state"], "rejected")

    def test_relay_user_sender_bypasses_gate(self):
        self._register_pair()
        conv = self.store.create_conversation("Relay")
        sent = self.store.add_message(
            conv["id"], "user", "straight through", to_participant="opencode-B"
        )
        self.assertIsNone(sent["approval_state"])
        self.assertEqual(len(self.store.poll_messages("agent-b")), 1)

    def test_relay_direct_mode_passes_immediately(self):
        self._register_pair()
        self.assertEqual(self.store.get_relay_mode(), "pending_approval")
        self.assertEqual(self.store.set_relay_mode("direct"), "direct")
        conv = self.store.create_conversation("Relay")
        sent = self.store.add_message(
            conv["id"], "agent-a", "direct hello", to_participant="opencode-B"
        )
        self.assertIsNone(sent["approval_state"])
        self.assertEqual(len(self.store.poll_messages("agent-b")), 1)
        with self.assertRaises(ValueError):
            self.store.set_relay_mode("bogus")

    def test_relay_unknown_participant_rejected(self):
        conv = self.store.create_conversation("Relay")
        with self.assertRaises(ValueError):
            self.store.add_message(
                conv["id"], "agent-a", "hi", to_participant="ghost"
            )

    def test_wait_timeout_and_delivery(self):
        self.store.register_agent("waiter")
        conv = self.store.create_conversation("Wait")
        started = time.monotonic()
        result = self.store.wait_for_messages(
            "waiter", timeout_seconds=1, poll_interval=0.05
        )
        elapsed = time.monotonic() - started
        self.assertTrue(result["timed_out"])
        self.assertEqual(result["messages"], [])
        self.assertGreaterEqual(elapsed, 0.9)
        self.assertLess(elapsed, 3)

        def deliver_later():
            time.sleep(0.3)
            self.store.add_message(conv["id"], "sender", "arrived late", recipient="waiter")

        thread = threading.Thread(target=deliver_later, daemon=True)
        thread.start()
        result2 = self.store.wait_for_messages(
            "waiter", timeout_seconds=5, poll_interval=0.05
        )
        thread.join(timeout=5)
        self.assertFalse(result2["timed_out"])
        self.assertEqual([m["body"] for m in result2["messages"]], ["arrived late"])

    def test_delete_conversation_soft_deletes_and_preserves_rows(self):
        self.store.register_agent("a")
        self.store.register_agent("b")
        conv = self.store.create_conversation(
            "Delete me", pair_participants=["a", "b"]
        )
        message = self.store.add_message(conv["id"], "a", "keep me", recipient="b")
        self.store.set_conversation_auto(conv["id"], auto_relay=True, max_turns=5)
        before = self.store.get_conversation(conv["id"])
        self.assertTrue(before["auto_relay"])

        deleted = self.store.delete_conversation(conv["id"])
        self.assertEqual(deleted["status"], "deleted")
        self.assertFalse(deleted["auto_relay"])
        self.assertEqual(deleted["auto_turns_used"], before["auto_turns_used"])
        self.assertEqual(deleted["participants"], before["participants"])

        fetched = self.store.get_conversation(conv["id"])
        self.assertEqual(fetched["status"], "deleted")
        self.assertFalse(fetched["auto_relay"])
        open_ids = [item["id"] for item in self.store.list_conversations(status="open")]
        self.assertNotIn(conv["id"], open_ids)
        self.assertIn(conv["id"], [item["id"] for item in self.store.list_conversations()])
        self.assertEqual(
            [item["id"] for item in self.store.list_messages(conv["id"])],
            [message["id"]],
        )
        with self.assertRaises(KeyError):
            self.store.delete_conversation(9999)

    def test_memory_store(self):
        mem = BridgeStore(":memory:")
        try:
            mem.register_agent("solo")
            self.assertEqual(len(mem.list_agents()), 1)
        finally:
            mem.close()


if __name__ == "__main__":
    unittest.main()
