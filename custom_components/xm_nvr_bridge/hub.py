"""Connection to the bridge, shared by every entity."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .client import BridgeAuthError, BridgeClient, BridgeError
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
RETRY = 10

type BridgeConfigEntry = ConfigEntry[Hub]


class Hub:
    """Keeps a copy of the state of the bridge, updated as it changes."""

    def __init__(
        self, hass: HomeAssistant, entry: BridgeConfigEntry, client: BridgeClient, bridge: Any
    ) -> None:
        self.hass, self.entry, self.client, self.bridge = hass, entry, client, bridge
        self.cameras: list[dict[str, Any]] = bridge["cameras"]
        self.values: dict[str, str] = {}
        self.connected = False
        self.device_id = ""  # of the NVR, which the cameras refer to
        self._listeners: list[Callable[[], None]] = []

    @callback
    def listen(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    def value(self, topic: str) -> str | None:
        """Return None if the value is unknown or the camera does not have it."""
        value = self.values.get(topic)
        return None if value == "None" else value

    async def command(self, path: str, **body: Any) -> None:
        try:
            await self.client.post(path, **body)
        except BridgeError as exc:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(exc)},
            ) from exc

    @callback
    def expect(self, topic: str, value: str) -> None:
        """Show an accepted change at once; the bridge confirms it a few seconds later."""
        self.values[topic] = value
        self._notify()

    async def run(self) -> None:
        """Follow the events of the bridge for as long as the entry is loaded."""
        while True:
            try:
                bridge = await self.client.get("/api/bridge")
                if bridge != self.bridge:
                    _LOGGER.info("The configuration of the bridge has changed: reloading")
                    self.hass.config_entries.async_schedule_reload(self.entry.entry_id)
                    return
                async for values in self.client.events():
                    if not values:
                        continue
                    if not self.connected:
                        self.connected, self.values = True, {}
                    self.values.update(values)
                    self._notify()
            except BridgeAuthError:
                self.entry.async_start_reauth(self.hass)
                self._disconnected()
                return
            except BridgeError as exc:
                if self.connected:
                    _LOGGER.warning("Bridge: %s", exc)
            self._disconnected()
            await asyncio.sleep(RETRY)

    @callback
    def _disconnected(self) -> None:
        if self.connected:
            self.connected = False
            self._notify()
