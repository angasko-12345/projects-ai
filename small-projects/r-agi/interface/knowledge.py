"""Knowledge page: browse the curated offline library."""

from __future__ import annotations

import re

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

import config
from design import tokens
from design.components import (
    Badge,
    Card,
    Divider,
    PageHeader,
    PrimaryButton,
    SearchField,
)
from database.database import Database
from engines.knowledge import KnowledgeEngine, KnowledgeEntry
from engines.knowledge_graph import KnowledgeGraph
from engines.knowledge_packs import PackError, import_pack, pack_digest


class KnowledgePage(QWidget):
    """Searchable library with a readable preview for each topic."""

    ask_requested = Signal(str)

    def __init__(
        self,
        knowledge: KnowledgeEngine,
        parent: QWidget | None = None,
        graph: KnowledgeGraph | None = None,
        database: Database | None = None,
        reload_callback: Callable[[], KnowledgeEngine] | None = None,
    ) -> None:
        super().__init__(parent)
        self.knowledge = knowledge
        #: Schema-v2 stores. Absent means the maintenance card stays hidden, which
        #: is what an offscreen construction with no database should do.
        self.database = database
        self.reload_callback = reload_callback
        #: Curated typed relationships. Lexical neighbours are a separate, clearly
        #: labelled browsing aid (see `_show_entry`).
        self.graph = graph if graph is not None else KnowledgeGraph()
        self._entries = sorted(knowledge.entries, key=lambda entry: entry.title.lower())
        self._titles = {entry.key: entry.title for entry in self._entries}
        self._active: KnowledgeEntry | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(
            tokens.SPACING["4xl"],
            tokens.SPACING["3xl"],
            tokens.SPACING["4xl"],
            tokens.SPACING["3xl"],
        )
        root.setSpacing(tokens.SPACING["xl"])

        header = PageHeader(
            "Knowledge",
            f"{knowledge.count()} hand-written topics across science, geography, history, "
            "technology, mathematics, culture and everyday life. Everything is local, "
            "curated and available with or without a network.",
            self,
        )
        self.count_badge = Badge(str(knowledge.count()), header, tone="accent")
        header.add_action(self.count_badge)
        root.addWidget(header)

        content = QHBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(tokens.SPACING["xl"])
        content.addWidget(self._build_index(), 0)
        content.addWidget(self._build_detail(), 1)
        root.addLayout(content, 1)

        self._populate()
        if self.index.count():
            self.index.setCurrentRow(0)
        self._refresh_maintenance()

    # -- composition ------------------------------------------------------
    def _build_index(self) -> QWidget:
        card = Card(self, padding="lg", spacing="md")
        card.setFixedWidth(330)

        self.search = SearchField("Search topics, tags or keywords…", card)
        self.search.text_changed.connect(self._filter)
        card.add(self.search)

        self.index = QListWidget(card)
        self.index.setObjectName("KnowledgeList")
        self.index.setAlternatingRowColors(False)
        self.index.currentRowChanged.connect(self._selection_changed)
        card.add(self.index, 1)

        self.index_hint = QLabel("Select a topic to read it here.", card)
        self.index_hint.setObjectName("HintLabel")
        card.add(self.index_hint)
        return card

    def _build_detail(self) -> QWidget:
        card = Card(self, padding="xl", spacing="lg")
        self.detail_card = card

        heading = QHBoxLayout()
        heading.setContentsMargins(0, 0, 0, 0)
        heading.setSpacing(tokens.SPACING["md"])

        title_column = QVBoxLayout()
        title_column.setContentsMargins(0, 0, 0, 0)
        title_column.setSpacing(tokens.SPACING["xxs"])
        self.title_label = QLabel("Select a topic", card)
        self.title_label.setObjectName("CardTitle")
        self.title_label.setWordWrap(True)
        title_column.addWidget(self.title_label)

        self.tags_label = QLabel("", card)
        self.tags_label.setObjectName("MutedLabel")
        self.tags_label.setWordWrap(True)
        title_column.addWidget(self.tags_label)
        heading.addLayout(title_column, 1)

        self.ask_button = PrimaryButton("Ask about this", card, icon_name="message", size="sm")
        self.ask_button.clicked.connect(self._ask_active)
        heading.addWidget(self.ask_button, 0, Qt.AlignmentFlag.AlignTop)
        card.add_layout(heading)

        self.aliases_label = QLabel("", card)
        self.aliases_label.setObjectName("MutedLabel")
        self.aliases_label.setWordWrap(True)
        card.add(self.aliases_label)

        self.links_label = QLabel("", card)
        self.links_label.setObjectName("MutedLabel")
        self.links_label.setWordWrap(True)
        card.add(self.links_label)

        card.add(Divider(card))

        self.body_label = QLabel("", card)
        self.body_label.setObjectName("KnowledgeBody")
        self.body_label.setWordWrap(True)
        self.body_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.body_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        card.add(self.body_label)

        self.related_label = QLabel("", card)
        self.related_label.setObjectName("MutedLabel")
        self.related_label.setWordWrap(True)
        card.add(self.related_label)
        card.body.addStretch(1)

        self.provenance_label = QLabel("", card)
        self.provenance_label.setObjectName("HintLabel")
        self.provenance_label.setWordWrap(True)
        card.add(self.provenance_label)

        self.footer = QLabel(
            "Type a topic name in chat — even a single word works.",
            card,
        )
        self.footer.setObjectName("HintLabel")
        card.add(self.footer)

        if self.database is not None:
            card.add(Divider(card))
            self._build_maintenance(card)
        return card

    # -- maintenance ------------------------------------------------------
    def _build_maintenance(self, card: Card) -> None:
        """Pack import/disable, overrides and the feedback review list.

        Every control here operates on the real database and then asks the brain
        to rebuild its engines, so the page can never show one library while the
        chat answers from another.
        """

        title = QLabel("Packs, overrides and feedback", card)
        title.setObjectName("CardTitle")
        card.add(title)

        packs_row = QHBoxLayout()
        packs_row.setContentsMargins(0, 0, 0, 0)
        packs_row.setSpacing(tokens.SPACING["sm"])
        import_button = PrimaryButton("Import pack…", card, size="sm")
        import_button.clicked.connect(self._import_pack)
        toggle_button = PrimaryButton("Enable / disable", card, size="sm")
        toggle_button.clicked.connect(self._toggle_pack)
        packs_row.addWidget(import_button)
        packs_row.addWidget(toggle_button)
        packs_row.addStretch(1)
        card.add_layout(packs_row)

        self.packs_list = QListWidget(card)
        self.packs_list.setObjectName("KnowledgeList")
        self.packs_list.setMaximumHeight(90)
        card.add(self.packs_list)

        overrides_row = QHBoxLayout()
        overrides_row.setContentsMargins(0, 0, 0, 0)
        overrides_row.setSpacing(tokens.SPACING["sm"])
        override_button = PrimaryButton("Override this topic…", card, size="sm")
        override_button.clicked.connect(self._override_active)
        remove_button = PrimaryButton("Remove override", card, size="sm")
        remove_button.clicked.connect(self._remove_override)
        overrides_row.addWidget(override_button)
        overrides_row.addWidget(remove_button)
        overrides_row.addStretch(1)
        card.add_layout(overrides_row)

        self.overrides_list = QListWidget(card)
        self.overrides_list.setObjectName("KnowledgeList")
        self.overrides_list.setMaximumHeight(80)
        card.add(self.overrides_list)

        feedback_title = QLabel("Feedback review (grouped by topic)", card)
        feedback_title.setObjectName("MutedLabel")
        card.add(feedback_title)
        self.feedback_list = QListWidget(card)
        self.feedback_list.setObjectName("KnowledgeList")
        self.feedback_list.setMaximumHeight(100)
        card.add(self.feedback_list)

        self.maintenance_status = QLabel("", card)
        self.maintenance_status.setObjectName("HintLabel")
        self.maintenance_status.setWordWrap(True)
        card.add(self.maintenance_status)

    def _refresh_maintenance(self) -> None:
        if self.database is None:
            return
        self.packs_list.clear()
        for record in self.database.list_pack_files():
            state = "enabled" if record.enabled else "disabled"
            item = QListWidgetItem(
                f"{record.name} · {record.entry_count} topics · {state}"
            )
            item.setData(Qt.ItemDataRole.UserRole, record.path)
            self.packs_list.addItem(item)

        self.overrides_list.clear()
        for override in self.database.list_overrides(active_only=False):
            state = "active" if override.active else "inactive"
            item = QListWidgetItem(f"{override.title} · {state}")
            item.setData(Qt.ItemDataRole.UserRole, override.entry_key)
            self.overrides_list.addItem(item)

        self.feedback_list.clear()
        counts = self.database.feedback_counts()
        for target, verdict, count in counts:
            label = target or "(untargeted)"
            self.feedback_list.addItem(
                f"{label} — {verdict.replace('_', ' ')} ×{count}"
            )
        if not counts:
            self.feedback_list.addItem("No feedback recorded yet.")

    def _reload(self) -> None:
        if self.reload_callback is None:
            return
        self.knowledge = self.reload_callback()
        if self.knowledge.graph is not None:
            self.graph = self.knowledge.graph
        self._entries = sorted(
            self.knowledge.entries, key=lambda entry: entry.title.lower()
        )
        self._titles = {entry.key: entry.title for entry in self._entries}
        self._populate()
        self._refresh_maintenance()

    def _import_pack(self) -> None:
        if self.database is None:
            return
        chosen, _ = QFileDialog.getOpenFileName(
            self, "Import a knowledge pack", str(config.DATA_DIR), "JSON (*.json)"
        )
        if not chosen:
            return
        try:
            target, entries = import_pack(chosen, config.KNOWLEDGE_PACK_DIR)
        except PackError as error:
            self.maintenance_status.setText(f"Pack refused: {error}")
            return
        if self.database.get_preference("pack_import_confirmed") is None:
            self.database.set_preference("pack_import_confirmed", "true")
        self.database.record_pack_file(
            str(target), target.name, pack_digest(target), len(entries)
        )
        self.maintenance_status.setText(
            f"Imported {target.name} ({len(entries)} topics). "
            "Imported entries are marked unverified."
        )
        self._reload()

    def _toggle_pack(self) -> None:
        if self.database is None:
            return
        item = self.packs_list.currentItem()
        path = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not path:
            self.maintenance_status.setText("Select an imported pack first.")
            return
        record = next(
            (entry for entry in self.database.list_pack_files() if entry.path == path),
            None,
        )
        if record is None:
            return
        self.database.set_pack_enabled(path, not record.enabled)
        self.maintenance_status.setText(
            f"{record.name} is now {'disabled' if record.enabled else 'enabled'}."
        )
        self._reload()

    def _override_active(self) -> None:
        if self.database is None or self._active is None:
            self.maintenance_status.setText("Select a topic first.")
            return
        entry = self._active
        existing = self.database.get_override(entry.key)
        curated_title = existing.curated_title if existing else entry.title
        curated_body = existing.curated_body if existing else entry.body
        body, accepted = QInputDialog.getMultiLineText(
            self,
            f"Override {entry.title}",
            "Replacement body. The curated text is kept for exact restoration.",
            entry.body,
        )
        if not accepted or not body.strip():
            return
        self.database.save_override(
            entry.key,
            entry.title,
            body.strip(),
            source="user override",
            curated_title=curated_title,
            curated_body=curated_body,
        )
        self.maintenance_status.setText(
            f"Override saved for {entry.title}. Remove it to restore the curated text."
        )
        self._reload()

    def _remove_override(self) -> None:
        if self.database is None:
            return
        item = self.overrides_list.currentItem()
        key = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not key:
            self.maintenance_status.setText("Select an override first.")
            return
        self.database.delete_override(str(key))
        self.maintenance_status.setText("Override removed; the curated entry is back.")
        self._reload()

    # -- behaviour --------------------------------------------------------
    @staticmethod
    def _haystack(entry: KnowledgeEntry) -> str:
        return " ".join(
            (
                entry.title,
                entry.key,
                entry.body,
                *entry.keywords,
                *entry.aliases,
                *entry.synonyms,
                *entry.tags,
            )
        ).lower()

    def _populate(self, query: str = "") -> None:
        terms = re.findall(r"[\w'-]+", query.lower())
        self.index.blockSignals(True)
        self.index.clear()
        candidates = self._entries
        if terms:
            # Ranked matches first (BM25 over the whole library), then anything a
            # literal word filter would have found, so a tag or alias still shows.
            ranked = list(self.knowledge.search(query, limit=40))
            seen = {entry.key for entry in ranked}
            literal = [
                entry
                for entry in self._entries
                if entry.key not in seen
                and all(
                    re.search(rf"\b{re.escape(term)}\b", self._haystack(entry))
                    for term in terms
                )
            ]
            candidates = ranked + literal
        for entry in candidates:
            item = QListWidgetItem(entry.title)
            item.setToolTip(f"{entry.title} · {', '.join(entry.tags)}")
            item.setData(Qt.ItemDataRole.UserRole, entry.key)
            self.index.addItem(item)
        self.index.blockSignals(False)

        count = self.index.count()
        self.index_hint.setText(
            f"{count} topic{'s' if count != 1 else ''}"
            if terms
            else "Select a topic to read it here."
        )
        if count:
            self.index.setCurrentRow(0)
        else:
            self._show_entry(None)

    def _filter(self, text: str) -> None:
        self._populate(text)

    def _selection_changed(self, row: int) -> None:
        if row < 0:
            self._show_entry(None)
            return
        item = self.index.item(row)
        key = item.data(Qt.ItemDataRole.UserRole) if item else None
        entry = next(
            (candidate for candidate in self._entries if candidate.key == key),
            None,
        )
        self._show_entry(entry)

    def _show_entry(self, entry: KnowledgeEntry | None) -> None:
        self._active = entry
        self.ask_button.setEnabled(entry is not None)
        if entry is None:
            self.title_label.setText("No topic selected")
            self.tags_label.setText("Type a different word or browse the list.")
            self.aliases_label.setText("")
            self.links_label.setText("")
            self.body_label.setText("")
            self.related_label.setText("")
            self.provenance_label.setText("")
            return

        self.title_label.setText(entry.title)
        self.tags_label.setText("  ·  ".join(tag.title() for tag in entry.tags))
        self.body_label.setText(entry.body)
        self.provenance_label.setText(entry.provenance())

        names = [*entry.aliases, *entry.synonyms]
        self.aliases_label.setText(
            "Also called: " + ", ".join(names) if names else ""
        )

        # Curated typed relationships, named exactly as they were authored.
        links = self.graph.links(entry.key)
        if links:
            shown = ", ".join(
                f"{link.relation.replace('_', ' ')} {self._titles.get(link.key, link.key)}"
                for link in links[:6]
            )
            self.links_label.setText("Connections: " + shown)
        else:
            self.links_label.setText("No curated connections for this topic yet.")

        related = [
            candidate.title
            for candidate in self.knowledge.related(entry, limit=4)
        ]
        self.related_label.setText(
            "Shares vocabulary with: " + ", ".join(related)
            if related
            else "No closely related topics."
        )

    def _ask_active(self) -> None:
        if self._active is not None:
            self.ask_requested.emit(self._active.title)


__all__ = ["KnowledgePage"]
