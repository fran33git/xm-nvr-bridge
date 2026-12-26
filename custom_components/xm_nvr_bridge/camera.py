"""Live video."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client import BridgeError
from .const import CONF_RTSP_PORT
from .entity import BridgeEntity
from .hub import BridgeConfigEntry, Hub


async def async_setup_entry(
    hass: HomeAssistant, entry: BridgeConfigEntry, add: AddConfigEntryEntitiesCallback
) -> None:
    hub = entry.runtime_data
    add(BridgeCamera(hub, camera) for camera in hub.cameras)


class BridgeCamera(BridgeEntity, Camera):
    _attr_supported_features = CameraEntityFeature.STREAM
    _attr_name = None  # the name of the device

    def __init__(self, hub: Hub, camera: dict[str, Any]) -> None:
        Camera.__init__(self)
        BridgeEntity.__init__(self, hub, camera, "camera")

    @property
    def available(self) -> bool:
        return self.hub.connected and self.hub.value(f"{self.camera}/connected") != "OFF"

    async def stream_source(self) -> str:
        rtsp = self.hub.bridge["rtsp"]
        account = ""
        if rtsp["username"]:
            account = f"{quote(rtsp['username'], safe='')}:{quote(rtsp['password'], safe='')}@"
        port = self.hub.entry.data[CONF_RTSP_PORT]
        return f"rtsp://{account}{self.hub.client.host}:{port}/{self.camera}"

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        try:
            return await self.hub.client.snapshot(self.camera)
        except BridgeError:
            return None
