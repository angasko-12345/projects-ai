"""Layout primitives shared by every page."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from design import tokens


class PageHeader(QWidget):
    """Page title, supporting text and a right-aligned action cluster."""

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(tokens.SPACING["xl"])

        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(tokens.SPACING["xs"])

        self.title_label = QLabel(title, self)
        self.title_label.setObjectName("PageTitle")
        text_column.addWidget(self.title_label)

        self.subtitle_label = QLabel(subtitle, self)
        self.subtitle_label.setObjectName("PageSubtitle")
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setVisible(bool(subtitle))
        text_column.addWidget(self.subtitle_label)

        root.addLayout(text_column, 1)

        self.actions = QHBoxLayout()
        self.actions.setContentsMargins(0, 0, 0, 0)
        self.actions.setSpacing(tokens.SPACING["md"])
        root.addLayout(self.actions)

    def add_action(self, widget: QWidget) -> None:
        self.actions.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)

    def set_subtitle(self, text: str) -> None:
        self.subtitle_label.setText(text)
        self.subtitle_label.setVisible(bool(text))


class Divider(QFrame):
    """One-pixel horizontal rule."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Divider")
        self.setFixedHeight(tokens.BORDER_WIDTH["hairline"])
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)


class VerticalDivider(QFrame):
    """One-pixel vertical rule."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("VerticalDivider")
        self.setFixedWidth(tokens.BORDER_WIDTH["hairline"])
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)


class Field(QWidget):
    """Label + control + optional hint, stacked consistently."""

    def __init__(
        self,
        label: str,
        control: QWidget,
        hint: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(tokens.SPACING["sm"])

        if label:
            label_widget = QLabel(label, self)
            label_widget.setObjectName("FieldLabel")
            root.addWidget(label_widget)

        root.addWidget(control)

        if hint:
            hint_widget = QLabel(hint, self)
            hint_widget.setObjectName("HintLabel")
            hint_widget.setWordWrap(True)
            root.addWidget(hint_widget)


class InfoRow(QWidget):
    """Read-only label/value row used by diagnostics and about pages."""

    def __init__(
        self,
        label: str,
        value: str = "",
        parent: QWidget | None = None,
        *,
        mono: bool = False,
        selectable: bool = True,
    ) -> None:
        super().__init__(parent)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(tokens.SPACING["lg"])

        self.label = QLabel(label, self)
        self.label.setObjectName("FieldLabel")
        self.label.setMinimumWidth(150)
        root.addWidget(self.label, 0, Qt.AlignmentFlag.AlignTop)

        self.value = QLabel(value, self)
        self.value.setObjectName("MonoLabel" if mono else "FieldValue")
        self.value.setWordWrap(True)
        self.value.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        if selectable:
            self.value.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
        root.addWidget(self.value, 1)

    def set_value(self, text: str) -> None:
        self.value.setText(text)


__all__ = ["PageHeader", "Divider", "VerticalDivider", "Field", "InfoRow"]
