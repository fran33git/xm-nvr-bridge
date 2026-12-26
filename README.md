<img src="docs/icon.png" alt="" width="96" align="right">

# XM NVR Bridge

[![CI](https://github.com/fran33git/xm-nvr-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/fran33git/xm-nvr-bridge/actions/workflows/ci.yml)
[![Security](https://github.com/fran33git/xm-nvr-bridge/actions/workflows/security.yml/badge.svg)](https://github.com/fran33git/xm-nvr-bridge/actions/workflows/security.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Use the cameras of a XiongMai / XMEye NVR in Home Assistant, Frigate or any RTSP client.

XiongMai recorders are sold under many brand names and speak a proprietary protocol (DVRIP, TCP
port 34567). XM NVR Bridge talks to the recorder in that protocol, on your network and without the
cloud, and makes it available to everything else.

- **In Home Assistant**: live video, motion, sensors, controls, and the recordings of the NVR in the
  media browser. Enter address, username and password: the cameras are found automatically
- **RTSP**: one address per channel, main or sub stream, untouched or converted to H.264
- **HTTP API**: snapshots, recordings in MP4, device status, camera settings, log, PTZ, clock, reboot
- **MQTT**: motion, sensors and optional controls for every other system
- **Closed by default**: no published ports in Home Assistant; in Docker the API is off until you set
  a token

> [!TIP]
> Many of these recorders already serve every channel over RTSP, at an address that is rarely
> documented. [Try that first](https://fran33git.github.io/xm-nvr-bridge/native-rtsp/): you may not
> need a bridge at all.

## What to install

The project has two parts. The **bridge** talks to the NVR; the **integration** brings what it finds
into Home Assistant.

```text
NVR ◀──▶ bridge ──┬─▶ integration ─▶ Home Assistant
                  └─▶ RTSP, HTTP API, MQTT ─▶ Frigate, VLC, anything else
```

| You use | Bridge | Integration |
|---|---|---|
| Home Assistant OS | as an app (formerly *add-on*) | yes, set up automatically |
| Home Assistant in a container | with Docker | yes, set up by hand |
| No Home Assistant | with Docker | no |

It runs on `amd64` and `arm64`. The integration needs Home Assistant 2026.10 or later.

### Home Assistant OS

1. Add the integration to [HACS](https://hacs.xyz), download it and restart Home Assistant.

   [![Open the repository in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=fran33git&repository=xm-nvr-bridge&category=integration)

2. Add this repository to the app store and install **XM NVR Bridge**.

   [![Add the repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Ffran33git%2Fxm-nvr-bridge)

3. In the configuration of the app enter the address, the username and the password of the NVR, then
   start it.
4. In **Settings → Devices & services** add **XM NVR Bridge**, which is now listed as discovered.

The [guide](https://fran33git.github.io/xm-nvr-bridge/home-assistant/) explains each step, how to
install without HACS and how to choose the cameras yourself.

### Docker

Download [`compose.yaml`](compose.yaml) and [`.env.example`](.env.example), rename the latter to
`.env`, edit it, then:

```sh
docker compose up -d
```

The streams are at `rtsp://<host>:8554/<camera>`. The cameras are called `d01`, `d02`… after their
channel, unless you list them in `.env`. To use the integration too, set `API_TOKEN` and
[connect it by hand](https://fran33git.github.io/xm-nvr-bridge/home-assistant/#without-the-app).

## Documentation

**<https://fran33git.github.io/xm-nvr-bridge/>** has a user guide with every option
and automation examples, a development guide, and the research on the protocol and its settings.

## Compatibility

Tested on a recorder with `V4.03.R11` firmware and H.265 cameras.
Other devices that work with the XMEye app and answer on port 34567 are likely to work too:
[reports are welcome](https://github.com/fran33git/xm-nvr-bridge/issues).

## Credits

The protocol knowledge comes from [python-dvr](https://github.com/OpenIPC/python-dvr). RTSP is
served by [MediaMTX](https://github.com/bluenviron/mediamtx), video is handled by
[FFmpeg](https://ffmpeg.org). See the [third-party notices](xm-nvr-bridge/licenses/NOTICE.md).

Released under the [MIT license](LICENSE). Not affiliated with XiongMai or XMEye.
