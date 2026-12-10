"""Deterministic routing rules. Leaf module: no I/O imports at all."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

MESSAGE_KINDS = frozenset(
    {
        "message",
        "response",
        "question",
        "proposal",
        "note",
        "status",
        "context",
        "task",
        "approval",
        "system",
        "patch",
    }
)

TASK_STATUSES = frozenset({"open", "in_progress", "blocked", "done", "cancelled"})

TASK_TRANSITIONS: dict[str, frozenset[str]] = {
    "open": frozenset({"in_progress", "blocked", "cancelled", "done"}),
    "in_progress": frozenset({"blocked", "done", "cancelled", "open"}),
    "blocked": frozenset({"open", "in_progress", "cancelled"}),
    "done": frozenset(),
    "cancelled": frozenset(),
}

RELAY_MODES = frozenset({"direct", "pending_approval"})
DEFAULT_RELAY_MODE = "pending_approval"

ROUTING_MODES = frozenset({"round_robin", "mention", "judge", "consensus"})
DEFAULT_ROUTING_MODE = "round_robin"

ROLES = frozenset({"architect", "critic", "coder", "fact_checker", "judge"})


def validate_relay_mode(mode: Any) -> str:
    """Return the normalized relay mode, or raise ValueError."""
    normalized = str(mode or "").strip().lower()
    if normalized not in RELAY_MODES:
        allowed = ", ".join(sorted(RELAY_MODES))
        raise ValueError(f"invalid relay mode {normalized!r}; allowed modes: {allowed}")
    return normalized


def validate_routing_mode(mode: Any) -> str:
    """Return the normalized routing mode, or raise ValueError."""
    normalized = str(mode or "").strip().lower()
    if normalized not in ROUTING_MODES:
        allowed = ", ".join(sorted(ROUTING_MODES))
        raise ValueError(
            f"invalid routing mode {normalized!r}; allowed modes: {allowed}"
        )
    return normalized


def is_done_sentinel(body: Any) -> bool:
    """True when ``body`` is a consensus done vote.

    Matching is case-sensitive: after stripping whitespace and one
    leading ``[Label]: `` speaker prefix (the form stored for group
    broadcasts), the text must start with ``[DONE]``.
    """
    text = str(body or "").strip()
    text = re.sub(r"^\[[^\]\r\n]+\]:[ \t]*", "", text, count=1).strip()
    return text.startswith("[DONE]")


def validate_role(role: Any) -> str | None:
    """Return the normalized role, or None to clear, or raise ValueError."""
    if role is None:
        return None
    normalized = str(role).strip().lower()
    if normalized not in ROLES:
        allowed = ", ".join(sorted(ROLES))
        raise ValueError(f"invalid role {normalized!r}; allowed roles: {allowed}")
    return normalized


def relay_gate(mode: Any, has_to_participant: bool, sender_is_user: bool) -> bool:
    """True when a targeted message must wait for approval before delivery.

    Only a participant-targeted message from a non-user sender under a
    non-direct mode is gated. User-sent and untargeted messages, and any
    targeted message in direct mode, pass immediately.
    """
    normalized = validate_relay_mode(mode)
    return bool(has_to_participant) and normalized != "direct" and not sender_is_user


def auto_turn_decision(
    auto_on: bool,
    used: int,
    max_turns: int,
    has_target: bool,
    sender_is_user: bool,
) -> str:
    """Return how a targeted message should be routed under Auto-Talk.

    ``"deliver"`` is stored with no approval state and spends one turn,
    ``"pend"`` is held for approval, and ``"gate"`` defers to the existing
    relay gate behavior. User-sent and untargeted messages never spend a
    turn, and Auto-Talk only applies while it is on with budget left.
    """
    if not has_target or sender_is_user:
        return "gate"
    if not auto_on:
        return "gate"
    if int(used) < int(max_turns):
        return "deliver"
    return "pend"


def auto_target(members: list[str], sender_participant: str) -> str | None:
    """Return the automatic target for a plain message from a member.

    With exactly two members the target is the other member. With three or
    more the target is the next member after the sender in join order,
    wrapping to the first. Returns None when there are fewer than two
    members or the sender is not a member.
    """
    roster = [str(member).strip() for member in (members or []) if str(member).strip()]
    sender = str(sender_participant or "").strip()
    if not sender or sender not in roster or len(roster) < 2:
        return None
    index = roster.index(sender)
    return roster[(index + 1) % len(roster)]


def next_hub_target(members: list[str], sender_participant: str) -> str | None:
    """Return the mention-mode hub target for a plain message.

    Every sender targets the first member (the hub), except the hub
    itself, which targets the second member when one exists.
    """
    roster = [str(member).strip() for member in (members or []) if str(member).strip()]
    if not roster:
        return None
    sender = str(sender_participant or "").strip()
    if sender == roster[0]:
        return roster[1] if len(roster) > 1 else None
    return roster[0]


def mention_target(
    body: Any, members_with_labels: list[tuple[str, str]]
) -> str | None:
    """Return the participant id of the first @label mention in ``body``.

    Matching is case-insensitive and requires a word-boundary-ish end:
    the character after the label must not be alphanumeric or underscore.
    The earliest mention in the body wins; ties prefer the longer label,
    then roster order. Returns None when no label is mentioned.
    """
    text = str(body or "")
    if not text:
        return None
    best: tuple[int, int, int, str] | None = None
    for order, entry in enumerate(members_with_labels or []):
        try:
            participant_id, label = entry
        except (TypeError, ValueError):
            continue
        participant = str(participant_id or "").strip()
        label_text = str(label or "").strip()
        if not participant or not label_text:
            continue
        pattern = r"(?<![\w@])@" + re.escape(label_text) + r"(?![A-Za-z0-9_])"
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match is None:
            continue
        candidate = (match.start(), -len(label_text), order, participant)
        if best is None or candidate[:3] < best[:3]:
            best = candidate
    return best[3] if best is not None else None


def _parse_time(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def presence_is_online(
    last_seen_at: Any, now: Any = None, ttl_seconds: int = 90
) -> bool:
    """True when ``last_seen_at`` is within ``ttl_seconds`` of ``now``."""
    seen = _parse_time(last_seen_at)
    if seen is None:
        return False
    current = _parse_time(now) if now is not None else datetime.now(timezone.utc)
    if current is None:
        current = datetime.now(timezone.utc)
    return 0 <= (current - seen).total_seconds() <= int(ttl_seconds)


def validate_message_kind(kind: Any = None) -> str:
    """Return the normalized message kind, or raise ValueError."""
    if kind is None or (isinstance(kind, str) and not kind.strip()):
        return "message"
    normalized = str(kind).strip().lower()
    if normalized not in MESSAGE_KINDS:
        allowed = ", ".join(sorted(MESSAGE_KINDS))
        raise ValueError(f"invalid message kind {normalized!r}; allowed kinds: {allowed}")
    return normalized


def can_transition(current: str, target: str) -> bool:
    return target in TASK_TRANSITIONS.get(current, frozenset())


def validate_task_transition(current: str, target: str) -> bool:
    """Return True for an allowed transition, else raise ValueError."""
    current_text = str(current or "").strip().lower()
    target_text = str(target or "").strip().lower()
    if current_text not in TASK_STATUSES:
        raise ValueError(f"unknown task status {current_text!r}")
    if target_text not in TASK_STATUSES:
        raise ValueError(f"unknown task status {target_text!r}")
    if target_text not in TASK_TRANSITIONS[current_text]:
        raise ValueError(f"task cannot move from {current_text!r} to {target_text!r}")
    return True


def _agent_name(agent: dict) -> str:
    return str(agent.get("name") or "")


def _agent_capabilities(agent: dict) -> set[str]:
    raw = agent.get("capabilities")
    if raw is None:
        return set()
    if isinstance(raw, str):
        text = raw.strip()
        if text.startswith("["):
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = []
            if isinstance(parsed, list):
                return {str(item) for item in parsed}
            return set()
        return {part.strip() for part in text.split(",") if part.strip()}
    if isinstance(raw, (list, tuple, set, frozenset)):
        return {str(item) for item in raw}
    return set()


def _agent_online(agent: dict, now: Any = None, ttl_seconds: int = 90) -> bool:
    if isinstance(agent.get("online"), bool):
        return bool(agent["online"])
    return presence_is_online(agent.get("last_seen_at"), now, ttl_seconds)


def choose_task_assignee(
    agents: Any,
    required_capability: str | None = None,
    explicit: str | None = None,
    now: Any = None,
    ttl_seconds: int = 90,
) -> str | None:
    """Pick an assignee name deterministically, or None when nobody is online.

    Explicit wins only when that agent is present, online, and (when a
    capability is required) declares it. Otherwise the first online agent
    declaring the capability (sorted by name), else the first online agent
    sorted by name, else None.
    """
    roster = [a for a in (agents or []) if isinstance(a, dict) and _agent_name(a)]
    if explicit:
        for agent in roster:
            if _agent_name(agent) == str(explicit):
                if _agent_online(agent, now, ttl_seconds) and (
                    not required_capability
                    or required_capability in _agent_capabilities(agent)
                ):
                    return str(explicit)
                break
    online = [a for a in roster if _agent_online(a, now, ttl_seconds)]
    online.sort(key=_agent_name)
    if required_capability:
        for agent in online:
            if required_capability in _agent_capabilities(agent):
                return _agent_name(agent)
    if online:
        return _agent_name(online[0])
    return None


__all__ = [
    "DEFAULT_RELAY_MODE",
    "DEFAULT_ROUTING_MODE",
    "MESSAGE_KINDS",
    "RELAY_MODES",
    "ROLES",
    "ROUTING_MODES",
    "TASK_STATUSES",
    "TASK_TRANSITIONS",
    "auto_target",
    "auto_turn_decision",
    "can_transition",
    "choose_task_assignee",
    "is_done_sentinel",
    "mention_target",
    "next_hub_target",
    "presence_is_online",
    "relay_gate",
    "validate_message_kind",
    "validate_relay_mode",
    "validate_role",
    "validate_routing_mode",
    "validate_task_transition",
]
