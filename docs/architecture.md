# Architecture

One Python process, one FFmpeg process per camera and one MediaMTX server, all in the same
container.

```text
                 ┌────────────── xm_nvr_bridge ──────────────┐
NVR ──34567──────┤ CameraStream ─▶ FFmpeg ─▶ MediaMTX ───────┼─▶ RTSP 8554
 one session     │ CameraStream ─▶ FFmpeg ─▶    »            │
 per stream      │                                           │
 one for alarms ─┤ EventListener ──▶ State ──▶ Mqtt ─────────┼─▶ broker
                 │                   ▲   │                   │
 one at a time ──┤ Controls ─────────┘   └──▶ ApiServer ─────┼─▶ HTTP 8099 ─▶ integration
 for commands    │     └──▶ Api ◀─────────────────┘          │
 one for each ───┤ Recordings ─▶ FFmpeg ─▶ MP4               │
 download        │                                           │
                 └───────────────────────────────────────────┘
```

| Module | Responsibility |
|---|---|
| `config.py` | options from Home Assistant or the environment, validated into immutable objects |
| `dvrip.py` | the protocol: packets, login, commands, video frames, recording maps/calendars, by-name and by-time downloads, and native thumbnails; knows nothing about the rest |
| `device.py` | who may log in and when: one login at a time, long pauses after a refusal |
| `streams.py` | one thread per camera: frames from the NVR to the standard input of FFmpeg |
| `mediamtx.py` | configuration of the RTSP server |
| `api.py` | `Api`: the operations; `Handler`: HTTP and authentication |
| `settings.py` | table of the settings kept by each camera |
| `cameras.py` | finds the cameras when the configuration does not list them |
| `state.py` | last known values, and who wants to know about changes |
| `events.py` | events of the NVR and status of the streams |
| `controls.py` | periodic status of the NVR, commands from MQTT |
| `recordings.py` | recording lookup and caching, GOP-trimmed interval downloads, and MP4 remuxing or streaming |
| `mqtt.py`, `discovery.py` | MQTT connection, and the entities it creates |
| `supervisor.py` | broker, token and discovery when running as a Home Assistant app |
| `__main__.py` | starts everything, drops root, stops everything |

## The integration

`custom_components/xm_nvr_bridge` runs inside Home Assistant and never talks to the NVR. It reads
`/api/bridge` once, then follows `/api/events`: a motion event takes no longer than through MQTT, and
nothing is polled. If the connection drops it tries again every 10 seconds; if the cameras have
changed it reloads itself.

The app announces its address and token to the Supervisor, which starts the configuration of the
integration. Recordings go through a view of Home Assistant, so that the browser never sees the token.

| File | Responsibility |
|---|---|
| `client.py` | HTTP client, including recording calendar/timeline queries and thumbnail downloads |
| `hub.py` | copy of the state, connection |
| `config_flow.py` | discovery, manual setup, new token |
| `settings.py` | entities that only exist on some cameras |
| `media_source.py` | recording calendar with its 30-day fallback, file lists and native thumbnail metadata |
| `http.py` | authenticated recording playback and thumbnail proxy views |

## Decisions

**A session belongs to one thread.** The thread that reads the socket also sends the keep-alives.
Replies and video can never be mixed up, and no lock is needed around the socket.

**Each stream has its own session.** The NVR answers several sessions at once; when a camera fails,
the others are not involved.

**Commands wait for each other.** `Device.run` opens a session, runs one operation and closes it.
These recorders are slow and become unreliable with many parallel commands.

**A refused login stops everything for a while.** Recorders lock the account after a few failures.
The first pause is 5 minutes and grows up to an hour.

**MQTT commands go through `Api`.** Validation exists once. The MQTT thread only puts commands in a
short queue, so that a slow NVR cannot block the MQTT connection.

**Settings are read, changed and written back.** The protocol has no partial update. Only the
requested field changes, and it keeps the type used by the camera, because firmware disagrees on
`true` and `1`.

**One state, several readers.** MQTT and the integration show the same values because they read them
from the same place.

**Few dependencies.** The only Python package is `paho-mqtt`. The protocol client and the HTTP server
use the standard library.

## Limits

- The clock of the NVR has no time zone: the bridge assumes its own.
- If something else changes the same setting between the read and the write, the last write wins.
- Snapshots taken from the stream need a key frame, so they can take a few seconds.
