import base64
import json
import threading
import urllib.error
import urllib.request
from dataclasses import replace

import pytest

from fake_nvr import JPEG
from xm_nvr_bridge import api as api_module
from xm_nvr_bridge.api import Api, ApiError, ApiServer
from xm_nvr_bridge.dvrip import DvripClient, DvripError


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


def test_recording_calendar_and_timeline(call, nvr):
    nvr.calendar_mask = 4
    nvr.minute_map = bytearray(720)
    nvr.minute_map[90] = 0x31
    status, calendar = call("/api/recordings/calendar?cam=front&month=2026-01")
    assert (status, calendar["days"]) == (200, ["2026-01-03"])
    status, timeline = call("/api/recordings/timeline?cam=front&date=2026-01-02")
    assert status == 200
    assert timeline["segments"] == [
        {"start": "2026-01-02T03:00:00", "end": "2026-01-02T03:01:00", "type": "regular"},
        {"start": "2026-01-02T03:01:00", "end": "2026-01-02T03:02:00", "type": "motion"},
    ]
    assert call("/api/recordings/calendar?cam=front&month=2026-02-01")[0] == 400
    assert call("/api/recordings/timeline?cam=front&date=today")[0] == 400


def test_calendar_follows_the_recorder_from_an_empty_month(call, nvr):
    path = "/api/recordings/calendar?month=2026-01&cam="
    nvr.calendar_masks = {0: 0, 1: 0, 2: 0}
    nvr.channel_recordings = {}
    assert call(path + "back")[1]["days"] == []

    nvr.calendar_masks = {0: 0b110, 1: 0b010, 2: 0b100}
    nvr.channel_recordings = {0: ["2026-01-02 03:00:00"], 1: ["2026-01-03 03:00:00"]}
    assert call(path + "front")[1]["days"] == ["2026-01-02"]
    assert call(path + "back")[1]["days"] == ["2026-01-03"]


def test_unanswered_thumbnails_do_not_block_commands(call, nvr, monkeypatch):
    nvr.recordings = ["2026-01-02 03:00:00", "2026-01-02 04:00:00"]
    asked, release = threading.Event(), threading.Event()
    attempts = []

    def silent(client, channel, item):
        attempts.append(item)
        asked.set()
        release.wait(10)
        raise DvripError("the device stopped responding")

    monkeypatch.setattr(DvripClient, "recording_thumbnail", silent)
    statuses = []
    threads = [
        threading.Thread(
            target=lambda hour=hour: statuses.append(
                call(f"/thumbnail/front/20260102-0{hour}0000.jpg")[0]
            )
        )
        for hour in (3, 4, 3)
    ]
    for thread in threads:
        thread.start()
    try:
        assert asked.wait(5)
        assert call("/api/motion")[0] == 200
        assert not release.is_set() and not statuses
    finally:
        release.set()
        for thread in threads:
            thread.join(10)
    assert sorted(statuses) == [404, 404, 502]
    assert len(attempts) == 1


def test_recording_thumbnail_and_negative_cache(call, nvr):
    nvr.recordings = ["2026-01-02 03:00:00"]
    path = "/thumbnail/front/20260102-030000.jpg"
    assert call(path) == (200, JPEG)
    nvr.thumbnail = None
    assert call(path) == (200, JPEG)
    missing = "/thumbnail/front/20260102-040000.jpg"
    nvr.recordings.append("2026-01-02 04:00:00")
    assert call(missing)[0] == 404
    logins = nvr.logins
    assert call(missing)[0] == 404
    assert nvr.logins == logins


def test_negative_thumbnail_cache_expires_after_insertion(nvr, config, device, monkeypatch):
    nvr.recordings = ["2026-01-02 03:00:00"]
    nvr.thumbnail = None
    api = Api(config, device, dict)
    now = 100.0
    monkeypatch.setattr(api_module.clock, "monotonic", lambda: now)
    recording_thumbnail = DvripClient.recording_thumbnail

    def slow_thumbnail(client, channel, item):
        nonlocal now
        result = recording_thumbnail(client, channel, item)
        now += 30.0
        return result

    monkeypatch.setattr(DvripClient, "recording_thumbnail", slow_thumbnail)
    with pytest.raises(ApiError):
        api.thumbnail("front", "20260102-030000")
    logins = nvr.logins
    now += 59.0
    with pytest.raises(ApiError):
        api.thumbnail("front", "20260102-030000")
    assert nvr.logins == logins
    now += 1.0
    with pytest.raises(ApiError):
        api.thumbnail("front", "20260102-030000")
    assert nvr.logins > logins


@pytest.mark.parametrize(
    "path",
    [
        "/api/recordings/calendar?cam=front&month=2026-1",
        "/api/recordings/timeline?cam=front&date=2026-1-2",
    ],
)
def test_recording_queries_require_zero_padded_dates(call, path):
    assert call(path)[0] == 400


@pytest.mark.parametrize("end", ["bad", "20260102-030000", "20260103-030001"])
def test_invalid_recording_ranges(call, end):
    assert call(f"/recording/front/20260102-030000.mp4?end={end}")[0] == 400


def test_motion_changes_one_channel_only(call, nvr):
    body = {"cam": "back", "enable": False}
    assert call("/api/motion", body)[0] == 200
    assert [c["Enable"] for c in nvr.data["Detect"]["MotionDetect"]] == [True, False]
    assert call("/api/motion")[1]["back"]["MotionDetect"]["enabled"] is False


def test_ignored_motion_write_is_an_error(call, nvr, monkeypatch):
    monkeypatch.setattr("xm_nvr_bridge.settings.WRITE_INTERVAL", 0)
    nvr.ignored_writes.add("Detect")
    assert call("/api/motion", {"cam": "front", "enable": False})[0] == 502


def test_delayed_camera_write_is_confirmed(call, nvr, monkeypatch):
    monkeypatch.setattr("xm_nvr_bridge.settings.WRITE_INTERVAL", 0)
    name = "bypass@Camera.WhiteLight.[0]"
    nvr.delayed_writes[name] = 1
    assert call("/api/settings", {"cam": "front", "light": "off"})[0] == 200
    assert nvr.data[name]["WorkMode"] == "Close"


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
