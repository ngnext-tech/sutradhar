# Which model does the work

Status: built in 0.9.80; 0.9.81 closed its edges (another tool's model, split messages, approved steps); 0.9.97 added the maker chosen by what the work needs (section 8; built beside 0.9.89). Code:
- `sutradhar_agent/routing.py` (the catalog, tiers, `pick`, the owner's rules, what this machine offers; `needs_of`, `choose_maker`, `statement_of` for section 8);
- `sutradhar_agent/models.json` (the catalog shipped with the code);
- `sutradhar_agent/modelwatch.py` and `tools/model-watch.py` (the model watch, its local half, run as often as `model_catalog_every` says);
- `sutradhar_agent/runner.py` (`route_job`, `job_needs`, `makers_now`);
- `sutradhar_console/app.py` (`choose_reviewer`, `tool_can_run`, `came_back`, the test-call routes);
- `sutradhar_console/availability.py` (the record of whether each tool can run now, `tool_state`);
- `sutradhar_agent/adapters.py` (effort to each CLI).

Settings: `model_never`, `fast_when`, `maker_by_need`, `makers_on` (`docs/SETTINGS.md`); an agent profile may name `model` and `effort`.

Tests: `tests/test_routing.py` (for section 8: `test_every_capability_the_shipped_catalog_records_has_its_makers_statement`, `test_the_needs_of_a_job_are_read_from_its_attachments_its_lane_and_its_words`, `test_maker_then_model_then_effort_by_what_the_work_needs_and_his_word_still_comes_first`, `test_the_runner_moves_work_only_to_a_maker_on_record_as_able_to_run_here_and_in_window`); in `tests/test_console.py`, `test_a_tool_out_of_credits_is_passed_over_until_a_run_on_it_succeeds` and `test_the_review_chooser_stops_at_high_and_reads_his_rule_for_reviews_as_a_ceiling`.

## Why

- **A fixed model per agent overpays.** Every piece of work ran on the model its agent named, small or large. A three-line review and a security gate were read by the same, dearest model, at the tool's default effort.
- **The makers change their models every few weeks.** New models appear, old ones retire, and prices move. A model named in code is soon the wrong one.

## How it works

1. **A tier from the work.** The console and the runner give each piece of work a tier, from facts they hold:

   | Tier | Work |
   |---|---|
   | 0, light | splitting a message, notes, summaries, re-running checks |
   | 1, routine | a question answered read-only, a review of a small change that touches no gate, routines |
   | 2, standard | writing code, a normal review |
   | 3, hard | a change to the check before commands, keys and signing, settings, migrations or the review gate itself; planning (the chief) |

   A change is tier 3 at any size when it touches a hard path: this tool's own code at any depth (the console, the runner, the review, the command check, signing, the database layer, session sync, the search loader), its migrations, its model catalog, its scripts and its install and deploy scripts. This tool is itself a gate, so any change to its code is read in full by a strong model; its pages (templates), styles and browser scripts, documents and tests are judged by size. In any repository, `db/migrations/`, `tools/`, `bin/` and `deploy/` are hard, because they run with power wherever they live, and so is a path with keys, secrets, credentials, billing or payments as a word of any of its names (`src/payments/`, `src/api_keys.go`, `internal/store_secrets.py`, `pkg/paymentService.go`, `src/DBCredentials.go`). A name is split into words as a reader splits it: at every mark that is not a letter or digit, where a capital follows a small letter, where an acronym meets a word (`DB` and `Credentials`), and between letters and digits. Two words that make an ordinary word together are that word: `PayLoad` is a payload, `HotKey` a hotkey (`sensitive_name` in `sutradhar_agent/routing.py`). A hard change never gets the one-question review, on any pass.

   Sutradhar's own small jobs (splitting a message, choosing a folder) run on the helper tool's tier 0 model, at the effort its makers give light work (Luna at high, Haiku at low, as the shipped catalog has them), else low; a test call that asks whether a tool can run is always at low effort; a tool with no tier 0 model on this machine (Grok today) uses its model of the lowest tier the catalog gives it.

   The work also gets a kind, from the same facts (`work_for`): `light`, `question`, `routine`, `code`, `plan` (the chief), `review`, `release_review` (a hard change) and `fix_check` (the pass after a fix first, which since 0.9.87 reads only what changed since the last review and checks that its findings are closed, `docs/REVIEW.md`). A fix-check of an ordinary change is tier 2: it is not the release read again at the top tier. A fix-check of a hard change stays tier 3, since the tier is the whole change's; it is still a fix-check, read at the effort the catalog gives that work, not raised. The full review at the end reads the whole range again and gets a first pass's tier and work (`review` or `release_review`).

2. **The model its makers name for the work, inside the tier.** The catalog (`models.json`) lists each tool's models: the tiers and roles they fit, their efforts and when they retire. A row may also say, from the makers' own pages (model cards, documentation, release posts, each with its link), the effort they recommend for each kind of work (`effort_by_work`, which the picker reads) and, for people, what the model is good at (`good_at`, which no code reads). The catalog shipped with the code has both for the models it offers where the makers give them (0.9.87), as an installation's own catalog, kept by its model watch, does; where a row names no work, the reason reads "the catalog's ... model". Inside a tier, the model of the tool whose makers name this kind of work, that this machine's CLI offers and that can run now, does it, at the effort they give for it; with none named, the catalog's first model for the tier, at the tier's effort. Price plays no part (the owner's word of 12 Dec 2026): the catalog keeps the makers' prices only to say how fast a model uses a window. A usage window is a limit on when a model runs, never a reason to pick another. An installation keeps its own catalog in its data folder; the model watch routine checks it against the makers' pages every `model_catalog_every` days (weekly by default).
   - When a tier has no model on this machine, the nearest tier that has one is used (stronger first); a review only ever moves to a stronger tier.
   - A tool the catalog knows is never run on its bare default: if every model it lists is excluded, the work is refused with the reason (name a model, or change the never list), and a review passes that tool over; a fresh review session too is only ever on a model the catalog allows.
   - A retired model is never picked.
   - Nor is one the catalog marks `never`, or one on the owner's `model_never` list.
   - For a review, the other tool's model named for the review's kind of work (else its first fit), with the reviewing agent's own model first when it fits the tier (a model marked never or retired is not used because a profile names it); Grok reviews only hard changes, as a second opinion, unless the owner is carrying another tool on with it (`docs/SURVIVE.md`): a tool carried on with is asked first, at any tier. When `review_with` pins a tool that has no model for the review's tier on this machine, its strongest weaker model reviews and the review says so; with no allowed model of it at all, the review waits and says why.

3. **Effort.**
   - Each tier sets an effort: low, low, medium, high.
   - It rises one step for a retried job, at most to `high`, or to `xhigh` on tier 3. A fix-check is not raised: it is read at the effort the catalog gives that work, else its tier's (tier 2, medium, for an ordinary change; tier 3, high, for a hard one).
   - A review is never read above `high`, whatever its tier or pass. A review at `xhigh` used about twice the plan's window of one at `high`.
   - For a review, an effort in a routing rule of the owner's (section 5; scope kind `codereview`, or a rule with no kind) is a ceiling, not a fixed value: a review that would be read above it is read at it, a review below it stays where it is, and no rule lifts a review above `high`. When a rule lowered a review, the review's line on its ticket says so, with his words.
   - Of his rules that cover a review, the first that names an effort is read (0.9.87). A rule with no kind that stands before the rule for reviews and only picks a tool (for everything, say) does not hide it: a tier 3 review is read at `medium` when the rule for reviews below it says so.
   - `max` is used only when the owner names it.
   - Each CLI is given its effort in its own words:
     - Claude: `--effort`;
     - Codex: `-c model_reasoning_effort=`;
     - Grok: `--reasoning-effort`.

4. **Speed.** The faster, dearer speed is used only when the owner waits on a message of his, `fast_when` is `live`, and the tool has one. Today that is Grok's fast model, unless it is on the never list. The default is `never`.

5. **The owner overrides it.** The tool, the model and the effort are each taken from the first that gives it:
   1. his explicit choice for a message: the tool or model beside Send, or `sut call --tool/--model/--effort`;
   2. a routing rule written from his words, in the data folder's `routing-rules.json`. The chief writes these, quoting him. A rule without `owner_words` is not applied. A rule has a scope (an agent, a kind of work, a ticket, until a date) and says what to use: a tool, a model, an effort, or some of them. A model the catalog lists for another tool than the one the work runs on is not used, whatever tool the rule names. An end date that is not a date is said in the run's reason, and the rule then has no end. A rule whose scope is a ticket is applied to the jobs that carry that ticket, and since 0.9.96 to work the chief handed on for it (`sut handoff --ticket`) and to a step he approved for a chat reply of his bound to that one ticket; until then such work did not count as the ticket's, and the rule was not read for it. A rule whose scope is the agent the work is handed to is applied (`docs/CHIEF.md`);
   3. his settings, and an agent profile that names its model (for its own tool) and effort;
   4. the picker; a tool named with no model gets the picker's model for that tool, never its bare default.

   So an effort chosen alone keeps the rule's or the picker's model, and a tool chosen for a message is not replaced by a rule.

   A review is not routed this way: who reviews is chosen by the console (`choose_reviewer`), by the tool and the models that wrote the change and by `review_with`. Of the routing rules that cover a review, the chooser reads the first that names an effort, and that effort only, as a ceiling (section 3); a broader rule before it that names only a tool does not hide it (0.9.87); a tool or a model in such a rule is not used for the review.

   The run's reason says which applied ("model chosen by you", "effort chosen by you", "by the owner's word: ...", "the model its profile names", "the ... model its makers name for ... work that can run now", "the catalog's ... model for it that can run now").

6. **Whether a tool can run now.** One record in the database (`tool_state`, migration 0026) says, for each tool, model and machine, whether it can run: usable, at its limit until a time, out of credits, or broken, since when, found by what, with the tool's own words. Code keeps it true; no model decides it:
   - Every run: one that succeeds makes its tool's account, and the model it ran, usable. One that meets a limit makes the model limited until the reset the tool reported (a window of the whole account, as the tool reports it, marks the tool's account instead of the model, so its return is one test call and one notice: claude names the window it rejected, and its plain 5-hour and weekly windows are the account's; codex's windows are its account's; with no report, the 5-hour window. Not when the tool's own words name the model or point to another one: one model's own window marks that model only. A limit known only from the tool's words marks the model, except a refusal in the proof of the check, whose test run is not the picked model: that marks the account), or the account out of credits (the CLI's own report: Claude's 429 record, Codex's `rate_limits` record including the limit type it names, Grok's 402).
   - A test call: the runner asks the console every minute which of its tools are due one (out of credits, broken, or past the reset their limit gave), and sends each "reply ok" at low effort (the tool's light model for its account; for one model's own limit, that model), in an empty folder, read-only where the tool has such a mode (codex and claude; grok runs it plainly, with the check before commands in front as for any run). The outcome is read as any run's is: an answer is usable; credits, a limit or a fault the tool itself reports mark it so; a call that showed nothing either way (out of time, an end with no words of the tool's own, or a network failure in the tool's own words: a connection error, a name that would not resolve) changes nothing and is tried again later. While the tool stays out the tests space out by the setting `probe_minutes` (15, 30, 60, then every 120 minutes); `probe_tools = no` turns them off.
   - Try now: the owner says it is refilled.
   - When a tool can run again: work held for it starts, a review that waits is chosen again, a carry-on he set for it ends (its work goes back to it), and he is told once.
   - Readers: the choice of a reviewer (`review_with = auto` included) reads it before it picks; a carry-on the owner set ends when the record says its tool is back (one set for a model, when that model is back, or the account is back and the model has no limit of its own still standing); `sut tools` prints it for agents and the chief (what routing acts on, with a note where a limit has passed its reset but no run or test has confirmed it yet), and they are told to read it, never judge it. What it does not do yet: work an agent sends to a named tool (`sut call --tool`) or an agent's own tool is not refused or moved because the record has that tool out; it runs, meets the limit and is held as before, and starts by itself when the record says the tool is back.
   - A tool out of credits or broken with no work held for it (a review moved on, say) still has its line at the top of every page with Try now, so with `probe_tools = no` it comes back when he presses it.
   - A review held because its tool cannot run, for any reason, is chosen again at once: it moves to a tool that can run now, or waits, as a review, for the first that frees up. A review's line says why each tool was passed over.
   - When the owner carries a tool's work on with another, he is still told if its account needs a refill.
   - **A usage window is a limit on when, not on which (0.9.87).** Work nobody waits on (an agent's call, a routine
     with no script, work handed on) does not start on a model whose window on that machine is `window_wait_at` full
     (90% by default) and resets within 6 hours: the runner asks the console (`/api/limits/window`), and the job waits
     until the reset (`/api/jobs/{id}/later`; Activity and the agent's line say why and until when). It runs on the
     model it waited for, unless that model was put on the never list or retired meanwhile. Every codex window, and
     claude's 5-hour one, is the account's, so it holds every model of the tool; another window holds its own model.
     No other model is chosen for it, and the tool's record is not changed, since the tool can still run: the rest of
     the window is the owner's. His own message, what it was split into (only a runner's intake or the console marks
     that), and a step he approved run at once; a writer can queue only calls, sessions and reminders. A routine whose
     script has run is not kept back, and what its script found is kept on the job before the model runs, so a limit
     met then does not lose it. A weekly window is not waited for: work meets it as a limit and is held as above. Claude's plain weekly window is the account's, as its 5-hour one is; any other weekly window (one model's, an overage one) keeps the rest of its name ("weekly opus", "weekly overage included") and holds only the model it was reported for. A
     job waiting so keeps no other job on its ticket waiting behind it (migration 0027). A review is chosen by the
     console and is not kept back this way.

7. **What the machine offers.** Each runner reads its CLIs' own model lists (Codex's model cache, `grok models`) and logs them at start. The picker uses only models the machine has. Claude's CLI has no model list: for it, and for a CLI whose list cannot be read, the catalog's word is taken, and a new Claude model is found by the watch's reading of the maker's pages.

8. **What the work needs (0.9.97).** The right model is not a matter of price: it is the one that can take what the work brings and is strong at what it asks. Three things make that a choice code can make.

   - **What each model takes, gives and is strong at, each with its source.** A model's row in the catalog may list `inputs` (text, image, pdf, video, audio), `outputs` and `strengths` (words such as code, writing, visual, research, analysis, extraction, agents, reasoning). Every one of them is named in the row's `by` with a statement in the catalog's `said`: the address of the maker's own page and the words on it that say so. A capability with no such statement is not a catalog the picker reads (`catalog_problem` passes the whole file over, as for any other fault), and a test holds the shipped catalog to it. What no page states is left out, and left out means not known, never no. The shipped catalog was read against the makers' pages on 2026-12-13 (`capabilities_checked`); two things often said of models were found on no page of their makers and are therefore not in it: that any of these models is strong at security work, and that any of them writes with fewer filters than the others. An owner who holds such a view says it where his own word belongs: a routing rule (section 5) or a platform profile (`docs/PLATFORMS.md`).
   - **What a piece of work needs, from its attachments, its lane and its words.** `needs_of` reads them as the catalog's `needs` says, from the message the job was made for (asked for by its id, however much was said in the thread after it): a file attached to the message (a line ``Attached: `PATH` ``) is an input by its ending (`.mp4` is video, `.pdf` a PDF); words in the message name an output asked for or a strength ("research", "refactor"), matched as whole words; the ticket's lane names a strength too. The lists of endings, words and lanes are the catalog's, so an installation changes them there, not in code. A catalog with no `needs` reads none, and everything is chosen as before 0.9.89: an installation that keeps its own catalog gets this when its catalog gains these parts, which the model watch proposes to the owner like any other change.
   - **Maker, then model, then effort.** Where nothing of the owner's fixed the tool or the model (section 5: his choice for the message, a rule of his, a model named in the profile), the picker chooses in that order:
     1. *The maker.* The agent's own tool, unless the work brings or asks for something no model of that tool that can run is said by its makers to take, and a model of another maker is (`maker_by_need = inputs`, the default). With `maker_by_need = strengths`, also when another maker's model has more of the strengths the work points to; a tie stays with the agent's own tool. `never` keeps every agent on its tool. Only makers switched on (`makers_on`) are looked at, and of those only tools the record (section 6) says can run on that machine now, with no usage window nearly full (`window_wait_at`); a tool with no record on the machine never ran there and is not moved to. When the console cannot say, nothing moves. The agent, its rules and its folder stay the same; a read-only agent stays read-only on the new tool, as for a tool chosen beside Send.
     2. *The model.* Of that tool, a model whose makers say it takes what the work brings, from the work's tier or the nearest tier that has one; among those, more of the work's strengths first, then the model its makers name for the kind of work, then the catalog's order. When the tool has no such model the choice is as it was, and the reason says what no model takes: work is never refused for a need.
     3. *The effort.* As before: what the makers recommend for the kind of work on that model, else the tier's.

     The run's reason says it: "tool codex: the work brings or asks for video, which no claude model that can run here is said by its makers to take; gpt-6.3-astra is", then the model's reason, then "the work needs video input (the attached clip.mp4)".
   - **Not routed this way:** a review (chosen by the console), Sutradhar's own small jobs, a session, and a step the owner approved (it runs in the session it was stopped in).

## Staying current: the model watch (weekly by default)

`python -m sutradhar_agent.modelwatch` reports, with no model and changing nothing:
- each CLI's version here, and the latest where the CLI or its package can say so;
- models a CLI offers that the catalog does not know;
- catalog models the machine no longer offers;
- models retiring within 30 days, with their named replacement;
- how old the catalog's check is.

An installation adds it as a daily routine with the script in front, which starts the agent only when the check is due (`model_catalog_every` days, 7 by default, since the catalog was checked or last reported, or a change on the machine not reported before); `docs/ROUTINES.md` has the routine's file. The routine's agent reads the makers' pages listed in the catalog's `sources`, and proposes the catalog's changes as one ticket for the owner, each line with its source. An installation's own `models.json` in its data folder takes the place of the shipped one once the owner accepts a change, and every runner chooses from it: a runner that keeps a working copy gets the server's catalog at each sync (`working-copy/models.json`), never a copy made by hand, and when the server keeps none the copy goes and that machine's own or the shipped one applies (0.9.87). The shipped catalog says, for each model it offers, what its makers say it is good at (`good_at`) and where they say it (`src`); and, where the makers give them, the effort they recommend for each kind of work (`effort_by_work`) and how much of a usage window it takes (`limit_use`, for reading only). Nothing in it changes without his word. A CLI update is proposed the same way. After an update the check before commands proves itself again for that CLI version.

## Limits

- Prices in the catalog are the makers' list prices. On a subscription they say how fast a model uses up a window, not what is paid.
- Codex's faster tier and Claude's fast mode are not passed from the command line yet: only Grok's fast model is used for speed.
- The Send form offers a tool or model, not an effort; an effort for one piece of work is given with `sut call --effort`.
- An agent job's tool is its profile's, and the picker chooses the model and effort within it, unless the owner chose another tool for that message (beside Send, `sut call --tool`, or a carry-on, `docs/SURVIVE.md`) or a routing rule written from his words names another tool (section 5). When such a message is split into asks, every ask keeps his choice and is routed by the rules for his messages, by the same chooser, so an ask runs where the message would have. A model he chose for a message keeps its own tool: a rule naming another tool does not move it, and no tool is ever started with another tool's model: `sut call --model` with another tool's model is refused when it is asked, and one in a profile is passed over for the next source. A step he approved is routed as the message it was stopped in: the same tool, his model and effort for that message, the rules for his messages, then the profile's model.
- A test call uses a little of the tool's allowance each time (a Codex "ok" read about 14,000 tokens); that is why the tests space out. A tool that is out of credits on one machine is tested from that machine only.
- What a machine offers is read by the runner. The console reads its own machine's lists for reviews, which run on the server.
- The catalog records what a maker says of its model, not whether each CLI hands a file of that kind to its model. One statement is recorded with a caution beside it (`but` in `said`): the page that announces the newest Codex model says it understands audio and video directly, while that model's own page lists text, image and audio as inputs and reads a recording through a tool, and the Codex CLI's documented attachments are images. Work with a video attached is moved to that model on the first statement; whether the CLI then gives it the recording, or the agent takes frames out as before, has not been tried on a live installation.
- Needs are read from the words of the message or the call and from files attached in them. A file named only on the ticket, or in an earlier message of the thread, is not read as an attachment of this work.
- A turn of a thread that is moved to another maker's tool cannot continue the thread's model session, which belongs to the first tool: it is treated as a turn that a rule or a choice beside Send moved to another tool is (`docs/THREADS.md`).
- The check before commands must have been proven for the tool work is moved to on that machine; a tool on record there has run there, so it was. If its proof has lapsed since (a CLI update), the moved job fails with that reason, as any job on that tool would.
