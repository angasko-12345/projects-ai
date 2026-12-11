"""Documents page: import, preview, search and summarise local files."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
    QStackedWidget,
)

import config
from core.brain import Brain
from database.database import Database, DocumentRecord
from design import tokens
from design.components import (
    Badge,
    Card,
    ConfirmDialog,
    DangerGhostButton,
    Divider,
    EmptyState,
    GhostButton,
    IconTile,
    IconButton,
    PageHeader,
    PrimaryButton,
    PromptDialog,
    ScrollArea,
    ScrollColumn,
    SearchField,
    SecondaryButton,
)
from design.components.base import repolish
from design.theme_manager import get_theme_manager
from features.documents import PAGE_BREAK, page_text
from interface.workers import TaskRunner

logger = logging.getLogger(__name__)



class DocumentListItem(QFrame):
    """One row in the document library."""

    clicked = Signal(int)
    delete_requested = Signal(int)

    def __init__(
        self,
        record: DocumentRecord,
        parent: QWidget | None = None,
        *,
        active: bool = False,
    ) -> None:
        super().__init__(parent)
        self.record = record
        self.setObjectName("DocumentRow")
        self.setProperty("active", "true" if active else "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(60)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(
            tokens.SPACING["md"], tokens.SPACING["md"], tokens.SPACING["xs"], tokens.SPACING["md"]
        )
        layout.setSpacing(tokens.SPACING["md"])

        tile = IconTile("file", self, size=32, icon_size=tokens.ICON_SIZES["md"], tone="info")
        layout.addWidget(tile, 0, Qt.AlignmentFlag.AlignVCenter)

        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(tokens.SPACING["xxs"])
        name = QLabel(record.name, self)
        name.setObjectName("ConversationTitle")
        name.setWordWrap(False)
        name.setToolTip(record.name)
        name.setMinimumWidth(0)
        name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        text.addWidget(name)
        meta = QLabel(
            f"{record.kind.upper()} · {record.words:,} words"
            + (f" · {record.pages} pages" if record.pages else ""),
            self,
        )
        meta.setObjectName("ConversationMeta")
        text.addWidget(meta)
        layout.addLayout(text, 1)

        delete_button = IconButton(
            "trash", self, tooltip="Remove from library", size=24, icon_size=tokens.ICON_SIZES["xs"], role="muted"
        )
        delete_button.clicked.connect(lambda: self.delete_requested.emit(self.record.id))
        delete_button.hide()
        self.delete_button = delete_button
        layout.addWidget(delete_button, 0, Qt.AlignmentFlag.AlignVCenter)

    def set_active(self, active: bool) -> None:
        self.setProperty("active", "true" if active else "false")
        repolish(self)

    def enterEvent(self, event) -> None:  # noqa: N802
        self.delete_button.show()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.delete_button.hide()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.record.id)
        super().mousePressEvent(event)


class DocumentsPage(QWidget):
    """Read-only document library with local analysis tools."""

    use_document = Signal(int)
    document_removed = Signal(int)

    def __init__(
        self,
        database: Database,
        brain: Brain,
        runner: TaskRunner,
        toasts,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.db = database
        self.brain = brain
        self.reader = brain.documents
        self.runner = runner
        self.toasts = toasts

        self._records: list[DocumentRecord] = []
        self._rows: list[DocumentListItem] = []
        self._active: DocumentRecord | None = None
        self._importing = False
        self._page = 1

        root = QVBoxLayout(self)
        root.setContentsMargins(
            tokens.SPACING["4xl"], tokens.SPACING["3xl"], tokens.SPACING["4xl"], tokens.SPACING["3xl"]
        )
        root.setSpacing(tokens.SPACING["xl"])

        header = PageHeader(
            "Documents",
            "Import local TXT or PDF files, search inside them, and turn them into extractive summaries. "
            "Files are read as data and never executed.",
            self,
        )
        self.import_text_button = SecondaryButton(
            "Import text", self, icon_name="file", size="sm"
        )
        self.import_text_button.clicked.connect(lambda: self._import(kind="text"))
        header.add_action(self.import_text_button)
        self.import_pdf_button = SecondaryButton(
            "Import PDF", self, icon_name="book", size="sm"
        )
        self.import_pdf_button.clicked.connect(lambda: self._import(kind="pdf"))
        header.add_action(self.import_pdf_button)
        root.addWidget(header)

        content = QHBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(tokens.SPACING["xl"])

        content.addWidget(self._build_library(), 0)
        content.addWidget(self._build_preview(), 1)
        root.addLayout(content, 1)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(220)
        self._search_timer.timeout.connect(self._run_search)

        self.refresh_library()
        get_theme_manager().theme_changed.connect(lambda *_: self._refresh_preview_theme())

    # -- construction -----------------------------------------------------
    def _build_library(self) -> QWidget:
        card = Card(self, padding="lg", spacing="md")
        card.setFixedWidth(310)

        header = QWidget(card)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(tokens.SPACING["sm"])
        title = QLabel("Library", header)
        title.setObjectName("CardTitle")
        header_layout.addWidget(title, 1)
        self.count_badge = Badge("0", header, tone="accent")
        header_layout.addWidget(self.count_badge, 0)
        card.add(header)

        self.library_scroll = ScrollArea(card, object_name="DocumentScroll")
        self.library_column = ScrollColumn(self.library_scroll, spacing="xs")
        self.library_scroll.setWidget(self.library_column)
        self.library_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        card.add(self.library_scroll, 1)

        self.library_empty = QLabel(
            "No documents yet.\nImport a TXT or PDF file to get started.", card
        )
        self.library_empty.setObjectName("ConversationEmpty")
        self.library_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.library_empty.setWordWrap(True)
        card.add(self.library_empty)

        hint = QLabel("Files stay on this machine.", card)
        hint.setObjectName("HintLabel")
        card.add(hint)
        return card

    def _build_preview(self) -> QWidget:
        card = Card(self, padding="xl", spacing="lg")
        self.preview_card = card

        self.preview_stack = QStackedWidget(card)
        self.preview_stack.addWidget(self._build_empty_page(card))
        self.preview_stack.addWidget(self._build_document_page(card))
        card.add(self.preview_stack, 1)
        return card

    def _build_empty_page(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.empty_state = EmptyState(
            "file",
            "No document selected",
            "Import a file, then search it, summarise it, or hand it to the chat engine.",
            page,
            action_text="Import a text file",
            on_action=lambda: self._import(kind="text"),
        )
        layout.addWidget(self.empty_state)
        return page

    def _build_document_page(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(tokens.SPACING["lg"])

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(tokens.SPACING["md"])
        title_column = QVBoxLayout()
        title_column.setContentsMargins(0, 0, 0, 0)
        title_column.setSpacing(tokens.SPACING["xxs"])
        self.document_title = QLabel("", page)
        self.document_title.setObjectName("CardTitle")
        self.document_title.setWordWrap(False)
        title_column.addWidget(self.document_title)
        self.document_meta = QLabel("", page)
        self.document_meta.setObjectName("MutedLabel")
        title_column.addWidget(self.document_meta)
        header.addLayout(title_column, 1)

        self.use_button = PrimaryButton("Use in chat", page, icon_name="message", size="sm")
        self.use_button.clicked.connect(self._use_in_chat)
        header.addWidget(self.use_button, 0, Qt.AlignmentFlag.AlignTop)
        self.summarise_button = SecondaryButton(
            "Summarise", page, icon_name="sparkles", size="sm"
        )
        self.summarise_button.clicked.connect(self._summarise)
        header.addWidget(self.summarise_button, 0, Qt.AlignmentFlag.AlignTop)
        self.rename_button = GhostButton("Rename", page, icon_name="edit", size="sm")
        self.rename_button.clicked.connect(self._rename_active)
        header.addWidget(self.rename_button, 0, Qt.AlignmentFlag.AlignTop)
        self.export_button = GhostButton(
            "Export", page, icon_name="download", size="sm"
        )
        self.export_button.clicked.connect(self._export_active)
        header.addWidget(self.export_button, 0, Qt.AlignmentFlag.AlignTop)
        self.remove_button = DangerGhostButton("Remove", page, icon_name="trash", size="sm")
        self.remove_button.clicked.connect(self._remove_active)
        header.addWidget(self.remove_button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header)

        layout.addWidget(Divider(page))

        self.search_field = SearchField("Search inside this document…", page)
        self.search_field.text_changed.connect(self._queue_search)
        layout.addWidget(self.search_field)

        self.results_container = QWidget()
        self.results_layout = QVBoxLayout(self.results_container)
        self.results_layout.setContentsMargins(0, 0, 0, 0)
        self.results_layout.setSpacing(tokens.SPACING["sm"])
        self.results_scroll = ScrollArea(page, object_name="SearchResults")
        self.results_scroll.setWidget(self.results_container)
        self.results_scroll.setMaximumHeight(190)
        self.results_scroll.hide()
        self.results_summary = QLabel("", page)
        self.results_summary.setObjectName("HintLabel")
        self.results_summary.hide()
        layout.addWidget(self.results_summary)
        layout.addWidget(self.results_scroll)

        self.summary_box = QFrame(page)
        self.summary_box.setObjectName("SummaryBox")
        summary_layout = QVBoxLayout(self.summary_box)
        summary_layout.setContentsMargins(
            tokens.SPACING["lg"], tokens.SPACING["md"], tokens.SPACING["lg"], tokens.SPACING["md"]
        )
        summary_layout.setSpacing(tokens.SPACING["sm"])
        summary_title = QLabel("Extractive summary", self.summary_box)
        summary_title.setObjectName("AccentLabel")
        summary_layout.addWidget(summary_title)
        self.summary_text = QLabel("", self.summary_box)
        self.summary_text.setObjectName("SummaryText")
        self.summary_text.setWordWrap(True)
        self.summary_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        summary_layout.addWidget(self.summary_text)
        self.summary_box.hide()
        layout.addWidget(self.summary_box)

        self.preview = QTextBrowser(page)
        self.preview.setObjectName("DocumentPreview")
        self.preview.setReadOnly(True)
        self.preview.setOpenExternalLinks(False)
        self.preview.setOpenLinks(False)
        self.preview.setMinimumHeight(260)
        self.preview.setPlaceholderText("Document text appears here.")
        layout.addWidget(self.preview, 1)

        pager = QHBoxLayout()
        pager.setContentsMargins(0, 0, 0, 0)
        pager.setSpacing(tokens.SPACING["sm"])
        self.prev_page_button = GhostButton(
            "Previous", page, icon_name="chevron-left", size="sm"
        )
        self.prev_page_button.clicked.connect(self._previous_page)
        pager.addWidget(self.prev_page_button)
        self.page_label = QLabel("", page)
        self.page_label.setObjectName("HintLabel")
        pager.addWidget(self.page_label, 1, Qt.AlignmentFlag.AlignCenter)
        self.next_page_button = GhostButton(
            "Next", page, icon_name="chevron-right", size="sm"
        )
        self.next_page_button.clicked.connect(self._next_page)
        pager.addWidget(self.next_page_button)
        layout.addLayout(pager)

        self.preview_note = QLabel("", page)
        self.preview_note.setObjectName("HintLabel")
        self.preview_note.setWordWrap(True)
        layout.addWidget(self.preview_note)
        return page

    # -- library ----------------------------------------------------------
    def refresh_library(self, select_id: int | None = None) -> None:
        self._records = self.db.list_documents(limit=50)
        self.library_column.clear()
        self._rows = []
        for record in self._records:
            row = DocumentListItem(
                record,
                self.library_column,
                active=bool(self._active and self._active.id == record.id),
            )
            row.clicked.connect(self.select_document)
            row.delete_requested.connect(self._remove_by_id)
            self.library_column.add(row)
            self._rows.append(row)
        self.library_column.add_stretch()

        # The column shows at most 50 records; the badge counts the library.
        self.count_badge.setText(str(self.db.document_count()))
        self.library_empty.setVisible(not self._records)
        self.library_scroll.setVisible(bool(self._records))

        target: DocumentRecord | None = None
        if select_id is not None:
            target = next((record for record in self._records if record.id == select_id), None)
        if target is None and self._active is not None:
            target = next((record for record in self._records if record.id == self._active.id), None)
        if target is None and self._records:
            target = self._records[0]
        if target is None:
            self._active = None
            self.preview_stack.setCurrentIndex(0)
            return
        self._show_record(target)

    def select_document(self, document_id: int) -> None:
        record = next((item for item in self._records if item.id == document_id), None)
        if record is not None:
            self._show_record(record)

    def _show_record(self, record: DocumentRecord) -> None:
        self._active = record
        for row in self._rows:
            row.set_active(row.record.id == record.id)
        self.preview_stack.setCurrentIndex(1)

        self.document_title.setText(record.name)
        self.document_title.setToolTip(record.path)
        parts = [record.kind.upper(), f"{record.words:,} words"]
        if record.pages:
            parts.append(f"{record.pages} page{'s' if record.pages != 1 else ''}")
        parts.append(Path(record.path).name)
        self.document_meta.setText(" · ".join(parts))

        self._page = 1
        self._render_page()

        self.search_field.blockSignals(True)
        self.search_field.clear()
        self.search_field.blockSignals(False)
        self.results_scroll.hide()
        self.results_summary.hide()
        self.summary_box.hide()
        self.summary_text.clear()
        self.summarise_button.setEnabled(True)
        self.summarise_button.setText("Summarise")
        self.use_button.setEnabled(True)

    def _render_page(self) -> None:
        if self._active is None:
            return
        text = self._active.text.replace(PAGE_BREAK, "\n\n")
        chunk, current, total = page_text(text, self._page)
        self._page = current
        self.preview.setPlainText(chunk)
        self.preview.verticalScrollBar().setValue(0)
        self.page_label.setText(
            f"Page {current} of {total}" if total > 1 else ""
        )
        self.prev_page_button.setEnabled(current > 1)
        self.next_page_button.setEnabled(current < total)
        self.prev_page_button.setVisible(total > 1)
        self.next_page_button.setVisible(total > 1)
        self.preview_note.setText(
            f"{len(text):,} characters · read locally · search and summaries "
            "cover the whole document"
        )

    def _previous_page(self) -> None:
        if self._page > 1:
            self._page -= 1
            self._render_page()

    def _next_page(self) -> None:
        self._page += 1
        self._render_page()

    def _refresh_preview_theme(self) -> None:
        self.summary_box.update()

    # -- import / remove --------------------------------------------------
    def _import(self, *, kind: str = "any") -> None:
        if kind == "pdf":
            file_filter = "PDF documents (*.pdf);;All files (*)"
        elif kind == "text":
            file_filter = (
                "Text documents (*.txt *.md *.markdown *.log *.csv *.tsv *.json *.rst);;"
                "All files (*)"
            )
        else:
            file_filter = (
                "Documents (*.pdf *.txt *.md *.markdown *.log *.csv *.tsv *.json *.rst);;"
                "All files (*)"
            )
        path, _selected = QFileDialog.getOpenFileName(
            self, "Import a local document", str(config.PROJECT_ROOT), file_filter
        )
        if not path:
            return
        if self._importing:
            self.toasts.info("A document is already being imported.")
            return
        self._importing = True
        self.import_text_button.setEnabled(False)
        self.import_pdf_button.setEnabled(False)
        self.toasts.info(f"Reading {Path(path).name}…")
        self.runner.run(
            self.reader.load,
            path,
            on_result=self._on_imported,
            on_error=self._on_import_error,
        )

    def _on_imported(self, document) -> None:
        self._importing = False
        self.import_text_button.setEnabled(True)
        self.import_pdf_button.setEnabled(True)
        record = self.db.save_document(
            document.name,
            document.path,
            document.kind,
            document.text,
            pages=document.pages,
            words=document.words,
        )
        self._active = record
        self.refresh_library(select_id=record.id)
        self.toasts.success(f"Imported {record.name} ({record.words:,} words).")

    def _rename_active(self) -> None:
        if self._active is None:
            return
        name = PromptDialog.get_text(
            self,
            "Rename document",
            "Document name",
            value=self._active.name,
            confirm_text="Rename",
            icon_name="edit",
        )
        if not name:
            return
        clean = " ".join(name.split())[:160]
        if not clean:
            self.toasts.warning("A document needs a name.")
            return
        self.db.rename_document(self._active.id, clean)
        self.refresh_library(select_id=self._active.id)
        self.toasts.success(f"Renamed to {clean}.")

    def _export_active(self) -> None:
        """Save the whole document as plain text, not only the visible page."""

        if self._active is None:
            return
        record = self._active
        suggested = config.DATA_DIR / f"{Path(record.name).stem or 'document'}.txt"
        path, _selected = QFileDialog.getSaveFileName(
            self,
            "Export document text",
            str(suggested),
            "Text (*.txt);;Markdown (*.md);;All files (*)",
        )
        if not path:
            return
        try:
            Path(path).write_text(
                record.text.replace(PAGE_BREAK, "\n\n"), encoding="utf-8"
            )
        except OSError as error:
            self.toasts.error(f"Could not save the document: {error}")
            return
        self.toasts.success(f"Exported {record.name} to {path}.")

    def _on_import_error(self, message: str) -> None:
        self._importing = False
        self.import_text_button.setEnabled(True)
        self.import_pdf_button.setEnabled(True)
        self.toasts.error(message[:300] or "The document could not be read.")

    def _remove_active(self) -> None:
        if self._active is not None:
            self._remove_by_id(self._active.id)

    def _remove_by_id(self, document_id: int) -> None:
        record = self.db.get_document(document_id)
        if record is None:
            return
        confirmed = ConfirmDialog.ask(
            self,
            "Remove document?",
            f"“{record.name}” will be removed from the local library. The original file on disk is not deleted.",
            confirm_text="Remove",
        )
        if not confirmed:
            return
        self.db.delete_document(document_id)
        self.document_removed.emit(document_id)
        if self._active is not None and self._active.id == document_id:
            self._active = None
        self.refresh_library()
        self.toasts.success("Document removed from the library.")

    # -- search -----------------------------------------------------------
    def _queue_search(self, _text: str) -> None:
        self._search_timer.start()

    def _run_search(self) -> None:
        query = self.search_field.text().strip()
        if not query or self._active is None:
            self.results_scroll.hide()
            self.results_summary.hide()
            return
        matches = self.reader.search(self._active.text, query, limit=10)
        while self.results_layout.count():
            item = self.results_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        if not matches:
            self.results_summary.setText(f"No matches for “{query}”.")
            self.results_summary.show()
            self.results_scroll.hide()
            return

        self.results_summary.setText(
            f"{len(matches)} match{'es' if len(matches) != 1 else ''} for “{query}”"
        )
        self.results_summary.show()
        for match in matches:
            frame = QFrame(self.results_container)
            frame.setObjectName("SearchResult")
            layout = QVBoxLayout(frame)
            layout.setContentsMargins(
                tokens.SPACING["md"], tokens.SPACING["sm"], tokens.SPACING["md"], tokens.SPACING["sm"]
            )
            layout.setSpacing(tokens.SPACING["xxs"])
            line = QLabel(f"Line {match.line}", frame)
            line.setObjectName("HintLabel")
            layout.addWidget(line)
            snippet = QLabel(match.snippet, frame)
            snippet.setObjectName("SearchSnippet")
            snippet.setWordWrap(True)
            layout.addWidget(snippet)
            self.results_layout.addWidget(frame)
        self.results_layout.addStretch(1)
        self.results_scroll.show()

    # -- summary ----------------------------------------------------------
    def _summarise(self) -> None:
        if self._active is None:
            return
        record = self._active
        self.summarise_button.setEnabled(False)
        self.summarise_button.setText("Summarising…")
        self.toasts.info("Building an extractive summary locally…")
        self.runner.run(
            self.reader.summarize,
            record.text,
            sentences=6,
            on_result=lambda summary: self._show_summary(record, summary),
            on_error=self._on_summary_error,
        )

    def _show_summary(self, record: DocumentRecord, summary: object) -> None:
        self.summarise_button.setEnabled(True)
        self.summarise_button.setText("Summarise")
        if not self._active or self._active.id != record.id:
            return
        text = str(summary or "").strip()
        if not text:
            self.toasts.warning("The summary came back empty.")
            return
        self.summary_text.setText(text)
        self.summary_box.show()
        self.toasts.success("Summary ready.")

    def _on_summary_error(self, message: str) -> None:
        self.summarise_button.setEnabled(True)
        self.summarise_button.setText("Summarise")
        self.toasts.error(message[:260] or "The summary could not be built.")

    # -- chat handoff -----------------------------------------------------
    def _use_in_chat(self) -> None:
        if self._active is not None:
            self.use_document.emit(self._active.id)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh_library()


__all__ = ["DocumentsPage", "DocumentListItem"]
