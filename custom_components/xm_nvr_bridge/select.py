"""White light and sensitivity."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .hub import BridgeConfigEntry
from .settings import SettingEntity, add_when_known

LEVELS = ["low", "medium", "high"]
OPTIONS = {
    "light": ["off", "on", "auto", "scheduled", "motion"],
    "person_sensitivity": LEVELS,
    "tracking_sensitivity": LEVELS,
}


async def async_setup_entry(
    hass: HomeAssistant, entry: BridgeConfigEntry, add: AddConfigEntryEntitiesCallback
) -> None:
    add_when_known(entry, add, OPTIONS, SettingSelect)


class SettingSelect(SettingEntity, SelectEntity):
    @property
    def options(self) -> list[str]:
        return OPTIONS[self.translation_key or ""]

    @property
    def current_option(self) -> str | None:
        return self.payload if self.payload in self.options else None  # "other"

    async def async_select_option(self, option: str) -> None:
        await self.change(option)
