import json
import threading
import time
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytest

from xm_nvr_bridge.api import Api, ApiError
from xm_nvr_bridge.controls import MAX_PENDING, Controls, next_restart
from xm_nvr_bridge.discovery import discovery_messages
from xm_nvr_bridge.dvrip import DvripError
from xm_nvr_bridge.events import EventListener
from xm_nvr_bridge.mqtt import Mqtt
from xm_nvr_bridge.state import State


@pytest.fixture
def state():
    return State()


@pytest.fixture
def sent(state):
    return state._values


@pytest.fixture
def controls(config, device, state):
    return Controls(config, Api(config, device, dict, state), state, threading.Event())


def test_state(nvr, controls, sent):
    nvr.recordings = ["2026-01-01 10:00:00"]  # yesterday, for the simulated clock
    controls._poll()
    assert sent["front/bitrate"] == "900"
    assert sent["front/motion/enabled"] == "ON"
    assert sent["front/motion/level"] == "3"
    assert sent["front/last_recording"].startswith("2026-01-01T10:00:00")
    assert sent["nvr/disk_size"] == "0"
    assert sent["nvr/oldest_recording"].startswith("2026-01-01T00:00:00")
    assert sent["nvr/cloud"] == "ON"
    assert sent["nvr/auto_restart"].startswith("2026-01-06T01:00:00")  # the next Tuesday


@pytest.mark.parametrize(
    ("day", "hour", "expected"),
    [
        ("Friday", 3, "2026-01-09T03"),  # today, but already past
        ("Friday", 4, "2026-01-02T04"),
        ("EveryDay", 1, "2026-01-03T01"),
        ("Never", 1, "None"),
        ("Friday", None, "None"),
    ],
)
def test_next_restart(day, hour, expected):
    settings = {"AutoRebootDay": day, "AutoRebootHour": hour}
    assert next_restart(settings, datetime(2026, 1, 2, 3, 4, 5)).startswith(expected)


def test_no_recordings_and_missing_settings(nvr, controls, sent):
    del nvr.data["NetWork.Nat"]
    nvr.unsupported = {"NetWork.Nat"}
    controls._poll()
    assert sent["front/last_recording"] == "None"
    assert "nvr/cloud" not in sent


def test_one_failure_does_not_hide_the_rest(nvr, controls, sent):
    nvr.broken = {(1042, "NetWork.Nat"), (1042, "bypass@Camera.WhiteLight.[0]")}
    del nvr.data["General.AutoMaintain"]  # accepted, but without an answer
    controls._poll()
    assert sent["nvr/firmware"] == "V1"
    assert "nvr/cloud" not in sent
    assert sent["front/motion/enabled"] == "ON"
    assert "front/last_recording" in sent
    assert "front/light/state" not in sent
    assert sent["back/light/state"] == "None"


def test_an_nvr_that_is_off_is_asked_once(nvr, controls):
    nvr.broken = {(1000, "")}
    with pytest.raises(DvripError):
        controls._poll()
    assert [message for message, _ in nvr.requests] == [1000]


def test_partitions_without_recordings(nvr, controls, sent):
    parts = nvr.data["StorageInfo"][0]["Partition"]
    parts.append({"TotalSpace": "0x10", "OldStartTime": "0000-00-00 00:00:00"})
    controls._poll()
    assert sent["nvr/oldest_recording"].startswith("2026-01-01T00:00:00")


def test_the_nvr_is_not_polled_continuously(nvr, controls):
    controls._poll()
    controls._poll()
    assert nvr.logins == 1


def test_motion_switch_reads_the_state_back(nvr, controls, sent):
    controls._poll()
    controls.execute("back/motion/set", "OFF")
    assert [c["Enable"] for c in nvr.data["Detect"]["MotionDetect"]] == [True, False]
    controls._poll()
    assert (sent["front/motion/enabled"], sent["back/motion/enabled"]) == ("ON", "OFF")


def test_invalid_commands(nvr, controls):
    for topic, payload in (("set", "format"), ("back/motion/set", "maybe"), ("back/other", "ON")):
        controls.execute(topic, payload)
    with pytest.raises(ApiError):
        controls.execute("nope/motion/set", "ON")
    assert nvr.logins == 0


def test_the_queue_is_limited(controls):
    for _ in range(MAX_PENDING + 3):
        controls.submit("front/ptz/set", "up")
    assert controls._commands.qsize() == MAX_PENDING


def test_retained_commands_are_ignored(config, device):
    received = []
    mqtt = Mqtt(config, State(), lambda *command: received.append(command))
    for retain in (True, False):
        message = SimpleNamespace(topic="xm-nvr/set", payload=b"reboot", retain=retain)
        mqtt._on_message(None, None, message)
    assert received == [("set", "reboot")]


def test_discovery(config):
    def entities(config):
        return {topic.split("/")[2]: payload for topic, payload in discovery_messages(config)}

    closed = entities(config)
    motion = json.loads(closed["xm-nvr_front_motion"])
    assert motion["state_topic"] == "xm-nvr/front/motion/state"
    # Entities that are turned off are removed from Home Assistant.
    assert closed["xm-nvr_front_motion_detection"] == ""
    assert closed["xm-nvr_nvr_reboot"] == ""

    cameras = (replace(config.cameras[0], ptz=True), config.cameras[1])
    opened = entities(replace(config, mqtt_controls=True, cameras=cameras))
    assert json.loads(opened["xm-nvr_front_ptz_up"])["payload_press"] == "up"
    assert opened["xm-nvr_back_ptz_up"] == ""
    assert json.loads(opened["xm-nvr_nvr_reboot"])["enabled_by_default"] is False
    assert opened.keys() == closed.keys()


def test_the_threads_really_run(nvr, config, device):
    """Start them as the bridge does: attributes may clash with threading.Thread."""
    stop = threading.Event()
    state = State()
    controls = Controls(config, Api(config, device, dict, state), state, stop)
    threads = [EventListener(config, device, state, dict, stop), controls]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + 10
    while not {1500, 1440} <= {message for message, _ in nvr.requests}:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    stop.set()
    for thread in threads:
        thread.join(10)
        assert not thread.is_alive()
