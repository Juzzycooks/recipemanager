#!/bin/sh
# Drop root privileges before running the app.
# PUID/PGID default to 99/100 (Unraid's nobody:users convention).
# Numeric IDs need no /etc/passwd entry, so nothing outside /app/data is written and the
# container can run with a read-only root filesystem.
set -e

PUID="${PUID:-99}"
PGID="${PGID:-100}"

case "$PUID$PGID" in
    *[!0-9]*|"") echo "PUID and PGID must be numeric (got PUID=$PUID PGID=$PGID)" >&2; exit 1 ;;
esac

if [ "$(id -u)" = "0" ]; then
    mkdir -p /app/data
    chown -R "$PUID:$PGID" /app/data
    # The app user has no home directory; keep anything that looks for one in the tmpfs
    export HOME=/tmp
    exec su-exec "$PUID:$PGID" "$@"
fi

exec "$@"
