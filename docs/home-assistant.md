# Home Assistant

Two pieces work together:

- the **app** (formerly *add-on*) talks to the NVR and publishes the video;
- the **integration** talks to the app and creates cameras, sensors and controls.

```text
NVR ◀──▶ app ◀──▶ integration ──▶ devices, entities, recordings
```

You need Home Assistant OS on a 64-bit machine, version 2026.10 or later. With Home Assistant in a
container, [run the bridge with Docker](docker.md) and [connect the integration by
hand](#without-the-app).

## Install

1. **Integration.** In [HACS](https://hacs.xyz) open the menu, choose **Custom repositories** and add
   `https://github.com/fran33git/xm-nvr-bridge` as *Integration*. Download **XM NVR Bridge** and restart
   Home Assistant. Without HACS, copy `custom_components/xm_nvr_bridge` into the `custom_components`
   folder of your configuration, then restart.
2. **App.** Open **Settings → Apps → App store**, choose **Repositories** in the menu and add the same
   address. Install **XM NVR Bridge**.
3. In the **Configuration** tab of the app enter the address, the username and the password of the
   NVR. Start the app.
4. In **Settings → Devices & services** Home Assistant shows **XM NVR Bridge** as discovered: choose
   **Add**.

The cameras are read from the NVR and named after their channel: `d01`, `d02`… Rename the devices as
you like. If you add a camera to the NVR, restart the app.

## What you get

For each camera: live video, motion, connectivity, last recording, bit rate and a switch for motion
detection. Cameras that have them also get a person sensor, white light, person
detection and tracking. For the NVR: firmware, disk, next restart, cloud access and a button that sets
the clock.

Some entities start disabled, and can be enabled in their settings:

- the buttons that move a camera, because the NVR does not say which cameras can move. They start
  enabled if you set `ptz` for the camera;
- the restart of the NVR.

## Recordings

Open **Media → XM NVR**, then choose the camera and the day. The recordings stay on the NVR: they are
fetched when you play them.

- Short recordings start after a few seconds and allow seeking.
- Those over 24 MB play while they are downloaded, without seeking. The NVR is slow, about 1 MB per
  second, and Safari and the iOS app may refuse them.
- They have the original quality, normally H.265, and no sound.

## Choose the cameras yourself

Listing the cameras is only needed to rename their streams, use the sub stream, convert to H.264 or
enable the PTZ buttons. See [Configuration](configuration.md#cameras).

!!! note "Black picture"
    Not every browser plays H.265. If the picture stays black, list the camera with `stream: sub` and
    `transcode: true`: converting the small stream is light even on a Raspberry Pi.

## Without the app

Run the [container](docker.md) with an `API_TOKEN`, install the integration as above, then choose
**Add integration → XM NVR Bridge** and enter the address of the container and the token.

## With MQTT instead of the integration

The bridge can also create its entities [through MQTT](mqtt.md), without live video or recordings.
Set `mqtt_discovery` in the app. Do not use both, or every entity will appear twice.

## Clients outside Home Assistant

To reach the streams from another machine, open the **Network** section of the app configuration and
assign a host port to `8554` (RTSP) or `8099` (API). Set `rtsp_username`, `rtsp_password` and
`api_token` first.
