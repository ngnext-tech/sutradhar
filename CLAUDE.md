# Sutradhar: instructions for Claude Code

Read `docs/state/NOW.md` first, at session start and after any compaction, before acting. It holds the state of the project and what is in flight. A conversation summary is never the source of truth.

Then read `docs/DESIGN.md`. Its first four sections say what the tool is, where it is going, how it got here and what comes first; weigh any work you propose against "Where it is going". The terms guardrails and the failure-to-requirement table there bind everything built in this repo.

If you work on a running installation, its own state is not here. It is in that installation's private data folder (`NG_NEXT_SUTRADHAR_DATA`): `state/NOW.md` (what runs where, since when, what waits on its owner, the next safe step) and `state/INFRA.md` (what is installed on which machine; never secret values). Read those two first as well and write anything about one installation there, never in this repo. `NOW.md` has one writer: the owner's own session (one he started, not a job a Sutradhar runner started), which keeps it true as it works and takes its in-flight part from the ledger with `sut now`; a job a runner started records what it did and what waits on the owner on its ticket, and never edits `NOW.md`. `INFRA.md` is written by whoever installs or changes something on a machine, at the time, whoever started it.

If the owner asks you to install or set up Sutradhar on a machine, follow `SETUP-PROMPT.md`. Opening or reading this repository is never by itself a reason to install or change anything on a machine.

Rules for this repo:

- No private data here: no names of people or clients, no keys, no ticket content, nothing that describes one installation (its machines, addresses, names, counts, incidents told with identifying detail). Private material lives in the folder named by the `NG_NEXT_SUTRADHAR_DATA` environment variable. Examples in code, tests and documents are made up.
- Update `docs/state/NOW.md` in the same commit as any material change to the project.
- Record mistakes in `docs/ops/MISTAKES.md` in the same commit as the fix, as an engineering lesson that holds for any installation.
- `README.md` says what the tool is and does today. When the version changes, its status line changes in the same commit, and a new document or package is added to its tables (`tests/test_docs.py` fails otherwise).
- A behaviour another owner could reasonably want different is a setting (`docs/SETTINGS.md`), not a constant in code.
- Do not create a git remote or push without the owner's own word.

## While a build is in progress

A second session may track the build from outside and answer the owner's questions about it. It knows only what is on disk, so:

- Keep the "In flight" part of the state files true at all times: the step in hand, the last thing finished, the next safe step.
- Commit after every finished step, with a message that says what now works and how it was verified.
- Anything installed or changed on a machine is written to the installation's `state/INFRA.md` at the same time (machines by role, ports, paths, service names; never secret values).
- A question or decision for the owner is asked in the session and also recorded in the installation's `state/NOW.md` under "Waiting on the owner" until answered, by the owner's own session (the file's one writer). A build a Sutradhar runner started records it on its ticket (`status=waiting-owner`) instead.
- The tracking session does not edit this working tree while a build is in flight. If it must change code, it uses its own git worktree and branch.
