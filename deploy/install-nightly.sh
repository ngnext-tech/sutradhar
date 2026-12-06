#!/bin/sh
# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

# Install the nightly dump and export on the server. Run there from the repo root. Safe to repeat.
set -e
PY="$HOME/sutradhar/venv/bin/python"
$PY -m sutradhar_db writer-add export --kind script | sed "s/key [0-9a-f]*/key (hidden)/"
sed -e "s|SERVICE_USER|$(id -un)|g" -e "s|SERVICE_HOME|$HOME|g" deploy/sutradhar-nightly.service \
  | sudo tee /etc/systemd/system/sutradhar-nightly.service >/dev/null
sudo cp deploy/sutradhar-nightly.timer /etc/systemd/system/sutradhar-nightly.timer
sudo systemctl daemon-reload
sudo systemctl enable -q --now sutradhar-nightly.timer
sudo systemctl start sutradhar-nightly.service        # runs the job once and waits for it; fails here if the job fails
NEWEST=$(ls -1 "$HOME/sutradhar/backups/nightly"/sutradhar-*.dump 2>/dev/null | sort | tail -n 1)
[ -n "$NEWEST" ] || { echo "the first run left no dump: journalctl -u sutradhar-nightly" >&2; exit 1; }
echo "nightly done once: $(basename "$NEWEST"); the timer follows this machine's own clock:"
systemctl list-timers sutradhar-nightly.timer --no-pager | sed -n 2p
