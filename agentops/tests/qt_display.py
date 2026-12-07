"""Qt test support: QApplication for desktop-client tests.

Widget-level tests (``@requires_qt``) run only when the optional PySide6
dependency (the ``desktop`` extra) is installed. The platform defaults to the
native ``windows`` QPA on win32 (the Qt offscreen platform on Windows has an
empty font database, so Segoe UI metrics fall back to placeholders) and to
``offscreen`` on other platforms (headless Linux CI). Either default is only a
``setdefault``: an explicitly preset ``QT_QPA_PLATFORM`` wins. If a forced
offscreen run on win32 still leaves the font database empty, real Segoe UI
fonts are registered from ``%WINDIR%\\Fonts`` (see ``qt_app``). Controller-level
logic stays display-free and never imports Qt.
"""

from __future__ import annotations

import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "windows" if sys.platform == "win32" else "offscreen")

try:
    from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication
except ImportError:  # optional desktop dependency not installed
    QCoreApplication = None  # type: ignore[assignment]
    QFontDatabase = None  # type: ignore[assignment]
    QApplication = None  # type: ignore[assignment]

requires_qt = unittest.skipIf(QApplication is None, "PySide6 desktop dependency not installed")

_app: object | None = None


def _register_windows_fonts_if_needed() -> None:
    """Register Segoe UI from ``%WINDIR%\\Fonts`` when win32 has no fonts.

    The native ``windows`` QPA ships a full font database, but a forced
    offscreen run on win32 starts with zero families, so every requested
    family falls back to placeholder metrics. Registering the system Segoe
    UI files restores real metrics for that case. Missing files are a no-op.
    """
    if sys.platform != "win32" or QFontDatabase is None:
        return
    try:
        if len(QFontDatabase.families()) >= 10:
            return
        fonts_dir = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        for name in (
            "segoeui.ttf",
            "segoeuib.ttf",
            "segoeuii.ttf",
            "segoeuil.ttf",
            "segoeuisl.ttf",
            "segoeuiz.ttf",
        ):
            path = os.path.join(fonts_dir, name)
            if os.path.isfile(path):
                QFontDatabase.addApplicationFont(path)
    except Exception:  # noqa: BLE001 - font fallback must never crash tests
        pass


def qt_app():
    """Process-wide QApplication, created once for the widget tests."""
    global _app
    if QApplication is None:
        raise unittest.SkipTest("PySide6 desktop dependency not installed")
    if _app is None:
        _app = QApplication.instance() or QApplication([])
        _register_windows_fonts_if_needed()
    return _app


def _spin(milliseconds: int) -> None:
    """Run the event loop for ``milliseconds`` with the GIL released.

    ``QTest.qWait`` keeps the GIL while it spins (PySide6 6.12), so a
    ``ControllerBridge`` worker only runs between waits and every SQLite call
    it makes costs up to one wait step: a controller read that opens a
    StateStore could take seconds. ``QEventLoop.exec`` releases the GIL like
    ``app.exec()`` does in the real GUI; the DeferredDelete flush keeps qWait's
    ``deleteLater`` behaviour.
    """
    qt_app()
    loop = QEventLoop()
    QTimer.singleShot(max(0, int(milliseconds)), loop.quit)
    loop.exec()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def wait(milliseconds: int = 30) -> None:
    """Spin the event loop so queued signal deliveries and timers run."""
    _spin(milliseconds)


def wait_until(predicate, timeout_ms: int = 2000) -> bool:  # type: ignore[no-untyped-def]
    """Pump events until ``predicate()`` turns true; returns its outcome.

    Async submits arrive on worker threads; tests poll instead of sleeping a
    fixed amount, which keeps them fast and less timing-sensitive.
    """
    qt_app()
    elapsed = 0
    step = 20
    while not predicate():
        if elapsed >= timeout_ms:
            return bool(predicate())
        _spin(step)
        elapsed += step
    return True


def destroy(widget) -> None:
    """Tear a widget down defensively (tests must not leak windows)."""
    if widget is None:
        return
    try:
        widget.close()
        widget.deleteLater()
    except RuntimeError:
        pass
    qt_app().processEvents()


def make_context(controller: object, repository: str = r"C:\repo", **overrides):
    """A ``ViewContext`` wired to ``controller`` with recording stubs.

    Panels and views need the full context; tests override only the seams they
    assert on. Toasts are recorded on ``context.bridge.toasts`` so error
    reporting stays assertable without opening real notification cards.
    """
    from agentops.gui.bridge import ControllerBridge
    from agentops.gui.context import ViewContext
    from agentops.gui.settings import AppSettings

    qt_app()  # QObject construction requires an application
    recorded: list[tuple[str, str, str]] = []

    def toast(title: str, message: str = "", kind: str = "info") -> None:
        recorded.append((str(title), str(message), str(kind)))

    bridge = ControllerBridge(controller)
    bridge.toasts = recorded  # type: ignore[attr-defined]
    return ViewContext(
        bridge=bridge,
        repository=lambda: repository,
        navigate=lambda view_id: None,
        toast=toast,
        settings=AppSettings,
        open_task=lambda workflow_id, task_id="": None,
        open_run=lambda run_id: None,
        operation_active=lambda: False,
        update_settings=lambda updates: None,
        **overrides,
    )
