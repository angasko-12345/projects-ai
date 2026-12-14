import os
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

# The default-location rule lives in token_tracker.db (Qt-free) so it can be
# unit-tested without the optional PySide6 dependency; the GUI re-exports it
# and only the windowing itself needs Qt.
from token_tracker.db import default_db_path

# Widgets need a platform plugin; offscreen keeps the suite deterministic on a
# headless machine and on a desktop alike. Must be set before PySide6 loads.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Only the optional dependency is guarded. An ImportError raised by
# token_tracker.gui itself (a bad import, a renamed name) must fail the
# suite, not quietly skip every GUI test.
try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QLabel, QProgressBar

    _HAS_QT = True
except ImportError:  # PySide6 is optional: the GUI is the only consumer
    _HAS_QT = False

from token_tracker import db  # Qt-free

if _HAS_QT:
    from token_tracker.gui import PALETTE, MainWindow, QSystemTrayIcon
    from token_tracker import handoff, limits


class DatabasePathTest(unittest.TestCase):
    def test_directory_override_resolves_to_usage_database(self):
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.dict(os.environ, {"AI_TOKEN_TRACKER_DB": directory}):
                self.assertEqual(default_db_path(), Path(directory) / "usage.db")

    def test_file_override_is_used_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "tracker.db"
            with mock.patch.dict(os.environ, {"AI_TOKEN_TRACKER_DB": str(database)}):
                self.assertEqual(default_db_path(), database)


@unittest.skipUnless(_HAS_QT, "PySide6 is not installed")
class SyncSourcesTest(unittest.TestCase):
    """The collector sync runs off the GUI thread and reports back to it."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conn = db.connect(Path(self.tmp.name) / "usage.db")
        self.addCleanup(self.conn.close)
        self.window = MainWindow(self.conn)
        self.addCleanup(self._close_window)
        self._clear_override_cursors()

    def _close_window(self):
        thread = self.window._sync_thread
        if thread is not None and thread.isRunning():
            thread.wait(5000)
        self.window.close()
        self.window.deleteLater()
        QApplication.processEvents()
        self._clear_override_cursors()

    @staticmethod
    def _clear_override_cursors():
        while QApplication.overrideCursor() is not None:
            QApplication.restoreOverrideCursor()

    def _settle(self):
        """Wait for the worker and deliver its queued signals, without exec()."""
        thread = self.window._sync_thread
        if thread is not None:
            self.assertTrue(thread.wait(5000), "sync worker did not finish")
        for _ in range(5):
            QApplication.processEvents()

    def test_slow_collector_runs_off_thread_and_restores_the_ui(self):
        started = threading.Event()
        release = threading.Event()
        seen = {}

        def slow_sync(conn, cancel=None):
            seen["thread"] = threading.get_ident()
            seen["conn"] = conn
            started.set()
            release.wait(5)
            return {"fake-source": {"status": "ok", "inserted": 3}}

        with mock.patch("token_tracker.gui.collectors.sync_all", side_effect=slow_sync):
            self.window.sync_sources()
            # Busy state is applied before the worker even starts.
            self.assertFalse(self.window.import_button.isEnabled())
            self.assertEqual(self.window.sync_label.text(), "Syncing sources...")
            self.assertIsNotNone(QApplication.overrideCursor())
            self.assertEqual(QApplication.overrideCursor().shape(), Qt.WaitCursor)

            self.assertTrue(started.wait(5), "the worker never ran the collector")
            self.assertNotEqual(seen["thread"], threading.get_ident())
            # The worker must not share the GUI thread's sqlite3 connection.
            self.assertIsNot(seen["conn"], self.window.conn)
            # Still busy while the collector is blocked.
            self.assertFalse(self.window.import_button.isEnabled())
            self.assertIsNotNone(QApplication.overrideCursor())

            release.set()
            self._settle()

        self.assertTrue(self.window.import_button.isEnabled())
        self.assertIsNone(QApplication.overrideCursor())
        self.assertIn("3 new across 1 sources", self.window.sync_label.text())
        self.assertNotIn(PALETTE["amber"], self.window.sync_label.styleSheet())

    def test_failing_collector_reports_and_re_enables_the_button(self):
        def broken_sync(conn, cancel=None):
            raise RuntimeError("database is locked")

        with mock.patch("token_tracker.gui.collectors.sync_all", side_effect=broken_sync):
            self.window.sync_sources()
            self._settle()

        self.assertTrue(self.window.import_button.isEnabled())
        self.assertIsNone(QApplication.overrideCursor())
        self.assertEqual(self.window.sync_label.text(), "Sync failed: database is locked")
        self.assertIn(PALETTE["amber"], self.window.sync_label.styleSheet())
        self.assertEqual(self.window.status.currentMessage(), "Sync failed: database is locked")

    def test_reentrant_click_does_not_start_a_second_worker(self):
        calls = []
        started = threading.Event()
        release = threading.Event()

        def slow_sync(conn, cancel=None):
            calls.append(1)
            started.set()
            release.wait(5)
            return {"fake-source": {"status": "ok", "inserted": 0}}

        with mock.patch("token_tracker.gui.collectors.sync_all", side_effect=slow_sync):
            self.window.sync_sources()
            first = self.window._sync_thread
            self.assertTrue(started.wait(5))
            self.window.sync_sources()  # a second click while the first runs
            self.assertIs(self.window._sync_thread, first)
            release.set()
            self._settle()

        self.assertEqual(len(calls), 1)
        self.assertTrue(self.window.import_button.isEnabled())

    def test_close_during_sync_cancels_and_waits_for_the_worker(self):
        started = threading.Event()
        seen = {}

        def slow_sync(conn, cancel=None):
            started.set()
            # The collector in flight is not interruptible: the close must
            # outlast it instead of giving up after a fixed timeout.
            cancel.wait(5)
            seen["cancelled"] = cancel.is_set()
            threading.Event().wait(0.3)
            return {}

        with mock.patch("token_tracker.gui.collectors.sync_all", side_effect=slow_sync):
            self.window.sync_sources()
            thread = self.window._sync_thread
            self.assertTrue(started.wait(5))
            self.window.close()
            self.assertFalse(thread.isRunning(), "close returned with the sync still running")

        self.assertTrue(seen["cancelled"])
        self.assertTrue(self.window.isHidden())
        self.assertIsNone(QApplication.overrideCursor())


@unittest.skipUnless(_HAS_QT, "PySide6 is not installed")
class WindowLifetimeTest(unittest.TestCase):
    """Dropping the last reference must destroy the window right away.

    A window kept alive by a slot cycle is destroyed during interpreter
    shutdown after QApplication, which segfaults at exit.
    """

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_window_is_not_kept_alive_by_its_own_slots(self):
        import gc
        import weakref

        with tempfile.TemporaryDirectory() as directory:
            conn = db.connect(Path(directory) / "usage.db")
            try:
                window = MainWindow(conn)
                ref = weakref.ref(window)
                gc.disable()  # only plain refcounting, as at interpreter exit
                try:
                    del window
                    self.assertIsNone(ref(), "MainWindow survived its last reference")
                finally:
                    gc.enable()
            finally:
                conn.close()

    def test_filters_and_breakdown_selectors_still_repopulate(self):
        with tempfile.TemporaryDirectory() as directory:
            conn = db.connect(Path(directory) / "usage.db")
            try:
                window = MainWindow(conn)
                combo, table = window.breakdown_panes[0]
                combo.setCurrentText("Project")
                self.assertEqual(table.horizontalHeaderItem(0).text(), "Project")
                with mock.patch.object(window, "_populate_events_table") as populate:
                    window.filter_kind.setCurrentText("Exact only")
                    populate.assert_called_once()
                window.filter_search.setText("x")
                self.assertTrue(window._filter_timer.isActive())
                window.close()
                del window
            finally:
                conn.close()


@unittest.skipUnless(_HAS_QT, "PySide6 is not installed")
class AccountLimitsGuiTest(unittest.TestCase):
    """Limits pane, tray notifications, and handoff choices."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.accounts_path = Path(self.tmp.name) / "accounts.toml"
        self.db_path = Path(self.tmp.name) / "usage.db"
        self.conn = db.connect(self.db_path)
        self.addCleanup(self.conn.close)
        self.window = MainWindow(self.conn)
        self.addCleanup(self._close_window)

    def _close_window(self):
        self.window.close()
        self.window.deleteLater()
        QApplication.processEvents()

    @staticmethod
    def _account(**overrides):
        values = {
            "name": "Claude",
            "tool": "Claude Code",
            "window": "5h",
            "match_path": None,
            "session_dir": None,
            "limit_tokens": 10000,
            "limit_messages": 100,
            "warn_percent": 70.0,
            "critical_percent": 90.0,
            "anchor": None,
        }
        values.update(overrides)
        return limits.Account(**values)

    @staticmethod
    def _usage(**overrides):
        values = {
            "account_name": "Claude",
            "tool": "Claude Code",
            "window": "5h",
            "state": "warning",
            "window_start": datetime.now(timezone.utc) - timedelta(hours=1),
            "resets_at": datetime.now(timezone.utc) + timedelta(hours=2, minutes=15),
            "used_tokens": 8000,
            "used_messages": 80,
            "limit_tokens": 10000,
            "limit_messages": 100,
            "token_pct": 80.0,
            "message_pct": 80.0,
            "pct": 80.0,
            "warn_percent": 70.0,
            "critical_percent": 90.0,
            "events_total": 80,
            "limit_is_estimate": False,
        }
        values.update(overrides)
        return limits.WindowUsage(**values)

    def _row_texts(self):
        texts = []
        for row in self.window.limits_rows:
            texts.extend(label.text() for label in row.findChildren(QLabel))
        return texts

    def test_tray_unavailable_refresh_does_not_raise_and_stays_none(self):
        account = self._account()
        usage = self._usage()
        with (
            mock.patch.object(limits, "load_accounts", return_value=[account]),
            mock.patch.object(limits, "usage_in_window", return_value=usage),
            mock.patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=False),
        ):
            self.window.refresh()
        self.assertIsNone(self.window._tray)
        self.assertEqual(len(self.window._limit_usages), 1)

    def test_limits_pane_builds_row_for_account(self):
        account = self._account()
        usage = self._usage()
        env = {
            "AI_TOKEN_TRACKER_ACCOUNTS": str(self.accounts_path),
            "AI_TOKEN_TRACKER_DB": str(self.db_path),
        }
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(limits, "load_accounts", return_value=[account]),
            mock.patch.object(limits, "usage_in_window", return_value=usage),
            mock.patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=False),
        ):
            self.window.refresh()
        texts = self._row_texts()
        self.assertIn("Claude", texts)
        self.assertIn("Claude Code · 5h", texts)
        self.assertTrue(any("8K / 10K tokens" in text for text in texts))
        self.assertTrue(any("80 / 100 messages" in text for text in texts))
        self.assertIn("Warning", texts)
        self.assertTrue(any(text.startswith("resets in ") for text in texts))
        bars = [bar for row in self.window.limits_rows for bar in row.findChildren(QProgressBar)]
        self.assertEqual(len(bars), 1)
        self.assertFalse(bars[0].isHidden())
        self.assertEqual(bars[0].value(), 80)
        self.assertEqual(self.window.handoff_button.text(), "Handoff note…")

    def test_handoff_choices_without_accounts_lists_detected_sources(self):
        env = {"AI_TOKEN_TRACKER_ACCOUNTS": str(self.accounts_path)}
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(limits, "load_accounts", return_value=[]),
            mock.patch.object(limits, "default_accounts_path", return_value=self.accounts_path),
            mock.patch.object(handoff, "detect_sources", return_value=["codex", "claude"]),
        ):
            entries, hint = self.window._handoff_choices()
        self.assertEqual([key for _label, _kind, key in entries], ["codex", "claude"])
        self.assertTrue(all(kind == "source" for _label, kind, _key in entries))
        self.assertIn(str(self.accounts_path), hint)
        self.assertIn("No accounts configured", hint)

    def test_handoff_choices_with_accounts_lists_accounts_first(self):
        account = self._account(name="Work", tool="Codex")
        env = {"AI_TOKEN_TRACKER_ACCOUNTS": str(self.accounts_path)}
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(limits, "load_accounts", return_value=[account]),
            mock.patch.object(limits, "default_accounts_path", return_value=self.accounts_path),
            mock.patch.object(handoff, "detect_sources", return_value=["codex", "claude"]),
        ):
            entries, hint = self.window._handoff_choices()
        self.assertEqual(entries[0], ("Work (Codex)", "account", "Work"))
        self.assertEqual(
            [(kind, key) for _label, kind, key in entries[1:]],
            [("source", "claude")],
        )
        self.assertIn("Limits: 1 account(s)", hint)
        self.assertIn(str(self.accounts_path), hint)

    def test_notification_dedup_sends_one_message_for_repeated_refresh(self):
        class FakeTray:
            def __init__(self):
                self.messages = []
                self.tooltip = ""

            def setToolTip(self, text):
                self.tooltip = text

            def showMessage(self, title, body):
                self.messages.append((title, body))

            def show(self):
                pass

            def hide(self):
                pass

        tray = FakeTray()
        self.window._tray = tray
        account = self._account()
        usage = self._usage()
        env = {"AI_TOKEN_TRACKER_ACCOUNTS": str(self.accounts_path)}
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(limits, "load_accounts", return_value=[account]),
            mock.patch.object(limits, "usage_in_window", return_value=usage),
        ):
            self.window.refresh()
            self.window.refresh()
        self.assertEqual(len(tray.messages), 1)
        title, body = tray.messages[0]
        self.assertIn("Claude", f"{title} {body}")
        self.assertIn("80%", f"{title} {body}")
        self.assertIn("Claude", tray.tooltip)


@unittest.skipUnless(_HAS_QT, "PySide6 is not installed")
class ImportGuardTest(unittest.TestCase):
    def test_broken_gui_module_fails_the_import_instead_of_skipping(self):
        tests_dir = Path(__file__).resolve().parent
        script = (
            "import sys, importlib.abc\n"
            "class Broken(importlib.abc.MetaPathFinder):\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name == 'token_tracker.gui':\n"
            "            raise ImportError('gui.py is broken')\n"
            "sys.meta_path.insert(0, Broken())\n"
            "import test_gui\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=tests_dir,
            env={
                **os.environ,
                "PYTHONPATH": os.pathsep.join(
                    [str(tests_dir.parent), os.environ.get("PYTHONPATH", "")]
                ),
            },
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertNotEqual(result.returncode, 0, "a broken gui.py was swallowed as a skip")
        self.assertIn("gui.py is broken", result.stderr)


if __name__ == "__main__":
    unittest.main()
