"""Auto-Talk: provider-backed replies for delivered relay messages.

One daemon thread per message id. Provider calls go through
``channels.send_via_provider`` only; keys stay in the server environment.
Failures post a single status message and pause Auto-Talk, never raise.
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any

from . import channels
from .transcript import build_kickoff_prompt, build_transcript_prompt

logger = logging.getLogger(__name__)

_API_PROVIDERS = frozenset({"openai", "anthropic", "gemini"})
_LOCAL_ALIASES = frozenset({"llama.cpp", "llamacpp", "ollama", "local"})

_scheduled_ids: set[int] = set()
_scheduled_lock = threading.Lock()


def resolve_provider(recipient_or_channel: Any) -> str | None:
    """Resolve a recipient, channel, or alias to a provider name, or None.

    A llama slot recipient/channel such as ``"llama:coder"`` resolves to
    ``"llama:coder"``; the slot env vars are read by
    ``channels.send_via_provider(..., slot="coder")`` at send time, so a
    missing slot configuration surfaces as a clear ChannelNotConfigured.
    """
    text = str(recipient_or_channel or "").strip().lower()
    if not text:
        return None
    if text.startswith("llama:"):
        slot = channels.normalize_slot(text[len("llama:") :])
        return f"llama:{slot}" if slot else None
    if text.startswith("api:"):
        provider = text[len("api:") :].strip()
        return provider if provider in _API_PROVIDERS else None
    if text in _LOCAL_ALIASES:
        # Local OpenAI-compatible servers need an explicit base URL.
        if os.environ.get("AGENT_BRIDGE_OPENAI_BASE_URL", "").strip():
            return "openai"
    return None


def should_autoreply(conversation: dict[str, Any] | None) -> bool:
    """True when Auto-Talk is on for the conversation."""
    return bool(conversation and conversation.get("auto_relay"))


def _provider_label(
    provider: str, message: dict[str, Any], conversation: dict[str, Any]
) -> str:
    if provider.startswith("llama:"):
        slot = channels.normalize_slot(provider[len("llama:") :])
        if slot:
            return f"llama:{slot}"
    if provider == "openai":
        for value in (message.get("recipient"), conversation.get("channel")):
            if str(value or "").strip().lower() in _LOCAL_ALIASES:
                return "llama.cpp"
    return provider


def _build_prompt(store: Any, conversation_id: int, label: str) -> str:
    messages = store.list_messages(int(conversation_id), limit=1000)
    recent = messages[-20:]
    return build_transcript_prompt(recent, label)


def _safe_error(error: BaseException) -> str:
    text = " ".join(str(error).split())
    return text[:300] or "provider call failed"


def _run_autoreply(
    store: Any,
    message: dict[str, Any],
    conversation: dict[str, Any],
    provider: str,
) -> None:
    try:
        conversation_id = int(message["conversation_id"])
    except (KeyError, TypeError, ValueError):
        logger.warning("auto reply skipped: message has no conversation_id")
        return
    label = _provider_label(provider, message, conversation)
    try:
        prompt = _build_prompt(store, conversation_id, label)
        if provider.startswith("llama:"):
            slot = channels.normalize_slot(provider[len("llama:") :])
            result = channels.send_via_provider(provider, prompt, slot=slot)
        else:
            result = channels.send_via_provider(provider, prompt)
        reply_text = str(getattr(result, "text", "") or "")
        if not reply_text.strip():
            _post_failure(store, conversation_id, "provider returned an empty response")
            return
        store.add_message(
            conversation_id,
            sender=label,
            body=reply_text,
            recipient=None,
            kind="response",
        )
    except channels.ChannelError as error:
        _post_failure(store, conversation_id, _safe_error(error))
    except Exception as error:  # noqa: BLE001 - the thread must never raise
        _post_failure(store, conversation_id, _safe_error(error))


def _post_failure(store: Any, conversation_id: int, detail: str) -> None:
    try:
        store.add_message(
            conversation_id,
            sender="system",
            body=f"Auto reply failed: {detail}",
            kind="status",
        )
    except Exception:  # noqa: BLE001 - a broken store cannot kill the app
        logger.warning("auto reply failure status could not be posted", exc_info=True)
    try:
        store.set_conversation_auto(conversation_id, auto_relay=False)
    except Exception:  # noqa: BLE001 - pausing is attempted independently
        logger.warning("auto reply failure could not pause conversation", exc_info=True)


def schedule_autoreply(
    store: Any,
    message: dict[str, Any],
    conversation: dict[str, Any],
    provider: str,
) -> threading.Thread | None:
    """Start one daemon reply thread per message id. Returns None if duplicate."""
    provider_name = str(provider or "").strip().lower()
    if not provider_name:
        return None
    message_id = int(message["id"])
    with _scheduled_lock:
        if message_id in _scheduled_ids:
            return None
        _scheduled_ids.add(message_id)
    def _runner() -> None:
        try:
            _run_autoreply(store, message, conversation, provider_name)
        finally:
            with _scheduled_lock:
                _scheduled_ids.discard(message_id)

    thread = threading.Thread(
        target=_runner,
        name=f"auto-talk-{message_id}",
        daemon=True,
    )
    thread.start()
    return thread


__all__ = [
    "build_kickoff_prompt",
    "resolve_provider",
    "schedule_autoreply",
    "should_autoreply",
]
