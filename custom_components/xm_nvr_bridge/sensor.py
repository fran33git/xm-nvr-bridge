"""Recordings, bit rate and information on the NVR."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfDataRate, UnitOfInformation
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .entity import BridgeEntity
from .hub import BridgeConfigEntry

DIAGNOSTIC = EntityCategory.DIAGNOSTIC
# The key is also the topic of the bridge.
CAMERA_SENSORS = (
    SensorEntityDescription(key="last_recording", device_class=SensorDeviceClass.TIMESTAMP),
    SensorEntityDescription(
        key="bitrate",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.KILOBITS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=DIAGNOSTIC,
    ),
)
NVR_SENSORS = (
    SensorEntityDescription(key="firmware", entity_category=DIAGNOSTIC),
    SensorEntityDescription(
        key="auto_restart",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=DIAGNOSTIC,
    ),
    SensorEntityDescription(
        key="oldest_recording",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=DIAGNOSTIC,
    ),
    SensorEntityDescription(
        key="disk_size",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.GIGABYTES,
        entity_category=DIAGNOSTIC,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: BridgeConfigEntry, add: AddConfigEntryEntitiesCallback
) -> None:
    hub = entry.runtime_data
    pairs: list[tuple[dict[str, Any] | None, SensorEntityDescription]] = []
    pairs += [(None, description) for description in NVR_SENSORS]
    pairs += [(camera, description) for camera in hub.cameras for description in CAMERA_SENSORS]
    entities = []
    for camera, description in pairs:
        entity = BridgeSensor(hub, camera, description.key, description.key)
        entity.entity_description = description
        entities.append(entity)
    add(entities)


class BridgeSensor(BridgeEntity, SensorEntity):
    @property
    def native_value(self) -> str | datetime | None:
        if self.payload and self.device_class == SensorDeviceClass.TIMESTAMP:
            return dt_util.parse_datetime(self.payload)
        return self.payload
