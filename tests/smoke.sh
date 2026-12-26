#!/usr/bin/env bash
# End-to-end test of a container image against the NVR simulator.
# Usage: tests/smoke.sh IMAGE
set -euo pipefail

image=${1:?usage: tests/smoke.sh IMAGE}
tests=$(cd "$(dirname "$0")" && pwd)
id="xm-smoke-$$"

cleanup() {
    status=$?
    if [ "$status" -ne 0 ]; then
        docker logs "$id-bridge" 2>&1 | tail -50 || true
    fi
    docker rm -f -v "$id-bridge" "$id-nvr" >/dev/null 2>&1 || true
    docker network rm "$id" >/dev/null 2>&1 || true
    exit "$status"
}
trap cleanup EXIT

retry() {
    for _ in $(seq 20); do
        if "$@"; then return 0; fi
        sleep 1
    done
    echo "FAILED: $*" >&2
    return 1
}

client() { docker run --rm --network "$id" "$image" "$@"; }

codec() {
    [ "$(client ffprobe -v error -rtsp_transport tcp -show_entries stream=codec_name \
        -of csv=p=0 "rtsp://viewer:secret@$id-bridge:8554/$1" 2>/dev/null)" = h264 ]
}

docker network create "$id" >/dev/null
docker run -d --name "$id-nvr" --network "$id" -v "$tests/fake_nvr.py:/fake_nvr.py:ro" \
    "$image" python3 /fake_nvr.py >/dev/null
# The same restrictions as compose.yaml.
docker run -d --name "$id-bridge" --network "$id" \
    --user 65534:65534 --read-only --tmpfs /tmp --cap-drop ALL \
    --security-opt no-new-privileges:true \
    -e NVR_HOST="$id-nvr" -e NVR_USERNAME=user -e NVR_PASSWORD=test \
    -e CAMERAS=plain:1,converted:2:sub:h264 \
    -e RTSP_USERNAME=viewer -e RTSP_PASSWORD=secret -e API_TOKEN=token \
    "$image" >/dev/null

echo "streams"
retry codec plain
retry codec converted

echo "authentication"
if client ffprobe -v error -rtsp_transport tcp "rtsp://$id-bridge:8554/plain" 2>/dev/null; then
    echo "FAILED: the stream is readable without a password" >&2
    exit 1
fi
if client wget -q -O /dev/null "http://$id-bridge:8099/api/info" 2>/dev/null; then
    echo "FAILED: the API is readable without a token" >&2
    exit 1
fi

echo "API"
info=$(client wget -q -O - --header "X-API-Token: token" "http://$id-bridge:8099/api/info")
grep -q '"streaming": true' <<<"$info"

echo "clean shutdown"
docker stop -t 20 "$id-bridge" >/dev/null
[ "$(docker inspect -f '{{.State.ExitCode}}' "$id-bridge")" = 0 ]

echo "Home Assistant options, starting as root"
docker rm "$id-bridge" >/dev/null
options='{"nvr_host":"'"$id-nvr"'","nvr_username":"user","nvr_password":"test",
"rtsp_username":"viewer","rtsp_password":"secret","cameras":[]}'
docker create --name "$id-bridge" --network "$id" -v /data "$image" >/dev/null
work=$(mktemp -d)
printf '%s' "$options" >"$work/options.json"
chmod 600 "$work/options.json"
docker cp "$work/options.json" "$id-bridge:/data/options.json" >/dev/null
rm -r "$work"
docker start "$id-bridge" >/dev/null
retry codec d01 # found on the NVR
processes=$(docker exec "$id-bridge" ps -o user,args)
grep -q '^nobody .*xm_nvr_bridge' <<<"$processes"
if grep -q '^root .*xm_nvr_bridge' <<<"$processes"; then
    echo "FAILED: still running as root" >&2
    exit 1
fi
echo "OK"
