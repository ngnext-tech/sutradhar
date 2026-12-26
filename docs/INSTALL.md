# Installing and running Sutradhar

This guide is for someone who has never seen a running installation, and for the agent that installs it for them: `SETUP-PROMPT.md` at the top of the repository tells an agent the order, what to ask its owner and how to check each step. The guide covers one always-on Linux machine ("the server") and, optionally, one more machine ("the second machine"). The server can be a Windows PC: Sutradhar's server part runs inside WSL (see "On Windows: the server in WSL" in section 2). A Windows PC can also be the second machine, with a runner and the standby console; the standby belongs only on a PC other than the server's. Every command, path, service name and flag below comes from the files in this repository. Where a file is the better source, the text says "see" and names it.

One command says whether an installation is in order, check by check, and what to do about a check that fails:

```sh
cd ~/sutradhar/app
NG_NEXT_SUTRADHAR_DATA=~/sutradhar-data ~/sutradhar/venv/bin/python -m sutradhar_agent.doctor
```

It changes nothing. `--json` prints the same for a program to read; the exit code is 1 while a check fails. See the header of `sutradhar_agent/doctor.py`.

Comments and some file names in `deploy/` still use the first installation's own names for the two machines. `deploy/install-laptop.ps1`, for example, is the script for the second machine.

## 1. The shape

| Part | Where it runs | What it is |
|---|---|---|
| PostgreSQL | the server | The ledger, the messages, the job queue, the search store |
| Console | the server | A web app on an address and port you choose at install time (`127.0.0.1` and 8747 unless you say otherwise). The owner's pages, and the API that runners and agents call |
| Runner | each machine | Takes jobs from the console and starts the official `claude`, `codex` or `grok` CLI. It only dials out; while a Codex sign-in of another machine waits, it also listens on its own machine's own address (127.0.0.1) for the browser's return (`docs/TOOLS.md`) |
| Session archive | the server | Raw transcript files, sent by each runner whose machine's owner said so (`copy_transcripts`, section 8). Nothing is sent until then |
| Working copy, outbox, snapshots | the second machine | A copy of the tickets, profiles and rules; writes made while the server is unreachable; nightly dumps |

See `docs/ARCHITECTURE.md` for the decisions behind this.

## 2. What you need

| Need | Detail | Source |
|---|---|---|
| A Linux server with systemd and `sudo` | The scripts use `systemctl`, `sudo tee` and `sudo -n -u postgres`. Installed and tested on Ubuntu 24.04 with Python 3.12 and PostgreSQL 16; nothing older has been tried. Python 3.11 or later is needed on every machine with a runner (the check before commands is started with `python -P`; on an older one it cannot start, and no agent work runs) | `deploy/*.sh`, `sutradhar_db/store.py` |
| PostgreSQL with PL/Python | Used so far with PostgreSQL 16 and the Debian/Ubuntu packages `postgresql-16` and `postgresql-plpython3-16`. The first migration creates the extension `plpython3u` | `db/migrations/0001_core.sql` |
| `python3-cryptography` for the system Python | The database's own signature check (`sutradhar.ed25519_verify`) imports it inside PostgreSQL | `db/migrations/0001_core.sql` |
| Python and a virtual environment on the server | The system package for making one (Debian and Ubuntu: `python3-venv`). Packages: `requirements.txt` says what is needed (`psycopg[binary,pool]>=3.1`, `cryptography>=41`, `fastapi>=0.115`, `uvicorn>=0.30`, `jinja2>=3.1`, `python-multipart>=0.0.9`) and `requirements.lock` says exactly which versions, with everything those need: install from the lock. For tests also `requirements-dev.txt` (`pytest>=8`, `httpx>=0.27`, `playwright>=1.47`, `ruff>=0.17`) and its `requirements-dev.lock`; `deploy/prove.sh` makes the environment for them by itself | `requirements.txt`, `requirements.lock`, `requirements-dev.txt`, `requirements-dev.lock` |
| Optional: `pdftoppm` on the server (Debian and Ubuntu: the package `poppler-utils`) | The console shows a finished PDF by its first page. Without it the file is shown by its name and kind |
| Python on the second machine | Python 3.11 or later (the check before commands is started with `python -P`). Only `cryptography>=41` for a runner. The standby console adds `fastapi`, `uvicorn`, `jinja2`, `python-multipart`. A routine there that runs `tools/mail_watch.py` in a named time zone needs `tzdata` on Windows (UTC works without it) | `deploy/install-laptop.ps1`, `deploy/install-standby.ps1` |
| The official CLIs | `claude`, `codex` and/or `grok`, installed and signed in by you, as the user the runner runs as. Sutradhar installs none. It updates one or signs one in only at your press on the Tools page, with the tool's own command (`docs/TOOLS.md`), and never reads a login token | `README.md`, `docs/DESIGN.md` (terms guardrails) |
| `git` | For the checkout, and for the nightly ticket export | `deploy/nightly.sh` |
| Optional: `tmux` and `systemd-run` (Linux), Windows Terminal (`wt`) and PowerShell 7 (`pwsh`) (Windows) | Only for full interactive sessions (`sut open`) | `sutradhar_agent/sessions.py`, `docs/SESSIONS.md` |
| Optional: `cloudflared` and a Cloudflare account with Access | Only for a public name | section 9 |

Notes:

- No API key belongs in any service environment. The runner removes every variable that starts with `ANTHROPIC_`, `OPENAI_` or `CLAUDE` from the environment of what it starts (`sutradhar_agent/adapters.py`).
- PostgreSQL keeps its package defaults. Writers connect to `127.0.0.1:5432` with a password. Nothing else needs to reach the database.
- On a shared server, install packages with `NEEDRESTART_SUSPEND=1` and check the journal for restarts afterwards (`docs/ops/MISTAKES.md`).

### On Windows: the server in WSL

Windows itself cannot be the server: the database needs PostgreSQL's PL/Python and the services are systemd units. A Windows PC can still be the always-on machine, with the server part inside WSL:

1. Install Ubuntu 24.04 in WSL 2 (`wsl --install -d Ubuntu-24.04`) and check that systemd runs in it: `systemctl is-system-running` answers `running` or `degraded`. If it does not, add `[boot]` and `systemd=true` to `/etc/wsl.conf` and run `wsl --shutdown`.
2. Inside Ubuntu, follow this guide as on any Linux server, from section 3. `SETUP-PROMPT.md` works there unchanged.
3. To run agents with CLIs installed on Windows itself, add a runner there as a second machine (section 8), with the console's address as WSL gives it to Windows (`http://127.0.0.1:8747` through WSL's localhost forwarding, which is on by default; not yet tried with a runner). The runner installed inside Ubuntu by the set-up prompt is enough for CLIs installed there.
4. Do not install the standby console (section 9) on the same PC. It is for when the server cannot be reached, and on one PC the two go down together. It would also take the same address and port, so a browser or runner on Windows would reach it instead of the console.

What has been shown: from a clean Ubuntu 24.04 in WSL, an agent that knew only this repository installed it from `SETUP-PROMPT.md` twice, and the check command ended at exit 0 both times. What has not: staying up while Windows sleeps, restarts or closes WSL, which stops the server; and other devices reaching it. The console answers on the PC itself only. For a phone or another machine on your network, turn on WSL's mirrored networking and also install the console with `--host` set to the PC's address on your private network (section 5): mirrored networking alone does not open `127.0.0.1` to other devices. A public name (section 9) works too. Keep the PC awake.

A Mac has not been tried as the server.

## 3. The layout the scripts expect on the server

The `deploy/` scripts and unit files hard-code these paths under the home folder of the user that runs the services.

| Path | What |
|---|---|
| `~/sutradhar/app` | The checkout of this repository. Scripts are run from here |
| `~/sutradhar/venv` | The Python virtual environment |
| `~/sutradhar-data` | The private data folder (`NG_NEXT_SUTRADHAR_DATA`) |
| `~/sutradhar/archive/<runner>/<cli>/...` | The session archive (override: `NG_NEXT_SUTRADHAR_ARCHIVE`). Empty unless a runner copies transcripts (section 8) |
| `~/sutradhar/backups/nightly` | Nightly dumps (override: `NG_NEXT_SUTRADHAR_BACKUPS`) |
| `~/sutradhar/export` | A local git repository; the nightly export writes every ticket as a file into its folder `tickets/` |
| `~/sutradhar/files/<id>/<name>` | Files given through the console or attached by agents. A file given through the console is kept from the moment it arrives: also when the message it was for is never sent, or he takes it back off the message (`docs/CONSOLE.md`, a known limit) |
| `~/.config/sutradhar/writers/<name>.json` | One credential file per writer: signing key and database password, mode 600 (override: `NG_NEXT_SUTRADHAR_KEYS`) |
| `~/.config/sutradhar/` | Also `console.json`, `console-setup-code`, `push-key.json`, `tunnel-token`, `sessions/<job id>/`, `runner-settings-files.json` (which runner last said its machine's settings file cannot be read; it is read when the console starts, so to clear a line stop the console, remove the file, and start it) (override for the console's files: `NG_NEXT_SUTRADHAR_CONF`) |
| `~/.local/state/sutradhar/` | A runner's state: what it has shipped, proofs that the check is called, routine script state; on the server also the pass records of commits (`proved/`), the environments they were proved in (`prove-envs/`) and the records of what answered on the staging console (`staged/`) (override: `NG_NEXT_SUTRADHAR_STATE`) |

## 4. The private data folder

Nothing private is kept in the repository. It lives in the database and in the folder named by `NG_NEXT_SUTRADHAR_DATA`. Each machine has its own.

| In the folder | What | Format |
|---|---|---|
| `settings.json` | How this installation behaves. Every key has a default | `docs/SETTINGS.md`, and the table below |
| `agents/<name>.md` | One profile per named agent | Header of `sutradhar_agent/profiles.py` |
| `rules/<area>.md` | Standing rules. A profile lists the files loaded on every call; `sut rules AREA` prints one | `docs/ARCHITECTURE.md`, decision 8 |
| `routines/<name>.md` | One file per scheduled routine | Header of `sutradhar_console/routines.py`, `docs/ROUTINES.md` |
| `routines/scripts/` | Your own scripts that stand in front of a routine | `docs/ROUTINES.md` |
| `platforms/<name>.md` | One profile per place you post to: the voice, who drafts, who checks, what the check looks for | `docs/PLATFORMS.md` |
| `subjects/<name>.md` | One card per client and per project: who they are, where the work lives, who usually does it, your standing rules for it. Written on the console's page Clients and projects; earlier copies in `subjects/earlier/`, cards set aside in `subjects/removed/` | `docs/SUBJECTS.md` |
| `models.json` | The installation's model catalog: what each model is good at and the effort its makers give each kind of work. Optional; without it the shipped one applies. Every runner that keeps a working copy gets this one at each sync. One that cannot be used (it does not parse, or a model in it is not an object naming its tool and model) is not taken for none: the console says so at the top of every page and chooses from the shipped catalog meanwhile, and a runner keeps the copy it has. Changed only on your word (the check before commands asks) | `docs/ROUTING.md` |
| `reference/folder-map.json` | Which folder on one machine is which folder on the other. Optional | Header of `sutradhar_agent/threads/pathmap.py` |
| `state/NOW.md`, `state/INFRA.md` | Your own notes on this installation: what runs where, since when. A convention; nothing depends on them. `sut now` prints what is in flight from the ledger (each machine's version and the commit it runs from, open releases, running and held work, reviews and their verdicts, tools that cannot run, what waits on you), for the in-flight part of `NOW.md`; agents are told never to edit `NOW.md` and to note their ticket instead, so it has one writer | |
| `tickets/` | Ticket files, only if you import some (`python -m sutradhar_db import`) | `docs/LEDGER-FORMAT.md` |
| `settings-backups/` | Written by the tool: the file as it was before each change made on the console's Settings page (the last 30), `changes.jsonl` (each change: when, who, which key, before and after), and `last-readable.json`, what the file last held, used while it cannot be read. Only the owner changes it | `docs/SETTINGS.md` |
| `working-copy/` | Second machine only: `tickets/`, `agents/`, `rules/`, `gate-rules.json`, `models.json` (the server's catalog), `SYNCED`. Written by the runner | `sutradhar_agent/local.py` |

On the server, `agents/` and `rules/` are the originals. A second machine's working copy mirrors them exactly, so edit them on the server.

Keys in `settings.json` that code reads:

| Key | What |
|---|---|
| `console_url` | The console's address for runners, agents and `sut`. `NG_NEXT_SUTRADHAR_URL` comes first |
| `timezone` | Zone for routine schedules and reminders. UTC if not set, or if the name is not one the machine knows (every page of the console then says so) |
| `copy_transcripts` | Whether the runner on this machine copies session transcripts to the server: `all` or `none`. Not set, nothing is copied (section 8) |
| `machines` | Your names for your machines, each mapped to a runner name. Used by `sut open --on NAME` |
| `access`, `access_standby` | Sign-in through Cloudflare Access: `hostname`, `team`, `aud`, `email`, optional `password_login` |
| `writer_required_from` | Only for the file checker `tools/sutradhar.py`; see `docs/LEDGER-FORMAT.md` |
| `mail_app_config` | Only for `tools/mail_watch.py`; see its header |
| `server_name`, `per_agent`, `parallel`, `job_timeout_seconds`, `poll_seconds`, `stale_job_minutes`, `runner_quiet_seconds`, `reviewer_agent`, `runners` | See `docs/SETTINGS.md` for each, its default and the order in which values are taken |

A minimal file for the second machine, with its owner's answer about transcripts:

```json
{
  "console_url": "http://<server>:<port>",
  "copy_transcripts": "none"
}
```

## 5. Install the database and the console on the server

Do this as the user that will own the files and run the services. That user needs `sudo`.

1. Install PostgreSQL, PL/Python, `python3-cryptography` and `python3-venv` (section 2). Leave PostgreSQL's configuration as it is. On Debian or Ubuntu:

   ```sh
   sudo apt-get update
   sudo DEBIAN_FRONTEND=noninteractive apt-get install -y postgresql python3-cryptography python3-venv git
   sudo DEBIAN_FRONTEND=noninteractive apt-get install -y "postgresql-plpython3-$(psql --version | sed -E 's/[^0-9]*([0-9]+).*/\1/')"
   ```

   The second command picks the PL/Python package of the PostgreSQL version that was just installed. On a server that runs other things, put `NEEDRESTART_SUSPEND=1` beside `DEBIAN_FRONTEND` as well (the note in section 2).
2. Let the service user reach PostgreSQL's administrator without a password. The tool runs `sudo -n -u postgres psql` for administrative work (creating the database, applying migrations, registering a writer) and, for the nightly dump, `sudo -n -u postgres pg_dump`; `-n` means it never asks. A user who already has `sudo` without a password needs nothing more. Otherwise add one rule, with your user's name in place of `<user>`:

   ```sh
   echo '<user> ALL=(postgres) NOPASSWD: /usr/bin/psql, /usr/bin/pg_dump' | sudo tee /etc/sudoers.d/sutradhar >/dev/null
   sudo chmod 440 /etc/sudoers.d/sutradhar
   sudo visudo -cf /etc/sudoers.d/sutradhar          # must say "parsed OK"
   sudo -n -u postgres psql -Atc "select 1"          # must print 1
   ```
3. Put the code and the Python environment in place. No script does this step:

   ```sh
   git clone https://github.com/ngnext-tech/sutradhar ~/sutradhar/app
   python3 -m venv ~/sutradhar/venv
   ~/sutradhar/venv/bin/pip install --no-deps -r ~/sutradhar/app/requirements.lock
   ```

4. Make the data folder: `mkdir -m 700 ~/sutradhar-data`. Add a `settings.json` in it if you want a `timezone` or other keys; with none, every setting has its default. Decide here whether this machine's session transcripts are to be copied into the archive and the search store (`copy_transcripts`: `all` or `none`; section 8 says what that covers). Left out, nothing is copied. For example:

   ```json
   {
     "timezone": "Europe/Paris",
     "copy_transcripts": "none"
   }
   ```
5. Run the installer from the repository root:

   ```sh
   cd ~/sutradhar/app
   sh deploy/install-console.sh [--host ADDRESS] [--port NUMBER]
   ```

   | Flag | First install | Meaning |
   |---|---|---|
   | `--host` | `127.0.0.1` | The address the console listens on. `127.0.0.1` is this machine only. Give the server's own address on your private network if a second machine, or a browser on another device, must reach the console directly; `0.0.0.0` is every interface |
   | `--port` | `8747` | The port |

   Run again without them, the installer keeps what the installed service listens on.

What `deploy/install-console.sh` does, in order. It is safe to repeat.

| Step | Command it runs | Effect |
|---|---|---|
| 1 | `python -m sutradhar_db init` | Creates the database `sutradhar` if missing and applies every migration in `db/migrations/` not yet applied |
| 2 | `writer-add console --kind script --relay` | The console's own writer: a database login, a signing key, and the right to store writes signed by others |
| 3 | `key-new owner`, then `writer-add owner --kind owner --pubkey ...` | The owner's signing key, held by the console. No database login |
| 4 | `mkdir -p ~/sutradhar-data/agents` | |
| 5 | Writes `/etc/systemd/system/sutradhar-console.service` from `deploy/sutradhar-console.service` | Fills in the user, the home folder, the address and the port |
| 6 | `systemctl daemon-reload`, `enable`, `restart`, then waits for `/api/health` and prints `is-active` | The service `sutradhar-console` runs and starts at boot |

Administrative database work goes through `sudo -n -u postgres psql` (override: `NG_NEXT_SUTRADHAR_ADMIN_PSQL`).

The console speaks **plain HTTP** on the address and port you chose. On `127.0.0.1` only this machine reaches it: a browser elsewhere needs an SSH tunnel to that port (`ssh -L 8747:127.0.0.1:8747 <server>`, then open `http://127.0.0.1:8747/`), or a public name with sign-in (section 9). If you chose a wider address, allow the port only from the networks your own devices and runners are on; no firewall rule is scripted. Check it:

```sh
NG_NEXT_SUTRADHAR_DATA=~/sutradhar-data ~/sutradhar/venv/bin/python -m sutradhar_agent.doctor     # every check, with what to do on a failure
systemctl is-active sutradhar-console
journalctl -u sutradhar-console
```

The console's own answer is at `/api/health` on its address: `{"ok": true, "version": "...", "commit": "..."}`, the commit it runs from.

## 6. First sign-in to the console

1. Open the console's address in a browser that can reach it (section 5): `http://127.0.0.1:<port>/` on the server itself or through an SSH tunnel, `http://<server>:<port>/` if you chose a wider address. With no password set you land on `/setup`.
2. The page asks for a one-time code. It is in `~/.config/sutradhar/console-setup-code` on the server. Only someone who can read that file can claim the console.
3. Choose a password of at least 12 characters. The code file is deleted. The password hash and the sessions are kept in `~/.config/sutradhar/console.json`, mode 600.

A session lasts 90 days. After 8 failed attempts in five minutes, sign-in waits five minutes. Once an `access` block is in `settings.json` (section 9), the password sign-in is off unless that block holds `"password_login": true`. If a hand edit leaves `settings.json` unreadable, the console keeps the block it last read (after a restart too, from `settings-backups/last-readable.json`), so the password sign-in does not come back; every page says the file is broken until it is fixed.

After the first sign-in, the console's "Get started" page (`/welcome`; a new installation with no agent opens on it) lists what is still to do, each step with why it matters and a link to where it is done: Needed: the server's name, the answer about copying transcripts, the tool for Sutradhar's own small jobs, a first agent, a runner taking work. Advised: the chief, the agent that reads what goes out, notifications on a phone. It is read from the installation each time; its sidebar row stands while a needed step is open.

## 7. Writers, agents and their keys

Every write is signed. A writer is a name (lower case letters, digits, hyphens), a kind (`owner`, `agent` or `script`) and one or more Ed25519 keys. See `docs/DATABASE.md`.

| Case | Command | Where |
|---|---|---|
| A writer that works on the server | `python -m sutradhar_db writer-add NAME --kind agent` | The server. Makes the credential file, a database login `sut_<name>` and registers the key |
| A key for a writer on another machine | `python -m sutradhar_db key-new NAME` | That machine. Prints the public key and the command for the server |
| Registering that key | `python -m sutradhar_db writer-add NAME --kind KIND --pubkey HEX` | The server. Records the key only; no login |

Run these from `~/sutradhar/app` with the venv's Python: `python` in this guide's commands stands for `~/sutradhar/venv/bin/python`, since the system may have no command of that name. A writer may have several keys, one per machine. The console learns a new key on the first request signed with it; no restart is needed.

To add a named agent:

1. Write `~/sutradhar-data/agents/<name>.md` on the server. The fields are `name` (equal to the file name), `title`, `cli` (`claude`, `codex` or `grok`), `model` and `effort` (leave both empty for the picker to choose by the work, `docs/ROUTING.md`), `mode`, `runner` (the name of the runner that takes its jobs, `runner-home` for the server's unless you named it otherwise), `cwd`, `rules`, `lanes`, then the brief: a few sentences on who the agent is and how it works, given to the model on every call. See the header of `sutradhar_agent/profiles.py`.
2. Register a writer of the same name with `--kind agent`. On the server this also makes the agent's key there, so an agent whose runner is the server's needs nothing more.
3. For an agent that a runner on another machine will run, give it a key on that machine as well (`key-new` there, `writer-add ... --pubkey` on the server). Without one the job fails with "agent NAME has no signing key on RUNNER".

One profile may say `chief: true`: that agent stands first in the console and may hand work on and write new agents (`docs/CHIEF.md`). `model`, `mode`, `cwd`, `rules` and `lanes` may be left empty (`""`, `[]`); a lane is any word you sort tickets by. A profile is read when a job starts, so neither the console nor a runner needs a restart for a new or changed profile (the line "agents here" in a runner's log is written once, at its start). The check command lists the profiles that load and names a file that does not.

`mode` is passed to the `claude` CLI as `--permission-mode`. For `codex` it is a sandbox mode; with none, codex is started without its own sandbox and approvals, with the check before commands in front of it. Read `docs/GATE.md` before you rely on that check.

## 8. Runners

A runner's name must start with `runner-`. The search store tells machines apart by that name: a runner whose name contains `laptop` is counted as the second machine, any other as the first (`sutradhar_memory/load.py`).

### What a runner copies to the server, and only if you say so

A runner can copy the session transcripts of the model CLIs on its machine to the server, where they are kept unchanged in the archive and loaded into the search store. That is every session of Claude Code, Codex and Grok in the home folder of the user the runner runs as: the ones Sutradhar started, the ones you started by hand for other work, and the ones written before Sutradhar was installed. It reads only transcript files (for Grok also each session's summary and update log, which its CLI needs to list and resume the session on another machine), never a sign-in file, and sends them only to your own server.

It copies nothing until you have answered, per machine, in that machine's `settings.json`:

```json
{
  "copy_transcripts": "all"
}
```

`all` copies, `none` does not, and a file without the key copies nothing and makes the check command say that the owner has not been asked (the line `transcripts`). Without the copies, search still covers the ledger and Sutradhar's own files, but not session history, and there are no usage figures and no thread sync. The answer can be changed at any time and needs no restart. `docs/SETTINGS.md`, "Copying session transcripts", has the whole of it, including what stays on the server when you change your mind.

Before a runner starts agent work it proves, with a real test call of each CLI, that the check before commands is called. This happens once per CLI version and once a day, and uses a small amount of your plan. If the proof fails, no agent work starts on that machine and the reason is reported (`docs/GATE.md`).

### On the server

```sh
cd ~/sutradhar/app
sh deploy/install-runner.sh [NAME] [--url CONSOLE_ADDRESS]        # default name: runner-home
```

It makes the runner's key, registers it as a `script` writer, writes `/etc/systemd/system/sutradhar-runner.service` from `deploy/sutradhar-runner.service`, and enables and restarts the service `sutradhar-runner`. Safe to repeat.

The unit sets `NG_NEXT_SUTRADHAR_URL` to where the console installed on this machine listens (`--url` says otherwise) and a fixed `PATH`: `~/.local/bin`, `~/.npm-global/bin`, `/usr/local/bin`, `/usr/bin`, `/bin`. The CLIs must be found on it. If yours are installed elsewhere, edit the unit. Logs: `journalctl -u sutradhar-runner` (with `sudo` if your user may not read the system journal). Privileged commands the script runs: `sudo tee` to write the unit file, `sudo systemctl daemon-reload`, `enable` and `restart` for `sutradhar-runner`, and the administrative `psql` to register the runner's key.

### On a second machine, Windows

1. Check out the repository. Set `NG_NEXT_SUTRADHAR_DATA` for your user to a folder of your choice, and put a `settings.json` with `console_url` in it, and with `copy_transcripts` if this machine's transcripts are to be copied to the server (above).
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

The second machine accepts no incoming connection from another machine. Everything is a request it makes to the console. (Its runner listens on the machine's own address, 127.0.0.1, while a Codex sign-in of another machine waits for a browser: `docs/TOOLS.md`.)

### On a second machine, Linux

No script covers this. `deploy/install-runner.sh` registers the key in the local database, so it only fits the server. The pieces are the same as on Windows: a checkout, a Python environment with `cryptography`, `key-new runner-<name>` and its registration on the server, `NG_NEXT_SUTRADHAR_DATA` with `console_url`, and the runner started with `--working-copy` and, if wanted, `--snapshots DIR`. See `python -m sutradhar_agent.runner -h` for the flags and `deploy/sutradhar-runner.service` for a unit to adapt.

### Using `sut` by hand

`sut` is the file `bin/sut` in the repository (`bin\sut.cmd` on Windows); a runner puts that folder on the `PATH` of what it starts, a person's shell does not have it. It needs `NG_NEXT_SUTRADHAR_WRITER` (a writer with a key on this machine), `PYTHONPATH` set to the repository, a Python that has `cryptography` (`NG_NEXT_SUTRADHAR_PYTHON`), and a console address: `NG_NEXT_SUTRADHAR_URL`, or `console_url` in the data folder's `settings.json`; on the server itself it finds the address of the console installed there by itself. `sut -h` lists every command. On the server, as the console's own writer:

```sh
cd ~/sutradhar/app
export NG_NEXT_SUTRADHAR_DATA=~/sutradhar-data PYTHONPATH=~/sutradhar/app NG_NEXT_SUTRADHAR_PYTHON=~/sutradhar/venv/bin/python NG_NEXT_SUTRADHAR_WRITER=console
bin/sut tickets --status waiting-owner
```

## 9. Optional parts

### Nightly dump and ticket export (server)

```sh
cd ~/sutradhar/app
sh deploy/install-nightly.sh
```

It registers the writer `export`, installs `sutradhar-nightly.service` and `sutradhar-nightly.timer`, enables the timer, runs the job once and prints `nightly done once:` with the name of the dump. Each night at 02:30 by the machine's own clock and time zone, not by the `timezone` setting (caught up after downtime), `deploy/nightly.sh`:

- dumps the database to `~/sutradhar/backups/nightly/sutradhar-YYYY-MM-DD.dump`, checks the dump is readable, and keeps the newest 14;
- writes every ticket as a file into `~/sutradhar/export/tickets/`; `~/sutradhar/export` is a local git repository with one commit per changed night.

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
   | `--origin` | Where the tunnel sends requests: the console's address on the server. Default `http://127.0.0.1:8747`; give it if you chose another port |
   | `--idp-type` | Identity provider type to allow, as Cloudflare names it. See the script for the default |
   | `--out` | Where the two result files go. Give it; see the script for the default |
   | `--block` | `access` (main console, default) or `access_standby` |

   It creates, only if missing: a tunnel, its route, an Access application with a 24 hour session, one rule that allows exactly the address you gave, and the DNS record. It writes `tunnel-token` and `access-settings.json` into `--out`. It takes its credential from the environment (`CLOUDFLARE_API_TOKEN`, or `CLOUDFLARE_EMAIL` and `CLOUDFLARE_API_KEY`); the second form is the one that has been run against a live account.
2. Copy `tunnel-token` to `~/.config/sutradhar/tunnel-token` on the server. Copy the `access` block from `access-settings.json` into `~/sutradhar-data/settings.json`.
3. On the server: `sh deploy/install-tunnel.sh`. It refuses to go on without the token or with an incomplete `access` block, installs and starts the service `sutradhar-tunnel`, and prints how many tunnel connections registered.

The tunnel only dials out and opens no port. Sign-ins and refusals are logged: `journalctl -u sutradhar-console | grep access:`. To undo: delete the DNS record, the Access application and the tunnel at Cloudflare, then `sudo systemctl disable --now sutradhar-tunnel` and delete the unit file and the token.

### The standby console (second machine, Windows)

A small console on the second machine for when the server cannot be reached. It listens on `127.0.0.1` only and is reached under its own public name through a tunnel that machine dials out. It reads the working copy. An answer given there is signed with the owner's key on that machine and waits in the outbox. It takes answers on tickets only, and only while the server is unreachable. It is drawn in the console's own frame (the same sidebar and header, since 0.9.87): its Waiting and ticket pages work, and the pages only the server serves (agents and threads, search, activity, routines, settings) are shown as needing the server while it is away, and lead to the main console while it is reachable. When the server is back, a runner sends the outbox on; an Answer given there is then stored and, where answers start work (`answer_starts_work`), sent to an agent in the same step, exactly as one given on the ticket page; if that cannot be done the answer stays in the outbox and is sent again. Upgrading from 0.9.83 or earlier: an Answer already waiting in the outbox from before the upgrade is only recorded, not sent to an agent. Before upgrading, let the outbox empty (the server reachable, the runner running). If one was recorded after the upgrade, its ticket is open with no work queued and shows no Answer button: tell the agent on Talk, or with `sut call`, what to do on it. An answer the server refused for a reason of its own (any failure on its side: a lost connection, a restart, a database role missing a permission) stays in the outbox and is sent again; only the writes on the same ticket (or the same chat thread) wait behind it, the rest are sent, and the runner's log says every ten minutes how many writes are kept and on which tickets and threads, since when, and what the server said to the oldest. <!-- limit:outbox-429 --> Too many requests (HTTP 429) is the exception, a known limit to be lifted in a later release: it stops that round of sending, so every later write, on any ticket, waits until it goes through, and the log's line does not name it; one it refused as wrong is kept aside under `refused/` with the reason. Refused as wrong since 0.9.84: an Answer to a ticket someone else changed after that machine's last refresh (his words may answer a question no longer asked; answer it again in the main console), or to one closed since. An Answer carries the ticket's version from that refresh. One kept by a standby from before 0.9.84 carries no mark of an Answer at all, so the new server stores it as an ordinary change, never refuses it, and starts no work for it (as said above): it is not under `refused/`; its ticket is open with no work queued. One submission of the form is one signed write, however often the page sends it, with the page's script on or, since 0.9.88, off: the form carries a submission id made with the page. The write is kept whole before the submission is marked as kept, so a write that failed (a full disk) shows an error and is kept when he presses Answer again; it is never reported kept with nothing in the outbox.

1. Make its name: run `deploy/cf_access_setup.py` as above with `--hostname <standby.your-domain> --block access_standby --out <dir>`.
2. After `install-laptop.ps1`, from the repository root:

   ```powershell
   .\deploy\install-standby.ps1 -TunnelToken <dir>\tunnel-token -AccessSettings <dir>\access-settings.json
   ```

   It installs the extra packages, downloads `cloudflared.exe` for your user (accepted only with Cloudflare's code signature), moves the token to `%USERPROFILE%\.config\sutradhar\standby-tunnel-token`, merges the `access_standby` block into `settings.json`, and registers the scheduled task "Sutradhar standby". `-Port` changes the port (default 8747).
3. Start it: `Start-ScheduledTask -TaskName 'Sutradhar standby'`. Log: `%LOCALAPPDATA%\sutradhar\standby.log`.
4. Open the standby's public name and sign in. The owner's key for that machine is made at the first sign-in (`owner.kept.json`, under Windows data protection for your account). Until the key is registered, the page shows the command to run on the server, with the key filled in: `python -m sutradhar_db writer-add owner --kind owner --pubkey HEX`. Then open the page once while the server is reachable; it checks by itself.

### Notifications

In the console, open Settings, Notifications on each device, press "Turn on for this device", allow it in the browser, then "Send a test". The console's own push key is made on first use (`~/.config/sutradhar/push-key.json`). Failures are logged as `push:` lines. See `sutradhar_console/push.py`.

### Routines, sessions, search, thread sync

| Part | Read |
|---|---|
| Scheduled routines and reminders | `docs/ROUTINES.md` |
| Full interactive sessions (`sut open`) | `docs/SESSIONS.md`. The runner records the folder as trusted in the CLI's own file first, keeping a copy |
| Search over the ledger, files and session history | `docs/SEARCH.md`. The console keeps the store current. `NG_NEXT_SUTRADHAR_MEMORY=0` turns that off. Session history is there only from machines whose owner set `copy_transcripts` to `all` (section 8) |
| Carrying session threads between two machines | `python -m sutradhar_agent.threads -h`, `sutradhar_agent/threads/sync.py` |

### A second console to try a release on

`deploy/stage.sh COMMIT --source BUNDLE_OR_REMOTE [--ref REF]` brings a staging installation to a commit on the machine it is run on, beside the installation and apart from it, so that a release is looked at before the installation is switched to it.

- **What it makes**, all in one folder of its own (`~/sutradhar-staging`): a checkout at the commit, a virtual environment of its own (from the commit's `requirements.lock` when it has one, else `requirements.txt`), a PostgreSQL cluster of its own on its own port with its own socket, and the data, keys and config folders an installation keeps. Two units of the user's systemd run it, `sutradhar-staging-pg.service` and `sutradhar-staging-console.service`; they come back after a restart of the machine when the user's manager lingers (`loginctl enable-linger`). It moves its checkout and its environment in place; it starts no switch and needs none.
- **What it never does:** it uses no `sudo`, starts no runner (nothing queued there is ever worked on, and its settings ask no model anything), listens on the machine itself only (`127.0.0.1:8748`), and refuses when its folder, its database name, its database port or its console port is the installation's own, or when something else holds one of its ports.
- **Content:** an empty staging database is filled with made-up content by `tools/seed_demo.py` (six agents, some twenty tickets in every status, two requests for the owner's yes, threads with one of 150 messages); a database that holds tickets is left as it is, so staging moves to a later commit with what it holds, and the commit's migrations are applied to it. `--no-seed` leaves an empty one empty. The same script fills any empty installation for a demonstration: `python tools/seed_demo.py`, with the installation's environment.
- **Sign-in:** the console's own password sign-in. The password is made on the first run and kept in `owner-password` in the staging folder, readable by that user only; it is never printed.
- **The check and its record:** the script ends by signing in and asking for the main pages (the Waiting list, Work, Finished, a thread, Activity, Search, Routines, Versions, Settings, Tools). Only when all answer, and the checkout that answered is exactly the commit with nothing in it changed, and the console itself says that it runs that commit, does it write `staged/<commit>.json` into the machine's state folder (`NG_NEXT_SUTRADHAR_STATE`): the commit, when it was staged and when first, the version, each page and what it answered, the migrations applied on the way and the newest one the database holds, the file the libraries were installed from and a fingerprint of what is installed. The record is signed with the machine's own writer key, never with a key of the staging installation (`deploy/release.py`). A console that does not say which commit it runs (older than 1.3.5) is never signed for. A checkout that holds a change is refused before it is moved.
- **To look at it from another machine:** `ssh -N -L 8748:127.0.0.1:8748 USER@SERVER`, then `http://127.0.0.1:8748` in a browser there. Nothing of it is reachable from outside the machine otherwise.
- `deploy/stage.sh status` says what runs and at which commit; `deploy/stage.sh stop` stops both units and keeps the folder. To remove it: stop it, disable the two units, delete their two files in `~/.config/systemd/user/` and the staging folder.

## 10. Day to day

On the server, run commands from `~/sutradhar/app` with `NG_NEXT_SUTRADHAR_DATA` set and the venv's Python (`python` below stands for `~/sutradhar/venv/bin/python`). `NAME` after `--as` is any writer with a database login on this machine; `console` exists after the install.

| Task | Command |
|---|---|
| Check signatures, hash chains and state | `python -m sutradhar_db verify --as NAME` (exits non-zero on any problem) |
| Counts | `python -m sutradhar_db stats --as NAME` |
| One ticket with its events | `python -m sutradhar_db show T-0001 --as NAME [--fields]` |
| Recompute every ticket from its events | `python -m sutradhar_db rebuild` |
| Write every ticket as a file | `python -m sutradhar_db export DIR --as NAME` |
| The ledger from a command line | `bin/sut tickets --status waiting-owner`, `bin/sut -h`; what `sut` needs set is in section 8, "Using `sut` by hand" |
| The search store | `python -m sutradhar_memory counts`, `verify`, `load`; see `python -m sutradhar_memory -h` |
| Logs | `journalctl -u sutradhar-console`, `-u sutradhar-runner`, `-u sutradhar-tunnel`, `-u sutradhar-nightly` |

`--db NAME` or `NG_NEXT_SUTRADHAR_DB` picks another database; the default is `sutradhar`.

### Tests

```sh
sh deploy/prove.sh                                            # the checkout it stands in
sh deploy/prove.sh --commit COMMIT --source BUNDLE_OR_REMOTE  # that commit, in a clone of its own
```

`deploy/prove.sh` is the way a commit is proved (1.3.5). The tests make and drop databases and logins, and logins belong to a whole PostgreSQL cluster: a run that is stopped half-way leaves both behind. So the suite makes a database only in a PostgreSQL it has found to be its own throwaway one: the folder `deploy/testpg.sh` names, the mark that script leaves in it, and the cluster that answers saying its data is kept there, all three. Started without one (`python -m pytest` by hand), it stops at the first fixture that would make a database and says how to get one. Nothing is guessed about installations, so one whose database has another name is safe from it too. What `prove.sh` does:

1. **A checkout of its own, pinned to the full commit id.** Whether it is told a commit or proves the one its folder stands at, the run is made in a private clone at exactly that commit, with that commit's own copy of the script, removed afterwards. A change in the folder it was started in is not part of the proof (and is said). The private checkout is looked at again before the record is written: a file that changed there while the tests ran fails the proof.
2. **An environment of its own**, built whole from `requirements.lock` and `requirements-dev.lock` and kept by their hashes in the state folder (`prove-envs/`, the three last used): never the environment the installation runs in. Each time it is used it must hold exactly what the two files name: no package besides, and nothing installed from a folder or an address.
3. **Every Python file compiles**, and `ruff` looks for syntax errors and names that are not defined (nothing wider yet).
4. **A PostgreSQL of its own** (`deploy/testpg.sh`), thrown away afterwards. If it does not start, the run ends there: the script looks at the start's own result, not at what `eval` leaves of it. Connection settings the shell was started with (`PGHOST` and the like) are put aside first. The logins every database of the tool shares are made in it once, before the parts start side by side. The tests also get a home folder, a session archive and a dumps folder of their own.
5. **Every test file under `tests/`, in any folder**, in parts side by side. Every test pytest collects is matched, by its id, with one that was run: a test collected and not run, one run twice in another's place, a failure, or a part that ended oddly fails the whole run. So does a test skipped for want of something on the machine (a browser that is not installed). Only a test that is for another operating system may be skipped, and it is listed with its reason: such a test carries the mark `only_on` (`tests/conftest.py`), the mark is what skips it, and the proof takes the skip from the list of marked tests the suite writes as it collects, never from the words of a skip's message.
6. **The migrations, rehearsed** (`deploy/rehearse.sh`), where the machine holds an installation and the commit brings a migration its database does not have: the newest nightly dump is restored into a PostgreSQL of its own, with the installation's logins and without their passwords, the commit's migrations are applied to it, and the copy is thrown away. Every migration the installation lacks must have been applied there (a nightly dump that is behind the installation has more applied to it, which is as it should be). A migration that fails there, or that changes how many tickets, events or messages there are, fails the proof. The installation is asked which migrations its database holds, and that it could not be asked stops the proof; a machine that holds no installation is proved on with `--no-installation`, said by name.
7. **The pass record**, `proved/<commit>.json` in the state folder, signed with this machine's writer key (`deploy/release.py`). It names the commit, the hashes of both lock files, the hash of what the environment held, the hash of the names of the test files, each file with the number of tests in it, the counts, every skip with its reason, and the migrations that were rehearsed. No script brings a commit live on it: whoever carries out a release reads it before the switch ("Releasing", below).

**Who can write a record.** The two records of a release (`proved/` and `staged/` in the state folder) are written only by the script that saw the thing itself: `prove.sh` a run that passed, `stage.sh` a staging console that answered. Each is signed with this machine's writer key (the console's, or the writer `NG_NEXT_SUTRADHAR_RECORD_WRITER` names) and read strictly: a plain file, never a link, in a folder that is no link, with exactly the fields of its kind and a signature that fits. A record written by hand is refused. This has a plain limit: one operating-system user cannot be walled off from itself, and a process of the user the tool runs as can read the same key and write the same folder. That is why there are two halves. The signature and the strict reading stop a mistake, a stale file and a record brought from elsewhere; the check before commands asks the owner every time an agent's command names these records or the key (`docs/GATE.md`), which is what stands between an agent and a record of its own making.

By hand, on a machine with PostgreSQL's server programs: `MADE=$(deploy/testpg.sh start) && eval "$MADE"`, then `python -m pytest -q tests`, then `deploy/testpg.sh stop "$NG_NEXT_SUTRADHAR_TEST_PG"`. `prove.sh` is POSIX only. A Windows second machine does not prove: it follows the server (below).

### Dump and restore

```sh
sudo -u postgres pg_dump -Fc sutradhar > ~/sutradhar/backups/NAME.dump
sudo -u postgres psql -c "create database SCRATCH encoding 'UTF8' template template0"
sudo -u postgres pg_restore --exit-on-error -d SCRATCH < ~/sutradhar/backups/NAME.dump
```

The restore shown goes into a scratch database, which is how a dump is proven. The session archive and `~/sutradhar/files` are files on disk and are not in a dump. Logins and group roles belong to the whole PostgreSQL cluster and are not in a dump of one database either: a restore into a new cluster needs the writers made again first (`install-console.sh`, `writer-add`), and that path has no script and no test.

### Updating and applying migrations

Before updating to 0.9.83 or later, check that every machine with a runner has Python 3.11 or later in the environment the runner uses (`~/sutradhar/venv/bin/python -V` on the server, not `python3 -V`, which may be another Python; on Windows the runner's `.venv\Scripts\python.exe -V`). From 0.9.83 the check before commands is started with `python -P`, which an older Python refuses: no agent work would start on that machine, and the reason shown would blame the CLI.

A machine with a standby console (section on the standby above): let its outbox empty first (the server reachable, the runner running), as an answer kept there by an older standby is only recorded by the new server, and starts no work.

1. Wait until no job is running (below).
2. Take a dump.
3. Bring `~/sutradhar/app` to the new commit (`git pull`; if it was cloned from another folder on the machine, bring that folder up to date first). Bring the environment to the commit's lock: `~/sutradhar/venv/bin/pip install --no-deps -r requirements.lock`.
4. `sh deploy/install-console.sh`. It applies new migrations (`python -m sutradhar_db init`; each migration runs in one transaction and is recorded in `sutradhar.schema_migrations`), keeps the address and port the console listens on, and restarts the console. (The header of the first migration file names a command `migrate`; there is none, `init` is the one.)
5. `sudo systemctl restart sutradhar-runner` on the server.
6. A second machine runs from its own checkout: bring that checkout to the same commit and restart its runner there, after the console (Settings, Updates shows the version it reports when it next asks for work). If it has a standby console, restart that too (`Stop-ScheduledTask` then `Start-ScheduledTask -TaskName 'Sutradhar standby'`): a standby left running keeps the code it started with, and one from before 0.9.84 records an Answer without starting any work. From 0.9.84 a standby whose files were updated while it ran refuses answers until it is restarted, and says so.
7. Run the check command (`python -m sutradhar_agent.doctor`): `console answers` shows the new version and `ledger` is `ok`. From 0.9.83 its `python` line fails below Python 3.11, which every machine with a runner needs.

Coming from a version before 0.9.86: a model-watch routine written with a weekly schedule should be made daily (`schedule: "0 8 * * *"`); its script now starts the agent only when the check is due by `model_catalog_every`, and a weekly schedule makes that about every other week (`docs/ROUTINES.md`).

Coming from a version before 0.9.88: migration 0028 lets a step held behind its job stand aside for that job. A step he approves while its job runs now waits for that job to end instead of running beside it, and an agent's closing or question is refused while his answer waits on the ticket; while an approved step waits, 0.9.88 refuses an agent's closing only, and the question of the one job that had raised the card (`docs/INTAKE.md`, section 6).

Coming from a version before 0.9.96: migration 0029 gives each job a number that only grows (`jobs.seq`) and reads it where two jobs carry the same time: jobs made in one instant are handed out in the order they were made. It adds one column to `jobs` and changes no stored job; nothing needs doing by hand.

Coming from a version before 1.3.2 (no migration): a ticket left open by work that ended without saying where it stands now goes to the chief first, as one more turn of the chief's model, and to the owner's Waiting list only when the decision is his or the chief cannot take it. Settings, Tools has the row that turns it off (`ended_work_to_chief`). Tickets already on his list stay there. With no chief set, nothing changes but the reason in the line.

Coming from a version before 0.9.97: migration 0030 adds the table of files the owner asks another machine for (`file_requests`), and migration 0031 the fingerprint of each client or project card as the owner saved it (`subject_cards`); nothing existing changes. A runner from before 0.9.97 does not look for such requests: until that machine is switched, a file asked of it is answered after ten minutes with "did not answer". The new setting `files_from` is `work` on every machine until it is set; set it to `never` on a machine that must send no file.

Coming from a version before 0.9.90 (no migration): a console page left open from before the switch must be loaded again before an approval that needs two is pressed on it; a press from the old page changes nothing (`docs/GATE.md`). A thread page loads itself again on the new version unless he is typing in it; pressed before that, its card says the press was not counted and to load the page again. The waiting page is loaded again by hand, or by that first press, which brings him back to the card as it stands.

Coming from a version before 0.9.89 (no migration): while a card of a ticket waits, or is approved with its step not ended, no writer's question on that ticket is taken, only a note; a ticket goes to the owner's Waiting list later than before in three cases (a waiting card, work the chief handed on, work an agent called: `called_work_waits_minutes`, 30 by default, `none` for the earlier behaviour); and `sut handoff` takes `--ticket` (`docs/INTAKE.md` section 5, `docs/CHIEF.md`).

Coming from a version before 0.9.87: let the jobs his Answers started run first. An Answer job queued by an older console carries none of the marks that let a later Answer go into the same job, so a second Answer after the update gets a job of its own, which comes back to him if the first one's work changes the ticket. A routine or intake job that a writer other than the console queued is no longer handed out: it fails, with the reason. Update every machine's runner soon after the console: a runner still on 0.9.86 reports a model's own weekly Claude window as "weekly", which 0.9.87 reads as the account's (migration 0027 lets go of the windows stored before).

Coming from a version before 0.9.49: runners copied session transcripts to the server without asking. From 0.9.49 a runner copies nothing until `copy_transcripts` is set in its machine's `settings.json` (section 8). To keep the copies going without a gap, put `"copy_transcripts": "all"` into the file on each machine before step 4; to stop them, put `"none"`. What was copied before stays where it is.

Coming from a version before 0.9.52: a runner also copies, for each Grok session, its summary and its update log (section 8). The console must be updated before or together with the runners. A runner that meets an older console is refused those two files, leaves them unsent, and offers them again after it is restarted. The first pass after the update sends them for every Grok session on the machine.

### Restarting safely: only when no job is running

A job in progress has the state `claimed` in the table `sutradhar.jobs`:

```sh
sudo -u postgres psql -d sutradhar -c "select count(*) from sutradhar.jobs where state = 'claimed'"
```

Restart only when that is 0 and no routine is due in the next minute. The check command shows the same number as `jobs in hand`.

| If you restart anyway | What happens | Source |
|---|---|---|
| The runner, during a `claude` job | The job starts again as soon as the runner is back and says it no longer has it (`docs/SURVIVE.md`, "One job, one run"), and carries on in its own session; a job his Answer (or his bound chat reply) started that already changed its ticket comes back to him instead | `docs/SURVIVE.md` |
| The runner, during a `codex` job | The job starts again from the beginning; a job his Answer (or his bound chat reply) started that already changed its ticket comes back to him instead | `docs/SURVIVE.md` |
| The same job cut off three times | It is given up and the owner is told | `docs/SURVIVE.md` |
| The console, in a minute a routine is due | That run is skipped, not caught up | `docs/ROUTINES.md` |
| The runner, while a session opened with `sut open` is up on Linux | The session survives; it runs in a unit of its own | `docs/SESSIONS.md` |

Commands: `sudo systemctl restart sutradhar-console`, `sudo systemctl restart sutradhar-runner`. Note that `install-console.sh` and `install-runner.sh` restart their service every time they run. On a Windows second machine: `Stop-ScheduledTask -TaskName 'Sutradhar runner'`, then `Start-ScheduledTask -TaskName 'Sutradhar runner'`.

### Releasing: prove, stage, then switch (1.3.5)

A commit should go live only after every test passed on it and after it answered on a console. Since 1.3.5 two scripts make that evidence, and they cannot be made to say it falsely. No script holds the switch back for it yet. `deploy/switch.sh` and `deploy/switch-laptop.ps1` are as they were in 1.3.4 and bring whatever commit they are given. A switch that reads the records itself is a pending milestone (`docs/state/NOW.md`), not part of this release. Until then the order is kept by whoever carries out the release, and this section says which part is which.

**What a script enforces**

| Script | What it will not do |
|---|---|
| `deploy/prove.sh` | Write a pass record for anything but the exact commit, proved in a checkout and an environment of its own, on a PostgreSQL of its own, with every test collected matched to one that ran and passed, every skip one that is marked for another operating system, and every migration the installation lacks rehearsed on its newest nightly dump ("Tests", above). It has no option that lets a failed run through |
| `deploy/stage.sh` | Write a staged record unless every page answered, the checkout that answered is exactly the commit with nothing changed, and the console itself says that it runs that commit ("A second console to try a release on", above) |
| `deploy/release.py gate` | Say yes to a record that is not signed with this machine's writer key, is not of this very commit (its lock files, its test files), or does not say a pass. It only reads |
| The test suite (`tests/conftest.py`) | Make a database or a login in a PostgreSQL other than the throwaway one `deploy/testpg.sh` made for the run |
| The check before commands (`docs/GATE.md`) | Let an agent's command write one of those records or name the key without asking the owner. An agent's command that runs a script under `deploy/` is asked as any change to a live machine is |

**What the releaser does, in this order, on the server.** Nothing enforces the order. A switch started without these steps goes through as it always did.

1. Bring the commit to the server (a bundle or a remote) and prove it there: `sh deploy/prove.sh --commit COMMIT --source BUNDLE_OR_REMOTE --ref BRANCH`. Go on only when it ends with `PASSED` and names its record.
2. Run it on the staging console: `sh deploy/stage.sh COMMIT --source BUNDLE_OR_REMOTE --ref BRANCH`. Go on only when it ends with `staged:` and names its record. Look at the staging console (`ssh -N -L 8748:127.0.0.1:8748 USER@SERVER`).
3. Read both records with the installation's own Python, from a checkout that holds the commit. The checkout the two scripts were started in need not hold it (the proof fetches it into a clone of its own, staging into its own checkout), so fetch it there first and see that the full commit is found:

   ```sh
   git fetch -q BUNDLE_OR_REMOTE BRANCH && git rev-parse -q --verify "FULL_COMMIT^{commit}"
   HAD=$(sudo -n -u postgres psql -At -d sutradhar -c 'select version from sutradhar.schema_migrations order by version') \
       || echo "STOP: the database could not be asked which migrations it holds"
   ~/sutradhar/venv/bin/python deploy/release.py gate --state ~/.local/state/sutradhar --store "$(git rev-parse --git-dir)" \
       --commit FULL_COMMIT --had "$HAD" --staging yes
   ```

   It prints `proof:` and `staged:` and ends with 0, or says what is missing (10: no proof that stands; 11: not staged). The database's answer is taken as it comes, with nothing between the query and the look at its result: a query that failed leaves an empty list, and the gate refuses an empty list, as it refuses a checkout that does not hold the commit.
4. Where the commit's `requirements.lock` differs from what the installation's environment holds, bring the environment to the lock by hand ("Updating and applying migrations", above). The switch scripts install no packages, and the proof ran in an environment built from the lock.
5. Only then switch, with the scripts as described in the next section, and afterwards run the check command and look at the console's version.

A proof or a staging run that fails is mended in the commit. There is no way round either, and none is to be made by hand: a record is not written, copied or edited by anyone but the script that saw the thing.

**What this does not cover, plainly.** The switch does not look at the records, so a slip of the hand (the wrong commit, a step left out) is not caught by a script. The commit's own code runs as the user that can read the machine's writer key: its tests in the proof, its console on staging, and its own copies of the scripts that sign. A fault in that code, or a commit made for it, could read the key or sign a record that is not true; what stands against that today is that the commit is read before it is proved. Proving and staging under an account that cannot read the key, and signing with code that is not the commit's, is a change to the machine and its owner's to order (`docs/state/NOW.md`, milestone 15). The environment that goes live is the installation's own, not the one the proof ran in. A second machine is brought the commit by hand and is not held back by anything. A step back to an earlier commit has no record of its own. The dump each switch takes is left in `backups/` and removed by hand.

### Switching to another commit with the scripts (0.9.88)

`deploy/switch.sh` and `deploy/switch-laptop.ps1` do the code, dump, migration and restart steps above for one machine (not new Python packages or the check command, below), and the server script can be started by a job of the runner it restarts, so an agent can carry out a release (since 0.9.89 the Windows script waits for the runner's jobs too, as described below):

- **Server:** `deploy/switch.sh COMMIT --source BUNDLE_OR_REMOTE [--ticket T-0001] [--except JOB] --detach` hands the work to a transient systemd unit of the user (which needs a lingering user manager, `loginctl enable-linger`), else of the system (which needs `sudo -n systemd-run`), and refuses if neither can be made and returns at once. That unit waits until no other job runs (the starting job is named with `--except`), dumps the database and checks the dump, fast-forwards the checkout, applies the migrations, restarts the console, waits for it to answer, then restarts the runner. Its log is `switch-<commit>.log` in the state folder.
- **Windows machine:** `deploy\switch-laptop.ps1 -Commit SHA -Source BUNDLE_OR_REMOTE [-Ticket T-0001] [-Except JOB] [-Wait SECONDS]` registers a one-shot scheduled task that runs a minute later: it asks the runner to take no new job and waits until the jobs it runs have ended (not counting the job named with `-Except`, the one that started the switch; at most `-Wait` seconds, 1800 by default, after which nothing is changed and the ticket is told), then it fast-forwards the checkout, then stops and starts the tasks "Sutradhar runner" and "Sutradhar standby", and removes itself.
- With a ticket, each leaves a note for the runner, which, started again, writes on that ticket the version and commit it came back on, and says plainly if that is not the commit the switch moved to.
- The server script's log says which migrations this run applied, by name, or that it applied none and where the database already stood (0.9.89; before, it printed the latest version there is, which read as applied on a run that applied nothing).
- Update the server first, as always: a runner that meets an older console is refused what it does not know.
- What they need: `sudo -n` for `systemctl` (stop, start and restart of the two services) and for `psql` and `pg_dump` as `postgres`, and for `--detach` a lingering user manager or `sudo -n systemd-run`, as the steps above do by hand. They do not install changed Python packages or run the check command: when a release changes the requirements, install them by hand before the switch, and run the check command after it, on the new version.
- **A switch asks the runner of its machine to take no new job** (0.9.89): it writes `quiet.json` in the runner's state folder; the runner looks for it every couple of seconds, however long its poll is, takes no new job while it stands, and says what it runs in `running.json` there. One thing it still takes: a code review, one at a time, because a job the switch is waiting for may itself be waiting for that review. The Windows script waits on `running.json` for the runner's jobs to end (its wait is `deploy\switch-wait.ps1`); the server script, which counts running jobs in the database, uses the request so that no job is claimed between its idle check and the runner's stop (a code review excepted: the known limit below). The request is written whole (under a temporary name, then renamed) and is removed when the switch ends, however it ends; one whose time is over is ignored, and the runner never removes it. The Windows wait counts time in the reads it makes, five seconds apart, not from the clock: a machine that slept during the wait is not taken for a silent runner, and the wait ends as "not waited for" only after twelve reads in a row (a minute awake) with no fresh word of the runner, or twelve in a row in which the runner said what it runs but not that it takes no new job. The request itself runs out by the clock, the wait's time plus five minutes after it was written (fifteen for the server script), so that a switch that died leaves no runner idle. It is therefore kept standing while a switch waits: the Windows wait looks at the clock before every read, writes the request again once a minute, and, when it finds it already run out (the machine slept longer than the request's whole time), writes it again at once and counts its reads afresh, because a runner that read a request that was over has refused nothing; the server script writes it again at every look, ten seconds apart. (Until a fix-check of 0.9.89 the Windows wait renewed it only every twelve reads, so a laptop that slept straight after the first request could have its working runner restarted; and that renewal failed with an error where the file already stood, so a wait of more than a minute stopped the switch.) A runner older than 0.9.89 neither reads the request nor says what it runs: the first switch from such a version goes on as before (the Windows script after that minute, saying so in its log), and a job running or claimed at that moment is stopped with the runner and put back to run again.
- Known limits, to be lifted in a later release: the other machines' runners go on claiming work during a switch of the server. The Windows script keeps its request standing only while it waits for the runner's jobs: once the runner is idle it fetches, fast-forwards the checkout and restarts the runner without writing the request again. The request as last written then stands for the wait's time and nearly four minutes more at the least (`-Wait 60`: about five minutes; the default of 1800: over half an hour). A fetch that takes longer than that, from a slow remote, lets the runner take ordinary jobs again before it is restarted; a job taken then is stopped with the runner and put back to run again, as any job was before 0.9.89. The switch's log does not say so; what the owner sees is that job starting twice. A source that may be slow is given a longer `-Wait`, or brought to the machine as a bundle first. A code review that a quiet runner takes in the moment before it is stopped is stopped with it and put back to run again, as any job was before 0.9.89. This holds for both scripts, and also when the runner had just said it was idle: it says what it runs (nothing) and then asks for a review, so a review handed to it in that instant is neither in the `running.json` the Windows wait read nor in the count of running jobs the server script made just before; either script then goes on and restarts the runner. The review's job is put back when its runner has not been heard from for `stale_job_minutes` and runs again from its start; what the owner then sees is that review ending later than it would have. That holds the first two times a job is cut off, whatever cut it off: when the runner that took a job for the third time stops answering as well, the job is not put back but given up, as any job is (the table under "Restarting safely" above). For a review that means: the owner is told the job was given up, the review ends as failed with a note on its ticket that it did not finish, and nothing asks for it again; it is asked for again by hand with `sut review`. A failed migration leaves the runner stopped and the checkout at the new commit, for the owner to fix or restore from the dump the script names. A writer with a database login (`python -m sutradhar_db change`) is not held to the console's checks on answers and stages. The state folder and the home folder given to the server script must not hold quotes or `$`.

## 11. Environment variables

Every variable the tool reads or sets carries the prefix `NG_NEXT_`, so that none can collide with a variable of another program. The variables for the Cloudflare setup script (`CLOUDFLARE_API_TOKEN`, or `CLOUDFLARE_EMAIL` and `CLOUDFLARE_API_KEY`) are that provider's own names and have no prefix.

| Variable | Meaning | Default |
|---|---|---|
| `NG_NEXT_SUTRADHAR_DATA` | The private data folder | none; required |
| `NG_NEXT_SUTRADHAR_WRITER` | Which writer a process is | none |
| `NG_NEXT_SUTRADHAR_URL` | The console's address | `console_url` in `settings.json` |
| `NG_NEXT_SUTRADHAR_RUNNER` | A runner's name, instead of `--name` | none |
| `NG_NEXT_SUTRADHAR_HOME` | `deploy/switch.sh`: the folder holding `app/`, `venv/` and `backups/` | `~/sutradhar` |
| `NG_NEXT_SUTRADHAR_HOST` | `deploy/switch.sh`: the address the console is asked at after a switch | the `--host` of its service, else `127.0.0.1` |
| `NG_NEXT_SUTRADHAR_PORT` | `deploy/switch.sh`: the console's port | `8747` |
| `NG_NEXT_SUTRADHAR_RECORD_WRITER` | The writer whose key signs and checks the records of a release on this machine (`deploy/release.py`) | `console` |
| `NG_NEXT_SUTRADHAR_TEST_PG` | Set by `deploy/testpg.sh start`: the folder of the PostgreSQL it made, given to `testpg.sh stop` | none |
| `NG_NEXT_SUTRADHAR_PROVE_PYTHON`, `NG_NEXT_SUTRADHAR_PROVE_LIMIT` | `deploy/prove.sh`: the Python its environment is made with, and the seconds one part of the suite may run | `python3`, `3600` |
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
| `NG_NEXT_SUTRADHAR_STAGE_HOME` | `deploy/stage.sh`: the staging installation's folder | `~/sutradhar-staging` |
| `NG_NEXT_SUTRADHAR_STAGE_DB`, `NG_NEXT_SUTRADHAR_STAGE_DB_PORT` | `deploy/stage.sh`: the staging database's name, and the port of its own cluster | `sutradhar_staging`, `54330` |
| `NG_NEXT_SUTRADHAR_STAGE_PORT` | `deploy/stage.sh`: the staging console's port, on `127.0.0.1` | `8748` |
| `NG_NEXT_SUTRADHAR_STAGE_UNIT` | `deploy/stage.sh`: the first part of its two unit names | `sutradhar-staging` |

## 12. Removing it

Server:

1. Stop and disable the services. Name only those you installed: the command does nothing at all if one of the names does not exist.

   ```sh
   sudo systemctl disable --now sutradhar-runner sutradhar-console
   sudo systemctl disable --now sutradhar-nightly.timer        # if you installed the nightly job
   sudo systemctl disable --now sutradhar-tunnel               # if you installed the tunnel
   ```
2. Delete their unit files and tell systemd:

   ```sh
   cd /etc/systemd/system && sudo rm -f sutradhar-console.service sutradhar-runner.service sutradhar-nightly.service sutradhar-nightly.timer sutradhar-tunnel.service
   sudo rm -f /var/lib/systemd/timers/stamp-sutradhar-nightly.timer
   sudo systemctl daemon-reload
   ```
3. Remove any firewall rule you added for the console's port, and `/etc/sudoers.d/sutradhar` if you added it.
4. What is left is data: the PostgreSQL database `sutradhar`, the logins `sut_*` and the group roles `sutradhar_owner`, `sutradhar_writer` and `sutradhar_relay` (roles are cluster-wide), and the folders `~/sutradhar/`, `~/sutradhar-data/`, `~/.config/sutradhar/` and `~/.local/state/sutradhar/`. Keep a dump ("Dump and restore" in section 10) and a copy of the folders before deleting anything: the archive and the data folder cannot be made again from the repository. Also left, because other things on the machine may use them: PostgreSQL itself and the packages installed in section 5, and the removed services' lines in the system journal.
5. To delete the data in PostgreSQL as well, after the dump:

   ```sh
   sudo -u postgres psql -c "drop database sutradhar"
   for r in $(sudo -u postgres psql -Atc "select rolname from pg_roles where rolname ~ '^sut_'"); do sudo -u postgres psql -c "drop role \"$r\""; done
   for r in sutradhar_relay sutradhar_writer sutradhar_owner; do sudo -u postgres psql -c "drop role $r"; done
   ```

Second machine (Windows):

1. `Unregister-ScheduledTask -TaskName "Sutradhar runner" -Confirm:$false`, and the same for "Sutradhar standby".
2. Remove the user variable `NG_NEXT_SUTRADHAR_OUTBOX`.
3. What is left: `.venv` in the repository folder, `%LOCALAPPDATA%\sutradhar\`, `%USERPROFILE%\.config\sutradhar\`, the snapshots folder and the data folder.

Cloudflare, if used: delete the DNS record, the Access application and the tunnel for each name.

## 13. Limits of an installation, stated plainly

- Every writer's credential file on the server is readable by the one user that runs everything. The database refuses a writer that claims another's name, but a process running as that user could read another writer's file.
- The console's port is plain HTTP. Runners sign each request and send no password, but a browser password sign-in on that port travels unencrypted if the console listens on more than `127.0.0.1`.
- Through a public name, Cloudflare ends the encryption and can read what passes.
- The owner's signing key is held by the console. It is as safe as the owner's sign-in and the service user's files.
- The check before commands is a net, not a proof. Read "Limits, stated plainly" in `docs/GATE.md`.
- Loss of both machines at once loses the data, unless you copy the dumps and the archive elsewhere yourself.
- Saying `none` to copying transcripts after `all` stops further copies only. No command removes what was copied: the files under `~/sutradhar/archive/<runner>/` can be deleted by hand, and so can the copy a second machine keeps under its snapshots folder, but the messages already loaded into the search store stay in the database until the tables whose names begin with `mem_` are emptied, which also removes the search store's copy of every other machine's history.
- With `all`, the copy covers every session of the supported CLIs for that user, not only Sutradhar's own. There is no choice in between yet.
- A Linux second machine has no install script and no test (section 8). The token form of `cf_access_setup.py` has not been run against a live account (section 9).
