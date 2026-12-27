"""Find the cameras by asking the NVR, when the configuration does not list them."""

from __future__ import annotations

import logging
import threading
from dataclasses import replace

from .config import Camera, Config
from .device import Device, LoginSuspended
from .dvrip import DvripClient, DvripError

log = logging.getLogger(__name__)

RETRY = 15.0
UNUSED = (None, "", "NoConfig")


def used_channels(client: DvripClient) -> tuple[Camera, ...]:
    """A camera that is offline now is included: only unused channels are not."""
    statuses = client.channel_statuses()
    statuses = statuses if isinstance(statuses, list) else []
    found = tuple(
        # The name depends on the channel only: titles can change, addresses should not.
        Camera(f"d{number:02}", number)
        for number, status in enumerate(statuses, 1)
        if isinstance(status, dict) and status.get("Status") not in UNUSED
    )
    if found or any(
        isinstance(status, dict) and status.get("Status") not in (None, "") for status in statuses
    ):
        return found
    system = client.system_info()
    count = system.get("ChannelNum")
    if system.get("DigChannel") != 0 or type(count) is not int or not 1 <= count <= 128:
        return ()
    return tuple(Camera(f"d{number:02}", number) for number in range(1, count + 1))


def detect(config: Config, device: Device, stop: threading.Event) -> Config:
    """Fill in the cameras, waiting for the NVR if it does not answer."""
    if config.cameras:
        return config
    while not stop.is_set():
        wait = RETRY
        try:
            cameras = device.run(used_channels)
            if cameras:
                names = ", ".join(camera.name for camera in cameras)
                log.info("%d camera(s) found on the NVR: %s", len(cameras), names)
                return replace(config, cameras=cameras)
            log.error("The NVR does not report any camera: list them in the configuration")
        except LoginSuspended as exc:
            wait = exc.seconds + 1
        except DvripError as exc:
            log.error("Cannot read the cameras from the NVR: %s; retrying in %.0f s", exc, wait)
        stop.wait(wait)
    return config
