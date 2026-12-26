"""Entry point: starts every component and supervises them."""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading

from . import __version__, cameras, config, mediamtx, supervisor
from .api import API_PORT, Api, ApiServer
from .controls import Controls
from .device import Device
from .events import EventListener
from .mqtt import Mqtt
from .state import State
from .streams import CameraStream

log = logging.getLogger("xm_nvr_bridge")

UNPRIVILEGED_ID = 65534  # nobody


def drop_privileges() -> None:
    """Home Assistant options are readable by root only, so drop root after reading them."""
    if os.getuid() != 0:
        return
    try:
        os.setgroups([])
        os.setgid(UNPRIVILEGED_ID)
        os.setuid(UNPRIVILEGED_ID)
        os.environ["HOME"] = "/tmp"  # noqa: S108
    except PermissionError:
        log.warning("Cannot drop root privileges; start the container with a non-root user")


def main() -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout
    )
    try:
        settings = config.load()
    except config.ConfigError as exc:
        log.error("Configuration error: %s", exc)
        return 2
    logging.getLogger().setLevel(settings.log_level.upper())
    settings = supervisor.with_token(settings)
    drop_privileges()
    log.info("XM NVR Bridge %s", __version__)
    settings = supervisor.with_broker(settings)
    if not settings.rtsp_username:
        log.warning("RTSP streams have no password: set rtsp_username and rtsp_password")
    if not settings.api_token:
        log.info("HTTP API disabled: set api_token to enable it")

    stop = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.set())

    device, state = Device(settings), State()
    streams: list[CameraStream] = []
    api = Api(settings, device, lambda: {s.camera.name: s.streaming for s in streams}, state)
    # Started first: it must answer the health checks even if the NVR is off.
    server = ApiServer(api)
    threading.Thread(target=server.serve_forever, name="api", daemon=True).start()
    try:
        settings = cameras.detect(settings, device, stop)
        if stop.is_set():
            return 0
        streams += [CameraStream(device, camera, stop) for camera in settings.cameras]
        api.config = settings
        return run(settings, api, streams, stop)
    finally:
        stop.set()
        server.shutdown()
        log.info("Stopped")


def run(
    settings: config.Config, api: Api, streams: list[CameraStream], stop: threading.Event
) -> int:
    """Publish the cameras until a signal arrives or the RTSP server fails."""
    state = api.state
    threads: list[threading.Thread] = list(streams)
    controls = Controls(settings, api, state, stop)
    if settings.mqtt_host or settings.api_token:  # someone may read the state
        threads += [EventListener(settings, api.device, state, api.streaming, stop), controls]
    mqtt = Mqtt(settings, state, controls.submit) if settings.mqtt_host else None
    path = mediamtx.write_config(settings)
    rtsp_server = subprocess.Popen(["mediamtx", path])
    try:
        log.info("RTSP on port %d, HTTP on port %d", mediamtx.RTSP_PORT, API_PORT)
        for thread in threads:
            thread.start()
        if mqtt:
            mqtt.start()
        supervisor.announce(settings, API_PORT)
        while not stop.wait(1):
            if rtsp_server.poll() is not None:
                log.error("The RTSP server stopped (exit code %s)", rtsp_server.returncode)
                return 1
        return 0
    finally:
        stop.set()
        if mqtt:
            mqtt.stop()
        for thread in threads:
            if thread.ident:  # started
                thread.join(5)
        rtsp_server.terminate()
        try:
            rtsp_server.wait(5)
        except subprocess.TimeoutExpired:
            rtsp_server.kill()
        os.unlink(path)


if __name__ == "__main__":
    sys.exit(main())
