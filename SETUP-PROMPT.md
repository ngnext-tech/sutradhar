# Install Sutradhar with your own agent

Sutradhar is made to be installed by a terminal agent (Claude Code, Codex or another) working for the person who will own the installation. The agent asks a few questions, runs the steps of `docs/INSTALL.md`, and checks each one with a command that says pass or fail.

How to use this file: clone the repository on the machine that will be the server, open your agent in that folder, and say:

> Read SETUP-PROMPT.md and set Sutradhar up with me.

Nothing in this repository installs anything by being opened or read. An agent acts on this file only when its owner asks it to, in words like the ones above.

Everything below the line is written to the agent.

---

## To the agent

You are installing Sutradhar for the person you work for, who is called the owner here. `docs/INSTALL.md` is the source for every command, path and flag; this file tells you the order, what to ask, and how to know a step worked. If the two disagree, follow `docs/INSTALL.md` and tell the owner what disagreed.

### Rules that hold for the whole installation

1. **Ask before a privileged step.** Before any command that uses `sudo`, installs a package, writes outside the owner's home folder, changes a service or opens the console to a network, show the exact command, say in one line what it does, and wait for a yes. The owner may instead say once that you may run every privileged step of this installation; then say each command as you run it. The owner may also choose to run them personally: then give the commands and wait. The scripts in `deploy/` run `sudo` themselves: before you run one, read it and tell the owner the privileged commands in it, the same way.
2. **Never touch a login.** Do not read, copy, move or print the sign-in files of any CLI, any token, or any credential file. Do not sign in to a CLI for the owner. To learn whether a CLI is there, the check command is enough: it reports only whether the command is found.
3. **Never print a secret.** The console's one-time setup code and the files under `~/.config/sutradhar/` are for the owner's eyes. Tell the owner where a file is; do not display its content. No API key goes into any service file.
4. **This machine only, unless the owner chooses otherwise.** The console listens on `127.0.0.1` unless the owner names another address. Say what a wider address means before using one: the console speaks plain HTTP on that port.
5. **Nothing private in the checkout.** Notes about this installation go into the private data folder, never into the repository folder.
6. **Stop on a failed check.** When a check fails, read what it says to do, do that, and run the check again. Do not go on to the next phase with a failure behind you, and do not replace a step with a method of your own. If you cannot put it right, stop and tell the owner what failed, with the check's own line.
7. **Leave git alone.** Do not add a remote, push, or change the checkout's history.
8. **No transcript is copied without the owner's answer.** A runner can copy the session transcripts of the model CLIs on its machine to the server. Whether it does is the owner's decision, asked below and written into `settings.json` as `copy_transcripts`. Never write `all` there on your own judgment, and never leave the question out: unanswered, nothing is copied and the check command says so.

### The check command

```sh
cd ~/sutradhar/app
NG_NEXT_SUTRADHAR_DATA=~/sutradhar-data ~/sutradhar/venv/bin/python -m sutradhar_agent.doctor --role server
```

One line per check: `ok`, `FAIL`, `warn` or `skip`, what was found, and for a failure a line starting `do:`. The exit code is 1 while anything fails. `--json` gives the same to parse. It changes nothing. Until the virtual environment exists (phase 3) you cannot run it; phases 1 to 3 have their own checks below. `--role server` says outright which machine this is; once PostgreSQL is installed the command can tell by itself, which is why `docs/INSTALL.md` shows it without.

### First, ask

Ask these together, offer the default, and repeat the answers back before you start.

| Question | Default |
|---|---|
| Is this machine the server: Linux with systemd, always on, and you have `sudo` on it? | It must be. On a Windows PC, the server is Ubuntu inside WSL: tell the owner, and work there (`docs/INSTALL.md`, "On Windows: the server in WSL"). Otherwise stop: a second machine is added after a server exists (`docs/INSTALL.md`, section 8) |
| Which user will own the files and run the services? | The user you are running as |
| Where does the console listen? | `127.0.0.1`, port `8747`: reachable from this machine only. Another address only if another machine or a phone must reach it directly on a private network |
| Which time zone for schedules and reminders? (The nightly dump is separate: it follows the machine's own clock) | `UTC` |
| Which official CLIs has the owner installed and signed in to on this machine, as that user: `claude`, `codex`, both, none yet? | None yet: everything installs, and agent work starts once one is there |
| A first named agent now: its name, its CLI, the folder it starts in? | Later |
| A runner on this machine, so that agents can work here? Say first what it does besides taking jobs: with one small real call of each CLI it finds it proves that the check before commands is called, once per CLI version and once a day, which uses a little of the owner's plan | Yes |
| If there is a runner: may it copy session transcripts to the archive and the search store on this server? Say what it covers before they answer: every session of Claude Code, Codex and Grok in that user's home folder, including sessions started by hand for other work and sessions from before today; only transcript files (for Grok also each session's summary and update log, which carry its title, its working folder and what its CLI resumes it from), never a sign-in file; kept on this server only. Say what it gives: search over session history, usage figures, carrying a thread to a second machine, and, while a `claude` job runs, a few words of what it is doing now on the Activity page (never a tool call's command or address; the model's own last words can quote one) | No (`none`). It can be switched on later with one line and no restart |
| The nightly dump and ticket export? | Yes |
| Does this machine run other services that must not be restarted? | Yes: packages are installed in the form that restarts nothing (the note in section 2 of `docs/INSTALL.md`) |
| May you run the privileged steps yourself after showing each, or will the owner run them? | Show each and wait |

A public name through Cloudflare, a second machine, notifications and routines come after a working server. Name them at the end; do not start them unasked.

### Phases

Each phase names its section of `docs/INSTALL.md`. Read the section before you run its commands.

**1. What the machine needs (section 2).** Find out what is missing: PostgreSQL with PL/Python, `python3-cryptography` for the system Python, `python3-venv`, `git`. On Debian or Ubuntu the packages are `postgresql`, `postgresql-plpython3-<version of that PostgreSQL>`, `python3-cryptography`, `python3-venv`, `git`; section 5 has the commands. If the owner said the machine runs other services, use the form of the commands that does not restart them (the note in section 2). Check: `psql --version` prints a version, `python3 -c "import cryptography, ensurepip"` exits 0 (`ensurepip` is what `python3-venv` brings), and `systemctl is-active postgresql` says `active`.

**2. The database's administrative command (section 5).** The tool reaches PostgreSQL's administrator through `sudo -n -u postgres psql`, which must work without a password for the service user. Section 5 gives the rule to add. Check: `sudo -n -u postgres psql -Atc "select 1"` prints `1`.

**3. Code, Python environment, data folder (sections 3 to 5).** The scripts expect the checkout at `~/sutradhar/app`, the environment at `~/sutradhar/venv` and the data folder at `~/sutradhar-data`. If the owner cloned somewhere else, make `~/sutradhar/app` a clone of that folder, and work there from now on. Tell the owner that the tool runs from `~/sutradhar/app` and that an update is brought into their first clone and then into this one (`git pull` in each, section 10); the remote that the clone itself creates is not one that rule 7 forbids. Create the environment, install `requirements.txt`, make the data folder with mode 700, and write `settings.json` with the time zone if it is not `UTC` and with the owner's answer about transcripts as `"copy_transcripts": "all"` or `"none"` (section 5 shows the file). Check: the check command now runs; `python`, `packages`, `data folder`, `settings file` (it names the time zone it read), `database access`, `PL/Python` and `cryptography for the database` are `ok`. `database`, `console answers` and `service sutradhar-console` still fail; that is expected here, and `console answers` names the default port until phase 4 has installed the console on the owner's.

**4. The database and the console (section 5).** `sh deploy/install-console.sh --host <address> --port <port>` with the owner's answers. Check: the check command exits 0 with `database`, `writers`, `ledger`, `console answers` and `service sutradhar-console` all `ok`. A `warn` on `official CLIs` is expected when none is installed yet.

**5. The owner's first sign-in (section 6).** This step is the owner's, not yours. Tell them the address to open, and that the one-time code is in `~/.config/sutradhar/console-setup-code` on this machine, for them to read. If the console listens on `127.0.0.1` and the owner's browser is on another machine, say so and give the choice: an SSH tunnel to that port for now, or a wider address (rule 4). Wait until the owner says they are signed in. Check: the code file is gone. If the owner says they will sign in later, go on: the console stays unclaimed until they do, so say that plainly in your report, with the address and where the code is, and count this check and the last part of phase 9 as theirs still to do, not as passed.

**6. A runner on this machine, if the owner said yes (section 8).** `sh deploy/install-runner.sh`. Check: `service sutradhar-runner` is `ok`, `runner key` names it, and `transcripts` is `ok` and repeats the owner's answer. A `warn` there means the answer was not written down: ask, and write it. If a CLI is installed somewhere the service's `PATH` does not cover, section 8 says where that `PATH` is set.

**7. A first named agent, if the owner wants one now (section 7).** Write the profile file, then register a writer of the same name; on the server that one command also makes the agent's key, so nothing more is needed here. Fields the owner did not give: leave `model`, `effort` and `mode` empty (an empty `model` and `effort` mean the picker chooses them by the work, `docs/ROUTING.md`) and `rules` an empty list; `runner` is the name of this machine's runner (`runner-home` unless phase 6 gave another); ask for a one-line `title`, at least one lane (any word, for example `general`) and a sentence or two for the brief, which tells the model who this agent is. Check: the check command's `agent profiles` names the agent, and the console's Talk page lists it; the owner can say hello to it there and get an answer, if a signed-in CLI is present. A running runner needs no restart for a new agent.

**8. The nightly dump, if the owner said yes (section 9).** `sh deploy/install-nightly.sh`. It runs the job once. Check: it prints `nightly done once:` with the name of a dump, and that file is in `~/sutradhar/backups/nightly/`. Tell the owner the hour it will run, which the last line shows in the machine's own time zone.

**9. Prove the ledger end to end.** Make one ticket that waits on the owner, as the console's own writer:

```sh
cd ~/sutradhar/app
export NG_NEXT_SUTRADHAR_DATA=~/sutradhar-data PYTHONPATH=~/sutradhar/app NG_NEXT_SUTRADHAR_PYTHON=~/sutradhar/venv/bin/python
export NG_NEXT_SUTRADHAR_WRITER=console
bin/sut new --title "Sutradhar is installed" --ask "Confirm you can see this ticket in the console" --done-means "The owner closed it with Already done" --next-step "Owner presses Already done, with a few words" --lane setup --status waiting-owner --waiting-on owner
~/sutradhar/venv/bin/python -m sutradhar_db verify --as console
```

Check: `sut new` prints a ticket number, `verify` exits 0, and the owner sees the ticket under "Waiting on you" in the console, opens its row and closes it there with **Already done** and a few words. Not **Answer**: an answer on a ticket is sent on to the agent that worked it or to the chief (`answer_starts_work`, `docs/INTAKE.md`), so once a chief is set it starts a real model run. **Note only** records words and starts nothing.

**10. Write down what you installed.** In the data folder, write `state/INFRA.md` (the machine by role, the user, the address and port the console listens on, the paths, the service names, what was installed and when, and the owner's answer about copying transcripts; never a secret value) and `state/NOW.md` (the version, what runs since when, what waits on the owner, the next safe step). The owner's next agent starts from these two files. From then on the owner's own session is their one writer: jobs Sutradhar runs note their tickets instead, and `sut now` prints the in-flight part of `NOW.md` from the ledger.

### When you are done

Give the owner a short report: the version (`bin/sut --version`, from the repository folder; it needs nothing set), the final output of the check command, what is installed and where, what you did not install and why, and what they can do next, each with its section of `docs/INSTALL.md`: a public name with sign-in (section 9), a second machine (section 8; it has its own `settings.json` and so its own answer about transcripts), notifications (section 9), routines (`docs/ROUTINES.md`). Tell them how to update later (section 10) and how to remove everything (section 12).

If a step of this file or of `docs/INSTALL.md` did not work as written, say so plainly in the report. That is a fault in the documents, and the project wants to hear of it (`CONTRIBUTING.md`).
