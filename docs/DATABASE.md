# Database layer

Status: built and verified on the server on 2026-12-03. Schema: `db/migrations/`. Tool: `python -m sutradhar_db`. Tests: `tests/test_ledger_db.py`.

## Events are the ledger

A ticket is never edited in place. Every change is one row in `events`:

| Column | Meaning |
|---|---|
| `writer` | Who. Taken from the database login, not from what the caller says |
| `at` | When, by the writer's clock. Part of the signed text |
| `recorded_at` | When the server stored it |
| `kind`, `payload` | What |
| `body` | The exact text that was signed: canonical JSON of id, ticket, kind, at, writer, payload |
| `sig`, `key_id` | Ed25519 signature over `body`, and which of the writer's keys made it |
| `prev_hash`, `hash` | SHA-256 chain per ticket: `hash = sha256(prev_hash + body + sig)` |

Event kinds:

- `ticket.created`: `payload.fields` is the whole ticket.
- `ticket.imported`: the same, from a ticket file. `payload.file` keeps the file's name, SHA-256 and full original text.
- `ticket.changed`: `payload.set` holds the fields that change; optional `payload.note`. Since 0.9.88 an agent's change may carry `payload.job` (the job making it, sent by `sut set`), `payload.read` (the number of the owner's latest answer it read) and `payload.reopen` (true: a closed ticket put back in his hands on purpose); the console checks them (`docs/INTAKE.md`, section 6). Two fields of a ticket have a shape: `proposal` (an object: `outcome` one of done, drop, merge, agent, answer; `reason`; `merge_into`, `next_step` or `recommendation` as the outcome needs; `{}` for none, `docs/CONSOLE.md`; the event that carries out a proposal he approved on the Waiting page, the console's or his own, is marked `payload.approved` with the outcome since 0.9.89, and the notice after an approval names and counts only tickets with such an event) and `stages` (a list of objects: `name`, `state` waiting, done or failed, and for a done one `shows`, `by`, `at`; `docs/CHIEF.md`). A field's name is lowercase letters, digits and `_`, starting with a letter (since 0.9.84 the console refuses any other name, in a change or a new ticket). A change the owner signs as his Answer (since 0.9.84) also carries `payload.via` = `answer`, `payload.seen` (the ticket's event number his page showed; an Answer given with the button or from the standby without it is refused; a short chat reply of his bound to a pending ticket is stored by the console as his Answer too, with `via` = `answer` and no `seen`, so a reader must not require `seen` on every Answer), optionally `payload.sub` (the form submission it came from, so the same one sent again starts nothing) and, from the standby, `payload.seen_writes` (writes queued on that machine that his page showed applied, each named `id:digest`, the digest being the first 32 hex characters of the SHA-256 of its signed body). The console refuses such an Answer when anyone but him changed the ticket after `seen`, other than those writes, and otherwise sends his words to an agent as one job (`docs/INTAKE.md`, section 5). The database itself checks none of these keys, and the console leaves a write named in `payload.seen_writes` out of the check only when that very write (its id, with a body of that digest) is stored on that ticket after `seen`, or at or before it with no change after it by anyone but him; an Answer naming one that is not (the console refused it) is refused.
- `ticket.note`: `payload.text`, a log line that changes no field.

## What the database enforces

- Events are written only by the function `append_event(body, sig, key_id)`. No login has insert rights on the table.
- The function refuses an event whose `writer` is not the login's own writer, whose key is not that writer's, or whose signature does not verify.
- `events` refuses UPDATE, DELETE and TRUNCATE, for every role.
- The ledger rules of `docs/LEDGER-FORMAT.md` (status vocabulary, `next_step` on live tickets, evidence on closed ones) are checked on the resulting state before the event is accepted.
- An event id can be sent again without effect, which is what lets an offline outbox replay. The same id with different content is refused.

## State is a fold

`tickets` holds the current state of each ticket for fast reads. It is derived: one SQL function, `ticket_fold_step`, defines how an event changes a ticket, and it is used both when an event arrives and by the view `tickets_from_events`, which recomputes every ticket from scratch. `rebuild_tickets()` replaces the stored state with the recomputed one. The view `tickets_drift` lists any ticket where the two differ and is empty when healthy.

Concurrent changes to one ticket are serialised by a per-ticket lock. Both appear in the log and the later one stands, as agreed in the architecture.

## Checking it

`python -m sutradhar_db verify` recomputes every signature and every hash in Python, independently of the database's own checks, folds the events itself and compares the result with `tickets`. It exits non-zero on any problem.

## Other tables

- `messages`: partitioned by month like `events`, append-only, each one signed by its sender (`post_message`).
- `message_index` (one row for each message) carries its thread, the order it was written in (`seq`) and its **place** in the thread, and `thread_places` each thread's last place given (0035). A place is given by the next reader of the thread (`place_thread`, called before a read): to every message of the thread whose transaction has ended and that has none, in the order of writing, under a lock on the thread's row of `thread_places`. The writer of a message takes no lock for it. The console gives places in a transaction of its own that ends at once, before the reader's own begins, so the lock is held for one statement; and `place_thread` does nothing in a transaction that has written something, so it is never held by one that asks for other locks. Readers read only rows that have a place. A message whose transaction is still open cannot be seen by `place_thread` and gets a later place, so a reader's place is never ahead of a message it has not been given. The thread is never empty: a trigger before the insert takes it from the message for a writer that does not name it (a call of the old function that was under way while the migration ran). Readers ask for the places after their own (`docs/THREADS.md`, "Reading from where it was left"). Messages on record before 0035 have their places by time. A restore from a dump keeps the places: they are data.
- `owner_receipts` (0036): one row for each deliberate act of the owner that carried an id of its own (a send from a thread's page): the id, a hash of what the act was (to whom, where, with which tool and authority, in which words), and what it came to. It is written in the transaction of what the act does, so both are there or neither; the same id again is answered from it and does nothing, and the same id for anything else is refused (`docs/THREADS.md`, "A send is made once, and wholly"). Rows are kept: with one gone, the same send arriving late would be made again.
- `jobs.current_run`, `jobs.silent_since`, `jobs.past_runs` (0037): the run that holds a job now, the last sign of life of a run that went quiet in work that may have changed something, and the runs before it with when and why each was replaced (`docs/SURVIVE.md`, "One job, one run").
- `message_runs`, `run_steps` (0038): each time a message of the owner's was given to a run at work, whether it was read and what the run said became of it; and what a run did, a few words a step, kept fourteen days (`docs/LIVE.md`).
- `jobs` and `runs`: the queue and the record of each CLI run. Working state, written only by the console on behalf of a caller it has identified by signature. A job is claimed with `FOR UPDATE SKIP LOCKED`; a job whose runner stops answering is put back, and failed after three tries.
- `transcripts`: an inventory of the session archive, which itself is raw files on disk.
- `tool_state`: whether each tool (and model) can run now on each machine, from what and since when, with the tool's own words and how full its usage windows were; when the runner next tests it. Working state kept by the console from runs, the runners' test calls and the owner's Try now (`docs/ROUTING.md`, section 6). A restart keeps it.
- `risk_rules`, `owner_rules` (his rules in his own words), `approvals`, `approval_acts` (the steps of one request) and `looks`: see `docs/GATE.md`.
- `only_the_console`: a trigger on `risk_rules`, `owner_rules`, `approvals`, `approval_acts` and `jobs` that refuses a write by any login but the console's (0034). It guards against mistakes; what a row may loosen rests on the owner's signature in its `mark` (`docs/GATE.md`, "Your words"). A migration sets `sutradhar.migrating` for its own transaction; `python -m sutradhar_db init` does that for each.
- `settings_seen`: the settings as the console last knew them, one row, so that a change made outside its pages is told to the owner (`docs/GATE.md`, "Your words").
- `code_reviews`: each review of a release by a second model (`docs/REVIEW.md`): the ticket, its accepted base (`base`) and the commit it reviewed (`head`); a full review read `base..head`, a fix-check `since..head`, its `kind` (`full`, or `fix-check`: a pass after a fix first that read only what changed since `since`, the commit the last review read; migration 0027), its pass, state, verdict, the reviewer's tool and model and how it was chosen, and its `findings`, the reviewer's answer kept whole (up to 1,000,000 characters; a longer answer fails the review rather than being cut). Working state written by the console; only a full review's ship accepts a commit.
- `push_subscriptions`: the owner's browsers that asked for notifications, each with the address and public key its push service gave it. Working state; a row goes when the push service says the browser is gone.

## Writes that arrive through the console

A write signed on another machine (the laptop, or an agent's own command line) is stored by the console's login, which belongs to a relay group. For a relay the proof of who wrote something is the signature alone; for every other login the signature must also belong to that login's own writer (`signed_by` in migration `0002`).

## Writers

One row in `writers`, one database login and one Ed25519 key per writer. `writer-add` creates all three. The password reaches the server only as a SCRAM verifier, so it is in no log. Keys can be rotated: `writer_keys` holds several per writer and each event records which one signed it. The owner has one key held by the main console and, once the standby console is set up, a second made on the laptop and kept there encrypted under a password; an event shows which of the two signed it.
