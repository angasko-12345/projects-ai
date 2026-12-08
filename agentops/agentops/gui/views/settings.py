"""Settings surface: repository selection, desktop behavior, shortcuts, about."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..settings import AppSettings
from ..tokens import DARK
from ..widgets import Card, KeyValueGrid, PageHeader, ghost_button
from .base import BaseView

_SHORTCUTS = (
    ("Ctrl+K", "Open the command palette"),
    ("Ctrl+N", "Start a new task"),
    ("Ctrl+R", "Refresh the current view"),
    ("Ctrl+B", "Collapse or expand the sidebar"),
    ("Ctrl+1 … Ctrl+0", "Jump between sidebar views"),
)


class SettingsView(BaseView):
    """Client-side preferences; no controller state is modified here."""

    view_id = "settings"
    title = "Settings"

    # ------------------------------------------------------------------
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        page = DARK.space_page
        outer.setContentsMargins(page, page, page, page)
        outer.setSpacing(DARK.space_md)
        self._page_header = PageHeader(self.title, "Client-side preferences for this desktop app")
        outer.addWidget(self._page_header)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        host = QWidget()
        root = QVBoxLayout(host)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(DARK.space_md)

        # Repository -----------------------------------------------------
        repo_card = Card("Repository")
        body = repo_card.body()
        row = QHBoxLayout()
        row.setSpacing(DARK.space_sm)
        self._repo_edit = QLineEdit()
        self._repo_edit.setPlaceholderText("Path to the repository AgentOps drives")
        self._repo_edit.returnPressed.connect(self._apply_repository)
        row.addWidget(self._repo_edit, stretch=1)
        browse = ghost_button("Browse…")
        browse.clicked.connect(self._browse)
        row.addWidget(browse)
        apply_button = ghost_button("Apply")
        apply_button.clicked.connect(self._apply_repository)
        row.addWidget(apply_button)
        body.addLayout(row)
        self._recent = QListWidget()
        self._recent.setMaximumHeight(150)
        self._recent.itemActivated.connect(self._pick_recent)
        body.addWidget(self._recent)
        clear = ghost_button("Clear recent repositories")
        clear.clicked.connect(self._clear_recent)
        row2 = QHBoxLayout()
        row2.addStretch(1)
        row2.addWidget(clear)
        body.addLayout(row2)
        root.addWidget(repo_card)

        # Configuration --------------------------------------------------
        # Which config file is active for the selected repository, using
        # the same precedence as the CLI. Read through the bridge like
        # every other controller read; values arrive in _on_config_info.
        config_card = Card("Configuration")
        self._config_grid = KeyValueGrid(columns=2)
        config_card.add(self._config_grid)
        self._config_error = QLabel("")
        self._config_error.setWordWrap(True)
        self._config_error.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._config_error.setStyleSheet(f"color: {DARK.danger};")
        self._config_error.hide()
        config_card.add(self._config_error)
        root.addWidget(config_card)

        # Desktop --------------------------------------------------------
        desktop_card = Card("Desktop")
        self._sidebar = QCheckBox("Collapse sidebar on startup")
        self._sidebar.toggled.connect(
            lambda checked: self.ctx.update_settings({"sidebar_collapsed": checked})
        )
        desktop_card.add(self._sidebar)
        desktop_note = QLabel(
            "Window geometry, sidebar state, and the active view are remembered automatically."
        )
        desktop_note.setProperty("role", "muted")
        desktop_note.setWordWrap(True)
        desktop_card.add(desktop_note)
        root.addWidget(desktop_card)

        # Shortcuts ------------------------------------------------------
        keys_card = Card("Keyboard shortcuts")
        keys_grid = KeyValueGrid(columns=2)
        for shortcut, description in _SHORTCUTS:
            keys_grid.add_row(description, shortcut, mono_value=True)
        keys_card.add(keys_grid)
        root.addWidget(keys_card)

        # About ----------------------------------------------------------
        about_card = Card("About")
        about_grid = KeyValueGrid(columns=2)
        about_grid.add_row("Product", "AgentOps")
        about_grid.add_row("Version", _version())
        about_grid.add_row(
            "Scope",
            "Local-first orchestrator for installed coding-agent CLIs.",
        )
        about_grid.add_row(
            "Theme",
            "Dark developer theme; tokens live in gui/tokens.py.",
        )
        about_card.add(about_grid)
        root.addWidget(about_card)

        root.addStretch(1)
        area.setWidget(host)
        outer.addWidget(area, stretch=1)
        self._sync()

    # ------------------------------------------------------------------
    def refresh(self) -> None:
        self._sync()

    def _sync(self) -> None:
        settings: AppSettings = self.ctx.settings()
        if not self._repo_edit.text():
            self._repo_edit.setPlaceholderText(
                settings.repository or "Path to the repository AgentOps drives"
            )
        self._recent.clear()
        for path in settings.recent_repositories:
            self._recent.addItem(QListWidgetItem(path))
        was_blocked = self._sidebar.blockSignals(True)
        self._sidebar.setChecked(bool(settings.sidebar_collapsed))
        self._sidebar.blockSignals(was_blocked)
        if hasattr(self, "_config_grid"):
            self._load_config_info()

    # ------------------------------------------------------------------
    # configuration source display
    # ------------------------------------------------------------------
    def _load_config_info(self) -> None:
        method = getattr(self.ctx.controller, "config_info", None)
        if not callable(method):
            return
        repository = self.repository() or None
        self.submit(
            "config-info",
            lambda: method(repository),
            self._on_config_info,
            self._on_config_error,
        )

    def _on_config_info(self, info: object) -> None:
        if not isinstance(info, dict):
            return
        self._config_grid.clear()
        self._config_grid.add_row("Source", info.get("kind") or info.get("source"))
        self._config_grid.add_row("Path", info.get("path") or "Bundled defaults", mono_value=True)
        error = str(info.get("error") or "")
        self._config_error.setText(f"Configuration error: {error}" if error else "")
        self._config_error.setVisible(bool(error))

    def _on_config_error(self, message: str) -> None:
        self._config_error.setText(f"Configuration error: {message}")
        self._config_error.setVisible(True)

    # ------------------------------------------------------------------
    def _browse(self) -> None:
        start = self._repo_edit.text() or self.ctx.settings().repository or ""
        chosen = QFileDialog.getExistingDirectory(self, "Choose repository", start)
        if chosen:
            self._repo_edit.setText(chosen)
            self._apply_repository()

    def _apply_repository(self) -> None:
        text = self._repo_edit.text().strip()
        if not text:
            return
        self.ctx.update_settings({"repository": text})
        self.ctx.toast("Repository updated", text, "success")
        self._repo_edit.clear()
        self._sync()

    def _pick_recent(self, item: QListWidgetItem) -> None:
        path = item.text().strip()
        if not path:
            return
        self.ctx.update_settings({"repository": path})
        self.ctx.toast("Repository updated", path, "success")
        self._sync()

    def _clear_recent(self) -> None:
        self.ctx.update_settings({"recent_repositories": []})
        self._sync()


def _version() -> str:
    try:
        from importlib.metadata import version

        return version("agentops")
    except Exception:
        return "development build"
