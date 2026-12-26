# Architecture

Status: agreed with the owner on 2026-12-03 and built since: the database is the ledger since 2026-12-04, and every part named below runs. Each part has its own document with its status, code and tests (listed in `README.md`); what is true right now is in `docs/state/NOW.md`. This page is kept as the record of the shape and of the decisions behind it.

## Shape

```
            THE SERVER  (always on, permanent home)
   +---------------------------------------------+
   |  PostgreSQL: tickets, messages, runs, queue  |
   |  Session archive: every transcript, raw      |
   |  Console: the web app the owner talks through|
   +---------------------------------------------+
        ^                               ^
        |  outbound connections only    |
   Runner on the laptop          Runner on the server
   (official model CLIs)         (official model CLIs)
```

- **Console.** One self-hosted web app, installable to a phone home screen. It is the owner's single point of interaction and is independent of which model answers. The vendors' own apps and remote-control features remain as side doors and must keep working, because they read the same ledger.
- **Runner.** A small program on each machine. It asks the server for jobs, starts the official model CLI locally in the right folder, and reports the result. Supporting another model means adding one adapter.
- **Models run where the runner is.** The CLIs are whatever is installed and current on that machine. The server keeps the installation's model catalog (which models exist, what each is good at, the effort for each kind of work; `docs/ROUTING.md`), and each runner's sync brings it to that machine; the model itself runs where the runner is.

## Decisions

1. **PostgreSQL on the server is the permanent store.** Two machines write, so a single-file database is out. A write is durable before it is confirmed.
2. **Tickets live in the database.** Every change is an appended, signed event (who, when, what). A nightly export writes tickets as files into a git repository as a readable copy and backup. Rules stay as files. This replaces the earlier decision that the ledger lives in files, which was right only while one machine wrote and no service existed.
3. **The laptop holds a working copy and dated snapshots.** The working copy syncs every few minutes while the server is reachable. One full dump per night plus the session archive is kept for 14 nights. Loss of both machines at once is an accepted risk.
4. **Offline work.** If the server is unreachable, agents on the laptop use the working copy and writes wait in a local outbox. On reconnect the outbox replays. Every item carries an id, so a replay cannot duplicate. Concurrent changes to one ticket both appear in its log; the later one stands. One exception, since 0.9.84: the owner's Answer approves the question he read, so an Answer given offline to a ticket someone else changed after his copy was taken is refused when it is replayed, and kept aside on that machine with the reason (changes queued on the same machine that his page showed applied do not count once they are stored; an Answer naming one the server refused is refused too; `docs/INTAKE.md`, section 5).
5. **Console placement.** The main console runs on the server, so it works when the laptop is off. A standby copy on the laptop listens on localhost only and accepts work only while the server is unreachable. *Since 2026-12-03 the main console can also be published under a public name behind an identity-checking proxy (Cloudflare Access) that admits one address only; the console verifies the sign-in itself.*
6. **The laptop accepts no incoming connections,** on any network. Its runner only dials out. There is no reverse tunnel and no SSH into it. Work for the laptop is a queued job that its runner collects. *Changed on 2026-12-03 for one thing only: the standby console can be reached under its own public name through a tunnel the laptop itself dials out, behind the same sign-in as the main console, and the standby checks that sign-in on every request. The laptop still opens no port and accepts nothing else.* *Since 1.2.2 its runner listens on the laptop's own address (127.0.0.1) while a Codex sign-in of another machine waits for a browser (`docs/TOOLS.md`); nothing outside the laptop can reach that.*
7. **Session transcripts are shipped continuously, once the owner of a machine has said so.** Each runner whose machine has `copy_transcripts` set to `all` sends every transcript to the server as it is written; until the owner has answered, a runner sends none (`docs/SETTINGS.md`). Raw transcript files are kept untouched as the truth; the search index is rebuilt from them at will.
8. **A named agent is a face, not an owner of work** (rewritten 2026-12-04 on the owner's word; the first wording said only what an agent is not, and read as ownership). There is one system; the names are faces of it: a name the owner remembers, a voice, a thread he talks in, and a small profile file of facts.
   - **Whoever is asked does the whole ask,** end to end, across areas. What limits an action is what it can damage, not whose area it is: own and reversible work is just done; anything shared, public, paid or in production stops once, at the owner (decision 9); an agent that is really stuck asks whoever has the missing thing, directly.
   - **Rules belong to areas, not to names.** They are files (`rules/<area>.md` in the data folder). A profile lists the files of the agent's usual area; anyone stepping into another area loads that area's file (`sut rules AREA`) and works under it.
   - **One agent starts a run as another only for something it lacks** (another machine, the other model CLI, a login only one profile holds, a long job alongside) or for a standing consultation the owner set, which is one question with the answer recorded on the ticket. Never to pass a job on, except the chief, which hands agreed work on with `sut handoff` (below).
   - **No inbox, no hierarchy, no relay, no router.** The ledger does what a chief did: who is doing what, what waits on the owner, what was said. A call starts fresh with the profile and the ticket, does the job, logs under its own name and ends. Since 0.9.70 one agent may be marked the chief: it confirms a request, then hands agreed work to an agent in a thread of its own (`sut handoff`); since 0.9.88 the end of that work is reported back in the chief's thread with a turn to move it on (`docs/CHIEF.md`).
   - **Scripts work under a face.** A scheduled script that finds something reports it in the thread of the face it belongs to; the ledger records the face shown and the real writer separately.
   - Acceptance, shown by output: an agent asked to post something that first needs a small fix makes the fix itself, reaches one stop at the owner for the public post, and starts no run as any other agent.
9. **High-risk actions use the double-question method.** The first time an action type appears, the model judges whether it is high risk; if so it stops and asks. The owner answers the action, and separately how that type is treated from then on (always ask, ask twice, never ask). That answer is saved as a rule and decides all later cases. A check that runs before each command enforces the saved rules, so asking does not depend on the model remembering. Seed list, all "ask twice": deleting, paying, posting publicly, changing production.
10. **Growth must not cost speed or context.** Messages and events are partitioned by month and indexed. No session loads history in bulk: an agent starts with the ticket, its last few log lines and its rules, and searches for anything older.

11. **The console is never served bare on a public address.** A phone reaches it over a private network, or under a public name behind the sign-in of decision 5.
12. **Push notifications: yes, if the web app can do them** (owner, 2026-12-03). Standard web push from the installed console when an agent needs the owner. It needs the console served over HTTPS with a valid certificate. If that proves impractical on a private address, the first cut ships without push and says so.

## Who owns which decision

A rule that several places need is written once, and the others ask for it. Below is where; a test guards each. To change the rule, change that file and run what the test names. To use it, call it: a second copy is a fault in itself (`docs/ops/MISTAKES.md`, 2026-12-13 and 2026-12-26). The table grows as rules are given an owner; a rule that is not in it may still stand in more than one place.

| The question | Its one owner | Guarded by |
|---|---|---|
| Which message is this job for, and what was said around it? | `sutradhar_agent/instruction.py` | `tests/test_instruction.py` (each caller made to go wrong in turn; no other file reads a thread's messages) |
| Which run holds a job, may it still speak for it, and may another one start? | `sutradhar_console/jobrun.py` | `tests/test_jobrun.py` (no other file puts a held job back; a replaced run is refused at every door) |
| What became of a message he wrote to work that was going on? | `sutradhar_console/hearing.py` | `tests/test_live.py` |
| How is a CLI spoken to while it runs? | `sutradhar_agent/live.py` | `tests/test_live.py` |
| Is a claimed job still alive? | `keep_claim` in `sutradhar_agent/runner.py` | `tests/test_sessions.py` (no second loop) |
| Which files are never served? | `sutradhar_agent/served.py` | `tests/test_subjects.py` |
| Which part of an answer is the thread's notes? | `sutradhar_agent/notes.py` | `tests/test_results.py` |
| Does a message ask something? | `asks` in `sutradhar_agent/questions.py` | `tests/test_console.py` |
| Which model CLIs are there? | `CLIS` in `sutradhar_agent/tools.py`, read by the health check; other lists of them still stand in the settings, the console and the reader of transcripts | `tests/test_instruction.py`, for the health check only |

## Open

- Which routines of an earlier system are carried over; decided only after the system is in use.
