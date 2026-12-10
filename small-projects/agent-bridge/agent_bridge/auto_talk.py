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

logger = logging.getLogger(__name__)

_API_PROVIDERS = frozenset({"openai", "anthropic", "gemini"})
_LOCAL_ALIASES = frozenset({"llama.cpp", "llamacpp", "ollama", "local"})

_scheduled_ids: set[int] = set()
_scheduled_lock = threading.Lock()

_INSTRUCTION = (
    "Reply as {label} in a multi-agent chat. "
    "Answer the last message directly and briefly."
)


def resolve_provider(recipient_or_channel: Any) -> str | None:
    """Resolve a recipient, channel, or alias to a provider name, or None."""
    text = str(recipient_or_channel or "").strip().lower()
    if not text:
        return None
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
    if provider == "openai":
        for value in (message.get("recipient"), conversation.get("channel")):
            if str(value or "").strip().lower() in _LOCAL_ALIASES:
                return "llama.cpp"
    return provider


def _build_prompt(store: Any, conversation_id: int, label: str) -> str:
    messages = store.list_messages(int(conversation_id), limit=1000)
    recent = messages[-20:]
    transcript = "\n".join(f"{item['sender']}: {item['body']}" for item in recent)
    instruction = _INSTRUCTION.format(label=label)
    return f"{instruction}\n\n{transcript}"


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


def build_kickoff_prompt(conversation: dict[str, Any]) -> str:
    """Return a copy-pasteable plain-text kickoff for an agent."""
    conversation_id = int(conversation["id"])
    channel = str(conversation.get("channel") or "shared")
    title = str(conversation.get("title") or "")
    max_turns = int(conversation.get("max_turns") or 5)
    lines = [
        f"Conversation {conversation_id} kickoff.",
        f"Read the thread first with bridge_read_messages for conversation "
        f"{conversation_id}.",
        f"Then loop: use bridge_send_message with conversation {conversation_id} "
        f"and bridge_wait_for_message with participant {channel}.",
        f"Stop when auto_relay turns off or after {max_turns} turns.",
        f"Echo the conversation id {conversation_id} in your messages.",
        f"Channel: {channel}",
        f"Title: {title}",
        f"Max turns: {max_turns}",
    ]
    participants = conversation.get("participants") or []
    if participants:
        routing_mode = str(conversation.get("routing_mode") or "round_robin")
        lines.append(f"Routing mode: {routing_mode}")
        judge_participant = conversation.get("judge_participant")
        if judge_participant:
            lines.append(f"Judge participant: {judge_participant}")
        member_parts: list[str] = []
        for entry in participants:
            if not isinstance(entry, dict):
                continue
            label = str(
                entry.get("display_label")
                or entry.get("participant_id")
                or ""
            ).strip()
            if not label:
                continue
            role_value = entry.get("role")
            if role_value:
                member_parts.append(f"{label} ({role_value})")
            else:
                member_parts.append(label)
        if member_parts:
            lines.append(f"Members: {', '.join(member_parts)}")
    return "\n".join(lines)


__all__ = [
    "build_kickoff_prompt",
    "resolve_provider",
    "schedule_autoreply",
    "should_autoreply",
]
