#!/bin/sh
set -eu

if [ "$(id -u)" = 0 ]; then
    # Railway mounts the volume as root after the image is built.
    volume=$(realpath -m -- "${RAILWAY_VOLUME_MOUNT_PATH:-/app/.cache/prices}")
    directory=$(realpath -m -- "${TRUEDIV_DATA_DIR:-$volume}")
    # Restrict privileged ownership changes to the configured volume or the image's scratch directory.
    case "$directory/" in
        "$volume/"*)
            mkdir -p -- "$directory"
            chown -hR -- truediv:truediv "$directory"
            ;;
    esac
    exec setpriv --reuid=truediv --regid=truediv --init-groups --no-new-privs -- "$@"
fi

exec "$@"
