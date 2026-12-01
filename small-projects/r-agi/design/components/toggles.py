"""Animated on/off switch painted from design tokens."""

from __future__ import annotations

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
)
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QWidget

from design import tokens
from design.theme_manager import get_theme_manager
from design.tokens import Palette


class ToggleSwitch(QAbstractButton):
    """A 40x22 switch with an eased knob animation and keyboard support."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        checked: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(
            tokens.COMPONENT_SIZES["toggle_width"],
            tokens.COMPONENT_SIZES["toggle_height"],
        )
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Toggle")

        self._palette: Palette = get_theme_manager().palette
        self._offset = 1.0 if checked else 0.0
        self._pressed = False

        self._animation = QPropertyAnimation(self, b"offset", self)
        self._animation.setDuration(tokens.MOTION_MS["fast"])
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)

        self.toggled.connect(self._animate_to_state)
        get_theme_manager().theme_changed.connect(self._apply_theme)

    # -- animated property ------------------------------------------------
    def _get_offset(self) -> float:
        return self._offset

    def _set_offset(self, value: float) -> None:
        self._offset = max(0.0, min(1.0, float(value)))
        self.update()

    offset = Property(float, _get_offset, _set_offset)

    def _animate_to_state(self, checked: bool) -> None:
        self._animation.stop()
        self._animation.setStartValue(self._offset)
        self._animation.setEndValue(1.0 if checked else 0.0)
        self._animation.start()

    def _apply_theme(self, palette: Palette) -> None:
        self._palette = palette
        self.update()

    # -- painting ---------------------------------------------------------
    def sizeHint(self) -> QSize:  # noqa: N802 (Qt API)
        return QSize(
            tokens.COMPONENT_SIZES["toggle_width"],
            tokens.COMPONENT_SIZES["toggle_height"],
        )

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt API)
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        p = self._palette
        height = float(self.height())
        track = QRectF(0.5, 0.5, float(self.width()) - 1.0, height - 1.0)
        radius = track.height() / 2.0

        if self.isChecked():
            track_color = QColor(p.accent)
        elif self._pressed:
            track_color = QColor(p.surface_active)
        else:
            track_color = QColor(p.surface_active)

        border_color = QColor(p.accent if self.isChecked() else p.border_strong)
        painter.setPen(QPen(border_color, 1.0))
        painter.setBrush(track_color)
        painter.drawRoundedRect(track, radius, radius)

        knob_size = float(tokens.COMPONENT_SIZES["toggle_knob"])
        travel = track.width() - knob_size - 4.0
        x = 2.0 + self._offset * travel
        y = (track.height() - knob_size) / 2.0 + 0.5
        knob = QRectF(x, y, knob_size, knob_size)

        painter.setPen(QPen(QColor(0, 0, 0, 28), 1.0))
        painter.setBrush(QColor(p.text_primary if self.isChecked() else p.text_secondary))
        painter.drawEllipse(knob)

        if self.hasFocus() or self.underMouse():
            focus_pen = QPen(QColor(p.accent if self.isChecked() else p.text_muted), 1.0)
            focus_pen.setStyle(Qt.PenStyle.DotLine)
            painter.setPen(focus_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(
                QRectF(1.5, 1.5, track.width() - 2.0, track.height() - 2.0),
                radius - 1.0,
                radius - 1.0,
            )
        painter.end()

    # -- interaction feedback --------------------------------------------
    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt API)
        self._pressed = True
        self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt API)
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)


__all__ = ["ToggleSwitch"]
