# Threads with an agent

Status: built in 0.9.66. Code: `sutradhar_console/app.py` (pages and the `/api/threads/state` API), `sutradhar_agent/runner.py` (`take_notes`, `why_not_continued`, `keep_thread`), `db/migrations/0013_threads.sql`. Tests: `tests/test_console.py` (`test_a_thread_keeps_its_notes_continues_its_session_and_says_when_it_cannot`, `test_the_thread_notes_are_taken_out_of_the_answer`).

## Why

Until 0.9.66 each message to an agent was one job, one fresh model session that saw the last twelve messages of the chat as text. An agent answered the message in front of it but did not hold the conversation the way a long session in a CLI does, and the owner had one chat per agent.

## What a thread is

A conversation with one agent. Every agent has its first thread (`agent/<name>`); the owner opens more with "New thread" at the top of the agent's page; the agent's panel lists them, the one spoken in last first (`agent/<name>/<8 hex>`). Each thread has, in the `threads` table:

- **notes**: what the thread is for, what was decided, what is done, what is open, the next step. The agent writes them at the end of every answer, between a line `<thread-notes>` and a line `</thread-notes>`; the runner takes them out of the answer before the owner sees it and records them. They replace the notes kept so far. The owner can read them in the agent's panel, under the thread list, as "Thread notes".
- **the session** it last ran in: the CLI's session id, the CLI, the runner and the folder.

## A turn

When a message of the owner's in a thread is handled, the runner asks the console for the thread's notes and session, then:

1. **Continues the session** when it can: same CLI as the thread's last turn, same runner, the agent's profile and standing rules unchanged since the session started, the session's transcript still on this machine, and the owner did not name another folder. The agent is given only what he said now and a line to keep the notes. It has the whole conversation, as in a long session. Since 0.9.72 `codex` sessions (`codex exec resume`, the id read from what codex prints) and `grok` sessions (`--resume`, the id from its JSON) are continued as well; in 0.9.66 to 0.9.71 only `claude` sessions were.
2. **Starts a new session from the notes** otherwise: the agent's profile and rules as for any job, the thread's notes, the last messages as text, and the ask. When this happens because the thread moved (another machine, another tool, another folder, a session that is gone), the console writes one line in the thread saying so and why. A continued turn is given again every note a first turn would carry and that holds for it: a question is answered and stops, an agent that works read-only on a tool with no read-only mode reads only, a reviewer talked to ends without a verdict (0.9.81: these were given on the first turn only).

A session that fails to continue (an error that is not a usage limit) is forgotten, so the next turn starts from the notes rather than failing again.

A turn that was ended from outside is not such a failure: the owner stopped it, or (since 1.1.4) the time limit for one job did (`job_timeout_seconds`, `docs/SETTINGS.md`). Its session is whole up to where it was cut, so the thread keeps it and the next message carries on in it. That next turn is told that the last one was cut off, that what it did stands, and to look at what is done before doing it again. If the session cannot be continued after all (the rules changed, another tool), the new one is told where the record of the cut turn is, when it is a `claude` session on that machine. Until 1.1.4 a turn the time limit ended was forgotten: the next message started from notes written before the work, and could do all of it again. A `grok` run that is cut names no session: a first turn of it leaves only the notes.

The thread records the tool of every turn, even one that leaves no session to continue (`codex`, `grok`), so a later turn never resumes an older session of another tool past the turns that came after it. It records a fingerprint of the profile and rules a session started with (migration `0014_thread_rules.sql`): when the owner changes them, the next turn starts from the notes under the new ones.

Only a notes block that ends the answer is taken as the notes. A block earlier in the answer, an example or a quotation, is part of the answer and is shown.

A short reply ("yes", "2") is bound to a pending ticket only in the agent's first thread, where its questions to the owner stand. In a thread he opened it is the next turn of that conversation.

This is how a person carries work from one assistant to another with a state file: the notes are the thread's memory, and a session is a faster way to the same place.

## One voice (1.1.9)

Work the owner begins in a thread stays in that thread, whoever does it. On one morning a single request of his had reached him through four agents in six threads, each step he approved had sent a long report of its own, and a check he had asked for at 08:39 was never run. The rule since: **the agent he opened the thread with speaks to him about the work; everyone it brings in reports to that agent.** It holds for every agent, not only for the chief.

- **Where work belongs.** Each job made from a message of his carries that thread (`home` in its payload), and so does everything asked for on the way: a call to another agent (`sut call`, a `TO agent:` line), work the chief hands on, a step he approved, a reminder. Only the console writes it.
- **Requests.** A request of any of these agents stands as a card in his thread, in the order of time, with the name of the agent that asks; the notification leads there. It counts on the agent he speaks to.
- **A step's report is folded under its card**, its first line in sight, open when it ends in a question. It is not one more message, and another agent's report does not ring his phone: the agent he speaks to tells him what came of it.
- **What agents tell each other** is in the thread's record as one folded line. It is not said to him.
- **Results come back.** When what one agent asked of another has ended, steps he had to approve included, and nothing else it asked for is still going, the one that asked is started once, in its own thread, with all the results. It goes on with the work, or tells him what came of it, or says nothing when there is nothing he should know. An agent that is still at work when the result arrives is not started again. A refusal goes back the same way.
- **A look at a set time.** An agent that must wait ends its run with `sut later +30m "what to look at"` (or a time of day) and is started again in the same thread then. It does not wait inside its run. A second one takes the place of the first. Since 1.3.3 the same works for an agent on a ticket: it is started again on that ticket, nobody is told, and after three such looks since the owner's last word on the ticket it must write where the work stands instead.
- **One line says what is going on**, at the foot of the thread, and changes in place: who works on what, for how long, and, where the machine's transcripts may go to the server, the step in hand.
- **Not for ever.** Agents that keep answering each other are stopped after twelve turns since his last word in the thread (`COMES_BACK_MOST`), and he is told.

The setting `handoff_wakes_chief` turns the coming back off, for the chief's handoffs and for calls alike. Work that began on a ticket and not in a thread has its outcome on the ticket: when that does not say where the ticket stands, the chief looks first, then the owner (1.3.2, `docs/INTAKE.md`, section 5). An agent started with a result is told which of the tickets it was for still stand open. While it is at it, the ticket does not start the chief a second time; and the chief is not started this way in a thread whose agents have had their twelve turns.

## Reading from where it was left

A page of a thread that stands open, and the phone's app, hold a place in the thread and ask for what comes after it.

- **The place is a number, not a time.** A message gets its place in its thread from whoever reads the thread next: every message whose transaction has ended and that has no place yet is given one then, 1, 2, 3, in the order of writing (migration 0035, `docs/DATABASE.md`). A message is stamped when it is written and can be seen only when its transaction ends, so one written before the last message a reader was given, and ended after, has an older time than the reader's place. A place that was a time never came back to it; a look some seconds behind the place finds it only if it was no later than that. A message whose transaction is still open cannot be seen by the one that gives the places and gets a higher one later, so "after my place" cannot leave one out, however late it ended (tested at 0, 1, 29, 31, 60 and 300 seconds). The writer of a message takes no lock for its place and does nothing at the end of its transaction. The reader gives the places first, in a transaction of its own that ends at once (`placed`), and then reads only what has a place: a message that ends in between waits for the next reader, and a reader that is slow keeps no other waiting.
- **A thread has one order: its places.** The first view, a page that stands open, the phone's app, what an agent is given of its thread, a thread's title (how his first message in it begins) and the last word with an agent all go by place. Drawn by time on one path and by place on another, two messages changed places when the page was loaded again. Requests for approval stand among the messages by the time they were made.
- **What is read is the oldest first, a page at a time.** The first view is the newest 60 and the place after them; an empty thread has a place too. After that a reader is given what was placed after its place, 60 at a time, with the place to ask from next (`next_cursor`) and whether more waits there already (`has_more`): it asks again at once while more waits. Asked for "what is newer" and given the newest 60 of that, a page that had slept through 61 messages never drew the oldest.
- **The place is that of the last message read, whatever was drawn of it.** A step's report folded under its card is read too, and it is put on its card only in the answer that has read as far as the report: a card does not show what stands beyond the page.
- **A place is the console's own.** It is given to a reader as a short text to hand back unchanged. It names the thread and the message that stands at the place, and carries a mark made with a key of the console's, so a made-up place (place 100 in a thread of 10) is refused, not answered with nothing for ever. A place the console did give but the thread no longer holds, because the database was put back to an earlier state, is answered with `reset` and nothing else: what the reader shows may be of the history that is gone, so it starts again from the first view. The thread's page loads itself again, keeps what stands in its box and says in a line what happened; it does the same when the console no longer takes its place (the console's key changed).

In the console it is `thread_read(c, thread, cursor, limit)`, which the thread's page asks through `GET /talk/{agent}/messages` with `cursor` and the phone's app through its own address. It raises `ValueError` for a place the console never gave and `PlaceLost` for one of another history.

**A tab that was open when the console changed** runs the old script. That script asks with `after`, and hands back there whatever the last message it drew carried as `cursor`: so the console gives each message its place as `cursor` in its answers to such a tab, and from its second question on the old tab reads by place like a new one, whether it loads itself again or not. Its first question carries the time of the last message it drew before the change (or nothing, when it was opened on an empty thread, and it is then read from the start): it is read from 60 places before the message with exactly that time, and drops what it shows already; when no message has that time any more it is read from the start. A step's report is put on its card only when such a tab has read as far, and it is read on past an answer that would hold only folded reports, because it moves its place only by a message it draws. It loads itself again when it hears of another version and nothing stands in its box, and the page it then gets shows the newest 60: so it is told the version only when it has drawn everything. One thing cannot be had from a script that is already running: a message written more than 60 places before the last one the tab drew, whose transaction ended after the tab's last question before the change, is not given to that tab; when the page is loaded again it shows the newest 60, so that message may lie before them.

**What his short reply answers** is decided by the last thing said in the thread that has a place, that is, that a reader has been given. A message that ended late and has no place yet does not count: taken for the last thing said, it stood in front of the question he was answering, and his "yes" went to a ticket.

**The page asks one question at a time.** The timer, a tab coming back and a send can all ask in the same moment; a question waits for the one that is out, and only one waits, so two answers cannot arrive in the wrong order. **One send at a time, and what is sent leaves the box at once.** The keyboard sends too and does not ask the button, so the form itself refuses a second send while one is on its way. The words and files of a send are taken out of the box when it starts: what he types and gives meanwhile is new, whatever it is, and a send that fails puts its own back above it.

## An agent that cannot reach the console

A tool whose sandbox has no network cannot run `sut`, so it cannot call another agent. A line of an agent's final answer that begins `TO <agent>: ` is delivered by the runner as a call to that agent, signed by the agent that wrote it, as `sut call` would be (`relay` in `sutradhar_agent/runner.py`): at most three lines from one answer, never to itself, never to an agent that does not exist, never from a code block or anything after one: only lines before the first line that holds a fence (three backticks or tildes anywhere on it) are read; a line indented as code is not. The owner sees the whole answer, those lines included. In a run that answers a question of his (marked read-only, see `docs/QUESTIONS.md`) no such line is delivered: the answer may show what would be said, and only his go starts it.

An agent whose profile tells it to end with a verdict line (a reviewer) is told, in any run that is not a review, that it is in a conversation and ends without one.

## Limits

- A `codex` or `grok` session is looked for where that CLI keeps it (`~/.codex/sessions/<day>/rollout-...-<id>.jsonl`, `~/.grok/sessions/<folder>/<id>/`). If a CLI moves its store, its threads start from the notes until the code follows. `codex exec resume` takes no folder: the session goes on in the folder it began in.
- The notes are only as good as the agent writes them. A turn whose answer has no notes keeps the notes from before, and the runner's log says so.
- An agent's approval requests stand in its first thread, and also in a thread he opened when the request was made there (0.9.81).
- A message that holds several asks is split into one ticket per ask (`docs/INTAKE.md`) only in an agent's first thread, its inbox. In a thread the owner opened, every message is the next turn of one conversation (0.9.67; in 0.9.66 a one-line message in a new thread was split into two tickets).
- Threads cannot be renamed, closed or deleted from the console yet; a thread's title is how the owner's first message in it begins, without the lines of files he gave with it (`docs/CONSOLE.md`).
