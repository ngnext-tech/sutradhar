# Runs that survive

Status: built 2026-12-04 (0.9.25, step 7 of the sequence in `docs/state/NOW.md`). Code: `sweep`, the claim, heartbeat and hold routes in `sutradhar_console/app.py`; `limit_minutes` and the resume path in `sutradhar_agent/adapters.py`; the job loop in `sutradhar_agent/runner.py`; migration `0007`. Tests: one in `tests/test_console.py`, one in `tests/test_sessions.py`.

## A run that is cut off carries on

When a run starts, the runner records at once which model session it is in. If the runner is restarted or the machine goes down half way, the job stops sending its heartbeat; after three minutes the console puts it back in the queue, marked as interrupted and still carrying its session. The next attempt on the same machine reopens that session and is told to look at what is already done and finish, instead of starting again. After three attempts the job is given up and the owner is told.

This holds for the claude CLI. A codex job that is cut off starts again from the beginning.

## The subscription's limit is a wait, not a failure

If a run ends because the CLI says the plan's limit was reached, the job is not failed. It goes back in the queue until the limit resets: the time the CLI names if it names one, otherwise 30 minutes, never more than eight days (a weekly limit of one model can be days away; until 0.9.59 a job was held at most six hours and tried again). The owner is told once per hold, not once per job, and the jobs start again by themselves. Since 0.9.60 the limit is read from what the CLI reports as data, not from its sentences (`sutradhar_agent/limits.py`): for claude its rate-limit record (which window, how full, when it resets) and its API error fields; for codex the usage windows its session file holds. Only when a CLI reports nothing usable are its words read, by one general rule. Every run also reports how full each window is, and a window at 90% or more is told to the owner once and shown at the top of every page (when more than two notices stand, plain warnings fold into one line that opens) before it runs out. The line at the top of the page has a "Try now" button: the held jobs of that tool may start at once, for when the owner has lifted the limit sooner; if it is not over, they are held again. A failure that repeats on one runner with the same message and is not a known limit is told to the owner once, not left to be found. Being told means three things since 0.9.56: a message in the thread of the face concerned and a notification on the owner's devices, both naming the tool, the runner and the time; a line across the top of every page of the console for as long as work waits for that tool (it is read from the held jobs, so it is there after a restart of the console too), with the number of jobs that wait; and the Talk page's own line for an agent whose work is held. When the tool has finished a run again and nothing waits for it, the owner is told that it is over. A held job records the tool and the runner (`held_cli`, `held_by` in its result).

## An account out of credits is not a window that resets (0.9.72)

Some accounts run on credits (a team workspace, prepaid use): when they run out, nothing comes back at a reset; someone must add credits. The runner tells this from the CLI's own words, never from the work's (since 0.9.84: claude's result only when its record says error, grok's error field and its own stream, codex's closing ERROR lines; a failing test that prints such words is the work's output). What is not guaranteed: a codex run that ends right after a command printed an "ERROR: ..." line, with no line of codex's own after it, is read as codex's. The words are these ("out of credits", "ask your workspace owner to refill", and since 0.9.84 a used-up prepaid balance: grok's "402 Payment Required ... usage balance exhausted", which was read as a limit that resets), holds the job until the owner presses "Try now" (at most eight days) instead of trying again every half hour, and the owner is told that the account needs a refill and that "Try now" starts the held work once it has one. Since 0.9.80 the picker also passes that tool over until a run on it succeeds or "Try now" is pressed, and a review held for it, whether its own run or an earlier one found the empty balance, moves to another tool at once (`docs/ROUTING.md`).

## A held job does not hold back other work (0.9.72)

Connected jobs wait for each other (below). A job held for a limit used to count as an older waiting job, so every job on the same ticket, thread or folder waited for that limit too, even one meant for another tool or agent. A held job no longer counts (`db/migrations/0016_held_jobs_do_not_block.sql`). A review waits only for another running review it is connected to, not for the job that asked for it (`db/migrations/0019_a_review_does_not_wait_for_its_asker.sql`, 0.9.84). Work for the same tool reaches the same limit and is held in turn. The cost: two messages in one thread can be answered out of order. If the first is held for a limit and the second arrives on another tool, or on the same tool once the limit has lifted before the held one is tried again, the second is answered first; the first then goes on in a session that already holds the second. An approved step that is held no longer stays ahead of the other jobs on its ticket.

## Another tool for one piece of work

Since 0.9.58 the owner can have one message, or one call, done with another model CLI than the agent's own: the "with" choice beside the Send button of an agent's thread, or `sut call AGENT "..." --tool codex`. The agent stays the same: its name, its rules, and what it is told of the thread so far. Only the CLI that does that piece of work changes, with the model the picker chooses for it by the work (`docs/ROUTING.md`), and only if the runner has an adapter for it and the check before commands is proven for it on that machine; otherwise the job fails and says why. Nothing is switched by itself: a tool that has reached its limit is waited for unless the owner picks another for a message. A session of one CLI is not carried on by another; the other tool starts from the thread's last messages. An agent that works read-only stays read-only on the other tool, whether the move is his choice for the message or a routing rule, in that tool's own read-only mode (codex `read-only`, claude `plan`), except for a step the owner approved, which runs once with write access on any tool (`docs/GATE.md`); a tool with none (Grok) is told in its instructions to read and report only. A message split into asks keeps the tool, model and effort chosen for it in every ask. Whether a message is split into asks goes by the agent's own tool, never by the one chosen for the message (0.9.81: choosing codex beside Send sent a message with two asks whole, and a read-only agent ran with no mode on the other tool).

Sutradhar's own small jobs (splitting a long message into asks, choosing the folder work starts in) are done with the CLI the owner named in `helper_tool` (`docs/SETTINGS.md`). Until one is named they are not done and a message goes to the agent whole.

## Carrying on with another tool in one tap

Since 0.9.61 the line at the top of the page for a tool at its limit has a button for each other tool ("Carry on with codex", "Carry on with grok"). One tap moves the held jobs of that tool and model to the other tool at once, and new work for it is done with the other tool as it comes, until the limit's reset; the agents stay the same. A review asks the tool carried on with first, at any tier (Grok included, which otherwise reviews only hard changes), unless that tool wrote the change or worked on its ticket: a review is never done by the tool that wrote what it reads. A line says that it is so, with a "Stop" button. Nothing is carried on without that tap. The choice is kept in the data folder (`state/carry-on.json`).

Sutradhar's own small jobs use the tools in `helper_tool` in the order given ("codex, grok"); the next is used only while the one before cannot answer.

## Grok as a runner tool

Since 0.9.61 a runner can start the grok CLI. Grok takes hooks from a trusted working folder; it did not load them from its own hooks folder nor from one run's settings overlay (both tried on 8 Dec 2026). So for each run Sutradhar writes the check before commands as a hook file in the run's working folder (`.grok/hooks/sutradhar-gate-<id>.json`), starts grok with `--trust` for that folder, and takes the file away when the run ends. Grok runs its tools in a long-lived leader process that does not see a run's environment, so the hook carries what the check needs in its own `env`. A check that cannot run stops the call (`failClosed`), and the check refuses an agent's edit of that file. While a run is going, the file is in that folder: a session the owner has open there is checked by it too, and in a git checkout it shows as an untracked file until the run ends. The check is proven on each machine before any work, as for the other CLIs. Grok reports no usage windows; its limits are read from its words by the general rule. A session of grok is not carried on after an interruption.

## A runner that has gone quiet

The console notes each time a runner asks for work. If a runner has not asked for ten minutes while jobs wait for it, the owner is told once, with how many jobs wait; the laptop being asleep is the usual cause. He is told again when it is back. Nothing is lost: the jobs stay queued. A ticket is not kept silent behind such a job: once it has waited ten minutes with no runner taking it, the outcome of work that already ended on that ticket brings the ticket back to his Waiting list (`docs/INTAKE.md`, section 5). A job his Answer started is cancelled, never taken later, if he closes its ticket meanwhile.

## More than one job at a time: only connected jobs wait (0.9.40, 2026-12-05)

Until 0.9.40 a runner was never handed a second job for an agent it was busy with, so everything sent to one agent stood in one line. On 5 Dec a second ask, the owner's next message and a later task waited up to thirty minutes behind one long task they had nothing to do with (`docs/ops/MISTAKES.md`).

Now a job waits only for a job it is connected to. Each job carries its links, set by the database when the job is queued (migration `0011`, column `jobs.links`):

| Link | What it connects |
|---|---|
| `ticket:T-0042` | jobs on one ticket; a short reply bound to a ticket, with that ticket's work |
| `thread:agent/NAME` | the chat messages of one thread, among themselves |
| `message:ID` | the asks split out of one message, in the order he wrote them |
| `routine:NAME` | one routine with its own earlier run |
| `session:ID` | approved steps carried out in the same stopped session |
| `folder:PATH` | work in one project folder, known when queued or added as the job starts; never the agent's own folder |

`claim_next` hands a job out only if no running job and no older waiting job shares a link with it. A review (`sut review`) is the one exception: it reads a fixed range of commits and writes only its verdict, so it waits only for another review it shares a link with, running or queued before it; otherwise the job that asked for it, and work queued after that job, would wait for the review while it waited for them (migration 0019). A job that shares none starts at once, in its own model session. Limits on how much runs: a runner's own number of jobs at once (`--parallel N` or `NG_NEXT_SUTRADHAR_PARALLEL`; the default is 2, and `deploy/install-laptop.ps1` starts its runner with 3), and two running jobs for one agent (`NG_NEXT_SUTRADHAR_PER_AGENT` on the console), so one agent cannot use a subscription's limit alone. A runner with every place taken still asks, at its poll interval, for one code review only (`claim_next` with the kind `codereview`, migration 0020): a builder waiting for the verdict on its change must not hold the only place its review could run in. So a runner may run one review beyond its number. A review counts only its agent's running reviews against the limit per agent, not its builds (migration 0025): the agent that reviews (the setting `code_reviewer`, `docs/REVIEW.md`) may be running builds that each wait for their review, at any limit of one or more, and the review is still handed out. Other work counts every running job of its agent, reviews included. What is not guaranteed: a review whose runner has every place taken and is already running one review beside them waits for a place, as any job does; and a review handed to a runner that is away waits for that runner. An approved step whose stopped job still runs is exempt from both rules (`docs/GATE.md`). Claims are taken one at a time, so two runners cannot be handed two connected jobs in the same instant.

What follows from running at once:

- An agent is told, at the start of each run, what else of its own is running or waiting (ticket and folder), so that it does not start it again and can say so when asked.
- Answers can arrive in any order. Each answer about a ticket shows the ticket's number in the thread, and the line under the thread names everything that is running.
- A waiting job is held by an older connected job that is waiting for a runner, even one that is away: order inside a ticket or a thread is kept over speed. An older job held for a subscription limit or for credits does not hold it (see "A held job does not hold back other work" above).

## Limits

- A ticket taken off a queued chat turn's binding stays among that turn's links (`jobs.links`, set when the turn was queued), so new work on it waits for the turn, even while the turn's runner is away. Known limit, to be lifted in 0.9.85.

- Carrying on depends on the session's transcript being on that machine. If it is gone, the job starts again.
- A job that was half way through an action outside the ledger (a file half written, a command half run) carries on from the model's memory of it. It is told to check before repeating; that is an instruction, not a guarantee. Outbound actions get a key against repeating in the outbound step.
- The limit is recognised from the CLI's words. A new wording would be treated as an ordinary failure until the pattern is added.
- Two jobs at once on one machine share that machine's files. Two agents told to change the same file at the same time are not kept apart.
- Two chat messages in one thread are treated as connected, so a second message waits for the first one's run to end, however long that is. A long task sent as a single message therefore still holds his next message back; asks split out of a message do not.
- Unconnected jobs of one agent can work in that agent's own folder at the same time.
