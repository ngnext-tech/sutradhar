# Threads with an agent

Status: built in 0.9.66. Code: `sutradhar_console/app.py` (pages and the `/api/threads/state` API), `sutradhar_agent/runner.py` (`take_notes`, `why_not_continued`, `keep_thread`), `db/migrations/0013_threads.sql`. Tests: `tests/test_console.py` (`test_a_thread_keeps_its_notes_continues_its_session_and_says_when_it_cannot`, `test_the_thread_notes_are_taken_out_of_the_answer`).

## Why

Until 0.9.66 each message to an agent was one job, one fresh model session that saw the last twelve messages of the chat as text. An agent answered the message in front of it but did not hold the conversation the way a long session in a CLI does, and the owner had one chat per agent.

## What a thread is

A conversation with one agent. Every agent has its first thread (`agent/<name>`); the owner opens more with "New thread" on the agent's page (`agent/<name>/<8 hex>`). Each thread has, in the `threads` table:

- **notes**: what the thread is for, what was decided, what is done, what is open, the next step. The agent writes them at the end of every answer, between a line `<thread-notes>` and a line `</thread-notes>`; the runner takes them out of the answer before the owner sees it and records them. They replace the notes kept so far. The owner can read them on the thread's page under "Thread notes".
- **the session** it last ran in: the CLI's session id, the CLI, the runner and the folder.

## A turn

When a message of the owner's in a thread is handled, the runner asks the console for the thread's notes and session, then:

1. **Continues the session** when it can: same CLI, same runner, the session's transcript still on this machine, and the owner did not name another folder. The agent is given only what he said now and a line to keep the notes. It has the whole conversation, as in a long session. Only `claude` sessions are continued in 0.9.66.
2. **Starts a new session from the notes** otherwise: the agent's profile and rules as for any job, the thread's notes, the last messages as text, and the ask. When this happens because the thread moved (another machine, another tool, another folder, a session that is gone), the console writes one line in the thread saying so and why. A tool whose sessions are not continued yet (`codex`, `grok`) starts from the notes every turn, without that line.

A session that fails to continue (an error that is not a usage limit) is forgotten, so the next turn starts from the notes rather than failing again.

This is how a person carries work from one assistant to another with a state file: the notes are the thread's memory, and a session is a faster way to the same place.

## Limits

- Only `claude` sessions are continued. `codex` and `grok` threads start from the notes on every turn.
- The notes are only as good as the agent writes them. A turn whose answer has no notes keeps the notes from before, and the runner's log says so.
- An agent's approval requests stand in its first thread only.
- A message that holds several asks is split into one ticket per ask (`docs/INTAKE.md`) only in an agent's first thread, its inbox. In a thread the owner opened, every message is the next turn of one conversation (0.9.67; in 0.9.66 a one-line message in a new thread was split into two tickets).
- Threads cannot be renamed, closed or deleted from the console yet; a thread's title is how the owner's first message in it begins.
