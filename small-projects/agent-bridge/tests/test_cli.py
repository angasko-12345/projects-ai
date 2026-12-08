import io
import json
import threading
import unittest
from contextlib import redirect_stdout

from agent_bridge.cli import main
from agent_bridge.server import make_server
from agent_bridge.store import BridgeStore


class CliTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.server, self.token = make_server(port=0, store=self.store)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url_arg = f"--url=http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.store.close()

    def _run(self, argv):
        # A urlsafe token may start with "-", which argparse would read as
        # an option; the "=" form keeps the value attached.
        normalized = []
        skip_next = False
        for item in argv:
            if skip_next:
                normalized[-1] = f"{normalized[-1]}={item}"
                skip_next = False
            elif item == "--token":
                normalized.append(item)
                skip_next = True
            else:
                normalized.append(item)
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = main(normalized)
        return code, buffer.getvalue()

    def test_help_exits_zero(self):
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                main(["--help"])
        self.assertEqual(ctx.exception.code, 0)

    def test_register_and_agents_global_token(self):
        code, out = self._run(
            [
                self.url_arg,
                "--token",
                self.token,
                "register",
                "--name",
                "cli-agent",
                "--kind",
                "cli",
                "--capabilities",
                "code,docs",
            ]
        )
        self.assertEqual(code, 0)
        agent = json.loads(out)
        self.assertEqual(agent["name"], "cli-agent")
        self.assertEqual(agent["capabilities"], ["code", "docs"])

        code, out = self._run(
            [self.url_arg, "agents", "--token", self.token]
        )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["agents"][0]["name"], "cli-agent")

    def test_new_conversation_send_poll(self):
        self._run(
            [self.url_arg, "--token", self.token, "register", "--name", "sender1"]
        )
        code, out = self._run(
            [
                self.url_arg,
                "--token",
                self.token,
                "new-conversation",
                "--title",
                "CLI chat",
            ]
        )
        self.assertEqual(code, 0)
        conv = json.loads(out)
        code, out = self._run(
            [
                self.url_arg,
                "--token",
                self.token,
                "send",
                "--conversation",
                str(conv["id"]),
                "--sender",
                "sender1",
                "--body",
                "from cli",
                "--to",
                "someone",
            ]
        )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["body"], "from cli")
        code, out = self._run(
            [self.url_arg, "--token", self.token, "poll", "--agent", "someone"]
        )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["messages"][0]["body"], "from cli")

    def test_dashboard_command(self):
        code, out = self._run(
            [self.url_arg, "--token", self.token, "dashboard"]
        )
        self.assertEqual(code, 0)
        self.assertIn("agents", json.loads(out))


if __name__ == "__main__":
    unittest.main()
