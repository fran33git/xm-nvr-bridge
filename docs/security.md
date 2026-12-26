# Security

XiongMai devices have a long history of serious vulnerabilities, and their protocol does not encrypt
video or commands. The bridge cannot change that, so:

- never expose the NVR to the Internet, and preferably keep it on its own network, reachable only by
  the bridge;
- create a dedicated account on the NVR, with viewing rights only. Reboot, clock, PTZ and
  detection settings need more rights: grant them only if you use those commands;
- consider disabling the cloud (P2P) access of the NVR if you do not use the XMEye app.

## What the bridge does

- On Home Assistant no port is published unless you ask for it.
- Only the bridge itself can publish streams; reading them can require a password.
- The API needs a token, and commands never accept browser credentials. The Home Assistant app creates
  a random one and hands it to the integration through the Supervisor; in a container the API is off
  until you set it.
- Recordings reach the browser through Home Assistant, which checks who is logged in.
- Commands through MQTT are off unless you enable them.
- After a refused login every connection attempt is suspended, so that a wrong password does not
  lock the NVR.
- The process runs as an unprivileged user.

RTSP, HTTP and MQTT are not encrypted: use them on a trusted network or through a VPN.

To report a vulnerability, see the
[security policy](https://github.com/fran33git/xm-nvr-bridge/security/policy).
