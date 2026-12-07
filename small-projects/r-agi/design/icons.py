"""Icon set for R-AGI.

Icons are small, hand-written SVGs rendered through QtSvg so they stay crisp at
any scale and can be re-tinted when the theme changes. The interface never uses
emoji as an icon.

Usage::

    button.setIcon(app_icon("send", palette.text_inverse, 18))
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPixmap,
)
from PySide6.QtSvg import QSvgRenderer

from design import tokens

#: 24x24 stroke-based paths. Every glyph is drawn on the same grid.
_PATHS: Final[dict[str, str]] = {
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "minus": '<path d="M5 12h14"/>',
    "message": '<path d="M21 14.5a2 2 0 0 1-2 2H8.2L3 21V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    "search": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5L21 21"/>',
    "trash": (
        '<path d="M4 7h16M9.5 7V4.5h5V7"/>'
        '<path d="M6.5 7l.9 13.2a1.4 1.4 0 0 0 1.4 1.3h6.4a1.4 1.4 0 0 0 1.4-1.3L17.5 7"/>'
        '<path d="M10.2 11v6.4M13.8 11v6.4"/>'
    ),
    "settings": (
        '<path d="M4 6h8M17.5 6H20M4 12h2.5M11 12h9M4 18h8M17.5 18H20"/>'
        '<circle cx="15" cy="6" r="2.4"/><circle cx="8.5" cy="12" r="2.4"/>'
        '<circle cx="15" cy="18" r="2.4"/>'
    ),
    "code": '<path d="m9 7-5 5 5 5M15 7l5 5-5 5"/>',
    "file": (
        '<path d="M13.5 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8.5z"/>'
        '<path d="M13.5 3v5.5H19M9 13h6M9 17h4"/>'
    ),
    "activity": '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
    "sun": (
        '<circle cx="12" cy="12" r="4"/>'
        '<path d="M12 2.5V5M12 19v2.5M4.2 4.2l1.8 1.8M18 18l1.8 1.8M2.5 12H5M19 12h2.5'
        'M4.2 19.8L6 18M18 6l1.8-1.8"/>'
    ),
    "moon": '<path d="M21 12.9A9.1 9.1 0 1 1 11.1 3a7.1 7.1 0 0 0 9.9 9.9z"/>',
    "send": '<path d="M21 3L10.4 13.6M21 3l-6.4 18-4.2-7.4L3 9.4 21 3z"/>',
    "mic": (
        '<rect x="9" y="2.8" width="6" height="11" rx="3"/>'
        '<path d="M5.2 11a6.8 6.8 0 0 0 13.6 0M12 17.8V22M9 22h6"/>'
    ),
    "stop": '<rect x="6" y="6" width="12" height="12" rx="2.5"/>',
    "volume": (
        '<path d="M11 4.8L6.4 9H3v6h3.4L11 19.2z"/>'
        '<path d="M15.2 8.4a5.2 5.2 0 0 1 0 7.2M18 5.6a9.2 9.2 0 0 1 0 12.8"/>'
    ),
    "volume-off": (
        '<path d="M11 4.8L6.4 9H3v6h3.4L11 19.2z"/><path d="M15.5 9.5l5 5M20.5 9.5l-5 5"/>'
    ),
    "copy": (
        '<rect x="9" y="9" width="11.5" height="11.5" rx="2"/>'
        '<path d="M5.5 15H4.2A1.2 1.2 0 0 1 3 13.8V4.2A1.2 1.2 0 0 1 4.2 3h9.6A1.2 1.2 0 0 1 15 4.2v1.3"/>'
    ),
    "check": '<path d="M4.5 12.6l4.8 4.8L19.5 7"/>',
    "x": '<path d="M6 6l12 12M18 6L6 18"/>',
    "chevron-down": '<path d="M6 9.2l6 6 6-6"/>',
    "chevron-up": '<path d="M6 14.8l6-6 6 6"/>',
    "chevron-right": '<path d="M9.2 6l6 6-6 6"/>',
    "chevron-left": '<path d="M14.8 6l-6 6 6 6"/>',
    "panel-left": '<rect x="3" y="4" width="18" height="16" rx="2.4"/><path d="M9 4v16"/>',
    "panel-right": '<rect x="3" y="4" width="18" height="16" rx="2.4"/><path d="M15 4v16"/>',
    "sparkles": (
        '<path d="M11 3l1.6 4.3L17 9l-4.4 1.7L11 15l-1.6-4.3L5 9l4.4-1.7z"/>'
        '<path d="M18 14.5l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8z"/>'
    ),
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.6v.2"/>',
    "alert": (
        '<path d="M10.3 3.7L2 18.1a2 2 0 0 0 1.7 3h16.6a2 2 0 0 0 1.7-3L13.7 3.7a2 2 0 0 0-3.4 0z"/>'
        '<path d="M12 9v4.4M12 17v.2"/>'
    ),
    "cpu": (
        '<rect x="6" y="6" width="12" height="12" rx="2"/>'
        '<path d="M9.5 2.8v3M14.5 2.8v3M9.5 18.2v3M14.5 18.2v3'
        'M2.8 9.5h3M2.8 14.5h3M18.2 9.5h3M18.2 14.5h3"/>'
    ),
    "book": (
        '<path d="M3 5.5A2.5 2.5 0 0 1 5.5 3H11v18H5.5A2.5 2.5 0 0 1 3 18.5z"/>'
        '<path d="M21 5.5A2.5 2.5 0 0 0 18.5 3H13v18h5.5A2.5 2.5 0 0 0 21 18.5z"/>'
    ),
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7.2V12l3.4 2"/>',
    "calendar": (
        '<rect x="3" y="5" width="18" height="16" rx="2.4"/>'
        '<path d="M3 10h18M8 2.8v4M16 2.8v4"/>'
    ),
    "refresh": '<path d="M20.2 11.2a8.2 8.2 0 1 0-2.4 6.4"/><path d="M20.2 3.8v7.4h-7.4"/>',
    "database": (
        '<ellipse cx="12" cy="5.2" rx="8" ry="3"/>'
        '<path d="M4 5.2v6.3c0 1.7 3.6 3 8 3s8-1.3 8-3V5.2"/>'
        '<path d="M4 11.5v6.3c0 1.7 3.6 3 8 3s8-1.3 8-3v-6.3"/>'
    ),
    "shield": '<path d="M12 2.8l8.2 3.2v6.2c0 4.9-3.5 8.1-8.2 9-4.7-.9-8.2-4.1-8.2-9V6z"/>',
    "terminal": '<path d="M4 7l5 5-5 5M12.5 17H20"/>',
    "user": '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
    "chart": '<path d="M4 3.5v17h17"/><path d="M8 16v-4.5M12.2 16V7.5M16.4 16v-6.5M20.6 16v-2.5"/>',
    "arrow-up": '<path d="M12 20V4.5M6 10.5L12 4.5l6 6"/>',
    "arrow-right": '<path d="M4 12h16M14 6l6 6-6 6"/>',
    "external": (
        '<path d="M14 4h6v6M20 4l-8.5 8.5"/>'
        '<path d="M18 14v4.5A2.5 2.5 0 0 1 15.5 21H5.5A2.5 2.5 0 0 1 3 18.5V8.5A2.5 2.5 0 0 1 5.5 6H10"/>'
    ),
    "folder": '<path d="M3 7.5A2.5 2.5 0 0 1 5.5 5h4L12 7.5h6.5A2.5 2.5 0 0 1 21 10v7.5a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 17.5z"/>',
    "download": '<path d="M12 3v12M7.5 10.5L12 15l4.5-4.5M4 19.5h16"/>',
    "eye": '<path d="M2.5 12S6 5.8 12 5.8 21.5 12 21.5 12 18 18.2 12 18.2 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
    "keyboard": (
        '<rect x="2.5" y="6" width="19" height="12" rx="2.4"/>'
        '<path d="M6 10h.2M9.5 10h.2M13 10h.2M16.5 10h.2M6 13.6h.2M9.5 13.6h.2M13 13.6h.2'
        'M16.5 13.6h.2M8 16.4h8"/>'
    ),
    "list": '<path d="M8 6h13M8 12h13M8 18h13M3.5 6h.2M3.5 12h.2M3.5 18h.2"/>',
    "lock": (
        '<rect x="4.5" y="10.5" width="15" height="10.5" rx="2.4"/>'
        '<path d="M8 10.5V7.6a4 4 0 0 1 8 0v2.9"/>'
    ),
    "power": '<path d="M12 3v9"/><path d="M7.2 6.2a8 8 0 1 0 9.6 0"/>',
    "more": '<circle cx="5.5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="18.5" cy="12" r="1"/>',
    "edit": '<path d="M15 4.5l4.5 4.5L8 20.5H3.5V16z"/><path d="M12.5 7l4.5 4.5"/>',
    "minus-circle": '<circle cx="12" cy="12" r="9"/><path d="M8 12h8"/>',
    "expand": '<path d="M4 9V4h5M20 15v5h-5M20 9V4h-5M4 15v5h5"/>',
}

KNOWN_ICONS: tuple[str, ...] = tuple(sorted(_PATHS))


def svg_bytes(name: str, color: str, stroke_width: float = 1.7) -> bytes:
    """Return a complete SVG document for ``name`` tinted with ``color``."""

    path = _PATHS.get(name)
    if path is None:
        raise KeyError(f"Unknown icon: {name!r}. Known icons: {', '.join(KNOWN_ICONS)}")
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
        'viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="{stroke_width:g}" '
        'stroke-linecap="round" stroke-linejoin="round">'
        f"{path}</svg>"
    )
    return svg.encode("utf-8")


def pixmap(
    name: str,
    color: str,
    size: int = tokens.ICON_SIZES["md"],
    *,
    stroke_width: float = 1.7,
    scale: float = 2.0,
) -> QPixmap:
    """Render an icon into a high-DPI-aware QPixmap."""

    renderer = QSvgRenderer(QByteArray(svg_bytes(name, color, stroke_width)))
    px = max(1, int(round(size * scale)))
    result = QPixmap(px, px)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter)
    painter.end()
    result.setDevicePixelRatio(scale)
    return result


def icon(
    name: str,
    color: str,
    size: int = tokens.ICON_SIZES["md"],
    *,
    stroke_width: float = 1.7,
) -> QIcon:
    """Return a QIcon for ``name`` tinted with ``color``."""

    result = QIcon()
    result.addPixmap(pixmap(name, color, size, stroke_width=stroke_width), QIcon.Mode.Normal)
    return result


def app_icon(color: str | None = None, background: str | None = None) -> QIcon:
    """Build the R-AGI application icon (a rounded badge with an R monogram)."""

    color = color or tokens.DARK.accent
    background = background or tokens.DARK.bg

    result = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(Qt.GlobalColor.transparent)
        gradient = QLinearGradient(0, 0, size, size)
        gradient.setColorAt(0.0, QColor(color))
        # One hue-less gradient: the ink accent into a deeper shade of itself.
        gradient.setColorAt(1.0, QColor(color).darker(122))
        path = QPainterPath()
        inset = size * 0.06
        path.addRoundedRect(
            inset,
            inset,
            size - 2 * inset,
            size - 2 * inset,
            size * 0.26,
            size * 0.26,
        )
        painter.fillPath(path, gradient)
        font = QFont()
        font.setFamilies(list(tokens.FONT_FAMILIES_DISPLAY))
        font.setBold(True)
        font.setPixelSize(max(8, int(size * 0.54)))
        painter.setFont(font)
        painter.setPen(QColor(background))
        painter.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, "R")
        painter.end()
        result.addPixmap(pm)
    return result


__all__ = ["KNOWN_ICONS", "svg_bytes", "pixmap", "icon", "app_icon"]
