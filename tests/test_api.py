import base64
import json
import threading
import urllib.error
import urllib.request
from dataclasses import replace

import pytest

from fake_nvr import JPEG
from xm_nvr_bridge import api as api_module
from xm_nvr_bridge.api import Api, ApiServer


@pytest.fixture
def serve():
    servers = []

    def start(config, device, streaming=None):
        server = ApiServer(Api(config, device, lambda: streaming or {}), ("127.0.0.1", 0))
        servers.append(server)
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()

        def call(path, body=None, headers=None):
            headers = {"X-API-Token": "secret"} if headers is None else headers
            data = None if body is None else json.dumps(body).encode()
            url = f"http://127.0.0.1:{server.server_address[1]}{path}"
            request = urllib.request.Request(url, data, headers)
            try:
                with urllib.request.urlopen(request, timeout=10) as response:
                    status, raw = response.status, response.read()
            except urllib.error.HTTPError as error:
                status, raw = error.code, error.read()
            return status, raw if raw.startswith(b"\xff\xd8") else json.loads(raw)

        return call

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture
def call(serve, config, device):
    return serve(config, device, {"front": True})


def test_health_is_public(call):
    assert call("/api/health", headers={}) == (200, {"ok": True})


def test_authentication(call):
    basic = base64.b64encode(b"any:secret").decode()
    assert call("/api/info", headers={})[0] == 401
    assert call("/api/info", headers={"X-API-Token": "wrong"})[0] == 401
    assert call("/api/info", headers={"Authorization": "Basic !"})[0] == 401
    assert call("/api/info", headers={"Authorization": "Bearer secret"})[0] == 200
    assert call("/api/info", headers={"Authorization": f"Basic {basic}"})[0] == 200
    # Commands never accept credentials a browser would send by itself.
    assert call("/api/reboot", {}, {"Authorization": f"Basic {basic}"})[0] == 401


def test_without_a_token_the_api_is_closed(serve, config, device):
    call = serve(replace(config, api_token=""), device)
    assert call("/api/health", headers={})[0] == 200
    assert call("/api/info", headers={"X-API-Token": ""})[0] == 403
    assert call("/api/reboot", {}, {})[0] == 403


def test_info(call):
    status, info = call("/api/info")
    assert status == 200
    assert info["time"] == "2026-01-02T03:04:05"
    front, back = info["cameras"]
    assert (front["title"], front["streaming"]) == ("Front", True)
    assert (back["title"], back["streaming"]) == ("D02", False)


def test_storage(call):
    partition = call("/api/storage")[1][0]["partitions"][0]
    assert (partition["total_mb"], partition["free_mb"]) == (16, 1)


def test_recordings(call, nvr):
    assert call("/api/recordings?cam=front") == (200, [])
    nvr.recordings = ["2026-01-02 10:00:00"]
    assert call("/api/recordings?cam=front&date=2026-01-02")[1][0]["size_kb"] == 16
    assert call("/api/recordings?cam=front&date=today")[0] == 400
    assert call("/api/recordings")[0] == 404


def test_motion_changes_one_channel_only(call, nvr):
    body = {"cam": "back", "enable": False}
    assert call("/api/motion", body)[0] == 200
    assert [c["Enable"] for c in nvr.data["Detect"]["MotionDetect"]] == [True, False]
    assert call("/api/motion")[1]["back"]["MotionDetect"]["enabled"] is False


@pytest.mark.parametrize(
    ("path", "body", "status"),
    [
        ("/api/motion", {"cam": "front", "enable": "false"}, 400),
        ("/api/motion", {"cam": "front", "enable": True, "type": "Other"}, 400),
        ("/api/motion", {"cam": "nope", "enable": True}, 404),
        ("/api/motion", ["list"], 400),
        ("/api/ptz", {"cam": "front", "direction": "sideways"}, 400),
        ("/api/ptz", {"cam": "front", "direction": "up", "duration": 60}, 400),
        ("/api/ptz", {"cam": "front", "direction": "up", "duration": 0.1}, 400),
        ("/api/ptz", {"cam": "front", "direction": "up", "speed": "5"}, 400),
        ("/api/time", {"pad": "x" * 20000}, 413),
        ("/api/other", {}, 404),
    ],
)
def test_invalid_commands(call, path, body, status):
    assert call(path, body)[0] == status


def test_ptz_uses_the_protocol_command(call, nvr):
    assert call("/api/ptz", {"cam": "back", "direction": "up", "duration": 0.5})[0] == 200
    sent = [body["OPPTZControl"] for message, body in nvr.requests if message == 1400]
    assert sent[0]["Command"] == "DirectionUp"


def test_ptz_inverted(serve, config, device, nvr):
    camera = replace(config.cameras[0], ptz_invert=True)
    call = serve(replace(config, cameras=(camera,)), device)
    for direction in ("up_left", "up"):
        assert call("/api/ptz", {"cam": "front", "direction": direction})[0] == 200
    sent = [body["OPPTZControl"] for message, body in nvr.requests if message == 1400]
    assert {item["Command"] for item in sent} == {"DirectionRightUp", "DirectionUp"}


def test_set_time(call, nvr):
    assert call("/api/time", {})[0] == 200
    assert any("OPTimeSetting" in body for message, body in nvr.requests if message == 1450)


def test_snapshot(call):
    assert call("/snapshot/front.jpg") == (200, JPEG)
    assert call("/snapshot/nope.jpg")[0] == 404


def test_snapshot_falls_back_to_the_stream(call, nvr, monkeypatch):
    nvr.snapshot_code = 108
    monkeypatch.setattr(api_module, "grab_snapshot", lambda camera: JPEG + b"stream")
    assert call("/snapshot/front.jpg") == (200, JPEG + b"stream")
    assert call("/snapshot/back.jpg")[0] == 502
