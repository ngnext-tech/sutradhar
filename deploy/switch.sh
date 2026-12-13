#!/bin/sh
# Copyright 2026 NG-NeXT Tech Private Limited. SPDX-License-Identifier: AGPL-3.0-or-later
#
# deploy/switch.sh: move the server's checkout to another commit, safely, even when a job of the runner that this
# restarts is the one that starts it (0.9.88). Run it as the user the console and the runner run as.
#
#   switch.sh COMMIT --source BUNDLE_OR_REMOTE [--ref REF] [--ticket T-0001] [--except JOB] [--wait SECONDS] [--detach]
#
# --detach   start the real work as a process of its own (a transient systemd unit of this user, else of the system,
#            and nothing else: it refuses if neither can be made) and return at once: the job that started it can end,
#            and the restart cannot kill the switch.
# --except   the job that started the switch; it is not counted when the switch waits for the runners to be idle.
# --ticket   the restarted runner writes the version and the commit it came back on to this ticket.
#
# Steps: wait until no other job runs (at most --wait seconds, default 1800), dump the database and check the dump,
# fast-forward the checkout to COMMIT from the source, apply the migrations, restart the console, wait for it to
# answer, then start the runner. A failure before the migrations moves the checkout back and starts the runner on the
# old version; a failed migration, or a console that does not answer after the restart, leaves the runner stopped and
# the checkout at COMMIT, for the owner to fix or restore from the dump (the log says which). Paths come from the environment:
#   NG_NEXT_SUTRADHAR_HOME (default ~/sutradhar): app/, venv/ and backups/ under it, as docs/INSTALL.md lays them out;
#   NG_NEXT_SUTRADHAR_DB (default sutradhar): the database, checked, dumped and migrated, as the console reads it;
#   NG_NEXT_SUTRADHAR_PORT (default 8747): where the console answers on this machine;
#   NG_NEXT_SUTRADHAR_HOST (default: the --host of the console's service, else 127.0.0.1): the address it is asked at;
#   NG_NEXT_SUTRADHAR_STATE (default ~/.local/state/sutradhar): where the note for the restarted runner is left, and
#     where the runner is asked to take no new job (quiet.json) and says what it runs (running.json);
#   NG_NEXT_SUTRADHAR_QUIET_WAIT (default 20): seconds the runner is given to answer that request.
# It needs sudo -n for systemctl (start, stop, restart of the two services) and for psql and pg_dump as postgres.
set -eu
COMMIT="${1:-}"
[ -n "$COMMIT" ] || { echo "usage: switch.sh COMMIT --source BUNDLE_OR_REMOTE [--ref REF] [--ticket T] [--except JOB] [--wait S] [--detach]" >&2; exit 2; }
shift
SOURCE="" REF="main" TICKET="" EXCEPT="" WAIT=1800 DETACH=0 REST=""
while [ $# -gt 0 ]; do
  case "$1" in
    --source) SOURCE="$2"; shift 2 ;;
    --ref) REF="$2"; shift 2 ;;
    --ticket) TICKET="$2"; shift 2 ;;
    --except) EXCEPT="$2"; shift 2 ;;
    --wait) WAIT="$2"; shift 2 ;;
    --detach) DETACH=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
case "$COMMIT" in *[!0-9a-f]*|"") echo "COMMIT must be a full or short commit in hex" >&2; exit 2 ;; esac
[ -n "$SOURCE" ] || { echo "--source is needed (a git bundle or a remote)" >&2; exit 2; }
case "$TICKET" in
  "") ;;
  T-[0-9][0-9][0-9][0-9]*) case "${TICKET#T-}" in *[!0-9]*) echo "--ticket must look like T-0001" >&2; exit 2 ;; esac ;;
  *) echo "--ticket must look like T-0001" >&2; exit 2 ;;
esac
# the job not counted is a job's id and nothing else: it is put into a query run as postgres
case "$EXCEPT" in ""|[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]) ;;
  *) echo "--except must be a job id (a UUID)" >&2; exit 2 ;; esac
case "$WAIT" in ""|*[!0-9]*) echo "--wait must be a number of seconds" >&2; exit 2 ;; esac
HOME_DIR="${NG_NEXT_SUTRADHAR_HOME:-$HOME/sutradhar}"
APP="$HOME_DIR/app" VENV="$HOME_DIR/venv" BACKUPS="$HOME_DIR/backups"
DB="${NG_NEXT_SUTRADHAR_DB:-sutradhar}" PORT="${NG_NEXT_SUTRADHAR_PORT:-8747}"
export NG_NEXT_SUTRADHAR_DB="$DB"         # the migration reads the same database the check and the dump read
umask 077                                  # the dump holds every ticket and message: for this user only
# where the console answers: the address it listens on (its service says), or this machine for 0.0.0.0
HOST="${NG_NEXT_SUTRADHAR_HOST:-$(systemctl cat sutradhar-console 2> /dev/null | grep -o -- '--host [^ ]*' | head -n 1 | cut -d' ' -f2)}"
case "$HOST" in ""|0.0.0.0) HOST=127.0.0.1 ;; esac
STATE="${NG_NEXT_SUTRADHAR_STATE:-$HOME/.local/state/sutradhar}"      # where the runner looks for the note it reports
SHORT=$(printf %.12s "$COMMIT")
LOGF="$STATE/switch-$SHORT.log"
SELF=$(cd "$(dirname "$0")" && pwd)/$(basename "$0")

if [ "$DETACH" = 1 ]; then
  mkdir -p "$STATE"
  # A copy of this script runs, so a checkout that moves under it cannot change what runs.
  cp "$SELF" "$STATE/switch-$SHORT.sh"
  set -- "$COMMIT" --source "$SOURCE" --ref "$REF" --wait "$WAIT"
  [ -z "$TICKET" ] || set -- "$@" --ticket "$TICKET"
  [ -z "$EXCEPT" ] || set -- "$@" --except "$EXCEPT"
  run="exec /bin/sh \"\$0\" \"\$@\" >> \"$LOGF\" 2>&1 < /dev/null"
  # the switch runs as a new process of its own: it is given the installation this one was pointed at
  export NG_NEXT_SUTRADHAR_HOME="$HOME_DIR" NG_NEXT_SUTRADHAR_PORT="$PORT" NG_NEXT_SUTRADHAR_STATE="$STATE"
  : "${XDG_RUNTIME_DIR:=/run/user/$(id -u)}"; export XDG_RUNTIME_DIR
  if command -v systemd-run > /dev/null 2>&1 && \
     systemd-run --user --quiet --collect --unit "sutradhar-switch-$SHORT" --setenv "NG_NEXT_SUTRADHAR_HOME=$HOME_DIR" \
       --setenv "NG_NEXT_SUTRADHAR_DB=$DB" --setenv "NG_NEXT_SUTRADHAR_PORT=$PORT" --setenv "NG_NEXT_SUTRADHAR_STATE=$STATE" \
       --setenv "NG_NEXT_SUTRADHAR_HOST=${NG_NEXT_SUTRADHAR_HOST:-}" /bin/sh -c "$run" "$STATE/switch-$SHORT.sh" "$@" 2> /dev/null; then
    how="a systemd unit of this user (sutradhar-switch-$SHORT)"
  elif command -v systemd-run > /dev/null 2>&1 && \
     sudo -n systemd-run --quiet --collect --uid "$(id -u)" --gid "$(id -g)" --setenv HOME="$HOME" --unit "sutradhar-switch-$SHORT" \
       --setenv "NG_NEXT_SUTRADHAR_HOME=$HOME_DIR" --setenv "NG_NEXT_SUTRADHAR_DB=$DB" --setenv "NG_NEXT_SUTRADHAR_PORT=$PORT" \
       --setenv "NG_NEXT_SUTRADHAR_STATE=$STATE" --setenv "NG_NEXT_SUTRADHAR_HOST=${NG_NEXT_SUTRADHAR_HOST:-}" \
       /bin/sh -c "$run" "$STATE/switch-$SHORT.sh" "$@" 2> /dev/null; then
    how="a systemd unit of the system (sutradhar-switch-$SHORT)"
  else
    # without a transient unit the switch would be a child of the runner's service, and stopping the runner (which it
    # must) would stop it too, half done: refused instead (a review of 0.9.88)
    echo "STOPPED: no transient unit could be started (needs a lingering user manager, loginctl enable-linger, or" >&2
    echo "sudo -n for systemd-run); run the switch from a shell outside the runner instead" >&2
    exit 2
  fi
  echo "switch to $SHORT started on its own, as $how; log: $LOGF"
  exit 0
fi

stopped_note() {      # the restarted runner tells the ticket the switch did not happen, and why
  [ -n "$TICKET" ] || return 0
  mkdir -p "$STATE" 2> /dev/null || true
  printf '{"ticket": "%s", "stopped": "%s", "log": "%s"}\n' "$TICKET" "$(printf %s "$1" | tr -d '"\\')" "$LOGF" \
    > "$STATE/switched.json" 2> /dev/null || true
  DONE=1
}
say() { echo "$(date '+%Y-%m-%d %H:%M:%S %Z') $*"; }
sql() { (cd / && sudo -n -u postgres psql -At "$DB" -c "$1"); }
# any stop not already explained leaves a note too, so the ticket always hears how the switch ended
DONE=0
# (and the request to the runner to take no new job, made below, goes with the switch, however it ends)
trap 'rc=$?; rm -f "$STATE/quiet.json" 2> /dev/null; if [ "$rc" -ne 0 ] && [ "$DONE" = 0 ]; then stopped_note "the switch stopped (exit $rc), see its log"; fi' EXIT
say "switch to $COMMIT from $SOURCE ($REF), ticket ${TICKET:-none}, not counting job ${EXCEPT:-none}"
cd "$APP"
test -z "$(git status --porcelain)" || { say "STOPPED: the checkout $APP has changes; nothing done"; exit 4; }
BEFORE=$(git rev-parse HEAD)
say "before: $BEFORE ($(cat VERSION))"
# The runner on this machine is asked to take no new job while the switch waits and works (0.9.89): quiet.json in the
# state folder, which a runner of 0.9.89 or later reads at every poll and answers in running.json. Until then a job
# claimed in the moment between the idle check and the runner's stop was stopped with it and put back.
mkdir -p "$STATE" 2> /dev/null || true
# written whole: under a temporary name, then renamed, so the runner never reads a request that is half there (it reads
# the file every couple of seconds; a review of 0.9.89)
ask_quiet() {
  { printf '{"until": %s}\n' "$(( $(date +%s) + WAIT + 900 ))" > "$STATE/.quiet.json.$$.tmp" \
      && mv -f "$STATE/.quiet.json.$$.tmp" "$STATE/quiet.json"; } 2> /dev/null \
    || { rm -f "$STATE/.quiet.json.$$.tmp" 2> /dev/null; return 1; }
}
ask_quiet || say "the request to the runner to take no new job could not be written in $STATE"
acked=0; n=0
while [ "$n" -lt "${NG_NEXT_SUTRADHAR_QUIET_WAIT:-20}" ]; do
  if grep -q '"quiet": true' "$STATE/running.json" 2> /dev/null; then
    at=$(sed -n 's/.*"at": \([0-9][0-9]*\).*/\1/p' "$STATE/running.json" 2> /dev/null | head -n 1)
    if [ -n "$at" ] && [ $(( $(date +%s) - at )) -le 30 ]; then acked=1; break; fi
  fi
  n=$((n + 2)); sleep 2
done
if [ "$acked" = 1 ]; then say "the runner takes no new job while the switch waits"
else say "the runner did not answer the request to take no new job within ${NG_NEXT_SUTRADHAR_QUIET_WAIT:-20}s (older than 0.9.89, not running, or the request could not be written): a job it claims just before it is stopped is put back to run again"; fi
waited=0
while :; do
  busy=$(sql "select count(*) from sutradhar.jobs where state = 'claimed' and id::text <> '${EXCEPT:-none}'")
  [ "$busy" = "0" ] && break
  [ "$waited" -ge "$WAIT" ] && { say "STOPPED: $busy job(s) still running after ${WAIT}s; nothing done"
    stopped_note "$busy job(s) still running after ${WAIT}s; nothing was changed; start it again when the machine is idle"
    exit 3; }
  # The request runs out by the clock (so that a switch that died leaves no runner idle for ever), and a machine
  # that was suspended longer than its whole time wakes to a runner that takes jobs again. It is written again at
  # every look, so one that ran out stands again within seconds and never runs out while this script is awake (a
  # fix-check of 0.9.89: it was written once).
  sleep 10; waited=$((waited + 10)); ask_quiet || true
done
say "idle after ${waited}s"
# nothing new is claimed while the database is dumped and migrated: the runner stays stopped until the console answers
sudo -n systemctl stop sutradhar-runner
back() { say "STOPPED: $1; the checkout goes back to $BEFORE and the runner starts again on it"
         stopped_note "$1"
         # --keep refuses to lose any change in the checkout; if it cannot move back, the runner stays stopped
         if [ "$(git rev-parse HEAD)" != "$BEFORE" ] && ! git reset -q --keep "$BEFORE"; then
           say "STOPPED HARD: the checkout could not move back to $BEFORE; the runner stays stopped"; exit 9; fi
         sudo -n systemctl start sutradhar-runner; exit "$2"; }
mkdir -p "$BACKUPS" || back "the backups folder cannot be made" 4
DUMP="$BACKUPS/before-$SHORT-$(date +%Y%m%d-%H%M%S).dump"     # a new one each try: an earlier dump is never overwritten
(cd / && sudo -n -u postgres pg_dump -Fc "$DB") > "$DUMP.tmp" || back "the database dump failed" 4
pg_restore --list "$DUMP.tmp" > /dev/null || back "the dump cannot be read back" 4
mv "$DUMP.tmp" "$DUMP" || back "the dump cannot be kept" 4
say "dump: $DUMP, $(stat -c %s "$DUMP") bytes, readable"
git fetch -q "$SOURCE" "$REF" || back "the fetch from $SOURCE failed" 5
# the commit must be what the source gave, not one that happens to be here already
git merge-base --is-ancestor "$COMMIT" FETCH_HEAD 2> /dev/null || back "$COMMIT is not in $REF of $SOURCE" 5
# only the exact commit, reached by fast-forward: never a reset, so nothing in the checkout can be lost
git merge-base --is-ancestor HEAD "$COMMIT" 2> /dev/null || back "$COMMIT is not a fast-forward of $BEFORE" 5
git merge -q --ff-only "$COMMIT" || back "the fast-forward to $COMMIT failed" 5
case "$(git rev-parse HEAD)" in "$COMMIT"*) ;; *) back "HEAD is $(git rev-parse HEAD), not $COMMIT" 5 ;; esac
# what the database holds before this run's migrations, so the log can say what this run applied (0.9.89: it printed
# the latest version there is, which read as "applied" on a run that applied nothing)
HAD=$(sql 'select version from sutradhar.schema_migrations order by version' 2> /dev/null) || HAD="?"
"$VENV/bin/python" -m sutradhar_db init || {
  # a migration may have applied before one failed: the old version is not started against a changed database
  stopped_note "a migration failed; the runner stays stopped and the checkout stays at $COMMIT; see the log"
  say "STOPPED: a migration failed; the runner stays stopped and the checkout stays at $COMMIT. The console still runs"
  say "the version before. Fix the migration, or restore the database from $DUMP and move the checkout back to $BEFORE."
  exit 6; }
NOW=$(sql 'select version from sutradhar.schema_migrations order by version' 2> /dev/null) || NOW="?"
if [ "$HAD" = "?" ] || [ "$NOW" = "?" ]; then
  say "migrations: the record of them could not be read, so what this run applied is not known"
else
  new=$(printf '%s\n' "$NOW" | while IFS= read -r v; do
          [ -n "$v" ] || continue
          printf '%s\n' "$HAD" | grep -q -x -F -e "$v" || printf '%s ' "$v"
        done)
  last=$(printf '%s\n' "$NOW" | tail -n 1)
  if [ -n "$new" ]; then say "migrations applied by this run: ${new% } (the database is now at $last)"
  else say "migrations applied by this run: none (the database was already at ${last:-no migration})"; fi
fi
if [ -n "$TICKET" ]; then
  mkdir -p "$STATE" 2> /dev/null || true
  # read by the runner when it starts again: it writes to the ticket what it came back on
  printf '{"ticket": "%s", "commit": "%s", "before": "%s", "log": "%s", "at": "%s"}\n' \
    "$TICKET" "$(git rev-parse HEAD)" "$BEFORE" "$LOGF" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$STATE/switched.json" \
    || say "the note for the runner could not be written; the switch goes on, and $TICKET hears nothing from it"
fi
sudo -n systemctl restart sutradhar-console
n=0; code=""
while [ $n -lt 60 ]; do
  code=$(curl -s --max-time 5 -o /dev/null -w '%{http_code}' "http://$HOST:$PORT/api/health" || true)
  [ "$code" = "200" ] && break
  n=$((n + 1)); sleep 0.5
done
if [ "$code" != "200" ]; then
  stopped_note "the console does not answer after the restart; the runner stays stopped"
  say "STOPPED: the console does not answer 200 after the restart (last: ${code:-nothing}); the runner stays stopped"
  exit 7
fi
say "console: $(curl -s --max-time 5 "http://$HOST:$PORT/api/health")"
sudo -n systemctl start sutradhar-runner
for svc in sutradhar-console sutradhar-runner; do
  st=$(systemctl is-active "$svc" || true)
  [ "$st" = "active" ] || { say "STOPPED: $svc is $st after the switch"; exit 8; }
done
say "switched: HEAD $(git rev-parse HEAD), VERSION $(cat VERSION); both services active"
rm -f .git/FETCH_HEAD
