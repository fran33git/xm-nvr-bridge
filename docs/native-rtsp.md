# Native RTSP

Many XiongMai recorders have two families of RTSP addresses, and the better known one is broken on
some firmware: `/live/chNN_S` returns the first channel whatever number you ask for.

This one works per channel:

```text
rtsp://USER:PASSWORD@NVR:554/user=USER&password=PASSWORD&channel=1&stream=0.sdp
```

- `channel` starts from 1
- `stream=0` is the main stream, `stream=1` the smaller sub stream
- special characters in the credentials must be percent-encoded: `=` is `%3D`, `@` is `%40`

Check each channel with VLC or with:

```sh
ffprobe -rtsp_transport tcp "rtsp://USER:PASSWORD@NVR:554/user=USER&password=PASSWORD&channel=2&stream=1.sdp"
```

If all channels answer, add them to Home Assistant with the
[Generic Camera](https://www.home-assistant.io/integrations/generic/) integration.
[ha-xmeye-nvr](https://github.com/Noneawe/ha-xmeye-nvr) is a custom integration built on this format.
