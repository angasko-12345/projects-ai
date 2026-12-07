"""Input components: text fields, search shell and multiline input."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from design import icons, tokens
from design.components.base import repolish
from design.components.buttons import IconButton
from design.theme_manager import get_theme_manager


class TextInput(QLineEdit):
    """Single-line input with tokenised height and themed focus ring."""

    def __init__(
        self,
        placeholder: str = "",
        parent: QWidget | None = None,
        *,
        text: str = "",
        clear_button: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        if text:
            self.setText(text)
        self.setClearButtonEnabled(clear_button)
        self.setMinimumHeight(tokens.COMPONENT_SIZES["input"])
        self.setMaximumHeight(tokens.COMPONENT_SIZES["input"])
        self.setCursor(Qt.CursorShape.IBeamCursor)


class TextArea(QPlainTextEdit):
    """Multiline text area used outside the chat composer."""

    def __init__(
        self,
        placeholder: str = "",
        parent: QWidget | None = None,
        *,
        max_height: int | None = None,
    ) -> None:
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.setTabChangesFocus(True)
        self.setMinimumHeight(96)
        if max_height:
            self.setMaximumHeight(max_height)


class SearchField(QFrame):
    """Search input with a leading glyph and an inline clear action."""

    text_changed = Signal(str)
    submitted = Signal()

    def __init__(
        self,
        placeholder: str = "Search",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SearchShell")
        self.setFixedHeight(tokens.COMPONENT_SIZES["input"])
        self.setProperty("focused", "false")

        row = QHBoxLayout(self)
        row.setContentsMargins(tokens.SPACING["md"], 0, tokens.SPACING["xs"], 0)
        row.setSpacing(tokens.SPACING["sm"])

        self._icon_label = QLabel(self)
        self._icon_label.setFixedWidth(tokens.ICON_SIZES["sm"])
        self._icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self._icon_label)

        self.edit = TextInput(placeholder, self)
        self.edit.setObjectName("SearchInput")
        self.edit.setMinimumHeight(tokens.COMPONENT_SIZES["input"] - 8)
        self.edit.setMaximumHeight(tokens.COMPONENT_SIZES["input"] - 8)
        self.edit.installEventFilter(self)
        row.addWidget(self.edit, 1)

        self.clear_button = IconButton(
            "x",
            self,
            tooltip="Clear search",
            size=tokens.COMPONENT_SIZES["icon_button_sm"],
            icon_size=tokens.ICON_SIZES["xs"],
            role="muted",
        )
        self.clear_button.clicked.connect(self.clear)
        self.clear_button.hide()
        row.addWidget(self.clear_button)

        self.edit.textChanged.connect(self._on_text_changed)
        self.edit.returnPressed.connect(self.submitted.emit)

        get_theme_manager().theme_changed.connect(self._apply_theme)
        self._apply_theme()

    # -- behaviour --------------------------------------------------------
    def text(self) -> str:
        return self.edit.text()

    def clear(self) -> None:
        self.edit.clear()

    def focus_edit(self) -> None:
        self.edit.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.edit.selectAll()

    def _on_text_changed(self, value: str) -> None:
        self.clear_button.setVisible(bool(value))
        self.text_changed.emit(value)

    def eventFilter(self, watched: object, event: QEvent) -> bool:  # noqa: N802 (Qt API)
        if watched is self.edit:
            if event.type() == QEvent.Type.FocusIn:
                self.setProperty("focused", "true")
                repolish(self)
            elif event.type() == QEvent.Type.FocusOut:
                self.setProperty("focused", "false")
                repolish(self)
        return super().eventFilter(watched, event)

    def _apply_theme(self, *_args: object) -> None:
        palette = get_theme_manager().palette
        self._icon_label.setPixmap(
            icons.pixmap(
                "search",
                palette.text_muted,
                tokens.ICON_SIZES["sm"],
            )
        )


class Composer(QWidget):
    """Multiline chat composer with auto-grow, Enter-to-send and hints."""

    submitted = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ComposerShellWidget")
        self._min_height = 42
        self._max_height = tokens.COMPONENT_SIZES["composer_max_height"]
        self._autosize_pending = False
        self._send_on_enter = True

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.shell = QFrame(self)
        self.shell.setObjectName("ComposerShell")
        shell_layout = QVBoxLayout(self.shell)
        shell_layout.setContentsMargins(
            tokens.SPACING["lg"], tokens.SPACING["sm"], tokens.SPACING["sm"], tokens.SPACING["sm"]
        )
        shell_layout.setSpacing(tokens.SPACING["xs"])

        self.edit = QPlainTextEdit(self.shell)
        self.edit.setObjectName("Composer")
        self.edit.setPlaceholderText("Message R-AGI…")
        self.edit.setFrameShape(QFrame.Shape.NoFrame)
        self.edit.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.edit.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.edit.setMinimumHeight(self._min_height)
        self.edit.setMaximumHeight(self._max_height)
        self.edit.setTabChangesFocus(True)
        self.edit.installEventFilter(self)
        self.edit.textChanged.connect(self._on_text_changed)
        shell_layout.addWidget(self.edit)

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(tokens.SPACING["xs"], 0, 0, 0)
        toolbar.setSpacing(tokens.SPACING["xxs"])

        self.mic_button = IconButton(
            "mic",
            self.shell,
            tooltip="Dictate with offline speech recognition  (Ctrl+M)",
            size=tokens.COMPONENT_SIZES["icon_button_sm"],
            icon_size=tokens.ICON_SIZES["sm"],
        )
        self.mic_button.setCheckable(True)
        toolbar.addWidget(self.mic_button)

        self.speak_button = IconButton(
            "volume",
            self.shell,
            tooltip="Toggle spoken replies",
            size=tokens.COMPONENT_SIZES["icon_button_sm"],
            icon_size=tokens.ICON_SIZES["sm"],
        )
        self.speak_button.setCheckable(True)
        toolbar.addWidget(self.speak_button)

        toolbar.addSpacing(tokens.SPACING["sm"])
        self.hint = QLabel("Enter to send · Shift+Enter for a new line", self.shell)
        self.hint.setObjectName("ComposerHint")
        toolbar.addWidget(self.hint)
        toolbar.addStretch(1)

        self.send_button = IconButton(
            "arrow-up",
            self.shell,
            tooltip="Send message  (Enter)",
            size=tokens.COMPONENT_SIZES["icon_button"],
            icon_size=tokens.ICON_SIZES["md"],
            role="inverse",
        )
        self.send_button.setObjectName("SendButton")
        self.send_button.setEnabled(False)
        self.send_button.clicked.connect(self._submit)
        toolbar.addWidget(self.send_button)

        shell_layout.addLayout(toolbar)
        root.addWidget(self.shell)

        self._autosize()

    # -- behaviour --------------------------------------------------------
    def text(self) -> str:
        return self.edit.toPlainText()

    def set_text(self, text: str) -> None:
        self.edit.setPlainText(text)
        self.edit.moveCursor(self.edit.textCursor().MoveOperation.End)
        self._autosize()

    def clear(self) -> None:
        self.edit.clear()

    def focus(self) -> None:
        self.edit.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def set_busy(self, busy: bool) -> None:
        self.send_button.setEnabled(not busy and bool(self.text().strip()))
        self.edit.setReadOnly(busy)
        self.mic_button.setEnabled(not busy)

    def set_send_on_enter(self, enabled: bool) -> None:
        """Enter sends when on; when off, Enter adds a line and Ctrl+Enter sends."""

        self._send_on_enter = bool(enabled)
        if self._send_on_enter:
            self.hint.setText("Enter to send · Shift+Enter for a new line")
            self.send_button.setToolTip("Send message  (Enter)")
        else:
            self.hint.setText("Ctrl+Enter to send · Enter for a new line")
            self.send_button.setToolTip("Send message  (Ctrl+Enter)")

    def _submit(self) -> None:
        text = self.text().strip()
        if not text:
            return
        self.submitted.emit(text)

    def _on_text_changed(self) -> None:
        self.send_button.setEnabled(bool(self.text().strip()) and not self.edit.isReadOnly())
        self._autosize()

    def _content_height(self) -> int:
        """Height of the laid-out text, independent of the viewport.

        ``QPlainTextDocumentLayout.documentSize()`` reports the number of lines
        rather than pixels, which made an empty composer clamp to the maximum
        height on first show. Summing the block rectangles gives the wrapped
        height instead.
        """

        document = self.edit.document()
        layout = document.documentLayout()
        total = 0.0
        block = document.begin()
        while block.isValid():
            total += layout.blockBoundingRect(block).height()
            block = block.next()
        if total <= 0:
            return self._min_height
        return int(total) + tokens.SPACING["lg"]

    def _autosize(self) -> None:
        if self.edit.viewport().width() > 0:
            self.edit.document().setTextWidth(self.edit.viewport().width())
        height = max(self._min_height, min(self._max_height, self._content_height()))
        if self.edit.height() != height:
            self.edit.setFixedHeight(height)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().resizeEvent(event)
        self._schedule_autosize()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().showEvent(event)
        self._schedule_autosize()

    def _schedule_autosize(self) -> None:
        """Re-measure once the layout has given the viewport its real width.

        Before the first show the block rectangles are still laid out at the
        document's default page size, so measuring inside ``resizeEvent`` can
        leave an empty composer at its maximum height.
        """

        if self._autosize_pending:
            return
        self._autosize_pending = True
        QTimer.singleShot(0, self._autosize_after_layout)

    def _autosize_after_layout(self) -> None:
        self._autosize_pending = False
        self._autosize()

    def eventFilter(self, watched: object, event: QEvent) -> bool:  # noqa: N802
        if watched is self.edit:
            if event.type() == QEvent.Type.FocusIn:
                self.shell.setProperty("focused", "true")
                repolish(self.shell)
            elif event.type() == QEvent.Type.FocusOut:
                self.shell.setProperty("focused", "false")
                repolish(self.shell)
            elif event.type() == QEvent.Type.KeyPress:
                key_event = event  # type: ignore[assignment]
                if key_event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    if self._send_on_enter:
                        if key_event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                            return False
                    elif not key_event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                        # Enter is a newline; only Ctrl+Enter sends.
                        return False
                    self._submit()
                    return True
        return super().eventFilter(watched, event)


__all__ = ["TextInput", "TextArea", "SearchField", "Composer"]
