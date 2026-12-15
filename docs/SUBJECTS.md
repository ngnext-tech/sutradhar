# Clients and projects: who a request is about, and where that work lives

Status: built in 0.9.97. Code:
- `sutradhar_agent/subjects.py` (a card's format, what makes one unusable, how a request names one, where the work is placed, what the agent is told);
- `sutradhar_console/app.py` (`name_subjects`, `subjects_told`, `saved_cards`, `api_subjects`, the page `Clients and projects`);
- `db/migrations/0031_a_card_is_his_word_as_he_saved_it.sql` (the fingerprint of each card as the owner saved it);
- `sutradhar_agent/runner.py` (`subjects_part`: the agent is told the cards as its work starts);
- `sutradhar_agent/cli.py` (`sut subjects`, `sut subject NAME`, and the cards in `sut lookup`).

Tests: `tests/test_subjects.py`; `test_work_that_names_a_card_is_told_it_and_starts_where_that_work_lives` and `test_the_owner_writes_his_cards_on_their_page` in `tests/test_console.py`.

## Why

A request names a person or a piece of work: "send the plan for the Example villa". Until 0.9.97 nothing on record said who that is, where the work lives, on which machine, who usually does it, or what the owner has ruled about it. Only old sessions knew. `sut lookup` found nothing, and an agent started in its own folder with none of it, on whatever machine it happened to run on.

- **What the owner knows about a client is his word, not something to rediscover.** "Never draft a chaser for her; I call" is a standing rule. It belongs where every agent is given it, not in the memory of one session.
- **Where the work lives is a fact, not a guess.** A folder picked by a model from past sessions is a lead. A folder the owner wrote on a card is the answer.
- **Found by plain matching, never by a model.** A card is found when its name stands in the request. Nothing decides by judgement that a request is "probably about" a client.

## A card

One file per client and per project, in the data folder: `subjects/<name>.md`. Nothing about a real person is in this repository; the example is made up.

```
---
name: example-villa
title: "Example villa interiors"
kind: project
names: ["Example villa", "the villa job"]
client: example-client
folder: "/home/me/work/example-villa"
runner: runner-home
agent: example
---
Drawings are in the folder drawings. Quotes go out only after I have read them.
```

| Field | What it is |
|---|---|
| `name` | The file's own name: lower-case letters, digits and hyphens. Nobody says it in a request; it is how commands and other cards name this one |
| `title` | What the owner calls it. A request that says the title finds the card |
| `kind` | `client` or `project` |
| `names` | Other words he uses for it, at most 12. A request that says one of them finds the card |
| `client` | A project only: the `name` of the card of the client it is for. That client's notes and rules are then given with the project's |
| `folder` | Where the work lives, as a full path on the machine it is on |
| `runner` | The runner of the machine that folder is on. Needed with a folder: a folder alone could be on any machine |
| `agent` | Who usually does this work: an agent of that machine |
| the text under the header | Who they are and the owner's standing rules for the work, in his words, at most 8,000 characters |

A card says something: it has notes, a folder, or an agent. A file that cannot be used (a field of the wrong shape, a folder with no machine, a name that is not the file's) is left out, and `sut subjects`, the page and `/api/subjects` each say which file and why. It is never used half read.

## How a request finds a card

A card is named when its title or one of its names stands in the request **as whole words**: not inside a longer word or number (letters and digits of any alphabet count), with any spacing between its words, in any case. "the EXAMPLE villa" names the card above; "Example villas" does not. A name of fewer than three characters is never matched. The file's own name is not matched.

When several of a card's names stand in the request, the longest is the one it is said to be named by. A request is given at most six cards.

**A card he saved whose file is gone or no longer reads as a card** cannot be matched to any words, so nobody can tell which request names it. Each request queued while it is so is told that the card is missing, and takes no folder from the cards, until he saves it again or sets it aside. A card the request names keeps its place ahead of them; when more cards are out of use than six, the sixth place says how many more there are. Limits: a job queued before the card became unreadable is not told; work a routine starts, and work his answer on a ticket starts, is not matched to cards at all, in use or not.

Two cards never answer to the same words. The page refuses to save a card whose title or name already finds another: one request would then name both.

No model takes part. Matching is in `subjects.match`, and its test lists what is and is not a match.

## What happens when work names a card

The console marks the job as it is queued (`name_subjects`). It does so for the owner's message to an agent, for work an agent calls (`sut call`), for work the chief hands on, and for the two jobs of a draft for a platform (`sut draft`: the drafter and the checker are both told the card its subject names). The mark is the console's alone: a caller that sets it on its own job is refused.

**The agent is told the card before it starts.** As the job starts, the runner asks the console what the cards say now (`/api/subjects/told`) and puts it in what the agent reads, under "Who and what this names, from the owner's cards": who that is, the words it was named by, its client, where the work lives and on which machine, who usually does it, and the owner's notes and rules, which hold for the work as his standing rules do. A project brings its client's card with it. A continued turn of a thread is told again: a rule given once is not a rule for every later turn. If the console cannot be asked, the agent is told to read each card itself (`sut subject NAME`) before anything else and to do nothing that goes out to that client until it has; it is never started without a word. A card that was not in use when the work was asked is named to it apart, as not his word: it is told not to open that file and not to act on what it says.

**The work starts where it lives.** When the cards give one place, the job starts in that folder (`cwd`, with the reason "the owner's card for ... names it"). One place means: the folder of the one project named; or, when only a client is named, of that client's one project on record, or the client's own folder when it has no projects. Two cards with different folders give no place, and the agent is told so and asks.

More exact than a card, in this order, and each keeps the card's folder from being used:
1. a folder the owner names in the message itself;
2. a folder the caller gave with the work;
3. a folder recorded on the ticket the work is on, or on a ticket a short reply of his was bound to. The work then starts in that ticket's folder if it is on the agent's machine, else in the agent's own; the agent is still told the card, with the folder it names.

**Only on the machine the folder is on.** A folder is used when the agent the work goes to runs on the card's machine. An agent on another machine is told the card and told plainly that the folder is not on its machine, that it must not look for it or make one, and which agent works where it is. The chief is told the card and stays in its own folder: it hands work on (`docs/CHIEF.md`), and the work it hands to an agent of the card's machine starts in the card's folder.

**With its history.** For each card with a folder the agent is given the latest three sessions in the archive that ran in that folder or under it (date, tool, title, and the command that searches each), and the command that searches all of them. A thread that is under way keeps its own session and folder, as before (`docs/THREADS.md`).

A card set aside after a job was queued is said to the agent as gone; it is not passed over.

## Looking one up

- `sut lookup "words"` shows the cards the words name first, then tickets, the owner's own words and rules.
- `sut subjects` lists every card; `sut subject NAME` shows one whole, with its latest sessions.
- The console's Search page shows the cards a search names above what it found.

## Who writes a card

The owner, on the console's page **Clients and projects** (in the menu with Settings), signed in. No agent writes one: what a card says is given to every agent as his word, so only he says it.

**A card counts only as he saved it.** A card is a file, and a file can be written by anything that can write the data folder. So at each Save on the page the console keeps the fingerprint of the card he saved, worked out from what he typed and not from a read of the file afterwards (migration 0031), and a card is used only while its file still carries that fingerprint. The file is read once each time: the bytes that are compared are the bytes that are used. A file written by hand, or changed by any other hand since his Save, is given to no agent, places no work, and is in no lookup; `sut subjects` lists it as not in use, a job that was marked with it is told the card changed, and the page shows it to him as "changed outside this page: not in use". He reads it there and presses Save to accept it. A card he set aside does not come back into use by a file being put back under its name.

**A card that bears on the work and is not in use is said, never passed over.** When a request names a card that is not in use, or names a project whose client's card is not in use, or names a client one of whose projects is not in use, the job is marked with it (`subjects_out`). The agent is told which card is missing, that its rules may hold for the work and it does not have them, to say so at the top of its answer, and to do nothing that goes out to that client or commits the owner until he has said. No folder is taken from the cards for such work: half of what bears on it is not a place to start from. If he saves the card on the page before the work starts, the agent is told the card then, as the named card it is (and that no folder was taken for the work); it is not started with nothing said of it. The page offers only clients whose cards are in use to a new card. A project that already names a client whose card is not in use keeps that client in its form, marked so, and a Save of the project is refused with the reason until the client's card is saved: the client is never dropped from a project by a Save that did not mean to.

The page refuses, with the reason and with what he typed kept in the form:

- a machine that is not one of his, or an agent that does not exist;
- an agent that works on another machine than the folder's;
- a client that is not one of his client cards;
- a title or name that already finds another card;
- a client being made a project, or set aside, while projects still name it.

A change keeps the copy it replaces in `subjects/earlier/`, with the time in its name. "Set aside" takes a card out of use by moving its file to `subjects/removed/`; nothing is destroyed. A new card's file name is made from its title and does not change when the title does.

A file written by hand in the data folder is read by the same rules, shown on the page, and comes into use at his Save there.

## Limits

- A card is found only by its words. A request that describes a client without naming them ("the tile people") finds nothing, and the folder is then chosen as before, from what the owner names, the ticket, and past sessions (`docs/INTAKE.md`).
- Matching does not know grammar: a card named "Example" is found in every sentence with that word. The owner chooses names that are his; the page does not judge them. In a script that joins marks to its letters, a name may be found at the start of a longer word.
- The fingerprint says a card is as he saved it on the page; it does not say who was at the page. Anything that can write the console's own database can accept a card, as it can do everything else there (`docs/state/NOW.md`, "Known limits", Security).
- One folder and one machine per card. Work that lives on two machines has a card for each, or one card and the folder map (`docs/THREADS.md`).
- The cards are read from the server's data folder. A machine that keeps a working copy does not mirror them: its runner asks the console.
- The usual agent is told, not enforced: the owner's message goes to the agent he sent it to.
- The history given is the session archive's. A machine whose transcripts are not copied (`copy_transcripts`) has none to give.
