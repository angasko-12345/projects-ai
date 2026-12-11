"""BridgeStore tasks mixin: Tasks and context entries."""

from __future__ import annotations

from typing import Any
from .. import routing
from ._helpers import (
    _utc_now,
)

class TaskMixin:

    def create_task(
        self,
        title: str,
        body: str = "",
        assigned_to: str | None = None,
        required_capability: str | None = None,
        project_id: int | None = None,
        conversation_id: int | None = None,
        priority: int = 0,
        created_by: str | None = None,
    ) -> dict[str, Any]:
        title_text = str(title or "").strip()
        if not title_text:
            raise ValueError("task title is required")
        assignee = assigned_to
        if assignee is None:
            assignee = routing.choose_task_assignee(
                self.list_agents(), required_capability=required_capability
            )
        now = _utc_now()
        with self._lock:
            if project_id is not None:
                found = self.connection.execute(
                    "SELECT id FROM projects WHERE id = ?", (int(project_id),)
                ).fetchone()
                if found is None:
                    raise KeyError(f"unknown project {project_id}")
            if conversation_id is not None:
                found = self.connection.execute(
                    "SELECT id FROM conversations WHERE id = ?",
                    (int(conversation_id),),
                ).fetchone()
                if found is None:
                    raise KeyError(f"unknown conversation {conversation_id}")
            cursor = self.connection.execute(
                "INSERT INTO tasks(project_id, conversation_id, title, body, "
                "assigned_to, status, priority, required_capability, created_by, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (project_id, conversation_id, title_text, str(body or ""), assignee,
                 "open", int(priority or 0), required_capability, created_by, now, now),
            )
            tid = int(cursor.lastrowid)
        task = self.get_task(tid)
        assert task is not None
        return task

    def get_task(self, task_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT id, project_id, conversation_id, title, body, assigned_to, "
                "status, priority, required_capability, created_by, created_at, "
                "updated_at FROM tasks WHERE id = ?",
                (int(task_id),),
            ).fetchone()
        return self._row_dict(row) if row else None

    def list_tasks(
        self, status: str | None = None, assigned_to: str | None = None
    ) -> list[dict[str, Any]]:
        query = (
            "SELECT id, project_id, conversation_id, title, body, assigned_to, "
            "status, priority, required_capability, created_by, created_at, "
            "updated_at FROM tasks"
        )
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(str(status))
        if assigned_to:
            clauses.append("assigned_to = ?")
            params.append(str(assigned_to))
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY priority DESC, id ASC"
        with self._lock:
            rows = self.connection.execute(query, tuple(params)).fetchall()
        return [self._row_dict(row) for row in rows]

    def set_task_status(
        self, task_id: int, status: str, actor: str | None = None
    ) -> dict[str, Any]:
        target = str(status or "").strip().lower()
        with self._lock, self._immediate():
            row = self.connection.execute(
                "SELECT status FROM tasks WHERE id = ?", (int(task_id),)
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown task {task_id}")
            current_status = str(row["status"])
            routing.validate_task_transition(current_status, target)
            now = _utc_now()
            cursor = self.connection.execute(
                "UPDATE tasks SET status = ?, updated_at = ? "
                "WHERE id = ? AND status = ?",
                (target, now, int(task_id), current_status),
            )
            if cursor.rowcount != 1:
                raise ValueError(
                    f"task cannot move from {current_status!r} to {target!r}"
                )
        task = self.get_task(int(task_id))
        assert task is not None
        return task

    def add_context(
        self,
        project_id: int,
        key: str,
        body: str,
        author: str | None = None,
    ) -> dict[str, Any]:
        key_text = str(key or "").strip()
        if not key_text:
            raise ValueError("context key is required")
        now = _utc_now()
        with self._lock:
            cursor = self.connection.execute(
                "INSERT INTO context_entries(project_id, author, key, body, "
                "created_at) VALUES (?, ?, ?, ?, ?)",
                (int(project_id), author, key_text, str(body), now),
            )
            eid = int(cursor.lastrowid)
            row = self.connection.execute(
                "SELECT id, project_id, author, key, body, created_at "
                "FROM context_entries WHERE id = ?",
                (eid,),
            ).fetchone()
        return self._row_dict(row)

    def list_context(self, project_id: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.connection.execute(
                "SELECT id, project_id, author, key, body, created_at "
                "FROM context_entries WHERE project_id = ? ORDER BY id ASC",
                (int(project_id),),
            ).fetchall()
        return [self._row_dict(row) for row in rows]
