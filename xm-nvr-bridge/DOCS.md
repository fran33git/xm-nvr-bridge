# XM NVR Bridge

Publishes every channel of a XiongMai / XMEye NVR as an RTSP stream, and feeds the
Home Assistant integration of the same name.

## Configuration

1. Install the **XM NVR Bridge** integration, with HACS or by copying its folder, and restart Home
   Assistant.
2. Enter here the address, the username and the password of the NVR, then start the app.
3. In **Settings → Devices & services** add the discovered **XM NVR Bridge**.

Leave the list of cameras empty to use all those configured on the NVR. List them only to change
their names, use the sub stream, convert to H.264 or enable the PTZ buttons.

If the picture is black in the browser, list the camera with `stream: sub` and `transcode: true`.

Without the integration, turn on `mqtt_discovery` to create the entities through MQTT.

The complete documentation is at <https://fran33git.github.io/xm-nvr-bridge/>.
