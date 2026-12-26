# Configuration

Home Assistant uses the option names; the container uses the same names in upper case, as
environment variables.

| Option | Default | Meaning |
|---|---|---|
| `nvr_host` | required | address of the NVR |
| `nvr_port` | `34567` | DVRIP port |
| `nvr_username` | `admin` (container only) | account on the NVR |
| `nvr_password` | empty (container only) | its password |
| `cameras` | all | cameras to publish, see below; empty means those configured on the NVR |
| `rtsp_username`, `rtsp_password` | none | credentials for the published streams |
| `api_token` | none | secret for the [HTTP API](api.md). In a container the API is off without it; the Home Assistant app creates one for the integration |
| `mqtt_host` | none | broker; on Home Assistant, empty means its own broker |
| `mqtt_port` | `1883` | broker port |
| `mqtt_username`, `mqtt_password` | none | broker account |
| `mqtt_prefix` | `xm-nvr` | first part of every topic; must differ between two bridges |
| `mqtt_discovery` | `true` (container), `false` (app) | create the entities through MQTT; leave it off if you use the integration |
| `mqtt_controls` | `false` | accept commands through MQTT, see [MQTT](mqtt.md#controls); the integration does not need it |
| `log_level` | `info` | `debug`, `info`, `warning` or `error` |

The container also honours `TZ`, for example `Europe/Rome`: it is the time written to the NVR by
`/api/time`.

## Cameras

The list is optional. Without it every camera configured on the NVR is published with its main stream,
under the name of its channel: `d01`, `d02`…

| Field | Default | Meaning |
|---|---|---|
| `name` | required | last part of the stream address: lowercase letters, digits, `-`, `_` |
| `channel` | required | channel number as shown by the NVR, from 1 (`D01` is 1) |
| `stream` | `main` | `main` for full quality, `sub` for the small stream |
| `transcode` | `false` | convert to H.264; heavy on the CPU with the main stream |
| `ptz` | `false` | the camera can move: enable its PTZ buttons |
| `ptz_invert` | `false` | swap left and right, for cameras that move the wrong way |

=== "Home Assistant"

    ```yaml
    cameras:
      - name: garden
        channel: 1
        stream: main
        transcode: false
      - name: garden_small
        channel: 1
        stream: sub
        transcode: true
    ```

=== "Docker"

    ```ini
    # name:channel[:main|sub][:h264][:ptz|ptz-invert], separated by commas
    CAMERAS=garden:1,garden_small:1:sub:h264
    ```

A channel can be published more than once, under different names.
