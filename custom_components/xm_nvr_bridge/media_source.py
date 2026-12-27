"""Recordings in the media browser: NVR, camera, day, recording."""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

from homeassistant.components.media_player import MediaClass, MediaType
from homeassistant.components.media_source import (
    BrowseMediaSource,
    MediaSource,
    MediaSourceItem,
    PlayMedia,
    Unresolvable,
)
from homeassistant.components.media_source.error import MediaSourceError
from homeassistant.core import HomeAssistant
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util import dt as dt_util

from .client import BridgeError
from .const import DOMAIN
from .http import THUMBNAIL_URL, URL
from .hub import BridgeConfigEntry

DAYS = 30
MIME = "video/mp4"
_LOGGER = logging.getLogger(__name__)


def _default_days(today: date) -> list[str]:
    return [(today - timedelta(days=n)).isoformat() for n in range(DAYS)]


async def _recorded_days(entry: BridgeConfigEntry, camera: str, today: date) -> list[str]:
    first = today - timedelta(days=DAYS - 1)
    months = {first.strftime("%Y-%m"), today.strftime("%Y-%m")}
    found: set[str] = set()
    try:
        for month in months:
            answer = await entry.runtime_data.client.get(
                "/api/recordings/calendar", cam=camera, month=month
            )
            found.update(answer["days"])
        valid = set()
        for value in found:
            parsed = date.fromisoformat(value)
            if value != parsed.isoformat():
                raise ValueError("invalid recording calendar date")
            if first <= parsed <= today:
                valid.add(value)
    except (BridgeError, KeyError, TypeError, ValueError) as exc:
        _LOGGER.warning("Recording calendar unavailable; showing all recent days: %s", exc)
        return _default_days(today)
    return sorted(valid, reverse=True)


async def async_get_media_source(hass: HomeAssistant) -> MediaSource:
    return BridgeMediaSource(hass)


class BridgeMediaSource(MediaSource):
    name = "XM NVR"

    def __init__(self, hass: HomeAssistant) -> None:
        super().__init__(DOMAIN)
        self.hass = hass

    def _entry(self, entry_id: str) -> BridgeConfigEntry:
        for entry in self.hass.config_entries.async_loaded_entries(DOMAIN):
            if entry.entry_id == entry_id:
                return entry
        raise MediaSourceError("This NVR is not available")

    async def async_resolve_media(self, item: MediaSourceItem) -> PlayMedia:
        parts = (item.identifier or "").split("/")
        if len(parts) != 4:
            raise Unresolvable("This is not a recording")
        entry_id, camera, _, name = parts
        self._entry(entry_id)
        return PlayMedia(URL.format(entry_id=entry_id, camera=camera, name=name), MIME)

    async def async_browse_media(self, item: MediaSourceItem) -> BrowseMediaSource:
        parts = [part for part in (item.identifier or "").split("/") if part]
        entries = self.hass.config_entries.async_loaded_entries(DOMAIN)
        if not parts and len(entries) == 1:
            parts = [entries[0].entry_id]  # skip a level with only one choice
        if not parts:
            children = [_folder(entry.entry_id, entry.title) for entry in entries]
            return _folder("", self.name, children)
        entry = self._entry(parts[0])
        path = "/".join(parts)
        if len(parts) == 1:
            names = [camera["name"] for camera in entry.runtime_data.cameras]
            return _folder(path, entry.title, [_folder(f"{path}/{n}", n) for n in names])
        if len(parts) == 2:
            days = await _recorded_days(entry, parts[1], dt_util.now().date())
            return _folder(path, parts[1], [_folder(f"{path}/{day}", day) for day in days])
        if len(parts) == 3:
            try:
                found = await entry.runtime_data.client.get(
                    "/api/recordings", cam=parts[1], date=parts[2]
                )
            except BridgeError as exc:
                raise MediaSourceError(str(exc)) from exc
            labels = await async_get_translations(
                self.hass, self.hass.config.language, "selector", [DOMAIN]
            )
            children = [_recording(path, recording, labels) for recording in reversed(found)]
            return _folder(path, f"{parts[1]} {parts[2]}", children)
        raise MediaSourceError("Unknown item")


def _folder(
    identifier: str, title: str, children: list[BrowseMediaSource] | None = None
) -> BrowseMediaSource:
    return BrowseMediaSource(
        domain=DOMAIN,
        identifier=identifier,
        media_class=MediaClass.DIRECTORY,
        media_content_type=MediaType.VIDEO,
        title=title,
        can_play=False,
        can_expand=True,
        children=children,
        children_media_class=MediaClass.DIRECTORY,
    )


def _recording(path: str, recording: dict[str, Any], labels: dict[str, str]) -> BrowseMediaSource:
    name = recording["url"].rpartition("/")[2].removesuffix(".mp4")
    thumbnail = THUMBNAIL_URL.format(
        entry_id=path.split("/")[0], camera=path.split("/")[1], name=name
    )
    start, end = recording["start"][11:], recording["end"][11:]
    key = f"component.{DOMAIN}.selector.recording_type.options.{recording['type']}"
    reason = f" · {labels[key]}" if key in labels else ""
    return BrowseMediaSource(
        domain=DOMAIN,
        identifier=f"{path}/{name}",
        media_class=MediaClass.VIDEO,
        media_content_type=MIME,
        title=f"{start} - {end}{reason}",
        thumbnail=thumbnail,
        can_play=True,
        can_expand=False,
    )
