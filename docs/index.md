# XM NVR Bridge

XM NVR Bridge makes the cameras of a XiongMai / XMEye NVR available to Home Assistant, Frigate and
any other RTSP client, on your network and without the cloud.

```text
NVR ◀─ DVRIP 34567 ─▶ bridge ──┬─ HTTP 8099 ─▶ Home Assistant integration, scripts
                               ├─ RTSP 8554 ─▶ Home Assistant, Frigate, VLC…
                               └─ MQTT ──────▶ any other system
```

The **bridge** runs as a Home Assistant app or as a Docker container. The **integration** connects to it
and creates cameras, sensors, controls and the list of recordings. Without Home Assistant, the bridge
is all you need.

## Do you need it?

1. Try the [native RTSP address](native-rtsp.md). If every channel answers, you can use the
   recorder directly.
2. Use the bridge when the recorder only serves the first channel, when you need H.264 instead of
   H.265, or when you want its motion events, controls and recordings.

## Where to go next

- [Install on Home Assistant](home-assistant.md): app and integration
- [Install with Docker](docker.md): bridge only
- [Configuration](configuration.md)
- [HTTP API](api.md), [MQTT](mqtt.md) and [automation examples](automations.md)
- [Troubleshooting](troubleshooting.md) and [security](security.md)
- For developers: [architecture](architecture.md) and [development](development.md)
- Research: [protocol](protocol.md) and [settings catalogue](settings-catalogue.md)
