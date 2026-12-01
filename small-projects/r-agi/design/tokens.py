"""Design tokens for R-AGI.

This module is intentionally free of Qt imports: it is the single source of
truth for colour, type, spacing, radius, elevation, sizing and motion, and can
be unit-tested or reused by documentation tooling.

Rules of the design system:
* Every colour used in the UI comes from a :class:`Palette`.
* Every spacing value comes from :data:`SPACING`.
* Every radius comes from :data:`RADIUS`.
* Every type size comes from :data:`FONT_SIZES`.
* No component may hard-code a hex value, pixel padding or font size.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Palette:
    """A complete, self-consistent colour set for one theme."""

    id: str
    label: str
    is_dark: bool

    # Canvas and surfaces
    bg: str
    bg_elevated: str
    surface: str
    surface_hover: str
    surface_active: str
    surface_sunken: str
    overlay: str

    # Lines
    border: str
    border_strong: str
    border_accent: str
    divider: str

    # Text
    text_primary: str
    text_secondary: str
    text_muted: str
    text_inverse: str

    # Brand accent
    accent: str
    accent_hover: str
    accent_active: str
    accent_soft: str
    accent_text: str
    secondary_accent: str
    secondary_accent_soft: str

    # Semantic
    success: str
    success_soft: str
    warning: str
    warning_soft: str
    error: str
    error_soft: str
    info: str
    info_soft: str

    # Effects
    selection: str
    shadow: str
    scrollbar: str
    scrollbar_hover: str


DARK: Palette = Palette(
    id="dark",
    label="Dark",
    is_dark=True,
    bg="#0B0D11",
    bg_elevated="#0F1217",
    surface="#14181F",
    surface_hover="#1A1F28",
    surface_active="#202733",
    surface_sunken="#0E1116",
    overlay="rgba(5, 7, 10, 55%)",
    border="#212733",
    border_strong="#2D3542",
    border_accent="rgba(124, 152, 255, 45%)",
    divider="#1B212B",
    text_primary="#E9ECF2",
    text_secondary="#A2ACBC",
    text_muted="#6D7889",
    text_inverse="#0A0D13",
    accent="#7C98FF",
    accent_hover="#93AAFF",
    accent_active="#6884F2",
    accent_soft="rgba(124, 152, 255, 16%)",
    accent_text="#0A0D13",
    secondary_accent="#C3A0FF",
    secondary_accent_soft="rgba(195, 160, 255, 14%)",
    success="#4FD1A0",
    success_soft="rgba(79, 209, 160, 14%)",
    warning="#E8B85C",
    warning_soft="rgba(232, 184, 92, 14%)",
    error="#F07C74",
    error_soft="rgba(240, 124, 116, 14%)",
    info="#61AEF5",
    info_soft="rgba(97, 174, 245, 14%)",
    selection="rgba(124, 152, 255, 34%)",
    shadow="rgba(0, 0, 0, 65%)",
    scrollbar="#2A3240",
    scrollbar_hover="#3A4556",
)

LIGHT: Palette = Palette(
    id="light",
    label="Light",
    is_dark=False,
    bg="#F5F6F9",
    bg_elevated="#FFFFFF",
    surface="#FFFFFF",
    surface_hover="#F2F4F8",
    surface_active="#E8ECF4",
    surface_sunken="#EEF1F6",
    overlay="rgba(20, 26, 38, 28%)",
    border="#E1E5ED",
    border_strong="#CCD3DF",
    border_accent="rgba(65, 99, 255, 45%)",
    divider="#E8EBF1",
    text_primary="#141922",
    text_secondary="#4C5666",
    text_muted="#7C8798",
    text_inverse="#FFFFFF",
    accent="#4163FF",
    accent_hover="#3355F0",
    accent_active="#2747DB",
    accent_soft="rgba(65, 99, 255, 10%)",
    accent_text="#FFFFFF",
    secondary_accent="#8A5CF6",
    secondary_accent_soft="rgba(138, 92, 246, 9%)",
    success="#108A63",
    success_soft="rgba(16, 138, 99, 9%)",
    warning="#A8720A",
    warning_soft="rgba(168, 114, 10, 10%)",
    error="#C63B33",
    error_soft="rgba(198, 59, 51, 9%)",
    info="#1F72C4",
    info_soft="rgba(31, 114, 196, 9%)",
    selection="rgba(65, 99, 255, 22%)",
    shadow="rgba(24, 32, 48, 24%)",
    scrollbar="#CBD2DE",
    scrollbar_hover="#B2BDCD",
)

PALETTES: dict[str, Palette] = {DARK.id: DARK, LIGHT.id: LIGHT}
DEFAULT_THEME: str = DARK.id


def palette_for(theme_id: str) -> Palette:
    """Resolve a theme id to a palette, falling back to dark."""

    return PALETTES.get(str(theme_id).strip().lower(), DARK)


# ---------------------------------------------------------------------------
# Typography
# ---------------------------------------------------------------------------

#: Preferred UI faces, in fallback order. Set through QFont.setFamilies().
FONT_FAMILIES: tuple[str, ...] = (
    "Segoe UI Variable Text",
    "Segoe UI",
    "Inter",
    "SF Pro Text",
    "Helvetica Neue",
    "Arial",
)

FONT_FAMILIES_DISPLAY: tuple[str, ...] = (
    "Segoe UI Variable Display",
    "Segoe UI Semibold",
    "Segoe UI",
    "Inter",
    "Arial",
)

FONT_FAMILY_MONO: str = '"Cascadia Code", "JetBrains Mono", Consolas, "SF Mono", monospace'

FONT_SIZES: dict[str, int] = {
    "xs": 11,
    "sm": 12,
    "base": 13,
    "md": 14,
    "lg": 16,
    "xl": 19,
    "2xl": 24,
    "3xl": 30,
}

FONT_WEIGHTS: dict[str, int] = {
    "regular": 400,
    "medium": 500,
    "semibold": 600,
    "bold": 700,
}

LINE_HEIGHT: dict[str, float] = {
    "tight": 1.2,
    "normal": 1.5,
    "relaxed": 1.65,
}

#: Converted to QFont letter spacing (pixels * 100) where used.
TRACKING: dict[str, float] = {
    "tight": -0.2,
    "normal": 0.0,
    "wide": 0.4,
    "wider": 1.2,
}

# ---------------------------------------------------------------------------
# Spacing, radius, borders
# ---------------------------------------------------------------------------

SPACING: dict[str, int] = {
    "xxs": 2,
    "xs": 4,
    "sm": 6,
    "md": 8,
    "lg": 12,
    "xl": 16,
    "2xl": 20,
    "3xl": 24,
    "4xl": 32,
    "5xl": 40,
    "6xl": 56,
}

RADIUS: dict[str, int] = {
    "xs": 4,
    "sm": 6,
    "md": 8,
    "lg": 10,
    "xl": 14,
    "2xl": 18,
    "pill": 999,
}

BORDER_WIDTH: dict[str, int] = {
    "hairline": 1,
    "thick": 2,
}

LAYOUT: dict[str, int] = {
    "sidebar_width": 284,
    "sidebar_collapsed": 76,
    "page_max_width": 1080,
    "chat_max_width": 860,
    "bubble_max_width": 660,
    "bubble_min_width": 90,
    "header_height": 66,
    "content_margin": 24,
    "card_max_width": 760,
}

COMPONENT_SIZES: dict[str, int] = {
    "button_sm": 28,
    "button_md": 34,
    "button_lg": 40,
    "input": 36,
    "icon_button": 32,
    "icon_button_sm": 28,
    "avatar": 30,
    "badge": 22,
    "toggle_width": 40,
    "toggle_height": 22,
    "toggle_knob": 16,
    "scrollbar": 10,
    "scrollbar_min": 32,
    "composer_max_height": 168,
    "divider": 1,
}

ICON_SIZES: dict[str, int] = {
    "xs": 14,
    "sm": 16,
    "md": 18,
    "lg": 20,
    "xl": 24,
    "2xl": 28,
    "3xl": 36,
}

# ---------------------------------------------------------------------------
# Elevation and motion
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Elevation:
    """Parameters for a drop shadow rendered with QGraphicsDropShadowEffect."""

    level: int
    blur: int
    y_offset: int
    opacity: float


ELEVATION: dict[str, Elevation] = {
    "none": Elevation(0, 0, 0, 0.0),
    "low": Elevation(1, 18, 2, 0.20),
    "medium": Elevation(2, 30, 6, 0.26),
    "high": Elevation(3, 48, 12, 0.32),
    "overlay": Elevation(4, 64, 18, 0.38),
}

MOTION_MS: dict[str, int] = {
    "instant": 70,
    "fast": 130,
    "base": 180,
    "slow": 260,
    "slower": 420,
}

#: Names of Qt easing curves (kept as strings so tokens stay Qt-free).
EASING: dict[str, str] = {
    "standard": "OutCubic",
    "emphasized": "OutQuint",
    "decelerate": "OutQuart",
    "accelerate": "InCubic",
    "spring": "OutBack",
}

#: Relative opacity steps for disabled and hovered states.
OPACITY: dict[str, float] = {
    "disabled": 0.45,
    "muted": 0.7,
    "strong": 0.92,
}


def px(value: int) -> str:
    """Format a token value as a CSS pixel string."""

    return f"{int(value)}px"


__all__ = [
    "Palette",
    "DARK",
    "LIGHT",
    "PALETTES",
    "DEFAULT_THEME",
    "palette_for",
    "FONT_FAMILIES",
    "FONT_FAMILIES_DISPLAY",
    "FONT_FAMILY_MONO",
    "FONT_SIZES",
    "FONT_WEIGHTS",
    "LINE_HEIGHT",
    "TRACKING",
    "SPACING",
    "RADIUS",
    "BORDER_WIDTH",
    "LAYOUT",
    "COMPONENT_SIZES",
    "ICON_SIZES",
    "Elevation",
    "ELEVATION",
    "MOTION_MS",
    "EASING",
    "OPACITY",
    "px",
]
