"""Diagnostics page: live vitals, runtime statistics and local capabilities."""

from __future__ import annotations

import logging

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

import config
from core.brain import Brain
from database.database import Database
from design import tokens
from design.components import (
    GhostButton,
    InfoRow,
    MetricCard,
    PageHeader,
    ScrollArea,
    ScrollColumn,
    SecondaryButton,
    SectionCard,
    Sparkline,
)
from design.components.base import clear_layout
from features.diagnostics import (
    Diagnostics,
    Snapshot,
    format_bytes,
    module_available,
)
from features.voice import VoiceService

logger = logging.getLogger(__name__)


class DiagnosticsPage(QWidget):
    """Live system monitor refreshed on a timer while visible."""

    def __init__(
        self,
        database: Database,
        brain: Brain,
        voice: VoiceService,
        toasts,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.db = database
        self.diagnostics: Diagnostics = brain.diagnostics
        self.voice = voice
        self.toasts = toasts
        self._latest: Snapshot | None = None
        self._row_cache: dict[str, dict[str, InfoRow]] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        scroll = ScrollArea(self)
        host = QWidget(scroll)
        host_layout = QHBoxLayout(host)
        host_layout.setContentsMargins(
            tokens.SPACING["4xl"], tokens.SPACING["3xl"], tokens.SPACING["4xl"], tokens.SPACING["3xl"]
        )
        host_layout.setSpacing(0)
        host_layout.addStretch(1)

        self.column = ScrollColumn(host, spacing="xl")
        self.column.setMaximumWidth(1120)
        host_layout.addWidget(self.column, 1)
        host_layout.addStretch(1)

        header = PageHeader(
            "Diagnostics",
            "Local vitals, application runtime and the availability of optional modules.",
            self,
        )
        self.updated_label = QLabel("Waiting for first sample…", self)
        self.updated_label.setObjectName("HintLabel")
        header.add_action(self.updated_label)
        self.refresh_button = GhostButton(
            "Refresh", self, icon_name="refresh", size="sm", tooltip="Sample now"
        )
        self.refresh_button.clicked.connect(self.refresh_now)
        header.add_action(self.refresh_button)
        self.copy_button = SecondaryButton(
            "Copy report", self, icon_name="copy", size="sm"
        )
        self.copy_button.clicked.connect(self._copy_report)
        header.add_action(self.copy_button)
        self.column.add(header)

        metrics = QHBoxLayout()
        metrics.setContentsMargins(0, 0, 0, 0)
        metrics.setSpacing(tokens.SPACING["lg"])

        self.cpu_card = MetricCard("CPU", "—", "Waiting for a sample", self, icon_name="cpu", meter=True)
        self.sparkline = Sparkline(self.cpu_card)
        self.cpu_card.body.addWidget(self.sparkline)
        metrics.addWidget(self.cpu_card, 1)

        self.memory_card = MetricCard(
            "Memory", "—", "Waiting for a sample", self, icon_name="database", meter=True
        )
        metrics.addWidget(self.memory_card, 1)

        self.disk_card = MetricCard(
            "Disk", "—", "Waiting for a sample", self, icon_name="database", meter=True
        )
        metrics.addWidget(self.disk_card, 1)
        self.column.add_layout(metrics)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(tokens.SPACING["lg"])
        grid.setVerticalSpacing(tokens.SPACING["lg"])

        self.system_card = SectionCard("System", "Platform and interpreter details.", self)
        self.system_layout = self.system_card.content
        grid.addWidget(self.system_card, 0, 0)

        self.runtime_card = SectionCard("Application runtime", "Everything R-AGI has stored locally.", self)
        self.runtime_layout = self.runtime_card.content
        grid.addWidget(self.runtime_card, 0, 1)

        self.process_card = SectionCard("Process", "This Python process, not the whole machine.", self)
        self.process_layout = self.process_card.content
        grid.addWidget(self.process_card, 1, 0)

        self.capabilities_card = SectionCard(
            "Local capabilities",
            "Optional packages are detected, never required.",
            self,
        )
        self.capabilities_layout = self.capabilities_card.content
        grid.addWidget(self.capabilities_card, 1, 1)

        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self.column.add_layout(grid)

        note = QLabel(
            "All measurements come from psutil and the Python runtime. "
            "No data leaves this machine.",
            self,
        )
        note.setObjectName("HintLabel")
        self.column.add(note)
        self.column.add_stretch()

        scroll.setWidget(host)
        root.addWidget(scroll)

        self._timer = QTimer(self)
        self._timer.setInterval(1500)
        self._timer.timeout.connect(self.refresh_now)

        self.refresh_now()

    # -- sampling ---------------------------------------------------------
    def refresh_now(self) -> None:
        try:
            snapshot = self.diagnostics.snapshot(self.db.stats())
        except Exception:  # noqa: BLE001 - diagnostics must never crash the page
            logger.exception("Diagnostics sampling failed")
            self.toasts.warning("Diagnostics sampling failed; see the log.")
            return

        self._latest = snapshot
        self.updated_label.setText(f"Sampled {snapshot.captured_at}")
        self.cpu_card.set_value(snapshot.cpu.value)
        self.cpu_card.set_footnote(snapshot.cpu.detail)
        self.cpu_card.set_meter(snapshot.cpu.percent, snapshot.cpu.level)
        if snapshot.cpu.percent is not None:
            self.sparkline.push(snapshot.cpu.percent)

        self.memory_card.set_value(snapshot.memory.value)
        self.memory_card.set_footnote(snapshot.memory.detail)
        self.memory_card.set_meter(snapshot.memory.percent, snapshot.memory.level)

        self.disk_card.set_value(snapshot.disk.value)
        self.disk_card.set_footnote(snapshot.disk.detail)
        self.disk_card.set_meter(snapshot.disk.percent, snapshot.disk.level)

        self._sync_rows("system", self.system_layout, snapshot.system_rows)
        self._sync_rows("runtime", self.runtime_layout, snapshot.runtime_rows)
        self._sync_rows("process", self.process_layout, snapshot.process_rows)
        self._sync_rows("capabilities", self.capabilities_layout, self._capability_rows())

    def _capability_rows(self) -> list[tuple[str, str]]:
        model_path = str(self.db.get_preference("vosk_model_path", "") or "")
        capabilities = self.voice.capabilities(model_path=model_path)
        stats = self.db.stats()
        rows = [
            ("Text-to-speech", "ready" if capabilities.tts else "pyttsx3 not installed"),
            (
                "Microphone",
                capabilities.stt_detail if capabilities.stt else "optional add-ons missing",
            ),
            ("Matplotlib", "available" if module_available("matplotlib") else "not installed"),
            ("pypdf", "available" if module_available("pypdf") else "not installed"),
            ("Vosk", "available" if module_available("vosk") else "not installed"),
            ("sounddevice", "available" if module_available("sounddevice") else "not installed"),
            ("Database", f"{format_bytes(stats.get('database_bytes', 0))} · SQLite"),
        ]
        return rows

    def _sync_rows(
        self,
        key: str,
        layout: QVBoxLayout,
        rows: list[tuple[str, str]],
    ) -> None:
        cache = self._row_cache.get(key, {})
        labels = [label for label, _value in rows]
        if set(cache.keys()) != set(labels):
            clear_layout(layout)
            cache = {}
            for label, value in rows:
                row = InfoRow(label, value, self, selectable=True)
                layout.addWidget(row)
                cache[label] = row
            self._row_cache[key] = cache
            return
        for label, value in rows:
            cache[label].set_value(value)

    # -- actions ----------------------------------------------------------
    def _copy_report(self) -> None:
        snapshot = self._latest
        if snapshot is None:
            self.toasts.warning("No diagnostics sample yet.")
            return
        lines = [
            f"{config.APP_NAME} {config.APP_VERSION} diagnostics",
            f"Sampled: {snapshot.captured_at}",
            "",
            f"CPU: {snapshot.cpu.value} — {snapshot.cpu.detail}",
            f"Memory: {snapshot.memory.value} — {snapshot.memory.detail}",
            f"Disk: {snapshot.disk.value} — {snapshot.disk.detail}",
            "",
            "System:",
        ]
        lines.extend(f"  {label}: {value}" for label, value in snapshot.system_rows)
        lines.append("")
        lines.append("Runtime:")
        lines.extend(f"  {label}: {value}" for label, value in snapshot.runtime_rows)
        lines.append("")
        lines.append("Process:")
        lines.extend(f"  {label}: {value}" for label, value in snapshot.process_rows)
        lines.append("")
        lines.append("Capabilities:")
        lines.extend(f"  {label}: {value}" for label, value in self._capability_rows())
        QGuiApplication.clipboard().setText("\n".join(lines))
        self.toasts.success("Diagnostics report copied.")

    # -- lifecycle --------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().showEvent(event)
        self.refresh_now()
        self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt API)
        self._timer.stop()
        super().hideEvent(event)


__all__ = ["DiagnosticsPage"]
