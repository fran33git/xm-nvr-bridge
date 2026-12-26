"""Configuration, from Home Assistant options or from environment variables."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

OPTIONS_FILE = Path("/data/options.json")
NAME_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
PREFIX_PATTERN = re.compile(r"[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*")
STREAMS = {"main": "Main", "sub": "Extra1"}
LOG_LEVELS = ("debug", "info", "warning", "error")

ENVIRONMENT = (
    "nvr_host",
    "nvr_port",
    "nvr_username",
    "nvr_password",
    "rtsp_username",
    "rtsp_password",
    "api_token",
    "mqtt_host",
    "mqtt_port",
    "mqtt_username",
    "mqtt_password",
    "mqtt_prefix",
    "mqtt_discovery",
    "mqtt_controls",
    "log_level",
)
SECRETS = ("nvr_password", "rtsp_password", "api_token", "mqtt_password")


class ConfigError(ValueError):
    """The configuration is not usable; the message is meant for the user."""


@dataclass(frozen=True)
class Camera:
    name: str
    channel: int  # 1-based, as shown on the NVR
    stream: str = "main"
    transcode: bool = False
    ptz: bool = False
    ptz_invert: bool = False

    @property
    def index(self) -> int:
        """0-based channel, as used by the DVRIP protocol."""
        return self.channel - 1


@dataclass(frozen=True)
class Config:
    nvr_host: str
    nvr_username: str
    cameras: tuple[Camera, ...]
    nvr_password: str = field(default="", repr=False)
    nvr_port: int = 34567
    rtsp_username: str = ""
    rtsp_password: str = field(default="", repr=False)
    api_token: str = field(default="", repr=False)
    mqtt_host: str = ""
    mqtt_port: int = 1883
    mqtt_username: str = ""
    mqtt_password: str = field(default="", repr=False)
    mqtt_prefix: str = "xm-nvr"
    mqtt_discovery: bool = True
    mqtt_controls: bool = False
    log_level: str = "info"

    def camera(self, name: object) -> Camera | None:
        return next((camera for camera in self.cameras if camera.name == name), None)


def _bool(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "1", "yes", "on"):
        return True
    if text in ("false", "0", "no", "off", ""):
        return False
    raise ConfigError(f"{name}: expected true or false, got {value!r}")


def _int(value: Any, name: str, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ConfigError(f"{name}: expected a number, got {value!r}") from None
    if not low <= number <= high:
        raise ConfigError(f"{name}: must be between {low} and {high}")
    return number


def _camera(raw: Any) -> Camera:
    if not isinstance(raw, Mapping):
        raise ConfigError("cameras: every entry needs a name and a channel")
    name = str(raw.get("name", "")).strip()
    if not NAME_PATTERN.fullmatch(name):
        raise ConfigError(
            f"camera name {name!r}: use lowercase letters, digits, '-' and '_' (max 32)"
        )
    stream = str(raw.get("stream") or "main")
    if stream not in STREAMS:
        raise ConfigError(f"camera {name}: stream must be 'main' or 'sub'")
    return Camera(
        name=name,
        channel=_int(raw.get("channel"), f"camera {name}: channel", 1, 256),
        stream=stream,
        **{
            option: _bool(raw.get(option) or False, f"camera {name}: {option}")
            for option in ("transcode", "ptz", "ptz_invert")
        },
    )


def parse_cameras(text: str) -> list[dict[str, Any]]:
    """Parse the CAMERAS variable: name:channel[:main|sub][:h264][:ptz|ptz-invert],..."""
    cameras = []
    for item in filter(None, (part.strip() for part in text.split(","))):
        name, *rest = item.split(":")
        if not rest:
            raise ConfigError(f"CAMERAS: {item!r} has no channel, use name:channel")
        camera: dict[str, Any] = {"name": name, "channel": rest[0]}
        for flag in rest[1:]:
            if flag in STREAMS:
                camera["stream"] = flag
            elif flag == "h264":
                camera["transcode"] = True
            elif flag in ("ptz", "ptz-invert"):
                camera |= {"ptz": True, "ptz_invert": flag == "ptz-invert"}
            else:
                raise ConfigError(f"CAMERAS: unknown flag {flag!r} in {item!r}")
        cameras.append(camera)
    return cameras


def build(options: Mapping[str, Any]) -> Config:
    def text(name: str, default: str = "") -> str:
        value = options.get(name)
        return default if value is None else str(value).strip()

    def secret(name: str) -> str:
        value = options.get(name)
        return "" if value is None else str(value)

    def number(name: str, default: int) -> Any:
        value = options.get(name)
        return default if value is None else value

    host = text("nvr_host")
    if not host:
        raise ConfigError("nvr_host is required")
    cameras = tuple(_camera(raw) for raw in options.get("cameras") or ())
    if len({camera.name for camera in cameras}) != len(cameras):
        raise ConfigError("camera names must be unique")
    rtsp_username, rtsp_password = text("rtsp_username"), secret("rtsp_password")
    if bool(rtsp_username) != bool(rtsp_password):
        raise ConfigError("set both rtsp_username and rtsp_password, or neither")
    prefix = text("mqtt_prefix") or "xm-nvr"
    if not PREFIX_PATTERN.fullmatch(prefix):
        raise ConfigError("mqtt_prefix: use letters, digits, '-', '_' and '/'")
    log_level = text("log_level", "info").lower() or "info"
    if log_level not in LOG_LEVELS:
        raise ConfigError(f"log_level: use one of {', '.join(LOG_LEVELS)}")
    return Config(
        nvr_host=host,
        nvr_port=_int(number("nvr_port", 34567), "nvr_port", 1, 65535),
        nvr_username=text("nvr_username") or "admin",
        nvr_password=secret("nvr_password"),
        cameras=cameras,
        rtsp_username=rtsp_username,
        rtsp_password=rtsp_password,
        api_token=secret("api_token").strip(),
        mqtt_host=text("mqtt_host"),
        mqtt_port=_int(number("mqtt_port", 1883), "mqtt_port", 1, 65535),
        mqtt_username=text("mqtt_username"),
        mqtt_password=secret("mqtt_password"),
        mqtt_prefix=prefix,
        mqtt_discovery=_bool(options.get("mqtt_discovery", True), "mqtt_discovery"),
        mqtt_controls=_bool(options.get("mqtt_controls", False), "mqtt_controls"),
        log_level=log_level,
    )


def from_environment(environ: Mapping[str, str]) -> dict[str, Any]:
    options: dict[str, Any] = {}
    for name in ENVIRONMENT:
        variable = name.upper()
        if environ.get(variable):
            options[name] = environ[variable]
        elif name in SECRETS and environ.get(f"{variable}_FILE"):
            path = Path(environ[f"{variable}_FILE"])
            try:
                options[name] = path.read_text(encoding="utf-8").rstrip("\r\n")
            except OSError as exc:
                raise ConfigError(f"{variable}_FILE: cannot read {path}: {exc.strerror}") from exc
    # Without cameras, they are read from the NVR.
    options["cameras"] = parse_cameras(environ.get("CAMERAS", ""))
    return options


def load(environ: Mapping[str, str] = os.environ, options_file: Path = OPTIONS_FILE) -> Config:
    if options_file.exists():
        try:
            options = json.loads(options_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ConfigError(f"cannot read {options_file}: {exc}") from exc
    else:
        options = from_environment(environ)
    return build(options)
