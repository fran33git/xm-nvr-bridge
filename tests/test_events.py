import threading
import time

from xm_nvr_bridge.events import EventListener
from xm_nvr_bridge.mediamtx import server_config
from xm_nvr_bridge.state import State


def listener(config, device):
    state = State()
    events = EventListener(config, device, state, lambda: {"front": True}, threading.Event())
    state._values.clear()
    return events, state._values


def test_overlapping_events_keep_the_sensor_on(config, device):
    motion, sent = listener(config, device)
    state = "back/motion/state"
    motion.handle({"Channel": 1, "Event": "VideoMotion", "Status": "Start"})
    motion.handle({"Channel": 1, "Event": "appEventHumanDetectAlarm", "Status": "Start"})
    motion.handle({"Channel": 1, "Event": "VideoMotion", "Status": "Stop"})
    assert sent[state] == "ON"
    motion.handle({"Channel": 1, "Event": "appEventHumanDetectAlarm", "Status": "Stop"})
    assert sent[state] == "OFF"
    assert sent["back/event"] == "appEventHumanDetectAlarm:stop"


def test_persons_have_their_own_sensor(config, device):
    events, sent = listener(config, device)
    events.handle({"Channel": 0, "Event": "VideoMotion", "Status": "Start"})
    assert (sent["front/motion/state"], sent["front/person/state"]) == ("ON", "OFF")
    events.handle({"Channel": 0, "Event": "appEventHumanDetectAlarm", "Status": "Start"})
    events.handle({"Channel": 0, "Event": "VideoMotion", "Status": "Stop"})
    assert (sent["front/motion/state"], sent["front/person/state"]) == ("ON", "ON")
    events._subscribed = True
    events._set_subscribed(False)  # the end of the event may never arrive
    assert (sent["front/motion/state"], sent["front/person/state"]) == ("OFF", "OFF")


def test_other_events_do_not_trigger_the_sensor(config, device):
    motion, sent = listener(config, device)
    motion.handle({"Channel": 0, "Event": "VideoLoss", "Status": "Start"})
    assert sent == {"front/event": "VideoLoss:start"}


def test_unknown_channels_are_ignored(config, device):
    motion, sent = listener(config, device)
    motion.handle({"Channel": 9, "Event": "VideoMotion", "Status": "Start"})
    assert not sent


def test_alarms_are_received_from_the_device(nvr, config, device, monkeypatch):
    nvr.alarms = [{"Channel": 0, "Event": "VideoMotion", "Status": "Start"}]
    motion, sent = listener(config, device)
    received = motion.handle

    def handle(info):
        received(info)
        motion._stop_event.set()

    monkeypatch.setattr(motion, "handle", handle)
    motion._listen()
    assert sent["front/motion/state"] == "ON"
    assert sent["status"] == "online"
    assert sent["front/connected"] == "ON"


def test_only_the_container_can_publish(config):
    server = server_config(config)
    publishers = [
        user for user in server["authInternalUsers"] if {"action": "publish"} in user["permissions"]
    ]
    assert [user["ips"] for user in publishers] == [["127.0.0.1", "::1"]]
    assert set(server["paths"]) == {"front", "back"}


def test_connectivity_is_not_reported_too_early(config, device):
    motion, sent = listener(config, device)
    state = {"front": False}
    motion._streaming = lambda: state
    motion._publish_connectivity()
    assert not sent
    motion._created -= 60
    motion._publish_connectivity()
    assert sent == {"front/connected": "OFF"}
    state["front"] = True
    motion._publish_connectivity()
    assert sent == {"front/connected": "ON"}


def test_connectivity_during_an_outage(nvr, config, device):
    """The NVR is off: nothing arrives, but the cameras must be reported as gone."""
    events, sent = listener(config, device)
    streaming = {"front": True}
    events._streaming = lambda: streaming
    events._publish_connectivity()
    assert sent["front/connected"] == "ON"
    nvr.broken = {(1000, "")}
    streaming["front"] = False
    events.start()
    deadline = time.monotonic() + 8
    while sent["front/connected"] != "OFF":
        assert time.monotonic() < deadline
        time.sleep(0.05)
    events._stop_event.set()
    events.join(5)
    assert not events.is_alive()
