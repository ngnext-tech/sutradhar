# Search

Status: built 2026-12-05 (0.9.31). Stages 0 to 7 of the plan below are done. Stage 8 concerns only an installation that holds an older index of its sessions; see "Status of the stages" at the end of this file.

## Why

A one-line ask should get done correctly because the agent finds the background itself. Without search, one session needed dozens of tool calls to trace an alert back to one of Sutradhar's own routines, and about a third of them were useful. The facts that solved it were in the ledger and in Sutradhar's own files, and one fact was in a session from months before.

## What is searched

One search over three things, from an agent, from the console and from the command line:

- **the ledger:** tickets, notes, messages in Talk;
- **Sutradhar's own files:** routines, scripts, rules, agent profiles, work folders;
- **all session history:** every session of every model CLI on both machines, merged without loss and without duplicates. A machine's sessions are there only if its owner set `copy_transcripts` to `all` on it; until then its runner copies nothing (`docs/SETTINGS.md`, "Copying session transcripts").

Every hit shows where it came from, its date, the matching line, and a way to open what surrounds it.

## What a merge has to handle

Three statements made on the way to this plan were guesses and were wrong. They are recorded in `docs/ops/MISTAKES.md`. What measuring showed, as cases the merge must handle:

- **A corpus.** An installation may hold an older index of its sessions, made by another tool before Sutradhar was installed. This file calls such an index a corpus. There may be one on each machine, and the copies need not agree: each can hold sessions the other lacks, and a thread can be longer in one.
- **An archive that began late.** The session archive (`docs/ARCHITECTURE.md`, decision 7) holds, byte for byte, what was shipped to it. It does not hold what was removed from disk before it began, or the files of a CLI or a file format it was not yet told about.
- **Threads with no file.** Some threads may exist only in a corpus, on no disk.
- **Files changed by a copy.** Session files copied between machines by another tool can have their folder paths rewritten, so the same thread is not byte-identical on both. Threads can have been spliced into others under a new session id, so the same messages sit under two ids. A thread can sit in two project folders with different lengths.

## Stages

| # | Stage | What happens |
|---|---|---|
| 0 | Inventory | Read-only count of every session and message in each place it lives. Output: a report of what the merge must handle. |
| 1 | Protect | A fresh dump of every corpus. Nothing is merged before this. |
| 2 | Store | New tables in PostgreSQL on the server: one row per message, keyed by the message's own id; a session lists the messages it holds. |
| 3 | Load the files | Transcripts from the archive are loaded and kept current. The one-way copy to the archive covers every supported CLI, compressed sessions included. |
| 4 | Index ledger and files | Full-text search over the ledger and Sutradhar's files. |
| 5 | Search | The command, the console page, and the rules for agents. Search is usable from here. |
| 6 | Corpus-only history | What exists only in a corpus is added, labelled as not an original transcript. Threads lost entirely go in as the owner's prompts only. |
| 7 | Prove | Counts from stage 0 against the store, side by side. Then the owner's real cases as tests. |
| 8 | Later, on the owner's word | Retiring a corpus: (1) every corpus turn accounted for, (2) what only a corpus holds written out as plain files, (3) the usage figures carried over. After that nothing rests on the corpus and its owner can stop it. |

## Rules for the merge

1. A message is matched by its own id, never by its position, by file size or by a hash of the file.
2. Identical messages found in several places are stored once. Each message records the kinds of place it was found in; each file records which session it holds and how much of it is loaded.
3. Duplicates are removed across sessions, not only within one: a session is a list of messages, and two sessions may list the same message.
4. Where a thread sits in two folders or on two machines, the result is the union.
5. Where a corpus holds more of a thread than any file, the extra turns are added and labelled "from the corpus, not an original transcript".
6. No source is ever written to: not a session file, not a corpus. A live session is read, never touched.
7. Backup and staging folders are not sources. They hold older variants of the same threads.
8. Token and usage figures are not merged.
9. Machine-made sessions (digests of other sessions) are kept and marked, and hidden from search unless asked for.

## Rules for agents

Stored well is half of it. The other half is how agents use it.

0. **Who and what a request names comes first.** `sut lookup` and the console's Search page show, above everything else, the owner's cards for the clients and projects the words name: who that is, where the work lives, his standing rules (`docs/SUBJECTS.md`). A card is his own record, not a lead.
1. **Search before investigating, and before asking the owner.** The order is fixed: what Sutradhar itself runs and knows first, then history, then one live check.
2. **Exact text first.** The exact words of an alert, an error, a path, an address or an id go in quotes before any loose wording.
3. **A hit is a lead, not proof.** Anything about the present state is confirmed on the live system before acting.
4. **Say which is which.** An answer marks each fact as from the record of a date, or checked now, and names the ticket or session so the owner can open it.
5. **No guess stands as a fact.** A statement about what exists or how something is set is measured, cited, or marked "not checked".
6. **Leave a trail.** When work uncovers a lasting fact, the agent writes it as a note on the ticket in plain words with the names in it, so the next search finds it in one step.
7. **Say what was searched when nothing is found**, then check live or ask.
8. **Stop at five searches.** After that, act on what is known or ask.
9. **Never search for, or print, secret values.** Results mask anything that looks like one.

How the rules are set, so that they do not rest on good behaviour alone:

- They are written once in the shared team rule file and in the instructions every job starts with.
- **The runner searches first.** Before an agent sees a message, the runner takes the exact things in it (ticket numbers, hosts, addresses, paths, quoted text), searches them, and puts the best hits in front of the agent. No model call is used for this.
- **The guard on handing a ticket to the owner is tightened:** the agent must show the search it ran.
- **Every search is recorded on the job.** The console shows under an answer what was searched.
- **The fresh reader checks it.** A closing that states facts with no source and no live check is sent back.
- **The owner's real cases are permanent tests**, run after every change to search. They hold private content, so they live in the data folder, not in this repo.

## Not in this plan

- Search by meaning (embeddings). The agent rewords its own queries. To be added only if the tests show word and phrase search missing things.
- Any write to a session file, to a corpus or to the tool that made it.

## How it is built

- **Store:** migration `0008`. `mem_messages` (one row per message, under its own key), `mem_sessions`, `mem_in` (which messages a session holds), `mem_files` (each file read, and how far), `mem_docs` (Sutradhar's own files in pieces), `mem_searches` (every search run, by whom, for which job). Migration `0009`: `mem_use` (what each session's file holds of spend, one row per unit), and on a session the session it was forked from and when it began.
- **Keys:** Claude gives every record an id, and that is the key. Codex gives an id only to a call, and that is a call's key; anything else is keyed by a hash of its time, kind and content. A forked session's file begins with its parent's history written again at the moment of the fork: each such record takes the parent's key and time (found by reading the parent's file), so it is stored once and listed under both. Grok gives no id and no time: the key is a hash of the session, the speaker, the content and how many times that content has occurred in the session; the day the session names at its start is used as its time.
- **What is kept of a message:** the words (to 60,000 characters), the command it ran, and a trimmed copy of what came back (the first 3,000 and last 1,500 characters). What a CLI puts around a message (reminders, instruction files, environment blocks) is left out. The whole record stays in the raw file.
- **Reading:** `sutradhar_memory/parse.py` (one reader per CLI), `load.py` (the archive, from where the last pass stopped; a Grok file is always read whole). The console reads what is new every minute.
- **Words:** lower case, every run of other characters a break. So an address, a path or a file name is a run of plain words and is found as an exact phrase, with or without quotes. A plain word of four letters or more also matches words that begin with it. If no place holds every part, the search is run again for any part and says so.
- **Order of results:** tickets, notes and messages of the ledger, then Sutradhar's own files, then session history. In session history a person's words rank above an agent's, an agent's above a tool's output; recent above old; at most two hits from one session; digests left out unless asked for.
- **Secrets:** what is shown is masked by pattern (private keys, known token shapes, a value after a word like password or token). Since 0.9.96 also a value after a longer name that holds such a word: `access_token=...`, `GITHUB_TOKEN=...`, `db.password: ...`, `clientSecret: ...`, `X-Api-Key: ...`, with `:` or `=` and in single or double quotes; after a space only when the value has both a letter and a digit. The word must end the name or be followed by a separator, so `max_tokens` and `tokenizer` are not read as names of a secret. The masking of the releases before runs first, unchanged (`mask_as_released`), and the new reading only on what it left, so nothing the earlier masking hid can be shown; a test holds the two against each other over a table of cases and made-up input. A text is masked whole before the line shown is cut from it, and the line is masked again as it stands: a cut between a name and its value cannot leave the value in view. A ticket's or a session's title is masked as a line is. So is the title of a session opened from a result, on the page and in what the signed call returns. A file is kept for search in pieces of a few thousand characters; a piece is masked with twelve pieces on each side of it in view (0.9.96; until then each piece was masked by itself). A value after a name is read with the pieces put together as they may have stood: a piece of any length but the one a cut piece has ended with its paragraph, and a blank line followed it; of a piece of exactly that length the store does not say whether it was cut or was a paragraph of that length, so the piece is read once for every number of pieces before it that may run on into it (none, the one before, the two before, and so on, each time as if the text began there), and what any of those readings hides is hidden. A private key is read by its first and last lines wherever they are in view: a piece that follows a first line with no last line yet, or is followed by a last line with no first line before it, is the key's own text and is hidden whole. Known limit, to be lifted in a later release: of a secret that runs on for more than twelve pieces, a piece that lies further than that from both its beginning and its end is shown. The store itself holds what the transcripts hold.
- **A ticket's number on the console's Search page** (0.9.90): with Everything or Tickets and Talk chosen, a ticket's number alone (`T-0244`, `t244`, `#244`, `244`) opens that ticket when it exists, and nothing is searched. In double quotes, or with another place chosen, it is searched for. `sut search` always searches.
- **Commands:** `sut search`, `sut search --open c:KEY`; the console's Search page; on the server `python -m sutradhar_memory` (`inventory`, `load`, `docs`, `counts`, `verify`, `corpus-need`, `corpus`, `corpus-unheld`, `corpus-check`, `prompts`, `test`).

## Status of the stages

Stages 0 to 7 are done (2026-12-05): the store, the loading of the archive, the index of the ledger and of Sutradhar's own files, `sut search`, the console's Search page, the search before every job from the owner, the tightened guard, the search record and the rules for agents.

Stage 8 was carried out once, on an installation that had a corpus on each machine. A fresh installation has no corpus and skips stages 1, 6 and 8. It needs no other tool to fill the store: the runners copy the transcripts and the console loads them, from the day the owner says `all`, including what was on disk before that day. The `corpus*`, `prompts` and `usage-corpus` commands exist for an installation that has one.

### The account of a corpus (stage 8, step 1)

`verify` reads the files with the same reader that loaded them, so it cannot see what the reader itself drops. The tool that made a corpus is a second, independent reader of the same files. So every turn of a corpus is accounted for: held by time (a stored message has its exact time), or put in one class by its content (`corpus-unheld`, then `corpus-check`). The classes:

- nothing in it: a record of an event with no words;
- only what a CLI puts around a message;
- its words found in the store under the same session;
- its call found;
- its result found (kept on the message of the command);
- not found. These are written out and stored as "from the corpus".

The first run of this account found turns that were not in the store, and looking at them found three faults in the reader (`docs/ops/MISTAKES.md`, 2026-12-05). They were fixed and the history was read again. After that `verify` found no message missing, and every turn of each corpus fell in a class with none left unexplained. A claim that nothing is missing rests on this second reading, not on `verify` alone.

Most of the turns "found by content" are a fork's copy of its parent's history. A corpus may hold that copy under the time of the fork; the store holds each message once, under its first time, and lists it under the fork as well.

### What only a corpus held is written out as plain files (stage 8, step 2)

So that nothing rests on a second database: every session record, the record of usage per model answer, and every turn of the sessions that rest on a corpus alone are written out as gzip JSON lines. The export only reads the corpus.

### What was spent (stage 8, step 3)

`python -m sutradhar_memory usage` reads what each session spent from the archive (`sutradhar_memory/usage.py`). `usage-corpus` then takes over what no transcript can give again: a corpus's record of answers (an answer is the same unit whoever lists it, so nothing is counted twice), and its figure per model for sessions of which the files give nothing. `tokens` gives the monthly rollup, and `tokens --compare` lays the store beside a corpus, session by session.

Causes of a difference seen in such a comparison:

- a session grew after the corpus last read it, so the store is ahead;
- a thread exists as two copies, and the store gives the shared answers to the earlier one;
- a session carries a corpus's estimate and differs by its rounding;
- for a session whose transcript is gone, a corpus may hold an older sum per record, which counts an answer more than once.

### Known limits

- A Grok thread that was copied between the machines with its paths rewritten can hold the same tool call twice, once in each machine's form: the CLI gives no id to match them by.
- A corpus turn is taken as held when a message with exactly its time exists. Two unrelated messages in the same millisecond would hide one of them. Not seen; not ruled out.
- A fork's copy of its parent's history is recognised by reading the parent's file. If the parent's file is not in the archive when the fork is first read, the copy is stored as the fork's own.
- A result is compared by its first 500 characters, because that is what a corpus of the kind met so far keeps of one.
- Where only a shorter copy of a transcript exists, or none, a session carries the corpus's figure for its spend. These cannot be counted again from a file.
- After a reload the table of messages is not compacted: it takes about as much disk as before, and shrinks as the database reuses the space.
- When a reader changes in a way that changes keys, that CLI's sessions must be removed from the store and read again (see `docs/ops/MISTAKES.md`, 2026-12-05).
