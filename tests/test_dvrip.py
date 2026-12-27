import time
from datetime import datetime

import pytest

from fake_nvr import JPEG, PASSWORD_HASH, i_frame, jpeg_frame, p_frame
from xm_nvr_bridge.device import LoginSuspended
from xm_nvr_bridge.dvrip import (
    MSG_KEEPALIVE,
    AuthError,
    CommandError,
    DvripClient,
    DvripError,
    FrameAssembler,
    RecordingParser,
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


def test_native_recording_thumbnail(nvr, device):
    nvr.modern_thumbnails = True
    item = {"BeginTime": "2026-01-02 03:00:00", "EndTime": "2026-01-02 03:01:00"}
    assert device.run(lambda client: client.recording_thumbnail(0, item)) == JPEG
    nvr.thumbnail = None
    assert device.run(lambda client: client.recording_thumbnail(0, item)) is None


def test_legacy_thumbnail_continuation_may_start_with_brace(nvr, device):
    nvr.thumbnail = JPEG[:-2] + b"{" + JPEG[-2:]
    nvr.thumbnail_split_at_brace = True
    item = {"BeginTime": "2026-01-02 03:00:00", "EndTime": "2026-01-02 03:01:00"}
    assert device.run(lambda client: client.recording_thumbnail(0, item)) == nvr.thumbnail


def test_native_recording_thumbnail_requires_terminator(nvr, device):
    nvr.thumbnail_terminator = False
    item = {"BeginTime": "2026-01-02 03:00:00", "EndTime": "2026-01-02 03:01:00"}
    with pytest.raises(DvripError):
        device.run(lambda client: client.recording_thumbnail(0, item))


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


def test_record_map_and_calendar(nvr, device):
    nvr.minute_map = bytearray(720)
    nvr.minute_map[90] = 0x31
    nvr.calendar_mask = 5
    day = datetime(2026, 1, 2)
    minutes, days = device.run(
        lambda client: (client.record_map(0, day), client.record_calendar(0, 2026, 1))
    )
    assert len(minutes) == 1440
    assert (minutes[180], minutes[181]) == (1, 3)
    assert days == [1, 3]


@pytest.mark.parametrize(
    ("channel", "high", "low"),
    [(31, 0, 1 << 31), (32, 1, 0), (63, 1 << 31, 0)],
)
def test_record_map_uses_split_channel_mask(nvr, device, channel, high, low):
    nvr.minute_map = bytearray(720)
    nvr.minute_map[0] = 0x21
    minutes = device.run(lambda client: client.record_map(channel, datetime(2026, 1, 2)))
    assert len(minutes) == 1440
    assert (minutes[0], minutes[1]) == (1, 2)
    query = next(body["OPFileQuery"] for message, body in nvr.requests if message == 1444)
    assert (query["HighChannel"], query["LowChannel"]) == (high, low)


@pytest.mark.parametrize("channel", [-1, 64])
def test_record_map_rejects_channels_outside_split_mask(nvr, device, channel):
    with pytest.raises(DvripError, match="channel"):
        device.run(lambda client: client.record_map(channel, datetime(2026, 1, 2)))
    assert [body for message, body in nvr.requests if message == 1444] == []


def test_record_map_accepts_one_nul_padding(nvr, device):
    nvr.minute_map = bytearray(720)
    nvr.minute_map_padding = b"\x00"
    day = datetime(2026, 1, 2)
    assert len(device.run(lambda client: client.record_map(0, day))) == 1440
    nvr.minute_map_padding = b"\x01"
    with pytest.raises(DvripError, match="map"):
        device.run(lambda client: client.record_map(0, day))


def recorded(*days):
    return [f"2026-01-{day:02} 03:00:00" for day in days]


@pytest.mark.parametrize(
    "masks",
    [
        {0: 0b111, 1: 0b111, 2: 0b001, 3: 0},
        {0: 0b111, 1: 0b111, 2: 0b001, 3: None},
        {0: 0b1111, 1: 0b111, 2: 0b111, 3: 0b001},
    ],
    ids=["from zero", "from zero, refused past the end", "from one"],
)
def test_calendar_channel_numbering(nvr, device, masks):
    nvr.calendar_masks = masks
    nvr.channel_recordings = {0: recorded(1, 2, 3), 1: recorded(1, 2, 3), 2: recorded(1)}
    calendars = [
        device.run(lambda client, channel=channel: client.record_calendar(channel, 2026, 1))
        for channel in range(3)
    ]
    assert calendars == [[1, 2, 3], [1, 2, 3], [1]]


def test_recordings_skip_embedded_pictures():
    video = i_frame(b"video")
    frames = list(RecordingParser().feed(video + jpeg_frame(JPEG) + video))
    assert [frame.codec for frame in frames] == ["hevc", "hevc"]


def test_empty_and_malformed_record_maps(nvr, device):
    day = datetime(2026, 1, 2)
    assert device.run(lambda client: client.record_map(0, day)) == [0] * 1440
    nvr.minute_map = b"short"
    with pytest.raises(DvripError, match="map"):
        device.run(lambda client: client.record_map(0, day))


def test_recordings_are_paged(nvr, device):
    nvr.recordings = [f"2026-01-01 {n // 60:02}:{n % 60:02}:00" for n in range(150)]
    start, end = datetime(2026, 1, 1), datetime(2026, 1, 1, 23, 59, 59)
    files = device.run(lambda client: client.recordings(0, start, end))
    assert [item["BeginTime"] for item in files] == nvr.recordings


def test_download_range_uses_by_time_and_header_channel(nvr, device):
    from datetime import datetime

    nvr.recording = i_frame(b"video")
    start, end = datetime(2026, 1, 2, 3), datetime(2026, 1, 2, 3, 0, 10)
    chunks = device.run(lambda client: list(client.download_range(3, start, end)))
    assert b"".join(chunks) == nvr.recording
    assert [item for item in nvr.request_channels if item[0] in (1420, 1424)] == [
        (1424, 3),
        (1420, 3),
    ]
    claim = next(body for message, body in nvr.requests if message == 1424)["OPPlayBack"]
    assert claim["Action"] == "Claim"
    assert claim["Parameter"]["PlayMode"] == "ByTime"
    assert claim["Parameter"]["FileName"].startswith("04_2026-01-02 03:00:00")


def test_download_partial_header_uses_normal_timeout(monkeypatch):
    class PartialHeaderSocket:
        def __init__(self):
            self.timeouts = []

        def settimeout(self, timeout):
            self.timeouts.append(timeout)

        def recv(self, size):
            if len(self.timeouts) == 1:
                return b"\xff"
            raise TimeoutError

    client = DvripClient("localhost", 34567, "user", "password", timeout=0.05)
    sock = PartialHeaderSocket()
    client._sock = sock
    monkeypatch.setattr(client, "request", lambda *args, **kwargs: {})
    monkeypatch.setattr(client, "_send", lambda *args, **kwargs: None)

    with pytest.raises(DvripError, match="the device stopped responding"):
        list(client._download(lambda action: {}))

    assert 0 < sock.timeouts[1] <= client.timeout


def test_recording_frames_carry_keyframe_time():
    from xm_nvr_bridge.dvrip import RecordingParser

    stamp = datetime(2026, 1, 2, 3, 4, 5)
    parser = RecordingParser()
    frames = list(parser.feed(i_frame(b"i", timestamp=stamp) + p_frame(b"p")))
    assert [frame.timestamp for frame in frames] == [stamp, stamp]


def test_connection_refused():
    with pytest.raises(DvripError, match="cannot connect"), DvripClient("127.0.0.1", 1, "u", "p"):
        pass
