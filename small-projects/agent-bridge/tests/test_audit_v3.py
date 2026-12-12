import argparse
import http.client
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from unittest import mock

from agent_bridge import auto_talk, channels, cli, gitctx, launcher
from agent_bridge.tunnel import TunnelManager
from agent_bridge.compat import CompatError, apply_snippet, parse_jsonc
from agent_bridge.remote_server import handle_remote_message, make_remote_server
from agent_bridge.remote_store import RemoteStore, hash_secret
from agent_bridge.routing import mention_target
from agent_bridge.server import TOKEN_HEADER, make_server
from agent_bridge.store import BridgeStore, _fts_match_query


def _temp_dir(test_case):
    tmp_root = Path(r"D:\tmp")
    kwargs = {"dir": str(tmp_root)} if tmp_root.is_dir() else {}
    tmp = tempfile.TemporaryDirectory(**kwargs)
    test_case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


def _clear_scheduled():
    with auto_talk._scheduled_lock:
        auto_talk._scheduled_ids.clear()


class AtomicDecisionTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.addCleanup(self.store.close)
        self.store.register_agent("alice", participant_id="alice-p")
        self.store.register_agent("bob", participant_id="bob-p")
        self.conv = self.store.create_conversation(
            "Atomic", pair_participants=["alice-p", "bob-p"]
        )
        self.cid = self.conv["id"]

    def test_decide_relay_second_decision_fails_and_guidance_stays_single(self):
        pending = self.store.add_message(
            self.cid, "alice", "held", to_participant="bob-p"
        )
        self.assertEqual(pending["approval_state"], "pending_approval")
        decided = self.store.decide_relay(
            pending["id"], "approve", guidance="be brief"
        )
        self.assertEqual(decided["message"]["approval_state"], "approved")
        self.assertIsNotNone(decided["guidance_message"])
        with self.assertRaises(ValueError):
            self.store.decide_relay(pending["id"], "reject", guidance="late")
        guidance = [
            m for m in self.store.list_messages(self.cid)
            if m["kind"] == "guidance"
        ]
        self.assertEqual(len(guidance), 1)
        self.assertEqual(
            self.store.get_message(pending["id"])["approval_state"], "approved"
        )

    def test_decide_approval_second_decision_fails(self):
        approval = self.store.create_approval("act", "summary")
        first = self.store.decide_approval(approval["id"], "approve")
        self.assertEqual(first["status"], "approved")
        with self.assertRaises(ValueError):
            self.store.decide_approval(approval["id"], "reject")

    def test_set_task_status_concurrent_transition_exactly_one_wins(self):
        task = self.store.create_task("race task")
        barrier = threading.Barrier(2)
        outcomes = []

        def attempt(status):
            barrier.wait(timeout=10)
            try:
                self.store.set_task_status(task["id"], status)
                outcomes.append(("ok", status))
            except ValueError:
                outcomes.append(("err", status))

        threads = [
            threading.Thread(target=attempt, args=("done",)) for _ in range(2)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(sorted(kind for kind, _ in outcomes), ["err", "ok"])
        final = self.store.get_task(task["id"])
        self.assertEqual(final["status"], "done")
        # Terminal state cannot move again.
        with self.assertRaises(ValueError):
            self.store.set_task_status(task["id"], "open")


class RegisterAndAutoFieldTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.addCleanup(self.store.close)

    def test_register_participant_conflict_other_name_preserved(self):
        self.store.register_agent("alice", participant_id="shared-p")
        with self.assertRaises(ValueError) as ctx:
            self.store.register_agent("bob", participant_id="shared-p")
        self.assertIn("already in use", str(ctx.exception))
        # Same name updating its own participant still works.
        updated = self.store.register_agent("alice", participant_id="alice-p")
        self.assertEqual(updated["participant_id"], "alice-p")

    def test_set_conversation_auto_touches_only_provided_fields(self):
        self.store.register_agent("alice", participant_id="alice-p")
        self.store.register_agent("bob", participant_id="bob-p")
        conv = self.store.create_conversation(
            "Field only", pair_participants=["alice-p", "bob-p"], max_turns=5
        )
        cid = conv["id"]
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=5)
        self.store.add_message(cid, "alice", "one", to_participant="bob-p")
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 1)
        # An external change (another "process" view) must survive a
        # kickoff-only update: no stale read-modify-write of max_turns
        # or auto_turns_used.
        self.store.connection.execute(
            "UPDATE conversations SET max_turns = 9 WHERE id = ?", (cid,)
        )
        updated = self.store.set_conversation_auto(cid, kickoff_first=True)
        self.assertTrue(updated["kickoff_first"])
        self.assertEqual(updated["max_turns"], 9)
        self.assertTrue(updated["auto_relay"])
        self.assertEqual(updated["auto_turns_used"], 1)
        # reset_turns alone zeroes the counter and touches nothing else.
        reset = self.store.set_conversation_auto(cid, reset_turns=True)
        self.assertEqual(reset["auto_turns_used"], 0)
        self.assertEqual(reset["max_turns"], 9)
        self.assertTrue(reset["auto_relay"])
        self.assertTrue(reset["kickoff_first"])


_WORKER = '''
import sys
import time
from pathlib import Path

from agent_bridge.store import BridgeStore

db_path, op, go_file, out_file = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
worker = int(sys.argv[5])
extra = sys.argv[6:]
deadline = time.time() + 15
while not Path(go_file).exists() and time.time() < deadline:
    time.sleep(0.01)
store = BridgeStore(db_path)
result = "ok"
try:
    if op == "relay":
        store.decide_relay(int(extra[0]), "approve")
    elif op == "register":
        store.register_agent("same-name", participant_id=f"p-{worker}")
    elif op == "member":
        store.add_conversation_member(int(extra[0]), f"extra-{worker}")
except Exception as error:
    result = f"err:{type(error).__name__}"
finally:
    store.close()
    Path(out_file).write_text(result, encoding="utf-8")
'''


class MultiprocRaceTests(unittest.TestCase):
    def test_cross_process_races(self):
        root = _temp_dir(self)
        db_path = root / "bridge.db"
        store = BridgeStore(db_path)
        store.register_agent("alice", participant_id="alice-p")
        store.register_agent("bob", participant_id="bob-p")
        conv = store.create_conversation(
            "MP race", pair_participants=["alice-p", "bob-p"]
        )
        cid = conv["id"]
        pending = store.add_message(cid, "alice", "held", to_participant="bob-p")
        self.assertEqual(pending["approval_state"], "pending_approval")

        worker = root / "worker.py"
        worker.write_text(_WORKER, encoding="utf-8")
        env = dict(os.environ)
        env["PYTHONPATH"] = (
            str(Path(__file__).resolve().parent.parent) + os.pathsep + env.get("PYTHONPATH", "")
        )
        env.pop("AGENT_BRIDGE_TOKEN", None)

        def run_group(op, args):
            go_file = root / f"go-{op}.txt"
            procs = []
            outs = []
            for index in range(3):
                out_file = root / f"out-{op}-{index}.txt"
                outs.append(out_file)
                procs.append(
                    subprocess.Popen(
                        [
                            sys.executable, str(worker), str(db_path), op,
                            str(go_file), str(out_file), str(index), *args,
                        ],
                        cwd=str(Path(__file__).resolve().parent.parent),
                        env=env,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                    )
                )
            go_file.write_text("go", encoding="utf-8")
            results = []
            for proc, out_file in zip(procs, outs, strict=False):
                _stdout, err = proc.communicate(timeout=60)
                self.assertEqual(proc.returncode, 0, err)
                results.append(out_file.read_text(encoding="utf-8"))
            return results

        relay_results = run_group("relay", [str(pending["id"])])
        self.assertEqual(relay_results.count("ok"), 1, relay_results)
        self.assertEqual(relay_results.count("err:ValueError"), 2, relay_results)
        self.assertEqual(
            store.get_message(pending["id"])["approval_state"], "approved"
        )

        member_results = run_group("member", [str(cid)])
        self.assertEqual(member_results, ["ok"] * 3, member_results)
        participants = store.list_conversation_participants(cid)
        positions = [
            row[0]
            for row in store.connection.execute(
                "SELECT position FROM conversation_participants "
                "WHERE conversation_id = ? ORDER BY position",
                (cid,),
            ).fetchall()
        ]
        self.assertEqual(positions, list(range(len(participants))))
        self.assertEqual(len(positions), 5)

        register_results = run_group("register", [])
        self.assertEqual(register_results, ["ok"] * 3, register_results)
        rows = store.connection.execute(
            "SELECT participant_id FROM agents WHERE name = 'same-name'"
        ).fetchall()
        self.assertEqual(len(rows), 1)
        store.close()


class ProposePatchSingleConsumeTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.addCleanup(self.store.close)
        self.store.register_agent("alice", participant_id="alice-p")
        self.store.register_agent("bob", participant_id="bob-p")
        self.conv = self.store.create_conversation(
            "Patch budget", pair_participants=["alice-p", "bob-p"], max_turns=5
        )
        self.cid = self.conv["id"]
        self.store.set_conversation_auto(self.cid, auto_relay=True, max_turns=5)

    def test_propose_patch_consumes_exactly_one_turn_and_keeps_json(self):
        message = self.store.propose_patch(
            self.cid, "alice", "Fix", "diff --git a/x b/x\n+hi\n"
        )
        self.assertEqual(
            self.store.get_conversation(self.cid)["auto_turns_used"], 1
        )
        self.assertEqual(message["approval_state"], "approved")
        payload = json.loads(message["body"])
        self.assertEqual(payload["title"], "Fix")
        self.assertIn("+hi", payload["diff"])

    def test_propose_patch_over_budget_pends_without_extra_spend(self):
        self.store.set_conversation_auto(self.cid, max_turns=1)
        first = self.store.propose_patch(self.cid, "alice", "One", "d1")
        self.assertEqual(first["approval_state"], "approved")
        second = self.store.propose_patch(self.cid, "alice", "Two", "d2")
        self.assertEqual(second["approval_state"], "pending_approval")
        self.assertEqual(
            self.store.get_conversation(self.cid)["auto_turns_used"], 1
        )


class ConsensusGuardTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.addCleanup(self.store.close)
        self.store.register_tab("tab:claude-1", "Claude 1", "claude.ai")
        self.store.register_tab("tab:claude-2", "Claude 2", "claude.ai")
        self.store.register_tab("tab:judge-1", "Judge", "claude.ai")
        self.store.register_tab("tab:outsider-1", "Outsider", "claude.ai")
        self.conv = self.store.create_conversation(
            "Consensus guard",
            pair_participants=["tab:claude-1", "tab:claude-2", "tab:judge-1"],
            routing_mode="consensus",
            judge_participant="tab:judge-1",
            max_turns=10,
        )
        self.cid = self.conv["id"]
        self.store.set_conversation_auto(self.cid, auto_relay=True, max_turns=10)

    def _vote_all(self):
        self.store.add_message(self.cid, "tab:claude-1", "[DONE]")
        self.store.add_message(self.cid, "tab:claude-2", "[DONE]")
        self.assertTrue(self.store.consensus_complete(self.cid))

    def test_second_judge_synthesis_pends_and_spends_nothing(self):
        self._vote_all()
        synthesis = self.store.add_message(self.cid, "tab:judge-1", "synthesis one")
        self.assertIsNone(synthesis["approval_state"])
        self.assertEqual(self.store.get_conversation(self.cid)["auto_turns_used"], 1)
        again = self.store.add_message(self.cid, "tab:judge-1", "synthesis two")
        self.assertEqual(again["approval_state"], "pending_approval")
        self.assertEqual(again["recipient"], "*")
        self.assertEqual(self.store.get_conversation(self.cid)["auto_turns_used"], 1)
        poll_ids = [m["id"] for m in self.store.poll_messages("tab:claude-1")]
        self.assertIn(synthesis["id"], poll_ids)
        self.assertNotIn(again["id"], poll_ids)

    def test_registered_outsider_no_enroll_no_vote_no_synthesis(self):
        sent = self.store.add_message(self.cid, "tab:outsider-1", "[DONE]")
        self.assertIsNone(sent["approval_state"])
        members = [
            e["participant_id"]
            for e in self.store.list_conversation_participants(self.cid)
        ]
        self.assertNotIn("tab:outsider-1", members)
        self.assertFalse(self.store.consensus_complete(self.cid))

        self._vote_all()
        used_before = self.store.get_conversation(self.cid)["auto_turns_used"]
        outsider_plain = self.store.add_message(
            self.cid, "tab:outsider-1", "please trigger synthesis"
        )
        self.assertIsNone(outsider_plain["to_participant"])
        self.assertEqual(
            self.store.get_conversation(self.cid)["auto_turns_used"], used_before
        )
        self.assertIsNone(
            self.store._get_meta(self.store._consensus_synthesized_key(self.cid))
        )
        members = [
            e["participant_id"]
            for e in self.store.list_conversation_participants(self.cid)
        ]
        self.assertNotIn("tab:outsider-1", members)
        # The real judge can still deliver the synthesis afterwards.
        synthesis = self.store.add_message(self.cid, "tab:judge-1", "real synthesis")
        self.assertIsNone(synthesis["approval_state"])

    def test_outsider_in_round_robin_still_auto_joins(self):
        conv = self.store.create_conversation(
            "RR outsider",
            pair_participants=["tab:claude-1", "tab:claude-2"],
        )
        self.store.add_message(conv["id"], "tab:outsider-1", "joined by sending")
        members = [
            e["participant_id"]
            for e in self.store.list_conversation_participants(conv["id"])
        ]
        self.assertIn("tab:outsider-1", members)


class ProviderJudgeConsumeTests(unittest.TestCase):
    def setUp(self):
        _clear_scheduled()
        self.store = BridgeStore(":memory:")
        self.addCleanup(self.store.close)
        self.store.register_tab("tab:claude-1", "Claude 1", "claude.ai")
        self.store.register_tab("tab:judge-1", "Judge", "claude.ai")
        self.conv = self.store.create_conversation(
            "Provider judge",
            pair_participants=["tab:claude-1", "tab:judge-1"],
            routing_mode="judge",
            judge_participant="tab:judge-1",
            max_turns=1,
        )
        self.cid = self.conv["id"]
        self.store.set_conversation_auto(self.cid, auto_relay=True, max_turns=1)

    def tearDown(self):
        _clear_scheduled()

    def test_provider_sender_consumes_in_judge_mode(self):
        first = self.store.add_message(
            self.cid, "openai", "reply one", kind="response"
        )
        self.assertIsNone(first["approval_state"])
        self.assertEqual(first["recipient"], "*")
        self.assertEqual(self.store.get_conversation(self.cid)["auto_turns_used"], 1)
        second = self.store.add_message(
            self.cid, "openai", "reply two", kind="response"
        )
        self.assertEqual(second["approval_state"], "pending_approval")

    def test_slot_sender_consumes_in_judge_mode(self):
        first = self.store.add_message(
            self.cid, "llama:coder", "slot reply", kind="response"
        )
        self.assertIsNone(first["approval_state"])
        self.assertEqual(self.store.get_conversation(self.cid)["auto_turns_used"], 1)


class DirectBudgetAndLabelTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.addCleanup(self.store.close)
        self.store.register_agent("alice", participant_id="alice-p", display_label="Alice")
        self.store.register_agent("bob", participant_id="bob-p", display_label="Bob")
        self.store.register_tab("tab:judge-1", "Judge", "claude.ai")
        self.store.register_tab("tab:claude-1", "Claude 1", "claude.ai")
        self.store.register_tab("tab:claude-2", "Claude 2", "claude.ai")

    def test_spent_budget_pends_in_both_relay_modes(self):
        for mode in ("direct", "pending_approval"):
            with self.subTest(mode=mode):
                self.store.set_relay_mode(mode)
                conv = self.store.create_conversation(
                    f"Budget {mode}",
                    pair_participants=["alice-p", "bob-p"],
                    max_turns=1,
                )
                cid = conv["id"]
                self.store.set_conversation_auto(cid, auto_relay=True, max_turns=1)
                first = self.store.add_message(
                    cid, "alice", "one", to_participant="bob-p"
                )
                second = self.store.add_message(
                    cid, "alice", "two", to_participant="bob-p"
                )
                self.assertIsNone(first["approval_state"])
                self.assertEqual(second["approval_state"], "pending_approval")

    def test_judge_sender_by_display_label_consumes(self):
        conv = self.store.create_conversation(
            "Judge label",
            pair_participants=["tab:claude-1", "tab:claude-2", "tab:judge-1"],
            routing_mode="judge",
            judge_participant="tab:judge-1",
            max_turns=10,
        )
        cid = conv["id"]
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=10)
        sent = self.store.add_message(cid, "Judge", "verdict by label")
        self.assertEqual(sent["recipient"], "*")
        self.assertIsNone(sent["approval_state"])
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 1)

    def test_recipient_string_overwritten_by_target_agent(self):
        conv = self.store.create_conversation(
            "Recipient override", pair_participants=["alice-p", "bob-p"]
        )
        sent = self.store.add_message(
            conv["id"], "alice", "hi", recipient="mallory", to_participant="bob-p"
        )
        self.assertEqual(sent["to_participant"], "bob-p")
        self.assertEqual(sent["recipient"], "bob")


class DeletedAndForkTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.addCleanup(self.store.close)
        self.store.register_agent("alice", participant_id="alice-p")
        self.store.register_agent("bob", participant_id="bob-p")
        self.conv = self.store.create_conversation(
            "Deleted fork", pair_participants=["alice-p", "bob-p"]
        )
        self.cid = self.conv["id"]

    def test_deleted_rejects_writes_poll_and_fork(self):
        sent = self.store.add_message(self.cid, "alice", "before delete")
        self.store.delete_conversation(self.cid)
        with self.assertRaisesRegex(ValueError, "deleted"):
            self.store.add_message(self.cid, "alice", "after delete")
        self.assertEqual(self.store.poll_messages("bob"), [])
        with self.assertRaisesRegex(ValueError, "deleted"):
            self.store.fork_conversation(self.cid, sent["id"])

    def test_fork_preserves_pending_and_normalizes_delivered(self):
        self.store.add_message(
            self.cid, "alice", "held back", to_participant="bob-p"
        )
        self.store.add_message(
            self.cid, "user", "from user", to_participant="bob-p"
        )
        approved_src = self.store.add_message(
            self.cid, "alice", "will approve", to_participant="bob-p"
        )
        self.store.decide_relay(approved_src["id"], "approve")
        fork = self.store.fork_conversation(self.cid, approved_src["id"])
        copied = self.store.list_messages(fork["id"], limit=100)
        self.assertEqual(
            [m["approval_state"] for m in copied],
            ["pending_approval", None, None],
        )
        poll_ids = [m["id"] for m in self.store.poll_messages("bob")]
        self.assertNotIn(copied[0]["id"], poll_ids)
        self.assertIn(copied[1]["id"], poll_ids)
        self.assertIn(copied[2]["id"], poll_ids)
        # The copied pending message is approvable inside the fork.
        decided = self.store.decide_relay(copied[0]["id"], "approve")
        self.assertEqual(decided["message"]["approval_state"], "approved")


class LegacyMaxTurnsTests(unittest.TestCase):
    def test_raw_zero_max_turns_row_behaves_as_five(self):
        store = BridgeStore(":memory:")
        self.addCleanup(store.close)
        store.register_agent("alice", participant_id="alice-p")
        store.register_agent("bob", participant_id="bob-p")
        conv = store.create_conversation(
            "Legacy zero", pair_participants=["alice-p", "bob-p"], max_turns=5
        )
        cid = conv["id"]
        store.set_conversation_auto(cid, auto_relay=True, max_turns=5)
        store.connection.execute(
            "UPDATE conversations SET max_turns = 0, auto_turns_used = 0 "
            "WHERE id = ?",
            (cid,),
        )
        self.assertEqual(store.get_conversation(cid)["max_turns"], 5)
        self.assertEqual(store.conversation_auto_budget(cid), (True, 5, 0))
        first = store.add_message(cid, "alice", "one", to_participant="bob-p")
        self.assertIsNone(first["approval_state"])
        store.connection.execute(
            "UPDATE conversations SET auto_turns_used = 5 WHERE id = ?", (cid,)
        )
        held = store.add_message(cid, "alice", "over", to_participant="bob-p")
        self.assertEqual(held["approval_state"], "pending_approval")


class AutoTalkVerifyTests(unittest.TestCase):
    def setUp(self):
        _clear_scheduled()
        self.store = BridgeStore(":memory:")
        self.addCleanup(self.store.close)
        self.store.register_agent("alice", participant_id="alice-p")
        self.store.register_agent("bob", participant_id="bob-p")
        self.conv = self.store.create_conversation(
            "Auto verify", pair_participants=["alice-p", "bob-p"]
        )
        self.cid = self.conv["id"]
        self.store.set_conversation_auto(self.cid, auto_relay=True, max_turns=5)

    def tearDown(self):
        _clear_scheduled()

    def test_blank_provider_text_posts_failure_and_pauses(self):
        message = {"id": 9101, "conversation_id": self.cid, "recipient": "bob"}
        conversation = self.store.get_conversation(self.cid)
        with mock.patch.object(
            channels, "send_via_provider", return_value=mock.Mock(text="   ")
        ):
            auto_talk._run_autoreply(self.store, message, conversation, "openai")
        bodies = [m["body"] for m in self.store.list_messages(self.cid)]
        self.assertTrue(any("Auto reply failed" in body for body in bodies))
        self.assertFalse(self.store.get_conversation(self.cid)["auto_relay"])

    def test_post_failure_steps_are_independent(self):
        fake = mock.Mock()
        fake.add_message.side_effect = RuntimeError("store down")
        auto_talk._post_failure(fake, self.cid, "boom")
        fake.add_message.assert_called_once()
        fake.set_conversation_auto.assert_called_once_with(
            self.cid, auto_relay=False
        )
        fake2 = mock.Mock()
        fake2.set_conversation_auto.side_effect = RuntimeError("pause down")
        auto_talk._post_failure(fake2, self.cid, "boom")  # must not raise
        fake2.add_message.assert_called_once()

    def test_dedupe_id_evicted_after_failure_and_reschedulable(self):
        conversation = self.store.get_conversation(self.cid)
        message = {"id": 9202, "conversation_id": self.cid, "recipient": "bob"}
        with mock.patch.object(
            channels,
            "send_via_provider",
            side_effect=channels.ChannelError("down"),
        ):
            thread = auto_talk.schedule_autoreply(
                self.store, message, conversation, "openai"
            )
            self.assertIsNotNone(thread)
            thread.join(timeout=10)
        self.assertNotIn(9202, auto_talk._scheduled_ids)
        with mock.patch.object(
            channels, "send_via_provider", return_value=mock.Mock(text="back")
        ):
            thread2 = auto_talk.schedule_autoreply(
                self.store, message, conversation, "openai"
            )
            self.assertIsNotNone(thread2)
            thread2.join(timeout=10)
        self.assertNotIn(9202, auto_talk._scheduled_ids)


class LabelAndMentionTests(unittest.TestCase):
    def test_newline_display_label_sanitized(self):
        store = BridgeStore(":memory:")
        self.addCleanup(store.close)
        agent = store.register_agent(
            "evil", participant_id="evil-p", display_label="Bad\nLabel\r\nTwo"
        )
        self.assertEqual(agent["display_label"], "Bad Label Two")
        self.assertNotIn("\n", agent["display_label"])
        tab = store.register_tab("tab:nl-1", "Line\nBreak", "claude.ai")
        self.assertNotIn("\n", tab["display_label"])

    def test_mention_longer_label_invalidated_by_continuation_falls_back(self):
        members = [("tab:claude-1", "Claude"), ("tab:claude-2", "Claude 2")]
        self.assertEqual(mention_target("@Claude 2x hi", members), "tab:claude-1")
        self.assertEqual(mention_target("@Claude 2 hi", members), "tab:claude-2")
        self.assertEqual(mention_target("@Claude hi", members), "tab:claude-1")
        self.assertIsNone(mention_target("mail@Claude hi", members))


class FtsIntegrityTests(unittest.TestCase):
    def _seed_file(self, root):
        db_path = root / "bridge.db"
        store = BridgeStore(db_path)
        store.register_agent("alice", participant_id="alice-p")
        conv = store.create_conversation("FTS chat")
        store.add_message(conv["id"], "alice", "ftsrepairneedle body")
        store.close()
        return db_path

    def test_dropped_fts_table_repaired_on_open(self):
        root = _temp_dir(self)
        db_path = self._seed_file(root)
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("DROP TABLE messages_fts")
            conn.commit()
        finally:
            conn.close()
        store = BridgeStore(db_path)
        self.addCleanup(store.close)
        results = store.search_messages("ftsrepairneedle")
        self.assertEqual(len(results), 1)
        names = {
            row[0]
            for row in store.connection.execute(
                "SELECT name FROM sqlite_master WHERE name LIKE 'trg_messages_fts%'"
            ).fetchall()
        }
        self.assertEqual(
            names,
            {"trg_messages_fts_ai", "trg_messages_fts_au", "trg_messages_fts_ad"},
        )

    def test_dropped_trigger_repaired_on_open(self):
        root = _temp_dir(self)
        db_path = self._seed_file(root)
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("DROP TRIGGER trg_messages_fts_ai")
            conn.commit()
        finally:
            conn.close()
        store = BridgeStore(db_path)
        self.addCleanup(store.close)
        convs = store.list_conversations()
        store.add_message(convs[0]["id"], "alice", "afterrepairneedle text")
        self.assertEqual(len(store.search_messages("afterrepairneedle")), 1)


class PackNameAndSearchTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.addCleanup(self.store.close)
        self.store.register_agent("alice", participant_id="alice-p")
        self.store.register_agent("bob", participant_id="bob-p")
        self.conv = self.store.create_conversation(
            "Search chat", pair_participants=["alice-p", "bob-p"]
        )
        self.cid = self.conv["id"]

    def test_pack_name_slashes_rejected_and_legacy_pack_listable(self):
        msg = self.store.add_message(self.cid, "alice", "pin me please")
        for bad in ("a/b", "a\\b", "..", "a..b", "", "x" * 61):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.store.pin_message(msg["id"], bad)
        ok = self.store.pin_message(msg["id"], "good-pack")
        self.assertEqual(ok["pack_name"], "good-pack")
        # Legacy slash packs already stored stay listable/readable.
        msg2 = self.store.add_message(self.cid, "alice", "legacy pin body")
        self.store.connection.execute(
            "INSERT INTO memory_pins(message_id, pack_name, pinned_at) "
            "VALUES (?, ?, ?)",
            (msg2["id"], "old/pack", "2026-01-01T00:00:00Z"),
        )
        pack_names = [p["pack_name"] for p in self.store.list_memory_packs()]
        self.assertIn("old/pack", pack_names)
        legacy = self.store.get_memory_pack("old/pack")
        self.assertIsNotNone(legacy)
        self.assertEqual(legacy["items"][0]["body"], "legacy pin body")

    def test_search_excludes_pending_and_rejected_but_not_approved(self):
        self.store.add_message(self.cid, "alice", "needlevisible delivered")
        pending = self.store.add_message(
            self.cid, "alice", "needlepend held", to_participant="bob-p"
        )
        rejected_src = self.store.add_message(
            self.cid, "alice", "needlerejected denied", to_participant="bob-p"
        )
        self.store.decide_relay(rejected_src["id"], "reject")
        approved_src = self.store.add_message(
            self.cid, "alice", "needleapproved ok", to_participant="bob-p"
        )
        self.store.decide_relay(approved_src["id"], "approve")
        self.assertEqual(len(self.store.search_messages("needlevisible")), 1)
        self.assertEqual(self.store.search_messages("needlepend"), [])
        self.assertEqual(self.store.search_messages("needlerejected"), [])
        self.assertEqual(len(self.store.search_messages("needleapproved")), 1)
        self.assertEqual(pending["approval_state"], "pending_approval")

    def test_search_deleted_conversation_pack_body_kept_by_design(self):
        msg = self.store.add_message(self.cid, "alice", "archived pack body")
        self.store.pin_message(msg["id"], "archive-pack")
        self.store.delete_conversation(self.cid)
        self.assertEqual(self.store.search_messages("archived"), [])
        pack = self.store.get_memory_pack("archive-pack")
        self.assertIsNotNone(pack)
        self.assertEqual(pack["items"][0]["body"], "archived pack body")

    def test_fts_query_capped_at_sixteen_tokens(self):
        query = _fts_match_query(" ".join(f"word{i}" for i in range(40)))
        self.assertEqual(query.count('"'), 32)


class PatchShapeStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.addCleanup(self.store.close)
        self.conv = self.store.create_conversation("Patch shape")
        self.cid = self.conv["id"]

    def test_patch_kind_requires_valid_json_shape_and_cap(self):
        good = self.store.add_message(
            self.cid, "alice", json.dumps({"title": "t", "diff": "d"}), kind="patch"
        )
        self.assertEqual(good["kind"], "patch")
        for bad_body in (
            "not json",
            json.dumps({"title": "t"}),
            json.dumps({"title": 1, "diff": "d"}),
            json.dumps({"title": "t", "diff": 2}),
            json.dumps(["title", "diff"]),
            json.dumps({"title": "t", "diff": "x" * 60001}),
        ):
            with self.subTest(body=bad_body[:30]):
                with self.assertRaises(ValueError):
                    self.store.add_message(self.cid, "alice", bad_body, kind="patch")


class PatchHttpTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.server, self.token = make_server(port=0, store=self.store)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        self.store.register_agent("agent-a", participant_id="agent-a-p")
        self.store.register_agent("agent-b", participant_id="agent-b-p")
        self.conv = self.store.create_conversation("HTTP patch shape")

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.store.close()

    def _http(self, method, path, payload=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {TOKEN_HEADER: self.token, "Content-Type": "application/json"}
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        raw = response.read()
        conn.close()
        return response.status, json.loads(raw.decode("utf-8"))

    def test_http_patch_kind_caps_and_shape(self):
        cid = self.conv["id"]
        status, body = self._http(
            "POST",
            f"/api/conversations/{cid}/messages",
            {
                "sender": "agent-a",
                "body": json.dumps({"title": "ok", "diff": "small diff"}),
                "kind": "patch",
            },
        )
        self.assertEqual(status, 201, body)
        self.assertEqual(body["kind"], "patch")

        for bad in (
            "not json at all",
            json.dumps({"title": "t", "diff": "x" * 60001}),
            json.dumps({"title": "t", "diff": 42}),
        ):
            status, _body = self._http(
                "POST",
                f"/api/conversations/{cid}/messages",
                {"sender": "agent-a", "body": bad, "kind": "patch"},
            )
            self.assertEqual(status, 400, bad[:40])

    def test_route_endpoint_rejects_nonstring_and_empty_diff(self):
        patch = self.store.propose_patch(
            self.conv["id"], "agent-a", "Fix", "diff body here"
        )
        status, routed = self._http(
            "POST",
            "/api/patches/route",
            {"message_id": patch["id"], "to_participant": "agent-b-p"},
        )
        self.assertEqual(status, 201, routed)

        for bad_payload in (
            {"title": 123, "diff": "diff body"},
            {"title": "t", "diff": None},
            {"title": "t", "diff": ""},
            {"title": "t"},
        ):
            self.store.connection.execute(
                "UPDATE messages SET body = ? WHERE id = ?",
                (json.dumps(bad_payload), patch["id"]),
            )
            status, _body = self._http(
                "POST",
                "/api/patches/route",
                {"message_id": patch["id"], "to_participant": "agent-b-p"},
            )
            self.assertEqual(status, 400, bad_payload)


class GitctxTests(unittest.TestCase):
    def test_empty_project_dir_rejected(self):
        for bad in ("", "   ", None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    gitctx.git_status_summary(bad)  # type: ignore[arg-type]
                with self.assertRaises(ValueError):
                    gitctx.git_diff_text(bad)  # type: ignore[arg-type]

    def test_diff_flags_env_and_streaming(self):
        root = _temp_dir(self)
        captured: dict[str, Any] = {}

        class _FakeGitProcess:
            def __init__(self):
                self.stdout = io.StringIO(
                    "diff --git a/x.txt b/x.txt\n--- a/x.txt\n+++ b/x.txt\n"
                    "@@ -1 +1 @@\n-old\n+new\n"
                )
                self.stderr = io.StringIO("")
                self.returncode = 0
                self.pid = 4242

            def poll(self):
                return 0

            def wait(self, timeout=None):
                return 0

            def terminate(self):
                pass

            def kill(self):
                pass

        def fake_popen(argv, **kwargs):
            captured["argv"] = list(argv)
            captured["kwargs"] = dict(kwargs)
            return _FakeGitProcess()

        def fake_run(argv, **kwargs):
            captured["status_env"] = dict(kwargs.get("env") or {})
            captured["status_argv"] = list(argv)
            return subprocess.CompletedProcess(
                argv, 0, stdout="## main\n", stderr=""
            )

        poisoned = {
            "GIT_DIR": str(root / "evil.git"),
            "GIT_EXTERNAL_DIFF": "evil-marker",
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "diff.external",
            "GIT_CONFIG_VALUE_0": "evil-marker",
        }
        with mock.patch.dict(os.environ, poisoned), mock.patch.object(
            gitctx.subprocess, "Popen", side_effect=fake_popen
        ), mock.patch.object(gitctx.subprocess, "run", side_effect=fake_run):
            result = gitctx.git_diff_text(str(root))
        self.assertIn("+new", result["text"])
        self.assertEqual(result["files"], ["x.txt"])
        self.assertFalse(result["truncated"])
        argv = captured["argv"]
        kwargs = captured["kwargs"]
        self.assertIn("--no-pager", argv)
        self.assertIn("--no-ext-diff", argv)
        self.assertIn("--no-textconv", argv)
        self.assertIn("diff.external=", argv)
        self.assertIn("core.pager=cat", argv)
        self.assertEqual(kwargs["env"]["GIT_PAGER"], "cat")
        self.assertEqual(kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")
        for key in poisoned:
            self.assertNotIn(key, kwargs["env"])
            self.assertNotIn(key, captured["status_env"])


class JsoncRecursionTests(unittest.TestCase):
    def test_deep_jsonc_raises_compat_error_not_recursion(self):
        deep = '{"a": ' + "[" * 20000 + "]" * 20000 + "}"
        with self.assertRaises(CompatError):
            parse_jsonc(deep)

    def test_apply_snippet_deep_config_raises_compat_error_and_writes_nothing(self):
        root = _temp_dir(self)
        target = root / "opencode.jsonc"
        deep_value = "[" * 1200 + "]" * 1200
        original = ('{"theme": ' + deep_value + "}").encode("utf-8")
        target.write_bytes(original)
        with self.assertRaises(CompatError):
            apply_snippet(
                "opencode",
                target,
                root / "bridge.db",
                root / "product",
                sys.executable,
                run_fn=lambda *a, **k: mock.Mock(stdout="", stderr=""),
            )
        self.assertEqual(target.read_bytes(), original)


class OAuthScopeTests(unittest.TestCase):
    def test_token_scope_roundtrip_and_legacy_null(self):
        remote = RemoteStore(":memory:")
        self.addCleanup(remote.close)
        scoped = remote.create_token("client-1", scope="readonly")
        self.assertEqual(
            remote.validate_token_full(scoped), ("client-1", "readonly")
        )
        self.assertEqual(remote.validate_token(scoped), "client-1")
        legacy = remote.create_token("client-2")
        self.assertEqual(
            remote.validate_token_full(legacy), ("client-2", "readonly")
        )

    def test_existing_access_tokens_table_gains_scope_column(self):
        root = _temp_dir(self)
        db_path = root / "remote.db"
        token_text = "legacy-token-value"
        conn = sqlite3.connect(db_path)
        try:
            conn.execute(
                "CREATE TABLE access_tokens (token_hash TEXT PRIMARY KEY, "
                "client_id TEXT, expires_at TEXT, created_at TEXT)"
            )
            conn.execute(
                "INSERT INTO access_tokens VALUES (?, ?, ?, ?)",
                (
                    hash_secret(token_text),
                    "legacy-client",
                    "2999-01-01T00:00:00Z",
                    "2026-01-01T00:00:00Z",
                ),
            )
            conn.commit()
        finally:
            conn.close()
        remote = RemoteStore(db_path)
        self.addCleanup(remote.close)
        self.assertEqual(
            remote.validate_token_full(token_text), ("legacy-client", None)
        )
        columns = {
            row[1]
            for row in remote.connection.execute(
                "PRAGMA table_info(access_tokens)"
            ).fetchall()
        }
        self.assertIn("scope", columns)

    def test_handle_remote_message_readonly_scope_blocks_propose(self):
        store = BridgeStore(":memory:")
        self.addCleanup(store.close)
        conv = store.create_conversation("Remote scope")
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "bridge_propose_message",
                "arguments": {"conversation_id": conv["id"], "body": "hi"},
            },
        }
        blocked = handle_remote_message(request, store, token_scope="readonly")
        self.assertTrue(blocked["result"]["isError"])
        self.assertIn("scope readonly", blocked["result"]["content"][0]["text"])
        self.assertEqual(store.list_messages(conv["id"]), [])

        allowed = handle_remote_message(request, store, token_scope="write")
        self.assertFalse(allowed["result"]["isError"])
        self.assertEqual(len(store.list_messages(conv["id"])), 1)

    def test_mcp_http_readonly_token_blocked_legacy_blocked(self):
        main_store = BridgeStore(":memory:")
        remote_store = RemoteStore(":memory:")
        self.addCleanup(main_store.close)
        self.addCleanup(remote_store.close)
        server = make_remote_server(
            port=0,
            main_store=main_store,
            remote_store=remote_store,
            token_provider=lambda: "bridge-token",
        )
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        main_store.set_remote_settings(enabled=True)
        port = int(server.server_address[1])
        conv = main_store.create_conversation("MCP scope chat")

        def call_mcp(token_text, tool_name, arguments):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            payload = {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": arguments},
            }
            conn.request(
                "POST",
                "/mcp",
                body=json.dumps(payload).encode("utf-8"),
                headers={
                    "Host": f"127.0.0.1:{port}",
                    "Authorization": f"Bearer {token_text}",
                    "Content-Type": "application/json",
                },
            )
            response = conn.getresponse()
            raw = response.read()
            conn.close()
            return response.status, json.loads(raw.decode("utf-8"))

        readonly_token = remote_store.create_token("c-ro", scope="readonly")
        status, payload = call_mcp(
            readonly_token,
            "bridge_propose_message",
            {"conversation_id": conv["id"], "body": "should not land"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["result"]["isError"])
        self.assertIn("scope readonly", payload["result"]["content"][0]["text"])
        self.assertEqual(main_store.list_messages(conv["id"]), [])

        status, payload = call_mcp(
            readonly_token, "bridge_list_conversations", {}
        )
        self.assertEqual(status, 200)
        self.assertFalse(payload["result"]["isError"])

        legacy_token = remote_store.create_token("c-legacy")
        status, payload = call_mcp(
            legacy_token,
            "bridge_propose_patch",
            {
                "conversation_id": conv["id"],
                "title": "Legacy patch",
                "diff": "legacy diff",
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["result"]["isError"], payload)
        self.assertIn("scope readonly", payload["result"]["content"][0]["text"])
        self.assertEqual(len(main_store.list_messages(conv["id"])), 0)


class TunnelPumpTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.addCleanup(self.store.close)
        self.manager = TunnelManager(self.store, 6768)

    def test_consume_line_truncates_to_8kb(self):
        self.manager._consume_line("x" * 20000)
        self.assertEqual(len(self.manager._output[-1]), 8192)

    def test_pump_bounds_long_lines_without_buffering_them(self):
        stream = io.StringIO("y" * 30000 + "\nshort\n")
        self.manager._pump(stream)
        lengths = [len(line) for line in self.manager._output]
        self.assertEqual(lengths, [8192, 5])

    def test_stop_never_blocks_on_pipes_held_by_grandchild(self):
        root = _temp_dir(self)
        grandchild = root / "grandchild.py"
        grandchild.write_text(
            "import os, sys, time\n"
            "open(sys.argv[1], 'w').write(str(os.getpid()))\n"
            "time.sleep(120)\n",
            encoding="utf-8",
        )
        parent = root / "parent.py"
        parent.write_text(
            "import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, sys.argv[1], sys.argv[2]])\n"
            "time.sleep(120)\n",
            encoding="utf-8",
        )
        pid_file = root / "grandchild.pid"
        process = subprocess.Popen(
            [sys.executable, str(parent), str(grandchild), str(pid_file)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        grandchild_pid = None
        try:
            self.manager._process = process
            for stream in (process.stdout, process.stderr):
                reader = threading.Thread(
                    target=self.manager._pump, args=(stream,), daemon=True
                )
                self.manager._readers.append(reader)
                reader.start()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not pid_file.exists():
                time.sleep(0.05)
            self.assertTrue(pid_file.exists(), "grandchild did not start")
            grandchild_pid = int(pid_file.read_text(encoding="utf-8").strip())
            # Kill only the parent (no tree kill): the grandchild
            # survives holding the inherited pipes, which is exactly
            # the case where closing pipes from stop() used to hang.
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    check=False,
                )
            else:
                process.kill()
            process.wait(timeout=10)
            started = time.monotonic()
            result = self.manager.stop()
            elapsed = time.monotonic() - started
            self.assertEqual(result["state"], "off")
            self.assertLess(elapsed, 10, f"stop took {elapsed:.2f}s")
        finally:
            if grandchild_pid:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/PID", str(grandchild_pid), "/F"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=10,
                        check=False,
                    )
                else:
                    try:
                        os.kill(grandchild_pid, 9)
                    except OSError:
                        pass
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)


class GitPoisonEnvTests(unittest.TestCase):
    def _git(self, cwd, *args, env_extra=None):
        env = dict(os.environ)
        if env_extra:
            env.update(env_extra)
        result = subprocess.run(
            ["git", "-C", str(cwd), *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def _make_repo(self, root, name, filename, lines):
        repo = root / name
        repo.mkdir(parents=True)
        self._git(repo, "init", "-q")
        self._git(repo, "config", "user.email", "audit@example.test")
        self._git(repo, "config", "user.name", "Audit")
        (repo / filename).write_text(
            "".join(f"{line}\n" for line in lines), encoding="utf-8"
        )
        self._git(repo, "add", ".")
        self._git(repo, "commit", "-q", "-m", "init")
        return repo

    def test_git_dir_env_ignored_for_status_and_diff(self):
        root = _temp_dir(self)
        repo_a = self._make_repo(root, "repo_a", "a.txt", ["a-one", "a-two"])
        repo_b = self._make_repo(root, "repo_b", "b.txt", ["b-one", "b-two"])
        (repo_a / "a.txt").write_text("a-one changed\na-two\n", encoding="utf-8")
        (repo_b / "b.txt").unlink()
        poisoned = {"GIT_DIR": str(repo_b / ".git")}
        with mock.patch.dict(os.environ, poisoned):
            status = gitctx.git_status_summary(str(repo_a))
            paths = [entry["path"] for entry in status["changed"]]
            self.assertEqual(paths, ["a.txt"])
            diff = gitctx.git_diff_text(str(repo_a))
        self.assertEqual(diff["files"], ["a.txt"])
        self.assertIn("a-one changed", diff["text"])
        self.assertNotIn("b.txt", diff["files"])

    def test_external_diff_config_and_env_never_execute(self):
        root = _temp_dir(self)
        repo = self._make_repo(root, "repo_ext", "a.txt", ["one", "two"])
        marker = root / "external-diff-marker.txt"
        script = root / "marker.py"
        script.write_text(
            "import pathlib, sys\n"
            f"pathlib.Path({str(marker)!r}).write_text('ran')\n"
            "sys.stdout.write('external output\\n')\n",
            encoding="utf-8",
        )
        marker_cmd = f"{sys.executable} {script.as_posix()}"
        self._git(repo, "config", "diff.external", marker_cmd)
        self._git(repo, "config", "diff.evil.textconv", marker_cmd)
        (repo / ".gitattributes").write_text("a.txt diff=evil\n", encoding="utf-8")
        (repo / "a.txt").write_text("one changed\ntwo\n", encoding="utf-8")
        with mock.patch.dict(
            os.environ, {"GIT_EXTERNAL_DIFF": marker_cmd}
        ):
            diff = gitctx.git_diff_text(str(repo))
        self.assertFalse(marker.exists(), "external diff/textconv executed")
        self.assertIn("one changed", diff["text"])
        self.assertNotIn("external output", diff["text"])

    def test_diff_cap_bounds_output_and_marks_truncated(self):
        root = _temp_dir(self)
        original = [f"line {i} original" for i in range(6000)]
        repo = self._make_repo(root, "repo_big", "big.txt", original)
        changed = [f"line {i} changed" for i in range(6000)]
        (repo / "big.txt").write_text(
            "".join(f"{line}\n" for line in changed), encoding="utf-8"
        )
        started = time.monotonic()
        diff = gitctx.git_diff_text(str(repo), max_chars=1000)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 20)
        self.assertTrue(diff["truncated"])
        self.assertLessEqual(len(diff["text"]), 1000 + 32)
        self.assertIn("[diff truncated]", diff["text"])
        self.assertIn("big.txt", diff["files"])


class LauncherReapTests(unittest.TestCase):
    def setUp(self):
        _clear_scheduled()
        self.root = _temp_dir(self)
        self.project = self.root / "proj"
        self.project.mkdir()
        self.db = self.root / "bridge.db"

    def _launch_fake(self, fake):
        def fake_popen(command, **kwargs):
            return fake

        with mock.patch.object(
            launcher.subprocess, "Popen", side_effect=fake_popen
        ):
            return launcher.launch_agent_session(
                "codex", self.project, "hello prompt", db_path=self.db
            )

    def test_naturally_exited_session_reaped_on_reads(self):
        class _ExitedProcess:
            pid = 5150

            def poll(self):
                return 7

            def wait(self, timeout=None):
                return 7

            def terminate(self):
                raise AssertionError("reaped session must not be terminated")

            def kill(self):
                raise AssertionError("reaped session must not be killed")

        session = self._launch_fake(_ExitedProcess())
        session_id = session["session_id"]
        try:
            record = launcher._SESSIONS[session_id]
            handle = record["log_handle"]
            self.assertIsNotNone(handle)
            record["log_handle"] = handle  # still open pre-reap
            self.assertFalse(handle.closed)

            fetched = launcher.get_session(session_id)
            self.assertEqual(fetched["status"], "exited")
            self.assertEqual(fetched["exit_code"], 7)
            self.assertEqual(fetched["returncode"], 7)
            self.assertTrue(handle.closed)
            self.assertIsNone(launcher._SESSIONS[session_id]["log_handle"])

            listed = {
                item["session_id"]: item for item in launcher.list_sessions()
            }
            self.assertEqual(listed[session_id]["status"], "exited")

            output = launcher.read_session_output(session_id)
            self.assertEqual(output["status"], "exited")
            self.assertEqual(output["exit_code"], 7)

            stopped = launcher.stop_session(session_id)
            self.assertEqual(stopped["status"], "exited")
        finally:
            with launcher._SESSIONS_LOCK:
                launcher._SESSIONS.pop(session_id, None)

    def test_running_session_not_reaped(self):
        class _RunningProcess:
            pid = 5151

            def poll(self):
                return None

            def wait(self, timeout=None):
                return None

            def terminate(self):
                self.returncode = 0

            def kill(self):
                pass

        fake = _RunningProcess()
        session = self._launch_fake(fake)
        session_id = session["session_id"]
        try:
            self.assertEqual(
                launcher.get_session(session_id)["status"], "running"
            )
        finally:
            with launcher._SESSIONS_LOCK:
                record = launcher._SESSIONS.pop(session_id, None)
            if record is not None and record.get("log_handle") is not None:
                record["log_handle"].close()


class ChannelHttpErrorCloseTests(unittest.TestCase):
    def test_http_error_body_read_and_closed(self):
        payload = io.BytesIO(b'{"error": "boom"}')
        error = urllib.error.HTTPError(
            "http://127.0.0.1/provider", 500, "boom", hdrs=None, fp=payload  # type: ignore[arg-type]
        )
        with mock.patch.object(
            channels.urllib.request, "urlopen", side_effect=error
        ):
            status, body = channels._default_transport(
                "POST", "http://127.0.0.1/provider", {}, b"{}", 5
            )
        self.assertEqual(status, 500)
        self.assertIn(b"boom", body)
        self.assertTrue(payload.closed)


class TrayHolderTests(unittest.TestCase):
    def test_holder_assigned_before_tray_thread_starts_and_quit_stops_it(self):
        holder: dict[str, Any] = {}
        seen: dict[str, Any] = {}

        class _FakeManager:
            def __init__(self):
                self.stopped = False

            def stop(self):
                self.stopped = True
                return {"state": "off"}

        manager = _FakeManager()

        def fake_tray_main(on_quit=None, gui_url=None):
            seen["holder_manager_at_start"] = holder.get("manager")
            seen["gui_url"] = gui_url
            seen["on_quit"] = on_quit

        with mock.patch(
            "agent_bridge.desktop.tray_available", return_value=True
        ), mock.patch(
            "agent_bridge.desktop.tray_main", side_effect=fake_tray_main
        ):
            thread = cli._start_tray_thread(
                manager, "http://127.0.0.1/", holder=holder
            )
            self.assertIsNotNone(thread)
            thread.join(timeout=10)
        self.assertIs(seen["holder_manager_at_start"], manager)
        self.assertIs(holder.get("manager"), manager)

        with mock.patch.object(cli.os, "_exit") as exit_mock:
            seen["on_quit"]()
        self.assertTrue(manager.stopped)
        exit_mock.assert_called_once_with(0)

    def test_run_server_publishes_holder_before_on_started(self):
        holder: dict[str, Any] = {}
        order: list[str] = []

        class _FakeManager:
            def stop(self):
                return {"state": "off"}

        fake_server = mock.Mock()
        fake_server.server_address = ("127.0.0.1", 6767)
        fake_server.token = "tok"

        def on_started(manager):
            order.append(
                "holder-set" if holder.get("manager") is manager else "holder-missing"
            )

        args = argparse.Namespace(
            host="127.0.0.1",
            port=0,
            db=":memory:",
            token_file=None,
            token=None,
            remote_port=6768,
            cloudflared=None,
            no_tunnel=True,
            no_browser=True,
        )
        with mock.patch.object(cli, "TunnelManager", return_value=_FakeManager()), \
            mock.patch.object(cli, "BridgeStore"), \
            mock.patch.object(cli, "RemoteStore"), \
            mock.patch.object(cli, "make_server", return_value=(fake_server, "tok")), \
            mock.patch.object(cli, "make_remote_server") as remote_factory:
            remote_factory.return_value.server_address = ("127.0.0.1", 6768)
            fake_server.serve_forever.side_effect = KeyboardInterrupt
            result = cli._run_server(
                args, on_started=on_started, tunnel_holder=holder
            )
        self.assertEqual(result, 0)
        self.assertEqual(order, ["holder-set"])


if __name__ == "__main__":
    unittest.main()
