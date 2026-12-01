"""Chat message surfaces: bubbles, avatars, metadata and typing state."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from design import icons, tokens
from design.richtext import render_markdown_lite
from design.theme_manager import get_theme_manager
from design.tokens import Palette

logger = logging.getLogger(__name__)

_ROLE_OBJECT_NAMES = {
    "user": "UserBubble",
    "assistant": "AssistantBubble",
    "system": "SystemBubble",
    "error": "ErrorBubble",
}


def format_timestamp(value: str | datetime | None) -> str:
    """Render an ISO timestamp in the local timezone as HH:MM."""

    if value is None:
        return ""
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return value
    else:
        parsed = value
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone()
    return parsed.strftime("%H:%M")


class Avatar(QLabel):
    """Round monogram avatar for the assistant and the user."""

    def __init__(self, role: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._role = role
        size = tokens.COMPONENT_SIZES["avatar"]
        self.setFixedSize(size, size)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if role == "assistant":
            self.setObjectName("AssistantAvatar")
            self.setText("R")
            font = QFont(self.font())
            font.setWeight(QFont.Weight.Bold)
            font.setPixelSize(tokens.FONT_SIZES["sm"])
            self.setFont(font)
        else:
            self.setObjectName("UserAvatar")
        get_theme_manager().theme_changed.connect(self._apply_theme)
        self._apply_theme()

    def _apply_theme(self, *_args: object) -> None:
        if self._role == "assistant":
            return
        palette = get_theme_manager().palette
        self.setPixmap(
            icons.pixmap(
                "user",
                palette.text_secondary,
                tokens.ICON_SIZES["sm"],
            )
        )


class ChatMessage(QWidget):
    """One chat message: avatar, bubble, timestamp and message actions."""

    copy_requested = Signal(str)
    speak_requested = Signal(str)
    image_clicked = Signal(str)

    def __init__(
        self,
        role: str,
        text: str,
        parent: QWidget | None = None,
        *,
        timestamp: str | datetime | None = None,
        image_path: str | None = None,
        message_id: int | None = None,
        tone: str | None = None,
        show_actions: bool = True,
    ) -> None:
        super().__init__(parent)
        self.role = role if role in _ROLE_OBJECT_NAMES else "system"
        self.text = text or ""
        self.message_id = message_id
        self.image_path = image_path
        self._palette: Palette = get_theme_manager().palette

        root = QHBoxLayout(self)
        root.setContentsMargins(0, tokens.SPACING["sm"], 0, tokens.SPACING["sm"])
        root.setSpacing(tokens.SPACING["lg"])

        is_user = self.role == "user"
        avatar = Avatar("user" if is_user else "assistant", self)
        if is_user:
            root.addStretch(1)
        else:
            root.addWidget(avatar, 0, Qt.AlignmentFlag.AlignTop)

        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(tokens.SPACING["xs"])

        self.bubble = QFrame(self)
        self.bubble.setObjectName(_ROLE_OBJECT_NAMES[self.role])
        self.bubble.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        bubble_layout = QVBoxLayout(self.bubble)
        bubble_layout.setContentsMargins(
            tokens.SPACING["lg"] + 2,
            tokens.SPACING["md"] + 1,
            tokens.SPACING["lg"] + 2,
            tokens.SPACING["md"] + 1,
        )
        bubble_layout.setSpacing(tokens.SPACING["md"])

        self.text_label = QLabel(self.bubble)
        self.text_label.setObjectName("BubbleText")
        self.text_label.setTextFormat(Qt.TextFormat.RichText)
        self.text_label.setWordWrap(True)
        self.text_label.setProperty("role", "user" if self.role == "user" else "assistant")
        self.text_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByMouse
        )
        self.text_label.setMaximumWidth(
            tokens.LAYOUT["bubble_max_width"] - 2 * (tokens.SPACING["lg"] + 2)
        )
        self.text_label.setOpenExternalLinks(False)
        bubble_layout.addWidget(self.text_label)

        self.image_label: QLabel | None = None
        if image_path:
            self._attach_image(image_path, bubble_layout)

        column.addWidget(
            self.bubble,
            0,
            Qt.AlignmentFlag.AlignRight if is_user else Qt.AlignmentFlag.AlignLeft,
        )

        self.meta = QWidget(self)
        meta_layout = QHBoxLayout(self.meta)
        meta_layout.setContentsMargins(tokens.SPACING["xs"], 0, tokens.SPACING["xs"], 0)
        meta_layout.setSpacing(tokens.SPACING["sm"])

        self.time_label = QLabel(format_timestamp(timestamp), self.meta)
        self.time_label.setObjectName("BubbleMeta")
        meta_layout.addWidget(self.time_label)

        self.actions: list[QPushButton] = []
        if show_actions and self.text.strip():
            copy_button = QPushButton("Copy", self.meta)
            copy_button.setObjectName("MessageAction")
            copy_button.setCursor(Qt.CursorShape.PointingHandCursor)
            copy_button.setFixedHeight(20)
            copy_button.setToolTip("Copy this message")
            copy_button.clicked.connect(lambda: self.copy_requested.emit(self.text))
            meta_layout.addWidget(copy_button)
            self.actions.append(copy_button)

            if self.role == "assistant":
                speak_button = QPushButton("Speak", self.meta)
                speak_button.setObjectName("MessageAction")
                speak_button.setCursor(Qt.CursorShape.PointingHandCursor)
                speak_button.setFixedHeight(20)
                speak_button.setToolTip("Read this message aloud")
                speak_button.clicked.connect(lambda: self.speak_requested.emit(self.text))
                meta_layout.addWidget(speak_button)
                self.actions.append(speak_button)

        meta_layout.addStretch(1)
        column.addWidget(
            self.meta,
            0,
            Qt.AlignmentFlag.AlignRight if is_user else Qt.AlignmentFlag.AlignLeft,
        )

        root.addLayout(column, 0)
        if is_user:
            root.addWidget(avatar, 0, Qt.AlignmentFlag.AlignTop)
        else:
            root.addStretch(1)

        self.set_context(tone)
        get_theme_manager().theme_changed.connect(self._apply_theme)
        self._apply_theme()

    # -- content ----------------------------------------------------------
    def set_context(self, tone: str | None) -> None:
        """Attach the source of the message (e.g. ``math``) as metadata."""

        if tone:
            self.bubble.setProperty("source", tone)

    def set_text(self, text: str) -> None:
        self.text = text
        self._render()

    def _attach_image(self, path: str, layout: QVBoxLayout) -> None:
        pixmap = QPixmap(path)
        if pixmap.isNull():
            logger.warning("Could not load plot image %s", path)
            return
        maximum = tokens.LAYOUT["bubble_max_width"] - 2 * (tokens.SPACING["lg"] + 2)
        if pixmap.width() > maximum:
            pixmap = pixmap.scaledToWidth(maximum, Qt.TransformationMode.SmoothTransformation)
        self.image_label = QLabel(self.bubble)
        self.image_label.setPixmap(pixmap)
        self.image_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.image_label.setToolTip("Click to open the full-size graph")
        self.image_label.mousePressEvent = self._image_pressed  # type: ignore[method-assign]
        layout.addWidget(self.image_label)

    def _image_pressed(self, event) -> None:  # type: ignore[no-untyped-def]
        if self.image_path and event.button() == Qt.MouseButton.LeftButton:
            self.image_clicked.emit(self.image_path)

    def _render(self) -> None:
        self.text_label.setText(render_markdown_lite(self.text, self._palette))

    def _apply_theme(self, palette: Palette | None = None) -> None:
        self._palette = palette or get_theme_manager().palette
        self._render()


class _TypingDots(QWidget):
    """Three pulsing dots, painted rather than animated with emoji."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(34, tokens.ICON_SIZES["sm"])
        self._phase = 0
        self._palette = get_theme_manager().palette
        self._timer = QTimer(self)
        self._timer.setInterval(180)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        get_theme_manager().theme_changed.connect(self._apply_theme)

    def _tick(self) -> None:
        self._phase = (self._phase + 1) % 6
        self.update()

    def _apply_theme(self, palette: Palette) -> None:
        self._palette = palette
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        radius = 2.4
        spacing = 9.0
        base = QColor(self._palette.text_muted)
        for index in range(3):
            distance = abs(((self._phase // 2) - index) % 3)
            alpha = 255 if distance == 0 else (150 if distance == 1 else 80)
            color = QColor(base)
            color.setAlpha(alpha)
            painter.setBrush(color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(
                QRectF(3 + index * spacing, 7 - radius, radius * 2, radius * 2)
            )
        painter.end()

    def stop(self) -> None:
        self._timer.stop()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(34, tokens.ICON_SIZES["sm"])


class TypingIndicator(QWidget):
    """Transient assistant row shown while a background task runs."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, tokens.SPACING["sm"], 0, tokens.SPACING["sm"])
        root.setSpacing(tokens.SPACING["lg"])

        self.avatar = Avatar("assistant", self)
        root.addWidget(self.avatar, 0, Qt.AlignmentFlag.AlignTop)

        bubble = QFrame(self)
        bubble.setObjectName("AssistantBubble")
        bubble_layout = QHBoxLayout(bubble)
        bubble_layout.setContentsMargins(
            tokens.SPACING["lg"], tokens.SPACING["md"], tokens.SPACING["lg"], tokens.SPACING["md"]
        )
        bubble_layout.setSpacing(tokens.SPACING["md"])

        self.dots = _TypingDots(bubble)
        bubble_layout.addWidget(self.dots)

        label = QLabel("R-AGI is thinking", bubble)
        label.setObjectName("TypingText")
        bubble_layout.addWidget(label)

        root.addWidget(bubble, 0, Qt.AlignmentFlag.AlignLeft)
        root.addStretch(1)

    def stop(self) -> None:
        self.dots.stop()


__all__ = ["ChatMessage", "TypingIndicator", "Avatar", "format_timestamp"]
