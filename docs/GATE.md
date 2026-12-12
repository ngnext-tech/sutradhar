# The check before commands

Status: built and verified on 2026-12-03 (step 6 of the first cut). Code: `sutradhar_agent/gate.py`, the `/api/gate/check` and `/approval` routes in `sutradhar_console/app.py`, migration `0004_gate.sql`.

## What happens

1. The runner starts the `claude` CLI with one extra setting for that run: the CLI's own pre-tool hook calls `python -P -m sutradhar_agent.gate` before every tool call. The hook is the CLI's feature, so asking does not depend on the model remembering.
2. The hook decides with plain patterns whether the call is one of the high-risk types. Most calls are not, and pass at once with no network call.
3. For a high-risk type it asks the console what the owner's saved rule says:
   - **never ask**: the call runs.
   - **always ask**: the call is stopped and an approval appears on "Waiting on me". One approval lets that exact action run once.
   - **ask twice**: the same, and the owner must approve two separate times.
4. A stopped model is told why, and told not to look for another way. When the owner approves, the console queues a new call to the same agent to carry out exactly that action; it passes the check once.
5. Each approval card also asks the second question: how that type is treated from now on. The answer is saved as the owner's rule and decides every later case. Every decision is stored as a message signed by the owner.

A type nobody has ruled on yet is treated as "always ask" and marked as new on the card.

## Types and the seed rules

Seeded, all "ask twice", as agreed: `delete`, `pay`, `post`, `production`. Actions are classified into finer types so the owner can relax one without relaxing the rest; a finer type with no rule of its own uses its parent's.

| Type | Examples the patterns catch |
|---|---|
| `delete.files` | `rm`, `Remove-Item`, `find -delete`, `docker rm`, `kubectl delete` |
| `delete.temp` | the same, when every path is in a temporary folder |
| `delete.git` | `git reset --hard`, `git clean`, forced or deleting pushes |
| `delete.data` | `DROP TABLE`, `TRUNCATE`, `DELETE FROM`, `dropdb` |
| `delete.remote` | connector tools whose name says delete, trash, remove, cancel |
| `pay` | payment provider addresses; connector tools for payments, purchases, carts |
| `post.code` | `git push`, publishing a package, pushing an image |
| `post.public` | pull requests and issues, social and chat webhooks, sending mail from a shell |
| `post.message` | connector tools that send, reply or forward. A tool that only writes a draft (`create_draft`, `create_reply_draft`, `update_draft`) is not one: nothing leaves, and the call runs without asking. Sending a draft is a send |
| `production.service` | `systemctl restart`, stopping services, reboot |
| `production.deploy` | `kubectl apply`, `terraform apply`, `docker compose up`, deploy scripts |
| `production.dns` | writes to DNS provider APIs |

## Hardened on 2026-12-04 (0.9.17)

After an outside review found the check thinner than this page said (`docs/ops/MISTAKES.md`).

- **A broken check stops the call.** Unreadable input, an error inside the check, or the check failing to start all end as "stopped". Before, only a clean refusal stopped a call; a crash let it through.
- **Proof at the start of work that the check is called at all.** Before a runner starts any `claude` job or session it needs a proof for the CLI version installed: a test run in which the model is told to issue one harmless marked command, which the check must stop and mark. No mark, no agent work on that machine, and the reason is reported. Proven once per CLI version and per Sutradhar version, and again every day: a proof kept by an earlier Sutradhar is asked again at the first job after an update. This is the guard against a CLI update that changes how hooks are loaded. A test run that the tool's account refuses for credits (an empty balance) proves nothing either way: since 0.9.84 the reason says the tool is out of credits and that the check is not at fault, and the job is held as out of credits (`docs/SURVIVE.md`) instead of failed. The proof has a second test run, with a check that fails as it starts, which must stop the call. Since 0.9.84 that check is a stand-in put first on the path the hook's Python reads: it stops every call with an error, as the check does when its code cannot be loaded, and leaves its own mark (a fresh nonce) only when the call it stopped is the test command, read as the shell would split it: the first command of the line (after `NAME=value` settings, or PowerShell's call operator `&`), whose program is the very interpreter the test command names (not another program with "python" in its name, nor a mistyped path; letter case and either slash count as the same only on Windows), then `-c`, then exactly that run's code (which opens the file to write the nonce), alone or given whole to a shell's `-c`; one after another command (`true || ...`, `false && ...`) may be skipped by the shell and does not count. A command that only names or prints it (`echo NONCE`, `echo "python -c ..."`, a here-document) is stopped and leaves no mark, since it would have made nothing had it run. The second run counts only when all three hold: its mark is there (the CLI called the check before that command and it was refused), the file the command would make is not (the failure stopped the call), and the run ended normally. A run in which the model tried another tool, was refused and ended normally leaves no mark and proves nothing. Only a second run in which the call ran (the file was made) fails the proof, and then no agent work starts for that tool on that machine until the proof is tried again ten minutes later and passes. A second run that showed nothing either way (it answered DONE without calling its shell, ended with an error of the tool's own, or was stopped by time, by a usage limit that resets or by a network error) fails no work: the first run has already shown that the check is called, so jobs go on. That second run is not kept as good, though: the proof itself, not the work, is tried again at the first job ten minutes later, and again after that until a second run shows the check stopping the call; only then is it good for a day. On Windows codex is taken to run its shell commands through PowerShell (its hooks are, seen live; its shell commands not yet seen live), so its test command is given as PowerShell needs it (`& "C:\...\python.exe" -c "..."`), and only its stand-in reads the `&`; claude and grok get the plain form, and an `&` there (or inside `bash -c`) counts for nothing, since bash would run nothing. A second run that shows nothing is said once in the runner's log file when it starts to (through the runner's own log, so a runner started by `pythonw` writes it too), since it is then asked again every ten minutes, two test runs each time, until one shows either way. What a proof shows, and no more: that this CLI on this machine, at that version, called the check before one test command and that a check which fails as it starts stopped that command. It does not show that every later call of every tool is checked, nor that the check's patterns catch any given command (see the limits below), nor anything about a change in how the CLI loads hooks within the day the proof is kept.
- **What the standby shows him is the owner's too (since 0.9.84).** The working copy's `tickets` folder, and this machine's state folder (`%LOCALAPPDATA%\sutradhar` on Windows, `~/.local/state/sutradhar` elsewhere: the outbox and `sync.json`), are protected like the rules, whether a command names the folder or names `LOCALAPPDATA` or `XDG_STATE_HOME` with `sutradhar` shortly after it, in any of the usual forms (`$env:LOCALAPPDATA\sutradhar`, `Join-Path $env:LOCALAPPDATA "sutradhar\..."`, `%LOCALAPPDATA%\sutradhar`, `${XDG_STATE_HOME:-$HOME/.local/state}/sutradhar`): an agent that edited a ticket file or a queued write there could put before him, on the standby, a question the server never asked. Not covered: a folder moved by `NG_NEXT_SUTRADHAR_STATE` or `NG_NEXT_SUTRADHAR_WORKING_COPY`, a data folder not named `sutradhar-data`, and a script (`python -c` with the client's own code) that writes there without naming the path; the general limits below hold here too. The ledger command writes there through its own code, not through an agent's tool, and is not stopped.
- **Commands are read piece by piece.** A command is split into its separate commands; each is judged as written and with wrappers and the program's folder taken off, so `sudo -n /bin/rm x` is read as `rm x`. What is inside `bash -c "..."` is read too. A command that only reads is not judged by the words it reads, so searching a file for the words of a database delete is no longer stopped. A command that cannot be split is matched whole, as before.
- **New type `protect.rules`:** changing a rule file, an agent profile, a routine, the settings (`settings.json` and everything in `settings-backups/`, whose `last-readable.json` decides while the file is broken; since 0.9.83), a key, or the check itself, through the edit tools or a shell command. Reading them is free. Nobody has ruled on this type yet, so it is "always ask".

## The codex CLI (0.9.18, 2026-12-04)

The codex CLI runs through Sutradhar without its own sandbox and approvals, as claude runs in its bypass mode, with this check in front of it. A profile may still name one of codex's sandbox modes.

- **How it is attached:** for one run only, on the command line (`-c hooks.PreToolUse=...` and the flag that skips the hook's trust question). Nothing is written to codex's own configuration. The hook's input has the same shape as claude's, so the same check reads it. A file patch from codex is judged by the files it names: a deleted file is a delete, a protected file is `protect.rules`.
- **What codex's hook does on failure,** from the CLI's own source and then seen live: a hook that errors or exits oddly is marked "failed" and **the call runs**. Only exit code 2 with a reason, or an explicit deny, stops a call. So everything depends on our command always ending in exit 2 with a reason when anything is wrong.
- **Seen live:** codex on Windows runs hooks through PowerShell. The form used for claude (`"python" -m ... || exit 2`) failed there, the hook was marked failed, and the test call ran. The proof refused to start work because of it. The PowerShell form (`& "python" -m ...; if ($LASTEXITCODE -ne 0) { exit 2 }`) stops the call.
- **The proof has two parts now, for every CLI:** the marked call must be stopped and marked; then, with a check that fails as it starts (a stand-in that marks that it was called), the stand-in must be called and a harmless command that would create a file must create nothing. Per CLI, per CLI version and Sutradhar version, per day; the stand-in marks only the test command it stopped. Seen live on 12 Dec 2026 with claude 2.1.346 on the laptop: proven in 40 seconds. Not seen live yet with grok (its account was out of credits; the proof said so and kept nothing) or codex.
- **Inner time limit:** the check stops itself with a refusal after 22 seconds, inside the CLI's 30-second limit for a hook, so a hanging check does not turn into "no objection".

Not covered, stated plainly: a hook launcher that cannot start at all (the shell itself missing), further input typed into a shell codex already has open (no new check is made for it), and a full interactive codex session, which is still not built.

## Tuned from the first real false alarms (0.9.21, 2026-12-04)

A scheduled run built a lab in a container and was stopped six times for things that were its own and reversible. From that:

- **File deletes are judged by the program being run,** not by the word: `docker rm` and `git rm` are not file deletes. Shell keywords (`then rm ...`, `do rm ...`) and `-exec rm` are still read.
- **New type `delete.container`:** removing a container or an image. It falls under the owner's rule for `delete` until he rules on it by itself. Volumes hold data and stay `delete.files`.
- **Inside a container:** what `docker exec` runs is read, and is not the machine's own service or files: a reload of the container's web server is not a production change, a delete in there is `delete.container`. A command that also touches the machine is judged by its worse part.
- **Here-documents:** content written to a file by `cat` or `tee` is data and is not judged; fed to a shell it is read as commands; fed to an interpreter or a database client it is matched whole.
- **`ssh host "command"`:** the command for the other machine is read like any other.
- **Second round, the same day (0.9.23):** an agent reading logs on another machine was stopped three times. Fixed at the cause: a command carried inside `ssh`, `bash -c` or `docker exec` is read by itself, and the carrier is judged without it, so words inside a search pattern are not taken for commands; programs and verbs that only read (`journalctl`, `systemctl status|list-units`, `docker ps|logs`, `virsh list` and the like) are known as such; `reboot` and `shutdown` count only as the program being run. One hole closed on the way: text piped into a shell (`echo "..." | bash`, `... | ssh host sh`) is read as commands.
- **Withdrawn requests:** a request for approval made by a scheduled run is withdrawn when that run ends, because an approval arriving later could only start the action out of its context. The writer that asked may also take its own request back (`sut approvals --withdraw ID --why "..."`). The row stays in the database with who and why; the owner's list no longer shows it. A request from a job the owner or an agent started by hand stays until he answers: nothing expires by time.

## Asked where the owner is (0.9.38, 2026-12-05)

From a case on 5 Dec (`docs/ops/MISTAKES.md`): the owner was in an agent's chat, the request stood only on "Waiting on me", and his yes ran twenty minutes later.

- **One record, two places.** The request is drawn as a card in the thread of the agent that asked and on "Waiting on me". While it waits, the card stands at the foot of the thread, below every message, however long ago it was asked (0.9.41: on the first real use it stood at the time it was asked, five messages up, and the owner did not find it); once answered it stands at the time it was asked. A thread page left open, as an installed app is, loads itself again when the console has a newer version, unless he is typing. Both are the same row of `approvals` drawn by the same template (`_approval.html`), with the same buttons and the same "from now on" question. Answered in either place, both read the same.
- **Every state is readable:** asked; approved once (1 of 2); approved; let through (the check passed the step, with the time); refused, with his words; withdrawn. "Waiting on me" keeps a list of what he answered in the last day.
- **The push opens the chat card** (`/talk/AGENT#approval-ID`) when the asker has a thread, else the waiting list.
- **Only the buttons approve.** A typed "yes" in the chat is a message to the agent, never an approval. A message that only says approved ("approved", "it's approved", "yes, approved"), sent while a request of that agent waits, starts no work: the console answers it with a link to each waiting card (0.9.81; the owner's typed "It's approved" had become new work in the agent's first thread).
- **The card stands where the request was made.** A request made while the agent worked on a message in a thread he opened is drawn in that thread too, and its buttons return to it. The agent is given the link to the card in the reason it is stopped, written as a link the console draws (`[the request](/talk/AGENT?t=ID#approval-ID)`), so its line "this step waits for your approval" carries it.
- **An approved step can do what was approved.** It runs on the tool, model and effort the stopped job ran on (a question's, a routine's or a message's; recorded when the job starts, when its run returns and when it ends, and if all three were lost, chosen again as for that kind of job, a question's tier included), in that tool's writing mode named on the command line whatever the agent's own mode. The step the console queues in his name (a `call` from `owner` that names the approval) runs once in the tool's writing mode, named on the command line (claude `bypassPermissions`: a resumed session given no mode goes back to the one it was started in), even for an agent whose profile runs it read-only (codex `read-only`, claude `plan`); the check still lets only that step through. The card says so before he answers. The step's text says it is his own answer, recorded and signed in his name, with the approval's id, and not a message relayed by another agent; the shared instructions every agent reads say the same. (0.9.81: an approved step of a read-only reviewer was started read-only again, and the model refused it as "a relayed approval".)
- **A review never acts.** A run of a `codereview` job is never stopped to ask the owner: any step the check classifies is refused at once, before any rule or approval is looked at (a "never ask" rule or an approval given for another run does not let a review act; offline, the hook refuses it too), and the reviewer is told to say in its review what it could not check (0.9.81: a reviewer's probes reached the owner as requests, and failed even when approved).
- **The approved step goes first** (migration `0010`: `jobs.front`, and `claim_job` orders by it).
  - The job it was stopped in has ended: the step is carried out in that job's own model session, on the runner that holds it (`resume_session` in the payload; the session a job ran in is now kept on the job when it ends). The agent is given only the approval to read (a reviewer also the note that this is not a review), and has what it knew. The step runs on the tool the stopped job ran on (the runner records it when a job starts, and the session when a run returns, failed or not), whatever the agent's own tool or a routing rule says, since the session is that tool's; claude, codex and grok sessions are all resumed. Only such a step resumes a session: an agent's own call may not name `approval`, `resume_session` or `beside` (the console refuses it).
  - That job is still running: the step runs beside it at once in a session of its own, on the tool that job is on (`beside` in the payload), the one exception to "never two jobs for one agent".
- The agent's report of the step goes to its own thread when the stopped job named no thread.

## Limits, stated plainly

- The patterns are a net, not a proof. A command written in an unusual way can slip through, and a harmless one can be stopped. The list is in one file and is meant to grow from real misses.
- **A script the agent writes and then runs is not seen.** Only the call that runs it is judged, not what is inside the file. The answer to that is a container or an operating-system sandbox around unattended runs, which is not built.
- A shell command that changes a protected file through a relative path, after changing folder, is not recognised. The edit tools are.
- The check is started with `python -P` (since 0.9.83), so it always loads the installed package. Before, Python put the run's current folder first, and a run standing in a folder that held a package named `sutradhar_agent` (a review's copy of the code under review, or one an agent wrote) ran that copy as the check. `PYTHONPATH` is built with the checkout first and never an empty or relative entry, since Python reads one as the current folder even under `-P` (a job's `json.py` would otherwise be imported by the check). Python 3.11 or later is needed for `-P`. Only `gate.py` of the installed checkout is a protected path; the modules it imports are not, so a job with write access to the installed checkout itself is a limit.
- It covers `claude` runs started by a runner. A session the owner starts by hand is not checked unless the same hook is added to that machine's own CLI settings, which is the owner's choice.
- The `codex` CLI is under the check since 0.9.18 (see above), with the limits listed there. Without its sandbox the check is the only thing in front of it.
- If the server cannot be reached, a high-risk action waits, except for types the owner has set to "never ask" (the laptop keeps a copy of the rules). During a review even those wait: a review never acts.
- "The model judges whether a new kind of action is high risk" is not mechanised: only the listed types are caught automatically.

## What is refused without asking

Two things are stopped by the same check before any rule about asking is looked at, because no approval makes them right:

- **A site the owner has named as never to be opened from this machine** (`blocked_sites` in that machine's `settings.json`; `docs/SETTINGS.md`). A fetch tool given its address, or a command that fetches (`curl`, `wget`, a script that opens a page, a browser driven by a program) and names it, is refused. A name covers its subdomains. Writing the name into a note or a file is not a fetch and runs.
- **A fetch under a browser's name**: a command-line fetch whose user-agent option or header says Firefox, Chrome or the like (`refuse_browser_name`, `yes` unless the owner sets `no`). A model that is refused by a site tends to try this by itself; a site that refuses automated reading is then simply not read.

The model is told why and told not to look for another way (a mirror, a cache, a proxy). Nothing is asked of the owner and nothing is sent to the server; the refusal is in the session's trace as `refused`. Limits: the patterns read commands as text, so a program written to hide the address it opens is not caught, and a search made by a model's own search tool does not leave from the machine and is not covered.

## sed: a read only in a known shape (0.9.75)

`sed` both reads and writes, depending on its options and its script. It counts as a read only in a known shape (`sed_reads` in `sutradhar_agent/gate.py`):
- options from a short list that take no value, written in full (`-n`, `-E`, `-r`, `-s`, `-u`, `-z`, `--quiet` and the like); no abbreviation, no `-i`, no `-f`;
- a script whose every command is one that prints, moves or ends (`p`, `d`, `q`, `n` and the like);
- `s` and `y` delimited by `/`, with flags that neither write nor run anything.

- the shell leaves its words as written: outside quotes only letters, digits, spaces and `_ . / , : = + @ % ^ -`; inside double quotes no `$`, backtick, backslash or `!`; no `$'...'`. A variable, a glob, braces or an escape would let the shell turn a read into a write before sed sees it (`p=-i; sed $p ...`).

Anything else, however harmless, is judged like any other command. Two tests run real sed: one over generated options and scripts, one through `bash -c` on commands a shell rewrites. Each fails if a file appears or a protected file changes where the check let a command pass. Reviews in 0.9.75 found six ways earlier versions let a write through: another delimiter, `-f`, an attached `-e`, an abbreviated long option, a long option taking the next word, and a space after a label (GNU sed ends a label there and reads the next word as a command).

Two more conditions came from the same reviews: sed must be the command itself, not words handed to it by a wrapper such as `xargs` (which can add `-i` from its input), and nothing in the command may define a function or an alias, turn on history, or change `PATH`, since any of these can change what a later `sed` means.

**A limit this does not close.** A protected path built by the shell (a glob such as `sutradhar-dat?/rules`, braces, a variable, `$'...'`) is not recognised as protected, for any command that writes, not only sed. The same holds for a redefinition made by indirection: a function built by `eval` from pieces, a sourced file, `BASH_ENV`, a `BASH_FUNC_sed%%` variable passed through `env`, or `LD_PRELOAD` in front of a command. Words are not the right tool for this; the operating-system sandbox for unattended runs (planned next) is, and these cases are on its test list.

