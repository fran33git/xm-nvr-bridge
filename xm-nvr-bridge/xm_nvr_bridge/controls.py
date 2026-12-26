"""Periodic status of the NVR -> shared state, and commands received through MQTT."""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from .api import Api, ApiError, item_at, parse_hex
from .config import Camera, Config
from .dvrip import TIME_FORMAT, CommandError, DvripClient, DvripError
from .settings import SETTINGS, parse_payload, payloads, read_settings
from .state import State

log = logging.getLogger(__name__)

FAST_INTERVAL = 60.0
SLOW_INTERVAL = 300.0
RECORDING_DAYS = 7  # how far back the last recording is searched
MAX_PENDING = 5
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
UNKNOWN = "None"  # understood by Home Assistant as "unknown"

Values = dict[str, str]
Query = Callable[[DvripClient], Values]


def on_off(value: Any) -> str:
    return "ON" if value else "OFF"


def timestamp(text: str) -> str:
    """The NVR gives its local time: assume it shares the time zone of the bridge."""
    try:
        return datetime.strptime(text, TIME_FORMAT).astimezone().isoformat()
    except ValueError:
        return UNKNOWN


def next_restart(settings: dict[str, Any], now: datetime) -> str:
    """The NVR restarts by itself every day or on one day of the week, or never."""
    day, hour = str(settings.get("AutoRebootDay")).lower(), settings.get("AutoRebootHour")
    if not isinstance(hour, int) or not 0 <= hour <= 23:
        return UNKNOWN
    start = now.replace(hour=hour, minute=0, second=0)
    for days in range(8):
        moment = start + timedelta(days=days)
        if moment > now and day in ("everyday", WEEKDAYS[moment.weekday()]):
            return moment.astimezone().isoformat()
    return UNKNOWN


class Controls(threading.Thread):
    def __init__(
        self,
        config: Config,
        api: Api,
        state: State,
        stop: threading.Event,
    ) -> None:
        super().__init__(name="controls", daemon=True)
        self.config, self.api = config, api
        self.state = state
        self._stop_event = stop
        self._commands: queue.Queue[tuple[str, str]] = queue.Queue(MAX_PENDING)
        self._next_fast = self._next_slow = 0.0
        api.on_change = self.refresh

    def refresh(self) -> None:
        """Read the settings back from the NVR as soon as possible."""
        self._next_slow = 0

    def submit(self, topic: str, payload: str) -> None:
        """Queue a command; called from the MQTT thread."""
        try:
            self._commands.put_nowait((topic, payload))
        except queue.Full:
            log.warning("Too many commands, ignored: %s", topic)

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                command = self._commands.get(timeout=1)
            except queue.Empty:
                command = None
            try:
                if command:
                    self.execute(*command)
                else:
                    self._poll()
            except (ApiError, DvripError) as exc:
                log.warning("%s: %s", command[0] if command else "NVR status", exc)
            except Exception:
                log.exception("Unexpected error in the controls")

    # -- commands ----------------------------------------------------------

    def execute(self, topic: str, payload: str) -> None:
        name, _, action = topic.partition("/")
        if topic == "set" and payload == "sync_time":
            self.api.set_time({})
        elif topic == "set" and payload == "reboot":
            self.api.reboot({})
        elif action == "motion/set" and payload in ("ON", "OFF"):
            self.api.set_motion({"cam": name, "enable": payload == "ON"})
        elif action.removesuffix("/set") in SETTINGS and action.endswith("/set"):
            setting = action.removesuffix("/set")
            self.api.set_settings({"cam": name, setting: parse_payload(setting, payload)})
        elif action == "ptz/set":
            self.api.ptz({"cam": name, "direction": payload})
        else:
            log.warning("Unknown command on %s", topic)
            return
        log.info("Command executed: %s %s", topic, payload)

    # -- state -------------------------------------------------------------

    def _poll(self) -> None:
        now = time.monotonic()
        slow = now >= self._next_slow
        if not slow and now < self._next_fast:
            return
        # Set before asking, so that errors are not retried at once.
        self._next_fast = now + FAST_INTERVAL
        if slow:
            self._next_slow = now + SLOW_INTERVAL

        self._collect([self._bitrate, *(self._slow_queries() if slow else [])])

    def _collect(self, queries: list[Query]) -> None:
        """Publish the answers one by one: what fails must not hide the rest."""
        pending = deque(queries)

        def ask(client: DvripClient) -> None:
            while pending:
                for topic, payload in pending.popleft()(client).items():
                    self.state.publish(topic, payload)

        while pending:
            before = len(pending)
            try:
                self.api.device.run(ask)
            except DvripError as exc:
                if len(pending) == before:  # not even connected
                    raise
                # In a new session, or a late answer would be taken for the next one.
                log.warning("NVR status: %s", exc)

    def _slow_queries(self) -> list[Query]:
        queries: list[Query] = [self._system, self._disks, self._cloud, self._restart, self._motion]
        for camera in self.config.cameras:
            queries.append(partial(self._last_recording, camera=camera))
        for camera in self.config.cameras:  # last: a camera that is offline may not answer
            queries.append(partial(self._settings, camera=camera))
        return queries

    def _bitrate(self, client: DvripClient) -> Values:
        work = _optional(client.work_state) or {}
        state: Values = {}
        for camera in self.config.cameras:
            channel = item_at(work.get("ChannelState"), camera.index)
            if isinstance(channel, dict) and "Bitrate" in channel:
                state[f"{camera.name}/bitrate"] = str(channel["Bitrate"])
        return state

    @staticmethod
    def _system(client: DvripClient) -> Values:
        system = _optional(client.system_info) or {}
        return {"nvr/firmware": str(system.get("SoftWareVersion"))}

    @staticmethod
    def _disks(client: DvripClient) -> Values:
        partitions = [
            part
            for disk in _optional(client.storage_info) or []
            for part in disk.get("Partition", [])
            if parse_hex(part.get("TotalSpace"))
        ]
        if not partitions:
            return {}
        size = sum(parse_hex(part["TotalSpace"]) or 0 for part in partitions)
        # An empty partition may have a date like 0000-00-00.
        dates = {timestamp(str(part.get("OldStartTime"))) for part in partitions} - {UNKNOWN}
        return {
            "nvr/disk_size": str(round(size * 1024 * 1024 / 1e9)),
            "nvr/oldest_recording": min(dates, key=datetime.fromisoformat, default=UNKNOWN),
        }

    @staticmethod
    def _cloud(client: DvripClient) -> Values:
        cloud = _optional(lambda: client.setting("NetWork.Nat"))
        return {"nvr/cloud": on_off(cloud.get("NatEnable"))} if cloud else {}

    @staticmethod
    def _restart(client: DvripClient) -> Values:
        restart = _optional(lambda: client.setting("General.AutoMaintain"))
        return {"nvr/auto_restart": next_restart(restart, client.get_time())} if restart else {}

    def _motion(self, client: DvripClient) -> Values:
        detection = (_optional(client.get_detection) or {}).get("MotionDetect")
        state: Values = {}
        for camera in self.config.cameras:
            motion = item_at(detection, camera.index)
            if isinstance(motion, dict):
                state[f"{camera.name}/motion/enabled"] = on_off(motion.get("Enable"))
                state[f"{camera.name}/motion/level"] = str(motion.get("Level"))
        return state

    @staticmethod
    def _settings(client: DvripClient, camera: Camera) -> Values:
        values = payloads(read_settings(client, camera.index))
        return {f"{camera.name}/{key}/state": value for key, value in values.items()}

    @staticmethod
    def _last_recording(client: DvripClient, camera: Camera) -> Values:
        topic = f"{camera.name}/last_recording"
        today = client.get_time()
        for days in range(RECORDING_DAYS):
            start = (today - timedelta(days=days)).replace(hour=0, minute=0, second=0)
            end = start.replace(hour=23, minute=59, second=59)
            files = client.recordings(camera.index, start, end)
            if files:
                return {topic: timestamp(max(str(item.get("EndTime")) for item in files))}
        return {topic: UNKNOWN}


def _optional(query: Callable[[], Any]) -> Any:
    """Run a query that some firmware does not support."""
    try:
        return query()
    except CommandError as exc:
        log.debug("Not available on this NVR: %s", exc)
        return None
