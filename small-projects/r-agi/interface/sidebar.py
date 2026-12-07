"""Left navigation: brand, new chat, conversation search and pages."""

from __future__ import annotations

import logging
from datetime import datetime

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QAction, QFont, QFontMetrics
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.response_engine import format_clock, local_datetime
from database.database import Conversation
from design import icons, tokens
from design.components import (
    BrandHeader,
    IconButton,
    NavItem,
    PrimaryButton,
    ScrollArea,
    ScrollColumn,
    SearchField,
    SectionLabel,
)
from design.components.base import repolish
from design.richtext import plain_preview
from design.theme_manager import get_theme_manager

logger = logging.getLogger(__name__)

PAGES: tuple[tuple[str, str, str], ...] = (
    ("chat", "Chat", "message"),
    ("documents", "Documents", "book"),
    ("knowledge", "Knowledge", "list"),
    ("gaps", "Gaps", "alert"),
    ("code", "Code", "code"),
    ("diagnostics", "Diagnostics", "activity"),
    ("trash", "Trash", "trash"),
    ("settings", "Settings", "settings"),
)


class ElidedLabel(QLabel):
    """Label that ellipsises its text to the available width."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full_text = text
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self.setText(text)
        self.setToolTip(text)

    def set_full_text(self, text: str) -> None:
        self._full_text = text
        self.setToolTip(text)
        self._elide()

    def _elide(self) -> None:
        metrics = QFontMetrics(self.font())
        available = max(12, self.width() - 2)
        elided = metrics.elidedText(self._full_text, Qt.TextElideMode.ElideRight, available)
        super().setText(elided)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().resizeEvent(event)
        self._elide()


class ConversationRow(QFrame):
    """One conversation entry with hover actions and a context menu."""

    clicked = Signal(str)
    delete_requested = Signal(str)
    rename_requested = Signal(str)

    def __init__(
        self,
        conversation: Conversation,
        parent: QWidget | None = None,
        *,
        active: bool = False,
    ) -> None:
        super().__init__(parent)
        self.conversation = conversation
        self.setObjectName("ConversationItem")
        self.setProperty("active", "true" if active else "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(56)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        root = QHBoxLayout(self)
        root.setContentsMargins(
            tokens.SPACING["md"], tokens.SPACING["md"], tokens.SPACING["xs"], tokens.SPACING["md"]
        )
        root.setSpacing(tokens.SPACING["sm"])

        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(1)

        self.title_label = ElidedLabel(conversation.title or "Untitled conversation", self)
        self.title_label.setObjectName("ConversationTitle")
        self.title_label.setProperty("active", "true" if active else "false")
        title_font = QFont(self.title_label.font())
        title_font.setPixelSize(tokens.FONT_SIZES["sm"])
        title_font.setWeight(QFont.Weight.Medium)
        self.title_label.setFont(title_font)
        text_column.addWidget(self.title_label)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(tokens.SPACING["sm"])

        preview_text = plain_preview(conversation.preview, limit=46) if conversation.preview else "No messages yet"
        self.preview_label = ElidedLabel(preview_text, self)
        self.preview_label.setObjectName("ConversationMeta")
        meta_row.addWidget(self.preview_label, 1)

        self.time_label = QLabel(_relative_timestamp(conversation.updated_at), self)
        self.time_label.setObjectName("ConversationMeta")
        self.time_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        meta_row.addWidget(self.time_label, 0)
        text_column.addLayout(meta_row)

        root.addLayout(text_column, 1)

        self.delete_button = IconButton(
            "trash",
            self,
            tooltip="Move to Trash",
            size=24,
            icon_size=tokens.ICON_SIZES["xs"],
            role="muted",
        )
        self.delete_button.clicked.connect(lambda: self.delete_requested.emit(self.conversation.id))
        self.delete_button.hide()
        root.addWidget(self.delete_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self.refresh(conversation, active=active)

    def refresh(self, conversation: Conversation, *, active: bool) -> None:
        self.conversation = conversation
        self.title_label.set_full_text(conversation.title or "Untitled conversation")
        self.preview_label.set_full_text(
            plain_preview(conversation.preview, limit=46) if conversation.preview else "No messages yet"
        )
        self.time_label.setText(_relative_timestamp(conversation.updated_at))
        self.set_active(active)

    def set_active(self, active: bool) -> None:
        self.setProperty("active", "true" if active else "false")
        self.title_label.setProperty("active", "true" if active else "false")
        repolish(self)
        repolish(self.title_label)

    def enterEvent(self, event) -> None:  # noqa: N802 (Qt API)
        self.delete_button.show()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 (Qt API)
        self.delete_button.hide()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.conversation.id)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if event.button() == Qt.MouseButton.LeftButton:
            self.rename_requested.emit(self.conversation.id)
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:  # noqa: N802 (Qt API)
        menu = QMenu(self)
        rename = QAction(icons.icon("edit", get_theme_manager().palette.text_secondary, 16), "Rename", menu)
        delete = QAction(
            icons.icon("trash", get_theme_manager().palette.error, 16), "Move to Trash", menu
        )
        rename.triggered.connect(lambda: self.rename_requested.emit(self.conversation.id))
        delete.triggered.connect(lambda: self.delete_requested.emit(self.conversation.id))
        menu.addAction(rename)
        menu.addSeparator()
        menu.addAction(delete)
        menu.exec(event.globalPos())


def _relative_timestamp(value: str) -> str:
    parsed = local_datetime(value)
    if parsed is None:
        return ""
    now = datetime.now()
    if parsed.date() == now.date():
        return format_clock(value)
    if parsed.year == now.year:
        return parsed.strftime("%d %b")
    return parsed.strftime("%b %Y")


class Sidebar(QWidget):
    """Application navigation rail."""

    new_chat_requested = Signal()
    conversation_selected = Signal(str)
    conversation_deleted = Signal(str)
    conversation_renamed = Signal(str)
    page_selected = Signal(str)
    theme_toggle_requested = Signal()
    search_changed = Signal(str)
    collapse_toggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(tokens.LAYOUT["sidebar_width"])
        self._collapsed = False
        self._rows: list[ConversationRow] = []
        self._active_id: str | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(
            tokens.SPACING["lg"], tokens.SPACING["lg"], tokens.SPACING["lg"], tokens.SPACING["lg"]
        )
        root.setSpacing(tokens.SPACING["lg"])

        # Header -----------------------------------------------------------
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(tokens.SPACING["sm"])
        self.brand = BrandHeader(self)
        header.addWidget(self.brand, 1)
        self.collapse_button = IconButton(
            "panel-left",
            self,
            tooltip="Collapse sidebar  (Ctrl+B)",
            size=tokens.COMPONENT_SIZES["icon_button_sm"],
            icon_size=tokens.ICON_SIZES["sm"],
        )
        self.collapse_button.setCheckable(True)
        self.collapse_button.clicked.connect(self._toggle_collapse)
        header.addWidget(self.collapse_button, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(header)

        # New chat ---------------------------------------------------------
        self.new_chat_button = PrimaryButton(
            "  New chat",
            self,
            icon_name="plus",
            icon_role="inverse",
            size="md",
            full_width=True,
            tooltip="Start a new conversation  (Ctrl+N)",
        )
        self.new_chat_button.clicked.connect(self.new_chat_requested.emit)
        root.addWidget(self.new_chat_button)

        # Search -----------------------------------------------------------
        self.search_field = SearchField("Search conversations", self)
        self.search_field.text_changed.connect(self._queue_search)
        self.search_field.submitted.connect(lambda: self._queue_search(self.search_field.text()))
        root.addWidget(self.search_field)

        # Recent conversations --------------------------------------------
        self.recent_header = QWidget(self)
        recent_layout = QHBoxLayout(self.recent_header)
        recent_layout.setContentsMargins(0, 0, 0, 0)
        recent_layout.setSpacing(tokens.SPACING["sm"])
        recent_layout.addWidget(SectionLabel("Recent", self.recent_header), 1)
        self.count_label = QLabel("0", self.recent_header)
        self.count_label.setObjectName("MutedLabel")
        recent_layout.addWidget(self.count_label, 0)
        root.addWidget(self.recent_header)

        self.scroll = ScrollArea(self, object_name="ConversationScroll")
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.column = ScrollColumn(self, spacing="xs")
        self.column.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.scroll.setWidget(self.column)
        root.addWidget(self.scroll, 1)

        self.empty_label = QLabel("No conversations yet.", self)
        self.empty_label.setObjectName("ConversationEmpty")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setWordWrap(True)
        root.addWidget(self.empty_label)

        # Footer -----------------------------------------------------------
        footer = QFrame(self)
        footer.setObjectName("SidebarFooter")
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(0, tokens.SPACING["lg"], 0, 0)
        footer_layout.setSpacing(tokens.SPACING["xs"])

        self.nav_items: dict[str, NavItem] = {}
        for key, label, icon_name in PAGES:
            item = NavItem(label, icon_name, footer)
            item.clicked.connect(lambda _checked=False, page=key: self.page_selected.emit(page))
            footer_layout.addWidget(item)
            self.nav_items[key] = item

        footer_bottom = QHBoxLayout()
        footer_bottom.setContentsMargins(0, tokens.SPACING["sm"], 0, 0)
        footer_bottom.setSpacing(tokens.SPACING["sm"])
        self.theme_button = IconButton(
            "moon",
            footer,
            tooltip="Switch theme",
            size=tokens.COMPONENT_SIZES["icon_button_sm"],
            icon_size=tokens.ICON_SIZES["sm"],
        )
        self.theme_button.clicked.connect(self.theme_toggle_requested.emit)
        footer_bottom.addWidget(self.theme_button, 0, Qt.AlignmentFlag.AlignBottom)
        footer_bottom.addStretch(1)
        from config import APP_VERSION

        self.version_label = QLabel(f"v{APP_VERSION}", footer)
        self.version_label.setObjectName("HintLabel")
        footer_bottom.addWidget(self.version_label, 0, Qt.AlignmentFlag.AlignBottom)
        footer_layout.addLayout(footer_bottom)
        root.addWidget(footer)

        # State ------------------------------------------------------------
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(180)
        self._search_timer.timeout.connect(lambda: self.search_changed.emit(self.search_field.text()))

        get_theme_manager().theme_changed.connect(self._apply_theme)
        self._apply_theme()
        self.set_active_page("chat")

    @property
    def collapsed(self) -> bool:
        return self._collapsed

    # -- conversations ----------------------------------------------------
    def set_conversations(
        self,
        conversations: list[Conversation],
        active_id: str | None,
        *,
        query: str = "",
    ) -> None:
        self._active_id = active_id
        self.column.clear()
        self._rows = []
        for conversation in conversations:
            row = ConversationRow(conversation, self.column, active=conversation.id == active_id)
            row.clicked.connect(self.conversation_selected.emit)
            row.delete_requested.connect(self.conversation_deleted.emit)
            row.rename_requested.connect(self.conversation_renamed.emit)
            self.column.add(row)
            self._rows.append(row)
        self.column.add_stretch()

        self.count_label.setText(str(len(conversations)))
        has_conversations = bool(conversations)
        self.scroll.setVisible(has_conversations and not self._collapsed)
        self.empty_label.setVisible(not has_conversations and not self._collapsed)
        if not has_conversations:
            self.empty_label.setText(
                "No conversations match that search." if query else "No conversations yet."
            )

    def set_active_conversation(self, conversation_id: str | None) -> None:
        self._active_id = conversation_id
        for row in self._rows:
            row.set_active(row.conversation.id == conversation_id)

    def conversation_ids(self) -> list[str]:
        return [row.conversation.id for row in self._rows]

    def refresh_conversation(self, conversation: Conversation) -> None:
        for row in self._rows:
            if row.conversation.id == conversation.id:
                row.refresh(conversation, active=conversation.id == self._active_id)
                break

    # -- navigation -------------------------------------------------------
    def set_active_page(self, page: str) -> None:
        for name, item in self.nav_items.items():
            item.blockSignals(True)
            item.setChecked(name == page)
            item.blockSignals(False)
            item._apply_theme()  # type: ignore[attr-defined]

    def focus_search(self) -> None:
        if self._collapsed:
            self._toggle_collapse(False)
        self.search_field.focus_edit()

    def clear_search(self) -> None:
        self.search_field.clear()

    # -- chrome -----------------------------------------------------------
    def _toggle_collapse(self, checked: bool | None = None) -> None:
        target = bool(checked) if checked is not None else not self._collapsed
        self.set_collapsed(target)

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = collapsed
        self.setFixedWidth(
            tokens.LAYOUT["sidebar_collapsed"] if collapsed else tokens.LAYOUT["sidebar_width"]
        )
        self.brand.set_compact(collapsed)
        self.new_chat_button.setText("" if collapsed else "  New chat")
        self.new_chat_button.setToolTip("New conversation  (Ctrl+N)")
        if collapsed:
            self.new_chat_button.setIconSize(self.new_chat_button.iconSize())
        self.search_field.setVisible(not collapsed)
        self.recent_header.setVisible(not collapsed)
        self.scroll.setVisible(not collapsed and bool(self._rows))
        self.empty_label.setVisible(not collapsed and not self._rows)
        self.version_label.setVisible(not collapsed)
        for item in self.nav_items.values():
            item.set_compact(collapsed)
        self.collapse_button.blockSignals(True)
        self.collapse_button.setChecked(collapsed)
        self.collapse_button.blockSignals(False)
        self.collapse_button.set_icon(
            "panel-right" if collapsed else "panel-left",
            role="accent" if collapsed else "secondary",
        )
        self.collapse_button.setToolTip("Expand sidebar  (Ctrl+B)" if collapsed else "Collapse sidebar  (Ctrl+B)")
        self.layout().setContentsMargins(
            tokens.SPACING["md"] if collapsed else tokens.SPACING["lg"],
            tokens.SPACING["lg"],
            tokens.SPACING["md"] if collapsed else tokens.SPACING["lg"],
            tokens.SPACING["lg"],
        )
        self.collapse_toggled.emit(collapsed)

    def _apply_theme(self, *_args: object) -> None:
        palette = get_theme_manager().palette
        if palette.is_dark:
            self.theme_button.set_icon("sun", role="secondary")
            self.theme_button.setToolTip("Switch to light theme")
        else:
            self.theme_button.set_icon("moon", role="secondary")
            self.theme_button.setToolTip("Switch to dark theme")

    def _queue_search(self, text: str) -> None:
        self._search_timer.start()


__all__ = ["Sidebar", "ConversationRow"]
