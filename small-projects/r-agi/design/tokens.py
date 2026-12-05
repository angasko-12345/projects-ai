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

The palette is monochrome: a warm-tinted neutral base with an ink accent
(near-white on dark, near-black on light). There is no brand hue. Status colours
are muted one step so a warning reads as information, not decoration. The
reasoning is in ``DESIGN.md``; the mechanics are in ``DESIGN_SYSTEM.md``.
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

    # Brand accent (ink, not hue)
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
    bg="#0B0B0A",
    bg_elevated="#101010",
    surface="#141413",
    surface_hover="#1B1B19",
    surface_active="#232320",
    surface_sunken="#0E0E0D",
    overlay="rgba(8, 8, 7, 62%)",
    border="#262624",
    border_strong="#34342F",
    border_accent="rgba(232, 230, 225, 38%)",
    divider="#1E1E1C",
    text_primary="#ECEAE6",
    text_secondary="#A9A6A0",
    text_muted="#8E8B83",
    text_inverse="#131311",
    accent="#E8E6E1",
    accent_hover="#F5F3EE",
    accent_active="#D5D2CB",
    accent_soft="rgba(232, 230, 225, 12%)",
    accent_text="#131311",
    secondary_accent="#8C8A84",
    secondary_accent_soft="rgba(140, 138, 132, 12%)",
    success="#7FA98C",
    success_soft="rgba(127, 169, 140, 13%)",
    warning="#C6A86B",
    warning_soft="rgba(198, 168, 107, 13%)",
    error="#C98A85",
    error_soft="rgba(201, 138, 133, 13%)",
    info="#8FA6B8",
    info_soft="rgba(143, 166, 184, 13%)",
    selection="rgba(232, 230, 225, 24%)",
    shadow="rgba(0, 0, 0, 70%)",
    scrollbar="#66665F",
    scrollbar_hover="#78786D",
)

LIGHT: Palette = Palette(
    id="light",
    label="Light",
    is_dark=False,
    bg="#F4F3EF",
    bg_elevated="#FBFAF7",
    surface="#FDFCF9",
    surface_hover="#F2F0EA",
    surface_active="#E7E4DC",
    surface_sunken="#EDEBE5",
    overlay="rgba(24, 23, 20, 26%)",
    border="#DFDCD3",
    border_strong="#C9C5BA",
    border_accent="rgba(26, 26, 24, 34%)",
    divider="#E6E3DA",
    text_primary="#1B1A17",
    text_secondary="#56534D",
    text_muted="#69645C",
    text_inverse="#FBFAF7",
    accent="#1A1A18",
    accent_hover="#2E2D29",
    accent_active="#0C0C0B",
    accent_soft="rgba(26, 26, 24, 7%)",
    accent_text="#FBFAF7",
    secondary_accent="#6E6A62",
    secondary_accent_soft="rgba(110, 106, 98, 9%)",
    success="#2E6B4F",
    success_soft="rgba(46, 107, 79, 9%)",
    warning="#8A6614",
    warning_soft="rgba(138, 102, 20, 10%)",
    error="#A33A32",
    error_soft="rgba(163, 58, 50, 9%)",
    info="#3E6079",
    info_soft="rgba(62, 96, 121, 9%)",
    selection="rgba(26, 26, 24, 16%)",
    shadow="rgba(32, 30, 26, 20%)",
    scrollbar="#8A877F",
    scrollbar_hover="#7D7A72",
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
    "wider": 1.0,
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

#: One tight family: small controls, surfaces, then overlays. Nothing pill-shaped
#: except status dots and switches, which are round by function.
RADIUS: dict[str, int] = {
    "xs": 3,
    "sm": 4,
    "md": 6,
    "lg": 8,
    "xl": 10,
    "2xl": 12,
    "pill": 999,
}

BORDER_WIDTH: dict[str, int] = {
    "hairline": 1,
    "thick": 2,
}

LAYOUT: dict[str, int] = {
    "sidebar_width": 264,
    "sidebar_collapsed": 68,
    "page_max_width": 1080,
    "chat_max_width": 780,
    "bubble_max_width": 660,
    "bubble_min_width": 90,
    "header_height": 60,
    "content_margin": 24,
    "card_max_width": 760,
}

COMPONENT_SIZES: dict[str, int] = {
    "button_sm": 28,
    "button_md": 32,
    "button_lg": 38,
    "input": 34,
    "icon_button": 30,
    "icon_button_sm": 26,
    "avatar": 28,
    "badge": 20,
    "toggle_width": 38,
    "toggle_height": 20,
    "toggle_knob": 14,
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


#: Depth is reserved for things that float above the window (dialogs, menus,
#: toasts). Cards and the composer use a hairline border instead.
ELEVATION: dict[str, Elevation] = {
    "none": Elevation(0, 0, 0, 0.0),
    "low": Elevation(1, 12, 2, 0.16),
    "medium": Elevation(2, 22, 4, 0.20),
    "high": Elevation(3, 34, 8, 0.26),
    "overlay": Elevation(4, 48, 12, 0.30),
}

MOTION_MS: dict[str, int] = {
    "instant": 60,
    "fast": 110,
    "base": 150,
    "slow": 200,
    "slower": 300,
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
