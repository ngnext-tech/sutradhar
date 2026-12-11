# A question is answered first

Status: built in 0.9.78. Code:
- `sutradhar_agent/questions.py` (`asks`, `READ_ONLY`, `NOTE`);
- `sutradhar_console/app.py` (the Talk page marks the job `answer_only`);
- `sutradhar_agent/runner.py` (`handle`: the tool's read-only mode; `build_prompt`: the note).

Setting: `questions_answer_first` (`yes` by default; `docs/SETTINGS.md`).

Tests: `tests/test_console.py` (`test_a_question_of_the_owners_is_answered_read_only`).

## Why

An owner who asks a question wants an answer, not an action. "Is the deploy done? If so ship it" asks first; an
agent that ships on it has acted on a guess about the answer it never gave. The rule the owner set: a message with a
"?" is answered, the agent stops, and it acts only on his next message that means go.

## How it works

1. **The mark.** When the owner sends a message to an agent, the console looks for a "?" outside fenced code
   blocks, as his rule says ("except code blocks"). If there is one, the job is marked `answer_only`. A block hides
   its lines only when its fence starts at the very beginning of a line and the block ends at the first closing fence Markdown
   accepts (up to three spaces, the same character, at least as long): such a block is always top-level. A fence inside a list or quote, or an unclosed one,
   hides nothing. Inline code hides nothing: a "?" in `ls?` makes a question too. Five review passes found Markdown forms
   that let inline code hide a real question; reading only blocks ends that, and the error left is answering what
   was meant as a command.
2. **The run.** The runner starts the tool in its own read-only mode where it has one: Claude in plan mode, Codex in
   its read-only sandbox. Grok has none: it is only told. The agent is told to answer and stop, and that reading and
   looking things up to build the answer is fine. A question is not split into tickets.
3. **The go.** The owner's next message without a "?" is a job like any other. Whether it means go ("go", "proceed",
   a reply that tells the work, "okay, now that it is clear, proceed") is the agent's judgment; if it cannot tell, it
   asks one short question. A go covers what was proposed or what the reply says, nothing wider. One exception: a message that only says approved ("approved", "it's approved"), sent while a request of that agent waits for his approval, is not a job: the console answers it with the link to the card, because the step it would approve runs only from the card (`docs/GATE.md`). A step approved there runs with write access, on the model the question ran on.

## Limits

- The check reads the owner's own messages; it is not a parser of all of Markdown. It leans to answering: a block
  hides a "?" only when its fence starts a line, no line outside the blocks starts with "<", and Markdown's first closing
  fence ends it; inline code hides nothing; line endings are read alike. A message crafted to look like a closed
  block in some other way (inside an HTML block of another kind, a link reference, a raw HTML comment) can still hide
  a "?". Such cases are this limit, not new holes: they are ticketed. A message with a line outside its blocks that
  starts with "<" has no code blocks at all for this check, since HTML can hold a fence as text; HTML inside a
  block is code like the rest of it. There is no second check for a
  Sutradhar job: an owner's own Claude Code session may run a hook of his, but it steps aside inside a job.

- Grok has no read-only mode: for it the rule is only words in the prompt.
- Only the owner's own words are marked: a message he sends on the Talk page, and an answer he gives on a ticket
  (Answer) that starts work. A job started from such an answer that has a "?" answers and stops: it changes
  nothing, and no `TO <agent>:` line in its answer is sent on. Work an agent hands another (`sut call`), routines
  and reviews are not questions of his.
- The mark is per message: a later message with a "?" is answered only, even if it also says go.
