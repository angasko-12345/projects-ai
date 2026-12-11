"""Application shell: window chrome, navigation, status, shortcuts, tray.

Owns the controller bridge, repository selection, New Task flow, operation
lifecycle (status/polling/follow-the-new-workflow), settings persistence, and
graceful shutdown. Views live in ``views`` and receive everything through
:class:`ViewContext`.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QEasingCurve, QPropertyAnimation, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from ..gui_controller import (
    WorkspaceConfirmationRequired,
    WorkspaceHardBlocked,
    WorkspaceHardRefused,
    WorkspacePolicyError,
)
from .bridge import ControllerBridge
from .components import IconButton
from .icons import icon
from .format import format_duration, format_size
from .new_task import NewTaskDialog
from .palette import Command, CommandPalette
from .settings import AppSettings, RECENT_REPOSITORY_LIMIT, load_settings, save_settings
from .toast import ToastHost
from .tokens import DARK, status_colors
from .views import VIEW_SPECS, create_views
from .views.base import AsyncMixin, ViewContext
from .widgets import Badge, PulsingDot, faint

_SHORTCUTS: tuple[tuple[str, str], ...] = (
    ("Ctrl+K", "open_palette"),
    ("Ctrl+N", "open_new_task"),
    ("Ctrl+R", "refresh_active"),
    ("F5", "refresh_active"),
    ("Ctrl+B", "toggle_sidebar"),
)

# Sidebar grouping. Every view id in VIEW_SPECS must appear here exactly once
# (enforced by tests/test_gui_qt.py); the first id of each group renders a
# section label, and the order must follow VIEW_SPECS.
_NAV_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Orchestrate", ("dashboard", "tasks", "workflows", "agents")),
    ("Inspect", ("runs", "verification", "failures", "worktrees", "artifacts")),
    ("Configure", ("settings",)),
)

# Rail icon per view (Lucide names). The last _NAV_GROUPS group (Configure)
# is pinned to the bottom of the rail; every other group follows VIEW_SPECS
# order with a hairline separator between groups.
_RAIL_ICONS: dict[str, str] = {
    "dashboard": "layout-dashboard",
    "tasks": "list-checks",
    "workflows": "workflow",
    "agents": "bot",
    "runs": "play",
    "verification": "shield-check",
    "failures": "triangle-alert",
    "worktrees": "git-fork",
    "artifacts": "package",
    "settings": "settings",
}
RAIL_WIDTH = 52

# Bounded join for the operation worker on window close.  Five seconds is
# long enough for a cooperative cancel (runtime polls cancellation every
# 50 ms and cleans up its tree) to persist the cancelled outcome, and
# short enough that a stuck worker never freezes the window: past the
# bound the close still proceeds, process exit closes any Windows job
# handles (KILL_ON_JOB_CLOSE), and Phase 3 recovery reaps persisted rows.
OPERATION_CLOSE_JOIN_TIMEOUT_SECONDS = 5.0

# The contextual sidebar (thread list from Phase C) belongs to these views;
# elsewhere the content uses the full width. 296px from 1280px wide, else 248.
_SIDEBAR_VIEWS: tuple[str, ...] = ("workflows",)
SIDEBAR_WIDTH_WIDE = 296
SIDEBAR_WIDTH_NARROW = 248
SIDEBAR_WIDE_FROM = 1280


def _repository_label(path: str) -> str:
    """Scope-combo text: the repository folder name (full path in the tooltip)."""
    name = Path(path.replace("\\", "/").rstrip("/")).name
    return name or path


def _policy_counts(estimate: object) -> tuple[int | None, int | None]:
    """Exact (files, bytes) from an estimate object or its dict form."""
    if estimate is None:
        return None, None

    def _int(value: object) -> int | None:
        try:
            return int(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None

    if isinstance(estimate, dict):
        return (
            _int(estimate.get("file_count", estimate.get("accounted_files"))),
            _int(estimate.get("total_bytes", estimate.get("accounted_bytes"))),
        )
    return (
        _int(getattr(estimate, "accounted_files", None)),
        _int(getattr(estimate, "accounted_bytes", None)),
    )


def _policy_error_info(error: object) -> dict[str, object]:
    """Normalise a workspace policy error (exception or event dict) for display.

    Reads ``decision`` reasons, the exact estimate counts and the bounded
    top-level listing the backend already computed, without re-walking the
    folder or inventing numbers.
    """
    decision = getattr(error, "decision", None)
    if isinstance(error, dict):
        # Event form: {"error": ..., "reasons": [...], "estimate": {...}, ...}
        reasons = [str(item) for item in error.get("reasons") or ()]
        listing = [str(item) for item in error.get("top_level_listing") or ()]
        files, total = _policy_counts(error.get("estimate"))
        return {"reasons": reasons, "files": files, "bytes": total, "listing": listing}
    if decision is None and hasattr(error, "to_dict"):
        try:
            payload = error.to_dict()  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001 - display fallback below uses str(error)
            payload = None
        if isinstance(payload, dict):
            files, total = _policy_counts(payload.get("estimate"))
            return {
                "reasons": [str(item) for item in payload.get("reasons") or ()],
                "files": files,
                "bytes": total,
                "listing": [str(item) for item in payload.get("top_level_listing") or ()],
            }
    estimate = getattr(error, "estimate", None)
    if estimate is None:
        estimate = getattr(decision, "estimate", None)
    files, total = _policy_counts(estimate)
    listing = getattr(error, "listing", None) or getattr(decision, "top_level_listing", None) or ()
    reasons = getattr(decision, "reasons", None) or ()
    return {
        "reasons": [str(item) for item in reasons],
        "files": files,
        "bytes": total,
        "listing": [str(item) for item in listing],
    }


def _is_confirmation_required(error: object) -> bool:
    if isinstance(error, WorkspaceConfirmationRequired):
        return True
    # Duck-typed doubles with the same shape count too.
    return type(error).__name__ == "WorkspaceConfirmationRequired" and hasattr(error, "estimate")


_POLICY_ERROR_NAMES = frozenset(
    {"WorkspaceHardBlocked", "WorkspaceHardRefused", "WorkspacePolicyError"}
)


def _is_workspace_policy_error(error: object) -> bool:
    if isinstance(error, (WorkspaceHardBlocked, WorkspaceHardRefused, WorkspacePolicyError)):
        return True
    return type(error).__name__ in _POLICY_ERROR_NAMES


def _listing_block(listing: list[str], limit: int = 20) -> str:
    """Bounded top-level contents lines for a policy dialog."""
    shown = listing[:limit]
    lines = ["Top-level contents:"] + [f"- {name}" for name in shown]
    if len(listing) > limit:
        lines.append(f"... and {len(listing) - limit} more")
    if not shown:
        lines.append("- (empty)")
    return "\n".join(lines)


def _estimate_line(info: dict[str, object]) -> str:
    files, total = info.get("files"), info.get("bytes")
    if files is None and total is None:
        return "Estimate: not available."
    return f"Estimate: {files} files, {total} bytes ({format_size(total)})."


def _nongit_confirmation_message(info: dict[str, object]) -> str:
    """Confirmation body: backend reasons, exact estimate, listing, consequences."""
    reasons = "\n".join(str(item) for item in info.get("reasons") or ())
    blocks = [block for block in (reasons, _estimate_line(info)) if block]
    blocks.append(_listing_block([str(item) for item in info.get("listing") or ()]))
    blocks.append(
        "AgentOps will copy this folder to a throwaway sandbox and work there; "
        "your originals change only after you confirm copy-back."
    )
    blocks.append("Start the task in the sandbox?")
    return "\n\n".join(blocks)


def _nongit_refusal_message(error: Exception, info: dict[str, object]) -> str:
    """Hard refusal body: exact reason and estimate, and that nothing happened."""
    reasons = "\n".join(str(item) for item in info.get("reasons") or ()) or str(error)
    blocks = [reasons, _estimate_line(info)]
    blocks.append(_listing_block([str(item) for item in info.get("listing") or ()], limit=10))
    blocks.append("Nothing was copied and no task was started.")
    if isinstance(error, WorkspaceHardBlocked) or type(error).__name__ == "WorkspaceHardBlocked":
        blocks.append("Choose a different folder.")
    else:
        blocks.append("Choose a smaller folder, or remove files from this folder, then try again.")
    return "\n\n".join(blocks)


def _app_icon() -> QIcon:
    """Programmatic app icon: rounded accent tile with an 'A' mark."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(DARK.accent))
    painter.drawRoundedRect(6, 6, 52, 52, 14, 14)
    painter.setPen(QColor(DARK.on_accent))
    font = painter.font()
    font.setPixelSize(34)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "A")
    painter.end()
    return QIcon(pixmap)


class MainWindow(QMainWindow, AsyncMixin):
    """Persistent shell: icon rail, contextual sidebar, and stacked views."""

    def __init__(
        self,
        controller: object,
        settings: AppSettings | None = None,
        settings_file: Path | None = None,
    ):
        super().__init__()
        self.setObjectName("MainWindow")
        self.setWindowTitle("AgentOps")
        self.setMinimumSize(960, 620)
        self._controller = controller
        self._settings = settings if settings is not None else load_settings()
        self._settings_file = settings_file
        self._repository = (self._settings.repository or "").strip()
        self._seed_controller_config()
        self._bridge = ControllerBridge(controller, self)
        self._init_async(self._bridge)
        self._bridge.operation_event.connect(self._on_operation_event)

        self._active = False
        self._operation_started = 0.0
        self._pre_workflow_id: str | None = None
        self._follow_enabled = False
        self._first_show = True
        # In-memory only draft/start state (never persisted): the New Task
        # dialog's last values, kept across cancel/failure and cleared
        # only when a workflow actually starts.
        self._new_task_draft: dict[str, object] | None = None
        self._new_task_dialog_open = False
        self._start_in_flight = False
        self._pending_start: tuple | None = None
        self._start_just_completed = False
        # Recovery-banner state: one "recovery required" notification per
        # distinct interruption, and a dismissal that sticks until the
        # counts change.
        self._recovery_notified_detail = ""
        self._recovery_dismissed_detail = ""

        self._views: dict[str, QWidget] = {}
        self._nav_buttons: dict[str, IconButton] = {}
        self._palette = CommandPalette(self)

        self._build_chrome()
        self._build_views()
        self._build_shortcuts()
        self._build_tray()

        # Bottom-right of the content area (right of the rail and sidebar).
        self._toasts = ToastHost(self, anchor=self._content)
        self._poll = QTimer(self)
        self._poll.setInterval(1000)
        self._poll.timeout.connect(self._on_poll)

        self._apply_sidebar()
        self._sync_repository_label()
        self._set_status_idle()

    # ------------------------------------------------------------------
    # chrome
    # ------------------------------------------------------------------
    def _build_chrome(self) -> None:
        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_rail())

        # -- contextual sidebar ----------------------------------------
        # The Workspace (Workflows) sidebar: header, repository scope, and
        # the thread-list slot Phase C fills. Shown only on views listed in
        # _SIDEBAR_VIEWS; Ctrl+B / the panel-left toggle hide it there.
        self._sidebar = QWidget()
        self._sidebar.setObjectName("Sidebar")
        self._sidebar.setFixedWidth(SIDEBAR_WIDTH_NARROW)
        side = QVBoxLayout(self._sidebar)
        side.setContentsMargins(DARK.space_md, DARK.space_md, DARK.space_sm, DARK.space_md)
        side.setSpacing(DARK.space_sm)

        self._sidebar_header = QHBoxLayout()
        self._sidebar_header.setSpacing(DARK.space_xs)
        brand = QLabel("AgentOps")
        brand.setProperty("role", "title")
        self._sidebar_header.addWidget(brand)
        self._sidebar_header.addStretch(1)
        self._sidebar_toggle = IconButton("panel-left", "Hide sidebar  Ctrl+B", "Hide sidebar")
        self._sidebar_toggle.clicked.connect(lambda _checked=False: self.toggle_sidebar())
        self._sidebar_header.addWidget(self._sidebar_toggle)
        self._toggle_in_rail = False
        side.addLayout(self._sidebar_header)

        scope = QHBoxLayout()
        scope.setSpacing(DARK.space_xs)
        change = IconButton(
            "folder", "Choose repository...", size=28, icon_size=15, color=DARK.text_muted
        )
        change.clicked.connect(lambda _checked=False: self.choose_repository())
        scope.addWidget(change)
        self._repo_combo = QComboBox()
        self._repo_combo.setProperty("scope", True)
        self._repo_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._repo_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._repo_combo.setMinimumContentsLength(8)
        self._repo_combo.setToolTip("Switch repository")
        self._repo_combo.setAccessibleName("Repository")
        self._repo_combo.activated.connect(self._on_repo_combo)
        scope.addWidget(self._repo_combo, stretch=1)
        side.addLayout(scope)
        # Workspace mode for the selected folder (Git worktree vs sandbox),
        # directly under the switcher it describes. Synced on every
        # repository change by _sync_workspace_mode.
        mode_row = QHBoxLayout()
        mode_row.setContentsMargins(0, 0, 0, 0)
        mode_row.setSpacing(DARK.space_xs)
        self._workspace_badge = Badge("", parent=self._sidebar)
        self._workspace_badge.set_workspace_mode(None)
        self._workspace_badge.setAccessibleName("Workspace mode")
        mode_row.addWidget(self._workspace_badge, alignment=Qt.AlignmentFlag.AlignLeft)
        mode_row.addStretch(1)
        side.addLayout(mode_row)
        side.addStretch(1)
        side.addWidget(faint("Ctrl+K  command palette"))
        root.addWidget(self._sidebar)

        # -- content column: inline recovery bar above the views --------
        self._content = QWidget()
        self._content.setObjectName("Content")
        column = QVBoxLayout(self._content)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)

        # App-shell visibility for interrupted work: shows only when the
        # read-only controller probe finds rows the recovery passes would
        # reap, and hides again once recovered, dismissed, or superseded.
        self._recovery_banner = QFrame()
        self._recovery_banner.setObjectName("RecoveryBanner")
        banner = QHBoxLayout(self._recovery_banner)
        banner.setContentsMargins(DARK.space_page, DARK.space_xs, DARK.space_md, DARK.space_xs)
        banner.setSpacing(DARK.space_sm)
        mark = QLabel()
        mark.setPixmap(icon("triangle-alert", DARK.warning, 14))
        banner.addWidget(mark)
        heading = QLabel("Interrupted work detected")
        heading.setProperty("role", "title")
        banner.addWidget(heading)
        self._recovery_detail = QLabel("")
        self._recovery_detail.setProperty("role", "muted")
        self._recovery_detail.setWordWrap(True)
        banner.addWidget(self._recovery_detail, stretch=1)
        review = QPushButton("Review")
        review.setProperty("variant", "primary")
        review.clicked.connect(self.recover_interrupted_work)
        banner.addWidget(review)
        dismiss = IconButton("x", "Dismiss  Esc", "Dismiss", size=28, icon_size=14)
        dismiss.clicked.connect(lambda _checked=False: self._dismiss_recovery_banner())
        banner.addWidget(dismiss)
        self._recovery_banner.hide()
        # Esc closes the contextual banner; disabled while it is hidden so
        # the window-level shortcut never swallows Esc needlessly.
        self._banner_escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._banner_escape.setEnabled(False)
        self._banner_escape.activated.connect(self._dismiss_recovery_banner)
        column.addWidget(self._recovery_banner)

        self._stack = QStackedWidget()
        column.addWidget(self._stack, stretch=1)
        root.addWidget(self._content, stretch=1)

        # -- operation strip: status text + Cancel ---------------------
        # Re-parented into the active view's page header while an operation
        # runs (see _place_operation_bar); hidden while idle.
        self._operation_bar = QWidget()
        strip = QHBoxLayout(self._operation_bar)
        strip.setContentsMargins(0, 0, 0, 0)
        strip.setSpacing(DARK.space_sm)
        self._status_label = QLabel("Idle")
        self._status_label.setProperty("role", "muted")
        strip.addWidget(self._status_label)
        self._cancel_btn = QPushButton("Cancel")
        self._cancel_btn.setProperty("variant", "danger")
        self._cancel_btn.hide()
        self._cancel_btn.clicked.connect(self.cancel_operation)
        strip.addWidget(self._cancel_btn)
        self._operation_bar.hide()
        self.setCentralWidget(central)

    def _build_rail(self) -> QWidget:
        """52px icon rail: brand, one button per view, status, palette, settings."""
        rail = QWidget()
        rail.setObjectName("Rail")
        rail.setFixedWidth(RAIL_WIDTH)
        column = QVBoxLayout(rail)
        column.setContentsMargins(0, DARK.space_md, 0, DARK.space_md)
        column.setSpacing(DARK.space_xs)
        mark = QLabel()
        mark.setPixmap(_app_icon().pixmap(QSize(34, 34), self.devicePixelRatioF()))
        mark.setToolTip("AgentOps")
        column.addWidget(mark, alignment=Qt.AlignmentFlag.AlignHCenter)
        column.addSpacing(DARK.space_sm)
        # New Task entry (Ctrl+N and the palette still open the same dialog).
        self._new_task_btn = IconButton(
            "square-pen", "New task  Ctrl+N", "New task", color=DARK.text_muted
        )
        self._new_task_btn.clicked.connect(lambda _checked=False: self.open_new_task())
        column.addWidget(self._new_task_btn, alignment=Qt.AlignmentFlag.AlignHCenter)
        # The sidebar toggle parks here while the sidebar is collapsed, so
        # collapsing it never hides the way back (see _apply_sidebar).
        self._rail_toggle_slot = QVBoxLayout()
        column.addLayout(self._rail_toggle_slot)
        column.addSpacing(DARK.space_xs)
        self._rail_nav = QVBoxLayout()
        self._rail_nav.setSpacing(DARK.space_xs)
        column.addLayout(self._rail_nav)
        column.addStretch(1)
        # Status dot (operation state; tooltip mirrors the status text), then
        # the palette button; pinned views (Settings) land below them.
        self._status_dot = PulsingDot(size=9)
        self._status_dot.setToolTip("Idle")
        column.addWidget(self._status_dot, alignment=Qt.AlignmentFlag.AlignHCenter)
        column.addSpacing(DARK.space_xs)
        self._palette_btn = IconButton("command", "Command palette  Ctrl+K")
        self._palette_btn.clicked.connect(lambda _checked=False: self.open_palette())
        column.addWidget(self._palette_btn, alignment=Qt.AlignmentFlag.AlignHCenter)
        self._rail_bottom = QVBoxLayout()
        self._rail_bottom.setSpacing(DARK.space_xs)
        column.addLayout(self._rail_bottom)
        return rail

    def _rail_separator(self) -> QFrame:
        line = QFrame()
        line.setObjectName("RailSeparator")
        line.setFixedSize(20, 1)
        return line

    def _build_views(self) -> None:
        context = ViewContext(
            bridge=self._bridge,
            repository=lambda: self._repository,
            navigate=self.navigate,
            toast=self.toast,
            settings=lambda: self._settings,
            open_task=self.open_task,
            open_run=self.open_run,
            operation_active=lambda: self._active,
            update_settings=self.update_settings,
            new_task=self.open_new_task,
            start_task=self.start_task,
        )
        self._views_ctx = context
        self._views = create_views(context)
        group_starters = {ids[0] for _name, ids in _NAV_GROUPS[1:-1]}
        pinned = set(_NAV_GROUPS[-1][1])
        for index, (view_id, title, _factory) in enumerate(VIEW_SPECS):
            view = self._views.get(view_id)
            if view is None:
                continue
            tooltip = f"{title}  Ctrl+{(index + 1) % 10}" if index < 10 else title
            button = IconButton(_RAIL_ICONS.get(view_id, "circle-dashed"), tooltip, title)
            button.setCheckable(True)
            button.clicked.connect(lambda _checked=False, vid=view_id: self.navigate(vid))
            target = self._rail_bottom if view_id in pinned else self._rail_nav
            if view_id in group_starters:
                target.addWidget(self._rail_separator(), alignment=Qt.AlignmentFlag.AlignHCenter)
            target.addWidget(button, alignment=Qt.AlignmentFlag.AlignHCenter)
            self._nav_buttons[view_id] = button
            self._stack.addWidget(view)
            if index == 0:
                self._stack.setCurrentWidget(view)
                button.setChecked(True)
        # Failures badge: the dashboard's own dashboard_summary poll reports
        # the needs-attention count; no extra state read.
        attention = getattr(self._views.get("dashboard"), "attention_changed", None)
        failures_button = self._nav_buttons.get("failures")
        if attention is not None and failures_button is not None:
            attention.connect(failures_button.set_badge)
        self._mount_thread_list()

    def _mount_thread_list(self) -> None:
        """Fill the contextual sidebar with the Workflows search row (under the
        header) and thread list (in place of the spacer above the hint)."""
        parts = getattr(self._views.get("workflows"), "sidebar_parts", None)
        if not callable(parts):
            return
        filters, threads = parts()
        self._views["workflows"].pane_changed.connect(lambda _open: self._apply_sidebar())
        side = self._sidebar.layout()
        side.insertWidget(1, filters)
        for index in range(side.count()):
            if side.itemAt(index).spacerItem() is not None:
                side.takeAt(index)
                side.insertWidget(index, threads, stretch=1)
                break

    def _build_shortcuts(self) -> None:
        # Registry kept for discovery/tests: sequence -> shortcut.
        self._shortcuts: dict[str, QShortcut] = {}
        for sequence, method in _SHORTCUTS:
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(getattr(self, method))
            self._shortcuts[sequence] = shortcut
        for index, (view_id, _title, _factory) in enumerate(VIEW_SPECS):
            if index > 9:
                break
            digit = (index + 1) % 10
            shortcut = QShortcut(QKeySequence(f"Ctrl+{digit}"), self)
            shortcut.activated.connect(lambda vid=view_id: self.navigate(vid))
            self._shortcuts[f"Ctrl+{digit}"] = shortcut

    def _build_tray(self) -> None:
        self._tray = QSystemTrayIcon(_app_icon(), self)
        self._tray.setToolTip("AgentOps - Idle")
        menu = QMenu()
        show_action = QAction("Show AgentOps", self)
        show_action.triggered.connect(self._show_window)
        hide_action = QAction("Hide AgentOps", self)
        hide_action.triggered.connect(self.hide)
        new_action = QAction("New Task...", self)
        new_action.triggered.connect(lambda _checked=False: self.open_new_task())
        quit_action = QAction("Quit", self)
        quit_action.triggered.connect(self.close)
        menu.addAction(show_action)
        menu.addAction(hide_action)
        menu.addAction(new_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(
            lambda reason: (
                self._show_window() if reason == QSystemTrayIcon.ActivationReason.Trigger else None
            )
        )
        self._tray.show()

    def _set_tray_status(self, status: str) -> None:
        """Tray tooltip mirrors the operation status (task status at a glance)."""
        self._tray.setToolTip(f"AgentOps - {status}" if status else "AgentOps")

    def _show_window(self) -> None:
        """Bring the window back from a minimized or hidden state."""
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    # ------------------------------------------------------------------
    # layout persistence
    # ------------------------------------------------------------------
    def restore_geometry(self) -> None:
        """Apply saved window geometry/maximize state before the first show."""
        geometry = self._settings.geometry
        if geometry:
            try:
                self.restoreGeometry(QByteArray.fromBase64(geometry.encode("ascii")))
            except (ValueError, TypeError):
                pass
        if self._settings.maximized:
            self.showMaximized()

    def _persist_window_state(self) -> None:
        try:
            encoded = bytes(self.saveGeometry().toBase64()).decode("ascii")
            self._settings.geometry = encoded
        except (AttributeError, ValueError):
            pass
        self._settings.maximized = bool(self.isMaximized())

    def _save_settings(self) -> None:
        save_settings(self._settings, self._settings_file)

    # ------------------------------------------------------------------
    # repository
    # ------------------------------------------------------------------
    def _sync_repository_label(self) -> None:
        """Rebuild the repository switcher: current repo first, recents after."""
        combo = self._repo_combo
        combo.blockSignals(True)
        try:
            combo.clear()
            paths = [self._repository, *self._settings.recent_repositories]
            seen: list[str] = []
            for path in paths:
                if path and path not in seen:
                    seen.append(path)
            if not seen:
                combo.addItem("No repository chosen", None)
            for path in seen:
                combo.addItem(_repository_label(path), path)
                combo.setItemData(combo.count() - 1, path, Qt.ItemDataRole.ToolTipRole)
            combo.setCurrentIndex(0)
        finally:
            combo.blockSignals(False)
        self._sync_workspace_mode()

    def _sync_workspace_mode(self) -> None:
        """Refresh the mode badge for the current repository folder.

        Resolved through the controller seam the badge exists for; a
        controller without it (test doubles) simply leaves the badge
        hidden instead of guessing from the path text.
        """
        badge = getattr(self, "_workspace_badge", None)
        if badge is None:
            return
        mode: object = None
        method = getattr(self._controller, "workspace_mode", None)
        if callable(method) and self._repository:
            try:
                info = method(self._repository)
            except Exception:  # noqa: BLE001 - badge stays hidden on failure
                info = None
            if isinstance(info, dict):
                mode = info.get("mode")
            elif isinstance(info, str):
                mode = info
        badge.set_workspace_mode(mode)

    def _on_repo_combo(self, index: int) -> None:
        """Instant repository switch straight from the persisted recents."""
        path = self._repo_combo.itemData(index)
        if isinstance(path, str) and path.strip():
            self.set_repository(path)

    def _seed_controller_config(self) -> None:
        """Hand the persisted repository and explicit config to the controller.

        A launch-time explicit config wins over the persisted settings
        value. Both calls are guarded so a controller without config
        resolution (test doubles) keeps working unchanged.
        """
        stored = str(getattr(self._settings, "config_path", "") or "").strip()
        set_explicit = getattr(self._controller, "set_explicit_config", None)
        if stored and callable(set_explicit) and not getattr(self._controller, "config_path", None):
            try:
                set_explicit(stored)
            except Exception:
                pass
        self._sync_config_target(self._repository)

    def _sync_config_target(self, path: str) -> dict | None:
        """Re-resolve the controller config for ``path``; return its info.

        The controller records the target repository and re-resolves the
        configuration through the CLI precedence (explicit, repo, user,
        bundled), so every read and run started afterwards uses the new
        repository's config. A malformed file comes back as info carrying
        an ``error`` instead of raising here.
        """
        method = getattr(self._controller, "set_target_directory", None)
        if not callable(method):
            return None
        try:
            info = method(path)
        except Exception:
            return None
        return info if isinstance(info, dict) else None

    def set_repository(self, path: str) -> None:
        cleaned = str(path).strip()
        if not cleaned or cleaned == self._repository:
            return
        self._repository = cleaned
        self._settings.touch_repository(cleaned)
        self._save_settings()
        self._sync_repository_label()
        # The banner and its notification belonged to the previous repo.
        self._recovery_notified_detail = ""
        self._recovery_dismissed_detail = ""
        self._hide_recovery_banner()
        # Re-resolve configuration for the new target repository now: the
        # repo config (or the malformed-config error) is current before
        # any view refreshes or a task starts.
        config_info = self._sync_config_target(cleaned)
        config_error = str((config_info or {}).get("error") or "")
        if config_error:
            self.toast("Configuration error", config_error, "error")
        else:
            self.toast("Repository switched", cleaned, "info")
        active = self._stack.currentWidget()
        refresh = getattr(active, "refresh", None)
        if callable(refresh):
            refresh()
        self._check_interrupted_work()

    def choose_repository(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose repository", self._repository or "")
        if chosen:
            self.set_repository(chosen)

    def update_settings(self, updates: dict) -> None:
        """Apply partial settings changes from views and persist them."""
        repository = updates.get("repository")
        if isinstance(repository, str) and repository:
            self.set_repository(repository)
        changed = False
        for key in ("sidebar_collapsed", "config_path", "last_view", "maximized"):
            if key in updates and getattr(self._settings, key) != updates[key]:
                setattr(self._settings, key, updates[key])
                changed = True
        if "recent_repositories" in updates:
            recent = updates["recent_repositories"]
            if not isinstance(recent, list) or any(not isinstance(item, str) for item in recent):
                raise ValueError("recent_repositories must be a list of repository paths.")
            cleaned: list[str] = []
            for item in recent:
                path = item.strip()
                if path and path not in cleaned:
                    cleaned.append(path)
            cleaned = cleaned[:RECENT_REPOSITORY_LIMIT]
            if cleaned != self._settings.recent_repositories:
                self._settings.recent_repositories = cleaned
                changed = True
            self._sync_repository_label()
        if "sidebar_collapsed" in updates:
            self._apply_sidebar()
        if changed:
            self._save_settings()
        if "config_path" in updates:
            # A settings-chosen explicit config wins over the repo config,
            # reconciled on the controller immediately, with a malformed
            # file reported instead of silently dropped.
            method = getattr(self._controller, "set_explicit_config", None)
            if callable(method):
                try:
                    info = method(updates.get("config_path"))
                except Exception as error:  # noqa: BLE001 - surface it, keep the window alive
                    self.toast("Configuration error", str(error), "error")
                else:
                    if isinstance(info, dict) and info.get("error"):
                        self.toast("Configuration error", str(info["error"]), "error")

    def _apply_sidebar(self) -> None:
        """Show the contextual sidebar on its views unless collapsed.

        The toggle lives in the sidebar header; while collapsed it parks in
        the rail so the sidebar can always be brought back.
        """
        current = self._stack.currentWidget()
        contextual = any(self._views.get(view_id) is current for view_id in _SIDEBAR_VIEWS)
        # Below 1280px an open right pane takes the thread list's room.
        collapsed = bool(self._settings.sidebar_collapsed) or self._sidebar_squeezed()
        self._sidebar.setVisible(contextual and not collapsed)
        name = "Show sidebar" if collapsed else "Hide sidebar"
        self._sidebar_toggle.setToolTip(f"{name}  Ctrl+B")
        self._sidebar_toggle.setAccessibleName(name)
        if collapsed != self._toggle_in_rail:
            self._toggle_in_rail = collapsed
            if collapsed:
                self._rail_toggle_slot.addWidget(
                    self._sidebar_toggle, alignment=Qt.AlignmentFlag.AlignHCenter
                )
            else:
                self._sidebar_header.addWidget(self._sidebar_toggle)
        self._sidebar_toggle.setVisible(contextual)
        self._fit_sidebar_width()

    def _fit_sidebar_width(self) -> None:
        wide = self.width() >= SIDEBAR_WIDE_FROM
        self._sidebar.setFixedWidth(SIDEBAR_WIDTH_WIDE if wide else SIDEBAR_WIDTH_NARROW)

    def _sidebar_squeezed(self) -> bool:
        pane_open = getattr(self._views.get("workflows"), "pane_open", None)
        return self.width() < SIDEBAR_WIDE_FROM and callable(pane_open) and pane_open()

    def toggle_sidebar(self) -> None:
        if self._sidebar_squeezed():
            self._views["workflows"].close_pane()  # bring the list back
            if not self._settings.sidebar_collapsed:
                return
        self._settings.sidebar_collapsed = not self._settings.sidebar_collapsed
        self._apply_sidebar()
        self._save_settings()

    # ------------------------------------------------------------------
    # navigation
    # ------------------------------------------------------------------
    def navigate(self, view_id: str) -> None:
        view = self._views.get(view_id)
        if view is None:
            return
        for button_id, button in self._nav_buttons.items():
            button.setChecked(button_id == view_id)
        if self._stack.currentWidget() is view:
            refresh = getattr(view, "refresh", None)
            if callable(refresh):
                refresh()
            return
        self._stack.setCurrentWidget(view)
        self._fade_stack()
        self._apply_sidebar()
        self._place_operation_bar()
        if self._settings.last_view != view_id:
            self._settings.last_view = view_id
            self._save_settings()
        refresh = getattr(view, "refresh", None)
        if callable(refresh):
            refresh()

    def _place_operation_bar(self) -> None:
        """Keep the status text + Cancel strip in the active view's header."""
        header = getattr(self._stack.currentWidget(), "_page_header", None)
        layout = header.layout() if header is not None else None
        if layout is None:
            return
        if self._operation_bar.parentWidget() is not header:
            # After the header's title column and stretch: first action.
            layout.insertWidget(min(2, layout.count()), self._operation_bar)
        self._operation_bar.setVisible(self._active)

    def _fade_stack(self) -> None:
        effect = QGraphicsOpacityEffect(self._stack)
        effect.setOpacity(0.0)
        self._stack.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b"opacity", self._stack)
        animation.setDuration(140)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)

        def clear_effect() -> None:
            # Keep the effect only for the fade itself. A permanently
            # installed opacity effect renders the whole stack through an
            # offscreen buffer; with the Settings scroll area that left
            # stale regions from the previous view until a repaint.
            if self._stack.graphicsEffect() is effect:
                self._stack.setGraphicsEffect(None)

        animation.finished.connect(clear_effect)
        animation.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)

    def refresh_active(self) -> None:
        active = self._stack.currentWidget()
        refresh = getattr(active, "refresh", None)
        if callable(refresh):
            refresh()
        self._check_interrupted_work()

    def active_view(self) -> QWidget | None:
        return self._stack.currentWidget()

    # ------------------------------------------------------------------
    # detail navigation
    # ------------------------------------------------------------------
    def open_task(self, workflow_id: str, task_id: str = "") -> None:
        view = self._views.get("workflows")
        if view is None:
            return
        self.navigate("workflows")
        show = getattr(view, "show_workflow", None)
        if callable(show):
            show(workflow_id, task_id or None)

    def open_run(self, run_id: str) -> None:
        view = self._views.get("runs")
        if view is None:
            return
        self.navigate("runs")
        show = getattr(view, "show_run", None)
        if callable(show):
            show(run_id)

    # ------------------------------------------------------------------
    # notifications
    # ------------------------------------------------------------------
    def toast(self, title: str, message: str = "", kind: str = "info") -> None:
        self._toasts.show_toast(title, message, kind)

    def _notify_tray(self, title: str, message: str) -> None:
        if self.isHidden() or self.isMinimized():
            self._tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information)

    # ------------------------------------------------------------------
    # interrupted work / recovery
    # ------------------------------------------------------------------
    @staticmethod
    def _recovery_summary(counts: dict) -> str:
        """Human summary of interrupted-work counts, e.g. "2 runs require recovery"."""
        parts: list[str] = []
        total = 0
        for key, singular in (
            ("agent_runs", "run"),
            ("verification_runs", "verification run"),
            ("tasks", "task"),
        ):
            count = int(counts.get(key) or 0)
            total += count
            if count:
                parts.append(f"{count} {singular if count == 1 else singular + 's'}")
        verb = "requires" if total == 1 else "require"
        return f"{' and '.join(parts)} {verb} recovery"

    def _check_interrupted_work(self) -> None:
        """Refresh the recovery banner from a read-only controller probe.

        Runs only while idle: during an operation the live rows are not
        interrupted, so flagging them would cry wolf every poll.
        """
        if self._active or not self._repository:
            return
        directory = self._repository
        self.submit(
            "interrupted-work",
            lambda: self._controller.interrupted_work(directory),
            lambda counts: self._apply_interrupted_counts(directory, counts),
        )

    def _apply_interrupted_counts(self, directory: str, counts: object) -> None:
        if directory != self._repository or self._active or not isinstance(counts, dict):
            return  # stale: repository switched or an operation started since submit
        total = int(counts.get("total") or 0)
        if total <= 0:
            self._recovery_notified_detail = ""
            self._recovery_dismissed_detail = ""
            self._hide_recovery_banner()
            return
        detail = self._recovery_summary(counts)
        self._recovery_detail.setText(detail)
        if detail == self._recovery_dismissed_detail:
            return  # operator dismissed this exact interruption
        self._show_recovery_banner()
        if detail != self._recovery_notified_detail:
            # One "recovery required" notification per distinct
            # interruption, not one per refresh/poll cycle.
            self._recovery_notified_detail = detail
            self.toast("Interrupted work detected", detail, "warning")
            self._notify_tray("Interrupted work detected", detail)

    def _show_recovery_banner(self) -> None:
        self._recovery_banner.show()
        self._banner_escape.setEnabled(True)

    def _hide_recovery_banner(self) -> None:
        self._recovery_banner.hide()
        self._banner_escape.setEnabled(False)

    def _dismiss_recovery_banner(self) -> None:
        """Dismiss (button or Esc) until the counts or repository change."""
        self._recovery_dismissed_detail = self._recovery_detail.text()
        self._hide_recovery_banner()

    def recover_interrupted_work(self) -> None:
        """Palette/banner action: confirm and run the existing recovery passes."""
        if self._active:
            self.toast(
                "Operation in progress",
                "Wait for the running operation to finish before recovering.",
                "warning",
            )
            return
        if not self._repository:
            self.toast("No repository", "Choose a repository before recovering.", "warning")
            return
        directory = self._repository
        self.submit(
            "recover-interrupted",
            lambda: self._controller.interrupted_work(directory),
            lambda counts: self._confirm_recovery(directory, counts),
        )

    def _confirm_recovery(self, directory: str, counts: object) -> None:
        if directory != self._repository or self._active or not isinstance(counts, dict):
            return
        if int(counts.get("total") or 0) <= 0:
            self.toast("Nothing to recover", "No interrupted work in this repository.", "info")
            return
        answer = QMessageBox.question(
            self,
            "Recover interrupted work",
            f"{self._recovery_summary(counts)}.\n\n"
            "Mark interrupted runs, verification runs, and tasks as failed or blocked "
            "so the queue can proceed? Interrupted work never counts as success "
            "and worktrees are preserved.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.submit(
            "recover-apply",
            lambda: self._controller.recover_interrupted(directory),
            lambda summary: self._on_recovered(directory, summary),
        )

    def _on_recovered(self, directory: str, summary: object) -> None:
        if directory != self._repository:
            return
        counts = summary if isinstance(summary, dict) else {}
        recovered = sum(
            int(counts.get(key) or 0) for key in ("agent_runs", "verification_runs", "tasks")
        )
        if recovered:
            self.toast("Recovery applied", self._recovery_summary(counts), "success")
        else:
            self.toast("Nothing to recover", "", "info")
        self._recovery_notified_detail = ""
        self._recovery_dismissed_detail = ""
        self._hide_recovery_banner()
        self.refresh_active()

    # ------------------------------------------------------------------
    # command palette / shortcuts
    # ------------------------------------------------------------------
    def open_palette(self) -> None:
        commands: list[Command] = []
        for index, (view_id, title, _factory) in enumerate(VIEW_SPECS):
            if view_id == "settings":
                continue  # exposed as the standalone "Settings" command below
            digit = (index + 1) % 10
            commands.append(
                Command(
                    title=f"Open {title}",
                    run=lambda vid=view_id: self.navigate(vid),
                    keywords=f"view open navigate {view_id}",
                    shortcut=f"Ctrl+{digit}",
                    group="Navigation",
                )
            )
        commands.extend(
            [
                Command(
                    "New Task...",
                    self.open_new_task,
                    keywords="create start task workflow",
                    shortcut="Ctrl+N",
                    group="Actions",
                ),
                Command(
                    "Recover Interrupted Work",
                    self.recover_interrupted_work,
                    keywords="recovery interrupted crashed stranded restore",
                    group="Actions",
                ),
                Command(
                    "Refresh",
                    self.refresh_active,
                    keywords="reload update sync",
                    shortcut="F5",
                    group="Actions",
                ),
                Command(
                    "Settings",
                    lambda: self.navigate("settings"),
                    keywords="preferences configure options",
                    shortcut="Ctrl+0",
                    group="Actions",
                ),
                Command(
                    "Toggle sidebar",
                    self.toggle_sidebar,
                    keywords="navigation panel",
                    shortcut="Ctrl+B",
                    group="Actions",
                ),
                Command(
                    "Change repository...",
                    self.choose_repository,
                    keywords="repo folder path switch",
                    group="Actions",
                ),
            ]
        )
        if self._active:
            commands.append(
                Command(
                    "Cancel active operation", self.cancel_operation, keywords="stop abort kill"
                )
            )
        for path in self._settings.recent_repositories:
            commands.append(
                Command(
                    title=f"Open repository {path}",
                    run=lambda p=path: self.set_repository(p),
                    keywords="repo recent open",
                    group="Repositories",
                )
            )
        self._palette.set_commands(commands)
        self._palette.open_centered()

    def open_new_task(
        self,
        initial_description: str = "",
        initial_agent: str | None = None,
        initial_model: str | None = None,
    ) -> None:
        if self._active:
            self.toast(
                "Operation in progress",
                "Cancel the running task before starting another.",
                "warning",
            )
            return
        # Reopening after a cancel or a failed start prefills the last
        # values (memory only); explicit initials (the dashboard hero)
        # still win for the fields they provide.
        draft = self._new_task_draft or {}
        description = str(initial_description or "").strip() or str(draft.get("description") or "")
        agent = initial_agent if initial_agent is not None else draft.get("agent")
        model = initial_model if initial_model is not None else draft.get("model")
        dialog = NewTaskDialog(
            self._views_ctx,
            self,
            initial_description=description,
            initial_agent=str(agent) if agent else None,
            initial_repository=str(draft.get("repository") or ""),
            initial_verification=draft.get("verification_profile"),
            initial_explicit=bool(draft.get("explicit")) if agent is None else False,
            initial_model=str(model) if model else None,
        )
        self._new_task_dialog_open = True
        try:
            dialog.exec()
        finally:
            self._new_task_dialog_open = False
        if dialog.started and self._start_just_completed:
            self._new_task_draft = None
            self._start_just_completed = False
        else:
            # Cancel/X/Esc, or a start whose confirmation is still
            # pending: keep every value for the next open.  The Start
            # button itself launched the task (dialog.started); a
            # confirmed workflow-started clears this draft.
            self._new_task_draft = dialog.draft_values()
        dialog.deleteLater()

    # ------------------------------------------------------------------
    # task lifecycle
    # ------------------------------------------------------------------
    def start_task(
        self,
        description: str,
        repository: object = None,
        agent: object = None,
        verification_profile: object = None,
        *,
        model: object = None,
        on_started=None,
        on_failed=None,
        draft: dict[str, object] | None = None,
    ) -> bool:
        """Validate synchronously, then launch through the bridge.

        Returns ``False`` only for synchronous rejections (no repository,
        empty description, an operation already running).  ``True`` means
        the launch was submitted, not that a workflow started: callers
        that hold draft text (the composer, the New Task dialog) clear it
        from ``on_started``, which fires on the confirmed
        ``workflow-started`` event, and keep it when ``on_failed`` fires
        for an async launch failure.  ``draft`` (dialog values) is kept
        in memory on failure and the dialog reopens with it.  A non-Git
        confirmation tier asks first and retries this same start only on
        an explicit Yes; cancel and hard refusals keep the draft.
        """

        def failed(message: str) -> None:
            if on_failed is not None:
                try:
                    on_failed(message)
                except RuntimeError:
                    pass  # dialog widgets already gone

        target = str(repository or self._repository).strip()
        if not target:
            self.toast("No repository", "Choose a repository before starting a task.", "error")
            failed("Choose a repository before starting a task.")
            return False
        description = str(description).strip()
        if not description:
            self.toast("Nothing to do", "Describe the task first.", "error")
            failed("Describe the task first.")
            return False
        if self._active or self._start_in_flight:
            self.toast(
                "Operation in progress",
                "Cancel the running task before starting another.",
                "warning",
            )
            failed("An operation is already running.")
            return False
        if target != self._repository:
            self.set_repository(target)
        directory = self._repository
        agent_name = str(agent) if agent else None
        profile = str(verification_profile) if verification_profile else None
        model_name = str(model).strip() or None if model else None

        def preflight() -> object:
            payload = self._controller.list_workflows(directory, limit=1)
            rows = payload.get("workflows") if isinstance(payload, dict) else None
            return rows[0].get("id") if rows else None

        def launch(pre_id: object, confirm_nongit: bool = False) -> None:
            self._start_in_flight = False
            self._pre_workflow_id = str(pre_id) if pre_id else None
            # Only a confirmed retry passes confirm_nongit, so controller
            # doubles and older seams without the keyword keep working on
            # the ordinary path byte for byte.
            extra: dict[str, object] = {"confirm_nongit": True} if confirm_nongit else {}
            if model_name is not None:
                extra["model"] = model_name
            try:
                self._controller.run_task(
                    description,
                    directory,
                    self._bridge.operation_callback(),
                    agent=agent_name,
                    verification_profile=profile,
                    **extra,
                )
            except Exception as error:  # noqa: BLE001 - surface start failures
                self._set_status_idle()
                if _is_confirmation_required(error) and not confirm_nongit:
                    # Non-Git confirmation tier: ask once, then retry this
                    # same start (same draft callbacks) confirmed. Cancel
                    # keeps the draft and starts nothing.
                    if self._confirm_nongit_start(error):
                        launch(pre_id, confirm_nongit=True)
                    else:
                        self.toast(
                            "Task not started",
                            "Nothing was copied and no task was started.",
                            "info",
                        )
                        self._fail_pending_start(str(error), reopen=True)
                    return
                if _is_confirmation_required(error) or _is_workspace_policy_error(error):
                    # Hard block/refusal (or a confirmation that persisted
                    # after confirming): no retry is offered.
                    self._show_workspace_policy_error(error)
                    self._fail_pending_start(str(error), reopen=True)
                    return
                self.toast("Unable to start task", str(error), "error")
                self._fail_pending_start(str(error), reopen=True)
                return
            self._follow_enabled = True
            self._mark_operation("Starting task...")

        self._start_in_flight = True
        self._pending_start = (on_started, on_failed, draft)
        self.submit("start-task", preflight, launch, lambda message: launch(None))
        return True

    def _confirm_nongit_start(self, error: Exception) -> bool:
        """Ask before copying a non-Git folder into a sandbox (Yes starts)."""
        answer = QMessageBox.question(
            self,
            "Confirm non-Git sandbox",
            _nongit_confirmation_message(_policy_error_info(error)),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _show_workspace_policy_error(self, error: Exception) -> None:
        """Hard workspace refusal: exact reason and estimate, no retry offered."""
        QMessageBox.warning(
            self,
            "This folder cannot be used",
            _nongit_refusal_message(error, _policy_error_info(error)),
        )

    def _complete_pending_start(self) -> None:
        """The workflow-started event confirms a pending start."""
        pending, self._pending_start = self._pending_start, None
        self._new_task_draft = None
        self._start_just_completed = True
        if pending is not None and pending[0] is not None:
            try:
                pending[0]()
            except RuntimeError:
                pass  # composer gone; nothing to clear

    def _fail_pending_start(self, message: str, *, reopen: bool = False) -> None:
        """A start failed before any workflow started; keep its draft."""
        pending, self._pending_start = self._pending_start, None
        if pending is None:
            return
        _on_started, on_failed, draft = pending
        if draft is not None:
            self._new_task_draft = dict(draft)
        if on_failed is not None:
            try:
                on_failed(message)
            except RuntimeError:
                pass  # dialog widgets already gone
        if reopen and draft is not None and not self._new_task_dialog_open and self.isVisible():
            self.open_new_task()

    def cancel_operation(self) -> None:
        if not self._active:
            return
        try:
            self._controller.cancel()
        except Exception as error:  # noqa: BLE001 - surface cancel failures
            self.toast("Cancel failed", str(error), "error")
            return
        self._cancel_btn.setEnabled(False)
        self.toast("Cancellation requested", "The operation will stop shortly.", "info")

    # ------------------------------------------------------------------
    # operation events
    # ------------------------------------------------------------------
    def _on_operation_event(self, event: object) -> None:
        if not isinstance(event, dict):
            return
        kind = str(event.get("kind") or "")
        active = self._stack.currentWidget()
        handler = getattr(active, "on_operation_event", None)
        if callable(handler):
            handler(event)

        if kind == "workflow-started":
            self._complete_pending_start()
            self._mark_operation("Task running...")
            worktree = str(event.get("worktree") or "")
            self.toast("Workflow started", Path(worktree).name if worktree else "", "success")
            self.navigate("workflows")
        elif kind == "workflow-result":
            self._follow_enabled = False
            workflow_id = str(event.get("workflow_id") or "")
            merged = bool(event.get("merged"))
            ready = bool(event.get("ready"))
            if event.get("copy_back_pending"):
                self.toast(
                    "Ready, copy-back pending",
                    "The sandbox is ready. Copy its changes back or discard it from the workflow.",
                    "success",
                )
                self._notify_tray("AgentOps", "Ready, copy-back pending")
            elif ready and isinstance(event.get("copy_back_result"), dict):
                self.toast("Workflow finished", "Changes copied back to your folder.", "success")
                self._notify_tray("AgentOps", "Workflow finished; changes copied back")
            elif ready and merged:
                self.toast("Workflow finished", "Changes merged into the base branch.", "success")
                self._notify_tray("AgentOps", "Workflow merged into the base branch")
            elif ready:
                self.toast("Workflow finished", "Ready, but nothing was merged.", "warning")
                self._notify_tray("AgentOps", "Workflow finished; nothing was merged")
            else:
                self._notify_incomplete_workflow(workflow_id)
            if workflow_id:
                # Hand the event's sandbox preview/result to the workflows
                # view even when another view was active for the event, so
                # the copy-back card is right before any reload lands.
                view = self._views.get("workflows")
                preview = event.get("copy_back_preview")
                setter = getattr(view, "_set_copyback_preview", None)
                if isinstance(preview, dict) and callable(setter):
                    setter(workflow_id, preview)
                else:
                    result_setter = getattr(view, "_set_copyback_result", None)
                    if isinstance(event.get("copy_back_result"), dict) and callable(result_setter):
                        result = dict(event["copy_back_result"])  # type: ignore[arg-type]
                        result.setdefault("kind", "copy_back")
                        result_setter(workflow_id, result)
                self.open_task(workflow_id)
        elif kind == "conflict":
            self._follow_enabled = False
            self.toast("Merge conflict", str(event.get("error") or ""), "error")
            self._notify_tray("Merge conflict", str(event.get("error") or ""))
            workflow_id = str(event.get("workflow_id") or "")
            if workflow_id:
                self.open_task(workflow_id)
        elif kind == "cancelled":
            self._fail_pending_start("The operation was cancelled before the workflow started.")
            self.toast("Operation cancelled", "", "warning")
        elif kind == "error":
            policy = event.get("workspace_policy")
            message = str(
                (policy.get("error") if isinstance(policy, dict) else None)
                or event.get("error")
                or "The task could not be started."
            )
            self._fail_pending_start(message, reopen=True)
            self._follow_enabled = False
            self.toast("Operation failed", message, "error")
            self._notify_tray("Operation failed", message)
        elif kind == "result":
            succeeded = bool(event.get("succeeded"))
            self.toast(
                f"Run {'succeeded' if succeeded else 'failed'}",
                f"{event.get('agent') or ''} exit {event.get('exit_code')}",
                "success" if succeeded else "error",
            )
            if not succeeded:
                self._notify_tray("Agent run failed", str(event.get("agent") or ""))
        elif kind == "thread-finished":
            self._fail_pending_start("The task did not start.")
            self._follow_enabled = False
            self._set_status_idle()
            self._cancel_btn.setEnabled(True)
            self.refresh_active()  # also re-probes interrupted work now idle

    def _notify_incomplete_workflow(self, workflow_id: str) -> None:
        """Name why the workflow did not reach READY: verification vs blocked."""
        fallback = "Open the workflow to inspect verification."
        if not workflow_id or not self._repository:
            self.toast("Workflow not ready", fallback, "warning")
            self._notify_tray("Workflow not ready", fallback)
            return
        directory = self._repository

        def read_readiness() -> object:
            return self._controller.workflow_readiness(directory, workflow_id)

        def on_readiness(payload: object) -> None:
            if not isinstance(payload, dict):
                self.toast("Workflow not ready", fallback, "warning")
                self._notify_tray("Workflow not ready", fallback)
                return
            reasons = [str(reason) for reason in payload.get("reasons") or ()]
            detail = "; ".join(reasons[:3]) or fallback
            if not payload.get("verification_ok", True):
                self.toast("Verification failed", detail, "error")
                self._notify_tray("Verification failed", detail)
            else:
                self.toast("Workflow blocked", detail, "warning")
                self._notify_tray("Workflow blocked", detail)

        self.submit(
            f"readiness-{workflow_id}",
            read_readiness,
            on_readiness,
            lambda _message: self.toast("Workflow not ready", fallback, "warning"),
        )

    def _mark_operation(self, status: str = "") -> None:
        if not self._active:
            self._active = True
            self._operation_started = time.monotonic()
            self._cancel_btn.show()
            self._new_task_btn.setEnabled(False)
            self._poll.start()
            self._place_operation_bar()
        self._status_dot.set_pulsing(True)
        if status:
            self._status_label.setText(status)
            self._status_dot.setToolTip(status)
            self._set_tray_status(status)

    def _set_status_idle(self) -> None:
        self._active = False
        self._status_dot.set_pulsing(False)
        foreground, _background = status_colors("passed")
        self._status_dot.set_color(foreground)
        self._status_label.setText("Idle")
        self._status_dot.setToolTip("Idle")
        self._cancel_btn.hide()
        self._cancel_btn.setEnabled(True)
        self._operation_bar.hide()
        self._new_task_btn.setEnabled(True)
        self._poll.stop()
        self._set_tray_status("Idle")

    def _on_poll(self) -> None:
        elapsed = time.monotonic() - self._operation_started
        self._status_label.setText(f"Running {format_duration(elapsed)}")
        self._status_dot.setToolTip(self._status_label.text())
        self._set_tray_status(self._status_label.text())
        # Coalesce polls: while the active view still has a read in
        # flight, submitting another only queues duplicate controller
        # work whose delivery would be dropped as stale anyway.  The
        # follow check stays immediate and separate.
        active = self._stack.currentWidget()
        in_flight = getattr(active, "has_in_flight", None)
        if not (callable(in_flight) and in_flight()):
            self.refresh_active()
        if self._follow_enabled:
            self._check_follow()

    def _check_follow(self) -> None:
        """After starting a task, open the new workflow once it persists."""
        directory = self._repository
        pre_id = self._pre_workflow_id

        def list_recent() -> object:
            payload = self._controller.list_workflows(directory, limit=5)
            return payload.get("workflows") if isinstance(payload, dict) else None

        def on_rows(rows: object) -> None:
            if not self._follow_enabled or not isinstance(rows, list):
                return
            for row in rows:
                workflow_id = str(row.get("id") or "")
                if not workflow_id or workflow_id == pre_id:
                    continue
                self._follow_enabled = False
                self.open_task(workflow_id)
                return

        self.submit("follow", list_recent, on_rows)

    # ------------------------------------------------------------------
    # window lifecycle
    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        if self._first_show:
            self._first_show = False
            initial = self._settings.last_view
            if initial not in self._views:
                initial = next(iter(self._views), "")
            if initial:
                self.navigate(initial)
            # Start with focus on the content, not the first rail button:
            # an auto-focused icon button draws its focus ring and reads as
            # "selected" next to the real selection.
            central = self.centralWidget()
            central.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
            central.setFocus(Qt.FocusReason.OtherFocusReason)
            self._check_interrupted_work()
        self._toasts.reposition()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._apply_sidebar()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._active:
            answer = QMessageBox.question(
                self,
                "Operation in progress",
                "A background operation is still running. Quit anyway?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            # Best effort on the way out: cancel so the runner terminates its
            # child processes instead of leaving them behind the window.
            try:
                self._controller.cancel()
            except Exception:  # noqa: BLE001 - shutdown must not raise
                pass
            # Strictly bounded join on the GUI thread: a cooperative worker
            # finishes and persists its cancelled outcome; a stuck one is
            # abandoned after the bound (never freeze, never terminate the
            # QApplication from here) because process exit closes job
            # handles, whose KILL_ON_JOB_CLOSE cleans descendants, and
            # Phase 3 recovery remains the backstop for persisted rows.
            try:
                join_operation = getattr(self._controller, "join_operation", None)
                if callable(join_operation):
                    join_operation(OPERATION_CLOSE_JOIN_TIMEOUT_SECONDS)
                else:
                    thread = getattr(self._controller, "operation_thread", None)
                    if thread is not None and thread is not threading.current_thread():
                        thread.join(OPERATION_CLOSE_JOIN_TIMEOUT_SECONDS)
            except Exception:  # noqa: BLE001 - shutdown must not raise
                pass
        self._persist_window_state()
        self._save_settings()
        self._bridge.shutdown()
        event.accept()
