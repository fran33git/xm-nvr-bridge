import asyncio
import json
import re
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest
from aiohttp import ClientError
from homeassistant.components import media_source
from homeassistant.components.camera import async_get_image, async_get_stream_source
from homeassistant.config_entries import SOURCE_HASSIO, SOURCE_USER, ConfigEntryState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service_info.hassio import HassioServiceInfo
from homeassistant.setup import async_setup_component

from conftest import ROOT, TOKEN
from fake_nvr import JPEG, synthetic_video

DOMAIN = "xm_nvr_bridge"


async def until(condition, seconds=10):
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(0.05)


@pytest.fixture
async def loaded(hass, entry, bridge):
    assert await hass.config_entries.async_setup(entry.entry_id)
    await until(lambda: hass.states.get("select.front_white_light"))
    await until(lambda: hass.states.get("binary_sensor.front_motion").state != "unavailable")
    yield entry
    if entry.state is ConfigEntryState.LOADED:
        await hass.config_entries.async_unload(entry.entry_id)


async def press(hass, domain, service, entity, **data):
    await hass.services.async_call(domain, service, {"entity_id": entity, **data}, blocking=True)


async def test_entities(hass, loaded):
    def state(entity):
        return hass.states.get(entity).state

    assert state("binary_sensor.front_motion") == "off"
    assert state("binary_sensor.front_connectivity") == "on"
    assert state("sensor.front_bit_rate") == "900"
    assert state("sensor.nvr_firmware") == "V1"
    assert state("sensor.front_last_recording").startswith("2026-01-0")
    assert state("select.front_white_light") == "motion"
    assert state("number.front_light_brightness") == "50"
    assert state("switch.front_tracking") == "on"
    assert hass.states.get("select.back_white_light") is None  # this camera has no light
    registry = er.async_get(hass)
    assert registry.async_get("button.front_move_up").disabled_by is None
    assert registry.async_get("button.back_move_up").disabled_by  # not declared as movable
    assert registry.async_get("button.nvr_restart").disabled_by
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), loaded.entry_id)
    assert {device.name for device in devices} == {"NVR", "front", "back"}


async def test_motion_arrives_at_once(hass, loaded, bridge):
    bridge.events.handle({"Channel": 0, "Event": "VideoMotion", "Status": "Start"})
    await until(lambda: hass.states.get("binary_sensor.front_motion").state == "on", 2)
    assert hass.states.get("binary_sensor.back_motion").state == "off"


async def test_persons(hass, loaded, bridge):
    person = "binary_sensor.front_person"
    await until(lambda: hass.states.get(person))
    bridge.events.handle({"Channel": 0, "Event": "VideoMotion", "Status": "Start"})
    await until(lambda: hass.states.get("binary_sensor.front_motion").state == "on", 2)
    assert hass.states.get(person).state == "off"
    bridge.events.handle({"Channel": 0, "Event": "appEventHumanDetectAlarm", "Status": "Start"})
    await until(lambda: hass.states.get(person).state == "on", 2)
    assert hass.states.get("binary_sensor.back_person") is None  # it cannot recognise them


async def test_commands(hass, loaded, nvr):
    await press(hass, "switch", "turn_off", "switch.front_motion_detection")
    assert nvr.data["Detect"]["MotionDetect"][0]["Enable"] is False
    assert hass.states.get("switch.front_motion_detection").state == "off"
    await press(hass, "select", "select_option", "select.front_white_light", option="off")
    await press(hass, "number", "set_value", "number.front_light_brightness", value=70)
    assert nvr.data["bypass@Camera.WhiteLight.[0]"]["WorkMode"] == "Close"
    assert nvr.data["bypass@Camera.WhiteLight.[0]"]["Brightness"] == 70
    await press(hass, "switch", "turn_off", "switch.front_tracking")
    assert nvr.data["bypass@Detect.DetectTrack.[0]"]["Enable"] == 0
    await press(hass, "button", "press", "button.front_move_up")
    assert any(message == 1400 for message, _ in nvr.requests)


async def test_refused_command(hass, loaded, nvr):
    del nvr.data["bypass@Detect.DetectTrack.[0]"]
    with pytest.raises(HomeAssistantError):
        await press(hass, "switch", "turn_off", "switch.front_tracking")
    assert hass.states.get("switch.front_tracking").state == "on"


async def test_camera(hass, loaded):
    source = await async_get_stream_source(hass, "camera.front")
    assert source == "rtsp://viewer:p%40ss@127.0.0.1:8554/front"
    assert (await async_get_image(hass, "camera.front")).content.startswith(b"\xff\xd8")


async def test_recordings(hass, loaded, nvr, hass_client, monkeypatch):
    monkeypatch.setattr(
        "custom_components.xm_nvr_bridge.media_source.dt_util.now",
        lambda: datetime(2026, 1, 2, 12),
    )
    nvr.recording = b"".join(await hass.async_add_executor_job(synthetic_video))
    assert await async_setup_component(hass, "media_source", {})
    root = f"media-source://{DOMAIN}"
    cameras = await media_source.async_browse_media(hass, root)
    assert [item.title for item in cameras.children] == ["front", "back"]
    days = await media_source.async_browse_media(hass, cameras.children[0].media_content_id)
    assert [item.title for item in days.children] == ["2026-01-02"]
    day = f"{root}/{loaded.entry_id}/front/2026-01-02"
    [recording] = (await media_source.async_browse_media(hass, day)).children
    assert recording.title == "03:00:00 - 03:00:00 · motion"
    hass.config.language = "it"
    [translated] = (await media_source.async_browse_media(hass, day)).children
    assert translated.title.endswith("movimento")
    media = await media_source.async_resolve_media(hass, recording.media_content_id, None)
    client = await hass_client()
    thumbnail_url = f"/api/{DOMAIN}/thumbnail/{loaded.entry_id}/front/20260102-030000"
    assert recording.thumbnail == thumbnail_url
    response = await client.get(thumbnail_url)
    assert (response.status, response.content_type) == (200, "image/jpeg")
    assert await response.read() == JPEG
    response = await client.get(media.url)
    assert (response.status, response.content_type) == (200, "video/mp4")
    video = await response.read()
    assert video[4:8] == b"ftyp"
    part = await client.get(media.url, headers={"Range": "bytes=0-9"})
    assert (part.status, await part.read()) == (206, video[:10])
    for path in (media.url.replace("front", "nope"), media.url.replace("2026", "x")):
        assert (await client.get(path)).status == 404


async def test_recording_calendar_fallback(hass, loaded, nvr, monkeypatch):
    monkeypatch.setattr(
        "custom_components.xm_nvr_bridge.media_source.dt_util.now",
        lambda: datetime(2026, 1, 2, 12),
    )
    assert await async_setup_component(hass, "media_source", {})
    nvr.unsupported_messages.add(1446)
    root = f"media-source://{DOMAIN}/{loaded.entry_id}/front"
    days = await media_source.async_browse_media(hass, root)
    assert len(days.children) == 30


async def test_recording_calendar_malformed_fallback(hass, loaded, monkeypatch):
    monkeypatch.setattr(
        "custom_components.xm_nvr_bridge.media_source.dt_util.now",
        lambda: datetime(2026, 1, 2, 12),
    )

    def malformed_calendar(self, query):
        return {"cam": query["cam"], "month": query["month"], "days": ["20260102"]}

    monkeypatch.setattr("xm_nvr_bridge.api.Api.calendar", malformed_calendar)
    assert await async_setup_component(hass, "media_source", {})
    root = f"media-source://{DOMAIN}/{loaded.entry_id}/front"
    days = await media_source.async_browse_media(hass, root)
    assert len(days.children) == 30


async def test_broken_recording(hass, loaded, nvr, hass_client, monkeypatch):
    """The browser must not take half a recording for a complete one."""
    monkeypatch.setattr("xm_nvr_bridge.api.SHORT", 0)
    nvr.recording = b"".join(await hass.async_add_executor_job(synthetic_video))
    nvr.recording_cut = True
    client = await hass_client()
    url = f"/api/{DOMAIN}/recording/{loaded.entry_id}/front/20260102-030000"
    with pytest.raises(ClientError):
        await (await client.get(url)).read()


async def test_unknown_light_mode(hass, loaded, bridge, nvr):
    nvr.data["bypass@Camera.WhiteLight.[0]"]["WorkMode"] = "Glint"
    bridge.controls.refresh()
    await until(lambda: hass.states.get("select.front_white_light").state == "unknown")
    await press(hass, "select", "select_option", "select.front_white_light", option="off")
    assert nvr.data["bypass@Camera.WhiteLight.[0]"]["WorkMode"] == "Close"


async def test_recordings_need_a_login(hass, loaded, hass_client_no_auth):
    client = await hass_client_no_auth()
    url = f"/api/{DOMAIN}/recording/{loaded.entry_id}/front/20260102-030000"
    assert (await client.get(url)).status == 401
    thumbnail_url = f"/api/{DOMAIN}/thumbnail/{loaded.entry_id}/front/20260102-030000"
    assert (await client.get(thumbnail_url)).status == 401


async def test_recording_thumbnail_unavailable(hass, loaded, nvr, hass_client):
    assert await async_setup_component(hass, "media_source", {})
    nvr.thumbnail = None
    root = f"media-source://{DOMAIN}/{loaded.entry_id}/front/2026-01-02"
    [recording] = (await media_source.async_browse_media(hass, root)).children
    client = await hass_client()
    assert (await client.get(recording.thumbnail)).status == 404


async def test_the_bridge_restarts(hass, loaded, bridge, nvr, monkeypatch):
    monkeypatch.setattr("custom_components.xm_nvr_bridge.hub.RETRY", 0.1)
    from conftest import Bridge

    # Closing the listening socket is not enough: end the open stream of events too.
    await hass.async_add_executor_job(bridge.stop)
    for _ in range(1001):
        bridge.state.publish("front/bitrate", "1")
    await until(lambda: hass.states.get("binary_sensor.front_motion").state == "unavailable")
    second = await hass.async_add_executor_job(Bridge, nvr, bridge.port)
    try:
        await until(lambda: hass.states.get("binary_sensor.front_motion").state == "off")
    finally:
        await hass.config_entries.async_unload(loaded.entry_id)
        await hass.async_add_executor_job(second.stop)


async def test_discovered_app(hass, data, bridge):
    config = {"host": data["host"], "port": data["port"], "token": TOKEN}
    info = HassioServiceInfo(config=config, name="XM NVR Bridge", slug="x", uuid="1234")
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_HASSIO}, data=info
    )
    assert flow["step_id"] == "hassio_confirm"
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    assert (result["type"], result["data"]) == ("create_entry", data)
    await hass.async_block_till_done()
    # A new address or token of the app is taken over without asking.
    bridge.api.config = replace(bridge.config, api_token="new")
    info.config["token"] = "new"
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_HASSIO}, data=info
    )
    assert flow["reason"] == "already_configured"
    entry = result["result"]
    await until(lambda: entry.data["token"] == "new" and entry.state is ConfigEntryState.LOADED)
    await hass.async_block_till_done()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_manual_setup(hass, data):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    for change, error in (({"token": "x"}, "invalid_auth"), ({"port": 1}, "cannot_connect")):
        result = await hass.config_entries.flow.async_configure(flow["flow_id"], data | change)
        assert result["errors"] == {"base": error}
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], data)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    await hass.config_entries.async_unload(result["result"].entry_id)


async def test_wrong_token_asks_for_a_new_one(hass, entry, data):
    hass.config_entries.async_update_entry(entry, data=data | {"token": "old"})
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    [flow] = hass.config_entries.flow.async_progress()
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {"token": TOKEN})
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    await hass.config_entries.async_unload(entry.entry_id)


def test_files_agree():
    folder = ROOT / "custom_components" / DOMAIN
    version = re.search(
        r'__version__ = "(.+)"', (ROOT / "xm-nvr-bridge/xm_nvr_bridge/__init__.py").read_text()
    )[1]
    assert json.loads((folder / "manifest.json").read_text())["version"] == version

    def keys(value, path=""):
        if not isinstance(value, dict):
            return {path}
        return {key for name, item in value.items() for key in keys(item, f"{path}/{name}")}

    english, italian = (
        json.loads(Path(folder, "translations", f"{language}.json").read_text())
        for language in ("en", "it")
    )
    assert keys(english) == keys(italian)
    assert english == json.loads((folder / "strings.json").read_text())
