"""SQLite persistence for workflows, tasks, execution events, and agent runs."""

# ruff: noqa: F401

# Package layout (pure move from the former single-module state.py):
#   _json.py        JSON helpers (_jsonable, _json, _loads)
#   migrations.py   SchemaMixin: schema creation + additive migrations
#   workflows.py    WorkflowTaskMixin: workflows and tasks
#   events.py       EventMixin: legacy + typed events
#   artifacts.py    ArtifactMixin
#   agent_runs.py   AgentRunMixin (+ cooldowns) and StateAgentRunObserver
#   verification.py VerificationMixin: runs, checks, reports
#   failures.py     FailureMixin
#   worktrees.py    WorktreeRefMixin
# StateStore keeps the connection lifecycle and cross-domain recovery.

# The imports below are deliberately broader than this module needs: they
# keep every name that `from agentops.state import X` resolved before the
# split importable (and `agentops.state.tempfile` patchable).
from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from ..agent_run import (
    AgentRun,
    AgentRunContext,
    AgentRunOutcome,
    AgentRunRelationship,
    AgentRunStatus,
    TERMINAL_STATUSES,
)
from ..artifacts import Artifact, ArtifactKind, ArtifactMetadata
from ..events import Event, EventBus, EventSeverity, EventType, coerce_event
from ..failure import (
    Failure,
    FailureCategory,
    FailureSeverity,
    FailureSource,
    RecoveryState,
    RepairAction,
)
from ..execution_model import (
    StateTransitionError,
    assert_agent_run_transition,
    assert_no_fabricated_success,
)
from ..git import WorktreeRef
from ..tasks import Task, TaskStatus, Workflow, utc_now
from ..verification_model import (
    VerificationCheck,
    VerificationCheckClass,
    VerificationCheckStatus,
    VerificationExecutionPolicy,
    VerificationProfile,
    VerificationProfileMode,
    VerificationReport,
    VerificationReportStatus,
    VerificationRun,
    VerificationRunStatus,
    profile_to_dict,
)

from ._json import _json, _jsonable, _jsonable_key, _loads, _safe_json_repr
from .agent_runs import AgentRunMixin, StateAgentRunObserver
from .artifacts import ArtifactMixin
from .events import EventMixin
from .failures import FailureMixin
from .migrations import SchemaMixin
from .verification import VerificationMixin
from .workflows import WorkflowTaskMixin
from .worktrees import WorktreeRefMixin


class StateStore(
    SchemaMixin,
    WorkflowTaskMixin,
    EventMixin,
    ArtifactMixin,
    AgentRunMixin,
    VerificationMixin,
    FailureMixin,
    WorktreeRefMixin,
):
    def __init__(self, database_path: str | Path, event_bus: EventBus | None = None):
        self.database_path = str(database_path)
        self._event_bus = event_bus
        if self.database_path != ":memory:":
            parent = Path(self.database_path).parent
            try:
                parent.mkdir(parents=True, exist_ok=True)
            except OSError as error:
                raise OSError(
                    f"AgentOps cannot use state directory {parent}: {error.strerror or error}"
                ) from error
            # SQLite opens with WAL, which needs directory write access
            # even for reads. Probe first so an unusable location fails
            # here with the path in the message instead of surfacing as
            # a raw "unable to open database file" on first load.
            try:
                with tempfile.NamedTemporaryFile(
                    dir=str(parent), prefix=".agentops-write-probe-", delete=True
                ):
                    pass
            except OSError as error:
                raise OSError(
                    f"AgentOps cannot write to state directory {parent}: {error.strerror or error}"
                ) from error
        # RLock (not Lock): public methods nest (e.g. ready_tasks -> update_task).
        # check_same_thread=False + the lock make one store safe to share
        # across threads; across processes the conditional UPDATE in
        # claim_task is the atomicity guarantee (serialized by SQLite).
        self._lock = threading.RLock()
        # In-process active-workflow registry, refcounted per workflow id.
        # WorkflowEngine.execute/run_high_level register here for the whole
        # operation so this store's detector and recovery passes skip a
        # workflow that is merely between waves in THIS process. Limitation:
        # the registry lives on one StateStore instance in one process, so a
        # manual `agentops recover` from another process (empty registry) can
        # still reap a live between-waves workflow. That timeliness-blind
        # behavior predates this registry and is not worsened by it.
        self._active_workflow_counts: dict[str, int] = {}
        self._closed = False
        self.connection = self._open_with_retry()

    def register_active_workflow(self, workflow_id: str) -> None:
        """Mark ``workflow_id`` as executing in this process on this store."""
        if not workflow_id:
            return
        with self._lock:
            counts = getattr(self, "_active_workflow_counts", None)
            if counts is None:
                counts = {}
                self._active_workflow_counts = counts
            counts[workflow_id] = counts.get(workflow_id, 0) + 1

    def unregister_active_workflow(self, workflow_id: str) -> None:
        """Drop one ``register_active_workflow`` mark for ``workflow_id``."""
        if not workflow_id:
            return
        with self._lock:
            counts = getattr(self, "_active_workflow_counts", None) or {}
            remaining = counts.get(workflow_id, 0) - 1
            if remaining > 0:
                counts[workflow_id] = remaining
            else:
                counts.pop(workflow_id, None)

    def active_workflow_ids(self) -> frozenset[str]:
        """Workflow ids currently marked active on this store instance."""
        counts = getattr(self, "_active_workflow_counts", None) or {}
        with self._lock:
            return frozenset(counts)

    def _open_with_retry(self) -> sqlite3.Connection:
        # Concurrent first-open of one database file can hit SQLITE_LOCKED
        # (journal-mode change, DDL snapshot conflicts), which busy_timeout
        # does not cover. Everything below is idempotent (IF NOT EXISTS +
        # OR IGNORE), so retry the whole open; failed attempts are closed
        # to avoid leaking file handles.
        attempts = 8
        delay = 0.05
        last_error: sqlite3.OperationalError | None = None
        for attempt in range(attempts):
            connection = sqlite3.connect(self.database_path, timeout=30, check_same_thread=False)
            connection.row_factory = sqlite3.Row
            self.connection = connection
            try:
                connection.execute("PRAGMA foreign_keys = ON")
                connection.execute("PRAGMA busy_timeout = 30000")
                if self.database_path != ":memory:":
                    connection.execute("PRAGMA journal_mode = WAL")
                self._initialize()
                return connection
            except sqlite3.OperationalError as error:
                last_error = error
                try:
                    connection.rollback()
                except sqlite3.Error:
                    pass
                try:
                    connection.close()
                except sqlite3.Error:
                    pass
                if attempt == attempts - 1:
                    break
                time.sleep(delay)
                delay *= 2
        raise last_error  # type: ignore[misc]

    def close(self) -> None:
        with self._lock:
            self.connection.close()
            self._closed = True

    def ensure_open(self) -> None:
        """Reopen the connection after :meth:`close`, without repeating setup.

        The GUI controller checks one cached store out per read and closes
        its connection on check-in (releasing the file handle), so reopening
        must be cheap: a fresh connection plus pragmas, and the additive
        migrations only when the schema is missing entirely (a brand-new or
        replaced database file). The directory creation and write probe from
        ``__init__`` ran once when the store was first opened for its path
        and are not repeated here.
        """
        with self._lock:
            if not getattr(self, "_closed", False):
                return
            connection = sqlite3.connect(self.database_path, timeout=30, check_same_thread=False)
            connection.row_factory = sqlite3.Row
            self.connection = connection
            try:
                connection.execute("PRAGMA foreign_keys = ON")
                connection.execute("PRAGMA busy_timeout = 30000")
                if self.database_path != ":memory:":
                    connection.execute("PRAGMA journal_mode = WAL")
                if self.database_path == ":memory:" or not self._schema_present():
                    self._initialize()
            except BaseException:
                try:
                    connection.close()
                except sqlite3.Error:
                    pass
                raise
            self._closed = False

    def _schema_present(self) -> bool:
        try:
            row = self.connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'workflows'"
            ).fetchone()
        except sqlite3.Error:
            return False
        return row is not None

    def _count_excluding_active(self, query: str, params: tuple, active: frozenset[str]) -> int:
        """COUNT query over rows whose workflow_id is not marked active."""
        if active:
            placeholders = ",".join("?" for _ in active)
            query += f" AND (workflow_id IS NULL OR workflow_id NOT IN ({placeholders}))"
            params = (*params, *sorted(active))
        with self._lock:
            row = self.connection.execute(query, params).fetchone()
        return int(row["total"])

    def count_interrupted_work(self) -> dict[str, int]:
        """Read-only mirror of the ``recover_all()`` predicates.

        Counts exactly the rows each recovery pass would reap (agent runs
        PENDING/STARTING/RUNNING, verification runs PENDING/RUNNING, and the
        tasks ``recover_tasks`` would terminalize: RUNNING tasks plus the
        PENDING tasks of interrupted workflows) without mutating anything,
        so surfaces can advertise interrupted work before an operator
        confirms recovery. Rows belonging to workflows marked active on
        this store instance are excluded. Keep the predicates identical to
        the ``recover_*`` queries; ``tests/test_state.py`` guards parity.
        """
        active = self.active_workflow_ids()
        runs = self._count_excluding_active(
            "SELECT COUNT(*) AS total FROM agent_runs WHERE status IN (?, ?, ?)",
            (AgentRunStatus.PENDING, AgentRunStatus.STARTING, AgentRunStatus.RUNNING),
            active,
        )
        verifications = self._count_excluding_active(
            "SELECT COUNT(*) AS total FROM verification_runs WHERE status IN (?, ?)",
            (VerificationRunStatus.PENDING, VerificationRunStatus.RUNNING),
            active,
        )
        plan = self._interrupted_task_plan()
        return {
            "agent_runs": runs,
            "verification_runs": verifications,
            "tasks": sum(len(tasks) for tasks in plan.values()),
            "workflows": len(plan),
        }

    def recover_all(self) -> dict[str, int]:
        """Run every crash-recovery pass and return counts.

        Covers agent execution, verification, and task-level interruption
        (which subsumes review-role tasks and between-waves workflows).
        Worktree creation, Git operation, and merge interruptions surface
        as task-level recoveries with preserved worktrees; callers record
        Failure rows with the matching InterruptionContext for precise
        RecoveryState accounting. ``workflows`` counts the distinct
        workflows whose tasks this pass terminalized.
        """

        agent_runs = self.recover_agent_runs()
        verifications = self.recover_verification_runs()
        tasks = self.recover_tasks()
        return {
            "agent_runs": len(agent_runs),
            "verification_runs": len(verifications),
            "tasks": len(tasks),
            "workflows": len({task.workflow_id for task in tasks}),
        }


__all__ = ["StateAgentRunObserver", "StateStore"]
