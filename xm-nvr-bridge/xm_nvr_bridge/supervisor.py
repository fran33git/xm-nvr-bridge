"""Services of the Home Assistant Supervisor. Everywhere else, these functions do nothing."""

from __future__ import annotations

import json
import logging
import os
import secrets
import socket
import urllib.request
from dataclasses import replace
from pathlib import Path
from typing import Any

from .config import Config

log = logging.getLogger(__name__)

TOKEN_FILE = Path("/data/api_token")
SERVICE = "xm_nvr_bridge"  # domain of the integration


def _call(path: str, body: dict[str, Any] | None = None) -> Any:
    request = urllib.request.Request(
        f"http://supervisor/{path}",
        None if body is None else json.dumps(body).encode(),
        {
            "Authorization": f"Bearer {os.environ['SUPERVISOR_TOKEN']}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)["data"]


def available() -> bool:
    return bool(os.environ.get("SUPERVISOR_TOKEN"))


def with_token(config: Config, path: Path = TOKEN_FILE) -> Config:
    """Create a secret for the integration, unless the user chose one."""
    if config.api_token or not available():
        return config
    try:
        token = path.read_text().strip() if path.exists() else ""
        if not token:
            token = secrets.token_urlsafe(32)
            path.touch(mode=0o600)
            path.write_text(token)
    except OSError as exc:
        log.warning("Cannot store the token of the API: %s", exc)
        return config
    return replace(config, api_token=token)


def with_broker(config: Config) -> Config:
    """Fill in the broker offered by Home Assistant, unless one is configured."""
    if config.mqtt_host or not available():
        return config
    try:
        data = _call("services/mqtt")
        if data.get("ssl"):
            log.warning("The Home Assistant broker requires TLS, which is not supported")
            return config
        return replace(
            config,
            mqtt_host=data["host"],
            mqtt_port=int(data["port"]),
            mqtt_username=data.get("username") or "",
            mqtt_password=data.get("password") or "",
        )
    except (OSError, ValueError, KeyError, TypeError):
        log.info("No MQTT broker offered by Home Assistant")
        return config


def announce(config: Config, port: int) -> None:
    """Let Home Assistant propose the integration, already configured."""
    if not available() or not config.api_token:
        return
    data = {"host": socket.gethostname(), "port": port, "token": config.api_token}
    try:
        _call("discovery", {"service": SERVICE, "config": data})
        log.info("Announced to Home Assistant")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log.warning("Cannot announce the bridge to Home Assistant: %s", exc)
