"""Base entity."""

from __future__ import annotations

from typing import Any

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .hub import Hub


class BridgeEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    needs_nvr = True  # unavailable while the NVR is not connected

    def __init__(
        self, hub: Hub, camera: dict[str, Any] | None, key: str, topic: str | None = None
    ) -> None:
        self.hub = hub
        self.camera: str = camera["name"] if camera else ""
        prefix = self.camera or "nvr"
        self.topic = f"{prefix}/{topic}" if topic else None
        entry_id = hub.entry.entry_id
        self._attr_unique_id = f"{entry_id}_{prefix}_{key}"
        self._attr_translation_key = key
        nvr = (DOMAIN, entry_id)
        if camera:
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, f"{entry_id}_{self.camera}")},
                name=self.camera.upper() if self.camera[1:].isdigit() else self.camera,
                manufacturer="XiongMai",
                model=f"Channel {camera['channel']}",
                via_device_id=hub.device_id,
            )
        else:
            self._attr_device_info = DeviceInfo(
                identifiers={nvr},
                name="NVR",
                manufacturer="XiongMai",
                sw_version=hub.value("nvr/firmware"),
            )

    @property
    def payload(self) -> str | None:
        return self.hub.value(self.topic) if self.topic else None

    @property
    def available(self) -> bool:
        if not self.hub.connected:
            return False
        return not self.needs_nvr or self.hub.values.get("status") == "online"

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.hub.listen(self._changed))

    @callback
    def _changed(self) -> None:
        self.async_write_ha_state()
