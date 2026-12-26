# Protocol notes

Notes on DVRIP, also called *Sofia* or *NetSurveillance*, as observed on a recorder with `V4.03.R11`
firmware. Other firmware may differ.

## Messages

Each message on TCP port 34567 has a 20-byte little-endian header, followed by the payload:

| Offset | Size | Field |
|---|---|---|
| 0 | 1 | `0xFF` |
| 1 | 1 | version: 0 in requests, 1 in replies |
| 4 | 4 | session |
| 8 | 4 | sequence number |
| 14 | 2 | message type |
| 16 | 4 | payload length |

Commands and replies are JSON, terminated by `\n\0`. The type of a reply is the type of its request
plus one. `Ret` is 100 on success.

| Type | Purpose |
|---|---|
| 1000 | login; the password is a non-reversible but weak digest, equivalent to the password itself |
| 1006 | keep-alive; the login reply gives the interval |
| 1020 | `SystemInfo`, `StorageInfo`, `WorkState` |
| 1040, 1042 | write and read settings, for example `Detect`, `NetWork.ChnStatus` |
| 1048 | `ChannelTitle` |
| 1400 | `OPPTZControl` |
| 1413, 1410, 1412 | live video: claim, start, data |
| 1360 | what the recorder supports, for example `SystemFunction` |
| 1442 | `OPLogQuery`: log, in pages; continue from the last `Position` plus one |
| 1440 | `OPFileQuery`: recordings, at most 64 per reply |
| 1424, 1420, 1426 | recordings: claim, start the download, data; an empty packet marks the end |
| 1450, 1452 | reboot or set the clock, read the clock |
| 1500, 1504 | subscribe to alarms, alarm |
| 1560 | `OPSNAP`: JPEG snapshot |

Channels start from 0, while the menu of the NVR and the RTSP addresses start from 1.

## Video

Frames are split into packets of at most 32 KiB. A frame always starts at the beginning of a packet:

| Start | Content | Header |
|---|---|---|
| `00 00 01 FC` | key frame | 16 bytes: codec, frame rate, width/8, height/8, time, length (4 bytes) |
| `00 00 01 FD` | other frame | 8 bytes: length (4 bytes) |
| `00 00 01 FA` | audio | 8 bytes: codec, sample rate, length (2 bytes) |
| `00 00 01 F9` | information | 8 bytes: length in the last 2 bytes |

A recording has the same frames, but its packets split them at any point, and it ends with some `FF`
bytes. The download runs at about 0.8 MB per second.

Things that are easy to get wrong:

- The codec is in the low nibble: 2 is H.264, 3 is H.265. Recent firmware sends `0x13` for H.265.
- The upper bits of the frame rate are flags: `0x4C` means 12 frames per second.
- Width and height divided by 8 do not fit in a byte on large pictures.
- Under load the device drops packets without leaving a gap in the sequence numbers. The only sign
  is a new frame starting before the previous one is complete.
- A PTZ stop sent less than about half a second after the start is acknowledged and ignored: the
  camera keeps turning. The bridge moves for at least 0.5 seconds and repeats the stop.
- `OPSNAP` can time out (code 108) on one channel and work on the others.
- Events have different names on each firmware: a person is `appEventHumanDetectAlarm` here.
- The reason of a recording is only in its file name: `[M]` motion, `[R]` regular.
- A reboot is cancelled if the connection is closed right after the acknowledgement.

The settings are described in the [settings catalogue](settings-catalogue.md).

## Further reading

- [python-dvr](https://github.com/OpenIPC/python-dvr), the reference used for this project
- [dvrip](https://github.com/alexshpilkin/dvrip), another implementation
