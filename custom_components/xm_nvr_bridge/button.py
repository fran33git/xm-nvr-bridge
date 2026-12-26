"""PTZ, clock and restart."""

from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import BridgeEntity
from .hub import BridgeConfigEntry, Hub

DIRECTIONS = ("up", "down", "left", "right", "zoom_in", "zoom_out")


async def async_setup_entry(
    hass: HomeAssistant, entry: BridgeConfigEntry, add: AddConfigEntryEntitiesCallback
) -> None:
    hub = entry.runtime_data
    entities: list[BridgeEntity] = [SyncTime(hub, None, "sync_time"), Restart(hub, None, "restart")]
    entities += [Ptz(hub, camera, key) for camera in hub.cameras for key in DIRECTIONS]
    add(entities)


class Ptz(BridgeEntity, ButtonEntity):
    def __init__(self, hub: Hub, camera: dict[str, Any], direction: str) -> None:
        super().__init__(hub, camera, f"ptz_{direction}")
        self._direction = direction
        # The NVR does not say which cameras can move.
        self._attr_entity_registry_enabled_default = camera["ptz"] and "zoom" not in direction

    async def async_press(self) -> None:
        await self.hub.command("/api/ptz", cam=self.camera, direction=self._direction)


class SyncTime(BridgeEntity, ButtonEntity):
    _attr_entity_category = EntityCategory.CONFIG

    async def async_press(self) -> None:
        await self.hub.command("/api/time")


class Restart(BridgeEntity, ButtonEntity):
    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False

    async def async_press(self) -> None:
        await self.hub.command("/api/reboot")
