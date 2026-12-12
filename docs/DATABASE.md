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
- `ticket.changed`: `payload.set` holds the fields that change; optional `payload.note`; since 0.9.84, `payload.job` when it was written from inside a job (the id of the job the runner started; a note carries it too), so that a later attempt of that job can tell its own earlier work from anyone else's. A field's name is lowercase letters, digits and `_`, starting with a letter (since 0.9.84 the console refuses any other name, in a change or a new ticket). A change the owner signs as his Answer (since 0.9.84) also carries `payload.via` = `answer`, `payload.seen` (the ticket's event number his page showed; an Answer given with the button or from the standby without it is refused; a short chat reply of his bound to a pending ticket is stored by the console as his Answer too, with `via` = `answer` and no `seen`, so a reader must not require `seen` on every Answer), optionally `payload.sub` (the form submission it came from, so the same one sent again starts nothing) and, from the standby, `payload.seen_writes` (ids of writes queued on that machine that his page showed applied). The console refuses such an Answer when anyone but him changed the ticket after `seen`, other than those writes, and otherwise sends his words to an agent as one job (`docs/INTAKE.md`, section 5). The database itself checks none of these keys, and the console does not check that the writes named in `payload.seen_writes` were stored: <!-- limit:refused-named-write --> one it refused is still left out of the check (known limit, to be lifted in 0.9.85).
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
- `jobs` and `runs`: the queue and the record of each CLI run. Working state, written only by the console on behalf of a caller it has identified by signature. A job is claimed with `FOR UPDATE SKIP LOCKED`; a job whose runner stops answering is put back, and failed after three tries.
- `transcripts`: an inventory of the session archive, which itself is raw files on disk.
- `risk_rules` and `approvals`: see `docs/GATE.md`.
- `push_subscriptions`: the owner's browsers that asked for notifications, each with the address and public key its push service gave it. Working state; a row goes when the push service says the browser is gone.

## Writes that arrive through the console

A write signed on another machine (the laptop, or an agent's own command line) is stored by the console's login, which belongs to a relay group. For a relay the proof of who wrote something is the signature alone; for every other login the signature must also belong to that login's own writer (`signed_by` in migration `0002`).

## Writers

One row in `writers`, one database login and one Ed25519 key per writer. `writer-add` creates all three. The password reaches the server only as a SCRAM verifier, so it is in no log. Keys can be rotated: `writer_keys` holds several per writer and each event records which one signed it. The owner has one key held by the main console and, once the standby console is set up, a second made on the laptop and kept there encrypted under a password; an event shows which of the two signed it.
