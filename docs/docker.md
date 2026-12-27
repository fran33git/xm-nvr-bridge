# Docker

The same image runs on any Linux, Windows or macOS machine with Docker, on `amd64` and `arm64`.
Home Assistant is not required.

## Compose

`compose.yaml`:

```yaml
--8<-- "compose.yaml"
```

`.env`, next to it:

```ini
--8<-- ".env.example"
```

Then:

```sh
docker compose up -d
docker compose logs -f
```

Open `rtsp://<host>:8554/<camera>` in VLC, or add it to Frigate or any other program. Unless you list
them in `CAMERAS`, the cameras are called `d01`, `d02`… after their channel.

If you use Home Assistant in a container, set `API_TOKEN` and
[connect the integration](home-assistant.md#without-the-app).

## Secrets as files

`NVR_PASSWORD`, `RTSP_PASSWORD`, `API_TOKEN` and `MQTT_PASSWORD` can also be read from a file: add
`_FILE` to the name and give a path, as with Docker secrets.

## Image tags

| Tag | Meaning |
|---|---|
| `0.10.0` | exactly this version |
| `0.9` | latest compatible version |
| `latest` | latest version |

Images are signed with [Cosign](https://docs.sigstore.dev/cosign/) and carry a build attestation: both
prove that they were built by this repository. To verify them:

```sh
cosign verify ghcr.io/fran33git/xm-nvr-bridge:latest \
  --certificate-identity-regexp '^https://github.com/fran33git/xm-nvr-bridge/' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
gh attestation verify oci://ghcr.io/fran33git/xm-nvr-bridge:latest --owner fran33git
```
