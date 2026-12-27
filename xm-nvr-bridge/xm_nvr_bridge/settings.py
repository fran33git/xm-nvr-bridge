"""Settings kept by each camera, which the NVR forwards to it.

This table is the only place to change to expose another setting: the HTTP API
and the MQTT entities are both derived from it.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from .dvrip import CommandError, DvripClient, DvripError

OTHER = "other"  # a mode of the camera that is not among the options
WRITE_ATTEMPTS = 10
WRITE_INTERVAL = 0.5


def verify_change(check: Callable[[], bool], description: str) -> None:
    for attempt in range(WRITE_ATTEMPTS):
        if check():
            return
        if attempt + 1 < WRITE_ATTEMPTS:
            time.sleep(WRITE_INTERVAL)
    raise DvripError(f"{description}: write was not stored")


@dataclass(frozen=True)
class Setting:
    label: str
    config: str  # name of the configuration on the camera
    path: tuple[str, ...]
    icon: str
    options: dict[str, Any] | None = None  # our name -> value on the camera
    limits: tuple[int, int] | None = None  # neither options nor limits: on or off

    @property
    def component(self) -> str:
        """Kind of entity in Home Assistant."""
        return "select" if self.options else "number" if self.limits else "switch"

    @property
    def allowed(self) -> Any:
        if self.options:
            return list(self.options)
        if self.limits:
            return {"min": self.limits[0], "max": self.limits[1]}
        return [True, False]

    def decode(self, raw: Any) -> Any:
        if self.options:
            return next((name for name, value in self.options.items() if value == raw), OTHER)
        return raw if self.limits else bool(raw)

    def encode(self, value: Any, current: Any) -> Any:
        """Convert to the camera's value; raise ValueError if it is not allowed."""
        if self.options:
            if isinstance(value, str) and value in self.options:
                return self.options[value]
        elif self.limits:
            if type(value) is int and self.limits[0] <= value <= self.limits[1]:
                return value
        elif isinstance(value, bool):
            return type(current)(value)  # some firmware uses 0 and 1
        raise ValueError(f"allowed values: {self.allowed}")

    def holder(self, data: Any) -> dict[str, Any] | None:
        """The object that contains the value, or None if this camera does not have it."""
        if isinstance(data, list):
            data = data[0] if data else None
        for key in self.path[:-1]:
            data = data.get(key) if isinstance(data, dict) else None
        return data if isinstance(data, dict) and self.path[-1] in data else None


LEVELS = {"low": 0, "medium": 1, "high": 2}
SETTINGS = {
    "light": Setting(
        "light",
        "Camera.WhiteLight",
        ("WorkMode",),
        "mdi:lightbulb",
        options={
            "off": "Close",
            "on": "KeepOpen",
            "auto": "Auto",
            "scheduled": "Timing",
            "motion": "Intelligent",
        },
    ),
    "light_brightness": Setting(
        "light brightness",
        "Camera.WhiteLight",
        ("Brightness",),
        "mdi:brightness-6",
        limits=(1, 100),
    ),
    "tracking": Setting("tracking", "Detect.DetectTrack", ("Enable",), "mdi:crosshairs"),
    "tracking_sensitivity": Setting(
        "tracking sensitivity",
        "Detect.DetectTrack",
        ("Sensitivity",),
        "mdi:tune",
        options=LEVELS,
    ),
    "person_detection": Setting(
        "person detection", "Detect.HumanDetection", ("Enable",), "mdi:human"
    ),
    "person_sensitivity": Setting(
        "person sensitivity",
        "Detect.HumanDetection",
        ("Sensitivity",),
        "mdi:tune",
        options=LEVELS,
    ),
}


def read_settings(client: DvripClient, channel: int) -> dict[str, Any]:
    """Return the settings this camera has, skipping those it does not support."""
    values: dict[str, Any] = {}
    for config in dict.fromkeys(setting.config for setting in SETTINGS.values()):
        try:
            data = client.camera_setting(channel, config)
        except CommandError:
            continue
        for name, setting in SETTINGS.items():
            holder = setting.holder(data) if setting.config == config else None
            if holder is not None:
                values[name] = setting.decode(holder[setting.path[-1]])
    return values


def write_settings(client: DvripClient, channel: int, changes: dict[str, Any]) -> None:
    """Change some values and leave the others alone. Raise ValueError before any write."""
    pending: dict[str, Any] = {}
    expected: dict[str, list[tuple[Setting, Any]]] = {}
    for name, value in changes.items():
        setting = SETTINGS[name]
        if setting.config not in pending:
            pending[setting.config] = client.camera_setting(channel, setting.config)
        holder = setting.holder(pending[setting.config])
        if holder is None:
            raise ValueError(f"{name}: not supported by this camera")
        key = setting.path[-1]
        try:
            holder[key] = setting.encode(value, holder[key])
        except ValueError as exc:
            raise ValueError(f"{name}: {exc}") from None
        expected.setdefault(setting.config, []).append((setting, holder[key]))
    for config, data in pending.items():
        client.set_camera_setting(channel, config, data)
    for config, fields in expected.items():

        def confirmed(config: str = config, fields: list[tuple[Setting, Any]] = fields) -> bool:
            current = client.camera_setting(channel, config)
            return all(
                (holder := setting.holder(current)) is not None
                and holder[setting.path[-1]] == value
                for setting, value in fields
            )

        verify_change(confirmed, f"{config}.[{channel}]")


def payloads(values: dict[str, Any], names: Iterable[str] = SETTINGS) -> dict[str, str]:
    """MQTT payloads; "None" means that the camera does not have the setting."""
    result = {}
    for name in names:
        value = values.get(name)
        result[name] = ("ON" if value else "OFF") if isinstance(value, bool) else str(value)
    return result


def parse_payload(name: str, payload: str) -> Any:
    """Convert an MQTT payload; `encode` refuses what is not valid."""
    component = SETTINGS[name].component
    if component == "switch":
        return {"ON": True, "OFF": False}.get(payload)
    if component == "number":
        return int(payload) if payload.isascii() and payload.isdigit() else None
    return payload
