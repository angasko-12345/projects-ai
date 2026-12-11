"""BridgeStore messages mixin: Message ingest, polling, consensus markers, relay decisions."""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any
from .. import routing
from ..constants import PATCH_DIFF_MAX_CHARS
from ._helpers import (
    _MESSAGE_COLUMNS,
    _utc_now,
    _parse_timestamp,
    _effective_max,
    _clamp_limit,
    _sanitize_display_label,
)

class MessageMixin:

    @staticmethod
    def _consensus_reset_key(conversation_id: int) -> str:
        return f"consensus_reset:{int(conversation_id)}"

    @staticmethod
    def _consensus_synthesized_key(conversation_id: int) -> str:
        return f"consensus_synthesized:{int(conversation_id)}"

    def _consensus_reset_after_id_locked(self, conversation_id: int) -> int:
        raw = self._get_meta(self._consensus_reset_key(conversation_id))
        try:
            return int(raw or 0)
        except (TypeError, ValueError):
            return 0

    def _consensus_synthesized_after_id_locked(self, conversation_id: int) -> int:
        raw = self._get_meta(self._consensus_synthesized_key(conversation_id))
        try:
            return int(raw or 0)
        except (TypeError, ValueError):
            return 0

    def _set_consensus_state_locked(
        self,
        conversation_id: int,
        reset_after_id: int | None = None,
        synthesized_after_id: int | None = None,
    ) -> None:
        if reset_after_id is not None:
            if int(reset_after_id) > 0:
                self._set_meta(
                    self._consensus_reset_key(conversation_id),
                    str(int(reset_after_id)),
                )
            else:
                self._delete_meta(self._consensus_reset_key(conversation_id))
        if synthesized_after_id is not None:
            if int(synthesized_after_id) > 0:
                self._set_meta(
                    self._consensus_synthesized_key(conversation_id),
                    str(int(synthesized_after_id)),
                )
            else:
                self._delete_meta(
                    self._consensus_synthesized_key(conversation_id)
                )

    def _max_message_id_locked(self, conversation_id: int) -> int:
        row = self.connection.execute(
            "SELECT COALESCE(MAX(id), 0) AS max_id FROM messages "
            "WHERE conversation_id = ?",
            (int(conversation_id),),
        ).fetchone()
        return int(row["max_id"] or 0)

    def consensus_votes_reset(self, conversation_id: int) -> dict[str, Any]:
        """Reset consensus votes for a conversation.

        Only sentinel messages with an id greater than the current
        maximum message id count from now on, and any delivered
        synthesis marker is cleared. Returns the conversation dict.
        Raises KeyError for an unknown conversation.
        """
        cid = int(conversation_id)
        with self._lock:
            row = self.connection.execute(
                "SELECT id FROM conversations WHERE id = ?", (cid,)
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            self._set_consensus_state_locked(
                cid,
                reset_after_id=self._max_message_id_locked(cid),
                synthesized_after_id=0,
            )
        conversation = self.get_conversation(cid)
        assert conversation is not None
        return conversation

    def _is_consensus_complete_locked(
        self,
        conversation_id: int,
        members: list[str],
        judge_participant: str | None,
    ) -> bool:
        voters = [
            member
            for member in members
            if member != "user" and member != judge_participant
        ]
        if not voters:
            return False
        voter_set = set(voters)
        reset_after = self._consensus_reset_after_id_locked(
            int(conversation_id)
        )
        rows = self.connection.execute(
            "SELECT id, sender, body FROM messages "
            "WHERE conversation_id = ? AND id > ? ORDER BY id ASC",
            (int(conversation_id), reset_after),
        ).fetchall()
        voted: set[str] = set()
        for row in rows:
            if voted >= voter_set:
                break
            if not routing.is_done_sentinel(row["body"]):
                continue
            sender_text = str(row["sender"] or "")
            voter: str | None = None
            if sender_text in voter_set:
                voter = sender_text
            else:
                resolved = self._resolve_sender_participant_locked(sender_text)
                if resolved in voter_set:
                    voter = resolved
            if voter is not None:
                voted.add(voter)
        return voted >= voter_set

    def consensus_complete(self, conversation_id: int) -> bool:
        """True when every current non-judge member has voted [DONE].

        Votes are sentinel messages stored after the last reset point
        (see ``consensus_votes_reset``). Returns False for conversations
        that are not in consensus mode. Raises KeyError for an unknown
        conversation.
        """
        cid = int(conversation_id)
        with self._lock:
            row = self.connection.execute(
                "SELECT routing_mode, judge_participant FROM conversations "
                "WHERE id = ?",
                (cid,),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            try:
                mode = routing.validate_routing_mode(
                    row["routing_mode"] or routing.DEFAULT_ROUTING_MODE
                )
            except ValueError:
                mode = routing.DEFAULT_ROUTING_MODE
            if mode != "consensus":
                return False
            members = [
                entry["participant_id"]
                for entry in self._list_participants_locked(cid)
            ]
            judge_value = row["judge_participant"]
            judge_text = (
                str(judge_value).strip() if judge_value else None
            ) or None
            return self._is_consensus_complete_locked(cid, members, judge_text)

    def propose_remote_message(
        self,
        conversation_id: int,
        body: str,
        sender_label: str | None = None,
    ) -> dict[str, Any]:
        """Insert a remote-MCP proposal.

        Auto-Talk delivers and spends a turn when it is on with budget left.
        Otherwise the proposal falls back to the remote auto-approve setting.
        """
        label = str(sender_label).strip() if sender_label else ""
        sender = f"remote-mcp:{label}" if label else "remote-mcp"
        with self._lock:
            decision = self._consume_auto_turn_locked(int(conversation_id), False)
            message = self.add_message(
                int(conversation_id),
                sender,
                str(body),
                kind="message",
                _auto_decision=decision,
            )
            if decision == "deliver":
                state = "approved"
            elif decision == "pend":
                state = "pending_approval"
            else:
                state = "approved" if self.get_remote_settings()["auto_approve"] else (
                    "pending_approval"
                )
            self.connection.execute(
                "UPDATE messages SET approval_state = ? WHERE id = ?",
                (state, int(message["id"])),
            )
            row = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages WHERE id = ?",
                (int(message["id"]),),
            ).fetchone()
        return self._row_dict(row)

    def propose_patch(
        self,
        conversation_id: int,
        sender: str,
        title: str,
        diff: str,
    ) -> dict[str, Any]:
        """Insert a patch proposal mirroring ``propose_remote_message``.

        The body is the JSON string ``{"title": ..., "diff": ...}`` with
        kind ``"patch"`` so readers can distinguish it from a plain
        message. Approval follows the same auto-turn / remote auto-approve
        logic as a remote proposal.
        """
        diff_text = str(diff or "")
        if len(diff_text) > PATCH_DIFF_MAX_CHARS:
            raise ValueError(f"diff exceeds {PATCH_DIFF_MAX_CHARS} character limit")
        body = json.dumps({"title": str(title or ""), "diff": diff_text})
        with self._lock:
            decision = self._consume_auto_turn_locked(int(conversation_id), False)
            message = self.add_message(
                int(conversation_id),
                str(sender or ""),
                body,
                kind="patch",
                _auto_decision=decision,
            )
            if decision == "deliver":
                state = "approved"
            elif decision == "pend":
                state = "pending_approval"
            else:
                state = "approved" if self.get_remote_settings()["auto_approve"] else (
                    "pending_approval"
                )
            self.connection.execute(
                "UPDATE messages SET approval_state = ? WHERE id = ?",
                (state, int(message["id"])),
            )
            row = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages WHERE id = ?",
                (int(message["id"]),),
            ).fetchone()
        return self._row_dict(row)

    def get_message(self, message_id: int) -> dict[str, Any] | None:
        """Return one message by id, or None when unknown."""
        with self._lock:
            row = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages WHERE id = ?",
                (int(message_id),),
            ).fetchone()
        return self._row_dict(row) if row else None

    def participant_metrics(self, conversation_id: int) -> list[dict[str, Any]]:
        """Return per-member message metrics in join order.

        Each entry has participant_id, display_label, role,
        message_count, last_reply_at, avg_reply_gap_seconds, and
        last_gap_seconds. A reply gap pairs a message addressed to the
        participant (to_participant or recipient naming them) with
        their next message in the conversation; both gaps are None
        when there is no such pair. Raises KeyError for an unknown
        conversation.
        """
        cid = int(conversation_id)
        with self._lock:
            conv = self.connection.execute(
                "SELECT id FROM conversations WHERE id = ?", (cid,)
            ).fetchone()
            if conv is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            participants = self._list_participants_locked(cid)
            member_ids = [
                entry["participant_id"] for entry in participants
            ]
            member_set = set(member_ids)
            rows = self.connection.execute(
                "SELECT id, sender, recipient, created_at, to_participant "
                "FROM messages WHERE conversation_id = ? ORDER BY id ASC",
                (cid,),
            ).fetchall()
            own: dict[str, list[tuple[int, str]]] = {
                pid: [] for pid in member_ids
            }
            incoming: dict[str, list[tuple[int, Any]]] = {
                pid: [] for pid in member_ids
            }
            for row in rows:
                message_id = int(row["id"])
                sender_text = str(row["sender"] or "")
                sender_pid: str | None = None
                if sender_text in member_set:
                    sender_pid = sender_text
                else:
                    resolved = self._resolve_sender_participant_locked(
                        sender_text
                    )
                    if resolved in member_set:
                        sender_pid = resolved
                if sender_pid is not None:
                    own[sender_pid].append(
                        (message_id, str(row["created_at"]))
                    )
                targets: set[str] = set()
                to_value = row["to_participant"]
                to_text = str(to_value).strip() if to_value else ""
                if to_text in member_set:
                    targets.add(to_text)
                recipient_value = row["recipient"]
                recipient_text = (
                    str(recipient_value).strip() if recipient_value else ""
                )
                if recipient_text and recipient_text != "*":
                    if recipient_text in member_set:
                        targets.add(recipient_text)
                    else:
                        resolved_recipient = (
                            self._resolve_sender_participant_locked(
                                recipient_text
                            )
                        )
                        if resolved_recipient in member_set:
                            targets.add(resolved_recipient)
                for target in targets:
                    incoming[target].append(
                        (message_id, row["created_at"])
                    )
            metrics: list[dict[str, Any]] = []
            for entry in participants:
                pid = entry["participant_id"]
                own_rows = own.get(pid, [])
                pairs: list[tuple[int, int, float]] = []
                for incoming_id, incoming_at in incoming.get(pid, []):
                    incoming_time = _parse_timestamp(incoming_at)
                    if incoming_time is None:
                        continue
                    for own_id, own_at in own_rows:
                        if own_id <= incoming_id:
                            continue
                        own_time = _parse_timestamp(own_at)
                        if own_time is not None:
                            pairs.append(
                                (
                                    own_id,
                                    incoming_id,
                                    (own_time - incoming_time).total_seconds(),
                                )
                            )
                        break
                pairs_sorted = sorted(pairs, key=lambda p: (p[0], p[1]))
                if pairs_sorted:
                    avg_gap: float | None = sum(
                        gap for _, _, gap in pairs_sorted
                    ) / len(pairs_sorted)
                    last_gap: float | None = pairs_sorted[-1][2]
                else:
                    avg_gap = None
                    last_gap = None
                metrics.append(
                    {
                        "participant_id": pid,
                        "display_label": entry["display_label"],
                        "role": entry["role"],
                        "message_count": len(own_rows),
                        "last_reply_at": (
                            own_rows[-1][1] if own_rows else None
                        ),
                        "avg_reply_gap_seconds": avg_gap,
                        "last_gap_seconds": last_gap,
                    }
                )
            return metrics

    def add_message(
        self,
        conversation_id: int,
        sender: str,
        body: str,
        recipient: str | None = None,
        kind: str = "message",
        reply_to: int | None = None,
        to_participant: str | None = None,
        _auto_decision: str | None = None,
    ) -> dict[str, Any]:
        sender_text = str(sender or "").strip()
        if not sender_text:
            raise ValueError("message sender is required")
        normalized_kind = routing.validate_message_kind(kind)
        if normalized_kind == "patch":
            if isinstance(body, dict):
                patch_payload: Any = body
                body = json.dumps(body)
            else:
                try:
                    patch_payload = json.loads(str(body or ""))
                except (TypeError, ValueError) as error:
                    raise ValueError(
                        "patch body must be valid JSON with title and diff"
                    ) from error
            if not isinstance(patch_payload, dict):
                raise ValueError(
                    "patch body must be a JSON object with title and diff"
                )
            patch_title = patch_payload.get("title")
            patch_diff = patch_payload.get("diff")
            if not isinstance(patch_title, str) or not isinstance(patch_diff, str):
                raise ValueError("patch title and diff must be strings")
            if len(patch_diff) > PATCH_DIFF_MAX_CHARS:
                raise ValueError(f"diff exceeds {PATCH_DIFF_MAX_CHARS} character limit")
        now = _utc_now()
        participant_text = str(to_participant).strip() if to_participant else ""
        with self._lock:
            conv = self.connection.execute(
                "SELECT id, auto_relay, max_turns, auto_turns_used, kickoff_first, "
                "routing_mode, judge_participant, status "
                "FROM conversations WHERE id = ?",
                (int(conversation_id),),
            ).fetchone()
            if conv is None:
                raise KeyError(f"unknown conversation {conversation_id}")
            if str(conv["status"] or "") == "deleted":
                raise ValueError("conversation is deleted")
            try:
                routing_mode_value = routing.validate_routing_mode(
                    conv["routing_mode"] or routing.DEFAULT_ROUTING_MODE
                )
            except ValueError:
                routing_mode_value = routing.DEFAULT_ROUTING_MODE
            judge_value = conv["judge_participant"]
            judge_participant_value = (
                str(judge_value).strip() if judge_value else None
            ) or None
            effective_recipient = recipient
            stored_to_participant: str | None = None
            approval_state: str | None = None
            is_user = sender_text == "user"
            participants_before = self._list_participants_locked(
                int(conversation_id)
            )
            members_before = [
                entry["participant_id"] for entry in participants_before
            ]
            sender_resolvable: str | None = None
            if not is_user:
                sender_resolvable = self._resolve_sender_participant_locked(
                    sender_text
                )
            sender_member: str | None = None
            if not is_user:
                if sender_resolvable is not None and (
                    sender_resolvable in members_before
                ):
                    sender_member = sender_resolvable
                elif sender_text in members_before:
                    sender_member = sender_text
            is_consensus = routing_mode_value == "consensus"
            consensus_synthesizer = judge_participant_value
            if is_consensus and consensus_synthesizer is None and members_before:
                consensus_synthesizer = members_before[0]
            is_judge_sender = bool(
                routing_mode_value in ("judge", "consensus")
                and judge_participant_value
                and sender_member == judge_participant_value
            ) or bool(
                is_consensus
                and judge_participant_value is None
                and consensus_synthesizer
                and sender_member == consensus_synthesizer
            )
            is_done_sentinel = bool(
                is_consensus
                and not is_user
                and sender_member is not None
                and routing.is_done_sentinel(body)
            )
            consensus_complete_before = bool(
                is_consensus
                and self._is_consensus_complete_locked(
                    int(conversation_id),
                    members_before,
                    judge_participant_value,
                )
            )
            synthesis_already_delivered = bool(
                is_consensus
                and self._consensus_synthesized_after_id_locked(
                    int(conversation_id)
                )
                > self._consensus_reset_after_id_locked(int(conversation_id))
                and self._consensus_synthesized_after_id_locked(
                    int(conversation_id)
                )
                > 0
            )
            recipient_participant: str | None = None
            recipient_text = (
                str(effective_recipient).strip()
                if isinstance(effective_recipient, str)
                else ""
            )
            if (
                routing_mode_value in ("judge", "consensus")
                and not participant_text
                and recipient_text
                and recipient_text != "*"
                and sender_member is not None
            ):
                resolved_recipient = self._resolve_sender_participant_locked(
                    recipient_text
                )
                if resolved_recipient is not None and (
                    resolved_recipient in members_before
                ):
                    recipient_participant = resolved_recipient
                elif recipient_text in members_before:
                    recipient_participant = recipient_text
            judge_auto_active = bool(conv["auto_relay"]) or (
                int(conv["auto_turns_used"] or 0)
                >= _effective_max(conv["max_turns"])
            )
            # Provider/channel replies (for example "openai" or a
            # "llama:<slot>" label) arrive with no resolvable registered
            # participant and keep the judge-plain consume path. A
            # registered outsider is resolvable but not a member: it
            # must neither enroll nor act as a judge/synthesizer.
            is_judge_nonmember_plain = bool(
                routing_mode_value in ("judge", "consensus")
                and not is_user
                and not participant_text
                and sender_member is None
                and sender_resolvable is None
                and judge_auto_active
                and normalized_kind != "status"
                and not sender_text.startswith("remote-mcp")
            )
            is_judge_member_broadcast = bool(
                routing_mode_value in ("judge", "consensus")
                and not is_user
                and not participant_text
                and sender_member is not None
                and not is_judge_sender
                and recipient_participant is None
            )
            is_judge_plain = bool(
                routing_mode_value in ("judge", "consensus")
                and not is_user
                and not participant_text
                and recipient_participant is None
                and (is_judge_sender or is_judge_nonmember_plain)
            )
            is_consensus_late_member = bool(
                is_consensus
                and not is_user
                and not participant_text
                and sender_member is not None
                and not is_judge_sender
                and recipient_participant is None
                and not is_done_sentinel
                and consensus_complete_before
            )
            consensus_synthesis_delivered = False
            effective_target = recipient_participant or participant_text
            if (
                not effective_target
                and not is_user
                and not is_judge_member_broadcast
                and not is_judge_plain
            ):
                # Auto-target plain messages while Auto-Talk is on, and also
                # while paused at the turn budget: _consume_auto_turn_locked
                # flips auto_relay off when the budget is spent, and an
                # over-budget plain message must pend exactly like an
                # explicit target instead of broadcasting.
                max_turns = _effective_max(conv["max_turns"])
                used_turns = int(conv["auto_turns_used"] or 0)
                auto_active = bool(conv["auto_relay"]) or (
                    used_turns >= max_turns
                )
                if auto_active and members_before:
                    if sender_member is not None:
                        mentioned: str | None = None
                        if routing_mode_value in ("mention", "round_robin"):
                            mentioned = routing.mention_target(
                                str(body),
                                [
                                    (
                                        entry["participant_id"],
                                        entry["display_label"],
                                    )
                                    for entry in participants_before
                                ],
                            )
                        if mentioned is not None and mentioned != sender_member:
                            effective_target = mentioned
                        elif routing_mode_value == "mention":
                            hub_target = routing.next_hub_target(
                                members_before, sender_member
                            )
                            if hub_target is not None:
                                effective_target = hub_target
                        elif routing_mode_value == "round_robin":
                            auto = routing.auto_target(
                                members_before, sender_member
                            )
                            if auto is not None:
                                effective_target = auto
            is_kickoff = False
            if (
                is_user
                and not participant_text
                and not effective_target
                and (effective_recipient is None or (
                    isinstance(effective_recipient, str)
                    and not effective_recipient.strip()
                ))
                and bool(conv["auto_relay"])
                and bool(conv["kickoff_first"])
                and members_before
            ):
                effective_target = members_before[0]
                is_kickoff = True
            if is_consensus_late_member:
                # A non-sentinel member reply after consensus completed
                # is a late reply: hold it for approval, spend no turn.
                stored_to_participant = None
                approval_state = "pending_approval"
                recipient_empty = effective_recipient is None or (
                    isinstance(effective_recipient, str)
                    and not effective_recipient.strip()
                )
                if recipient_empty:
                    effective_recipient = "*"
            elif is_judge_member_broadcast:
                stored_to_participant = None
                approval_state = None
                recipient_empty = effective_recipient is None or (
                    isinstance(effective_recipient, str)
                    and not effective_recipient.strip()
                )
                if recipient_empty:
                    effective_recipient = "*"
            elif is_judge_plain:
                if (
                    is_consensus
                    and consensus_complete_before
                    and synthesis_already_delivered
                ):
                    # A second plain judge message after the synthesis
                    # for this round was delivered pends, spends no turn,
                    # and does not re-deliver a synthesis.
                    approval_state = "pending_approval"
                else:
                    decision = (
                        _auto_decision
                        if _auto_decision is not None
                        else self._consume_auto_turn_locked(
                            int(conversation_id), is_user
                        )
                    )
                    if decision == "deliver":
                        approval_state = None
                    elif decision == "pend":
                        approval_state = "pending_approval"
                    else:
                        needs_approval = routing.relay_gate(
                            self.get_relay_mode(),
                            True,
                            is_user,
                        )
                        approval_state = (
                            "pending_approval" if needs_approval else None
                        )
                    if (
                        is_consensus
                        and is_judge_sender
                        and consensus_complete_before
                        and approval_state is None
                    ):
                        consensus_synthesis_delivered = True
                stored_to_participant = None
                recipient_empty = effective_recipient is None or (
                    isinstance(effective_recipient, str)
                    and not effective_recipient.strip()
                )
                if recipient_empty:
                    effective_recipient = "*"
            if effective_target:
                agent_row = self.connection.execute(
                    "SELECT name FROM agents WHERE participant_id = ?",
                    (effective_target,),
                ).fetchone()
                if participant_text and agent_row is None:
                    raise ValueError(f"unknown participant {participant_text!r}")
                stored_to_participant = effective_target
                recipient_empty = effective_recipient is None or (
                    isinstance(effective_recipient, str)
                    and not effective_recipient.strip()
                )
                # A stored target owns delivery; a caller-supplied recipient
                # string must not reroute the message elsewhere.
                if agent_row:
                    effective_recipient = str(agent_row["name"])
                elif recipient_empty:
                    effective_recipient = effective_target
                if is_kickoff:
                    approval_state = None
                else:
                    decision = (
                        _auto_decision
                        if _auto_decision is not None
                        else self._consume_auto_turn_locked(
                            int(conversation_id), is_user
                        )
                    )
                    if decision == "deliver":
                        approval_state = None
                    elif decision == "pend":
                        approval_state = "pending_approval"
                    else:
                        needs_approval = routing.relay_gate(
                            self.get_relay_mode(),
                            True,
                            is_user,
                        )
                        approval_state = (
                            "pending_approval" if needs_approval else None
                        )
            body_text = str(body)
            stored_body = body_text
            if (
                normalized_kind != "patch"
                and approval_state is None
                and (
                    stored_to_participant is not None or effective_recipient == "*"
                )
            ):
                member_count = len(members_before)
                if routing_mode_value == "round_robin":
                    prefix_applies = member_count >= 3
                else:
                    prefix_applies = member_count >= 2
                if prefix_applies:
                    sender_display = sender_text
                    member_entry = next(
                        (
                            entry
                            for entry in participants_before
                            if entry["participant_id"] == sender_member
                        ),
                        None,
                    )
                    if member_entry is not None:
                        sender_display = str(member_entry["display_label"])
                    elif not is_user:
                        display_candidate = sender_resolvable or sender_text
                        agent_row = self.connection.execute(
                            "SELECT display_label, participant_id FROM agents "
                            "WHERE participant_id = ?",
                            (display_candidate,),
                        ).fetchone()
                        if agent_row is None:
                            agent_row = self.connection.execute(
                                "SELECT display_label, participant_id FROM agents "
                                "WHERE name = ?",
                                (sender_text,),
                            ).fetchone()
                        if agent_row is not None:
                            label_value = agent_row["display_label"]
                            if label_value and str(label_value).strip():
                                sender_display = str(label_value)
                            elif agent_row["participant_id"]:
                                sender_display = str(agent_row["participant_id"])
                        elif sender_resolvable:
                            sender_display = sender_resolvable
                    sender_display = (
                        _sanitize_display_label(sender_display)
                        or str(sender_member or sender_resolvable or sender_text)
                    )
                    prefix = f"[{sender_display}]: "
                    if not body_text.startswith(prefix):
                        stored_body = prefix + body_text
            cursor = self.connection.execute(
                "INSERT INTO messages(conversation_id, sender, recipient, kind, body, "
                "reply_to, status, created_at, to_participant, approval_state) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(conversation_id), sender_text, effective_recipient,
                    normalized_kind, stored_body, reply_to, "sent", now,
                    stored_to_participant, approval_state,
                ),
            )
            mid = int(cursor.lastrowid)
            if sender_resolvable and not (
                routing_mode_value in ("judge", "consensus")
                and sender_member is None
                and sender_resolvable != judge_participant_value
            ):
                # In judge/consensus modes a non-member sender does not
                # enroll by sending; round_robin/mention keep auto-join.
                self._add_conversation_member_locked(
                    int(conversation_id), sender_resolvable
                )
            if stored_to_participant:
                self._add_conversation_member_locked(
                    int(conversation_id), stored_to_participant
                )
            self.connection.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, int(conversation_id)),
            )
            if consensus_synthesis_delivered:
                self.connection.execute(
                    "UPDATE conversations SET auto_relay = 0 WHERE id = ?",
                    (int(conversation_id),),
                )
                self._set_consensus_state_locked(
                    int(conversation_id), synthesized_after_id=mid
                )
            row = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages WHERE id = ?",
                (mid,),
            ).fetchone()
        return self._row_dict(row)

    def list_messages(
        self, conversation_id: int, since_id: int = 0, limit: int = 100
    ) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages "
                "WHERE conversation_id = ? AND id > ? ORDER BY id ASC LIMIT ?",
                (int(conversation_id), int(since_id or 0), _clamp_limit(limit)),
            ).fetchall()
        return [self._row_dict(row) for row in rows]

    def poll_messages(
        self, recipient: str, since_id: int = 0, limit: int = 100
    ) -> list[dict[str, Any]]:
        target = str(recipient or "").strip()
        if not target:
            raise ValueError("poll recipient is required")
        with self._lock:
            # A tab sender is stored under its participant_id while the
            # poller may use the agent name (and vice versa), so exclude
            # every identity spelling of the poller from their own mail.
            identities = [target]

            def _add_identity(value: Any) -> None:
                text = str(value).strip() if value else ""
                if text and text not in identities:
                    identities.append(text)

            row = self.connection.execute(
                "SELECT participant_id FROM agents WHERE name = ?", (target,)
            ).fetchone()
            if row is not None:
                _add_identity(row["participant_id"])
            row = self.connection.execute(
                "SELECT name FROM agents WHERE participant_id = ?", (target,)
            ).fetchone()
            if row is not None:
                _add_identity(row["name"])
            sender_placeholders = ", ".join("?" for _ in identities)
            to_placeholders = ", ".join("?" for _ in identities)
            rows = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages "
                f"WHERE id > ? AND sender NOT IN ({sender_placeholders}) "
                "AND (recipient = ? OR recipient IS NULL OR recipient = '*' "
                f"OR to_participant IN ({to_placeholders})) "
                "AND (approval_state IS NULL "
                "OR approval_state NOT IN ('pending_approval', 'rejected')) "
                "AND NOT EXISTS (SELECT 1 FROM conversations c "
                "WHERE c.id = messages.conversation_id AND c.status = 'deleted') "
                "ORDER BY id ASC LIMIT ?",
                (
                    int(since_id or 0),
                    *identities,
                    target,
                    *identities,
                    _clamp_limit(limit),
                ),
            ).fetchall()
        return [self._row_dict(row) for row in rows]

    def wait_for_messages(
        self,
        recipient_agent: str,
        timeout_seconds: float = 25,
        since_id: int = 0,
        poll_interval: float = 0.25,
    ) -> dict[str, Any]:
        timeout = float(timeout_seconds)
        if timeout < 0:
            raise ValueError("timeout_seconds must not be negative")
        if poll_interval <= 0:
            raise ValueError("poll_interval must be positive")
        effective = min(timeout, 30.0)
        deadline = time.monotonic() + effective
        while True:
            messages = self.poll_messages(recipient_agent, since_id=since_id)
            if messages:
                return {"messages": messages, "timed_out": False}
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {"messages": [], "timed_out": True}
            time.sleep(min(float(poll_interval), remaining))

    def list_pending_relay(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages "
                "WHERE approval_state = 'pending_approval' ORDER BY id ASC"
            ).fetchall()
        return [self._row_dict(row) for row in rows]

    def decide_relay(
        self,
        message_id: int,
        decision: str,
        body: str | None = None,
        guidance: str | None = None,
        decided_by: str | None = None,
    ) -> dict[str, Any]:
        normalized = str(decision or "").strip().lower()
        if normalized not in ("approve", "reject", "edit"):
            raise ValueError("decision must be 'approve', 'reject', or 'edit'")
        if normalized == "edit" and not str(body or "").strip():
            raise ValueError("edit decision requires a non-empty body")
        with self._lock, self._immediate():
            row = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages WHERE id = ?",
                (int(message_id),),
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown message {message_id}")
            if str(row["approval_state"] or "") != "pending_approval":
                raise ValueError(f"message {message_id} is not pending approval")
            now = _utc_now()
            cursor: sqlite3.Cursor
            if normalized == "approve":
                cursor = self.connection.execute(
                    "UPDATE messages SET approval_state = 'approved' "
                    "WHERE id = ? AND approval_state = 'pending_approval'",
                    (int(message_id),),
                )
            elif normalized == "reject":
                cursor = self.connection.execute(
                    "UPDATE messages SET approval_state = 'rejected' "
                    "WHERE id = ? AND approval_state = 'pending_approval'",
                    (int(message_id),),
                )
            else:
                cursor = self.connection.execute(
                    "UPDATE messages SET body = ?, approval_state = 'approved' "
                    "WHERE id = ? AND approval_state = 'pending_approval'",
                    (str(body), int(message_id)),
                )
            if cursor.rowcount != 1:
                raise ValueError(
                    f"message {message_id} is not pending approval"
                )
            guidance_message: dict[str, Any] | None = None
            if guidance is not None and str(guidance).strip():
                cursor = self.connection.execute(
                    "INSERT INTO messages(conversation_id, sender, recipient, kind, "
                    "body, reply_to, status, created_at, to_participant, "
                    "approval_state) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        int(row["conversation_id"]), "user", row["recipient"],
                        "guidance", str(guidance), int(message_id), "sent", now,
                        None, None,
                    ),
                )
                guidance_row = self.connection.execute(
                    f"SELECT {_MESSAGE_COLUMNS} FROM messages WHERE id = ?",
                    (int(cursor.lastrowid),),
                ).fetchone()
                guidance_message = self._row_dict(guidance_row)
            updated_row = self.connection.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages WHERE id = ?",
                (int(message_id),),
            ).fetchone()
        return {"message": self._row_dict(updated_row), "guidance_message": guidance_message}
