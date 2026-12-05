#!/bin/sh
# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

# Install or update the console service on the server. Run there, from the repo root,
# as the user that owns the Sutradhar files. Needs sudo. Safe to repeat.
set -e
PY="$HOME/sutradhar/venv/bin/python"
export NG_NEXT_SUTRADHAR_DATA="$HOME/sutradhar-data"
$PY -m sutradhar_db init
$PY -m sutradhar_db writer-add console --kind script --relay
# The owner's key signs only inside the console; it gets no database login of its own.
PUB=$($PY -m sutradhar_db key-new owner | sed -n 's/^public key: //p')
$PY -m sutradhar_db writer-add owner --kind owner --pubkey "$PUB"
mkdir -p "$NG_NEXT_SUTRADHAR_DATA/agents"
sed -e "s|SERVICE_USER|$(id -un)|g" -e "s|SERVICE_HOME|$HOME|g" deploy/sutradhar-console.service   | sudo tee /etc/systemd/system/sutradhar-console.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable -q sutradhar-console
sudo systemctl restart sutradhar-console
sleep 2
systemctl is-active sutradhar-console
