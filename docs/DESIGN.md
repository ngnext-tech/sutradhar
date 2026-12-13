# Design

## What was measured

Source: several weeks of one person working with a team of chat-style AI bots. The messages of both sides were extracted and each of the person's messages was classified.

- 28% of owner messages were asks, 27% were short approvals, 15% questions, 14% decisions, 7% corrections.
- About 9% carried a friction signal: chasing status, fixing a misunderstanding, asking for a redo, or saying the bot forgot.
- The bots sent about three messages for every one from the owner.
- In one bot's history, automatic routine runs outnumbered the owner's messages several times over.
- Of the asks that looked unfinished in chat, a little under half had in fact been delivered, a quarter were never delivered, about a fifth were waiting on the owner, and the rest were parked or waiting on outside parties.

## How a person gives work

Any intake step has to handle these, because they are normal, not errors:

- Short replies that only make sense against the previous message: "yes", "post all", "do that", a bare "?".
- A bare link as a complete instruction.
- Several unnumbered asks in one run-on message; the last clause is the one that gets lost.
- "All" meaning every pending item, everywhere.
- Questions that are really proposals, and separately, questions explicitly marked answer-only.

## Failure to requirement

| Observed failure | Requirement |
|---|---|
| Last item of a multi-ask message lost | Every message is split into numbered tickets before any reply, and the reply lists them back |
| A new topic displaces the task in flight | Tickets live in files; an interruption opens a new ticket and the old one keeps its next step |
| "Yes" or "post all" bound to the wrong thing | A short reply is bound to an explicit pending item, and the binding is shown; "all" defaults to everything pending |
| Follow-ups promised and never built | A follow-up is a scheduled job created at the moment of the promise, or it is not promised |
| Rules drifting back after being changed | Rules are a versioned file loaded on every run and changed only by the owner's written word |
| Status claims that were wrong | Status comes from a probe (file, process, URL), not from recollection |
| Asking the owner for facts already on record | A lookup in the known stores is mandatory before any question to the owner |
| Approvals buried under other approvals | One approval queue, separate from chat, with a single view of what waits on him ("Waiting on you") and a comment per item |
| Work bounced back to the owner | Whoever is asked does the whole ask; a worker that truly lacks something asks whoever has it, never the owner and never a chain |
| Agents inherited an org chart with their names, so one ask became a chain of hand-offs | A name is a face: a voice and a thread. It owns no kind of work. Rules belong to areas and are loaded by whoever steps in |
| Three bot messages per owner message | The script that did the work reports the result; a model speaks only when judgement is needed |
| Routine output filling the model's history | Routine output goes to logs, never into a conversation that gets reloaded |
| Shared memory existed but was skipped | Reading and writing the shared store are done by hooks and scripts, not requested in a prompt |
| Every write to the shared store carried the owner's name | Each writer has its own identity; every ledger write names who made it, and a shared credential is never used for writing |

## Principles

1. **The ledger is the system.** A session is whoever is reading the ledger today.
2. **Enforce by mechanism.** If a behaviour matters, a hook or script does it. An instruction in a prompt is a hope.
3. **Scripts decide when, models decide what.**
4. **The thing that did the work reports the result.**
5. **Locks and queues instead of token-spending guardrails.** Shared resources such as a browser profile get a lock.
6. **Blast-radius gates.** Deletes, payments, public posts and production changes need the owner's own typed word. Routine work does not.
7. **Evidence closes a ticket.** A link, a file path, a commit or a probe result; never "done" alone.
8. **One body, many faces.** The names are for the owner's convenience. Nothing is routed by name, and no name is asked for permission.
9. **A conclusion is in the design only if a line here carries it and a test shows it.** Added after a behaviour agreed in conversation was written as a negative, given no test, and contradicted by an import (`docs/ops/MISTAKES.md`, 2026-12-04).

## Terms guardrails

The tool is meant to run on the owner's own subscription to a coding CLI. To stay inside what the providers explicitly permit:

1. Model calls go only through the unmodified official CLI. No third-party harness.
2. No script reads, copies, stores or forwards a subscription login token.
3. One person's own work only. Nothing serves other people through one subscription. Each user signs in to their own CLI, or uses their own API key.
4. Checking is done by plain scripts. A model is started only when there is something to judge.
5. Where a model must run on a schedule, prefer the CLI's own scheduling features, or wake an already open session.
6. Scheduled jobs must not load an API key into their environment by accident, or the CLI bills the API instead of the plan.
7. An agent SDK authenticated by a subscription login is for personal tooling only, never part of anything distributed.

## Decisions taken

**The ledger lives in files (owner, 2026-12-03, morning). Superseded the same day:** once two machines were to write and a database service was accepted, tickets move into PostgreSQL with files as a nightly export. See `docs/ARCHITECTURE.md`. Until that is built, the files remain the ledger. A wiki is not the ledger and nothing in the tool depends on one.

Why a wiki was ruled out as the ledger: where every agent and script writes through one shared credential, every page shows the same last editor. On top of that, a wiki editor may save a new revision with no content change when a page is merely opened, and move its "updated" time. Such a store cannot answer who changed what, or when.

**Every write names its writer (owner, 2026-12-03).**

- Each log line carries a writer tag: the owner, or one named agent or script. Enforced by `sutradhar.py check`.
- No two writers share an identity, and nothing writes under the owner's identity except the owner.
- The same holds for any outside store the system writes to later: one account and one key per writer, set up before the first write.

**A wiki, if used, is a document store only.** Long documents may live there. It is optional, and it is written to only after each writer has its own account.

## Open decisions

- Decided 2026-12-03: the owner's view of what waits on him ("Waiting on you") is a screen of the console (`docs/ARCHITECTURE.md`).
- Which routines carried over from an earlier system become pure scripts, script-plus-model-on-exception, or model-every-time.
