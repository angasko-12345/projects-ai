import argparse
import http.client
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from agent_bridge import auto_talk, cli
from agent_bridge.client import BridgeClient, BridgeError
from agent_bridge.launcher import _terminate_tree, launch_agent_session, stop_session
from agent_bridge.remote_server import (
    _valid_redirect_uri,
    handle_remote_message,
    make_remote_server,
)
from agent_bridge.remote_store import RemoteStore
from agent_bridge.routing import mention_target
from agent_bridge.server import make_server
from agent_bridge.store import BridgeStore, _clamp_limit, _effective_max, _redact


def _temp_dir(test_case):
    tmp_root = Path(r"D:\tmp")
    kwargs = {"dir": str(tmp_root)} if tmp_root.is_dir() else {}
    tmp = tempfile.TemporaryDirectory(**kwargs)
    test_case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


def _raw(port, method, path, body=None, headers=None, raw_body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    if raw_body is not None:
        payload = raw_body
    elif body is not None:
        payload = json.dumps(body).encode("utf-8")
    else:
        payload = None
    request_headers = dict(headers or {})
    if payload is not None:
        request_headers.setdefault("Content-Type", "application/json")
    conn.request(method, path, body=payload, headers=request_headers)
    response = conn.getresponse()
    data = response.read()
    status = response.status
    response_headers = dict(response.getheaders())
    conn.close()
    try:
        parsed = json.loads(data.decode("utf-8")) if data else {}
    except ValueError:
        parsed = {"_text": data.decode("utf-8", errors="replace")}
    return status, parsed, response_headers, data


class StoreAuditTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.addCleanup(self.store.close)

    def _pair(self, title="Pair", **kwargs):
        self.store.register_agent("alice", participant_id="alice-p", display_label="Alice")
        self.store.register_agent("bob", participant_id="bob-p", display_label="Bob")
        return self.store.create_conversation(
            title, pair_participants=["alice-p", "bob-p"], **kwargs
        )

    def test_f2_spent_budget_pends_even_in_direct_mode(self):
        conv = self._pair(max_turns=2)
        cid = conv["id"]
        self.store.set_relay_mode("direct")
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=2)
        first = self.store.add_message(cid, "alice", "one", to_participant="bob-p")
        second = self.store.add_message(cid, "alice", "two", to_participant="bob-p")
        self.assertIsNone(first["approval_state"])
        self.assertIsNone(second["approval_state"])
        third = self.store.add_message(cid, "alice", "three", to_participant="bob-p")
        self.assertEqual(third["approval_state"], "pending_approval")
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 2)
        # An explicit Continue (reset) with auto re-enabled delivers again.
        self.store.set_conversation_auto(cid, auto_relay=True, reset_turns=True)
        fourth = self.store.add_message(cid, "alice", "four", to_participant="bob-p")
        self.assertIsNone(fourth["approval_state"])

    def test_f2_f5_legacy_zero_max_treated_as_five(self):
        self.assertEqual(_effective_max(0), 5)
        self.assertEqual(_effective_max(None), 5)
        self.assertEqual(_effective_max(3), 3)
        conv = self._pair(max_turns=5)
        cid = conv["id"]
        self.store.connection.execute(
            "UPDATE conversations SET max_turns = 0, auto_turns_used = 5, "
            "auto_relay = 0 WHERE id = ?",
            (cid,),
        )
        stored = self.store.get_conversation(cid)
        self.assertEqual(stored["max_turns"], 5)
        self.assertEqual(stored["auto_state"], "paused")
        sent = self.store.add_message(cid, "alice", "over", to_participant="bob-p")
        self.assertEqual(sent["approval_state"], "pending_approval")

    def test_f3_display_label_sender_resolves(self):
        self.store.register_tab("tab:claude-1", "Claude 1", "claude.ai")
        self.store.register_tab("tab:claude-2", "Claude 2", "claude.ai")
        conv = self.store.create_conversation(
            "Labels", pair_participants=["tab:claude-1", "tab:claude-2"]
        )
        cid = conv["id"]
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=10)
        sent = self.store.add_message(cid, "Claude 1", "hello by label")
        self.assertEqual(sent["to_participant"], "tab:claude-2")

    def test_f3_recipient_overwritten_by_stored_target(self):
        conv = self._pair()
        cid = conv["id"]
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=10)
        sent = self.store.add_message(
            cid, "alice", "hi", recipient="mallory", to_participant="bob-p"
        )
        self.assertEqual(sent["to_participant"], "bob-p")
        self.assertEqual(sent["recipient"], "bob")

    def test_f3_judge_explicit_recipient_naming_member_consumes(self):
        self.store.register_tab("tab:claude-1", "Claude 1", "claude.ai")
        self.store.register_tab("tab:claude-2", "Claude 2", "claude.ai")
        self.store.register_tab("tab:judge-1", "Judge", "claude.ai")
        conv = self.store.create_conversation(
            "Judge chat",
            pair_participants=["tab:claude-1", "tab:claude-2", "tab:judge-1"],
            routing_mode="judge",
            judge_participant="tab:judge-1",
        )
        cid = conv["id"]
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=10)
        sent = self.store.add_message(cid, "tab:claude-1", "for two", recipient="Claude 2")
        self.assertEqual(sent["to_participant"], "tab:claude-2")
        self.assertEqual(sent["recipient"], "tab:claude-2")
        self.assertIsNone(sent["approval_state"])
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 1)

    def test_f6_judge_nonmember_provider_consumes_and_pends(self):
        self.store.register_tab("tab:claude-1", "Claude 1", "claude.ai")
        self.store.register_tab("tab:judge-1", "Judge", "claude.ai")
        conv = self.store.create_conversation(
            "Provider judge",
            pair_participants=["tab:claude-1", "tab:judge-1"],
            routing_mode="judge",
            judge_participant="tab:judge-1",
        )
        cid = conv["id"]
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=1)
        first = self.store.add_message(cid, "openai", "reply one", kind="response")
        self.assertEqual(first["recipient"], "*")
        self.assertIsNone(first["approval_state"])
        self.assertEqual(self.store.get_conversation(cid)["auto_turns_used"], 1)
        second = self.store.add_message(cid, "openai", "reply two", kind="response")
        self.assertEqual(second["recipient"], "*")
        self.assertEqual(second["approval_state"], "pending_approval")

    def test_f4_deleted_conversation_not_writable_or_pollable(self):
        conv = self._pair()
        cid = conv["id"]
        sent = self.store.add_message(cid, "alice", "before delete")
        self.store.delete_conversation(cid)
        with self.assertRaises(ValueError) as ctx:
            self.store.add_message(cid, "alice", "after delete")
        self.assertEqual(str(ctx.exception), "conversation is deleted")
        self.assertEqual(self.store.poll_messages("bob"), [])
        history = self.store.list_messages(cid)
        self.assertEqual([m["id"] for m in history], [sent["id"]])

    def test_f8_limit_clamps(self):
        self.assertEqual(_clamp_limit(0), 100)
        self.assertEqual(_clamp_limit(-5), 100)
        self.assertEqual(_clamp_limit(None), 100)
        self.assertEqual(_clamp_limit(5000), 1000)
        self.assertEqual(_clamp_limit(7), 7)
        conv = self._pair()
        cid = conv["id"]
        for i in range(3):
            self.store.add_message(cid, "alice", f"m{i}")
        self.assertEqual(len(self.store.list_messages(cid, limit=0)), 3)
        self.assertEqual(len(self.store.list_messages(cid, limit=-1)), 3)
        self.assertEqual(len(self.store.poll_messages("bob", limit=10000)), 3)

    def test_f9_task_unknown_refs_raise_keyerror(self):
        with self.assertRaises(KeyError):
            self.store.create_task("t", project_id=9999)
        with self.assertRaises(KeyError):
            self.store.create_task("t", conversation_id=9999)

    def test_f16_tilde_db_path_expanded(self):
        root = _temp_dir(self)
        fake_home = str(root)
        with mock.patch.dict(os.environ, {"USERPROFILE": fake_home, "HOME": fake_home}):
            store = BridgeStore("~/bridge-audit.db")
            try:
                self.assertTrue(store._path_text.startswith(fake_home))
                self.assertNotIn("~", store._path_text)
            finally:
                store.close()

    def test_f7_garbage_db_raises_database_error(self):
        root = _temp_dir(self)
        bad = root / "bad.db"
        bad.write_bytes(b"this is not a sqlite database at all" * 4)
        with self.assertRaises(sqlite3.DatabaseError) as ctx:
            BridgeStore(bad)
        self.assertIn("not readable", str(ctx.exception))
        self.assertIn(str(bad), str(ctx.exception))

    def test_f7_add_column_if_missing_skips_existing(self):
        changed = BridgeStore._add_column_if_missing(
            self.store.connection,
            "ALTER TABLE agents ADD COLUMN participant_id TEXT",
        )
        self.assertFalse(changed)

    def test_f10_redact_depth_capped(self):
        deep = current = {}
        for _ in range(80):
            nxt = {}
            current["a"] = nxt
            current = nxt
        cleaned = _redact(deep)
        text = json.dumps(cleaned)
        self.assertIn("[truncated]", text)
        approval = self.store.create_approval("act", "sum", payload={"deep": deep})
        self.assertEqual(approval["status"], "pending")

    def test_f23_mention_left_boundary(self):
        members = [("tab:claude-1", "Claude"), ("tab:claude-2", "Claude 2")]
        self.assertEqual(mention_target("@Claude hi", members), "tab:claude-1")
        self.assertEqual(mention_target("hi @Claude 2", members), "tab:claude-2")
        self.assertIsNone(mention_target("mail@Claude hi", members))
        self.assertIsNone(mention_target("@@Claude hi", members))
        self.assertIsNone(mention_target("x@Claude 2 hi", members))

    def test_f24_display_label_sanitized(self):
        agent = self.store.register_agent(
            "evil", participant_id="evil-p", display_label="  [Bad]\nLabel  "
        )
        self.assertEqual(agent["display_label"], "Bad Label")

    def test_f26_poll_excludes_own_by_participant_or_name(self):
        self.store.register_agent("alice", participant_id="tab:alice-1")
        self.store.register_agent("bob", participant_id="tab:bob-1")
        conv = self.store.create_conversation(
            "Poll id", pair_participants=["tab:alice-1", "tab:bob-1"]
        )
        cid = conv["id"]
        sent = self.store.add_message(cid, "tab:alice-1", "broadcast words")
        self.assertNotIn(sent["id"], [m["id"] for m in self.store.poll_messages("alice")])
        self.assertIn(sent["id"], [m["id"] for m in self.store.poll_messages("bob")])
        sent2 = self.store.add_message(cid, "alice", "by name")
        self.assertNotIn(
            sent2["id"], [m["id"] for m in self.store.poll_messages("tab:alice-1")]
        )

    def test_f6_autotalk_blank_and_missing_conversation(self):
        conv = self._pair()
        cid = conv["id"]
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=5)
        message = {"id": 501, "conversation_id": cid, "recipient": "bob"}
        conversation = self.store.get_conversation(cid)
        fake_result = mock.Mock(text="   ")
        with mock.patch.object(auto_talk.channels, "send_via_provider", return_value=fake_result):
            auto_talk._run_autoreply(self.store, message, conversation, "openai")
        messages = self.store.list_messages(cid)
        self.assertTrue(any("Auto reply failed" in m["body"] for m in messages))
        self.assertFalse(self.store.get_conversation(cid)["auto_relay"])
        # Missing conversation_id logs and returns without touching the store.
        fake_store = mock.Mock()
        auto_talk._run_autoreply(fake_store, {"id": 502}, conversation, "openai")
        fake_store.add_message.assert_not_called()

    def test_f6_autotalk_scheduled_ids_evicted(self):
        conv = self._pair()
        cid = conv["id"]
        self.store.set_conversation_auto(cid, auto_relay=True, max_turns=5)
        message = {"id": 777001, "conversation_id": cid, "recipient": "bob"}
        conversation = self.store.get_conversation(cid)
        with mock.patch.object(
            auto_talk.channels, "send_via_provider", return_value=mock.Mock(text="hi")
        ):
            thread = auto_talk.schedule_autoreply(
                self.store, message, conversation, "openai"
            )
            self.assertIsNotNone(thread)
            thread.join(timeout=10)
        self.assertNotIn(777001, auto_talk._scheduled_ids)


class ServerAuditTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.server, self.token = make_server(port=0, store=self.store)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.port}"
        self.client = BridgeClient(self.base, token=self.token)
        self.addCleanup(self._stop)

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.store.close()

    def _raw(self, method, path, body=None, headers=None, raw_body=None):
        status, parsed, hdrs, _data = _raw(self.port, method, path, body, headers, raw_body)
        return status, parsed, hdrs

    def test_f11_bootstrap_requires_token_or_bootstrap_code(self):
        self.client.register_agent("alice")
        # No Origin and no token: refused, and no cookie is issued.
        status, body, headers = self._raw("GET", "/api/session-bootstrap")
        self.assertEqual(status, 401)
        self.assertEqual(body, {"error": "Missing or wrong bridge token."})
        self.assertNotIn("Set-Cookie", headers)
        # An approved Origin alone no longer earns a cookie.
        status, _body, headers = self._raw(
            "GET",
            "/api/session-bootstrap",
            headers={"Origin": f"http://127.0.0.1:{self.port}"},
        )
        self.assertEqual(status, 401)
        self.assertNotIn("Set-Cookie", headers)
        status, _body, headers = self._raw(
            "GET",
            "/api/session-bootstrap",
            headers={"Origin": "chrome-extension://abcdef"},
        )
        self.assertEqual(status, 401)
        self.assertNotIn("Set-Cookie", headers)
        # A wrong token gets 401 and no cookie.
        status, _body, headers = self._raw(
            "GET",
            "/api/session-bootstrap",
            headers={"X-Agent-Bridge-Token": "wrong-token"},
        )
        self.assertEqual(status, 401)
        self.assertNotIn("Set-Cookie", headers)
        # The header token earns the cookie.
        status, body, headers = self._raw(
            "GET",
            "/api/session-bootstrap",
            headers={"X-Agent-Bridge-Token": self.token},
        )
        self.assertEqual(status, 200)
        self.assertIn("agent_bridge_session=", headers.get("Set-Cookie", ""))

    def test_f11_token_whitespace_stripped(self):
        padded = f"  {self.token}  "
        status, _body, _ = self._raw(
            "GET", "/api/agents", headers={"X-Agent-Bridge-Token": padded}
        )
        self.assertEqual(status, 200)

    def test_f12_rotate_revokes_remote_and_clears_pairing(self):
        remote = mock.Mock()
        self.server.remote_store = remote
        self.server.pairing_codes["pair-code"] = 9999999999.0
        status, _b, headers = self._raw(
            "GET",
            "/api/session-bootstrap",
            headers={
                "Origin": f"http://127.0.0.1:{self.port}",
                "X-Agent-Bridge-Token": self.token,
            },
        )
        self.assertEqual(status, 200)
        cookie = headers["Set-Cookie"].split(";")[0]
        status, body, _ = self._raw(
            "POST", "/api/token/rotate", headers={"Cookie": cookie}
        )
        self.assertEqual(status, 200)
        self.assertIn("token", body)
        self.assertIn("persisted", body)
        remote.revoke_all.assert_called_once()
        self.assertEqual(self.server.pairing_codes, {})

    def test_f12_env_or_explicit_token_not_written_to_file(self):
        root = _temp_dir(self)
        token_file = root / "bridge.token"
        server, token = make_server(
            port=0,
            store=BridgeStore(":memory:"),
            token_file=token_file,
            token="  explicit-token  ",
        )
        try:
            self.assertEqual(token, "explicit-token")
            self.assertEqual(server.token_source, "explicit")
            self.assertFalse(token_file.exists())
        finally:
            server.server_close()
            server.store.close()
        with mock.patch.dict(os.environ, {"AGENT_BRIDGE_TOKEN": " env-token "}):
            server2, token2 = make_server(
                port=0, store=BridgeStore(":memory:"), token_file=token_file
            )
            try:
                self.assertEqual(token2, "env-token")
                self.assertEqual(server2.token_source, "env")
                self.assertFalse(token_file.exists())
            finally:
                server2.server_close()
                server2.store.close()

    def test_f9_task_unknown_project_is_404_and_context_fk_is_400(self):
        with self.assertRaises(BridgeError) as ctx:
            self.client.create_task("t", project_id=9999)
        self.assertEqual(ctx.exception.status, 404)
        with self.assertRaises(BridgeError) as ctx:
            self.client.add_context(9999, "k", "v")
        self.assertEqual(ctx.exception.status, 400)

    def test_f10_priority_and_body_validation(self):
        headers = {"X-Agent-Bridge-Token": self.token}
        for bad_priority in (True, 1.9, {"x": 1}, [1]):
            status, _b, _h = self._raw(
                "POST", "/api/tasks", {"title": "t", "priority": bad_priority}, headers
            )
            self.assertEqual(status, 400, bad_priority)
        status, body, _ = self._raw(
            "POST", "/api/tasks", {"title": "t", "priority": 2.0}, headers
        )
        self.assertEqual(status, 201)
        self.assertEqual(body["priority"], 2)
        conv = self.client.create_conversation("Bodies")
        status, _b, _h = self._raw(
            "POST",
            f"/api/conversations/{conv['id']}/messages",
            {"sender": "alice", "body": 123},
            headers,
        )
        self.assertEqual(status, 400)

    def test_f20_pairing_arm_invalid_body_is_400(self):
        status, _b, headers = self._raw(
            "GET",
            "/api/session-bootstrap",
            headers={
                "Origin": f"http://127.0.0.1:{self.port}",
                "X-Agent-Bridge-Token": self.token,
            },
        )
        self.assertEqual(status, 200)
        cookie = headers["Set-Cookie"].split(";")[0]
        status, _b, _h = self._raw(
            "POST",
            "/api/pairing/arm",
            headers={"Cookie": cookie},
            raw_body=b"not json",
        )
        self.assertEqual(status, 400)
        # Empty body is still swallowed and arms a code.
        status, body, _h = self._raw(
            "POST", "/api/pairing/arm", {}, {"Cookie": cookie}
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["code"])
        # Redeem strips surrounding whitespace from the code.
        status, body2, _h = self._raw(
            "POST", "/api/pairing/redeem", {"code": f"  {body['code']}  "}
        )
        self.assertEqual(status, 200)
        self.assertEqual(body2["token"], self.token)

    def test_f25_head_health_only(self):
        status, _b, _h = self._raw("HEAD", "/api/health")
        self.assertEqual(status, 200)
        status, _b, _h = self._raw("HEAD", "/api/agents")
        self.assertEqual(status, 405)

    def test_f15_server_close_sets_shutdown_event(self):
        server, _token = make_server(port=0, store=BridgeStore(":memory:"))
        self.assertFalse(server._shutdown_event.is_set())
        server.server_close()
        self.assertTrue(server._shutdown_event.is_set())
        server.store.close()


class _StubHealth(BaseHTTPRequestHandler):
    payload = b'{"ok": true, "service": "agent-bridge"}'
    status = 200

    def do_GET(self):  # noqa: N802
        body = type(self).payload
        self.send_response(type(self).status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):  # noqa: A002
        pass


class LaunchAndCliAuditTests(unittest.TestCase):
    def _stub(self, payload, status=200):
        handler = type("Stub", (_StubHealth,), {"payload": payload, "status": status})
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return int(server.server_address[1])

    def test_f18_launch_wrong_service_returns_one(self):
        port = self._stub(b'{"ok": true, "service": "something-else"}')
        args = argparse.Namespace(port=port, no_browser=True)
        with mock.patch.object(cli, "_run_server") as run:
            self.assertEqual(cli._launch(args), 1)
            run.assert_not_called()
        port2 = self._stub(b'{"ok": false, "service": "agent-bridge"}')
        args2 = argparse.Namespace(port=port2, no_browser=True)
        with mock.patch.object(cli, "_run_server") as run:
            self.assertEqual(cli._launch(args2), 1)
            run.assert_not_called()

    def test_f18_launch_correct_service_returns_zero(self):
        port = self._stub(b'{"ok": true, "service": "agent-bridge"}')
        args = argparse.Namespace(port=port, no_browser=True)
        with mock.patch.object(cli, "_run_server") as run:
            self.assertEqual(cli._launch(args), 0)
            run.assert_not_called()

    def test_f18_subparser_rejects_abbreviations(self):
        parser = cli._build_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args(["send", "--conv", "1", "--sender", "a", "--body", "b"])

    def test_f17_reconfigure_stdio_called(self):
        class FakeStream:
            def __init__(self):
                self.calls = []

            def reconfigure(self, **kwargs):
                self.calls.append(kwargs)

        out, err = FakeStream(), FakeStream()
        with mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
            cli._reconfigure_stdio()
        self.assertEqual(out.calls[0].get("encoding"), "utf-8")
        self.assertEqual(out.calls[0].get("errors"), "replace")

    def test_f20_env_port_invalid_warns_and_falls_back(self):
        cli._port_warned.clear()
        with mock.patch.dict(os.environ, {"AGENT_BRIDGE_PORT": "nope"}):
            with mock.patch.object(sys, "stderr") as fake_err:
                fake_err.write.return_value = 1
                self.assertEqual(cli._serve_port_default(), 6767)
        # Second call still falls back (warn-once flag is set).
        with mock.patch.dict(os.environ, {"AGENT_BRIDGE_PORT": "nope"}):
            self.assertEqual(cli._serve_port_default(), 6767)
        self.assertIn("serve", cli._port_warned)

    def test_f16_serve_db_default_expanduser(self):
        root = _temp_dir(self)
        fake_home = str(root)
        with mock.patch.dict(
            os.environ,
            {"AGENT_BRIDGE_DB": "~/x.db", "USERPROFILE": fake_home, "HOME": fake_home},
        ):
            value = cli._serve_db_default()
        self.assertTrue(value.startswith(fake_home))
        self.assertNotIn("~", value)


class _NeverDies:
    pid = 424242

    def terminate(self):
        pass

    def kill(self):
        pass

    def wait(self, timeout=None):
        return 0

    def poll(self):
        return None


@unittest.skipUnless(os.name == "nt", "taskkill path is Windows only")
class TerminateTreeTests(unittest.TestCase):
    def test_f22_terminate_tree_kills_real_child(self):
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            self.assertTrue(_terminate_tree(proc))
            self.assertIsNotNone(proc.poll())
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    def test_f22_stop_failed_when_process_survives(self):
        root = _temp_dir(self)
        project = root / "proj"
        project.mkdir()
        fake = _NeverDies()
        session = launch_agent_session(
            "codex", project, "hi prompt", db_path=root / "b.db", popen_fn=lambda *a, **k: fake
        )
        stopped = stop_session(session["session_id"])
        self.assertEqual(stopped["status"], "stop_failed")


class RemoteAuditTests(unittest.TestCase):
    def setUp(self):
        self.main_store = BridgeStore(":memory:")
        self.remote_store = RemoteStore(":memory:")
        self.token = "remote-test-token"
        self.server = make_remote_server(
            port=0,
            main_store=self.main_store,
            remote_store=self.remote_store,
            token_provider=lambda: self.token,
        )
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.main_store.set_remote_settings(enabled=True)
        self.addCleanup(self._stop)

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.remote_store.close()
        self.main_store.close()

    def _raw(self, method, path, body=None, headers=None, raw_body=None):
        merged = {"Host": f"127.0.0.1:{self.port}"}
        merged.update(headers or {})
        status, parsed, hdrs, data = _raw(
            self.port, method, path, body, merged, raw_body
        )
        return status, parsed, hdrs, data

    def test_f14_redirect_uri_rejects_backslash_and_userinfo(self):
        self.assertTrue(_valid_redirect_uri("https://client.example/cb"))
        self.assertTrue(_valid_redirect_uri("http://127.0.0.1:9999/cb"))
        self.assertFalse(_valid_redirect_uri("https://client.example\\cb"))
        self.assertFalse(_valid_redirect_uri("https://user@client.example/cb"))
        self.assertFalse(_valid_redirect_uri("https://user:pass@client.example/cb"))

    def test_f14_rpc_id_list_becomes_null(self):
        result = handle_remote_message(
            {"jsonrpc": "2.0", "id": [1, 2], "method": "ping"}, self.main_store
        )
        self.assertIsNone(result["id"])
        result2 = handle_remote_message(
            {"jsonrpc": "2.0", "id": {"x": 1}, "method": "ping"}, self.main_store
        )
        self.assertIsNone(result2["id"])

    def _register_client(self):
        status, body, _h, _d = self._raw(
            "POST",
            "/register",
            {"redirect_uris": ["https://client.example/cb"], "client_name": "Test"},
        )
        self.assertEqual(status, 201, body)
        return body["client_id"]

    def test_f14_authorize_post_bad_pkce_redirects_invalid_request(self):
        client_id = self._register_client()
        form = (
            f"bridge_token={self.token}&client_id={client_id}"
            "&redirect_uri=https%3A%2F%2Fclient.example%2Fcb"
            "&response_type=code&code_challenge_method=plain&code_challenge=abc"
            "&decision=approve&state=xyz"
        )
        status, _b, headers, _d = self._raw(
            "POST",
            "/authorize",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            raw_body=form.encode("utf-8"),
        )
        self.assertEqual(status, 302)
        location = headers.get("Location", "")
        self.assertIn("error=invalid_request", location)
        self.assertIn("state=xyz", location)
        self.assertNotIn("code=", location.split("?", 1)[-1])

    def test_f14_head_wellknown(self):
        status, _b, _h, data = self._raw("HEAD", "/.well-known/oauth-authorization-server")
        self.assertEqual(status, 200)
        self.assertEqual(data, b"")
        status, _b, _h, _d = self._raw("HEAD", "/mcp")
        self.assertEqual(status, 405)

    def test_f14_register_rate_limited(self):
        for _ in range(20):
            status, _b, _h, _d = self._raw(
                "POST",
                "/register",
                {"redirect_uris": ["https://client.example/cb"]},
            )
            self.assertEqual(status, 201)
        status, _b, _h, _d = self._raw(
            "POST",
            "/register",
            {"redirect_uris": ["https://client.example/cb"]},
        )
        self.assertEqual(status, 429)

    def test_f14_authorize_failures_rate_limited(self):
        form = b"bridge_token=wrong&client_id=x"
        for _ in range(10):
            status, _b, _h, _d = self._raw(
                "POST",
                "/authorize",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                raw_body=form,
            )
            self.assertEqual(status, 401)
        status, _b, _h, _d = self._raw(
            "POST",
            "/authorize",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            raw_body=form,
        )
        self.assertEqual(status, 429)

    def test_f14_token_oversized_body_is_400(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest("POST", "/token")
        conn.putheader("Host", f"127.0.0.1:{self.port}")
        conn.putheader("Content-Length", "1000001")
        conn.putheader("Content-Type", "application/x-www-form-urlencoded")
        conn.endheaders()
        response = conn.getresponse()
        response.read()
        conn.close()
        self.assertEqual(response.status, 400)


if __name__ == "__main__":
    unittest.main()
