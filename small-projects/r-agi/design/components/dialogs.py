"""Frameless, theme-aware dialogs."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from design import tokens
from design.components.base import apply_shadow
from design.components.buttons import DangerButton, GhostButton, IconButton, PrimaryButton
from design.components.cards import IconTile
from design.components.inputs import TextInput
from design.components.layout import Divider
from design.theme_manager import get_theme_manager


class BaseDialog(QDialog):
    """Rounded, draggable dialog card on a translucent window."""

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        *,
        icon_name: str | None = None,
        width: int = 470,
        tone: str = "accent",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("BaseDialog")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self._drag_offset: QPoint | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(
            tokens.SPACING["3xl"],
            tokens.SPACING["3xl"],
            tokens.SPACING["3xl"],
            tokens.SPACING["3xl"],
        )

        self.card = QFrame(self)
        self.card.setObjectName("DialogCard")
        self.card.setMinimumWidth(width)
        apply_shadow(self.card, "overlay")
        outer.addWidget(self.card)

        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(
            tokens.SPACING["3xl"],
            tokens.SPACING["2xl"],
            tokens.SPACING["3xl"],
            tokens.SPACING["2xl"],
        )
        card_layout.setSpacing(tokens.SPACING["xl"])

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(tokens.SPACING["lg"])

        if icon_name:
            self.icon_tile = IconTile(icon_name, self.card, size=36, tone=tone)
            header.addWidget(self.icon_tile, 0, Qt.AlignmentFlag.AlignVCenter)
            self.icon_tile.hide()

        self.title_label = QLabel(title, self.card)
        self.title_label.setObjectName("DialogTitle")
        header.addWidget(self.title_label, 1, Qt.AlignmentFlag.AlignVCenter)

        self.close_button = IconButton(
            "x", self.card, tooltip="Close", size=tokens.COMPONENT_SIZES["icon_button_sm"]
        )
        self.close_button.clicked.connect(self.reject)
        header.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self._icon_name = icon_name
        self._icon_tone = tone
        self.header_layout = header
        card_layout.addLayout(header)

        self.content = QVBoxLayout()
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(tokens.SPACING["lg"])
        card_layout.addLayout(self.content, 1)

        self.button_row = QHBoxLayout()
        self.button_row.setContentsMargins(0, 0, 0, 0)
        self.button_row.setSpacing(tokens.SPACING["md"])
        self.button_row.addStretch(1)
        card_layout.addLayout(self.button_row)

        QShortcut(QKeySequence("Escape"), self, activated=self.reject)
        get_theme_manager().theme_changed.connect(self._apply_theme)
        self._apply_theme()

    # -- composition ------------------------------------------------------
    def add_widget(self, widget: QWidget) -> None:
        self.content.addWidget(widget)

    def add_body(self, text: str) -> QLabel:
        label = QLabel(text, self.card)
        label.setObjectName("DialogBody")
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.content.addWidget(label)
        return label

    def add_button(
        self,
        text: str,
        *,
        role: str = "secondary",
        on_click: Callable[[], None] | None = None,
        default: bool = False,
    ) -> QWidget:
        classes = {
            "primary": PrimaryButton,
            "danger": DangerButton,
            "ghost": GhostButton,
            "secondary": GhostButton,
        }
        button: QWidget = classes.get(role, GhostButton)(text, self.card)
        if default:
            button.setDefault(True)  # type: ignore[attr-defined]
        if on_click is not None:
            button.clicked.connect(on_click)  # type: ignore[attr-defined]
        self.button_row.addWidget(button)
        return button

    # -- window behaviour -------------------------------------------------
    def _apply_theme(self, *_args: object) -> None:
        apply_shadow(self.card, "overlay")
        if self._icon_name and self.icon_tile.isHidden():
            self.icon_tile.show()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().showEvent(event)
        self.adjustSize()
        self._center_on_parent()

    def _center_on_parent(self) -> None:
        parent = self.parentWidget()
        if parent is not None:
            centre = parent.window().frameGeometry().center()
        else:
            screen = self.screen()
            centre = screen.availableGeometry().center() if screen else self.rect().center()
        frame = self.frameGeometry()
        frame.moveCenter(centre)
        self.move(frame.topLeft())

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt API)
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)


class ConfirmDialog(BaseDialog):
    """Yes/no dialog with a tone-matched confirm action."""

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        message: str,
        *,
        confirm_text: str = "Confirm",
        cancel_text: str = "Cancel",
        tone: str = "danger",
    ) -> None:
        super().__init__(
            parent,
            title,
            icon_name="alert" if tone in {"danger", "warning"} else "info",
            tone=tone,
        )
        self.add_body(message)
        self.add_button(cancel_text, role="ghost", on_click=self.reject)
        self.add_button(
            confirm_text,
            role="danger" if tone == "danger" else "primary",
            on_click=self.accept,
            default=True,
        )

    @classmethod
    def ask(
        cls,
        parent: QWidget | None,
        title: str,
        message: str,
        *,
        confirm_text: str = "Confirm",
        cancel_text: str = "Cancel",
        tone: str = "danger",
    ) -> bool:
        dialog = cls(
            parent,
            title,
            message,
            confirm_text=confirm_text,
            cancel_text=cancel_text,
            tone=tone,
        )
        return dialog.exec() == QDialog.DialogCode.Accepted


class PromptDialog(BaseDialog):
    """Single-line text prompt."""

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        label: str,
        *,
        value: str = "",
        placeholder: str = "",
        confirm_text: str = "Save",
        icon_name: str = "edit",
    ) -> None:
        super().__init__(parent, title, icon_name=icon_name)
        if label:
            self.add_body(label)
        self.input = TextInput(placeholder, self.card, text=value)
        self.add_widget(self.input)
        self.input.returnPressed.connect(self._accept_if_valid)
        self.add_button("Cancel", role="ghost", on_click=self.reject)
        self.add_button(confirm_text, role="primary", on_click=self._accept_if_valid, default=True)
        self.error = QLabel("", self.card)
        self.error.setObjectName("HintLabel")
        self.error.setStyleSheet("")  # colour comes from QSS; text is short
        self.error.hide()
        self.content.addWidget(self.error)

    def _accept_if_valid(self) -> None:
        if self.input.text().strip():
            self.accept()
            return
        self.error.setText("Please enter a value.")
        self.error.show()

    @classmethod
    def get_text(
        cls,
        parent: QWidget | None,
        title: str,
        label: str,
        *,
        value: str = "",
        placeholder: str = "",
        confirm_text: str = "Save",
    ) -> str | None:
        dialog = cls(
            parent,
            title,
            label,
            value=value,
            placeholder=placeholder,
            confirm_text=confirm_text,
        )
        dialog.input.setFocus()
        dialog.input.selectAll()
        if dialog.exec() == QDialog.DialogCode.Accepted:
            text = dialog.input.text().strip()
            return text or None
        return None


class MessageDialog(BaseDialog):
    """Informational dialog with a single dismiss action."""

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        message: str,
        *,
        tone: str = "info",
    ) -> None:
        super().__init__(
            parent,
            title,
            icon_name="info" if tone == "info" else "alert",
            tone=tone,
        )
        self.add_body(message)
        self.add_button("Got it", role="primary", on_click=self.accept, default=True)

    @classmethod
    def show_message(
        cls,
        parent: QWidget | None,
        title: str,
        message: str,
        *,
        tone: str = "info",
    ) -> None:
        cls(parent, title, message, tone=tone).exec()


__all__ = ["BaseDialog", "ConfirmDialog", "PromptDialog", "MessageDialog"]
