"""Brightness of the white light."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .hub import BridgeConfigEntry
from .settings import SettingEntity, add_when_known


async def async_setup_entry(
    hass: HomeAssistant, entry: BridgeConfigEntry, add: AddConfigEntryEntitiesCallback
) -> None:
    add_when_known(entry, add, ("light_brightness",), SettingNumber)


class SettingNumber(SettingEntity, NumberEntity):
    _attr_native_min_value = 1
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE

    @property
    def native_value(self) -> int | None:
        return None if self.payload is None else int(self.payload)

    async def async_set_native_value(self, value: float) -> None:
        await self.change(int(value))
