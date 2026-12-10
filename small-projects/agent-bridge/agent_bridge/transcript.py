"""Pure prompt and transcript builders for Auto-Talk.

Leaf module: no I/O. Callers fetch messages from the store and pass plain
dicts in; these helpers only format strings.
"""

from __future__ import annotations

from typing import Any

from .constants import DEFAULT_MAX_TURNS

_INSTRUCTION = (
    "Reply as {label} in a multi-agent chat. "
    "Answer the last message directly and briefly."
)


def format_transcript(messages: Any) -> str:
    """Format message dicts as ``sender: body`` lines, in order."""
    return "\n".join(f"{item['sender']}: {item['body']}" for item in messages)


def build_transcript_prompt(messages: Any, label: str) -> str:
    """Build the Auto-Talk reply prompt from already-fetched messages."""
    transcript = format_transcript(messages)
    instruction = _INSTRUCTION.format(label=label)
    return f"{instruction}\n\n{transcript}"


def build_kickoff_prompt(conversation: dict[str, Any]) -> str:
    """Return a copy-pasteable plain-text kickoff for an agent."""
    conversation_id = int(conversation["id"])
    channel = str(conversation.get("channel") or "shared")
    title = str(conversation.get("title") or "")
    max_turns = int(conversation.get("max_turns") or DEFAULT_MAX_TURNS)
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
    routing_mode = str(conversation.get("routing_mode") or "round_robin")
    participants = conversation.get("participants") or []
    if participants:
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
    if routing_mode == "consensus":
        lines.append(
            "Reply normally; end your message with [DONE] when you "
            "have nothing more to add."
        )
    return "\n".join(lines)


__all__ = [
    "build_kickoff_prompt",
    "build_transcript_prompt",
    "format_transcript",
]
