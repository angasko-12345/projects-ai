"""``WorkerAdapter`` for the local agent-bridge web/assistant relay.

The bridge in ``small-projects/agent-bridge`` is a loopback-only HTTP
relay (port 6767) between coding agents, a browser GUI, a Chrome
companion, and official provider APIs.  This adapter lets AgentOps'
free-tier GUI treat a bridge channel as one more worker slot: a
consumer-chat channel (``consumer:chatgpt`` and friends) receives the
turn as a bridge message for the user to copy/paste manually, and an
official-API channel (``api:openai`` ...) receives it through the
bridge's approval gate.

Hard rules carried over from the bridge itself:

- Loopback only.  A non-loopback base URL is refused before any call.
- Consumer chats stay manual.  This adapter never scrapes a chat page
  or auto-sends into one; it only posts to the bridge, exactly like
  the bridge's own CLI client.
- Official-API sends are approval-gated by the bridge.  A ``202
  approval_required`` answer is reported, never auto-approved: the
  user approves in the bridge GUI, then retries the turn here.
- Flaky wrappers never crash the core app.  Every transport or HTTP
  failure becomes a ``TurnResult`` with an explicit failure kind in
  the status reason: ``rate_limited``, ``auth_expired``, or
  ``selector_broken`` (unreachable bridge, missing conversation or
  channel, provider failure).  ``send_turn`` does not raise for these.

The transport is injectable for tests: a callable
``(method, path, payload, use_token) -> (status, body)`` that returns
HTTP error statuses instead of raising and raises
:class:`BridgeTransportError` only when no HTTP answer exists at all.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

from ..failure import (
    DEFAULT_USAGE_LIMIT_PATTERNS,
    match_usage_limit,
    parse_retry_after_seconds,
)
from ..logging import redact_text
from ..worker_adapter import (
    TurnResult,
    WorkerState,
    WorkerStatus,
    WorkerTurn,
)

DEFAULT_BASE_URL = "http://127.0.0.1:6767"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

RATE_LIMITED = "rate_limited"
AUTH_EXPIRED = "auth_expired"
SELECTOR_BROKEN = "selector_broken"
APPROVAL_REQUIRED = "approval_required"

Transport = Callable[[str, str, "dict[str, object] | None", bool], "tuple[int, dict]"]


class BridgeTransportError(RuntimeError):
    """No HTTP answer exists (unreachable bridge, non-JSON reply, ...)."""


class _LoopbackRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to another loopback http(s) URL.

    The configured base URL is loopback-checked, but a redirecting
    loopback endpoint must not be able to bounce a prompt-bearing POST
    (or the bridge token header) to a non-loopback origin.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802 - urllib API
        parsed = urllib.parse.urlparse(newurl)
        if (parsed.scheme or "").lower() not in {"http", "https"}:
            return None
        if (parsed.hostname or "").lower() not in LOOPBACK_HOSTS:
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _urllib_transport(base_url: str, token: str | None, timeout: float) -> Transport:
    opener = urllib.request.build_opener(_LoopbackRedirectHandler())

    def transport(method, path, payload, use_token):
        headers = {"Accept": "application/json"}
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if use_token and token:
            headers["X-Agent-Bridge-Token"] = token
        request = urllib.request.Request(
            f"{base_url}{path}", data=data, headers=headers, method=method
        )
        try:
            with opener.open(request, timeout=timeout) as response:
                raw = response.read()
                status = response.status
        except urllib.error.HTTPError as error:
            raw = error.read()
            error.close()
            status = error.code
            if 300 <= status < 400:
                raise BridgeTransportError(
                    "refusing an unfollowable redirect from the bridge"
                ) from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise BridgeTransportError(
                f"could not reach agent-bridge at {base_url}: {error}"
            ) from error
        if not raw:
            return status, {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as error:
            raise BridgeTransportError("agent-bridge returned a non-JSON response") from error
        return status, parsed if isinstance(parsed, dict) else {"value": parsed}

    return transport


def _resolve_token(token: str | None, token_file: str | Path | None) -> str | None:
    if token:
        return str(token)
    env_token = os.environ.get("AGENT_BRIDGE_TOKEN", "")
    if env_token:
        return env_token
    candidates = [
        Path(token_file) if token_file is not None else None,
        Path(os.environ["AGENT_BRIDGE_TOKEN_FILE"]) if os.environ.get("AGENT_BRIDGE_TOKEN_FILE") else None,
        Path("agent-bridge.db.token"),
    ]
    for path in candidates:
        if path is not None and path.is_file():
            text = path.read_text(encoding="utf-8").strip()
            if text:
                return text
    return None


class WebBridgeAdapter:
    """One bridge channel presented as a free-tier worker."""

    def __init__(
        self,
        name: str = "bridge",
        *,
        channel: str = "consumer:chatgpt",
        base_url: str | None = None,
        token: str | None = None,
        token_file: str | Path | None = None,
        sender: str = "agentops",
        transport: Transport | None = None,
        timeout: float = 10.0,
        clock: Callable[[], float] = time.time,
    ):
        self._name = name
        self._channel = str(channel or "").strip() or "consumer:chatgpt"
        self._base_url = str(
            base_url or os.environ.get("AGENT_BRIDGE_URL") or DEFAULT_BASE_URL
        ).rstrip("/")
        self._sender = sender
        self._transport = transport or _urllib_transport(
            self._base_url, _resolve_token(token, token_file), timeout
        )
        self._clock = clock
        self._conversation_id: int | None = None
        self._cooldown_until: float | None = None
        self._cooldown_reason: str | None = None

    @property
    def name(self) -> str:
        return self._name

    @property
    def channel(self) -> str:
        return self._channel

    # -- status ------------------------------------------------------------
    def _failure(self, kind: str, detail: str, reset_at: float | None = None) -> WorkerStatus:
        state = WorkerState.COOLDOWN if kind == RATE_LIMITED else WorkerState.ERROR
        return WorkerStatus(
            self._name, state, reason=f"{kind}: {detail}", reset_at=reset_at
        )

    def _loopback_ok(self) -> bool:
        parsed = urllib.parse.urlparse(self._base_url)
        if (parsed.scheme or "").lower() not in {"http", "https"}:
            return False
        return (parsed.hostname or "").lower() in LOOPBACK_HOSTS

    def get_status(self) -> WorkerStatus:
        if self._cooldown_until is not None and self._clock() < self._cooldown_until:
            return WorkerStatus(
                self._name,
                WorkerState.COOLDOWN,
                reason=self._cooldown_reason or RATE_LIMITED,
                reset_at=self._cooldown_until,
            )
        if not self._loopback_ok():
            return self._failure(
                SELECTOR_BROKEN, f"non-loopback bridge URL refused: {self._base_url}"
            )
        try:
            status, _body = self._transport("GET", "/api/health", None, False)
        except BridgeTransportError as error:
            return self._failure(SELECTOR_BROKEN, str(error))
        if status >= 400:
            return self._failure(SELECTOR_BROKEN, f"bridge health returned HTTP {status}")
        try:
            status, _body = self._transport("GET", "/api/agents", None, True)
        except BridgeTransportError as error:
            return self._failure(SELECTOR_BROKEN, str(error))
        if status in (401, 403):
            return self._failure(
                AUTH_EXPIRED, "bridge token rejected; refresh it in the bridge GUI"
            )
        if status >= 400:
            return self._failure(SELECTOR_BROKEN, f"listing bridge agents returned HTTP {status}")
        return WorkerStatus(self._name, WorkerState.READY)

    def cancel(self) -> bool:
        # A posted bridge message / approved API call cannot be recalled.
        return False

    # -- turns ---------------------------------------------------------------
    def _call(self, method, path, payload, use_token=True):
        return self._transport(method, path, payload, use_token)

    def _result_for(self, status: WorkerStatus, detail: str) -> TurnResult:
        return TurnResult(
            worker=self._name,
            succeeded=False,
            status=status,
            error=detail,
        )

    def _map_http_error(self, status_code: int, body: dict, what: str) -> TurnResult:
        detail = str(body.get("error") or body.get("message") or f"HTTP {status_code}")
        detail = redact_text(detail)
        if status_code in (401, 403):
            return self._result_for(
                self._failure(AUTH_EXPIRED, detail), f"{AUTH_EXPIRED}: {detail}"
            )
        if status_code == 429 or match_usage_limit(detail, DEFAULT_USAGE_LIMIT_PATTERNS):
            wait = parse_retry_after_seconds(detail)
            reset_at = (self._clock() + wait) if wait else None
            self._cooldown_until = reset_at
            self._cooldown_reason = f"{RATE_LIMITED}: {detail}"
            return self._result_for(
                self._failure(RATE_LIMITED, detail, reset_at=reset_at),
                f"{RATE_LIMITED}: {detail}",
            )
        kind = SELECTOR_BROKEN
        return self._result_for(
            self._failure(kind, f"{what} failed: {detail}"),
            f"{kind}: {what} failed: {detail}",
        )

    def send_turn(self, turn: WorkerTurn) -> TurnResult:
        status = self.get_status()
        if status.state is not WorkerState.READY:
            return self._result_for(status, status.reason or status.state.value)
        prompt = turn.effective_prompt()
        try:
            return self._send(prompt, turn)
        except BridgeTransportError as error:
            failure = self._failure(SELECTOR_BROKEN, str(error))
            return self._result_for(failure, failure.reason or str(error))

    def _send(self, prompt: str, turn: WorkerTurn) -> TurnResult:
        # Register/heartbeat so the bridge GUI shows this worker rostered.
        for method, path, payload in (
            (
                "POST",
                "/api/agents",
                {
                    "name": self._sender,
                    "kind": "agent",
                    "capabilities": ["coding"],
                    "cwd": Path(turn.working_directory).as_posix(),
                },
            ),
            (
                "POST",
                f"/api/agents/{urllib.parse.quote(self._sender, safe='')}/heartbeat",
                {},
            ),
        ):
            code, body = self._call(method, path, payload)
            if code in (401, 403):
                return self._map_http_error(code, body, "registering with the bridge")
            # Other register hiccups are non-fatal: the send below is the
            # authoritative answer and maps its own errors precisely.
        if self._channel.startswith("api:"):
            return self._send_api(prompt)
        return self._send_consumer(prompt, turn)

    def _send_consumer(self, prompt: str, turn: WorkerTurn) -> TurnResult:
        if self._conversation_id is None:
            title = f"AgentOps handoff {turn.task_id or self._name}"
            code, body = self._call(
                "POST",
                "/api/conversations",
                {"title": title, "channel": self._channel, "created_by": self._sender},
            )
            if code >= 400:
                return self._map_http_error(code, body, "creating a bridge conversation")
            conv_id = body.get("id")
            if not isinstance(conv_id, int):
                failure = self._failure(
                    SELECTOR_BROKEN, "bridge conversation reply carried no id"
                )
                return self._result_for(failure, failure.reason or "")
            self._conversation_id = conv_id
        code, body = self._call(
            "POST",
            f"/api/conversations/{self._conversation_id}/messages",
            {"sender": self._sender, "body": prompt, "kind": "question"},
        )
        if code >= 400:
            if code == 404:
                self._conversation_id = None  # stale: recreate next turn
            return self._map_http_error(code, body, "posting to the bridge")
        return TurnResult(
            worker=self._name,
            succeeded=True,
            status=WorkerStatus(self._name, WorkerState.READY),
            output=(
                f"Queued in Agent Bridge conversation {self._conversation_id} "
                f"(channel {self._channel}). Paste it into the chat yourself; "
                "replies land back in the bridge."
            ),
        )

    def _send_api(self, prompt: str) -> TurnResult:
        provider = self._channel[4:]
        payload: dict[str, object] = {"sender": self._sender, "prompt": prompt}
        if self._conversation_id is not None:
            payload["conversation_id"] = self._conversation_id
        code, body = self._call(
            "POST",
            f"/api/channels/{urllib.parse.quote(provider, safe='')}/send",
            payload,
        )
        if code == 202 and body.get("approval_required"):
            approval = body.get("approval") if isinstance(body.get("approval"), dict) else {}
            approval_id = approval.get("id", "?") if approval else "?"
            detail = (
                f"{APPROVAL_REQUIRED}: approve approval {approval_id} in the "
                "Agent Bridge GUI, then retry this turn"
            )
            return self._result_for(
                WorkerStatus(self._name, WorkerState.ERROR, reason=detail), detail
            )
        if code == 202:
            failure = self._failure(
                SELECTOR_BROKEN, f"{provider} send returned 202 without an approval"
            )
            return self._result_for(failure, failure.reason or "")
        if code >= 400:
            return self._map_http_error(code, body, f"sending via {provider}")
        message = body.get("message") if isinstance(body.get("message"), dict) else {}
        conv_id = message.get("conversation_id") if message else None
        if isinstance(conv_id, int):
            self._conversation_id = conv_id
        text = str(message.get("body") or message.get("text") or "")
        return TurnResult(
            worker=self._name,
            succeeded=True,
            status=WorkerStatus(self._name, WorkerState.READY),
            output=redact_text(text),
        )


__all__ = [
    "AUTH_EXPIRED",
    "APPROVAL_REQUIRED",
    "BridgeTransportError",
    "DEFAULT_BASE_URL",
    "RATE_LIMITED",
    "SELECTOR_BROKEN",
    "Transport",
    "WebBridgeAdapter",
]
