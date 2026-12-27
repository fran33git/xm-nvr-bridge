#!/bin/sh
# Used by the CI. The package mirror of Ubuntu is sometimes too slow: take the
# programs from an image that contains nothing else.
set -eu
image=mwader/static-ffmpeg:8.0.1@sha256:252705ff88532fa338e7065c21792756552f8fe7c212f84bc503d3c340689594
container=$(docker create "$image")
for program in ffmpeg ffprobe; do
    sudo docker cp "$container:/$program" /usr/local/bin/
done
docker rm "$container" >/dev/null
ffmpeg -version | head -n 1
