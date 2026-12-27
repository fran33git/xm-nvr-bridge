# Protocol notes

Notes on DVRIP, also called *Sofia* or *NetSurveillance*, as observed on a recorder with `V4.03.R11`
firmware. Other firmware may differ.

## Messages

Each message on TCP port 34567 has a 20-byte little-endian header, followed by the payload:

| Offset | Size | Field |
|---|---|---|
| 0 | 1 | `0xFF` |
| 1 | 1 | version: 0 in requests, 1 in replies |
| 2 | 2 | reserved |
| 4 | 4 | session |
| 8 | 4 | sequence number |
| 12 | 1 | channel for by-time playback; total packet count in multi-packet replies |
| 13 | 1 | current packet number in multi-packet replies |
| 14 | 2 | message type |
| 16 | 4 | payload length |

Commands and replies are JSON, terminated by `\n\0`. The type of a reply is the type of its request
plus one. `Ret` is 100 on success. `Ret` 100 acknowledges a write but does not prove persistence;
for motion and camera-setting writes, the bridge polls only the requested leaves for up to 5 seconds.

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
| 1444, 1445 | `OPFileQuery`: per-minute recording map and its binary reply |
| 1446, 1447 | `OPSCalendar`: days with recordings and a day bitmask |
| 2038, 2039, 2140 | `OPBreviaryPic`: native recording thumbnails and picture data |
| 1450, 1452 | reboot or set the clock, read the clock |
| 1500, 1504 | subscribe to alarms, alarm |
| 1560 | `OPSNAP`: JPEG snapshot |

Channels start from 0, while the menu of the NVR and the RTSP addresses start from 1.

For both by-name and by-time downloads, `1424` claims `OPPlayBack`, `1420` sends `DownloadStart`,
and `1426` carries the data. By-time mode selects `StartTime` and `EndTime` and continues across
file boundaries. Header byte 12 carries the zero-based channel in the claim and every control
message. A zero-length `1426` packet ends the download.

A `1444` recording-map query selects zero-based channels 0 through 63 with one bit in a 64-bit
mask split across `HighChannel` and `LowChannel`. Channels 0 through 31 set the low word and
channels 32 through 63 set the high word; the other word is zero. Indexes outside this range are
rejected before sending a query. A binary `1445` reply contains two 32-bit values (channel count
and channel), then 720 bytes: 1440 four-bit values, low nibble first. Bit 0 marks a recorded minute
and bit 1 marks motion. An empty reply means no recordings and is treated as 1440 zero values.
Some firmware appends one NUL byte to this binary reply; the bridge accepts that single zero byte
but rejects nonzero padding and all other lengths.

A `1446` calendar query returns a `1447` `Mask`, with bit 0 representing the first day of the month.
Calendar channels are zero-based on some recorders and one-based on others, where channel 0 is the
union of all of them. Nothing in the reply tells the two apart, so the bridge reads both candidate
channels. If they differ, it lists the recordings of the first day on which they disagree, with
`1440`, which is always zero-based, and keeps the calendar that agrees with the list.

A legacy `2038` thumbnail request returns picture data in `2039` packets, ending with an empty
packet. The concatenated payloads use the recording frame container below, and the JPEG is validated
before it is returned. A modern reply instead acknowledges the request with JSON `2039` (`Ret` 100
and `JpgNum` 1), then sends one complete JPEG frame in `2140`; this form needs no empty terminator.
Native thumbnail support is intermittent on some firmware: one modern request can succeed and later
requests receive no thumbnail reply within 30 seconds while other NVR operations remain responsive.
A JSON `Ret 109` reply is an empty thumbnail search: the recorder has no native image for that
recording.

## Video

Frames are split into packets of at most 32 KiB. A frame always starts at the beginning of a packet:

| Start | Content | Header |
|---|---|---|
| `00 00 01 FC` | key frame | 16 bytes: codec, frame rate, width/8, height/8, time, length (4 bytes) |
| `00 00 01 FD` | other frame | 8 bytes: length (4 bytes) |
| `00 00 01 FA` | audio | 8 bytes: codec, sample rate, length (2 bytes) |
| `00 00 01 F9` | information | 8 bytes: length in the last 2 bytes |

The key-frame timestamp is a packed 32-bit value at offset 8: bits 26 and above hold year minus
2000, then month at bit 22, day at 17, hour at 12, minute at 6 and second at 0. Other frames carry
no timestamp and inherit the most recent key-frame time.

A recording has the same frames, but its packets split them at any point, and it ends with some `FF`
bytes. The download runs at about 0.8 MB per second. If no new packet starts for 60 seconds, the
download fails.

For a requested time interval, the bridge keeps complete groups of pictures (GOPs). It discards
frames until a key frame, which can be the latest one at or before the requested start, and stops
at the first key frame whose timestamp is at or after the exclusive end. The resulting MP4 can
therefore begin before the requested start and always ends on a GOP boundary.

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
- [xmeye-nvr-tools](https://github.com/Noneawe/xmeye-nvr-tools), recorder tools and protocol notes
- [xiongmai-cam-api](https://github.com/janglapuk/xiongmai-cam-api), a simple camera API
- [openxiongmai](https://github.com/OpenIPC/openxiongmai), an open-source camera-SoC SDK reference
