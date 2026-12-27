"""A small XiongMai NVR simulator, for unit tests and for the container smoke test.

Run it directly to serve a synthetic video: python tests/fake_nvr.py [port]
"""

from __future__ import annotations

import json
import socketserver
import struct
import subprocess
import sys
import threading
import time
from datetime import datetime
from typing import Any

HEADER = struct.Struct("<BB2xIIBBHI")
JPEG = b"\xff\xd8\xff\xe0" + b"picture" * 10 + b"\xff\xd9"
PASSWORD_HASH = "S2fGqNFs"  # of "test"


def packed_time(value: datetime) -> int:
    return (
        ((value.year - 2000) << 26)
        | (value.month << 22)
        | (value.day << 17)
        | (value.hour << 12)
        | (value.minute << 6)
        | value.second
    )


def i_frame(
    data: bytes, codec: int = 0x13, fps: int = 0x4C, timestamp: datetime | None = None
) -> bytes:
    packed = packed_time(timestamp) if timestamp else 0
    return (
        b"\x00\x00\x01\xfc"
        + bytes([codec, fps, 0, 0])
        + struct.pack("<II", packed, len(data))
        + data
    )


def p_frame(data: bytes) -> bytes:
    return b"\x00\x00\x01\xfd" + struct.pack("<I", len(data)) + data


def jpeg_frame(data: bytes) -> bytes:
    return b"\x00\x00\x01\xfe" + bytes(8) + struct.pack("<I", len(data)) + data


class Session(socketserver.BaseRequestHandler):
    server: FakeNvr

    def send(self, message: int, payload: bytes) -> None:
        self.request.sendall(HEADER.pack(0xFF, 1, 7, 0, 0, 0, message, len(payload)) + payload)

    def reply(self, message: int, **values: Any) -> None:
        body = {"Ret": 100, "SessionID": "0x00000007", **values}
        self.send(message + 1, json.dumps(body).encode() + b"\n\x00")

    def read(self, size: int) -> bytes:
        data = b""
        while len(data) < size:
            chunk = self.request.recv(size - len(data))
            if not chunk:
                raise ConnectionError
            data += chunk
        return data

    def handle(self) -> None:
        try:
            while True:
                _magic, _version, _session, _sequence, channel, _packet, message, length = (
                    HEADER.unpack(self.read(HEADER.size))
                )
                self.server.request_channels.append((message, channel))
                body = json.loads(self.read(length).rstrip(b"\x00\n"))
                self.server.requests.append((message, body))
                self.dispatch(message, body)
        except OSError:
            pass

    def dispatch(self, message: int, body: dict[str, Any]) -> None:
        nvr = self.server
        name = body.get("Name", "")
        if (message, name) in nvr.broken:
            raise ConnectionError
        if message in nvr.unsupported_messages:
            self.reply(message, Ret=102)
            return
        if message == 1042 and name in nvr.pending_writes:
            if nvr.delayed_writes[name] > 0:
                nvr.delayed_writes[name] -= 1
            else:
                pending = nvr.pending_writes.pop(name)
                if name == "Detect":
                    nvr.data["Detect"] |= pending["Detect"]
                else:
                    nvr.data[name] = pending[name]
        if message == 1000:
            nvr.logins += 1
            ok = body["PassWord"] == PASSWORD_HASH
            self.reply(message, Ret=100 if ok else 203, AliveInterval=nvr.alive_interval)
        elif message == 1410:
            threading.Thread(target=self.stream, daemon=True).start()
        elif message == 1500:
            self.reply(message)
            for event in nvr.alarms:
                self.send(1504, json.dumps({"Name": "AlarmInfo", "AlarmInfo": event}).encode())
        elif message == 1560:
            if nvr.snapshot_code:
                self.reply(message, Ret=nvr.snapshot_code)
            else:
                self.send(1561, JPEG + b"\x00\x00")
        elif message == 2038:
            if nvr.thumbnail_code or nvr.thumbnail is None:
                self.reply(message, Ret=nvr.thumbnail_code or 109)
            elif nvr.modern_thumbnails:
                self.reply(message, JpgNum=1)
                self.send(2140, jpeg_frame(nvr.thumbnail))
            else:
                frame = jpeg_frame(nvr.thumbnail)
                chunk_size = frame.index(b"{") if nvr.thumbnail_split_at_brace else 17
                for start in range(0, len(frame), chunk_size):
                    self.send(2039, frame[start : start + chunk_size])
                if nvr.thumbnail_terminator:
                    self.send(2039, b"")
        elif message == 1440:
            begin = body["OPFileQuery"]["BeginTime"]
            end = body["OPFileQuery"]["EndTime"]
            recordings = nvr.recordings
            if nvr.channel_recordings is not None:
                recordings = nvr.channel_recordings.get(body["OPFileQuery"]["Channel"], [])
            found = [item for item in recordings if begin <= item <= end][:64]
            files = [
                {
                    "BeginTime": item,
                    "EndTime": item,
                    "FileName": f"/idea0/{item}[M][0].h264",
                    "FileLength": nvr.recording_size,
                }
                for item in found
            ]
            self.reply(message, Ret=100 if found else 119, OPFileQuery=files)
        elif message == 1444:
            query = body["OPFileQuery"]
            channels = (query["HighChannel"] << 32) | query["LowChannel"]
            channel = channels.bit_length() - 1
            if nvr.minute_map is None:
                self.send(1445, b"")
            else:
                self.send(
                    1445,
                    struct.pack("<II", 1, channel) + nvr.minute_map + nvr.minute_map_padding,
                )
        elif message == 1446:
            channel = body["OPSCalendar"]["Channel"]
            mask = (
                nvr.calendar_masks.get(channel)
                if nvr.calendar_masks is not None
                else nvr.calendar_mask
            )
            if mask is None:
                self.reply(message, Ret=103)
            else:
                self.reply(message, OPSCalendar={"Mask": mask})
        elif message == 1040:
            if name not in nvr.ignored_writes:
                if nvr.delayed_writes.get(name, 0) > 0:
                    nvr.pending_writes[name] = body
                elif name == "Detect":
                    nvr.data["Detect"] |= body["Detect"]
                else:
                    nvr.data[name] = body[name]
            self.reply(message, Name=name)
        elif message == 1424:
            self.reply(message)
        elif message == 1420:
            for start in range(0, len(nvr.recording), 1000):
                self.send(1426, nvr.recording[start : start + 1000])
            if nvr.recording_cut:
                raise ConnectionError
            self.send(1426, b"")
        elif message == 1442:
            position = body["OPLogQuery"]["LogPosition"]
            page = [item for item in nvr.log if item["Position"] >= position][:2]
            self.reply(message, Ret=100 if page else 119, OPLogQuery=page)
        elif name in nvr.unsupported or (name.startswith("bypass@") and name not in nvr.data):
            self.reply(message, Ret=607)
        elif name in nvr.data:
            self.reply(message, Name=name, **{name: nvr.data[name]})
        else:
            self.reply(message, Name=name)

    def stream(self) -> None:
        try:
            for packet in self.server.packets():
                self.send(1412, packet)
        except OSError:
            pass


class FakeNvr(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address: tuple[str, int] = ("127.0.0.1", 0)) -> None:
        super().__init__(address, Session)
        self.requests: list[tuple[int, dict[str, Any]]] = []
        self.request_channels: list[tuple[int, int]] = []
        self.logins = 0
        self.alive_interval = 20
        self.alarms: list[dict[str, Any]] = []
        self.snapshot_code = 0
        self.thumbnail: bytes | None = JPEG
        self.thumbnail_code = 0
        self.thumbnail_terminator = True
        self.modern_thumbnails = False
        self.thumbnail_split_at_brace = False
        self.unsupported: set[str] = set()
        self.unsupported_messages: set[int] = set()
        self.ignored_writes: set[str] = set()
        self.delayed_writes: dict[str, int] = {}
        self.pending_writes: dict[str, dict[str, Any]] = {}
        self.broken: set[tuple[int, str]] = set()  # requests that close the connection
        self.minute_map: bytes | None = None
        self.minute_map_padding = b""
        self.calendar_mask = 2
        self.calendar_masks: dict[int, int | None] | None = None
        self.recordings: list[str] = []
        self.channel_recordings: dict[int, list[str]] | None = None
        self.recording = b""
        self.recording_cut = False  # the connection drops before the end
        self.recording_size = "0x10"  # kilobytes
        self.log: list[dict[str, Any]] = []
        self.packets: Any = lambda: iter(())
        self.data: dict[str, Any] = {
            "SystemInfo": {"HardWare": "FAKE", "SoftWareVersion": "V1", "SerialNo": "0"},
            "WorkState": {"ChannelState": [{"Bitrate": 900}, {"Bitrate": 0}]},
            "NetWork.Nat": {"NatEnable": True},
            "General.AutoMaintain": {"AutoRebootDay": "Tuesday", "AutoRebootHour": 1},
            "bypass@Camera.WhiteLight.[0]": {
                "Brightness": 50,
                "MoveTrigLight": {"Duration": 60, "Level": 3},
                "WorkMode": "Intelligent",
            },
            "bypass@Detect.DetectTrack.[0]": {"Enable": 1, "ReturnTime": 300, "Sensitivity": 1},
            "bypass@Detect.HumanDetection.[0]": [{"Enable": True, "ObjectType": 0}],
            "OPTimeQuery": "2026-01-02 03:04:05",
            "ChannelTitle": ["Front", ""],
            "NetWork.ChnStatus": [
                {"ChnName": f"D0{n}", "CurRes": "3M", "Status": "Connected"} for n in (1, 2)
            ],
            "StorageInfo": [
                {
                    "Partition": [
                        {
                            "IsCurrent": True,
                            "TotalSpace": "0x10",
                            "RemainSpace": "0x1",
                            "OldStartTime": "2026-01-01 00:00:00",
                        },
                        {"TotalSpace": "0x0"},
                    ]
                }
            ],
            "Detect": {
                "MotionDetect": [
                    {"Enable": True, "Level": 3, "EventHandler": {"RecordEnable": True}}
                    for _ in range(2)
                ]
            },
        }

    @property
    def port(self) -> int:
        return self.server_address[1]


def synthetic_video() -> list[bytes]:
    """Two seconds of H.264, split into DVRIP packets of one picture each."""
    source = ["-f", "lavfi", "-i", "testsrc=size=320x240:rate=12", "-t", "2"]
    encoder = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "24", "-bf", "0"]
    encoder += ["-x264-params", "aud=1:slices=1:sliced-threads=0"]
    command = ["ffmpeg", "-v", "error", *source, *encoder, "-f", "h264", "pipe:1"]
    data = subprocess.run(command, capture_output=True, check=True).stdout
    delimiter = b"\x00\x00\x00\x01\x09"
    pictures = [delimiter + part for part in data.split(delimiter)[1:]]
    return [
        i_frame(picture, 0x12, 12, datetime(2026, 1, 2, 3)) if number == 0 else p_frame(picture)
        for number, picture in enumerate(pictures)
    ]


def main() -> None:
    pictures = synthetic_video()

    def packets() -> Any:
        while True:
            for picture in pictures:
                yield from (picture[i : i + 32768] for i in range(0, len(picture), 32768))
                time.sleep(1 / 12)

    nvr = FakeNvr(("", int(sys.argv[1]) if len(sys.argv) > 1 else 34567))
    nvr.packets = packets
    nvr.serve_forever()


if __name__ == "__main__":
    main()
