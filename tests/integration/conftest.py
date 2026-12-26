"""A real Home Assistant, talking to the real bridge, talking to the simulated NVR."""

import sys
import threading
from pathlib import Path

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

ROOT = Path(__file__).parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "xm-nvr-bridge")]

# Imported now, or Home Assistant would only see the integrations of the test package.
import custom_components  # noqa: E402, F401

from fake_nvr import FakeNvr  # noqa: E402
from xm_nvr_bridge.api import Api, ApiServer  # noqa: E402
from xm_nvr_bridge.config import Camera, Config  # noqa: E402
from xm_nvr_bridge.controls import Controls  # noqa: E402
from xm_nvr_bridge.device import Device  # noqa: E402
from xm_nvr_bridge.events import EventListener  # noqa: E402
from xm_nvr_bridge.state import State  # noqa: E402

TOKEN = "secret"


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations, socket_enabled):
    pass


class Bridge:
    """The parts of the app that the integration uses, without video."""

    def __init__(self, nvr, port=0):
        self.config = Config(
            nvr_host="127.0.0.1",
            nvr_port=nvr.port,
            nvr_username="user",
            nvr_password="test",
            api_token=TOKEN,
            rtsp_username="viewer",
            rtsp_password="p@ss",
            cameras=(Camera("front", 1, ptz=True), Camera("back", 2)),
        )
        device, self.state, self.stopping = Device(self.config), State(), threading.Event()
        self.api = Api(self.config, device, lambda: {"front": True, "back": True}, self.state)
        self.controls = Controls(self.config, self.api, self.state, self.stopping)
        self.events = EventListener(
            self.config, device, self.state, self.api.streaming, self.stopping
        )
        self.server = ApiServer(self.api, ("127.0.0.1", port))
        self.port = self.server.server_address[1]
        self.threads = [self.controls, self.events]
        self.threads.append(threading.Thread(target=self.server.serve_forever, args=(0.05,)))
        for thread in self.threads:
            thread.daemon = True
            thread.start()

    def stop(self):
        self.stopping.set()
        self.server.shutdown()
        self.server.server_close()
        for thread in self.threads:
            thread.join(10)


@pytest.fixture
def nvr():
    server = FakeNvr()
    server.recordings = ["2026-01-02 03:00:00"]
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def bridge(nvr):
    bridge = Bridge(nvr)
    yield bridge
    bridge.stop()


@pytest.fixture
def data(bridge):
    return {"host": "127.0.0.1", "port": bridge.port, "rtsp_port": 8554, "token": TOKEN}


@pytest.fixture
def entry(hass, data):
    entry = MockConfigEntry(domain="xm_nvr_bridge", title="XM NVR", data=data, unique_id="uuid")
    entry.add_to_hass(hass)
    return entry
