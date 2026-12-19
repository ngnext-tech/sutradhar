# Ledger format (version 1)

Status: confirmed by the owner on 2026-12-02 and in use. Validated by `tools/sutradhar.py check`.

**Since the cutover on 2026-12-04 the database is the ledger.** This is now the format in which tickets are shown and exported as files (the laptop's working copy, the nightly export). Nobody edits ticket files; writes go through `sut` or the console. The rules below still bind what a ticket must hold.

One optional field was added when the first tickets were written: `priority: urgent`. Leave it out for everything else.

Values are written as JSON strings, lists and objects (double quotes, `\n` for line breaks), which is valid YAML and needs no YAML library to read.

Two more optional fields since 0.9.88, written as JSON: `proposal` (an object an agent sets with its proposed outcome for a ticket waiting on the owner) and `stages` (a list of a release's steps in order); their shape is in `docs/DATABASE.md`. Since 1.2.6 also `brief`, a ticket's write-up for the owner: an object of exactly four words fields, `what`, `how`, `yes` and `no`, each at most 1,200 characters (`docs/CONSOLE.md`).

## One file per ticket

Path: `<NG_NEXT_SUTRADHAR_DATA>/tickets/<id>.md`

```markdown
---
id: T-0001
title: One line, plain words
status: open            # open | waiting-owner | waiting-outside | done | dropped
lane: engineering       # free text: engineering, finance, content, personal ...
asked: 2026-12-02       # date the ask was made
source: "chat ref or file the ask came from"
ask: "The owner's own words, verbatim"
done_means: "The observable result that closes this"
next_step: "The single next action"
waiting_on: ""          # who or what, when status is waiting-*
due: ""                 # optional YYYY-MM-DD
evidence: []            # links, paths, commits, probe results
---

## Log
- 2026-12-03 09:10 [claude] created from <source>
```

### Log lines

`- <date> [<time> [<zone>]] [<writer>] <text>`

- `<writer>` is a short lower-case name: `owner`, or the one agent or script that wrote the line (`claude`, `codex`, `intake-hook`).
- A line that records the owner's decision is tagged with whoever wrote it down, and quotes the owner's words.
- The tag is required on every line dated on or after `writer_required_from` in `<NG_NEXT_SUTRADHAR_DATA>/settings.json`. With no settings file it is required on every line. Older lines are left as they were written.

## Rules

- A ticket is created before any reply to the message that caused it.
- `ask` keeps the owner's exact words, because paraphrase is where meaning was lost.
- `done_means` is written when the ticket is created. If it cannot be written, the ask is not understood yet and the next step is a question.
- `next_step` is never empty on an open ticket.
- A ticket closes only with at least one entry in `evidence`.
- The owner's decisions are appended to the log with a timestamp, in the owner's own words.
- Status uses a small fixed vocabulary. Nuance goes in the log.
- Every log line names its writer. Writers never share an identity.
- **A ticket is written for a reader who is not technical, and for one who is** (owner, 2026-12-04, "now and forever"). Plain words first: what it is, why it matters, what happens if nothing is done, exactly what he must say, and what his yes and his no will each do. The title and the next step are plain words. The technical details follow, marked as such. The account goes in a note right after the ticket is opened.

## Views (generated, never edited by hand)

- `waiting-on-owner.md`: every `waiting-owner` ticket, oldest first, one line each with what is needed.
- `open-by-lane.md`: open tickets grouped by lane with their next step.
- `stale.md`: open tickets whose log has not moved for N days.

## Why files

They can be diffed, grepped and committed; a hook can read them with no service running; and any terminal agent can use them without a connector.
