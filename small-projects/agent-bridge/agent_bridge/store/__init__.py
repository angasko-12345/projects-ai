"""SQLite persistence for agent-bridge (sole SQLite owner).

BridgeStore is composed from the mixins in this subpackage; that split is
internal only. The public import path agent_bridge.store.BridgeStore and
every store method keep their original names and behavior.
"""

from __future__ import annotations

from ._base import BridgeStoreBase
from ._helpers import SCHEMA_VERSION
from ._helpers import (
    TAB_PARTICIPANT_RE as TAB_PARTICIPANT_RE,
    _CONVERSATION_COLUMNS as _CONVERSATION_COLUMNS,
    _MESSAGE_COLUMNS as _MESSAGE_COLUMNS,
    _MIGRATIONS as _MIGRATIONS,
    _RELAY_MODE_KEY as _RELAY_MODE_KEY,
    _REMOTE_AUTO_APPROVE_KEY as _REMOTE_AUTO_APPROVE_KEY,
    _REMOTE_ENABLED_KEY as _REMOTE_ENABLED_KEY,
    _REMOTE_TUNNEL_HOST_KEY as _REMOTE_TUNNEL_HOST_KEY,
    _SECRET_KEY_PARTS as _SECRET_KEY_PARTS,
    _UNSET as _UNSET,
    _V1_STATEMENTS as _V1_STATEMENTS,
    _V2_STATEMENTS as _V2_STATEMENTS,
    _V3_STATEMENTS as _V3_STATEMENTS,
    _V4_STATEMENTS as _V4_STATEMENTS,
    _V5_STATEMENTS as _V5_STATEMENTS,
    _V6_STATEMENTS as _V6_STATEMENTS,
    _V7_STATEMENTS as _V7_STATEMENTS,
    _V8_STATEMENTS as _V8_STATEMENTS,
    _clamp_limit as _clamp_limit,
    _coerce_capabilities as _coerce_capabilities,
    _effective_max as _effective_max,
    _fts_match_query as _fts_match_query,
    _parse_json as _parse_json,
    _parse_timestamp as _parse_timestamp,
    _pin_now as _pin_now,
    _posix_path as _posix_path,
    _redact as _redact,
    _sanitize_display_label as _sanitize_display_label,
    _search_limit as _search_limit,
    _utc_now as _utc_now,
    logger as logger,
)
from .agents import AgentMixin
from .approvals import ApprovalMixin
from .conversations import ConversationMixin
from .memory import MemoryMixin
from .messages import MessageMixin
from .tasks import TaskMixin


class BridgeStore(
    BridgeStoreBase,
    AgentMixin,
    ConversationMixin,
    MessageMixin,
    TaskMixin,
    ApprovalMixin,
    MemoryMixin,
):
    """SQLite persistence for agents, projects, conversations, and more."""


__all__ = ["SCHEMA_VERSION", "BridgeStore"]
