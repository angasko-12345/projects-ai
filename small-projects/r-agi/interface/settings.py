"""Settings page: appearance, personality, voice, memory and data."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

import config
from core.archive import ArchiveError, export_archive, import_archive
from core.brain import Brain
from core.personality import LEVEL_DESCRIPTIONS, LEVEL_NAMES, MAX_SARCASM, MIN_SARCASM
from database.database import Database
from design import tokens
from design.components import (
    ConfirmDialog,
    DangerGhostButton,
    Divider,
    IconButton,
    InfoRow,
    PageHeader,
    ScrollArea,
    ScrollColumn,
    SecondaryButton,
    SectionCard,
    Select,
    TextInput,
    ToggleSwitch,
)
from design.components.base import clear_layout
from design.theme_manager import ThemeManager
from features.diagnostics import format_bytes
from features.voice import VoiceService
from interface.workers import TaskRunner
from settings_registry import FEATURE_SETTINGS_LIST

logger = logging.getLogger(__name__)

#: Feature flags safe to expose as preferences, with the sentence the row shows.
#: Derived from the one registry, so the card cannot offer a switch the bridge
#: rejects or miss one it accepts. ``router`` has no row: this build has one
#: dispatch path, so a switch for it would control nothing.
FEATURE_ROWS: tuple[tuple[str, str, str], ...] = tuple(
    (
        row.key.removeprefix(config.FEATURE_PREFERENCE_PREFIX),
        row.label,
        row.description,
    )
    for row in FEATURE_SETTINGS_LIST
)

_FEATURE_TITLES: dict[str, str] = {name: title for name, title, _text in FEATURE_ROWS}


def _format_saved(value: str) -> str:
    from core.response_engine import format_date

    return format_date(value) or value[:10]


class SettingRow(QWidget):
    """Title, explanation and control on one line."""

    def __init__(
        self,
        title: str,
        description: str,
        control: QWidget,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SettingsRow")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, tokens.SPACING["lg"], 0, tokens.SPACING["lg"])
        layout.setSpacing(tokens.SPACING["2xl"])

        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(tokens.SPACING["xxs"])

        title_label = QLabel(title, self)
        title_label.setObjectName("SettingRowTitle")
        text_column.addWidget(title_label)

        description_label = QLabel(description, self)
        description_label.setObjectName("SettingRowDescription")
        description_label.setWordWrap(True)
        description_label.setMaximumWidth(430)
        text_column.addWidget(description_label)

        layout.addLayout(text_column, 1)
        layout.addWidget(control, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)


class MemoryRow(QFrame):
    """One saved fact with a delete action."""

    delete_requested = Signal(int)

    def __init__(self, memory, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("MemoryRow")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(
            tokens.SPACING["lg"], tokens.SPACING["md"], tokens.SPACING["md"], tokens.SPACING["md"]
        )
        layout.setSpacing(tokens.SPACING["md"])

        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(tokens.SPACING["xxs"])

        fact_label = QLabel(memory.fact, self)
        fact_label.setObjectName("FieldValue")
        fact_label.setWordWrap(True)
        text.addWidget(fact_label)

        meta = QLabel(
            f"#{memory.id} · {memory.category} · saved {_format_saved(memory.created_at)}",
            self,
        )
        meta.setObjectName("HintLabel")
        text.addWidget(meta)
        layout.addLayout(text, 1)

        delete_button = IconButton(
            "trash",
            self,
            tooltip="Forget this fact",
            size=26,
            icon_size=tokens.ICON_SIZES["xs"],
            role="muted",
        )
        delete_button.clicked.connect(lambda: self.delete_requested.emit(memory.id))
        layout.addWidget(delete_button, 0, Qt.AlignmentFlag.AlignTop)


class SettingsPage(QWidget):
    """Live preferences backed by SQLite."""

    theme_requested = Signal(str)
    sarcasm_changed = Signal(int)
    timestamps_changed = Signal(bool)
    send_on_enter_changed = Signal(bool)
    typing_indicator_changed = Signal(bool)
    tts_changed = Signal(bool)
    memory_changed = Signal()

    def __init__(
        self,
        database: Database,
        brain: Brain,
        theme_manager: ThemeManager,
        voice: VoiceService,
        runner: TaskRunner,
        toasts,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.db = database
        self.brain = brain
        self.theme_manager = theme_manager
        self.voice = voice
        self.runner = runner
        self.toasts = toasts
        self._memory_widgets: list[QWidget] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        scroll = ScrollArea(self)
        host = QWidget(scroll)
        host_layout = QHBoxLayout(host)
        host_layout.setContentsMargins(
            tokens.SPACING["4xl"], tokens.SPACING["3xl"], tokens.SPACING["4xl"], tokens.SPACING["4xl"]
        )
        host_layout.setSpacing(0)
        host_layout.addStretch(1)

        self.column = ScrollColumn(host, spacing="xl")
        self.column.setMaximumWidth(820)
        self.column.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        host_layout.addWidget(self.column, 1)
        host_layout.addStretch(1)

        header = PageHeader(
            "Settings",
            "Preferences are stored locally in SQLite and applied immediately.",
            self,
        )
        self.column.add(header)

        self.column.add(self._build_appearance())
        self.column.add(self._build_personality())
        self.column.add(self._build_voice())
        self.column.add(self._build_documents())
        self.column.add(self._build_chat())
        self.column.add(self._build_features())
        self.column.add(self._build_memory())
        self.column.add(self._build_data())
        self.column.add_stretch()

        scroll.setWidget(host)
        root.addWidget(scroll)

    # -- appearance -------------------------------------------------------
    def _build_appearance(self) -> QWidget:
        card = SectionCard(
            "Appearance",
            "The whole interface is generated from one design-token set, so themes and type scale apply everywhere at once.",
        )

        self.theme_select = Select(
            card,
            options=[("Dark", "dark"), ("Light", "light")],
            width=170,
        )
        self.theme_select.set_value(str(self.db.get_preference("theme", "dark")))
        self.theme_select.currentIndexChanged.connect(self._on_theme_selected)
        card.content.addWidget(
            SettingRow("Theme", "Switch between the dark and light palettes.", self.theme_select, card)
        )

        self.scale_select = Select(
            card,
            options=[
                ("Compact · 92%", 0.92),
                ("Default · 100%", 1.0),
                ("Comfortable · 108%", 1.08),
            ],
            width=190,
        )
        current_scale = self.db.get_float("font_scale", 1.0)
        closest = min((0.92, 1.0, 1.08), key=lambda value: abs(value - current_scale))
        self.scale_select.set_value(closest)
        self.scale_select.currentIndexChanged.connect(self._on_scale_selected)
        card.content.addWidget(
            SettingRow("Interface scale", "Adjust type and spacing without restarting.", self.scale_select, card)
        )

        self.timestamps_toggle = ToggleSwitch(
            card, checked=self.db.get_bool("show_timestamps", True)
        )
        self.timestamps_toggle.toggled.connect(self._on_timestamps_toggled)
        card.content.addWidget(
            SettingRow(
                "Message timestamps",
                "Show the local time under every chat message.",
                self.timestamps_toggle,
                card,
            )
        )
        return card

    # -- personality ------------------------------------------------------
    def _build_personality(self) -> QWidget:
        card = SectionCard(
            "Personality",
            "R-AGI's voice comes from template pools. Higher levels add more commentary, never fewer facts.",
        )
        options = [
            (f"{level} · {LEVEL_NAMES[level]}", level)
            for level in range(MIN_SARCASM, MAX_SARCASM + 1)
        ]
        self.sarcasm_select = Select(card, options=options, width=190)
        self.sarcasm_select.set_value(self.brain.personality.level)
        self.sarcasm_select.currentIndexChanged.connect(self._on_sarcasm_selected)
        card.content.addWidget(
            SettingRow("Sarcasm level", "1 is warm and reassuring; 5 is maximum snark.", self.sarcasm_select, card)
        )

        self.sarcasm_help = QLabel("", card)
        self.sarcasm_help.setObjectName("HintLabel")
        self.sarcasm_help.setWordWrap(True)
        card.content.addWidget(self.sarcasm_help)
        self._update_sarcasm_help()
        return card

    # -- voice ------------------------------------------------------------
    def _build_voice(self) -> QWidget:
        card = SectionCard(
            "Voice",
            "Both voice features are optional, entirely offline, and degrade gracefully when unavailable.",
        )

        self.tts_toggle = ToggleSwitch(card, checked=self.db.get_bool("tts_enabled", False))
        self.tts_toggle.toggled.connect(self._on_tts_toggled)
        card.content.addWidget(
            SettingRow(
                "Speak replies",
                "Use the system speech engine (pyttsx3 / SAPI5). No audio leaves this machine.",
                self.tts_toggle,
                card,
            )
        )

        self.tts_rate_select = Select(
            card,
            options=[("Slow", 140), ("Normal", 175), ("Fast", 215)],
            width=150,
        )
        rate = self.db.get_int("tts_rate", 175)
        self.tts_rate_select.set_value(min((140, 175, 215), key=lambda value: abs(value - rate)))
        self.tts_rate_select.currentIndexChanged.connect(self._on_rate_selected)
        card.content.addWidget(
            SettingRow("Speaking rate", "Words per minute for spoken replies.", self.tts_rate_select, card)
        )

        self.test_voice_button = SecondaryButton(
            "Test voice", card, icon_name="volume", size="sm"
        )
        self.test_voice_button.clicked.connect(self._test_voice)
        test_row = SettingRow(
            "Test the speech engine",
            "Speaks a short sample so you can check volume and voice availability.",
            self.test_voice_button,
            card,
        )
        card.content.addWidget(test_row)

        self.voice_input_toggle = ToggleSwitch(
            card, checked=self.db.get_bool("voice_input_enabled", False)
        )
        self.voice_input_toggle.toggled.connect(self._on_voice_input_toggled)
        card.content.addWidget(
            SettingRow(
                "Microphone input",
                "Offline speech-to-text via Vosk. Requires the optional packages and a local model.",
                self.voice_input_toggle,
                card,
            )
        )

        self.model_path_input = TextInput(
            "Path to an unzipped Vosk model folder",
            card,
            text=str(self.db.get_preference("vosk_model_path", "") or ""),
        )
        self.model_path_input.editingFinished.connect(self._on_model_path_committed)
        self.browse_model_button = SecondaryButton(
            "Browse", card, icon_name="folder", size="sm"
        )
        self.browse_model_button.clicked.connect(self._browse_model)
        model_control = QWidget(card)
        model_layout = QHBoxLayout(model_control)
        model_layout.setContentsMargins(0, 0, 0, 0)
        model_layout.setSpacing(tokens.SPACING["sm"])
        model_layout.addWidget(self.model_path_input, 1)
        model_layout.addWidget(self.browse_model_button, 0)
        model_control.setFixedWidth(400)
        card.content.addWidget(
            SettingRow(
                "Vosk model folder",
                "Download a model such as vosk-model-small-en-us-0.15, unzip it inside the project, and select that folder.",
                model_control,
                card,
            )
        )

        self.voice_status = QLabel("", card)
        self.voice_status.setObjectName("HintLabel")
        self.voice_status.setWordWrap(True)
        card.content.addWidget(self.voice_status)

        self._refresh_voice_status()
        return card

    # -- documents --------------------------------------------------------
    def _build_documents(self) -> QWidget:
        card = SectionCard(
            "Documents",
            "Cross-document questions are scored locally against the files you imported on the Documents page.",
        )

        self.citations_toggle = ToggleSwitch(
            card, checked=self.db.get_bool("document_citations", True)
        )
        self.citations_toggle.toggled.connect(self._on_citations_toggled)
        card.content.addWidget(
            SettingRow(
                "Multi-document Q&A with citations",
                "Answer questions across every imported file, quoting the matching sentence with its page or line. Switch it off to disable the feature.",
                self.citations_toggle,
                card,
            )
        )

        self.citations_help = QLabel("", card)
        self.citations_help.setObjectName("HintLabel")
        self.citations_help.setWordWrap(True)
        card.content.addWidget(self.citations_help)
        self._update_citations_help()
        return card

    # -- chat -------------------------------------------------------------
    def _build_chat(self) -> QWidget:
        card = SectionCard(
            "Chat",
            "Composer and transcript behaviour, stored with the rest of the preferences.",
        )

        self.send_on_enter_toggle = ToggleSwitch(
            card, checked=self.db.get_bool("send_on_enter", True)
        )
        self.send_on_enter_toggle.toggled.connect(self._on_send_on_enter_toggled)
        card.content.addWidget(
            SettingRow(
                "Send on Enter",
                "Enter sends the message and Shift+Enter starts a new line. Switched off, Enter adds a line and Ctrl+Enter sends.",
                self.send_on_enter_toggle,
                card,
            )
        )

        self.typing_indicator_toggle = ToggleSwitch(
            card, checked=self.db.get_bool("typing_indicator", True)
        )
        self.typing_indicator_toggle.toggled.connect(self._on_typing_indicator_toggled)
        card.content.addWidget(
            SettingRow(
                "Typing indicator",
                "Show an animated placeholder while an answer is being computed.",
                self.typing_indicator_toggle,
                card,
            )
        )
        return card

    # -- features ---------------------------------------------------------
    def _build_features(self) -> QWidget:
        card = SectionCard(
            "Features",
            "Rollout flags from config.FEATURES. Each switch writes its persisted preference and applies to the running engines at once.",
        )

        self.feature_toggles: dict[str, ToggleSwitch] = {}
        for name, title, description in FEATURE_ROWS:
            key = f"{config.FEATURE_PREFERENCE_PREFIX}{name}"
            toggle = ToggleSwitch(
                card, checked=self.db.get_bool(key, config.FEATURES[name])
            )
            toggle.toggled.connect(
                lambda checked, flag=name: self._on_feature_toggled(flag, checked)
            )
            self.feature_toggles[name] = toggle
            card.content.addWidget(SettingRow(title, description, toggle, card))

        card.content.addWidget(
            InfoRow(
                "Router",
                "Always on · structural in this build",
                card,
            )
        )
        return card

    # -- memory -----------------------------------------------------------
    def _build_memory(self) -> QWidget:
        card = SectionCard(
            "Memory",
            "Only facts you explicitly save are stored. Credentials and financial details are refused.",
        )

        header = QWidget(card)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(tokens.SPACING["md"])
        self.memory_count_label = QLabel("0 saved facts", header)
        self.memory_count_label.setObjectName("MutedLabel")
        header_layout.addWidget(self.memory_count_label, 1)
        self.clear_memory_button = DangerGhostButton("Clear all", header, size="sm", icon_name="trash")
        self.clear_memory_button.clicked.connect(self._clear_memory)
        header_layout.addWidget(self.clear_memory_button, 0)
        card.content.addWidget(header)

        self.memory_container = QWidget(card)
        self.memory_layout = QVBoxLayout(self.memory_container)
        self.memory_layout.setContentsMargins(0, 0, 0, 0)
        self.memory_layout.setSpacing(tokens.SPACING["sm"])
        card.content.addWidget(self.memory_container)

        self.memory_empty_label = QLabel(
            "Nothing saved yet. Try `remember that I prefer code examples over theory` in chat.",
            card,
        )
        self.memory_empty_label.setObjectName("HintLabel")
        self.memory_empty_label.setWordWrap(True)
        card.content.addWidget(self.memory_empty_label)
        self._refresh_memory()
        return card

    # -- data -------------------------------------------------------------
    def _build_data(self) -> QWidget:
        card = SectionCard(
            "Data & maintenance",
            "Conversations, memories, documents and preferences all live inside this project folder.",
        )
        self.data_rows: dict[str, InfoRow] = {}
        for key, label, value in (
            ("project", "Project folder", str(config.PROJECT_ROOT)),
            ("data", "Data folder", str(config.DATA_DIR)),
            ("database", "Database", str(config.DATABASE_PATH)),
            ("size", "Database size", "—"),
            ("version", "Version", f"{config.APP_VERSION} · {config.APP_BUILD}"),
        ):
            row = InfoRow(label, value, card, selectable=True)
            self.data_rows[key] = row
            card.content.addWidget(row)

        self.archive_export_button = SecondaryButton(
            "Export archive", card, icon_name="download", size="sm"
        )
        self.archive_export_button.clicked.connect(self._export_archive)
        card.content.addWidget(
            SettingRow(
                "Export archive",
                "Save conversations, documents, memories and settings as one JSON file.",
                self.archive_export_button,
                card,
            )
        )

        self.archive_import_button = SecondaryButton(
            "Import archive", card, icon_name="file", size="sm"
        )
        self.archive_import_button.clicked.connect(self._import_archive)
        card.content.addWidget(
            SettingRow(
                "Import archive",
                "Merge a backup exported by R-AGI. Imported items get new ids, "
                "so importing the same file again duplicates them.",
                self.archive_import_button,
                card,
            )
        )

        actions = QWidget(card)
        action_layout = QHBoxLayout(actions)
        action_layout.setContentsMargins(0, 0, 0, 0)
        action_layout.setSpacing(tokens.SPACING["md"])
        open_button = SecondaryButton("Open data folder", actions, icon_name="folder", size="sm")
        open_button.clicked.connect(self._open_data_folder)
        action_layout.addWidget(open_button)
        reset_button = DangerGhostButton("Reset preferences", actions, size="sm")
        reset_button.clicked.connect(self._reset_preferences)
        action_layout.addWidget(reset_button)
        action_layout.addStretch(1)
        card.content.addWidget(actions)

        about = QLabel(
            f"{config.APP_FULL_NAME} ({config.APP_NAME}) is a rule-based desktop assistant. "
            f"{config.DISCLAIMER}",
            card,
        )
        about.setObjectName("CardDescription")
        about.setWordWrap(True)
        card.content.addWidget(Divider(card))
        card.content.addWidget(about)
        return card

    # -- live refresh -----------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().showEvent(event)
        self._refresh_memory()
        self._refresh_voice_status()
        self._refresh_data_rows()
        self._update_citations_help()
        self._sync_chat_toggles()
        self._sync_feature_toggles()

    def _refresh_data_rows(self) -> None:
        try:
            size = self.db.path.stat().st_size
        except OSError:
            size = 0
        self.data_rows["size"].set_value(format_bytes(size))

    def _refresh_memory(self) -> None:
        clear_layout(self.memory_layout)
        self._memory_widgets = []
        facts = self.brain.memory.all(limit=40)
        for fact in facts[:12]:
            row = MemoryRow(fact, self.memory_container)
            row.delete_requested.connect(self._delete_memory)
            self.memory_layout.addWidget(row)
            self._memory_widgets.append(row)
        # `facts` is capped for display; the label and the "and N more" hint
        # must reflect the real stored total.
        count = self.brain.memory.count()
        self.memory_count_label.setText(
            f"{count} saved {'fact' if count == 1 else 'facts'}"
        )
        self.memory_empty_label.setVisible(count == 0)
        self.clear_memory_button.setEnabled(count > 0)
        if count > 12:
            more = QLabel(f"… and {count - 12} more. Use `/recall` to see everything.", self.memory_container)
            more.setObjectName("HintLabel")
            self.memory_layout.addWidget(more)
            self._memory_widgets.append(more)

    def _sync_chat_toggles(self) -> None:
        """Re-read chat preferences, so a change made in the web client shows here."""

        for toggle, key in (
            (self.send_on_enter_toggle, "send_on_enter"),
            (self.typing_indicator_toggle, "typing_indicator"),
        ):
            toggle.blockSignals(True)
            toggle.setChecked(self.db.get_bool(key, True))
            toggle.blockSignals(False)

    def _sync_feature_toggles(self) -> None:
        for name, toggle in self.feature_toggles.items():
            key = f"{config.FEATURE_PREFERENCE_PREFIX}{name}"
            toggle.blockSignals(True)
            toggle.setChecked(self.db.get_bool(key, config.FEATURES[name]))
            toggle.blockSignals(False)

    def _refresh_voice_status(self) -> None:
        model_path = str(self.db.get_preference("vosk_model_path", "") or "")
        capabilities = self.voice.capabilities(model_path=model_path)
        tts = "ready" if capabilities.tts else "pyttsx3 not installed"
        if capabilities.stt:
            stt = capabilities.stt_detail
        else:
            stt = "optional add-ons not installed"
        self.voice_status.setText(
            f"Text-to-speech: {tts} · Microphone: {stt}\n"
            "Install extras with <span style='font-family: Consolas'>"
            "python -m pip install pyttsx3</span>, or vosk and sounddevice. "
            "Nothing is sent online."
        )
        self.test_voice_button.setEnabled(capabilities.tts)

    # -- handlers ---------------------------------------------------------
    def _on_theme_selected(self, _index: int = 0) -> None:
        mode = str(self.theme_select.value() or "dark")
        self.db.set_preference("theme", mode)
        self.theme_requested.emit(mode)

    def _on_scale_selected(self, _index: int = 0) -> None:
        scale = float(self.scale_select.value() or 1.0)
        self.db.set_preference("font_scale", scale)
        self.theme_manager.set_scale(scale)
        self.toasts.info("Interface scale updated.")

    def _on_timestamps_toggled(self, checked: bool) -> None:
        self.db.set_preference("show_timestamps", bool(checked))
        self.timestamps_changed.emit(bool(checked))

    def _on_send_on_enter_toggled(self, checked: bool) -> None:
        self.db.set_preference("send_on_enter", bool(checked))
        self.send_on_enter_changed.emit(bool(checked))

    def _on_typing_indicator_toggled(self, checked: bool) -> None:
        self.db.set_preference("typing_indicator", bool(checked))
        self.typing_indicator_changed.emit(bool(checked))

    def _on_feature_toggled(self, name: str, checked: bool) -> None:
        enabled = bool(checked)
        self.db.set_preference(f"{config.FEATURE_PREFERENCE_PREFIX}{name}", enabled)
        self.brain.apply_feature_flags({name: enabled})
        title = _FEATURE_TITLES.get(name, name)
        self.toasts.info(f"{title} {'enabled' if enabled else 'disabled'}.")

    def _on_sarcasm_selected(self, _index: int = 0) -> None:
        level = int(self.sarcasm_select.value() or 3)
        self.db.set_preference("sarcasm_level", level)
        self.brain.set_sarcasm_level(level)
        self._update_sarcasm_help()
        self.sarcasm_changed.emit(level)
        self.toasts.success(f"Personality set to {LEVEL_NAMES.get(level, 'Balanced')}.")

    def _update_sarcasm_help(self) -> None:
        level = self.brain.personality.level
        self.sarcasm_help.setText(
            f"Currently <b>{LEVEL_NAMES.get(level, 'Balanced')}</b> — "
            f"{LEVEL_DESCRIPTIONS.get(level, '')}"
        )

    def _on_citations_toggled(self, checked: bool) -> None:
        self.brain.set_document_citations(bool(checked))
        self._update_citations_help()
        if checked:
            self.toasts.success("Document Q&A enabled.")
        else:
            self.toasts.info("Document Q&A disabled. Existing files are untouched.")

    def _update_citations_help(self) -> None:
        if self.brain.document_citations:
            documents = self.db.list_documents(limit=30)
            self.citations_help.setText(
                f"Currently <b>on</b> — {len(documents)} "
                f"{'file' if len(documents) == 1 else 'files'} available. "
                "Ask “what do my documents say about …” in chat."
            )
        else:
            self.citations_help.setText(
                "Currently <b>off</b> — questions about your documents get a pointer back here "
                "instead of an answer."
            )

    def _on_tts_toggled(self, checked: bool) -> None:
        self.db.set_preference("tts_enabled", bool(checked))
        self.tts_changed.emit(bool(checked))
        if checked and not self.voice.tts.available():
            self.toasts.warning("Text-to-speech needs pyttsx3. Install it, then restart R-AGI.")

    def _on_rate_selected(self, _index: int = 0) -> None:
        rate = int(self.tts_rate_select.value() or 175)
        self.db.set_preference("tts_rate", rate)

    def _on_voice_input_toggled(self, checked: bool) -> None:
        capabilities = self.voice.capabilities(
            model_path=str(self.db.get_preference("vosk_model_path", "") or "")
        )
        if checked and not capabilities.stt:
            self.voice_input_toggle.blockSignals(True)
            self.voice_input_toggle.setChecked(False)
            self.voice_input_toggle.blockSignals(False)
            self.toasts.warning(
                "Microphone input needs `vosk` and `sounddevice`, plus a local model. "
                "See README > Voice."
            )
            return
        self.db.set_preference("voice_input_enabled", bool(checked))
        if checked:
            self.toasts.success("Microphone input enabled. Set a model folder below.")

    def _test_voice(self) -> None:
        if not self.voice.tts.available():
            self.toasts.warning("Text-to-speech is not installed (pyttsx3).")
            return
        self.test_voice_button.setEnabled(False)
        rate = self.db.get_int("tts_rate", 175)
        self.toasts.info("Speaking a sample…")
        self.runner.run(
            self.voice.tts.speak,
            "Systems nominal. I am R-AGI, your local rule engine.",
            rate=rate,
            on_result=lambda _result: self.test_voice_button.setEnabled(True),
            on_error=self._on_voice_test_error,
        )

    def _on_voice_test_error(self, message: str) -> None:
        self.test_voice_button.setEnabled(True)
        self.toasts.warning(message[:240] or "The speech engine failed.")

    def _browse_model(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Choose a Vosk model folder", str(config.PROJECT_ROOT)
        )
        if not folder:
            return
        self.model_path_input.setText(folder)
        self._on_model_path_committed()

    def _on_model_path_committed(self) -> None:
        path = self.model_path_input.text().strip()
        self.db.set_preference("vosk_model_path", path)
        if not path:
            self.toasts.info("Model path cleared.")
            self._refresh_voice_status()
            return
        if self.voice.stt.model_configured(path):
            self.toasts.success("Offline speech model found.")
        else:
            self.toasts.warning(
                "That folder doesn't look like a Vosk model (missing a conf folder)."
            )
        self._refresh_voice_status()

    def _delete_memory(self, memory_id: int) -> None:
        if self.brain.memory.forget_id(memory_id):
            self._refresh_memory()
            self.memory_changed.emit()
            self.toasts.success("Memory removed.")

    def _clear_memory(self) -> None:
        count = self.brain.memory.count()
        if count == 0:
            return
        confirmed = ConfirmDialog.ask(
            self,
            "Clear all memories?",
            f"This removes all {count} saved facts from the database. "
            "Conversations are not affected. This cannot be undone.",
            confirm_text="Clear memories",
        )
        if not confirmed:
            return
        removed = self.brain.memory.clear()
        self._refresh_memory()
        self.memory_changed.emit()
        self.toasts.success(f"Cleared {removed} saved facts.")

    def _export_archive(self) -> None:
        filename = f"r-agi-archive-{datetime.now().date().isoformat()}.json"
        path, _selected = QFileDialog.getSaveFileName(
            self,
            "Export archive",
            str(config.DATA_DIR / filename),
            "JSON (*.json)",
        )
        if not path:
            return
        try:
            Path(path).write_text(
                json.dumps(export_archive(self.db), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as error:
            self.toasts.error(f"Could not save the archive: {error}")
            return
        self.toasts.success(f"Exported archive to {path}.")

    def _import_archive(self) -> None:
        path, _selected = QFileDialog.getOpenFileName(
            self,
            "Import archive",
            str(config.DATA_DIR),
            "JSON (*.json);;All files (*)",
        )
        if not path:
            return
        try:
            archive = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            # The file never reached the importer; show what failed, plainly.
            self.toasts.error(str(error))
            return
        confirmed = ConfirmDialog.ask(
            self,
            "Import this archive?",
            "Import merges this archive into the current data. Conversations, "
            "documents, memories and settings are added with new ids, so "
            "importing the same file again creates duplicates.",
            confirm_text="Import archive",
            tone="warning",
        )
        if not confirmed:
            return
        try:
            counts = import_archive(self.db, archive)
        except ArchiveError as error:
            # The bridge's wording, shown as sent. No success is claimed.
            self.toasts.error(str(error))
            return
        except (TypeError, ValueError) as error:
            self.toasts.error(str(error))
            return

        def amount(key: str, one: str, many: str) -> str:
            count = counts.get(key, 0)
            return f"{count} {one if count == 1 else many}"

        self.toasts.success(
            "Imported "
            f"{amount('conversations', 'conversation', 'conversations')}, "
            f"{amount('messages', 'message', 'messages')}, "
            f"{amount('documents', 'document', 'documents')}, "
            f"{amount('memories', 'memory', 'memories')}, and "
            f"{amount('settings', 'setting', 'settings')}."
        )
        self._refresh_memory()
        self.memory_changed.emit()
        self._refresh_data_rows()
        self._sync_chat_toggles()
        self._sync_feature_toggles()
        self._update_citations_help()
        self.sync_theme(str(self.db.get_preference("theme", "dark")))

    def _open_data_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(config.DATA_DIR)))

    def _reset_preferences(self) -> None:
        confirmed = ConfirmDialog.ask(
            self,
            "Reset preferences?",
            "Appearance, personality, voice, chat and feature settings return to their defaults. "
            "Conversations, memories and documents are untouched.",
            confirm_text="Reset",
            tone="warning",
        )
        if not confirmed:
            return
        for key, value in config.DEFAULT_SETTINGS.items():
            self.db.set_preference(key, value)
        self.theme_manager.set_scale(1.0)
        self.theme_requested.emit("dark")
        self.sarcasm_changed.emit(3)
        self.timestamps_changed.emit(True)
        self.tts_changed.emit(False)
        self.sync_theme("dark")
        self.scale_select.blockSignals(True)
        self.scale_select.set_value(1.0)
        self.scale_select.blockSignals(False)
        self.sarcasm_select.blockSignals(True)
        self.sarcasm_select.set_value(3)
        self.sarcasm_select.blockSignals(False)
        self.tts_toggle.blockSignals(True)
        self.tts_toggle.setChecked(False)
        self.tts_toggle.blockSignals(False)
        self.timestamps_toggle.blockSignals(True)
        self.timestamps_toggle.setChecked(True)
        self.timestamps_toggle.blockSignals(False)
        self.voice_input_toggle.blockSignals(True)
        self.voice_input_toggle.setChecked(False)
        self.voice_input_toggle.blockSignals(False)
        self.send_on_enter_toggle.blockSignals(True)
        self.send_on_enter_toggle.setChecked(bool(config.DEFAULT_SETTINGS["send_on_enter"]))
        self.send_on_enter_toggle.blockSignals(False)
        self.typing_indicator_toggle.blockSignals(True)
        self.typing_indicator_toggle.setChecked(
            bool(config.DEFAULT_SETTINGS["typing_indicator"])
        )
        self.typing_indicator_toggle.blockSignals(False)
        self.send_on_enter_changed.emit(bool(config.DEFAULT_SETTINGS["send_on_enter"]))
        self.typing_indicator_changed.emit(bool(config.DEFAULT_SETTINGS["typing_indicator"]))
        for name, toggle in self.feature_toggles.items():
            default = config.FEATURES[name]
            self.db.set_preference(f"{config.FEATURE_PREFERENCE_PREFIX}{name}", default)
            toggle.blockSignals(True)
            toggle.setChecked(default)
            toggle.blockSignals(False)
        self.brain.apply_feature_flags(dict(config.FEATURES))
        self.citations_toggle.blockSignals(True)
        self.citations_toggle.setChecked(True)
        self.citations_toggle.blockSignals(False)
        self.brain.set_document_citations(True)
        self._update_citations_help()
        self.model_path_input.setText("")
        self.brain.set_sarcasm_level(3)
        self._update_sarcasm_help()
        self._refresh_voice_status()
        self.toasts.success("Preferences reset to defaults.")

    # -- external sync ----------------------------------------------------
    def sync_theme(self, mode: str) -> None:
        self.theme_select.blockSignals(True)
        self.theme_select.set_value(mode)
        self.theme_select.blockSignals(False)

    def sync_tts(self, enabled: bool) -> None:
        self.tts_toggle.blockSignals(True)
        self.tts_toggle.setChecked(enabled)
        self.tts_toggle.blockSignals(False)


__all__ = ["SettingsPage", "SettingRow"]
