"""NVR video -> ffmpeg -> mediamtx, one thread per camera."""

from __future__ import annotations

import contextlib
import logging
import subprocess
import threading
import time

from .config import STREAMS, Camera
from .device import Device, LoginSuspended
from .dvrip import DvripError

log = logging.getLogger(__name__)

RTSP_PORT = 8554
RETRY_MIN = 5.0
RETRY_MAX = 60.0


def ffmpeg_command(camera: Camera, codec: str, fps: int) -> list[str]:
    fps = fps or 15
    command = ["ffmpeg", "-hide_banner", "-nostats", "-loglevel", "error"]
    command += ["-probesize", "1000000", "-analyzeduration", "1000000", "-fflags", "+genpts"]
    command += ["-f", codec, "-framerate", str(fps), "-i", "pipe:0", "-an"]
    if camera.transcode:
        command += ["-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency"]
        command += ["-pix_fmt", "yuv420p", "-b:v", "2M", "-maxrate", "2M", "-bufsize", "4M"]
        command += ["-g", str(fps * 2)]
    else:
        command += ["-c:v", "copy"]
    command += ["-f", "rtsp", "-rtsp_transport", "tcp"]
    return [*command, f"rtsp://127.0.0.1:{RTSP_PORT}/{camera.name}"]


def grab_snapshot(camera: Camera, timeout: float = 20) -> bytes:
    """Take a picture from the published stream."""
    command = ["ffmpeg", "-hide_banner", "-nostats", "-loglevel", "error"]
    command += ["-rtsp_transport", "tcp", "-skip_frame", "nokey"]
    command += ["-i", f"rtsp://127.0.0.1:{RTSP_PORT}/{camera.name}"]
    command += ["-frames:v", "1", "-q:v", "3", "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"]
    try:
        result = subprocess.run(command, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise DvripError("no picture from the video stream") from None
    if result.returncode or not result.stdout:
        raise DvripError("no picture from the video stream")
    return result.stdout


class CameraStream(threading.Thread):
    def __init__(self, device: Device, camera: Camera, stop: threading.Event) -> None:
        super().__init__(name=f"stream-{camera.name}", daemon=True)
        self.device, self.camera = device, camera
        self._stop_event = stop
        self._last_frame = 0.0

    @property
    def streaming(self) -> bool:
        return self._last_frame > 0 and time.monotonic() - self._last_frame < 10

    def run(self) -> None:
        delay = RETRY_MIN
        while not self._stop_event.is_set():
            self._last_frame = 0.0
            wait = delay
            try:
                self._forward()
            except LoginSuspended as exc:
                wait = exc.seconds + 1
            except (DvripError, OSError) as exc:
                if self._last_frame:
                    wait = delay = RETRY_MIN
                log.warning("%s: %s; retrying in %.0f s", self.camera.name, exc, wait)
            except Exception:
                log.exception("%s: unexpected error; retrying in %.0f s", self.camera.name, wait)
            delay = min(delay * 2, RETRY_MAX)
            self._stop_event.wait(wait)

    def _forward(self) -> None:
        camera = self.camera
        process: subprocess.Popen[bytes] | None = None
        current: tuple[str, int] | None = None
        try:
            with self.device.session() as client:
                log.info(
                    "%s: connected, channel %d (%s)", camera.name, camera.channel, camera.stream
                )
                for frame in client.video(camera.index, STREAMS[camera.stream]):
                    if self._stop_event.is_set():
                        return
                    if frame.keyframe and current != (frame.codec, frame.fps):
                        self._terminate(process)
                        current = (frame.codec, frame.fps)
                        process = subprocess.Popen(
                            ffmpeg_command(camera, *current), stdin=subprocess.PIPE
                        )
                        log.info("%s: publishing %s at %d fps", camera.name, *current)
                    if process is None or process.stdin is None:
                        continue
                    try:
                        process.stdin.write(frame.data)
                        process.stdin.flush()
                    except BrokenPipeError:
                        raise DvripError("ffmpeg stopped") from None
                    self._last_frame = time.monotonic()
        finally:
            self._terminate(process)

    @staticmethod
    def _terminate(process: subprocess.Popen[bytes] | None) -> None:
        if process is None:
            return
        if process.stdin:
            with contextlib.suppress(OSError):
                process.stdin.close()
        try:
            process.wait(3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
