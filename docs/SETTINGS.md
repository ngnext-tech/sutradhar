# Settings

Status: built 2026-12-05 (0.9.42). Code: `sutradhar_agent/settings.py`. Tests: `tests/test_settings.py`.

How an installation behaves is set in one file its owner can read and change: `settings.json` in the private data folder (`NG_NEXT_SUTRADHAR_DATA`). Nothing about a particular installation is in this repository. Each machine has its own data folder and so its own file.

Every key has a default, so the file may hold only what differs. A behaviour that could reasonably be different for another owner is a setting, not a fixed rule in code.

## Where a value comes from

For one value, the first of these that is set:

1. an environment variable `NG_NEXT_SUTRADHAR_<KEY IN CAPITALS>`, for a service file or a test;
2. for a runner, the key under `"runners": {"<runner name>": {...}}`;
3. the key at the top of the file;
4. the default.

The file is read again when it changes. The keys in the first table need no restart.

## Keys read while running

| Key | Default | What it does | Read by |
|---|---|---|---|
| `server_name` | `the server` | What the texts call the machine that holds the ledger and the console: in the console, in what `sut` prints and in what agents are told | console, runners, `sut` |
| `per_agent` | `2` | Running jobs one agent may have at once. Jobs that are connected still wait for each other whatever this is (`docs/SURVIVE.md`) | console |
| `parallel` | `2` | Jobs one runner works on at once. Per runner under `runners`; `--parallel` on the runner's command line comes first | runner |
| `job_timeout_seconds` | `1800` | How long one job may run before the runner stops it. `--timeout` comes first | runner |
| `poll_seconds` | `3.0` | How often an idle runner asks for work. `--poll` comes first | runner |
| `stale_job_minutes` | `3` | A running job whose runner has not been heard from for this long is put back in the queue | console |
| `reviewer_agent` | `reviewer` | The named agent that reads what is about to go out to other people before the owner is asked (`docs/PROOF.md`). If no agent has that name, nothing is reviewed | console |
| `source_url` | `https://github.com/ngnext-tech/sutradhar` | Where the "Source" link at the foot of every console page leads. Whoever runs a changed copy for other people sets it to where the source of that copy is; the licence asks for it | console |
| `runner_quiet_seconds` | `600` | The owner is told when a runner has not asked for work for this long while work waits for it | console |

Order in the queue is first in, first out among connected jobs. There is no setting that lets a later job pass an earlier one it is connected to.

## Keys read at start

| Key | What it is | Read by |
|---|---|---|
| `console_url` | The console's address, for runners, agents and `sut`. `NG_NEXT_SUTRADHAR_URL` comes first | `sutradhar_agent/client.py` |
| `access` | Sign-in through Cloudflare Access for the console: `hostname`, `team`, `aud`, `email`, and optionally `password_login` | `sutradhar_console/access.py` |
| `access_standby` | The same for the standby console on the second machine | `sutradhar_console/access.py` |
| `timezone` | The time zone schedules and reminders are read in; `UTC` when not set | `sutradhar_console/routines.py` |
| `machines` | Names the owner may use for a machine when he asks for a session on it, each with the runner on that machine | `sutradhar_console/app.py` |
| `mail_app_config` | Where the mail watch finds the mail application's own settings file (a path outside the repository; the file is read in place) | `tools/mail_watch.py` |
| `writer_required_from` | For ticket files from before the database: the date from which every log line must name its writer | `tools/sutradhar.py` |

## An example

```json
{
  "console_url": "http://<server>:<port>",
  "server_name": "the server",
  "per_agent": 2,
  "runners": {
    "runner-second": {"parallel": 3, "job_timeout_seconds": 3600}
  }
}
```

## What is set elsewhere

| What | Where |
|---|---|
| Which actions need the owner's word, and how often | Answered on an approval card in the console; saved in the database (`docs/GATE.md`) |
| The named agents: their CLI, model, folder and rules | One file each in `<data folder>/agents/` (`sutradhar_agent/profiles.py`) |
| Standing rules for agents | Files in `<data folder>/rules/` |
| Scheduled work | One file each in `<data folder>/routines/` (`docs/ROUTINES.md`) |
| Which folder on one machine is which folder on the other | `<data folder>/reference/folder-map.json` (`sutradhar_agent/threads/pathmap.py`) |
| Where the data folder is, and which writer a process is | Environment: `NG_NEXT_SUTRADHAR_DATA`, `NG_NEXT_SUTRADHAR_WRITER` |
