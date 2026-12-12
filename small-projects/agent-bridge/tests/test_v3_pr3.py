import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_bridge import auto_talk, channels
from agent_bridge.channels import ChannelNotConfigured, send_via_provider
from agent_bridge.compat import AGENT_SPECS, doctor
from agent_bridge.gitctx import git_diff_text, git_status_summary
from agent_bridge.launcher import (
    get_session,
    launch_agent_session,
    read_session_output,
    stop_session,
)
from agent_bridge.mcp_server import TOOLS as STDIO_TOOLS
from agent_bridge.mcp_server import handle_message
from agent_bridge.remote_server import REMOTE_TOOLS, handle_remote_message
from agent_bridge.server import TOKEN_HEADER, make_server
from agent_bridge.store import BridgeStore


def _temp_dir(test_case):
    tmp_root = Path(r"D:\tmp")
    if not tmp_root.is_dir():
        test_case.skipTest("D:\\tmp is not available")
    tmp = tempfile.TemporaryDirectory(dir=str(tmp_root))
    test_case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


def _fake_run(stdout="", stderr=""):
    def run(args, **kwargs):
        return SimpleNamespace(stdout=stdout, stderr=stderr)

    return run


def _agent(result, name):
    return next(agent for agent in result["agents"] if agent["name"] == name)


class FakeTransport:
    def __init__(self, status=200, body=None):
        self.status = status
        self.body = body or {}
        self.calls = []

    def __call__(self, method, url, headers, body_bytes, timeout):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers),
                "body": json.loads(body_bytes.decode("utf-8")),
                "timeout": timeout,
            }
        )
        return self.status, json.dumps(self.body).encode("utf-8")


class AiderCompatTests(unittest.TestCase):
    def test_aider_spec_present(self):
        spec = next(item for item in AGENT_SPECS if item["name"] == "aider")
        self.assertEqual(spec["binary"], "aider")
        self.assertEqual(spec["display_name"], "Aider")
        self.assertEqual(spec["version_args"], ["--version"])
        self.assertEqual(spec["snippet_kind"], "none")
        self.assertEqual(
            spec["notes"],
            [
                "Manual setup: Aider reads .aider.conf.yml YAML; add an mcp "
                "section by hand - bridge never guess-writes YAML."
            ],
        )
        self.assertEqual(
            spec["config_candidates"],
            (
                ("home", ".aider.conf.yml", "user"),
                ("project", ".aider.conf.yml", "project"),
            ),
        )

    def test_doctor_reports_aider_and_llama_slots(self):
        home = _temp_dir(self)
        project = home / "proj"
        project.mkdir()

        def which(name):
            return r"C:\fake\aider.EXE" if name == "aider" else None

        with mock.patch.dict(
            os.environ,
            {
                "AGENT_BRIDGE_LLAMA_CODER_BASE_URL": "http://127.0.0.1:8080/v1",
                "AGENT_BRIDGE_LLAMA_CODER_MODEL": "coder-model",
                "AGENT_BRIDGE_LLAMA_REVIEWER_BASE_URL": "http://127.0.0.1:8081/v1",
            },
            clear=True,
        ):
            result = doctor(
                home=home,
                project=project,
                appdata=home / "Roaming",
                which_fn=which,
                run_fn=_fake_run(stdout="aider 0.86.0\n"),
            )

        agent = _agent(result, "aider")
        self.assertTrue(agent["found"])
        self.assertEqual(agent["version"], "0.86.0")
        self.assertEqual(agent["snippet_kind"], "none")
        self.assertIn("Manual setup: Aider reads .aider.conf.yml", agent["notes"][0])
        scopes = {c["scope"]: c["path"] for c in agent["config_candidates"]}
        self.assertTrue(scopes["user"].endswith("/.aider.conf.yml"))
        self.assertTrue(scopes["project"].endswith("/.aider.conf.yml"))

        self.assertEqual(
            result["llama_slots"],
            [
                {
                    "slot": "coder",
                    "base_url_env_set": True,
                    "model_env_set": True,
                },
                {
                    "slot": "reviewer",
                    "base_url_env_set": True,
                    "model_env_set": False,
                },
            ],
        )
        # No env values leak into the doctor payload.
        self.assertNotIn("127.0.0.1:8080", json.dumps(result["llama_slots"]))


class LlamaSlotChannelTests(unittest.TestCase):
    def test_resolve_provider_slot(self):
        self.assertEqual(auto_talk.resolve_provider("llama:coder"), "llama:coder")
        self.assertEqual(auto_talk.resolve_provider(" LLAMA:Reviewer "), "llama:reviewer")
        self.assertIsNone(auto_talk.resolve_provider("llama:"))
        self.assertIsNone(auto_talk.resolve_provider("llama:not a slot!"))

    def test_resolve_slot_base_url_reads_env(self):
        with mock.patch.dict(
            os.environ,
            {
                "AGENT_BRIDGE_LLAMA_CODER_BASE_URL": "http://127.0.0.1:8080/v1/",
                "AGENT_BRIDGE_LLAMA_CODER_MODEL": "coder-model",
                "AGENT_BRIDGE_LLAMA_CODER_WIRE_API": "chat_completions",
            },
            clear=True,
        ):
            self.assertEqual(
                channels.resolve_slot_base_url("coder"),
                (
                    "http://127.0.0.1:8080/v1",
                    "coder-model",
                    "chat_completions",
                ),
            )

    def test_send_via_slot_uses_slot_envs(self):
        body = {"choices": [{"message": {"content": "slot answer"}}]}
        transport = FakeTransport(body=body)
        with mock.patch.dict(
            os.environ,
            {
                "AGENT_BRIDGE_LLAMA_CODER_BASE_URL": "http://127.0.0.1:8080/v1",
                "AGENT_BRIDGE_LLAMA_CODER_MODEL": "coder-model",
                "AGENT_BRIDGE_LLAMA_CODER_WIRE_API": "chat_completions",
            },
            clear=True,
        ):
            result = send_via_provider(
                "llama:coder", "Say hi", transport=transport, slot="coder"
            )
        self.assertEqual(result.text, "slot answer")
        self.assertEqual(result.provider, "llama:coder")
        self.assertEqual(result.model, "coder-model")
        call = transport.calls[0]
        self.assertEqual(call["url"], "http://127.0.0.1:8080/v1/chat/completions")
        self.assertEqual(
            call["body"],
            {
                "model": "coder-model",
                "messages": [{"role": "user", "content": "Say hi"}],
            },
        )

    def test_send_via_slot_missing_env_not_configured(self):
        transport = FakeTransport()
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ChannelNotConfigured) as ctx:
                send_via_provider(
                    "llama:coder", "hi", transport=transport, slot="coder"
                )
        self.assertIn("AGENT_BRIDGE_LLAMA_CODER_BASE_URL", str(ctx.exception))
        self.assertEqual(transport.calls, [])

    def test_auto_talk_slot_reply_sender_and_kwarg(self):
        store = BridgeStore(":memory:")
        self.addCleanup(store.close)
        store.register_agent("agent-a", kind="opencode", participant_id="opencode-A")
        store.register_agent("agent-b", kind="opencode", participant_id="opencode-B")
        conv = store.create_conversation("Slot chat", channel="llama:coder")
        store.set_conversation_auto(conv["id"], auto_relay=True, max_turns=5)
        message = store.add_message(
            conv["id"], "agent-a", "hello slot", to_participant="opencode-B"
        )
        conversation = store.get_conversation(conv["id"])
        calls = []

        def fake_send(provider, prompt, **kwargs):
            calls.append((provider, kwargs))
            return channels.ChannelResult("slot reply", provider, "m", 200)

        with mock.patch.object(channels, "send_via_provider", side_effect=fake_send):
            thread = auto_talk.schedule_autoreply(
                store, message, conversation, "llama:coder"
            )
            self.assertIsNotNone(thread)
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())

        self.assertEqual(calls[0][0], "llama:coder")
        self.assertEqual(calls[0][1].get("slot"), "coder")
        responses = [
            item
            for item in store.list_messages(conv["id"])
            if item["kind"] == "response"
        ]
        self.assertEqual(len(responses), 1)
        self.assertEqual(responses[0]["sender"], "llama:coder")
        self.assertEqual(responses[0]["body"], "slot reply")


def _run_git(repo, *args):
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        timeout=15,
        shell=False,
    )
    if completed.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {completed.stderr}")
    return completed.stdout


@unittest.skipUnless(shutil.which("git"), "git not found")
class GitCtxTests(unittest.TestCase):
    def setUp(self):
        self.root = _temp_dir(self)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        _run_git(self.repo, "init")
        _run_git(self.repo, "config", "user.email", "test@example.com")
        _run_git(self.repo, "config", "user.name", "Test")
        (self.repo / "file.txt").write_text("one\n", encoding="utf-8")
        (self.repo / ".env").write_text("SECRET=first\n", encoding="utf-8")
        (self.repo / "package-lock.json").write_text("lock-first\n", encoding="utf-8")
        _run_git(self.repo, "add", ".")
        _run_git(self.repo, "commit", "-m", "initial")
        (self.repo / "file.txt").write_text("one\ntwo\n", encoding="utf-8")
        (self.repo / ".env").write_text("SECRET=should-not-appear\n", encoding="utf-8")
        (self.repo / "package-lock.json").write_text(
            "lock-should-not-appear\n", encoding="utf-8"
        )
        (self.repo / "new.txt").write_text("untracked\n", encoding="utf-8")

    def test_status_lists_modified_file(self):
        summary = git_status_summary(self.repo)
        self.assertTrue(summary["branch"])
        self.assertFalse(summary["clean"])
        paths = {entry["path"]: entry["status"] for entry in summary["changed"]}
        self.assertIn("file.txt", paths)
        self.assertIn("new.txt", paths)
        self.assertIn(".env", paths)
        self.assertIsInstance(summary["staged"], int)
        self.assertGreaterEqual(summary["untracked"], 1)

    def test_diff_excludes_env_and_lockfile(self):
        diff = git_diff_text(self.repo)
        self.assertFalse(diff["truncated"])
        self.assertIn("file.txt", diff["files"])
        self.assertIn("two", diff["text"])
        self.assertNotIn("should-not-appear", diff["text"])
        self.assertNotIn("lock-should-not-appear", diff["text"])
        self.assertNotIn(".env", diff["files"])
        self.assertNotIn("package-lock.json", diff["files"])
        self.assertIn(".env", diff["excluded"])
        self.assertIn("package-lock.json", diff["excluded"])

    def test_diff_truncation_flag(self):
        diff = git_diff_text(self.repo, max_chars=20)
        self.assertTrue(diff["truncated"])
        self.assertIn("[diff truncated]", diff["text"])

    def test_validation_errors(self):
        with self.assertRaises(ValueError):
            git_status_summary(self.repo / "missing")
        plain = self.root / "plain"
        plain.mkdir()
        with self.assertRaises(RuntimeError) as ctx:
            git_status_summary(plain)
        self.assertEqual(str(ctx.exception), "not a git repository")
        with self.assertRaises(RuntimeError):
            git_diff_text(plain)


class PatchStoreAndMcpTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.conv = self.store.create_conversation("Patch chat")

    def tearDown(self):
        self.store.close()

    def test_propose_patch_store_shape_pending(self):
        message = self.store.propose_patch(
            self.conv["id"], "agent-a", "Fix thing", "diff --git a/x b/x\n+hi\n"
        )
        self.assertEqual(message["kind"], "patch")
        self.assertEqual(message["approval_state"], "pending_approval")
        self.assertEqual(
            json.loads(message["body"]),
            {"title": "Fix thing", "diff": "diff --git a/x b/x\n+hi\n"},
        )

    def test_propose_patch_diff_too_large(self):
        with self.assertRaises(ValueError):
            self.store.propose_patch(
                self.conv["id"], "agent-a", "big", "x" * 60001
            )

    def test_stdio_tool_list_and_call(self):
        names = {tool["name"] for tool in STDIO_TOOLS}
        self.assertIn("bridge_propose_patch", names)
        response = handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "bridge_propose_patch",
                    "arguments": {
                        "conversation_id": self.conv["id"],
                        "sender": "agent-a",
                        "title": "Stdio patch",
                        "diff": "diff text",
                    },
                },
            },
            self.store,
        )
        payload = response["result"]
        self.assertFalse(payload["isError"], payload)
        created = json.loads(payload["content"][0]["text"])
        self.assertEqual(created["kind"], "patch")
        self.assertEqual(created["sender"], "agent-a")
        self.assertEqual(
            json.loads(created["body"]), {"title": "Stdio patch", "diff": "diff text"}
        )

        too_big = handle_message(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "bridge_propose_patch",
                    "arguments": {
                        "conversation_id": self.conv["id"],
                        "sender": "agent-a",
                        "title": "big",
                        "diff": "x" * 60001,
                    },
                },
            },
            self.store,
        )
        self.assertTrue(too_big["result"]["isError"])

    def test_remote_tool_list_and_pending_propose(self):
        names = {tool["name"] for tool in REMOTE_TOOLS}
        self.assertIn("bridge_propose_patch", names)
        response = handle_remote_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "bridge_propose_patch",
                    "arguments": {
                        "conversation_id": self.conv["id"],
                        "title": "Remote patch",
                        "diff": "remote diff",
                        "sender_label": "gemini",
                    },
                },
            },
            self.store,
            token_scope="write",
        )
        payload = response["result"]
        self.assertFalse(payload["isError"], payload)
        created = json.loads(payload["content"][0]["text"])
        self.assertEqual(created["status"], "pending_approval")
        stored = self.store.get_message(created["message_id"])
        self.assertIsNotNone(stored)
        self.assertEqual(stored["kind"], "patch")
        self.assertEqual(stored["sender"], "remote-mcp:gemini")
        self.assertEqual(stored["approval_state"], "pending_approval")
        self.assertEqual(
            json.loads(stored["body"]),
            {"title": "Remote patch", "diff": "remote diff"},
        )


class _FakeProcess:
    def __init__(self, pid=4242):
        self.pid = pid
        self.returncode = None

    def terminate(self):
        self.returncode = 0

    def kill(self):
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode if self.returncode is not None else 0

    def poll(self):
        return self.returncode


class LauncherOutputTests(unittest.TestCase):
    def test_read_session_output_tail(self):
        root = _temp_dir(self)
        project = root / "proj"
        project.mkdir()
        fake = _FakeProcess()

        def fake_popen(command, **kwargs):
            return fake

        with mock.patch(
            "agent_bridge.launcher.subprocess.Popen", side_effect=fake_popen
        ):
            session = launch_agent_session(
                "codex", project, "hello prompt", db_path=root / "bridge.db"
            )
        try:
            log_path = Path(session["log_path"])
            with open(log_path, "ab") as handle:
                handle.write(b"first line\nsecond line tail\n")
            output = read_session_output(session["session_id"], max_chars=10)
            self.assertEqual(output["status"], "running")
            self.assertEqual(output["text"], "line tail\n")
            self.assertIn("log_path", get_session(session["session_id"]))
            with self.assertRaises(KeyError):
                read_session_output("no-such-session")
        finally:
            stop_session(session["session_id"])


class Pr3HttpTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.server, self.token = make_server(port=0, store=self.store)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.port}"
        self.store.register_agent(
            "agent-a", kind="opencode", participant_id="agent-a"
        )
        self.store.register_agent(
            "agent-b", kind="opencode", participant_id="agent-b"
        )
        self.conv = self.store.create_conversation("HTTP patch chat")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.store.close()

    def _http(self, method, path, payload=None):
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if self.token:
            headers[TOKEN_HEADER] = self.token
        request = urllib.request.Request(
            f"{self.base}{path}", data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            raw = error.read().decode("utf-8")
            error.close()
            try:
                return error.code, json.loads(raw)
            except ValueError:
                return error.code, {"error": raw}

    def test_patch_route_converts_and_rejects_non_patch(self):
        patch = self.store.propose_patch(
            self.conv["id"], "agent-a", "Fix it", "diff --git a/x b/x\n+code\n"
        )
        status, body = self._http(
            "POST",
            "/api/patches/route",
            {"message_id": patch["id"], "to_participant": "agent-b"},
        )
        self.assertEqual(status, 201, body)
        self.assertEqual(body["kind"], "message")
        self.assertEqual(body["sender"], "agent-a")
        self.assertEqual(body["to_participant"], "agent-b")
        self.assertEqual(
            body["body"],
            "Patch from agent-a: Fix it\n\ndiff --git a/x b/x\n+code\n",
        )

        plain = self.store.add_message(self.conv["id"], "agent-a", "plain")
        status, body = self._http(
            "POST",
            "/api/patches/route",
            {"message_id": plain["id"], "to_participant": "agent-b"},
        )
        self.assertEqual(status, 400, body)

    @unittest.skipUnless(shutil.which("git"), "git not found")
    def test_git_routes(self):
        root = _temp_dir(self)
        repo = root / "repo"
        repo.mkdir()
        _run_git(repo, "init")
        _run_git(repo, "config", "user.email", "test@example.com")
        _run_git(repo, "config", "user.name", "Test")
        (repo / "file.txt").write_text("one\n", encoding="utf-8")
        _run_git(repo, "add", ".")
        _run_git(repo, "commit", "-m", "initial")
        (repo / "file.txt").write_text("one\ntwo\n", encoding="utf-8")

        status, body = self._http(
            "POST", "/api/git/status", {"project_dir": str(repo)}
        )
        self.assertEqual(status, 200, body)
        self.assertFalse(body["clean"])
        self.assertIn("file.txt", {e["path"] for e in body["changed"]})

        status, body = self._http("POST", "/api/git/diff", {"project_dir": str(repo)})
        self.assertEqual(status, 200, body)
        self.assertIn("file.txt", body["files"])
        self.assertFalse(body["truncated"])

    def test_launch_output_route(self):
        root = _temp_dir(self)
        project = root / "proj"
        project.mkdir()
        fake = _FakeProcess()

        def fake_popen(command, **kwargs):
            return fake

        with mock.patch(
            "agent_bridge.launcher.subprocess.Popen", side_effect=fake_popen
        ):
            session = launch_agent_session(
                "codex", project, "hello prompt", db_path=root / "bridge.db"
            )
        try:
            with open(session["log_path"], "a", encoding="utf-8") as handle:
                handle.write("http tail line\n")
            status, body = self._http(
                "GET",
                f"/api/launch/sessions/{session['session_id']}/output",
            )
            self.assertEqual(status, 200, body)
            self.assertEqual(body["status"], "running")
            self.assertIn("http tail line", body["text"])
        finally:
            stop_session(session["session_id"])


if __name__ == "__main__":
    unittest.main()
