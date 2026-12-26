# Troubleshooting

Set `log_level` to `debug` for more detail.

**The NVR refused the login**
:   Check username and password. These recorders lock the account after a few failures, so the bridge
    waits 5 minutes before trying again, then longer. Restart the bridge after correcting the
    credentials. If the answer is still `locked out`, restart the NVR.

**No video from this channel**
:   The NVR accepts the request but sends nothing, which usually means the camera is disconnected.
    `/api/info` shows the status reported by the NVR: `NoConnect` is a camera that does not answer,
    `NoConfig` an unused channel.

**Cannot connect**
:   The bridge must reach TCP port 34567 of the NVR. Check the firewall if the cameras are on their
    own VLAN.

**Black picture in the browser, but VLC works**
:   The browser does not support H.265. Enable `transcode`, preferably with `stream: sub`.

**The picture freezes for a moment**
:   Under load the NVR silently drops part of the video. The bridge skips to the next complete
    picture instead of showing a corrupted one. Fewer simultaneous main streams help.

**"H.265+" or "Smart" encoding**
:   Some recorders stop sending video with these modes. Choose plain H.265 or H.264 on the NVR.

**A camera moves by itself**
:   It may be following people: check `tracking` in `GET /api/settings?cam=…`. After
    `ReturnTime` (300 seconds by default) it goes back to its resting position. Turn tracking off if you
    move the camera with the PTZ buttons and want it to stay there.

**A camera shows video but records nothing**
:   With recording on motion, the camera must detect something. Check `person_detection`, the motion
    sensitivity, and above all what the camera is pointing at.

**No motion events**
:   Check that motion detection is enabled for the channel, on the NVR or with `GET /api/motion`.
