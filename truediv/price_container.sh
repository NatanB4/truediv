#!/bin/sh
set -eu

volume=${RAILWAY_VOLUME_MOUNT_PATH:-/app/.cache/prices}
directory=${TRUEDIV_DATA_DIR:-$volume}
if [ "$(id -u)" = 0 ]; then
    # Railway mounts the volume as root after the image is built.
    volume=$(realpath -m -- "$volume")
    directory=$(realpath -m -- "$directory")
    # Restrict privileged ownership changes to the configured volume or the image's scratch directory.
    case "$directory/" in
        "$volume/"*)
            mkdir -p -- "$directory"
            chown -hR -- truediv:truediv "$directory"
            ;;
    esac
    exec setpriv --reuid=truediv --regid=truediv --init-groups --no-new-privs -- "$@"
fi

if ! mkdir -p -- "$directory" 2>/dev/null || [ ! -w "$directory" ]; then
    printf '%s\n' 'Price data directory is not writable. Use a writable directory or let the entrypoint run as root for volume ownership setup.' >&2
    exit 1
fi

exec "$@"
