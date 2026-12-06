#!/bin/sh
# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

# Install or update the runner service on the server. Run there, from the repo root,
# as the user whose CLI logins the runner should use. Needs sudo. Safe to repeat.
#
# usage: sh deploy/install-runner.sh [NAME] [--url CONSOLE_ADDRESS]
#   NAME    the runner's name; it starts with runner-. Default: runner-home.
#   --url   where this runner reaches the console. Default: what the console installed on this
#           machine listens on (deploy/install-console.sh), else http://127.0.0.1:8747.
set -e
NAME=""; URL=""
while [ $# -gt 0 ]; do
  case "$1" in
    --url) URL="$2"; shift 2 ;;
    -h|--help) sed -n '8,11p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "unknown argument: $1 (see --help)" >&2; exit 2 ;;
    *) NAME="$1"; shift ;;
  esac
done
NAME="${NAME:-runner-home}"
case "$NAME" in runner-*) ;; *) echo "a runner's name starts with runner-" >&2; exit 2 ;; esac
if [ -z "$URL" ]; then
  CU=/etc/systemd/system/sutradhar-console.service
  H=""; P=""
  if [ -f "$CU" ]; then
    H=$(sed -n 's/^ExecStart=.* --host \([^ ]*\).*/\1/p' "$CU")
    P=$(sed -n 's/^ExecStart=.* --port \([0-9]*\).*/\1/p' "$CU")
  fi
  case "$H" in ''|0.0.0.0) H=127.0.0.1 ;; esac
  URL="http://$H:${P:-8747}"
fi
PY="$HOME/sutradhar/venv/bin/python"
PUB=$($PY -m sutradhar_db key-new "$NAME" | sed -n 's/^public key: //p')
$PY -m sutradhar_db writer-add "$NAME" --kind script --pubkey "$PUB"
sed -e "s|SERVICE_USER|$(id -un)|g" -e "s|SERVICE_HOME|$HOME|g" -e "s|RUNNER_NAME|$NAME|g" -e "s|CONSOLE_URL|$URL|g" \
  deploy/sutradhar-runner.service | sudo tee /etc/systemd/system/sutradhar-runner.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable -q sutradhar-runner
sudo systemctl restart sutradhar-runner
sleep 2
systemctl is-active sutradhar-runner
echo "runner $NAME: reaches the console at $URL"
