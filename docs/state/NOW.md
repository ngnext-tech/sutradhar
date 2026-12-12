# NOW

The state of the project. Read this first.

The state of a particular installation (what runs where, since when, what waits on its owner) is not kept in this repository. It lives in that installation's private data folder, in `state/NOW.md` and `state/INFRA.md`.

## Version

0.9.84 (`VERSION`; 0.9.82 was skipped: its digits reduce to 1; 0.9.73 was skipped: its digits reduce to 1; 0.9.64 was skipped: its digits reduce to 1).

## What is built

| Part | In one line | Read |
|---|---|---|
| Ledger | Every change to a ticket is a signed, chained event in PostgreSQL; tickets are what the events add up to | `docs/DATABASE.md`, `docs/LEDGER-FORMAT.md` |
| Console | Agents down the side (pinned, then by activity; each with its machine's state and what waits on the owner), the thread in the middle, the agent's panel (threads, activity, files, machine); a drawer and full-screen panel on a phone; installable on a phone | `docs/CONSOLE.md`, `docs/ARCHITECTURE.md` |
| Review | `sut review` has a second model read a change (another tool, else another model, else a fresh session), read-only; the verdict on the ticket; an agent cannot close it on fix first | `docs/REVIEW.md` |
| Chief | An agent marked `chief: true` stands first, confirms a request before starting, hands agreed work to another agent in a new thread (`sut handoff`), writes new agents on the owner's yes (`sut agent-new`) | `docs/CHIEF.md` |
| Threads | Each agent has threads; a thread keeps notes the agent writes and continues its session from one message to the next (`claude`, `codex` and `grok`), and starts from the notes when it cannot, saying so | `docs/THREADS.md` |
| Installing | By the owner's own agent, from `SETUP-PROMPT.md`: it asks, runs the steps of the guide and checks each one. One command says pass or fail per check (`python -m sutradhar_agent.doctor`). The console listens on its own machine only unless the owner chooses a wider address | `SETUP-PROMPT.md`, `docs/INSTALL.md` |
| Sign-in | A password set with a one-time code, or Cloudflare Access verified by the console itself | `docs/INSTALL.md`, `sutradhar_console/access.py` |
| Runners | One per machine; they take jobs and start the official `claude`, `codex` or `grok` CLI | `docs/SURVIVE.md` |
| Queue | A job waits only for a job it is connected to; a cut-off run carries on; a plan's limit is a wait | `docs/SURVIVE.md` |
| Intake | Short replies bound by rule; a run-on message split into one ticket per ask; work starts in the folder of its subject | `docs/INTAKE.md` |
| Check before commands | Deleting, paying, posting and changing production need the owner's own word | `docs/GATE.md` |
| Proof behind "done" | A closing is checked by rule; outbound work is read by a second agent | `docs/PROOF.md` |
| Routines and reminders | Scheduled work with a script in front that decides whether a model is needed | `docs/ROUTINES.md` |
| Sessions | A full interactive `claude` session opened as a named agent on a named machine | `docs/SESSIONS.md` |
| Archive and search | Every transcript kept unchanged, from each machine whose owner said so (`copy_transcripts`; unanswered, nothing is copied); one search over ledger, files and session history | `docs/SEARCH.md`, `docs/SETTINGS.md` |
| Second machine | Working copy, outbox for offline writes, nightly snapshots, a standby console | `sutradhar_agent/local.py`, `sutradhar_console/standby.py` |
| Notifications | Web push to the owner's own devices | `sutradhar_console/push.py` |
| Files | A file named in an answer opens in the console; the owner can give a file | `sutradhar_console/files.py` |
| Settings page | Every setting in plain words, its value said against the default and the other machines, the key and file behind Details; changed from the console (checked, the old file kept, each change logged, Reset and Undo); a runner's own values reach its machine at its next sync when that runner keeps a working copy (`--working-copy`); usage, notifications, each machine's version | `docs/SETTINGS.md`, `docs/CONSOLE.md` |
| Thread sync | A `claude` session run on one machine can be opened on the other, in the matching folder. The same for `grok` sessions when a pass names them (`--tools claude,grok`) | `sutradhar_agent/threads/` |
| Nightly dump and export | A checked dump, 14 kept; every ticket as a file in a local git repository | `deploy/nightly.sh` |
| Settings | One file in the data folder; every key has a default | `docs/SETTINGS.md` |

## In flight

- **Making the repository fit for strangers.** Done: one documented settings file (`docs/SETTINGS.md`), with the name of the server as a setting. Done as well: an install guide (`docs/INSTALL.md`) and a set-up prompt for the owner's own agent (`SETUP-PROMPT.md`), followed from nothing on a clean Ubuntu 24.04 machine by an agent that knew only the repository; installation state moved out of the repository. Not yet rehearsed from nothing: a Windows second machine, and agent work on a machine whose CLI was signed in for the rehearsal. Code comments, some identifiers and several documents still carry the first installation's own names for its two machines.
- **The owner is asked before any transcript is copied (0.9.49).** A runner copies session transcripts to the server only when its machine's `settings.json` says `copy_transcripts`: `all`; unanswered, it copies nothing, and the check command says so. The set-up prompt asks the question. An installation updated from an earlier version stops copying until the key is set (`docs/INSTALL.md`, section 10). The Settings page offers all, none or ask for each machine. Not built: a command that removes what was copied.
- **The console revamp (planned 2026-12-09).** 0.9.66 threads that keep their context, 0.9.67 no splitting in a thread the owner opened, 0.9.68 the new layout (agents in a sidebar, the thread in the centre, an agent panel, phone layout; `docs/CONSOLE.md`), 0.9.69 the fixes from the screen review, 0.9.70 the chief (`docs/CHIEF.md`), 0.9.71 Settings in sections, 0.9.72 `codex` and `grok` threads continuing their own sessions, and 0.9.74 a "Get started" page for a new installation: done.
- **Every release is reviewed by a second model (0.9.75 to 0.9.77).** The review reads the change the server works out from two commits bound by git's own hashes. It starts only at an accepted commit: a ship, or a baseline the owner sets in `review_baselines`. An installation with neither refuses every review until he sets one. The closing gate holds for agents and imports (`docs/REVIEW.md`). Since 0.9.78 every review also checks that the documents a change touches are still true and whole. The install guide gives a Windows PC its way in: the server part in WSL. A message of the owner's with a "?" is answered with the tool in its read-only mode, and nothing is done on it until his next message that means go (`docs/QUESTIONS.md`). Since 0.9.80 the model and effort of each piece of work are picked by its tier from a model catalog whose changes a weekly watch proposes to the owner, under his overrides (`docs/ROUTING.md`).
- **0.9.81:** an owner's approval can be carried out end to end from the console, through any agent (`docs/GATE.md`, `docs/THREADS.md`): the approved step runs with write access once and says it is his own signed answer; the card stands in the thread the request came from and the agent links to it; a bare "approved" is shown the card; the runner carries an agent's `TO <agent>:` lines; a reviewer talked to answers without a verdict; a review never asks him. With it, the edges found by the review of 0.9.80: a path's names are split into words as a reader splits them, a pinned reviewer tool keeps "a model that wrote none of it", the tool beside Send no longer decides the split nor drops a read-only mode. 0.9.83: Settings in his words (values said against the default, key and file behind Details, a switch, a stepper, lengths of time typed as said, Reset, Changes with Undo, notifications, each machine's version); notices one line each, those with an action always shown and plain warnings folded into one line when there are more than two; the sidebar foot shows usage or nothing; the waiting card sticks below the header bar; a settings file broken by a hand edit neither stops the console nor drops to the defaults: the console and the runners read it through one read that keeps what it last held (on disk too, for a restart, in `settings-backups/`, which the check before commands now protects), every page says the file is broken, a runner whose own machine's file is broken says so in its log and with each request for work, and every console page names that machine until it says the file reads again or has not been heard from for seven days (kept across a console restart; the server's own runner is covered by the console's own line); the check before commands is started with `python -P` and a `PYTHONPATH` with no empty entry, so a job's folder is never imported by it, which needs Python 3.11 or later on every machine with a runner; and the five readers that stand apart say so instead of going on (`docs/SETTINGS.md`); a time zone the machine does not know is said on every page. Next: the agents' rules, as the owner asked. 0.9.84: pressing Answer on a ticket sends his words, as one job carrying the ticket, to the agent that last worked it (else the chief), unless the setting `answer_starts_work` says no; a job tied to a ticket is told to write its outcome there, its answer is put on the ticket (and on each ticket a chat reply was bound to), and when it ends having changed nothing on it, the reason it failed is put there and a ticket still open comes back to the owner's Waiting list (`docs/INTAKE.md`, section 5). A review is never read above effort `high`, whatever its tier or pass, and an effort in a routing rule of the owner's for reviews is a ceiling the review chooser now reads (`docs/ROUTING.md`, sections 3 and 5). With it: an HTTP 402 or a used-up balance is read as out of credits, and a proof of the check refused for credits holds the job instead of blaming the check; an address that answers 405 counts as evidence; `sut` prints any text into a pipe on Windows and starts from Git Bash; the settings save opens its record before it makes the kept copy, guards the record's flush and close, names the part that failed, and refuses an absurdly long length in words. A review no longer waits for the running job that asked for it (migration 0019): the first release built inside a job found that each waited for the other. A runner with every place taken still takes one code review beside them (migration 0020), so a builder on the only runner is not stuck behind its own review. An Answer gets a job of its own: it never joins an agent's queued call, an earlier Answer's job not yet started is replaced, the same form submission sent again (its id `sub`) or the same standby event replayed starts nothing, and a standby Answer to a ticket closed since is refused; the console's ticket lock is the ledger's own per-ticket lock. A settings change cut off before the file was written is shown as not in force. Found by its reviews and fixed before release: a new Answer in the same words is new when its form says so; only the owner's own chat reply binds a ticket for choosing who gets his Answer; a database failure is 503, so the standby keeps the Answer; a given-up Answer job brings its ticket back, "heard" is by the server's clock, and work that is not moving counts as nothing going on the ticket; a returned ticket is read for something outbound in the whole answer; the check's proof stands only on a second test run that ended normally. Then: an Answer carries the ticket's event number as his page showed it, and one to a ticket someone else changed since is refused, on the standby too (`seen`); closing a ticket cancels the job his Answer started that has not begun, and claim_next never hands one out (migration 0021); one standby submission is one signed write; a job that ended while other work on its ticket was going waits on it (`outcome_waits`), the last to end reads every held answer for something outbound, and the sweep brings the ticket back once that other work stops moving (so a ticket behind a runner that never comes back is no longer silent); a final note refused by a passing error is tried three times and the whole answer is kept (`unnoted`); any database error but a refusal of what was sent is 503; `answer` in a job's payload is the console's alone; `bin/sut` keeps only /-rooted path entries on Linux; the check's proof needs a stand-in check to have been called and to have stopped the call (proven live with claude 2.1.346 on the laptop, not yet with grok or codex). Known limits, to be lifted in 0.9.85: a broader routing rule before the rule for reviews hides the review-effort ceiling (`docs/ROUTING.md`); a new Answer that is a question replaces an earlier Answer's go-ahead not yet started, so that go-ahead waits for his next word (`docs/INTAKE.md`); a save later replaced by a hand edit of the settings file is marked Not in force with a reason that is then wrong (`docs/SETTINGS.md`, `docs/CONSOLE.md`); with `per_agent` at 1 and the review given to the builder's own agent, a builder can hold the only place its review could use (`docs/SURVIVE.md`); a refusal for credits that is a bare HTTP 402 with no words about credits or balance is not read as out of credits; a length of time is refused past a year though a count may be larger (`docs/SETTINGS.md`). Then: a queued job on a ticket is free to start from the latest of its own time, the moment it was put back after its runner went quiet (migration 0022) and the end of the last job connected to it, so a ticket no longer comes back while the next job on it is about to start; a second proof run that shows nothing either way fails no work and is only asked again ten minutes later, and only a call that ran fails the proof; closing a ticket also takes it off a queued chat reply bound to it, cancelling one left bound to nothing open (migration 0023); the standby keeps a submission's write, whole, before the key that marks it kept; a test runs `bin/sut.cmd`; public text names no ticket or review of this installation, and a test checks it; ROUTING, SETTINGS and CONSOLE state the limits above that make a page or document say otherwise, each with a test. Then: a standby Answer names the writes queued on its machine that its page showed applied, and is not refused for them; the Answer forms hold the ticket's version as a field, so they answer with the script off; a write the server keeps failing on holds only its own ticket or thread in the outbox, and the log says so; a job whose hold has ended counts as about to start; a standby whose files were updated while it ran refuses answers until restarted, and the update steps restart it; ARCHITECTURE and DATABASE say how an Answer is checked and what it carries. Then: a job has reported only when its ticket's status or evidence was set, and a failed job never has, so its open ticket comes back; an Answer nobody can take (no agent on the ticket, no chief) is refused and the ticket stays on his list; only the CLI's own report of a 402 is read as out of credits; a test runs `bin/sut` under Git Bash; the install guide, the set-up ticket and this file say one true thing each. Release state: fixed and tested in the build clone, waiting for one more review, not deployed.
- **Not built yet, next in the planned order:** outbound routes (mail, posts), each send carrying a key so a retry cannot act twice; a container or operating-system sandbox around unattended runs.
- **Thread sync** covers `claude` threads, and since 0.9.52 `grok` sessions when a pass names them (written by Grok's own agent against version 1.0.104; its CLI listed and exported a session installed from the three archived files; a resume inside its own screen is not shown, and no pass against a real machine's Grok folder has run). Nothing in this repository syncs `codex` threads.

## Known limits

Each part's document has its own "Limits" section. The ones a contributor should know first:

| Area | Limit | Read |
|---|---|---|
| Check before commands | The patterns are a net, not a proof. A script the agent writes and then runs is not seen. A session started by hand is not checked | `docs/GATE.md` |
| Check, codex | A codex hook that errors lets the call run; everything rests on the hook ending with exit code 2. No full interactive codex session | `docs/GATE.md`, `docs/SESSIONS.md` |
| Queue | Carrying on after a cut-off works for `claude` only. A plan's limit is recognised from the CLI's wording. Two jobs on one machine share its files. Two messages in one chat thread wait for each other | `docs/SURVIVE.md` |
| Intake | The split uses a model and can miss a boundary. Lookup matches words, not meaning. Splitting runs for `claude` agents only. The folder choice is a judgement | `docs/INTAKE.md` |
| Proof | "Answers" is not "is right". A file's existence is checked, not its content | `docs/PROOF.md` |
| Routines | A minute that passes while the console is down is skipped. The Routines page lists them; it does not edit them | `docs/ROUTINES.md` |
| Copying transcripts | All sessions of the supported CLIs for a user, or none; nothing in between. No command removes what was copied | `docs/SETTINGS.md`, `docs/INSTALL.md` |
| Search | Words and phrases only, no search by meaning. A reader change that changes keys needs a reload and `verify` | `docs/SEARCH.md` |
| Sessions | Cannot be listed or closed from the console. None on a machine without a runner | `docs/SESSIONS.md` |
| Threads | `claude`, `codex` and `grok` sessions are continued; a codex resume is proven in tests only until codex has credits again. Threads cannot be renamed or closed. Approval requests stand in an agent's first thread, and in the thread he opened where one was made | `docs/THREADS.md` |
| Chief | Confirm-first is a rule in its brief, not a check in code. A new agent's key is made on the server only. The chief does not see the answers of the agent it handed to | `docs/CHIEF.md` |
| Console layout | The sidebar's counts and dots follow what happens every 15 seconds while a page stands open, not at once. A runner's state and the usage per tool are known only since the console last started | `docs/CONSOLE.md` |
| Standby console | Answers on tickets only. The owner's key is protected by the operating system on Windows only | `sutradhar_console/standby.py`, `sutradhar_db/signing.py` |
| Security | All writer credential files on the server are readable by one user. The console's port is plain HTTP, on an address chosen at install time. Through a public name Cloudflare can read what passes | `docs/INSTALL.md` |
| Two machines | The code assumes one Linux server and one Windows second machine. Search tells them apart by the runner's name. No script installs a Linux second machine | `sutradhar_memory/load.py`, `deploy/` |
| Install scripts | A fixed layout under the service user's home. `deploy/cf_access_setup.py` takes its credential from the environment; its token form has not been run against a live account | `docs/INSTALL.md` |
| Legacy tools | The `corpus*`, `prompts` and `usage-corpus` commands of `sutradhar_memory` and `tools/import_personas.py` served one earlier private store. A fresh installation does not need them | `docs/SEARCH.md` |
| Documents | The header of `db/migrations/0001_core.sql` names a `migrate` command; it is `init` | |
| Licence | AGPL-3.0-or-later (`LICENSE`); contributions come in under it with a sign-off (`CONTRIBUTING.md`). The console names its maker and links to its source at the foot of every page except a chat page (the setting `source_url`), which the licence asks of anyone who runs a changed copy as a service for others. Every source file carries the copyright line and the licence tag, and a test fails when one does not. The names are not covered by the licence: the project's name is "Sutradhar by NG-NeXT", and nothing is claimed over the word "Sutradhar" alone, which other projects also use (`TRADEMARKS.md`, since 0.9.50) | `README.md` |

## Open design questions

- **A sandbox for unattended runs.** The check cannot see inside a script. What is the smallest container or operating-system sandbox that keeps the official CLI and its login usable?
- **Each agent handed only its own credential.** Today one user on the server can read every writer's file.
- **More than two machines, or other pairs of systems.** The folder map, the thread sync and the search store each know two sides.
- **Runners poll every three seconds.** A long-poll or a push from the console would be quieter.
- **A long task sent as one chat message holds the next message back.** Order inside a thread is kept over speed. Behaviour of this kind should become a setting, not a fixed rule.
- **Search by meaning.** To be added only if the word and phrase tests show misses.
- **Loss of both machines at once** is an accepted risk today. An off-site copy is not built.
- **What would change the design:** the CLI vendor shipping its own ledger of asks or approval by action type; headless runs on a subscription being metered or flagged; the check being bypassed once in real use (then it is a sandbox problem, not a pattern problem).

## Working rules, learnt the hard way

From `docs/ops/MISTAKES.md`. Each has a story there.

- A guard is tested on how it fails, not only on what it catches. It is proven per CLI, per machine and per version by a real call, never by reading configuration.
- Before parsing a tool's output, run the tool once and read what it prints.
- What must stay true is checked by a test, not remembered (`tests/test_docs.py` fails when `README.md` falls behind).
- The test run is its own step, read before the commit is made.
- A database function carries its own search path. What a migration adds is tried once from a bare administrator session.
- A statement about what a store holds is measured, cited, or marked "not checked".
- A behaviour the design wants is stated as what to do and gets a test shown by output (`docs/DESIGN.md`, principle 9).
- Examples in code and tests are made up. No names, addresses, domains or folder names of a real installation enter this repository.
- A file that holds a backslash is changed with an editor, never through a shell heredoc.
- Stop a process by its pid or its service name, not by a text pattern.

## Constraints that bind every change

- The seven terms guardrails in `docs/DESIGN.md`: only the unmodified official CLI, no login token read or stored, one person's own work.
- Every write names its writer and is signed with that writer's key. Writers never share an identity.
- Private data never enters this repository. It lives in the database and in the folder named by `NG_NEXT_SUTRADHAR_DATA`.
- `README.md` changes in the same commit as the version, and a mistake is recorded in `docs/ops/MISTAKES.md` in the same commit as its fix.

## Read next

1. `README.md`
2. `docs/DESIGN.md`
3. `docs/ARCHITECTURE.md`
4. `docs/INSTALL.md`, `docs/SETTINGS.md`
5. `docs/DATABASE.md`, `docs/LEDGER-FORMAT.md`
6. `docs/GATE.md`
7. `docs/INTAKE.md`, `docs/PROOF.md`, `docs/SURVIVE.md`
8. `docs/ROUTINES.md`, `docs/SESSIONS.md`, `docs/SEARCH.md`
9. `docs/ops/MISTAKES.md`
