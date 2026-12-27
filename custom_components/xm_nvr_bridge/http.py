"""Recordings for the browser, which cannot reach the bridge and must not see its token."""

from __future__ import annotations

import logging
from http import HTTPStatus

from aiohttp import ClientError, web
from homeassistant.components.http import HomeAssistantView
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from .client import BridgeError
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
URL = "/api/xm_nvr_bridge/recording/{entry_id}/{camera}/{name}"
THUMBNAIL_URL = "/api/xm_nvr_bridge/thumbnail/{entry_id}/{camera}/{name}"
HEADERS = ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges")


class RecordingView(HomeAssistantView):
    url = URL
    name = "api:xm_nvr_bridge:recording"

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def get(
        self, request: web.Request, entry_id: str, camera: str, name: str
    ) -> web.StreamResponse:
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if (
            entry is None
            or entry.domain != DOMAIN
            or entry.state is not ConfigEntryState.LOADED
            or camera not in [item["name"] for item in entry.runtime_data.cameras]
            or not name.replace("-", "").isdigit()
        ):
            return web.Response(status=HTTPStatus.NOT_FOUND)
        headers = {"Range": request.headers["Range"]} if "Range" in request.headers else {}
        try:
            source = await entry.runtime_data.client.recording(camera, name, headers)
        except BridgeError as exc:
            _LOGGER.warning("Recording not available: %s", exc)
            return web.Response(status=HTTPStatus.BAD_GATEWAY)
        try:
            response = web.StreamResponse(
                status=source.status,
                headers={key: source.headers[key] for key in HEADERS if key in source.headers},
            )
            await response.prepare(request)
            async for data in source.content.iter_chunked(64 * 1024):
                await response.write(data)
            await response.write_eof()
        except (ClientError, TimeoutError):
            # The status is already sent: closing the connection is the only signal left.
            if request.transport:
                request.transport.close()
        finally:
            source.close()
        return response


class ThumbnailView(HomeAssistantView):
    url = THUMBNAIL_URL
    name = "api:xm_nvr_bridge:thumbnail"

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def get(
        self, request: web.Request, entry_id: str, camera: str, name: str
    ) -> web.Response:
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if (
            entry is None
            or entry.domain != DOMAIN
            or entry.state is not ConfigEntryState.LOADED
            or camera not in [item["name"] for item in entry.runtime_data.cameras]
            or not name.replace("-", "").isdigit()
        ):
            return web.Response(status=HTTPStatus.NOT_FOUND)
        try:
            image = await entry.runtime_data.client.thumbnail(camera, name)
        except BridgeError as exc:
            _LOGGER.debug("Thumbnail not available: %s", exc)
            return web.Response(status=HTTPStatus.NOT_FOUND)
        return web.Response(body=image, content_type="image/jpeg")
