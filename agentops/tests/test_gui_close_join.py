"""Window-close join bounds for an active operation (Phase 5).

On close during a run the shell triggers the existing cancel, then joins
the operation worker with OPERATION_CLOSE_JOIN_TIMEOUT_SECONDS.  A
cooperative worker is joined; a stuck worker is abandoned after the bound
and the close still proceeds (process exit closes job handles).  Idle
close never joins.  All waits are bounded and no real agent subprocess
is started.
"""

from __future__ import annotations

import threading
import time
import unittest
from unittest.mock import patch

try:  # `discover -s tests` puts tests/ on sys.path; direct runs do not.
    from tests.qt_display import destroy, qt_app, requires_qt, wait
    from tests.test_gui_qt import REPOSITORY, FakeController
except ModuleNotFoundError:
    from qt_display import destroy, qt_app, requires_qt, wait
    from test_gui_qt import REPOSITORY, FakeController


@requires_qt
class GuiCloseJoinTests(unittest.TestCase):
    def setUp(self):
        from agentops.gui.settings import AppSettings
        from agentops.gui.shell import MainWindow

        qt_app()
        self.controller = FakeController()
        settings = AppSettings()
        settings.touch_repository(REPOSITORY)
        self.window = MainWindow(self.controller, settings=settings)
        self.addCleanup(self._teardown)
        self.window.show()
        wait(50)

    def _teardown(self):
        from PySide6.QtWidgets import QMessageBox

        with patch(
            "agentops.gui.shell.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes
        ):
            destroy(self.window)

    def _wire_worker(self, thread, joined_timeouts):
        def join_operation(timeout=None):
            joined_timeouts.append(timeout)
            thread.join(timeout)
            return not thread.is_alive()

        self.controller.join_operation = join_operation
        self.controller.operation_thread = thread

    def test_close_join_bound_is_five_seconds(self):
        from agentops.gui.shell import OPERATION_CLOSE_JOIN_TIMEOUT_SECONDS

        self.assertEqual(OPERATION_CLOSE_JOIN_TIMEOUT_SECONDS, 5.0)

    def test_close_joins_cooperative_worker_after_cancel(self):
        from PySide6.QtWidgets import QMessageBox

        cancel_event = threading.Event()
        finished = threading.Event()

        def worker():
            cancel_event.wait(timeout=10)
            finished.set()

        thread = threading.Thread(target=worker, daemon=True, name="close-join-cooperative")
        joined_timeouts: list[object] = []
        self._wire_worker(thread, joined_timeouts)
        self.controller.cancel = lambda: cancel_event.set()  # noqa: SLF001 - fake seam
        thread.start()
        self.window._mark_operation(True, "Running...")
        started = time.monotonic()
        with (
            patch(
                "agentops.gui.shell.OPERATION_CLOSE_JOIN_TIMEOUT_SECONDS",
                5.0,
            ),
            patch(
                "agentops.gui.shell.QMessageBox.question",
                return_value=QMessageBox.StandardButton.Yes,
            ),
        ):
            self.window.close()
        elapsed = time.monotonic() - started
        self.assertTrue(finished.is_set(), "cooperative worker was not joined to completion")
        self.assertFalse(thread.is_alive())
        self.assertEqual(joined_timeouts, [5.0])
        self.assertLess(elapsed, 5.0)
        self.assertFalse(self.window.isVisible())

    def test_close_proceeds_within_bound_when_worker_is_stuck(self):
        from PySide6.QtWidgets import QMessageBox

        release = threading.Event()

        def worker():
            release.wait(timeout=30)

        thread = threading.Thread(target=worker, daemon=True, name="close-join-stuck")
        joined_timeouts: list[object] = []
        self._wire_worker(thread, joined_timeouts)
        self.controller.cancel = lambda: None  # stuck worker ignores cancel
        thread.start()
        self.window._mark_operation(True, "Running...")
        try:
            started = time.monotonic()
            with (
                patch(
                    "agentops.gui.shell.OPERATION_CLOSE_JOIN_TIMEOUT_SECONDS",
                    0.4,
                ),
                patch(
                    "agentops.gui.shell.QMessageBox.question",
                    return_value=QMessageBox.StandardButton.Yes,
                ),
            ):
                self.window.close()
            elapsed = time.monotonic() - started
            self.assertEqual(joined_timeouts, [0.4])
            self.assertGreaterEqual(elapsed, 0.35)
            self.assertLess(elapsed, 3.0, "close must return within bound + slack")
            self.assertTrue(thread.is_alive(), "stuck worker should be abandoned, not killed")
            self.assertFalse(self.window.isVisible(), "close must proceed past the bound")
        finally:
            release.set()
            thread.join(timeout=5)
        self.assertFalse(thread.is_alive())

    def test_idle_close_neither_asks_nor_joins(self):
        from PySide6.QtWidgets import QMessageBox

        release = threading.Event()
        thread = threading.Thread(
            target=lambda: release.wait(timeout=30), daemon=True, name="close-join-idle"
        )
        joined_timeouts: list[object] = []
        self._wire_worker(thread, joined_timeouts)
        thread.start()
        try:
            self.assertFalse(self.window._active)
            started = time.monotonic()
            with patch(
                "agentops.gui.shell.QMessageBox.question",
                return_value=QMessageBox.StandardButton.Yes,
            ) as question:
                self.window.close()
            self.assertLess(time.monotonic() - started, 2.0)
            question.assert_not_called()
            self.assertEqual(joined_timeouts, [])
            self.assertFalse(self.window.isVisible())
        finally:
            release.set()
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
