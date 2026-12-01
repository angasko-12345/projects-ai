"""R-AGI design system: tokens, theming, icons and reusable components.

Every visual value in the interface comes from :mod:`design.tokens`. Components
never invent colours, spacing or type sizes locally.
"""

from design.theme_manager import ThemeManager, get_theme_manager

__all__ = ["ThemeManager", "get_theme_manager"]
