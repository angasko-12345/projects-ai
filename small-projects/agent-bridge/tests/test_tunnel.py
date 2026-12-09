import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from agent_bridge.server import make_server
from agent_bridge.store import BridgeStore
from agent_bridge.tunnel import TunnelManager

FAKE_HOST = "fake-tunnel.trycloudflare.com"
FAKE_SCRIPT = (
    "import sys, time\n"
    'sys.stderr.write("INF |  https://fake-tunnel.trycloudflare.com  |\\n")\n'
    "sys.stderr.flush()\n"
    "time.sleep(60)\n"
)


def _temp_root(test_case):
    tmp_root = Path(r"D:\tmp")
    kwargs = {"dir": str(tmp_root)} if tmp_root.is_dir() else {}
    tmp = tempfile.TemporaryDirectory(**kwargs)
    test_case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


def _fake_verifier(host, remote_port):
    return True, "ok"


class TunnelTests(unittest.TestCase):
    def setUp(self):
        self.root = _temp_root(self)
        self.store = BridgeStore(self.root / "main.db")
        self.addCleanup(self.store.close)
        self.script = self.root / "fake_cloudflared.py"
        self.script.write_text(FAKE_SCRIPT, encoding="utf-8")
        self.manager = TunnelManager(
            self.store,
            6768,
            cloudflared_cmd=[sys.executable, str(self.script)],
            verifier=_fake_verifier,
        )
        self.addCleanup(self.manager.stop)

    def _call(self, port, token, method, path):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
        headers = {"X-Agent-Bridge-Token": token}
        connection.request(method, path, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        connection.close()
        text = raw.decode("utf-8", errors="replace")
        return response.status, (json.loads(text) if text else {})

    def _serve(self, manager):
        server, token = make_server(port=0, store=self.store, tunnel_manager=manager)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server, token

    # -- manager --------------------------------------------------------------

    def test_start_sets_settings_and_stop_clears_process(self):
        result = self.manager.start()
        self.assertEqual(result["state"], "running", result)
        self.assertEqual(result["url"], f"https://{FAKE_HOST}/mcp")
        self.assertEqual(result["tunnel_host"], FAKE_HOST)
        self.assertTrue(result["verified"])
        self.assertIsNone(result["error"])

        settings = self.store.get_remote_settings()
        self.assertTrue(settings["enabled"])
        self.assertEqual(settings["tunnel_host"], FAKE_HOST)

        process = self.manager._process
        self.assertIsNotNone(process)
        self.assertIsNone(process.poll())

        stopped = self.manager.stop()
        self.assertEqual(stopped["state"], "off")
        self.assertIsNone(stopped["url"])
        self.assertFalse(stopped["verified"])
        self.assertIsNotNone(process.poll())
        self.assertEqual(self.store.get_remote_settings()["tunnel_host"], FAKE_HOST)

    def test_start_is_idempotent(self):
        first = self.manager.start()
        process = self.manager._process
        second = self.manager.start()
        self.assertEqual(second["state"], "running")
        self.assertEqual(second["url"], first["url"])
        self.assertIs(self.manager._process, process)

    def test_settings_roundtrip(self):
        self.store.set_remote_settings(
            enabled=True, tunnel_host="roundtrip.trycloudflare.com", auto_approve=False
        )
        settings = self.store.get_remote_settings()
        self.assertEqual(settings["tunnel_host"], "roundtrip.trycloudflare.com")
        self.assertTrue(settings["enabled"])
        self.assertFalse(settings["auto_approve"])

    def test_missing_binary_fails_with_hint(self):
        manager = TunnelManager(
            self.store,
            6768,
            cloudflared_cmd=[str(self.root / "missing-cloudflared.exe")],
            verifier=_fake_verifier,
        )
        self.addCleanup(manager.stop)
        result = manager.start()
        self.assertEqual(result["state"], "failed")
        self.assertIn("cloudflared not found", result["error"])
        self.assertIn("winget install --id Cloudflare.cloudflared --exact", result["error"])
        self.assertIsNone(result["url"])
        self.assertFalse(result["verified"])

    # -- HTTP -----------------------------------------------------------------

    def test_http_routes_with_manager(self):
        server, token = self._serve(self.manager)
        port = int(server.server_address[1])

        status, body = self._call(port, token, "POST", "/api/remote/tunnel/start")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["state"], "running")
        self.assertEqual(body["url"], f"https://{FAKE_HOST}/mcp")
        self.assertTrue(body["verified"])

        status, body = self._call(port, token, "GET", "/api/remote/tunnel/status")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["state"], "running")

        status, body = self._call(port, token, "POST", "/api/remote/tunnel/stop")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["state"], "off")

    def test_http_route_503_without_manager(self):
        server, token = self._serve(None)
        port = int(server.server_address[1])
        status, body = self._call(port, token, "POST", "/api/remote/tunnel/start")
        self.assertEqual(status, 503, body)
        self.assertEqual(body["error"], "tunnel_unavailable")


if __name__ == "__main__":
    unittest.main()
