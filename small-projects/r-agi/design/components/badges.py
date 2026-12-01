"""Status badges."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QWidget

from design import tokens
from design.components.base import set_property

_VALID_TONES = {"neutral", "accent", "success", "warning", "error", "info"}


class Badge(QLabel):
    """Compact pill label with a semantic tone."""

    def __init__(
        self,
        text: str = "",
        parent: QWidget | None = None,
        *,
        tone: str = "neutral",
    ) -> None:
        super().__init__(text, parent)
        self.setObjectName("Badge")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFixedHeight(tokens.COMPONENT_SIZES["badge"])
        self.set_tone(tone)

    def set_tone(self, tone: str) -> None:
        normalised = tone if tone in _VALID_TONES else "neutral"
        if normalised == "neutral":
            self.setProperty("tone", "")
        else:
            set_property(self, "tone", normalised)

    def set_text(self, text: str) -> None:
        self.setText(text)


__all__ = ["Badge"]
