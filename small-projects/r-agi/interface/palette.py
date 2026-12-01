"""Universal command palette: actions, pages, commands, chats and knowledge."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QTimer, Qt
from PySide6.QtWidgets import QLabel, QListWidget, QListWidgetItem, QWidget

from design.components import BaseDialog, TextInput


@dataclass(slots=True)
class PaletteItem:
    """One searchable command-palette result."""

    kind: str
    title: str
    subtitle: str
    action: Callable[[], None]


class CommandPalette(BaseDialog):
    """Search across everything the application can do."""

    def __init__(
        self,
        parent: QWidget | None,
        items: Sequence[PaletteItem],
    ) -> None:
        super().__init__(
            parent,
            "Command palette",
            icon_name="search",
            width=560,
            tone="accent",
        )
        self._items = list(items)
        self._closing = False
        self.setWindowTitle("Command palette")

        self.search = TextInput(
            "Search commands, pages, topics and conversations…",
            self.card,
            clear_button=True,
        )
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._activate_current)
        self.search.installEventFilter(self)
        self.add_widget(self.search)

        self.results = QListWidget(self.card)
        self.results.setObjectName("PaletteList")
        self.results.setFixedHeight(330)
        self.results.setAlternatingRowColors(False)
        self.results.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.results.itemActivated.connect(lambda _item: self._activate_current())
        self.add_widget(self.results)

        hint = QLabel("Enter to open  ·  Esc to close  ·  Ctrl+K anytime", self.card)
        hint.setObjectName("HintLabel")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.content.addWidget(hint)

        self._filter("")

    def showEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().showEvent(event)
        self.search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search.selectAll()

    def eventFilter(self, watched: object, event: QEvent) -> bool:  # noqa: N802 (Qt API)
        if watched is self.search and event.type() == QEvent.Type.KeyPress:
            key = event.key()  # type: ignore[attr-defined]
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                self._focus_results()
                return True
        return super().eventFilter(watched, event)

    def _filter(self, text: str) -> None:
        terms = [term for term in text.lower().split() if term]
        self.results.clear()
        matches = 0
        for item in self._items:
            haystack = f"{item.title} {item.subtitle} {item.kind}".lower()
            if terms and not all(term in haystack for term in terms):
                continue
            row = QListWidgetItem(f"{item.title}   ·   {item.kind}")
            row.setToolTip(item.subtitle or item.title)
            row.setData(Qt.ItemDataRole.UserRole, item)
            self.results.addItem(row)
            matches += 1

        if not matches:
            empty = QListWidgetItem("No matches — try a command, topic or conversation")
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.results.addItem(empty)
        self.results.setCurrentRow(0)

    def _focus_results(self) -> None:
        if self.results.count() == 0:
            return
        self.results.setFocus(Qt.FocusReason.ShortcutFocusReason)
        if self.results.currentRow() < 0:
            self.results.setCurrentRow(0)

    def _activate_current(self) -> None:
        if self._closing:
            return
        current = self.results.currentItem()
        if current is None:
            return
        item = current.data(Qt.ItemDataRole.UserRole)
        if not isinstance(item, PaletteItem):
            return
        self._closing = True
        self.accept()
        QTimer.singleShot(0, item.action)


__all__ = ["CommandPalette", "PaletteItem"]
