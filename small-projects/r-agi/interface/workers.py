"""Background task execution for the Qt interface.

Rule-based answers are usually instant, but SymPy, Matplotlib, PDF parsing and
speech synthesis can block. Those run on a QThreadPool so the window never
freezes. Results are marshalled back to the GUI thread with queued connections.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot

logger = logging.getLogger(__name__)


class WorkerSignals(QObject):
    """Signals emitted by one background job."""

    started = Signal()
    finished = Signal(object)
    failed = Signal(str)


class Worker(QRunnable):
    """Runs a callable on a pool thread and reports success or failure."""

    def __init__(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        super().__init__()
        self._function = function
        self._args = args
        self._kwargs = kwargs
        self.signals = WorkerSignals()
        self.setAutoDelete(True)

    @Slot()
    def run(self) -> None:  # noqa: D401 - Qt entry point
        self.signals.started.emit()
        try:
            result = self._function(*self._args, **self._kwargs)
        except Exception as exc:  # noqa: BLE001 - report, never crash the pool
            logger.exception("Background task failed: %s", getattr(self._function, "__name__", self._function))
            message = str(exc).strip() or exc.__class__.__name__
            self.signals.failed.emit(message)
        else:
            self.signals.finished.emit(result)


class TaskRunner(QObject):
    """Small facade over QThreadPool with main-thread callbacks."""

    def __init__(self, parent: QObject | None = None, *, max_threads: int = 3) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(1, int(max_threads)))
        self._active: set[Worker] = set()

    def run(
        self,
        function: Callable[..., Any],
        *args: Any,
        on_result: Callable[[Any], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        on_started: Callable[[], None] | None = None,
        **kwargs: Any,
    ) -> Worker:
        """Start ``function`` in the pool and deliver callbacks on the GUI thread."""

        worker = Worker(function, *args, **kwargs)
        self._active.add(worker)

        def handle_result(payload: Any) -> None:
            self._active.discard(worker)
            if on_result is None:
                return
            try:
                on_result(payload)
            except Exception:  # noqa: BLE001 - a bad callback must not kill the loop
                logger.exception("Result callback failed")

        def handle_error(message: str) -> None:
            self._active.discard(worker)
            if on_error is None:
                return
            try:
                on_error(message)
            except Exception:  # noqa: BLE001
                logger.exception("Error callback failed")

        def handle_started() -> None:
            if on_started is not None:
                try:
                    on_started()
                except Exception:  # noqa: BLE001
                    logger.exception("Start callback failed")

        worker.signals.finished.connect(handle_result, Qt.ConnectionType.QueuedConnection)
        worker.signals.failed.connect(handle_error, Qt.ConnectionType.QueuedConnection)
        worker.signals.started.connect(handle_started, Qt.ConnectionType.QueuedConnection)

        self._pool.start(worker)
        return worker

    def busy(self) -> bool:
        return bool(self._active)

    def wait_for_done(self, msecs: int = 3000) -> bool:
        """Block (briefly) while shutting down so workers release the database."""

        return self._pool.waitForDone(int(msecs))


__all__ = ["Worker", "WorkerSignals", "TaskRunner"]
