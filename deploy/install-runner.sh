#!/bin/sh
# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

# Install or update the runner service on the server. Run there, from the repo root,
# as the user whose CLI logins the runner should use. Needs sudo. Safe to repeat.
set -e
NAME="${1:-runner-home}"
PY="$HOME/sutradhar/venv/bin/python"
PUB=$($PY -m sutradhar_db key-new "$NAME" | sed -n 's/^public key: //p')
$PY -m sutradhar_db writer-add "$NAME" --kind script --pubkey "$PUB"
sed -e "s|SERVICE_USER|$(id -un)|g" -e "s|SERVICE_HOME|$HOME|g" -e "s|RUNNER_NAME|$NAME|g" \
  deploy/sutradhar-runner.service | sudo tee /etc/systemd/system/sutradhar-runner.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable -q sutradhar-runner
sudo systemctl restart sutradhar-runner
sleep 2
systemctl is-active sutradhar-runner
