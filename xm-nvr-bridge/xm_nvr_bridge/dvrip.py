"""Minimal client for the XiongMai DVRIP ("Sofia") protocol, TCP port 34567.

Every session is owned by a single thread: the same thread reads the socket and
sends the keep-alives, so replies and video data can never be mixed up.

Message identifiers and payload layouts were derived from python-dvr
(https://github.com/OpenIPC/python-dvr, MIT), see licenses/NOTICE.md.
"""

from __future__ import annotations

import hashlib
import json
import socket
import struct
import time
from calendar import monthrange
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

HEADER = struct.Struct("<BB2xIIBBHI")
DOWNLOAD_IDLE = 60.0
MAX_PAYLOAD = 16 * 1024 * 1024
FILE_PAGE = 64
RECORD_MAP_BYTES = 720
PTZ_EXTRA_STOPS = 2
PTZ_STOP_INTERVAL = 0.5
MAX_FRAME = 16 * 1024 * 1024
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"

MSG_LOGIN = 1000
MSG_KEEPALIVE = 1006
MSG_INFO = 1020
MSG_CONFIG_SET = 1040
MSG_CONFIG_GET = 1042
MSG_CHANNEL_TITLE = 1048
MSG_PTZ = 1400
MSG_MONITOR = 1410
MSG_MONITOR_DATA = 1412
MSG_MONITOR_CLAIM = 1413
MSG_MACHINE = 1450
MSG_TIME_QUERY = 1452
MSG_PLAYBACK = 1420
MSG_PLAYBACK_CLAIM = 1424
MSG_PLAYBACK_DATA = 1426
MSG_ALARM_SUBSCRIBE = 1500
MSG_ALARM = 1504
MSG_FILE_QUERY = 1440
MSG_RECORD_MAP = 1444
MSG_CALENDAR = 1446
MSG_LOG_QUERY = 1442
MSG_SNAPSHOT = 1560
MSG_THUMBNAIL = 2038
MSG_THUMBNAIL_DATA = 2140

# Packets the device may send at any moment, whatever we asked for.
UNSOLICITED = frozenset({MSG_KEEPALIVE + 1, MSG_MONITOR_DATA, MSG_ALARM})

OK_CODES = frozenset({100, 150, 515})
# Credentials refused, account or address locked: retrying soon makes it worse.
AUTH_CODES = frozenset({106, 107, 113, 203, 204, 205, 206, 207, 214})
CODE_TEXT = {
    101: "unknown error",
    103: "request not permitted",
    106: "wrong username or password",
    107: "missing permission",
    108: "the device timed out",
    119: "no file found",
    113: "unknown user",
    118: "PTZ protocol not set",
    121: "channel not connected",
    203: "wrong password",
    204: "invalid user",
    205: "locked out",
    206: "user blacklisted",
    207: "address blacklisted",
    214: "invalid password",
    605: "feature not supported",
    607: "configuration not found",
}

FRAME_I, FRAME_P, FRAME_JPEG, FRAME_AUDIO, FRAME_INFO = 0xFC, 0xFD, 0xFE, 0xFA, 0xF9
FRAME_TYPES = frozenset({FRAME_I, FRAME_P, FRAME_JPEG, FRAME_AUDIO, FRAME_INFO})
# Recent firmware sets flags in the high nibble (0x13 is H.265 too).
CODECS = {2: "h264", 3: "hevc"}


class DvripError(Exception):
    """Communication with the device failed."""


class CommandError(DvripError):
    """The device refused a command."""

    def __init__(self, command: str, code: Any) -> None:
        self.code = code
        super().__init__(f"{command}: {CODE_TEXT.get(code, 'error')} (code {code})")


class MissingData(CommandError):
    """The device accepted a query, but its answer is empty."""

    def __init__(self, command: str) -> None:
        super().__init__(command, None)
        self.args = (f"{command}: missing data in the reply",)


class AuthError(CommandError):
    """The device refused the login."""


@dataclass(frozen=True)
class VideoFrame:
    codec: str
    fps: int
    keyframe: bool
    data: bytes
    timestamp: datetime | None = None


def decode_frame_time(head: bytes) -> datetime | None:
    value = struct.unpack_from("<I", head, 8)[0]
    try:
        return datetime(
            2000 + ((value >> 26) & 0x3F),
            (value >> 22) & 0x0F,
            (value >> 17) & 0x1F,
            (value >> 12) & 0x1F,
            (value >> 6) & 0x3F,
            value & 0x3F,
        )
    except ValueError:
        return None


def sofia_hash(password: str) -> str:
    """Password digest required by the protocol (it is not a secure hash)."""
    digest = hashlib.md5(password.encode(), usedforsecurity=False).digest()
    chars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    return "".join(chars[(a + b) % 62] for a, b in zip(digest[::2], digest[1::2], strict=True))


def decode_json(payload: bytes) -> dict[str, Any]:
    text = payload.rstrip(b"\x00\n\r ").decode("utf-8", "replace")
    try:
        value = json.loads(text, strict=False)
    except ValueError as exc:
        raise DvripError("malformed reply from the device") from exc
    if not isinstance(value, dict):
        raise DvripError("unexpected reply from the device")
    return value


class FrameAssembler:
    """Rebuild video frames from monitor packets.

    A frame header always sits at the start of a packet. Under load the device
    silently drops packets, so after a gap everything up to the next keyframe is
    discarded: forwarding it would only produce a corrupted picture.
    """

    def __init__(self) -> None:
        self.dropped = 0
        self._codec: str | None = None
        self._fps = 0
        self._synced = False
        self._kind: int | None = None
        self._missing = 0
        self._buffer = bytearray()

    def feed(self, packet: bytes) -> VideoFrame | None:
        if len(packet) >= 8 and packet[:3] == b"\x00\x00\x01" and packet[3] in FRAME_TYPES:
            if self._missing:
                self._lost()
            self._start(packet)
        elif self._missing:
            self._buffer += packet
            self._missing -= len(packet)
        else:
            self._lost()
            return None
        if self._missing < 0:
            self._lost()
            return None
        return self._finish() if self._missing == 0 else None

    def _start(self, packet: bytes) -> None:
        kind = packet[3]
        header = 8
        if kind in (FRAME_I, FRAME_JPEG):
            header = 16
            if len(packet) < header:
                self._lost()
                return
            length = struct.unpack_from("<I", packet, 12)[0]
        elif kind == FRAME_P:
            length = struct.unpack_from("<I", packet, 4)[0]
        else:
            length = struct.unpack_from("<H", packet, 6)[0]
        if length > MAX_FRAME:
            raise DvripError(f"implausible frame size: {length}")
        if kind == FRAME_I:
            codec = CODECS.get(packet[4] & 0x0F)
            if codec is None:
                raise DvripError(f"unsupported video codec: {packet[4]:#x}")
            self._codec, self._fps = codec, packet[5] & 0x1F  # high bits are flags
        self._kind = kind
        self._buffer = bytearray(packet[header:])
        self._missing = length - len(self._buffer)

    def _finish(self) -> VideoFrame | None:
        kind, data = self._kind, bytes(self._buffer)
        self._kind, self._buffer = None, bytearray()
        if kind == FRAME_I:
            self._synced = True
        if kind not in (FRAME_I, FRAME_P) or not self._synced or not self._codec or not data:
            return None
        return VideoFrame(self._codec, self._fps, kind == FRAME_I, data)

    def _lost(self) -> None:
        if self._synced:
            self.dropped += 1
        self._synced = False
        self._kind, self._missing, self._buffer = None, 0, bytearray()


class RecordingParser:
    """Rebuild video frames from a recording.

    The headers are those of the live video, but here the packets split them at
    any point. Anything unexpected is skipped up to the next keyframe.
    """

    KEYFRAME = b"\x00\x00\x01\xfc"

    def __init__(self, *, pictures: bool = False) -> None:
        self._pictures = pictures  # JPEG frames would corrupt a video stream
        self._buffer = bytearray()
        self._codec: str | None = None
        self._fps = 0
        self._timestamp: datetime | None = None

    def feed(self, data: bytes) -> Iterator[VideoFrame]:
        self._buffer += data
        position = 0
        while len(self._buffer) - position >= 8:
            head = bytes(self._buffer[position : position + 16])
            kind = head[3]
            if head[:3] != b"\x00\x00\x01" or kind not in FRAME_TYPES:
                position = self._next_keyframe(position)
                continue
            if kind in (FRAME_I, FRAME_JPEG):
                if len(self._buffer) - position < 16:
                    break
                header, length = 16, struct.unpack_from("<I", head, 12)[0]
            elif kind == FRAME_P:
                header, length = 8, struct.unpack_from("<I", head, 4)[0]
            else:
                header, length = 8, struct.unpack_from("<H", head, 6)[0]
            if length > MAX_FRAME:
                position = self._next_keyframe(position)
                continue
            if len(self._buffer) - position < header + length:
                break
            if kind == FRAME_I:
                self._codec, self._fps = CODECS.get(head[4] & 0x0F), head[5] & 0x1F
                self._timestamp = decode_frame_time(head)
                if self._codec is None:
                    raise DvripError(f"unsupported video codec: {head[4]:#x}")
            if kind in (FRAME_I, FRAME_P) and self._codec and length:
                start = position + header
                data = bytes(self._buffer[start : start + length])
                yield VideoFrame(self._codec, self._fps, kind == FRAME_I, data, self._timestamp)
            if kind == FRAME_JPEG and self._pictures:
                start = position + header
                data = bytes(self._buffer[start : start + length])
                yield VideoFrame("jpeg", self._fps, True, data, self._timestamp)
            position += header + length
        del self._buffer[:position]

    def _next_keyframe(self, position: int) -> int:
        found = self._buffer.find(self.KEYFRAME, position + 1)
        # Keep the last bytes: they may be the beginning of a header.
        return found if found >= 0 else max(position + 1, len(self._buffer) - 3)


class DvripClient:
    """One logged-in session. Use it as a context manager, from one thread."""

    def __init__(
        self, host: str, port: int, username: str, password: str, timeout: float = 10
    ) -> None:
        self.host, self.port = host, port
        self.username = username
        self.timeout = timeout
        self.session = 0
        self.keepalive_interval = 20.0
        self._password = password
        self._sock: socket.socket | None = None
        self._sequence = 0
        self._last_sent = 0.0

    def __enter__(self) -> DvripClient:
        try:
            self.connect()
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def connect(self) -> None:
        try:
            self._sock = socket.create_connection((self.host, self.port), self.timeout)
        except OSError as exc:
            raise DvripError(f"cannot connect to {self.host}:{self.port}: {exc}") from exc
        self._send(
            MSG_LOGIN,
            {
                "EncryptType": "MD5",
                "LoginType": "DVRIP-Web",
                "PassWord": sofia_hash(self._password),
                "UserName": self.username,
            },
        )
        reply = self._wait_reply()
        code = reply.get("Ret")
        if code in AUTH_CODES:
            raise AuthError("login", code)
        if code not in OK_CODES:
            raise CommandError("login", code)
        self.session = int(str(reply["SessionID"]), 16)
        interval = reply.get("AliveInterval")
        if isinstance(interval, int) and interval > 0:
            # Stay well inside the interval: the device drops late sessions.
            self.keepalive_interval = max(2.0, interval / 2)

    def close(self) -> None:
        if self._sock is not None:
            self._sock.close()
            self._sock = None

    # -- transport ---------------------------------------------------------

    def _send(self, message: int, body: dict[str, Any], channel: int = 0) -> None:
        if self._sock is None:
            raise DvripError("not connected")
        data = json.dumps(body, ensure_ascii=False).encode() + b"\n\x00"
        header = HEADER.pack(0xFF, 0, self.session, self._sequence, channel, 0, message, len(data))
        self._sequence = (self._sequence + 1) & 0xFFFFFFFF
        try:
            self._sock.settimeout(self.timeout)
            self._sock.sendall(header + data)
        except OSError as exc:
            raise DvripError(f"connection lost: {exc}") from exc
        self._last_sent = time.monotonic()

    def _read_exact(self, size: int, timeout: float, *, idle_ok: bool = False) -> bytes | None:
        if self._sock is None:
            raise DvripError("not connected")
        data = bytearray()
        deadline = time.monotonic() + timeout
        while len(data) < size:
            remaining = deadline - time.monotonic()
            try:
                if remaining <= 0:
                    raise TimeoutError
                self._sock.settimeout(remaining)
                chunk = self._sock.recv(min(size - len(data), 65536))
            except TimeoutError:
                if idle_ok and not data:
                    return None
                raise DvripError("the device stopped responding") from None
            except OSError as exc:
                raise DvripError(f"connection lost: {exc}") from exc
            if not chunk:
                raise DvripError("connection closed by the device")
            data += chunk
            if idle_ok:  # a packet has started: allow it the full timeout
                idle_ok, deadline = False, time.monotonic() + self.timeout
        return bytes(data)

    def _read_packet(
        self, timeout: float | None = None, *, idle_ok: bool = False
    ) -> tuple[int, bytes] | None:
        header = self._read_exact(HEADER.size, timeout or self.timeout, idle_ok=idle_ok)
        if header is None:
            return None
        magic, _, _, _, _, _, message, length = HEADER.unpack(header)
        if magic != 0xFF or length > MAX_PAYLOAD:
            raise DvripError("lost synchronisation with the device")
        return message, self._read_exact(length, self.timeout) or b""

    def _wait_reply(self) -> dict[str, Any]:
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            packet = self._read_packet()
            if packet and packet[0] not in UNSOLICITED:
                return decode_json(packet[1])
        raise DvripError("no reply from the device")

    def _wait_raw_reply(self, message: int) -> bytes:
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            packet = self._read_packet()
            if packet is None or packet[0] in UNSOLICITED:
                continue
            if packet[0] != message:
                raise DvripError("unexpected reply from the device")
            return packet[1]
        raise DvripError("no reply from the device")

    def _keepalive_if_due(self) -> None:
        if time.monotonic() - self._last_sent >= self.keepalive_interval:
            self._send(MSG_KEEPALIVE, self._body("KeepAlive"))

    def _body(self, name: str, **values: Any) -> dict[str, Any]:
        return {"Name": name, "SessionID": f"0x{self.session:08X}", **values}

    def request(
        self, message: int, name: str, *, channel: int = 0, **values: Any
    ) -> dict[str, Any]:
        self._send(message, self._body(name, **values), channel=channel)
        reply = self._wait_reply()
        if reply.get("Ret") not in OK_CODES:
            raise CommandError(name or str(message), reply.get("Ret"))
        return reply

    def query(self, message: int, name: str) -> Any:
        reply = self.request(message, name)
        if name not in reply:
            raise MissingData(name)
        return reply[name]

    # -- queries and commands ----------------------------------------------

    def system_info(self) -> dict[str, Any]:
        return self.query(MSG_INFO, "SystemInfo")

    def storage_info(self) -> list[dict[str, Any]]:
        return self.query(MSG_INFO, "StorageInfo")

    def work_state(self) -> dict[str, Any]:
        return self.query(MSG_INFO, "WorkState")

    def setting(self, name: str) -> dict[str, Any]:
        return self.query(MSG_CONFIG_GET, name)

    def camera_setting(self, channel: int, name: str) -> Any:
        """Read a setting from the camera itself, through the NVR."""
        return self.query(MSG_CONFIG_GET, f"bypass@{name}.[{channel}]")

    def set_camera_setting(self, channel: int, name: str, value: Any) -> None:
        name = f"bypass@{name}.[{channel}]"
        self.request(MSG_CONFIG_SET, name, **{name: value})

    def log(self, start: datetime, end: datetime, limit: int = 20000) -> list[dict[str, Any]]:
        """Return the oldest `limit` entries of the period."""
        entries: list[dict[str, Any]] = []
        position = 0
        while len(entries) < limit:
            query = {
                "BeginTime": start.strftime(TIME_FORMAT),
                "EndTime": end.strftime(TIME_FORMAT),
                "LogPosition": position,
                "Type": "LogAll",
            }
            try:
                reply = self.request(MSG_LOG_QUERY, "OPLogQuery", OPLogQuery=query)
            except CommandError as exc:
                if exc.code == 119:
                    break
                raise
            page = reply.get("OPLogQuery") or []
            following = max((item.get("Position", 0) for item in page), default=-1) + 1
            entries += page
            if following <= position:
                break
            position = following
        return entries[:limit]

    def channel_titles(self) -> list[str]:
        return self.query(MSG_CHANNEL_TITLE, "ChannelTitle")

    def channel_statuses(self) -> list[dict[str, Any]]:
        return self.query(MSG_CONFIG_GET, "NetWork.ChnStatus")

    def get_time(self) -> datetime:
        return datetime.strptime(self.query(MSG_TIME_QUERY, "OPTimeQuery"), TIME_FORMAT)

    def set_time(self, value: datetime) -> None:
        self.request(MSG_MACHINE, "OPTimeSetting", OPTimeSetting=value.strftime(TIME_FORMAT))

    def record_map(self, channel: int, day: datetime) -> list[int]:
        if not 0 <= channel < 64:
            raise DvripError("recording map channel must be between 0 and 63")
        channel_mask = 1 << channel
        query = {
            "BeginTime": day.strftime(TIME_FORMAT),
            "EndTime": day.replace(hour=23, minute=59, second=59).strftime(TIME_FORMAT),
            "HighChannel": channel_mask >> 32,
            "LowChannel": channel_mask & 0xFFFFFFFF,
            "HighStreamType": "0x00000000",
            "LowStreamType": "0x00000000",
            "Sync": 0,
            "Type": "h264",
            "Event": "*",
        }
        self._send(MSG_RECORD_MAP, self._body("OPFileQuery", OPFileQuery=query))
        data = self._wait_raw_reply(MSG_RECORD_MAP + 1)
        if not data:
            return [0] * 1440
        if data.lstrip().startswith(b"{"):
            reply = decode_json(data)
            code = reply.get("Ret")
            if code not in OK_CODES:
                raise CommandError("OPFileQuery", code)
            raise DvripError("unexpected recording map reply")
        if len(data) == 8 + RECORD_MAP_BYTES + 1 and data[-1] == 0:
            data = data[:-1]
        if len(data) != 8 + RECORD_MAP_BYTES:
            raise DvripError("invalid recording map length")
        count, returned_channel = struct.unpack_from("<II", data)
        if (count, returned_channel) != (1, channel):
            raise DvripError("invalid recording map channel")
        return [nibble for byte in data[8:] for nibble in (byte & 0x0F, byte >> 4)]

    def _calendar_mask(self, channel: int, year: int, month: int) -> int:
        query = {
            "Event": "*",
            "FileType": "h264",
            "Month": month,
            "Year": year,
            "Channel": channel,
        }
        reply = self.request(MSG_CALENDAR, "OPSCalendar", OPSCalendar=query)
        raw = (reply.get("OPSCalendar") or {}).get("Mask", 0)
        try:
            mask = int(str(raw), 0)
        except ValueError:
            raise DvripError("invalid recording calendar mask") from None
        if not 0 <= mask < (1 << 31):
            raise DvripError("invalid recording calendar mask")
        return mask

    def record_calendar(self, channel: int, year: int, month: int) -> list[int]:
        """Return the days with recordings.

        Some recorders count the calendar channels from 1, and nothing in the reply says so. When
        the two readings differ, the list of recordings of one day tells which one is right.
        """
        valid = (1 << monthrange(year, month)[1]) - 1
        mask = self._calendar_mask(channel, year, month) & valid
        try:
            shifted = self._calendar_mask(channel + 1, year, month) & valid
        except CommandError:  # past the last channel: they are counted from 0
            shifted = mask
        if different := mask ^ shifted:
            bit = different & -different
            day = datetime(year, month, bit.bit_length())
            recorded = bool(
                self.recordings(channel, day, day.replace(hour=23, minute=59, second=59))
            )
            if recorded != bool(mask & bit):
                mask = shifted
        return [day for day in range(1, 32) if mask & (1 << (day - 1))]

    def recordings(self, channel: int, start: datetime, end: datetime) -> list[dict[str, Any]]:
        """List recordings; the device returns at most 64 of them at a time."""
        files: dict[str, dict[str, Any]] = {}
        begin = start.strftime(TIME_FORMAT)
        while True:
            query = {
                "BeginTime": begin,
                "EndTime": end.strftime(TIME_FORMAT),
                "Channel": channel,
                "DriverTypeMask": "0x0000FFFF",
                "Event": "*",
                "StreamType": "0x00000000",
                "Type": "h264",
            }
            try:
                reply = self.request(MSG_FILE_QUERY, "OPFileQuery", OPFileQuery=query)
            except CommandError as exc:
                if exc.code == 119:
                    break
                raise
            page = reply.get("OPFileQuery") or []
            new = [item for item in page if item["FileName"] not in files]
            files |= {item["FileName"]: item for item in new}
            if len(page) < FILE_PAGE or not new:
                break
            begin = page[-1]["BeginTime"]
        return list(files.values())

    def _download(self, body: Callable[[str], dict[str, Any]], channel: int = 0) -> Iterator[bytes]:
        self.request(
            MSG_PLAYBACK_CLAIM,
            "OPPlayBack",
            OPPlayBack=body("Claim"),
            channel=channel,
        )
        self._send(
            MSG_PLAYBACK,
            self._body("OPPlayBack", OPPlayBack=body("DownloadStart")),
            channel=channel,
        )
        while True:
            packet = self._read_packet(timeout=DOWNLOAD_IDLE, idle_ok=True)
            if packet is None:
                raise DvripError("the device stopped responding")
            if packet[0] == MSG_PLAYBACK_DATA:
                if not packet[1]:
                    return
                yield packet[1]
            elif packet and packet[0] == MSG_PLAYBACK + 1:
                code = decode_json(packet[1]).get("Ret")
                if code not in OK_CODES:
                    raise CommandError("OPPlayBack", code)
            self._keepalive_if_due()

    def download(self, item: dict[str, Any]) -> Iterator[bytes]:
        """Yield the content of a recording, as listed by `recordings`."""

        def body(action: str) -> dict[str, Any]:
            return {
                "Action": action,
                "StartTime": item["BeginTime"],
                "EndTime": item["EndTime"],
                "Parameter": {
                    "FileName": item["FileName"],
                    "PlayMode": "ByName",
                    "StreamType": 0,
                    "TransMode": "TCP",
                    "Value": 0,
                },
            }

        yield from self._download(body)

    def download_range(self, channel: int, start: datetime, end: datetime) -> Iterator[bytes]:
        parameter = {
            "FileName": f"{channel + 1:02}_{start.strftime(TIME_FORMAT)}",
            "PlayMode": "ByTime",
            "StreamType": 0,
            "TransMode": "TCP",
            "Value": 0,
        }

        def body(action: str) -> dict[str, Any]:
            return {
                "Action": action,
                "StartTime": start.strftime(TIME_FORMAT),
                "EndTime": end.strftime(TIME_FORMAT),
                "Parameter": parameter,
            }

        yield from self._download(body, channel)

    def get_detection(self) -> dict[str, Any]:
        return self.query(MSG_CONFIG_GET, "Detect")

    def set_detection(self, kind: str, channels: list[dict[str, Any]]) -> None:
        self.request(MSG_CONFIG_SET, "Detect", Detect={kind: channels})

    def ptz(self, channel: int, command: str, speed: int, duration: float) -> None:
        """Move for `duration` seconds. Preset 65535 starts the move, -1 stops it."""

        def send(preset: int) -> None:
            parameter = {
                "AUX": {"Number": 0, "Status": "On"},
                "Channel": channel,
                "MenuOpts": "Enter",
                "POINT": {"bottom": 0, "left": 0, "right": 0, "top": 0},
                "Pattern": "SetBegin",
                "Preset": preset,
                "Step": speed,
                "Tour": 0,
            }
            self.request(
                MSG_PTZ,
                "OPPTZControl",
                OPPTZControl={"Command": command, "Parameter": parameter},
            )

        try:
            send(65535)
            time.sleep(duration)
        finally:
            # A stop that arrives while the camera is still starting to move is
            # acknowledged but ignored, and the camera never stops: repeat it.
            send(-1)
            for _ in range(PTZ_EXTRA_STOPS):
                time.sleep(PTZ_STOP_INTERVAL)
                send(-1)

    def reboot(self, wait: float = 20) -> None:
        self.request(MSG_MACHINE, "OPMachine", OPMachine={"Action": "Reboot"})
        # The device reboots about ten seconds after acknowledging, and cancels
        # it if this connection is closed first: wait for it to hang up.
        deadline = time.monotonic() + wait
        try:
            while (remaining := deadline - time.monotonic()) > 0:
                self._read_packet(remaining, idle_ok=True)
        except DvripError:
            pass

    def recording_thumbnail(self, channel: int, item: dict[str, Any]) -> bytes | None:
        query = {
            "Channel": channel,
            "NumJpg": 1,
            "Type": "*",
            "StartTime": item["BeginTime"],
            "EndTime": item["EndTime"],
        }
        self._send(MSG_THUMBNAIL, self._body("OPBreviaryPic", OPBreviaryPic=query))
        parser = RecordingParser(pictures=True)
        jpeg = None
        binary_started = False
        while True:
            packet = self._read_packet()
            if packet is None or packet[0] in UNSOLICITED:
                continue
            message, payload = packet
            if message not in (MSG_THUMBNAIL + 1, MSG_THUMBNAIL_DATA):
                raise DvripError("unexpected thumbnail reply")
            if not payload:
                if message != MSG_THUMBNAIL + 1:
                    raise DvripError("unexpected thumbnail reply")
                break
            if not binary_started and payload.lstrip().startswith(b"{"):
                reply = decode_json(payload)
                code = reply.get("Ret")
                if code == 109:
                    return None
                if code not in OK_CODES:
                    raise CommandError("OPBreviaryPic", code)
                continue
            binary_started = True
            for frame in parser.feed(payload):
                if (
                    frame.codec == "jpeg"
                    and frame.data.startswith(b"\xff\xd8")
                    and frame.data.endswith(b"\xff\xd9")
                ):
                    if message == MSG_THUMBNAIL_DATA:
                        return frame.data
                    jpeg = frame.data
        if jpeg is not None:
            return jpeg
        raise DvripError("no JPEG in thumbnail reply")

    def snapshot(self, channel: int) -> bytes:
        self._send(MSG_SNAPSHOT, self._body("OPSNAP", OPSNAP={"Channel": channel}))
        image = bytearray()
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            packet = self._read_packet()
            if packet is None or packet[0] in UNSOLICITED:
                continue
            data = packet[1]
            if not image:
                if data[:4] == b"\x00\x00\x01\xfe":
                    data = data[16:]
                if data[:2] != b"\xff\xd8":
                    raise CommandError("OPSNAP", decode_json(data).get("Ret"))
            image += data
            jpeg = bytes(image).rstrip(b"\x00")
            if jpeg.endswith(b"\xff\xd9"):
                return jpeg
        raise DvripError("incomplete snapshot")

    def video(self, channel: int, stream: str) -> Iterator[VideoFrame]:
        """Yield video frames forever; raise DvripError when the stream stops."""
        parameter = {
            "Channel": channel,
            "CombinMode": "NONE",
            "StreamType": stream,
            "TransMode": "TCP",
        }
        self.request(
            MSG_MONITOR_CLAIM, "OPMonitor", OPMonitor={"Action": "Claim", "Parameter": parameter}
        )
        self._send(
            MSG_MONITOR,
            self._body("OPMonitor", OPMonitor={"Action": "Start", "Parameter": parameter}),
        )
        assembler = FrameAssembler()
        last_frame = time.monotonic()
        while True:
            packet = self._read_packet(idle_ok=True, timeout=1)
            if packet and packet[0] == MSG_MONITOR_DATA:
                frame = assembler.feed(packet[1])
                if frame:
                    last_frame = time.monotonic()
                    yield frame
            if time.monotonic() - last_frame > max(self.timeout, 15):
                raise DvripError("no video from this channel (is the camera connected?)")
            self._keepalive_if_due()

    def alarms(self) -> Iterator[dict[str, Any] | None]:
        """Yield alarm events, and None about once a second when idle."""
        self.request(MSG_ALARM_SUBSCRIBE, "")
        last_seen = time.monotonic()
        while True:
            packet = self._read_packet(idle_ok=True, timeout=1)
            if packet:
                last_seen = time.monotonic()
            if packet and packet[0] == MSG_ALARM:
                event = decode_json(packet[1])
                info = event.get(str(event.get("Name")))
                yield info if isinstance(info, dict) else None
            else:
                yield None
            if time.monotonic() - last_seen > self.keepalive_interval * 3:
                raise DvripError("the device stopped responding")
            self._keepalive_if_due()
