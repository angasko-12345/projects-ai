"""Trash page: soft-deleted conversations until they are restored or purged.

Moving a conversation to trash only stamps ``deleted_at`` (see
``Database.delete_conversation``); nothing here is erased until the user
confirms a purge. The web client has the same view over the same rows.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from core.response_engine import format_clock, format_date
from database.database import Conversation, Database
from design import tokens
from design.components import (
    Badge,
    Card,
    ConfirmDialog,
    DangerGhostButton,
    EmptyState,
    PageHeader,
    ScrollArea,
    ScrollColumn,
    SecondaryButton,
)
from design.richtext import plain_preview


#: Rows the page asks for. ``Database`` has no trash count, so when this many
#: come back the badge says "100+" rather than pretending it is the total.
_TRASH_PAGE_LIMIT = 100


def _display_title(conversation: Conversation) -> str:
    return conversation.title or "Untitled conversation"


class TrashRow(QFrame):
    """One trashed conversation, with its restore and purge actions."""

    restore_requested = Signal(str)
    purge_requested = Signal(str)

    def __init__(self, conversation: Conversation, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DocumentRow")
        self.conversation = conversation

        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            tokens.SPACING["md"],
            tokens.SPACING["sm"],
            tokens.SPACING["md"],
            tokens.SPACING["sm"],
        )
        layout.setSpacing(tokens.SPACING["xxs"])

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(tokens.SPACING["sm"])
        title = QLabel(_display_title(conversation), self)
        title.setWordWrap(True)
        title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.title_label = title
        top.addWidget(title, 1)
        restore_button = SecondaryButton("Restore", self, size="sm")
        restore_button.clicked.connect(lambda: self.restore_requested.emit(conversation.id))
        top.addWidget(restore_button, 0, Qt.AlignmentFlag.AlignTop)
        purge_button = DangerGhostButton("Delete permanently", self, size="sm", icon_name="trash")
        purge_button.clicked.connect(lambda: self.purge_requested.emit(conversation.id))
        top.addWidget(purge_button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)

        if conversation.preview:
            preview = QLabel(plain_preview(conversation.preview, limit=160), self)
            preview.setObjectName("ConversationMeta")
            preview.setWordWrap(True)
            layout.addWidget(preview)

        moved = format_date(conversation.deleted_at) or conversation.deleted_at[:10]
        clock = format_clock(conversation.deleted_at)
        meta_text = (
            f"{conversation.message_count} "
            f"{'message' if conversation.message_count == 1 else 'messages'}"
        )
        if moved:
            meta_text += f" · Moved to Trash {moved}"
            if clock:
                meta_text += f" {clock}"
        meta = QLabel(meta_text, self)
        meta.setObjectName("HintLabel")
        layout.addWidget(meta)


class TrashPage(QWidget):
    """Every conversation in the trash, most recently moved first."""

    restored = Signal(str)

    def __init__(self, database: Database, toasts, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = database
        self.toasts = toasts
        self.rows: list[TrashRow] = []
        self._total = 0
        self._capped = False

        root = QVBoxLayout(self)
        root.setContentsMargins(
            tokens.SPACING["4xl"],
            tokens.SPACING["3xl"],
            tokens.SPACING["4xl"],
            tokens.SPACING["3xl"],
        )
        root.setSpacing(tokens.SPACING["xl"])

        self.header = PageHeader(
            "Trash",
            "Conversations moved to trash. Restore one, or delete it permanently.",
            self,
        )
        self.count_badge = Badge("0", self.header, tone="accent")
        self.header.add_action(self.count_badge)
        self.empty_button = DangerGhostButton(
            "Empty Trash", self.header, icon_name="trash", size="sm"
        )
        self.empty_button.clicked.connect(self._empty_trash)
        self.header.add_action(self.empty_button)
        root.addWidget(self.header)

        card = Card(self, padding="lg", spacing="md")
        self.scroll = ScrollArea(card, object_name="TrashScroll")
        self.column = ScrollColumn(self.scroll, spacing="xs")
        self.scroll.setWidget(self.column)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        card.add(self.scroll, 1)

        self.empty = EmptyState(
            "trash",
            "Trash is empty.",
            "Conversations you move to trash appear here. You can restore them "
            "until you delete them permanently.",
            card,
            compact=True,
        )
        card.add(self.empty, 1)
        root.addWidget(card, 1)

        self.refresh()

    def refresh(self) -> None:
        """Rebuild the rows from the database (the page is opened, not live)."""

        conversations = self.db.trash_conversations(limit=_TRASH_PAGE_LIMIT)
        self._total = len(conversations)
        self._capped = len(conversations) >= _TRASH_PAGE_LIMIT

        self.column.clear()
        self.rows = []
        for conversation in conversations:
            row = TrashRow(conversation, self.column)
            row.restore_requested.connect(self._restore)
            row.purge_requested.connect(self._purge)
            self.column.add(row)
            self.rows.append(row)
        self.column.add_stretch()

        self.count_badge.setText(
            f"{self._total}+" if self._capped else str(self._total)
        )
        self.empty_button.setEnabled(self._total > 0)
        self.empty.setVisible(not conversations)
        self.scroll.setVisible(bool(conversations))

    @property
    def total(self) -> int:
        return self._total

    def _restore(self, conversation_id: str) -> None:
        conversation = self._find(conversation_id)
        if conversation is None:
            self.refresh()
            return
        if self.db.restore_conversation(conversation_id):
            self.toasts.success(f"Restored {_display_title(conversation)}.")
            self.restored.emit(conversation_id)
        self.refresh()

    def _purge(self, conversation_id: str) -> None:
        conversation = self._find(conversation_id)
        if conversation is None:
            self.refresh()
            return
        confirmed = ConfirmDialog.ask(
            self,
            "Delete permanently?",
            f"“{_display_title(conversation)}” and its messages will be "
            "permanently deleted. This cannot be undone.",
            confirm_text="Delete permanently",
        )
        if not confirmed:
            return
        if self.db.purge_conversation(conversation_id):
            self.toasts.success(f"Permanently deleted {_display_title(conversation)}.")
        self.refresh()

    def _empty_trash(self) -> None:
        if self._total == 0:
            return
        confirmed = ConfirmDialog.ask(
            self,
            "Empty Trash?",
            f"Empty Trash permanently deletes all trashed conversations "
            f"({self._total} shown here). This cannot be undone.",
            confirm_text="Empty Trash",
        )
        if not confirmed:
            return
        removed = self.db.empty_trash()
        self.toasts.success(
            f"Permanently deleted {removed} trashed "
            f"{'conversation' if removed == 1 else 'conversations'}."
        )
        self.refresh()

    def _find(self, conversation_id: str) -> Conversation | None:
        for row in self.rows:
            if row.conversation.id == conversation_id:
                return row.conversation
        return None


__all__ = ["TrashPage", "TrashRow"]
