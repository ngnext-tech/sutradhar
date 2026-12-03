#!/bin/sh
# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

# Nightly on the server: one full dump of the database (14 kept), and every ticket
# written as a file into a local git repository as the readable copy.
set -e
PY="$HOME/sutradhar/venv/bin/python"
D="$HOME/sutradhar/backups/nightly"
E="$HOME/sutradhar/export"
mkdir -p "$D" && chmod 700 "$HOME/sutradhar/backups" "$D"
F="$D/sutradhar-$(date +%F).dump"
(cd / && sudo -n -u postgres pg_dump -Fc sutradhar) > "$F.tmp"
pg_restore --list "$F.tmp" > /dev/null          # a dump that cannot be read is not kept
mv "$F.tmp" "$F"
ls -1 "$D"/sutradhar-*.dump | sort | head -n -14 | while read -r old; do rm -- "$old"; done
[ -d "$E/.git" ] || { mkdir -p "$E" && chmod 700 "$E" && git init -q "$E"; }
cd "$HOME/sutradhar/app"
$PY -m sutradhar_db export "$E" --as export
echo "nightly done: $(basename "$F"), $(ls -1 "$D" | wc -l) dump(s) kept"
