"""BridgeStore conversations mixin: Conversations, projects, routing, auto-talk settings, site profiles."""

from __future__ import annotations

import json
import sqlite3
from typing import Any
from .. import routing, site_catalog
from ..constants import DEFAULT_MAX_TURNS, MAX_TURNS, MIN_TURNS
from ._helpers import (
    _RELAY_MODE_KEY,
    _REMOTE_ENABLED_KEY,
    _REMOTE_TUNNEL_HOST_KEY,
    _REMOTE_AUTO_APPROVE_KEY,
    _UNSET,
    _posix_path,
    _MESSAGE_COLUMNS,
    _CONVERSATION_COLUMNS,
    _utc_now,
    _parse_json,
    _effective_max,
)

class ConversationMixin:

    def get_relay_mode(self) -> str:
        with self._lock:
            row = self.connection.execute(
                "SELECT value FROM meta WHERE key = ?", (_RELAY_MODE_KEY,)
            ).fetchone()
        if row is None:
            return routing.DEFAULT_RELAY_MODE
        return routing.validate_relay_mode(str(row["value"]))

    def set_relay_mode(self, mode: str) -> str:
        normalized = routing.validate_relay_mode(mode)
        with self._lock:
            self.connection.execute(
                "INSERT INTO meta(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (_RELAY_MODE_KEY, normalized),
            )
        return normalized

    def get_remote_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = self.connection.execute(
                "SELECT key, value FROM meta WHERE key IN (?, ?, ?)",
                (_REMOTE_ENABLED_KEY, _REMOTE_TUNNEL_HOST_KEY, _REMOTE_AUTO_APPROVE_KEY),
            ).fetchall()
        values = {str(row["key"]): str(row["value"]) for row in rows}
        tunnel = values.get(_REMOTE_TUNNEL_HOST_KEY, "").strip()
        return {
            "enabled": values.get(_REMOTE_ENABLED_KEY) == "true",
            "tunnel_host": tunnel or None,
            "auto_approve": values.get(_REMOTE_AUTO_APPROVE_KEY) == "true",
        }

    def set_remote_settings(
        self,
        enabled: bool | None = None,
        tunnel_host: Any = _UNSET,
        auto_approve: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if enabled is not None:
                self.connection.execute(
                    "INSERT INTO meta(key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (_REMOTE_ENABLED_KEY, "true" if enabled else "false"),
                )
            if tunnel_host is not _UNSET:
                if tunnel_host is None:
                    self.connection.execute(
                        "DELETE FROM meta WHERE key = ?", (_REMOTE_TUNNEL_HOST_KEY,)
                    )
                else:
                    self.connection.execute(
                        "INSERT INTO meta(key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (_REMOTE_TUNNEL_HOST_KEY, str(tunnel_host).strip()),
                    )
            if auto_approve is not None:
                self.connection.execute(
                    "INSERT INTO meta(key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (_REMOTE_AUTO_APPROVE_KEY, "true" if auto_approve else "false"),
                )
        return self.get_remote_settings()

    @staticmethod
    def _site_host_text(host: Any) -> str:
        return str(host or "").strip().lower().rstrip(".")

    def get_site_profile(self, host: Any) -> dict[str, Any] | None:
        host_text = self._site_host_text(host)
        if not host_text:
            return None
        with self._lock:
            row = self.connection.execute(
                "SELECT host, selectors, source, updated_at "
                "FROM site_profiles WHERE host = ?",
                (host_text,),
            ).fetchone()
        if row is None:
            return None
        selectors = _parse_json(row["selectors"], {})
        if not isinstance(selectors, dict):
            selectors = {}
        return {
            "host": str(row["host"]),
            "selectors": selectors,
            "source": str(row["source"]),
            "updated_at": row["updated_at"],
        }

    def set_site_profile(
        self, host: Any, selectors: Any, source: str = "teach"
    ) -> dict[str, Any]:
        """Store a taught selector profile for a host, merged over the catalog.

        Partial profiles are accepted: any of the six selector fields not
        supplied is filled from the catalog entry for the host when one
        exists. Fields still missing after that merge, supplied fields
        that are not non-empty lists of non-empty strings, unknown field
        names, and empty hosts all raise ValueError.
        """
        if not isinstance(host, str) or not host.strip():
            raise ValueError("host is required and must be a non-empty string")
        host_text = self._site_host_text(host)
        if not host_text:
            raise ValueError("host is required and must be a non-empty string")
        if not isinstance(selectors, dict):
            raise ValueError("selectors must be an object")
        unknown = [
            str(field)
            for field in selectors
            if field not in site_catalog.SELECTOR_FIELDS
        ]
        if unknown:
            raise ValueError(
                f"unknown selector fields: {', '.join(sorted(unknown))}"
            )
        catalog_entry = site_catalog.get_site(host_text)
        catalog_selectors = (
            catalog_entry["selectors"] if catalog_entry is not None else {}
        )
        merged: dict[str, list[str]] = {}
        missing: list[str] = []
        for field in site_catalog.SELECTOR_FIELDS:
            if field in selectors:
                value = selectors[field]
                if not isinstance(value, list) or not value:
                    raise ValueError(
                        f"selectors.{field} must be a non-empty list "
                        "of non-empty strings"
                    )
                cleaned: list[str] = []
                for item in value:
                    if not isinstance(item, str) or not item.strip():
                        raise ValueError(
                            f"selectors.{field} must be a non-empty list "
                            "of non-empty strings"
                        )
                    cleaned.append(item.strip())
                merged[field] = cleaned
            elif field in catalog_selectors:
                merged[field] = [str(item) for item in catalog_selectors[field]]
            else:
                missing.append(field)
        if missing:
            raise ValueError(
                f"missing selector fields for {host_text}: {', '.join(missing)}"
            )
        source_text = str(source or "teach").strip() or "teach"
        now = _utc_now()
        with self._lock:
            self.connection.execute(
                "INSERT INTO site_profiles(host, selectors, source, updated_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(host) DO UPDATE SET selectors = excluded.selectors, "
                "source = excluded.source, updated_at = excluded.updated_at",
                (host_text, json.dumps(merged), source_text, now),
            )
        profile = self.get_site_profile(host_text)
        assert profile is not None
        return profile

    def delete_site_profile(self, host: Any) -> bool:
        host_text = self._site_host_text(host)
        if not host_text:
            return False
        with self._lock:
            cursor = self.connection.execute(
                "DELETE FROM site_profiles WHERE host = ?", (host_text,)
            )
        return cursor.rowcount > 0

    def upsert_project(
        self, name: str, root_path: str | None = None
    ) -> dict[str, Any]:
        name = str(name or "").strip()
        if not name:
            raise ValueError("project name is required")
        stored_path = _posix_path(root_path) if root_path else None
        now = _utc_now()
        with self._lock:
            self.connection.execute(
                "INSERT INTO projects(name, root_path, created_at) VALUES (?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET root_path = "
                "COALESCE(excluded.root_path, projects.root_path)",
                (name, stored_path, now),
            )
            row = self.connection.execute(
                "SELECT id, name, root_path, created_at FROM projects WHERE name = ?",
                (name,),
            ).fetchone()
        return self._row_dict(row)

    def get_project(self, name: str) -> dict[str, Any] | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT id, name, root_path, created_at FROM projects WHERE name = ?",
                (str(name),),
            ).fetchone()
        return self._row_dict(row) if row else None

    def list_projects(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.connection.execute(
                "SELECT id, name, root_path, created_at FROM projects ORDER BY name"
            ).fetchall()
        return [self._row_dict(row) for row in rows]

    def set_conversation_routing(
        self,
        conversation_id: int,
        routing_mode: Any = None,
        judge_participant: Any = _UNSET,
    ) -> dict[str, Any]:
        """Update a conversation's routing mode and judge participant.

        Omitting ``routing_mode`` (or passing None) keeps the current
        mode. Omitting ``judge_participant`` keeps the stored judge;
        passing None explicitly clears it. Judge and consensus modes
        require a non-null judge who is a registered participant and
        a member of the conversation. Switching into consensus resets
        its done votes to messages stored afterwards.
        """
        with self._lock:
            row = self.connection.execute(
                "SELECT routing_mode, judge_participant FROM conversations "
                "WHERE id = ?",
                (int(conversation_id),),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            if routing_mode is None:
                next_mode = routing.validate_routing_mode(
                    row["routing_mode"] or routing.DEFAULT_ROUTING_MODE
                )
            else:
                next_mode = routing.validate_routing_mode(routing_mode)
            if judge_participant is _UNSET:
                stored_judge = row["judge_participant"]
                next_judge = str(stored_judge).strip() if stored_judge else None
            elif judge_participant is None:
                next_judge = None
            else:
                judge_text = str(judge_participant).strip()
                next_judge = judge_text or None
            if next_judge is not None:
                agent_row = self.connection.execute(
                    "SELECT name FROM agents WHERE participant_id = ?",
                    (next_judge,),
                ).fetchone()
                if agent_row is None:
                    raise ValueError(f"unknown participant {next_judge!r}")
                member = self.connection.execute(
                    "SELECT participant_id FROM conversation_participants "
                    "WHERE conversation_id = ? AND participant_id = ?",
                    (int(conversation_id), next_judge),
                ).fetchone()
                if member is None:
                    raise ValueError(
                        f"judge participant {next_judge!r} is not a member "
                        f"of conversation {conversation_id}"
                    )
            if next_mode in ("judge", "consensus") and next_judge is None:
                raise ValueError(
                    "judge_participant is required for "
                    f"{next_mode} routing mode"
                )
            try:
                previous_mode = routing.validate_routing_mode(
                    row["routing_mode"] or routing.DEFAULT_ROUTING_MODE
                )
            except ValueError:
                previous_mode = routing.DEFAULT_ROUTING_MODE
            stored_judge = row["judge_participant"]
            previous_judge = (
                str(stored_judge).strip() if stored_judge else None
            ) or None
            self.connection.execute(
                "UPDATE conversations SET routing_mode = ?, "
                "judge_participant = ?, updated_at = ? WHERE id = ?",
                (next_mode, next_judge, _utc_now(), int(conversation_id)),
            )
            if next_mode == "consensus" and (
                previous_mode != "consensus" or previous_judge != next_judge
            ):
                self._set_consensus_state_locked(
                    int(conversation_id),
                    reset_after_id=self._max_message_id_locked(
                        int(conversation_id)
                    ),
                    synthesized_after_id=0,
                )
        conversation = self.get_conversation(int(conversation_id))
        assert conversation is not None
        return conversation

    def _resolve_sender_participant_locked(self, sender_text: str) -> str | None:
        """Resolve a sender string to a registered participant_id, if any."""
        row = self.connection.execute(
            "SELECT participant_id FROM agents WHERE participant_id = ?",
            (sender_text,),
        ).fetchone()
        if row is not None:
            return str(row["participant_id"])
        row = self.connection.execute(
            "SELECT participant_id FROM agents WHERE name = ?", (sender_text,)
        ).fetchone()
        if row is not None and row["participant_id"]:
            return str(row["participant_id"])
        row = self.connection.execute(
            "SELECT participant_id FROM agents WHERE display_label = ?",
            (sender_text,),
        ).fetchone()
        if row is not None and row["participant_id"]:
            return str(row["participant_id"])
        return None

    def create_conversation(
        self,
        title: str,
        project_id: int | None = None,
        channel: str = "shared",
        created_by: str | None = None,
        status: str = "open",
        pair_participants: Any = None,
        routing_mode: Any = "round_robin",
        judge_participant: Any = None,
        member_roles: Any = None,
        max_turns: Any = DEFAULT_MAX_TURNS,
    ) -> dict[str, Any]:
        title = str(title or "").strip()
        if not title:
            raise ValueError("conversation title is required")
        if isinstance(max_turns, bool) or not isinstance(max_turns, int) or not MIN_TURNS <= max_turns <= MAX_TURNS:
            raise ValueError("max_turns must be an integer between 1 and 50")
        if routing_mode is None:
            routing_mode = routing.DEFAULT_ROUTING_MODE
        normalized_routing = routing.validate_routing_mode(routing_mode)
        judge_text = (
            str(judge_participant).strip() if judge_participant else None
        )
        if judge_text == "":
            judge_text = None
        normalized_member_roles: dict[str, str | None] = {}
        if member_roles is not None:
            if not isinstance(member_roles, dict):
                raise ValueError("member_roles must be an object")
            for raw_pid, raw_role in member_roles.items():
                pid_text = str(raw_pid or "").strip()
                if not pid_text:
                    raise ValueError(
                        "member_roles keys must be non-empty participant ids"
                    )
                normalized_member_roles[pid_text] = routing.validate_role(raw_role)
        now = _utc_now()
        with self._lock:
            pair_list: list[str] = []
            if pair_participants is not None:
                if not isinstance(pair_participants, (list, tuple)):
                    raise ValueError("pair_participants must be a list")
                if len(pair_participants) > 5:
                    raise ValueError(
                        "pair_participants must contain at most 5 participants"
                    )
                for raw in pair_participants:
                    participant = str(raw or "").strip()
                    if not participant:
                        raise ValueError(
                            "pair_participants entries must be non-empty"
                        )
                    agent_row = self.connection.execute(
                        "SELECT name FROM agents WHERE participant_id = ?",
                        (participant,),
                    ).fetchone()
                    if agent_row is None:
                        raise ValueError(f"unknown participant {participant!r}")
                    pair_list.append(participant)
            for pid_text in normalized_member_roles:
                if pid_text not in pair_list:
                    raise ValueError(
                        f"unknown participant {pid_text!r} in member_roles"
                    )
            if normalized_routing in ("judge", "consensus") and judge_text is None:
                raise ValueError(
                    "judge_participant is required for "
                    f"{normalized_routing} routing mode"
                )
            if judge_text is not None:
                agent_row = self.connection.execute(
                    "SELECT name FROM agents WHERE participant_id = ?",
                    (judge_text,),
                ).fetchone()
                if agent_row is None:
                    raise ValueError(f"unknown participant {judge_text!r}")
                if judge_text not in pair_list:
                    raise ValueError(
                        f"judge participant {judge_text!r} is not a member "
                        "of the conversation"
                    )
            cursor = self.connection.execute(
                "INSERT INTO conversations(project_id, title, channel, status, "
                "created_by, created_at, updated_at, routing_mode, "
                "judge_participant, max_turns) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (project_id, title, str(channel or "shared"), str(status or "open"),
                 created_by, now, now, normalized_routing, judge_text, int(max_turns)),
            )
            cid = int(cursor.lastrowid)
            for participant in pair_list:
                self._add_conversation_member_locked(
                    cid, participant, normalized_member_roles.get(participant)
                )
        conv = self.get_conversation(cid)
        assert conv is not None
        return conv

    def get_conversation(self, conversation_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self.connection.execute(
                f"SELECT {_CONVERSATION_COLUMNS} FROM conversations WHERE id = ?",
                (int(conversation_id),),
            ).fetchone()
            if row is None:
                return None
            conversation = self._conversation_dict(row)
            conversation["participants"] = self._list_participants_locked(
                int(conversation_id)
            )
        return conversation

    def list_conversations(self, status: str | None = None) -> list[dict[str, Any]]:
        query = f"SELECT {_CONVERSATION_COLUMNS} FROM conversations"
        params: tuple[Any, ...] = ()
        if status:
            query += " WHERE status = ?"
            params = (str(status),)
        query += " ORDER BY updated_at DESC, id DESC"
        conversations: list[dict[str, Any]] = []
        with self._lock:
            rows = self.connection.execute(query, params).fetchall()
            for row in rows:
                conversation = self._conversation_dict(row)
                conversation["participants"] = self._list_participants_locked(
                    int(row["id"])
                )
                conversations.append(conversation)
        return conversations

    def fork_conversation(
        self, conversation_id: int, upto_message_id: int
    ) -> dict[str, Any]:
        """Fork a conversation at ``upto_message_id`` and return the copy.

        Copies title (with `` (fork)`` appended unless already present),
        channel, project, status, routing mode, judge, kickoff flag,
        max turns, members with roles and positions, and messages with
        id up to the fork point. Copied messages keep sender, recipient,
        kind, status, body, timestamps, and to_participant; approval
        state is preserved except already-delivered copies normalize to
        None, and reply_to is remapped into the fork.
        The fork starts with auto_relay off and zero turns used, and a
        consensus fork starts a fresh vote round. An upto id beyond the
        last message clamps to the last message.

        Raises KeyError for an unknown conversation and ValueError when
        upto_message_id is not an integer, the conversation has no
        messages, or it precedes the first message.
        """
        if isinstance(upto_message_id, bool) or not isinstance(
            upto_message_id, int
        ):
            raise ValueError("upto_message_id must be an integer")
        cid = int(conversation_id)
        with self._lock:
            conv = self.connection.execute(
                f"SELECT {_CONVERSATION_COLUMNS} FROM conversations WHERE id = ?",
                (cid,),
            ).fetchone()
            if conv is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            if str(conv["status"] or "") == "deleted":
                raise ValueError("conversation is deleted")
            message_rows = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages "
                "WHERE conversation_id = ? ORDER BY id ASC",
                (cid,),
            ).fetchall()
            if not message_rows:
                raise ValueError(
                    "conversation has no messages to fork from "
                    f"(upto_message_id {upto_message_id})"
                )
            first_id = int(message_rows[0]["id"])
            last_id = int(message_rows[-1]["id"])
            if upto_message_id < first_id:
                raise ValueError(
                    f"upto_message_id {upto_message_id} precedes the first "
                    f"message {first_id} of conversation {cid}"
                )
            effective_upto = min(int(upto_message_id), last_id)
            copied_rows = [
                row for row in message_rows if int(row["id"]) <= effective_upto
            ]
            member_rows = self.connection.execute(
                "SELECT participant_id, position, joined_at, role "
                "FROM conversation_participants WHERE conversation_id = ? "
                "ORDER BY position ASC, joined_at ASC, participant_id ASC",
                (cid,),
            ).fetchall()
            title_text = str(conv["title"] or "")
            if not title_text.endswith(" (fork)"):
                title_text = f"{title_text} (fork)"
            try:
                routing_mode_value = routing.validate_routing_mode(
                    conv["routing_mode"] or routing.DEFAULT_ROUTING_MODE
                )
            except ValueError:
                routing_mode_value = routing.DEFAULT_ROUTING_MODE
            judge_value = conv["judge_participant"]
            judge_text = (
                str(judge_value).strip() if judge_value else None
            ) or None
            status_text = str(conv["status"] or "open")
            now = _utc_now()
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = self.connection.execute(
                    "INSERT INTO conversations(project_id, title, channel, "
                    "status, created_by, created_at, updated_at, auto_relay, "
                    "max_turns, auto_turns_used, kickoff_first, routing_mode, "
                    "judge_participant) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, 0, ?, ?, ?)",
                    (
                        conv["project_id"],
                        title_text,
                        str(conv["channel"] or "shared"),
                        status_text,
                        conv["created_by"],
                        now,
                        now,
                        _effective_max(conv["max_turns"]),
                        1 if conv["kickoff_first"] else 0,
                        routing_mode_value,
                        judge_text,
                    ),
                )
                new_id = int(cursor.lastrowid)
                for member in member_rows:
                    self.connection.execute(
                        "INSERT INTO conversation_participants("
                        "conversation_id, participant_id, position, "
                        "joined_at, role) VALUES (?, ?, ?, ?, ?)",
                        (
                            new_id,
                            str(member["participant_id"]),
                            int(member["position"]),
                            str(member["joined_at"] or now),
                            member["role"],
                        ),
                    )
                id_map: dict[int, int] = {}
                for row in copied_rows:
                    old_id = int(row["id"])
                    old_reply = row["reply_to"]
                    new_reply = (
                        id_map.get(int(old_reply))
                        if old_reply is not None
                        else None
                    )
                    copied_state = row["approval_state"]
                    if copied_state in (None, "approved"):
                        # Already delivered: None-equivalent in the fork.
                        # Pending and rejected copies keep their state so
                        # a fork cannot launder a gated message to visible.
                        copied_state = None
                    message_cursor = self.connection.execute(
                        "INSERT INTO messages(conversation_id, sender, "
                        "recipient, kind, body, reply_to, status, "
                        "created_at, to_participant, approval_state) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            new_id,
                            row["sender"],
                            row["recipient"],
                            row["kind"],
                            row["body"],
                            new_reply,
                            row["status"],
                            row["created_at"],
                            row["to_participant"],
                            copied_state,
                        ),
                    )
                    id_map[old_id] = int(message_cursor.lastrowid)
                if routing_mode_value == "consensus" and copied_rows:
                    self._set_consensus_state_locked(
                        new_id,
                        reset_after_id=id_map[int(copied_rows[-1]["id"])],
                        synthesized_after_id=0,
                    )
                self.connection.execute("COMMIT")
            except BaseException:
                try:
                    self.connection.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
        fork = self.get_conversation(new_id)
        assert fork is not None
        return fork

    def delete_conversation(self, conversation_id: int) -> dict | None:
        """Soft-delete a conversation, keeping its rows for recovery."""
        with self._lock:
            row = self.connection.execute(
                "SELECT id FROM conversations WHERE id = ?",
                (int(conversation_id),),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            self.connection.execute(
                "UPDATE conversations SET status = ?, auto_relay = 0, "
                "updated_at = ? WHERE id = ?",
                ("deleted", _utc_now(), int(conversation_id)),
            )
        return self.get_conversation(int(conversation_id))

    def set_conversation_auto(
        self,
        conversation_id: int,
        auto_relay: bool | None = None,
        max_turns: int | None = None,
        reset_turns: bool = False,
        kickoff_first: bool | None = None,
    ) -> dict[str, Any]:
        """Update Auto-Talk settings and optionally reset the turn counter."""
        if kickoff_first is not None and not isinstance(kickoff_first, bool):
            raise ValueError("kickoff_first must be a boolean")
        if max_turns is not None:
            if isinstance(max_turns, bool) or not isinstance(max_turns, int):
                raise ValueError("max_turns must be an integer between 1 and 50")
            if not MIN_TURNS <= max_turns <= MAX_TURNS:
                raise ValueError("max_turns must be an integer between 1 and 50")
        with self._lock, self._immediate():
            row = self.connection.execute(
                "SELECT auto_relay, routing_mode FROM conversations WHERE id = ?",
                (int(conversation_id),),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            next_relay = (
                bool(row["auto_relay"]) if auto_relay is None else bool(auto_relay)
            )
            # Field-only update: untouched columns are never rewritten
            # from a stale read, so a concurrent turn spend or another
            # settings change between read and write cannot be undone.
            assignments: list[str] = []
            params: list[Any] = []
            if auto_relay is not None:
                assignments.append("auto_relay = ?")
                params.append(1 if bool(auto_relay) else 0)
            if max_turns is not None:
                assignments.append("max_turns = ?")
                params.append(int(max_turns))
            if reset_turns:
                assignments.append("auto_turns_used = 0")
            if kickoff_first is not None:
                assignments.append("kickoff_first = ?")
                params.append(1 if bool(kickoff_first) else 0)
            assignments.append("updated_at = ?")
            params.append(_utc_now())
            params.append(int(conversation_id))
            self.connection.execute(
                "UPDATE conversations SET " + ", ".join(assignments)
                + " WHERE id = ?",
                tuple(params),
            )
            if reset_turns and next_relay:
                try:
                    current_mode = routing.validate_routing_mode(
                        row["routing_mode"] or routing.DEFAULT_ROUTING_MODE
                    )
                except ValueError:
                    current_mode = routing.DEFAULT_ROUTING_MODE
                if current_mode == "consensus":
                    # A Continue that restarts Auto-Talk with a fresh
                    # turn counter also starts a fresh consensus round.
                    self._set_consensus_state_locked(
                        int(conversation_id),
                        reset_after_id=self._max_message_id_locked(
                            int(conversation_id)
                        ),
                        synthesized_after_id=0,
                    )
        conversation = self.get_conversation(int(conversation_id))
        assert conversation is not None
        return conversation

    def conversation_auto_budget(self, conversation_id: int) -> tuple[bool, int, int]:
        """Return ``(auto_relay, max_turns, auto_turns_used)`` for a conversation."""
        with self._lock:
            row = self.connection.execute(
                "SELECT auto_relay, max_turns, auto_turns_used FROM conversations "
                "WHERE id = ?",
                (int(conversation_id),),
            ).fetchone()
        if row is None:
            raise KeyError(f"unknown conversation {conversation_id}")
        return (
            bool(row["auto_relay"]),
            _effective_max(row["max_turns"]),
            int(row["auto_turns_used"] or 0),
        )

    def _consume_auto_turn_locked(
        self, conversation_id: int, sender_is_user: bool
    ) -> str:
        """Apply Auto-Talk routing under ``self._lock`` and return the decision.

        The read, decision, and update happen inside BEGIN IMMEDIATE so
        separate processes sharing one file cannot both spend the last
        turn. A spent budget pends even when auto_relay has flipped off;
        only a never-enabled conversation (used below the cap, auto off)
        reaches the relay gate.
        """
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            row = self.connection.execute(
                "SELECT auto_relay, max_turns, auto_turns_used FROM conversations "
                "WHERE id = ?",
                (int(conversation_id),),
            ).fetchone()
            if row is None:
                self.connection.execute("COMMIT")
                return "gate"
            used = int(row["auto_turns_used"] or 0)
            max_turns = _effective_max(row["max_turns"])
            auto_on = bool(row["auto_relay"])
            if bool(sender_is_user):
                decision = "gate"
            elif auto_on:
                decision = routing.auto_turn_decision(
                    True, used, max_turns, True, False
                )
            elif used >= max_turns:
                decision = "pend"
            else:
                decision = "gate"
            if decision == "deliver":
                cursor = self.connection.execute(
                    "UPDATE conversations SET auto_turns_used = auto_turns_used + 1, "
                    "auto_relay = CASE WHEN auto_turns_used + 1 >= ? THEN 0 ELSE auto_relay END "
                    "WHERE id = ? AND auto_turns_used < ?",
                    (max_turns, int(conversation_id), max_turns),
                )
                if cursor.rowcount == 0:
                    self.connection.execute(
                        "UPDATE conversations SET auto_relay = 0 WHERE id = ?",
                        (int(conversation_id),),
                    )
                    decision = "pend"
            elif decision == "pend":
                self.connection.execute(
                    "UPDATE conversations SET auto_relay = 0 WHERE id = ?",
                    (int(conversation_id),),
                )
            self.connection.execute("COMMIT")
            return decision
        except BaseException:
            try:
                self.connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
