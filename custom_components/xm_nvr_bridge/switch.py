"""Motion detection, person detection and tracking."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import BridgeEntity
from .hub import BridgeConfigEntry
from .settings import SettingEntity, add_when_known


async def async_setup_entry(
    hass: HomeAssistant, entry: BridgeConfigEntry, add: AddConfigEntryEntitiesCallback
) -> None:
    hub = entry.runtime_data
    add(MotionDetection(hub, c, "motion_detection", "motion/enabled") for c in hub.cameras)
    add_when_known(entry, add, ("person_detection", "tracking"), SettingSwitch)


class BridgeSwitch(BridgeEntity, SwitchEntity):
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool | None:
        return None if self.payload is None else self.payload == "ON"

    async def set(self, value: bool) -> None:
        raise NotImplementedError

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.set(False)


class MotionDetection(BridgeSwitch):
    async def set(self, value: bool) -> None:
        await self.hub.command("/api/motion", cam=self.camera, enable=value)
        self.hub.expect(self.topic or "", "ON" if value else "OFF")


class SettingSwitch(SettingEntity, BridgeSwitch):
    async def set(self, value: bool) -> None:
        await self.change(value)
