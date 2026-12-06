#!/bin/sh
# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

# Install or update the console service on the server. Run there, from the repo root,
# as the user that owns the Sutradhar files. Needs sudo. Safe to repeat.
#
# usage: sh deploy/install-console.sh [--host ADDRESS] [--port NUMBER]
#   --host   the address the console listens on. First install: 127.0.0.1 (this machine only).
#            Give the server's own address on your private network, or 0.0.0.0 for every
#            interface, only if another machine must reach the console directly.
#   --port   first install: 8747.
# Run again without them, it keeps what the installed service already listens on.
set -e
UNIT=/etc/systemd/system/sutradhar-console.service
HOST=""; PORT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --host) HOST="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    -h|--help) sed -n '8,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown argument: $1 (see --help)" >&2; exit 2 ;;
  esac
done
if [ -f "$UNIT" ]; then
  [ -n "$HOST" ] || HOST=$(sed -n 's/^ExecStart=.* --host \([^ ]*\).*/\1/p' "$UNIT")
  [ -n "$PORT" ] || PORT=$(sed -n 's/^ExecStart=.* --port \([0-9]*\).*/\1/p' "$UNIT")
fi
HOST="${HOST:-127.0.0.1}"; PORT="${PORT:-8747}"
case "$PORT" in ''|*[!0-9]*) echo "--port takes a number" >&2; exit 2 ;; esac

PY="$HOME/sutradhar/venv/bin/python"
export NG_NEXT_SUTRADHAR_DATA="$HOME/sutradhar-data"
$PY -m sutradhar_db init
$PY -m sutradhar_db writer-add console --kind script --relay
# The owner's key signs only inside the console; it gets no database login of its own.
PUB=$($PY -m sutradhar_db key-new owner | sed -n 's/^public key: //p')
$PY -m sutradhar_db writer-add owner --kind owner --pubkey "$PUB"
mkdir -p "$NG_NEXT_SUTRADHAR_DATA/agents"
sed -e "s|SERVICE_USER|$(id -un)|g" -e "s|SERVICE_HOME|$HOME|g" -e "s|SERVICE_HOST|$HOST|g" -e "s|SERVICE_PORT|$PORT|g" \
  deploy/sutradhar-console.service | sudo tee "$UNIT" >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable -q sutradhar-console
sudo systemctl restart sutradhar-console
# On this machine the console is reached on the address it listens on; "every interface" includes this one.
LOCAL="$HOST"; [ "$HOST" = "0.0.0.0" ] && LOCAL=127.0.0.1
n=0
until $PY -c "import urllib.request,sys; urllib.request.urlopen('http://$LOCAL:$PORT/api/health', timeout=2)" 2>/dev/null || [ $n -ge 20 ]; do
  n=$((n+1)); sleep 0.5
done
systemctl is-active sutradhar-console
echo "console: listens on $HOST port $PORT; on this machine: http://$LOCAL:$PORT"
