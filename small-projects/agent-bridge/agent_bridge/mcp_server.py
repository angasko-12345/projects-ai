"""Minimal stdlib MCP stdio shim (JSON-RPC 2.0, newline-delimited).

This is a deliberately minimal subset with no SDK dependency: initialize,
notifications, ping, tools/list and tools/call over the bridge store.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

from .constants import PATCH_DIFF_MAX_CHARS
from .store import BridgeStore

SERVER_VERSION = "0.1.0"
DEFAULT_PROTOCOL = "2025-11-25"


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        result["required"] = required
    return result


def _str_prop(description: str) -> dict[str, Any]:
    return {"type": "string", "description": description}


def _int_prop(description: str) -> dict[str, Any]:
    return {"type": "integer", "description": description}


TOOLS: list[dict[str, Any]] = [
    {
        "name": "bridge_register_agent",
        "description": "Register an agent or refresh its heartbeat.",
        "inputSchema": _schema(
            {
                "name": _str_prop("Agent name"),
                "kind": _str_prop("Agent kind"),
                "capabilities": {"type": "array", "items": {"type": "string"}},
                "metadata": {"type": "object"},
                "participant_id": _str_prop("Participant id (defaults to name)"),
                "display_label": _str_prop("Human-readable label"),
                "role": _str_prop("Agent role"),
                "cwd": _str_prop("Working directory for this agent"),
                "branch": _str_prop("Git branch for this agent"),
            },
            ["name"],
        ),
    },
    {
        "name": "bridge_send_message",
        "description": "Send a message in a conversation.",
        "inputSchema": _schema(
            {
                "conversation_id": _int_prop("Conversation id"),
                "sender": _str_prop("Sender agent name"),
                "body": _str_prop("Message body"),
                "recipient": _str_prop("Recipient agent, * for broadcast, null for shared"),
                "kind": _str_prop("Message kind"),
                "reply_to": _int_prop("Message id being replied to"),
                "to_participant": _str_prop(
                    "Target participant id (subject to the relay gate)"
                ),
            },
            ["conversation_id", "sender", "body"],
        ),
    },
    {
        "name": "bridge_poll_messages",
        "description": "Poll directed and broadcast messages for an agent.",
        "inputSchema": _schema(
            {
                "agent": _str_prop("Agent name"),
                "since_id": _int_prop("Only messages with a larger id"),
                "limit": _int_prop("Maximum messages to return"),
            },
            ["agent"],
        ),
    },
    {
        "name": "bridge_list_agents",
        "description": "List registered agents with presence.",
        "inputSchema": _schema({}),
    },
    {
        "name": "bridge_create_task",
        "description": "Create a task, auto-assigning when assigned_to is omitted.",
        "inputSchema": _schema(
            {
                "title": _str_prop("Task title"),
                "body": _str_prop("Task body"),
                "assigned_to": _str_prop("Assignee agent name"),
                "required_capability": _str_prop("Capability the assignee should have"),
                "project_id": _int_prop("Project id"),
                "conversation_id": _int_prop("Conversation id"),
                "priority": _int_prop("Priority"),
                "created_by": _str_prop("Creator agent name"),
            },
            ["title"],
        ),
    },
    {
        "name": "bridge_list_tasks",
        "description": "List tasks, optionally filtered by status or assignee.",
        "inputSchema": _schema(
            {"status": _str_prop("Task status"), "assigned_to": _str_prop("Assignee")}
        ),
    },
    {
        "name": "bridge_add_context",
        "description": "Add a project context entry.",
        "inputSchema": _schema(
            {
                "project_id": _int_prop("Project id"),
                "key": _str_prop("Context key"),
                "body": _str_prop("Context body"),
                "author": _str_prop("Author agent name"),
            },
            ["project_id", "key", "body"],
        ),
    },
    {
        "name": "bridge_list_context",
        "description": "List context entries for a project.",
        "inputSchema": _schema({"project_id": _int_prop("Project id")}, ["project_id"]),
    },
    {
        "name": "bridge_dashboard",
        "description": "Return the bridge dashboard summary.",
        "inputSchema": _schema({}),
    },
    {
        "name": "bridge_create_conversation",
        "description": "Create a conversation.",
        "inputSchema": _schema(
            {
                "title": _str_prop("Conversation title"),
                "project_id": _int_prop("Project id"),
                "channel": _str_prop("Channel name"),
                "created_by": _str_prop("Creator agent name"),
            },
            ["title"],
        ),
    },
    {
        "name": "bridge_list_conversations",
        "description": "List conversations, optionally filtered by status.",
        "inputSchema": _schema({"status": _str_prop("Conversation status")}),
    },
    {
        "name": "bridge_propose_patch",
        "description": "Propose a patch (kind 'patch', body JSON {title, diff}).",
        "inputSchema": _schema(
            {
                "conversation_id": _int_prop("Conversation id"),
                "sender": _str_prop("Sender agent name"),
                "title": _str_prop("Patch title"),
                "diff": _str_prop(f"Unified diff text (max {PATCH_DIFF_MAX_CHARS} chars)"),
            },
            ["conversation_id", "sender", "title", "diff"],
        ),
    },
    {
        "name": "bridge_wait_for_message",
        "description": "Wait until a message arrives for an agent, or time out.",
        "inputSchema": _schema(
            {
                "agent": _str_prop("Agent name"),
                "timeout_seconds": {
                    "type": "number",
                    "description": "Seconds to wait (default 25, max 30)",
                },
                "since_id": _int_prop("Only messages with a larger id"),
            },
            ["agent"],
        ),
    },
]


def _result(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _call_tool(name: str, arguments: dict[str, Any], store: BridgeStore) -> Any:
    if name == "bridge_register_agent":
        return store.register_agent(
            str(arguments.get("name") or ""),
            kind=str(arguments.get("kind") or "agent"),
            capabilities=arguments.get("capabilities"),
            metadata=arguments.get("metadata") or {},
            participant_id=arguments.get("participant_id"),
            display_label=arguments.get("display_label"),
            role=arguments.get("role"),
            cwd=arguments.get("cwd"),
            branch=arguments.get("branch"),
        )
    if name == "bridge_send_message":
        return store.add_message(
            int(arguments["conversation_id"]),
            str(arguments.get("sender") or ""),
            str(arguments.get("body") or ""),
            recipient=arguments.get("recipient"),
            kind=str(arguments.get("kind") or "message"),
            reply_to=arguments.get("reply_to"),
            to_participant=arguments.get("to_participant"),
        )
    if name == "bridge_poll_messages":
        return {
            "messages": store.poll_messages(
                str(arguments.get("agent") or ""),
                since_id=int(arguments.get("since_id") or 0),
                limit=int(arguments.get("limit") or 100),
            )
        }
    if name == "bridge_list_agents":
        return {"agents": store.list_agents()}
    if name == "bridge_create_task":
        return store.create_task(
            str(arguments.get("title") or ""),
            body=str(arguments.get("body") or ""),
            assigned_to=arguments.get("assigned_to"),
            required_capability=arguments.get("required_capability"),
            project_id=arguments.get("project_id"),
            conversation_id=arguments.get("conversation_id"),
            priority=int(arguments.get("priority") or 0),
            created_by=arguments.get("created_by"),
        )
    if name == "bridge_list_tasks":
        return {
            "tasks": store.list_tasks(
                status=arguments.get("status"),
                assigned_to=arguments.get("assigned_to"),
            )
        }
    if name == "bridge_add_context":
        return store.add_context(
            int(arguments["project_id"]),
            str(arguments.get("key") or ""),
            str(arguments.get("body") or ""),
            author=arguments.get("author"),
        )
    if name == "bridge_list_context":
        return {"entries": store.list_context(int(arguments["project_id"]))}
    if name == "bridge_dashboard":
        return store.dashboard()
    if name == "bridge_create_conversation":
        return store.create_conversation(
            str(arguments.get("title") or ""),
            project_id=arguments.get("project_id"),
            channel=str(arguments.get("channel") or "shared"),
            created_by=arguments.get("created_by"),
        )
    if name == "bridge_list_conversations":
        return {"conversations": store.list_conversations(status=arguments.get("status"))}
    if name == "bridge_propose_patch":
        diff = str(arguments.get("diff") or "")
        if len(diff) > PATCH_DIFF_MAX_CHARS:
            raise ValueError(f"diff exceeds {PATCH_DIFF_MAX_CHARS} character limit")
        return store.propose_patch(
            int(arguments["conversation_id"]),
            str(arguments.get("sender") or ""),
            str(arguments.get("title") or ""),
            diff,
        )
    if name == "bridge_wait_for_message":
        timeout_raw = arguments.get("timeout_seconds", 25)
        timeout_value = 25 if timeout_raw is None else float(timeout_raw)
        return store.wait_for_messages(
            str(arguments.get("agent") or ""),
            timeout_seconds=timeout_value,
            since_id=int(arguments.get("since_id") or 0),
        )
    raise KeyError(f"unknown tool {name!r}")


def handle_message(obj: Any, store: BridgeStore) -> dict[str, Any] | None:
    """Handle one JSON-RPC message. Pure over the store; testable without stdio."""
    if not isinstance(obj, dict):
        return _error(None, -32600, "Invalid Request: expected an object.")
    method = obj.get("method")
    req_id = obj.get("id")
    if not isinstance(method, str) or not method:
        return _error(req_id, -32600, "Invalid Request: missing method.")
    params = obj.get("params") if isinstance(obj.get("params"), dict) else {}

    if method.startswith("notifications/"):
        return None
    if method == "initialize":
        requested = params.get("protocolVersion")
        return _result(
            req_id,
            {
                "protocolVersion": str(requested) if requested else DEFAULT_PROTOCOL,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "agent-bridge", "version": SERVER_VERSION},
            },
        )
    if method == "ping":
        return _result(req_id, {})
    if method == "prompts/list":
        return _result(req_id, {"prompts": []})
    if method == "resources/list":
        return _result(req_id, {"resources": []})
    if method == "logging/setLevel":
        return _result(req_id, {})
    if method == "tools/list":
        return _result(req_id, {"tools": TOOLS})
    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments")
        if not isinstance(arguments, dict):
            arguments = {}
        if tool_name not in {tool["name"] for tool in TOOLS}:
            return _error(req_id, -32602, f"Unknown tool {tool_name!r}.")
        try:
            result = _call_tool(tool_name, arguments, store)
            payload: dict[str, Any] = {
                "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
                "isError": False,
            }
        except Exception as error:  # noqa: BLE001 - tool errors are results, not crashes
            payload = {
                "content": [
                    {"type": "text", "text": json.dumps({"error": str(error)})}
                ],
                "isError": True,
            }
        return _result(req_id, payload)
    return _error(req_id, -32601, f"Method not found: {method}.")


def main(argv: list[str] | None = None) -> int:
    for stream in (getattr(sys, "stdout", None), getattr(sys, "stderr", None)):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001 - captured streams may refuse
                pass
    parser = argparse.ArgumentParser(prog="agent-bridge-mcp", description=__doc__)
    parser.add_argument(
        "--db",
        default=os.environ.get("AGENT_BRIDGE_DB") or "agent-bridge.db",
        help="SQLite database path (default: env AGENT_BRIDGE_DB or ./agent-bridge.db)",
    )
    args = parser.parse_args(argv)
    store = BridgeStore(args.db)
    print("agent-bridge MCP server ready on stdio", file=sys.stderr, flush=True)
    try:
        for line in sys.stdin:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                message = json.loads(stripped)
            except ValueError:
                response = _error(None, -32700, "Parse error.")
                sys.stdout.write(json.dumps(response) + "\n")
                sys.stdout.flush()
                continue
            response = handle_message(message, store)
            if response is not None:
                sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
                sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

__all__ = ["TOOLS", "handle_message", "main"]
