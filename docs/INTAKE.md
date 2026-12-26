# Intake: what happens to the owner's message before any agent starts

Status: built 2026-12-04 (0.9.22, step 4 of the sequence in `docs/state/NOW.md`). Code: `sutradhar_agent/intake.py` (the rules, pure functions), `talk_send`, `pending_for` and `/api/lookup` in `sutradhar_console/app.py`, `split_message` in `sutradhar_agent/runner.py`, `sut lookup` and the guard in `sut set`. Tests: `tests/test_intake.py`, three in `tests/test_console.py`.

These answer the first failures measured before the tool was built (`docs/DESIGN.md`): the last ask of a run-on message lost, a short reply bound to the wrong thing, and the owner asked for what he had already said. An outside review found no product that does the first two.

## 1. A short reply is bound by rule

A reply of a few words ("yes", "post all", "2", "ok do it") only makes sense against something already asked. In a Talk thread, what is pending is exact: **the tickets that this thread's agent put in the owner's hands and that still wait on him**, oldest first.

| His reply | What happens |
|---|---|
| names the item (`T-0123`, or its number in the list) | bound to that one |
| says all, both or everything | bound to every pending item of the thread |
| anything else, and the agent's last message in the thread asked a question naming none of the pending items | not bound: it goes to the agent as the next turn, an answer to that question (0.9.88) |
| anything else, and exactly one item is pending | bound to it |
| anything else, and several are pending | **nothing is assumed**: the console answers with the numbered list and asks which |
| names a ticket that is not pending there, or a number not in the list | asked which |
| a bare `?` | not a reply: it goes to the agent as a question |

Binding is done by the console, before any agent reads the message and with no model. It records his words as his answer on the ticket, signed with his key, the same as typing them in that ticket's answer box. The console then says in the thread what the reply was bound to, and the agent is started and told the same. A longer message is never treated as a reply.

## 2. A run-on message becomes one ticket per ask

The message read is the one the job was made for, by its id, and never a later one of the thread (1.3.7; `sutradhar_agent/instruction.py`). A message that cannot be read is not split. The same holds for the folder of section 4: a later message that names a folder does not move work that waited.

When a message is long enough to hold several asks (joined with and, also, then; several sentences), the runner makes one small model call that lists the asks, on the light (tier 0) model of the helper tool from the model catalog, or that tool's model of the lowest tier the catalog gives it when it has no light one (Grok today), at the effort its makers give light work, else low (`docs/ROUTING.md`). That list is not trusted as it comes:

- **Each ask must be his own words, found in the message as written.** An ask the model paraphrased or made up is thrown out.
- **Words that ended up in no ask are shown to him,** not dropped ("Not placed in any ticket: ...").
- Two or more asks: one ticket each, with his words as the ask, and the numbered list goes back to him before any work starts. Each ask is then queued as its own job for the same agent.
- One ask, or a split that cannot be checked: the message goes to the agent whole, as before. Intake never loses a message; if it fails, it steps aside.

Shown live on the server: a five-part message was split into its four asks in four seconds.

## 3. What is on record is shown before he is asked

- `sut lookup "words"` searches tickets, the owner's own messages and notes, and the rule files, by plain matching. No model.
- Putting a ticket in his hands (`sut set T-0001 status=waiting-owner ...`) runs that lookup on the question first. If anything on record may answer it, the command stops and shows it; the agent either acts on what is there or repeats the command with `--looked`. Either way the note records that the look was made.

## 4. Work starts in the folder of its subject (0.9.39, 2026-12-05)

Before this, every job of an agent started in that agent's one folder, whatever it was about, so the project's own instructions and history were not in front of the model. Now the folder is chosen before the work starts, in this order:

1. **A folder the owner names** in his message. A path written for the other machine is taken through the folder map (`<data folder>/reference/folder-map.json`); a file gives the folder it is in. A short message with a ticket and a folder ("T-0042 in FOLDER") is not bound as an answer: it goes to the agent, and the folder is recorded on that ticket.
2. **The folder recorded on the ticket** (`folder` in its fields, shown on the ticket page as "Starts in"). Later work on the ticket starts there without being told again.
3. **Search, then a small model.** The ask's exact things and its less common words are searched in session history only. The folders those sessions ran in are the candidates, kept only if they exist on this machine; the agent's own folder, a user's whole home folder and a drive are left out. Most sessions first, then the most recent, five at most. If there is at least one, a small model is shown the ask and the numbered list and answers with a number or 0. Only a number from the list is read, so it cannot name a folder of its own; 0, a bad answer or any failure means the agent's own folder. With no candidate no model is called.

What the owner sees: each ask of a split message says "starts in" when that is not the agent's own folder, and how to correct it; the line under the thread says "working on T-0042 in FOLDER"; the ticket page shows the folder. The agent is told where it was started and why, and to say so if the work belongs elsewhere. The folder a job ran in is kept on the job, and a step the owner approves later is carried out in that same folder.

Asks of one message are placed at the same time. A job queued by another agent or by a routine is not searched for: it starts in the folder it was queued with, else its ticket's, else the agent's own.

## 5. An answer on a ticket starts the work, and the work reports back (0.9.84)

Pressing **Answer** on a ticket (in the main console, or on the standby console while the server cannot be reached)
records his words, as before, and sends them on as one job that carries the ticket. It goes to the agent that last
worked the ticket (the latest work on it, or a chat turn his reply was bound to; since 0.9.89 work the chief handed
on for the ticket counts, and the chief's turn when that work ended, so an Answer on a ticket that was handed on
goes to the agent it was handed to, or to the chief when the chief had the last turn, not to whoever worked it
before the handoff; a reviewer's or a fresh reader's run does not count), else to the chief. The ticket's log says to whom ("Answer sent to AGENT, job ID"), and the page tells
him: "Sent to AGENT; the outcome will come back to this ticket." With nobody to send it to (no agent has worked the
ticket and no chief is set), the Answer is refused and nothing is recorded: the ticket stays on his list as it was, his
words stay in the box, and he is told to send them to an agent on Talk or to set a chief (an Answer from the standby
that meets this is set aside there with the reason). **Note only**,
**Already done** and **Drop** start nothing. His words are his approval for what they say, for that ticket only; the
check before commands still holds. An answer with a "?" is answered read-only, as a message is (`docs/QUESTIONS.md`).
Whether an answer starts work is the setting `answer_starts_work` (default `yes`).

His words approve the question he read, not whatever the ticket says by the time they arrive. The Answer form carries
the ticket's event number as the page showed it; if anyone but him changed the ticket after that (its question, its
status, any field), the Answer is refused and the page asks him to reload and answer the question as it stands. A page
opened before this check existed is refused the same way. On the standby console the number is the one of that
machine's last refresh; an Answer given there and sent later is refused by the server for the same reason, and the
standby keeps it aside in its list of refused writes, with the reason. The standby's page shows a ticket with the
writes queued on that machine already applied (an agent's question asked while the server was away), and its Answer
names those writes: they reach the server first, and are not counted as changed after he read the ticket. Only the
writes the page applied are named (a change, a new ticket); a queued import is not shown there, so it is not named, and
it refuses his Answer as any change after he read the ticket does. A write
queued after the page was drawn is not named, and still refuses it. His own changes (a note, an answer in another
tab) do not count. The same is asked again as the job starts and once more just before the model starts (the proof of the check before
commands can take minutes in between): when anyone but him changed the ticket after his Answer (the job waited for a
runner, and an agent changed the question meanwhile; on a later attempt, the job's own agent too, its own earlier
attempt included, since that cannot be told apart from another session's), nothing is done, and the ticket comes back to him with the reason, whatever status an earlier attempt left it in; when
it was closed, the job ends unrun; and when the ticket cannot be read to know, nothing is done either. A short chat
reply bound to pending tickets keeps, for each, the number of the event that recorded it as his answer there, and is
asked the same: a bound ticket that anyone but him changed after that, or that cannot be read, stops the turn. A write the standby's Answer names (by its id and
the digest of its signed body, since an id is the writer's to choose) is left out of the check only once that very
write is stored on that ticket after the version his page showed (or at or before it, with no change by anyone but him
after it, as when a write's response was lost and it was sent again), his own queued writes included (the standby does
not check who signed what it shows, and does not show a queued write with no well-formed id): one the server refused (a field name it does not take, a retired
key, a new ticket over an existing one, a second write under an id already used), or an older change sent again
after someone else changed the ticket (stored long before, so it was not what the ticket asked by then), was shown
to him over a question the ticket does not ask, so the Answer is refused and kept aside
with the reason. What this rests on: the standby shows him the working copy and the writes queued on that machine, and
signs with his key kept there. A process on that machine that could write those files, or read his key, could put a
question before him, or sign an answer, that he never saw; what stands in the way is the check before commands, which
protects the working copy's tickets and the state folder (named by its path or by `LOCALAPPDATA` and `XDG_STATE_HOME`),
and only for an agent's tool calls. It sees the data folder and a working copy wherever `NG_NEXT_SUTRADHAR_DATA` and
`NG_NEXT_SUTRADHAR_WORKING_COPY` put them (0.9.87); it does not see a state folder moved by `NG_NEXT_SUTRADHAR_STATE`,
or a script that writes there without naming the path (`docs/GATE.md`, limits).

The same submission sent again (its response lost, the button pressed twice) starts nothing, on either console, while
the page's script runs; on the standby it is then one signed write, whatever is retried. Since 0.9.88 the forms carry a submission id made with the page, so the same holds with the script off; the same form sent with other words is a new answer. Answers he gives before any of them started go in one job when they are of the same kind (0.9.87): go-aheads with
go-aheads, questions with questions, each in his own words. A go-ahead job stands only while nobody else has changed
the ticket since the earliest of its answers, so an approval is never carried past a change he did not read; a
waiting go-ahead that someone else's change has already made stale is set aside (with a note) when he answers again,
so the answer he gives on the ticket as it now stands is the one acted on. A question is answered read-only from the
ticket as it stands when its job runs, so it is never refused because the ticket changed, and it never goes into a
job that writes. A job a runner took, or one held for a limit, may have done part of its work and is never replaced.
Jobs on one ticket wait for each other, except one held for a limit or waiting for a usage window, which waits by
itself.
Closing the ticket (**Drop**, **Already done**, or anyone's closing) before the job his Answer started has
begun cancels that job when it is a go-ahead, and the ticket says so; a runner never takes such a job. A question of his
is still answered, from the ticket as it stands, closed included (0.9.87). The same holds for the other way
his answer starts work, a short reply in an agent's chat bound to tickets before a runner took the turn: a ticket
closed in the meantime is taken off that turn, with a note on the ticket, and a turn left bound to nothing open is
cancelled and its chat says so. Until the console has taken a closed ticket off (when it closes through the console,
or at the next minute's sweep when it was closed some other way), no runner is given the turn at all while any ticket
it is bound to is closed; and a runner that finds any of them closed, as the turn starts or just before the model starts, does not run the turn:
no model starts, his chat names the closed ticket and says the others are back on his Waiting list, and they come back
there with that line.

A job that carries a ticket (a call or a chat turn, his reply bound to tickets included) is told to write its outcome
to the ticket before it finishes: done with evidence, or in his hands with one clear question. Whatever it does, the
agent's final answer is put on the ticket, and on each ticket his reply was bound to. When it fails, or ends without
anyone but the console, since it started, moving the ticket's status to another than it had (a status set to what it already was, evidence alone, new or
old, a changed next step or another field alone
is progress, not an outcome; a decision on a ticket is its status: done, in his hands, dropped), the console puts the
reason it failed there, and a ticket still open goes to the chief first (1.3.2, "The chief looks first" below), and when
the chief does not settle it, or cannot, back on (one his answer was for goes back from any status but
done, dropped or already his, once no other work on it is moving, unless that work decided it meanwhile)
his Waiting list with the next step "The work on this ended without saying whether it is finished. What it did is in the note below: say what happens next." (until 1.2.6 "Read the outcome of job ID and say what next"; the note still names each job). "Since it started" is by the server's clock, and his own Answer that
made the job never counts as the job having reported, so a job given up after three attempts (its runner's machine
kept stopping) brings the ticket back too. While other work on the same ticket is still queued or running, the last of
it to end brings the ticket back, not the first; work that is not moving does not count: a job held for a limit or
credits, or one free to start for ten minutes that no runner took. A job is free to start from the latest of its own
time, the moment it was put back after its runner went quiet, and the end of the last job connected to it (two jobs
on one ticket never run at once): a second Answer's job queued behind a long first one is about to start when the
first ends, and holds the ticket until it has been free to start for ten minutes. A job that ended while such work was going is
marked as waiting on it; the job that brings the ticket back puts on the ticket any of those answers it does not hold
yet, and every one of them is read for something outbound with its own. If that other work stops moving instead (its
runner never comes back, it is held for credits), the console's sweep brings the ticket back within a minute of its
counting as not moving, as the last job would have. Reminders, routines, reviews and fresh readers' runs are not
work on a ticket in this sense.

Three things keep an open ticket off his list a while longer (0.9.89; on 13 Dec 2026 each of them put a ticket on his
Waiting list that was not his to move):

- **A request of the ticket's waits for his answer at the check.** The card is the ask. A ticket whose job ended with
  its request still waiting is held as it is while work on it is going; it comes back only when the card goes without
  a step (he refused it, it was withdrawn), within a minute. When he approves, the step is work on the ticket, and its
  end is read as any job's. So it is for a request raised by a chat turn that acted on a reply of his the console bound
  to one ticket (0.9.96): the step made on his approval is marked as work on that ticket (`for_ticket`, the mark work
  handed on for a ticket carries, set by the console alone) and connected to it, so the ticket is not put on his list
  while the step runs, other work on the ticket and the step wait for each other, and the step's end reaches the
  ticket as any job's does. Until then that step carried neither the ticket nor the binding. Known limit, to be lifted
  in a later release: a reply bound to more than one ticket. Its step is marked for none of them, since one action
  cannot be said to be for each: while that step runs a ticket of the reply can be put on his list, and what the step
  did is in the thread he answered in, and on a ticket only if the agent writes it there (the step is told to).
- **The work was called by another writer** (an agent's `sut call`, the chief's handoff, a step of either that he
  approved), and it ended well. The ticket is its caller's to move on: the caller reads the answer on the ticket and
  closes it, asks him, or starts the next piece. The ticket waits `called_work_waits_minutes` (30) for that, and goes
  to his list only if nobody moved its status by then. The time is the ticket's, not each job's: it runs from the end
  of the last work on the ticket, and it is that work's caller who has it. So a second called job starts the time
  again when it ends, and a job his own Answer made, which called another agent and ended first, does not bring the
  ticket back while that agent's work has only just ended. Work he asked for himself (his Answer, a turn of his chat,
  an ask split from his message at intake, which the runner queues for him) and work that failed come back at once,
  as before. `none` turns the wait off.
- **The chief handed the ticket's work on** (`sut handoff`, `docs/CHIEF.md`). The handed turn, the chief's turn when
  it ends, and a step of the handed turn he approved count as work on the ticket the handoff was for, though none of
  them carries it, and the end of each is told to that ticket as the end of a job that carries it is: when the last
  of them ends with the ticket open and nothing deciding it, the ticket comes back (to the chief first, since 1.3.2).

When the ticket comes back after such a wait, it is the last job that ended on it that brings it. The line on the
ticket is about that job, names each job that ended before it with its answer (or says the answer is in that job's
note on the ticket; a job that failed before it is named with where its reason is, the note written when it failed),
and, when the sweep brings it back, says what the console checked at that moment: no work on the ticket is running
or about to start, and no request of it waits at the check. The next step names how many outcomes there are to read,
the failed ones among them.

The caller's time is asked wherever a ticket is brought back, not only when the sweep releases a waiting outcome: at
a job's own end, and when the sweep tries again an outcome that could not be written the first time. (Until a
fix-check of 0.9.89 the second try of an earlier job's outcome, a job his own Answer had made, brought the ticket
back a minute after work that job had called had ended.) A failed job's reason is put on the ticket at once all the
same; only the ticket's return waits.

While an ended job's outcome is still to be written (the database refused in that moment; the sweep tries again within a
minute), no other job brings its ticket back (0.9.96): that job's outcome waits like any outcome behind work that is
going, and the second try brings the ticket back with both named and both answers read (`docs/PROOF.md`, Limits). This
holds for ten minutes from the first job's end. Until 0.9.96 a job that ended in that minute brought the ticket back by
itself, with a line one job short.

Known limit of that second try, to be lifted in a later release:

- <!-- limit:retry-order --> The job whose outcome was written at the second try is the one that brings the ticket
  back, and its line says of a job that ended after it (in that minute, or while the console could not write) that
  it "ended before it". Both jobs and both answers are named and counted; the order of the two in that sentence is
  wrong. The times of the agents' own notes on the ticket show the true order. To be lifted in a later release.

A job of handed work taken by a runner older than 0.9.89 has only the first 1,500 characters of a long answer put on
the ticket, with the word that it is cut (`docs/PROOF.md`, Limits).

The line the console writes when it does bring a ticket back says what is true of the job: it "ended and left this
ticket open, without saying where it stands". (Until 0.9.89 it said the job "ended without writing its outcome",
beside the agent's own notes.)

The answer read for all this is the runner's note of it on the ticket, or, when that note could not be written even
after three tries (the server's own trouble), the whole answer the runner kept in the job's result; else the answer
as the job said it in its own thread; the runner's 1,500-character cut only when none of these exists. The runner
writes that note on the ticket the job carries, on each ticket his reply was bound to, and (0.9.89) on the ticket
the work was handed on for: until then a handed job's answer past its first 1,500 characters reached neither the
ticket nor the fresh reader. A runner older than 0.9.89 writes no note for handed work (one machine is switched
before the other); its answer is then read whole from its thread, and the console's line shows the first 1,500
characters and says that it is cut and where the rest is. <!-- limit:long-answer-in-part --> Not guaranteed yet (known limit, to be lifted in a later release): when the
runner's machine has no network as it writes the note, the note waits in its outbox and the job counts it as written,
so the console reads only the 1,500-character cut, and does not read the note for something outbound when it arrives
later. When all three tries failed, the console reads the whole kept answer but puts only its first 1,500 characters on
the ticket, so the fresh reader may not find a draft written after that; and when the agent had moved the ticket's
status, the kept answer is not put there nor read at all.

Why: an answer used to set the ticket to open with "Act on the owner's answer" and nothing looked for it, so it left
his list and nobody worked it; and a job that did the work but said so only in a chat left its ticket waiting on him
for days.

### The chief looks first (1.3.2)

Until 1.3.2 every ticket whose work ended without saying where it stands went to the owner's Waiting list, with "say what
happens next". Most of those had no decision of his in them: the work was finished and not closed, or its next step was
known and nobody had been given it. Now such a ticket goes to the chief, as one turn of the chief's that carries the
ticket and is given what the run answered, with the answers of the runs held for it. Nothing is sent to the owner's
devices. The chief does one of three things:

1. closes the ticket with proof (the checks at closing hold for the chief as for any agent, `docs/PROOF.md`);
2. gives the next step to an agent (`sut call AGENT "..." --ticket T-0001`), or, when the work only waits for a known time
   or event, sets that wait on the ticket (`status=waiting-outside`, what it waits for, the date, and what is done then);
3. puts it to the owner, only when the decision is his, with a plain write-up (`brief`: what, how, yes, no) and the
   answer it suggests. A closing refused because the last review said fix first is such a decision.

**Twice at most.** When the same ticket comes back a second time and nothing in between decided where it stands, the
chief's second turn has one task: to put it to the owner, beginning with one plain sentence that says why it did not
settle. This does not rest on the chief doing as it is told. If that turn ends and the chief has neither closed the ticket
nor put it to him (it handed it on, set it to wait, or did nothing), and nobody else has moved it meanwhile, the console
puts the ticket on his list itself, at once, also while work the chief handed on goes on (the line names it), with the next step "This came
back to the chief twice and nothing was settled. What was done is in the note below: say what happens next." Decided means:
anyone but the console moved the ticket's status, or the owner answered or started it. What
he says while that second turn runs goes before it: when he starts the ticket, replies to it in a chat or approves a step
of it, that work goes on and the ticket is not put on his list over it. Giving the next step to an agent is
not a decision: if that agent too ends without a word on where the ticket stands, that is the second time. A run of the
chief's own that ends so counts as one coming back, like any agent's.

**When it goes to the owner at once**, as before, and where there is a reason to give, the line says it:

- there is no chief; its machine is not answering; its tool or its account is at a limit, out of credits or broken, with
  no other model set to carry its work on (a chief whose profile names no machine is away when every machine is); its usage window is nearly full (`window_wait_at`). The same holds when the
  chief's turn was queued and one of these came in the way before it started: the turn is taken back. A machine that is
  only full of other work is waited for;
- his Answer, or a chat reply of his bound to the ticket, failed or was not acted on: his instruction would be lost, or be
  carried on with by someone he did not say it to. Other work that failed goes to the chief first;
- a question of his ("?") was answered on it: that stops there until he says go;
- he stopped the work himself;
- the agents have passed the work of his thread between them as often as they may (`docs/THREADS.md`, "Not for ever").

**One coming back starts one turn.** While the agent that asked for the work still runs, or waits for other work it asked
for with it, or has been started with the result (`docs/THREADS.md`, "One voice"; `docs/CHIEF.md`), the ticket waits for
that, however long the queue is. Only if it ends with the ticket open and nothing said does the ticket come to the chief
this way. When it is the chief's own turn with the result that cannot start, the ticket goes to the owner with the reason,
and no second turn is made beside it. That turn is the one for everything asked for in the same run: it is told which of
those tickets stand open, also one whose work had ended before the run did. "Cannot start" is read all the way along, by
the queue's own rule of what goes before what: work that goes first may itself stand behind work on a machine that is not
answering. Work ahead that is only set for a later time starts by itself then, so the ticket waits for it. (Its page says
until when if what waits is work on the ticket; known gap: not when it is a turn in the thread of the agent that asked,
which carries the result and not the ticket.) A turn of the chief's that has not
started over a ticket decided meanwhile is set aside, also in the moment it is handed out (the ticket cannot change until
the machine has the turn, and a turn whose ticket is being changed at that moment is asked for again); a ticket closed and
opened again before that keeps its turn.

**Work that has not started is waited for.** When a step he approved, or other work on the ticket, waits for a free place on
its machine or for a limit that resets at a known time, it runs by itself and there is nothing to decide: the ticket
stays with the agents, its page says what it waits for, and the end of that work is asked as any job's is. When such work
waits for something with no known end (an account out of credits, a machine that is not answering), the ticket goes to the
chief, who is told which work that is and not to give it out a second time.

While the chief has it, the ticket's page, the Work page, `sut ticket` and `sut now` say so. The caller's time
(`called_work_waits_minutes`), a card at the check and work still going hold the ticket first, as described above. A draft
in a run's answer is read by the fresh reader when the ticket is put in the owner's hands, by the chief or by the console,
and not before (`docs/PROOF.md`); an answer no note on the ticket holds is put there whole first. The setting
`ended_work_to_chief` is `yes`; `no` turns all of this off: such a ticket goes to the owner's list, as it did until 1.3.2,
and a turn of the chief's that had not started is set aside (one that runs already ends as any job does).

Known limits, to be lifted in a later release:

- Nothing starts by itself on the date a ticket carries. A wait the chief sets is on the ticket and on the Work page, and
  is called stuck after `stuck_after_days`; somebody has to take it up.
- A ticket closed, its turn set aside, and opened again later is an open ticket like any other: it starts nobody. So is one
  a fresh reader opens again because its closing does not hold.
- The chief is asked by its brief to be short (look, decide, hand on). It is a rule for a model, not a limit in code.

## 6. His answer is never dropped or asked again (0.9.88)

On 13 Dec 2026 a run closed a ticket while his "Keep both" waited, and the console cancelled that answer unread; a later
run then put the closed ticket back in his hands with a question already overtaken, and he had to answer again. Since
0.9.88 the ledger refuses an agent's change (`sut set`) when it would do either:

- **Closing** (`done`, `dropped`) while an answer of his waits to be acted on: that job runs next instead. His own
  Already done and Drop still set his waiting answer aside, as before: they are his later word.
- **Asking him** (`waiting-owner`) while an answer of his waits: it is acted on next, so he is not asked again.
- **Asking him on a closed ticket**: only on purpose, with `--reopen` and the reason in the note.
- **Closing while a step he approved waits**: an agent's closing is refused while another job's approved step on the ticket waits to run (the step itself may close it); his own closing cancels such a step. Both look for any step of the ticket (0.9.96): one that carries it, one of work the chief handed on for it, one of a chat reply of his bound to it, and one whose request was raised by any of those. His own closing also withdraws, in the same moment, a request still waiting at the check from work on the ticket, whichever of those ways the work was on it (the rule, and the one request that is kept, are below). Until 0.9.96 both looked only for a step that carried the ticket. The step left out of an agent's closing check is that agent's own running job and no other: a job the writer only names is not left out. His approval and a closing of the ticket take the same lock on the ticket, and the approval asks once more, with that lock held, whether the work it belongs to is over: a closing that comes first withdraws the request and no step is made; an approval that comes first leaves a step the closing sees. Known limit, as since 0.9.86: the request of a job that has not ended is kept through a closing of its ticket, whoever closed it (a job may close its own ticket and then ask for its last action; `docs/GATE.md`). Approved then, its step is made for the closed ticket: after that job when the job is running; and ahead of it when the job is waiting to run again (held for a usage limit, or put back after its runner went quiet), since the step is tied only to a job that is running when he approves. The approval takes the ticket's lock before its own request's, as a closing does, so the two wait for each other. One approval is one action. A request raised for a reply bound to several tickets is withdrawn when any one of them is closed, once its job has ended (the limit below holds for it as for any request), and a step he had already approved for it is a step of each of them where a closing looks for one: an agent's closing of any of them is refused while it waits, and his own closing of any one of them sets it aside whole, with its card reading withdrawn, "approved, then set aside"; the other tickets are not changed by that closing. Known limit, to be lifted in a later release: a step a runner has already taken when he closes its ticket is running work, and a closing stops no running work. It goes on and carries out what he approved; if that runner is lost, the step is handed out again and does the same. The closing says nothing about that step. And a step for a reply bound to several tickets carries none of them: a request such a step raises itself (it asks again after what it acts on has changed) is tied to no ticket, and no closing withdraws it.
- **An interactive session** (`sut open`) counts as its writer's running job after its launching job is done, so it may still put a ticket in his hands.
- **Asking him when he answered after the job started**: the job reads that answer first; if he must still be asked,
  it says why and repeats with `--read N`, the number of his latest answer. `sut set` sends the job's id so the
  ledger can tell.

- **Asking him while a card of the ticket stands**: the card is the only ask. While a request at the check that a job on the ticket raised (a job that carries it, a reply of his bound to it, work the chief handed on for it) waits for him, or was approved and its step has not ended, every writer is refused when it puts the ticket in his hands, whatever its words: the job that raised the card (since 0.9.88) and any other job or agent (0.9.89). It adds a note instead; something else that must be asked goes in the note, and he reads it with the step's outcome. Only the step made for the card may still ask: it may find that what it acts on has changed. Once the step has ended, or the card was refused or withdrawn, the ticket may be put in his hands again. His tap changes nothing else on the ticket. (This is about what a writer may do. The console's own return of a ticket is held by a card that still waits for his answer and by work that carries the ticket or was handed on for it; the approved step of a reply bound to that one ticket holds it as well, since 0.9.96; the step of a reply bound to several does not, a known limit stated above.)

- **Known limits, to be lifted in a later release:** a `waiting-owner` write that waited in a machine's outbox and arrives after its job ended is refused, and kept aside under `refused/` on that machine; these checks trust what the writer says about itself: a job that leaves out its id, or names another running job of its own agent, is not held to the later-answer check; an agent registered by the owner under the name `import` keeps that writer's exemptions; whether his words came after a job started is judged by the server's time in the console, but by signing time, with five seconds' grace, in the job's own view of its log.

An action he approves at the check before commands, asked by a job that is still running, waits for that job to end and
is then carried out in its session (`docs/GATE.md`), so two runs never act on one ticket at once.

## Limits

- An answer goes to the agent that last worked the ticket, which may not be the best one for what he now asks. He can
  name another in a chat.
- <!-- limit:away-runner-answer --> A job his Answer started whose agent's runner is away waits for that runner; until it takes the job, the ticket
  stays open and off his Waiting list, and nothing brings it back sooner. The sweep brings a ticket back only for a
  job that has ended while other work on the ticket was not moving. Known limit, to be lifted in a later release.
- <!-- limit:failed-claim-worker --> Who "last worked" a ticket counts a job that was claimed and failed before its model started: a call another
  writer queued on the ticket for agent B, failing at once, makes his next Answer go to B. Known limit, to be lifted
  in a later release.
- <!-- limit:already-sent --> On the main console, a Yes to a new question sent while the job of his previous Yes still runs can be answered
  "Already sent" before the new version is checked. Known limit, to be lifted in a later release.
- A ticket taken off a queued chat turn's binding stays among that turn's links (set when it was queued), so new work on
  the ticket waits for the turn, even while the turn's runner is away. Known limit, to be lifted in a later release.

- Binding covers tickets. An approval card is answered on the card itself, on the waiting page or in the agent's thread (`docs/GATE.md`), where it is already tied to the exact action.
- "Pending in this thread" means tickets the agent itself put in his hands. A ticket another writer made waiting is answered on the waiting page.
- The split uses a model, so it can miss a boundary. What it cannot do is invent an ask or silently drop words: both are checked by rule. He is told to correct the split by number.
- The lookup matches words, not meaning. It errs towards showing too much.
- Splitting runs for agents on the claude CLI. A codex agent gets the message whole. The tool chosen beside Send for one message does not change this: it is the agent's own tool that counts.
- Session transcripts are not searched (that is a later step, when use shows the need).
- The folder is a judgement from past sessions: a subject worked on in two folders, or never before on this machine, can land in the wrong one or in the agent's own. It is shown before or as the work starts, and corrected with the ticket number and the folder.
- The folder is chosen per machine: a folder that exists only on the other machine is not used.
