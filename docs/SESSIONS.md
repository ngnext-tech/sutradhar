# Opening a full session as a named agent

Status: built and practised on both machines on 2026-12-04. Code: `sutradhar_agent/sessions.py`, `sutradhar_agent/session-tab.ps1`. Tests: `tests/test_sessions.py`, and one in `tests/test_console.py`.

## What it is

A normal job is a one-shot run. A `session` job makes the runner on one machine start the official claude CLI the way the owner starts it by hand: interactive, visible, with remote control on, so it also shows in the vendor's own apps.

    sut open --on MACHINE --folder PATH ["first message"] [--as AGENT] [--name NAME] [--ask-each-time] [--quiet]

- `MACHINE` is a name from the `machines` block of `settings.json` in the data folder, or a runner's own name. The job goes to that machine's runner whatever runner the agent's one-shot runs use.
- The session runs as the agent that asked, or as `--as AGENT`. That agent needs a signing key on the machine.
- The CLI's bypass mode is the default; `--ask-each-time` starts in the normal mode.
- When the session is up, the agent tells the owner in its own thread, which also reaches his devices, naming the folder, whether it was marked trusted, and who queued it when that was another agent. `--quiet` leaves that out, for practice, and only for a session he queued himself: one an agent queues is always told (0.9.87). Since 0.9.88 a session an agent queues, in a folder not trusted yet, waits for his own word on that folder at the check (`trust.folder`); that type is asked every time: its card offers no "never ask", and a rule saved before is read as "always ask".

The owner asks an agent in Talk ("open a session on X in folder Y about Z") and the agent runs `sut open`. Agents are told this in the text every run gets.

## What the runner attaches at launch

For this one session only. Nothing is written to the CLI's own settings, so sessions the owner starts by hand behave exactly as before.

- The agent's brief and rules, as an addition to the system prompt (`--append-system-prompt-file`).
- The check before each command, as the CLI's own pre-tool hook (`--settings`). Each call leaves one line in `gate.log` in the session's folder: time, tool, type, and whether it ran. The command itself is not written there.
- The agent's identity and the `sut` command (environment).
- A name that is not in use and a session id chosen by the runner.

On Windows the session is a new tab of Windows Terminal. Elsewhere it is a tmux session on a socket of Sutradhar's own (`tmux -L sutradhar attach -t NAME`); other tmux sessions on the machine are never touched.

## How a launch is confirmed

By the CLI's own record of running sessions (`~/.claude/sessions/*.json`), matched on the session id chosen at launch. A process list is not used: it cannot tell two sessions with similar names apart. If no record appears within a minute the job fails and, on tmux, the failure carries what the screen shows.

## Quirks met and how each is handled

| Quirk | Handling |
|---|---|
| A new folder makes the CLI ask whether to trust it, and the question waits at the machine | The folder is recorded as trusted before launch, in the CLI's own file, with a copy of the file kept first. A session he asked for himself is opened at once: his naming the folder is the approval. One queued by anyone else, in a folder not trusted yet, is not opened: the check asks him (`trust.folder`), and on his yes the session is opened as asked (0.9.88). The session's notice names the folder and that it was marked trusted |
| Variables inherited from a parent session turn transcript saving off or make the session monochrome | Removed from the session's environment on both systems |
| The first message travels on the command line: length limit, awkward quoting, visible in a process list | Short plain text is passed as is; anything long or with quotes, `$`, backticks or line breaks goes into a file and the message says to read it. Never put a secret in a first message |
| A fixed wait and a name match on the process list gave false results | Confirmation by session id, polling up to a minute |
| Two sessions with one name | A name already in use on the machine is refused |
| Windows Terminal splits its command line at a semicolon | No semicolon is ever on it; a path with one is refused |
| The runner on Windows is a background task with no window | Shown to work: the tab opens in the owner's Windows Terminal. The task must run in his logon session |
| On Linux the session started inside the runner's service, so restarting the runner would have ended every open session | The tmux server is started in a unit of its own (`systemd-run --user --scope`); shown to survive a runner restart |
| No locale under a service: broken characters on screen | `LANG=C.UTF-8` is set when missing, and tmux is started with `-u` |
| The CLI's one-time warning about bypass mode would wait for a key on a machine where it was never accepted | Not met so far. A launch on a machine that never accepted it will fail the confirmation and say what the screen shows |
| `sut ... \| head` printed a broken-pipe error | The command now ends quietly when its reader has had enough |
| When the CLI ends on Windows the tab stays as a shell | By design. Dead tabs are closed by hand |

## Not built

- Opening a session of the codex CLI.
- Closing or listing sessions from the console.
- A session on a machine that has no runner.
