#!/bin/sh
# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# deploy/prove.sh: prove a commit before it goes live. One command, nothing to retype, no file to forget.
#
#   sh deploy/prove.sh [--parts N] [--keep] [--no-installation]
#       proves the commit the checkout it stands in is at.
#   sh deploy/prove.sh --commit COMMIT --source BUNDLE_OR_REMOTE [--ref REF] [--parts N] [--keep]
#       proves that commit: the way to prove what is about to go live, on the machine it goes live on.
#
# Either way the proof runs in a checkout of its own, made for the run from the full commit id and removed after it,
# with that commit's own copy of this script. What is proved is the commit and nothing else: a change in the folder
# the script was started in is not part of it (and is said), and a file that changes in the private checkout while the
# tests run fails the proof, because the checkout is looked at again before the record is written.
#
# What it does, and what its pass record says of each step:
#   1. An environment of its own, built whole from requirements.lock and requirements-dev.lock and kept by their
#      hashes under the state folder (prove-envs/): never the environment an installation runs in. Every time it is
#      used it must hold exactly what the two files name (no package besides, nothing installed from a folder or an
#      address), or the run stops.
#   2. Every Python file compiles; ruff looks for syntax errors and names that are not defined.
#   3. A PostgreSQL of its own (deploy/testpg.sh), thrown away afterwards: never the cluster of an installation. If
#      it does not start the run stops there. Connection settings the shell was started with are put aside.
#   4. Every test file under tests/, in parts side by side. The list is the folders' own. Every test pytest collects
#      is matched, by its id, with one that was run: a test that was collected and not run, one run twice, a failure,
#      or a part that ended oddly fails the whole run. So does a test skipped for want of something on the machine
#      (a browser that is not installed): only a test that is for another operating system may be skipped, and it is
#      listed with its reason.
#   5. The installation on this machine is asked which migrations its database holds; if it cannot be asked the run
#      stops (a machine that holds no installation is proved on with --no-installation, said by name). Where the
#      commit brings a migration that database does not have, the migrations are rehearsed on the newest nightly
#      dump (deploy/rehearse.sh), and every one the database lacks must have been applied there.
#   6. The pass record, <state folder>/proved/<commit>.json, signed with this machine's writer key
#      (deploy/release.py). No script brings a commit live on it: whoever carries out a release reads it before the
#      switch (python deploy/release.py gate; docs/INSTALL.md, "Releasing").
#
# The tests run with a home folder, a session archive and a dumps folder of their own, so that nothing they do by
# default reads or lands in this user's own configuration, state or archive (the suite makes itself a home too).
# No options for pytest are taken from the shell (PYTEST_ADDOPTS): a filter there would leave tests out of the
# collection and of the run alike, and the two would still agree.
# Environment: NG_NEXT_SUTRADHAR_STATE (default ~/.local/state/sutradhar);
# NG_NEXT_SUTRADHAR_PROVE_PYTHON (default python3): the Python the environment is made with;
# NG_NEXT_SUTRADHAR_PROVE_LIMIT (default 3600): seconds one part may run.
# POSIX only: a machine that cannot run it (a Windows second machine) is brought the commit that was proved on the server.
set -eu
HERE=$(cd "$(dirname "$0")/.." && pwd)
PARTS="" KEEP=0 COMMIT="" SOURCE="" REF="main" INSIDE="" NOINST=0
usage() { echo "usage: prove.sh [--parts N] [--keep] [--no-installation] [--commit COMMIT --source BUNDLE_OR_REMOTE [--ref REF]]" >&2; exit 2; }
while [ $# -gt 0 ]; do
  case "$1" in
    --parts) PARTS="${2:-}"; shift 2 ;;
    --keep) KEEP=1; shift ;;
    --no-installation) NOINST=1; shift ;;
    --commit) COMMIT="${2:-}"; shift 2 ;;
    --source) SOURCE="${2:-}"; shift 2 ;;
    --ref) REF="${2:-}"; shift 2 ;;
    --inside) INSIDE="${2:-}"; shift 2 ;;          # (how the script calls its own copy in the private checkout)
    *) usage ;;
  esac
done
case "$PARTS" in *[!0-9]*) usage ;; esac
case "$COMMIT" in *[!0-9a-f]*) echo "--commit must be a full or short commit in hex" >&2; exit 2 ;; esac
case "$INSIDE" in ""|[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]*) ;; *) usage ;; esac
say() { echo "prove: $*"; }

if [ -z "$INSIDE" ]; then
  # ---- the checkout of its own, pinned to the full commit id
  [ -z "$COMMIT" ] || [ -n "$SOURCE" ] || usage
  git -C "$HERE" rev-parse HEAD > /dev/null 2>&1 || { echo "prove: $HERE is not a git checkout: there is no commit to prove" >&2; exit 3; }
  WORK=$(mktemp -d "${TMPDIR:-/tmp}/sutradhar-prove.XXXXXX")
  trap 'rm -rf "$WORK"' EXIT
  trap 'exit 130' INT TERM
  git clone -q "$HERE" "$WORK/app" 2> /dev/null || { echo "prove: $HERE cannot be cloned" >&2; exit 3; }
  if [ -n "$COMMIT" ]; then
    git -C "$WORK/app" fetch -q "$SOURCE" "$REF" || { echo "prove: the fetch from $SOURCE failed" >&2; exit 3; }
    FULL=$(git -C "$WORK/app" rev-parse -q --verify "$COMMIT^{commit}") || { echo "prove: $COMMIT is not a commit $SOURCE gave" >&2; exit 3; }
    git -C "$WORK/app" merge-base --is-ancestor "$FULL" FETCH_HEAD || { echo "prove: $COMMIT is not in $REF of $SOURCE" >&2; exit 3; }
  else
    FULL=$(git -C "$HERE" rev-parse HEAD)
    [ -z "$(git -C "$HERE" status --porcelain 2> /dev/null)" ] \
      || say "this checkout holds changes that are not committed: they are not part of the proof of $FULL"
  fi
  git -C "$WORK/app" checkout -q --detach "$FULL"
  [ -f "$WORK/app/deploy/prove.sh" ] && [ -f "$WORK/app/deploy/release.py" ] \
    || { echo "prove: $FULL is older than this way of proving and cannot prove itself" >&2; exit 3; }
  set -- --inside "$FULL"
  [ -z "$PARTS" ] || set -- "$@" --parts "$PARTS"
  [ "$KEEP" = 0 ] || set -- "$@" --keep
  [ "$NOINST" = 0 ] || set -- "$@" --no-installation
  rc=0; sh "$WORK/app/deploy/prove.sh" "$@" || rc=$?
  exit "$rc"
fi

cd "$HERE"
[ -d tests ] && [ -f deploy/testpg.sh ] && [ -f deploy/prove.py ] || { echo "prove: $HERE is not a checkout of the tool" >&2; exit 3; }
pinned() {            # is this still a checkout of exactly that commit, with nothing changed and nothing added
  [ "$(git rev-parse HEAD 2> /dev/null)" = "$INSIDE" ] && [ -z "$(git status --porcelain 2> /dev/null)" ]
}
pinned || { echo "prove: the private checkout is not at $INSIDE with nothing changed" >&2; exit 3; }
BASE="${NG_NEXT_SUTRADHAR_PROVE_PYTHON:-python3}"
STATE="${NG_NEXT_SUTRADHAR_STATE:-$HOME/.local/state/sutradhar}"
if [ -z "$PARTS" ]; then
  PARTS=$(getconf _NPROCESSORS_ONLN 2> /dev/null || echo 4)
  [ "$PARTS" -le 9 ] || PARTS=9
fi
[ "$PARTS" -ge 1 ] || PARTS=1
START=$(date +%s)
OUT=$(mktemp -d "${TMPDIR:-/tmp}/sutradhar-prove-out.XXXXXX")
FAILED=1
PG=""
ended() {
  [ -z "$PG" ] || sh deploy/testpg.sh stop "$PG" > /dev/null 2>&1 || true
  if [ "$FAILED" = 0 ] && [ "$KEEP" = 0 ]; then rm -rf "$OUT"; else say "what each part printed is kept in $OUT"; fi
}
trap ended EXIT
trap 'exit 130' INT TERM

# An installation on this machine: asked now, read only, before a cluster of our own stands in the way.
LIVE_PSQL="${NG_NEXT_SUTRADHAR_ADMIN_PSQL:-sudo -n -u postgres psql}"
LIVE_DB="${NG_NEXT_SUTRADHAR_DB:-sutradhar}"
# That the database could not be asked is not "there is no installation": the query's own result is looked at, and a
# machine that holds none is said to hold none, by name (--no-installation).
LIVE_HAD=""
if [ "$NOINST" = 0 ]; then
  LIVE_HAD=$( (cd / && $LIVE_PSQL -X -At -d "$LIVE_DB" -c 'select version from sutradhar.schema_migrations order by version') 2> "$OUT/installation.err") \
    || { sed 's/^/prove:   /' "$OUT/installation.err"
         say "FAILED: this machine's installation could not be asked which migrations its database holds, so the proof would not know which need a rehearsal. Mend the way to its database (NG_NEXT_SUTRADHAR_ADMIN_PSQL, NG_NEXT_SUTRADHAR_DB); on a machine that holds no installation, say so: --no-installation"
         exit 1; }
  [ -n "$LIVE_HAD" ] || { say "FAILED: this machine's installation says its database holds no migration at all: that is no answer to prove against"; exit 1; }
fi
# From here on nothing the shell was started with names a PostgreSQL: the only one the tests can reach is their own.
unset PGHOST PGPORT PGUSER PGPASSWORD PGDATABASE PGSERVICE PGSERVICEFILE PGPASSFILE PGOPTIONS PGSSLMODE \
      NG_NEXT_SUTRADHAR_ADMIN_PSQL NG_NEXT_SUTRADHAR_DB_HOST NG_NEXT_SUTRADHAR_DB_PORT NG_NEXT_SUTRADHAR_TEST_PG 2> /dev/null || true

# 1. the environment of this lock, whole
eval "$("$BASE" deploy/prove.py hashes)"
if [ "$lock_sha256" = none ] || [ "$dev_lock_sha256" = none ]; then
  echo "prove: requirements.lock and requirements-dev.lock are needed: the proof runs in an environment built from them" >&2; exit 3
fi
ENVS="$STATE/prove-envs"; ENV="$ENVS/$environment_key"
if [ ! -f "$ENV/.complete" ]; then
  say "making the environment of this lock ($environment_key): its packages are fetched from the package index"
  rm -rf "$ENV"; mkdir -p "$ENVS"
  "$BASE" -m venv "$ENV" || { echo "prove: $BASE cannot make a virtual environment" >&2; exit 3; }
  "$ENV/bin/python" -m pip install -q --disable-pip-version-check --no-deps -r requirements.lock -r requirements-dev.lock \
    || { rm -rf "$ENV"; echo "prove: the packages the lock names could not be installed" >&2; exit 3; }
  "$ENV/bin/python" -m pip check --disable-pip-version-check > "$OUT/pip-check.txt" 2>&1 \
    || { cat "$OUT/pip-check.txt" >&2; rm -rf "$ENV"; echo "prove: the lock does not name everything its packages need" >&2; exit 3; }
  : > "$ENV/.complete"
fi
touch "$ENV"                                                          # (its time says when it was last used)
ls -1dt "$ENVS"/*/ 2> /dev/null | tail -n +4 | while IFS= read -r old; do rm -rf "$old"; done     # the three last used are kept
PY="$ENV/bin/python"
"$PY" -m pip freeze --disable-pip-version-check > "$OUT/freeze.txt"
"$PY" deploy/prove.py holds "$OUT/freeze.txt" > "$OUT/holds.txt" \
  || { sed 's/^/prove:   /' "$OUT/holds.txt" >&2; echo "prove: the environment does not hold exactly what the lock names; remove $ENV and run again" >&2; exit 1; }
installed_sha256=$(LC_ALL=C sort "$OUT/freeze.txt" | sha256sum | cut -d' ' -f1)
say "commit $INSIDE; environment: $("$PY" -V 2>&1), lock $(printf %.12s "$lock_sha256"), installed $(printf %.12s "$installed_sha256")"

# 2. syntax, and names that are not defined
"$PY" deploy/prove.py syntax > "$OUT/syntax.txt" || { sed 's/^/prove:   /' "$OUT/syntax.txt"; say "FAILED: a Python file does not compile"; exit 1; }
if "$PY" -m ruff --version > /dev/null 2>&1; then
  "$PY" -m ruff check --no-cache --select E9,F63,F7,F82 --output-format concise . > "$OUT/ruff.txt" 2>&1 \
    || { sed 's/^/prove:   /' "$OUT/ruff.txt"; say "FAILED: ruff found a syntax error or a name that is not defined"; exit 1; }
  RUFF="clean ($("$PY" -m ruff --version 2>&1))"
else
  say "FAILED: ruff is not in the environment the lock names: the look for names that are not defined cannot be skipped"
  exit 1
fi

# 3. a PostgreSQL of its own: started, or the run ends here
MADE=$(sh deploy/testpg.sh start) || { say "FAILED: the PostgreSQL of the run's own did not start; nothing was run"; exit 1; }
eval "$MADE"
PG="$NG_NEXT_SUTRADHAR_TEST_PG"
[ -n "$PG" ] && [ -f "$PG/made-by-testpg" ] || { say "FAILED: the PostgreSQL of the run's own did not start; nothing was run"; exit 1; }
SAFE_HOME="$OUT/home"; mkdir -p "$SAFE_HOME" "$OUT/archive" "$OUT/backups"
BROWSERS="${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}"
LIMIT=""
if command -v timeout > /dev/null 2>&1; then LIMIT="timeout -k 30 ${NG_NEXT_SUTRADHAR_PROVE_LIMIT:-3600}"; fi
# Nothing of an installation reaches the tests: not its data folder, its keys, its database's name, nor this user's home.
alone() {
  env -u NG_NEXT_SUTRADHAR_DATA -u NG_NEXT_SUTRADHAR_DB -u NG_NEXT_SUTRADHAR_KEYS -u NG_NEXT_SUTRADHAR_CONF \
      -u NG_NEXT_SUTRADHAR_WRITER -u NG_NEXT_SUTRADHAR_URL -u NG_NEXT_SUTRADHAR_RUNNER -u NG_NEXT_SUTRADHAR_OUTBOX \
      -u NG_NEXT_SUTRADHAR_STATE -u NG_NEXT_SUTRADHAR_HOME -u NG_NEXT_SUTRADHAR_RECORD_WRITER \
      -u XDG_CONFIG_HOME -u XDG_STATE_HOME -u XDG_CACHE_HOME -u XDG_DATA_HOME \
      -u NG_NEXT_SUTRADHAR_WORK -u CODEX_HOME -u PYTEST_ADDOPTS -u PYTEST_PLUGINS \
      HOME="$SAFE_HOME" NG_NEXT_SUTRADHAR_ARCHIVE="$OUT/archive" NG_NEXT_SUTRADHAR_BACKUPS="$OUT/backups" \
      PLAYWRIGHT_BROWSERS_PATH="$BROWSERS" PYTHONDONTWRITEBYTECODE=1 "$@"
}
# The logins every database of the tool shares (the first migration makes them, for the whole cluster) are made once,
# here, before the parts start side by side: several parts that each made them at the same moment met in the cluster
# ("duplicate key ... pg_authid_rolname_index") and a run had to be started again. It is also every migration applied
# to an empty database, once.
alone "$PY" -c "from sutradhar_db import store; store.init_db('sutradhar_test_first'); print(' '.join(store.migrate('sutradhar_test_first')[-1:]))" \
  > "$OUT/first.txt" 2>&1 || { sed 's/^/prove:   /' "$OUT/first.txt"; say "FAILED: the migrations do not apply to an empty database"; exit 1; }

# 4. every test, matched by its id. As it collects, the suite lists the tests that carry the mark of another operating
# system than this one (tests/conftest.py); a skip is taken for such a test from that list alone, never from its words.
: > "$OUT/other-system.txt"
alone env NG_NEXT_SUTRADHAR_PROVE_OTHER_SYSTEM="$OUT/other-system.txt" "$PY" -m pytest --collect-only -q -p no:cacheprovider tests > "$OUT/collected.txt" 2>&1 \
  || { tail -n 30 "$OUT/collected.txt"; say "FAILED: pytest could not collect the tests"; exit 1; }
"$PY" deploy/prove.py plan "$PARTS" > "$OUT/plan.txt"
k=0
while IFS= read -r files; do
  k=$((k + 1))
  # shellcheck disable=SC2086
  ( rc=0
    alone $LIMIT "$PY" -m pytest -q -p no:cacheprovider --tb=short -W ignore --junitxml="$OUT/part-$k.xml" $files \
      > "$OUT/part-$k.log" 2>&1 || rc=$?
    echo "$rc" > "$OUT/part-$k.rc" ) &
done < "$OUT/plan.txt"
say "$("$PY" deploy/prove.py plan 1 | wc -w | tr -d ' ') test files in $k parts, on a PostgreSQL of its own at port $NG_NEXT_SUTRADHAR_DB_PORT"
wait
for f in "$OUT"/part-*.log; do echo "prove:   $(basename "$f" .log): $(tail -n 1 "$f")"; done
sh deploy/testpg.sh stop "$PG" > /dev/null 2>&1 || true
PG=""
"$PY" deploy/prove.py tally "$OUT" > "$OUT/tally.json" || { say "FAILED"; exit 1; }

# 5. the migrations, on the newest nightly dump, where there is an installation they would be applied to
MIGRATIONS="" REHEARSAL="none needed: this machine's installation holds every migration of this commit"
if [ "$NOINST" = 1 ]; then
  REHEARSAL="no installation on this machine (said with --no-installation)"
else
  for f in db/migrations/*.sql; do
    v=$(basename "$f" .sql)
    printf '%s\n' "$LIVE_HAD" | grep -q -x -F -e "$v" || MIGRATIONS="$MIGRATIONS $v"
  done
  MIGRATIONS=${MIGRATIONS# }
  if [ -n "$MIGRATIONS" ]; then
    say "this commit brings $MIGRATIONS: rehearsing on the newest nightly dump"
    NG_NEXT_SUTRADHAR_ADMIN_PSQL="$LIVE_PSQL" sh deploy/rehearse.sh --python "$PY" > "$OUT/rehearse.log" 2>&1 \
      || { sed 's/^/prove:   /' "$OUT/rehearse.log"; say "FAILED: the rehearsal of the migrations"; exit 1; }
    sed 's/^/prove:   /' "$OUT/rehearse.log"
    REHEARSAL=$(sed -n 's/^rehearse: rehearsed on: //p' "$OUT/rehearse.log" | head -n 1)
    got=$(sed -n 's/^rehearse: migrations applied: //p' "$OUT/rehearse.log" | head -n 1)
    # every migration the installation lacks must have run in the rehearsal; the dump may be behind the installation,
    # and then the rehearsal ran more than those, which is as it should be
    for v in $MIGRATIONS; do
      case " $got " in *" $v "*) ;; *) say "FAILED: the rehearsal did not apply $v, which the installation lacks (it applied: ${got:-none})"; exit 1 ;; esac
    done
  fi
fi

# 6. the record: of this commit, and only if the checkout is still exactly that commit
pinned || { say "FAILED: the private checkout changed while it was being proved; no record is written"; exit 1; }
SECONDS_RUN=$(( $(date +%s) - START ))
"$PY" deploy/prove.py record "$OUT" "$STATE" "commit=$INSIDE" "installed_sha256=$installed_sha256" \
  "migrations_rehearsed=$MIGRATIONS" "rehearsal=$REHEARSAL" "parts=$k" "seconds=$SECONDS_RUN" "python=$("$PY" -V 2>&1)" \
  "ruff=$RUFF" "machine=$(hostname 2> /dev/null || echo unknown)" > "$OUT/record.txt" 2> "$OUT/record.err" \
  || { sed 's/^/prove:   /' "$OUT/record.err"; say "FAILED: the pass record could not be written"; exit 1; }
FAILED=0
say "PASSED in ${SECONDS_RUN}s. Recorded: $STATE/proved/$INSIDE.json"
