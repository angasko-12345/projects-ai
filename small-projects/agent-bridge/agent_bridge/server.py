"""Loopback HTTP presentation adapter over BridgeStore.

Host check first (DNS rebinding), then Origin, then token auth. The static
page and health entry points are unauthenticated; every other API route
needs the bridge token by header or by the HttpOnly session cookie. The
token persists across restarts when resolved from a token file.
"""

from __future__ import annotations

import hmac
import json
import logging
import mimetypes
import os
import queue
import secrets
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import channels, gitctx, launcher, site_catalog
from .compat import apply_batch
from .constants import DEFAULT_MAX_TURNS, DEFAULT_SERVER_PORT, MAX_TURNS, MIN_TURNS
from .events import get_event_bus
from .launcher import launch_agent_session, read_session_output, stop_session
from .store import BridgeStore

logger = logging.getLogger(__name__)

TOKEN_HEADER = "X-Agent-Bridge-Token"
COOKIE_NAME = "agent_bridge_session"
STATIC_ROOT = Path(__file__).resolve().parent / "static"
MAX_BODY_BYTES = 1_000_000
PAIRING_TTL_SECONDS = 120
PAIRING_FAILURE_WINDOW_SECONDS = 60
PAIRING_MAX_FAILURES = 5
PAIRING_BLOCK_SECONDS = 60
LOOPBACK_HOSTNAMES: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})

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
    ("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()"),
)

INDEX_FALLBACK = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>agent-bridge</title>
<style>
  body { margin: 0; min-height: 100vh; display: grid; place-items: center;
         font: 14px/1.5 "Segoe UI", system-ui, sans-serif; }
  main { max-width: 40rem; padding: 2rem; }
</style></head>
<body><main>
  <h1>agent-bridge is running</h1>
  <p>The API is live at <code>/api/health</code>. The web client has not been
  placed in the static directory yet.</p>
</main></body></html>
"""


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = int(status)
        self.message = message


def _read_token_file(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except UnicodeDecodeError:
        logger.warning("token file %s could not be read as UTF-8", path)
        return None
    except OSError:
        return None
    return text or None


class BridgeHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        *,
        store: BridgeStore,
        token: str | None = None,
        token_file: str | Path | None = None,
        static_root: Path | None = None,
        tunnel_manager: object | None = None,
        remote_store: object | None = None,
    ) -> None:
        self.started_at_epoch = time.time()
        super().__init__(address, handler)
        self.store = store
        self.tunnel_manager = tunnel_manager
        self.remote_store = remote_store
        self._shutdown_event = threading.Event()
        self._token_lock = threading.RLock()
        self._token_file = Path(token_file) if token_file is not None else None
        # Precedence: explicit argument, then env, then existing token file,
        # then a freshly generated token.
        env_token = os.environ.get("AGENT_BRIDGE_TOKEN", "").strip()
        file_token = _read_token_file(self._token_file) if self._token_file else None
        explicit_token = str(token).strip() if token else ""
        if explicit_token:
            resolved = explicit_token
            self.token_source = "explicit"
        elif env_token:
            resolved = env_token
            self.token_source = "env"
        elif file_token:
            resolved = file_token
            self.token_source = "file"
        else:
            resolved = secrets.token_urlsafe(32)
            self.token_source = "generated"
        self._token = resolved
        self.static_root = Path(static_root or STATIC_ROOT).resolve()
        # Pairing state is in memory only: one active code at a time, plus a
        # short failure history used for redeem rate limiting. The two names
        # for the failure list alias the same list object on purpose.
        self.pairing_codes: dict[str, float] = {}
        self.pairing_failures: list[float] = []
        self.failures = self.pairing_failures
        self.pairing_blocked_until: float = 0.0
        self.pairing_lock = threading.Lock()
        self._pairing_lock = self.pairing_lock
        if self._token_file is not None:
            self._write_token_file(resolved)

    @property
    def token(self) -> str:
        with self._token_lock:
            return self._token

    @token.setter
    def token(self, value: str) -> None:
        with self._token_lock:
            self._token = str(value)

    def rotate_token(self) -> str:
        """Atomically replace the token and rewrite the token file if set."""
        with self._token_lock:
            new_token = secrets.token_urlsafe(32)
            self._token = new_token
            self._write_token_file(new_token)
        pairing_lock = getattr(self, "pairing_lock", None)
        if pairing_lock is not None:
            with pairing_lock:
                self.pairing_codes.clear()
        return new_token

    def server_close(self) -> None:
        event = getattr(self, "_shutdown_event", None)
        if event is not None:
            event.set()
        super().server_close()

    def _write_token_file(self, value: str) -> None:
        if self._token_file is None:
            return
        if getattr(self, "token_source", "") in ("env", "explicit"):
            return
        target = self._token_file
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(f".{target.name}.tmp")
        temp.write_text(value, encoding="utf-8")
        os.replace(temp, target)


# Friendly alias matching the contract name.
BridgeServer = BridgeHTTPServer


def _split_host(value: str) -> tuple[str, int] | None:
    text = (value or "").strip()
    if not text or any(c in text for c in "/\\@?#, "):
        return None
    if text.startswith("["):
        end = text.find("]")
        if end < 0:
            return None
        host = text[1:end]
        rest = text[end + 1 :]
        if rest and not rest.startswith(":"):
            return None
        port_text = rest[1:] if rest else ""
    else:
        if text.count(":") > 1:
            return None
        host, _, port_text = text.partition(":")
    host = host.lower().rstrip(".")
    if host not in LOOPBACK_HOSTNAMES:
        return None
    if not port_text:
        port = 80
    elif port_text.isdigit():
        port = int(port_text)
    else:
        return None
    if not 0 < port <= 65535:
        return None
    return host, port


def _cookie(header: str, name: str) -> str:
    for chunk in header.split(";"):
        key, _, value = chunk.strip().partition("=")
        if key == name:
            return value
    return ""


def _query_value(query: dict[str, list[str]], name: str) -> str:
    values = query.get(name)
    return values[0] if values else ""


def _int_query(query: dict[str, list[str]], name: str, default: int) -> int:
    raw = _query_value(query, name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ApiError(400, f"Expected a number for {name}.") from exc


def _opt_int(value: object) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ApiError(400, "Expected a number.")
    if isinstance(value, float):
        if not value.is_integer():
            raise ApiError(400, "Expected a number.")
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError as exc:
            raise ApiError(400, "Expected a number.") from exc
    raise ApiError(400, "Expected a number.")


def _safe_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("-").isdigit():
            return int(text)
    return None


def _event_for_mutation(method: str, path: str, body: object) -> tuple[str, dict] | None:
    """Map a successful mutating call to its live-update event kind.

    Data carries ids only, never bodies or tokens. Returns None for
    read-style POST routes such as message poll and wait.
    """
    if method not in ("POST", "PUT", "PATCH"):
        return None
    parts = [part for part in path.strip("/").split("/") if part]
    if len(parts) < 2 or parts[0] != "api":
        return None
    head = parts[1:]
    payload: dict = body if isinstance(body, dict) else {}

    def identified(key: str, segment: str | None, body_value: object) -> dict:
        value = _safe_int(segment) if segment is not None else None
        if value is None:
            value = _safe_int(body_value)
        return {key: value} if value is not None else {}

    if head[0] == "conversations":
        if len(head) == 3 and head[2] == "messages":
            data = identified("conversation_id", head[1], payload.get("conversation_id"))
            message_id = _safe_int(payload.get("id"))
            if message_id is not None:
                data["message_id"] = message_id
            return "message", data
        segment = head[1] if len(head) == 3 else None
        return "conversation", identified("conversation_id", segment, payload.get("id"))
    if head[0] == "relay":
        data: dict = {}
        if len(head) == 3 and head[2] == "decide":
            data = identified("message_id", head[1], None)
        return "relay", data
    if head[0] == "approvals":
        segment = head[1] if len(head) == 3 else None
        return "approval", identified("approval_id", segment, payload.get("id"))
    if head[0] == "agents" or head == ["tabs", "register"]:
        name_value = payload.get("name") or payload.get("participant_id")
        if not name_value and len(head) == 3 and head[0] == "agents":
            name_value = unquote(head[1])
        data = {"agent": str(name_value)} if name_value else {}
        return "agent", data
    if head[0] == "tasks":
        segment = head[1] if len(head) == 3 else None
        return "task", identified("task_id", segment, payload.get("id"))
    if head == ["remote", "settings"]:
        return "remote", {}
    if len(head) == 3 and head[:2] == ["remote", "tunnel"] and head[2] in ("start", "stop"):
        return "tunnel", {"action": head[2]}
    if len(head) == 3 and head[0] == "channels" and head[2] == "send":
        message = payload.get("message")
        if isinstance(message, dict):
            data = identified("conversation_id", None, message.get("conversation_id"))
            message_id = _safe_int(message.get("id"))
            if message_id is not None:
                data["message_id"] = message_id
            return "message", data
        approval = payload.get("approval")
        if isinstance(approval, dict):
            return "approval", identified("approval_id", None, approval.get("id"))
    return None


def _int_field(payload: dict, name: str, default: int) -> int:
    if name not in payload or payload.get(name) is None or payload.get(name) == "":
        return default
    try:
        parsed = _opt_int(payload.get(name))
    except ApiError as exc:
        raise ApiError(400, f"Expected a number for {name}.") from exc
    return default if parsed is None else parsed


def _valid_tunnel_host(value: str) -> bool:
    """True for a bare hostname[:port] with no scheme, path, or userinfo."""
    text = str(value or "").strip()
    if not text or "://" in text or "/" in text or "\\" in text or "@" in text:
        return False
    if any(character.isspace() for character in text):
        return False
    host, sep, port_text = text.rpartition(":")
    if sep:
        if not port_text.isdigit() or not 1 <= int(port_text) <= 65535:
            return False
    else:
        host = text
    if not host or host.startswith(".") or host.endswith("."):
        return False
    return all(
        label and not label.startswith("-") and not label.endswith("-")
        and all(c.isalnum() or c == "-" for c in label)
        for label in host.split(".")
    )


def _str(payload: dict, name: str, default: str = "") -> str:
    value = payload.get(name, default)
    return "" if value is None else str(value)


def _maybe_schedule_auto_talk(
    store: BridgeStore,
    conversation: dict | None,
    message: dict,
    sender: str,
) -> None:
    """Queue a provider reply for an auto-delivered, provider-targeted message."""
    if conversation is None or not conversation.get("auto_relay"):
        return
    if sender == "user" or not message.get("to_participant"):
        return
    if message.get("approval_state") is not None:
        return
    from . import auto_talk

    provider = auto_talk.resolve_provider(message.get("recipient")) or (
        auto_talk.resolve_provider(conversation.get("channel"))
    )
    if provider:
        auto_talk.schedule_autoreply(store, message, conversation, provider)


_LAUNCHER_ORIGINALS = {
    "launch_agent_session": launch_agent_session,
    "stop_session": stop_session,
    "read_session_output": read_session_output,
}


def _launcher_fn(name: str):
    """Resolve a launcher callable, honoring patches to either namespace.

    Tests may patch ``agent_bridge.server.launch_agent_session`` or
    ``agent_bridge.launcher.launch_agent_session``; prefer whichever was
    replaced after import, otherwise use the launcher module function.
    """
    patched = globals().get(name)
    if patched is not None and patched is not _LAUNCHER_ORIGINALS.get(name):
        return patched
    return getattr(launcher, name)


def _server_db_path(store: BridgeStore) -> Path:
    candidate = (
        getattr(store, "db_path", None)
        or getattr(store, "_path_text", None)
        or "agent-bridge.db"
    )
    if str(candidate) == ":memory:":
        candidate = "agent-bridge.db"
    return Path(str(candidate)).expanduser()


def _server_product_dir() -> Path:
    return Path(__file__).resolve().parent.parent


class Handler(BaseHTTPRequestHandler):
    server_version = "AgentBridge/1.0"
    server: BridgeHTTPServer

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

    def do_OPTIONS(self) -> None:  # noqa: N802 - no CORS is granted, ever.
        self._route("OPTIONS")

    def do_HEAD(self) -> None:  # noqa: N802
        self._route("HEAD")

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        logger.debug("bridge %s - %s", self.address_string(), format % args)

    # -- dispatch -----------------------------------------------------------

    def _route(self, method: str) -> None:
        parsed = urlsplit(self.path)
        path = unquote(parsed.path) or "/"
        query = parse_qs(parsed.query)

        # Host first, independently of Origin, so DNS rebinding cannot make
        # the two headers agree with each other against an attacker host.
        if not self._approved_host():
            self._json(403, {"error": "The bridge only answers its loopback host."})
            return
        if not self._approved_origin():
            self._json(403, {"error": "Cross-origin requests are refused."})
            return

        if method == "HEAD":
            if path == "/api/health":
                self._json(
                    200,
                    {
                        "ok": True,
                        "service": "agent-bridge",
                        "started_at": int(
                            getattr(self.server, "started_at_epoch", 0) or 0
                        ),
                    },
                )
            else:
                self._json(405, {"error": "Method not allowed."})
            return
        if method == "GET" and path == "/api/health":
            self._json(
                200,
                {
                    "ok": True,
                    "service": "agent-bridge",
                    "started_at": int(
                        getattr(self.server, "started_at_epoch", 0) or 0
                    ),
                },
            )
            return
        if method == "GET" and path == "/api/session-bootstrap":
            if not self.headers.get("Origin"):
                cookie_ok, header_ok = self._auth_flags()
                if not (cookie_ok or header_ok):
                    self._json(
                        403,
                        {"error": "session bootstrap requires a browser origin"},
                    )
                    return
            cookie = (
                f"{COOKIE_NAME}={self.server.token}; Path=/; HttpOnly; SameSite=Strict"
            )
            self._json(200, {"ok": True}, extra_headers=[("Set-Cookie", cookie)])
            return

        if path.startswith("/api/"):
            if path == "/api/token":
                self._token_endpoint(method)
                return
            if path == "/api/token/rotate":
                self._token_rotate_endpoint(method)
                return
            if path == "/api/pairing/redeem":
                self._pairing_redeem_endpoint(method)
                return
            if path == "/api/pairing/arm":
                self._pairing_arm_endpoint(method)
                return
            if path == "/api/events":
                self._events_endpoint(method)
                return
            cookie_ok, header_ok = self._auth_flags()
            if not (cookie_ok or header_ok):
                self._json(401, {"error": "Missing or wrong bridge token."})
                return
            try:
                status, body = self._api(method, path, query)
            except ApiError as exc:
                self._json(exc.status, {"error": exc.message})
                return
            except KeyError as exc:
                self._json(404, {"error": str(exc).strip("'") or "Not found."})
                return
            except sqlite3.IntegrityError:
                logger.exception("bridge integrity error: %s %s", method, path)
                self._json(400, {"error": "Request conflicts with existing data."})
                return
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
                return
            except Exception:  # noqa: BLE001 - report, never kill the server
                logger.exception("bridge route failed: %s %s", method, path)
                self._json(500, {"error": "The bridge failed to handle that request."})
                return
            if method in ("POST", "PUT", "PATCH") and status < 400:
                self._publish_mutation_event(method, path, status, body)
            self._json(status, body)
            return

        if method != "GET":
            self._json(405, {"error": "Method not allowed."})
            return
        self._static(path)

    def _token_endpoint(self, method: str) -> None:
        if method != "GET":
            self._json(405, {"error": "Method not allowed."})
            return
        cookie_ok, header_ok = self._auth_flags()
        if cookie_ok:
            self._json(200, {"token": self.server.token})
        elif header_ok:
            # A caller holding only the header must not be handed the token
            # again (for example an extension exfiltrating it in a loop).
            self._json(403, {"error": "This endpoint requires the session cookie."})
        else:
            self._json(401, {"error": "Missing or wrong bridge token."})

    def _token_rotate_endpoint(self, method: str) -> None:
        if method != "POST":
            self._json(405, {"error": "Method not allowed."})
            return
        cookie_ok, header_ok = self._auth_flags()
        if cookie_ok:
            persisted = (
                getattr(self.server, "token_source", "") not in ("env", "explicit")
                and getattr(self.server, "_token_file", None) is not None
            )
            new_token = self.server.rotate_token()
            remote_store = getattr(self.server, "remote_store", None)
            if remote_store is not None:
                try:
                    remote_store.revoke_all()
                except Exception:  # noqa: BLE001 - revocation is best effort
                    logger.warning("remote token revocation failed", exc_info=True)
            if not persisted:
                logger.warning(
                    "token rotated in memory only; source is env or explicit"
                )
            cookie = (
                f"{COOKIE_NAME}={new_token}; Path=/; HttpOnly; SameSite=Strict"
            )
            self._json(
                200,
                {"token": new_token, "persisted": persisted},
                extra_headers=[("Set-Cookie", cookie)],
            )
        elif header_ok:
            # Header-only callers may not rotate, exactly like GET /api/token.
            self._json(403, {"error": "This endpoint requires the session cookie."})
        else:
            self._json(401, {"error": "Missing or wrong bridge token."})

    # -- pairing -------------------------------------------------------------

    def _pairing_arm_endpoint(self, method: str) -> None:
        if method != "POST":
            self._json(405, {"error": "Method not allowed."})
            return
        cookie_ok, header_ok = self._auth_flags()
        if cookie_ok:
            pass
        elif header_ok:
            # Header-only callers may not arm pairing: arming reveals a code
            # that exchanges for the token, so cookie (GUI) proof is required.
            self._json(403, {"error": "This endpoint requires the session cookie."})
            return
        else:
            self._json(401, {"error": "Missing or wrong bridge token."})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > 0:
            try:
                self._read_json()
            except ApiError as exc:
                self._json(exc.status, {"error": exc.message})
                return
        server = self.server
        now = time.time()
        code = secrets.token_urlsafe(24)
        with server.pairing_lock:
            expired = [value for value, expiry in server.pairing_codes.items() if expiry <= now]
            for value in expired:
                del server.pairing_codes[value]
            # Single active code at a time: arming again replaces the old one.
            server.pairing_codes.clear()
            server.pairing_codes[code] = now + PAIRING_TTL_SECONDS
        self._json(200, {"code": code, "expires_in": PAIRING_TTL_SECONDS})

    def _pairing_redeem_endpoint(self, method: str) -> None:
        """Exchange a one-time pairing code for the current bridge token.

        No bridge auth is required because the extension has no token yet.
        This is acceptable only because the server binds loopback only and
        the code is short lived, single use, and rate limited per instance.
        """
        if method != "POST":
            self._json(405, {"error": "Method not allowed."})
            return
        try:
            payload = self._read_json()
        except ApiError as exc:
            self._json(exc.status, {"error": exc.message})
            return
        supplied = payload.get("code")
        supplied_text = "" if supplied is None else str(supplied).strip()
        server = self.server
        now = time.time()
        with server.pairing_lock:
            # Prune failures outside the window; mutating in place keeps the
            # pairing_failures / failures aliases pointing at one list.
            cutoff = now - PAIRING_FAILURE_WINDOW_SECONDS
            server.pairing_failures[:] = [
                stamp for stamp in server.pairing_failures if stamp > cutoff
            ]
            if server.pairing_blocked_until > now or (
                len(server.pairing_failures) >= PAIRING_MAX_FAILURES
            ):
                if server.pairing_blocked_until <= now:
                    server.pairing_blocked_until = now + PAIRING_BLOCK_SECONDS
                self._json(429, {"error": "too_many_pairing_attempts"})
                return
            expired = [value for value, expiry in server.pairing_codes.items() if expiry <= now]
            for value in expired:
                del server.pairing_codes[value]
            matched: str | None = None
            if supplied_text:
                for value in list(server.pairing_codes):
                    if hmac.compare_digest(supplied_text, value):
                        matched = value
                        break
            if matched is not None:
                del server.pairing_codes[matched]
                server.pairing_failures.clear()
                server.pairing_blocked_until = 0.0
                token = server.token
                self._json(200, {"token": token})
                return
            server.pairing_failures.append(now)
            if len(server.pairing_failures) >= PAIRING_MAX_FAILURES:
                server.pairing_blocked_until = now + PAIRING_BLOCK_SECONDS
            self._json(401, {"error": "invalid_pairing_code"})

    # -- events --------------------------------------------------------------

    def _events_endpoint(self, method: str) -> None:
        cookie_ok, header_ok = self._auth_flags()
        if not (cookie_ok or header_ok):
            self._json(401, {"error": "Missing or wrong bridge token."})
            return
        if method != "GET":
            self._json(405, {"error": "Method not allowed."})
            return
        bus = get_event_bus()
        event_queue = bus.subscribe()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            for name, value in SECURITY_HEADERS:
                self.send_header(name, value)
            self.end_headers()
            hello = json.dumps({"type": "hello"}, ensure_ascii=False)
            self.wfile.write(f"data: {hello}\n\n".encode())
            self.wfile.flush()
            while True:
                if getattr(self.server, "_shutdown_event", None) is not None and (
                    self.server._shutdown_event.is_set()
                ):
                    return
                try:
                    event = event_queue.get(timeout=5)
                except queue.Empty:
                    if getattr(self.server, "_shutdown_event", None) is not None and (
                        self.server._shutdown_event.is_set()
                    ):
                        return
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                payload = json.dumps(event, ensure_ascii=False, default=str)
                self.wfile.write(f"data: {payload}\n\n".encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except OSError:
            return
        finally:
            bus.unsubscribe(event_queue)

    def _publish_mutation_event(self, method: str, path: str, status: int, body: object) -> None:
        """Publish a best-effort live-update event for a successful mutation.

        Event data carries ids and counts only, never bodies or tokens.
        Any failure here is swallowed so publishing can never break a reply.
        """
        try:
            mapped = _event_for_mutation(method, path, body)
            if mapped is None:
                return
            kind, data = mapped
            get_event_bus().publish(kind, data)
        except Exception:  # noqa: BLE001 - publishing is best effort
            logger.debug("event publish failed for %s %s", method, path, exc_info=True)

    # -- auth ----------------------------------------------------------------

    def _auth_flags(self) -> tuple[bool, bool]:
        cookie_value = _cookie(self.headers.get("Cookie", ""), COOKIE_NAME).strip()
        header_value = (self.headers.get(TOKEN_HEADER, "") or "").strip()
        current = str(self.server.token or "").strip()
        cookie_ok = bool(cookie_value) and hmac.compare_digest(cookie_value, current)
        header_ok = bool(header_value) and hmac.compare_digest(header_value, current)
        return cookie_ok, header_ok

    def _approved_host(self) -> bool:
        parsed = _split_host(self.headers.get("Host", ""))
        if parsed is None:
            return False
        return parsed[1] == self.server.server_address[1]

    def _approved_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        if origin.startswith("chrome-extension://"):
            return True
        try:
            parts = urlsplit(origin)
            port = parts.port
        except ValueError:
            return False
        if parts.scheme != "http" or parts.username or parts.password:
            return False
        if parts.path not in ("", "/") or parts.query or parts.fragment:
            return False
        if parts.hostname is None:
            return False
        if parts.hostname.lower().rstrip(".") not in LOOPBACK_HOSTNAMES:
            return False
        return port == self.server.server_address[1]

    # -- bodies --------------------------------------------------------------

    def _read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError as exc:
            raise ApiError(400, "Bad Content-Length.") from exc
        if length > MAX_BODY_BYTES:
            raise ApiError(413, "That request is too large.")
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(400, "The request body is not valid JSON.") from exc
        if not isinstance(parsed, dict):
            raise ApiError(400, "The request body must be a JSON object.")
        return parsed

    # -- API -----------------------------------------------------------------

    def _api(self, method: str, path: str, query: dict[str, list[str]]) -> tuple[int, object]:
        store = self.server.store
        parts = [part for part in path.strip("/").split("/") if part]
        head = parts[1:] if parts and parts[0] == "api" else parts
        payload: dict = {}

        def body() -> dict:
            nonlocal payload
            if not payload:
                payload = self._read_json()
            return payload

        # Browser tabs
        if head == ["tabs", "register"]:
            if method != "POST":
                raise ApiError(405, "Method not allowed.")
            data = body()
            participant_id = _str(data, "participant_id").strip()
            if not participant_id:
                raise ApiError(400, "participant_id is required.")
            try:
                agent = store.register_tab(
                    participant_id,
                    label=_str(data, "label") or _str(data, "display_label") or None,
                    site=_str(data, "site") or None,
                )
            except ValueError as exc:
                raise ApiError(400, str(exc)) from exc
            return 201, agent

        # Agents
        if head == ["agents"] and method == "GET":
            return 200, {"agents": store.list_agents()}
        if head == ["agents"] and method == "POST":
            data = body()
            name = _str(data, "name").strip()
            if not name:
                raise ApiError(400, "Agent name is required.")
            agent = store.register_agent(
                name,
                kind=_str(data, "kind", "agent") or "agent",
                capabilities=data.get("capabilities"),
                metadata=data.get("metadata") or {},
                participant_id=_str(data, "participant_id") or None,
                display_label=_str(data, "display_label") or None,
                role=_str(data, "role") or None,
                cwd=_str(data, "cwd") or None,
                branch=_str(data, "branch") or None,
            )
            return 201, agent
        if len(head) == 3 and head[0] == "agents" and head[2] == "heartbeat":
            if method != "POST":
                raise ApiError(405, "Method not allowed.")
            body()
            agent = store.heartbeat(unquote(head[1]))
            return 200, {"ok": True, "last_seen_at": agent["last_seen_at"]}

        # Projects
        if head == ["projects"] and method == "GET":
            return 200, {"projects": store.list_projects()}
        if head == ["projects"] and method == "POST":
            data = body()
            name = _str(data, "name").strip()
            if not name:
                raise ApiError(400, "Project name is required.")
            project = store.upsert_project(name, _str(data, "root_path") or None)
            return 201, project

        # Conversations and messages
        if head == ["conversations"] and method == "GET":
            status = _query_value(query, "status") or None
            return 200, {"conversations": store.list_conversations(status=status)}
        if head == ["conversations"] and method == "POST":
            data = body()
            title = _str(data, "title").strip()
            if not title:
                raise ApiError(400, "Conversation title is required.")
            pair_participants = data.get("pair_participants")
            if pair_participants is not None and not isinstance(
                pair_participants, list
            ):
                raise ApiError(400, "pair_participants must be a list.")
            member_roles = data.get("member_roles")
            if member_roles is not None and not isinstance(member_roles, dict):
                raise ApiError(400, "member_roles must be an object.")
            routing_raw = data.get("routing_mode")
            routing_value = (
                None if routing_raw is None else str(routing_raw)
            )
            max_turns_raw = data.get("max_turns")
            conv = store.create_conversation(
                title,
                project_id=_opt_int(data.get("project_id")),
                channel=_str(data, "channel", "shared") or "shared",
                created_by=_str(data, "created_by") or None,
                pair_participants=pair_participants,
                routing_mode=routing_value
                if routing_value is not None
                else "round_robin",
                judge_participant=_str(data, "judge_participant") or None,
                member_roles=member_roles,
                max_turns=max_turns_raw if isinstance(max_turns_raw, int) and not isinstance(max_turns_raw, bool) else DEFAULT_MAX_TURNS,
            )
            return 201, conv
        if len(head) == 2 and head[0] == "conversations" and method == "GET":
            cid = _opt_int(head[1])
            conv = store.get_conversation(cid) if cid is not None else None
            if conv is None:
                raise ApiError(404, "Conversation not found.")
            return 200, conv
        if len(head) == 3 and head[0] == "conversations" and head[2] == "auto":
            if method != "POST":
                raise ApiError(405, "Method not allowed.")
            cid = _opt_int(head[1])
            if cid is None:
                raise ApiError(400, "Expected a number for conversation id.")
            data = body()
            kwargs: dict[str, object] = {}
            if "auto_relay" in data:
                if not isinstance(data["auto_relay"], bool):
                    raise ApiError(400, "auto_relay must be a boolean.")
                kwargs["auto_relay"] = data["auto_relay"]
            if "max_turns" in data:
                max_turns = data["max_turns"]
                if (
                    isinstance(max_turns, bool)
                    or not isinstance(max_turns, int)
                    or not MIN_TURNS <= max_turns <= MAX_TURNS
                ):
                    raise ApiError(400, "max_turns must be an integer between 1 and 50.")
                kwargs["max_turns"] = max_turns
            if "reset_turns" in data:
                if not isinstance(data["reset_turns"], bool):
                    raise ApiError(400, "reset_turns must be a boolean.")
                kwargs["reset_turns"] = data["reset_turns"]
            if "kickoff_first" in data:
                if not isinstance(data["kickoff_first"], bool):
                    raise ApiError(400, "kickoff_first must be a boolean.")
                kwargs["kickoff_first"] = data["kickoff_first"]
            return 200, store.set_conversation_auto(cid, **kwargs)
        if len(head) == 3 and head[0] == "conversations" and head[2] == "routing":
            if method != "POST":
                raise ApiError(405, "Method not allowed.")
            cid = _opt_int(head[1])
            if cid is None:
                raise ApiError(400, "Expected a number for conversation id.")
            data = body()
            routing_kwargs: dict[str, object] = {}
            if "routing_mode" in data:
                routing_raw = data.get("routing_mode")
                routing_kwargs["routing_mode"] = (
                    None if routing_raw is None else str(routing_raw)
                )
            if "judge_participant" in data:
                judge_raw = data.get("judge_participant")
                routing_kwargs["judge_participant"] = (
                    None if judge_raw is None else str(judge_raw)
                )
            return 200, store.set_conversation_routing(cid, **routing_kwargs)
        if (
            len(head) == 5
            and head[0] == "conversations"
            and head[2] == "participants"
            and head[4] == "role"
        ):
            if method != "POST":
                raise ApiError(405, "Method not allowed.")
            cid = _opt_int(head[1])
            if cid is None:
                raise ApiError(400, "Expected a number for conversation id.")
            participant_id = unquote(head[3])
            data = body()
            return 200, store.set_participant_role(
                cid, participant_id, data.get("role")
            )
        if len(head) == 3 and head[0] == "conversations" and head[2] == "stop":
            if method != "POST":
                raise ApiError(405, "Method not allowed.")
            cid = _opt_int(head[1])
            if cid is None:
                raise ApiError(400, "Expected a number for conversation id.")
            return 200, store.set_conversation_auto(cid, auto_relay=False)
        if len(head) == 3 and head[0] == "conversations" and head[2] == "delete":
            if method != "POST":
                raise ApiError(405, "Method not allowed.")
            cid = _opt_int(head[1])
            if cid is None:
                raise ApiError(400, "Expected a number for conversation id.")
            body()
            return 200, store.delete_conversation(cid)
        if len(head) == 3 and head[0] == "conversations" and head[2] == "fork":
            if method != "POST":
                raise ApiError(405, "Method not allowed.")
            cid = _opt_int(head[1])
            if cid is None:
                raise ApiError(400, "Expected a number for conversation id.")
            data = body()
            upto_raw = data.get("upto_message_id")
            if isinstance(upto_raw, bool) or not isinstance(upto_raw, int):
                raise ApiError(400, "upto_message_id must be an integer.")
            return 201, store.fork_conversation(cid, upto_raw)
        if len(head) == 3 and head[0] == "conversations" and head[2] == "metrics":
            if method != "GET":
                raise ApiError(405, "Method not allowed.")
            cid = _opt_int(head[1])
            if cid is None:
                raise ApiError(400, "Expected a number for conversation id.")
            if store.get_conversation(cid) is None:
                raise ApiError(404, "Conversation not found.")
            return 200, {"participants": store.participant_metrics(cid)}
        if len(head) == 3 and head[0] == "conversations" and head[2] == "kickoff":
            if method != "GET":
                raise ApiError(405, "Method not allowed.")
            cid = _opt_int(head[1])
            conv = store.get_conversation(cid) if cid is not None else None
            if conv is None:
                raise ApiError(404, "Conversation not found.")
            from . import auto_talk

            return 200, {"prompt": auto_talk.build_kickoff_prompt(conv)}
        if len(head) == 3 and head[0] == "conversations" and head[2] == "messages":
            cid = _opt_int(head[1])
            if cid is None:
                raise ApiError(400, "Expected a number for conversation id.")
            if method == "GET":
                if store.get_conversation(cid) is None:
                    raise ApiError(404, "Conversation not found.")
                messages = store.list_messages(
                    cid,
                    since_id=_int_query(query, "since_id", 0),
                    limit=_int_query(query, "limit", 100),
                )
                return 200, {"messages": messages}
            if method == "POST":
                data = body()
                sender = _str(data, "sender").strip()
                if not sender:
                    raise ApiError(400, "Message sender is required.")
                if "body" not in data:
                    raise ApiError(400, "Message body is required.")
                if not isinstance(data.get("body"), str):
                    raise ApiError(400, "Message body must be a string.")
                conversation = store.get_conversation(cid)
                message = store.add_message(
                    cid,
                    sender,
                    str(data.get("body") or ""),
                    recipient=_str(data, "recipient") or None,
                    kind=_str(data, "kind", "message") or "message",
                    reply_to=_opt_int(data.get("reply_to")),
                    to_participant=_str(data, "to_participant") or None,
                )
                _maybe_schedule_auto_talk(store, conversation, message, sender)
                return 201, message
            raise ApiError(405, "Method not allowed.")
        if head == ["messages", "poll"] and method == "POST":
            data = body()
            agent_name = _str(data, "agent").strip()
            if not agent_name:
                raise ApiError(400, "Poll agent is required.")
            messages = store.poll_messages(
                agent_name,
                since_id=_int_field(data, "since_id", 0),
                limit=_int_field(data, "limit", 100),
            )
            return 200, {"messages": messages}
        if head == ["messages", "wait"] and method == "POST":
            data = body()
            agent_name = _str(data, "agent").strip()
            if not agent_name:
                raise ApiError(400, "Wait agent is required.")
            timeout_raw = data.get("timeout_seconds", 25)
            try:
                timeout_value = float(timeout_raw)
            except (TypeError, ValueError) as exc:
                raise ApiError(400, "Expected a number for timeout_seconds.") from exc
            result = store.wait_for_messages(
                agent_name,
                timeout_seconds=timeout_value,
                since_id=_int_field(data, "since_id", 0),
            )
            return 200, result

        # Relay (participant-targeted message approval)
        if head == ["relay", "settings"] and method == "GET":
            return 200, {"mode": store.get_relay_mode()}
        if head == ["relay", "settings"] and method == "POST":
            data = body()
            mode = store.set_relay_mode(_str(data, "mode"))
            return 200, {"mode": mode}
        if head == ["relay", "pending"] and method == "GET":
            return 200, {"messages": store.list_pending_relay()}
        if len(head) == 3 and head[0] == "relay" and head[2] == "decide" and method == "POST":
            mid = _opt_int(head[1])
            if mid is None:
                raise ApiError(400, "Expected a number for message id.")
            data = body()
            decision = _str(data, "decision").strip()
            if not decision:
                raise ApiError(400, "Relay decision is required.")
            result = store.decide_relay(
                mid,
                decision,
                body=_str(data, "body") or None,
                guidance=_str(data, "guidance") or None,
                decided_by=_str(data, "decided_by") or None,
            )
            return 200, result

        # Tasks
        if head == ["tasks"] and method == "GET":
            tasks = store.list_tasks(
                status=_query_value(query, "status") or None,
                assigned_to=_query_value(query, "assigned_to") or None,
            )
            return 200, {"tasks": tasks}
        if head == ["tasks"] and method == "POST":
            data = body()
            title = _str(data, "title").strip()
            if not title:
                raise ApiError(400, "Task title is required.")
            task = store.create_task(
                title,
                body=_str(data, "body"),
                assigned_to=_str(data, "assigned_to") or None,
                required_capability=_str(data, "required_capability") or None,
                project_id=_opt_int(data.get("project_id")),
                conversation_id=_opt_int(data.get("conversation_id")),
                priority=_opt_int(data.get("priority")) or 0,
                created_by=_str(data, "created_by") or None,
            )
            return 201, task
        if len(head) == 3 and head[0] == "tasks" and head[2] == "status" and method == "POST":
            tid = _opt_int(head[1])
            if tid is None:
                raise ApiError(400, "Expected a number for task id.")
            data = body()
            status_value = _str(data, "status").strip()
            if not status_value:
                raise ApiError(400, "Task status is required.")
            return 200, store.set_task_status(
                tid, status_value, actor=_str(data, "actor") or None
            )

        # Context
        if head == ["context"] and method == "GET":
            pid_raw = _query_value(query, "project_id")
            if not pid_raw:
                raise ApiError(400, "project_id query parameter is required.")
            pid = _opt_int(pid_raw)
            return 200, {"entries": store.list_context(pid or 0)}
        if head == ["context"] and method == "POST":
            data = body()
            pid = _opt_int(data.get("project_id"))
            if pid is None:
                raise ApiError(400, "project_id is required.")
            entry = store.add_context(
                pid,
                _str(data, "key"),
                _str(data, "body"),
                author=_str(data, "author") or None,
            )
            return 201, entry

        # Approvals
        if head == ["approvals"] and method == "GET":
            status = _query_value(query, "status") or None
            return 200, {"approvals": store.list_approvals(status=status)}
        if head == ["approvals"] and method == "POST":
            data = body()
            action = _str(data, "action").strip()
            summary = _str(data, "summary").strip()
            if not action or not summary:
                raise ApiError(400, "Approval action and summary are required.")
            approval = store.create_approval(
                action,
                summary,
                payload=data.get("payload") or {},
                requested_by=_str(data, "requested_by") or None,
            )
            return 201, approval
        if len(head) == 2 and head[0] == "approvals" and method == "GET":
            aid = _opt_int(head[1])
            approval = store.get_approval(aid) if aid is not None else None
            if approval is None:
                raise ApiError(404, "Approval not found.")
            return 200, approval
        if len(head) == 3 and head[0] == "approvals" and head[2] == "decide" and method == "POST":
            aid = _opt_int(head[1])
            if aid is None:
                raise ApiError(400, "Expected a number for approval id.")
            data = body()
            decision = _str(data, "decision").strip()
            if not decision:
                raise ApiError(400, "Approval decision is required.")
            return 200, store.decide_approval(
                aid, decision, decided_by=_str(data, "decided_by") or None
            )

        # Channel send with approval gate
        if len(head) == 3 and head[0] == "channels" and head[2] == "send" and method == "POST":
            return self._channel_send(unquote(head[1]).lower(), body())

        if head == ["remote", "settings"] and method == "GET":
            return 200, store.get_remote_settings()
        if head == ["remote", "settings"] and method == "POST":
            data = body()
            kwargs: dict[str, object] = {}
            if "enabled" in data:
                if not isinstance(data["enabled"], bool):
                    raise ApiError(400, "enabled must be a boolean.")
                kwargs["enabled"] = data["enabled"]
            if "auto_approve" in data:
                if not isinstance(data["auto_approve"], bool):
                    raise ApiError(400, "auto_approve must be a boolean.")
                kwargs["auto_approve"] = data["auto_approve"]
            if "tunnel_host" in data:
                tunnel_value = data["tunnel_host"]
                if tunnel_value is None:
                    kwargs["tunnel_host"] = None
                elif isinstance(tunnel_value, str) and _valid_tunnel_host(tunnel_value):
                    kwargs["tunnel_host"] = tunnel_value.strip()
                else:
                    raise ApiError(
                        400, "tunnel_host must be a bare hostname[:port] with no scheme."
                    )
            return 200, store.set_remote_settings(**kwargs)

        if head == ["remote", "tunnel", "start"] and method == "POST":
            return 200, self._tunnel_manager().start()
        if head == ["remote", "tunnel", "stop"] and method == "POST":
            return 200, self._tunnel_manager().stop()
        if head == ["remote", "tunnel", "status"] and method == "GET":
            return 200, self._tunnel_manager().status()

        # Compat batch apply (approval gated; applies only on approve)
        if head == ["compat", "batch"]:
            if method != "POST":
                raise ApiError(405, "Method not allowed.")
            data = body()
            agents_raw = data.get("agents")
            if not isinstance(agents_raw, list) or not agents_raw:
                raise ApiError(400, "agents must be a non-empty list.")
            agents = [str(item).strip() for item in agents_raw if str(item).strip()]
            if not agents:
                raise ApiError(400, "agents must be a non-empty list.")
            scope = _str(data, "scope", "user").strip() or "user"
            if scope not in ("user", "project"):
                raise ApiError(400, "scope must be 'user' or 'project'.")
            project_raw = data.get("project")
            project_value = None if project_raw is None else str(project_raw) or None
            requested_by = (
                _str(data, "sender").strip()
                or _str(data, "requested_by").strip()
                or "gui"
            )
            approval = store.create_approval(
                "compat_apply_batch",
                f"Apply agent-bridge MCP config for {', '.join(agents)}",
                payload={
                    "agents": agents,
                    "scope": scope,
                    "project": project_value,
                },
                requested_by=requested_by,
            )
            return 201, approval
        if head == ["compat", "batch", "decide"]:
            if method != "POST":
                raise ApiError(405, "Method not allowed.")
            data = body()
            aid = _opt_int(data.get("approval_id"))
            if aid is None:
                raise ApiError(400, "approval_id is required.")
            approval = store.get_approval(aid)
            if approval is None:
                raise ApiError(404, "Approval not found.")
            if approval.get("action") != "compat_apply_batch":
                raise ApiError(
                    400, "Approval is not a compat_apply_batch approval."
                )
            decision = _str(data, "decision").strip()
            if not decision:
                raise ApiError(400, "Approval decision is required.")
            updated = store.decide_approval(
                aid, decision, decided_by=_str(data, "decided_by") or None
            )
            if updated.get("status") != "approved":
                return 200, {"approval": updated, "results": []}
            payload = updated.get("payload") if isinstance(updated.get("payload"), dict) else {}
            batch_agents = payload.get("agents") if isinstance(payload.get("agents"), list) else []
            batch_scope = str(payload.get("scope") or "user")
            batch_project = payload.get("project")
            batch_result = apply_batch(
                batch_agents,
                None,
                db_path=_server_db_path(store),
                product_dir=_server_product_dir(),
                python_exe=sys.executable,
                scope=batch_scope,
                project=batch_project,
            )
            results = batch_result.get("results", []) if isinstance(batch_result, dict) else []
            return 200, {"approval": updated, "results": results}

        # Agent launch (approval gated; spawns only on approve)
        if head == ["launch"]:
            if method != "POST":
                raise ApiError(405, "Method not allowed.")
            data = body()
            launch_agent = _str(data, "agent").strip()
            if not launch_agent:
                raise ApiError(400, "agent is required.")
            launch_project_dir = _str(data, "project_dir").strip()
            if not launch_project_dir:
                raise ApiError(400, "project_dir is required.")
            launch_conversation_id = _opt_int(data.get("conversation_id"))
            if launch_conversation_id is None:
                raise ApiError(400, "conversation_id is required.")
            requested_by = (
                _str(data, "sender").strip()
                or _str(data, "requested_by").strip()
                or "gui"
            )
            approval = store.create_approval(
                "launch_agent",
                (
                    f"Launch {launch_agent} in {launch_project_dir} "
                    f"for conversation {launch_conversation_id}"
                ),
                payload={
                    "agent": launch_agent,
                    "project_dir": launch_project_dir,
                    "conversation_id": launch_conversation_id,
                },
                requested_by=requested_by,
            )
            return 201, approval
        if head == ["launch", "decide"]:
            if method != "POST":
                raise ApiError(405, "Method not allowed.")
            data = body()
            aid = _opt_int(data.get("approval_id"))
            if aid is None:
                raise ApiError(400, "approval_id is required.")
            approval = store.get_approval(aid)
            if approval is None:
                raise ApiError(404, "Approval not found.")
            if approval.get("action") != "launch_agent":
                raise ApiError(400, "Approval is not a launch_agent approval.")
            decision = _str(data, "decision").strip()
            if not decision:
                raise ApiError(400, "Approval decision is required.")
            updated = store.decide_approval(
                aid, decision, decided_by=_str(data, "decided_by") or None
            )
            if updated.get("status") != "approved":
                return 200, {"approval": updated, "session": None}
            payload = updated.get("payload") if isinstance(updated.get("payload"), dict) else {}
            launch_agent = str(payload.get("agent") or "").strip()
            launch_project_dir = str(payload.get("project_dir") or "").strip()
            launch_conversation_id = _opt_int(payload.get("conversation_id"))
            conversation = (
                store.get_conversation(launch_conversation_id)
                if launch_conversation_id is not None
                else None
            )
            if launch_conversation_id is not None and conversation is None:
                raise ApiError(404, "Conversation not found.")
            if conversation is not None:
                from . import auto_talk

                prompt = auto_talk.build_kickoff_prompt(conversation)
            elif launch_conversation_id is not None:
                prompt = f"Continue conversation {launch_conversation_id}."
            else:
                prompt = "Start a new agent session."
            session = _launcher_fn("launch_agent_session")(
                launch_agent,
                launch_project_dir,
                prompt,
                db_path=_server_db_path(store),
            )
            return 200, {"approval": updated, "session": session}
        if head == ["launch", "stop"]:
            if method != "POST":
                raise ApiError(405, "Method not allowed.")
            data = body()
            session_id = _str(data, "session_id").strip()
            if not session_id:
                raise ApiError(400, "session_id is required.")
            return 200, _launcher_fn("stop_session")(session_id)
        if len(head) == 4 and head[0] == "launch" and head[1] == "sessions" and head[3] == "output":
            if method != "GET":
                raise ApiError(405, "Method not allowed.")
            session_id = unquote(head[2]).strip()
            if not session_id:
                raise ApiError(400, "session_id is required.")
            max_chars = _int_query(query, "max_chars", 8000)
            return 200, _launcher_fn("read_session_output")(session_id, max_chars=max_chars)

        # Git context (status and diff for a project directory)
        if head == ["git", "status"]:
            if method != "POST":
                raise ApiError(405, "Method not allowed.")
            data = body()
            project_dir = _str(data, "project_dir").strip()
            if not project_dir:
                raise ApiError(400, "project_dir is required.")
            try:
                return 200, gitctx.git_status_summary(project_dir)
            except ValueError as exc:
                raise ApiError(400, str(exc)) from exc
            except RuntimeError as exc:
                status_code = 400 if str(exc) == "not a git repository" else 503
                raise ApiError(status_code, str(exc)) from exc
        if head == ["git", "diff"]:
            if method != "POST":
                raise ApiError(405, "Method not allowed.")
            data = body()
            project_dir = _str(data, "project_dir").strip()
            if not project_dir:
                raise ApiError(400, "project_dir is required.")
            max_chars_raw = data.get("max_chars")
            if max_chars_raw is None:
                max_chars = 20000
            elif isinstance(max_chars_raw, bool) or not isinstance(max_chars_raw, int):
                raise ApiError(400, "max_chars must be an integer.")
            else:
                max_chars = max_chars_raw
            try:
                return 200, gitctx.git_diff_text(project_dir, max_chars=max_chars)
            except ValueError as exc:
                raise ApiError(400, str(exc)) from exc
            except RuntimeError as exc:
                status_code = 400 if str(exc) == "not a git repository" else 503
                raise ApiError(status_code, str(exc)) from exc

        # Patch routing (convert a patch message into a targeted delivery)
        if head == ["patches", "route"]:
            if method != "POST":
                raise ApiError(405, "Method not allowed.")
            data = body()
            message_id = _opt_int(data.get("message_id"))
            if message_id is None:
                raise ApiError(400, "message_id is required.")
            to_participant = _str(data, "to_participant").strip()
            if not to_participant:
                raise ApiError(400, "to_participant is required.")
            original = store.get_message(message_id)
            if original is None:
                raise ApiError(404, "Message not found.")
            if original.get("kind") != "patch":
                raise ApiError(400, "Message is not a patch.")
            try:
                patch_payload = json.loads(str(original.get("body") or ""))
            except ValueError as exc:
                raise ApiError(400, "Patch message body is not valid JSON.") from exc
            if not isinstance(patch_payload, dict):
                raise ApiError(400, "Patch message body is not a patch payload.")
            title_value = patch_payload.get("title")
            diff_value = patch_payload.get("diff")
            if not isinstance(title_value, str) or not isinstance(diff_value, str):
                raise ApiError(
                    400, "Patch title and diff must be strings."
                )
            if not diff_value.strip():
                raise ApiError(400, "Patch diff is required.")
            if len(diff_value) > 60000:
                raise ApiError(400, "Patch diff exceeds 60000 character limit.")
            patch_title = title_value
            patch_diff = diff_value
            patch_sender = str(original.get("sender") or "")
            routed_body = f"Patch from {patch_sender}: {patch_title}\n\n{patch_diff}"
            conversation = store.get_conversation(int(original["conversation_id"]))
            routed = store.add_message(
                int(original["conversation_id"]),
                patch_sender,
                routed_body,
                kind="message",
                to_participant=to_participant,
            )
            _maybe_schedule_auto_talk(store, conversation, routed, patch_sender)
            return 201, routed

        # Sites catalog and teach profiles
        if head == ["sites"]:
            if method != "GET":
                raise ApiError(405, "Method not allowed.")
            return 200, {"sites": site_catalog.public_catalog()}
        if head == ["sites", "test"]:
            # Selector resolution test: the server cannot see the user's
            # browser page, so it never runs selectors itself. This returns
            # the effective selectors for the host (stored teach profile if
            # present, otherwise the catalog entry) so the extension Test
            # Tab can run document.querySelectorAll counts locally and
            # report them back to the user.
            if method != "POST":
                raise ApiError(405, "Method not allowed.")
            data = body()
            test_host = _str(data, "host").strip().lower().rstrip(".")
            if not test_host:
                raise ApiError(400, "host is required.")
            stored_test = store.get_site_profile(test_host)
            if stored_test is not None:
                return 200, {
                    "host": test_host,
                    "selectors": stored_test["selectors"],
                    "source": stored_test["source"],
                }
            catalog_test = site_catalog.get_site(test_host)
            if catalog_test is None:
                raise ApiError(
                    404,
                    f"No site profile or catalog entry for host {test_host!r}.",
                )
            return 200, {
                "host": test_host,
                "selectors": catalog_test["selectors"],
                "source": "catalog",
            }
        if len(head) == 3 and head[0] == "sites" and head[2] == "profile":
            profile_host = unquote(head[1]).strip().lower().rstrip(".")
            if not profile_host:
                raise ApiError(400, "host is required.")
            if method == "GET":
                stored_profile = store.get_site_profile(profile_host)
                catalog_profile = site_catalog.get_site(profile_host)
                if stored_profile is not None:
                    profile_selectors = stored_profile["selectors"]
                    profile_source = stored_profile["source"]
                    profile_updated_at = stored_profile["updated_at"]
                elif catalog_profile is not None:
                    profile_selectors = catalog_profile["selectors"]
                    profile_source = "catalog"
                    profile_updated_at = None
                else:
                    profile_selectors = {}
                    profile_source = "catalog"
                    profile_updated_at = None
                return 200, {
                    "host": profile_host,
                    "selectors": profile_selectors,
                    "source": profile_source,
                    "updated_at": profile_updated_at,
                    "catalog": catalog_profile,
                }
            if method == "POST":
                data = body()
                profile_selectors_in = data.get("selectors")
                if not isinstance(profile_selectors_in, dict):
                    raise ApiError(
                        400, "selectors is required and must be an object."
                    )
                # ValueError from the store (missing fields after catalog
                # merge, empty lists, non-strings) maps to 400 in _route.
                stored_result = store.set_site_profile(
                    profile_host,
                    profile_selectors_in,
                    source=_str(data, "source") or "teach",
                )
                return 200, stored_result
            if method == "DELETE":
                return 200, {"deleted": store.delete_site_profile(profile_host)}
            raise ApiError(405, "Method not allowed.")

        # Search and memory packs
        if head == ["search"]:
            if method != "GET":
                raise ApiError(405, "Method not allowed.")
            search_query = _query_value(query, "q") or _query_value(query, "query")
            search_limit = _int_query(query, "limit", 20)
            return 200, {
                "results": store.search_messages(search_query, limit=search_limit)
            }
        if head == ["memory", "pins"]:
            if method != "POST":
                raise ApiError(405, "Method not allowed.")
            data = body()
            pin_message_id = _opt_int(data.get("message_id"))
            if pin_message_id is None:
                raise ApiError(400, "message_id is required.")
            return 201, store.pin_message(
                pin_message_id, _str(data, "pack_name")
            )
        if len(head) == 3 and head[:2] == ["memory", "pins"]:
            if method != "DELETE":
                raise ApiError(405, "Method not allowed.")
            unpin_id = _opt_int(head[2])
            if unpin_id is None:
                raise ApiError(400, "Expected a number for message id.")
            return 200, {"deleted": store.unpin_message(unpin_id)}
        if head == ["memory", "packs"]:
            if method != "GET":
                raise ApiError(405, "Method not allowed.")
            return 200, {"packs": store.list_memory_packs()}
        if len(head) == 3 and head[:2] == ["memory", "packs"]:
            pack_name_value = unquote(head[2]).strip()
            if method == "GET":
                pack = store.get_memory_pack(pack_name_value)
                if pack is None:
                    raise ApiError(404, "Memory pack not found.")
                return 200, pack
            if method == "DELETE":
                return 200, {"deleted": store.delete_memory_pack(pack_name_value)}
            raise ApiError(405, "Method not allowed.")

        if head == ["dashboard"] and method == "GET":
            return 200, store.dashboard()

        raise ApiError(404, "No such endpoint.")

    def _tunnel_manager(self) -> object:
        manager = getattr(self.server, "tunnel_manager", None)
        if manager is None:
            raise ApiError(503, "tunnel_unavailable")
        return manager

    def _channel_send(self, provider: str, data: dict) -> tuple[int, object]:
        store = self.server.store
        sender = _str(data, "sender").strip()
        prompt = _str(data, "prompt")
        if not sender:
            raise ApiError(400, "Channel sender is required.")
        if not prompt.strip():
            raise ApiError(400, "Channel prompt is required.")
        model = _str(data, "model") or None
        conversation_id = _opt_int(data.get("conversation_id"))
        approval_id = _opt_int(data.get("approval_id"))
        action = f"api_send:{provider}"

        approved = False
        if approval_id is not None:
            existing = store.get_approval(approval_id)
            if (
                existing is not None
                and existing.get("status") == "approved"
                and existing.get("action") == action
            ):
                approved = True
        if not approved:
            approval = store.create_approval(
                action,
                f"Send a prompt via {provider} ({len(prompt)} chars)",
                payload={"provider": provider, "prompt_len": len(prompt), "model": model},
                requested_by=sender,
            )
            return 202, {"approval_required": True, "approval": approval}

        if conversation_id is not None and store.get_conversation(conversation_id) is None:
            raise ApiError(404, "Conversation not found.")
        try:
            result = channels.send_via_provider(provider, prompt, model=model)
        except channels.ChannelNotConfigured as exc:
            raise ApiError(503, str(exc)) from exc
        except channels.ChannelError as exc:
            raise ApiError(502, str(exc)) from exc

        if conversation_id is None:
            conv = store.create_conversation(
                f"API {provider}",
                channel=f"api:{provider}",
                created_by=sender,
            )
            conversation_id = int(conv["id"])
        message = store.add_message(
            conversation_id,
            f"api:{provider}",
            result.text,
            recipient=sender,
            kind="response",
        )
        return 201, {"message": message, "provider": provider, "model": result.model}

    # -- responses -----------------------------------------------------------

    def _json(
        self,
        status: int,
        payload: object,
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", extra_headers)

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

    # -- static --------------------------------------------------------------

    def _static(self, path: str) -> None:
        root = self.server.static_root
        if path in ("/", "/index.html"):
            index = root / "index.html"
            if not index.is_file():
                self._send(200, INDEX_FALLBACK.encode("utf-8"), "text/html; charset=utf-8")
                return
            self._serve_file(index)
            return
        if path.startswith("/static/"):
            relative = path[len("/static/") :]
            if not relative:
                self._json(404, {"error": "Not found."})
                return
            candidate = (root / relative).resolve()
            if not candidate.is_relative_to(root):
                self._json(404, {"error": "Not found."})
                return
            if not candidate.is_file():
                self._json(404, {"error": "Not found."})
                return
            self._serve_file(candidate)
            return
        self._json(404, {"error": "Not found."})

    def _serve_file(self, candidate: Path) -> None:
        body = candidate.read_bytes()
        content_type, _encoding = mimetypes.guess_type(candidate.name)
        self._send(200, body, content_type or "application/octet-stream")


def make_server(
    host: str = "127.0.0.1",
    port: int = DEFAULT_SERVER_PORT,
    db_path: str | Path | None = None,
    token_file: str | Path | None = None,
    store: BridgeStore | None = None,
    token: str | None = None,
    tunnel_manager: object | None = None,
    remote_store: object | None = None,
) -> tuple[BridgeHTTPServer, str]:
    """Create a loopback server. Returns (server, token).

    Token precedence: explicit token argument, then AGENT_BRIDGE_TOKEN,
    then an existing token file, then a newly generated token.
    """
    owned_store = store or BridgeStore(db_path or "agent-bridge.db")
    server = BridgeHTTPServer(
        (str(host), int(port)),
        Handler,
        store=owned_store,
        token=token,
        token_file=token_file,
        tunnel_manager=tunnel_manager,
        remote_store=remote_store,
    )
    return server, server.token


def serve(
    host: str = "127.0.0.1",
    port: int = DEFAULT_SERVER_PORT,
    db_path: str | Path | None = None,
    token_file: str | Path | None = None,
    token: str | None = None,
) -> int:
    server, _token = make_server(
        host=host, port=port, db_path=db_path, token_file=token_file, token=token
    )
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"agent-bridge listening on {url}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nagent-bridge stopped.")
    finally:
        server.server_close()
    return 0


__all__ = [
    "COOKIE_NAME",
    "LOOPBACK_HOSTNAMES",
    "MAX_BODY_BYTES",
    "STATIC_ROOT",
    "TOKEN_HEADER",
    "BridgeHTTPServer",
    "BridgeServer",
    "Handler",
    "make_server",
    "serve",
]
