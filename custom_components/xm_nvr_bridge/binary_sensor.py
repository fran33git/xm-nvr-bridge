"""Motion, persons, connectivity and cloud access."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import BridgeEntity
from .hub import BridgeConfigEntry, Hub
from .settings import add_when_known


async def async_setup_entry(
    hass: HomeAssistant, entry: BridgeConfigEntry, add: AddConfigEntryEntitiesCallback
) -> None:
    hub = entry.runtime_data
    entities: list[BridgeEntity] = [Cloud(hub, None, "cloud", "cloud")]
    for camera in hub.cameras:
        entities.append(Motion(hub, camera, "motion", "motion/state"))
        entities.append(Connectivity(hub, camera, "connectivity", "connected"))
    add(entities)

    def person(hub: Hub, camera: dict[str, Any], *_: str) -> BridgeEntity:
        return Person(hub, camera, "person", "person/state")

    # Only for the cameras that can recognise a person.
    add_when_known(entry, add, ("person_detection",), person)


class BridgeBinarySensor(BridgeEntity, BinarySensorEntity):
    @property
    def is_on(self) -> bool | None:
        return None if self.payload is None else self.payload == "ON"


class Motion(BridgeBinarySensor):
    _attr_device_class = BinarySensorDeviceClass.MOTION


class Person(BridgeBinarySensor):
    _attr_device_class = BinarySensorDeviceClass.OCCUPANCY


class Connectivity(BridgeBinarySensor):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    needs_nvr = False


class Cloud(BridgeBinarySensor):
    _attr_entity_category = EntityCategory.DIAGNOSTIC
