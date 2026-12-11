"""BridgeStore approvals mixin: Approval requests and decisions."""

from __future__ import annotations

import json
from typing import Any
from ._helpers import (
    _utc_now,
    _parse_json,
    _redact,
)

class ApprovalMixin:

    def create_approval(
        self,
        action: str,
        summary: str,
        payload: Any = None,
        requested_by: str | None = None,
    ) -> dict[str, Any]:
        action_text = str(action or "").strip()
        if not action_text:
            raise ValueError("approval action is required")
        try:
            if payload is None:
                stored_payload: Any = {}
            elif isinstance(payload, dict):
                stored_payload = _redact(payload)
            elif isinstance(payload, str):
                parsed = _parse_json(payload, payload)
                stored_payload = _redact(parsed) if isinstance(parsed, dict) else parsed
            else:
                stored_payload = _redact(payload)
            payload_text = stored_payload if isinstance(stored_payload, str) else json.dumps(
                stored_payload, ensure_ascii=False
            )
        except RecursionError as error:
            raise ValueError("approval payload is too deeply nested") from error
        now = _utc_now()
        with self._lock:
            cursor = self.connection.execute(
                "INSERT INTO approvals(action, summary, payload, status, "
                "requested_by, decided_by, created_at, decided_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (action_text, str(summary or ""), payload_text, "pending",
                 requested_by, None, now, None),
            )
            aid = int(cursor.lastrowid)
        approval = self.get_approval(aid)
        assert approval is not None
        return approval

    def get_approval(self, approval_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT id, action, summary, payload, status, requested_by, "
                "decided_by, created_at, decided_at FROM approvals WHERE id = ?",
                (int(approval_id),),
            ).fetchone()
        if row is None:
            return None
        result = self._row_dict(row)
        result["payload"] = _parse_json(result["payload"], {})
        return result

    def list_approvals(self, status: str | None = None) -> list[dict[str, Any]]:
        query = (
            "SELECT id, action, summary, payload, status, requested_by, "
            "decided_by, created_at, decided_at FROM approvals"
        )
        params: tuple[Any, ...] = ()
        if status:
            query += " WHERE status = ?"
            params = (str(status),)
        query += " ORDER BY id DESC"
        with self._lock:
            rows = self.connection.execute(query, params).fetchall()
        approvals = []
        for row in rows:
            item = self._row_dict(row)
            item["payload"] = _parse_json(item["payload"], {})
            approvals.append(item)
        return approvals

    def decide_approval(
        self, approval_id: int, decision: str, decided_by: str | None = None
    ) -> dict[str, Any]:
        normalized = str(decision or "").strip().lower()
        mapping = {
            "approved": "approved",
            "approve": "approved",
            "rejected": "rejected",
            "reject": "rejected",
        }
        if normalized not in mapping:
            raise ValueError("decision must be 'approved' or 'rejected'")
        final = mapping[normalized]
        with self._lock, self._immediate():
            row = self.connection.execute(
                "SELECT status FROM approvals WHERE id = ?", (int(approval_id),)
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown approval {approval_id}")
            if str(row["status"]) != "pending":
                raise ValueError(f"approval {approval_id} is already decided")
            cursor = self.connection.execute(
                "UPDATE approvals SET status = ?, decided_by = ?, decided_at = ? "
                "WHERE id = ? AND status = 'pending'",
                (final, decided_by, _utc_now(), int(approval_id)),
            )
            if cursor.rowcount != 1:
                raise ValueError(f"approval {approval_id} is already decided")
        approval = self.get_approval(int(approval_id))
        assert approval is not None
        return approval
