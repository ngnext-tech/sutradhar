# Sutradhar by NG-NeXT

A project of [NG-NeXT](https://ngnext.tech).

Sutradhar ("the one who holds the thread") keeps one person's work moving across many AI coding sessions. The work lives outside the session: every ask is stored, signed, in a ledger and queued as a job, so nothing is lost when a session ends, crashes or reaches its plan's limit.

It runs only the official command-line tools (Claude Code, Codex and Grok Build), each signed in with your own subscription. A run that reaches a usage limit is held and tried again after the limit resets (a job the owner's Answer started that already changed its ticket comes back to him instead; `docs/SURVIVE.md`). Sutradhar does not pool accounts, rotate between accounts or get around any plan's limits, and it never reads a tool's sign-in.

Status: 1.4.1, in daily use by its owner since the ledger moved into the database on 2026-12-04. Built and running on two machines: the ledger and queue in PostgreSQL, the console, a runner on each machine, the session archive and search, routines, the check before commands, and the two-way sync of session threads. The state of the project, and what is in flight, is in `docs/state/NOW.md`: start there. To install it, read `docs/INSTALL.md`.

<img src="docs/img/console-waiting.png" alt="The console on a phone: the tabs For you, Work and Finished over the list of what waits on the owner; one row is open, with its answer box, buttons named by what they do, and the controls to give a photo or a file" width="320">

## Install it with your agent

Sutradhar is made to be installed by a terminal agent that works for you. On the machine that will be the server (Linux with systemd; installed and tested on Ubuntu 24.04 with PostgreSQL 16 and Python 3.12; on a Windows PC, Ubuntu inside WSL, see `docs/INSTALL.md`):

```sh
git clone https://github.com/ngnext-tech/sutradhar ~/sutradhar/app
cd ~/sutradhar/app
```

Open Claude Code, Codex or another terminal agent in that folder and say:

> Read SETUP-PROMPT.md and set Sutradhar up with me.

The agent asks you a few questions first. It shows every command that needs `sudo` before it runs it, never reads a CLI's sign-in, asks before any session transcript is copied into the archive, and checks each step with one command that says pass or fail per check (`python -m sutradhar_agent.doctor`). The console listens on that machine only, unless you choose a wider address. Nothing in the repository installs anything by being cloned or read.

The same steps by hand, and everything after the first install (a second machine, a public name with sign-in, updating, removing), are in `docs/INSTALL.md`.

## Why it exists

A team of chat-style AI bots was run for several weeks and the conversations were analysed afterwards. The work lived inside the conversations, and that is where it was lost:

- One-line promises ("I'll send it when ready") had no mechanism behind them and were displaced minutes later.
- Finished work was buried in long replies.
- Decisions waiting on the owner had no single list.
- A shared wiki existed as common memory, but reading it and writing to it were optional, so the bots mostly skipped reading.

Sutradhar is built from those findings. It began as a ticket system and has grown into a workplace for one person and his agents; `docs/DESIGN.md` says what it is now and where it is going.

## The idea in five lines

1. Every ask becomes a ticket before anyone replies.
2. Tickets live in the ledger, as signed events in a database, never in a model's memory or a chat.
3. Sessions are disposable. Any session starts by reading the ledger; a hook makes that automatic.
4. Scripts decide when something runs. A model is woken only when judgement is needed.
5. The owner has one view of what waits on him ("Waiting on you"), with a comment per item.

## What it does today

| What | In short | Read |
|---|---|---|
| The ledger | Every change to a ticket is an event signed by the writer that made it; the tickets are what the events add up to | `docs/DATABASE.md`, `docs/LEDGER-FORMAT.md` |
| The console | The agents down the side (pinned first, then by activity, each with its machine's state and what waits on the owner), the thread in the middle, the agent's panel beside it; three places that hold every ticket (what waits on the owner, what the agents hold with what is stuck first, what is finished); an agent's fixed answers as one-tap buttons, "Later", "Not right" on finished work opening a new ticket, a ticket that names its commit closing itself; search, activity; works on a phone; notifications | `docs/CONSOLE.md`, `docs/ARCHITECTURE.md` |
| Runners | One on each machine. They take jobs from the queue and start the official CLI for the named agent | `docs/SURVIVE.md` |
| Intake | A short reply is bound to what is pending by rule; a message with several asks becomes one ticket each; work starts in the folder of its subject. **Answer** on a ticket starts the work by default (sent to the agent that last worked it, else the chief), refused if anyone else changed the ticket after his page showed it, and the work's outcome comes back to that ticket; work that ends without saying where its ticket stands goes to the chief first; the cases not yet covered are listed there | `docs/INTAKE.md` |
| Live runs | What you write reaches the Claude run at work in that thread, and nothing risky goes through before it is read; one page says what became of everything you asked | `docs/LIVE.md` |
| The queue | A job waits only for a job it is connected to (a ticket, a chat thread, a project folder and so on), and work nobody waits on waits for a nearly full usage window to reset; anything else starts at once | `docs/SURVIVE.md` |
| The check before commands | Deleting, paying, posting and changing production need the owner's own word, asked in the agent's chat and on the waiting list; a shell script a command runs or sends is opened and judged too | `docs/GATE.md` |
| What stands behind "done" | A ticket is not closed on a sentence; what goes out to other people is read by a second agent first | `docs/PROOF.md` |
| Routines | Work on a schedule, with a script in front that decides whether a model is needed at all; reminders with no model | `docs/ROUTINES.md` |
| A second model reviews each release | `sut review` asks; another tool, else another model, else a fresh session reads the change, read-only; the verdict goes on the ticket, and an agent cannot close a ticket whose review says fix first | `docs/REVIEW.md` |
| A question is answered first | A message of the owner's with a "?" is answered with the tool in its read-only mode, and nothing is done on it until his next message that means go | `docs/QUESTIONS.md` |
| Which model does the work | Each piece of work gets a tier from what it is; inside the tier the model the catalog names for that kind of work (from the makers' own pages) and that can run does it, at the effort they give, else the catalog's first model for the tier at the tier's effort; price plays no part. The owner overrides it by a word in a message, by a rule the chief writes from his words, or in Settings. A weekly watch proposes the model catalog's changes to the owner | `docs/ROUTING.md` |
| The maker chosen by what the work needs | The catalog records what each model takes (an image, a PDF, a video, a recording) and is strong at, each with its maker's page and words; a job's needs are read from its attachments, lane and words, and work moves to another maker's tool only when its own cannot take what the work brings (a setting widens or stops this) | `docs/ROUTING.md` |
| Clients and projects | A card for each client and each project, written by the owner: who they are, where the work lives, on which machine, who usually does it, and his standing rules for it. A request that names one is found by plain matching; the agent is told the card before it starts, and the work starts in the card's folder. A card counts only as he saved it on the console's page: a file changed by another hand is given to no agent, and an agent whose work it bears on is told that it is missing | `docs/SUBJECTS.md` |
| A file on another machine | A file's page that cannot show it asks one of the owner's machines for it; that machine's runner sends it by its own rules (its home folder and the folders work lives in; never a hidden folder or a name on the list of names that say secret), and it opens like any file on the server | `docs/CONSOLE.md` |
| Platform profiles for posts | For each place the owner posts to: the voice, the model that drafts, a model of another maker that checks, and what the check looks for. `sut draft` queues the draft and its check in one step and puts the draft and the verdict in the owner's hands (a known fault: a draft held for its tool can reach him with no verdict); nothing is posted without his approval | `docs/PLATFORMS.md` |
| The chief | One agent marked as chief stands first: it understands a long request, says where the work belongs and how, asks before it starts, then does it or hands it to the right agent in a new thread; it writes new agents on the owner's yes | `docs/CHIEF.md` |
| Threads | A conversation with an agent keeps notes the agent writes and continues its model session from one message to the next; it starts a new session from the notes on another machine or with another tool | `docs/THREADS.md` |
| Tools page | Each subscription's real usage, until when each tool is signed in, and its version, on every machine; sign in again and update from the console, on a phone too, with no terminal | `docs/TOOLS.md` |
| Sessions | A full interactive session opened as a named agent on the machine the owner names | `docs/SESSIONS.md` |
| Archive and search | If the owner of a machine says so, every session transcript of every CLI on it is kept unchanged on the server and can be searched together with the ledger. Until they have answered, nothing is copied | `docs/SEARCH.md`, `docs/SETTINGS.md` |
| Settings | How an installation behaves is set in one file in its private data folder, not in code | `docs/SETTINGS.md` |
| Thread sync | A session run on one machine can be opened in its own CLI on the other, in the matching folder | `sutradhar_agent/threads/__init__.py` |

## Layout

| Path | What |
|---|---|
| `docs/state/NOW.md` | The state of the project: what is built, what is in flight, known limits. Read first, always |
| `docs/INSTALL.md` | Installing and running it: the server, a second machine, the optional parts, day-to-day commands |
| `docs/ops/MISTAKES.md` | Mistakes log, appended as they happen |
| `docs/DESIGN.md` | What the tool is, where it is going and how it got here; principles, the failure-to-requirement table, terms guardrails |
| `docs/ARCHITECTURE.md` | The shape of the system and the decisions behind it |
| `docs/DATABASE.md`, `docs/LEDGER-FORMAT.md` | The ledger: events, signatures, the ticket format |
| `docs/INTAKE.md`, `docs/GATE.md`, `docs/PROOF.md`, `docs/ROUTINES.md`, `docs/SESSIONS.md`, `docs/SURVIVE.md`, `docs/LIVE.md`, `docs/SEARCH.md`, `docs/THREADS.md`, `docs/CONSOLE.md`, `docs/TOOLS.md`, `docs/CHIEF.md`, `docs/REVIEW.md`, `docs/QUESTIONS.md`, `docs/ROUTING.md`, `docs/PLATFORMS.md`, `docs/SUBJECTS.md` | One document per part, each with its status, code and tests |
| `docs/SETTINGS.md` | Every setting, its default and who reads it |
| `db/migrations/` | The database schema, in order |
| `sutradhar_db/` | The ledger in code: signing, storing, importing, exporting, verifying |
| `sutradhar_console/` | The console: pages, the API the runners and agents use, routines, push, the check's rules |
| `sutradhar_agent/` | The runner, the CLI adapters, intake, the check before commands, the `sut` command, thread sync (`threads/`) |
| `sutradhar_memory/` | The archive's search store: reading transcripts, loading, searching, usage |
| `bin/sut` | The command an agent or a session uses to read and write the ledger |
| `deploy/` | Install scripts and service files for the two machines |
| `tools/` | Small standalone scripts: the file-format checker, the mail watch, imports, a demo's made-up content |
| `tests/` | The test suite. Most of it needs a local PostgreSQL and builds its own throwaway database |
| `CLAUDE.md`, `AGENTS.md` | Read-first pointers for Claude Code and Codex |
| `SETUP-PROMPT.md` | What an agent follows to install Sutradhar for its owner: what to ask, the order, the check after each step |
| `CONTRIBUTING.md` | How to offer a change: the rules of this repository, the licence of contributions, the sign-off |
| `SECURITY.md` | How to report a security problem in private |
| `TRADEMARKS.md` | The names: what the licence does not cover, and what a changed copy may call itself |
| `CITATION.cff` | How to refer to the project, in the form code hosts read |

## Running it

Installing, the services and their commands are in `docs/INSTALL.md`. The ones used most, from the repo folder with `NG_NEXT_SUTRADHAR_DATA` set (`python` is the virtual environment's, `~/sutradhar/venv/bin/python` on the server; `sut` is `bin/sut`, and what it needs set is in the guide):

```
python -m sutradhar_agent.doctor   # is this installation in order? one line per check, and what to do on a failure
python -m sutradhar_db init        # create the database, apply migrations
python -m sutradhar_db verify --as import   # signatures, chains, state
python -m pytest -q tests          # the test suite, on its own database
sut tickets --status waiting-owner # the ledger from a command line; `sut -h` lists every command
```

## Private data

Private data (tickets, messages, agent profiles, rules, routines, anything naming people, clients or keys) is never stored in this repo. It lives in the database and in a separate folder named by the `NG_NEXT_SUTRADHAR_DATA` environment variable. So does the state of an installation: what runs on which machine, since when, and what waits on its owner are kept in that folder's `state/NOW.md` and `state/INFRA.md`, never here.

## Using it with a subscription

Sutradhar drives the official `claude` and `codex` command-line tools that you have signed in to yourself. It never reads, stores or forwards a login token, and it ships with no credentials. See the guardrails in `docs/DESIGN.md`.

## Contributing

Changes are welcome. `CONTRIBUTING.md` says how: what to read first, the rules of this repository, and the sign-off every commit carries (the Developer Certificate of Origin; `git commit -s`). What you contribute comes in under the licence below. There is no contributor licence agreement to sign.

## Contact

Questions about the project or about the licence: `sales@ngnext.tech`, the company's public contact address. Put "Sutradhar" in the subject. Bugs and proposals belong in the issue tracker. A security problem is reported in private: `SECURITY.md`.

## Licence

Copyright 2026 NG-NeXT Tech Private Limited.

Sutradhar is free software: you can redistribute it and/or modify it under the terms of the GNU Affero General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version. It is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. The full text is in `LICENSE`.

In short: you may use, change and share it. If you run a changed copy as a service for other people, you must offer them the source of your changed copy. The console does that at the foot of every page: the "Source" link leads to the address in the setting `source_url` (`docs/SETTINGS.md`), so point it at your copy's source.

The licence covers the code, not the names. NG-NeXT is a registered trademark of NG-NeXT Tech Private Limited, and this software is published as "Sutradhar by NG-NeXT", a name that is the company's. "Sutradhar" alone is a Sanskrit word that other projects also use, and nothing is claimed over their use of it: `TRADEMARKS.md`.

SPDX-License-Identifier: AGPL-3.0-or-later
