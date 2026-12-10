"""Thread-safe in-process event bus for live GUI updates.

Subscribers receive small event dictionaries carrying ids and counts only.
Message bodies and tokens are never placed on this bus by the server layer.
Publishing never blocks: a full subscriber queue drops its oldest event.
"""

from __future__ import annotations

import queue
import threading
from typing import Any

EVENT_KINDS: tuple[str, ...] = (
    "message",
    "conversation",
    "relay",
    "approval",
    "agent",
    "task",
    "remote",
    "tunnel",
    "health",
)

DEFAULT_MAXSIZE = 200


class EventBus:
    """Fan-out bus where each subscriber owns a bounded queue."""

    def __init__(self, maxsize: int = DEFAULT_MAXSIZE) -> None:
        self._maxsize = int(maxsize)
        self._lock = threading.Lock()
        self._subscribers: set[queue.Queue[dict[str, Any]]] = set()

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        subscriber: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=self._maxsize)
        with self._lock:
            self._subscribers.add(subscriber)
        return subscriber

    def unsubscribe(self, subscriber: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subscribers.discard(subscriber)

    def publish(self, kind: str, data: dict[str, Any] | None = None) -> None:
        event = {"type": str(kind), "data": dict(data) if data else {}}
        with self._lock:
            subscribers = list(self._subscribers)
        for subscriber in subscribers:
            try:
                subscriber.put_nowait(event)
            except queue.Full:
                # Drop the oldest queued event, then retry once. If the
                # queue is still full or emptied concurrently, swallow:
                # publishers must never block on a slow subscriber.
                try:
                    subscriber.get_nowait()
                except queue.Empty:
                    pass
                try:
                    subscriber.put_nowait(event)
                except queue.Full:
                    pass


_bus: EventBus | None = None
_bus_lock = threading.Lock()


def get_event_bus() -> EventBus:
    """Return the module-level singleton bus, creating it on first use."""
    global _bus
    if _bus is not None:
        return _bus
    with _bus_lock:
        if _bus is None:
            _bus = EventBus()
        return _bus


__all__ = ["EVENT_KINDS", "EventBus", "get_event_bus"]
