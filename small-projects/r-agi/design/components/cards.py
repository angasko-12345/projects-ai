"""Card surfaces used across the R-AGI interface."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from design import icons, tokens
from design.components.base import repolish, set_property
from design.components.layout import Divider
from design.theme_manager import get_theme_manager


class Card(QFrame):
    """Base elevated surface with tokenised padding and spacing."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        padding: str = "xl",
        spacing: str = "lg",
        interactive: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.setProperty("interactive", "true" if interactive else "false")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(
            tokens.SPACING[padding],
            tokens.SPACING[padding],
            tokens.SPACING[padding],
            tokens.SPACING[padding],
        )
        self.body.setSpacing(tokens.SPACING[spacing])

    def add(self, widget: QWidget, stretch: int = 0) -> None:
        self.body.addWidget(widget, stretch)

    def add_layout(self, layout, stretch: int = 0) -> None:  # type: ignore[no-untyped-def]
        self.body.addLayout(layout, stretch)


class SectionCard(Card):
    """Card with a title, description, divider and content area."""

    def __init__(
        self,
        title: str,
        description: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent, padding="xl", spacing="lg")
        header = QVBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(tokens.SPACING["xs"])

        self.title_label = QLabel(title, self)
        self.title_label.setObjectName("CardTitle")
        header.addWidget(self.title_label)

        self.description_label = QLabel(description, self)
        self.description_label.setObjectName("CardDescription")
        self.description_label.setWordWrap(True)
        self.description_label.setVisible(bool(description))
        header.addWidget(self.description_label)

        self.body.addLayout(header)
        self.body.addWidget(Divider(self))

        self.content = QVBoxLayout()
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(tokens.SPACING["lg"])
        self.body.addLayout(self.content)


class IconTile(QFrame):
    """Rounded icon container used in empty states and settings headers."""

    def __init__(
        self,
        icon_name: str,
        parent: QWidget | None = None,
        *,
        size: int = 40,
        icon_size: int = tokens.ICON_SIZES["lg"],
        tone: str = "accent",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("IconTile")
        self.setProperty("tone", tone)
        self.setFixedSize(size, size)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.icon_label = QLabel(self)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.icon_label)
        self._icon_name = icon_name
        self._icon_size = icon_size
        self._icon_role = "accent" if tone == "accent" else tone
        get_theme_manager().theme_changed.connect(self._apply_theme)
        self._apply_theme()

    def set_icon(self, name: str) -> None:
        self._icon_name = name
        self._apply_theme()

    def _apply_theme(self, *_args: object) -> None:
        color = get_theme_manager().icon_color(self._icon_role)
        self.icon_label.setPixmap(icons.pixmap(self._icon_name, color, self._icon_size))


class MetricCard(Card):
    """Live metric card with a value, caption and optional meter."""

    def __init__(
        self,
        label: str,
        value: str = "—",
        footnote: str = "",
        parent: QWidget | None = None,
        *,
        icon_name: str | None = None,
        meter: bool = False,
    ) -> None:
        super().__init__(parent, padding="xl", spacing="md")
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(tokens.SPACING["md"])

        self.label = QLabel(label, self)
        self.label.setObjectName("MetricLabel")
        header.addWidget(self.label, 1)

        self._icon_name = icon_name
        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(tokens.ICON_SIZES["md"], tokens.ICON_SIZES["md"])
        self.icon_label.setVisible(bool(icon_name))
        header.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignTop)
        self.body.addLayout(header)

        self.value_label = QLabel(value, self)
        self.value_label.setObjectName("MetricValue")
        self.body.addWidget(self.value_label)

        self.footnote_label = QLabel(footnote, self)
        self.footnote_label.setObjectName("MetricFootnote")
        self.footnote_label.setWordWrap(True)
        self.footnote_label.setVisible(bool(footnote))
        self.body.addWidget(self.footnote_label)

        self.meter = QProgressBar(self)
        self.meter.setObjectName("Meter")
        self.meter.setRange(0, 100)
        self.meter.setTextVisible(False)
        self.meter.setProperty("level", "accent")
        self.meter.setVisible(meter)
        self.body.addWidget(self.meter)

        get_theme_manager().theme_changed.connect(self._apply_theme)
        self._apply_theme()

    def set_value(self, text: str) -> None:
        self.value_label.setText(text)

    def set_footnote(self, text: str) -> None:
        self.footnote_label.setText(text)
        self.footnote_label.setVisible(bool(text))

    def set_meter(self, percent: float | None, level: str = "accent") -> None:
        if percent is None:
            self.meter.setVisible(False)
            return
        self.meter.setVisible(True)
        self.meter.setValue(int(max(0, min(100, round(percent)))))
        if self.meter.property("level") != level:
            set_property(self.meter, "level", level)
        repolish(self.meter)

    def _apply_theme(self, *_args: object) -> None:
        if not self._icon_name:
            return
        color = get_theme_manager().icon_color("muted")
        self.icon_label.setPixmap(
            icons.pixmap(self._icon_name, color, tokens.ICON_SIZES["md"])
        )


__all__ = ["Card", "SectionCard", "IconTile", "MetricCard"]
