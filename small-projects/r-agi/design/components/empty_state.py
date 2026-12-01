"""Empty-state surface used by chat, documents and diagnostics."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from design import icons, tokens
from design.components.buttons import PrimaryButton
from design.theme_manager import get_theme_manager


class EmptyState(QWidget):
    """Centered icon, headline, supporting copy and an optional action."""

    def __init__(
        self,
        icon_name: str,
        title: str,
        body: str = "",
        parent: QWidget | None = None,
        *,
        action_text: str | None = None,
        on_action: Callable[[], None] | None = None,
        compact: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("EmptyState")
        self._icon_name = icon_name
        self._icon_size = tokens.ICON_SIZES["xl"] if not compact else tokens.ICON_SIZES["md"]

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addStretch(1)

        centre = QHBoxLayout()
        centre.addStretch(1)
        centre.addWidget(self._build_content(title, body, action_text, on_action, compact))
        centre.addStretch(1)
        outer.addLayout(centre)
        outer.addStretch(1)

        get_theme_manager().theme_changed.connect(self._apply_theme)
        self._apply_theme()

    def _build_content(
        self,
        title: str,
        body: str,
        action_text: str | None,
        on_action: Callable[[], None] | None,
        compact: bool,
    ) -> QWidget:
        content = QWidget(self)
        content.setMaximumWidth(430 if not compact else 360)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(tokens.SPACING["lg"])

        tile = QFrame(content)
        tile.setObjectName("EmptyStateIcon")
        size = 56 if not compact else 40
        tile.setFixedSize(size, size)
        tile_layout = QVBoxLayout(tile)
        tile_layout.setContentsMargins(0, 0, 0, 0)
        self.icon_label = QLabel(tile)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tile_layout.addWidget(self.icon_label)

        tile_row = QHBoxLayout()
        tile_row.addStretch(1)
        tile_row.addWidget(tile)
        tile_row.addStretch(1)
        layout.addLayout(tile_row)

        if title:
            title_label = QLabel(title, content)
            title_label.setObjectName("EmptyStateTitle")
            title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            title_label.setWordWrap(True)
            layout.addWidget(title_label)

        if body:
            body_label = QLabel(body, content)
            body_label.setObjectName("EmptyStateBody")
            body_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            body_label.setWordWrap(True)
            layout.addWidget(body_label)

        if action_text and on_action is not None:
            action = PrimaryButton(action_text, content)
            action.clicked.connect(on_action)
            row = QHBoxLayout()
            row.addStretch(1)
            row.addWidget(action)
            row.addStretch(1)
            layout.addSpacing(tokens.SPACING["xs"])
            layout.addLayout(row)

        return content

    def _apply_theme(self, *_args: object) -> None:
        color = get_theme_manager().icon_color("secondary")
        self.icon_label.setPixmap(icons.pixmap(self._icon_name, color, self._icon_size))


__all__ = ["EmptyState"]
