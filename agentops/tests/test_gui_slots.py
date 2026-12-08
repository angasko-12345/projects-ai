"""Free-tier GUI pieces: sidebar slot strip, Handoff, diff actions."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:  # `discover -s tests` puts tests/ on sys.path; direct runs do not.
    from tests.qt_display import destroy, make_context, qt_app, requires_qt, wait, wait_until
    from tests.test_gui_qt import REPOSITORY, FakeController
    from tests.test_gui_right_pane import PaneController
except ModuleNotFoundError:
    from qt_display import destroy, make_context, qt_app, requires_qt, wait, wait_until
    from test_gui_qt import REPOSITORY, FakeController
    from test_gui_right_pane import PaneController


@requires_qt
class SlotStripTest(unittest.TestCase):
    def test_pills_render_states_and_click_selects_worker(self):
        from agentops.gui.slots import SlotStrip

        qt_app()
        controller = FakeController()
        strip = SlotStrip(make_context(controller, REPOSITORY))
        self.addCleanup(destroy, strip)
        selected = []
        strip.worker_selected.connect(selected.append)
        strip.set_statuses(controller.worker_statuses(REPOSITORY))
        from PySide6.QtWidgets import QPushButton

        pill_buttons = strip.findChildren(QPushButton)
        self.assertEqual(
            [b.text() for b in pill_buttons],
            [
                "fake-ready · Ready",
                "slow · Cooldown · 00:00 UTC",
                "mock-echo · Ready",
            ],
        )
        pill_buttons[1].click()
        self.assertEqual(strip.selected_worker(), "slow")
        self.assertEqual(selected, ["slow"])
        self.assertIn("usage limit reached", pill_buttons[1].toolTip())


@requires_qt
class FreeTierWindowTest(unittest.TestCase):
    def _window(self, width=1440, height=900):
        from agentops.gui.settings import AppSettings
        from agentops.gui.shell import MainWindow

        qt_app()
        settings = AppSettings()
        settings.touch_repository(REPOSITORY)
        self.controller = PaneController()
        settings_dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, settings_dir, ignore_errors=True)
        window = MainWindow(
            self.controller, settings=settings, settings_file=settings_dir / "s.json"
        )
        self.addCleanup(self._teardown, window)
        window.resize(width, height)
        window.show()
        window.navigate("workflows")
        view = window._views["workflows"]
        self.assertTrue(wait_until(lambda: bool(view._transcript.model().get("blocks"))))
        wait(50)
        return window, view

    def _teardown(self, window):
        from PySide6.QtWidgets import QMessageBox

        with patch(
            "agentops.gui.shell.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes
        ):
            destroy(window)

    def called(self, name):
        return [call[1] for call in self.controller.calls if call[0] == name]

    def test_slot_strip_lives_in_sidebar_and_populates(self):
        window, view = self._window()
        strip = window._slot_strip
        self.assertTrue(window._sidebar.isAncestorOf(strip))
        self.assertTrue(wait_until(lambda: len(strip.statuses()) == 3))
        self.assertEqual(strip.statuses()[1]["state"], "cooldown")

    def test_handoff_uses_strip_selection(self):
        window, view = self._window()
        self.assertEqual(view._handoff.text(), "Handoff")
        strip = window._slot_strip
        self.assertTrue(wait_until(lambda: len(strip.statuses()) == 3))
        from PySide6.QtWidgets import QPushButton

        strip.findChildren(QPushButton)[0].click()
        self.assertEqual(strip.selected_worker(), "fake-ready")
        view._handoff.setEnabled(True)  # canned workflow counts as running
        view._handoff.click()
        self.assertTrue(wait_until(lambda: bool(self.called("handoff_workflow"))))
        self.assertEqual(self.called("handoff_workflow"), [(REPOSITORY, "wf-1", "fake-ready")])

    def test_continue_starts_one_more_turn(self):
        window, view = self._window()
        self.assertEqual(view._continue_turn.text(), "Continue")
        view._continue_turn.setEnabled(True)  # canned workflow counts as running
        view._continue_turn.click()
        self.assertTrue(wait_until(lambda: bool(self.called("continue_workflow"))))
        self.assertEqual(self.called("continue_workflow"), [(REPOSITORY, "wf-1")])

    def test_diff_actions_merge_and_discard_through_confirms(self):
        window, view = self._window()
        pane = view._records
        self.assertTrue(wait_until(lambda: bool(pane._diff.files())))
        # While the workflow is live the actions stay blocked (the pane
        # and the handlers agree); once it settles they enable together.
        pane.set_running(True)
        view._live_running = True
        self.assertFalse(pane._apply_merge.isEnabled())
        pane.set_running(False)
        view._live_running = False
        self.assertTrue(pane._apply_merge.isEnabled())
        self.assertTrue(pane._discard.isEnabled())
        with patch("agentops.gui.views.workflows._confirm", return_value=True):
            pane._apply_merge.click()
            self.assertTrue(wait_until(lambda: bool(self.called("retry_merge"))))
            # The merge callback refreshes the payload, which re-applies the
            # canned running state and re-arms the guard. Re-settle right
            # before the discard click (same GUI-thread turn, so no payload
            # delivery can interleave) instead of racing the refresh.
            pane.set_running(False)
            view._live_running = False
            pane._discard.click()
            self.assertTrue(
                wait_until(lambda: bool(self.called("cleanup_worktree")), timeout_ms=5000)
            )


if __name__ == "__main__":
    unittest.main()
