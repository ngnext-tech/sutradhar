#!/bin/sh
# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# A PostgreSQL of its own for the tests: never the one a running installation uses.
#
# The suite makes and drops databases and logins. Logins are cluster-wide, and a test that stops half-way leaves both
# behind; run beside a live installation, that is the live cluster. This makes a cluster in a folder of its own, on a
# port of its own, and throws it away afterwards.
#
#   eval "$(deploy/testpg.sh start)"      # makes and starts it, and sets what the suite reads
#   python -m pytest -q tests
#   deploy/testpg.sh stop "$NG_NEXT_SUTRADHAR_TEST_PG"
#
# start prints, for eval:
#   NG_NEXT_SUTRADHAR_TEST_PG     the cluster's folder (give it to stop)
#   NG_NEXT_SUTRADHAR_ADMIN_PSQL  how the suite reaches the cluster as its administrator (its own socket, no sudo)
#   NG_NEXT_SUTRADHAR_DB_HOST, NG_NEXT_SUTRADHAR_DB_PORT   where the console under test connects
# Connections over the network address ask for the login's password, as an installation's do; only the cluster's own
# socket, in its folder, is trusted. If the cluster does not start, start says so and ends with a code that is not 0,
# and prints nothing to eval: take its output first and look at its code (MADE=$(deploy/testpg.sh start) || exit),
# since eval "$(...)" alone would hide it. The suite makes databases only in a cluster it finds to be one of these
# (its data folder is the one NG_NEXT_SUTRADHAR_TEST_PG names, and the mark this script leaves is there).
set -eu

bindir() {
  if command -v pg_config > /dev/null 2>&1 && [ -x "$(pg_config --bindir)/initdb" ]; then pg_config --bindir; return; fi
  for d in /usr/lib/postgresql/*/bin /usr/pgsql-*/bin /opt/homebrew/opt/postgresql*/bin /usr/local/opt/postgresql*/bin; do
    [ -x "$d/initdb" ] && last="$d"
  done
  [ -n "${last:-}" ] || { echo "testpg: no initdb found; install PostgreSQL's server programs" >&2; exit 3; }
  echo "$last"
}

case "${1:-}" in
start)
  BIN=$(bindir)
  DIR=$(mktemp -d "${TMPDIR:-/tmp}/sutradhar-testpg.XXXXXX")
  # the cluster's socket stands in this folder, and a socket's whole path has a short limit (about 100 characters)
  if [ "${#DIR}" -gt 80 ]; then rm -rf "$DIR"; DIR=$(mktemp -d /tmp/sutradhar-testpg.XXXXXX); fi
  chmod 700 "$DIR"
  PORT=$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
  head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n' > "$DIR/pw"
  "$BIN/initdb" -D "$DIR/data" -U postgres --auth-local=trust --auth-host=scram-sha-256 --pwfile="$DIR/pw" \
      --encoding=UTF8 --no-sync > "$DIR/initdb.log" 2>&1 || { cat "$DIR/initdb.log" >&2; rm -rf "$DIR"; exit 4; }
  # fsync off: the cluster is thrown away, and the suite is several times faster for it
  "$BIN/pg_ctl" -D "$DIR/data" -l "$DIR/server.log" -w -t 60 \
      -o "-p $PORT -k $DIR -c listen_addresses=127.0.0.1 -c fsync=off -c synchronous_commit=off -c full_page_writes=off -c max_connections=300" \
      start > "$DIR/start.log" 2>&1 || { cat "$DIR/start.log" "$DIR/server.log" >&2; rm -rf "$DIR"; exit 5; }
  # what says, to the suite, that this cluster is one made here to be thrown away: this file beside its data
  echo "made by deploy/testpg.sh for one run; thrown away after it" > "$DIR/made-by-testpg"
  echo "export NG_NEXT_SUTRADHAR_TEST_PG='$DIR'"
  echo "export NG_NEXT_SUTRADHAR_ADMIN_PSQL='$BIN/psql -h $DIR -p $PORT -U postgres'"
  echo "export NG_NEXT_SUTRADHAR_DB_HOST=127.0.0.1"
  echo "export NG_NEXT_SUTRADHAR_DB_PORT=$PORT"
  ;;
stop)
  DIR=${2:-${NG_NEXT_SUTRADHAR_TEST_PG:-}}
  case "$DIR" in */sutradhar-testpg.*) ;; *) echo "testpg: not a folder this script made: '$DIR'" >&2; exit 2;; esac
  [ -d "$DIR/data" ] || { echo "testpg: nothing at $DIR" >&2; exit 2; }
  BIN=$(bindir)
  "$BIN/pg_ctl" -D "$DIR/data" -m immediate -w -t 30 stop > /dev/null 2>&1 || true
  rm -rf "$DIR"
  ;;
*)
  echo "usage: testpg.sh start | stop FOLDER" >&2; exit 2;;
esac
