"""Gaps page: questions no rule answered, kept locally for curation.

The web client has had this view since schema v3. This page reads the same
``GapStore`` the router writes to, so both clients show one queue.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from core.brain import Brain
from core.gaps import GapGroup
from design import tokens
from design.components import (
    Badge,
    Card,
    ConfirmDialog,
    EmptyState,
    GhostButton,
    PageHeader,
    ScrollArea,
    ScrollColumn,
)


class GapRow(QFrame):
    """One refused question, with how often it was asked and what was offered."""

    def __init__(self, group: GapGroup, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DocumentRow")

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
        question = QLabel(group.question, self)
        question.setWordWrap(True)
        question.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.question_label = question
        top.addWidget(question, 1)
        count = QLabel(f"×{group.count}", self)
        count.setObjectName("ConversationMeta")
        top.addWidget(count, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)

        if group.nearest:
            nearest = QLabel(f"Closest topics offered: {group.nearest}", self)
            nearest.setObjectName("ConversationMeta")
            nearest.setWordWrap(True)
            layout.addWidget(nearest)

        if group.last_seen:
            seen = QLabel(f"Last seen {group.last_seen}", self)
            seen.setObjectName("HintLabel")
            layout.addWidget(seen)


class GapsPage(QWidget):
    """Every refusal in this database, most frequent first."""

    def __init__(self, brain: Brain, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.brain = brain
        self.rows: list[GapRow] = []
        self._total = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(
            tokens.SPACING["4xl"],
            tokens.SPACING["3xl"],
            tokens.SPACING["4xl"],
            tokens.SPACING["3xl"],
        )
        root.setSpacing(tokens.SPACING["xl"])

        self.header = PageHeader(
            "Gaps",
            "Questions no rule answered. They stay on this machine, and clearing "
            "them deletes every row.",
            self,
        )
        self.count_badge = Badge("0", self.header, tone="accent")
        self.header.add_action(self.count_badge)
        self.clear_button = GhostButton(
            "Clear all", self.header, icon_name="trash", size="sm"
        )
        self.clear_button.clicked.connect(self._clear)
        self.header.add_action(self.clear_button)
        root.addWidget(self.header)

        card = Card(self, padding="lg", spacing="md")
        self.scroll = ScrollArea(card, object_name="GapScroll")
        self.column = ScrollColumn(self.scroll, spacing="xs")
        self.scroll.setWidget(self.column)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        card.add(self.scroll, 1)

        self.empty = EmptyState(
            "alert",
            "Nothing has been refused in this database.",
            "Ask something the rule library does not cover and it will appear here, "
            "with the nearest topics it offered.",
            card,
            compact=True,
        )
        card.add(self.empty, 1)
        root.addWidget(card, 1)

        self.refresh()

    def refresh(self) -> None:
        """Rebuild the rows from the store (the page is opened, not live)."""

        groups = self.brain.services.gaps.groups()
        # The list shows the 50 most frequent groups; the badge counts every
        # recorded refusal (the store's own total, not the shown rows).
        self._total = self.brain.services.gaps.total()

        self.column.clear()
        self.rows = []
        for group in groups:
            row = GapRow(group, self.column)
            self.column.add(row)
            self.rows.append(row)
        self.column.add_stretch()

        self.count_badge.setText(str(self._total))
        self.clear_button.setEnabled(self._total > 0)
        self.empty.setVisible(not groups)
        self.scroll.setVisible(bool(groups))

    @property
    def total(self) -> int:
        return self._total

    def _clear(self) -> None:
        if self._total == 0:
            return
        confirmed = ConfirmDialog.ask(
            self,
            "Clear recorded gaps?",
            f"{self._total} refused question{'s' if self._total != 1 else ''} will be "
            "deleted. Every other row is untouched.",
            confirm_text="Clear",
        )
        if not confirmed:
            return
        self.brain.services.gaps.clear()
        self.refresh()


__all__ = ["GapsPage"]
