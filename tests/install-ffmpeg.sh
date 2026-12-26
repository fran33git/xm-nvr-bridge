#!/bin/sh
# Used by the CI: the package mirror sometimes hangs, so give up early and try again.
for _ in 1 2 3; do
    if sudo timeout --kill-after=5 90 sh -c \
        'dpkg --configure -a && apt-get update && apt-get install -y --no-install-recommends ffmpeg'
    then
        exit 0
    fi
done
exit 1
