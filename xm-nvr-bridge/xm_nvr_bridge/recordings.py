"""Recordings of the NVR -> MP4, without converting the video."""

from __future__ import annotations

import subprocess
import tempfile
import threading
from collections import OrderedDict
from collections.abc import Generator, Iterable, Iterator
from contextlib import contextmanager, suppress
from datetime import datetime, timedelta
from pathlib import Path
from typing import IO, Any

from .config import Camera
from .device import Device
from .dvrip import TIME_FORMAT, DvripClient, DvripError, RecordingParser, VideoFrame

# Short recordings are prepared in full, so that players can seek (some, like
# Safari, refuse anything else). Long ones are sent while they are downloaded.
SHORT = 24 * 1024 * 1024
CACHED = 3
PARALLEL = 2
CHUNK = 64 * 1024
FILE_TIME = "%Y%m%d-%H%M%S"


class Busy(DvripError):
    """Too many downloads at the same time."""


def frames(client: DvripClient, item: dict[str, Any]) -> Iterator[VideoFrame]:
    parser = RecordingParser()
    for data in client.download(item):
        yield from parser.feed(data)


def trim_range(
    source: Iterable[VideoFrame], start: datetime, end: datetime
) -> Iterator[VideoFrame]:
    started = False
    for frame in source:
        if frame.timestamp is None:
            raise DvripError("the recording has no timestamps")
        if not started and not frame.keyframe:
            continue
        if frame.keyframe and frame.timestamp >= end:
            return
        started = True
        yield frame


def range_frames(
    client: DvripClient, channel: int, start: datetime, end: datetime
) -> Iterator[VideoFrame]:
    parser = RecordingParser()

    def decoded() -> Iterator[VideoFrame]:
        for data in client.download_range(channel, start, end):
            yield from parser.feed(data)

    yield from trim_range(decoded(), start, end)


def _command(first: VideoFrame, output: list[str]) -> list[str]:
    tag = ["-tag:v", "hvc1"] if first.codec == "hevc" else []  # required by Apple players
    source = ["-r", str(first.fps or 25), "-f", first.codec, "-i", "pipe:0"]
    return ["ffmpeg", "-v", "error", "-nostdin", "-y", *source, "-c", "copy", *tag, *output]


def _feed(pipe: IO[bytes], first: VideoFrame, rest: Iterator[VideoFrame]) -> None:
    with suppress(BrokenPipeError):
        try:
            pipe.write(first.data)
            for frame in rest:
                pipe.write(frame.data)
        finally:
            pipe.close()


class Recordings:
    def __init__(self, device: Device) -> None:
        self.device = device
        self._slots = threading.BoundedSemaphore(PARALLEL)
        self._lock = threading.Lock()
        self._cache: OrderedDict[tuple[int, str], bytes] = OrderedDict()
        self._preparing: dict[tuple[int, str], threading.Lock] = {}

    def find(self, camera: Camera, start: datetime) -> dict[str, Any] | None:
        text = start.strftime(TIME_FORMAT)
        found = self.device.run(
            lambda client: client.recordings(camera.index, start, start + timedelta(seconds=1))
        )
        return next((item for item in found if item.get("BeginTime") == text), None)

    @contextmanager
    def _frames(self, item: dict[str, Any]) -> Iterator[tuple[VideoFrame, Iterator[VideoFrame]]]:
        if not self._slots.acquire(blocking=False):
            raise Busy("too many downloads, try again later")
        try:
            # A session of its own: commands must not wait for the end of a download.
            with self.device.session() as client:
                source = frames(client, item)
                first = next(source, None)
                if first is None:
                    raise DvripError("the recording has no video")
                yield first, source
        finally:
            self._slots.release()

    @contextmanager
    def _range_frames(
        self, camera: Camera, start: datetime, end: datetime
    ) -> Iterator[tuple[VideoFrame, Iterator[VideoFrame]]]:
        if not self._slots.acquire(blocking=False):
            raise Busy("too many downloads, try again later")
        try:
            with self.device.session() as client:
                source = range_frames(client, camera.index, start, end)
                first = next(source, None)
                if first is None:
                    raise DvripError("the recording has no video")
                yield first, source
        finally:
            self._slots.release()

    def cached(self, camera: Camera, item: dict[str, Any]) -> bytes:
        """Return a short recording as a complete MP4 file."""
        key = (camera.index, str(item["FileName"]))
        if (data := self._cache_get(key)) is not None:
            return data
        with self._lock:
            preparing = self._preparing.setdefault(key, threading.Lock())
        with preparing:  # players often ask twice for the same file
            if (data := self._cache_get(key)) is not None:
                return data
            try:
                data = self._convert(item)
                with self._lock:
                    self._cache[key] = data
                    while len(self._cache) > CACHED:
                        self._cache.popitem(last=False)
                return data
            finally:
                with self._lock:
                    self._preparing.pop(key, None)

    def _cache_get(self, key: tuple[int, str]) -> bytes | None:
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
            return self._cache.get(key)

    def _convert(self, item: dict[str, Any]) -> bytes:
        with tempfile.TemporaryDirectory() as folder, self._frames(item) as (first, rest):
            path = Path(folder) / "recording.mp4"
            command = _command(first, ["-movflags", "+faststart", str(path)])
            with subprocess.Popen(command, stdin=subprocess.PIPE) as process:
                assert process.stdin  # noqa: S101 (for mypy)
                try:
                    _feed(process.stdin, first, rest)
                except BaseException:
                    process.kill()
                    raise
            if process.returncode:
                raise DvripError("the recording cannot be converted")
            return path.read_bytes()

    def stream(self, item: dict[str, Any]) -> Generator[bytes]:
        """Yield an MP4 that can be played while it arrives."""
        with self._frames(item) as (first, rest):
            yield from self._stream_output(first, rest)

    def stream_range(self, camera: Camera, start: datetime, end: datetime) -> Generator[bytes]:
        with self._range_frames(camera, start, end) as (first, rest):
            yield from self._stream_output(first, rest)

    def _stream_output(self, first: VideoFrame, rest: Iterator[VideoFrame]) -> Generator[bytes]:
        output = ["-movflags", "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1"]
        process = subprocess.Popen(
            _command(first, output), stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )
        assert process.stdin and process.stdout  # noqa: S101 (for mypy)

        errors: list[DvripError] = []

        def feed(pipe: IO[bytes]) -> None:
            try:
                _feed(pipe, first, rest)
            except DvripError as exc:
                errors.append(exc)

        feeder = threading.Thread(target=feed, args=(process.stdin,), daemon=True)
        feeder.start()
        try:
            while data := process.stdout.read(CHUNK):
                yield data
            feeder.join(15)
            if errors:
                raise errors[0]
            if process.wait(15):
                raise DvripError("the recording cannot be converted")
        finally:
            process.kill()
            process.stdout.close()
            process.wait()
            feeder.join(15)
