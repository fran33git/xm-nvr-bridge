# Security

XiongMai devices have a long history of serious vulnerabilities, and their protocol does not encrypt
video or commands. The bridge cannot change that, so:

- never expose the NVR to the Internet, and preferably keep it on its own network, reachable only by
  the bridge;
- create a dedicated account on the NVR, with viewing rights only. Reboot, clock, PTZ and
  detection settings need more rights: grant them only if you use those commands;
- consider disabling the cloud (P2P) access of the NVR if you do not use the XMEye app.

## Known firmware vulnerabilities

- **[CVE-2024-3765](https://www.cve.org/CVERecord?id=CVE-2024-3765)** is an authentication bypass on DVRIP (`TCP 34567`) used by an active 2026 campaign to install proxy software and a remote-code-execution stager. Isolate the recorder and do not expose the port to the Internet or untrusted networks.
- **[CVE-2026-34005](https://www.cve.org/CVERecord?id=CVE-2026-34005)** is authenticated root command injection through `NetWork.NetCommon.HostName`, confirmed by firmware analysis on `AHB7008T-MH-V2` and `NBD7024H-P` with the listed V4.03.R11 builds. The bridge does not write this setting; use a dedicated minimal-rights account.

Read the [Deepfield report on the 2026 campaign](https://github.com/deepfield/public-research/blob/main/reports/2026-03-19-xiongmai-packetsdk-ipidea.md) and the [researcher note for CVE-2026-34005](https://uky007.github.io/CVE-2026-34005/). The confirmation of CVE-2026-34005 is limited to the models and builds listed there.

Configuration access needs care too. The `NetConfig` right can reveal service credentials and redirect NVR connections, and account-list password hashes are reusable for login. Treat configuration replies and account lists as secrets. The [OpenIPC `xmupdates` catalogue](https://github.com/OpenIPC/xmupdates) can help research available vendor firmware; check the exact device model and build before considering an update.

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
