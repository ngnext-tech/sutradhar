# The Tools page

Built in 1.2.0. Code: `sutradhar_agent/tools.py` (a runner's half), `sutradhar_console/toolpage.py` and the routes under "the Tools page" in `sutradhar_console/app.py`, `templates/tools.html` and `_tools.html`. Tests: `tests/test_tools.py`.

## Why

The work runs on the model CLIs of each machine, each signed in with a subscription. A sign-in ends by itself after some weeks, an update comes every few days, and how much of a subscription is left decides what can be started. Until this release each of these needed a terminal on the machine in question.

## What it shows

- **Each subscription once**, however many machines use it: the account, the plan, and how full each usage window is with its reset. The figures are the tool's own answer, not a count of what Sutradhar ran; where a run reported another figure for the same window of the account, the tool's own replaces it everywhere (1.2.1).
- **Each machine** with its tools: until when the tool is signed in, its version, and a newer one if there is one.

| Tool | Asked with | Says |
|---|---|---|
| `claude` | `claude auth status`; `claude -p "/usage"`, answered by the program itself with no model | account, plan, when the sign-in ends, usage |
| `codex` | its app server: `account/read`, `account/rateLimits/read` | account, plan, workspace, usage; not when a sign-in ends |
| `grok` | `grok models` | whether it is signed in; not the account, and usage only in its own window |

The newest version comes from the tool (`grok update --check`) or its maker's package list. A machine looks every `tools_look_hours` (6), when the page is opened and what it shows is over ten minutes old, and on **Look again**. A tool that cannot be read is said to be so, and what was last known of its sign-in stands.

## Sign in again

The owner presses; the runner starts the tool's own sign-in on that machine; the page shows what the tool prints for a person:

- **claude:** a link to its sign-in page, which gives a code to paste back.
- **codex, grok:** a short code and a link to the page where it is entered. Nothing comes back; the page finishes by itself.

No port is opened for a browser to return to: that works only in a browser on the machine itself. It ends after 15 minutes, or on **Stop**.

What holds:

- **The sign-in that works is not lost by starting another.** `claude auth login` and `grok login` keep it until the new one is complete. `codex login --device-auth` deletes it as it starts, so codex is asked through its app server (`account/login/start`), which does not. Tried with made-up sign-ins on 2026-12-17 with claude 2.1.346, codex 0.178.0 and grok 1.0.112.
- **The terms guardrails** (`docs/DESIGN.md`). The unmodified CLI signs itself in and keeps its own login. No token, and no file that holds one, is read, copied, moved or sent. The code the owner pastes is the one-time code the maker's page gives a person to type; it goes to the tool's input.
- **What passes through is not kept.** The address, the short code and the pasted code are in the console's memory while the sign-in is open: never in the database, a file, a log, a ticket or a message. If the console starts again meanwhile, the owner presses again.
- **Only a maker's own page is shown as one.** The address must be https on a site in `SITES`, checked by the runner and again by the console.
- **He hears of every sign-in**, on his phone, with the account's name; one that changes the account says so first. A sign-in he did not make would be seen.
- Work that was held for the tool may start once it is signed in.

## Update

The tool's own update command. It waits until none of this runner's work uses the tool, and work that comes meanwhile waits for it (`kept_free` in `adapters.py`). Then the check before commands is tested on the new version, as before any work (`docs/GATE.md`); this takes a small model run. If the test fails, no work starts on that tool there, and the page offers to put the earlier version back. Work of another program on the machine (a session opened by hand) is not seen.

## Before a sign-in ends

`signin_notice_days` (3) before, and again when it has ended: a message on the owner's phone, once, and a line at the top of every page until it is done. Only `claude` says when its sign-in ends; for the others the line comes when it has.

## Who may press

The owner, on the console. A runner takes a press only for its own machine, and what it runs is one of the fixed commands above: the console sends the name of a tool and, to put a version back, a version number, each checked by the runner. An agent that wants to sign a tool in or out, or change its version, with a command of its own is stopped until the owner says yes (`tool.account` in `docs/GATE.md`).

`sut tools` prints the same for agents, without the account's name.
