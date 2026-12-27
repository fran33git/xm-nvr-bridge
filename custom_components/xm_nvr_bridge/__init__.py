"""XM NVR Bridge: cameras, sensors, controls and recordings of a XiongMai NVR."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .client import BridgeAuthError, BridgeClient, BridgeError
from .const import DOMAIN, PLATFORMS
from .http import RecordingView, ThumbnailView
from .hub import BridgeConfigEntry, Hub

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    hass.http.register_view(RecordingView(hass))
    hass.http.register_view(ThumbnailView(hass))
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BridgeConfigEntry) -> bool:
    data = entry.data
    client = BridgeClient(
        async_get_clientsession(hass), data[CONF_HOST], data[CONF_PORT], data[CONF_TOKEN]
    )
    try:
        bridge = await client.get("/api/bridge")
        values = await client.get("/api/state")
    except BridgeAuthError as exc:
        raise ConfigEntryAuthFailed(str(exc)) from exc
    except BridgeError as exc:
        raise ConfigEntryNotReady(str(exc)) from exc
    hub = entry.runtime_data = Hub(hass, entry, client, bridge)
    hub.values, hub.connected = values, True
    nvr = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        name="NVR",
        manufacturer="XiongMai",
    )
    hub.device_id = nvr.id
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(hass, hub.run(), "xm_nvr_bridge events")
    return True


async def async_unload_entry(hass: HomeAssistant, entry: BridgeConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: BridgeConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Allow deleting the cameras that are no longer configured."""
    current = {(DOMAIN, entry.entry_id)}
    current |= {(DOMAIN, f"{entry.entry_id}_{c['name']}") for c in entry.runtime_data.cameras}
    return not device.identifiers & current
