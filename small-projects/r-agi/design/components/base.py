"""Small shared helpers for design-system components."""

from __future__ import annotations

from typing import Any

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLayout,
    QSizePolicy,
    QWidget,
)

from design import tokens
from design.theme_manager import get_theme_manager
from design.tokens import Palette


def repolish(widget: QWidget) -> None:
    """Force Qt to re-evaluate QSS selectors that depend on properties."""

    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def set_property(widget: QWidget, name: str, value: Any, *, refresh: bool = True) -> None:
    """Set a dynamic property (used by QSS selectors) and repolish on change."""

    widget.setProperty(name, value)
    if refresh:
        repolish(widget)


def clear_layout(layout: QLayout, *, delete_widgets: bool = True) -> None:
    """Remove every item from a layout, optionally deleting child widgets."""

    while layout.count():
        item = layout.takeAt(0)
        if item is None:
            continue
        widget = item.widget()
        child_layout = item.layout()
        if widget is not None:
            widget.setParent(None)
            if delete_widgets:
                widget.deleteLater()
        elif child_layout is not None:
            clear_layout(child_layout, delete_widgets=delete_widgets)


def shadow_color(palette: Palette, opacity: float) -> QColor:
    """Return the theme's shadow colour with the requested alpha."""

    alpha = int(max(0.0, min(1.0, opacity)) * 255)
    if palette.is_dark:
        return QColor(0, 0, 0, alpha)
    return QColor(23, 32, 48, alpha)


def apply_shadow(
    widget: QWidget,
    level: str = "low",
    *,
    palette: Palette | None = None,
) -> QGraphicsDropShadowEffect:
    """Attach an elevation shadow from the token scale."""

    elevation = tokens.ELEVATION.get(level, tokens.ELEVATION["low"])
    current = palette or get_theme_manager().palette
    effect = widget.graphicsEffect()
    if not isinstance(effect, QGraphicsDropShadowEffect):
        effect = QGraphicsDropShadowEffect(widget)
        widget.setGraphicsEffect(effect)
    effect.setBlurRadius(elevation.blur)
    effect.setOffset(0, elevation.y_offset)
    effect.setColor(shadow_color(current, elevation.opacity))
    return effect


def horizontal(
    *widgets: QWidget,
    spacing: str = "md",
    margins: tuple[int, int, int, int] = (0, 0, 0, 0),
) -> QWidget:
    """Compose a row widget from existing widgets."""

    container = QWidget()
    container.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
    layout = QHBoxLayout(container)
    layout.setContentsMargins(*margins)
    layout.setSpacing(tokens.SPACING[spacing])
    for widget in widgets:
        layout.addWidget(widget)
    return container


__all__ = [
    "repolish",
    "set_property",
    "clear_layout",
    "shadow_color",
    "apply_shadow",
    "horizontal",
]
