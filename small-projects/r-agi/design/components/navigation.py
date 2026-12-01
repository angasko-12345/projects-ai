"""Sidebar navigation components and the R-AGI brand mark."""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from design import icons, tokens
from design.components.base import repolish
from design.theme_manager import get_theme_manager


class BrandMark(QWidget):
    """Painted gradient monogram; the app avatar."""

    def __init__(self, parent: QWidget | None = None, *, size: int = 34) -> None:
        super().__init__(parent)
        self._size = size
        self.setFixedSize(size, size)
        get_theme_manager().theme_changed.connect(lambda *_: self.update())

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._size, self._size)

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        palette = get_theme_manager().palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(0.5, 0.5, self._size - 1.0, self._size - 1.0)
        gradient = QLinearGradient(0, 0, self._size, self._size)
        gradient.setColorAt(0.0, QColor(palette.accent))
        gradient.setColorAt(1.0, QColor(palette.secondary_accent))
        path = QPainterPath()
        path.addRoundedRect(rect, self._size * 0.28, self._size * 0.28)
        painter.fillPath(path, gradient)

        font = QFont()
        font.setFamilies(["Segoe UI Variable Display", "Segoe UI", "Arial"])
        font.setWeight(QFont.Weight.Bold)
        font.setPixelSize(max(10, int(self._size * 0.52)))
        painter.setFont(font)
        painter.setPen(QColor(palette.accent_text))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "R")
        painter.end()


class BrandHeader(QWidget):
    """Logo plus product name and tagline."""

    def __init__(self, parent: QWidget | None = None, *, compact: bool = False) -> None:
        super().__init__(parent)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(tokens.SPACING["lg"])

        self.mark = BrandMark(self)
        root.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignVCenter)

        self._text_column = QWidget(self)
        text = QVBoxLayout(self._text_column)
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(0)

        self.name_label = QLabel("R-AGI", self._text_column)
        self.name_label.setObjectName("BrandName")
        text.addWidget(self.name_label)

        self.tagline_label = QLabel("Real AGI · rule-based", self._text_column)
        self.tagline_label.setObjectName("BrandTagline")
        text.addWidget(self.tagline_label)

        root.addWidget(self._text_column, 1)
        self.set_compact(compact)

    def set_compact(self, compact: bool) -> None:
        self._text_column.setVisible(not compact)
        if compact:
            self.mark.setToolTip("R-AGI · Real AGI")


class SectionLabel(QLabel):
    """Uppercase sidebar section heading."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text.upper(), parent)
        self.setObjectName("SidebarSectionLabel")
        font = self.font()
        font.setWeight(QFont.Weight.DemiBold)
        font.setPixelSize(tokens.FONT_SIZES["xs"])
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, tokens.TRACKING["wider"])
        self.setFont(font)


class NavItem(QPushButton):
    """Checkable sidebar destination with a themed icon."""

    def __init__(
        self,
        text: str,
        icon_name: str,
        parent: QWidget | None = None,
        *,
        compact: bool = False,
    ) -> None:
        super().__init__(text, parent)
        self._label = text
        self._icon_name = icon_name
        self._compact = compact
        self.setObjectName("NavItem")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(tokens.COMPONENT_SIZES["button_md"] + 2)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setIconSize(QSize(tokens.ICON_SIZES["md"], tokens.ICON_SIZES["md"]))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        get_theme_manager().theme_changed.connect(self._apply_theme)
        self.toggled.connect(lambda _checked: self._apply_theme())
        self.set_compact(compact)

    def set_compact(self, compact: bool) -> None:
        self._compact = compact
        self.setText("" if compact else f"  {self._label}")
        self.setToolTip(self._label if compact else "")
        self.setProperty("compact", "true" if compact else "false")
        repolish(self)
        self._apply_theme()

    def _apply_theme(self, *_args: object) -> None:
        palette = get_theme_manager().palette
        if self.isChecked():
            color = palette.accent
        else:
            color = palette.text_secondary
        self.setIcon(icons.icon(self._icon_name, color, tokens.ICON_SIZES["md"]))


__all__ = ["BrandMark", "BrandHeader", "SectionLabel", "NavItem"]
