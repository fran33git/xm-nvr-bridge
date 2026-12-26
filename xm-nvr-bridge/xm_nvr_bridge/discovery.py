"""Entities created in Home Assistant through MQTT discovery."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from . import __version__
from .config import Config
from .settings import OTHER, SETTINGS

DIAGNOSTIC = {"entity_category": "diagnostic"}
CONFIG = {"entity_category": "config"}
HIDDEN = {"enabled_by_default": False}

PTZ_BUTTONS: dict[str, dict[str, Any]] = {
    "up": {"icon": "mdi:arrow-up"},
    "down": {"icon": "mdi:arrow-down"},
    "left": {"icon": "mdi:arrow-left"},
    "right": {"icon": "mdi:arrow-right"},
    "zoom_in": {"icon": "mdi:magnify-plus", **HIDDEN},
    "zoom_out": {"icon": "mdi:magnify-minus", **HIDDEN},
}


def _entities(config: Config) -> Iterator[tuple[bool, str, str, str, dict[str, Any]]]:
    """Yield (active, component, identifier, name, settings)."""
    prefix, controls = config.mqtt_prefix, config.mqtt_controls
    for camera in config.cameras:
        name, base = camera.name, f"{prefix}/{camera.name}"

        def state(topic: str, base: str = base, **settings: Any) -> dict[str, Any]:
            return {"state_topic": f"{base}/{topic}", **settings}

        yield (
            True,
            "binary_sensor",
            f"{name}_motion",
            f"{name} motion",
            state("motion/state", device_class="motion"),
        )
        yield (
            True,
            "binary_sensor",
            f"{name}_person",
            f"{name} person",
            state("person/state", device_class="occupancy", icon="mdi:account"),
        )
        yield (
            True,
            "binary_sensor",
            f"{name}_connectivity",
            f"{name} connectivity",
            state("connected", device_class="connectivity"),
        )
        yield (
            True,
            "sensor",
            f"{name}_bitrate",
            f"{name} bitrate",
            state(
                "bitrate",
                device_class="data_rate",
                unit_of_measurement="kbit/s",
                state_class="measurement",
                **DIAGNOSTIC,
            ),
        )
        yield (
            True,
            "sensor",
            f"{name}_last_recording",
            f"{name} last recording",
            state("last_recording", device_class="timestamp"),
        )
        yield (
            True,
            "sensor",
            f"{name}_motion_level",
            f"{name} motion sensitivity",
            state("motion/level", icon="mdi:tune", **DIAGNOSTIC),
        )
        yield (
            controls,
            "switch",
            f"{name}_motion_detection",
            f"{name} motion detection",
            state(
                "motion/enabled",
                command_topic=f"{base}/motion/set",
                icon="mdi:motion-sensor",
                **CONFIG,
            ),
        )
        for key, setting in SETTINGS.items():
            topic = f"{base}/{key}/state"
            entity = state(
                f"{key}/state",
                command_topic=f"{base}/{key}/set",
                icon=setting.icon,
                # Unavailable on the cameras that do not have this setting.
                availability=[
                    {"topic": f"{prefix}/status"},
                    {
                        "topic": topic,
                        "value_template": "{{ 'offline' if value == 'None' else 'online' }}",
                    },
                ],
                availability_mode="all",
                **CONFIG,
            )
            if setting.options:
                entity["options"] = list(setting.options)
                entity["value_template"] = f"{{{{ 'None' if value == '{OTHER}' else value }}}}"
            if setting.limits:
                entity["min"], entity["max"] = setting.limits
            yield controls, setting.component, f"{name}_{key}", f"{name} {setting.label}", entity
        for direction, settings in PTZ_BUTTONS.items():
            label = direction.replace("_", " ")
            button = {
                "command_topic": f"{base}/ptz/set",
                "payload_press": direction,
                **settings,
            }
            yield (
                controls and camera.ptz,
                "button",
                f"{name}_ptz_{direction}",
                f"{name} {label}",
                button,
            )

    nvr: dict[str, tuple[str, str, dict[str, Any]]] = {
        "firmware": ("sensor", "Firmware", {"icon": "mdi:chip"}),
        "disk_size": (
            "sensor",
            "Disk size",
            {"device_class": "data_size", "unit_of_measurement": "GB"},
        ),
        "oldest_recording": ("sensor", "Oldest recording", {"device_class": "timestamp"}),
        "auto_restart": ("sensor", "Next restart", {"device_class": "timestamp"}),
        "cloud": ("binary_sensor", "Cloud access", {"icon": "mdi:cloud"}),
    }
    for key, (component, name, settings) in nvr.items():
        source = {"state_topic": f"{prefix}/nvr/{key}"}
        yield True, component, f"nvr_{key}", name, source | settings | DIAGNOSTIC
    for payload, name, settings in (
        ("sync_time", "Synchronise clock", {"icon": "mdi:clock-check"}),
        ("reboot", "Restart", {"device_class": "restart", **HIDDEN}),
    ):
        command = {"command_topic": f"{prefix}/set", "payload_press": payload}
        yield controls, "button", f"nvr_{payload}", name, command | settings | CONFIG


def discovery_messages(config: Config) -> Iterator[tuple[str, str]]:
    """Yield topics and payloads. An empty payload removes an entity that is turned off."""
    node = config.mqtt_prefix.replace("/", "_")
    device = {
        "identifiers": [node],
        "name": "XM NVR",
        "manufacturer": "XiongMai",
        "sw_version": __version__,
    }
    for active, component, identifier, name, settings in _entities(config):
        unique_id = f"{node}_{identifier}"
        payload = {
            "name": name,
            "unique_id": unique_id,
            "device": device,
            **settings,
        }
        if "availability" not in payload:
            payload["availability_topic"] = f"{config.mqtt_prefix}/status"
        topic = f"homeassistant/{component}/{unique_id}/config"
        yield topic, json.dumps(payload) if active and config.mqtt_discovery else ""
