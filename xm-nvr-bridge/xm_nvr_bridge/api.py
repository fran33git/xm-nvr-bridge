"""HTTP API: device information, snapshots and commands."""

from __future__ import annotations

import base64
import binascii
import csv
import hmac
import io
import itertools
import json
import logging
import queue
import re
import threading
import time as clock
from collections import OrderedDict
from collections.abc import Callable, Generator
from contextlib import closing
from datetime import date, datetime, time, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from . import __version__
from .config import Config
from .device import Device, LoginSuspended
from .dvrip import TIME_FORMAT, CommandError, DvripClient, DvripError
from .recordings import FILE_TIME, SHORT, Busy, Recordings
from .settings import SETTINGS, read_settings, verify_change, write_settings
from .state import State
from .streams import RTSP_PORT, grab_snapshot

log = logging.getLogger(__name__)

API_PORT = 8099
MAX_BODY = 16 * 1024
MAX_LOG_HOURS = 24 * 366
LOG_START = datetime(2000, 1, 1)  # before any entry
FORMULA = re.compile(r"""((?:^|[;,\t\r\n])[\s"']*)([=+\-@])""")
HEARTBEAT = 15  # seconds between two empty lines in the stream of events
MAX_PENDING_EVENTS = 1000
PLAYER_TIMEOUT = 300  # a paused player stops reading
SNAPSHOT_RETRY = 600.0  # after a refusal, use the video stream for this long
THUMBNAILS = 32
THUMBNAIL_RETRY = 60.0  # after a missing picture, or after no answer at all
RECORDING_TYPES = {"M": "motion", "R": "regular", "A": "alarm", "H": "manual"}
DETECTION_TYPES = (
    "MotionDetect",
    "FaceDetection",
    "BlindDetect",
    "CarShapeDetection",
    "LossDetect",
)
PTZ_COMMANDS = {
    "up": "DirectionUp",
    "down": "DirectionDown",
    "left": "DirectionLeft",
    "right": "DirectionRight",
    "up_left": "DirectionLeftUp",
    "up_right": "DirectionRightUp",
    "down_left": "DirectionLeftDown",
    "down_right": "DirectionRightDown",
    "zoom_in": "ZoomTile",  # sic: spelling used by the firmware
    "zoom_out": "ZoomWide",
}

# For cameras whose picture moves the wrong way.
SWAPPED = {
    name: name.replace("left", "right") if "left" in name else name.replace("right", "left")
    for name in PTZ_COMMANDS
}


class ApiError(Exception):
    def __init__(self, status: HTTPStatus, message: str) -> None:
        self.status = status
        super().__init__(message)


def item_at(values: Any, index: int) -> Any:
    return values[index] if isinstance(values, list) and index < len(values) else None


def parse_hex(value: Any) -> int | None:
    try:
        return int(str(value), 16)
    except ValueError:
        return None


def recording_type(file: object) -> str | None:
    """The reason of a recording is only written in its name: 10.00.00-10.01.00[M][...]."""
    match = re.search(r"\[([A-Z])\]", str(file))
    return RECORDING_TYPES.get(match[1]) if match else None


def timeline_segments(day: datetime, minutes: list[int]) -> list[dict[str, str]]:
    if len(minutes) != 1440:
        raise DvripError("invalid recording map length")
    segments: list[dict[str, str]] = []
    for minute, value in enumerate(minutes):
        kind = "motion" if value & 2 else "regular" if value & 1 else None
        start = day + timedelta(minutes=minute)
        if kind is None:
            continue
        if segments and segments[-1]["type"] == kind and segments[-1]["end"] == start.isoformat():
            segments[-1]["end"] = (start + timedelta(minutes=1)).isoformat()
        else:
            segments.append(
                {
                    "start": start.isoformat(),
                    "end": (start + timedelta(minutes=1)).isoformat(),
                    "type": kind,
                }
            )
    return segments


def _cell(value: Any) -> Any:
    """Spreadsheets run text that looks like a formula, and anyone can try to log in as `=...`.

    Many of them split the columns at semicolons, so a formula may also start after a separator.
    """
    return FORMULA.sub(r"\1'\2", value) if isinstance(value, str) else value


def _number(body: dict[str, Any], name: str, default: float, low: float, high: float) -> float:
    value = body.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int | float) or not low <= value <= high:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"{name} must be between {low:g} and {high:g}")
    return value


class Api:
    """The operations behind the endpoints, independent from HTTP."""

    def __init__(
        self,
        config: Config,
        device: Device,
        streaming: Callable[[], dict[str, bool]],
        state: State | None = None,
    ) -> None:
        self.config, self.device, self.streaming = config, device, streaming
        self.state = state or State()
        self.files = Recordings(device)
        self.on_change: Callable[[], None] = lambda: None
        self._stream_snapshots: dict[str, float] = {}  # camera -> until when
        self._thumbnails: OrderedDict[tuple[int, str], tuple[float, bytes | None]] = OrderedDict()
        self._thumbnail_lock = threading.Lock()
        self._thumbnail_fetch = threading.Lock()
        self._thumbnails_paused = 0.0

    def _camera(self, name: object) -> Any:
        camera = self.config.camera(name)
        if camera is None:
            raise ApiError(HTTPStatus.NOT_FOUND, "unknown camera")
        return camera

    def _change(self, action: Callable[[DvripClient], None]) -> None:
        try:
            self.device.run(action)
        except DvripError:
            self.on_change()  # part of it may have been applied
            raise
        self.on_change()

    def bridge(self) -> dict[str, Any]:
        """What the integration needs to create its entities, without asking the NVR."""
        config = self.config
        return {
            "version": __version__,
            "cameras": [
                {"name": camera.name, "channel": camera.channel, "ptz": camera.ptz}
                for camera in config.cameras
            ],
            "rtsp": {
                "port": RTSP_PORT,
                "username": config.rtsp_username,
                "password": config.rtsp_password,
            },
        }

    def info(self) -> dict[str, Any]:
        def collect(client: DvripClient) -> dict[str, Any]:
            system = client.system_info()
            statuses, titles = client.channel_statuses(), client.channel_titles()
            streaming = self.streaming()
            cameras = []
            for camera in self.config.cameras:
                status = item_at(statuses, camera.index) or {}
                cameras.append(
                    {
                        "name": camera.name,
                        "channel": camera.channel,
                        "title": item_at(titles, camera.index) or status.get("ChnName"),
                        "status": status.get("Status"),
                        "resolution": status.get("CurRes"),
                        "streaming": streaming.get(camera.name, False),
                    }
                )
            return {
                "hardware": system.get("HardWare"),
                "software": system.get("SoftWareVersion"),
                "serial": system.get("SerialNo"),
                "time": client.get_time().isoformat(),
                "cameras": cameras,
            }

        return self.device.run(collect)

    def storage(self) -> list[dict[str, Any]]:
        disks = self.device.run(lambda client: client.storage_info())
        return [
            {
                "partitions": [
                    {
                        "current": part.get("IsCurrent"),
                        "total_mb": parse_hex(part.get("TotalSpace")),
                        "free_mb": parse_hex(part.get("RemainSpace")),
                        "oldest": part.get("OldStartTime"),
                        "newest": part.get("NewEndTime"),
                    }
                    for part in disk.get("Partition", [])
                    if parse_hex(part.get("TotalSpace"))
                ]
            }
            for disk in disks
        ]

    def recordings(self, query: dict[str, str]) -> list[dict[str, Any]]:
        camera = self._camera(query.get("cam"))
        try:
            day = datetime.strptime(query["date"], "%Y-%m-%d") if "date" in query else None
        except ValueError:
            raise ApiError(HTTPStatus.BAD_REQUEST, "date must be YYYY-MM-DD") from None

        def collect(client: DvripClient) -> list[dict[str, Any]]:
            date = (day or client.get_time()).date()
            start, end = datetime.combine(date, time.min), datetime.combine(date, time(23, 59, 59))
            return client.recordings(camera.index, start, end)

        def url(item: dict[str, Any]) -> str:
            start = datetime.strptime(item["BeginTime"], TIME_FORMAT)
            return f"/recording/{camera.name}/{start.strftime(FILE_TIME)}.mp4"

        return [
            {
                "start": item.get("BeginTime"),
                "end": item.get("EndTime"),
                "type": recording_type(item.get("FileName")),
                "size_kb": parse_hex(item.get("FileLength")),
                "file": item.get("FileName"),
                "url": url(item),
            }
            for item in self.device.run(collect)
        ]

    def calendar(self, query: dict[str, str]) -> dict[str, Any]:
        camera = self._camera(query.get("cam"))
        try:
            month = datetime.strptime(query["month"], "%Y-%m")
            if query["month"] != month.strftime("%Y-%m"):
                raise ValueError
        except (KeyError, ValueError):
            raise ApiError(HTTPStatus.BAD_REQUEST, "month must be YYYY-MM") from None

        days = self.device.run(
            lambda client: client.record_calendar(camera.index, month.year, month.month)
        )
        valid = []
        for day in days:
            try:
                valid.append(date(month.year, month.month, day).isoformat())
            except ValueError:
                continue
        return {"cam": camera.name, "month": month.strftime("%Y-%m"), "days": valid}

    def timeline(self, query: dict[str, str]) -> dict[str, Any]:
        camera = self._camera(query.get("cam"))
        try:
            day = datetime.strptime(query["date"], "%Y-%m-%d")
            if query["date"] != day.strftime("%Y-%m-%d"):
                raise ValueError
        except (KeyError, ValueError):
            raise ApiError(HTTPStatus.BAD_REQUEST, "date must be YYYY-MM-DD") from None
        minutes = self.device.run(lambda client: client.record_map(camera.index, day))
        return {
            "cam": camera.name,
            "date": day.date().isoformat(),
            "segments": timeline_segments(day, minutes),
        }

    def recording(self, name: str, start: str, end: str | None = None) -> bytes | Generator[bytes]:
        """Return a short recording in full, a long one in pieces."""
        camera = self._camera(name)
        try:
            moment = datetime.strptime(start, FILE_TIME)
        except ValueError:
            raise ApiError(HTTPStatus.NOT_FOUND, "not found") from None
        if end is not None:
            try:
                finish = datetime.strptime(end, FILE_TIME)
            except ValueError:
                raise ApiError(HTTPStatus.BAD_REQUEST, "end must be YYYYMMDD-HHMMSS") from None
            if not moment < finish <= moment + timedelta(hours=24):
                raise ApiError(
                    HTTPStatus.BAD_REQUEST, "end must be after start and within 24 hours"
                )
            return self.files.stream_range(camera, moment, finish)
        item = self.files.find(camera, moment)
        if item is None:
            raise ApiError(HTTPStatus.NOT_FOUND, "no such recording")
        if (parse_hex(item.get("FileLength")) or 0) * 1024 <= SHORT:
            return self.files.cached(camera, item)
        return self.files.stream(item)

    def thumbnail(self, name: str, start: str) -> bytes:
        camera = self._camera(name)
        try:
            moment = datetime.strptime(start, FILE_TIME)
        except ValueError:
            raise ApiError(HTTPStatus.NOT_FOUND, "not found") from None
        key = (camera.index, start)
        if image := self._cached_thumbnail(key):
            return image
        # One at a time, in its own session: commands must not wait for an NVR that never answers.
        with self._thumbnail_fetch:
            if image := self._cached_thumbnail(key):
                return image
            if clock.monotonic() < self._thumbnails_paused:
                raise ApiError(HTTPStatus.NOT_FOUND, "no thumbnail")
            item = self.files.find(camera, moment)
            if item is None:
                raise ApiError(HTTPStatus.NOT_FOUND, "no such recording")
            try:
                with self.device.session() as client:
                    image = client.recording_thumbnail(camera.index, item)
            except LoginSuspended:
                raise
            except DvripError:
                self._thumbnails_paused = clock.monotonic() + THUMBNAIL_RETRY
                raise
            with self._thumbnail_lock:
                self._thumbnails[key] = (clock.monotonic() + THUMBNAIL_RETRY, image)
                self._thumbnails.move_to_end(key)
                while len(self._thumbnails) > THUMBNAILS:
                    self._thumbnails.popitem(last=False)
        if image is None:
            raise ApiError(HTTPStatus.NOT_FOUND, "no thumbnail")
        return image

    def _cached_thumbnail(self, key: tuple[int, str]) -> bytes | None:
        """Return None if the NVR must be asked."""
        with self._thumbnail_lock:
            cached = self._thumbnails.get(key)
            if cached is None or (cached[1] is None and clock.monotonic() >= cached[0]):
                return None
            self._thumbnails.move_to_end(key)
        if cached[1] is None:
            raise ApiError(HTTPStatus.NOT_FOUND, "no thumbnail")
        return cached[1]

    def motion(self) -> dict[str, Any]:
        detection = self.device.run(lambda client: client.get_detection())
        result: dict[str, Any] = {}
        for camera in self.config.cameras:
            entry: dict[str, Any] = {}
            for kind in DETECTION_TYPES:
                settings = item_at(detection.get(kind), camera.index)
                if not isinstance(settings, dict):
                    continue
                handler = settings.get("EventHandler") or {}
                entry[kind] = {
                    "enabled": bool(settings.get("Enable")),
                    "level": settings.get("Level"),
                    "record": bool(handler.get("RecordEnable")),
                    "snapshot": bool(handler.get("SnapEnable")),
                }
            result[camera.name] = entry
        return result

    def set_motion(self, body: dict[str, Any]) -> dict[str, Any]:
        camera = self._camera(body.get("cam"))
        kind, enable = body.get("type", "MotionDetect"), body.get("enable")
        if kind not in DETECTION_TYPES:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"type must be one of {DETECTION_TYPES}")
        if not isinstance(enable, bool):
            raise ApiError(HTTPStatus.BAD_REQUEST, "enable must be true or false")

        def change(client: DvripClient) -> None:
            channels = client.get_detection().get(kind) or []
            settings = item_at(channels, camera.index)
            if not isinstance(settings, dict):
                raise ApiError(HTTPStatus.NOT_FOUND, "not supported by this channel")
            settings["Enable"] = enable
            client.set_detection(kind, channels)

            def confirmed() -> bool:
                current = item_at(client.get_detection().get(kind), camera.index)
                return isinstance(current, dict) and current.get("Enable") == enable

            verify_change(confirmed, f"{kind}.[{camera.index}].Enable")

        self._change(change)
        return {"cam": camera.name, "type": kind, "enable": enable}

    def settings(self, query: dict[str, str]) -> dict[str, Any]:
        camera = self._camera(query.get("cam"))
        values = self.device.run(lambda client: read_settings(client, camera.index))
        return {
            name: {"value": value, "allowed": SETTINGS[name].allowed}
            for name, value in values.items()
        }

    def set_settings(self, body: dict[str, Any]) -> dict[str, Any]:
        changes = dict(body)
        camera = self._camera(changes.pop("cam", None))
        if not changes or not changes.keys() <= SETTINGS.keys():
            raise ApiError(HTTPStatus.BAD_REQUEST, f"settings: {', '.join(SETTINGS)}")
        try:
            self._change(lambda client: write_settings(client, camera.index, changes))
        except ValueError as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, str(exc)) from None
        return {"cam": camera.name, **changes}

    def log(self, query: dict[str, str]) -> list[dict[str, Any]]:
        """Return the whole log, or the last hours only."""
        try:
            hours = int(query["hours"]) if "hours" in query else None
        except ValueError:
            hours = 0
        if hours is not None and not 1 <= hours <= MAX_LOG_HOURS:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"hours must be between 1 and {MAX_LOG_HOURS}")

        def collect(client: DvripClient) -> list[dict[str, Any]]:
            now = client.get_time()
            return client.log(now - timedelta(hours=hours) if hours else LOG_START, now)

        fields = {"time": "Time", "type": "Type", "user": "User", "detail": "Data"}
        return [
            {name: item.get(key) for name, key in fields.items()}
            for item in self.device.run(collect)
        ]

    def log_csv(self, query: dict[str, str]) -> bytes:
        output = io.StringIO()
        writer = csv.DictWriter(output, ["time", "type", "user", "detail"])
        writer.writeheader()
        rows = self.log(query)
        writer.writerows({key: _cell(value) for key, value in row.items()} for row in rows)
        return output.getvalue().encode()

    def ptz(self, body: dict[str, Any]) -> dict[str, Any]:
        camera = self._camera(body.get("cam"))
        direction = str(body.get("direction"))
        if camera.ptz_invert:
            direction = SWAPPED.get(direction, direction)
        command = PTZ_COMMANDS.get(direction)
        if command is None:
            raise ApiError(
                HTTPStatus.BAD_REQUEST, f"direction must be one of {', '.join(PTZ_COMMANDS)}"
            )
        speed = int(_number(body, "speed", 5, 1, 8))
        duration = _number(body, "duration", 0.5, 0.5, 5)
        self.device.run(lambda client: client.ptz(camera.index, command, speed, duration))
        return {"ok": True}

    def set_time(self, _: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now()
        self.device.run(lambda client: client.set_time(now))
        return {"ok": True, "time": now.isoformat(timespec="seconds")}

    def reboot(self, _: dict[str, Any]) -> dict[str, Any]:
        def reboot() -> None:
            try:
                self.device.run(lambda client: client.reboot())
            except DvripError as exc:
                log.error("Reboot failed: %s", exc)

        threading.Thread(target=reboot, name="reboot", daemon=True).start()
        return {"ok": True}

    def snapshot(self, name: str) -> bytes:
        camera = self._camera(name)
        streaming = self.streaming().get(camera.name)
        if streaming and clock.monotonic() < self._stream_snapshots.get(camera.name, 0):
            return grab_snapshot(camera)
        try:
            return self.device.run(lambda client: client.snapshot(camera.index))
        except LoginSuspended:
            if not streaming:
                raise
            return grab_snapshot(camera)
        except DvripError as exc:
            # Some firmware times out on OPSNAP for some channels.
            if not streaming:
                raise
            # Do not wait for the same refusal at every picture.
            self._stream_snapshots[camera.name] = clock.monotonic() + SNAPSHOT_RETRY
            log.debug("%s: snapshot refused (%s), using the video stream", camera.name, exc)
            return grab_snapshot(camera)


class Handler(BaseHTTPRequestHandler):
    server: ApiServer
    server_version = f"xm-nvr-bridge/{__version__}"
    sys_version = ""
    protocol_version = "HTTP/1.1"  # chunks tell a complete download from a broken one
    timeout = 15

    def do_GET(self) -> None:
        self._handle(self._get)

    def do_POST(self) -> None:
        self._handle(self._post)

    def _get(self, path: str) -> None:
        api = self.server.api
        if path == "/api/health":  # public: used by the container health check
            return self._json({"ok": True})
        self._authorize(allow_basic=True)
        if path == "/api/events":
            return self._events()
        routes: dict[str, Callable[[], Any]] = {
            "/api/bridge": api.bridge,
            "/api/info": api.info,
            "/api/motion": api.motion,
            "/api/state": api.state.snapshot,
            "/api/storage": api.storage,
        }
        if path in routes:
            return self._json(routes[path]())
        queries: dict[str, Callable[[dict[str, str]], Any]] = {
            "/api/recordings": api.recordings,
            "/api/recordings/calendar": api.calendar,
            "/api/recordings/timeline": api.timeline,
            "/api/settings": api.settings,
            "/api/log": api.log,
        }
        query = {key: values[0] for key, values in parse_qs(urlsplit(self.path).query).items()}
        if path in queries:
            return self._json(queries[path](query))
        if path == "/api/log.csv":
            disposition = {"Content-Disposition": 'attachment; filename="nvr-log.csv"'}
            return self._reply(
                HTTPStatus.OK, "text/csv; charset=utf-8", api.log_csv(query), disposition
            )
        if path.startswith("/snapshot/") and path.endswith(".jpg"):
            name = path.removeprefix("/snapshot/").removesuffix(".jpg")
            return self._reply(HTTPStatus.OK, "image/jpeg", api.snapshot(name))
        if match := re.fullmatch(r"/thumbnail/([^/]+)/([^/]+)\.jpg", path):
            return self._reply(HTTPStatus.OK, "image/jpeg", api.thumbnail(match[1], match[2]))
        if match := re.fullmatch(r"/recording/([^/]+)/([^/]+)\.mp4", path):
            return self._recording(match[1], match[2], query.get("end"))
        raise ApiError(HTTPStatus.NOT_FOUND, "not found")

    def _events(self) -> None:
        """One JSON object per line: first every value, then the changes."""
        state = self.server.api.state
        pending: queue.Queue[tuple[str, str]] = queue.Queue(MAX_PENDING_EVENTS)
        overflow = threading.Event()

        def listener(topic: str, payload: str) -> None:
            try:
                pending.put_nowait((topic, payload))
            except queue.Full:
                overflow.set()

        values = state.subscribe(listener)
        try:
            self._start(HTTPStatus.OK, "application/x-ndjson")
            while not overflow.is_set():
                line = json.dumps(values).encode() if values else b""
                self.wfile.write(line + b"\n")
                try:
                    topic, payload = pending.get(timeout=HEARTBEAT)
                    values = {topic: payload}
                except queue.Empty:
                    values = {}
        finally:
            state.unsubscribe(listener)

    def _recording(self, name: str, start: str, end: str | None) -> None:
        content = self.server.api.recording(name, start, end)
        self.connection.settimeout(PLAYER_TIMEOUT)
        if isinstance(content, bytes):
            return self._file("video/mp4", content)
        with closing(content):
            first = next(content)  # an error here still gets a proper answer
            chunked = self.request_version != "HTTP/1.0"
            headers = {"Transfer-Encoding": "chunked"} if chunked else {}
            self._start(HTTPStatus.OK, "video/mp4", headers)
            try:
                for data in itertools.chain([first], content):
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data) if chunked else data)
            except DvripError as exc:
                # Without the last chunk, the client knows that something is missing.
                log.warning("Recording interrupted: %s", exc)
                return
            if chunked:
                self.wfile.write(b"0\r\n\r\n")

    def _file(self, content_type: str, data: bytes) -> None:
        """Send a file, or the only part that was asked for."""
        size = len(data)
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if not match or not (match[1] or match[2]):
            return self._reply(HTTPStatus.OK, content_type, data, {"Accept-Ranges": "bytes"})
        if match[1]:
            first, last = int(match[1]), min(int(match[2] or size), size - 1)
        else:
            first, last = max(size - int(match[2]), 0), size - 1
        if first > last:
            raise ApiError(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE, f"the file has {size} bytes")
        headers = {"Accept-Ranges": "bytes", "Content-Range": f"bytes {first}-{last}/{size}"}
        self._reply(HTTPStatus.PARTIAL_CONTENT, content_type, data[first : last + 1], headers)

    def _post(self, path: str) -> None:
        api = self.server.api
        # Browsers attach Basic credentials on their own, so commands need the header.
        self._authorize(allow_basic=False)
        routes = {
            "/api/motion": api.set_motion,
            "/api/settings": api.set_settings,
            "/api/ptz": api.ptz,
            "/api/time": api.set_time,
            "/api/reboot": api.reboot,
        }
        if path not in routes:
            raise ApiError(HTTPStatus.NOT_FOUND, "not found")
        self._json(routes[path](self._body()))

    def _authorize(self, *, allow_basic: bool) -> None:
        expected = self.server.api.config.api_token
        if not expected:
            raise ApiError(HTTPStatus.FORBIDDEN, "set api_token to enable the API")
        given = self.headers.get("X-API-Token", "")
        scheme, _, value = self.headers.get("Authorization", "").partition(" ")
        if scheme.lower() == "bearer":
            given = value.strip()
        elif scheme.lower() == "basic" and allow_basic:
            try:
                given = base64.b64decode(value, validate=True).decode().partition(":")[2]
            except (binascii.Error, UnicodeDecodeError):
                given = ""
        if not hmac.compare_digest(given.encode(), expected.encode()):
            raise ApiError(HTTPStatus.UNAUTHORIZED, "unauthorized")
        if not self.server.api.config.cameras:
            raise ApiError(HTTPStatus.SERVICE_UNAVAILABLE, "still looking for the cameras")

    def _body(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            raise ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "invalid body size")
        if length == 0:
            return {}
        try:
            body = json.loads(self.rfile.read(length))
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, "the body must be a JSON object")
        return body

    def _handle(self, action: Callable[[str], None]) -> None:
        # One request per connection: unread bodies cannot confuse the next one.
        self.close_connection = True
        try:
            try:
                action(urlsplit(self.path).path)
            except ApiError as exc:
                self._json({"error": str(exc)}, exc.status)
            except (LoginSuspended, Busy) as exc:
                self._json({"error": str(exc)}, HTTPStatus.SERVICE_UNAVAILABLE)
            except (CommandError, DvripError) as exc:
                log.warning("%s %r: %s", self.command, urlsplit(self.path).path, exc)
                self._json({"error": str(exc)}, HTTPStatus.BAD_GATEWAY)
            except (ConnectionError, TimeoutError):
                raise
            except Exception:
                log.exception("Unexpected error in the API")
                self._json({"error": "internal error"}, HTTPStatus.INTERNAL_SERVER_ERROR)
        except (ConnectionError, TimeoutError):
            log.debug("client disconnected")

    def _json(self, value: Any, status: HTTPStatus = HTTPStatus.OK) -> None:
        self._reply(status, "application/json", json.dumps(value).encode())

    def _reply(
        self,
        status: HTTPStatus,
        content_type: str,
        data: bytes,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._start(status, content_type, {"Content-Length": str(len(data))} | (headers or {}))
        self.wfile.write(data)

    def _start(
        self, status: HTTPStatus, content_type: str, headers: dict[str, str] | None = None
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status == HTTPStatus.UNAUTHORIZED:
            self.send_header("WWW-Authenticate", 'Basic realm="xm-nvr-bridge"')
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        # Quoted: a request may contain control characters.
        log.debug("%s %r", self.client_address[0], format % args)


class ApiServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, api: Api, address: tuple[str, int] = ("", API_PORT)) -> None:
        self.api = api
        super().__init__(address, Handler)
