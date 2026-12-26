"""Configuration of the bundled RTSP server."""

from __future__ import annotations

import json
import os
import tempfile
from typing import Any

from .config import Config
from .streams import RTSP_PORT

LOOPBACK = ["127.0.0.1", "::1"]


def server_config(config: Config) -> dict[str, Any]:
    reader: dict[str, Any] = {"user": "any", "permissions": [{"action": "read"}]}
    if config.rtsp_username:
        reader |= {"user": config.rtsp_username, "pass": config.rtsp_password}
    return {
        "logLevel": "warn",
        "authInternalUsers": [
            # Only this container may publish.
            {
                "user": "any",
                "ips": LOOPBACK,
                "permissions": [{"action": "publish"}, {"action": "read"}],
            },
            reader,
        ],
        "rtspAddress": f":{RTSP_PORT}",
        "rtspTransports": ["tcp"],
        **dict.fromkeys(("rtmp", "hls", "webrtc", "srt", "moq"), False),
        "paths": {camera.name: {} for camera in config.cameras},
    }


def write_config(config: Config) -> str:
    """Write a private configuration file and return its path (JSON is valid YAML)."""
    descriptor, path = tempfile.mkstemp(prefix="mediamtx-", suffix=".yml")
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        json.dump(server_config(config), file)
    return path
