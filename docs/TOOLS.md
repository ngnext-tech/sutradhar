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
| `grok` | `grok models`; `grok usage`, and while that refuses, `/usage` in its own window, read in a terminal nobody sees | whether it is signed in, plan, usage; not the account |

**Grok's sign-in** (1.3.4). Grok's sign-in is a ticket of a few hours that it renews by itself, in the first command after the ticket ran out. That command still answers from the ticket it started with, so `grok models` says "not logged in" once while Grok is signed in. An answer other than "logged in" is therefore asked for a second time before the page says Grok is signed out; a sign-in that has really ended says no both times.

**What was answered is on record.** Each time a machine asks a tool about itself, the console logs one line with what it answered that time (`tools: grok on lab: not signed in, version 1.0.116, usage not read`), without the account or the plan: when a page says "signed out", the log says what the tool said and when (`docs/CONSOLE.md`, "Background work").

**Grok's usage** (1.3.1). Grok 1.0.116 has a command for it, `grok usage`, that refuses without its newer background service, so it is tried first and its window is read while it refuses. The runner opens `grok dashboard` in `tmux`, with a server of its own and in an empty folder of its own (`~/.cache/sutradhar/look`), types `/usage`, reads the screen and ends it: no session is started and no model is called. Enter is pressed only when `/usage` stands at Grok's prompt; the one question it answers is whether that empty folder is trusted. A figure counts only when the window, its percentage and its reset are all read; otherwise the page says it could not be read, never a guess. A machine without `tmux` (Windows) does not read it: the subscription shows the figure of a machine that does. Grok does not name its account, so all machines signed in to Grok are taken to be signed in to the same one.

Work is not moved to a tool (`makers_on`) when the tool's own figure says a window of its account, the weekly one too, is as full as `window_wait_at`; a tool's own work is still never held for a weekly window (`docs/ROUTING.md`).

The newest version comes from the tool (`grok update --check`) or its maker's package list. A machine looks every `tools_look_hours` (6), when the page is opened and what it shows is over ten minutes old, and on **Look again**. A tool that cannot be read is said to be so, and what was last known of its sign-in stands.

## Sign in again

The owner presses; the runner starts the tool's own sign-in on that machine; the page shows what the tool prints for a person:

- **claude:** a link to its sign-in page, which gives a code to paste back.
- **grok:** a short code and a link to the page where it is entered. Nothing comes back; the page finishes by itself.
- **codex:** a link to its sign-in page (since 1.2.2; see below).

It ends after 15 minutes, or on **Stop**.

### Codex: the browser comes back to the machine

Codex's sign-in page ends by sending the browser to a listener that Codex opens on its machine's own address (`http://127.0.0.1:1455/auth/callback?code=...&state=...`). A browser on that machine arrives there and the sign-in is complete. A browser anywhere else, a phone above all, arrives nowhere. So what the browser was sent to is brought to the machine, one of two ways:

- **He pastes it.** The browser's address bar holds the address, under a page that says it cannot be reached. He copies it into the Tools page.
- **A runner catches it.** While such a sign-in waits, every other runner listens on its own machine's own address at the same port and path (`Catcher` in `sutradhar_agent/tools.py`), so a browser on a machine that runs Sutradhar arrives at that runner, which gives the code and the mark that arrived to the console as if he had pasted them. The page then finishes by itself. Where the port is taken, nothing is caught and he pastes.

Either way the runner on the signing machine checks it against the sign-in that waits (`callback_of`: this machine's own address, the same port and path, the mark of this sign-in) and asks Codex's listener for it, passing on the code and the mark (or, where the maker's page refused the sign-in, its word for why, `error` and `error_description`, in their place). Nothing else that stood in the address goes further than where it arrived: the catching runner and the console each write the address out again with those alone. Codex exchanges the code with its maker itself. One address per sign-in: one that Codex or its maker refuses ends it, and the sign-in that worked before still works.

- **Only the first line of the listener's answer is read** (`hand_back`). The rest names the new sign-in, in the address of Codex's closing page; that page is then asked for plainly, without it, which is what ends the listener.
- **The code is of no use without Codex.** Its maker accepts it only together with a secret that Codex made for this sign-in and keeps. A catching runner is given the port and the path, never the page or its mark, so a page that guesses at the port can bring nothing that passes the check, and what does not pass changes nothing. The console holds the page in memory while the sign-in is open, to show the link and to check what is brought.
- **Nothing is logged.** The catcher does not write its request lines; the console keeps what was brought in memory until the signing runner has taken it, once.
- **Why not the short code.** Codex has one (`chatgptDeviceCode`), and it was what 1.2.0 offered. On the first day the owner could not complete a sign-in with it. The page in a browser is Codex's main way and works for any account.

What holds:

- **The sign-in that works is not lost by starting another.** `claude auth login` and `grok login` keep it until the new one is complete. `codex login --device-auth` deletes it as it starts, so codex is asked through its app server (`account/login/start`), which does not: neither while it waits, nor after an address it refuses, nor after **Stop**. Tried with made-up sign-ins on 2026-12-17 and 2026-12-18 with claude 2.1.346, codex 0.178.0 and grok 1.0.112.
- **The terms guardrails** (`docs/DESIGN.md`). The unmodified CLI signs itself in and keeps its own login. No token, and no file that holds one, is read, copied, moved or sent. The code the owner pastes is the one-time code the maker's page gives a person to type (for codex, the one its page sends the browser back with); it goes to the tool's input, or to its own listener.
- **What passes through is not kept.** The address, the short code and what he pastes or a runner catches are in the console's memory while the sign-in is open: never in the database, a file, a log, a ticket or a message. If the console starts again meanwhile, the owner presses again.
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
