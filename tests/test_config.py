import json

import pytest

from xm_nvr_bridge.config import Camera, ConfigError, build, load, parse_cameras

BASE = {"nvr_host": "192.0.2.1", "cameras": [{"name": "front", "channel": 1}]}


def test_home_assistant_options_are_read(tmp_path):
    options = tmp_path / "options.json"
    options.write_text(json.dumps(BASE | {"nvr_password": " p=w ", "mqtt_discovery": False}))
    config = load({"NVR_HOST": "ignored"}, options)
    assert config.nvr_host == "192.0.2.1"
    assert config.nvr_password == " p=w "
    assert config.mqtt_discovery is False
    assert config.cameras == (Camera("front", 1),)
    assert config.cameras[0].index == 0


def test_environment_and_secret_files(tmp_path):
    secret = tmp_path / "secret"
    secret.write_text("from file\n")
    environ = {
        "NVR_HOST": "192.0.2.1",
        "NVR_PASSWORD_FILE": str(secret),
        "CAMERAS": "front:1, back:2:sub:h264",
    }
    config = load(environ, tmp_path / "missing")
    assert config.nvr_password == "from file"
    assert config.cameras == (Camera("front", 1), Camera("back", 2, "sub", True))


def test_ptz_flags():
    cameras = build(BASE | {"cameras": parse_cameras("a:1:ptz,b:2:ptz-invert,c:3")}).cameras
    assert [(c.ptz, c.ptz_invert) for c in cameras] == [(True, False), (True, True), (False, False)]


def test_unreadable_secret_file(tmp_path):
    with pytest.raises(ConfigError, match="API_TOKEN_FILE"):
        load({"API_TOKEN_FILE": str(tmp_path / "nope")}, tmp_path / "missing")


@pytest.mark.parametrize(
    "change",
    [
        {"nvr_host": ""},
        {"nvr_port": 0},
        {"cameras": ["front"]},
        {"cameras": [{"name": "../x", "channel": 1}]},
        {"cameras": [{"name": "front", "channel": 0}]},
        {"cameras": [{"name": "front", "channel": 1}] * 2},
        {"cameras": [{"name": "front", "channel": 1, "stream": "other"}]},
        {"rtsp_username": "only"},
        {"mqtt_prefix": "a/#"},
        {"mqtt_discovery": "maybe"},
        {"log_level": "loud"},
    ],
)
def test_invalid_options(change):
    with pytest.raises(ConfigError):
        build(BASE | change)


@pytest.mark.parametrize("text", ["front", "front:1:4k"])
def test_invalid_cameras_variable(text):
    with pytest.raises(ConfigError):
        parse_cameras(text)


def test_secrets_are_not_in_the_representation():
    config = build(BASE | {"nvr_password": "hunter2", "api_token": "hunter2"})
    assert "hunter2" not in repr(config)
