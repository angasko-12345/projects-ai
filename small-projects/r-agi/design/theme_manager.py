"""Centralised theme management for R-AGI.

The manager owns the active palette, generates the application stylesheet from
the design tokens, and notifies every component when the theme or font scale
changes. Switching themes never requires a restart.

Components connect like this::

    get_theme_manager().theme_changed.connect(self._apply_theme)

Qt disconnects the slot automatically when the widget is destroyed, so there is
no manual listener bookkeeping.
"""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QIcon, QPalette
from PySide6.QtWidgets import QApplication

from design import icons, tokens
from design.stylesheet import build_stylesheet
from design.tokens import Palette

logger = logging.getLogger(__name__)

_THEME: ThemeManager | None = None


class ThemeManager(QObject):
    """Application-wide theme state and stylesheet owner."""

    theme_changed = Signal(object)  # Palette
    mode_changed = Signal(str)

    def __init__(self, mode: str = tokens.DEFAULT_THEME, scale: float = 1.0) -> None:
        super().__init__()
        self._mode = self._normalise(mode)
        self._scale = self._normalise_scale(scale)
        self._app: QApplication | None = None

    # -- state ------------------------------------------------------------
    @staticmethod
    def _normalise(mode: str) -> str:
        value = str(mode or "").strip().lower()
        return value if value in tokens.PALETTES else tokens.DEFAULT_THEME

    @staticmethod
    def _normalise_scale(scale: Any) -> float:
        try:
            value = float(scale)
        except (TypeError, ValueError):
            return 1.0
        return min(1.35, max(0.85, value))

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def scale(self) -> float:
        return self._scale

    @property
    def palette(self) -> Palette:
        return tokens.palette_for(self._mode)

    @property
    def is_dark(self) -> bool:
        return self.palette.is_dark

    # -- lifecycle --------------------------------------------------------
    def attach(self, app: QApplication) -> None:
        """Bind the manager to the running QApplication and apply the theme."""

        self._app = app
        self.apply()

    def apply(self) -> None:
        """Regenerate and install the stylesheet, then notify listeners."""

        palette = self.palette
        if self._app is not None:
            self._app.setPalette(self._qpalette(palette))
            self._app.setStyleSheet(build_stylesheet(palette, self._scale))
        self.theme_changed.emit(palette)
        logger.debug("Applied theme %s (scale %.2f)", palette.id, self._scale)

    @staticmethod
    def _qpalette(palette: Palette) -> QPalette:
        """Mirror the tokens into the Qt palette for what QSS cannot reach.

        Placeholder text is the load-bearing one: a stylesheet can set ``color``
        but not the placeholder, so without this it inherits full-strength body
        text and stops reading as a hint.
        """

        result = QPalette()
        role = QPalette.ColorRole
        group = QPalette.ColorGroup
        assignments = {
            role.Window: palette.bg,
            role.WindowText: palette.text_primary,
            role.Base: palette.surface,
            role.AlternateBase: palette.surface_sunken,
            role.Text: palette.text_primary,
            role.Button: palette.surface,
            role.ButtonText: palette.text_primary,
            role.BrightText: palette.text_inverse,
            role.Highlight: palette.accent,
            role.HighlightedText: palette.accent_text,
            role.ToolTipBase: palette.surface,
            role.ToolTipText: palette.text_primary,
            role.PlaceholderText: palette.text_muted,
            role.Link: palette.accent,
            role.LinkVisited: palette.accent_hover,
        }
        for target, value in assignments.items():
            result.setColor(target, QColor(value))
        for target in (role.Text, role.ButtonText, role.WindowText):
            result.setColor(group.Disabled, target, QColor(palette.text_muted))
        return result

    def set_mode(self, mode: str) -> None:
        """Switch between ``dark`` and ``light`` at runtime."""

        normalised = self._normalise(mode)
        if normalised == self._mode:
            return
        self._mode = normalised
        self.apply()
        self.mode_changed.emit(self._mode)

    def toggle_mode(self) -> None:
        self.set_mode("light" if self.is_dark else "dark")

    def set_scale(self, scale: float) -> None:
        """Change the UI type scale (0.85 - 1.35) and re-apply the stylesheet."""

        normalised = self._normalise_scale(scale)
        if abs(normalised - self._scale) < 1e-3:
            return
        self._scale = normalised
        self.apply()

    # -- themed resources -------------------------------------------------
    def icon_color(self, role: str = "secondary") -> str:
        """Resolve a semantic colour role to a hex/rgba value."""

        palette = self.palette
        mapping = {
            "primary": palette.text_primary,
            "secondary": palette.text_secondary,
            "muted": palette.text_muted,
            "accent": palette.accent,
            "inverse": palette.text_inverse,
            "success": palette.success,
            "warning": palette.warning,
            "error": palette.error,
            "info": palette.info,
        }
        return mapping.get(role, palette.text_secondary)

    def icon(
        self,
        name: str,
        role: str = "secondary",
        size: int = tokens.ICON_SIZES["md"],
    ) -> QIcon:
        """Return an icon tinted for the active theme."""

        return icons.icon(name, self.icon_color(role), size)


def get_theme_manager() -> ThemeManager:
    """Return the process-wide theme manager, creating it on first use."""

    global _THEME
    if _THEME is None:
        _THEME = ThemeManager()
    return _THEME


__all__ = ["ThemeManager", "get_theme_manager"]
