"""Settings of the cameras: only those that each camera has become entities."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import BridgeEntity
from .hub import BridgeConfigEntry


class SettingEntity(BridgeEntity):
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def available(self) -> bool:
        return super().available and self.payload is not None

    async def change(self, value: str | int | bool) -> None:
        key = self.translation_key or ""
        await self.hub.command("/api/settings", cam=self.camera, **{key: value})
        shown = ("ON" if value else "OFF") if isinstance(value, bool) else str(value)
        self.hub.expect(self.topic or "", shown)


def add_when_known(
    entry: BridgeConfigEntry,
    add: AddConfigEntryEntitiesCallback,
    keys: Iterable[str],
    create: Callable[..., BridgeEntity],
) -> None:
    """The bridge needs some time to read the settings, and a camera may be offline."""
    hub = entry.runtime_data
    missing = {(camera["name"], key): camera for camera in hub.cameras for key in keys}

    @callback
    def check() -> None:
        found = [item for item in missing if hub.value(f"{item[0]}/{item[1]}/state") is not None]
        if found:
            add([create(hub, missing.pop(i), i[1], f"{i[1]}/state") for i in found])

    entry.async_on_unload(hub.listen(check))
    check()
