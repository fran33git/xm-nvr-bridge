import time
from datetime import datetime

import pytest

from fake_nvr import JPEG, PASSWORD_HASH, i_frame, p_frame
from xm_nvr_bridge.device import LoginSuspended
from xm_nvr_bridge.dvrip import (
    MSG_KEEPALIVE,
    AuthError,
    CommandError,
    DvripClient,
    DvripError,
    FrameAssembler,
    sofia_hash,
)


def feed(*packets):
    assembler = FrameAssembler()
    return assembler, [frame for packet in packets if (frame := assembler.feed(packet))]


def test_password_hash():
    assert sofia_hash("") == "tlJwpbo6"
    assert sofia_hash("test") == PASSWORD_HASH


def test_frames_split_over_packets_and_masked_flags():
    big = i_frame(b"a" * 100)
    _, frames = feed(big[:50], big[50:], p_frame(b"p"))
    assert [(f.data, f.keyframe) for f in frames] == [(b"a" * 100, True), (b"p", False)]
    assert (frames[0].codec, frames[0].fps) == ("hevc", 12)


def test_h264_is_recognised():
    assert feed(i_frame(b"x", 0x02, 25))[1][0].codec == "h264"


def test_video_starts_at_a_keyframe():
    _, frames = feed(b"leftover", p_frame(b"1"), i_frame(b"2"))
    assert [f.data for f in frames] == [b"2"]


def test_lost_packets_skip_to_the_next_keyframe():
    broken = i_frame(b"b" * 100)
    assembler, frames = feed(
        i_frame(b"1"), broken[:50], p_frame(b"2"), p_frame(b"3"), i_frame(b"4"), p_frame(b"5")
    )
    assert [f.data for f in frames] == [b"1", b"4", b"5"]
    assert assembler.dropped == 1


def test_audio_is_ignored():
    audio = b"\x00\x00\x01\xfa\x0e\x02\x04\x00abcd"
    _, frames = feed(i_frame(b"1"), audio, p_frame(b"2"))
    assert [f.data for f in frames] == [b"1", b"2"]


def test_unknown_codec():
    with pytest.raises(DvripError, match="codec"):
        feed(i_frame(b"x", 0x0F))


def test_snapshot(device):
    assert device.run(lambda client: client.snapshot(0)) == JPEG


def test_snapshot_error(nvr, device):
    nvr.snapshot_code = 108
    with pytest.raises(CommandError, match="timed out"):
        device.run(lambda client: client.snapshot(0))


def test_ptz_starts_and_stops(nvr, device, monkeypatch):
    monkeypatch.setattr("xm_nvr_bridge.dvrip.PTZ_STOP_INTERVAL", 0)
    device.run(lambda client: client.ptz(1, "DirectionUp", 5, 0))
    sent = [body["OPPTZControl"] for message, body in nvr.requests if message == 1400]
    assert [item["Parameter"]["Preset"] for item in sent] == [65535, -1, -1, -1]
    assert {(item["Command"], item["Parameter"]["Channel"]) for item in sent} == {
        ("DirectionUp", 1)
    }


def test_keepalive_during_video(nvr, config, monkeypatch):
    monkeypatch.setattr(DvripClient, "keepalive_interval", 0, raising=False)
    nvr.packets = lambda: iter([i_frame(b"1"), p_frame(b"2"), p_frame(b"3")])
    client = DvripClient(config.nvr_host, config.nvr_port, "user", "test")
    with client:
        client.keepalive_interval = 0
        video = client.video(0, "Main")
        assert [next(video).data for _ in range(3)] == [b"1", b"2", b"3"]
    deadline = time.monotonic() + 2
    while MSG_KEEPALIVE not in [message for message, _ in nvr.requests]:
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_refused_login_suspends_every_component(nvr, config):
    from dataclasses import replace

    from xm_nvr_bridge.device import Device

    device = Device(replace(config, nvr_password="wrong"))
    with pytest.raises(AuthError, match="wrong password"):
        device.run(lambda client: None)
    for _ in range(5):
        with pytest.raises(LoginSuspended):
            device.run(lambda client: None)
    assert nvr.logins == 1


def test_recordings_are_paged(nvr, device):
    nvr.recordings = [f"2026-01-01 {n // 60:02}:{n % 60:02}:00" for n in range(150)]
    start, end = datetime(2026, 1, 1), datetime(2026, 1, 1, 23, 59, 59)
    files = device.run(lambda client: client.recordings(0, start, end))
    assert [item["BeginTime"] for item in files] == nvr.recordings


def test_connection_refused():
    with pytest.raises(DvripError, match="cannot connect"), DvripClient("127.0.0.1", 1, "u", "p"):
        pass
