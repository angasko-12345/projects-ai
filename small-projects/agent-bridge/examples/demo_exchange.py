"""Standalone demo: two coding agents, a browser companion, tasks, context.

Starts the real loopback server on an ephemeral port against a throwaway
database under D:\\tmp, then drives it with BridgeClient end to end.

The channel step proves the approval gate without any provider call: this
process temporarily removes provider keys/models from its own environment
(the server runs in this same process, so the server sees the same cleared
environment), so an approved resend must come back 503 not_configured
instead of reaching a paid API.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent_bridge.client import BridgeClient, BridgeError
from agent_bridge.server import make_server
from agent_bridge.store import BridgeStore

DEFAULT_DB = r"D:\tmp\agent-bridge-demo\demo.db"
TMP_ROOT = Path(r"D:\tmp")
PROVIDER_ENV_VARS = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "AGENT_BRIDGE_OPENAI_MODEL",
    "AGENT_BRIDGE_ANTHROPIC_MODEL",
    "AGENT_BRIDGE_GEMINI_MODEL",
)


def _pass(step: str) -> None:
    print(f"PASS {step}", flush=True)


def _prepare_db(db_path: Path) -> str:
    resolved = db_path.resolve()
    if not resolved.is_relative_to(TMP_ROOT.resolve()):
        raise SystemExit(f"error: --db must be under {TMP_ROOT}, got {resolved}")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm", ".token"):
        candidate = Path(f"{resolved}{suffix}")
        if candidate.exists():
            candidate.unlink()
    return str(resolved)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Agent Bridge demo exchange")
    parser.add_argument("--db", default=DEFAULT_DB, help=f"demo database (default: {DEFAULT_DB})")
    args = parser.parse_args(argv)

    db_text = _prepare_db(Path(args.db))
    token_file = f"{db_text}.token"
    store = BridgeStore(db_text)
    server, token = make_server(port=0, db_path=db_text, token_file=token_file, store=store)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = BridgeClient(f"http://127.0.0.1:{port}", token=token)
    saved_env: dict[str, str] = {}
    try:
        health = client.health()
        assert health["ok"] is True and health["service"] == "agent-bridge", health
        _pass("health")

        client.register_agent("coding-agent-a", kind="coding", capabilities=["coding"])
        client.register_agent(
            "coding-agent-b", kind="coding", capabilities=["coding", "review"]
        )
        client.register_agent(
            "browser-companion", kind="browser", capabilities=["consumer:chatgpt"]
        )
        _pass("register agents")

        project = client.create_project(
            "demo-project", root_path=r"D:\tmp\agent-bridge-demo\demo-project"
        )
        _pass("create project")

        conversation = client.create_conversation(
            "Demo exchange",
            project_id=project["id"],
            channel="consumer:chatgpt",
            created_by="coding-agent-a",
        )
        cid = int(conversation["id"])

        question = client.send_message(
            cid,
            "coding-agent-a",
            "What does the demo consumer chat suggest for the release notes?",
            recipient="browser-companion",
            kind="question",
        )
        _pass("coding-agent-a asks a question")

        companion_poll = client.poll("browser-companion", since_id=0)
        companion_ids = [m["id"] for m in companion_poll["messages"]]
        assert companion_ids == [question["id"]], companion_poll
        _pass("browser-companion polls and receives exactly the question")

        reply = client.send_message(
            cid,
            "browser-companion",
            "The chat suggests keeping release notes to three bullets.",
            recipient="coding-agent-a",
            kind="response",
            reply_to=question["id"],
        )
        assert reply["reply_to"] == question["id"] and reply["kind"] == "response", reply
        _pass("browser-companion posts a response")

        broadcast = client.send_message(
            cid,
            "coding-agent-a",
            "Status: release notes drafted, review needed.",
            kind="message",
        )
        b_poll = client.poll("coding-agent-b", since_id=0)
        b_ids = [m["id"] for m in b_poll["messages"]]
        assert b_ids == [broadcast["id"]], b_poll
        _pass("coding-agent-b poll receives broadcast only (directed mail stays directed)")

        task = client.create_task(
            "Review the release notes",
            body="Check the three-bullet draft before publishing.",
            required_capability="review",
            project_id=project["id"],
            conversation_id=cid,
            created_by="coding-agent-a",
        )
        assert task["assigned_to"] == "coding-agent-b", task
        moved = client.set_task_status(task["id"], "in_progress", actor="coding-agent-b")
        assert moved["status"] == "in_progress", moved
        _pass("task auto-routed to the review-capable agent and moved to in_progress")

        client.add_context(
            project["id"],
            "demo-goal",
            "Ship the three-bullet release notes after review.",
            author="coding-agent-a",
        )
        entries = client.list_context(project["id"])["entries"]
        assert any(entry["key"] == "demo-goal" for entry in entries), entries
        _pass("context entry written and read back")

        # Approval gate proof: clear provider env in this process (see module
        # docstring), so the approved resend cannot reach a real provider.
        for name in PROVIDER_ENV_VARS:
            if name in os.environ:
                saved_env[name] = os.environ.pop(name)
        try:
            gated = client.send_channel(
                "openai",
                "Write the release notes.",
                sender="coding-agent-a",
                conversation_id=cid,
            )
            assert gated["approval_required"] is True, gated
            approval = gated["approval"]
            assert approval["status"] == "pending", approval
            assert approval["action"] == "api_send:openai", approval
            assert "Write the release notes." not in approval["summary"], approval
            assert approval["payload"]["prompt_len"] == len("Write the release notes.")
            _pass("channel send without approval returns 202 approval_required")

            client.decide_approval(approval["id"], "approved", decided_by="demo")
            _pass("approval decided")

            try:
                client.send_channel(
                    "openai",
                    "Write the release notes.",
                    sender="coding-agent-a",
                    conversation_id=cid,
                    approval_id=approval["id"],
                )
            except BridgeError as error:
                assert error.status == 503, error
                assert "not configured" in error.message, error
            else:
                raise AssertionError("approved resend unexpectedly succeeded without env keys")
            _pass("approved resend reaches 503 not_configured (gate passed, no provider call)")
        finally:
            os.environ.update(saved_env)

        dashboard = client.dashboard()
        summary = {
            "agents": len(dashboard["agents"]),
            "conversations": len(dashboard["conversations"]),
            "messages": sum(c["message_count"] for c in dashboard["conversations"]),
            "pending_approvals": dashboard["pending_approvals"],
            "tasks_by_status": dashboard["tasks_by_status"],
            "unread_by_recipient": dashboard["unread_by_recipient"],
        }
        print("Dashboard summary (counts only):")
        print(json.dumps(summary, indent=2))
        _pass("dashboard fetched")
    finally:
        server.shutdown()
        server.server_close()
        store.close()

    print("DEMO PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
