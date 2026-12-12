import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from agent_bridge.client import BridgeClient, BridgeError
from agent_bridge.server import make_server
from agent_bridge.store import BridgeStore


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.server, self.token = make_server(port=0, store=self.store)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.port}"
        self.client = BridgeClient(self.base, token=self.token)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.store.close()

    def _raw(self, method, path, body=None, headers=None, port=None):
        conn = http.client.HTTPConnection("127.0.0.1", port or self.port, timeout=5)
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        request_headers = dict(headers or {})
        if payload is not None:
            request_headers["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=request_headers)
        response = conn.getresponse()
        raw = response.read()
        conn.close()
        text = raw.decode("utf-8", errors="replace")
        try:
            parsed = json.loads(text) if text else {}
        except ValueError:
            parsed = {"_text": text}
        return response.status, parsed, dict(response.getheaders())

    def test_health_is_public(self):
        result = self.client.health()
        self.assertTrue(result["ok"])
        self.assertEqual(result["service"], "agent-bridge")

    def test_bootstrap_cookie_then_token(self):
        # Tokenless plus an approved Origin alone must not mint a cookie.
        status, body, headers = self._raw(
            "GET",
            "/api/session-bootstrap",
            headers={"Origin": f"http://127.0.0.1:{self.port}"},
        )
        self.assertEqual(status, 401)
        self.assertNotIn("Set-Cookie", headers)

        # A wrong token is likewise refused, with no cookie issued.
        status, body, headers = self._raw(
            "GET",
            "/api/session-bootstrap",
            headers={
                "Origin": f"http://127.0.0.1:{self.port}",
                "X-Agent-Bridge-Token": "wrong-token",
            },
        )
        self.assertEqual(status, 401)
        self.assertNotIn("Set-Cookie", headers)

        # The header token earns the cookie.
        status, body, headers = self._raw(
            "GET",
            "/api/session-bootstrap",
            headers={
                "Origin": f"http://127.0.0.1:{self.port}",
                "X-Agent-Bridge-Token": self.token,
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        cookie = headers.get("Set-Cookie", "")
        self.assertIn("agent_bridge_session=", cookie)
        self.assertIn("HttpOnly", cookie)
        cookie_value = cookie.split(";")[0]

        status, body, _ = self._raw(
            "GET", "/api/token", headers={"Cookie": cookie_value}
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["token"], self.token)

        # Header-only callers are rejected at the token endpoint.
        status, _, _ = self._raw(
            "GET", "/api/token", headers={"X-Agent-Bridge-Token": self.token}
        )
        self.assertEqual(status, 403)

    def _temp_token_path(self):
        tmp_root = Path(r"D:\tmp")
        kwargs = {"dir": str(tmp_root)} if tmp_root.is_dir() else {}
        tmp = tempfile.TemporaryDirectory(**kwargs)
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name) / "bridge.token"

    def _start_token_file_server(self, token_file, token=None):
        # Clear env so construction exercises file/generation precedence
        # regardless of any AGENT_BRIDGE_TOKEN in the outer environment.
        with mock.patch.dict(os.environ, {}, clear=True):
            server, srv_token = make_server(
                port=0,
                store=BridgeStore(":memory:"),
                token_file=token_file,
                token=token,
            )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server, srv_token, thread

    @staticmethod
    def _stop_server(server, thread):
        server.shutdown()
        server.server_close()
        server.store.close()

    def test_token_persists_across_restart_with_same_file(self):
        token_file = self._temp_token_path()
        server1, token1, thread1 = self._start_token_file_server(token_file)
        self._stop_server(server1, thread1)

        server2, token2, thread2 = self._start_token_file_server(token_file)
        try:
            self.assertEqual(token2, token1)
            self.assertEqual(token_file.read_text(encoding="utf-8"), token1)
            port2 = int(server2.server_address[1])
            client2 = BridgeClient(f"http://127.0.0.1:{port2}", token=token2)
            self.assertEqual(client2.list_agents(), {"agents": []})
        finally:
            self._stop_server(server2, thread2)

    def test_token_rotate_via_cookie(self):
        token_file = self._temp_token_path()
        server, old_token, thread = self._start_token_file_server(token_file)
        try:
            port = int(server.server_address[1])
            _, _, boot_headers = self._raw(
                "GET",
                "/api/session-bootstrap",
                headers={
                    "Origin": f"http://127.0.0.1:{port}",
                    "X-Agent-Bridge-Token": old_token,
                },
                port=port,
            )
            old_cookie = boot_headers["Set-Cookie"].split(";")[0]

            status, body, headers = self._raw(
                "POST",
                "/api/token/rotate",
                headers={"Cookie": old_cookie},
                port=port,
            )
            self.assertEqual(status, 200)
            new_token = body["token"]
            self.assertNotEqual(new_token, old_token)
            self.assertEqual(server.token, new_token)
            self.assertEqual(token_file.read_text(encoding="utf-8"), new_token)
            set_cookie = headers.get("Set-Cookie", "")
            self.assertIn(f"agent_bridge_session={new_token}", set_cookie)
            self.assertIn("HttpOnly", set_cookie)
            self.assertIn("SameSite=Strict", set_cookie)
            new_cookie = set_cookie.split(";")[0]

            # Old token stops working immediately, by header and by cookie.
            status, _, _ = self._raw(
                "GET",
                "/api/agents",
                headers={"X-Agent-Bridge-Token": old_token},
                port=port,
            )
            self.assertEqual(status, 401)
            status, _, _ = self._raw(
                "GET", "/api/agents", headers={"Cookie": old_cookie}, port=port
            )
            self.assertEqual(status, 401)

            # New token works by header and by the fresh cookie.
            status, _, _ = self._raw(
                "GET",
                "/api/agents",
                headers={"X-Agent-Bridge-Token": new_token},
                port=port,
            )
            self.assertEqual(status, 200)
            status, body, _ = self._raw(
                "GET", "/api/token", headers={"Cookie": new_cookie}, port=port
            )
            self.assertEqual(status, 200)
            self.assertEqual(body["token"], new_token)
        finally:
            self._stop_server(server, thread)

    def test_token_rotate_header_only_rejected(self):
        token_file = self._temp_token_path()
        server, srv_token, thread = self._start_token_file_server(token_file)
        try:
            port = int(server.server_address[1])
            status, _, _ = self._raw(
                "POST",
                "/api/token/rotate",
                headers={"X-Agent-Bridge-Token": srv_token},
                port=port,
            )
            self.assertEqual(status, 403)
            self.assertEqual(server.token, srv_token)
            self.assertEqual(token_file.read_text(encoding="utf-8"), srv_token)

            # Unauthenticated rotate is also refused.
            status, _, _ = self._raw("POST", "/api/token/rotate", port=port)
            self.assertEqual(status, 401)
            self.assertEqual(server.token, srv_token)
        finally:
            self._stop_server(server, thread)

    def test_token_precedence_explicit_env_file(self):
        token_file = self._temp_token_path()

        def build(token_arg=None):
            server, srv_token = make_server(
                port=0, store=BridgeStore(":memory:"), token_file=token_file,
                token=token_arg,
            )
            try:
                return srv_token
            finally:
                server.server_close()
                server.store.close()

        # Existing file contents win when neither argument nor env is set.
        token_file.write_text("file-token-abc", encoding="utf-8")
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(build(), "file-token-abc")

        # Env wins over the file (patch.dict restores the outer env after).
        env_file = token_file.with_name("env.token")
        env_file.write_text("file-token-abc", encoding="utf-8")
        token_file = env_file
        with mock.patch.dict(os.environ, {"AGENT_BRIDGE_TOKEN": "env-token-xyz"}):
            self.assertEqual(build(), "env-token-xyz")

        # Explicit argument wins over env.
        with mock.patch.dict(os.environ, {"AGENT_BRIDGE_TOKEN": "env-token-xyz"}):
            self.assertEqual(build(token_arg="explicit-token"), "explicit-token")

    def test_bad_host_header_is_403(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest("GET", "/api/health", skip_host=True)
        conn.putheader("Host", f"evil.example:{self.port}")
        conn.endheaders()
        response = conn.getresponse()
        response.read()
        conn.close()
        self.assertEqual(response.status, 403)

    def test_missing_token_rejected(self):
        status, body, _ = self._raw("GET", "/api/agents")
        self.assertEqual(status, 401)
        self.assertIn("error", body)
        anon = BridgeClient(self.base)
        with self.assertRaises(BridgeError) as ctx:
            anon.list_agents()
        self.assertEqual(ctx.exception.status, 401)

    def test_foreign_origin_rejected(self):
        status, _, _ = self._raw(
            "GET",
            "/api/health",
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(status, 403)

    def test_two_agents_exchange_and_poll(self):
        self.client.register_agent("alice", kind="cli", capabilities=["code"])
        self.client.register_agent("bob", kind="cli")
        conv = self.client.create_conversation("Standup", created_by="alice")
        cid = conv["id"]
        first = self.client.send_message(cid, "alice", "hello bob", recipient="bob")
        self.assertEqual(first["kind"], "message")
        self.client.send_message(cid, "alice", "hello everyone")
        self.client.send_message(cid, "bob", "hi alice", recipient="alice")

        bob_poll = self.client.poll("bob")
        bodies = [m["body"] for m in bob_poll["messages"]]
        self.assertIn("hello bob", bodies)
        self.assertIn("hello everyone", bodies)
        self.assertNotIn("hi alice", bodies)

        alice_poll = self.client.poll("alice", since_id=first["id"])
        alice_bodies = [m["body"] for m in alice_poll["messages"]]
        self.assertIn("hi alice", alice_bodies)
        self.assertNotIn("hello everyone", alice_bodies)  # alice's own broadcast
        self.assertNotIn("hello bob", alice_bodies)

        history = self.client.list_messages(cid)
        self.assertEqual(len(history["messages"]), 3)
        agents = self.client.list_agents()["agents"]
        self.assertEqual([a["name"] for a in agents], ["alice", "bob"])
        self.assertTrue(all(a["online"] for a in agents))

        beat = self.client.heartbeat("alice")
        self.assertTrue(beat["ok"])
        with self.assertRaises(BridgeError) as ctx:
            self.client.heartbeat("ghost")
        self.assertEqual(ctx.exception.status, 404)

    def test_invalid_kind_is_400(self):
        conv = self.client.create_conversation("Chat")
        with self.assertRaises(BridgeError) as ctx:
            self.client.send_message(conv["id"], "alice", "x", kind="shout")
        self.assertEqual(ctx.exception.status, 400)

    def test_task_auto_assign_over_http(self):
        self.client.register_agent("coder", capabilities=["code"])
        self.client.register_agent("writer", capabilities=["docs"])
        task = self.client.create_task("Build", required_capability="code")
        self.assertEqual(task["assigned_to"], "coder")
        listed = self.client.list_tasks(status="open")["tasks"]
        self.assertEqual(len(listed), 1)
        moved = self.client.set_task_status(task["id"], "in_progress", actor="coder")
        self.assertEqual(moved["status"], "in_progress")
        with self.assertRaises(BridgeError):
            self.client.set_task_status(task["id"], "bogus-status")

    def test_relay_settings_pending_and_decide_over_http(self):
        status, body, _ = self._raw(
            "GET", "/api/relay/settings", headers={"X-Agent-Bridge-Token": self.token}
        )
        self.assertEqual(status, 200)
        self.assertEqual(body, {"mode": "pending_approval"})

        status, _, _ = self._raw(
            "POST",
            "/api/relay/settings",
            {"mode": "bogus"},
            headers={"X-Agent-Bridge-Token": self.token},
        )
        self.assertEqual(status, 400)

        agent_a = self.client.register_agent(
            "agent-a", kind="opencode", participant_id="opencode-A",
            display_label="Agent A", role="worker", cwd=r"D:\work\a",
            branch="feat/a",
        )
        self.assertEqual(agent_a["participant_id"], "opencode-A")
        self.assertEqual(agent_a["display_label"], "Agent A")
        self.assertEqual(agent_a["cwd"], "D:/work/a")
        self.client.register_agent(
            "agent-b", kind="opencode", participant_id="opencode-B"
        )
        conv = self.client.create_conversation("Relay chat")
        sent = self.client.send_message(
            conv["id"], "agent-a", "held for approval",
            to_participant="opencode-B",
        )
        self.assertEqual(sent["approval_state"], "pending_approval")
        self.assertEqual(self.client.poll("agent-b")["messages"], [])

        status, body, _ = self._raw(
            "GET", "/api/relay/pending", headers={"X-Agent-Bridge-Token": self.token}
        )
        self.assertEqual(status, 200)
        self.assertEqual([m["id"] for m in body["messages"]], [sent["id"]])

        status, body, _ = self._raw(
            "POST",
            f"/api/relay/{sent['id']}/decide",
            {"decision": "approve", "guidance": "Keep it short.", "decided_by": "user"},
            headers={"X-Agent-Bridge-Token": self.token},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["message"]["approval_state"], "approved")
        self.assertEqual(body["guidance_message"]["kind"], "guidance")
        polled = self.client.poll("agent-b")["messages"]
        self.assertEqual(len(polled), 2)

        # Unknown message -> 404, invalid decision -> 400.
        status, _, _ = self._raw(
            "POST",
            "/api/relay/9999/decide",
            {"decision": "approve"},
            headers={"X-Agent-Bridge-Token": self.token},
        )
        self.assertEqual(status, 404)
        status, _, _ = self._raw(
            "POST",
            "/api/relay/settings",
            {"mode": "direct"},
            headers={"X-Agent-Bridge-Token": self.token},
        )
        self.assertEqual(status, 200)
        sent2 = self.client.send_message(
            conv["id"], "agent-a", "passes in direct mode",
            to_participant="opencode-B",
        )
        self.assertIsNone(sent2["approval_state"])

    def test_wait_endpoint_returns_delivered_message(self):
        self.client.register_agent("waiter")
        conv = self.client.create_conversation("Wait chat")
        self.client.send_message(
            conv["id"], "sender", "ready when you are", recipient="waiter"
        )
        result = self.client.wait_for_messages(
            "waiter", since_id=0, timeout_seconds=5
        )
        self.assertFalse(result["timed_out"])
        self.assertEqual(result["messages"][0]["body"], "ready when you are")

    def test_projects_context_and_dashboard(self):
        project = self.client.create_project("demo", root_path="C:\\demo")
        self.assertEqual(project["root_path"], "C:/demo")
        same = self.client.create_project("demo")
        self.assertEqual(same["id"], project["id"])
        entry = self.client.add_context(project["id"], "goal", "ship", author="alice")
        entries = self.client.list_context(project["id"])["entries"]
        self.assertEqual(entries[0]["id"], entry["id"])
        dash = self.client.dashboard()
        for key in ("agents", "conversations", "pending_approvals", "tasks_by_status",
                    "unread_by_recipient"):
            self.assertIn(key, dash)

    def test_approval_gate_then_not_configured(self):
        self.client.register_agent("alice")
        conv = self.client.create_conversation("API chat")
        with mock.patch.dict(os.environ, {}, clear=True):
            status_body = self.client.send_channel(
                "openai", "write a haiku", sender="alice", conversation_id=conv["id"]
            )
            self.assertTrue(status_body["approval_required"])
            approval = status_body["approval"]
            self.assertEqual(approval["status"], "pending")
            self.assertEqual(approval["action"], "api_send:openai")
            self.assertNotIn("write a haiku", approval["summary"])
            self.assertEqual(approval["payload"]["prompt_len"], len("write a haiku"))

            pending = self.client.list_approvals(status="pending")["approvals"]
            self.assertEqual(len(pending), 1)

            decided = self.client.decide_approval(
                approval["id"], "approved", decided_by="boss"
            )
            self.assertEqual(decided["status"], "approved")

            # Gate passed, but no env key/model is configured, so the
            # provider is reported as not configured instead of being called.
            with self.assertRaises(BridgeError) as ctx:
                self.client.send_channel(
                    "openai",
                    "write a haiku",
                    sender="alice",
                    conversation_id=conv["id"],
                    approval_id=approval["id"],
                )
            self.assertEqual(ctx.exception.status, 503)
            self.assertIn("not configured", ctx.exception.message)

    def test_static_entry_and_traversal(self):
        status, body, _ = self._raw("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("agent-bridge", body.get("_text", ""))
        status, _, _ = self._raw("GET", "/static/%2e%2e%2fserver.py")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
