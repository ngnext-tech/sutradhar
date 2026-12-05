# Installing and running Sutradhar

This guide is for someone who has never seen a running installation. It covers one always-on Linux machine ("the server") and, optionally, one more machine ("the second machine"). Every command, path, service name, port and flag below comes from the files in this repository. Where a file is the better source, the text says "see" and names it. What could not be confirmed from the files is listed at the end.

Comments and some file names in `deploy/` still use the first installation's own names for the two machines. `deploy/install-laptop.ps1`, for example, is the script for the second machine.

## 1. The shape

| Part | Where it runs | What it is |
|---|---|---|
| PostgreSQL | the server | The ledger, the messages, the job queue, the search store |
| Console | the server | A web app on port 8747. The owner's pages, and the API that runners and agents call |
| Runner | each machine | Takes jobs from the console and starts the official `claude` or `codex` CLI. It only dials out |
| Session archive | the server | Raw transcript files, sent by each runner |
| Working copy, outbox, snapshots | the second machine | A copy of the tickets, profiles and rules; writes made while the server is unreachable; nightly dumps |

See `docs/ARCHITECTURE.md` for the decisions behind this.

## 2. What you need

| Need | Detail | Source |
|---|---|---|
| A Linux server with systemd and `sudo` | The scripts use `systemctl`, `sudo tee` and `sudo -n -u postgres` | `deploy/*.sh`, `sutradhar_db/store.py` |
| PostgreSQL with PL/Python | Used so far with PostgreSQL 16 and the Debian/Ubuntu packages `postgresql-16` and `postgresql-plpython3-16`. The first migration creates the extension `plpython3u` | `db/migrations/0001_core.sql` |
| `python3-cryptography` for the system Python | The database's own signature check (`sutradhar.ed25519_verify`) imports it inside PostgreSQL | `db/migrations/0001_core.sql` |
| Python and a virtual environment on the server | Packages: `requirements.txt` (`psycopg[binary,pool]>=3.1`, `cryptography>=41`, `fastapi>=0.115`, `uvicorn>=0.30`, `jinja2>=3.1`, `python-multipart>=0.0.9`). For tests also `requirements-dev.txt` (`pytest>=8`, `httpx>=0.27`) | `requirements.txt`, `requirements-dev.txt` |
| Python on the second machine | Only `cryptography>=41` for a runner. The standby console adds `fastapi`, `uvicorn`, `jinja2`, `python-multipart` | `deploy/install-laptop.ps1`, `deploy/install-standby.ps1` |
| The official CLIs | `claude` and/or `codex`, installed and signed in by you, as the user the runner runs as. Sutradhar never installs, updates or signs in a CLI, and never reads a login token | `README.md`, `docs/DESIGN.md` (terms guardrails) |
| `git` | For the checkout, and for the nightly ticket export | `deploy/nightly.sh` |
| Optional: `tmux` and `systemd-run` (Linux), Windows Terminal (`wt`) and PowerShell 7 (`pwsh`) (Windows) | Only for full interactive sessions (`sut open`) | `sutradhar_agent/sessions.py`, `docs/SESSIONS.md` |
| Optional: `cloudflared` and a Cloudflare account with Access | Only for a public name | section 9 |

Notes:

- No API key belongs in any service environment. The runner removes every variable that starts with `ANTHROPIC_`, `OPENAI_` or `CLAUDE` from the environment of what it starts (`sutradhar_agent/adapters.py`).
- PostgreSQL keeps its package defaults. Writers connect to `127.0.0.1:5432` with a password. Nothing else needs to reach the database.
- On a shared server, install packages with `NEEDRESTART_SUSPEND=1` and check the journal for restarts afterwards (`docs/ops/MISTAKES.md`).

## 3. The layout the scripts expect on the server

The `deploy/` scripts and unit files hard-code these paths under the home folder of the user that runs the services.

| Path | What |
|---|---|
| `~/sutradhar/app` | The checkout of this repository. Scripts are run from here |
| `~/sutradhar/venv` | The Python virtual environment |
| `~/sutradhar-data` | The private data folder (`NG_NEXT_SUTRADHAR_DATA`) |
| `~/sutradhar/archive/<runner>/<cli>/...` | The session archive (override: `NG_NEXT_SUTRADHAR_ARCHIVE`) |
| `~/sutradhar/backups/nightly` | Nightly dumps (override: `NG_NEXT_SUTRADHAR_BACKUPS`) |
| `~/sutradhar/export/tickets` | Nightly export of every ticket as a file, in a local git repository |
| `~/sutradhar/files/<id>/<name>` | Files given through the console or attached by agents |
| `~/.config/sutradhar/writers/<name>.json` | One credential file per writer: signing key and database password, mode 600 (override: `NG_NEXT_SUTRADHAR_KEYS`) |
| `~/.config/sutradhar/` | Also `console.json`, `console-setup-code`, `push-key.json`, `tunnel-token`, `sessions/<job id>/` (override for the console's files: `NG_NEXT_SUTRADHAR_CONF`) |
| `~/.local/state/sutradhar/` | A runner's state: what it has shipped, proofs that the check is called, routine script state (override: `NG_NEXT_SUTRADHAR_STATE`) |

## 4. The private data folder

Nothing private is kept in the repository. It lives in the database and in the folder named by `NG_NEXT_SUTRADHAR_DATA`. Each machine has its own.

| In the folder | What | Format |
|---|---|---|
| `settings.json` | How this installation behaves. Every key has a default | `docs/SETTINGS.md`, and the table below |
| `agents/<name>.md` | One profile per named agent | Header of `sutradhar_agent/profiles.py` |
| `rules/<area>.md` | Standing rules. A profile lists the files loaded on every call; `sut rules AREA` prints one | `docs/ARCHITECTURE.md`, decision 8 |
| `routines/<name>.md` | One file per scheduled routine | Header of `sutradhar_console/routines.py`, `docs/ROUTINES.md` |
| `routines/scripts/` | Your own scripts that stand in front of a routine | `docs/ROUTINES.md` |
| `reference/folder-map.json` | Which folder on one machine is which folder on the other. Optional | Header of `sutradhar_agent/threads/pathmap.py` |
| `state/NOW.md`, `state/INFRA.md` | Your own notes on this installation: what runs where, since when. A convention; nothing depends on them | |
| `tickets/` | Ticket files, only if you import some (`python -m sutradhar_db import`) | `docs/LEDGER-FORMAT.md` |
| `working-copy/` | Second machine only: `tickets/`, `agents/`, `rules/`, `gate-rules.json`, `SYNCED`. Written by the runner | `sutradhar_agent/local.py` |

On the server, `agents/` and `rules/` are the originals. A second machine's working copy mirrors them exactly, so edit them on the server.

Keys in `settings.json` that code reads:

| Key | What |
|---|---|
| `console_url` | The console's address for runners, agents and `sut`. `NG_NEXT_SUTRADHAR_URL` comes first |
| `timezone` | Zone for routine schedules and reminders. UTC if not set |
| `machines` | Your names for your machines, each mapped to a runner name. Used by `sut open --on NAME` |
| `access`, `access_standby` | Sign-in through Cloudflare Access: `hostname`, `team`, `aud`, `email`, optional `password_login` |
| `writer_required_from` | Only for the file checker `tools/sutradhar.py`; see `docs/LEDGER-FORMAT.md` |
| `mail_app_config` | Only for `tools/mail_watch.py`; see its header |
| `server_name`, `per_agent`, `parallel`, `job_timeout_seconds`, `poll_seconds`, `stale_job_minutes`, `runner_quiet_seconds`, `reviewer_agent`, `runners` | See `docs/SETTINGS.md` for each, its default and the order in which values are taken |

A minimal file for the second machine:

```json
{
  "console_url": "http://<server>:8747"
}
```

## 5. Install the database and the console on the server

Do this as the user that will own the files and run the services. That user needs `sudo`.

1. Install PostgreSQL, PL/Python and `python3-cryptography` (section 2). Leave PostgreSQL's configuration as it is.
2. Put the code and the Python environment in place. No script does this step:

   ```sh
   git clone <repository-url> ~/sutradhar/app
   python3 -m venv ~/sutradhar/venv
   ~/sutradhar/venv/bin/pip install -r ~/sutradhar/app/requirements.txt
   ```

3. Make the data folder: `mkdir -m 700 ~/sutradhar-data`. Add a `settings.json` if you want a `timezone` or other keys.
4. Run the installer from the repository root:

   ```sh
   cd ~/sutradhar/app
   sh deploy/install-console.sh
   ```

What `deploy/install-console.sh` does, in order. It is safe to repeat.

| Step | Command it runs | Effect |
|---|---|---|
| 1 | `python -m sutradhar_db init` | Creates the database `sutradhar` if missing and applies every migration in `db/migrations/` not yet applied |
| 2 | `writer-add console --kind script --relay` | The console's own writer: a database login, a signing key, and the right to store writes signed by others |
| 3 | `key-new owner`, then `writer-add owner --kind owner --pubkey ...` | The owner's signing key, held by the console. No database login |
| 4 | `mkdir -p ~/sutradhar-data/agents` | |
| 5 | Writes `/etc/systemd/system/sutradhar-console.service` from `deploy/sutradhar-console.service` | Fills in the user and home folder |
| 6 | `systemctl daemon-reload`, `enable`, `restart`, `is-active` | The service `sutradhar-console` runs and starts at boot |

Administrative database work goes through `sudo -n -u postgres psql` (override: `NG_NEXT_SUTRADHAR_ADMIN_PSQL`). `-n` means it never asks for a password, so the service user must be allowed to run it without one.

The console listens on **port 8747, all interfaces, plain HTTP** (`uvicorn sutradhar_console.app:app --host 0.0.0.0 --port 8747`). Allow that port only from the networks your own devices and runners are on. Check it:

```sh
systemctl is-active sutradhar-console
curl http://127.0.0.1:8747/api/health      # {"ok": true, "version": "..."}
journalctl -u sutradhar-console
```

## 6. First sign-in to the console

1. Open `http://<server>:8747/` in a browser on a network that can reach the port. With no password set you land on `/setup`.
2. The page asks for a one-time code. It is in `~/.config/sutradhar/console-setup-code` on the server. Only someone who can read that file can claim the console.
3. Choose a password of at least 12 characters. The code file is deleted. The password hash and the sessions are kept in `~/.config/sutradhar/console.json`, mode 600.

A session lasts 90 days. After 8 failed attempts in five minutes, sign-in waits five minutes. Once an `access` block is in `settings.json` (section 9), the password sign-in is off unless that block holds `"password_login": true`.

## 7. Writers, agents and their keys

Every write is signed. A writer is a name (lower case letters, digits, hyphens), a kind (`owner`, `agent` or `script`) and one or more Ed25519 keys. See `docs/DATABASE.md`.

| Case | Command | Where |
|---|---|---|
| A writer that works on the server | `python -m sutradhar_db writer-add NAME --kind agent` | The server. Makes the credential file, a database login `sut_<name>` and registers the key |
| A key for a writer on another machine | `python -m sutradhar_db key-new NAME` | That machine. Prints the public key and the command for the server |
| Registering that key | `python -m sutradhar_db writer-add NAME --kind KIND --pubkey HEX` | The server. Records the key only; no login |

Run these from `~/sutradhar/app` with the venv's Python. A writer may have several keys, one per machine. The console learns a new key on the first request signed with it; no restart is needed.

To add a named agent:

1. Write `~/sutradhar-data/agents/<name>.md` on the server. The fields are `name` (equal to the file name), `title`, `cli` (`claude` or `codex`), `model`, `mode`, `runner` (which runner takes its jobs), `cwd`, `rules`, `lanes`, then the brief. See the header of `sutradhar_agent/profiles.py`.
2. Register a writer of the same name with `--kind agent`.
3. Give it a key on every machine whose runner will run it (`key-new` there, `writer-add ... --pubkey` on the server). Without one the job fails with "agent NAME has no signing key on RUNNER".

`mode` is passed to the `claude` CLI as `--permission-mode`. For `codex` it is a sandbox mode; with none, codex is started without its own sandbox and approvals, with the check before commands in front of it. Read `docs/GATE.md` before you rely on that check.

## 8. Runners

A runner's name must start with `runner-`. The search store tells machines apart by that name: a runner whose name contains `laptop` is counted as the second machine, any other as the first (`sutradhar_memory/load.py`).

Before a runner starts agent work it proves, with a real test call of each CLI, that the check before commands is called. This happens once per CLI version and once a day, and uses a small amount of your plan. If the proof fails, no agent work starts on that machine and the reason is reported (`docs/GATE.md`).

### On the server

```sh
cd ~/sutradhar/app
sh deploy/install-runner.sh [NAME]        # default name: runner-home
```

It makes the runner's key, registers it as a `script` writer, writes `/etc/systemd/system/sutradhar-runner.service` from `deploy/sutradhar-runner.service`, and enables and restarts the service `sutradhar-runner`. Safe to repeat.

The unit sets `NG_NEXT_SUTRADHAR_URL=http://127.0.0.1:8747` and a fixed `PATH`: `~/.local/bin`, `~/.npm-global/bin`, `/usr/local/bin`, `/usr/bin`, `/bin`. The CLIs must be found on it. If yours are installed elsewhere, edit the unit. Logs: `journalctl -u sutradhar-runner`.

### On a second machine, Windows

1. Check out the repository. Set `NG_NEXT_SUTRADHAR_DATA` for your user to a folder of your choice, and put a `settings.json` with `console_url` in it.
2. From the repository root in PowerShell, with no administrator rights:

   ```powershell
   .\deploy\install-laptop.ps1 -Snapshots <folder for snapshots> [-Name runner-laptop]
   ```

3. Register the public key it prints, on the server: `python -m sutradhar_db writer-add <name> --kind script --pubkey HEX`.
4. Start it: `Start-ScheduledTask -TaskName 'Sutradhar runner'`.

What the script does: makes `.venv` in the repository folder if missing, installs `cryptography>=41`, makes the runner's key, creates the snapshots folder, sets `NG_NEXT_SUTRADHAR_OUTBOX=1` for your user, and registers the scheduled task "Sutradhar runner" (starts at logon). The task runs:

```
.venv\Scripts\pythonw.exe -m sutradhar_agent.runner --name <name> --parallel 3 --working-copy --snapshots "<folder>" --log "%LOCALAPPDATA%\sutradhar\runner.log"
```

| Second machine | Where |
|---|---|
| Keys | `%USERPROFILE%\.config\sutradhar\writers\` |
| Outbox, sync state, log | `%LOCALAPPDATA%\sutradhar\` (`outbox\`, `outbox\refused\`, `sync.json`, `runner.log`) |
| Working copy | `<data folder>\working-copy\` |
| Snapshots | `<snapshots folder>\dumps\` (14 kept) and `<snapshots folder>\archive\` |

The second machine accepts no incoming connection. Everything is a request it makes to the console.

### On a second machine, Linux

No script covers this. `deploy/install-runner.sh` registers the key in the local database, so it only fits the server. The pieces are the same as on Windows: a checkout, a Python environment with `cryptography`, `key-new runner-<name>` and its registration on the server, `NG_NEXT_SUTRADHAR_DATA` with `console_url`, and the runner started with `--working-copy` and, if wanted, `--snapshots DIR`. See `python -m sutradhar_agent.runner -h` for the flags and `deploy/sutradhar-runner.service` for a unit to adapt.

### Using `sut` by hand

`bin/sut` (or `bin\sut.cmd`) needs `NG_NEXT_SUTRADHAR_WRITER` (a writer with a key on this machine), a console address (`NG_NEXT_SUTRADHAR_URL`, or `console_url` in the data folder's `settings.json`), `PYTHONPATH` set to the repository, and a Python that has `cryptography` (`NG_NEXT_SUTRADHAR_PYTHON`). `sut -h` lists every command.

## 9. Optional parts

### Nightly dump and ticket export (server)

```sh
cd ~/sutradhar/app
sh deploy/install-nightly.sh
```

It registers the writer `export`, installs `sutradhar-nightly.service` and `sutradhar-nightly.timer`, enables the timer and runs the job once. Each night at 02:30 local time (caught up after downtime), `deploy/nightly.sh`:

- dumps the database to `~/sutradhar/backups/nightly/sutradhar-YYYY-MM-DD.dump`, checks the dump is readable, and keeps the newest 14;
- writes every ticket as a file into `~/sutradhar/export/tickets/`, a local git repository with one commit per changed night.

A second machine started with `--snapshots` fetches the newest dump and mirrors the session archive.

### A public name through a Cloudflare tunnel, behind Cloudflare Access

Without this the console is reachable only on your private networks. With it, the console is reachable under `https://<console.your-domain>` after a sign-in at Cloudflare, and the console itself verifies that sign-in on every request (`sutradhar_console/access.py`). Notifications to your devices need the console under HTTPS, so they need this too.

You need: a zone for `<your-domain>` on your Cloudflare account, Cloudflare Access with exactly one identity provider of the type you name, and `cloudflared` on the server at `/usr/local/bin/cloudflared`.

1. On a machine that holds your Cloudflare credential, run `deploy/cf_access_setup.py`. It reads the credential from a file; the header of the script says which file and in what form.

   ```sh
   python deploy/cf_access_setup.py --hostname <console.your-domain> --email <you@your-domain> --out <dir>                 # reports only
   python deploy/cf_access_setup.py --hostname <console.your-domain> --email <you@your-domain> --out <dir> --apply --dns
   ```

   | Flag | Meaning |
   |---|---|
   | `--apply` | Make changes. Without it the script only reports |
   | `--dns` | Also create the proxied DNS record, last |
   | `--origin` | Where the tunnel sends requests. Default `http://127.0.0.1:8747` |
   | `--idp-type` | Identity provider type to allow, as Cloudflare names it. See the script for the default |
   | `--out` | Where the two result files go. Give it; see the script for the default |
   | `--block` | `access` (main console, default) or `access_standby` |

   It creates, only if missing: a tunnel, its route, an Access application with a 24 hour session, one rule that allows exactly the address you gave, and the DNS record. It writes `tunnel-token` and `access-settings.json` into `--out`.
2. Copy `tunnel-token` to `~/.config/sutradhar/tunnel-token` on the server. Copy the `access` block from `access-settings.json` into `~/sutradhar-data/settings.json`.
3. On the server: `sh deploy/install-tunnel.sh`. It refuses to go on without the token or with an incomplete `access` block, installs and starts the service `sutradhar-tunnel`, and prints how many tunnel connections registered.

The tunnel only dials out and opens no port. Sign-ins and refusals are logged: `journalctl -u sutradhar-console | grep access:`. To undo: delete the DNS record, the Access application and the tunnel at Cloudflare, then `sudo systemctl disable --now sutradhar-tunnel` and delete the unit file and the token.

### The standby console (second machine, Windows)

A small console on the second machine for when the server cannot be reached. It listens on `127.0.0.1` only and is reached under its own public name through a tunnel that machine dials out. It reads the working copy. An answer given there is signed with the owner's key on that machine and waits in the outbox. It takes answers on tickets only, and only while the server is unreachable.

1. Make its name: run `deploy/cf_access_setup.py` as above with `--hostname <standby.your-domain> --block access_standby --out <dir>`.
2. After `install-laptop.ps1`, from the repository root:

   ```powershell
   .\deploy\install-standby.ps1 -TunnelToken <dir>\tunnel-token -AccessSettings <dir>\access-settings.json
   ```

   It installs the extra packages, downloads `cloudflared.exe` for your user (accepted only with Cloudflare's code signature), moves the token to `%USERPROFILE%\.config\sutradhar\standby-tunnel-token`, merges the `access_standby` block into `settings.json`, and registers the scheduled task "Sutradhar standby". `-Port` changes the port (default 8747).
3. Start it: `Start-ScheduledTask -TaskName 'Sutradhar standby'`. Log: `%LOCALAPPDATA%\sutradhar\standby.log`.
4. Open the standby's public name and sign in. The owner's key for that machine is made at the first sign-in (`owner.kept.json`, under Windows data protection for your account). Until the key is registered, the page shows the command to run on the server, with the key filled in: `python -m sutradhar_db writer-add owner --kind owner --pubkey HEX`. Then open the page once while the server is reachable; it checks by itself.

### Notifications

In the console, open Activity on each device, press "Turn on for this device", allow it in the browser, then "Send a test". The console's own push key is made on first use (`~/.config/sutradhar/push-key.json`). Failures are logged as `push:` lines. See `sutradhar_console/push.py`.

### Routines, sessions, search, thread sync

| Part | Read |
|---|---|
| Scheduled routines and reminders | `docs/ROUTINES.md` |
| Full interactive sessions (`sut open`) | `docs/SESSIONS.md`. The runner records the folder as trusted in the CLI's own file first, keeping a copy |
| Search over the ledger, files and session history | `docs/SEARCH.md`. The console keeps the store current. `NG_NEXT_SUTRADHAR_MEMORY=0` turns that off |
| Carrying session threads between two machines | `python -m sutradhar_agent.threads -h`, `sutradhar_agent/threads/sync.py` |

## 10. Day to day

On the server, run commands from `~/sutradhar/app` with `NG_NEXT_SUTRADHAR_DATA` set and the venv's Python. `NAME` after `--as` is any writer with a database login on this machine; `console` exists after the install.

| Task | Command |
|---|---|
| Check signatures, hash chains and state | `python -m sutradhar_db verify --as NAME` (exits non-zero on any problem) |
| Counts | `python -m sutradhar_db stats --as NAME` |
| One ticket with its events | `python -m sutradhar_db show T-0001 --as NAME [--fields]` |
| Recompute every ticket from its events | `python -m sutradhar_db rebuild` |
| Write every ticket as a file | `python -m sutradhar_db export DIR --as NAME` |
| The ledger from a command line | `sut tickets --status waiting-owner`, `sut -h` |
| The search store | `python -m sutradhar_memory counts`, `verify`, `load`; see `python -m sutradhar_memory -h` |
| Logs | `journalctl -u sutradhar-console`, `-u sutradhar-runner`, `-u sutradhar-tunnel`, `-u sutradhar-nightly` |

`--db NAME` or `NG_NEXT_SUTRADHAR_DB` picks another database; the default is `sutradhar`.

### Tests

```sh
~/sutradhar/venv/bin/pip install -r requirements-dev.txt
python -m pytest -q tests
```

Most tests need a local PostgreSQL and the administrative `psql`, so they run on the server. They create and drop a throwaway database of their own and do not touch `sutradhar`. Run them as their own step and read the result before you commit or ship (`docs/ops/MISTAKES.md`).

### Dump and restore

```sh
sudo -u postgres pg_dump -Fc sutradhar > ~/sutradhar/backups/NAME.dump
sudo -u postgres psql -c "create database SCRATCH encoding 'UTF8' template template0"
sudo -u postgres pg_restore --exit-on-error -d SCRATCH < ~/sutradhar/backups/NAME.dump
```

The restore shown goes into a scratch database, which is how a dump is proven. The session archive and `~/sutradhar/files` are files on disk and are not in a dump.

### Updating and applying migrations

1. Wait until no job is running (below).
2. Take a dump.
3. Bring `~/sutradhar/app` to the new commit. Install any new packages from `requirements.txt`.
4. `sh deploy/install-console.sh`. It applies new migrations (`python -m sutradhar_db init`; each migration runs in one transaction and is recorded in `sutradhar.schema_migrations`) and restarts the console.
5. `sudo systemctl restart sutradhar-runner`, and restart the runner on the second machine.
6. Check `/api/health` shows the new version, and run `verify`.

### Restarting safely: only when no job is running

A job in progress has the state `claimed` in the table `sutradhar.jobs`:

```sh
sudo -u postgres psql -d sutradhar -c "select count(*) from sutradhar.jobs where state = 'claimed'"
```

Restart only when that is 0 and no routine is due in the next minute.

| If you restart anyway | What happens | Source |
|---|---|---|
| The runner, during a `claude` job | The job is put back after three minutes and carries on in its own session | `docs/SURVIVE.md` |
| The runner, during a `codex` job | The job starts again from the beginning | `docs/SURVIVE.md` |
| The same job cut off three times | It is given up and the owner is told | `docs/SURVIVE.md` |
| The console, in a minute a routine is due | That run is skipped, not caught up | `docs/ROUTINES.md` |
| The runner, while a session opened with `sut open` is up on Linux | The session survives; it runs in a unit of its own | `docs/SESSIONS.md` |

Commands: `sudo systemctl restart sutradhar-console`, `sudo systemctl restart sutradhar-runner`. Note that `install-console.sh` and `install-runner.sh` restart their service every time they run.

## 11. Environment variables

Every variable the tool reads or sets carries the prefix `NG_NEXT_`, so that none can collide with a variable of another program. The variables for the Cloudflare setup script (`CLOUDFLARE_API_TOKEN`, or `CLOUDFLARE_EMAIL` and `CLOUDFLARE_API_KEY`) are that provider's own names and have no prefix.

| Variable | Meaning | Default |
|---|---|---|
| `NG_NEXT_SUTRADHAR_DATA` | The private data folder | none; required |
| `NG_NEXT_SUTRADHAR_WRITER` | Which writer a process is | none |
| `NG_NEXT_SUTRADHAR_URL` | The console's address | `console_url` in `settings.json` |
| `NG_NEXT_SUTRADHAR_RUNNER` | A runner's name, instead of `--name` | none |
| `NG_NEXT_SUTRADHAR_PYTHON` | The Python `bin/sut` uses | `python3` (`python` on Windows) |
| `NG_NEXT_SUTRADHAR_OUTBOX` | `1`: writes wait in an outbox when the server is unreachable | off |
| `NG_NEXT_SUTRADHAR_DB`, `NG_NEXT_SUTRADHAR_DB_HOST`, `NG_NEXT_SUTRADHAR_DB_PORT` | The database | `sutradhar`, `127.0.0.1`, `5432` |
| `NG_NEXT_SUTRADHAR_ADMIN_PSQL` | The administrative `psql` command | `sudo -n -u postgres psql` |
| `NG_NEXT_SUTRADHAR_KEYS` | Folder of writer credential files | `~/.config/sutradhar/writers` |
| `NG_NEXT_SUTRADHAR_CONF` | The console's own config folder | `~/.config/sutradhar` |
| `NG_NEXT_SUTRADHAR_STATE` | A runner's state folder | `~/.local/state/sutradhar`; on Windows `%LOCALAPPDATA%\sutradhar` |
| `NG_NEXT_SUTRADHAR_ARCHIVE`, `NG_NEXT_SUTRADHAR_BACKUPS` | The archive, and the folder the newest dump is served from | section 3 |
| `NG_NEXT_SUTRADHAR_MEMORY` | `0`: the console does not keep the search store current | on |
| `NG_NEXT_SUTRADHAR_<KEY>` | Any key of `docs/SETTINGS.md`, in capitals | |

## 12. Removing it

Server:

1. `sudo systemctl disable --now sutradhar-runner sutradhar-console sutradhar-nightly.timer sutradhar-tunnel` (those you installed).
2. Delete their unit files in `/etc/systemd/system/`: `sutradhar-console.service`, `sutradhar-runner.service`, `sutradhar-nightly.service`, `sutradhar-nightly.timer`, `sutradhar-tunnel.service`. Then `sudo systemctl daemon-reload`.
3. Remove any firewall rule you added for port 8747.
4. What is left is data: the PostgreSQL database `sutradhar`, the logins `sut_*` and the group roles `sutradhar_owner`, `sutradhar_writer` and `sutradhar_relay` (roles are cluster-wide), and the folders `~/sutradhar/`, `~/sutradhar-data/`, `~/.config/sutradhar/` and `~/.local/state/sutradhar/`. Keep a dump and a copy of the folders before deleting anything: the archive and the data folder cannot be made again from the repository.

Second machine (Windows):

1. `Unregister-ScheduledTask -TaskName "Sutradhar runner" -Confirm:$false`, and the same for "Sutradhar standby".
2. Remove the user variable `NG_NEXT_SUTRADHAR_OUTBOX`.
3. What is left: `.venv` in the repository folder, `%LOCALAPPDATA%\sutradhar\`, `%USERPROFILE%\.config\sutradhar\`, the snapshots folder and the data folder.

Cloudflare, if used: delete the DNS record, the Access application and the tunnel for each name.

## 13. Limits of an installation, stated plainly

- Every writer's credential file on the server is readable by the one user that runs everything. The database refuses a writer that claims another's name, but a process running as that user could read another writer's file.
- Port 8747 is plain HTTP. Runners sign each request and send no password, but a browser password sign-in on that port travels unencrypted on your network.
- Through a public name, Cloudflare ends the encryption and can read what passes.
- The owner's signing key is held by the console. It is as safe as the owner's sign-in and the service user's files.
- The check before commands is a net, not a proof. Read "Limits, stated plainly" in `docs/GATE.md`.
- Loss of both machines at once loses the data, unless you copy the dumps and the archive elsewhere yourself.

## 14. Not confirmed from the code

- **Creating the server's Python environment.** No script does it. The `venv` and `pip install -r requirements.txt` commands in section 5 are the plain way; the scripts only assume `~/sutradhar/venv` exists.
- **Minimum versions.** No file states a minimum Python or PostgreSQL version. It has been used so far with Python 3.12 and PostgreSQL 16 on the server.
- **The sudo rule.** The code needs `sudo -n -u postgres psql` and, for the nightly job, `sudo -n -u postgres pg_dump` to work without a password. How to grant that is not in the repository.
- **Firewall.** The unit listens on all interfaces. Which rules to add is yours to decide; none are scripted.
- **A Linux second machine.** Described from the runner's flags; no script and no test covers it.
- **Stopping the Windows runner.** The scripts show how to start and unregister the task. Stopping it for a restart (`Stop-ScheduledTask`) is standard PowerShell, not taken from the files.
- **Restoring a dump into a new cluster.** Only a restore into a scratch database on the same cluster is recorded. Logins and group roles are cluster-wide and are not in a `pg_dump` of one database, so a new cluster needs them made first.
- **Dropping the database and roles on removal.** The commands are not in the repository.
- **The "no job is running" query.** It is derived from the schema (`db/migrations/0001_core.sql`, `0002_relay_messages_jobs.sql`); the repository has no command for it.
- **`cf_access_setup.py` against a live account.** The script takes its credential from the environment (`CLOUDFLARE_API_TOKEN`, or `CLOUDFLARE_EMAIL` and `CLOUDFLARE_API_KEY`). The token form was written from the provider's documentation and has not been run against a live account.
- **The header of `db/migrations/0001_core.sql`** names `python -m sutradhar_db migrate`. There is no such command; `init` applies migrations.
- **Version.** Written against 0.9.42. The key list in section 4 is a summary; `docs/SETTINGS.md` is the source.
