"""Shared state -> MQTT, and MQTT commands -> bridge."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable
from typing import Any

from paho.mqtt import client as mqtt

from .config import Config
from .discovery import discovery_messages
from .state import State

log = logging.getLogger(__name__)

COMMAND_TOPICS = ("+/+/set", "set")


class Mqtt:
    """The connection has its own thread, managed by the paho library."""

    def __init__(
        self, config: Config, state: State, on_command: Callable[[str, str], None]
    ) -> None:
        self.config, self.state, self.on_command = config, state, on_command
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2, client_id=config.mqtt_prefix.replace("/", "-")
        )
        if config.mqtt_username:
            self.client.username_pw_set(config.mqtt_username, config.mqtt_password)
        self.client.will_set(f"{config.mqtt_prefix}/status", "offline", qos=1, retain=True)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message

    def start(self) -> None:
        self.state.subscribe(self._forward)
        self.client.connect_async(self.config.mqtt_host, self.config.mqtt_port, keepalive=30)
        self.client.loop_start()

    def stop(self) -> None:
        self.state.unsubscribe(self._forward)
        # A clean disconnection does not trigger the last will.
        status = self._publish("status", "offline")
        with contextlib.suppress(RuntimeError, ValueError):
            status.wait_for_publish(2)
        self.client.disconnect()
        self.client.loop_stop()

    def _publish(self, topic: str, payload: str) -> mqtt.MQTTMessageInfo:
        return self.client.publish(
            f"{self.config.mqtt_prefix}/{topic}", payload, qos=1, retain=True
        )

    def _publish_again(self, topic: str, payload: str) -> None:
        if not topic.endswith("/event"):  # it happened once: it would look like a new one
            self._publish(topic, payload)

    def _forward(self, topic: str, payload: str) -> None:
        if self.client.is_connected():  # everything is sent again at each connection
            self._publish(topic, payload)

    def _on_connect(self, _c: Any, _u: Any, _f: Any, reason: Any, _p: Any) -> None:
        if reason.is_failure:
            log.error("MQTT connection refused: %s", reason)
            return
        log.info("Connected to the MQTT broker")
        for topic, payload in discovery_messages(self.config):
            self.client.publish(topic, payload, qos=1, retain=True)
        if self.config.mqtt_controls:
            for topic in COMMAND_TOPICS:
                self.client.subscribe(f"{self.config.mqtt_prefix}/{topic}", qos=1)
        self.state.replay(self._publish_again)

    def _on_message(self, _c: Any, _u: Any, message: mqtt.MQTTMessage) -> None:
        if message.retain:
            # It would be executed again at every connection: think of a reboot.
            log.warning("Retained command ignored: %s", message.topic)
            return
        topic = message.topic.removeprefix(f"{self.config.mqtt_prefix}/")
        self.on_command(topic, message.payload.decode("utf-8", "replace"))
