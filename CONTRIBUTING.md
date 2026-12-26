# Contributing

Bug reports, compatibility reports and pull requests are welcome.

## Development

Python 3.12 or later, FFmpeg and [pre-commit](https://pre-commit.com) are required.

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -r tests/requirements.txt
pip install -r xm-nvr-bridge/requirements.txt
pre-commit install
pytest && mypy
```

No recorder is needed: `tests/fake_nvr.py` simulates one. The complete test of the image is:

```sh
docker build -t xm-nvr-bridge:test xm-nvr-bridge
tests/smoke.sh xm-nvr-bridge:test
```

Never commit credentials, serial numbers, addresses or pictures from a real device. Commit messages
follow [Conventional Commits](https://www.conventionalcommits.org).

## Releasing

Update the version in `xm-nvr-bridge/config.yaml`, `custom_components/xm_nvr_bridge/manifest.json`, `xm_nvr_bridge/__init__.py` and `CHANGELOG.md`,
then push a `vX.Y.Z` tag: the workflow tests, builds and publishes the image.
