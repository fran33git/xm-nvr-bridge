# HTTP API

The API listens on port 8099 and stays off until `api_token` is set. Send the token with every
request:

```sh
curl -H "X-API-Token: $TOKEN" http://HOST:8099/api/info
```

`Authorization: Bearer <token>` works too. `GET` requests also accept basic authentication, with any
username and the token as password.

## Reading

| Request | Answer |
|---|---|
| `GET /api/health` | `{"ok": true}`, without authentication |
| `GET /api/info` | model, firmware, clock and status of each camera |
| `GET /api/storage` | disk size and period covered by the recordings |
| `GET /api/motion` | detection settings of each camera |
| `GET /api/recordings?cam=garden&date=2026-01-31` | recordings of one day; today if `date` is missing. `type` is `motion`, `regular`, `alarm` or `manual` |
| `GET /api/recordings/calendar?cam=garden&month=2026-01` | days with recordings in one month |
| `GET /api/recordings/timeline?cam=garden&date=2026-01-31` | recording segments throughout one day |
| `GET /api/settings?cam=garden` | settings kept by the camera, with the allowed values |
| `GET /recording/garden/20260131-154500.mp4` | a recording; its address is the `url` in the list above |
| `GET /recording/garden/20260131-154500.mp4?end=20260131-154600` | the recording interval from the path timestamp to `end` |
| `GET /thumbnail/garden/20260131-154500.jpg` | a native JPEG thumbnail of the recording starting at that time |
| `GET /api/bridge` | version, cameras and RTSP account of the bridge |
| `GET /api/state` | last known values, named like the [MQTT topics](mqtt.md) |
| `GET /api/events` | the same values, then every change as it happens |
| `GET /api/log` | log of the NVR; add `?hours=24` for the last hours only |
| `GET /api/log.csv` | the same, as a file for a spreadsheet |
| `GET /snapshot/garden.jpg` | current picture |

Some firmware cannot take a snapshot of every channel. In that case the picture is extracted from
the video stream, which takes a few seconds.

A setting has the value `other` when the camera uses a mode that is not in the list: it can be
changed, but `other` cannot be written.

Recordings are converted to MP4 without touching the video. Up to 24 MB the file is complete and
accepts `Range`; longer ones are sent while they are downloaded. If the NVR stops halfway, the
transfer ends with an error, never as a complete file. Two downloads at a time are allowed.

Recording thumbnails use the NVR's native JPEG support and the recorder-local start time in
`YYYYMMDD-HHMMSS` format. The endpoint returns `404` when there is no such recording or no image.
The cache holds at most 32 positive and negative entries in total, evicting the least recently used.
Images remain cached until evicted, while a missing image is retried after 60 seconds. Images are
requested one at a time; if the NVR fails to answer, the request returns `502` and no other image is
requested for 60 seconds.

The optional `end=YYYYMMDD-HHMMSS` query downloads a time interval instead of one listed file. It
must be after the start and no more than 24 hours later. Both timestamps use the NVR's recorder-local
time. Interval downloads start at the latest keyframe at or before the requested start and stop
before the first keyframe at or after the exclusive end, retaining complete GOPs. Their precision
is therefore limited by the recording's GOP boundaries.

`/api/recordings/calendar` requires `month=YYYY-MM` and answers with
`{"cam": "garden", "month": "2026-01", "days": ["2026-01-03"]}`. The `days` list is empty when
the month has no recordings.

`/api/recordings/timeline` requires `date=YYYY-MM-DD` and answers with
`{"cam": "garden", "date": "2026-01-02", "segments": [{"start": "2026-01-02T03:00:00", "end": "2026-01-02T03:01:00", "type": "regular"}]}`.
The NVR supplies one flag for each of the day's 1440 minutes: bit 0 means regular recording and bit
1 means motion recording, which takes precedence when both are set. Adjacent minutes of the same
type are merged. Segment `end` timestamps are exclusive. The `segments` list is empty when the day
has no recordings.

The NVR overwrites its own log (the tested one keeps 2048 entries, about a day and a half with many
logins). To keep more, save it regularly:

```sh
curl -fH "X-API-Token: $API_TOKEN" -o "nvr-$(date +%F).csv" http://<host>:8099/api/log.csv
```

The log contains account names and network addresses: remove them before sharing it.

`/api/events` never ends: it sends one JSON object per line, and an empty line every 15 seconds.

```json
{"garden/motion/state": "OFF", "garden/bitrate": "900"}
{"garden/motion/state": "ON"}
```

## Commands

| Request | Body |
|---|---|
| `POST /api/motion` | `{"cam": "garden", "enable": false}` |
| `POST /api/settings` | `{"cam": "garden", "light": "auto", "tracking": false}` |
| `POST /api/ptz` | `{"cam": "garden", "direction": "up", "speed": 5, "duration": 0.5}` |
| `POST /api/time` | none: sets the clock of the NVR to the time of the bridge |
| `POST /api/reboot` | none: reboots the NVR |

- `/api/motion` changes `MotionDetect`; add `"type"` for `FaceDetection`, `BlindDetect`,
  `CarShapeDetection` or `LossDetect`.
- `direction`: `up`, `down`, `left`, `right`, `up_left`, `up_right`, `down_left`, `down_right`,
  `zoom_in`, `zoom_out`. `speed` goes from 1 to 8, `duration` from 0.5 to 5 seconds.
  Start with short movements: the distance varies a little each time, and on some cameras left and
  right are swapped: set `ptz_invert` for those.

### Camera settings

| Setting | Values |
|---|---|
| `light` | `off`, `on`, `auto`, `scheduled`, `motion`: the white light |
| `light_brightness` | 1 to 100 |
| `tracking` | `true`, `false`: the camera turns to follow people |
| `tracking_sensitivity` | `low`, `medium`, `high` |
| `person_detection` | `true`, `false` |
| `person_sensitivity` | `low`, `medium`, `high` |

A camera only returns the settings it has. One request can change several of them; if a value is not
valid, nothing is changed. The log contains account names and addresses: be careful when sharing it.

Errors are returned as `{"error": "…"}`: `400` invalid request, `401` wrong token, `403` API off,
`404` unknown camera or path, `502` the NVR refused or did not answer, `503` logins suspended, too
many downloads, or cameras not found yet because the NVR is off.

## From Home Assistant

```yaml
rest_command:
  garden_motion_off:
    url: http://<hostname>:8099/api/motion
    method: POST
    headers:
      X-API-Token: !secret xm_nvr_token
    content_type: application/json
    payload: '{"cam": "garden", "enable": false}'
```
