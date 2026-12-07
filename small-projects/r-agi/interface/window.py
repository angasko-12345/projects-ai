"""Main application window and page orchestration."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QMainWindow,
    QStackedWidget,
    QWidget,
)

import config
from core.brain import Brain
from core.transcript import conversation_markdown
from database.database import Database
from design import icons
from design.components import ConfirmDialog, PromptDialog, ToastManager
from design.richtext import strip_markdown
from design.theme_manager import ThemeManager
from features.voice import VoiceService
from interface.chat import ChatPage
from interface.code import CodePage
from interface.diagnostics import DiagnosticsPage
from interface.documents import DocumentsPage
from interface.gaps import GapsPage
from interface.knowledge import KnowledgePage
from interface.palette import CommandPalette, PaletteItem
from interface.settings import SettingsPage
from interface.sidebar import Sidebar
from interface.trash import TrashPage
from interface.workers import TaskRunner

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    """Coordinates the sidebar, pages, brain, workers and persistence."""

    def __init__(
        self,
        database: Database,
        theme_manager: ThemeManager,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.db = database
        self.theme_manager = theme_manager
        self.brain = Brain(database)
        self.runner = TaskRunner(self, max_threads=3)
        self.voice = VoiceService()

        self.current_conversation_id: str | None = None
        self._search_query = ""
        self._closing = False

        self.setWindowTitle(f"{config.APP_NAME} — {config.APP_FULL_NAME}")
        self.setMinimumSize(1040, 680)
        self.resize(1300, 860)
        self._update_window_icon()

        central = QWidget(self)
        central.setObjectName("AppRoot")
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.sidebar = Sidebar(central)
        self.stack = QStackedWidget(central)
        self.stack.setObjectName("ContentArea")
        root.addWidget(self.sidebar)
        root.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self.toasts = ToastManager(central)

        self.chat_page = ChatPage(
            self.db, self.brain, self.runner, self.toasts, self.voice, self
        )
        self.documents_page = DocumentsPage(
            self.db, self.brain, self.runner, self.toasts, self
        )
        self.knowledge_page = KnowledgePage(
            self.brain.knowledge,
            self,
            graph=self.brain.services.graph,
            database=self.db,
            reload_callback=self._reload_knowledge,
        )
        self.gaps_page = GapsPage(self.brain, self)
        self.trash_page = TrashPage(self.db, self.toasts, self)
        self.code_page = CodePage(self, runner=self.runner)
        self.diagnostics_page = DiagnosticsPage(
            self.db, self.brain, self.voice, self.toasts, self
        )
        self.settings_page = SettingsPage(
            self.db,
            self.brain,
            self.theme_manager,
            self.voice,
            self.runner,
            self.toasts,
            self,
        )

        self._pages: dict[str, QWidget] = {
            "chat": self.chat_page,
            "documents": self.documents_page,
            "knowledge": self.knowledge_page,
            "gaps": self.gaps_page,
            "trash": self.trash_page,
            "code": self.code_page,
            "diagnostics": self.diagnostics_page,
            "settings": self.settings_page,
        }
        for page in self._pages.values():
            self.stack.addWidget(page)

        self._connect_signals()
        self._install_shortcuts()
        self._apply_startup_preferences()

        self._refresh_conversations()
        conversations = self.db.list_conversations()
        if conversations:
            self._activate_conversation(conversations[0].id)
        else:
            self._create_conversation()

        self.show_page("chat")
        self.stack.setCurrentWidget(self.chat_page)
        self.chat_page.focus_composer()
        logger.info("Main window ready; %d conversation(s)", self.db.conversation_count())

    # -- wiring -----------------------------------------------------------
    def _reload_knowledge(self):
        """Rebuild the engines after a knowledge change and return the new one.

        Called by the Knowledge page after a pack import, a pack toggle or an
        override edit. Rebuilding through the brain is what keeps the chat and the
        page on the same library.
        """

        self.brain.reload_knowledge()
        self.knowledge_page.graph = self.brain.services.graph
        return self.brain.knowledge

    def _connect_signals(self) -> None:
        self.sidebar.new_chat_requested.connect(self.new_conversation)
        self.sidebar.conversation_selected.connect(self._activate_conversation)
        self.sidebar.conversation_deleted.connect(self._delete_conversation)
        self.sidebar.conversation_renamed.connect(self._rename_conversation)
        self.sidebar.page_selected.connect(self.show_page)
        self.sidebar.theme_toggle_requested.connect(self._toggle_theme)
        self.sidebar.search_changed.connect(self._on_search)

        self.chat_page.conversation_updated.connect(self._on_conversation_updated)
        self.chat_page.action_requested.connect(self._handle_action)
        self.chat_page.speak_requested.connect(self._speak)
        self.chat_page.stop_speech_requested.connect(self._stop_speaking)
        self.chat_page.export_requested.connect(self._export_conversation)

        self.documents_page.use_document.connect(self._use_document)
        self.documents_page.document_removed.connect(self._on_document_removed)
        self.knowledge_page.ask_requested.connect(self._ask_topic)
        self.trash_page.restored.connect(self._on_trash_restored)

        self.settings_page.theme_requested.connect(self.set_theme)
        self.settings_page.sarcasm_changed.connect(self.brain.set_sarcasm_level)
        self.settings_page.timestamps_changed.connect(self.chat_page.set_show_timestamps)
        self.settings_page.send_on_enter_changed.connect(self.chat_page.set_send_on_enter)
        self.settings_page.typing_indicator_changed.connect(self.chat_page.set_typing_indicator)
        self.settings_page.tts_changed.connect(self._on_tts_changed)

        self.theme_manager.theme_changed.connect(self._on_theme_changed)

    def _install_shortcuts(self) -> None:
        shortcuts = (
            ("Ctrl+N", self.new_conversation),
            ("Ctrl+K", self.open_palette),
            ("Ctrl+Shift+K", self.sidebar.focus_search),
            ("Ctrl+B", self.toggle_sidebar),
            ("Ctrl+,", lambda: self.show_page("settings")),
            ("Ctrl+L", self._confirm_clear_chat),
            ("Ctrl+M", self.chat_page.toggle_dictation),
            ("Ctrl+D", lambda: self.show_page("diagnostics")),
            ("Ctrl+Q", self.close),
        )
        for sequence, handler in shortcuts:
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(handler)

    def _apply_startup_preferences(self) -> None:
        self.brain.set_theme(self.theme_manager.mode)
        self.chat_page.set_show_timestamps(self.db.get_bool("show_timestamps", True))
        self.chat_page.set_send_on_enter(self.db.get_bool("send_on_enter", True))
        self.chat_page.set_typing_indicator(self.db.get_bool("typing_indicator", True))
        tts_enabled = self.db.get_bool("tts_enabled", False)
        self.chat_page.set_tts_enabled(tts_enabled)
        self.settings_page.sync_tts(tts_enabled)
        self.settings_page.sync_theme(self.theme_manager.mode)

    # -- conversations ----------------------------------------------------
    def _create_conversation(self) -> None:
        conversation = self.db.create_conversation()
        self._activate_conversation(conversation.id)

    def new_conversation(self) -> None:
        if self._search_query:
            self._search_query = ""
            self.sidebar.clear_search()
        current = (
            self.db.get_conversation(self.current_conversation_id)
            if self.current_conversation_id
            else None
        )
        if current is not None and self.db.message_count(current.id) == 0:
            self.show_page("chat")
            self.chat_page.clear_view()
            self.chat_page.focus_composer()
            return
        self._create_conversation()
        self.show_page("chat")
        self.chat_page.focus_composer()

    def _activate_conversation(self, conversation_id: str, *, navigate: bool = True) -> None:
        conversation = self.db.get_conversation(conversation_id)
        if conversation is None:
            remaining = self.db.list_conversations()
            if not remaining:
                self._create_conversation()
                return
            conversation = remaining[0]
            conversation_id = conversation.id

        self.current_conversation_id = conversation_id
        self.chat_page.load_conversation(conversation_id)

        context = self.brain.contexts.get(conversation_id)
        document = (
            self.db.get_document(context.active_document_id)
            if context.active_document_id
            else None
        )
        self.chat_page.set_active_document(document)
        self.sidebar.set_active_conversation(conversation_id)
        self._refresh_conversations()
        self._update_window_title()
        if navigate:
            self.show_page("chat")

    def _refresh_conversations(self) -> None:
        if self._search_query:
            conversations = self.db.search_conversations(self._search_query)
        else:
            conversations = self.db.list_conversations()
        self.sidebar.set_conversations(
            conversations,
            self.current_conversation_id,
            query=self._search_query,
        )

    def _on_search(self, query: str) -> None:
        self._search_query = query.strip()
        self._refresh_conversations()

    def _delete_conversation(self, conversation_id: str) -> None:
        conversation = self.db.get_conversation(conversation_id)
        if conversation is None:
            return
        confirmed = ConfirmDialog.ask(
            self,
            "Move to Trash?",
            f"“{conversation.title}” will be moved to Trash. It can be restored "
            "from Trash until it is deleted permanently. Saved memories are "
            "not affected.",
            confirm_text="Move to Trash",
        )
        if not confirmed:
            return

        self.db.delete_conversation(conversation_id)
        self.brain.contexts.discard(conversation_id)
        logger.info("Moved conversation %s to trash", conversation_id)

        if conversation_id == self.current_conversation_id:
            remaining = self.db.list_conversations()
            if remaining:
                self._activate_conversation(remaining[0].id)
            else:
                self._create_conversation()
        else:
            self._refresh_conversations()
        self.toasts.success("Conversation moved to Trash.")

    def _rename_conversation(self, conversation_id: str) -> None:
        conversation = self.db.get_conversation(conversation_id)
        if conversation is None:
            return
        title = PromptDialog.get_text(
            self,
            "Rename conversation",
            "Conversation title",
            value=conversation.title,
            confirm_text="Rename",
            icon_name="edit",
        )
        if not title:
            return
        self.db.rename_conversation(conversation_id, title)
        self._refresh_conversations()
        if conversation_id == self.current_conversation_id:
            self.chat_page.refresh_header()
        self._update_window_title()
        self.toasts.success("Conversation renamed.")

    def _on_conversation_updated(self) -> None:
        conversation = (
            self.db.get_conversation(self.current_conversation_id)
            if self.current_conversation_id
            else None
        )
        ids = self.sidebar.conversation_ids()
        # While chatting, the active conversation is already the first row, so
        # only that row needs refreshing; anything else can reorder the list.
        if (
            conversation is not None
            and not self._search_query
            and ids
            and ids[0] == conversation.id
        ):
            self.sidebar.refresh_conversation(conversation)
        else:
            self._refresh_conversations()
        self._update_window_title()

    def _update_window_title(self) -> None:
        conversation = (
            self.db.get_conversation(self.current_conversation_id)
            if self.current_conversation_id
            else None
        )
        if conversation is None:
            self.setWindowTitle(f"{config.APP_NAME} — {config.APP_FULL_NAME}")
        else:
            self.setWindowTitle(f"{conversation.title} · {config.APP_NAME}")

    def _export_conversation(self) -> None:
        """Save the open conversation as Markdown (web: GET /export)."""

        if not self.current_conversation_id:
            return
        conversation = self.db.get_conversation(self.current_conversation_id)
        if conversation is None:
            return
        filename, markdown = conversation_markdown(self.db, conversation)
        path, _selected = QFileDialog.getSaveFileName(
            self,
            "Export conversation",
            str(config.DATA_DIR / filename),
            "Markdown (*.md);;Text (*.txt)",
        )
        if not path:
            return
        try:
            Path(path).write_text(markdown, encoding="utf-8")
        except OSError as error:
            self.toasts.error(f"Could not save the export: {error}")
            return
        self.toasts.success(f"Exported {conversation.title} to {path}.")

    # -- command palette -------------------------------------------------
    def open_palette(self) -> None:
        """Search actions, pages, commands, conversations and topics."""

        items: list[PaletteItem] = [
            PaletteItem("Action", "New conversation", "Start a fresh chat", self.new_conversation),
            PaletteItem("Page", "Chat", "Open the conversation view", lambda: self.show_page("chat")),
            PaletteItem("Page", "Documents", "Open the document library", lambda: self.show_page("documents")),
            PaletteItem("Page", "Knowledge", "Browse all curated topics", lambda: self.show_page("knowledge")),
            PaletteItem("Page", "Gaps", "Curate questions no rule answered", lambda: self.show_page("gaps")),
            PaletteItem("Page", "Diagnostics", "Open system vitals", lambda: self.show_page("diagnostics")),
            PaletteItem("Page", "Trash", "Restore or permanently delete trashed conversations", lambda: self.show_page("trash")),
            PaletteItem("Page", "Settings", "Open preferences", lambda: self.show_page("settings")),
            PaletteItem("Action", "Toggle theme", "Switch between dark and light", self._toggle_theme),
            PaletteItem("Action", "Search conversations", "Filter the sidebar history", self.sidebar.focus_search),
        ]

        for spec in self.brain.commands.specs():
            stub = re.split(r"[<\[]", spec.usage, maxsplit=1)[0].strip()
            items.append(
                PaletteItem(
                    "Command",
                    stub,
                    spec.description,
                    lambda text=stub: self._fill_prompt(text),
                )
            )

        for conversation in self.db.list_conversations():
            items.append(
                PaletteItem(
                    "Conversation",
                    conversation.title or "Untitled conversation",
                    conversation.preview or "No messages yet",
                    lambda cid=conversation.id: self._activate_conversation(cid),
                )
            )

        for entry in sorted(self.brain.knowledge.entries, key=lambda item: item.title.lower()):
            items.append(
                PaletteItem(
                    "Knowledge",
                    entry.title,
                    ", ".join(entry.tags),
                    lambda topic=entry: self._ask_topic(topic.title),
                )
            )

        dialog = CommandPalette(self, items)
        dialog.exec()

    def _fill_prompt(self, text: str) -> None:
        self.show_page("chat")
        self.chat_page.composer.set_text(f"{text} ")
        self.chat_page.focus_composer()

    def _ask_topic(self, title: str) -> None:
        self.show_page("chat")
        self.chat_page.ask(f"what is {title}?")

    # -- pages ------------------------------------------------------------
    def show_page(self, name: str) -> None:
        page = self._pages.get(name)
        if page is None:
            return
        self.stack.setCurrentWidget(page)
        self.sidebar.set_active_page(name)
        if name == "diagnostics":
            self.diagnostics_page.refresh_now()
        elif name == "gaps":
            self.gaps_page.refresh()
        elif name == "trash":
            self.trash_page.refresh()

    def toggle_sidebar(self) -> None:
        self.sidebar.set_collapsed(not self.sidebar.collapsed)

    # -- chat actions -----------------------------------------------------
    def _handle_action(self, action: str, payload: object) -> None:
        if action == "open_settings":
            self.show_page("settings")
        elif action == "open_diagnostics":
            self.show_page("diagnostics")
        elif action == "clear_chat":
            self._refresh_conversations()
        elif action == "confirm_clear_chat":
            self._confirm_clear_chat()
        elif action == "exit":
            self.close()

    def _confirm_clear_chat(self) -> None:
        if not self.current_conversation_id:
            return
        count = self.db.message_count(self.current_conversation_id)
        if count == 0:
            self.toasts.info("This conversation is already empty.")
            return
        confirmed = ConfirmDialog.ask(
            self,
            "Clear this conversation?",
            f"{count} message{'s' if count != 1 else ''} will be removed from this conversation. "
            "Saved memories and documents stay untouched.",
            confirm_text="Clear",
        )
        if not confirmed:
            return
        self.chat_page.clear_conversation()
        self._refresh_conversations()
        self._update_window_title()
        self.toasts.success("Conversation cleared.")

    # -- documents --------------------------------------------------------
    def _use_document(self, document_id: int) -> None:
        if not self.current_conversation_id:
            self.toasts.warning("Start a conversation first.")
            return
        record = self.db.get_document(document_id)
        if record is None:
            self.toasts.warning("That document is no longer in the library.")
            return
        self.brain.set_active_document(
            self.current_conversation_id, record.id, record.name
        )
        self.chat_page.set_active_document(record)
        self.show_page("chat")
        self.chat_page.focus_composer()
        self.toasts.success(f"Using {record.name} in this conversation.")

    def _on_trash_restored(self, _conversation_id: str) -> None:
        self._refresh_conversations()

    def _on_document_removed(self, document_id: int) -> None:
        if not self.current_conversation_id:
            return
        context = self.brain.contexts.peek(self.current_conversation_id)
        if context is not None and context.active_document_id == document_id:
            self.brain.set_active_document(self.current_conversation_id, None, None)
            self.chat_page.set_active_document(None)

    # -- voice ------------------------------------------------------------
    def _speak(self, text: str) -> None:
        if not text.strip():
            return
        if not self.voice.tts.available():
            self.toasts.warning(
                "Text-to-speech needs `pyttsx3`. Install it with "
                "`python -m pip install pyttsx3`."
            )
            return
        speech = self._speech_text(text)
        if not speech:
            return
        self.voice.tts.stop()
        self.chat_page.set_speaking(True)
        rate = self.db.get_int("tts_rate", 175)
        self.runner.run(
            self.voice.tts.speak,
            speech,
            rate=rate,
            on_result=lambda _result: self.chat_page.set_speaking(False),
            on_error=self._on_speak_error,
        )

    @staticmethod
    def _speech_text(text: str) -> str:
        clean = strip_markdown(text)
        clean = re.sub(r"\s+", " ", clean).strip()
        if len(clean) > 700:
            clean = clean[:700].rsplit(" ", 1)[0] + "…"
        return clean

    def _on_speak_error(self, message: str) -> None:
        self.chat_page.set_speaking(False)
        self.toasts.warning(message[:240] or "The speech engine failed.")

    def _stop_speaking(self) -> None:
        self.voice.tts.stop()
        self.chat_page.set_speaking(False)

    def _on_tts_changed(self, enabled: bool) -> None:
        self.chat_page.set_tts_enabled(enabled)
        self.settings_page.sync_tts(enabled)
        if not enabled:
            self._stop_speaking()

    # -- theme ------------------------------------------------------------
    def _toggle_theme(self) -> None:
        self.set_theme("light" if self.theme_manager.is_dark else "dark")

    def set_theme(self, mode: str) -> None:
        normalised = "light" if str(mode).lower() == "light" else "dark"
        self.db.set_preference("theme", normalised)
        self.brain.set_theme(normalised)
        self.theme_manager.set_mode(normalised)
        self.settings_page.sync_theme(normalised)

    def _on_theme_changed(self, *_args: object) -> None:
        self._update_window_icon()

    def _update_window_icon(self) -> None:
        palette = self.theme_manager.palette
        self.setWindowIcon(icons.app_icon(palette.accent, palette.bg))

    # -- shutdown ---------------------------------------------------------
    def closeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if self._closing:
            event.accept()
            return
        self._closing = True
        logger.info("Shutting down; waiting for background tasks")
        try:
            self.voice.tts.stop()
        except Exception:  # noqa: BLE001 - shutdown best effort
            logger.debug("Could not stop speech cleanly", exc_info=True)
        self.chat_page.cancel_pending_microphone()
        # `wait_for_done` returns False when a worker is still running. Ignoring
        # that used to let main() close the database underneath an active
        # thread, so give stragglers a second, longer grace period.
        if not self.runner.wait_for_done(2500):
            logger.warning("Background tasks still running; waiting up to 10s more")
            if not self.runner.wait_for_done(10000):
                logger.error(
                    "Shutting down with background tasks still running (speech or "
                    "mathematics outstayed the wait); late database writes are "
                    "dropped rather than crashing"
                )
        # The database is closed by main() after the event loop exits, so a
        # queued worker callback can never touch a closed connection.
        event.accept()


__all__ = ["MainWindow"]
