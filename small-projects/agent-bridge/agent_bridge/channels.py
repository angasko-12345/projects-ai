"""Official provider API adapters only. Never browser cookies or scraping.

The Gemini adapter targets the Interactions API shape
``POST /v1beta/interactions`` with ``{model, input}``. That shape may evolve,
so response parsing here is deliberately defensive and best effort.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

Transport = Callable[[str, str, dict[str, str], bytes, float], tuple[int, bytes]]

_MAX_ERROR_BODY = 500
_MAX_RESPONSE_BYTES = 2_000_000


class ChannelError(RuntimeError):
    """A provider call failed."""


class ChannelNotConfigured(ChannelError):
    """A provider key or model is missing, so no network call was made."""


@dataclass(frozen=True, slots=True)
class ChannelResult:
    text: str
    provider: str
    model: str
    raw_status: int


def _default_transport(
    method: str, url: str, headers: dict[str, str], body: bytes, timeout: float
) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), response.read(_MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:
        try:
            return int(error.code), error.read(_MAX_RESPONSE_BYTES + 1)
        finally:
            error.close()
    except urllib.error.URLError as error:
        raise ChannelError(f"network error calling provider: {error.reason}") from error


def _truncate(text: str) -> str:
    return text[:_MAX_ERROR_BODY]


def _texts_from_output(data: Any) -> str:
    """Best effort text extraction from common provider output shapes."""
    if isinstance(data, dict):
        direct = data.get("output_text")
        if isinstance(direct, str) and direct.strip():
            return direct
        chunks: list[str] = []
        for key in ("output", "content", "choices"):
            value = data.get(key)
            if isinstance(value, list):
                for item in value:
                    chunks.append(_texts_from_output(item))
            elif isinstance(value, (dict, str)):
                chunks.append(_texts_from_output(value))
        text = data.get("text")
        if isinstance(text, str):
            chunks.append(text)
        return "".join(chunks)
    if isinstance(data, list):
        return "".join(_texts_from_output(item) for item in data)
    if isinstance(data, str):
        return data
    return ""


def _chat_completions_text(data: Any) -> str:
    if not isinstance(data, dict):
        return ""
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return ""
    first = choices[0]
    message = first.get("message")
    if isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts: list[str] = []
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    parts.append(part["text"])
                elif isinstance(part, str):
                    parts.append(part)
            return "".join(parts)
    text = first.get("text")
    return text if isinstance(text, str) else ""


_SLOT_RE = re.compile(r"^[a-z0-9_]+$")


def normalize_slot(slot: Any) -> str | None:
    """Normalize a llama slot name to lower snake, or None when invalid."""
    text = str(slot or "").strip().lower()
    return text if text and _SLOT_RE.match(text) else None


def resolve_slot_base_url(slot: str) -> tuple[str | None, str | None, str | None]:
    """Resolve ``(base_url, model, wire_api)`` for a llama slot from env.

    Reads ``AGENT_BRIDGE_LLAMA_<SLOT>_BASE_URL`` / ``_MODEL`` / ``_WIRE_API``
    (and an optional ``_API_KEY`` is handled by the sender, not here) at
    call time. Missing values come back as None so callers can report the
    exact missing env var.
    """
    normalized = normalize_slot(slot)
    if normalized is None:
        raise ChannelNotConfigured(
            f"llama slot {str(slot or '').strip()!r} is not configured: "
            "slot must be lower snake case (for example 'coder')"
        )
    upper = normalized.upper()
    prefix = f"AGENT_BRIDGE_LLAMA_{upper}"
    base = os.environ.get(f"{prefix}_BASE_URL", "").strip().rstrip("/") or None
    model = os.environ.get(f"{prefix}_MODEL", "").strip() or None
    wire = os.environ.get(f"{prefix}_WIRE_API", "").strip().lower() or None
    return base, model, wire


def _extract_text(
    provider: str, data: Any, raw_text: str, wire_api: str | None = None
) -> str:
    if provider == "openai" and wire_api == "chat_completions":
        parsed_text = _chat_completions_text(data)
        if parsed_text.strip():
            return parsed_text
        return _truncate(raw_text)
    if provider == "anthropic" and isinstance(data, dict):
        parts: list[str] = []
        content = data.get("content")
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    parts.append(item["text"])
        if parts:
            return "".join(parts)
    extracted = _texts_from_output(data)
    if extracted.strip():
        return extracted
    return _truncate(raw_text)


def send_via_provider(
    provider: str,
    prompt: str,
    model: str | None = None,
    transport: Transport | None = None,
    timeout: float = 30,
    base_url: str | None = None,
    wire_api: str | None = None,
    slot: str | None = None,
) -> ChannelResult:
    """Send ``prompt`` through an official provider API. Env keys stay server-side.

    For provider "openai", base_url and wire_api also accept local
    OpenAI-compatible servers (llama.cpp llama-server, Ollama): resolution
    is argument, then AGENT_BRIDGE_OPENAI_BASE_URL /
    AGENT_BRIDGE_OPENAI_WIRE_API, then the cloud default.

    A llama slot (``slot="coder"`` or provider ``"llama:coder"``) reads
    AGENT_BRIDGE_LLAMA_<SLOT>_BASE_URL / _MODEL / _WIRE_API at call time
    and talks the OpenAI-compatible wire format to that base URL.
    """
    name = str(provider or "").strip().lower()
    prompt_text = str(prompt or "")
    if not prompt_text.strip():
        raise ChannelError("prompt is required")
    parsed_slot: str | None = None
    if slot is not None:
        parsed_slot = normalize_slot(slot)
        if parsed_slot is None:
            raise ChannelNotConfigured(
                f"llama slot {str(slot).strip()!r} is not configured: "
                "slot must be lower snake case (for example 'coder')"
            )
    elif name.startswith("llama:"):
        parsed_slot = normalize_slot(name[len("llama:") :])
    slot_active = parsed_slot is not None and (
        slot is not None or name.startswith("llama:") or name == "llama"
    )
    provider_label = name
    extract_provider = name
    openai_wire: str | None = None
    if slot_active:
        slot_name = str(parsed_slot)
        slot_upper = slot_name.upper()
        slot_prefix = f"AGENT_BRIDGE_LLAMA_{slot_upper}"
        slot_base, slot_model, slot_wire = resolve_slot_base_url(slot_name)
        wire = str(wire_api or slot_wire or "chat_completions").strip().lower()
        if wire not in ("responses", "chat_completions"):
            raise ChannelError(
                f"llama slot {slot_name!r} is not configured: unsupported "
                f"wire_api {wire!r} (expected 'responses' or 'chat_completions')"
            )
        openai_wire = wire
        base = str(base_url or "").strip().rstrip("/") or slot_base
        if not base:
            raise ChannelNotConfigured(
                f"llama slot {slot_name!r} is not configured: "
                f"{slot_prefix}_BASE_URL is missing"
            )
        resolved_model = model or slot_model or ""
        if not resolved_model:
            raise ChannelNotConfigured(
                f"llama slot {slot_name!r} is not configured: "
                f"{slot_prefix}_MODEL is missing (or model argument)"
            )
        key = os.environ.get(f"{slot_prefix}_API_KEY", "").strip()
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        if wire == "chat_completions":
            url = f"{base}/chat/completions"
            body_obj: dict[str, Any] = {
                "model": resolved_model,
                "messages": [{"role": "user", "content": prompt_text}],
            }
        else:
            url = f"{base}/responses"
            body_obj = {"model": resolved_model, "input": prompt_text}
        provider_label = (
            f"llama:{slot_name}" if name.startswith("llama") else name
        )
        extract_provider = "openai"
    elif name == "openai":
        wire = str(
            wire_api or os.environ.get("AGENT_BRIDGE_OPENAI_WIRE_API") or "responses"
        ).strip().lower()
        if wire not in ("responses", "chat_completions"):
            raise ChannelError(
                "openai is not configured: unsupported wire_api "
                f"{wire!r} (expected 'responses' or 'chat_completions')"
            )
        openai_wire = wire
        base = str(
            base_url
            or os.environ.get("AGENT_BRIDGE_OPENAI_BASE_URL")
            or "https://api.openai.com/v1"
        ).strip().rstrip("/")
        hostname = (urllib.parse.urlsplit(base).hostname or "").lower()
        is_loopback = hostname in {"127.0.0.1", "localhost", "::1"}
        key = os.environ.get("OPENAI_API_KEY", "")
        resolved_model = model or os.environ.get("AGENT_BRIDGE_OPENAI_MODEL", "")
        if not key and not is_loopback:
            raise ChannelNotConfigured("openai is not configured: OPENAI_API_KEY is missing")
        if not resolved_model:
            raise ChannelNotConfigured(
                "openai is not configured: model is missing "
                "(AGENT_BRIDGE_OPENAI_MODEL or model argument)"
            )
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        if wire == "chat_completions":
            url = f"{base}/chat/completions"
            body_obj: dict[str, Any] = {
                "model": resolved_model,
                "messages": [{"role": "user", "content": prompt_text}],
            }
        else:
            url = f"{base}/responses"
            body_obj = {"model": resolved_model, "input": prompt_text}
    elif name == "anthropic":
        key = os.environ.get("ANTHROPIC_API_KEY", "")
        resolved_model = model or os.environ.get("AGENT_BRIDGE_ANTHROPIC_MODEL", "")
        if not key:
            raise ChannelNotConfigured(
                "anthropic is not configured: ANTHROPIC_API_KEY is missing"
            )
        if not resolved_model:
            raise ChannelNotConfigured(
                "anthropic is not configured: model is missing "
                "(AGENT_BRIDGE_ANTHROPIC_MODEL or model argument)"
            )
        url = "https://api.anthropic.com/v1/messages"
        headers = {
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        body_obj = {
            "model": resolved_model,
            "max_tokens": 1024,
            "messages": [{"role": "user", "content": prompt_text}],
        }
    elif name == "gemini":
        key = os.environ.get("GEMINI_API_KEY", "")
        resolved_model = model or os.environ.get("AGENT_BRIDGE_GEMINI_MODEL", "")
        if not key:
            raise ChannelNotConfigured("gemini is not configured: GEMINI_API_KEY is missing")
        if not resolved_model:
            raise ChannelNotConfigured(
                "gemini is not configured: model is missing "
                "(AGENT_BRIDGE_GEMINI_MODEL or model argument)"
            )
        url = "https://generativelanguage.googleapis.com/v1beta/interactions"
        headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
        body_obj = {"model": resolved_model, "input": prompt_text}
    else:
        raise ChannelError(f"unsupported provider {name!r}")

    body_bytes = json.dumps(body_obj).encode("utf-8")
    sender = transport or _default_transport
    try:
        status, response_bytes = sender("POST", url, headers, body_bytes, timeout)
    except ChannelError:
        raise
    except Exception as error:  # noqa: BLE001 - transport failures become ChannelError
        raise ChannelError(f"{provider_label} request failed: {error}") from error

    if response_bytes and len(response_bytes) > _MAX_RESPONSE_BYTES:
        raise ChannelError(f"{provider_label} response exceeded the size limit")
    raw_text = response_bytes.decode("utf-8", errors="replace") if response_bytes else ""
    if not 200 <= int(status) < 300:
        # Never include headers or keys here; the provider body is truncated.
        raise ChannelError(
            f"{provider_label} request failed with status {int(status)}: "
            f"{_truncate(raw_text)}"
        )
    try:
        parsed: Any = json.loads(raw_text) if raw_text else {}
    except ValueError:
        parsed = {}
    text = _extract_text(extract_provider, parsed, raw_text, wire_api=openai_wire)
    return ChannelResult(
        text=text,
        provider=provider_label,
        model=str(resolved_model),
        raw_status=int(status),
    )


__all__ = [
    "ChannelError",
    "ChannelNotConfigured",
    "ChannelResult",
    "normalize_slot",
    "resolve_slot_base_url",
    "send_via_provider",
]
