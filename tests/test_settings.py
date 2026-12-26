import copy
import csv
import io
import json

import pytest

from test_api import call, serve  # noqa: F401
from xm_nvr_bridge.api import Api, recording_type
from xm_nvr_bridge.controls import Controls
from xm_nvr_bridge.discovery import discovery_messages
from xm_nvr_bridge.dvrip import DvripError
from xm_nvr_bridge.state import State

LIGHT, TRACK = "bypass@Camera.WhiteLight.[0]", "bypass@Detect.DetectTrack.[0]"


def test_read(call):  # noqa: F811
    status, settings = call("/api/settings?cam=front")
    assert status == 200
    assert {name: item["value"] for name, item in settings.items()} == {
        "light": "motion",
        "light_brightness": 50,
        "tracking": True,
        "tracking_sensitivity": "medium",
        "person_detection": True,  # this camera has no sensitivity for persons
    }
    assert settings["light"]["allowed"] == ["off", "on", "auto", "scheduled", "motion"]
    assert call("/api/settings?cam=back") == (200, {})
    assert call("/api/settings?cam=nope")[0] == 404


def test_write_changes_nothing_else(nvr, call):  # noqa: F811
    before = copy.deepcopy(nvr.data)
    body = {"cam": "front", "light": "off", "light_brightness": 80, "tracking": False}
    assert call("/api/settings", body)[0] == 200
    before[LIGHT] |= {"WorkMode": "Close", "Brightness": 80}
    before[TRACK]["Enable"] = 0
    assert nvr.data == before
    assert type(nvr.data[TRACK]["Enable"]) is int  # the type of the camera is kept
    assert [message for message, _ in nvr.requests].count(1040) == 2


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"nope": 1},
        {"light": "disco"},
        {"light": True},
        {"light_brightness": 101},
        {"light_brightness": True},
        {"tracking": "ON"},
        {"person_sensitivity": "high"},
        {"tracking": False, "light": "disco"},
    ],
)
def test_invalid_changes_write_nothing(nvr, call, change):  # noqa: F811
    assert call("/api/settings", {"cam": "front", **change})[0] == 400
    assert 1040 not in [message for message, _ in nvr.requests]


def test_mqtt(nvr, config, device):
    state = State()
    sent = state._values
    controls = Controls(config, Api(config, device, dict, state), state, None)
    controls._poll()
    assert (sent["front/light/state"], sent["front/tracking/state"]) == ("motion", "ON")
    assert sent["back/light/state"] == "None"
    controls.execute("front/light/set", "auto")
    controls.execute("front/light_brightness/set", "30")
    controls.execute("front/tracking/set", "OFF")
    assert nvr.data[LIGHT]["WorkMode"] == "Auto"
    controls._poll()
    assert sent["front/light_brightness/state"] == "30"
    assert sent["front/tracking/state"] == "OFF"
    for topic, payload in (("light", ""), ("light_brightness", "²"), ("tracking", "x")):
        with pytest.raises(Exception, match="allowed values"):
            controls.execute(f"front/{topic}/set", payload)


def test_discovery_components(config):
    messages = dict(discovery_messages(config.__class__(**vars(config) | {"mqtt_controls": True})))
    light = json.loads(messages["homeassistant/select/xm-nvr_front_light/config"])
    assert light["options"][0] == "off"
    assert "availability_topic" not in light
    brightness = json.loads(messages["homeassistant/number/xm-nvr_front_light_brightness/config"])
    assert (brightness["min"], brightness["max"]) == (1, 100)


def test_log_is_paged(nvr, call):  # noqa: F811
    nvr.log = [
        {"Position": n, "Time": f"2026-01-02 03:00:0{n}", "Type": "LogIn", "Data": "x"}
        for n in range(5)
    ]
    status, log = call("/api/log?hours=2")
    assert status == 200
    assert [entry["time"][-1] for entry in log] == ["0", "1", "2", "3", "4"]
    assert call("/api/log")[1] == log  # without a period, the whole log
    for hours in ("0", "99999", "x"):
        assert call(f"/api/log?hours={hours}")[0] == 400


def test_log_as_a_file(nvr, config, device):
    entry = {"Position": 0, "Time": "2026-01-02 03:00:00", "Type": "LogIn", "User": "System"}
    nvr.log = [entry | {"Data": 'admin,DVRIP-Web "x"'}]
    api = Api(config, device, dict)
    rows = list(csv.DictReader(io.StringIO(api.log_csv({}).decode())))
    assert rows == api.log({})
    assert rows[0]["detail"] == 'admin,DVRIP-Web "x"'
    for text, safe in {  # not to be run by a spreadsheet
        "=cmd()": "'=cmd()",
        " +1": " '+1",
        "\t@x": "\t'@x",
        "x;=cmd()": "x;'=cmd()",
        'x;"=cmd()"': 'x;"\'=cmd()"',
        "x;\n-1": "x;\n'-1",
        "a-b=c 10:30": "a-b=c 10:30",
    }.items():
        nvr.log = [entry | {"Data": text}]
        [row] = csv.DictReader(io.StringIO(api.log_csv({}).decode(), newline=""))
        assert row["detail"] == safe
        assert api.log({})[0]["detail"] == text
    nvr.log = []
    assert api.log_csv({}).split() == [b"time,type,user,detail"]


def test_recording_type():
    assert recording_type("/idea0/001/19.08.12-19.09.52[M][@3de85][0].h264") == "motion"
    assert recording_type("/idea0/001/19.00.00-20.00.00[R][@2d5b3][1].h264") == "regular"
    assert recording_type("other") is None


def test_unknown_mode_can_still_be_changed(nvr, config, device, call):  # noqa: F811
    nvr.data[LIGHT]["WorkMode"] = "Glint"
    assert call("/api/settings?cam=front")[1]["light"]["value"] == "other"
    state = State()
    Controls(config, Api(config, device, dict, state), state, None)._poll()
    assert state.snapshot()["front/light/state"] == "other"
    assert call("/api/settings", {"cam": "front", "light": "other"})[0] == 400
    assert call("/api/settings", {"cam": "front", "light": "off"})[0] == 200
    assert nvr.data[LIGHT]["WorkMode"] == "Close"


def test_partial_changes_are_read_back(nvr, config, device):
    api, refreshed = Api(config, device, dict), []
    api.on_change = lambda: refreshed.append(True)
    nvr.broken = {(1040, TRACK)}
    with pytest.raises(DvripError):
        api.set_settings({"cam": "front", "light": "off", "tracking": False})
    assert nvr.data[LIGHT]["WorkMode"] == "Close"
    assert refreshed
