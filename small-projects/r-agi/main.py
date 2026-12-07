"""R-AGI (Real AGI) entry point.

Run with::

    python main.py              # web client, served by the local bridge
    python main.py --desktop    # the PySide6 desktop client
    python main.py --port 8765  # pin the bridge port

The application is entirely rule-based: no language model, no neural network,
no cloud inference. Everything it stores lives under ``data/`` next to this file.
"""

from __future__ import annotations

import argparse
import ctypes
import logging
import sys
import traceback

import config

logger = logging.getLogger(__name__)


def _set_windows_app_id() -> None:
    """Give Windows a stable AppUserModelID so the taskbar icon groups correctly."""

    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(  # type: ignore[attr-defined]
            "RAGI.RealAGI.Desktop.1"
        )
    except Exception:  # noqa: BLE001 - cosmetic only
        logger.debug("Could not set the Windows app id", exc_info=True)


def _install_excepthook() -> None:
    def hook(exc_type, exc_value, exc_traceback) -> None:
        logger.critical(
            "Unhandled exception",
            exc_info=(exc_type, exc_value, exc_traceback),
        )
        traceback.print_exception(exc_type, exc_value, exc_traceback)

    sys.excepthook = hook


def desktop_main() -> int:
    """Start the PySide6 desktop client."""

    layout = config.ensure_directories()

    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QFont, QGuiApplication
        from PySide6.QtWidgets import QApplication, QMessageBox
    except ImportError:
        print(
            "R-AGI's desktop client needs PySide6.\n\n"
            "Install the dependencies first:\n"
            "    python -m pip install -r requirements.txt\n\n"
            "The web client (python main.py) has no Qt requirement.",
            file=sys.stderr,
        )
        return 1

    _set_windows_app_id()
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    from database.database import Database
    from design import icons, tokens
    from design.theme_manager import get_theme_manager

    app = QApplication(sys.argv)
    app.setApplicationName(config.APP_NAME)
    app.setApplicationDisplayName(f"{config.APP_NAME} — {config.APP_FULL_NAME}")
    app.setApplicationVersion(config.APP_VERSION)
    app.setOrganizationName("R-AGI")
    app.setQuitOnLastWindowClosed(True)
    app.setStyle("Fusion")

    font = QFont()
    font.setFamilies(list(tokens.FONT_FAMILIES))
    font.setPixelSize(tokens.FONT_SIZES["base"])
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    app.setFont(font)

    database: Database | None = None
    try:
        database = Database(layout.database)
        mode = str(database.get_preference("theme", "dark") or "dark")
        scale = database.get_float("font_scale", 1.0)

        manager = get_theme_manager()
        manager.set_mode(mode)
        manager.set_scale(scale)
        manager.attach(app)

        app.setWindowIcon(icons.app_icon(manager.palette.accent, manager.palette.bg))

        # Imported after the stylesheet exists so widgets construct with the
        # right palette and icon tints.
        from interface.window import MainWindow

        window = MainWindow(database, manager)
        window.show()
        exit_code = app.exec()
    except Exception as exc:  # noqa: BLE001 - startup must report, not vanish
        logger.exception("R-AGI failed to start")
        QMessageBox.critical(
            None,
            "R-AGI could not start",
            f"{exc}\n\nDetails were written to:\n{layout.logs / 'r-agi.log'}",
        )
        return 1
    finally:
        # Close only after Qt has stopped dispatching queued worker callbacks.
        if database is not None:
            try:
                database.close()
            except Exception:  # noqa: BLE001
                logger.debug("Database close failed", exc_info=True)

    return exit_code


def web_main(*, port: int = 0, open_browser: bool = True) -> int:
    """Start the local bridge and open the web client."""

    config.ensure_directories()
    from bridge.server import run

    return run(port=port, open_browser=open_browser)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="r-agi",
        description="R-AGI: local-first rule-based intelligence. No LLM, no cloud.",
    )
    parser.add_argument(
        "--desktop",
        action="store_true",
        help="start the PySide6 desktop client instead of the web client",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="bridge port (0 picks a free one)",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="do not open the web client in the default browser",
    )
    args, _unknown = parser.parse_known_args(argv)

    config.configure_logging()
    _install_excepthook()

    if args.desktop:
        return desktop_main()
    return web_main(port=args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    raise SystemExit(main())
