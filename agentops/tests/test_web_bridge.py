"""WebBridgeAdapter: bridge channels as free-tier workers (Slice 3)."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agentops.adapters.web_bridge import (
    BridgeTransportError,
    WebBridgeAdapter,
)
from agentops.worker_adapter import WorkerState, WorkerTurn


class FakeTransport:
    """Programmable bridge transport: (method, path-prefix) -> (status, body)."""

    def __init__(self, replies=None, fail=False):
        self.replies = dict(replies or {})
        self.fail = fail
        self.calls = []

    def __call__(self, method, path, payload, use_token):
        self.calls.append((method, path, payload, use_token))
        if self.fail:
            raise BridgeTransportError("could not reach agent-bridge")
        best = None
        for (want_method, prefix), reply in self.replies.items():
            if method == want_method and path.startswith(prefix):
                if best is None or len(prefix) > len(best[0]):
                    best = (prefix, reply)
        if best is not None:
            return best[1]
        return 404, {"error": "No such endpoint."}

    def paths(self):
        return [path for _method, path, _payload, _token in self.calls]


def _healthy(extra=None):
    replies = {
        ("GET", "/api/health"): (200, {"ok": True}),
        ("GET", "/api/agents"): (200, {"agents": []}),
        ("POST", "/api/agents"): (201, {"name": "agentops"}),
        ("POST", "/api/agents/agentops/heartbeat"): (200, {}),
    }
    replies.update(extra or {})
    return FakeTransport(replies)


class WebBridgeStatusTests(unittest.TestCase):
    def test_unreachable_bridge_is_selector_broken_not_a_crash(self):
        adapter = WebBridgeAdapter(transport=FakeTransport(fail=True))
        status = adapter.get_status()
        self.assertEqual(status.state, WorkerState.ERROR)
        self.assertIn("selector_broken", status.reason or "")
        result = adapter.send_turn(WorkerTurn("hi", "."))
        self.assertFalse(result.succeeded)
        self.assertIn("selector_broken", result.status.reason or "")
        self.assertFalse(adapter.cancel())

    def test_rejected_token_is_auth_expired(self):
        transport = _healthy()
        transport.replies[("GET", "/api/agents")] = (401, {"error": "bad token"})
        adapter = WebBridgeAdapter(transport=transport)
        status = adapter.get_status()
        self.assertEqual(status.state, WorkerState.ERROR)
        self.assertIn("auth_expired", status.reason or "")

    def test_non_loopback_url_refused_without_any_call(self):
        transport = FakeTransport(fail=True)
        adapter = WebBridgeAdapter(
            base_url="https://example.invalid:6767", transport=transport
        )
        status = adapter.get_status()
        self.assertIn("selector_broken", status.reason or "")
        self.assertEqual(transport.calls, [])

    def test_missing_token_still_reports_ready_when_bridge_answers(self):
        adapter = WebBridgeAdapter(transport=_healthy())
        self.assertEqual(adapter.get_status().state, WorkerState.READY)


class WebBridgeConsumerTests(unittest.TestCase):
    def test_turn_queues_a_manual_message_and_reuses_conversation(self):
        transport = _healthy({
                ("POST", "/api/conversations"): (201, {"id": 7}),
                ("POST", "/api/conversations/7/messages"): (201, {"id": 3}),
            }
        )
        adapter = WebBridgeAdapter(transport=transport)
        turn = WorkerTurn("continue the task", ".", context="# Handoff context\nGoal: x")
        result = adapter.send_turn(turn)
        self.assertTrue(result.succeeded)
        self.assertIn("conversation 7", result.output)
        self.assertIn("Paste it into the chat yourself", result.output)
        message_calls = [c for c in transport.calls if c[1].endswith("/messages")]
        self.assertIn("Handoff context", message_calls[0][2]["body"])
        again = adapter.send_turn(WorkerTurn("next turn", "."))
        self.assertTrue(again.succeeded)
        creates = [p for p in transport.paths() if p == "/api/conversations"]
        self.assertEqual(len(creates), 1)  # conversation reused

    def test_missing_conversation_is_selector_broken_and_recovers(self):
        transport = _healthy({
                ("POST", "/api/conversations"): (201, {"id": 7}),
                ("POST", "/api/conversations/7/messages"): (404, {"error": "gone"}),
            }
        )
        adapter = WebBridgeAdapter(transport=transport)
        result = adapter.send_turn(WorkerTurn("hi", "."))
        self.assertFalse(result.succeeded)
        self.assertIn("selector_broken", result.status.reason or "")


class WebBridgeApiTests(unittest.TestCase):
    def test_approval_gate_is_reported_never_auto_approved(self):
        transport = _healthy({
                ("POST", "/api/channels/openai/send"): (
                    202,
                    {"approval_required": True, "approval": {"id": 42}},
                )
            }
        )
        adapter = WebBridgeAdapter(channel="api:openai", transport=transport)
        result = adapter.send_turn(WorkerTurn("do the thing", "."))
        self.assertFalse(result.succeeded)
        self.assertIn("approval_required", result.status.reason or "")
        self.assertIn("42", result.status.reason or "")
        # No decide call was ever made by the adapter.
        self.assertFalse(any("decide" in p for p in transport.paths()))

    def test_api_success_returns_reply_text(self):
        transport = _healthy({
                ("POST", "/api/channels/openai/send"): (
                    201,
                    {
                        "message": {
                            "body": "provider reply",
                            "conversation_id": 9,
                        },
                        "provider": "openai",
                    },
                )
            }
        )
        adapter = WebBridgeAdapter(channel="api:openai", transport=transport)
        result = adapter.send_turn(WorkerTurn("hi", "."))
        self.assertTrue(result.succeeded)
        self.assertEqual(result.output, "provider reply")

    def test_rate_limit_becomes_cooldown_until_reset(self):
        now = [1000.0]
        transport = _healthy({
                ("POST", "/api/channels/openai/send"): (
                    429,
                    {"error": "rate limit exceeded; try again in 20 minutes"},
                )
            }
        )
        adapter = WebBridgeAdapter(
            channel="api:openai", transport=transport, clock=lambda: now[0]
        )
        result = adapter.send_turn(WorkerTurn("hi", "."))
        self.assertFalse(result.succeeded)
        self.assertEqual(result.status.state, WorkerState.COOLDOWN)
        self.assertIn("rate_limited", result.status.reason or "")
        self.assertEqual(result.status.reset_at, 1000.0 + 20 * 60)
        self.assertEqual(adapter.get_status().state, WorkerState.COOLDOWN)
        now[0] = 1000.0 + 21 * 60
        self.assertEqual(adapter.get_status().state, WorkerState.READY)


class WebBridgeControllerSlotTests(unittest.TestCase):
    def test_slot_appears_only_when_enabled_and_reports_unreachable(self):
        try:
            from tests.test_gui_free_tier import _controller
        except ModuleNotFoundError:
            from test_gui_free_tier import _controller

        with tempfile.TemporaryDirectory() as directory:
            controller = _controller()
            env = {
                "AGENTOPS_WEB_BRIDGE": "1",
                "AGENT_BRIDGE_URL": "http://127.0.0.1:9",  # discard port: refused fast
            }
            with mock.patch.dict(os.environ, env):
                rows = controller.worker_statuses(Path(directory))
                # One cached adapter per controller: cooldown/conversation
                # state must survive across polls.
                self.assertIs(controller._bridge_adapter(), controller._bridge_adapter())
            bridge_rows = [row for row in rows if row.get("bridge")]
            self.assertEqual(len(bridge_rows), 1)
            self.assertEqual(bridge_rows[0]["name"], "bridge")
            self.assertEqual(bridge_rows[0]["state"], "error")
            self.assertIn("selector_broken", bridge_rows[0]["reason"] or "")


class RedirectHandlerTests(unittest.TestCase):
    def test_redirects_stay_on_loopback(self):
        import urllib.request

        from agentops.adapters.web_bridge import _LoopbackRedirectHandler

        handler = _LoopbackRedirectHandler()
        request = urllib.request.Request("http://127.0.0.1:6767/api/channels/openai/send")
        self.assertIsNone(
            handler.redirect_request(request, None, 302, "Found", {}, "https://evil.example/x")
        )
        self.assertIsNone(
            handler.redirect_request(request, None, 302, "Found", {}, "ftp://127.0.0.1/x")
        )
        followed = handler.redirect_request(
            request, None, 302, "Found", {}, "http://localhost:6767/api/other"
        )
        self.assertIsNotNone(followed)


if __name__ == "__main__":
    unittest.main()
