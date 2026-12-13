# What stands behind "done"

Status: built 2026-12-04 (0.9.24, step 5 of the sequence in `docs/state/NOW.md`). Code: `sutradhar_console/proof.py`, and the event route in `sutradhar_console/app.py`. Tests: `tests/test_proof.py`, one in `tests/test_console.py`.

Before this, a ticket could be closed with any sentence as its evidence, and what an agent prepared to go out to other people reached the owner unread by anyone else. An outside review named both.

## When an agent closes a ticket

Each new piece of evidence is looked at by rule, with no model, before the closing is stored:

| In the evidence | What is done | If it fails |
|---|---|---|
| a web address | fetched; it must answer (a page behind a sign-in counts as there; so does an address that answers 405, there and taking another method, such as a form that takes a POST, since 0.9.84) | the closing is refused |
| a path that exists on the server | confirmed | (a path not found may be on another machine: left unchecked) |
| a commit id beside a repository path that is on the server | must be in that repository | refused |
| a ticket id | must exist | refused |
| anything else: a sentence, a log read elsewhere | cannot be checked by rule | accepted, marked as taken on the closer's word |

- The console writes one note on the ticket saying what was confirmed and what was taken on the closer's word.
- **If nothing could be confirmed by rule, a fresh reader is started:** one run of the reviewer with no context of the work, told to check the claim by its own means, read-only, and to reopen the ticket if it does not hold. Its note begins "Review by a fresh reader:".
- The owner's own closing is not checked against evidence: his word closes a ticket. One check holds even for him: a ticket with stages is closed as done only when every stage is done (0.9.88); he can drop it instead.

## When an agent puts something outbound in the owner's hands

If the ask is about something that would go out to other people (a post, a mail, a reply, a newsletter; matched on plain words in the title, the next step and the note), the same fresh reader is started. It reads the ticket and the draft against the rules of the area and adds one note: pass, or each thing to fix and where. It does not rewrite and it does not hold the ticket back: the owner sees the ask and, a few minutes later, the reader's note beside it.

The console's own return of a ticket to the owner, when a job ended and left it open without saying where it stands (`docs/INTAKE.md`, section 5), runs the same check. It reads the agent's answer as the runner put it on the ticket, not the shorter copy kept on the job, within the limits below; when that note could not be written even after three tries, the whole answer the runner kept on the job instead (`unnoted`), else the answer as the job said it in its own thread. Work the chief handed on for a ticket is read the same way (0.9.89): its runner puts the whole answer on the ticket the work was handed for, so a draft that follows 1,500 characters of background is on the ticket and is read, also when the chief's turn after it said nothing more than "Noted."; a runner older than 0.9.89 writes no such note, and the answer is then read whole from the job's thread, with the first 1,500 characters and the word that it is cut on the ticket. When other jobs on the same ticket ended while work on it was still going, their answers are read with it, so a draft one job wrote is not missed because another ended last. A job that put its ticket in his hands itself, perhaps in neutral words, has its final answer read the same way when it ends, so a draft given only there is not missed; once, and not when a fresh reader was already asked for that ticket since the job began. When a job's outcome decides the ticket (it moved its status), the answers held for it from jobs that ended while that work was going are read with it, and put on the ticket when it does not hold them.

## Limits

- "Answers" is not "is right": a page that loads can still be the wrong page. The check catches claims that are plainly false, not subtle ones.
- A file's existence is checked, not its content.
- The fresh reader is a model and can be wrong. It is one more pair of eyes, not a proof.
- Each fresh reading is a model run. `sut usage` shows them under the reviewer.
- Tickets closed before this was built were not re-examined.
- <!-- limit:long-answer-in-part --> The outbound check reads what reached the console. When a runner's final note of a long answer waits in its outbox (no network), the console reads only the first 1,500 characters and does not read the note again when it arrives; when all three tries to write the note failed, it reads the whole answer but puts only its first 1,500 characters on the ticket for the fresh reader, and nothing when the agent had moved the ticket's status. Known limit, to be lifted in a later release (`docs/INTAKE.md`, section 5).
