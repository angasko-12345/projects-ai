"""Non-blocking toast notifications anchored to a host widget."""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPropertyAnimation, Qt, QTimer
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from design import icons, tokens
from design.theme_manager import get_theme_manager

_TONE_ICONS = {
    "info": "info",
    "success": "check",
    "warning": "alert",
    "error": "alert",
}


class Toast(QFrame):
    """A single transient notification."""

    def __init__(
        self,
        host: QWidget,
        message: str,
        *,
        tone: str = "info",
        duration: int = 3200,
    ) -> None:
        super().__init__(host)
        self.setObjectName("Toast")
        self.setProperty("tone", tone if tone in _TONE_ICONS else "info")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._closing = False

        layout = QHBoxLayout(self)
        layout.setContentsMargins(
            tokens.SPACING["lg"], tokens.SPACING["md"], tokens.SPACING["lg"], tokens.SPACING["md"]
        )
        layout.setSpacing(tokens.SPACING["md"])

        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(tokens.ICON_SIZES["sm"], tokens.ICON_SIZES["sm"])
        layout.addWidget(self.icon_label)

        self.text_label = QLabel(message, self)
        self.text_label.setObjectName("ToastText")
        self.text_label.setWordWrap(True)
        self.text_label.setMaximumWidth(380)
        layout.addWidget(self.text_label)

        self.adjustSize()

        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0.0)
        self.setGraphicsEffect(self._effect)

        self._fade = QPropertyAnimation(self._effect, b"opacity", self)
        self._fade.setDuration(tokens.MOTION_MS["base"])
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._dismiss_timer = QTimer(self)
        self._dismiss_timer.setSingleShot(True)
        self._dismiss_timer.setInterval(max(1200, duration))
        self._dismiss_timer.timeout.connect(self.dismiss)

        self._apply_theme()
        get_theme_manager().theme_changed.connect(self._apply_theme)

    def reveal(self) -> None:
        self.show()
        self.raise_()
        self._fade.stop()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()
        self._dismiss_timer.start()

    def dismiss(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._fade.stop()
        self._fade.setStartValue(self._effect.opacity())
        self._fade.setEndValue(0.0)
        self._fade.finished.connect(self._finish)
        self._fade.start()

    def _finish(self) -> None:
        parent = self.parent()
        self.hide()
        self.deleteLater()
        if isinstance(parent, ToastHost):
            parent.remove(self)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.dismiss()
        super().mousePressEvent(event)

    def _apply_theme(self, *_args: object) -> None:
        palette = get_theme_manager().palette
        tone = str(self.property("tone"))
        role = {"success": "success", "error": "error", "warning": "warning"}.get(tone, "info")
        self.icon_label.setPixmap(
            icons.pixmap(_TONE_ICONS.get(tone, "info"), palette.info if role == "info" else getattr(palette, role), tokens.ICON_SIZES["sm"])
        )
        self.adjustSize()


class ToastHost(QWidget):
    """Invisible overlay that stacks toasts above the bottom edge of a page."""

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self._host = host
        self._toasts: list[Toast] = []
        # The host covers the page to position toasts, so it must never swallow clicks.
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setObjectName("ToastHost")
        self.hide()
        host.installEventFilter(self)

    def notify(self, message: str, *, tone: str = "info", duration: int = 3200) -> Toast:
        toast = Toast(self, message, tone=tone, duration=duration)
        toast.setWindowFlags(Qt.WindowType.Widget)
        self._toasts.append(toast)
        while len(self._toasts) > 3:
            oldest = self._toasts.pop(0)
            oldest.deleteLater()
        self.show()
        self.raise_()
        self._layout_toasts()
        toast.reveal()
        return toast

    def remove(self, toast: Toast) -> None:
        if toast in self._toasts:
            self._toasts.remove(toast)
        if not self._toasts:
            self.hide()
        else:
            self._layout_toasts()

    def _layout_toasts(self) -> None:
        host_width = self._host.width()
        host_height = self._host.height()
        self.setGeometry(0, 0, host_width, host_height)
        self.raise_()
        bottom = host_height - tokens.SPACING["3xl"]
        for toast in reversed(self._toasts):
            width = min(toast.sizeHint().width(), max(240, host_width - 2 * tokens.SPACING["3xl"]))
            height = toast.sizeHint().height()
            x = max(tokens.SPACING["lg"], (host_width - width) // 2)
            bottom -= height
            toast.setGeometry(x, bottom, width, height)
            toast.show()
            toast.raise_()
            bottom -= tokens.SPACING["md"]

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._host and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Show,
        ):
            self._layout_toasts()
        return super().eventFilter(watched, event)


class ToastManager(QObject):
    """Convenience facade used by the main window."""

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self.host = ToastHost(host)

    def show(self, message: str, *, tone: str = "info", duration: int = 3200) -> None:
        self.host.notify(message, tone=tone, duration=duration)

    def success(self, message: str) -> None:
        self.show(message, tone="success")

    def error(self, message: str) -> None:
        self.show(message, tone="error", duration=5000)

    def info(self, message: str) -> None:
        self.show(message, tone="info")

    def warning(self, message: str) -> None:
        self.show(message, tone="warning", duration=4200)


__all__ = ["Toast", "ToastHost", "ToastManager"]
