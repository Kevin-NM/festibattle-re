#!/bin/sh
# Run the Guest-only game server on a Linux host without root (a seedbox),
# reachable over Tailscale in userspace mode.
#
#   deploy/seedbox/festi.sh setup       install the Python packages for this user
#   deploy/seedbox/festi.sh tailscale   start Tailscale (first time: prints a login link)
#   deploy/seedbox/festi.sh start       start Tailscale (if installed), the server and,
#                                       with DASHBOARD_PORT set, the Dashboard
#   deploy/seedbox/festi.sh stop        stop them
#   deploy/seedbox/festi.sh status      show what runs, the address and ports for Guest RE
#
# Settings: optional file festi.env next to this script (see festi.env.example).
# Nothing outside this project folder is changed, except Python packages
# installed with pip --user.
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
RUN="$ROOT/run"
TS="$ROOT/tailscale"
SOCKET="$TS/tailscaled.sock"

HTTPS_PORT=34445          # Japanese; Traditional Chinese uses the next port
PRIZM_PORT=37888
ARTWORK_PORT=34480
PRIZM_CERT=server/certs/prizm_guest.crt
TS_HOSTNAME=festibattle
DASHBOARD_PORT=           # empty: no Dashboard; it needs dashboard_password
[ -f "$HERE/festi.env" ] && . "$HERE/festi.env"

mkdir -p "$RUN"

running() {
    [ -f "$RUN/$1.pid" ] && kill -0 "$(cat "$RUN/$1.pid")" 2>/dev/null
}

stop_one() {
    if running "$1"; then
        kill "$(cat "$RUN/$1.pid")" && echo "stopped $1"
    fi
    rm -f "$RUN/$1.pid"
}

tailscale_ip() {
    [ -x "$TS/tailscale" ] || return 1
    "$TS/tailscale" --socket="$SOCKET" ip -4 2>/dev/null | head -1
}

start_tailscaled() {
    [ -x "$TS/tailscaled" ] || return 0
    running tailscaled && return 0
    # Userspace networking needs no root; it relays incoming connections to 127.0.0.1.
    nohup "$TS/tailscaled" --tun=userspace-networking --state="$TS/tailscaled.state" \
        --socket="$SOCKET" --port=0 >"$RUN/tailscaled.log" 2>&1 &
    echo $! >"$RUN/tailscaled.pid"
    sleep 3
}

start_dashboard() {
    [ -n "$DASHBOARD_PORT" ] || return 0
    running dashboard && return 0
    # Tailscale relays every port to 127.0.0.1, and other users of a shared
    # host reach 127.0.0.1 too: never run the Dashboard without its password.
    if ! (cd "$ROOT/server" && python3 -c "import local_settings, sys; sys.exit(not local_settings.DASHBOARD_PASSWORD)"); then
        echo "Dashboard not started: set dashboard_password in server/settings.local.json first." >&2
        return 0
    fi
    # Background only python itself: its PID goes to the pid file, and no
    # shell is left holding this terminal (or an ssh session) open.
    (cd "$ROOT/server" || exit 1
     nohup python3 -u savedata_server.py "$DASHBOARD_PORT" </dev/null >"$RUN/dashboard.log" 2>&1 &
     echo $! >"$RUN/dashboard.pid")
    sleep 2
    if running dashboard; then
        echo "dashboard started on port $DASHBOARD_PORT"
    else
        echo "dashboard stopped right away; see $RUN/dashboard.log" >&2
    fi
}

case "${1:-}" in
setup)
    python3 -m pip install --user --upgrade msgpack UnityPy
    python3 -c "import msgpack, UnityPy; print('Python packages ready')"
    ;;
tailscale)
    if [ ! -x "$TS/tailscaled" ]; then
        echo "Tailscale is not installed in $TS. See deploy/seedbox/README.md." >&2
        exit 1
    fi
    start_tailscaled
    "$TS/tailscale" --socket="$SOCKET" up --hostname="$TS_HOSTNAME"
    echo "Tailscale address: $(tailscale_ip)"
    ;;
start)
    start_tailscaled
    start_dashboard
    if running server; then
        echo "server already running"
        exit 0
    fi
    ADDRESS=${GUEST_HOST:-$(tailscale_ip || true)}
    if [ -z "$ADDRESS" ]; then
        echo "No Tailscale address yet: run '$0 tailscale' first, or set GUEST_HOST in festi.env." >&2
        exit 1
    fi
    cd "$ROOT"
    nohup python3 -u lobby/lan_room_server.py --standalone --guest-host "$ADDRESS" --bind-host 127.0.0.1 \
        --guest-https "$HTTPS_PORT" --guest-prizm "$PRIZM_PORT" --guest-artwork-port "$ARTWORK_PORT" \
        --guest-prizm-cert "$PRIZM_CERT" >"$RUN/server.log" 2>&1 &
    echo $! >"$RUN/server.pid"
    sleep 5
    if running server; then
        echo "server started: Guest RE address $ADDRESS, port $HTTPS_PORT"
    else
        echo "server stopped right away; last lines of $RUN/server.log:" >&2
        tail -n 20 "$RUN/server.log" >&2
        exit 1
    fi
    ;;
stop)
    stop_one dashboard
    stop_one server
    stop_one tailscaled
    ;;
status)
    for name in tailscaled server dashboard; do
        if running "$name"; then echo "$name: running"; else echo "$name: stopped"; fi
    done
    echo "Guest RE address: $(tailscale_ip || echo '?'), port: $HTTPS_PORT"
    if [ -n "$DASHBOARD_PORT" ]; then
        echo "Dashboard: http://$(tailscale_ip || echo '?'):$DASHBOARD_PORT/"
    fi
    ;;
*)
    sed -n '2,15p' "$0"
    exit 2
    ;;
esac
