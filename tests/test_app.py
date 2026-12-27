"""Detection of the cameras, services of Home Assistant, recordings and events."""

import io
import json
import subprocess
import threading
import urllib.error
import urllib.request
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from http.client import IncompleteRead

import pytest

from fake_nvr import JPEG, i_frame, p_frame, synthetic_video
from test_api import call, serve  # noqa: F401
from xm_nvr_bridge import cameras, recordings, supervisor
from xm_nvr_bridge.api import Api
from xm_nvr_bridge.dvrip import RecordingParser
from xm_nvr_bridge.mqtt import Mqtt
from xm_nvr_bridge.state import State

RECORDING = "2026-01-02 03:00:00"
URL = "/recording/front/20260102-030000.mp4"


def test_cameras_are_detected(nvr, config, device):
    nvr.data["NetWork.ChnStatus"] = [
        {"Status": status} for status in ("Connected", "NoConfig", "NoConnect", "")
    ]
    found = cameras.detect(replace(config, cameras=()), device, threading.Event())
    assert [(camera.name, camera.channel) for camera in found.cameras] == [("d01", 1), ("d03", 3)]


def test_analog_channels_fall_back_to_channel_count(nvr, device):
    nvr.data["NetWork.ChnStatus"] = [{}, {}, {}]
    nvr.data["SystemInfo"] |= {"DigChannel": 0, "ChannelNum": 3}
    found = device.run(cameras.used_channels)
    assert [(camera.name, camera.channel, camera.index) for camera in found] == [
        ("d01", 1, 0),
        ("d02", 2, 1),
        ("d03", 3, 2),
    ]


@pytest.mark.parametrize(
    "system",
    [
        {"DigChannel": 2, "ChannelNum": 3},
        {"DigChannel": 0, "ChannelNum": 0},
        {"DigChannel": 0, "ChannelNum": 129},
    ],
)
def test_channel_fallback_is_bounded(nvr, device, system):
    nvr.data["NetWork.ChnStatus"] = [{}, {}]
    nvr.data["SystemInfo"] |= system
    assert device.run(cameras.used_channels) == ()


def test_listed_cameras_are_not_changed(nvr, config, device):
    assert cameras.detect(config, device, threading.Event()) is config
    assert nvr.logins == 0


def test_detection_waits_for_the_nvr(nvr, config, device, monkeypatch):
    monkeypatch.setattr(cameras, "RETRY", 0.01)
    nvr.unsupported = {"NetWork.ChnStatus"}
    threading.Timer(0.3, nvr.unsupported.clear).start()
    assert cameras.detect(replace(config, cameras=()), device, threading.Event()).cameras


@pytest.fixture
def home_assistant(monkeypatch):
    requests, answers = [], {}

    def urlopen(request, timeout):
        requests.append((request.full_url, json.loads(request.data or b"null")))
        return io.BytesIO(json.dumps({"data": answers}).encode())

    monkeypatch.setenv("SUPERVISOR_TOKEN", "token")
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return requests, answers


def test_broker_offered_by_home_assistant(config, home_assistant):
    home_assistant[1].update(host="core-mosquitto", port=1883, username="u", password="p")
    assert supervisor.with_broker(config).mqtt_host == "core-mosquitto"
    home_assistant[1].clear()
    assert supervisor.with_broker(config).mqtt_host == ""


def test_token_is_created_once(config, home_assistant, tmp_path):
    path = tmp_path / "token"
    config = replace(config, api_token="")
    token = supervisor.with_token(config, path).api_token
    assert len(token) > 30
    assert path.stat().st_mode & 0o777 == 0o600
    assert supervisor.with_token(config, path).api_token == token
    assert supervisor.with_token(replace(config, api_token="mine"), path).api_token == "mine"


def test_without_home_assistant_the_api_stays_closed(config, tmp_path, monkeypatch):
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    config = replace(config, api_token="")
    assert supervisor.with_token(config, tmp_path / "token") is config
    supervisor.announce(config, 1)


def test_announcement(config, home_assistant):
    supervisor.announce(config, 8099)
    [(url, body)] = home_assistant[0]
    assert url == "http://supervisor/discovery"
    assert body["service"] == "xm_nvr_bridge"
    assert body["config"]["token"] == "secret"


def test_parser_with_packets_of_any_size():
    data = i_frame(b"a" * 50) + p_frame(b"b" * 20) + b"\x00\x00\x01\xf9\x00\x00\x03\x00xyz"
    data += b"garbage" * 9 + i_frame(b"c" * 5) + p_frame(b"d" * 9) + b"\xff" * 40
    for size in (1, 7, 16, 1000):
        parser = RecordingParser()
        parts = [data[start : start + size] for start in range(0, len(data), size)]
        frames = [frame for part in parts for frame in parser.feed(part)]
        assert [frame.data[:1] for frame in frames] == [b"a", b"b", b"c", b"d"]
        assert (frames[0].codec, frames[0].fps, frames[0].keyframe) == ("hevc", 12, True)


def test_range_keeps_complete_gops():
    from xm_nvr_bridge.dvrip import VideoFrame
    from xm_nvr_bridge.recordings import trim_range

    start = datetime(2026, 1, 2, 3, 0, 1)
    end = datetime(2026, 1, 2, 3, 0, 3)

    def frame(second, key=False):
        return VideoFrame("h264", 25, key, str(second).encode(), start.replace(second=second))

    source = [frame(0, True), frame(0), frame(2, True), frame(2), frame(4, True)]
    assert [item.data for item in trim_range(iter(source), start, end)] == [
        b"0",
        b"0",
        b"2",
        b"2",
    ]


@pytest.fixture(scope="module")
def video():
    return b"".join(synthetic_video())


def frames_in(data, tmp_path):
    path = tmp_path / "x.mp4"
    path.write_bytes(data)
    entries = ["-count_frames", "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0"]
    command = ["ffprobe", "-v", "error", *entries, str(path)]
    return int(subprocess.run(command, capture_output=True, check=True).stdout)


def fetch(serve, config, device, path, headers=None):  # noqa: F811
    """`call` only understands JSON and JPEG."""
    api = Api(config, device, dict)
    port = serve(config, device).__closure__
    server = next(cell.cell_contents for cell in port if hasattr(cell.cell_contents, "api"))
    server.api = api
    request = urllib.request.Request(
        f"http://127.0.0.1:{server.server_address[1]}{path}",
        headers={"X-API-Token": "secret"} | (headers or {}),
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.status, dict(response.headers), response.read()


@pytest.mark.parametrize("limit", [recordings.SHORT, 0])
def test_recording(nvr, serve, config, device, video, tmp_path, monkeypatch, limit):  # noqa: F811
    monkeypatch.setattr("xm_nvr_bridge.api.SHORT", limit)
    nvr.recordings, nvr.recording = [RECORDING], video
    status, headers, data = fetch(serve, config, device, URL)
    assert (status, headers["Content-Type"]) == (200, "video/mp4")
    assert frames_in(data, tmp_path) == 24


def test_recording_range(nvr, serve, config, device, video, tmp_path):  # noqa: F811
    nvr.recording = video
    status, headers, data = fetch(serve, config, device, URL + "?end=20260102-030001")
    assert (status, headers["Content-Type"]) == (200, "video/mp4")
    assert frames_in(data, tmp_path) == 24
    assert [item for item in nvr.request_channels if item[0] in (1420, 1424)] == [
        (1424, 0),
        (1420, 0),
    ]


def test_part_of_a_recording(nvr, serve, config, device, video):  # noqa: F811
    nvr.recordings, nvr.recording = [RECORDING], video
    _, _, data = fetch(serve, config, device, URL)
    status, headers, part = fetch(serve, config, device, URL, {"Range": "bytes=10-19"})
    assert (status, part) == (206, data[10:20])
    assert headers["Content-Range"] == f"bytes 10-19/{len(data)}"
    assert fetch(serve, config, device, URL, {"Range": "bytes=-5"})[2] == data[-5:]


def test_recording_errors(nvr, call):  # noqa: F811
    nvr.recordings, nvr.recording = [RECORDING], b"no video here" * 9
    assert call("/api/recordings?cam=front")[1][0]["url"] == URL
    assert call(URL)[0] == 502
    assert call(URL.replace("0300", "0400"))[0] == 404
    assert call(URL.replace("front", "nope"))[0] == 404
    assert call("/recording/front/yesterday.mp4")[0] == 404
    assert call(URL, headers={})[0] == 401


def test_cache_and_limits(nvr, config, device, video):
    nvr.recordings, nvr.recording = [RECORDING], video
    api = Api(config, device, dict)
    first = api.recording("front", "20260102-030000")
    nvr.recording = b""
    assert api.recording("front", "20260102-030000") is first
    for _ in range(recordings.PARALLEL):
        api.files._slots.acquire()
    api.files._cache.clear()
    with pytest.raises(recordings.Busy):
        api.recording("front", "20260102-030000")


def test_abandoned_download_frees_everything(nvr, config, device, video):
    nvr.recordings, nvr.recording = [RECORDING], video
    files = Api(config, device, dict).files
    item = files.find(config.cameras[0], recordings.datetime(2026, 1, 2, 3))
    for _ in range(recordings.PARALLEL + 1):
        with closing(files.stream(item)) as stream:
            assert next(stream)


def test_events(serve, config, device):  # noqa: F811
    call = serve(config, device)  # noqa: F811
    server = next(c.cell_contents for c in call.__closure__ if hasattr(c.cell_contents, "api"))
    state = server.api.state
    state.publish("front/motion/state", "OFF")
    request = urllib.request.Request(
        f"http://127.0.0.1:{server.server_address[1]}/api/events",
        headers={"X-API-Token": "secret"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        assert json.loads(response.readline()) == {"front/motion/state": "OFF"}
        state.publish("front/motion/state", "ON")
        assert json.loads(response.readline()) == {"front/motion/state": "ON"}
    assert call("/api/state") == (200, {"front/motion/state": "ON"})
    assert call("/api/events", headers={})[0] == 401


def test_mqtt_sends_everything_when_it_connects(config, monkeypatch):
    state, sent = State(), {}
    state.publish("front/bitrate", "9")
    state.publish("front/event", "VideoMotion:start")
    mqtt = Mqtt(config, state, lambda *_: None)
    monkeypatch.setattr(mqtt.client, "publish", lambda t, p, **_: sent.update({t: p}))
    mqtt._on_connect(None, None, None, type("Ok", (), {"is_failure": False}), None)
    assert sent["xm-nvr/front/bitrate"] == "9"
    assert "xm-nvr/front/event" not in sent  # it would look like a new event
    assert any(topic.startswith("homeassistant/") and value for topic, value in sent.items())


def test_snapshots_do_not_repeat_a_failure(nvr, config, device, monkeypatch):
    monkeypatch.setattr("xm_nvr_bridge.api.grab_snapshot", lambda camera: b"picture")
    nvr.snapshot_code = 108
    api = Api(config, device, lambda: {"front": True})
    assert [api.snapshot("front") for _ in range(3)] == [b"picture"] * 3
    assert nvr.logins == 1
    nvr.snapshot_code = 0
    api._stream_snapshots["front"] = 0  # some minutes later
    assert api.snapshot("front") == JPEG


def test_no_cameras_yet(nvr, serve, config, device):  # noqa: F811
    """While the NVR is off, the container is healthy and the integration waits."""
    call = serve(replace(config, cameras=()), device)  # noqa: F811
    assert call("/api/health")[0] == 200
    assert call("/api/bridge")[0] == 503
    assert call("/api/bridge", headers={})[0] == 401


@pytest.mark.parametrize("answer", [None, {}, [None, {"Status": "Connected"}]])
def test_strange_channel_lists(nvr, device, answer):
    nvr.data["NetWork.ChnStatus"] = answer
    assert len(device.run(cameras.used_channels)) == bool(answer)


@pytest.mark.parametrize("limit", [recordings.SHORT, 0])
def test_broken_download(nvr, serve, config, device, video, monkeypatch, limit):  # noqa: F811
    monkeypatch.setattr("xm_nvr_bridge.api.SHORT", limit)
    nvr.recordings, nvr.recording, nvr.recording_cut = [RECORDING], video, True
    with pytest.raises((IncompleteRead, urllib.error.HTTPError)):
        fetch(serve, config, device, URL)


def test_ready_files_do_not_wait_for_the_others(config, device, monkeypatch):
    files, camera = recordings.Recordings(device), config.cameras[0]
    started, finish = threading.Event(), threading.Event()

    def convert(item):
        if item["FileName"] == "slow":
            started.set()
            assert finish.wait(10)
        return item["FileName"].encode()

    monkeypatch.setattr(files, "_convert", convert)
    slow = threading.Thread(target=files.cached, args=(camera, {"FileName": "slow"}))
    assert files.cached(camera, {"FileName": "ready"}) == b"ready"
    slow.start()
    assert started.wait(5)
    other = threading.Thread(target=files.cached, args=(camera, {"FileName": "ready"}))
    other.start()
    other.join(5)
    assert not other.is_alive()
    finish.set()
    slow.join(5)
    assert not files._preparing


def test_ignored_camera_setting_is_an_error(nvr, device, monkeypatch):
    from xm_nvr_bridge import settings
    from xm_nvr_bridge.dvrip import DvripError

    monkeypatch.setattr(settings, "WRITE_INTERVAL", 0)
    name = "bypass@Camera.WhiteLight.[0]"
    nvr.ignored_writes.add(name)
    with pytest.raises(DvripError, match="not stored"):
        device.run(lambda client: settings.write_settings(client, 0, {"light": "off"}))
