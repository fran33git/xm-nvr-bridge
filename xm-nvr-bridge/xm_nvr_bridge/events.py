"""Events pushed by the NVR, and status of the video streams -> shared state."""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable
from typing import Any

from .config import Config
from .device import Device, LoginSuspended
from .dvrip import DvripError
from .state import State

log = logging.getLogger(__name__)

RETRY = 15.0
STARTUP_GRACE = 30.0  # before reporting a camera that never connected
# Names differ between firmwares: VideoMotion, HumanDetect, appEventHumanDetectAlarm...
SENSORS = {
    "motion": re.compile("motion|human", re.IGNORECASE),
    "person": re.compile("human", re.IGNORECASE),
}


class EventListener(threading.Thread):
    def __init__(
        self,
        config: Config,
        device: Device,
        state: State,
        streaming: Callable[[], dict[str, bool]],
        stop: threading.Event,
    ) -> None:
        super().__init__(name="events", daemon=True)
        self.config, self.device, self.state = config, device, state
        self._stop_event = stop
        self._streaming = streaming
        self._created = time.monotonic()
        self._connected: dict[str, bool] = {}
        self._subscribed = False
        self._active: dict[str, set[str]] = {camera.name: set() for camera in config.cameras}
        for camera in config.cameras:
            self._publish_sensors(camera.name)
        self._publish_status()

    def _publish_status(self) -> None:
        self.state.publish("status", "online" if self._subscribed else "offline")

    def _publish_sensors(self, camera: str) -> None:
        for sensor, names in SENSORS.items():
            active = any(names.search(event) for event in self._active[camera])
            self.state.publish(f"{camera}/{sensor}/state", "ON" if active else "OFF")

    def _publish_connectivity(self) -> None:
        starting = time.monotonic() - self._created < STARTUP_GRACE
        for name, connected in self._streaming().items():
            if starting and not connected and name not in self._connected:
                continue
            if self._connected.get(name) != connected:
                self._connected[name] = connected
                self.state.publish(f"{name}/connected", "ON" if connected else "OFF")

    def _set_subscribed(self, value: bool) -> None:
        if self._subscribed == value:
            return
        self._subscribed = value
        for name, events in self._active.items():
            events.clear()  # a "stop" may have been missed while disconnected
            self._publish_sensors(name)
        self._publish_status()

    def handle(self, info: dict[str, Any]) -> None:
        event, active = str(info.get("Event")), info.get("Status") == "Start"
        channel = info.get("Channel")
        for camera in self.config.cameras:
            if camera.index != channel:
                continue
            log.debug("%s: %s %s", camera.name, event, "start" if active else "stop")
            self.state.publish(f"{camera.name}/event", f"{event}:{'start' if active else 'stop'}")
            if any(names.search(event) for names in SENSORS.values()):
                events = self._active[camera.name]
                (events.add if active else events.discard)(event)
                self._publish_sensors(camera.name)

    def run(self) -> None:
        while not self._stop_event.is_set():
            wait = RETRY
            try:
                self._listen()
            except LoginSuspended as exc:
                wait = exc.seconds + 1
            except DvripError as exc:
                log.warning("Events: %s; retrying in %.0f s", exc, wait)
            except Exception:
                log.exception("Events: unexpected error")
            self._set_subscribed(False)
            end = time.monotonic() + wait
            while time.monotonic() < end and not self._stop_event.wait(1):
                self._publish_connectivity()  # the cameras are gone too

    def _listen(self) -> None:
        with self.device.session() as client:
            for info in client.alarms():
                if not self._subscribed:
                    log.info("Subscribed to the events of the NVR")
                    self._set_subscribed(True)
                self._publish_connectivity()
                if info:
                    self.handle(info)
                if self._stop_event.is_set():
                    return
