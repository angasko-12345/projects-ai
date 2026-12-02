"""Button family for R-AGI.

All buttons take their colours, radii and sizes from the design tokens through
object names consumed by the generated stylesheet.
"""

from __future__ import annotations

from typing import Literal

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QPushButton, QSizePolicy, QWidget

from design import icons, tokens
from design.components.base import repolish
from design.theme_manager import get_theme_manager

ButtonRole = Literal[
    "primary",
    "secondary",
    "ghost",
    "danger",
    "danger-ghost",
    "link",
    "chip",
    "suggestion",
]

_ROLE_NAMES: dict[str, str] = {
    "primary": "PrimaryButton",
    "secondary": "SecondaryButton",
    "ghost": "GhostButton",
    "danger": "DangerButton",
    "danger-ghost": "DangerGhostButton",
    "link": "LinkButton",
    "chip": "ChipButton",
    "suggestion": "SuggestionButton",
}

_DEFAULT_ICON_ROLE: dict[str, str] = {
    "primary": "inverse",
    "danger": "error",
    "danger-ghost": "error",
    "link": "accent",
    "ghost": "secondary",
    "secondary": "secondary",
    "chip": "secondary",
    "suggestion": "secondary",
}


class BaseButton(QPushButton):
    """Theme-aware push button with an optional tinted icon."""

    def __init__(
        self,
        text: str = "",
        parent: QWidget | None = None,
        *,
        role: ButtonRole = "secondary",
        icon_name: str | None = None,
        icon_role: str | None = None,
        icon_size: int = tokens.ICON_SIZES["md"],
        size: str = "md",
        checkable: bool = False,
        tooltip: str | None = None,
        full_width: bool = False,
    ) -> None:
        super().__init__(text, parent)
        self._role = role
        self._icon_name = icon_name
        self._icon_role = icon_role or _DEFAULT_ICON_ROLE.get(role, "secondary")
        self._icon_size = icon_size
        self._checked_icon_role = "accent"

        self.setObjectName(_ROLE_NAMES.get(role, "SecondaryButton"))
        self.setCheckable(checkable)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(icon_size, icon_size))

        if role not in {"link", "chip", "suggestion"}:
            height_key = {"sm": "button_sm", "md": "button_md", "lg": "button_lg"}.get(
                size, "button_md"
            )
            self.setFixedHeight(tokens.COMPONENT_SIZES[height_key])
        elif role == "chip":
            self.setFixedHeight(tokens.COMPONENT_SIZES["button_sm"] + 2)

        if full_width:
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        else:
            self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

        if tooltip:
            self.setToolTip(tooltip)

        theme = get_theme_manager()
        theme.theme_changed.connect(self._apply_theme)
        self.toggled.connect(lambda _checked: self._apply_icon())
        self._apply_icon()

    # -- icons ------------------------------------------------------------
    def set_icon(self, name: str | None, role: str | None = None) -> None:
        self._icon_name = name
        if role is not None:
            self._icon_role = role
        self._apply_icon()

    def _apply_icon(self) -> None:
        if not self._icon_name:
            return
        role = self._icon_role
        if self.isCheckable() and self.isChecked():
            role = self._checked_icon_role
        color = get_theme_manager().icon_color(role)
        self.setIcon(icons.icon(self._icon_name, color, self._icon_size))

    def _apply_theme(self, *_args: object) -> None:
        self._apply_icon()


class PrimaryButton(BaseButton):
    def __init__(self, text: str = "", parent: QWidget | None = None, **kwargs: object) -> None:
        kwargs.setdefault("role", "primary")
        super().__init__(text, parent, **kwargs)  # type: ignore[arg-type]


class SecondaryButton(BaseButton):
    def __init__(self, text: str = "", parent: QWidget | None = None, **kwargs: object) -> None:
        kwargs.setdefault("role", "secondary")
        super().__init__(text, parent, **kwargs)  # type: ignore[arg-type]


class GhostButton(BaseButton):
    def __init__(self, text: str = "", parent: QWidget | None = None, **kwargs: object) -> None:
        kwargs.setdefault("role", "ghost")
        super().__init__(text, parent, **kwargs)  # type: ignore[arg-type]


class DangerButton(BaseButton):
    def __init__(self, text: str = "", parent: QWidget | None = None, **kwargs: object) -> None:
        kwargs.setdefault("role", "danger")
        super().__init__(text, parent, **kwargs)  # type: ignore[arg-type]


class DangerGhostButton(BaseButton):
    def __init__(self, text: str = "", parent: QWidget | None = None, **kwargs: object) -> None:
        kwargs.setdefault("role", "danger-ghost")
        super().__init__(text, parent, **kwargs)  # type: ignore[arg-type]


class LinkButton(BaseButton):
    def __init__(self, text: str = "", parent: QWidget | None = None, **kwargs: object) -> None:
        kwargs.setdefault("role", "link")
        super().__init__(text, parent, **kwargs)  # type: ignore[arg-type]


class ChipButton(BaseButton):
    def __init__(self, text: str = "", parent: QWidget | None = None, **kwargs: object) -> None:
        kwargs.setdefault("role", "chip")
        super().__init__(text, parent, **kwargs)  # type: ignore[arg-type]


class IconButton(QPushButton):
    """Square icon-only button with a themed hover/checked state."""

    def __init__(
        self,
        icon_name: str,
        parent: QWidget | None = None,
        *,
        tooltip: str | None = None,
        size: int = tokens.COMPONENT_SIZES["icon_button"],
        icon_size: int = tokens.ICON_SIZES["md"],
        role: str = "secondary",
        checkable: bool = False,
        active: bool = False,
    ) -> None:
        super().__init__("", parent)
        self._icon_name = icon_name
        self._icon_role = role
        self._icon_size = icon_size
        self.setObjectName("IconButton")
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(icon_size, icon_size))
        self.setCheckable(checkable)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setProperty("active", "true" if active else "false")
        if tooltip:
            self.setToolTip(tooltip)

        get_theme_manager().theme_changed.connect(self._apply_theme)
        self.toggled.connect(lambda _checked: self._apply_icon())
        self._apply_icon()

    def set_icon(self, name: str, role: str | None = None) -> None:
        self._icon_name = name
        if role is not None:
            self._icon_role = role
        self._apply_icon()

    def set_active(self, active: bool) -> None:
        self.setProperty("active", "true" if active else "false")
        self._apply_icon()
        repolish(self)

    def _apply_icon(self) -> None:
        role = self._icon_role
        if self.isChecked():
            role = "accent"
        color = get_theme_manager().icon_color(role)
        self.setIcon(icons.icon(self._icon_name, color, self._icon_size))

    def _apply_theme(self, *_args: object) -> None:
        self._apply_icon()


class SendButton(IconButton):
    """Accent circular send action inside the composer."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        size: int = tokens.COMPONENT_SIZES["icon_button"],
        icon_size: int = tokens.ICON_SIZES["md"],
    ) -> None:
        super().__init__(
            "arrow-up",
            parent,
            tooltip="Send message  (Enter)",
            size=size,
            icon_size=icon_size,
            role="inverse",
        )
        self.setObjectName("SendButton")
        self.setEnabled(False)
        self._apply_icon()


__all__ = [
    "BaseButton",
    "PrimaryButton",
    "SecondaryButton",
    "GhostButton",
    "DangerButton",
    "DangerGhostButton",
    "LinkButton",
    "ChipButton",
    "IconButton",
    "SendButton",
    "ButtonRole",
]
