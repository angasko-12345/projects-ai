"""Loading indicators and busy affordances."""

from __future__ import annotations

from PySide6.QtCore import QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from design import tokens
from design.theme_manager import get_theme_manager
from design.tokens import Palette


class Spinner(QWidget):
    """Indeterminate arc spinner driven by a QTimer."""

    def __init__(self, parent: QWidget | None = None, *, size: int = 18) -> None:
        super().__init__(parent)
        self._size = size
        self._angle = 0
        self._palette: Palette = get_theme_manager().palette
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._advance)
        get_theme_manager().theme_changed.connect(self._apply_theme)

    def start(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def is_running(self) -> bool:
        return self._timer.isActive()

    def _advance(self) -> None:
        self._angle = (self._angle + 9) % 360
        self.update()

    def _apply_theme(self, palette: Palette) -> None:
        self._palette = palette
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt API)
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p = self._palette
        thickness = max(2.0, self._size / 10.0)
        inset = thickness / 2.0 + 0.5
        rect = QRectF(inset, inset, self._size - 2 * inset, self._size - 2 * inset)

        painter.setPen(QPen(QColor(p.surface_active), thickness))
        painter.drawArc(rect, 0, 360 * 16)

        pen = QPen(QColor(p.accent), thickness)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawArc(rect, int(-self._angle * 16), int(100 * 16))
        painter.end()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().showEvent(event)
        self.start()

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().hideEvent(event)
        self.stop()


class LoadingLabel(QWidget):
    """Spinner plus caption for inline busy states."""

    def __init__(self, text: str = "Loading…", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        from PySide6.QtWidgets import QHBoxLayout, QLabel

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(tokens.SPACING["md"])
        self.spinner = Spinner(self, size=tokens.ICON_SIZES["md"])
        layout.addWidget(self.spinner)
        self.label = QLabel(text, self)
        self.label.setObjectName("MutedLabel")
        layout.addWidget(self.label)
        layout.addStretch(1)


__all__ = ["Spinner", "LoadingLabel"]
