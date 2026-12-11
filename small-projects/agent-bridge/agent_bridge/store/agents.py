"""BridgeStore agents mixin: Agent registration, heartbeats, and conversation membership."""

from __future__ import annotations

import json
import sqlite3
from typing import Any
from .. import routing
from ._helpers import (
    TAB_PARTICIPANT_RE,
    _posix_path,
    _utc_now,
    _sanitize_display_label,
    _coerce_capabilities,
)

class AgentMixin:

    def register_agent(
        self,
        name: str,
        kind: str = "agent",
        capabilities: Any = None,
        metadata: Any = None,
        participant_id: str | None = None,
        display_label: str | None = None,
        role: str | None = None,
        cwd: str | None = None,
        branch: str | None = None,
    ) -> dict[str, Any]:
        name = str(name or "").strip()
        if not name:
            raise ValueError("agent name is required")
        caps = _coerce_capabilities(capabilities)
        meta = metadata if isinstance(metadata, dict) else ({} if metadata is None else metadata)
        if not isinstance(meta, dict):
            raise ValueError("agent metadata must be an object")
        participant = str(participant_id).strip() if participant_id else name
        display_label = _sanitize_display_label(display_label)
        stored_cwd = _posix_path(cwd) if cwd else None
        now = _utc_now()
        with self._lock:
            try:
                with self._immediate():
                    owner = self.connection.execute(
                        "SELECT name FROM agents WHERE participant_id = ? "
                        "AND name != ?",
                        (participant, name),
                    ).fetchone()
                    if owner is not None:
                        raise ValueError(
                            f"participant_id {participant!r} is already in use"
                        )
                    existing = self.connection.execute(
                        "SELECT name FROM agents WHERE name = ?", (name,)
                    ).fetchone()
                    if existing is None:
                        self.connection.execute(
                            "INSERT INTO agents(name, kind, capabilities, metadata, "
                            "last_seen_at, created_at, participant_id, display_label, "
                            "role, cwd, branch) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                name, str(kind or "agent"), json.dumps(caps),
                                json.dumps(meta), now, now, participant,
                                display_label, role, stored_cwd, branch,
                            ),
                        )
                    else:
                        self.connection.execute(
                            "UPDATE agents SET kind = ?, capabilities = ?, metadata = ?, "
                            "last_seen_at = ?, participant_id = ?, display_label = ?, "
                            "role = ?, cwd = ?, branch = ? WHERE name = ?",
                            (
                                str(kind or "agent"), json.dumps(caps), json.dumps(meta),
                                now, participant, display_label, role, stored_cwd,
                                branch, name,
                            ),
                        )
            except sqlite3.IntegrityError as error:
                raise ValueError(
                    f"participant_id {participant!r} is already in use"
                ) from error
        agent = self.get_agent(name)
        assert agent is not None
        return agent

    def register_tab(
        self,
        participant_id: str,
        label: str | None = None,
        site: str | None = None,
    ) -> dict[str, Any]:
        """Register or update a browser tab participant.

        Idempotent upsert keyed by participant_id: the agent name is the
        participant_id, kind is "browser", display_label is the label (or
        the participant_id when no label is given), and capabilities holds
        the site when one is given.
        """
        participant = str(participant_id or "").strip()
        if not TAB_PARTICIPANT_RE.match(participant):
            raise ValueError(
                "participant_id must match tab:[a-z0-9][a-z0-9-]* "
                f"(got {participant!r})"
            )
        display = str(label).strip() if label and str(label).strip() else participant
        site_text = str(site).strip() if site and str(site).strip() else ""
        capabilities = [site_text] if site_text else []
        return self.register_agent(
            participant,
            kind="browser",
            capabilities=capabilities,
            participant_id=participant,
            display_label=display,
        )

    def get_agent_by_participant(
        self, participant_id: str, now: Any = None
    ) -> dict[str, Any] | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT name, kind, capabilities, metadata, last_seen_at, created_at, "
                "participant_id, display_label, role, cwd, branch "
                "FROM agents WHERE participant_id = ?",
                (str(participant_id),),
            ).fetchone()
        return self._agent_dict(row, now) if row else None

    def heartbeat(self, name: str) -> dict[str, Any]:
        now = _utc_now()
        with self._lock:
            cursor = self.connection.execute(
                "UPDATE agents SET last_seen_at = ? WHERE name = ?", (now, str(name))
            )
            if cursor.rowcount == 0:
                raise KeyError(f"unknown agent {name!r}")
        agent = self.get_agent(str(name))
        assert agent is not None
        return agent

    def get_agent(self, name: str, now: Any = None) -> dict[str, Any] | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT name, kind, capabilities, metadata, last_seen_at, created_at, "
                "participant_id, display_label, role, cwd, branch "
                "FROM agents WHERE name = ?",
                (str(name),),
            ).fetchone()
        return self._agent_dict(row, now) if row else None

    def list_agents(self, now: Any = None) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.connection.execute(
                "SELECT name, kind, capabilities, metadata, last_seen_at, created_at, "
                "participant_id, display_label, role, cwd, branch "
                "FROM agents ORDER BY name"
            ).fetchall()
        return [self._agent_dict(row, now) for row in rows]

    def _list_participants_locked(self, conversation_id: int) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT cp.participant_id AS participant_id, "
            "a.display_label AS display_label, cp.role AS role "
            "FROM conversation_participants cp "
            "LEFT JOIN agents a ON a.participant_id = cp.participant_id "
            "WHERE cp.conversation_id = ? "
            "ORDER BY cp.position ASC, cp.joined_at ASC, cp.participant_id ASC",
            (int(conversation_id),),
        ).fetchall()
        participants: list[dict[str, Any]] = []
        for row in rows:
            participant_id = str(row["participant_id"])
            label = row["display_label"]
            role_value = row["role"]
            participants.append(
                {
                    "participant_id": participant_id,
                    "display_label": str(label) if label else participant_id,
                    "role": str(role_value) if role_value else None,
                }
            )
        return participants

    def list_conversation_participants(
        self, conversation_id: int
    ) -> list[dict[str, Any]]:
        """Return conversation members in join order.

        Each entry is ``{"participant_id": ..., "display_label": ...,
        "role": ...}`` where role is a per-conversation role or None.
        """
        with self._lock:
            return self._list_participants_locked(int(conversation_id))

    def _add_conversation_member_locked(
        self,
        conversation_id: int,
        participant_id: str,
        role: str | None = None,
    ) -> None:
        existing = self.connection.execute(
            "SELECT participant_id FROM conversation_participants "
            "WHERE conversation_id = ? AND participant_id = ?",
            (int(conversation_id), participant_id),
        ).fetchone()
        if existing is not None:
            if role is not None:
                self.connection.execute(
                    "UPDATE conversation_participants SET role = ? "
                    "WHERE conversation_id = ? AND participant_id = ?",
                    (role, int(conversation_id), participant_id),
                )
            return
        row = self.connection.execute(
            "SELECT COALESCE(MAX(position), -1) AS max_position "
            "FROM conversation_participants WHERE conversation_id = ?",
            (int(conversation_id),),
        ).fetchone()
        position = int(row["max_position"]) + 1
        self.connection.execute(
            "INSERT INTO conversation_participants(conversation_id, "
            "participant_id, position, joined_at, role) VALUES (?, ?, ?, ?, ?)",
            (int(conversation_id), participant_id, position, _utc_now(), role),
        )

    def add_conversation_member(
        self,
        conversation_id: int,
        participant_id: str,
        role: str | None = None,
    ) -> dict[str, Any]:
        """Join a participant to a conversation, preserving first position."""
        participant = str(participant_id or "").strip()
        if not participant:
            raise ValueError("participant_id is required")
        validated_role = routing.validate_role(role) if role is not None else None
        with self._lock, self._immediate():
            conv = self.connection.execute(
                "SELECT id FROM conversations WHERE id = ?", (int(conversation_id),)
            ).fetchone()
            if conv is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            self._add_conversation_member_locked(
                int(conversation_id), participant, validated_role
            )
            participants = self._list_participants_locked(int(conversation_id))
        for entry in participants:
            if entry["participant_id"] == participant:
                return entry
        return {
            "participant_id": participant,
            "display_label": participant,
            "role": validated_role,
        }

    def set_participant_role(
        self, conversation_id: int, participant_id: str, role: Any = None
    ) -> list[dict[str, Any]]:
        """Set or clear a member's per-conversation role.

        Returns the updated participants list in join order. Passing
        ``role=None`` clears the role. Raises KeyError for an unknown
        conversation and ValueError for a non-member or invalid role.
        """
        participant = str(participant_id or "").strip()
        if not participant:
            raise ValueError("participant_id is required")
        validated_role = routing.validate_role(role)
        with self._lock:
            conv = self.connection.execute(
                "SELECT id FROM conversations WHERE id = ?", (int(conversation_id),)
            ).fetchone()
            if conv is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            member = self.connection.execute(
                "SELECT participant_id FROM conversation_participants "
                "WHERE conversation_id = ? AND participant_id = ?",
                (int(conversation_id), participant),
            ).fetchone()
            if member is None:
                raise ValueError(
                    f"participant {participant!r} is not a member of "
                    f"conversation {conversation_id}"
                )
            self.connection.execute(
                "UPDATE conversation_participants SET role = ? "
                "WHERE conversation_id = ? AND participant_id = ?",
                (validated_role, int(conversation_id), participant),
            )
            return self._list_participants_locked(int(conversation_id))
