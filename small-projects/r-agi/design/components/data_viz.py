"""Small painted data visualisations that follow the design tokens."""

from __future__ import annotations

from collections import deque

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from design import tokens
from design.theme_manager import get_theme_manager
from design.tokens import Palette


class Sparkline(QWidget):
    """A compact history chart for percentages (0-100)."""

    def __init__(self, parent: QWidget | None = None, *, capacity: int = 60) -> None:
        super().__init__(parent)
        self._values: deque[float] = deque(maxlen=capacity)
        self._palette: Palette = get_theme_manager().palette
        self.setMinimumHeight(46)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        get_theme_manager().theme_changed.connect(self._apply_theme)

    def push(self, value: float) -> None:
        self._values.append(max(0.0, min(100.0, float(value))))
        self.update()

    def clear(self) -> None:
        self._values.clear()
        self.update()

    def _apply_theme(self, palette: Palette) -> None:
        self._palette = palette
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt API)
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        palette = self._palette
        width = float(self.width())
        height = float(self.height())

        painter.setPen(QPen(QColor(palette.divider), 1.0))
        for fraction in (0.25, 0.5, 0.75):
            y = height * fraction
            painter.drawLine(QPointF(0, y), QPointF(width, y))

        if len(self._values) < 2:
            painter.end()
            return

        points: list[QPointF] = []
        step = width / max(1, len(self._values) - 1)
        for index, value in enumerate(self._values):
            x = index * step
            y = height - (value / 100.0) * (height - 4) - 2
            points.append(QPointF(x, y))

        line = QPainterPath(points[0])
        for point in points[1:]:
            line.lineTo(point)

        fill = QPainterPath(line)
        fill.lineTo(QPointF(width, height))
        fill.lineTo(QPointF(0, height))
        fill.closeSubpath()

        gradient = QLinearGradient(0, 0, 0, height)
        accent = QColor(palette.accent)
        accent.setAlpha(70)
        transparent = QColor(palette.accent)
        transparent.setAlpha(4)
        gradient.setColorAt(0.0, accent)
        gradient.setColorAt(1.0, transparent)
        painter.fillPath(fill, gradient)

        pen = QPen(QColor(palette.accent), 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPath(line)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(palette.accent))
        painter.drawEllipse(points[-1], 2.4, 2.4)
        painter.end()


__all__ = ["Sparkline"]
