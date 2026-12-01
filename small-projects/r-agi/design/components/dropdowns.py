"""Dropdowns for R-AGI."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QWidget

from design import tokens


class Select(QComboBox):
    """Themed combo box with convenient data-based selection."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        options: list[tuple[str, Any]] | None = None,
        width: int | None = None,
    ) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(tokens.COMPONENT_SIZES["input"])
        self.setMaximumHeight(tokens.COMPONENT_SIZES["input"])
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        if width:
            self.setFixedWidth(width)
        if options:
            self.set_options(options)

    def set_options(self, options: list[tuple[str, Any]], *, current: Any = None) -> None:
        """Replace all entries. ``options`` is a list of (label, value)."""

        self.blockSignals(True)
        self.clear()
        for label, value in options:
            self.addItem(label, value)
        self.blockSignals(False)
        if current is not None:
            self.set_value(current)

    def value(self) -> Any:
        return self.currentData()

    def set_value(self, value: Any) -> bool:
        index = self.findData(value)
        if index < 0:
            return False
        self.setCurrentIndex(index)
        return True

    def text(self) -> str:
        return self.currentText()


__all__ = ["Select"]
