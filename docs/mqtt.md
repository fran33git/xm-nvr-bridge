# MQTT

!!! tip
    On Home Assistant the [integration](home-assistant.md) is simpler and also brings video and
    recordings. MQTT is for other systems, or if you prefer it.

The bridge subscribes to the events of the NVR and publishes them to a broker. On Home Assistant OS
it finds the Mosquitto broker app by itself; elsewhere set `mqtt_host`.

| Topic | Value |
|---|---|
| `xm-nvr/status` | `online` while the events of the NVR are being received, otherwise `offline` |
| `xm-nvr/<camera>/motion/state` | `ON` or `OFF` |
| `xm-nvr/<camera>/person/state` | `ON` or `OFF`; always `OFF` if the camera cannot recognise a person |
| `xm-nvr/<camera>/connected` | `ON` while video is arriving from the camera |
| `xm-nvr/<camera>/event` | last event as sent by the NVR, for example `VideoMotion:start` |

`xm-nvr` is the `mqtt_prefix` option. All messages are retained.

With `mqtt_discovery` enabled, Home Assistant creates these entities under the device **XM NVR**.

| For each camera | For the NVR |
|---|---|
| motion | firmware |
| person | disk size |
| connectivity | oldest recording |
| last recording, within the past week | next restart |
| bitrate | cloud access |
| motion sensitivity | |

The bitrate is updated every minute, the rest every five minutes. Two of them are worth an
automation: *connectivity*, because a camera without power is easy to miss, and *last recording*,
because a camera can show live video and record nothing.

Times assume that the NVR and the bridge are in the same time zone.

The motion sensor reacts to every event whose name contains *motion* or *human*, because names differ
between firmware versions (`VideoMotion`, `HumanDetect`, `appEventHumanDetectAlarm`). The person sensor only reacts to the
latter two.

## Controls

Set `mqtt_controls` to add:

- a switch for the motion detection of each camera: while it is off, an NVR that records on motion
  does not record that camera;
- the [camera settings](api.md#camera-settings): white light, tracking and person detection. They are
  unavailable on cameras that do not have them;
- buttons to move the cameras that have `ptz` enabled (zoom buttons are created disabled);
- a button that sets the clock of the NVR, and one that restarts it (created disabled).

!!! warning
    Whoever can write to the broker can use these controls. Turn them on only if the broker requires
    a password.

| Topic | Payload |
|---|---|
| `xm-nvr/<camera>/motion/set` | `ON` or `OFF` |
| `xm-nvr/<camera>/<setting>/set` | `ON`, `OFF` or a value of the [API](api.md#camera-settings) |
| `xm-nvr/<camera>/ptz/set` | a `direction` of the [API](api.md#commands) |
| `xm-nvr/set` | `sync_time` or `reboot` |

Retained commands are ignored, so that an old one is not executed again after a restart.
