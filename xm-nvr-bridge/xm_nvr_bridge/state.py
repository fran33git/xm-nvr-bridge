"""What is known about the NVR, shared by MQTT and by the HTTP API."""

from __future__ import annotations

import threading
from collections.abc import Callable

Listener = Callable[[str, str], object]


class State:
    """Last payload of every topic. Listeners also receive repeated values."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._values: dict[str, str] = {}
        self._listeners: list[Listener] = []

    def publish(self, topic: str, payload: str) -> None:
        # Listeners must be quick: they are called in order, under the lock, so
        # that none of them can see the changes in a different order.
        with self._lock:
            self._values[topic] = payload
            for listener in self._listeners:
                listener(topic, payload)

    def snapshot(self) -> dict[str, str]:
        with self._lock:
            return dict(self._values)

    def subscribe(self, listener: Listener) -> dict[str, str]:
        """Return the current values; the listener receives everything that follows."""
        with self._lock:
            self._listeners.append(listener)
            return dict(self._values)

    def replay(self, listener: Listener) -> None:
        """Send every value again, without letting a newer one slip in between."""
        with self._lock:
            for topic, payload in self._values.items():
                listener(topic, payload)

    def unsubscribe(self, listener: Listener) -> None:
        with self._lock:
            self._listeners.remove(listener)
