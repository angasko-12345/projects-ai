"""Command line interface for agent-bridge."""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

from .client import BridgeClient, BridgeError
from .compat import AGENT_SPECS, CompatApplyError, CompatError
from .compat import apply_snippet, build_snippet, resolve_target
from .compat import doctor as compat_doctor
from .constants import DEFAULT_REMOTE_PORT, DEFAULT_SERVER_PORT
from .remote_server import make_remote_server
from .remote_store import RemoteStore
from .server import LOOPBACK_HOSTNAMES, make_server
from .store import BridgeStore
from .tunnel import TunnelManager


def _add_connection_args(parser: argparse.ArgumentParser, *, suppress: bool = False) -> None:
    default = argparse.SUPPRESS if suppress else None
    parser.add_argument("--url", default=default, help="Bridge base URL")
    parser.add_argument("--token", default=default, help="Bridge token (or AGENT_BRIDGE_TOKEN)")
    parser.add_argument("--token-file", default=default, help="Path to a bridge token file")


def _resolve_url(args: argparse.Namespace) -> str:
    return (
        getattr(args, "url", None)
        or os.environ.get("AGENT_BRIDGE_URL")
        or f"http://127.0.0.1:{DEFAULT_SERVER_PORT}"
    )


_port_warned: set[str] = set()


def _serve_port_default() -> int:
    try:
        return int(os.environ.get("AGENT_BRIDGE_PORT") or DEFAULT_SERVER_PORT)
    except ValueError:
        if "serve" not in _port_warned:
            _port_warned.add("serve")
            print(
                f"warning: AGENT_BRIDGE_PORT is not a number; using {DEFAULT_SERVER_PORT}",
                file=sys.stderr,
            )
        return DEFAULT_SERVER_PORT


def _remote_port_default() -> int:
    try:
        return int(os.environ.get("AGENT_BRIDGE_REMOTE_PORT") or DEFAULT_REMOTE_PORT)
    except ValueError:
        if "remote" not in _port_warned:
            _port_warned.add("remote")
            print(
                f"warning: AGENT_BRIDGE_REMOTE_PORT is not a number; using {DEFAULT_REMOTE_PORT}",
                file=sys.stderr,
            )
        return DEFAULT_REMOTE_PORT


def _serve_db_default() -> str:
    """Prefer the explicit env path, then the database beside the product."""
    env_db = os.environ.get("AGENT_BRIDGE_DB")
    if env_db:
        return str(Path(env_db).expanduser())
    shared = Path(__file__).resolve().parents[1] / "agent-bridge.db"
    if shared.is_file():
        return shared.as_posix()
    return "agent-bridge.db"


def _resolve_token_file(args: argparse.Namespace) -> str | None:
    explicit = getattr(args, "token_file", None)
    if explicit:
        return str(explicit)
    env_file = os.environ.get("AGENT_BRIDGE_TOKEN_FILE")
    if env_file:
        return env_file
    default = Path("agent-bridge.db.token")
    return str(default) if default.is_file() else None


def _client(args: argparse.Namespace) -> BridgeClient:
    return BridgeClient(
        base_url=_resolve_url(args),
        token=getattr(args, "token", None),
        token_file=_resolve_token_file(args),
    )


def _parse_capabilities(text: str | None) -> list[str] | None:
    if text is None:
        return None
    return [part.strip() for part in str(text).split(",") if part.strip()]


def _add_serve_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument(
        "--port",
        type=int,
        default=_serve_port_default(),
        help=f"Port to listen on (env AGENT_BRIDGE_PORT, default {DEFAULT_SERVER_PORT})",
    )
    parser.add_argument(
        "--db",
        default=_serve_db_default(),
        help=(
            "SQLite database path (env AGENT_BRIDGE_DB; defaults to the shared "
            "agent-bridge.db when it exists, else ./agent-bridge.db)"
        ),
    )
    parser.add_argument(
        "--remote-port",
        type=int,
        default=_remote_port_default(),
        help=f"Remote MCP port to listen on (env AGENT_BRIDGE_REMOTE_PORT, default {DEFAULT_REMOTE_PORT})",
    )
    parser.add_argument(
        "--no-tunnel",
        action="store_true",
        help="Do not start a cloudflared quick tunnel automatically",
    )
    parser.add_argument(
        "--cloudflared",
        default=None,
        help="Path to the cloudflared executable (env CLOUDFLARED, else auto)",
    )
    parser.add_argument("--no-browser", action="store_true", help="Do not open a browser")


def _subparser(subparsers: Any, name: str, **kwargs: Any) -> argparse.ArgumentParser:
    kwargs.setdefault("allow_abbrev", False)
    return subparsers.add_parser(name, **kwargs)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agent-bridge", description="Agent Bridge CLI", allow_abbrev=False)
    _add_connection_args(parser)
    sub = parser.add_subparsers(dest="command")

    serve = _subparser(sub, "serve", help="Run the loopback bridge server")
    _add_connection_args(serve, suppress=True)
    _add_serve_args(serve)

    launch = _subparser(sub,
        "launch",
        help="Start the bridge if offline, otherwise open the running GUI",
    )
    _add_connection_args(launch, suppress=True)
    _add_serve_args(launch)
    launch.add_argument(
        "--shortcut",
        action="store_true",
        help=(
            "Create a desktop shortcut (Windows), then continue with normal "
            "launch behavior, including starting the server if the bridge is "
            "offline. Use with --no-browser to start the server in the "
            "foreground without opening a browser"
        ),
    )
    launch.add_argument(
        "--tray",
        action="store_true",
        help=(
            "Show a Windows system tray icon while the bridge runs; "
            "quitting from the tray stops the tunnel and exits"
        ),
    )

    register = _subparser(sub, "register", help="Register an agent")
    _add_connection_args(register, suppress=True)
    register.add_argument("--name", required=True)
    register.add_argument("--kind", default="agent")
    register.add_argument("--capabilities", default=None, help="Comma-separated capabilities")

    heartbeat = _subparser(sub, "heartbeat", help="Send an agent heartbeat")
    _add_connection_args(heartbeat, suppress=True)
    heartbeat.add_argument("--name", required=True)

    agents = _subparser(sub, "agents", help="List agents")
    _add_connection_args(agents, suppress=True)

    send = _subparser(sub, "send", help="Send a conversation message")
    _add_connection_args(send, suppress=True)
    send.add_argument("--conversation", type=int, required=True)
    send.add_argument("--sender", required=True)
    send.add_argument("--body", required=True)
    send.add_argument("--to", dest="recipient", default=None)
    send.add_argument("--kind", default="message")

    poll = _subparser(sub, "poll", help="Poll messages for an agent")
    _add_connection_args(poll, suppress=True)
    poll.add_argument("--agent", required=True)
    poll.add_argument("--since-id", type=int, default=0)
    poll.add_argument(
        "--wait-seconds",
        type=float,
        default=None,
        dest="wait_seconds",
        help="Wait up to N seconds for a message (server cap 30) instead of polling once",
    )

    conversations = _subparser(sub, "conversations", help="List conversations")
    _add_connection_args(conversations, suppress=True)
    conversations.add_argument("--status", default=None)

    new_conversation = _subparser(sub, "new-conversation", help="Create a conversation")
    _add_connection_args(new_conversation, suppress=True)
    new_conversation.add_argument("--title", required=True)
    new_conversation.add_argument("--project-id", type=int, default=None)
    new_conversation.add_argument("--channel", default="shared")
    new_conversation.add_argument("--created-by", default=None)

    tasks = _subparser(sub, "tasks", help="List tasks")
    _add_connection_args(tasks, suppress=True)
    tasks.add_argument("--status", default=None)
    tasks.add_argument("--assigned-to", default=None)

    new_task = _subparser(sub, "new-task", help="Create a task")
    _add_connection_args(new_task, suppress=True)
    new_task.add_argument("--title", required=True)
    new_task.add_argument("--body", default="")
    new_task.add_argument("--assigned-to", default=None)
    new_task.add_argument("--required-capability", default=None)
    new_task.add_argument("--project-id", type=int, default=None)
    new_task.add_argument("--conversation-id", type=int, default=None)
    new_task.add_argument("--priority", type=int, default=0)
    new_task.add_argument("--created-by", default=None)

    task_status = _subparser(sub, "task-status", help="Set a task status")
    _add_connection_args(task_status, suppress=True)
    task_status.add_argument("task_id_positional", nargs="?", type=int)
    task_status.add_argument("--task-id", type=int, default=None)
    task_status.add_argument("--id", type=int, default=None, dest="task_id_alias")
    task_status.add_argument("--status", required=True)
    task_status.add_argument("--actor", default=None)

    context_add = _subparser(sub, "context-add", help="Add a project context entry")
    _add_connection_args(context_add, suppress=True)
    context_add.add_argument("--project-id", type=int, required=True)
    context_add.add_argument("--author", default=None)
    context_add.add_argument("--key", required=True)
    context_add.add_argument("--body", required=True)

    context_list = _subparser(sub, "context-list", help="List project context entries")
    _add_connection_args(context_list, suppress=True)
    context_list.add_argument("--project-id", type=int, required=True)

    approvals = _subparser(sub, "approvals", help="List approvals")
    _add_connection_args(approvals, suppress=True)
    approvals.add_argument("--status", default=None)

    decide = _subparser(sub, "decide", help="Decide a pending approval")
    _add_connection_args(decide, suppress=True)
    decide.add_argument("approval_id_positional", nargs="?", type=int)
    decide.add_argument("--approval-id", type=int, default=None)
    decide.add_argument("--id", type=int, default=None, dest="approval_id_alias")
    decide.add_argument("--decision", required=True)
    decide.add_argument("--decided-by", default=None)

    dashboard = _subparser(sub, "dashboard", help="Show the dashboard summary")
    _add_connection_args(dashboard, suppress=True)

    channel_send = _subparser(sub, "channel-send", help="Send via a provider channel")
    _add_connection_args(channel_send, suppress=True)
    channel_send.add_argument("--provider", required=True)
    channel_send.add_argument("--prompt", required=True)
    channel_send.add_argument("--sender", required=True)
    channel_send.add_argument("--conversation-id", type=int, default=None)
    channel_send.add_argument("--model", default=None)
    channel_send.add_argument("--approval-id", type=int, default=None)

    compat = _subparser(sub,
        "compat", help="Read-only installed-CLI compatibility checks"
    )
    compat_sub = compat.add_subparsers(dest="compat_command")
    compat_doctor_parser = _subparser(compat_sub,
        "doctor", help="Report installed agent CLIs and their config candidates"
    )
    compat_doctor_parser.add_argument(
        "--agent", default=None, help="Only report this agent (a spec name)"
    )
    compat_doctor_parser.add_argument(
        "--project", default=None, help="Project directory for project config candidates"
    )

    snippet_parser = _subparser(compat_sub,
        "snippet", help="Print the MCP config snippet for an agent (read-only)"
    )
    snippet_parser.add_argument("--agent", required=True, help="Agent spec name")
    snippet_parser.add_argument("--db", default=None, help="Bridge SQLite database path")

    propose_parser = _subparser(compat_sub,
        "propose", help="Create an approval for applying an MCP snippet"
    )
    propose_parser.add_argument("--agent", required=True, help="Agent spec name")
    propose_parser.add_argument("--db", default=None, help="Bridge SQLite database path")
    propose_parser.add_argument("--scope", choices=["user", "project"], default="user")
    propose_parser.add_argument("--project", default=None, help="Project directory")
    propose_parser.add_argument("--config-path", default=None, help="Explicit config path")

    apply_parser = _subparser(compat_sub,
        "apply", help="Apply an approved MCP snippet to its config file"
    )
    apply_parser.add_argument("--agent", required=True, help="Agent spec name")
    apply_parser.add_argument(
        "--approval-id", type=int, required=True, help="Approved approval id"
    )
    apply_parser.add_argument("--db", default=None, help="Bridge SQLite database path")
    apply_parser.add_argument("--scope", choices=["user", "project"], default="user")
    apply_parser.add_argument("--project", default=None, help="Project directory")
    apply_parser.add_argument("--config-path", default=None, help="Explicit config path")
    apply_parser.add_argument("--no-verify", action="store_true", help="Skip list verification")

    return parser


def _start_tunnel(manager: TunnelManager) -> None:
    result = manager.start()
    if result.get("state") == "running" and result.get("url"):
        print(
            f"remote MCP (tunnel): {result['url']} verified={bool(result.get('verified'))}",
            flush=True,
        )
    else:
        error = result.get("error") or "unknown error"
        print(f"remote MCP (tunnel) failed: {error}", flush=True)


def _start_tray_thread(
    tunnel_manager: Any,
    gui_url: str,
    holder: dict[str, Any] | None = None,
    bootstrap_code: str = "",
) -> threading.Thread | None:
    """Start the tray loop on a daemon thread, or warn and return None.

    When a holder dict is given, the tunnel manager is assigned into
    it before the tray thread starts, so the quit handler always
    resolves the manager through the holder even if startup is
    still in flight when Quit is picked.
    """
    from .desktop import tray_available, tray_main

    if not tray_available():
        print(
            "warning: --tray is only supported on Windows; continuing without tray",
            file=sys.stderr,
            flush=True,
        )
        return None

    if holder is not None:
        holder["manager"] = tunnel_manager

    def _on_quit() -> None:
        # The tray loop owns its own thread: SystemExit there would only end
        # that thread, and serve_forever has no prompt shutdown path from
        # here. The tunnel manager stop tree-kills its cloudflared children,
        # so after stopping it, ending this CLI-owned process with os._exit
        # is the clean exit path.
        manager = (
            holder.get("manager") if holder is not None else None
        ) or tunnel_manager
        try:
            manager.stop()
        except Exception:  # noqa: BLE001 - exiting anyway; stop is best effort
            pass
        os._exit(0)

    tray_kwargs: dict[str, Any] = {"on_quit": _on_quit, "gui_url": gui_url}
    if isinstance(bootstrap_code, str) and bootstrap_code:
        tray_kwargs["bootstrap_code"] = bootstrap_code
    thread = threading.Thread(
        target=tray_main,
        kwargs=tray_kwargs,
        daemon=True,
        name="agent-bridge-tray",
    )
    thread.start()
    return thread


def _run_server(
    args: argparse.Namespace,
    on_started: Any = None,
    tunnel_holder: dict[str, Any] | None = None,
) -> int:
    host = str(args.host or "127.0.0.1").strip().lower()
    if host not in LOOPBACK_HOSTNAMES:
        print(f"error: --host must be a loopback host, got {args.host!r}", file=sys.stderr)
        return 1
    db_path = str(args.db or "agent-bridge.db")
    token_file = getattr(args, "token_file", None)
    if not token_file and db_path != ":memory:":
        token_file = f"{db_path}.token"
    store = BridgeStore(db_path)
    remote_port = int(getattr(args, "remote_port", DEFAULT_REMOTE_PORT))
    tunnel_manager = TunnelManager(
        store,
        remote_port,
        cloudflared_cmd=getattr(args, "cloudflared", None),
    )
    if tunnel_holder is not None:
        # Publish the manager into the holder before any tray thread
        # or auto-tunnel start can race a tray Quit.
        tunnel_holder["manager"] = tunnel_manager
    remote_db_text = ":memory:" if db_path == ":memory:" else f"{db_path}.remote.db"
    remote_store = RemoteStore(remote_db_text)
    server, _token = make_server(
        host=host,
        port=int(args.port),
        token_file=token_file,
        store=store,
        token=getattr(args, "token", None),
        tunnel_manager=tunnel_manager,
        remote_store=remote_store,
    )
    remote_server = make_remote_server(
        port=remote_port,
        main_store=store,
        remote_store=remote_store,
        token_provider=lambda: server.token,
    )
    remote_thread = threading.Thread(
        target=remote_server.serve_forever, daemon=True, name="agent-bridge-remote"
    )
    remote_thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    bootstrap_code = getattr(server, "bootstrap_code", "")
    gui_url = (
        f"{url}?bootstrap={bootstrap_code}"
        if isinstance(bootstrap_code, str) and bootstrap_code
        else url
    )
    if tunnel_holder is not None and isinstance(bootstrap_code, str):
        tunnel_holder["bootstrap_code"] = bootstrap_code
        tunnel_holder["gui_url"] = gui_url
    print(url, flush=True)
    if gui_url != url:
        print(f"GUI bootstrap URL: {gui_url}", flush=True)
    print(
        f"remote MCP: http://127.0.0.1:{remote_server.server_address[1]}/mcp "
        "(disabled until enabled in remote settings)",
        flush=True,
    )
    if on_started is not None:
        try:
            on_started(tunnel_manager)
        except Exception as exc:  # noqa: BLE001 - a tray failure must not stop the server
            print(f"warning: startup callback failed: {exc}", file=sys.stderr, flush=True)
    auto_tunnel = not getattr(args, "no_tunnel", False)
    if os.environ.get("AGENT_BRIDGE_TUNNEL", "").strip() == "0":
        auto_tunnel = False
    if auto_tunnel:
        threading.Thread(
            target=_start_tunnel,
            args=(tunnel_manager,),
            daemon=True,
            name="agent-bridge-tunnel",
        ).start()
    if not getattr(args, "no_browser", False):
        try:
            webbrowser.open(gui_url)
        except Exception:  # noqa: BLE001 - opening a browser is best effort
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        tunnel_manager.stop()
        remote_server.shutdown()
        remote_server.server_close()
        remote_store.close()
        server.server_close()
        store.close()
    return 0


def _serve(args: argparse.Namespace) -> int:
    return _run_server(args)


def _launch(args: argparse.Namespace) -> int:
    try:
        port = int(getattr(args, "port", DEFAULT_SERVER_PORT))
    except (TypeError, ValueError):
        port = DEFAULT_SERVER_PORT
    url = f"http://127.0.0.1:{port}/"
    health_url = f"http://127.0.0.1:{port}/api/health"
    if getattr(args, "shortcut", False):
        from .desktop import create_desktop_shortcut

        try:
            shortcut_path = create_desktop_shortcut()
        except RuntimeError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"desktop shortcut: {shortcut_path.as_posix()}")
    tray_on_started = None
    tunnel_holder: dict[str, Any] = {}
    if getattr(args, "tray", False):

        def _tray_on_started(started_manager: Any, _url: str = url) -> None:
            # Assign into the holder before the tray thread starts so
            # its quit handler can always resolve the manager.
            tunnel_holder["manager"] = started_manager
            effective_url = str(tunnel_holder.get("gui_url") or _url)
            code_value = tunnel_holder.get("bootstrap_code")
            _start_tray_thread(
                started_manager,
                effective_url,
                holder=tunnel_holder,
                bootstrap_code=code_value if isinstance(code_value, str) else "",
            )

        tray_on_started = _tray_on_started

    def _delegate_to_run_server() -> int:
        # Preserve the plain _run_server(args) call when tray is off.
        if tray_on_started is None:
            return _run_server(args)
        return _run_server(
            args, on_started=tray_on_started, tunnel_holder=tunnel_holder
        )

    try:
        request = urllib.request.Request(health_url, method="GET")
        with urllib.request.urlopen(request, timeout=2) as response:
            status = int(getattr(response, "status", 0) or 0)
            raw = response.read() if hasattr(response, "read") else b""
            try:
                payload = json.loads(raw.decode("utf-8")) if raw else {}
            except (ValueError, UnicodeDecodeError):
                payload = {}
            if status == 200 and (
                not isinstance(payload, dict)
                or payload.get("ok") is not True
                or payload.get("service") != "agent-bridge"
            ):
                print(
                    f"error: {health_url} is occupied by another service "
                    f"(expected agent-bridge health); not starting a second bridge",
                    file=sys.stderr,
                )
                return 1
    except urllib.error.HTTPError as exc:
        print(
            f"error: {health_url} returned HTTP {exc.code}; not starting a second bridge",
            file=sys.stderr,
        )
        try:
            exc.close()
        except Exception:  # noqa: BLE001 - cleanup is best effort
            pass
        return 1
    except (OSError, urllib.error.URLError, TimeoutError):
        return _delegate_to_run_server()
    except Exception:  # noqa: BLE001 - any probe failure starts the server
        return _delegate_to_run_server()
    if status == 200:
        print(url)
        if not getattr(args, "no_browser", False):
            try:
                webbrowser.open(url)
            except Exception:  # noqa: BLE001 - opening a browser is best effort
                pass
        return 0
    print(
        f"error: {health_url} returned HTTP {status}; not starting a second bridge",
        file=sys.stderr,
    )
    return 1


def _run_client_command(args: argparse.Namespace) -> Any:
    client = _client(args)
    command = args.command
    if command == "register":
        return client.register_agent(
            args.name, kind=args.kind, capabilities=_parse_capabilities(args.capabilities)
        )
    if command == "heartbeat":
        return client.heartbeat(args.name)
    if command == "agents":
        return client.list_agents()
    if command == "send":
        return client.send_message(
            args.conversation, args.sender, args.body, recipient=args.recipient, kind=args.kind
        )
    if command == "poll":
        if getattr(args, "wait_seconds", None) is not None:
            return client.wait_for_messages(
                args.agent,
                since_id=args.since_id,
                timeout_seconds=args.wait_seconds,
            )
        return client.poll(args.agent, since_id=args.since_id)
    if command == "conversations":
        return client.list_conversations(status=args.status)
    if command == "new-conversation":
        return client.create_conversation(
            args.title,
            project_id=args.project_id,
            channel=args.channel,
            created_by=args.created_by,
        )
    if command == "tasks":
        return client.list_tasks(status=args.status, assigned_to=args.assigned_to)
    if command == "new-task":
        return client.create_task(
            args.title,
            body=args.body,
            assigned_to=args.assigned_to,
            required_capability=args.required_capability,
            project_id=args.project_id,
            conversation_id=args.conversation_id,
            priority=args.priority,
            created_by=args.created_by,
        )
    if command == "task-status":
        task_id = args.task_id or args.task_id_alias or args.task_id_positional
        if task_id is None:
            raise BridgeError(0, "task-status needs a task id")
        return client.set_task_status(int(task_id), args.status, actor=args.actor)
    if command == "context-add":
        return client.add_context(
            args.project_id, args.key, args.body, author=args.author
        )
    if command == "context-list":
        return client.list_context(args.project_id)
    if command == "approvals":
        return client.list_approvals(status=args.status)
    if command == "decide":
        approval_id = (
            args.approval_id or args.approval_id_alias or args.approval_id_positional
        )
        if approval_id is None:
            raise BridgeError(0, "decide needs an approval id")
        return client.decide_approval(
            int(approval_id), args.decision, decided_by=args.decided_by
        )
    if command == "dashboard":
        return client.dashboard()
    if command == "channel-send":
        return client.send_channel(
            args.provider,
            args.prompt,
            args.sender,
            conversation_id=args.conversation_id,
            model=args.model,
            approval_id=args.approval_id,
        )
    raise BridgeError(0, f"unknown command {command!r}")


def _compat_db_path(args: argparse.Namespace) -> Path:
    raw = (
        getattr(args, "db", None)
        or os.environ.get("AGENT_BRIDGE_DB")
        or "agent-bridge.db"
    )
    if str(raw) == ":memory:":
        return Path(str(raw))
    return Path(str(raw)).expanduser().resolve()


def _compat_product_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def _compat_unknown_agent(agent: str) -> int:
    known = [spec["name"] for spec in AGENT_SPECS]
    print(
        f"error: unknown agent {agent!r} (known: {', '.join(known)})",
        file=sys.stderr,
    )
    return 1


def _compat(args: argparse.Namespace) -> int:
    command = getattr(args, "compat_command", None)
    if command not in ("doctor", "snippet", "propose", "apply"):
        print(
            "error: compat requires a doctor, snippet, propose, or apply subcommand",
            file=sys.stderr,
        )
        return 2
    known = [spec["name"] for spec in AGENT_SPECS]

    if command == "doctor":
        wanted = getattr(args, "agent", None)
        if wanted is not None and wanted not in known:
            return _compat_unknown_agent(str(wanted))
        result = compat_doctor(project=getattr(args, "project", None))
        if wanted is not None:
            result = {
                "agents": [a for a in result["agents"] if a["name"] == wanted],
                "generated_at": result["generated_at"],
            }
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0

    agent = str(getattr(args, "agent", "") or "")
    if agent not in known:
        return _compat_unknown_agent(agent)
    db_path = _compat_db_path(args)

    if command == "snippet":
        try:
            snippet = build_snippet(
                agent, db_path, _compat_product_dir(), sys.executable
            )
        except CompatError as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        if snippet["format"] == "toml-block":
            print(snippet["text"], end="")
        else:
            print(json.dumps(snippet["entry"], indent=2, ensure_ascii=False))
        return 0

    store = BridgeStore(db_path)
    try:
        if command == "propose":
            try:
                target = resolve_target(
                    agent,
                    home=Path.home(),
                    appdata=None,
                    project=getattr(args, "project", None),
                    scope=getattr(args, "scope", "user") or "user",
                    config_path=getattr(args, "config_path", None),
                )
            except CompatError as error:
                print(f"error: {error}", file=sys.stderr)
                return 1
            approval = store.create_approval(
                action=f"compat_apply:{agent}",
                summary=(
                    f"Apply agent-bridge MCP config for {agent} "
                    f"to {target.as_posix()}"
                ),
                payload={
                    "agent": agent,
                    "target_path": target.as_posix(),
                    "scope": getattr(args, "scope", "user") or "user",
                },
                requested_by="compat-cli",
            )
            print(json.dumps(approval, ensure_ascii=False, indent=2, default=str))
            return 0

        # command == "apply"
        approval = store.get_approval(int(args.approval_id))
        if approval is None:
            print(f"error: unknown approval {args.approval_id}", file=sys.stderr)
            return 1
        if approval.get("status") != "approved" or approval.get("action") != (
            f"compat_apply:{agent}"
        ):
            print(
                "error: approval is not an approved compat_apply approval "
                f"for {agent}",
                file=sys.stderr,
            )
            return 1
        try:
            target = resolve_target(
                agent,
                home=Path.home(),
                appdata=None,
                project=getattr(args, "project", None),
                scope=getattr(args, "scope", "user") or "user",
                config_path=getattr(args, "config_path", None),
            )
        except CompatError as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        payload = approval.get("payload")
        expected = payload.get("target_path") if isinstance(payload, dict) else None
        if expected and Path(str(expected)) != target:
            print(
                "error: resolved target does not match the approved target "
                f"({expected})",
                file=sys.stderr,
            )
            return 1
        try:
            result = apply_snippet(
                agent,
                target,
                db_path=db_path,
                product_dir=_compat_product_dir(),
                python_exe=sys.executable,
                verify=not getattr(args, "no_verify", False),
            )
        except CompatApplyError as error:
            payload_out = {
                "error": str(error),
                "target": error.target,
                "backup_path": error.backup_path,
                "verified": False,
            }
            print(json.dumps(payload_out, ensure_ascii=False, indent=2), file=sys.stderr)
            return 1
        except CompatError as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        except RecursionError:
            print("error: config is too deeply nested", file=sys.stderr)
            return 1
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0
    finally:
        store.close()


def _reconfigure_stdio() -> None:
    for stream in (getattr(sys, "stdout", None), getattr(sys, "stderr", None)):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001 - captured streams may refuse
                pass


def main(argv: list[str] | None = None) -> int:
    _reconfigure_stdio()
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help(sys.stderr)
        return 2
    try:
        if args.command == "serve":
            return _serve(args)
        if args.command == "launch":
            return _launch(args)
        if args.command == "compat":
            return _compat(args)
        result = _run_client_command(args)
    except BridgeError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

__all__ = ["main"]
