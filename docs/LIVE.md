# Speaking to work that is going on

Status: built in 1.4.1. Off until the owner turns it on, for each machine (`live_runs`, `docs/SETTINGS.md`). Claude only, on a Linux runner. Code:
- `sutradhar_agent/live.py`: the one place that drives a CLI through its streaming input;
- `sutradhar_console/hearing.py`: the one owner of what became of the owner's words;
- migration `0038` (`message_runs`, `run_steps`).

Tests: `tests/test_live.py`.

## What the owner sees

He writes in the thread as always. When a live run is at work there, the line under the thread says so: "It reads your message when its current step ends, or read it now", then "It has read your message". The answer to his words is in the run's own answer. The steps of the run stand under it on the Activity page while it works and for fourteen days: the tool and a few words, never a command, an address or a prompt, since those can hold a secret.

**What became of what I asked** (`/asked`) lists every message he wrote to an agent in the last seven days and where it stands: waits on him, being worked on, waits for its turn, answered, failed, its machine went quiet, or nothing happened with it. It is read from the records of the work, not from what an agent says of itself. "Answered" is never called checked.

## How a message is never lost

Each message is saved with a job of its own (`docs/THREADS.md`). While a live run of the same thread works, the message is *also* given to it. Its own job is taken away only when the run ends and says what became of it:

| The run says | Then |
|---|---|
| done, or needs you | The message is answered: its own job is taken away |
| not mine | It has its own turn, next |
| nothing | It has its own turn, next, and that run is told that it may have been done already |
| The run dies | The same, and in that turn no kind of step is let through by a "never ask" rule |

Being read is not being done. A message counts as read only when the tool has put it into its conversation (the claude CLI repeats it back).

What is not given to a live run: a message for another tool or model, his answer to a ticket or a card, and, where questions are only answered (`questions_answer_first`), a question. Each has a turn of its own.

## The brake

Typing does not stop the next step from starting. So from the moment his message is saved until the run has read it, no step the check before commands asks about goes through ("NOT NOW"). A step he approved is asked again when he has written anything in that conversation since his yes, whoever was given his words: what he allowed then may not be what he wants now. This holds for a step that is running on his yes as well: he can still write "wait". An ordinary file edit is not held.

## An agent passes his message on

He speaks to one agent; the work may be done by another. The agent he speaks to is told which live runs work for the conversation, and gives them his message as he wrote it: `sut pass-on JOB`. Only his own message, only the one the agent was just given, and only to work begun in the same conversation.

## Stop, and read it now

"Read it now" interrupts the running command through the CLI's own way; the run goes on from his words. **An interrupt is not a stop.** Tried on 26 Dec 2026 on Linux, five times of five: a program the command had put in the background ran on after the interrupt, after the end of the run and after the end of its whole process group. So Stop, for every kind of run, also ends every process that carries the run's id in its environment; five times of five nothing was left. When something is still there after that, the job says so.

## What was tried before it was built (26 Dec 2026, claude 2.1.358, Linux)

| | Times | Result |
|---|---|---|
| Words sent while a command ran were taken in and followed | 5 | 5 |
| The check stopped a forbidden command in this mode | 5 | 5 |
| A risky step due before the words were read was held, and done as corrected after | 5 | 5 |
| An interrupt ended the running command itself | 5 | 5 |
| An interrupt ended everything the command had started | 5 | 0 |
| Ending by the run's id ended everything | 5 | 5 |

The check is proven for this way apart from the one-shot way, for each version and every day (`gate-proof-claude-live.json`). Where it is not proven, the run is started the one-shot way and his words are the next turn.

## Limits

- Codex and Grok are not live: Codex says only that it received words, not that it read them, and Grok was not tried. Not on Windows.
- A model can read his words and not follow them, or say "done" of something that is not. The words of the run are shown as its words.
- A run's process that clears its own environment is not found by Stop. What a run started on another machine is not ended.
- A message sent in the moment a run is closing is asked for once more before it ends; one after that is the next turn.
- If the console is away while he writes, he cannot write: nothing is given late.
