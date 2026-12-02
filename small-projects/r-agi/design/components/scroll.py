"""Scroll containers with smooth wheel scrolling."""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QFrame, QScrollArea, QVBoxLayout, QWidget

from design import tokens
from design.components.base import clear_layout


class ScrollArea(QScrollArea):
    """Frameless, transparent scroll area with animated wheel scrolling."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        object_name: str = "ScrollArea",
        horizontal: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
            if horizontal
            else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.viewport().setAutoFillBackground(False)

        self._animation = QPropertyAnimation(self.verticalScrollBar(), b"value", self)
        self._animation.setDuration(tokens.MOTION_MS["fast"])
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802 (Qt API)
        bar = self.verticalScrollBar()
        if bar.maximum() == bar.minimum():
            super().wheelEvent(event)
            return
        delta = event.angleDelta().y()
        if delta == 0:
            super().wheelEvent(event)
            return
        step = int(delta / 120 * 96)
        target = max(bar.minimum(), min(bar.maximum(), bar.value() - step))
        self._animation.stop()
        self._animation.setStartValue(bar.value())
        self._animation.setEndValue(target)
        self._animation.start()
        event.accept()

    def scroll_to_bottom(self, *, animated: bool = False) -> None:
        bar = self.verticalScrollBar()
        if animated:
            self._animation.stop()
            self._animation.setStartValue(bar.value())
            self._animation.setEndValue(bar.maximum())
            self._animation.start()
        else:
            bar.setValue(bar.maximum())


class ScrollColumn(QWidget):
    """Vertical content column intended for a :class:`ScrollArea`."""

    def __init__(self, parent: QWidget | None = None, *, spacing: str = "md") -> None:
        super().__init__(parent)
        self.setObjectName("ScrollContent")
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(tokens.SPACING[spacing])

    @property
    def layout_(self) -> QVBoxLayout:
        return self._layout

    def add(self, widget: QWidget, stretch: int = 0) -> None:
        self._layout.addWidget(widget, stretch)

    def add_layout(self, layout, stretch: int = 0) -> None:  # type: ignore[no-untyped-def]
        self._layout.addLayout(layout, stretch)

    def add_stretch(self) -> None:
        self._layout.addStretch(1)

    def clear(self) -> None:
        clear_layout(self._layout)


__all__ = ["ScrollArea", "ScrollColumn"]
