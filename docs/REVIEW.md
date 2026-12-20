# A second model reviews every release

Status: built in 0.9.75. Code:
- `sutradhar_agent/cli.py` (`sut review`, `review_request`);
- `sutradhar_console/app.py` (`choose_reviewer`, `tool_can_run`, `/api/reviews`, `review_blocks_closing`, the ticket page's line);
- `sutradhar_agent/runner.py` (`handle_codereview`, `read_verdict`);
- `db/migrations/0017_code_reviews.sql`, `db/migrations/0027_a_fix_check_reads_only_what_changed_since_the_last_review.sql`.

Tests: `tests/test_console.py` (`test_a_release_is_reviewed_by_a_second_model_and_fix_first_stops_an_agent_closing_it`, `test_the_review_reads_the_size_and_the_verdict_and_sed_only_reads`).

## Why

An author reviews the paths they thought of. On one day of releases, a second model reading each diff found about forty defects that the author's own review and a green test suite had passed, three of them privilege holes. Until 0.9.75 that review happened only when someone remembered to ask for it, by hand.

## How it works

1. **Asking:** `sut review T-0001 --repo PATH --range BASE..HEAD`.
   - It sends both ends of the change to the server: each commit's object and its committed files. Nothing else it
     sends is believed: the server works out what changed, whether the change is to documents only (Markdown and
     reStructuredText files, LICENSE and the like; `.txt`, such as `requirements.txt`, and code under `docs/` are code), how many lines it is outside documents (tests count: deleting an assertion is a change like any other),
     and the diff the reviewer reads (0.9.77).
   - A change to documents only, or no change at all, is not reviewed, and the ticket says why.
   - Mode changes, links and submodules show in the diff with their old and new values; any of them, or a binary
     file, makes a full review, never a one-question one, and never "documents only", whatever the path is called.
   - The diff the reviewer reads begins with every path the change touches and whether it was added, deleted or
     changed. A change whose diff is larger than 5 MB (in bytes, the list of paths counted too) is refused, never cut: review it in smaller ranges.
   - Beside the tree after the change (`code/`), the review's folder holds every changed path as it was before
     (`before/`). A file that is not valid UTF-8, or has a null anywhere, is binary: it shows in the diff by its size
     and the SHA-1 of each version, never as text with replaced bytes; the reviewer compares its two versions and is told to
     say fix first for one it cannot judge. An executable file is never documents and never a small change.
   - A review starts at an **accepted commit**: one a full review already said ship for (a fix-check's ship accepts nothing), or a baseline set in Settings
     (`review_baselines`). The diff from an accepted tree to the head shows everything new, whatever happened between,
     so nothing can slip in below a base the caller picks. Nothing else is accepted: before an installation's first
     ship, the owner names in `review_baselines` the commit he trusts (the one running, say), and until then every
     review is refused with that reason. A review that said "fix first" accepts nothing. The ticket line names the range read.
   - A submodule's own files are not in the review. If a submodule moved to a commit that is not itself accepted
     (a ship for it where it lives, or a baseline), the review cannot say ship.
   - Run it again after fixing: that is the second pass, and the reviewer is told what the first pass found.
   - **A pass after a fix first reads only what changed since (0.9.87).** Every pass used to read the whole change
     from the accepted base, so each pass found new rare cases in code the earlier passes had read, and one release
     took more than eighteen passes. Now the pass after a fix first is a **fix-check**:
     - `sut review` asks the console where the ticket's last finished review from that base stopped. When that review
       said fix first, it sends the commit it read (`since`) as a third end, bound like the other two: its commit
       object must hash to it and its files to its tree. The console refuses any other commit as `since`, and a
       `since` with nothing changed after it.
     - The reviewer reads `changes.diff`, the diff from `since` to the new head, with `before/` holding each path it
       touches as it was at `since`, and `whole.diff`, the whole change from the base, for reference. It says, finding
       by finding, whether each earlier finding is closed and how it checked; a finding still open is a finding of
       this pass. Then it reviews what the fixes change and what they break around them.
     - The tier is the whole change's: a fix-check of a hard change is still read at tier 3. Whether it gets one
       question or the whole list is decided by the size of what changed since.
     - A fix-check that says fix first is followed by another fix-check from its head. One that says ship accepts
       nothing and closes nothing: the next `sut review` reads the **whole range** from the base, once, at the end,
       at the tier of a first pass, and is told every earlier finding. Only that full review's ship accepts the
       commit and lets the ticket close (step 6).
     - The diff from `since` is what differs from the tree the last review read, whatever the history between: a
       rebase or an amend is read the same way. If the commit `since` names is not in the repository any more,
       `sut review` says so and reads the whole range. `sut review --full` reads the whole range on any pass.
2. **Choosing the reviewer** (setting `review_with`, default `auto`). Since 0.9.80 every step below takes the catalog model of its tool that fits the review's tier (since 0.9.86 the one the catalog names for the review's kind of work first, never by price), and the reviewing agent's own model first if it fits; a hard change (a gate, keys, settings, migrations, the review gate itself, or in another repository a name with keys, secrets, credentials, billing or payments as one of its words) is tier 3 at any size and gets the whole list, never one question; a fix-check (since 0.9.87, the pass after a fix first that reads only what changed since; before, every later pass) is tier 2 for an ordinary change, so a tier 2 model reads it and Grok is not asked for it; a hard change stays tier 3 and gets the whole list on every pass; the full review at the end is read at a first pass's tier; Grok reviews only hard changes unless the owner carries another tool on with it; a tool out of credits is passed over; a tool the catalog knows is never run on its bare default, a fresh session included (`docs/ROUTING.md`). In this order:
   1. **another tool** that can run now, and that did no work on the ticket itself (its runs say which tools did; reviews do not count; since 0.9.96 the runs of work the chief handed on for the ticket, and of a chat reply of the owner's bound to it, count as its runs, so the tool a helper wrote the change with is left out without anyone naming it): it has run on this installation in the last 30 days (so it is installed and signed in), the record of what each tool can do does not have it out of credits, broken or at a limit (`docs/ROUTING.md`, section 6), it is not held for a limit, and has no usage window at 90% or more. The reviewing agent's own tool comes first;
   2. else **another model of the same tool**, never one that ran the ticket's work nor the one the caller names (`--author-model`), and only when the writers are known: the author's model, or every model the ticket's runs name (a change written on Claude Opus is reviewed on Claude Sonnet; one written on Opus and Sonnet, on a third model). The ticket's own runs say which model wrote it; the caller's word can only add a model to those left out, never replace one;
   3. else **the same model in a fresh session**. It knows nothing of how the change was made and is told the author believes it works. It is asked one narrow question first in each pass (does it do what it says in every case, then what can someone do with it that they should not), and then, unless the change is small, gets the whole list like any other review. Its checklist is also the reviewed repository's `docs/ops/MISTAKES.md`.

   If every choice is at or near its limit, the review waits, says until when and why, and starts by itself; it never runs an allowance out. When `review_with` pins a tool that has no model for the review's tier on this machine, its strongest weaker model reviews and the review line says so; with no allowed model of it at all, the review waits and its line says to set `review_with` to `auto` or change `model_never`. A pinned tool that did some of the work keeps step 2's rule: a model of it that wrote none of the change first, a writer's model only as a fresh session after those (0.9.81: pinned to Claude, a change written on Opus and Sonnet was reviewed by Sonnet).

   The setting may name one tool to fix the choice. It has no "off".
3. **Running it:**
   - The review runs on the server under the agent named by `code_reviewer`, in a folder of its own.
   - The reviewer is told never to delete anything and to try things only in a folder of its own inside the review's folder, so a review does not stop to ask the owner.
   - It is read-only by the tool's own means: Codex in its read-only sandbox, Claude in plan mode. Grok has none, so it is told not to change files.
   - A change smaller than `review_small_lines` (40 lines outside documents; tests count) gets one question, unless it is a hard change (`docs/ROUTING.md`), which always gets the whole list.
   - Every review also checks the documents (0.9.78): the reviewer names each document that describes what the change touches and says whether it is still true and whole. A false document, or a behaviour a stranger needs that no document states, is a finding, so it stops a ship like a bug.
4. **The verdict** is the review's last line, `verdict: ship` or `verdict: fix first`, read by rule. A review that ends without one counts as "fix first".
   - **Each finding is marked (1.0.8):** `[must fix]` (it goes wrong on a way people really use, loses or damages what someone made, opens a security hole or lets through what a guard says it stops, or is a document that leads its reader to do harm; and this change brings it or makes it worse, or it is too grave to wait) or `[can wait]` (everything else). The marks decide (`review.judge`): one finding that must be fixed is a fix first whatever the last line says; a review whose findings can all wait is a ship, though it end with fix first from habit; a fix first with nothing marked, or with a numbered item that carries no mark, stays one. A ship may carry findings that can wait. Only the reviewer marks; nothing the author of the change says alters a mark.
5. **On the ticket:**
   - one line at the top of its page names how the review was done, for example "Reviewed by codex gpt-6.2-sol (another tool). Second pass after fixes. Ship. 2 runs, 1,300,000 tokens.";
   - each pass and its findings sit behind that line, each saying whether it was a full review or a fix-check and which commits it read;
   - the same line and findings are a note in the ticket's log (the first 20,000 characters there; the whole answer is kept with the review);
   - one review of a ticket runs at a time, and one from a given base: a review asked while another of the ticket, or of any ticket from the same base, waits or runs is refused with the ticket it waits on, so each pass is told every finding before it and no ship clears a rejection it never saw (0.9.87). Ask again when that one has ended.
6. **The gate:** an agent cannot set the ticket to done while its last review says "fix first", has not finished, or failed, nor while its last review is a fix-check: only a full review's ship answers a fix first, accepts a commit, or lets the ticket close (0.9.87). On its own ticket a fix first stands until a review from the same base, finished later, says ship (0.9.78). On every other ticket (0.9.79) a review of that same commit is given its findings, and the commit is not an accepted base until a later ship of it from that base; a review of another commit from that base is shown them for context only (not as a second pass), until any later ship from the base answers them or their ticket is done or dropped; a first pass is told they are another commit's and not to be checked as fixed. Another ticket may still close on its own review's ship of the commit, since that review read the findings; the commit then stays unaccepted as a base until a ship of it from the base that rejected it. The later ship read the whole change since the base, whatever survived of the rejected commit included, so an amended or squashed fix clears it; a ship from another base clears nothing. The closing must still name the commit the ship read, so a rejected commit set aside is not what ships from that ticket, and on any other it is still rejected. Verdicts count in the order they finished, not the order they were asked, and any review still waiting or running blocks. The ticket line and the second pass read them the same way. Once it says "ship", the closing must name the commit that was reviewed: if the code changed since, a new review is asked for. A review of documents only never clears an earlier verdict. The refusal says which. The owner's own closing is never refused for a review; since 0.9.88 his closing as done is refused while the ticket has a stage not done (`docs/PROOF.md`).
7. **The tree is the commit:** `sut review` sends the commit's committed files, byte for byte, as a tar made from the blobs themselves (not `git archive`, which applies the repository's `.gitattributes`), its submodules' commit ids, and the commit object (`git cat-file commit`). The console hashes the commit object as git does and requires that hash to be the commit the review names; it then hashes the files of the archive as git hashes a tree, and requires that to be the tree the commit object names (`sutradhar_agent/gittree.py`). Files of any other commit, or harmless files under a rejected commit's name, are refused. The ticket's runs say who wrote it; with none on record, see Limits. A review waiting for a limit holds back no other work (migration 0018), and a review does not wait for running work on its ticket, so a job can ask for the review of its own change and wait for it (migration 0019, 0.9.84; before, each waited for the other); it still waits for another running review on the ticket, and other work waits for it, and a review is recorded as a run like any other, so its tool keeps counting as one that runs here.
8. **Who can report:** only the runner that holds the review's job can report its result, once. The verdict is read from the review's own text by the console. Only `sut review` queues a review, and only with files the console itself keeps.
9. **Asked again as it starts:** who can do a review is decided again when it starts, from the tool and model that wrote the change, because a tool may have reached its limit while the review waited. Every review reports how full the tool's windows are.

## What happens by itself (1.0.8)

A verdict used to lie on the ticket until someone read it. The owner closed finished releases by hand because a review had said fix first about things that could wait, and an agent's change lay for hours because its verdict came after the agent's run had ended. Now the console moves the work on (`go_on_from_review`), when a review reports and when a job on the ticket ends:

- **What can wait** is kept on one ticket beside the work ("Can wait, from the review of ..."), which the agents hold, each finding once. It holds nothing: with no finding that must be fixed the review says ship, and the ticket closes as it would have.
- **What must be fixed** goes back to the agent that asked for the review, with those findings alone, the commit, the base and the folder: fix each with a test, commit, ask for the next review, end. Nothing is pushed or released by that. Up to `fix_tries` times (2).
- **A fix-check that says ship** starts the asking of the full review; **a full review that says ship** starts the ticket's next step. Each once for a verdict.
- **The run that asked is still going:** nothing is started beside it. It reads the verdict itself, and the console acts only when it has ended.
- **A review asked for by hand,** from a person's own session, starts nothing: that session acts on it, and a second writer on the same files would spoil both. `sut review` says from which run it was asked; the console checks that the run is that agent's and is going.

**The owner is asked only when the agents are stuck:** the tries did not settle it, or the agent said so with `sut stuck T-0001 "why"` (a finding it believes wrong, or a fix that would change what he asked for; only the agent that asked for the review, one that was given its fixes, or the chief can say it, and he is asked when the run that said it has ended). The tries are counted from his own last choice, read from his signed event: no field an agent can set alters the count. The ticket comes to him with what is wrong, each finding by its first sentence, which the reviewer writes for a person who does not write code, and the choices as buttons:

- **Fix it:** the same agent again, and the tries begin anew.
- **Fix it with another model:** the same work by a tool or model that wrote none of it, chosen as a reviewer is.
- **Accept it as it is:** the findings go to the ticket of what can wait. A release that runs is closed; any other goes on. His acceptance clears the closing gate for that one commit, and is read from his own signed event: a field an agent sets proves nothing. It makes the commit no base for later reviews.
- **Go back to the previous version,** only for a commit this console runs: the agents switch back with the release's own scripts, and each switch asks him as any switch does. Nobody is sent to fix the commit he left, unless he chooses so later; a review of a later commit counts again. An agent that cannot switch back says so with `sut stuck`, and he gets the choices again when its run has ended (1.0.11).

The card takes the place of the ticket's next step while it waits; any choice but going back puts the step back, and it is what a later ship starts (1.0.10). The card stays on his list until he answers it, also when the release it is about runs everywhere (1.0.11). Only a card the console itself put there last counts: one put back by its fields is not shown as a choice of his (1.1.0). While it stands an agent can add a note to the ticket and change nothing on it. Anything typed with a choice goes along with it. A choice from a page that is out of date is refused.

## Choosing it in Settings

Settings → Review:
- "Who reviews a release": Sutradhar picks, or Claude, Codex or Grok;
- the size under which a change gets one question;
- the agent a review runs under;
- how often the agents try before the owner is asked.

A sentence under the heading says what Sutradhar would pick right now.

## Limits

- The binding uses SHA-1 commits, git's default. A repository in SHA-256 mode is refused until the code follows.
- A tar that a commit could not have made is refused with its reason: a path written twice, a file where a folder is, a path that leaves the tree, a hard link or a device, or more than 500 MB or 200,000 entries. A link that points outside the tree is hashed as git stores it and left out of the review's folder, which lists it.
- The gate knows the commit that was reviewed, not what is deployed. A closing that names the reviewed commit while something else was deployed is caught only by the deploy checks.
- A review runs on the server: the agent named by `code_reviewer` must have its runner there.
- A review counts only its agent's running reviews against the limit per agent (migration 0025), so that agent's own builds waiting for their reviews never hold it back. It still waits for a place on a runner whose places are all taken and that already runs one review beside them, and for a runner that is away (`docs/SURVIVE.md`).
- Usage windows are known from what runners reported; the record keeps them over a console restart (migration 0026). A tool no run has reported counts as free.
- A reviewer cannot always judge a binary file; it is told to say fix first then, and the owner's own closing decides.
- Who wrote a change is known from the ticket's runs. With none on record, the author is the caller's word: the tool named with `--author-cli` and the asking agent's own are both taken as possible authors, `auto` passes over both, and a tool Settings names reviews as a fresh session if it is one of them. Any other tool is labelled "another tool than the one named", never as a fact, and gets the fresh-session question too. A caller that is not an agent and names no tool is refused until it names one.
- A rejection follows the commit id, not the change: the same change cherry-picked or rebased under a new id is a new commit, reviewed without the earlier findings.
- The reviewer can be wrong. Each finding must name a concrete failing case so it can be checked, and the author writes a test that fails without the fix.
- The reviewer can mark wrongly: a grave finding marked `[can wait]` ships. It is on its ticket, in the reviewer's words, and not lost; nothing else reads the mark over.
- A review asked for before 1.0.8, or by hand, is not moved on by itself.
- The standby page shows such a card's words without its buttons: each choice acts on the server, so it waits until the server is back. What he types there is taken as a plain answer.

**A failed review reaches him past an agent's own question** (1.3.3). The card of a review was put on a ticket only while the ticket stood with the agents. When an agent had put a question of its own in the owner's hands first, the card was not placed: he answered the question and never saw that the review said fix first. The card now takes the question's place and carries it as its last paragraph.
