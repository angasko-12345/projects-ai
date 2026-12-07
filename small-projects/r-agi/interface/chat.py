"""Chat page: conversation transcript, composer, attachments and voice."""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from config import APP_NAME
from core.brain import AssistantReply, Brain
from database.database import Database, DocumentRecord
from design import tokens
from design.components import (
    Badge,
    ChatMessage,
    GhostButton,
    IconButton,
    ScrollArea,
    ScrollColumn,
    TypingIndicator,
    BaseButton,
)
from design.components.base import repolish
from design.richtext import strip_markdown
from design.theme_manager import get_theme_manager
from features.voice import VoiceService
from interface.workers import TaskRunner

logger = logging.getLogger(__name__)

_WELCOME_PROMPTS: tuple[str, ...] = (
    "Solve 2x + 3 = 7",
    "What is photosynthesis?",
    "Plot sin(x) from -6 to 6",
    "Explain SQLite",
)

#: One badge per distinct recorded source kind, in this fixed order. Mirrors
#: ``badgeForMessage`` in the web client's ``lib/provenance.ts``: the labels
#: are the same, only the badge tone vocabulary differs between clients.
_SOURCE_BADGES: tuple[tuple[str, str, str], ...] = (
    ("fact", "Structured fact", "neutral"),
    ("math", "SymPy · exact", "neutral"),
    ("document", "Document citation", "neutral"),
    ("knowledge", "Curated knowledge", "neutral"),
    ("rule", "Derived by rule", "neutral"),
    ("memory", "Memory", "neutral"),
    ("diagnostics", "Diagnostics", "neutral"),
    ("task", "Task", "neutral"),
    ("acquisition", "Acquisition", "neutral"),
)


def provenance_badges(kind: object, sources: object) -> list[tuple[str, str]]:
    """Badges for one assistant message, from its kind and recorded sources.

    ``sources`` may be live ``SourceRef`` objects or the dicts persisted in
    message meta; anything else is ignored, so malformed stored meta falls
    back to the kind-based rules instead of inventing a source. There is no
    confidence here: a reply's constant 1.0 is a deterministic status, not a
    probability, and is never shown.
    """

    if kind == "fallback":
        return [("No answer", "error")]

    recognised = {source_kind for source_kind, _label, _tone in _SOURCE_BADGES}
    present: set[str] = set()
    if isinstance(sources, (list, tuple)):
        for entry in sources:
            if isinstance(entry, dict):
                entry_kind = entry.get("kind")
            else:
                entry_kind = getattr(entry, "kind", None)
            if isinstance(entry_kind, str) and entry_kind in recognised:
                present.add(entry_kind)

    badges = [
        (label, tone)
        for source_kind, label, tone in _SOURCE_BADGES
        if source_kind in present
    ]
    if badges:
        return badges
    if kind == "document":
        return [("Document", "neutral")]
    if kind in {"knowledge", "math", "plot"}:
        return [("Unknown source", "neutral")]
    return []


class WelcomePanel(QWidget):
    """Empty-state invitation with one-click example prompts."""

    prompt_selected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("WelcomePanel")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, tokens.SPACING["4xl"], 0, tokens.SPACING["2xl"])
        root.setSpacing(tokens.SPACING["lg"])
        root.addStretch(1)

        centre = QHBoxLayout()
        centre.addStretch(1)
        card = QWidget(self)
        card.setMaximumWidth(560)
        content = QVBoxLayout(card)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(tokens.SPACING["lg"])

        from design.components import BrandMark

        mark_row = QHBoxLayout()
        mark_row.addStretch(1)
        mark_row.addWidget(BrandMark(card, size=58))
        mark_row.addStretch(1)
        content.addLayout(mark_row)

        badge_row = QHBoxLayout()
        badge_row.addStretch(1)
        badge_row.addWidget(Badge("RULE-BASED · OFFLINE", card, tone="accent"))
        badge_row.addStretch(1)
        content.addLayout(badge_row)

        title = QLabel("What can I compute for you?", card)
        title.setObjectName("ChatEmptyTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        content.addWidget(title)

        body = QLabel(
            "Mathematics, curated knowledge, documents, memory and system checks. "
            "Every answer comes from local rules — no model, no cloud, no guessing.",
            card,
        )
        body.setObjectName("ChatEmptyBody")
        body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body.setWordWrap(True)
        content.addWidget(body)

        grid = QGridLayout()
        grid.setContentsMargins(0, tokens.SPACING["sm"], 0, 0)
        grid.setSpacing(tokens.SPACING["md"])
        for index, prompt in enumerate(_WELCOME_PROMPTS):
            button = BaseButton(prompt, card, role="suggestion", size="md")
            button.setMinimumHeight(40)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, text=prompt: self.prompt_selected.emit(text))
            grid.addWidget(button, index // 2, index % 2)
        content.addLayout(grid)

        hint = QLabel(
            "Ctrl+N new chat · Ctrl+K palette · Ctrl+, settings · /help for commands",
            card,
        )
        hint.setObjectName("HintLabel")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        content.addWidget(hint)

        centre.addWidget(card, 0)
        centre.addStretch(1)
        root.addLayout(centre)
        root.addStretch(2)


class ChatPage(QWidget):
    """The primary conversation surface."""

    conversation_updated = Signal()
    action_requested = Signal(str, object)
    speak_requested = Signal(str)
    stop_speech_requested = Signal()
    export_requested = Signal()

    def __init__(
        self,
        database: Database,
        brain: Brain,
        runner: TaskRunner,
        toasts,
        voice: VoiceService,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.db = database
        self.brain = brain
        self.runner = runner
        self.toasts = toasts
        self.voice = voice

        self.current_conversation_id: str | None = None
        self._busy = False
        self._messages: list[ChatMessage] = []
        self._typing: TypingIndicator | None = None
        self._typing_timer = QTimer(self)
        self._typing_timer.setSingleShot(True)
        self._typing_timer.setInterval(150)
        self._typing_timer.timeout.connect(self._show_typing)
        self._show_timestamps = database.get_bool("show_timestamps", True)
        self._typing_enabled = database.get_bool("typing_indicator", True)
        self._tts_enabled = database.get_bool("tts_enabled", False)
        self._listening = False
        self._stop_event: threading.Event | None = None
        self._active_document: DocumentRecord | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_header())
        root.addWidget(self._build_transcript(), 1)
        root.addWidget(self._build_composer())

        self._apply_tts_state()
        get_theme_manager().theme_changed.connect(self._apply_theme)

    # -- construction -----------------------------------------------------
    def _build_header(self) -> QWidget:
        header = QFrame(self)
        header.setObjectName("ChatHeader")
        header.setFixedHeight(tokens.LAYOUT["header_height"])

        row = QHBoxLayout(header)
        row.setContentsMargins(
            tokens.SPACING["3xl"], 0, tokens.SPACING["2xl"], 0
        )
        row.setSpacing(tokens.SPACING["lg"])

        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(tokens.SPACING["xxs"])

        self.title_label = QLabel("New conversation", header)
        self.title_label.setObjectName("HeaderTitle")
        text_column.addWidget(self.title_label)

        self.subtitle_label = QLabel("Rule-based engine · local and offline", header)
        self.subtitle_label.setObjectName("HeaderSubtitle")
        text_column.addWidget(self.subtitle_label)
        row.addLayout(text_column, 1)

        self.document_chip = QLabel("", header)
        self.document_chip.setObjectName("DocumentChip")
        self.document_chip.setVisible(False)
        row.addWidget(self.document_chip, 0, Qt.AlignmentFlag.AlignVCenter)

        status = Badge("LOCAL", header, tone="success")
        row.addWidget(status, 0, Qt.AlignmentFlag.AlignVCenter)

        self.stop_speech_button = IconButton(
            "stop",
            header,
            tooltip="Stop speaking",
            size=tokens.COMPONENT_SIZES["icon_button_sm"],
            icon_size=tokens.ICON_SIZES["sm"],
            role="error",
        )
        self.stop_speech_button.clicked.connect(self.stop_speech_requested.emit)
        self.stop_speech_button.hide()
        row.addWidget(self.stop_speech_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self.export_button = GhostButton(
            "Export",
            header,
            icon_name="download",
            icon_size=tokens.ICON_SIZES["sm"],
            size="sm",
            tooltip="Save this conversation as Markdown",
        )
        self.export_button.clicked.connect(self.export_requested.emit)
        row.addWidget(self.export_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self.clear_button = GhostButton(
            "Clear",
            header,
            icon_name="trash",
            icon_size=tokens.ICON_SIZES["sm"],
            size="sm",
            tooltip="Clear this conversation  (Ctrl+L)",
        )
        self.clear_button.clicked.connect(self._request_clear)
        row.addWidget(self.clear_button, 0, Qt.AlignmentFlag.AlignVCenter)

        return header

    def _build_transcript(self) -> QWidget:
        self.scroll = ScrollArea(self, object_name="MessageScroll")
        host = QWidget(self.scroll)
        host_layout = QHBoxLayout(host)
        host_layout.setContentsMargins(
            tokens.SPACING["3xl"], tokens.SPACING["md"], tokens.SPACING["3xl"], tokens.SPACING["xl"]
        )
        host_layout.setSpacing(0)

        host_layout.addStretch(1)
        self.column = ScrollColumn(host, spacing="xs")
        self.column.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.column.setMaximumWidth(tokens.LAYOUT["chat_max_width"])
        host_layout.addWidget(self.column, 1)
        host_layout.addStretch(1)

        self.welcome = WelcomePanel(self.column)
        self.welcome.prompt_selected.connect(self._submit)
        self.column.add(self.welcome)
        self.column.add_stretch()

        self.scroll.setWidget(host)
        return self.scroll

    def _build_composer(self) -> QWidget:
        from design.components import Composer

        area = QFrame(self)
        area.setObjectName("ComposerArea")
        layout = QVBoxLayout(area)
        layout.setContentsMargins(
            tokens.SPACING["3xl"], tokens.SPACING["lg"], tokens.SPACING["3xl"], tokens.SPACING["2xl"]
        )
        layout.setSpacing(tokens.SPACING["sm"])

        self.document_row = QWidget(area)
        doc_row = QHBoxLayout(self.document_row)
        doc_row.setContentsMargins(0, 0, 0, 0)
        doc_row.setSpacing(tokens.SPACING["sm"])
        self.document_label = QLabel("", self.document_row)
        self.document_label.setObjectName("DocumentChip")
        doc_row.addWidget(self.document_label, 0)
        self.clear_document_button = IconButton(
            "x",
            self.document_row,
            tooltip="Stop using this document",
            size=22,
            icon_size=tokens.ICON_SIZES["xs"],
            role="muted",
        )
        self.clear_document_button.clicked.connect(self._clear_document)
        doc_row.addWidget(self.clear_document_button, 0)
        doc_row.addStretch(1)
        self.document_row.hide()
        layout.addWidget(self.document_row)

        self.composer = Composer(area)
        self.composer.set_send_on_enter(self.db.get_bool("send_on_enter", True))
        self.composer.submitted.connect(self._submit)
        self.composer.mic_button.clicked.connect(self._toggle_dictation)
        self.composer.speak_button.toggled.connect(self._on_speaker_toggled)
        layout.addWidget(self.composer)

        footer = QLabel(
            f"{APP_NAME} is a rule engine, not a language model. Answers are computed locally.",
            area,
        )
        footer.setObjectName("HintLabel")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(footer)
        return area

    # -- conversation lifecycle -------------------------------------------
    def load_conversation(self, conversation_id: str) -> None:
        self.current_conversation_id = conversation_id
        conversation = self.db.get_conversation(conversation_id)
        self.title_label.setText(conversation.title if conversation else "New conversation")
        self.title_label.setToolTip(conversation.title if conversation else "")
        count = self.db.message_count(conversation_id)
        self.subtitle_label.setText(
            f"{count} message{'s' if count != 1 else ''} · local and offline"
        )
        self._active_document = None
        self.document_row.hide()
        self.document_chip.hide()
        self.refresh_from_db()
        self.composer.focus()

    def refresh_from_db(self) -> None:
        self._clear_message_widgets()
        cid = self.current_conversation_id
        if not cid:
            self.welcome.show()
            return
        messages = self.db.messages_for(cid)
        for stored in messages:
            meta = stored.meta if isinstance(stored.meta, dict) else {}
            message = self._make_message(
                stored.role,
                stored.content,
                timestamp=stored.created_at,
                image_path=meta.get("image_path"),
                message_id=stored.id,
                badges=(
                    provenance_badges(stored.kind, meta.get("sources"))
                    if stored.role == "assistant"
                    else []
                ),
            )
            self._insert_widget(message)
            self._messages.append(message)
        self.welcome.setVisible(not self._messages)
        self._scroll_to_bottom()

    def _make_message(
        self,
        role: str,
        text: str,
        *,
        timestamp=None,
        image_path: str | None = None,
        message_id: int | None = None,
        tone: str | None = None,
        badges: list[tuple[str, str]] | None = None,
    ) -> ChatMessage:
        message = ChatMessage(
            role,
            text,
            self.column,
            timestamp=timestamp,
            image_path=image_path,
            message_id=message_id,
            tone=tone,
        )
        if badges and role == "assistant":
            meta_layout = message.meta.layout()
            if isinstance(meta_layout, QHBoxLayout):
                # After the time label, before Copy/Speak and the stretch:
                # the same slot the web header row puts its badges in.
                position = 1
                for label, badge_tone in badges:
                    meta_layout.insertWidget(
                        position, Badge(label, message.meta, tone=badge_tone)
                    )
                    position += 1
        message.time_label.setVisible(self._show_timestamps)
        message.copy_requested.connect(self._copy_text)
        message.speak_requested.connect(self.speak_requested.emit)
        message.image_clicked.connect(self._open_image)
        return message

    def _insert_widget(self, widget: QWidget) -> None:
        layout = self.column.layout_
        layout.insertWidget(max(1, layout.count() - 1), widget)

    def _clear_message_widgets(self) -> None:
        for message in self._messages:
            message.setParent(None)
            message.deleteLater()
        self._messages = []
        self._hide_typing()

    def append_user_message(self, text: str) -> None:
        message = self._make_message(
            "user",
            text,
            timestamp=datetime.now(timezone.utc),
        )
        self._insert_widget(message)
        self._messages.append(message)
        self.welcome.hide()
        self._scroll_to_bottom()

    def append_assistant_reply(self, reply: AssistantReply) -> None:
        role = "error" if reply.kind == "error" else "assistant"
        message = self._make_message(
            role,
            reply.text,
            timestamp=datetime.now(timezone.utc),
            image_path=reply.image_path,
            tone=reply.kind,
            badges=(
                provenance_badges(reply.kind, reply.sources)
                if role == "assistant"
                else []
            ),
        )
        self._insert_widget(message)
        self._messages.append(message)
        self.welcome.hide()
        self._scroll_to_bottom()

    def clear_view(self) -> None:
        self._clear_message_widgets()
        self.welcome.show()

    # -- sending ----------------------------------------------------------
    def _submit(self, text: str) -> None:
        clean = text.strip()
        if not clean or self._busy or not self.current_conversation_id:
            return
        self.composer.clear()
        self._set_busy(True)
        self.append_user_message(clean)
        self._typing_timer.start()

        # Bind the reply to the conversation that asked for it. The window stays
        # usable while the worker runs, so the user can switch or delete it.
        conversation_id = self.current_conversation_id
        self.runner.run(
            self.brain.respond,
            clean,
            conversation_id,
            on_result=lambda reply: self._on_reply(reply, conversation_id),
            on_error=self._on_task_error,
        )

    def _on_reply(self, reply: object, conversation_id: str | None = None) -> None:
        self._typing_timer.stop()
        self._hide_typing()
        self._set_busy(False)
        if not isinstance(reply, AssistantReply):
            self._on_task_error("The engine returned an unexpected result.")
            return

        if conversation_id is not None and conversation_id != self.current_conversation_id:
            # The answer is already persisted for its own conversation; showing
            # it here would attach it to an unrelated transcript.
            logger.info(
                "Reply for conversation %s arrived while %s is open; not rendered",
                conversation_id,
                self.current_conversation_id,
            )
            self.conversation_updated.emit()
            return

        if reply.action == "clear_chat":
            self.refresh_from_db()
        else:
            self.append_assistant_reply(reply)

        self._refresh_header()
        self.conversation_updated.emit()

        if reply.action:
            self.action_requested.emit(reply.action, reply.payload)
        if self._tts_enabled and reply.kind != "error" and reply.text.strip():
            self.speak_requested.emit(reply.text)

    def _on_task_error(self, message: str) -> None:
        self._typing_timer.stop()
        self._hide_typing()
        self._set_busy(False)
        reply = AssistantReply(
            f"**Something went wrong**\n\n{message or 'Unknown error.'}\n\n"
            "The log at `data/logs/r-agi.log` has the details.",
            kind="error",
        )
        self.append_assistant_reply(reply)
        self.toasts.error("The task failed. See the log for details.")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.composer.set_busy(busy)
        self.clear_button.setEnabled(not busy)

    def _refresh_header(self) -> None:
        cid = self.current_conversation_id
        if not cid:
            return
        conversation = self.db.get_conversation(cid)
        if conversation:
            self.title_label.setText(conversation.title)
            self.title_label.setToolTip(conversation.title)
        count = self.db.message_count(cid)
        self.subtitle_label.setText(
            f"{count} message{'s' if count != 1 else ''} · local and offline"
        )

    # -- typing indicator -------------------------------------------------
    def _show_typing(self) -> None:
        if not self._typing_enabled or not self._busy or self._typing is not None:
            return
        self._typing = TypingIndicator(self.column)
        self._insert_widget(self._typing)
        self.welcome.hide()
        self._scroll_to_bottom()

    def _hide_typing(self) -> None:
        if self._typing is not None:
            self._typing.stop()
            self._typing.setParent(None)
            self._typing.deleteLater()
            self._typing = None

    # -- scrolling and helpers -------------------------------------------
    def _scroll_to_bottom(self) -> None:
        QTimer.singleShot(0, lambda: self.scroll.scroll_to_bottom())
        QTimer.singleShot(60, lambda: self.scroll.scroll_to_bottom())

    def _copy_text(self, text: str) -> None:
        QGuiApplication.clipboard().setText(strip_markdown(text) or text)
        self.toasts.success("Copied to clipboard.")

    def _open_image(self, path: str) -> None:
        target = Path(path)
        if not target.exists():
            self.toasts.warning("That image is no longer on disk.")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.resolve())))

    def _request_clear(self) -> None:
        if not self.current_conversation_id:
            return
        self.action_requested.emit("confirm_clear_chat", None)

    def clear_conversation(self) -> None:
        """Clear the active conversation's messages and context."""

        if not self.current_conversation_id:
            return
        self.db.clear_messages(self.current_conversation_id)
        context = self.brain.contexts.peek(self.current_conversation_id)
        if context is not None:
            context.clear()
        self.clear_view()
        self._refresh_header()
        self.conversation_updated.emit()

    # -- documents --------------------------------------------------------
    def set_active_document(self, document: DocumentRecord | None) -> None:
        self._active_document = document
        if document is None:
            self.document_row.hide()
            self.document_chip.hide()
            self._refresh_header()
        else:
            self.document_row.show()
            self.document_label.setText(f"Using document · {document.name}")
            self.document_chip.setText(f"DOC · {document.name}")
            self.document_chip.show()
            self.subtitle_label.setText(f"Reading · {document.name}")

    def _clear_document(self) -> None:
        if self.current_conversation_id:
            self.brain.set_active_document(self.current_conversation_id, None, None)
        self.set_active_document(None)
        self.toasts.info("Document context removed.")

    # -- settings ---------------------------------------------------------
    def set_show_timestamps(self, enabled: bool) -> None:
        self._show_timestamps = enabled
        for message in self._messages:
            message.time_label.setVisible(enabled)

    def set_send_on_enter(self, enabled: bool) -> None:
        self.composer.set_send_on_enter(enabled)

    def set_typing_indicator(self, enabled: bool) -> None:
        self._typing_enabled = bool(enabled)
        if not self._typing_enabled:
            self._typing_timer.stop()
            self._hide_typing()

    def set_tts_enabled(self, enabled: bool) -> None:
        self._tts_enabled = enabled
        self.composer.speak_button.blockSignals(True)
        self.composer.speak_button.setChecked(enabled)
        self.composer.speak_button.blockSignals(False)
        self._apply_tts_state()
        if not enabled:
            self.stop_speech_requested.emit()

    def _apply_tts_state(self) -> None:
        enabled = self._tts_enabled
        self.composer.speak_button.set_icon("volume" if enabled else "volume-off")
        self.composer.speak_button.setToolTip(
            "Spoken replies on — click to mute" if enabled else "Speak replies aloud"
        )
        self.composer.speak_button.set_active(enabled)

    def _on_speaker_toggled(self, checked: bool) -> None:
        self._tts_enabled = checked
        self.db.set_preference("tts_enabled", checked)
        self._apply_tts_state()
        if not checked:
            self.stop_speech_requested.emit()
        else:
            self.toasts.success("Spoken replies enabled.")

    def set_speaking(self, speaking: bool) -> None:
        self.stop_speech_button.setVisible(speaking)

    def focus_composer(self) -> None:
        self.composer.focus()

    def ask(self, text: str) -> None:
        """Put a prompt in the composer and send it when the engine is idle."""

        clean = text.strip()
        if not clean:
            return
        if self._busy or not self.current_conversation_id:
            self.composer.set_text(clean)
            self.composer.focus()
            return
        self.composer.set_text(clean)
        self._submit(clean)

    def refresh_header(self) -> None:
        self._refresh_header()

    def cancel_pending_microphone(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()

    # -- dictation --------------------------------------------------------
    def toggle_dictation(self) -> None:
        self._toggle_dictation()

    def _toggle_dictation(self) -> None:
        if self._listening:
            if self._stop_event is not None:
                self._stop_event.set()
            return

        if self._busy:
            return

        capabilities = self.voice.capabilities(
            model_path=str(self.db.get_preference("vosk_model_path", "") or "")
        )
        if not capabilities.stt:
            self.toasts.warning(
                "Speech input needs the optional `vosk` and `sounddevice` packages. "
                "See README > Voice for the offline setup."
            )
            self.composer.mic_button.setChecked(False)
            return

        model_path = str(self.db.get_preference("vosk_model_path", "") or "")
        if not self.voice.stt.model_configured(model_path):
            self.toasts.warning(
                "No offline speech model is configured. Add one in Settings > Voice."
            )
            self.composer.mic_button.setChecked(False)
            return

        self._listening = True
        self._stop_event = threading.Event()
        self.composer.mic_button.setChecked(True)
        self.composer.mic_button.setToolTip("Listening — click to stop")
        self.composer.hint.setText("Listening… speak now, click the microphone to stop")
        self.toasts.info("Listening locally. Nothing is uploaded.")

        self.runner.run(
            self.voice.stt.listen,
            model_path=model_path,
            duration=6.0,
            stop_event=self._stop_event,
            on_result=self._on_dictation_result,
            on_error=self._on_dictation_error,
        )

    def _end_dictation(self) -> None:
        self._listening = False
        self._stop_event = None
        self.composer.mic_button.setChecked(False)
        self.composer.mic_button.setToolTip("Dictate with offline speech recognition  (Ctrl+M)")
        self.composer.hint.setText("Enter to send · Shift+Enter for a new line")

    def _on_dictation_result(self, text: object) -> None:
        self._end_dictation()
        transcript = str(text or "").strip()
        if not transcript:
            self.toasts.warning("I didn't catch any speech.")
            return
        self.composer.set_text(transcript)
        self.composer.focus()
        self.toasts.success(f"Heard: {transcript[:120]}")

    def _on_dictation_error(self, message: str) -> None:
        stopped = self._stop_event is not None and self._stop_event.is_set()
        self._end_dictation()
        if stopped:
            self.toasts.info("Stopped listening.")
        elif message:
            self.toasts.warning(message[:260])
        else:
            self.toasts.warning("Speech recognition is unavailable.")

    # -- theme ------------------------------------------------------------
    def _apply_theme(self, *_args: object) -> None:
        self.welcome.update()
        repolish(self.welcome)


__all__ = ["ChatPage", "WelcomePanel", "provenance_badges"]
