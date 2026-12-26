# Development

[Architecture](architecture.md) explains how the code is organised.
[CONTRIBUTING](https://github.com/fran33git/xm-nvr-bridge/blob/main/CONTRIBUTING.md) has the short
version of this page.

## Environment

Python 3.12 or later and FFmpeg are required.

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -r tests/requirements.txt -r xm-nvr-bridge/requirements.txt
pre-commit install
pytest && mypy
```

To run the bridge without a container, `mediamtx` must be in the `PATH`:

```sh
cd xm-nvr-bridge
export NVR_HOST=192.0.2.10 NVR_USERNAME=viewer CAMERAS=garden:1:sub
read -rs NVR_PASSWORD && export NVR_PASSWORD
python -m xm_nvr_bridge
```

## Tests

| Level | Command | Needs |
|---|---|---|
| unit | `pytest` | nothing: `tests/fake_nvr.py` simulates the recorder |
| integration | `cd tests/integration && pytest` | a separate environment, see below |
| image | `tests/smoke.sh IMAGE` | Docker; checks a real video from the simulator to RTSP |
| documentation | `mkdocs build --strict` | `docs/requirements.txt` |

The integration is tested inside a real Home Assistant, connected to the real bridge and to the
simulated recorder. Home Assistant needs Python 3.14 and many packages, so keep it apart:

```sh
python3.14 -m venv .venv-ha
.venv-ha/bin/pip install -r tests/integration/requirements.txt
cd tests/integration && ../../.venv-ha/bin/pytest
```

The simulator only knows what was seen on real devices. When a recorder behaves differently, first
teach the simulator that behaviour, then change the bridge.

### On a real recorder

- Use a dedicated account, and stop at the first refused login.
- Read a setting before writing it, restore it, then compare the whole object with the first copy.
- Try movements on a camera you can see, for at least 0.5 seconds: shorter ones may not stop.
- Do not try reboot, clock or firmware commands on a recorder you cannot reach physically.

## Expose another camera setting

Add one entry to `SETTINGS` in `settings.py`:

```python
"mirror": Setting("mirror", "Camera.Param", ("PictureMirror",), "mdi:flip-horizontal"),
```

This is enough for `/api/settings`, for the MQTT topics and for the MQTT entity. For the integration,
also add the key to `switch.py`, `select.py` or `number.py`, and its name to the translations.

| Declared | Entity | Values |
|---|---|---|
| `options` | select | names of our choice, mapped to the values of the camera |
| `limits` | number | whole numbers in the range |
| neither | switch | on or off |

The example does not work as it is: `PictureMirror` holds text such as `"0x00000001"`, so it needs
`options`. Always look at the real value first. The [settings catalogue](settings-catalogue.md)
lists candidates. Then add the setting to the table in [HTTP API](api.md#camera-settings) and test it
on a real camera.

## Expose something else

1. Add the message to `DvripClient` in `dvrip.py`, and to the simulator.
2. Add the operation to `Api`, with validation, and its route to `Handler`.
3. Publish the state in `controls.py`. Describe the entity in `discovery.py` for MQTT and in the
   integration.
4. Anything that changes the NVR belongs behind `mqtt_controls`.

## Continuous integration

`ci.yml` runs the checks, the tests on three Python versions, the image on both architectures and the
documentation. `security.yml` looks for secrets, vulnerable dependencies and vulnerable packages in
the image. `release.yml` publishes the image when a `v*` tag is pushed. Actions are pinned by commit
and updated by Dependabot.
