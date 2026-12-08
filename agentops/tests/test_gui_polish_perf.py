"""GUI polish + perf regressions: blank live card, detect counts, Agents
geometry, in-memory draft preservation, and the poll/probe/store guards."""

from __future__ import annotations

import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

try:  # `discover -s tests` puts tests/ on sys.path; direct runs do not.
    from tests.qt_display import destroy, make_context, qt_app, requires_qt, wait, wait_until
    from tests.test_gui_qt import (
        PROFILES,
        REPOSITORY,
        TASKS,
        VERIFICATIONS,
        WORKFLOW,
        FakeController,
    )
except ModuleNotFoundError:
    from qt_display import destroy, make_context, qt_app, requires_qt, wait, wait_until
    from test_gui_qt import PROFILES, REPOSITORY, TASKS, VERIFICATIONS, WORKFLOW, FakeController


class DetectSummaryTests(unittest.TestCase):
    """Controller detect summary + registry probe cache (no Qt needed)."""

    def _controller(self):
        from agentops.config import AppConfig
        from agentops.gui_controller.controller import AgentOpsController

        return AgentOpsController(config=AppConfig({}, {}, (), max_attempts=1, concurrency=1))

    def test_detect_summary_counts_available_of_configured(self):
        class FakeRegistry:
            def __init__(self, config):
                self.config = config

            def detect(self, refresh=False):
                return {f"agent-{i}": SimpleNamespace(available=i < 5) for i in range(10)}

        with patch("agentops.gui_controller.AgentRegistry", FakeRegistry):
            summary = self._controller().detect_agents()
        self.assertEqual(summary["configured"], 10)
        self.assertEqual(summary["available"], [f"agent-{i}" for i in range(5)])

    def test_profiles_probe_once_and_redetect_refreshes(self):
        calls = {"construct": 0, "detect": 0, "refresh_args": []}

        class CountingRegistry:
            def __init__(self, config):
                calls["construct"] += 1
                self.config = config
                self._cached = None

            def detect(self, refresh=False):
                if self._cached is not None and not refresh:
                    return self._cached
                calls["detect"] += 1
                calls["refresh_args"].append(refresh)
                self._cached = {"only": SimpleNamespace(available=True)}
                return self._cached

            def profiles(self, refresh=False):
                self.detect(refresh=refresh)
                return {}

        controller = self._controller()
        with patch("agentops.gui_controller.AgentRegistry", CountingRegistry):
            self.assertEqual(controller.list_agent_profiles(), [])
            self.assertEqual(controller.list_agent_profiles(), [])
            self.assertEqual(calls["construct"], 1)
            self.assertEqual(calls["detect"], 1)
            controller.detect_agents(refresh=True)
            self.assertEqual(calls["detect"], 2)
            self.assertEqual(calls["refresh_args"][-1], True)


@requires_qt
class DetectToastTest(unittest.TestCase):
    def test_redetect_toast_reports_available_of_configured(self):
        from agentops.gui.views.agents import AgentsView

        qt_app()
        recorded_refresh = []

        class StubController:
            def list_agent_profiles(self):
                return list(PROFILES)

            def detect_agents(self, refresh=False):
                recorded_refresh.append(refresh)
                return {"available": ["a"] * 5, "configured": 10}

        context = make_context(StubController(), repository=REPOSITORY)
        view = AgentsView(context)
        self.addCleanup(destroy, view)
        view.show()
        view._redetect()
        self.assertTrue(
            wait_until(
                lambda: (
                    ("Detection finished", "5 available of 10 configured.", "success")
                    in context.bridge.toasts
                )
            )
        )
        self.assertEqual(recorded_refresh, [True])


@requires_qt
class LiveCardOverviewTest(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.controller = FakeController()
        self.context = make_context(self.controller, repository=REPOSITORY)
        from agentops.gui.views.workflows import WorkflowsView

        self.view = WorkflowsView(self.context)
        self.view.resize(1200, 800)
        self.view.show()
        self.addCleanup(destroy, self.view)

    def _set_workflows(self, rows):
        self.controller.list_workflows = lambda directory, limit=25, offset=0, status=None: {
            "total": len(rows),
            "limit": limit,
            "offset": offset,
            "workflows": rows,
        }

    def test_empty_repository_hides_overview_then_payload_shows_it(self):
        self.assertTrue(self.view._overview.isHidden())
        self._set_workflows([])
        self.view.refresh()
        self.assertTrue(
            wait_until(lambda: self.controller.calls and self.view._list.proxy.rowCount() == 0)
        )
        wait(100)
        self.assertTrue(self.view._overview.isHidden())
        self.assertEqual(self.view._live._stage_label.text(), "")

        self._set_workflows([WORKFLOW])
        self.view.refresh()
        self.assertTrue(wait_until(lambda: self.view._overview.isVisible()))

    def test_delete_last_workflow_resets_the_card(self):
        self.view.refresh()
        self.assertTrue(wait_until(lambda: self.view._overview.isVisible()))
        self.controller.delete_workflow = lambda directory, workflow_id: {"id": workflow_id}
        self._set_workflows([])
        from PySide6.QtWidgets import QMessageBox

        with patch(
            "agentops.gui.views.workflows.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ):
            self.assertTrue(wait_until(lambda: self.view._current_id == "wf-1"))
            self.view._delete_workflow()
        self.assertTrue(wait_until(lambda: self.view._overview.isHidden()))
        self.assertEqual(self.view._live._stage_label.text(), "")


@requires_qt
class AgentsGeometryTest(unittest.TestCase):
    def setUp(self):
        # The real app installs the theme stylesheet before building any
        # view; mirror that so header hints include the QSS padding, and
        # restore the previous app stylesheet/font afterwards.
        from agentops.gui.tokens import DARK, build_stylesheet, qfont

        self._app = qt_app()
        self._previous_stylesheet = self._app.styleSheet()
        self._previous_font = self._app.font()
        # Fusion is the style apply_theme installs in the real app; it is
        # left installed afterwards (setStyle deletes the old style
        # object, so it cannot be handed back).
        self._app.setStyle("Fusion")
        self._app.setFont(qfont(DARK))
        self._app.setStyleSheet(build_stylesheet(DARK))
        self.addCleanup(self._restore_app_style)

    def _restore_app_style(self):
        self._app.setStyleSheet(self._previous_stylesheet)
        self._app.setFont(self._previous_font)

    def _view_at(self, width):
        from agentops.gui.views.agents import AgentsView

        view = AgentsView(make_context(FakeController(), repository=REPOSITORY))
        view.resize(width, 800)
        view.show()
        view.refresh()
        self.assertTrue(wait_until(lambda: view._table.proxy.rowCount() > 0))
        view._table.select_row_index(0)
        wait(150)
        return view

    def test_timeout_visible_and_headers_unclipped_at_common_widths(self):
        for width in (1440, 1280, 960):
            with self.subTest(width=width):
                view = self._view_at(width)
                try:
                    header = view._table.view.horizontalHeader()
                    for index in range(header.count()):
                        self.assertGreaterEqual(
                            header.sectionSize(index),
                            header.sectionSizeHint(index),
                            f"column {index} header clips at width {width}",
                        )
                    timeout_right = header.sectionPosition(8) + header.sectionSize(8)
                    self.assertLessEqual(
                        timeout_right,
                        view._table.view.viewport().width(),
                        f"Timeout off-screen at width {width}",
                    )
                finally:
                    destroy(view)

    def test_timeout_visible_under_wider_font_metrics(self):
        # Regression for the Ubuntu gui-tests failure (Timeout right edge
        # 965 > 918px viewport at width 960): the column minimums sum
        # past the viewport when the fallback font (DejaVu Sans on
        # Linux) is wider than Segoe UI.  Simulate those wider metrics
        # with the widest installed family and require the same fit:
        # Timeout on-screen at 960 and no header below its hint.
        from dataclasses import replace

        from PySide6.QtGui import QFontDatabase

        from agentops.gui import widgets as widgets_module
        from agentops.gui.tokens import DARK, build_stylesheet, qfont

        families = set(QFontDatabase.families())
        wider = next(
            (name for name in ("DejaVu Sans", "Verdana", "Tahoma") if name in families),
            None,
        )
        if wider is None:
            self.skipTest("no wider stand-in font family installed")
        wide_theme = replace(DARK, font_families=(wider,))
        original_dark = widgets_module.DARK
        widgets_module.DARK = wide_theme
        self.addCleanup(setattr, widgets_module, "DARK", original_dark)
        self._app.setFont(qfont(wide_theme))
        self._app.setStyleSheet(build_stylesheet(wide_theme))

        view = self._view_at(960)
        try:
            header = view._table.view.horizontalHeader()
            self.assertTrue(
                wait_until(
                    lambda: (
                        header.sectionPosition(8) + header.sectionSize(8)
                        <= view._table.view.viewport().width()
                    )
                ),
                "Timeout off-screen at width 960 under wider font metrics",
            )
            for index in range(header.count()):
                self.assertGreaterEqual(
                    header.sectionSize(index),
                    header.sectionSizeHint(index),
                    f"column {index} header clips under wider font metrics",
                )
            # The guarantee behind the fit: the fixed columns' header
            # floors themselves fit the viewport, with headroom.
            self.assertLessEqual(
                sum(view._table.column_floors[:9]),
                view._table.view.viewport().width(),
            )
        finally:
            destroy(view)

    def test_fit_columns_never_shrinks_below_header_floors(self):
        from agentops.gui.views.agents import _COLUMNS
        from agentops.gui.widgets import TablePanel

        panel = TablePanel(_COLUMNS, "No agents", "")
        self.addCleanup(destroy, panel)
        panel.resize(640, 400)
        panel.show()
        wait(100)
        # Far narrower than the summed floors: every column must stop
        # at its floor (headers never clip) and the table scrolls.
        panel.fit_columns(panel.view.viewport().width())
        header = panel.view.horizontalHeader()
        for index, floor in enumerate(panel.column_floors):
            self.assertGreaterEqual(header.sectionSize(index), floor)
            self.assertEqual(header.sectionSize(index), floor)

    def test_inspector_gap_and_grid_sizing(self):
        from agentops.gui.tokens import DARK

        view = self._view_at(1440)
        try:
            detail = view._detail
            self.assertTrue(detail.isVisible())
            table_right = view._table.x() + view._table.width()
            content_left = detail.x() + detail.contentsMargins().left()
            self.assertGreaterEqual(content_left - table_right, DARK.space_md)
            grid = detail._grid
            self.assertLessEqual(grid.width(), detail._scroll.viewport().width())
            self.assertLessEqual(grid.height(), grid.sizeHint().height() + 60)
            # Shorter pane than the content: the scroll area engages.
            view.resize(1440, 380)
            wait(200)
            self.assertGreater(detail._scroll.verticalScrollBar().maximum(), 0)
        finally:
            destroy(view)


@requires_qt
class ComposerDraftTest(unittest.TestCase):
    def _composer(self, start_task):
        from dataclasses import replace

        from agentops.gui.composer import Composer

        qt_app()
        context = make_context(FakeController(), repository="/work/demo-service")
        context = replace(context, start_task=start_task)
        composer = Composer(context)
        composer.resize(700, 160)
        composer.show()
        self.addCleanup(destroy, composer)
        return composer

    def test_sync_rejection_keeps_text(self):
        composer = self._composer(lambda *a, **kw: False)
        composer._input.setPlainText("keep this draft")
        composer._submit()
        self.assertEqual(composer._input.toPlainText(), "keep this draft")

    def test_text_clears_only_on_confirmed_start(self):
        captured = {}

        def fake_start(*args, **kwargs):
            captured.update(kwargs)
            return True  # submitted, not yet started

        composer = self._composer(fake_start)
        composer._input.setPlainText("draft work")
        composer._submit()
        self.assertEqual(composer._input.toPlainText(), "draft work")
        captured["on_started"]()
        self.assertEqual(composer._input.toPlainText(), "")

    def test_async_failure_keeps_text(self):
        captured = {}

        def fake_start(*args, **kwargs):
            captured.update(kwargs)
            return True

        composer = self._composer(fake_start)
        composer._input.setPlainText("draft work")
        composer._submit()
        captured["on_failed"]("boom")
        self.assertEqual(composer._input.toPlainText(), "draft work")


@requires_qt
class NewTaskDialogDraftTest(unittest.TestCase):
    def _dialog(self, context, **kwargs):
        from agentops.gui.new_task import NewTaskDialog

        dialog = NewTaskDialog(context, **kwargs)
        self.addCleanup(destroy, dialog)
        return dialog

    def test_start_refusal_keeps_dialog_open_with_values(self):
        def refuse(*args, **kwargs):
            on_failed = kwargs.get("on_failed")
            if on_failed is not None:
                on_failed("An operation is already running.")
            return False

        from dataclasses import replace

        dialog = self._dialog(
            replace(make_context(FakeController(), repository=REPOSITORY), start_task=refuse)
        )
        dialog._repository.setCurrentText(REPOSITORY)
        dialog._description.setPlainText("important work")
        dialog.show()
        wait(50)
        dialog._start.click()
        wait(50)
        self.assertFalse(dialog.started)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog._description.toPlainText(), "important work")
        self.assertIn("already running", dialog._warning.text())

    def test_cancel_values_prefill_a_reopened_dialog(self):
        context = make_context(FakeController(), repository=REPOSITORY)
        first = self._dialog(context)
        first._repository.setCurrentText("/work/other-repo")
        first._description.setPlainText("retained work")
        first._on_agents(PROFILES)
        first._explicit.setChecked(True)
        first._agent_combo.setCurrentIndex(first._agent_combo.findData("codex"))
        first._on_options(
            {
                "routing_enabled": True,
                "verification_profiles": ["default", "strict"],
                "default_verification_profile": "default",
            }
        )
        first._verification.setCurrentText("strict")
        draft = first.draft_values()
        first.reject()

        second = self._dialog(
            context,
            initial_description=draft["description"],
            initial_agent=draft["agent"],
            initial_repository=draft["repository"],
            initial_verification=draft["verification_profile"],
            initial_explicit=draft["explicit"],
        )
        second._on_agents(PROFILES)
        second._on_options(
            {
                "routing_enabled": True,
                "verification_profiles": ["default", "strict"],
                "default_verification_profile": "default",
            }
        )
        self.assertEqual(second._description.toPlainText(), "retained work")
        self.assertEqual(second._repository.currentText(), "/work/other-repo")
        self.assertTrue(second._explicit.isChecked())
        self.assertEqual(second._agent_combo.currentData(), "codex")
        self.assertEqual(second._verification.currentText(), "strict")


@requires_qt
class ShellDraftTest(unittest.TestCase):
    def setUp(self):
        from agentops.gui.settings import AppSettings
        from agentops.gui.shell import MainWindow

        qt_app()
        self.controller = FakeController()
        settings = AppSettings()
        settings.touch_repository(REPOSITORY)
        settings_dir = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(settings_dir, ignore_errors=True))
        self.window = MainWindow(
            self.controller, settings=settings, settings_file=settings_dir / "settings.json"
        )
        self.addCleanup(self._teardown)
        self.window.resize(1280, 800)
        self.window.show()
        wait(50)

    def _teardown(self):
        from PySide6.QtWidgets import QMessageBox

        with patch(
            "agentops.gui.shell.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes
        ):
            destroy(self.window)

    def test_submit_while_running_keeps_composer_text(self):
        self.window.navigate("workflows")
        composer = self.window._views["workflows"]._composer
        self.window._mark_operation(True, "Running")
        try:
            composer._input.setPlainText("do not lose me")
            composer._submit()
            wait(100)
            self.assertEqual(composer._input.toPlainText(), "do not lose me")
            self.assertFalse(any(name == "run_task" for name, *_rest in self.controller.calls))
        finally:
            self.window._set_status_idle()

    def test_composer_clears_only_when_workflow_starts(self):
        self.window.navigate("workflows")
        composer = self.window._views["workflows"]._composer

        def boom(*args, **kwargs):
            raise RuntimeError("launch exploded")

        self.controller.run_task = boom  # type: ignore[attr-defined]
        composer._input.setPlainText("draft work")
        composer._submit()
        self.assertTrue(wait_until(lambda: self.window._pending_start is None))
        wait(100)
        self.assertEqual(composer._input.toPlainText(), "draft work")
        self.assertFalse(self.window._active)

        del self.controller.run_task  # restore FakeController.run_task (starts + finishes)
        composer._submit()
        self.assertTrue(wait_until(lambda: composer._input.toPlainText() == ""))
        self.controller.finish_task()
        self.assertTrue(wait_until(lambda: not self.window._active))

    def test_dialog_cancel_is_remembered_and_prefills_reopen(self):
        from agentops.gui.new_task import NewTaskDialog

        seen = []

        def fake_exec(dialog):
            seen.append(dialog)
            dialog._description.setPlainText("keep me")
            dialog._repository.setCurrentText(REPOSITORY)
            dialog._on_agents(PROFILES)
            dialog._explicit.setChecked(True)
            dialog._agent_combo.setCurrentIndex(dialog._agent_combo.findData("claude"))
            from PySide6.QtWidgets import QDialog

            return QDialog.DialogCode.Rejected

        with patch.object(NewTaskDialog, "exec", fake_exec):
            self.window.open_new_task()
        self.assertEqual(self.window._new_task_draft["description"], "keep me")

        captured = []

        def fake_exec_second(dialog):
            captured.append(dialog)
            from PySide6.QtWidgets import QDialog

            return QDialog.DialogCode.Rejected

        with patch.object(NewTaskDialog, "exec", fake_exec_second):
            self.window.open_new_task()
        reopened = captured[0]
        self.assertEqual(reopened._description.toPlainText(), "keep me")
        self.assertEqual(reopened._repository.currentText(), REPOSITORY)
        reopened._on_agents(PROFILES)
        self.assertEqual(reopened._agent_combo.currentData(), "claude")

    def test_dialog_launch_failure_reopens_with_values(self):
        from agentops.gui.new_task import NewTaskDialog

        def boom(*args, **kwargs):
            raise RuntimeError("launch exploded")

        self.controller.run_task = boom  # type: ignore[attr-defined]
        seen_texts = []

        def fake_exec(dialog):
            from PySide6.QtWidgets import QDialog

            seen_texts.append(dialog._description.toPlainText())
            if len(seen_texts) == 1:
                dialog._description.setPlainText("launch me")
                dialog._repository.setCurrentText(REPOSITORY)
                dialog._attempt_start()
            return QDialog.DialogCode.Rejected

        with patch.object(NewTaskDialog, "exec", fake_exec):
            self.window.open_new_task()
            self.assertTrue(wait_until(lambda: len(seen_texts) == 2))
        self.assertEqual(seen_texts[1], "launch me")
        self.assertEqual(self.window._new_task_draft["description"], "launch me")


@requires_qt
class PollCoalescingTest(unittest.TestCase):
    def test_async_mixin_reports_in_flight(self):
        qt_app()
        context = make_context(FakeController())
        from agentops.gui.composer import Composer

        composer = Composer(context)
        self.addCleanup(destroy, composer)
        release = threading.Event()
        done = []

        def work():
            release.wait(5)
            return 1

        composer.submit("block", work, done.append)
        self.assertTrue(wait_until(composer.has_in_flight))
        release.set()
        self.assertTrue(wait_until(lambda: done and not composer.has_in_flight()))

    def test_shell_poll_skips_refresh_while_view_in_flight(self):
        from agentops.gui.settings import AppSettings
        from agentops.gui.shell import MainWindow

        qt_app()
        settings = AppSettings()
        settings.touch_repository(REPOSITORY)
        window = MainWindow(FakeController(), settings=settings)
        self.addCleanup(destroy, window)
        window.show()
        wait(50)
        view = window._stack.currentWidget()
        refreshes = []
        original = window.refresh_active
        window.refresh_active = lambda: refreshes.append(1) or original()  # type: ignore[method-assign]
        view.has_in_flight = lambda: True  # type: ignore[attr-defined]
        window._follow_enabled = False
        window._on_poll()
        self.assertEqual(refreshes, [])
        view.has_in_flight = lambda: False  # type: ignore[attr-defined]
        window._on_poll()
        self.assertEqual(len(refreshes), 1)


@requires_qt
class UnchangedPayloadSkipTest(unittest.TestCase):
    def setUp(self):
        qt_app()

    def test_tally_skips_identical_items(self):
        from agentops.gui.widgets import Tally

        tally = Tally()
        tally.set_items([("Tasks", 3, "active")])
        children_before = [id(w) for w in tally.findChildren(type(tally))]
        blocks_before = list(tally._items.values())
        tally.set_items([("Tasks", 3, "active")])
        self.assertEqual(list(tally._items.values()), blocks_before)
        self.assertEqual([id(w) for w in tally.findChildren(type(tally))], children_before)

    def test_stageflow_keeps_nodes_for_identical_stages(self):
        from agentops.gui.widgets import StageFlow

        flow = StageFlow()
        stages = [{"key": "plan", "label": "Plan", "state": "passed"}]
        flow.set_stages(stages)
        node = flow._nodes[0]
        flow.set_stages([dict(stages[0])])
        self.assertIs(flow._nodes[0], node)
        flow.set_stages([{"key": "plan", "label": "Plan", "state": "running"}])
        self.assertIsNot(flow._nodes[0], node)

    def test_table_model_skips_reset_for_identical_rows(self):
        from agentops.gui.widgets import TableColumn, TableModel

        model = TableModel([TableColumn("id", "Id", 80)], [{"id": "wb-1"}])
        resets = []
        model.modelReset.connect(lambda: resets.append(1))
        model.set_rows([{"id": "wb-1"}])
        self.assertEqual(resets, [])
        model.set_rows([{"id": "wb-2"}])
        self.assertEqual(len(resets), 1)

    def test_transcript_keeps_blocks_for_identical_payload(self):
        from agentops.gui.transcript import Transcript

        transcript = Transcript()
        self.addCleanup(destroy, transcript)
        args = (WORKFLOW, TASKS, [], VERIFICATIONS, {}, [], {}, None)
        transcript.set_workflow(*args)
        host = transcript._blocks
        transcript.set_workflow(*args)
        self.assertIs(transcript._blocks, host)


class StateStoreReuseTests(unittest.TestCase):
    def test_store_opened_once_per_path_and_released_between_reads(self):
        from agentops.config import AppConfig
        from agentops.gui_controller.controller import AgentOpsController
        from agentops.state import StateStore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / ".agentops" / "state.sqlite"
            seed = StateStore(db)
            seed.create_workflow("seeded")
            seed.close()

            constructed = []
            real_store = StateStore

            def counting_store(path):
                constructed.append(str(path))
                return real_store(path)

            initialized = []
            original_initialize = real_store._initialize

            def counting_initialize(self):
                initialized.append(1)
                return original_initialize(self)

            controller = AgentOpsController(
                config=AppConfig({}, {}, (), max_attempts=1, concurrency=1)
            )
            with (
                patch("agentops.gui_controller.StateStore", counting_store),
                patch.object(real_store, "_initialize", counting_initialize),
            ):
                for _ in range(3):
                    page = controller.list_workflows(root)
                    self.assertEqual(page["total"], 1)
                self.assertEqual(len(constructed), 1)
                self.assertEqual(len(initialized), 1)

                def read(_n):
                    return controller.list_workflows(root)["total"]

                with ThreadPoolExecutor(max_workers=4) as pool:
                    self.assertEqual(list(pool.map(read, range(8))), [1] * 8)
                self.assertEqual(len(constructed), 1)
            # Exiting the TemporaryDirectory proves no handle stayed open:
            # cleanup would raise on Windows otherwise.
        self.assertTrue(constructed)


@requires_qt
class PulsingDotVisibilityTest(unittest.TestCase):
    def test_pulse_pauses_while_hidden_and_resumes_on_show(self):
        from PySide6.QtCore import QVariantAnimation
        from PySide6.QtWidgets import QWidget

        qt_app()
        from agentops.gui.widgets import PulsingDot

        host = QWidget()
        dot = PulsingDot(parent=host)
        dot.set_pulsing(True)
        self.assertNotEqual(dot._animation.state(), QVariantAnimation.State.Running)
        host.show()
        self.assertTrue(
            wait_until(lambda: dot._animation.state() == QVariantAnimation.State.Running)
        )
        host.hide()
        self.assertNotEqual(dot._animation.state(), QVariantAnimation.State.Running)
        dot.set_pulsing(False)
        destroy(host)


if __name__ == "__main__":
    unittest.main()
