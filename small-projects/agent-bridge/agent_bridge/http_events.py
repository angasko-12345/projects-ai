"""SSE stream, pairing endpoints, and mutation-event mapping for the bridge HTTP server.

Extracted from server.py; functions take the active Handler instance and
delegate back to its helpers (_json, _auth_flags, _read_json, _send) so
request handling behavior is unchanged. ApiError, SECURITY_HEADERS, and
the pairing constants live here now; server.py imports them back.
"""

from __future__ import annotations

import hmac
import json
import logging
import queue
import secrets
import time
from typing import Any
from urllib.parse import unquote

from .events import get_event_bus

logger = logging.getLogger(__name__)

PAIRING_TTL_SECONDS = 120
PAIRING_FAILURE_WINDOW_SECONDS = 60
PAIRING_MAX_FAILURES = 5
PAIRING_BLOCK_SECONDS = 60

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


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = int(status)
        self.message = message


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


def handle_pairing_arm(handler: Any, method: str) -> None:
    if method != "POST":
        handler._json(405, {"error": "Method not allowed."})
        return
    cookie_ok, header_ok = handler._auth_flags()
    if cookie_ok:
        pass
    elif header_ok:
        # Header-only callers may not arm pairing: arming reveals a code
        # that exchanges for the token, so cookie (GUI) proof is required.
        handler._json(403, {"error": "This endpoint requires the session cookie."})
        return
    else:
        handler._json(401, {"error": "Missing or wrong bridge token."})
        return
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        length = 0
    if length > 0:
        try:
            handler._read_json()
        except ApiError as exc:
            handler._json(exc.status, {"error": exc.message})
            return
    server = handler.server
    now = time.time()
    code = secrets.token_urlsafe(24)
    with server.pairing_lock:
        expired = [value for value, expiry in server.pairing_codes.items() if expiry <= now]
        for value in expired:
            del server.pairing_codes[value]
        # Single active code at a time: arming again replaces the old one.
        server.pairing_codes.clear()
        server.pairing_codes[code] = now + PAIRING_TTL_SECONDS
    handler._json(200, {"code": code, "expires_in": PAIRING_TTL_SECONDS})


def handle_pairing_redeem(handler: Any, method: str) -> None:
    """Exchange a one-time pairing code for the current bridge token.

    No bridge auth is required because the extension has no token yet.
    This is acceptable only because the server binds loopback only and
    the code is short lived, single use, and rate limited per instance.
    """
    if method != "POST":
        handler._json(405, {"error": "Method not allowed."})
        return
    try:
        payload = handler._read_json()
    except ApiError as exc:
        handler._json(exc.status, {"error": exc.message})
        return
    supplied = payload.get("code")
    supplied_text = "" if supplied is None else str(supplied).strip()
    server = handler.server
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
            handler._json(429, {"error": "too_many_pairing_attempts"})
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
            handler._json(200, {"token": token})
            return
        server.pairing_failures.append(now)
        if len(server.pairing_failures) >= PAIRING_MAX_FAILURES:
            server.pairing_blocked_until = now + PAIRING_BLOCK_SECONDS
        handler._json(401, {"error": "invalid_pairing_code"})


def handle_events(handler: Any, method: str) -> None:
    cookie_ok, header_ok = handler._auth_flags()
    if not (cookie_ok or header_ok):
        handler._json(401, {"error": "Missing or wrong bridge token."})
        return
    if method != "GET":
        handler._json(405, {"error": "Method not allowed."})
        return
    bus = get_event_bus()
    event_queue = bus.subscribe()
    try:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Connection", "keep-alive")
        for name, value in SECURITY_HEADERS:
            handler.send_header(name, value)
        handler.end_headers()
        hello = json.dumps({"type": "hello"}, ensure_ascii=False)
        handler.wfile.write(f"data: {hello}\n\n".encode())
        handler.wfile.flush()
        while True:
            if getattr(handler.server, "_shutdown_event", None) is not None and (
                handler.server._shutdown_event.is_set()
            ):
                return
            try:
                event = event_queue.get(timeout=5)
            except queue.Empty:
                if getattr(handler.server, "_shutdown_event", None) is not None and (
                    handler.server._shutdown_event.is_set()
                ):
                    return
                handler.wfile.write(b": ping\n\n")
                handler.wfile.flush()
                continue
            payload = json.dumps(event, ensure_ascii=False, default=str)
            handler.wfile.write(f"data: {payload}\n\n".encode())
            handler.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
        return
    except OSError:
        return
    finally:
        bus.unsubscribe(event_queue)


def publish_mutation_event(method: str, path: str, status: int, body: object) -> None:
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


__all__ = [
    "PAIRING_BLOCK_SECONDS",
    "PAIRING_FAILURE_WINDOW_SECONDS",
    "PAIRING_MAX_FAILURES",
    "PAIRING_TTL_SECONDS",
    "SECURITY_HEADERS",
    "ApiError",
    "_event_for_mutation",
    "handle_events",
    "handle_pairing_arm",
    "handle_pairing_redeem",
    "publish_mutation_event",
]
