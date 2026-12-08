"""Shared list + detail scaffolding for Runs/Verification/Failures/Artifacts
and Worktrees.

Subclasses supply the columns, the async load, and how a selected row fills
the detail panel; this base owns toolbar/search, filtering, selection memory
across refreshes, and the count label.
"""

from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QMessageBox, QSplitter, QVBoxLayout

from ..detail import DetailPanel
from ..format import elide
from ..tokens import DARK
from ..widgets import PageHeader, SearchBox, TablePanel, TableColumn, faint
from .base import BaseView


class ListDetailView(BaseView):
    """Toolbar + table + optional detail panel with selection memory."""

    view_id: str = ""
    title: str = ""
    page_subtitle: str = ""
    columns: tuple[TableColumn, ...] = ()
    empty_heading: str = "Nothing to show"
    empty_detail: str = ""
    search_placeholder: str = "Search..."

    # ------------------------------------------------------------------
    def _build(self) -> None:
        root = QVBoxLayout(self)
        page = DARK.space_page
        root.setContentsMargins(page, page, page, page)
        root.setSpacing(DARK.space_md)

        self._page_header = PageHeader(self.title, self.page_subtitle)
        root.addWidget(self._page_header)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(DARK.space_sm)
        self._search = SearchBox(self.search_placeholder)
        self._search.textChanged.connect(self._apply_filters)
        toolbar.addWidget(self._search, stretch=1)
        self._extend_toolbar(toolbar)
        self._count = faint("")
        toolbar.addWidget(self._count)
        root.addLayout(toolbar)

        splitter = QSplitter()
        self._splitter = splitter
        self._splitter_sized = False
        self._table = TablePanel(self.columns, self.empty_heading, self.empty_detail)
        splitter.addWidget(self._table)
        self._detail = self._build_detail()
        if self._detail is not None:
            # The inspector keeps a readable minimum and a token-sized
            # gap from the table (its own layers all use zero margins,
            # which left a 1px splitter handle as the only separation).
            self._detail.setMinimumWidth(176)
            self._detail.setContentsMargins(DARK.space_md, 0, 0, 0)
            splitter.addWidget(self._detail)
            splitter.setStretchFactor(0, 3)
            splitter.setStretchFactor(1, 2)
        root.addWidget(splitter, stretch=1)

        self._table.selection_changed.connect(self._on_pick)
        self._table.activated.connect(self._on_pick)
        self._table.proxy.layoutChanged.connect(self._update_count)

        self._rows: list[dict] = []
        self._loaded = False
        self._selected_id: str | None = None
        self._build_hook()
        if self._detail is not None:
            self.fill_detail(None)

    # -- subclass hooks ------------------------------------------------
    def _build_detail(self) -> DetailPanel | None:
        """Return the detail panel for this surface (or None for tables only)."""
        return None

    def _extend_toolbar(self, toolbar: QHBoxLayout) -> None:
        """Add filters/actions between the search box and the count label."""

    def _build_hook(self) -> None:
        """Wire extra signals after the widget tree exists."""

    def _load(self) -> list[dict]:
        """Fetch rows; always called on a worker thread via ``submit``."""
        raise NotImplementedError

    def fill_detail(self, row: dict | None) -> None:
        """Push the selected row into the detail panel (None = clear)."""

    def _fetch_one(self, repository: str, item_id: str) -> dict | None:
        """Optional direct load for ``show_item`` when the id is off-page."""
        return None

    # -- splitter sizing -------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        self._schedule_splitter_fit()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._schedule_splitter_fit()

    def _schedule_splitter_fit(self) -> None:
        # The splitter's own width lags the view's resize event by a
        # layout pass, so sizing/fitting runs on the next tick (coalesced
        # across a burst of resize events).
        if getattr(self, "_fit_pending", False):
            return
        self._fit_pending = True

        def run() -> None:
            self._fit_pending = False
            self._size_splitter_once()
            self._fit_detail_pane()

        QTimer.singleShot(0, run)

    def _fit_detail_pane(self) -> None:
        """Subclass hook: show/hide the detail pane as width allows."""

    def _size_splitter_once(self) -> None:
        """Give the table its columns first, the inspector the rest.

        Runs once (later resizes keep the user's own split); the table
        gets the sum of its column widths, capped so the inspector
        keeps its minimum, and any spare goes to the inspector.
        """
        if self._splitter_sized or self._detail is None:
            return
        available = self._splitter.width()
        if available <= 0:
            return
        needed = self._table.column_minimum_width
        table_width = min(needed, max(0, available - 176))
        self._splitter.setSizes([table_width, available - table_width])
        self._splitter_sized = True

    # -- data ----------------------------------------------------------
    def refresh(self) -> None:
        repository = self.repository()
        if not repository:
            self._set_rows([])
            self._loaded = False
            self._table.set_empty_state(
                "No repository chosen",
                "Pick a repository in Workflows, or with Ctrl+K, to begin.",
            )
            if self._detail is not None:
                self.fill_detail(None)
            return
        if not self._loaded:
            # First load of this view: say what is happening instead of
            # showing the permanent empty state before rows can arrive.
            self._table.set_empty_state("Loading...", "Reading persisted state.")
        self.submit("rows", self._load, self._on_rows, self._on_load_error)

    def _on_load_error(self, message: str) -> None:
        if not self._loaded:
            self._table.set_empty_state("State unavailable", message)
        self.ctx.toast("Load failed", message, "error")

    def _set_rows(self, rows: list[dict]) -> None:
        self._rows = rows
        self._loaded = True
        self._table.set_rows(rows)
        self._table.set_empty_state(self.empty_heading, self.empty_detail)
        self._update_count()

    def _on_rows(self, rows: object) -> None:
        self._set_rows(list(rows or []))  # type: ignore[arg-type]
        if self._selected_id:
            self._reselect(self._selected_id)

    # -- selection -----------------------------------------------------
    def _on_pick(self, row: object) -> None:
        if isinstance(row, dict):
            self._selected_id = str(row.get("id") or "") or None
            self.fill_detail(row)
        else:
            self._selected_id = None
            if self._detail is not None:
                self.fill_detail(None)

    def _reselect(self, item_id: str) -> None:
        proxy = self._table.proxy
        for index in range(proxy.rowCount()):
            record = self._table.row_of(proxy.index(index, 0))
            if record and str(record.get("id") or "") == item_id:
                self._table.select_row_index(index)
                return
        self._selected_id = None
        if self._detail is not None:
            self.fill_detail(None)

    def show_item(self, item_id: str) -> None:
        """Select ``item_id``; fetch it directly when outside the loaded page."""
        item_id = str(item_id or "")
        if not item_id:
            return
        proxy = self._table.proxy
        for index in range(proxy.rowCount()):
            record = self._table.row_of(proxy.index(index, 0))
            if record and str(record.get("id") or "") == item_id:
                self._table.select_row_index(index)
                return
        repository = self.repository()

        def load() -> object:
            return self._fetch_one(repository, item_id)

        def on_one(value: object) -> None:
            if isinstance(value, dict):
                self._selected_id = str(value.get("id") or item_id)
                if self._detail is not None:
                    self.fill_detail(value)
            else:
                self.ctx.toast("Not found", item_id, "warning")

        self.submit("show-item", load, on_one)

    # -- filters -------------------------------------------------------
    def _apply_filters(self, *_args: object) -> None:
        self._table.set_filter(self._search.text())
        self._update_count()

    def _update_count(self, *_args: object) -> None:
        visible = self._table.proxy.rowCount()
        total = len(self._rows)
        if total == visible:
            self._count.setText(f"{total} rows")
        else:
            self._count.setText(f"{visible} of {total} rows")

    # -- delete --------------------------------------------------------
    def delete_selected(self, entity: str, delete, detail: str = "", extra: str = "") -> None:
        """Confirm and delete the selected row through ``delete``.

        ``delete(repository, id)`` runs off-thread (a controller delete);
        success clears the selection, toasts, and refreshes. Views add
        their own Delete button calling this with their entity wording.
        """
        row = self._table.selected_row()
        if not row:
            return
        item_id = str(row.get("id") or "")
        message = f"Delete this {entity}?"
        if detail:
            message += f"\n\n{elide(detail, 80)}"
        if extra:
            message += f"\n\n{extra}"
        answer = QMessageBox.question(self, f"Delete {entity}", message)
        if answer != QMessageBox.StandardButton.Yes:
            return
        repository = self.repository()

        def done(_result: object) -> None:
            self._selected_id = None
            self.ctx.toast(f"{entity.title()} deleted", "", "success")
            self.refresh()

        self.submit(
            f"delete-{entity}",
            lambda: delete(repository, item_id),
            done,
            lambda message: self.ctx.toast("Delete failed", message, "error"),
        )
