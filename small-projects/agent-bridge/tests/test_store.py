import tempfile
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
            self.assertEqual([int(r[0]) for r in rows], [1])
        finally:
            reopened.close()
        # setUp tearDown closes the original again; closing twice is fine in sqlite3

    def test_memory_store(self):
        mem = BridgeStore(":memory:")
        try:
            mem.register_agent("solo")
            self.assertEqual(len(mem.list_agents()), 1)
        finally:
            mem.close()


if __name__ == "__main__":
    unittest.main()
