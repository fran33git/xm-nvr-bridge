import threading

import pytest

from fake_nvr import FakeNvr
from xm_nvr_bridge.config import Camera, Config
from xm_nvr_bridge.device import Device


@pytest.fixture
def nvr():
    server = FakeNvr()
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def config(nvr):
    return Config(
        nvr_host="127.0.0.1",
        nvr_port=nvr.port,
        nvr_username="user",
        nvr_password="test",
        api_token="secret",
        cameras=(Camera("front", 1), Camera("back", 2, "sub")),
    )


@pytest.fixture
def device(config):
    return Device(config)
