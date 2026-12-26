# Settings catalogue

What a recorder with `V4.03.R11` firmware and its Wi-Fi cameras answered. Names and formats come from
reading a real system; *exposed* means that the bridge uses the setting.

## Two places for the same name

The recorder keeps its own settings and forwards some requests to the cameras. The name decides who
answers:

| Name sent in message 1042 | Who answers |
|---|---|
| `Detect` | the recorder, every channel in one object |
| `Detect.MotionDetect.[0]` | the recorder, first channel |
| `bypass@Camera.WhiteLight.[0]` | the camera of the first channel |

This matters when a setting seems to be missing. `Camera.WhiteLight` without a channel gives error
607, *configuration not found*; with `bypass@` and a channel it works. To write, send the same name in
message 1040, with the complete object as value.

A disconnected camera can still return values: they are probably the last ones known to the recorder.

## On the camera

| Setting | Content | Exposed |
|---|---|---|
| `Camera.WhiteLight` | `WorkMode`, `Brightness`, schedule, duration after motion | mode and brightness |
| `Detect.DetectTrack` | the camera follows people: `Enable`, `Sensitivity` 0–2, `ReturnTime` in seconds | first two |
| `Detect.HumanDetection` | `Enable`, `Sensitivity` 0–2, lines and areas, `ObjectType` | first two |
| `Camera.Param` | flip, mirror, day and night mode, exposure, gain | no |
| `Camera.ParamEx` | wide dynamic range, day and night schedule, rotation | no |
| `Camera.ClearFog` | `enable`, `level` | no |
| `Simplify.Encode` | codec, resolution, frame rate, bit rate and audio of both streams | no |
| `AVEnc.VideoColor` | brightness, contrast, saturation, sharpness | no |
| `AVEnc.VideoWidget` | date and title over the picture, privacy masks | no |
| `fVideo.Volume`, `fVideo.VolumeIn` | loudspeaker and microphone | no |
| `Ability.VoiceTipType` | list of voice messages the camera can play | no |
| `General.AutoMaintain` | weekly restart of the camera, separate from the one of the recorder | no |
| `NetWork.Wifi` | network name **and password in clear text** | never |

Values of `WorkMode`: `Close`, `KeepOpen`, `Auto`, `Timing`, `Intelligent` (on when something moves);
some models add `Atmosphere` and `Glint`. The names of the modes and
of the sensitivity levels were checked against
[icsee-ptz](https://github.com/dbuezas/icsee-ptz), an integration for single cameras.

## On the recorder

| Setting | Content | Exposed |
|---|---|---|
| `Detect` | motion, face, tampering and video loss, for each channel | yes |
| `NetWork.ChnStatus` | connection and resolution of each channel | yes |
| `NetWork.Nat` | cloud access (P2P) | read only |
| `General.AutoMaintain` | weekly restart | read only |
| `Record` | recording schedule and seconds recorded before an event | no |
| `Uart.PTZControlCmd` | `MirrorOperation`, `FlipOperation`: inverted PTZ directions | no |
| `NetWork.RemoteDeviceV3` | address and account of each camera | never |
| `WIFINVR` | radio channel and pairing of the Wi-Fi cameras | no |
| `NetWork.NetEmail`, `NetWork.NetFTP` | alarm by mail and upload, with their accounts | never |
| `General.AutoLogin` | account used by the local screen, **with its password** | never |

*Never* marks settings that contain credentials. Any account allowed to read the configuration can
see them: one more reason to give the bridge an account with few rights.

## Asked for, but missing

Error 607 or 107 on this system: `Detect.PIRDetect`, `Camera.FishEye`, `AVEnc.VoiceEncode`,
`Uart.PTZPreset`, `Uart.PTZTour`, `Alarm.AlarmSound`, `General.OneKeyMaskVideo`,
`NetWork.OnlineUpgrade` of the camera. Other models have them. `SystemFunction`, in message 1360,
lists what a recorder claims to support.
