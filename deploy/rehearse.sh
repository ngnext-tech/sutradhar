#!/bin/sh
# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# deploy/rehearse.sh: apply this checkout's migrations to a copy of the installation's real data, somewhere they can
# do no harm, before a switch applies them for real.
#
#   sh deploy/rehearse.sh [--dump FILE] [--python PYTHON]
#
# It restores the newest nightly dump (deploy/nightly.sh makes them; --dump names another) into a PostgreSQL of its
# own (deploy/testpg.sh), with the installation's logins and groups as the cluster beside it has them (without their
# passwords), applies the migrations of the checkout it stands in (`python -m sutradhar_db init`), says which it
# applied and how many tickets, events and messages there were before and after, and throws the copy away. A
# migration that fails, or that changes how many tickets, events or messages there are, fails the rehearsal.
# The installation's own database is only read, for the logins. deploy/prove.sh runs this by itself when the commit
# brings a migration the installation does not have, and puts the result in the pass record the switch reads.
#
# Environment: NG_NEXT_SUTRADHAR_BACKUPS (default <NG_NEXT_SUTRADHAR_HOME or ~/sutradhar>/backups/nightly): where the
# nightly dumps are; NG_NEXT_SUTRADHAR_ADMIN_PSQL (default "sudo -n -u postgres psql"): the installation's
# administrative psql, whose pg_dumpall beside it gives the logins. The copy holds real data while it stands: it is
# in a folder only this user reads, and it is removed when the script ends, however it ends.
set -eu
HERE=$(cd "$(dirname "$0")/.." && pwd)
DUMP="" PY=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dump) DUMP="${2:-}"; shift 2 ;;
    --python) PY="${2:-}"; shift 2 ;;
    *) echo "usage: rehearse.sh [--dump FILE] [--python PYTHON]" >&2; exit 2 ;;
  esac
done
say() { echo "rehearse: $*"; }
HOME_DIR="${NG_NEXT_SUTRADHAR_HOME:-$HOME/sutradhar}"
DUMPS="${NG_NEXT_SUTRADHAR_BACKUPS:-$HOME_DIR/backups/nightly}"
[ -n "$DUMP" ] || DUMP=$(ls -1t "$DUMPS"/sutradhar-*.dump 2> /dev/null | head -n 1)
[ -n "$DUMP" ] && [ -r "$DUMP" ] || { echo "rehearse: no nightly dump to rehearse on in $DUMPS (deploy/nightly.sh makes one; --dump names another)" >&2; exit 3; }
if [ -z "$PY" ]; then
  if [ -x "$HOME_DIR/venv/bin/python" ]; then PY="$HOME_DIR/venv/bin/python"; else PY=python3; fi
fi
tool() { printf '%s' "$1" | sed "s/psql /$2 /; s/psql\$/$2/"; }      # the same command, for another program of PostgreSQL
THEIR_PSQL="${NG_NEXT_SUTRADHAR_ADMIN_PSQL:-sudo -n -u postgres psql}"
THEIR_DUMPALL=$(tool "$THEIR_PSQL" pg_dumpall)

cd "$HERE"
umask 077
unset PGHOST PGPORT PGUSER PGPASSWORD PGDATABASE PGSERVICE PGSERVICEFILE PGPASSFILE PGOPTIONS PGSSLMODE 2> /dev/null || true
MADE=$(sh deploy/testpg.sh start) || { echo "rehearse: the PostgreSQL of the rehearsal's own did not start; nothing was restored" >&2; exit 4; }
eval "$MADE"
PG="$NG_NEXT_SUTRADHAR_TEST_PG"
[ -n "$PG" ] && [ -f "$PG/made-by-testpg" ] || { echo "rehearse: the PostgreSQL of the rehearsal's own did not start; nothing was restored" >&2; exit 4; }
trap 'sh "$HERE/deploy/testpg.sh" stop "$PG" > /dev/null 2>&1 || true' EXIT
trap 'exit 130' INT TERM
OURS="$NG_NEXT_SUTRADHAR_ADMIN_PSQL"
RESTORE=$(tool "$OURS" pg_restore)
DB=sutradhar_rehearsal

# the logins and groups the dump's tables and grants name; never their passwords
(cd / && $THEIR_DUMPALL --globals-only --no-role-passwords) > "$PG/globals.sql" 2> "$PG/globals.err" \
  || { cat "$PG/globals.err" >&2; echo "rehearse: the installation's logins could not be read ($THEIR_DUMPALL)" >&2; exit 4; }
$OURS -X -q -d postgres -f "$PG/globals.sql" > "$PG/globals.log" 2>&1 || true      # (the administrator is there already)
$OURS -X -q -v ON_ERROR_STOP=1 -d postgres -c "create database $DB encoding 'UTF8' template template0"
$RESTORE --exit-on-error -d "$DB" "$DUMP" > "$PG/restore.log" 2>&1 \
  || { tail -n 20 "$PG/restore.log" >&2; echo "rehearse: $(basename "$DUMP") could not be restored" >&2; exit 5; }
ask() { $OURS -X -At -v ON_ERROR_STOP=1 -d "$DB" -c "$1"; }
COUNTS="select (select count(*) from sutradhar.tickets) || ' tickets, ' || (select count(*) from sutradhar.events) || ' events, ' || (select count(*) from sutradhar.messages) || ' messages'"
HAD=$(ask 'select version from sutradhar.schema_migrations order by version')
BEFORE=$(ask "$COUNTS")
NG_NEXT_SUTRADHAR_DB="$DB" "$PY" -m sutradhar_db init > "$PG/init.log" 2>&1 \
  || { tail -n 30 "$PG/init.log" >&2; echo "rehearse: FAILED: a migration of this checkout does not apply to $(basename "$DUMP")" >&2; exit 6; }
NOW=$(ask 'select version from sutradhar.schema_migrations order by version')
AFTER=$(ask "$COUNTS")
NEW=$(printf '%s\n' "$NOW" | while IFS= read -r v; do
        [ -n "$v" ] || continue
        printf '%s\n' "$HAD" | grep -q -x -F -e "$v" || printf '%s ' "$v"
      done)
say "rehearsed on: $(basename "$DUMP")"
say "migrations applied: ${NEW% }"
say "before: $BEFORE"
say "after:  $AFTER"
[ "$BEFORE" = "$AFTER" ] || { echo "rehearse: FAILED: the migrations changed how many tickets, events or messages there are" >&2; exit 7; }
say "the copy is thrown away"
