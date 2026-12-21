#!/bin/sh
# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# A second console to try a release on: brings a staging installation to a commit, on the machine it is run on,
# beside a running installation and apart from it.
#
#   deploy/stage.sh COMMIT --source BUNDLE_OR_REMOTE [--ref REF] [--no-seed]
#   deploy/stage.sh status
#   deploy/stage.sh stop
#
# What it makes, all under one folder of its own (NG_NEXT_SUTRADHAR_STAGE_HOME, default ~/sutradhar-staging):
#   app/      a checkout at COMMIT
#   venv/     a virtual environment of its own, from the commit's requirements.lock, else its requirements.txt
#   pg/       a PostgreSQL cluster of its own, on its own port, with its own socket
#   data/ keys/ conf/ state/     what an installation keeps, for this one only
#   owner-password               the staging owner's password, made here, for this user only; never printed
# and two units of this user's systemd (NG_NEXT_SUTRADHAR_STAGE_UNIT, default sutradhar-staging):
#   <unit>-pg.service  <unit>-console.service
# The console listens on this machine only (127.0.0.1). No runner is started: nothing queued there is ever worked on,
# and no model is called. An empty staging database is filled with made-up content (tools/seed_demo.py) unless
# --no-seed; a database that holds tickets is left as it is, so staging moves to a later commit with its content.
#
# It ends with a check: it signs in and asks for the main pages. When all answer, and the checkout that answered is
# exactly the commit with nothing in it changed, and the console itself says that it runs that commit, it writes a
# record for the commit, signed with this machine's writer key (deploy/release.py),
# into this machine's state folder (NG_NEXT_SUTRADHAR_STATE, default ~/.local/state/sutradhar), staged/<commit>.json:
# the commit, the time (and when it first was), the version, each page and what it answered, the migrations applied
# on the way to this commit and the newest one the database holds, and which libraries were installed from which file.
#
# It never touches another installation on the machine: it uses no sudo, and it refuses when its folder, its database
# name, its database port or its console port is one a running installation uses, or is taken by something else.
#   NG_NEXT_SUTRADHAR_STAGE_DB_PORT (54330)  NG_NEXT_SUTRADHAR_STAGE_PORT (8748)  NG_NEXT_SUTRADHAR_STAGE_DB (sutradhar_staging)
set -eu
umask 077

usage() { echo "usage: stage.sh COMMIT --source BUNDLE_OR_REMOTE [--ref REF] [--no-seed] | stage.sh status | stage.sh stop" >&2; exit 2; }
refuse() { echo "stage: refused: $*" >&2; exit 2; }
say() { echo "$(date '+%Y-%m-%d %H:%M:%S %Z') $*"; }

DO="${1:-}"
[ -n "$DO" ] || usage
shift
SOURCE="" REF="main" SEED=1
case "$DO" in
  status|stop) [ $# -eq 0 ] || usage ;;
  *)
    while [ $# -gt 0 ]; do
      case "$1" in
        --source) [ $# -ge 2 ] || usage; SOURCE="$2"; shift 2 ;;
        --ref) [ $# -ge 2 ] || usage; REF="$2"; shift 2 ;;
        --no-seed) SEED=0; shift ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
      esac
    done
    case "$DO" in *[!0-9a-f]*) echo "COMMIT must be a full or short commit in hex" >&2; exit 2 ;; esac
    [ ${#DO} -ge 7 ] || { echo "COMMIT must be at least seven characters" >&2; exit 2; }
    [ -n "$SOURCE" ] || { echo "--source is needed (a git bundle or a remote)" >&2; exit 2; }
    case "$REF" in ""|-*) echo "--ref must name a branch or a tag" >&2; exit 2 ;; esac
    ;;
esac

H="${NG_NEXT_SUTRADHAR_STAGE_HOME:-$HOME/sutradhar-staging}"
DB="${NG_NEXT_SUTRADHAR_STAGE_DB:-sutradhar_staging}"
DBPORT="${NG_NEXT_SUTRADHAR_STAGE_DB_PORT:-54330}"
PORT="${NG_NEXT_SUTRADHAR_STAGE_PORT:-8748}"
UNIT="${NG_NEXT_SUTRADHAR_STAGE_UNIT:-sutradhar-staging}"
STATE="${NG_NEXT_SUTRADHAR_STATE:-$HOME/.local/state/sutradhar}"       # this machine's own: where the record goes
# This machine's record is signed with this machine's key, never with a key of the staging installation: the folder
# of keys as whoever started this named it, or none named (the machine's own place for them).
MKEYS="${NG_NEXT_SUTRADHAR_KEYS-}"
as_machine() { if [ -n "$MKEYS" ]; then NG_NEXT_SUTRADHAR_KEYS="$MKEYS" "$@"; else env -u NG_NEXT_SUTRADHAR_KEYS "$@"; fi; }
# the installation that may run beside it, as its own programs find it
LIVE_HOME="${NG_NEXT_SUTRADHAR_HOME:-$HOME/sutradhar}"
LIVE_DATA="${NG_NEXT_SUTRADHAR_DATA:-$HOME/sutradhar-data}"
LIVE_DB="${NG_NEXT_SUTRADHAR_DB:-sutradhar}"
LIVE_DBPORT="${NG_NEXT_SUTRADHAR_DB_PORT:-5432}"
LIVE_PORT="${NG_NEXT_SUTRADHAR_PORT:-$(systemctl cat sutradhar-console 2> /dev/null | grep -o -- '--port [0-9]*' | head -n 1 | cut -d' ' -f2)}"
LIVE_PORT="${LIVE_PORT:-8747}"

# ---- what it will not do
case "$DBPORT" in ""|*[!0-9]*) refuse "the database port must be a number" ;; esac
case "$PORT" in ""|*[!0-9]*) refuse "the console port must be a number" ;; esac
case "$DB" in ""|*[!a-z0-9_]*) refuse "the database name may hold small letters, digits and _ only" ;; esac
case "$UNIT" in ""|*[!a-z0-9-]*) refuse "the unit name may hold small letters, digits and - only" ;; esac
case "$H" in /*) ;; *) refuse "the staging folder must be a full path" ;; esac
case "$H" in *[!A-Za-z0-9_./-]*) refuse "the staging folder's path may hold letters, digits and . _ - / only (it is written into a unit file)" ;; esac
inside() { case "$1/" in "$2"/*) return 0 ;; esac; return 1; }
# Folders are compared as what they resolve to, not as they are written: a staging folder that is a link into the
# installation's own would pass a comparison of names and put a checkout into the live one.
real() { readlink -m -- "$1" 2> /dev/null || refuse "the path $1 cannot be resolved (readlink -m is needed)"; }
HR=$(real "$H") || exit 2
for live in "$LIVE_HOME" "$LIVE_DATA"; do
  LR=$(real "$live") || exit 2
  if inside "$H" "$live" || inside "$live" "$H" || inside "$HR" "$LR" || inside "$LR" "$HR"; then
    refuse "the staging folder ($H) and an installation's folder ($live) lie in one another"
  fi
done
# And everything staging keeps lies in its own folder: none of its subfolders may be a link that leads out of it.
for sub in app venv pg data keys conf state backups; do
  if [ -e "$H/$sub" ] || [ -L "$H/$sub" ]; then
    [ "$(real "$H/$sub")" = "$HR/$sub" ] || refuse "the staging folder's $sub ($H/$sub) is a link, or leads out of the staging folder"
  fi
done
[ "$DB" != "$LIVE_DB" ] || refuse "the database name $DB is the installation's own; staging has its own (NG_NEXT_SUTRADHAR_STAGE_DB)"
[ "$DBPORT" != "$LIVE_DBPORT" ] || refuse "the database port $DBPORT is the installation's own; staging has its own (NG_NEXT_SUTRADHAR_STAGE_DB_PORT)"
[ "$PORT" != "$LIVE_PORT" ] || refuse "the console port $PORT is the installation's own; staging has its own (NG_NEXT_SUTRADHAR_STAGE_PORT)"
[ "$PORT" != "$DBPORT" ] || refuse "the console and the database cannot share port $PORT"
case "$UNIT" in sutradhar-console|sutradhar-runner|sutradhar) refuse "the unit name $UNIT is an installation's own" ;; esac

: "${XDG_RUNTIME_DIR:=/run/user/$(id -u)}"; export XDG_RUNTIME_DIR
ctl() { systemctl --user "$@"; }
PGU="$UNIT-pg.service" CONU="$UNIT-console.service"
UNITS="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
# unit names are one user's, whatever folder a staging installation lies in: a second one never takes the first one's
if [ -f "$UNITS/$CONU" ] && ! grep -q "^WorkingDirectory=$H/app\$" "$UNITS/$CONU"; then
  refuse "the units named $UNIT belong to another staging folder; give this one its own name (NG_NEXT_SUTRADHAR_STAGE_UNIT)"
fi
taken() { python3 -c 'import socket, sys
s = socket.socket(); s.settimeout(1)
sys.exit(0 if s.connect_ex(("127.0.0.1", int(sys.argv[1]))) == 0 else 1)' "$1"; }
health() { curl -s --max-time 5 "http://127.0.0.1:$PORT/api/health" 2> /dev/null || true; }

case "$DO" in
stop)
  ctl stop "$CONU" "$PGU" 2> /dev/null || true
  say "staging stopped ($CONU, $PGU); its folder $H is kept"
  exit 0 ;;
status)
  pg=$(ctl is-active "$PGU" 2> /dev/null || true); con=$(ctl is-active "$CONU" 2> /dev/null || true)
  at=$( [ -d "$H/app/.git" ] && git -C "$H/app" rev-parse HEAD 2> /dev/null || echo "no checkout")
  echo "staging in $H: commit $at"
  echo "database: $PGU ${pg:-unknown}, 127.0.0.1:$DBPORT, database $DB"
  echo "console: $CONU ${con:-unknown}, http://127.0.0.1:$PORT, answers: $(health || true)"
  [ "$pg" = "active" ] && [ "$con" = "active" ] && [ -n "$(health)" ] || exit 1
  exit 0 ;;
esac

COMMIT="$DO"
# Run from the staging checkout itself, the script would be rewritten under the shell that reads it when the checkout
# moves: a copy runs instead.
SELF=$(cd "$(dirname "$0")" && pwd)/$(basename "$0")
case "$SELF" in "$H"/app/*)
  mkdir -p "$H/state" && cp "$SELF" "$H/state/stage-run.sh"
  set -- "$COMMIT" --source "$SOURCE" --ref "$REF"
  [ "$SEED" = 1 ] || set -- "$@" --no-seed
  exec /bin/sh "$H/state/stage-run.sh" "$@" ;;
esac
command -v git > /dev/null 2>&1 || refuse "git is not installed"
command -v python3 > /dev/null 2>&1 || refuse "python3 is not installed"
command -v curl > /dev/null 2>&1 || refuse "curl is not installed"
# a port taken by something that is not this staging's own is never used
if [ ! -f "$H/pg/data/postmaster.pid" ] && taken "$DBPORT"; then refuse "port $DBPORT is taken by something else"; fi
if [ "$(ctl is-active "$CONU" 2> /dev/null || true)" != "active" ] && taken "$PORT"; then refuse "port $PORT is taken by something else"; fi
ctl show-environment > /dev/null 2>&1 || refuse "this user's systemd does not answer (systemctl --user); staging runs as its units. A user's units outlive a sign-out only with: loginctl enable-linger"
PGBIN=""
if command -v pg_config > /dev/null 2>&1 && [ -x "$(pg_config --bindir)/initdb" ]; then PGBIN=$(pg_config --bindir); fi
for d in /usr/lib/postgresql/*/bin /usr/pgsql-*/bin; do
  if [ -z "$PGBIN" ] && [ -x "$d/initdb" ]; then PGBIN="$d"; fi
done
[ -n "$PGBIN" ] || refuse "PostgreSQL's server programs (initdb) are not installed"

[ ${#H} -le 80 ] || refuse "the staging folder's path is too long: its database's socket stands in it, and a socket's whole path has a short limit"
mkdir -p "$H" && chmod 700 "$H"
mkdir "$H/.lock" 2> /dev/null || refuse "another stage.sh is at work on $H (or one died: remove $H/.lock)"
trap 'rmdir "$H/.lock" 2> /dev/null || true' EXIT

# ---- the checkout
if [ ! -d "$H/app/.git" ]; then git init -q "$H/app"; fi
cd "$H/app"
# is the checkout exactly the commit, with nothing in it changed
exact() { [ "$(git -C "$H/app" rev-parse HEAD 2> /dev/null)" = "$FULL" ] && [ -z "$(git -C "$H/app" status --porcelain 2> /dev/null)" ]; }
test -z "$(git status --porcelain)" || { say "STOPPED: the staging checkout $H/app holds changes; staging runs a commit and nothing besides"; exit 4; }
git fetch -q "$SOURCE" "$REF" || { say "STOPPED: $REF could not be fetched from $SOURCE"; exit 4; }
FULL=$(git rev-parse --verify -q "$COMMIT^{commit}") || { say "STOPPED: $COMMIT is not a commit of $REF at $SOURCE"; exit 4; }
git merge-base --is-ancestor "$FULL" FETCH_HEAD || { say "STOPPED: $COMMIT is not part of $REF at $SOURCE"; exit 4; }
git checkout -q --detach "$FULL" || { say "STOPPED: the checkout could not move to $COMMIT (a change in it would be lost)"; exit 4; }
rm -f .git/FETCH_HEAD
exact || { say "STOPPED: the staging checkout is not exactly $FULL after it was moved there"; exit 4; }
say "checkout: $FULL (VERSION $(cat VERSION 2> /dev/null || echo '?'))"

# ---- its own virtual environment
REQ=requirements.txt; [ -f requirements.lock ] && REQ=requirements.lock
SUM=$(sha256sum "$REQ" | cut -d' ' -f1)
[ -x "$H/venv/bin/python" ] || python3 -m venv "$H/venv"
PY="$H/venv/bin/python"
if [ "$(cat "$H/venv/.installed" 2> /dev/null || true)" != "$REQ $SUM" ]; then
  "$PY" -m pip install -q --disable-pip-version-check -r "$REQ" || { say "STOPPED: $REQ could not be installed"; exit 5; }
  echo "$REQ $SUM" > "$H/venv/.installed"
  say "libraries: installed from $REQ"
else
  say "libraries: as $REQ says, unchanged"
fi
FROZEN=$("$PY" -m pip freeze --disable-pip-version-check 2> /dev/null | LC_ALL=C sort | sha256sum | cut -d' ' -f1)      # what is really installed

# ---- its own PostgreSQL
mkdir -p "$H/pg" "$UNITS"
if [ ! -d "$H/pg/data" ]; then
  head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n' > "$H/pg/pw"
  "$PGBIN/initdb" -D "$H/pg/data" -U postgres --auth-local=trust --auth-host=scram-sha-256 --pwfile="$H/pg/pw" \
      --encoding=UTF8 > "$H/pg/initdb.log" 2>&1 || { cat "$H/pg/initdb.log" >&2; say "STOPPED: the cluster could not be made"; exit 6; }
  say "database: a new cluster in $H/pg/data"
fi
cat > "$UNITS/$PGU" << EOF
[Unit]
Description=Sutradhar staging: its own PostgreSQL

[Service]
Type=forking
ExecStart=$PGBIN/pg_ctl -D $H/pg/data -l $H/pg/server.log -w -t 60 -o "-p $DBPORT -k $H/pg -c listen_addresses=127.0.0.1" start
ExecStop=$PGBIN/pg_ctl -D $H/pg/data -m fast -w -t 60 stop
PIDFile=$H/pg/data/postmaster.pid
Restart=on-failure

[Install]
WantedBy=default.target
EOF
cat > "$UNITS/$CONU" << EOF
[Unit]
Description=Sutradhar staging console
After=$PGU
Requires=$PGU

[Service]
WorkingDirectory=$H/app
Environment=NG_NEXT_SUTRADHAR_DATA=$H/data
Environment=NG_NEXT_SUTRADHAR_KEYS=$H/keys
Environment=NG_NEXT_SUTRADHAR_CONF=$H/conf
Environment=NG_NEXT_SUTRADHAR_STATE=$H/state
Environment=NG_NEXT_SUTRADHAR_BACKUPS=$H/backups
Environment=NG_NEXT_SUTRADHAR_DB=$DB
Environment=NG_NEXT_SUTRADHAR_DB_HOST=127.0.0.1
Environment=NG_NEXT_SUTRADHAR_DB_PORT=$DBPORT
Environment=NG_NEXT_SUTRADHAR_MEMORY=0
Environment=PYTHONUNBUFFERED=1
ExecStart=$H/venv/bin/uvicorn sutradhar_console.app:app --host 127.0.0.1 --port $PORT --no-access-log
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF
ctl daemon-reload
ctl stop "$CONU" 2> /dev/null || true        # the console is not left running an old version against a changed database
ctl enable -q "$PGU" "$CONU"
ctl start "$PGU" || { say "STOPPED: the staging PostgreSQL did not start; see $H/pg/server.log"; exit 6; }

# what this installation's own programs read, for the rest of this run
export NG_NEXT_SUTRADHAR_DATA="$H/data" NG_NEXT_SUTRADHAR_KEYS="$H/keys" NG_NEXT_SUTRADHAR_CONF="$H/conf"
export NG_NEXT_SUTRADHAR_DB="$DB" NG_NEXT_SUTRADHAR_DB_HOST=127.0.0.1 NG_NEXT_SUTRADHAR_DB_PORT="$DBPORT"
export NG_NEXT_SUTRADHAR_ADMIN_PSQL="$PGBIN/psql -h $H/pg -p $DBPORT -U postgres"
sql() { (cd / && $NG_NEXT_SUTRADHAR_ADMIN_PSQL -X -At -d "$DB" -c "$1"); }
mkdir -p "$H/data/agents" "$H/keys" "$H/conf" "$H/state" "$H/backups"
if [ ! -f "$H/data/settings.json" ]; then
  # staging asks no model anything: nothing of the owner's words or of a stopped command is read by one
  printf '%s\n' '{"server_name": "staging", "read_words": "no", "second_look": "no", "named_acts": "no"}' > "$H/data/settings.json"
fi

# ---- the database: made if new, then the commit's migrations
INIT=$("$PY" -m sutradhar_db init) || { say "STOPPED: a migration failed; the staging console stays stopped. The database is at: $(sql 'select max(version) from sutradhar.schema_migrations' 2> /dev/null || echo unknown)"; exit 7; }
say "$INIT"
APPLIED=$(printf %s "$INIT" | sed -n 's/.*migrations applied now: //p'); [ "$APPLIED" != "none" ] || APPLIED=""
DBAT=$(sql 'select max(version) from sutradhar.schema_migrations')
"$PY" -m sutradhar_db writer-add console --kind script --relay > /dev/null
PUB=$("$PY" -m sutradhar_db key-new owner | sed -n 's/^public key: //p')
"$PY" -m sutradhar_db writer-add owner --kind owner --pubkey "$PUB" > /dev/null
SEEDED=no
if [ "$SEED" = 1 ] && [ -f tools/seed_demo.py ] && [ "$(sql 'select count(*) from sutradhar.tickets')" = "0" ]; then
  "$PY" tools/seed_demo.py | while IFS= read -r line; do say "$line"; done
  SEEDED=yes
fi

# ---- the console
ctl start "$CONU"
n=0; code=""
while [ $n -lt 60 ]; do
  code=$(curl -s --max-time 5 -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/api/health" || true)
  [ "$code" = "200" ] && break
  n=$((n + 1)); sleep 0.5
done
[ "$code" = "200" ] || { say "STOPPED: the staging console does not answer (last: ${code:-nothing}); see: journalctl --user -u $CONU"; exit 8; }
say "console: $(health)"

# ---- the check: sign in as the owner and ask for the main pages
if [ ! -f "$H/owner-password" ]; then
  "$PY" -c 'import secrets; print(secrets.token_urlsafe(24))' > "$H/owner-password"
fi
chmod 600 "$H/owner-password"
# What the check saw is written to a file made here, for this run alone, in staging's own state folder (a name
# nobody can know beforehand, made so that nothing already there is opened); deploy/release.py then looks at the
# folder of records before it writes the record there.
UNSIGNED=$(mktemp "$H/state/staged.XXXXXXXXXX") || { say "STOPPED: no file could be made in $H/state for what the check sees"; exit 1; }
"$PY" - "http://127.0.0.1:$PORT" "$H" "$FULL" "$STATE/staged/$FULL.json" "$APPLIED" "$REQ" "$SUM" "$SEEDED" "$DBAT" "$FROZEN" "$UNSIGNED" << 'EOF' || { rm -f "$UNSIGNED"; say "STOPPED: the check of the staging console failed; no record is written for this commit"; exit 9; }
import datetime, http.cookiejar, json, os, sys, urllib.error, urllib.parse, urllib.request
base, home, commit, record, applied, req, req_sum, seeded, db_at, frozen, seen = sys.argv[1:12]
password = open(os.path.join(home, "owner-password"), encoding="utf-8").read().strip()
jar = http.cookiejar.CookieJar()



class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A page that sends the visitor somewhere else has not answered: the page it sends to (the sign-in form, say)
    answering 200 is not this page answering."""

    def redirect_request(self, *a, **k):
        return None


web = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NoRedirect)


def ask(path, form=None):
    data = urllib.parse.urlencode(form).encode() if form else None
    try:
        with web.open(base + path, data=data, timeout=30) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""


code = os.path.join(home, "conf", "console-setup-code")
if os.path.isfile(code):            # the first time: the owner's password is set with the console's one-time code
    status, _ = ask("/setup", {"code": open(code, encoding="utf-8").read().strip(), "password": password})
else:
    status, _ = ask("/login", {"password": password})
# (signing in answers by sending the visitor on, with the session's cookie: that one redirect is the sign-in's own)
if status not in (200, 302, 303) or not len(jar):
    sys.exit(f"sign-in was not accepted (answer {status})")
health = json.loads(ask("/api/health")[1] or "{}")
pages = ["/api/health", "/waiting", "/work", "/finished", "/talk", "/activity", "/search", "/routines", "/versions", "/settings", "/tools"]
if os.path.isfile(os.path.join(home, "data", "agents", "asha.md")):      # the made-up content: its chief's thread, its first ticket
    pages += ["/talk/asha", "/ticket/T-0001"]
got = {p: ask(p)[0] for p in pages}
for p, s in got.items():
    print(f"  {s} {p}")
bad = {p: s for p, s in got.items() if s != 200}
if bad:
    sys.exit("these pages did not answer 200: " + ", ".join(f"{p} ({s})" for p, s in bad.items()))
now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
prev = record                       # (what is written below is signed by deploy/release.py, and only then a record)
try:                                # staged before: when it first was, and what that run applied, are kept
    was = json.load(open(prev, encoding="utf-8"))
except (OSError, ValueError):
    was = {}
ran = [m.strip() for m in applied.split(",") if m.strip()]
out = {"commit": commit, "at": now, "first_at": was.get("first_at") or was.get("at") or now,
       "version": health.get("version", ""), "console": base, "pages": got,
       "migrations_applied": ran or was.get("migrations_applied") or [], "database_at": db_at,
       "libraries": {"file": req, "sha256": req_sum, "installed_sha256": frozen},
       "content": "made-up" if os.path.isfile(os.path.join(home, "data", "agents", "asha.md")) else "its own"}
with open(seen, "w", encoding="utf-8") as f:
    json.dump(out, f, indent=1)
EOF
# The record is signed with this machine's writer key (deploy/release.py, 1.3.5): `release.py gate` reads only a
# record that is, so one written by hand is refused there. And it is signed only for what was seen: the checkout that
# answered is exactly the commit, nothing in it is changed, and the console itself says that it runs that commit. A
# console that does not say which commit it runs (older than 1.3.5) is never signed for.
exact || { rm -f "$UNSIGNED"; say "STOPPED: the staging checkout is not exactly $FULL, or a file in it is changed; no record is written for this commit"; exit 1; }
case "$(health)" in *"\"commit\":\"$FULL\""*|*"\"commit\": \"$FULL\""*) ;;
  *) rm -f "$UNSIGNED"; say "STOPPED: the staging console does not say that it runs $FULL (it says: $(health)); no record is written for this commit"; exit 1 ;; esac
as_machine "$PY" "$H/app/deploy/release.py" sign staged "$UNSIGNED" --state "$STATE" > /dev/null \
  || { rm -f "$UNSIGNED"; say "STOPPED: the staged record could not be signed (deploy/release.py of $FULL, and this machine's writer key); no record is written for this commit"; exit 1; }
say "staged: $FULL answers on http://127.0.0.1:$PORT; record: $STATE/staged/$FULL.json"
