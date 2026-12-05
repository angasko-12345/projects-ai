"""Stylesheet generation for R-AGI.

``build_stylesheet()`` turns a :class:`~design.tokens.Palette` plus the shared
scales into a single Qt Style Sheet. Components never carry inline colours;
they select styling through their ``objectName`` (and, where state matters, a
dynamic property such as ``tone`` or ``level``).

QSS supports a deliberately small subset of CSS, so this module only emits
properties Qt actually understands (no box-shadow, no transitions). Shadows are
applied with QGraphicsDropShadowEffect, animations with QPropertyAnimation.
"""

from __future__ import annotations

import config
from design import icons, tokens
from design.tokens import Palette


def _asset(name: str, svg_bytes: bytes) -> str:
    """Write a generated SVG theme asset and return a QSS-safe path."""

    path = config.THEME_ASSET_DIR / name
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or path.read_bytes() != svg_bytes:
            path.write_bytes(svg_bytes)
    except OSError:  # assets are cosmetic; never block theming
        return ""
    return path.as_posix()


def build_stylesheet(palette: Palette, scale: float = 1.0) -> str:
    """Return the complete application stylesheet for ``palette``."""

    p = palette
    scale = min(1.35, max(0.85, float(scale or 1.0)))

    def font(key: str) -> str:
        return f"{max(9, round(tokens.FONT_SIZES[key] * scale))}px"

    def space(key: str) -> str:
        return f"{tokens.SPACING[key]}px"

    def radius(key: str) -> str:
        return f"{tokens.RADIUS[key]}px"

    scrollbar = tokens.COMPONENT_SIZES["scrollbar"]
    arrow_path = _asset(
        f"chevron-down-{p.id}.svg",
        icons.svg_bytes("chevron-down", p.text_secondary, 2.0),
    )
    check_path = _asset(
        f"check-{p.id}.svg",
        icons.svg_bytes("check", p.accent_text, 3.0),
    )
    chevron_rule = (
        f"image: url({arrow_path}); width: 14px; height: 14px;"
        if arrow_path
        else ""
    )
    check_rule = (
        f"image: url({check_path}); width: 12px; height: 12px;"
        if check_path
        else ""
    )

    return f"""
/* =====================================================================
   R-AGI design system stylesheet (generated from design/tokens.py)
   Theme: {p.label} ({p.id})
   ===================================================================== */

QWidget {{
    color: {p.text_primary};
    font-size: {font('base')};
    selection-background-color: {p.selection};
    selection-color: {p.text_primary};
}}

QMainWindow, QDialog {{
    background-color: {p.bg};
}}

#BaseDialog {{
    background-color: transparent;
}}

#AppRoot {{
    background-color: {p.bg};
}}

#ContentArea {{
    background-color: {p.bg};
}}

QToolTip {{
    background-color: {p.surface};
    color: {p.text_primary};
    border: 1px solid {p.border_strong};
    border-radius: {radius('sm')};
    padding: 5px 8px;
    font-size: {font('sm')};
}}

/* ---------------------------------------------------------------------
   Typography helpers
   --------------------------------------------------------------------- */
#BrandName {{
    font-size: {font('lg')};
    font-weight: 600;
    color: {p.text_primary};
}}
#BrandTagline {{
    font-size: {font('xs')};
    color: {p.text_muted};
}}
#SidebarSectionLabel {{
    font-size: {font('xs')};
    font-weight: 600;
    color: {p.text_muted};
    padding: 0 6px;
}}
#PageTitle {{
    font-size: {font('2xl')};
    font-weight: 600;
    color: {p.text_primary};
}}
#PageSubtitle {{
    font-size: {font('base')};
    color: {p.text_secondary};
}}
#HeaderTitle {{
    font-size: {font('md')};
    font-weight: 600;
    color: {p.text_primary};
}}
#HeaderSubtitle {{
    font-size: {font('xs')};
    color: {p.text_muted};
}}
#SectionTitle {{
    font-size: {font('md')};
    font-weight: 600;
    color: {p.text_primary};
}}
#SectionDescription {{
    font-size: {font('sm')};
    color: {p.text_secondary};
}}
#CardTitle {{
    font-size: {font('base')};
    font-weight: 600;
    color: {p.text_primary};
}}
#CardDescription {{
    font-size: {font('sm')};
    color: {p.text_secondary};
}}
#FieldLabel {{
    font-size: {font('sm')};
    font-weight: 500;
    color: {p.text_primary};
}}
#FieldValue {{
    font-size: {font('sm')};
    color: {p.text_secondary};
}}
#MutedLabel {{
    color: {p.text_muted};
    font-size: {font('sm')};
}}
#HintLabel {{
    color: {p.text_muted};
    font-size: {font('xs')};
}}
#MonoLabel {{
    font-family: {tokens.FONT_FAMILY_MONO};
    font-size: {font('sm')};
    color: {p.text_secondary};
}}
#AccentLabel {{
    color: {p.accent};
    font-size: {font('sm')};
    font-weight: 600;
}}
#ValueLarge {{
    font-size: {font('xl')};
    font-weight: 600;
    color: {p.text_primary};
}}
#ValueSmall {{
    font-size: {font('sm')};
    color: {p.text_secondary};
}}
#MeterCaption {{
    font-size: {font('xs')};
    color: {p.text_muted};
}}
#BrandMonogram {{
    color: {p.accent_text};
    font-size: {font('lg')};
    font-weight: 700;
}}
#Kbd {{
    background-color: {p.surface_sunken};
    border: 1px solid {p.border};
    border-radius: {radius('xs')};
    color: {p.text_muted};
    font-size: {font('xs')};
    padding: 1px 5px;
}}
#StatusPill {{
    background-color: {p.success_soft};
    color: {p.success};
    border-radius: {radius('pill')};
    padding: 3px 9px;
    font-size: {font('xs')};
    font-weight: 600;
}}

/* ---------------------------------------------------------------------
   Buttons
   --------------------------------------------------------------------- */
QPushButton {{
    background-color: {p.surface};
    color: {p.text_primary};
    border: 1px solid {p.border};
    border-radius: {radius('md')};
    padding: 0 {space('lg')};
    font-size: {font('sm')};
    font-weight: 500;
}}
QPushButton:hover {{
    background-color: {p.surface_hover};
    border-color: {p.border_strong};
}}
QPushButton:pressed {{
    background-color: {p.surface_active};
}}
QPushButton:disabled {{
    color: {p.text_muted};
    background-color: {p.surface_sunken};
    border-color: {p.border};
}}
QPushButton:focus {{
    border-color: {p.border_accent};
}}

#PrimaryButton {{
    background-color: {p.accent};
    color: {p.accent_text};
    border: 2px solid {p.accent};
    font-weight: 600;
}}
#PrimaryButton:hover {{
    background-color: {p.accent_hover};
    border-color: {p.accent_hover};
}}
#PrimaryButton:pressed {{
    background-color: {p.accent_active};
    border-color: {p.accent_active};
}}
#PrimaryButton:disabled {{
    background-color: {p.surface_active};
    border-color: {p.surface_active};
    color: {p.text_muted};
}}
#PrimaryButton:focus {{
    border-color: {p.secondary_accent};
}}

#SecondaryButton {{
    background-color: {p.surface};
    color: {p.text_primary};
    border: 1px solid {p.border_strong};
}}
#SecondaryButton:hover {{
    background-color: {p.surface_hover};
    border-color: {p.border_accent};
}}
#SecondaryButton:pressed {{
    background-color: {p.surface_active};
}}

#GhostButton {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {p.text_secondary};
}}
#GhostButton:hover {{
    background-color: {p.surface_hover};
    color: {p.text_primary};
}}
#GhostButton:pressed {{
    background-color: {p.surface_active};
}}

#DangerButton {{
    background-color: {p.error_soft};
    border: 1px solid {p.error};
    color: {p.error};
    font-weight: 600;
}}
#DangerButton:hover {{
    background-color: {p.error};
    color: {p.text_inverse};
}}

#DangerGhostButton {{
    background-color: transparent;
    border: 1px solid {p.border};
    color: {p.error};
}}
#DangerGhostButton:hover {{
    background-color: {p.error_soft};
    border-color: {p.error};
}}

#LinkButton {{
    background-color: transparent;
    border: none;
    color: {p.accent};
    padding: 0 2px;
    font-size: {font('sm')};
    text-align: left;
}}
#LinkButton:hover {{
    color: {p.accent_hover};
    text-decoration: underline;
}}

#IconButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {radius('md')};
    padding: 0;
}}
#IconButton:hover {{
    background-color: {p.surface_hover};
    border-color: {p.border};
}}
#IconButton:pressed {{
    background-color: {p.surface_active};
}}
#IconButton:checked, #IconButton[active="true"] {{
    background-color: {p.accent_soft};
    border-color: {p.border_accent};
}}
#IconButton:disabled {{
    background-color: transparent;
    border-color: transparent;
}}

#SendButton {{
    background-color: {p.accent};
    border: 2px solid {p.accent};
    border-radius: {radius('md')};
    padding: 0;
}}
#SendButton:hover {{
    background-color: {p.accent_hover};
    border-color: {p.accent_hover};
}}
#SendButton:pressed {{
    background-color: {p.accent_active};
}}
#SendButton:disabled {{
    background-color: {p.surface_active};
    border-color: {p.surface_active};
}}

#ChipButton {{
    background-color: transparent;
    border: 1px solid {p.border};
    border-radius: {radius('pill')};
    color: {p.text_secondary};
    padding: 0 {space('lg')};
    font-size: {font('sm')};
}}
#ChipButton:hover {{
    background-color: {p.surface_hover};
    border-color: {p.border_accent};
    color: {p.text_primary};
}}

#MessageAction {{
    background-color: transparent;
    border: none;
    color: {p.text_muted};
    padding: 2px 6px;
    font-size: {font('xs')};
}}
#MessageAction:hover {{
    color: {p.text_primary};
    background-color: {p.surface_hover};
    border-radius: {radius('xs')};
}}

#SuggestionButton {{
    background-color: {p.surface};
    border: 1px solid {p.border};
    border-radius: {radius('lg')};
    color: {p.text_secondary};
    padding: {space('md')} {space('lg')};
    font-size: {font('sm')};
    text-align: left;
}}
#SuggestionButton:hover {{
    border-color: {p.border_accent};
    background-color: {p.surface_hover};
    color: {p.text_primary};
}}

/* ---------------------------------------------------------------------
   Inputs
   --------------------------------------------------------------------- */
QLineEdit, QPlainTextEdit, QTextEdit, QTextBrowser, QSpinBox {{
    background-color: {p.surface};
    color: {p.text_primary};
    border: 1px solid {p.border};
    border-radius: {radius('md')};
    padding: 0 {space('md')};
    font-size: {font('base')};
}}
QLineEdit {{
    min-height: {tokens.COMPONENT_SIZES['input'] - 2}px;
}}
QLineEdit:hover, QPlainTextEdit:hover, QTextEdit:hover, QTextBrowser:hover {{
    border-color: {p.border_strong};
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QTextBrowser:focus {{
    border-color: {p.accent};
}}
QLineEdit:disabled {{
    color: {p.text_muted};
    background-color: {p.surface_sunken};
}}
QLineEdit#SearchInput {{
    background-color: transparent;
    border: none;
    padding: 0 {space('sm')};
    min-height: {tokens.COMPONENT_SIZES['input'] - 8}px;
}}
QLineEdit#SearchInput:focus {{
    border: none;
}}
#SearchShell {{
    background-color: {p.surface};
    border: 1px solid {p.border};
    border-radius: {radius('md')};
}}
#SearchShell[focused="true"] {{
    border-color: {p.accent};
}}
#SearchShell:hover {{
    border-color: {p.border_strong};
}}

#ComposerShell {{
    background-color: {p.surface};
    border: 1px solid {p.border_strong};
    border-radius: {radius('xl')};
}}
#ComposerShell[focused="true"] {{
    border-color: {p.accent};
}}
QPlainTextEdit#Composer {{
    background-color: transparent;
    border: none;
    padding: {space('sm')} {space('xs')};
    font-size: {font('base')};
}}
QPlainTextEdit#Composer:focus {{
    border: none;
}}
#ComposerHint {{
    color: {p.text_muted};
    font-size: {font('xs')};
}}
#ComposerDivider {{
    background-color: {p.divider};
    max-height: 1px;
    min-height: 1px;
    border: none;
}}

QTextBrowser#DocumentPreview {{
    background-color: {p.surface_sunken};
    border: 1px solid {p.border};
    border-radius: {radius('lg')};
    padding: {space('lg')};
    font-size: {font('base')};
}}

QComboBox {{
    background-color: {p.surface};
    color: {p.text_primary};
    border: 1px solid {p.border};
    border-radius: {radius('md')};
    padding: 0 {space('md')};
    min-height: {tokens.COMPONENT_SIZES['input'] - 2}px;
    font-size: {font('base')};
}}
QComboBox:hover {{
    border-color: {p.border_strong};
}}
QComboBox:focus {{
    border-color: {p.accent};
}}
QComboBox::drop-down {{
    border: none;
    width: 26px;
}}
QComboBox::down-arrow {{
    {chevron_rule}
}}
QComboBox QAbstractItemView {{
    background-color: {p.surface};
    color: {p.text_primary};
    border: 1px solid {p.border_strong};
    border-radius: {radius('md')};
    padding: {space('xs')};
    outline: none;
    selection-background-color: {p.accent_soft};
    selection-color: {p.text_primary};
}}
QComboBox QAbstractItemView::item {{
    min-height: 28px;
    padding: 0 {space('md')};
    border-radius: {radius('sm')};
}}

QCheckBox {{
    color: {p.text_secondary};
    font-size: {font('sm')};
    spacing: {space('md')};
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: {radius('xs')};
    border: 1px solid {p.border_strong};
    background-color: {p.surface};
}}
QCheckBox::indicator:checked {{
    background-color: {p.accent};
    border-color: {p.accent};
    {check_rule}
}}

QSlider::groove:horizontal {{
    height: 4px;
    background: {p.surface_active};
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {p.accent};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {p.text_primary};
    border: 2px solid {p.surface};
    width: 14px;
    height: 14px;
    margin: -6px 0;
    border-radius: 8px;
}}
QSlider::handle:horizontal:hover {{
    background: {p.accent};
}}

/* ---------------------------------------------------------------------
   Scrolling
   --------------------------------------------------------------------- */
QScrollArea {{
    background: transparent;
    border: none;
}}
QScrollArea > QWidget > QWidget {{
    background: transparent;
}}
#ScrollContent {{
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: {scrollbar}px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {p.scrollbar};
    min-height: {tokens.COMPONENT_SIZES['scrollbar_min']}px;
    border-radius: 4px;
}}
QScrollBar::handle:vertical:hover {{
    background: {p.scrollbar_hover};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: {scrollbar}px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: {p.scrollbar};
    min-width: {tokens.COMPONENT_SIZES['scrollbar_min']}px;
    border-radius: 4px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0;
}}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: transparent;
}}

/* ---------------------------------------------------------------------
   Sidebar & navigation
   --------------------------------------------------------------------- */
#Sidebar {{
    background-color: {p.bg_elevated};
    border-right: 1px solid {p.border};
}}
#SidebarFooter {{
    border-top: 1px solid {p.divider};
}}
#NavItem {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {radius('md')};
    padding: 0 {space('md')};
    color: {p.text_secondary};
    font-size: {font('sm')};
    text-align: left;
}}
#NavItem:hover {{
    background-color: {p.surface_hover};
    color: {p.text_primary};
}}
#NavItem:checked {{
    background-color: {p.accent_soft};
    border-color: {p.border_accent};
    color: {p.text_primary};
    font-weight: 600;
}}
#NavItem[compact="true"] {{
    padding: 0;
    text-align: center;
}}
#NavItem:checked[compact="true"] {{
    background-color: {p.accent_soft};
}}
#SettingsRow {{
    border-bottom: 1px solid {p.divider};
}}
#SettingRowTitle {{
    font-size: {font('sm')};
    font-weight: 500;
    color: {p.text_primary};
}}
#SettingRowDescription {{
    font-size: {font('xs')};
    color: {p.text_muted};
}}
#ConversationItem {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {radius('md')};
}}
#ConversationItem:hover {{
    background-color: {p.surface_hover};
}}
#ConversationItem[active="true"] {{
    background-color: {p.surface_active};
    border-color: {p.border};
}}
#ConversationTitle {{
    font-size: {font('sm')};
    font-weight: 500;
    color: {p.text_primary};
}}
#ConversationTitle[active="true"] {{
    color: {p.accent};
}}
#ConversationMeta {{
    font-size: {font('xs')};
    color: {p.text_muted};
}}
#ConversationEmpty {{
    color: {p.text_muted};
    font-size: {font('sm')};
    padding: {space('lg')} {space('sm')};
}}

/* ---------------------------------------------------------------------
   Chat
   --------------------------------------------------------------------- */
#ChatHeader {{
    background-color: {p.bg_elevated};
    border-bottom: 1px solid {p.border};
}}
#MessageScroll {{
    background: transparent;
    border: none;
}}
#ComposerArea {{
    background-color: {p.bg};
    border-top: 1px solid {p.divider};
}}
#UserBubble {{
    background-color: {p.accent};
    border: 1px solid {p.accent_hover};
    border-radius: {radius('xl')};
}}
#AssistantBubble {{
    background-color: {p.surface};
    border: 1px solid {p.border};
    border-radius: {radius('xl')};
}}
#SystemBubble {{
    background-color: {p.surface_sunken};
    border: 1px dashed {p.border_strong};
    border-radius: {radius('md')};
}}
#ErrorBubble {{
    background-color: {p.error_soft};
    border: 1px solid {p.error};
    border-radius: {radius('xl')};
}}
#BubbleText {{
    background: transparent;
    font-size: {font('base')};
    color: {p.text_primary};
}}
#BubbleText[role="user"] {{
    color: {p.accent_text};
}}
#BubbleText[role="assistant"] {{
    color: {p.text_primary};
}}
#BubbleMeta {{
    color: {p.text_muted};
    font-size: {font('xs')};
    background: transparent;
}}
#UserMeta {{
    color: {p.text_muted};
    font-size: {font('xs')};
}}
#BubbleMeta {{
    color: {p.text_muted};
    font-size: {font('xs')};
    background: transparent;
}}
#UserAvatar {{
    background-color: {p.surface_active};
    color: {p.text_secondary};
    border: 1px solid {p.border};
    border-radius: {radius('pill')};
    font-size: {font('xs')};
    font-weight: 600;
}}
#AssistantAvatar {{
    background-color: {p.accent_soft};
    color: {p.accent};
    border: 1px solid {p.border_accent};
    border-radius: {radius('pill')};
    font-size: {font('sm')};
    font-weight: 700;
}}
#TypingText {{
    color: {p.text_muted};
    font-size: {font('xs')};
}}
#ChatEmptyTitle {{
    font-size: {font('xl')};
    font-weight: 600;
    color: {p.text_primary};
}}
#ChatEmptyBody {{
    font-size: {font('base')};
    color: {p.text_secondary};
}}
#ChatEmptyMonogram {{
    color: {p.accent};
    font-size: {font('3xl')};
    font-weight: 700;
}}
#ChatEmptyBadge {{
    background-color: {p.accent_soft};
    color: {p.accent};
    border: 1px solid {p.border_accent};
    border-radius: {radius('pill')};
    padding: 3px 10px;
    font-size: {font('xs')};
    font-weight: 600;
}}
#DocumentChip {{
    background-color: {p.info_soft};
    border: 1px solid {p.info};
    border-radius: {radius('pill')};
    color: {p.info};
    padding: 2px 10px;
    font-size: {font('xs')};
}}

/* ---------------------------------------------------------------------
   Cards, panels and structure
   --------------------------------------------------------------------- */
#Card {{
    background-color: {p.surface};
    border: 1px solid {p.border};
    border-radius: {radius('xl')};
}}
#Card[interactive="true"]:hover {{
    border-color: {p.border_strong};
    background-color: {p.surface_hover};
}}
#MetricCard {{
    background-color: {p.surface};
    border: 1px solid {p.border};
    border-radius: {radius('xl')};
}}
#MetricValue {{
    font-size: {font('2xl')};
    font-weight: 600;
    color: {p.text_primary};
}}
#MetricLabel {{
    font-size: {font('sm')};
    font-weight: 500;
    color: {p.text_secondary};
}}
#MetricFootnote {{
    font-size: {font('xs')};
    color: {p.text_muted};
}}
#IconTile {{
    background-color: {p.accent_soft};
    border: 1px solid {p.border_accent};
    border-radius: {radius('md')};
}}
#IconTile[ tone="success" ] {{
    background-color: {p.success_soft};
    border-color: {p.success};
}}
#IconTile[ tone="info" ] {{
    background-color: {p.info_soft};
    border-color: {p.info};
}}
#IconTile[ tone="warning" ] {{
    background-color: {p.warning_soft};
    border-color: {p.warning};
}}
#Divider {{
    background-color: {p.divider};
    border: none;
    min-height: 1px;
    max-height: 1px;
}}
#VerticalDivider {{
    background-color: {p.divider};
    border: none;
    min-width: 1px;
    max-width: 1px;
}}
#DialogCard {{
    background-color: {p.surface};
    border: 1px solid {p.border_strong};
    border-radius: {radius('2xl')};
}}
#DialogTitle {{
    font-size: {font('lg')};
    font-weight: 600;
    color: {p.text_primary};
}}
#DialogBody {{
    font-size: {font('base')};
    color: {p.text_secondary};
}}
#DialogIconTile {{
    background-color: {p.accent_soft};
    border: 1px solid {p.border_accent};
    border-radius: {radius('lg')};
}}
#CardHeader {{
    border-bottom: 1px solid {p.divider};
}}
#SettingsRow {{
    border-bottom: 1px solid {p.divider};
}}
#MemoryRow {{
    background-color: {p.surface_sunken};
    border: 1px solid {p.border};
    border-radius: {radius('md')};
}}
#DocumentRow {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {radius('md')};
}}
#DocumentRow:hover {{
    background-color: {p.surface_hover};
}}
#DocumentRow[active="true"] {{
    background-color: {p.surface_active};
    border-color: {p.border};
}}
#SearchResult {{
    background-color: {p.surface_sunken};
    border: 1px solid {p.border};
    border-radius: {radius('md')};
}}
#SearchSnippet {{
    color: {p.text_secondary};
    font-size: {font('sm')};
}}
#SummaryBox {{
    background-color: {p.accent_soft};
    border: 1px solid {p.border_accent};
    border-radius: {radius('lg')};
}}
#SummaryText {{
    color: {p.text_primary};
    font-size: {font('sm')};
}}
#EmptyState {{
    background: transparent;
}}
#EmptyStateTitle {{
    font-size: {font('lg')};
    font-weight: 600;
    color: {p.text_primary};
}}
#EmptyStateBody {{
    font-size: {font('sm')};
    color: {p.text_secondary};
}}
#EmptyStateIcon {{
    background-color: {p.surface};
    border: 1px solid {p.border};
    border-radius: {radius('pill')};
}}

/* ---------------------------------------------------------------------
   Badges
   --------------------------------------------------------------------- */
#Badge {{
    background-color: {p.surface_active};
    color: {p.text_secondary};
    border-radius: {radius('pill')};
    padding: 2px 8px;
    font-size: {font('xs')};
    font-weight: 600;
}}
#Badge[tone="accent"] {{
    background-color: {p.accent_soft};
    color: {p.accent};
}}
#Badge[tone="success"] {{
    background-color: {p.success_soft};
    color: {p.success};
}}
#Badge[tone="warning"] {{
    background-color: {p.warning_soft};
    color: {p.warning};
}}
#Badge[tone="error"] {{
    background-color: {p.error_soft};
    color: {p.error};
}}
#Badge[tone="info"] {{
    background-color: {p.info_soft};
    color: {p.info};
}}

/* ---------------------------------------------------------------------
   Progress & loading
   --------------------------------------------------------------------- */
QProgressBar#Meter {{
    background-color: {p.surface_active};
    border: none;
    border-radius: 3px;
    min-height: 6px;
    max-height: 6px;
    text-align: center;
    color: transparent;
}}
QProgressBar#Meter::chunk {{
    background-color: {p.accent};
    border-radius: 3px;
}}
QProgressBar#Meter[level="success"]::chunk {{
    background-color: {p.success};
}}
QProgressBar#Meter[level="warning"]::chunk {{
    background-color: {p.warning};
}}
QProgressBar#Meter[level="error"]::chunk {{
    background-color: {p.error};
}}

/* ---------------------------------------------------------------------
   Menus
   --------------------------------------------------------------------- */
QMenu {{
    background-color: {p.surface};
    border: 1px solid {p.border_strong};
    border-radius: {radius('md')};
    padding: {space('xs')};
}}
QMenu::item {{
    background-color: transparent;
    color: {p.text_primary};
    padding: 6px 22px 6px 12px;
    border-radius: {radius('sm')};
    font-size: {font('sm')};
}}
QMenu::item:selected {{
    background-color: {p.surface_hover};
}}
QMenu::item:disabled {{
    color: {p.text_muted};
}}
QMenu::separator {{
    height: 1px;
    background-color: {p.divider};
    margin: {space('xs')} {space('sm')};
}}

/* ---------------------------------------------------------------------
   Toasts & overlays
   --------------------------------------------------------------------- */
#Toast {{
    background-color: {p.surface};
    border: 1px solid {p.border_strong};
    border-radius: {radius('lg')};
}}
#Toast[tone="success"] {{
    border-color: {p.success};
}}
#Toast[tone="error"] {{
    border-color: {p.error};
}}
#ToastText {{
    color: {p.text_primary};
    font-size: {font('sm')};
}}
#KnowledgeBody {{
    color: {p.text_primary};
    font-size: {font('sm')};
}}
#KnowledgeList::item {{
    padding: {space('sm')} {space('md')};
    border-radius: {radius('sm')};
}}
#KnowledgeList::item:selected {{
    background-color: {p.accent_soft};
    color: {p.text_primary};
}}
#Toast[tone="success"] #ToastText {{
    color: {p.success};
}}
#Toast[tone="error"] #ToastText {{
    color: {p.error};
}}
#BusyOverlay {{
    background-color: {p.overlay};
}}

/* ---------------------------------------------------------------------
   Tables (used for keyword chips and lists)
   --------------------------------------------------------------------- */
QListWidget {{
    background: transparent;
    border: none;
    outline: none;
}}
QListWidget::item {{
    border-radius: {radius('md')};
    padding: {space('xs')};
}}
QListWidget::item:selected {{
    background-color: {p.surface_active};
    color: {p.text_primary};
}}

#PaletteList {{
    background-color: {p.surface};
    border: 1px solid {p.border};
    border-radius: {radius('md')};
    padding: {space('xs')};
}}
#PaletteList::item {{
    padding: {space('md')} {space('lg')};
    border-radius: {radius('sm')};
    color: {p.text_primary};
    font-size: {font('sm')};
}}
#PaletteList::item:hover {{
    background-color: {p.surface_hover};
}}
#PaletteList::item:selected {{
    background-color: {p.accent_soft};
    color: {p.text_primary};
}}

QSplitter::handle {{
    background-color: transparent;
}}
QSplitter::handle:hover {{
    background-color: {p.border};
}}

QFrame[frameShape="4"], QFrame[frameShape="5"] {{
    color: {p.divider};
}}

/* ---------------------------------------------------------------------
   Keyboard focus

   Controls with a transparent border or an accent-filled background get no
   visible change from the generic QPushButton:focus rule, so each one names
   its own ring here. This block sits last so it wins over the checked and
   hover states above.
   --------------------------------------------------------------------- */
#GhostButton:focus, #IconButton:focus, #NavItem:focus, #ChipButton:focus,
#SuggestionButton:focus, #ConversationItem:focus, #DocumentRow:focus {{
    border-color: {p.accent};
}}
#GhostButton:focus, #IconButton:focus, #NavItem:focus {{
    color: {p.text_primary};
}}
#MessageAction:focus {{
    border: 1px solid {p.accent};
    padding: 1px 5px;
    border-radius: {radius('xs')};
    background-color: {p.surface_hover};
    color: {p.text_primary};
}}
#SendButton:focus {{
    border-color: {p.secondary_accent};
}}
#LinkButton:focus {{
    color: {p.text_primary};
    text-decoration: underline;
}}
""".strip()


__all__ = ["build_stylesheet"]
