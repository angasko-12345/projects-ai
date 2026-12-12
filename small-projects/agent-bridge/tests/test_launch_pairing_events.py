import argparse
import http.client
import json
import queue
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from agent_bridge import cli
from agent_bridge.events import EventBus, get_event_bus
from agent_bridge.server import make_server
from agent_bridge.store import BridgeStore


class _StubHealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = b"nope"
        self.send_response(503)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):  # noqa: A002
        pass


class EventBusTests(unittest.TestCase):
    def test_publish_subscribe_unsubscribe_and_default_data(self):
        bus = EventBus()
        first = bus.subscribe()
        second = bus.subscribe()

        bus.publish("message", {"conversation_id": 3, "message_id": 9})
        bus.publish("health")

        self.assertEqual(
            first.get_nowait(),
            {
                "type": "message",
                "data": {"conversation_id": 3, "message_id": 9},
            },
        )
        self.assertEqual(first.get_nowait(), {"type": "health", "data": {}})
        self.assertEqual(second.get_nowait()["type"], "message")
        self.assertEqual(second.get_nowait()["type"], "health")

        bus.unsubscribe(first)
        bus.publish("agent", {"agent": "alice"})
        with self.assertRaises(queue.Empty):
            first.get_nowait()
        self.assertEqual(second.get_nowait()["data"], {"agent": "alice"})

        bus.unsubscribe(second)
        bus.publish("agent", {"agent": "bob"})

    def test_full_queue_drops_oldest_without_blocking(self):
        bus = EventBus(maxsize=2)
        subscriber = bus.subscribe()
        for number in range(3):
            bus.publish("task", {"task_id": number})

        self.assertEqual(subscriber.get_nowait()["data"], {"task_id": 1})
        self.assertEqual(subscriber.get_nowait()["data"], {"task_id": 2})
        with self.assertRaises(queue.Empty):
            subscriber.get_nowait()

    def test_module_singleton_is_shared(self):
        self.assertIs(get_event_bus(), get_event_bus())


class LaunchPairingEventsTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.server, self.token = make_server(port=0, store=self.store)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.store.close()

    def _raw(self, method, path, body=None, headers=None, timeout=5):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        request_headers = dict(headers or {})
        if payload is not None:
            request_headers["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=request_headers)
        response = conn.getresponse()
        raw = response.read()
        status = response.status
        response_headers = dict(response.getheaders())
        conn.close()
        text = raw.decode("utf-8", errors="replace")
        try:
            parsed = json.loads(text) if text else {}
        except ValueError:
            parsed = {"_text": text}
        return status, parsed, response_headers

    def _cookie_header(self):
        status, _, headers = self._raw(
            "GET",
            "/api/session-bootstrap",
            headers={
                "Origin": f"http://127.0.0.1:{self.port}",
                "X-Agent-Bridge-Token": self.token,
            },
        )
        self.assertEqual(status, 200)
        cookie = headers.get("Set-Cookie", "").split(";")[0]
        self.assertTrue(cookie.startswith("agent_bridge_session="))
        return {"Cookie": cookie}

    def _arm_code(self):
        status, body, _ = self._raw("POST", "/api/pairing/arm", {}, headers=self._cookie_header())
        self.assertEqual(status, 200)
        self.assertEqual(body["expires_in"], 120)
        self.assertTrue(body["code"])
        return body["code"]

    def test_sse_hello_then_message_event(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(
            "GET",
            "/api/events",
            headers={"X-Agent-Bridge-Token": self.token},
        )
        response = conn.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Type"), "text/event-stream")
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertEqual(response.getheader("Connection"), "keep-alive")
        self.assertIsNone(response.getheader("Content-Length"))

        hello_line = response.fp.readline().decode("utf-8").strip()
        self.assertEqual(json.loads(hello_line.removeprefix("data: ")), {"type": "hello"})
        self.assertEqual(response.fp.readline(), b"\n")

        status, conversation, _ = self._raw(
            "POST",
            "/api/conversations",
            {"title": "Live chat"},
            headers={"X-Agent-Bridge-Token": self.token},
        )
        self.assertEqual(status, 201)
        status, message, _ = self._raw(
            "POST",
            f"/api/conversations/{conversation['id']}/messages",
            {"sender": "alice", "body": "hello live"},
            headers={"X-Agent-Bridge-Token": self.token},
        )
        self.assertEqual(status, 201)

        found = None
        deadline = time.time() + 4
        while time.time() < deadline:
            line = response.fp.readline().decode("utf-8").strip()
            if not line:
                continue
            self.assertTrue(line.startswith("data: "), line)
            event = json.loads(line.removeprefix("data: "))
            if event.get("type") == "message":
                found = event
                break
        conn.close()
        self.assertIsNotNone(found)
        self.assertEqual(found["data"]["conversation_id"], conversation["id"])
        self.assertEqual(found["data"]["message_id"], message["id"])
        self.assertNotIn("hello live", json.dumps(found))

    def test_sse_requires_auth(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        conn.request("GET", "/api/events")
        response = conn.getresponse()
        body = response.read().decode("utf-8", errors="replace")
        conn.close()
        self.assertEqual(response.status, 401)
        self.assertNotIn('"type": "hello"', body)
        self.assertNotIn('"type":"hello"', body)

    def test_pairing_arm_requires_cookie(self):
        for headers in (
            {},
            {"X-Agent-Bridge-Token": self.token},
            {"Cookie": "agent_bridge_session=wrong"},
        ):
            status, body, _ = self._raw("POST", "/api/pairing/arm", {}, headers=headers)
            self.assertNotEqual(status, 200)
            self.assertNotIn(self.token, json.dumps(body))
            self.assertNotIn("code", body)

        status, body, _ = self._raw("POST", "/api/pairing/arm", {}, headers=self._cookie_header())
        self.assertEqual(status, 200)
        self.assertEqual(body["expires_in"], 120)
        self.assertTrue(body["code"])
        self.assertNotIn(self.token, json.dumps(body))

    def test_pairing_redeem_wrong_correct_and_consumed(self):
        code = self._arm_code()

        status, body, _ = self._raw("POST", "/api/pairing/redeem", {"code": "wrong-code"})
        self.assertEqual(status, 401)
        self.assertEqual(body, {"error": "invalid_pairing_code"})
        self.assertNotIn(self.token, json.dumps(body))

        status, body, _ = self._raw("POST", "/api/pairing/redeem", {"code": code})
        self.assertEqual(status, 200)
        self.assertEqual(body, {"token": self.token})

        status, body, _ = self._raw("POST", "/api/pairing/redeem", {"code": code})
        self.assertEqual(status, 401)
        self.assertEqual(body, {"error": "invalid_pairing_code"})

    def test_bootstrap_code_single_use(self):
        code = self.server.bootstrap_code
        self.assertTrue(code)
        status, body, headers = self._raw(
            "POST", "/api/session-bootstrap", {"code": code}
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertIn("agent_bridge_session=", headers.get("Set-Cookie", ""))
        cookie = headers["Set-Cookie"].split(";")[0]
        status, body, _ = self._raw(
            "GET", "/api/token", headers={"Cookie": cookie}
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["token"], self.token)

        # Second use of the same code is refused and mints no cookie.
        status, _body, headers = self._raw(
            "POST", "/api/session-bootstrap", {"code": code}
        )
        self.assertEqual(status, 401)
        self.assertNotIn("Set-Cookie", headers)

    def test_bootstrap_code_expired_rejected(self):
        code = self.server.bootstrap_code
        self.assertTrue(code)
        with self.server.bootstrap_lock:
            self.server.bootstrap_codes[code] = time.time() - 1

        status, _body, headers = self._raw(
            "POST", "/api/session-bootstrap", {"code": code}
        )
        self.assertEqual(status, 401)
        self.assertNotIn("Set-Cookie", headers)

    def test_pairing_expired_code_rejected(self):
        code = self._arm_code()
        with self.server.pairing_lock:
            self.server.pairing_codes[code] = time.time() - 1

        status, body, _ = self._raw("POST", "/api/pairing/redeem", {"code": code})
        self.assertEqual(status, 401)
        self.assertEqual(body, {"error": "invalid_pairing_code"})
        self.assertNotIn(self.token, json.dumps(body))

    def test_pairing_rate_limit_after_five_failures(self):
        self._arm_code()
        for _ in range(5):
            status, body, _ = self._raw("POST", "/api/pairing/redeem", {"code": "bad-code"})
            self.assertEqual(status, 401)
            self.assertEqual(body, {"error": "invalid_pairing_code"})

        status, body, _ = self._raw("POST", "/api/pairing/redeem", {"code": "bad-code"})
        self.assertEqual(status, 429)
        self.assertEqual(body, {"error": "too_many_pairing_attempts"})

    def test_pairing_replaces_previous_code(self):
        first_code = self._arm_code()
        second_code = self._arm_code()
        self.assertNotEqual(first_code, second_code)

        status, body, _ = self._raw("POST", "/api/pairing/redeem", {"code": first_code})
        self.assertEqual(status, 401)

        status, body, _ = self._raw("POST", "/api/pairing/redeem", {"code": second_code})
        self.assertEqual(status, 200)
        self.assertEqual(body, {"token": self.token})

    def test_launch_running_server_returns_zero_without_rebinding(self):
        args = argparse.Namespace(
            host="127.0.0.1",
            port=self.port,
            no_browser=True,
        )
        with mock.patch.object(cli, "_run_server") as run_server:
            result = cli._launch(args)
        self.assertEqual(result, 0)
        run_server.assert_not_called()

        status, body, _ = self._raw("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])

    def test_launch_offline_delegates_to_run_server(self):
        probe = ThreadingHTTPServer(("127.0.0.1", 0), _StubHealthHandler)
        free_port = int(probe.server_address[1])
        probe.server_close()
        args = argparse.Namespace(
            host="127.0.0.1",
            port=free_port,
            no_browser=True,
        )
        with mock.patch.object(cli, "_run_server", return_value=0) as run_server:
            result = cli._launch(args)
        self.assertEqual(result, 0)
        run_server.assert_called_once_with(args)

    def test_launch_non_200_health_returns_one(self):
        stub = ThreadingHTTPServer(("127.0.0.1", 0), _StubHealthHandler)
        thread = threading.Thread(target=stub.serve_forever, daemon=True)
        thread.start()
        args = argparse.Namespace(
            host="127.0.0.1",
            port=int(stub.server_address[1]),
            no_browser=True,
        )
        try:
            with mock.patch.object(cli, "_run_server") as run_server:
                result = cli._launch(args)
            self.assertEqual(result, 1)
            run_server.assert_not_called()
        finally:
            stub.shutdown()
            stub.server_close()

    def test_launch_parser_and_main_dispatch(self):
        parser = cli._build_parser()
        parsed = parser.parse_args(["launch", "--no-browser", "--no-tunnel"])
        self.assertEqual(parsed.command, "launch")
        self.assertTrue(parsed.no_browser)
        self.assertTrue(parsed.no_tunnel)

        with mock.patch.object(cli, "_launch", return_value=0) as launch:
            result = cli.main(["launch", f"--port={self.port}", "--no-browser"])
        self.assertEqual(result, 0)
        launch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
