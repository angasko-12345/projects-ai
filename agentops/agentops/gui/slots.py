"""Live Slot Strip: one clickable status pill per configured worker.

Sits at the bottom of the shell sidebar.  Each pill is a free-tier
state rendered in the design system's own tokens (success / warning /
danger, the same hues the status badges use): Ready, Cooldown with
its reset time, or Error with its reason in the tooltip.  Clicking a
pill selects that worker as the handoff target for the open workflow;
the selection is read back through :meth:`selected_worker` by the
Workflows view's Handoff action.  Reads run on the bridge worker pool
at a 15-second cadence through ``controller.worker_statuses``.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Signal, QTimer
from PySide6.QtWidgets import QButtonGroup, QLabel, QPushButton, QVBoxLayout, QWidget

from .context import AsyncMixin, ViewContext
from .tokens import DARK, with_alpha

POLL_MS = 15_000
_STATE_COLOR = {
    "ready": DARK.success,
    "cooldown": DARK.warning,
    "error": DARK.danger,
}


def _pill_style(state: str) -> str:
    color = _STATE_COLOR.get(state, DARK.text_faint)
    return (
        "QPushButton { text-align: left; border: 1px solid "
        f"{with_alpha(color, 0.45)}; background: {with_alpha(color, 0.12)}; "
        f"color: {color}; border-radius: 6px; padding: 3px 8px; }}"
        "QPushButton:checked { border: 1px solid "
        f"{color}; background: {with_alpha(color, 0.22)}; }}"
    )


class SlotStrip(QWidget, AsyncMixin):
    """Worker pills for the sidebar footer; emits ``worker_selected``."""

    worker_selected = Signal(str)

    def __init__(
        self,
        context: ViewContext | object,
        repository: Callable[[], str] | None = None,
        parent: QWidget | None = None,
    ):
        # Accepts either a ViewContext (tests) or a bridge plus a repository
        # callable (the shell, which builds this before its ViewContext).
        super().__init__(parent)
        if isinstance(context, ViewContext):
            bridge = context.bridge
            self._repository = context.repository
            self._controller = lambda: context.controller  # noqa: E731
        else:
            bridge = context  # type: ignore[assignment]
            self._repository = repository or (lambda: "")
            self._controller = lambda: bridge.controller  # noqa: E731
        self._init_async(bridge)  # type: ignore[arg-type]
        self.setObjectName("SlotStrip")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(DARK.space_xs)
        heading = QLabel("Workers")
        heading.setProperty("role", "caption")
        heading.setStyleSheet(f"color: {DARK.text_muted};")
        layout.addWidget(heading)
        self._host = QWidget()
        self._host_layout = QVBoxLayout(self._host)
        self._host_layout.setContentsMargins(0, 0, 0, 0)
        self._host_layout.setSpacing(DARK.space_xs)
        layout.addWidget(self._host)
        self._empty = QLabel("No workers configured")
        self._empty.setStyleSheet(f"color: {DARK.text_faint}; font-size: {DARK.size_caption}px;")
        self._host_layout.addWidget(self._empty)
        self._group = QButtonGroup(self)
        self._selected = ""
        self._statuses: list[dict] = []
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self.refresh)

    # -- data in ---------------------------------------------------------
    def set_statuses(self, statuses: object) -> None:
        rows = [row for row in (statuses or []) if isinstance(row, dict) and row.get("name")]
        self._statuses = rows
        if self._selected and self._selected not in {str(row["name"]) for row in rows}:
            self._selected = ""  # worker vanished (repo switch, config edit)
        for button in self._group.buttons():
            self._group.removeButton(button)
            button.setParent(None)
            button.deleteLater()
        while self._host_layout.count():
            item = self._host_layout.takeAt(0)
            widget = item.widget()
            if widget is not None and widget is not self._empty:
                widget.deleteLater()
        self._empty.setVisible(not rows)
        for row in rows:
            name = str(row["name"])
            state = str(row.get("state") or "error")
            label = str(row.get("label") or state.title())
            text = f"{name} · {label}"
            if state == "cooldown" and row.get("reset_label"):
                text += f" · {row['reset_label']}"
            button = QPushButton(text)
            button.setCheckable(True)
            button.setProperty("workerState", state)
            button.setStyleSheet(_pill_style(state))
            button.setAccessibleName(f"{name} worker, {label}")
            reason = str(row.get("reason") or "")
            button.setToolTip(
                f"{name}: {label}" + (f"\n{reason}" if reason else "") + "\nClick to hand off here."
            )
            button.clicked.connect(lambda _c=False, n=name: self._select(n))
            self._group.addButton(button)
            self._host_layout.addWidget(button)
            if name == self._selected:
                button.setChecked(True)
        self._host_layout.addWidget(self._empty)

    def _select(self, name: str) -> None:
        self._selected = name
        self.worker_selected.emit(name)

    def selected_worker(self) -> str:
        return self._selected

    def clear_selection(self) -> None:
        self._selected = ""
        for button in self._group.buttons():
            button.setChecked(False)

    def statuses(self) -> list[dict]:
        return list(self._statuses)

    # -- polling -----------------------------------------------------------
    def refresh(self) -> None:
        if self.has_in_flight():
            return  # one workers read at a time; the timer ticks again in 15s
        repository = self._repository()
        if not repository:
            return
        controller = self._controller()
        self.submit(
            "workers",
            lambda: controller.worker_statuses(repository),
            self.set_statuses,
            lambda _message: None,  # keep last pills; the Agents view reports errors
        )

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        self.refresh()
        self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().hideEvent(event)
        self._timer.stop()
