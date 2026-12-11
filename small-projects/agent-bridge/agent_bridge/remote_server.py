"""Remote MCP server on its own loopback port (default 6768, never 6767).

Streamable-HTTP subset: POST /mcp only (GET /mcp returns 405), minimal
OAuth 2.1 (dynamic registration, authorization code with PKCE, bearer
tokens). Every route is gated first by the enabled setting and then by
the Host rule: loopback on the listening port, the configured tunnel
host, or any *.trycloudflare.com host. When remote mode is disabled the
whole server answers 503 {"error": "remote_disabled"}.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

from .constants import (
    DEFAULT_REMOTE_PORT,
    MAX_BODY_BYTES,
    PATCH_DIFF_MAX_CHARS,
)
from .constants import REMOTE_TOKEN_TTL_SECONDS as TOKEN_TTL_SECONDS
from .mcp_server import DEFAULT_PROTOCOL, SERVER_VERSION, _int_prop, _schema, _str_prop
from .remote_store import RemoteStore, hash_secret
from .server import LOOPBACK_HOSTNAMES, _split_host
from .store import BridgeStore

logger = logging.getLogger(__name__)

CODE_TTL_SECONDS = 600

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
    "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)
SECURITY_HEADERS: tuple[tuple[str, str], ...] = (
    ("Content-Security-Policy", CSP),
    ("X-Frame-Options", "DENY"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
)

# External script for the gate and approval pages. The tunnel edge CSP
# (script-src 'self'; form-action 'none') blocks inline scripts and form
# submissions, so both pages load this same-origin file instead.
GATE_JS = """var gateForm = document.getElementById("gateForm");
if (gateForm) {
  gateForm.addEventListener("submit", function (e) {
    e.preventDefault();
    var btn = document.getElementById("gateButton");
    if (btn) { btn.disabled = true; btn.textContent = "Checking..."; }
    fetch("/authorize", {
      method: "POST",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded",
        "X-Bridge-Fetch": "1"
      },
      body: new URLSearchParams(new FormData(e.target))
    })
      .then(function (r) { return r.text(); })
      .then(function (t) { document.open(); document.write(t); document.close(); })
      .catch(function () {
        if (btn) { btn.disabled = false; btn.textContent = "Continue"; }
        var err = document.getElementById("gateError");
        if (err) {
          err.hidden = false;
          err.textContent =
            "Could not reach Agent Bridge. Check your connection, then select Continue again.";
        }
      });
  });
}
var approveForm = document.getElementById("approveForm");
if (approveForm) {
  approveForm.addEventListener("submit", function (e) {
    e.preventDefault();
    var decision = "approve";
    if (e.submitter && e.submitter.value) { decision = e.submitter.value; }
    var buttons = approveForm.querySelectorAll("button");
    buttons.forEach(function (b) { b.disabled = true; });
    var body = new URLSearchParams(new FormData(approveForm));
    if (!body.get("decision")) { body.set("decision", decision); }
    fetch("/authorize", {
      method: "POST",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded",
        "X-Bridge-Fetch": "1"
      },
      body: body
    })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (d && d.redirect) { window.location.href = d.redirect; }
        else { throw new Error("no redirect"); }
      })
      .catch(function () {
        buttons.forEach(function (b) { b.disabled = false; });
        var err = document.getElementById("approveError");
        if (err) {
          err.hidden = false;
          err.textContent =
            "Could not finish. Check your connection, then select Approve again.";
        }
      });
  });
}
"""

REMOTE_TOOLS: list[dict[str, Any]] = [
    {
        "name": "bridge_list_conversations",
        "description": "List conversations visible to remote MCP.",
        "inputSchema": _schema({"status": _str_prop("Conversation status")}),
    },
    {
        "name": "bridge_read_messages",
        "description": "Read messages from a conversation.",
        "inputSchema": _schema(
            {
                "conversation_id": _int_prop("Conversation id"),
                "since_id": _int_prop("Only messages with a larger id"),
                "limit": _int_prop("Maximum messages to return"),
            },
            ["conversation_id"],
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
        "name": "bridge_propose_message",
        "description": "Propose a message; gated for approval unless auto-approve is on.",
        "inputSchema": _schema(
            {
                "conversation_id": _int_prop("Conversation id"),
                "body": _str_prop("Proposed message body"),
                "sender_label": _str_prop("Optional sender label suffix"),
            },
            ["conversation_id", "body"],
        ),
    },
    {
        "name": "bridge_propose_patch",
        "description": "Propose a patch; gated for approval unless auto-approve is on.",
        "inputSchema": _schema(
            {
                "conversation_id": _int_prop("Conversation id"),
                "title": _str_prop("Patch title"),
                "diff": _str_prop(f"Unified diff text (max {PATCH_DIFF_MAX_CHARS} chars)"),
                "sender_label": _str_prop("Optional sender label suffix"),
            },
            ["conversation_id", "title", "diff"],
        ),
    },
]


def _rpc_result(req_id: Any, result: Any) -> dict[str, Any]:
    if isinstance(req_id, (list, dict)):
        req_id = None
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    if isinstance(req_id, (list, dict)):
        req_id = None
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _scope_allows_write(scope: Any) -> bool:
    """Null/empty scope is legacy full access; otherwise write is required."""
    text = str(scope or "").strip().lower()
    if not text:
        return True
    if "readonly" in text:
        return False
    return "write" in text


def handle_remote_message(
    obj: Any,
    main_store: BridgeStore,
    token_scope: Any = None,
    scope: Any = None,
) -> dict[str, Any] | None:
    """Restricted JSON-RPC surface for remote MCP. Does not widen the stdio shim."""
    if token_scope is None and scope is not None:
        token_scope = scope
    if not isinstance(obj, dict):
        return _rpc_error(None, -32600, "Invalid Request: expected an object.")
    method = obj.get("method")
    req_id = obj.get("id")
    if not isinstance(method, str) or not method:
        return _rpc_error(req_id, -32600, "Invalid Request: missing method.")
    params = obj.get("params") if isinstance(obj.get("params"), dict) else {}

    if method.startswith("notifications/"):
        return None
    if method == "initialize":
        requested = params.get("protocolVersion")
        return _rpc_result(
            req_id,
            {
                "protocolVersion": str(requested) if requested else DEFAULT_PROTOCOL,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "agent-bridge", "version": SERVER_VERSION},
            },
        )
    if method == "ping":
        return _rpc_result(req_id, {})
    if method == "prompts/list":
        return _rpc_result(req_id, {"prompts": []})
    if method == "resources/list":
        return _rpc_result(req_id, {"resources": []})
    if method == "logging/setLevel":
        return _rpc_result(req_id, {})
    if method == "tools/list":
        return _rpc_result(req_id, {"tools": REMOTE_TOOLS})
    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments")
        if not isinstance(arguments, dict):
            arguments = {}
        if tool_name not in {tool["name"] for tool in REMOTE_TOOLS}:
            return _rpc_error(req_id, -32602, f"Unknown tool {tool_name!r}.")
        if tool_name in ("bridge_propose_message", "bridge_propose_patch") and (
            not _scope_allows_write(token_scope)
        ):
            return _rpc_result(
                req_id,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps({"error": "scope readonly"}),
                        }
                    ],
                    "isError": True,
                },
            )
        try:
            result = _call_remote_tool(tool_name, arguments, main_store)
            payload: dict[str, Any] = {
                "content": [
                    {"type": "text", "text": json.dumps(result, ensure_ascii=False)}
                ],
                "isError": False,
            }
        except Exception as error:  # noqa: BLE001 - tool errors are results
            payload = {
                "content": [
                    {"type": "text", "text": json.dumps({"error": str(error)})}
                ],
                "isError": True,
            }
        return _rpc_result(req_id, payload)
    return _rpc_error(req_id, -32601, f"Method not found: {method}.")


def _call_remote_tool(
    name: str,
    arguments: dict[str, Any],
    store: BridgeStore,
    token_scope: Any = None,
    scope: Any = None,
) -> Any:
    if token_scope is None and scope is not None:
        token_scope = scope
    if name in ("bridge_propose_message", "bridge_propose_patch") and (
        not _scope_allows_write(token_scope)
    ):
        raise PermissionError("scope readonly")
    if name == "bridge_list_conversations":
        return {"conversations": store.list_conversations(status=arguments.get("status"))}
    if name == "bridge_read_messages":
        return {
            "messages": store.list_messages(
                int(arguments["conversation_id"]),
                since_id=int(arguments.get("since_id") or 0),
                limit=int(arguments.get("limit") or 100),
            )
        }
    if name == "bridge_poll_messages":
        return {
            "messages": store.poll_messages(
                str(arguments.get("agent") or ""),
                since_id=int(arguments.get("since_id") or 0),
                limit=int(arguments.get("limit") or 100),
            )
        }
    if name == "bridge_propose_message":
        conversation_id = int(arguments["conversation_id"])
        conversation = store.get_conversation(conversation_id)
        message = store.propose_remote_message(
            conversation_id,
            str(arguments.get("body") or ""),
            sender_label=arguments.get("sender_label"),
        )
        if (
            conversation is not None
            and conversation.get("auto_relay")
            and message.get("approval_state") == "approved"
        ):
            from . import auto_talk

            provider = auto_talk.resolve_provider(conversation.get("channel"))
            if provider:
                auto_talk.schedule_autoreply(store, message, conversation, provider)
        return {"message_id": message["id"], "status": message["approval_state"]}
    if name == "bridge_propose_patch":
        diff = str(arguments.get("diff") or "")
        if len(diff) > PATCH_DIFF_MAX_CHARS:
            raise ValueError(f"diff exceeds {PATCH_DIFF_MAX_CHARS} character limit")
        label = str(arguments.get("sender_label") or "").strip()
        sender = f"remote-mcp:{label}" if label else "remote-mcp"
        conversation_id = int(arguments["conversation_id"])
        conversation = store.get_conversation(conversation_id)
        message = store.propose_patch(
            conversation_id,
            sender,
            str(arguments.get("title") or ""),
            diff,
        )
        if (
            conversation is not None
            and conversation.get("auto_relay")
            and message.get("approval_state") == "approved"
        ):
            from . import auto_talk

            provider = auto_talk.resolve_provider(conversation.get("channel"))
            if provider:
                auto_talk.schedule_autoreply(store, message, conversation, provider)
        return {"message_id": message["id"], "status": message["approval_state"]}
    raise KeyError(f"unknown tool {name!r}")


def _hostname_of(raw_host: str) -> str:
    text = str(raw_host or "").strip()
    if text.startswith("["):
        end = text.find("]")
        return text[1:end].lower() if end > 0 else ""
    return text.split("/", 1)[0].partition(":")[0].lower().rstrip(".")


def _valid_redirect_uri(uri: Any) -> bool:
    if not isinstance(uri, str) or not uri.strip() or any(c.isspace() for c in uri):
        return False
    if "\\" in uri:
        return False
    try:
        parts = urlsplit(uri)
        _port = parts.port  # accessing raises ValueError on a bad port
    except ValueError:
        return False
    if parts.username or parts.password or "@" in (parts.netloc or ""):
        return False
    if parts.fragment or not parts.hostname:
        return False
    if parts.scheme == "https":
        return True
    return parts.scheme == "http" and parts.hostname.lower() in LOOPBACK_HOSTNAMES


class RemoteHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        *,
        main_store: BridgeStore,
        remote_store: RemoteStore,
        token_provider: Callable[[], str],
    ) -> None:
        super().__init__(address, handler)
        self.main_store = main_store
        self.remote_store = remote_store
        self.token_provider = token_provider
        self._register_hits: list[float] = []
        self._authorize_failures: list[float] = []
        self._rate_lock = threading.Lock()


class RemoteHandler(BaseHTTPRequestHandler):
    server_version = "AgentBridgeRemote/1.0"
    server: RemoteHTTPServer

    def do_GET(self) -> None:  # noqa: N802
        self._route("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._route("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._route("PUT")

    def do_PATCH(self) -> None:  # noqa: N802
        self._route("PATCH")

    def do_DELETE(self) -> None:  # noqa: N802
        self._route("DELETE")

    def do_HEAD(self) -> None:  # noqa: N802
        self._route("HEAD")

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        try:
            message = format % args
        except Exception:  # noqa: BLE001 - logging must never break a request
            message = format
        message = re.sub(r"(\S+)\?[^\s\"']*", r"\1", message)
        logger.debug("remote %s - %s", self.address_string(), message)

    # -- rate limits ----------------------------------------------------------

    def _rate_list(self, name: str) -> list[float]:
        values = getattr(self.server, name, None)
        if values is None:
            values = []
            try:
                setattr(self.server, name, values)
            except Exception:  # noqa: BLE001 - a frozen fake server still degrades
                pass
        return values

    def _rate_lock(self) -> threading.Lock:
        lock = getattr(self.server, "_rate_lock", None)
        if lock is None:
            lock = threading.Lock()
            try:
                self.server._rate_lock = lock  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001 - degrade to local counting
                pass
        return lock

    def _prune_hits(self, values: list[float], now: float) -> None:
        values[:] = [stamp for stamp in values if now - stamp < 60]

    def _register_over_limit(self) -> bool:
        now = time.monotonic()
        with self._rate_lock():
            hits = self._rate_list("_register_hits")
            self._prune_hits(hits, now)
            if len(hits) >= 20:
                return True
            hits.append(now)
            return False

    def _authorize_blocked(self) -> bool:
        now = time.monotonic()
        with self._rate_lock():
            failures = self._rate_list("_authorize_failures")
            self._prune_hits(failures, now)
            return len(failures) >= 10

    def _record_authorize_failure(self) -> None:
        now = time.monotonic()
        with self._rate_lock():
            failures = self._rate_list("_authorize_failures")
            self._prune_hits(failures, now)
            failures.append(now)

    # -- settings and host rules --------------------------------------------

    def _tunnel_host(self) -> str | None:
        env_host = os.environ.get("AGENT_BRIDGE_TUNNEL_HOST", "").strip()
        if env_host:
            return env_host
        tunnel = self.server.main_store.get_remote_settings().get("tunnel_host")
        return str(tunnel).strip() if tunnel else None

    def _base_url(self) -> str:
        tunnel = self._tunnel_host()
        if tunnel:
            return f"https://{tunnel}"
        return f"https://{(self.headers.get('Host') or '').strip()}"

    def _host_allowed(self) -> bool:
        raw = self.headers.get("Host") or ""
        hostname = _hostname_of(raw)
        if hostname in LOOPBACK_HOSTNAMES:
            parsed = _split_host(raw)
            return bool(parsed and parsed[1] == self.server.server_address[1])
        tunnel = self._tunnel_host()
        if tunnel and hostname == _hostname_of(tunnel):
            return True
        return hostname.endswith(".trycloudflare.com")

    def _token_ok(self, supplied: str) -> bool:
        try:
            current = str(self.server.token_provider() or "")
        except Exception:  # noqa: BLE001 - a broken provider gates closed
            return False
        supplied_text = str(supplied or "").strip()
        return bool(supplied_text) and bool(current) and hmac.compare_digest(
            supplied_text, current
        )

    # -- dispatch -------------------------------------------------------------

    def _route(self, method: str) -> None:
        parsed = urlsplit(self.path)
        path = unquote(parsed.path) or "/"
        query = {key: values[0] for key, values in parse_qs(parsed.query).items()}

        if not self._host_allowed():
            self._json(403, {"error": "forbidden_host"})
            return
        if not self.server.main_store.get_remote_settings()["enabled"]:
            self._json(503, {"error": "remote_disabled"})
            return

        if method == "HEAD":
            if path in (
                "/.well-known/oauth-protected-resource",
                "/.well-known/oauth-authorization-server",
            ):
                method = "GET"
            else:
                self._json(405, {"error": "method_not_allowed"})
                return

        try:
            if path == "/.well-known/oauth-protected-resource" and method == "GET":
                base = self._base_url()
                self._json(
                    200,
                    {
                        "resource": base,
                        "authorization_servers": [base],
                        "scopes_supported": [],
                        "bearer_methods_supported": ["header"],
                    },
                )
            elif path == "/.well-known/oauth-authorization-server" and method == "GET":
                base = self._base_url()
                self._json(
                    200,
                    {
                        "issuer": base,
                        "authorization_endpoint": f"{base}/authorize",
                        "token_endpoint": f"{base}/token",
                        "registration_endpoint": f"{base}/register",
                        "response_types_supported": ["code"],
                        "grant_types_supported": ["authorization_code"],
                        "code_challenge_methods_supported": ["S256"],
                        "token_endpoint_auth_methods_supported": [
                            "client_secret_post",
                            "none",
                        ],
                    },
                )
            elif path == "/register" and method == "POST":
                self._register()
            elif path == "/authorize" and method == "GET":
                self._authorize_get(query)
            elif path == "/authorize" and method == "POST":
                self._authorize_post()
            elif path == "/token" and method == "POST":
                self._token()
            elif path == "/mcp" and method == "GET":
                self._json(405, {"error": "method_not_allowed"})
            elif path == "/mcp" and method == "POST":
                self._mcp()
            elif path == "/gate.js" and method == "GET":
                self._send(
                    200,
                    GATE_JS.encode("utf-8"),
                    "application/javascript; charset=utf-8",
                )
            elif path in (
                "/.well-known/oauth-protected-resource",
                "/.well-known/oauth-authorization-server",
                "/register",
                "/authorize",
                "/token",
                "/mcp",
                "/gate.js",
            ):
                self._json(405, {"error": "method_not_allowed"})
            else:
                self._json(404, {"error": "not_found"})
        except Exception:  # noqa: BLE001 - report, never kill the server
            logger.exception("remote route failed: %s %s", method, path)
            self._json(500, {"error": "server_error"})

    # -- bodies ---------------------------------------------------------------

    def _read_body(self) -> bytes:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length < 0 or length > MAX_BODY_BYTES:
            raise ValueError("body too large")
        return self.rfile.read(length) if length else b""

    def _read_json(self) -> dict[str, Any]:
        raw = self._read_body()
        parsed = json.loads(raw.decode("utf-8") or "{}")
        if not isinstance(parsed, dict):
            raise ValueError("body must be a JSON object")
        return parsed

    def _read_form(self) -> dict[str, str]:
        raw = self._read_body()
        parsed = parse_qs(raw.decode("utf-8", errors="replace"), keep_blank_values=True)
        return {key: values[0] for key, values in parsed.items() if values}

    # -- registration -----------------------------------------------------------

    def _register(self) -> None:
        if self._register_over_limit():
            self._json(429, {"error": "rate_limited"})
            return
        try:
            body = self._read_json()
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"error": "invalid_request"})
            return
        redirect_uris = body.get("redirect_uris")
        if (
            not isinstance(redirect_uris, list)
            or not redirect_uris
            or not all(_valid_redirect_uri(uri) for uri in redirect_uris)
        ):
            self._json(400, {"error": "invalid_redirect_uri"})
            return
        auth_method = str(body.get("token_endpoint_auth_method") or "client_secret_post")
        if auth_method not in ("client_secret_post", "none"):
            self._json(400, {"error": "invalid_client_metadata"})
            return
        secret: str | None = None
        secret_hash: str | None = None
        if auth_method != "none":
            secret = secrets.token_urlsafe(32)
            secret_hash = hash_secret(secret)
        client_id = self.server.remote_store.create_client(
            str(body.get("client_name") or ""),
            [str(uri) for uri in redirect_uris],
            secret_hash,
        )
        client = self.server.remote_store.get_client(client_id) or {}
        response: dict[str, Any] = {
            "client_id": client_id,
            "redirect_uris": [str(uri) for uri in redirect_uris],
            "client_name": client.get("client_name") or "",
            "grant_types": ["authorization_code"],
            "response_types": ["code"],
            "token_endpoint_auth_method": auth_method,
            "created_at": client.get("created_at"),
        }
        if secret is not None:
            response["client_secret"] = secret
        self._json(201, response)

    # -- authorize --------------------------------------------------------------

    _AUTH_PARAM_KEYS = (
        "client_id",
        "redirect_uri",
        "response_type",
        "state",
        "code_challenge",
        "code_challenge_method",
        "scope",
    )

    def _hidden_fields(self, params: dict[str, str]) -> str:
        chunks = []
        for key in self._AUTH_PARAM_KEYS:
            if key in params:
                value = html.escape(params[key], quote=True)
                chunks.append(f'<input type="hidden" name="{key}" value="{value}">')
        return "\n".join(chunks)

    def _gate_page(self, params: dict[str, str], token_wrong: bool = False) -> None:
        hidden = self._hidden_fields(params)
        wrong_note = (
            '<p role="alert">That token did not match. Paste the full token with no '
            "extra spaces, then select Continue again.</p>"
            if token_wrong
            else ""
        )
        page = (
            "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<title>Agent Bridge authorization</title></head><body>"
            "<h1>Local bridge token required</h1>"
            "<p>Enter the current local bridge token to continue.</p>"
            f"{wrong_note}"
            '<form method="POST" action="/authorize" id="gateForm">'
            f"{hidden}"
            '<label>Bridge token <input type="password" name="bridge_token" '
            'autocomplete="off" required id="gateToken"></label>'
            "<p>Tip: in Agent Bridge, open Connections and select Copy token, "
            "then paste here. The token is 43 characters.</p>"
            '<button type="submit" id="gateButton">Continue</button>'
            "</form>"
            '<p id="gateError" role="alert" hidden></p>'
            '<script src="/gate.js"></script>'
            "</body></html>"
        )
        self._html(401, page)

    def _redirect_location(self, redirect_uri: str, params: dict[str, Any]) -> str:
        separator = "&" if "?" in redirect_uri else "?"
        return f"{redirect_uri}{separator}{urlencode(params)}"

    def _redirect_with(self, redirect_uri: str, params: dict[str, Any]) -> None:
        location = self._redirect_location(redirect_uri, params)
        self._send(302, b"", "text/plain; charset=utf-8", [("Location", location)])

    def _approval_page(self, params: dict[str, str]) -> None:
        client = self.server.remote_store.get_client(params.get("client_id", ""))
        redirect_uri = params.get("redirect_uri", "")
        if client is None or redirect_uri not in (client.get("redirect_uris") or []):
            self._json(
                400,
                {"error": "invalid_request", "error_description": "unknown client or redirect_uri"},
            )
            return
        state = params.get("state")
        if params.get("response_type") != "code":
            error_params: dict[str, Any] = {"error": "unsupported_response_type"}
            if state:
                error_params["state"] = state
            self._redirect_with(redirect_uri, error_params)
            return
        if params.get("code_challenge_method") != "S256" or not params.get(
            "code_challenge"
        ):
            error_params = {"error": "invalid_request"}
            if state:
                error_params["state"] = state
            self._redirect_with(redirect_uri, error_params)
            return
        client_name = html.escape(str(client.get("client_name") or ""))
        client_id = html.escape(str(client.get("client_id") or ""))
        redirect_host = html.escape(urlsplit(redirect_uri).hostname or "")
        scope = html.escape(params.get("scope", ""))
        hidden = self._hidden_fields(params)
        token_value = html.escape(params.get("bridge_token", ""), quote=True)
        page = (
            "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<title>Agent Bridge authorization</title></head><body>"
            "<h1>Approve agent-bridge access</h1>"
            f"<p>Client: {client_name} ({client_id})</p>"
            f"<p>Redirect host: {redirect_host}</p>"
            f"<p>Scope: {scope or '(none)'}</p>"
            '<form method="POST" action="/authorize" id="approveForm">'
            f"{hidden}"
            f'<input type="hidden" name="bridge_token" value="{token_value}">'
            '<button type="submit" name="decision" value="approve">Approve</button>'
            '<button type="submit" name="decision" value="deny">Deny</button>'
            "</form>"
            '<p id="approveError" role="alert" hidden></p>'
            '<script src="/gate.js"></script>'
            "</body></html>"
        )
        self._html(200, page)

    def _authorize_get(self, params: dict[str, str]) -> None:
        if self._authorize_blocked():
            self._json(429, {"error": "rate_limited"})
            return
        if not self._token_ok(params.get("bridge_token", "")):
            if "bridge_token" in params:
                self._record_authorize_failure()
            self._gate_page(params, token_wrong="bridge_token" in params)
            return
        self._approval_page(params)

    def _authorize_post(self) -> None:
        try:
            form = self._read_form()
        except ValueError:
            self._json(400, {"error": "invalid_request"})
            return
        fetch_mode = self.headers.get("X-Bridge-Fetch") == "1"
        if self._authorize_blocked():
            self._json(429, {"error": "rate_limited"})
            return
        if not self._token_ok(form.get("bridge_token", "")):
            self._record_authorize_failure()
            self._gate_page(form, token_wrong=True)
            return
        if "decision" not in form:
            self._approval_page(form)
            return
        client = self.server.remote_store.get_client(form.get("client_id", ""))
        redirect_uri = form.get("redirect_uri", "")
        if client is None or redirect_uri not in (client.get("redirect_uris") or []):
            self._json(
                400,
                {"error": "invalid_request", "error_description": "unknown client or redirect_uri"},
            )
            return
        state = form.get("state")
        if (
            form.get("response_type") != "code"
            or form.get("code_challenge_method") != "S256"
            or not form.get("code_challenge")
        ):
            error_params: dict[str, Any] = {"error": "invalid_request"}
            if state:
                error_params["state"] = state
            if fetch_mode:
                self._json(
                    200,
                    {"redirect": self._redirect_location(redirect_uri, error_params)},
                )
            else:
                self._redirect_with(redirect_uri, error_params)
            return
        if form.get("decision") != "approve":
            params: dict[str, Any] = {"error": "access_denied"}
            if state:
                params["state"] = state
            if fetch_mode:
                self._json(200, {"redirect": self._redirect_location(redirect_uri, params)})
            else:
                self._redirect_with(redirect_uri, params)
            return
        code = self.server.remote_store.create_code(
            str(form.get("client_id") or ""),
            redirect_uri,
            form.get("code_challenge", ""),
            scope=form.get("scope", ""),
            ttl_seconds=CODE_TTL_SECONDS,
        )
        params = {"code": code}
        if state:
            params["state"] = state
        if fetch_mode:
            self._json(200, {"redirect": self._redirect_location(redirect_uri, params)})
        else:
            self._redirect_with(redirect_uri, params)

    # -- token endpoint ---------------------------------------------------------

    def _token(self) -> None:
        try:
            form = self._read_form()
        except ValueError:
            self._json(400, {"error": "invalid_request"})
            return
        if form.get("grant_type") != "authorization_code":
            self._json(400, {"error": "unsupported_grant_type"})
            return
        invalid = {"error": "invalid_grant"}
        row = self.server.remote_store.consume_code(form.get("code", ""))
        if row is None:
            self._json(400, invalid)
            return
        client_id = form.get("client_id", "")
        if not client_id or str(row.get("client_id") or "") != client_id:
            self._json(400, invalid)
            return
        if str(row.get("redirect_uri") or "") != form.get("redirect_uri", ""):
            self._json(400, invalid)
            return
        client = self.server.remote_store.get_client(client_id)
        if client is None:
            self._json(400, invalid)
            return
        secret_hash = client.get("client_secret_hash")
        if secret_hash:
            presented = form.get("client_secret", "")
            if not presented or not hmac.compare_digest(
                hash_secret(presented), str(secret_hash)
            ):
                self._json(400, invalid)
                return
        verifier = form.get("code_verifier", "")
        expected = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("utf-8")).digest())
            .decode("ascii")
            .rstrip("=")
        )
        if not verifier or not hmac.compare_digest(
            expected, str(row.get("code_challenge") or "")
        ):
            self._json(400, invalid)
            return
        access_token = self.server.remote_store.create_token(
            client_id,
            ttl_seconds=TOKEN_TTL_SECONDS,
            scope=str(row.get("scope") or "") or None,
        )
        self._json(
            200,
            {
                "access_token": access_token,
                "token_type": "Bearer",
                "expires_in": TOKEN_TTL_SECONDS,
            },
        )

    # -- MCP --------------------------------------------------------------------

    def _mcp(self) -> None:
        auth = self.headers.get("Authorization") or ""
        parts = auth.split(None, 1)
        presented = parts[1].strip() if len(parts) == 2 and parts[0].lower() == "bearer" else ""
        token_scope: Any = None
        client_id = None
        if presented:
            validate_full = getattr(
                self.server.remote_store, "validate_token_full", None
            )
            if callable(validate_full):
                validated = validate_full(presented)
                if validated is not None:
                    client_id, token_scope = validated
            else:
                client_id = self.server.remote_store.validate_token(presented)
        if client_id is None:
            base = self._base_url()
            header = f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource"'
            self._json(
                401,
                {"error": "invalid_token"},
                extra_headers=[("WWW-Authenticate", header)],
            )
            return
        try:
            raw = self._read_body()
            obj = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            self._json(400, _rpc_error(None, -32700, "Parse error."))
            return
        response = handle_remote_message(
            obj, self.server.main_store, token_scope=token_scope
        )
        if response is None:
            self._send(202, b"", "application/json; charset=utf-8")
            return
        self._json(200, response)

    # -- responses ---------------------------------------------------------------

    def _json(
        self,
        status: int,
        payload: object,
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", extra_headers)

    def _html(self, status: int, page: str) -> None:
        self._send(status, page.encode("utf-8"), "text/html; charset=utf-8")

    def _send(
        self,
        status: int,
        body: bytes,
        content_type: str,
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        self.send_response(int(status))
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in SECURITY_HEADERS:
            self.send_header(name, value)
        for name, value in extra_headers or []:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)


def make_remote_server(
    port: int = DEFAULT_REMOTE_PORT,
    main_store: BridgeStore | None = None,
    remote_store: RemoteStore | None = None,
    token_provider: Callable[[], str] | None = None,
    host: str = "127.0.0.1",
    db_path: str | Path | None = None,
) -> RemoteHTTPServer:
    """Create the loopback remote MCP server. Never binds beyond loopback."""
    if str(host).strip().lower().rstrip(".") not in LOOPBACK_HOSTNAMES:
        raise ValueError(f"remote server host must be loopback, got {host!r}")
    owned_main = main_store or BridgeStore(db_path or "agent-bridge.db")
    owned_remote = remote_store or RemoteStore(
        f"{db_path}.remote.db" if db_path else "agent-bridge-remote.db"
    )
    return RemoteHTTPServer(
        (str(host), int(port)),
        RemoteHandler,
        main_store=owned_main,
        remote_store=owned_remote,
        token_provider=token_provider or (lambda: ""),
    )


__all__ = [
    "REMOTE_TOOLS",
    "RemoteHTTPServer",
    "handle_remote_message",
    "make_remote_server",
]
