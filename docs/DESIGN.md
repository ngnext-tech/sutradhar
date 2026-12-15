# Design

Read the first four sections before proposing any work. They say what the tool is, where it is going, how it got here and what comes first. The sections after them are the findings it was built from and the rules that bind every change.

## What Sutradhar is

Sutradhar is a workplace for one person and the AI agents that work for him, on his own machines and his own subscriptions. He says what he wants in his own words, from a phone or a PC. The tool remembers the ask, gets it done by an agent that is fit for it, with a model that suits the work, on the machine where the work lives. It asks him only what only he can answer, and it shows him the truth about where everything stands.

It began as a ticket system. That was the right first answer to the failures measured below, and it is still the memory under everything else. Since then it has grown, one decision of its owner at a time, into three layers:

| Layer | What it holds | Read |
|---|---|---|
| Memory | The signed ledger of tickets; the archive of sessions and one search over it; the notes each thread keeps; the owner's cards for his clients and projects | `docs/DATABASE.md`, `docs/SEARCH.md`, `docs/THREADS.md`, `docs/SUBJECTS.md` |
| Workforce | Named agents and a chief; a runner on each machine; the queue; the choice of model, effort and maker; routines; the check before commands; proof behind "done"; a second model that reads each release | `docs/CHIEF.md`, `docs/SURVIVE.md`, `docs/ROUTING.md`, `docs/ROUTINES.md`, `docs/GATE.md`, `docs/PROOF.md`, `docs/REVIEW.md` |
| Front | The console, where he talks to an agent, answers what waits on him, approves, searches, opens files and changes settings; the `sut` command for the same from a terminal | `docs/CONSOLE.md`, `docs/INTAKE.md`, `docs/QUESTIONS.md`, `docs/SETTINGS.md` |

The first stage built the memory layer. Every stage since has built the workforce and the front.

## Where it is going

The aim, in the owner's statement of 2026-12-15: one person manages everything he does through this tool, with one subscription or several. "Everything" means his companies, his clients, his money matters, his writing and his machines, not only software.

A proposed change is weighed against these. Each is a question a session can ask of it:

1. **One list of what is his.** Anything he must decide, approve or do himself is in one list, and nothing else is in it: not finished work, and not a request to have a look.
2. **Nothing held out of sight.** He sees the work as the owner of a business does: what is moving, what is stuck and what is finished, by area, without being told a ticket's number. Anything an agent holds is either moving or says what it waits for.
3. **No machine words needed.** He never has to know a ticket's number, a model's name, a machine's name or a path to get work done or to find it again.
4. **Finished means gone.** Work is finished by evidence, and what is finished leaves his lists by itself.
5. **One subscription is enough.** A person with one subscription uses the whole tool. More subscriptions add capacity and kinds of work, never a different way of working.
6. **For anyone.** A person who has never opened a terminal can use it, and a person who lives in one loses nothing. What works, works every time, and it looks finished.
7. **Measured by his work.** After a stretch of building, the tool is judged by how much of the owner's own work is finished in a week, not by how many versions went out.

### One subscription or several

What is built: the tool runs the official command-line tools of three makers, each signed in by the owner himself. With one of them signed in, it works with that one. With more, the catalog says which model takes what kind of work (`docs/ROUTING.md`); a run that reaches a plan's limit waits for the limit to reset (`docs/SURVIVE.md`); work moves to another maker's tool only when its own cannot take what the work brings; and a release is read by another maker's model when one can run (`docs/REVIEW.md`).

Not built, and not decided: more than one subscription of the same maker for one owner. Before any of it is built, that maker's terms are read, and if they do not plainly allow it, it is not built. The terms guardrails below hold for every subscription he uses.

## How it got here

| Stage | Version and date | What was added | The need behind it |
|---|---|---|---|
| 1. A ticket system | 0.2.0, 2026-12-02 | A ledger of tickets in files and a script that checked it | Asks were lost inside conversations |
| 2. A running system | 0.3.0, from 2026-12-03 | The ledger in PostgreSQL as signed events, the console, a runner on each machine, the queue | Two machines write, and work has to outlive a session and a plan's limit |
| 3. Safe to leave alone, and open to others | to 0.9.45, 2026-12-06 | The check before commands, proof behind "done", routines, the archive and search; the public repository, installed by the owner's own agent, behaviour as settings | Agents work with nobody watching; another person can install it |
| 4. Work given by talking | 0.9.66 to 0.9.74, 2026-12-09 | Threads that keep their context, the agents down the side with the thread in the centre, the chief | A person gives work in conversation, not by filling in a ticket |
| 5. Looking after itself | 0.9.75 to 0.9.87 | A second model reads each release; a question is answered before anything is done; the model and effort are chosen by the kind of work | He should not have to read every change or pick a model |
| 6. A product a person uses | 0.9.90 to 0.9.95 | Photos and files, the waiting list found, narrowed and sorted, a ticket by its number, answers written outcome first, exact values shown in a plain form | It has to work on a phone, for a person who is not a programmer as well as for one who is |
| 9. A ticket that looks after itself | 1.0.1 | Fixed answers as buttons, later, a word on finished work opening a new ticket, a ticket closing itself when its commit runs everywhere, a stuck word of his started with one tap | What an agent can finish is never put in his hands |
| 8. The owner's picture | 0.9.98 and 0.9.99 | The check opens a script a command runs or sends; a control named by its result; three views that hold every ticket, with stuck work first | He sees the work as the owner of a business does, and is sure what a tap will do |
| 7. Knowing his world | 0.9.96 and 0.9.97 | Tighter guards; the maker chosen by what the work needs; cards for clients and projects; a file on another machine; profiles for the places he posts | An agent should know who a client is, where the work lives and what the work needs |

Each stage was right for its time. A later stage does not make an earlier one a mistake, and an earlier line of this document does not forbid a later stage. When the tool outgrows a line here, the line is rewritten here, with the date, in the same commit as the change.

## What has not caught up

Stages 4 to 7 grew the workforce and the front faster than the memory layer's own face and rules. These come before new abilities, unless the owner says otherwise. The first is built in part (1.0.1: a ticket closes itself when its commit runs everywhere, his word on finished work opens a new ticket, a word of his nobody acted on is started with one tap); what is left of it is said in its own lines below. The second is not built. (Built in 0.9.99, and so moved to the failure table: every ticket can be seen, and a ticket's page says its own state first.)

1. **A ticket's life runs by mechanism.** A ticket for a release stays open after the release is out and verified, an agent's own finished work waits on the owner to close it, and an answer of his can sit with no work started on it. Needed, by his decision of 2026-12-15 below: a ticket closes by itself when its evidence is in (a release's ticket when that version runs on every machine; a release he named to ship, on that word); what he has to say about finished work opens a new ticket linked to it, and the finished one stays closed; work that has not moved for some days goes to the chief, and to him as one line if it stays stuck; an answer of his starts a job, or comes back to him within a day saying why not. Still to build of these: a closing for work that is finished by something other than a commit running everywhere; stuck work going to the chief by itself; an answer coming back within a day.
2. **His work and the tool's work are told apart.** The measure in "Where it is going" has to be readable from the ledger: what was finished this week of his own work, and what of the tool's.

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
| A question was acted on as if it were an instruction | A message of his with a question mark is answered read-only; work starts on his next message that means go (`docs/QUESTIONS.md`) |
| A change went out read only by the session that wrote it | A second model reads every release, and an agent cannot close a ticket whose review says fix first (`docs/REVIEW.md`) |
| The model for a piece of work was picked by habit or by price | The model, the effort and the maker are chosen by what the work needs, from what the makers' own pages say (`docs/ROUTING.md`) |
| An answer could not be read on a phone: long ids and paths broke the line and the outcome came last | An answer says first what happened and whether he must act; an exact value is written once by the agent and shown in a plain form by the console (`docs/CONSOLE.md`) |
| An agent asked who a client was, or started in the wrong folder | The owner writes a card for each client and project; work that names one is told the card and starts in its folder (`docs/SUBJECTS.md`) |
| Work an agent held could not be seen, and every ticket's page said it waited on the owner | Three views hold every ticket: what is his to answer, what the agents hold (stuck first, by area), what is finished (what he asked for first); a ticket's page leads back to the place it is in and opens with what matters there (`docs/CONSOLE.md`) |
| A tap that closes a ticket asked for words first, and no button said what it would do | A control is named by its result; closing needs no words, and the record says which button it was (`docs/CONSOLE.md`) |
| Finished work left its ticket open, and a release that was out waited on the owner for a look | A ticket that names the commit it is finished at is closed by the console when that commit runs everywhere, unless a review stands in the way; finished work is never put in his hands, is read, and his word on it opens a new ticket (`docs/CONSOLE.md`) |
| An answer of the owner's sat for days with no work started on it | Work an agent holds whose last word is his, and that has not moved, is shown as stuck with one tap that sends his words on (`docs/CONSOLE.md`). Not built: it going to the chief by itself, and coming back to him within a day |
| A question with two possible answers gave him an empty box | An agent gives its fixed answers with the ticket and each is a button (`docs/CONSOLE.md`) |

## Principles

1. **The ledger is the memory, and the owner can see all of it.** A session is whoever is reading the ledger today, and nothing an agent holds is hidden from him. (First written as "the ledger is the system", when the ledger was the whole tool; rewritten 2026-12-15.)
2. **Enforce by mechanism.** If a behaviour matters, a hook or script does it. An instruction in a prompt is a hope.
3. **Scripts decide when, models decide what.**
4. **The thing that did the work reports the result.**
5. **Locks and queues instead of token-spending guardrails.** Shared resources such as a browser profile get a lock.
6. **Blast-radius gates.** Deletes, payments, public posts and production changes need the owner's own typed word. Routine work does not.
7. **Evidence closes a ticket.** A link, a file path, a commit or a probe result; never "done" alone.
8. **One body, many faces. He addresses work by name; the system decides who does it.** A name is a face: a voice and a thread he can talk to. The chief, or a rule, hands the work to whoever is fit for it, on whichever machine and model suit it. No name owns a kind of work, and no name is asked for permission. (First written as "nothing is routed by name", before threads and the chief existed; rewritten 2026-12-15.)
9. **A conclusion is in the design only if a line here carries it and a test shows it.** Added after a behaviour agreed in conversation was written as a negative, given no test, and contradicted by an import (`docs/ops/MISTAKES.md`, 2026-12-04).
10. **An exact value is written once, and shown plainly.** An agent writes a commit, a path or a time exactly. The plain form the owner reads is worked out by code from that value, never written by a model.
11. **One kind of change in a release.** How things look and read, the guards, and new abilities go out in separate releases, and a release of one kind leaves the files of the other kinds alone.
12. **The tool earns its keep on the owner's work.** Building the tool is a means. See "Where it is going", point 7.

## Terms guardrails

The tool is meant to run on the owner's own subscriptions to coding CLIs: one, or several. To stay inside what the providers explicitly permit, for every subscription he uses:

1. Model calls go only through the unmodified official CLI. No third-party harness.
2. No script reads, copies, stores or forwards a subscription login token.
3. One person's own work only. Nothing serves other people through one subscription. Each user signs in to their own CLI, or uses their own API key.
4. Checking is done by plain scripts. A model is started only when there is something to judge.
5. Where a model must run on a schedule, prefer the CLI's own scheduling features, or wake an already open session.
6. Scheduled jobs must not load an API key into their environment by accident, or the CLI bills the API instead of the plan.
7. An agent SDK authenticated by a subscription login is for personal tooling only, never part of anything distributed.

A session does not change these seven by itself. They change only on the owner's word, after the makers' terms have been read again.

## Decisions taken

**The ledger lives in files (owner, 2026-12-03, morning). Superseded the same day:** once two machines were to write and a database service was accepted, tickets move into PostgreSQL with files as a nightly export. See `docs/ARCHITECTURE.md`. Until that is built, the files remain the ledger. A wiki is not the ledger and nothing in the tool depends on one.

Why a wiki was ruled out as the ledger: where every agent and script writes through one shared credential, every page shows the same last editor. On top of that, a wiki editor may save a new revision with no content change when a page is merely opened, and move its "updated" time. Such a store cannot answer who changed what, or when.

**Every write names its writer (owner, 2026-12-03).**

- Each log line carries a writer tag: the owner, or one named agent or script. Enforced first by the file ledger's check script; since 0.3.0 by a signature on every event (`docs/DATABASE.md`).
- No two writers share an identity, and nothing writes under the owner's identity except the owner.
- The same holds for any outside store the system writes to later: one account and one key per writer, set up before the first write.

**A wiki, if used, is a document store only.** Long documents may live there. It is optional, and it is written to only after each writer has its own account.

**Agents write exact values; the console shows the plain form (owner, 2026-12-14).** Principle 10. A plain form that code cannot work out is not invented: the exact value is shown.

**Releases are split by kind (owner, 2026-12-14).** Principle 11. Mixing a change to how things look with a change to a guard cost one release twelve rounds of review.

**The aim is the whole of one person's work (owner, 2026-12-15).** "Where it is going" is his statement of it.

**Finished work is visible, not pending (owner, 2026-12-15).** What an agent can finish by itself never enters the owner's list. It closes by itself on evidence and he can read it among the finished work. If he finds it bad, lacking or wrongly done, his words open a new ticket for whoever did it; nothing is reopened. His own list holds only a decision, an approval or something only he can do.

**The tool evolved; it did not drift (owner, 2026-12-15).** The first design was a ticket system, written by an earlier session, and it was right for its stage. A session measures a proposal against "Where it is going", not against the first design, and it rewrites a line here when the tool has outgrown it.

## For the session that reads this

1. Before proposing work, say which point of "Where it is going" it serves. Work that serves none is the owner's to ask for, not a session's to propose.
2. "What has not caught up" comes before new abilities, unless he says otherwise.
3. A new ability brings three things in its own commit: a row in the failure table for the failure it answers, a line in "How it got here", and a document of its own that `README.md` names.
4. When something built makes a line here untrue, rewrite the line with the date. Do not leave the line and work around it.
5. An item of "What has not caught up" that is built moves into the failure table as a requirement, with its test.
6. The terms guardrails are not a session's to evolve.

## Open decisions

- Decided 2026-12-03: the owner's view of what waits on him ("Waiting on you") is a screen of the console (`docs/ARCHITECTURE.md`).
- Which routines carried over from an earlier system become pure scripts, script-plus-model-on-exception, or model-every-time.
- Work is called stuck after `stuck_after_days` without movement (5; `docs/SETTINGS.md`), one number for every area. Whether an area should have its own is open.
- When the owner ships a commit on his own word past a review that said fix first, should naming that commit also close its ticket? Today it does not: a named commit starts reviews and clears none, and the ticket stays with the agents.
- More than one subscription of the same maker for one owner: allowed by that maker's terms, or not? Nothing is built until it is read.
- The open questions about the system's shape (a sandbox for unattended runs, more than two machines, a copy off site) are kept in `docs/state/NOW.md`.
