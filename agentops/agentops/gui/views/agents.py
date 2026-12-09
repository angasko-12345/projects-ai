"""Agents surface: detected/configured agent profiles with capability detail."""

from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout

from ..detail import AgentDetailPanel
from ..format import elide
from ..widgets import TableColumn, ghost_button
from .listdetail import ListDetailView


def _format_model(value: object) -> str:
    """Configured default plus whether a model flag is declared (read-only)."""
    metadata = value if isinstance(value, dict) else {}
    model = str(metadata.get("model") or "")
    supported = bool(metadata.get("model_args_supported"))
    if not model:
        return "default" if supported else "default (no flag)"
    return model if supported else f"{model} (no flag)"


# Widths are compact on purpose: the nine columns before Executable must
# fit beside the detail pane at common window widths, so Timeout (the
# last fixed column) is never pushed off-screen.  TablePanel raises any
# width below its header hint, so titles never clip; long cell text is
# available in full through the cell tooltip.  Executable stretches to
# absorb whatever width the pane has spare.
_COLUMNS = (
    TableColumn("display_name", "Agent", 105),
    TableColumn(
        "availability",
        "Availability",
        120,
        format=lambda value: "available" if value else "unavailable",
    ),
    TableColumn(
        "configured_priority",
        "Priority",
        90,
        sort=lambda value: float(value) if isinstance(value, (int, float)) else 1e9,
    ),
    TableColumn("detected_version", "Version", 95, format=lambda value: str(value or "") or "—"),
    TableColumn("metadata", "Model", 110, format=lambda value: _format_model(value)),
    TableColumn("roles", "Roles", 95, format=lambda value: ", ".join(str(v) for v in value or [])),
    TableColumn(
        "capabilities",
        "Capabilities",
        130,
        format=lambda value: elide(", ".join(str(v) for v in value or []), 48),
    ),
    TableColumn(
        "cancellation_support", "Cancel", 88, format=lambda value: "yes" if value else "no"
    ),
    TableColumn("timeout_support", "Timeout", 100, format=lambda value: "yes" if value else "no"),
    TableColumn(
        "executable_path",
        "Executable",
        114,
        stretch=True,
        format=lambda value: elide(str(value or ""), 64) or "—",
    ),
)


class AgentsView(ListDetailView):
    """Agent profiles; selecting one shows full capability detail."""

    view_id = "agents"
    title = "Agents"
    page_subtitle = "Detected and configured coding-agent CLIs"
    columns = _COLUMNS
    empty_heading = "No agents detected"
    empty_detail = "Configure agents in agentops.yaml and re-detect."
    search_placeholder = "Search agents..."

    # ------------------------------------------------------------------
    def _build_detail(self) -> AgentDetailPanel:
        return AgentDetailPanel(self.ctx)

    def _extend_toolbar(self, toolbar: QHBoxLayout) -> None:
        redetect = ghost_button("Re-detect agents")
        redetect.clicked.connect(self._redetect)
        toolbar.addWidget(redetect)

    # ------------------------------------------------------------------
    def _load(self) -> list[dict]:
        controller = self.ctx.controller
        profiles = list(controller.list_agent_profiles())
        for profile in profiles:
            profile["id"] = str(profile.get("identifier") or profile.get("display_name") or "")
        return profiles

    def _redetect(self) -> None:
        controller = self.ctx.controller

        def done(result: object) -> None:
            available = len(result.get("available") or []) if isinstance(result, dict) else 0
            configured = result.get("configured") if isinstance(result, dict) else None
            if isinstance(configured, int):
                message = f"{available} available of {configured} configured."
            else:
                message = f"{available} available."
            self.ctx.toast("Detection finished", message, "success")
            self.refresh()

        # Re-detect always probes fresh, bypassing the cached registry.
        self.submit("detect", lambda: controller.detect_agents(refresh=True), done)

    def _fit_detail_pane(self) -> None:
        """Hide the inspector rather than push Timeout off-screen.

        Below the width where the fixed columns plus a minimum inspector
        fit, the table keeps the full width (Executable, the stretch
        column, absorbs the squeeze and scrolls if pressed) and the
        inspector returns as soon as the view widens enough.  Above that
        width the pane is always present.

        The threshold uses the table's actual per-column minimums (the
        larger of declared width and live header hint), never the
        declared widths alone: under a wider fallback font the hints
        grow, and a declared-only sum would show the inspector over a
        Timeout column that no longer fits.  Column widths are then
        fitted to the table viewport that actually remains (see
        ``_fit_columns``), on the next tick so the splitter has settled.
        """
        detail = getattr(self, "_detail", None)
        splitter = getattr(self, "_splitter", None)
        if detail is None or splitter is None:
            return
        available = splitter.width()
        if available <= 0:
            return
        fixed = sum(self._table.minimum_section_widths[:-1])
        show = available >= fixed + 176
        if show != detail.isVisible():
            detail.setVisible(show)
            if show:
                table_width = min(self._table.column_minimum_width, max(0, available - 176))
                splitter.setSizes([table_width, available - table_width])
        self._schedule_column_fit()

    def _schedule_column_fit(self) -> None:
        if getattr(self, "_column_fit_pending", False):
            return
        self._column_fit_pending = True

        def run() -> None:
            self._column_fit_pending = False
            self._fit_columns()

        QTimer.singleShot(0, run)

    def _fit_columns(self) -> None:
        """Fit the nine fixed columns inside the viewport Timeout must fit.

        When the summed desired widths exceed the viewport, fixed
        columns shrink toward their header floors (widest slack
        first) and the stretch column then gives up the rest, so
        Timeout stays on-screen at widths where every column at its
        declared width would not fit — under any font metrics.  At
        widths with room to spare the desired widths are restored
        unchanged.
        """
        table = getattr(self, "_table", None)
        if table is None:
            return
        viewport_width = table.view.viewport().width()
        if viewport_width <= 0:
            return
        table.fit_columns(viewport_width)

    def fill_detail(self, row: dict | None) -> None:
        self._detail.set_agent(row)
