#!/bin/sh
# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

# Install or update the tunnel service on the server. Run there, from the repo root.
# Needs sudo. Safe to repeat. Before the first run, two files must be in place:
#   ~/.config/sutradhar/tunnel-token     the tunnel's token, mode 600 (from deploy/cf_access_setup.py)
#   ~/sutradhar-data/settings.json       with the "access" block the same script wrote
# To remove: sudo systemctl disable --now sutradhar-tunnel; delete the unit file and the token.
set -e
T="$HOME/.config/sutradhar/tunnel-token"
test -s "$T" || { echo "missing $T"; exit 1; }
chmod 600 "$T"
python3 -c "
import json, sys
try:
    a = json.load(open(sys.argv[1], encoding='utf-8')).get('access') or {}
except (OSError, ValueError, AttributeError) as e:
    sys.exit(f'{sys.argv[1]} cannot be read as it is ({e}): fix it first')
sys.exit(0 if all(a.get(k) for k in ('hostname', 'team', 'aud', 'email')) else 'settings.json has no complete access block: the console would refuse every request from the tunnel')
" "$HOME/sutradhar-data/settings.json"
sed -e "s|SERVICE_USER|$(id -un)|g" -e "s|SERVICE_HOME|$HOME|g" deploy/sutradhar-tunnel.service \
  | sudo tee /etc/systemd/system/sutradhar-tunnel.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable -q sutradhar-tunnel
sudo systemctl restart sutradhar-tunnel
sleep 8
systemctl is-active sutradhar-tunnel
journalctl -u sutradhar-tunnel --no-pager -n 40 | grep -cE "Registered tunnel connection" | sed 's/^/connections registered: /'
