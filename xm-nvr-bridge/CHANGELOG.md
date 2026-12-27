# Changelog

## Unreleased

- Download any interval as MP4, even across several recordings
- Calendar and timeline of the recordings in the HTTP API
- Media browser: thumbnails of the recordings, and only the days that have some
- Cameras of analog DVRs are detected
- Changes to motion detection and camera settings are read back, and reported if the NVR ignored them
- Security notes on the known vulnerabilities of the firmware

## 0.9.0

First public release. Version 1.0.0 will follow once more people have installed it.

- Home Assistant integration, discovered automatically: live video, sensors, controls, recordings
- Cameras read from the NVR: listing them is optional
- One RTSP stream per channel, main or sub, optionally converted to H.264
- Motion, person, connectivity, recording and device sensors through MQTT, with Home Assistant discovery
- Optional switches and buttons: motion detection, white light, person tracking and
  detection, PTZ, clock and restart
- HTTP API: snapshots, recordings in MP4, device status, camera settings, NVR log (also as CSV), PTZ,
  clock and reboot
- Home Assistant app and Docker image for `amd64` and `arm64`
