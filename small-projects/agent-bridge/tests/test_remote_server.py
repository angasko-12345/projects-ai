import base64
import hashlib
import http.client
import json
import os
import secrets
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlencode, urlsplit

from agent_bridge.remote_server import make_remote_server
from agent_bridge.remote_store import RemoteStore, hash_secret
from agent_bridge.server import make_server
from agent_bridge.store import BridgeStore

TUNNEL_HOST = "example.trycloudflare.com"


def _temp_root(test_case):
    tmp_root = Path(r"D:\tmp")
    kwargs = {"dir": str(tmp_root)} if tmp_root.is_dir() else {}
    tmp = tempfile.TemporaryDirectory(**kwargs)
    test_case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


def _pkce():
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("utf-8")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


class RemoteStoreTests(unittest.TestCase):
    def test_hashes_only_and_consume_once(self):
        root = _temp_root(self)
        db_path = root / "remote.db"
        store = RemoteStore(db_path)
        client_id = store.create_client("Tester", ["https://example.com/cb"], hash_secret("s3cr3t"))
        client = store.get_client(client_id)
        self.assertEqual(client["client_secret_hash"], hash_secret("s3cr3t"))
        self.assertNotEqual(client["client_secret_hash"], "s3cr3t")

        code = store.create_code(client_id, "https://example.com/cb", "challenge-x")
        token = store.create_token(client_id)
        self.assertEqual(store.validate_token(token), client_id)
        self.assertIsNone(store.validate_token("wrong-token"))
        consumed = store.consume_code(code)
        self.assertIsNotNone(consumed)
        self.assertEqual(consumed["client_id"], client_id)
        self.assertIsNone(store.consume_code(code))
        store.close()

        raw = db_path.read_bytes()
        self.assertNotIn(code.encode(), raw)
        self.assertNotIn(token.encode(), raw)
        self.assertNotIn(b"s3cr3t", raw)


class RemoteServerTests(unittest.TestCase):
    def setUp(self):
        self.root = _temp_root(self)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.main_store = BridgeStore(self.root / "main.db")
            self.remote_store = RemoteStore(self.root / "main.db.remote.db")
            self.gui_server, self.gui_token = make_server(
                port=0, store=self.main_store
            )
            self.remote_server = make_remote_server(
                port=0,
                main_store=self.main_store,
                remote_store=self.remote_store,
                token_provider=lambda: self.gui_server.token,
            )
        self.gui_port = int(self.gui_server.server_address[1])
        self.remote_port = int(self.remote_server.server_address[1])
        self.gui_thread = threading.Thread(
            target=self.gui_server.serve_forever, daemon=True
        )
        self.remote_thread = threading.Thread(
            target=self.remote_server.serve_forever, daemon=True
        )
        self.gui_thread.start()
        self.remote_thread.start()

    def tearDown(self):
        self.remote_server.shutdown()
        self.remote_server.server_close()
        self.gui_server.shutdown()
        self.gui_server.server_close()
        self.remote_store.close()
        self.main_store.close()

    # -- helpers ---------------------------------------------------------------

    def _raw(self, port, method, path, body=None, form=None, headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        payload = None
        content_type = None
        if form is not None:
            payload = urlencode(form).encode("utf-8")
            content_type = "application/x-www-form-urlencoded"
        elif body is not None:
            payload = json.dumps(body).encode("utf-8")
            content_type = "application/json"
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", host or f"127.0.0.1:{port}")
        if payload is not None:
            conn.putheader("Content-Type", content_type)
            conn.putheader("Content-Length", str(len(payload)))
        for key, value in (headers or {}).items():
            conn.putheader(key, value)
        conn.endheaders(payload)
        response = conn.getresponse()
        raw = response.read()
        conn.close()
        text = raw.decode("utf-8", errors="replace")
        try:
            parsed = json.loads(text) if text else {}
        except ValueError:
            parsed = {"_text": text}
        return response.status, parsed, dict(response.getheaders())

    def _remote(self, method, path, **kwargs):
        return self._raw(self.remote_port, method, path, **kwargs)

    def _gui(self, method, path, **kwargs):
        kwargs.setdefault(
            "headers", {"X-Agent-Bridge-Token": self.gui_token}
        )
        if "headers" in kwargs and kwargs["headers"] is None:
            kwargs["headers"] = {"X-Agent-Bridge-Token": self.gui_token}
        return self._raw(self.gui_port, method, path, **kwargs)

    def _enable(self, auto_approve=False, tunnel_host=TUNNEL_HOST):
        return self.main_store.set_remote_settings(
            enabled=True, tunnel_host=tunnel_host, auto_approve=auto_approve
        )

    def _register(self, redirect_uri="https://client.example/callback", name="Test Client"):
        status, body, _ = self._remote(
            "POST",
            "/register",
            body={"client_name": name, "redirect_uris": [redirect_uri]},
            host=TUNNEL_HOST,
        )
        self.assertEqual(status, 201, body)
        return body

    def _authorize_params(self, client, challenge, state="xyz"):
        return {
            "client_id": client["client_id"],
            "redirect_uri": client["redirect_uris"][0],
            "response_type": "code",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            # Audit v3: propose tools require a write-capable scope.
            "scope": "bridge write",
        }

    def _approve(self, client, challenge, state="xyz"):
        params = self._authorize_params(client, challenge, state=state)
        status, _, headers = self._remote(
            "POST",
            "/authorize",
            form={**params, "bridge_token": self.gui_token, "decision": "approve"},
            host=TUNNEL_HOST,
        )
        self.assertEqual(status, 302, headers)
        query = parse_qs(urlsplit(headers["Location"]).query)
        return query["code"][0]

    def _exchange(self, code, verifier, client):
        return self._remote(
            "POST",
            "/token",
            form={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": client["redirect_uris"][0],
                "code_verifier": verifier,
                "client_id": client["client_id"],
                "client_secret": client.get("client_secret", ""),
            },
            host=TUNNEL_HOST,
        )

    def _access_token(self):
        client = self._register()
        verifier, challenge = _pkce()
        code = self._approve(client, challenge)
        status, body, _ = self._exchange(code, verifier, client)
        self.assertEqual(status, 200, body)
        return body["access_token"], client

    def _mcp(self, token, method, params=None, host=None):
        return self._remote(
            "POST",
            "/mcp",
            body={
                "jsonrpc": "2.0",
                "id": 1,
                "method": method,
                "params": params or {},
            },
            headers={"Authorization": f"Bearer {token}"} if token else {},
            host=host,
        )

    # -- tests -------------------------------------------------------------------

    def test_disabled_default_returns_503_everywhere(self):
        settings = self.main_store.get_remote_settings()
        self.assertEqual(
            settings, {"enabled": False, "tunnel_host": None, "auto_approve": False}
        )
        status, body, _ = self._remote(
            "POST", "/mcp", body={"jsonrpc": "2.0", "id": 1, "method": "ping"}
        )
        self.assertEqual(status, 503)
        self.assertEqual(body, {"error": "remote_disabled"})
        for path in (
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-authorization-server",
        ):
            status, body, _ = self._remote("GET", path)
            self.assertEqual(status, 503, path)
            self.assertEqual(body, {"error": "remote_disabled"})
        status, _, _ = self._remote("POST", "/register", body={})
        self.assertEqual(status, 503)

    def test_enabled_unauth_401_tunnel_header_and_host_rules(self):
        self._enable()
        status, body, headers = self._remote(
            "POST",
            "/mcp",
            body={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            host=TUNNEL_HOST,
        )
        self.assertEqual(status, 401)
        self.assertEqual(body, {"error": "invalid_token"})
        self.assertEqual(
            headers.get("WWW-Authenticate"),
            'Bearer resource_metadata="https://example.trycloudflare.com/.well-known/oauth-protected-resource"',
        )

        status, _, _ = self._remote(
            "POST",
            "/mcp",
            body={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            host="evil.example",
        )
        self.assertEqual(status, 403)

        # Loopback Host on the listening port still reaches auth (401, not 403).
        status, _, _ = self._remote(
            "POST", "/mcp", body={"jsonrpc": "2.0", "id": 1, "method": "ping"}
        )
        self.assertEqual(status, 401)

        # Only the exact configured tunnel host is allowed; any other
        # trycloudflare subdomain is rejected even though it looks similar.
        status, _, _ = self._remote(
            "POST",
            "/mcp",
            body={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            host="other-name.trycloudflare.com",
        )
        self.assertEqual(status, 403)

    def test_rejects_trycloudflare_host_when_no_tunnel_configured(self):
        self.main_store.set_remote_settings(enabled=True, tunnel_host=None)
        status, body, _ = self._remote(
            "GET",
            "/.well-known/oauth-protected-resource",
            host="other-name.trycloudflare.com",
        )
        self.assertEqual(status, 403)
        self.assertEqual(body, {"error": "forbidden_host"})
        # Loopback still works and the base URL never trusts the Host header.
        status, body, _ = self._remote("GET", "/.well-known/oauth-protected-resource")
        self.assertEqual(status, 200)
        self.assertEqual(body["resource"], f"http://127.0.0.1:{self.remote_port}")

    def test_wellknown_uses_tunnel_base_never_loopback(self):
        self._enable()
        status, body, _ = self._remote(
            "GET", "/.well-known/oauth-protected-resource", host=TUNNEL_HOST
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            body,
            {
                "resource": "https://example.trycloudflare.com",
                "authorization_servers": ["https://example.trycloudflare.com"],
                "scopes_supported": [],
                "bearer_methods_supported": ["header"],
            },
        )
        status, body, _ = self._remote(
            "GET", "/.well-known/oauth-authorization-server", host=TUNNEL_HOST
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["issuer"], "https://example.trycloudflare.com")
        self.assertEqual(
            body["authorization_endpoint"],
            "https://example.trycloudflare.com/authorize",
        )
        self.assertEqual(body["token_endpoint"], "https://example.trycloudflare.com/token")
        self.assertNotIn("127.0.0.1", json.dumps(body))

    def test_env_tunnel_host_overrides_meta(self):
        self._enable(tunnel_host="meta-host.trycloudflare.com")
        with mock.patch.dict(
            os.environ, {"AGENT_BRIDGE_TUNNEL_HOST": "env-host.trycloudflare.com"}
        ):
            status, body, _ = self._remote(
                "GET",
                "/.well-known/oauth-protected-resource",
                host="env-host.trycloudflare.com",
            )
            self.assertEqual(status, 200)
            self.assertEqual(body["resource"], "https://env-host.trycloudflare.com")
            status, _, _ = self._remote(
                "GET",
                "/.well-known/oauth-protected-resource",
                host="meta-host.trycloudflare.com",
            )
            self.assertEqual(status, 403)

    def test_dcr_register_and_redirect_rejections(self):
        self._enable()
        client = self._register()
        self.assertTrue(client["client_id"])
        self.assertTrue(client["client_secret"])
        self.assertEqual(client["grant_types"], ["authorization_code"])
        self.assertEqual(client["response_types"], ["code"])

        status, body, _ = self._remote(
            "POST",
            "/register",
            body={"redirect_uris": ["http://example.com/callback"]},
            host=TUNNEL_HOST,
        )
        self.assertEqual(status, 400)
        self.assertEqual(body, {"error": "invalid_redirect_uri"})

        status, body, _ = self._remote(
            "POST", "/register", body={"client_name": "x"}, host=TUNNEL_HOST
        )
        self.assertEqual(status, 400)
        self.assertEqual(body, {"error": "invalid_redirect_uri"})

        # http loopback redirect is allowed for local dev clients.
        status, body, _ = self._remote(
            "POST",
            "/register",
            body={"redirect_uris": ["http://127.0.0.1:9999/callback"]},
            host=TUNNEL_HOST,
        )
        self.assertEqual(status, 201, body)

    def test_authorize_gate_approve_and_deny(self):
        self._enable()
        client = self._register()
        verifier, challenge = _pkce()
        params = self._authorize_params(client, challenge)
        query = urlencode(params)

        status, body, _ = self._remote("GET", f"/authorize?{query}", host=TUNNEL_HOST)
        self.assertEqual(status, 401)
        self.assertIn("Local bridge token required", body.get("_text", ""))
        self.assertIn('name="bridge_token"', body.get("_text", ""))

        status, body, _ = self._remote(
            "GET",
            f"/authorize?{query}&bridge_token=wrong",
            host=TUNNEL_HOST,
        )
        self.assertEqual(status, 401)
        self.assertIn("Local bridge token required", body.get("_text", ""))
        self.assertIn("did not match", body.get("_text", ""))

        padded = urlencode({"bridge_token": "  " + self.gui_token + "  "})
        status, body, _ = self._remote(
            "GET",
            f"/authorize?{query}&{padded}",
            host=TUNNEL_HOST,
        )
        self.assertEqual(status, 200)
        self.assertIn("Approve agent-bridge access", body.get("_text", ""))

        status, body, _ = self._remote(
            "GET",
            f"/authorize?{query}&bridge_token={self.gui_token}",
            host=TUNNEL_HOST,
        )
        self.assertEqual(status, 200)
        page = body.get("_text", "")
        self.assertIn("Test Client", page)
        self.assertIn("client.example", page)

        # Approve -> 302 with code and state.
        code = self._approve(client, challenge)
        self.assertTrue(code)

        # Deny -> error redirect.
        status, _, headers = self._remote(
            "POST",
            "/authorize",
            form={**params, "bridge_token": self.gui_token, "decision": "deny"},
            host=TUNNEL_HOST,
        )
        self.assertEqual(status, 302)
        location = headers.get("Location", "")
        self.assertIn("error=access_denied", location)
        self.assertIn("state=xyz", location)

    def test_authorize_gate_post_without_decision_shows_approval(self):
        self._enable()
        client = self._register()
        verifier, challenge = _pkce()
        params = self._authorize_params(client, challenge)
        query = urlencode(params)

        status, body, _ = self._remote("GET", f"/authorize?{query}", host=TUNNEL_HOST)
        self.assertEqual(status, 401)
        gate_page = body.get("_text", "")
        self.assertIn('method="POST"', gate_page)
        self.assertIn('action="/authorize"', gate_page)
        self.assertIn(
            "Tip: in Agent Bridge, open Connections and select Copy token, "
            "then paste here. The token is 43 characters.",
            gate_page,
        )

        status, body, _ = self._remote(
            "POST",
            "/authorize",
            form={**params, "bridge_token": self.gui_token},
            host=TUNNEL_HOST,
        )
        self.assertEqual(status, 200)
        page = body.get("_text", "")
        self.assertIn("Approve agent-bridge access", page)
        self.assertIn("Test Client", page)
        self.assertIn('name="decision" value="approve"', page)
        self.assertIn('name="decision" value="deny"', page)

        status, body, _ = self._remote(
            "POST",
            "/authorize",
            form={**params, "bridge_token": "wrong"},
            host=TUNNEL_HOST,
        )
        self.assertEqual(status, 401)
        page = body.get("_text", "")
        self.assertIn("Local bridge token required", page)
        self.assertIn("did not match", page)
        self.assertIn('method="POST"', page)

        status, body, _ = self._remote(
            "POST",
            "/authorize",
            form=dict(params),
            host=TUNNEL_HOST,
        )
        self.assertEqual(status, 401)
        self.assertIn("Local bridge token required", body.get("_text", ""))
        self.assertIn("did not match", body.get("_text", ""))

    def test_authorize_fetch_mode_js_submit_and_json_redirect(self):
        self._enable()
        client = self._register()
        verifier, challenge = _pkce()
        params = self._authorize_params(client, challenge)
        fetch_headers = {"X-Bridge-Fetch": "1"}

        status, body, _ = self._remote("GET", f"/authorize?{urlencode(params)}", host=TUNNEL_HOST)
        self.assertEqual(status, 401)
        gate_page = body.get("_text", "")
        self.assertIn('id="gateForm"', gate_page)
        self.assertIn('src="/gate.js"', gate_page)
        self.assertNotIn("addEventListener", gate_page)
        self.assertIn('id="gateError"', gate_page)

        status, body, _ = self._remote(
            "POST",
            "/authorize",
            form={**params, "bridge_token": self.gui_token},
            headers=fetch_headers,
            host=TUNNEL_HOST,
        )
        self.assertEqual(status, 200)
        page = body.get("_text", "")
        self.assertIn('id="approveForm"', page)
        self.assertIn('src="/gate.js"', page)
        self.assertNotIn("addEventListener", page)

        status, body, _ = self._remote(
            "POST",
            "/authorize",
            form={**params, "bridge_token": self.gui_token, "decision": "approve"},
            headers=fetch_headers,
            host=TUNNEL_HOST,
        )
        self.assertEqual(status, 200)
        redirect = body.get("redirect", "")
        self.assertIn("code=", redirect)
        self.assertIn("state=xyz", redirect)

        status, body, _ = self._remote(
            "POST",
            "/authorize",
            form={**params, "bridge_token": self.gui_token, "decision": "deny"},
            headers=fetch_headers,
            host=TUNNEL_HOST,
        )
        self.assertEqual(status, 200)
        self.assertIn("error=access_denied", body.get("redirect", ""))

        status, body, _ = self._remote(
            "POST",
            "/authorize",
            form={**params, "bridge_token": "wrong"},
            headers=fetch_headers,
            host=TUNNEL_HOST,
        )
        self.assertEqual(status, 401)
        self.assertIn("did not match", body.get("_text", ""))

    def test_gate_js_served_as_external_script(self):
        self._enable()
        status, body, headers = self._remote("GET", "/gate.js", host=TUNNEL_HOST)
        self.assertEqual(status, 200)
        self.assertEqual(
            headers.get("Content-Type"), "application/javascript; charset=utf-8"
        )
        script = body.get("_text", "")
        self.assertIn("gateForm", script)
        self.assertIn("approveForm", script)
        self.assertIn("X-Bridge-Fetch", script)

        status, _, _ = self._remote("POST", "/gate.js", host=TUNNEL_HOST)
        self.assertEqual(status, 405)

    def test_token_exchange_pkce_wrong_then_correct_then_reuse(self):
        self._enable()
        client = self._register()
        verifier, challenge = _pkce()

        code1 = self._approve(client, challenge)
        status, body, _ = self._exchange(code1, "wrong-verifier", client)
        self.assertEqual(status, 400)
        self.assertEqual(body, {"error": "invalid_grant"})

        code2 = self._approve(client, challenge)
        status, body, _ = self._exchange(code2, verifier, client)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["token_type"], "Bearer")
        self.assertEqual(body["expires_in"], 28800)
        self.assertTrue(body["access_token"])

        status, body, _ = self._exchange(code2, verifier, client)
        self.assertEqual(status, 400)
        self.assertEqual(body, {"error": "invalid_grant"})

    def test_mcp_restricted_tools_and_propose_flow(self):
        self._enable(auto_approve=False)
        access_token, _client = self._access_token()

        status, body, _ = self._mcp(access_token, "initialize", {})
        self.assertEqual(status, 200)
        self.assertEqual(body["result"]["serverInfo"]["name"], "agent-bridge")

        status, body, _ = self._mcp(access_token, "tools/list")
        names = [tool["name"] for tool in body["result"]["tools"]]
        self.assertEqual(
            sorted(names),
            [
                "bridge_list_conversations",
                "bridge_poll_messages",
                "bridge_propose_message",
                "bridge_propose_patch",
                "bridge_read_messages",
            ],
        )
        for forbidden in (
            "bridge_send_message",
            "bridge_register_agent",
            "bridge_create_task",
            "bridge_add_context",
        ):
            self.assertNotIn(forbidden, names)

        status, body, _ = self._mcp(
            access_token,
            "tools/call",
            {"name": "bridge_send_message", "arguments": {}},
        )
        self.assertEqual(body["error"]["code"], -32602)

        # Main-store fixture: recipient agent-b and a conversation.
        self.main_store.register_agent("agent-b", kind="opencode")
        conv = self.main_store.create_conversation("Remote chat")

        def tool_text(call_body):
            self.assertFalse(call_body["result"]["isError"], call_body)
            return json.loads(call_body["result"]["content"][0]["text"])

        status, body, _ = self._mcp(
            access_token,
            "tools/call",
            {"name": "bridge_poll_messages", "arguments": {"agent": "agent-b"}},
        )
        self.assertEqual(status, 200)
        self.assertEqual(tool_text(body), {"messages": []})

        status, body, _ = self._mcp(
            access_token,
            "tools/call",
            {
                "name": "bridge_propose_message",
                "arguments": {
                    "conversation_id": conv["id"],
                    "body": "please review this",
                    "sender_label": "gemini",
                },
            },
        )
        proposed = tool_text(body)
        self.assertEqual(proposed["status"], "pending_approval")
        message_id = proposed["message_id"]
        self.assertEqual(self.main_store.poll_messages("agent-b"), [])
        self.assertIn(
            message_id, [m["id"] for m in self.main_store.list_pending_relay()]
        )

        # Decide through the existing GUI relay endpoint, then poll sees it.
        status, body, _ = self._gui(
            "POST",
            f"/api/relay/{message_id}/decide",
            body={"decision": "approve", "decided_by": "user"},
        )
        self.assertEqual(status, 200, body)
        status, body, _ = self._mcp(
            access_token,
            "tools/call",
            {"name": "bridge_read_messages", "arguments": {"conversation_id": conv["id"]}},
        )
        read = tool_text(body)
        self.assertIn("please review this", [m["body"] for m in read["messages"]])

        # Auto-approve on: a new proposal is approved immediately.
        self.main_store.set_remote_settings(auto_approve=True)
        status, body, _ = self._mcp(
            access_token,
            "tools/call",
            {
                "name": "bridge_propose_message",
                "arguments": {
                    "conversation_id": conv["id"],
                    "body": "auto approved note",
                },
            },
        )
        proposed2 = tool_text(body)
        self.assertEqual(proposed2["status"], "approved")
        polled = self.main_store.poll_messages("agent-b")
        self.assertIn("auto approved note", [m["body"] for m in polled])

    def test_remote_settings_over_gui_http(self):
        status, body, _ = self._gui("GET", "/api/remote/settings")
        self.assertEqual(status, 200)
        self.assertEqual(
            body, {"enabled": False, "tunnel_host": None, "auto_approve": False}
        )
        status, _, _ = self._gui(
            "POST", "/api/remote/settings", body={"tunnel_host": "https://bad.example"}
        )
        self.assertEqual(status, 400)
        status, body, _ = self._gui(
            "POST",
            "/api/remote/settings",
            body={
                "enabled": True,
                "tunnel_host": "tunnel.example.com",
                "auto_approve": True,
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            body,
            {
                "enabled": True,
                "tunnel_host": "tunnel.example.com",
                "auto_approve": True,
            },
        )

    def test_get_mcp_is_405_when_enabled(self):
        self._enable()
        status, body, _ = self._remote("GET", "/mcp", host=TUNNEL_HOST)
        self.assertEqual(status, 405)

    def test_empty_scope_token_is_readonly(self):
        self._enable()
        client = self._register()
        verifier, challenge = _pkce()
        params = self._authorize_params(client, challenge)
        params.pop("scope", None)
        status, _, headers = self._remote(
            "POST",
            "/authorize",
            form={**params, "bridge_token": self.gui_token, "decision": "approve"},
            host=TUNNEL_HOST,
        )
        self.assertEqual(status, 302, headers)
        code = parse_qs(urlsplit(headers["Location"]).query)["code"][0]
        status, body, _ = self._exchange(code, verifier, client)
        self.assertEqual(status, 200, body)
        token = body["access_token"]
        # No scope was requested, so the minted token records read-only.
        self.assertEqual(
            self.remote_store.validate_token_full(token),
            (client["client_id"], "readonly"),
        )

        conv = self.main_store.create_conversation("Empty scope chat")
        status, body, _ = self._mcp(
            token,
            "tools/call",
            {
                "name": "bridge_propose_message",
                "arguments": {"conversation_id": conv["id"], "body": "nope"},
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["result"]["isError"], body)
        self.assertIn("scope readonly", body["result"]["content"][0]["text"])
        self.assertEqual(self.main_store.list_messages(conv["id"]), [])

        status, body, _ = self._mcp(token, "tools/call", {"name": "bridge_list_conversations", "arguments": {}})
        self.assertEqual(status, 200)
        self.assertFalse(body["result"]["isError"], body)

    def test_explicit_write_scope_token_can_propose(self):
        self._enable()
        access_token, _client = self._access_token()
        conv = self.main_store.create_conversation("Write scope chat")
        status, body, _ = self._mcp(
            access_token,
            "tools/call",
            {
                "name": "bridge_propose_message",
                "arguments": {"conversation_id": conv["id"], "body": "allowed"},
            },
        )
        self.assertEqual(status, 200)
        self.assertFalse(body["result"]["isError"], body)
        proposed = json.loads(body["result"]["content"][0]["text"])
        self.assertEqual(proposed["status"], "pending_approval")


if __name__ == "__main__":
    unittest.main()
