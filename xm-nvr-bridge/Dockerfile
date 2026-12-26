FROM bluenviron/mediamtx:1.23.0@sha256:f4834aaaae8fc4ddd120c19e2355d970a3d261202a9050c4fa69e56c55ef8b4a AS mediamtx

FROM alpine:3.25@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e AS dependencies
# hadolint ignore=DL3018
RUN apk add --no-cache py3-pip
COPY requirements.txt /
RUN pip install --no-cache-dir --no-compile --require-hashes --target /dependencies -r /requirements.txt

FROM alpine:3.25@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e
# Alpine removes old package versions, so pinning them would break rebuilds.
# hadolint ignore=DL3018
RUN apk upgrade --no-cache && apk add --no-cache ffmpeg python3 tzdata

COPY --from=mediamtx /mediamtx /usr/local/bin/mediamtx
COPY --from=dependencies /dependencies /app
COPY licenses /licenses
COPY xm_nvr_bridge /app/xm_nvr_bridge

ENV PYTHONPATH=/app PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8554 8099

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s \
    CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8099/api/health"]

# Starts as root only to read the Home Assistant options, then switches to "nobody".
CMD ["python3", "-m", "xm_nvr_bridge"]
