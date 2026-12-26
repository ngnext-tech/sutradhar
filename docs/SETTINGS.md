# Settings

Status: built 2026-12-05 (0.9.42); `copy_transcripts` since 0.9.49; changed from the console's Settings page since 0.9.65. Code: `sutradhar_agent/settings.py`. Tests: `tests/test_settings.py`.

How an installation behaves is set in one file its owner can read and change: `settings.json` in the private data folder (`NG_NEXT_SUTRADHAR_DATA`). Nothing about a particular installation is in this repository. Each machine has its own data folder and so its own file.

Every key has a default, so the file may hold only what differs. A behaviour that could reasonably be different for another owner is a setting, not a fixed rule in code.

## Where a value comes from

For one value, the first of these that is set:

1. an environment variable `NG_NEXT_SUTRADHAR_<KEY IN CAPITALS>`, for a service file or a test;
2. for a runner, the key under `"runners": {"<runner name>": {...}}`;
3. the key at the top of the file;
4. the default.

The file is read again when it changes. The keys in the first table need no restart.

## Keys read while running

| Key | Default | What it does | Read by |
|---|---|---|---|
| `server_name` | `the server` | What the texts call the machine that holds the ledger and the console: in the console, in what `sut` prints and in what agents are told | console, runners, `sut` |
| `per_agent` | `2` | Running jobs one agent may have at once, reviews apart: a code review counts only that agent's running reviews (migration 0025), so with reviews running the agent may have more jobs than this at once. Jobs that are connected still wait for each other whatever this is, except that a review waits only for other reviews (`docs/SURVIVE.md`) | console |
| `parallel` | `2` | Jobs one runner works on at once (one code review may run beyond it: `docs/SURVIVE.md`). Per runner under `runners`; `--parallel` on the runner's command line comes first (the runner's view of Settings says so) | runner |
| `job_timeout_seconds` | `1800` | How long one job may run before the runner stops it. `none` (stored as `0`): no limit; the owner is told when a job runs long (`long_job_minutes`) and can stop it from the Activity page. Each runner has its own value (`runners`), so a limit taken off one machine still holds on the others. A chat turn that is cut keeps its session, and the next message carries on from there (`docs/THREADS.md`). `--timeout` comes first | runner |
| `long_job_minutes` | `60` | The owner is told once when a job has run this long, with a link to its line on the Activity page, where he sees what it is doing now and can stop it (`docs/CONSOLE.md`, "Activity"). `none` (stored as `0`): never told | console |
| `poll_seconds` | `3.0` | How often an idle runner asks for work. `--poll` comes first | runner |
| `stale_job_minutes` | `3` | A running job whose runner has not been heard from for this long is put back in the queue when it cannot have changed anything yet; else it waits, shown as gone quiet (`docs/SURVIVE.md`, "One job, one run"). <!-- limit:stale-job-display --> Known limit, to be lifted in a later release: a value written into the file by hand above a year (527,040 minutes) is shown as written but the sweep uses a year | console |
| `reviewer_agent` | `reviewer` | The named agent that reads what is about to go out to other people when the owner is asked about it: the ask is not held back for the reading, and the reader's note comes beside it a few minutes later (`docs/PROOF.md`). If no agent has that name, nothing is reviewed. Name an agent that does no other work on tickets, and never the chief: the reader is not asked to read what its own job brings back to the owner, and that includes the answers of other agents' jobs that are read with it, so a draft a helper wrote goes unread when the chief is the reader and had the last turn (known limit, `docs/PROOF.md`, Limits) | console |
| `source_url` | `https://github.com/ngnext-tech/sutradhar` | Where the "Source" link at the foot of every console page leads. Whoever runs a changed copy for other people sets it to where the source of that copy is; the licence asks for it | console |
| `runner_quiet_seconds` | `600` | The owner is told when a runner has not asked for work for this long while work waits for it, and none of the jobs it runs has said it is alive in that time either (0.9.89: a runner with every place taken, or asked by a switch to take no new job, asks only for a code review, and for nothing while it runs one, so with a long review or a long `poll_seconds` it can go this long without asking while it works; `docs/SURVIVE.md`) | console |
| `background_tell_after` | `5` | The owner is told once when a piece of the console's own background work (the minute's check of work that is not moving, starting routines, what search reads) has failed this many times in a row, and once more when it works again. `0` (shown as none): he is never told; each failure is still logged and the Settings page still shows it under Background work (`docs/CONSOLE.md`, "Background work") | console |
| `blocked_sites` | `none` | Sites that nothing a runner starts may open from this machine, whatever the task: host names with commas between them, for example `"example.org, other.example"`. A name covers its subdomains. The check before commands refuses a page fetch, a browser call or a fetch tool that names one, and does not ask (`docs/GATE.md`). Writing a site's name into a file is not opening it. Per machine, as for `copy_transcripts` |
| `second_look` | `no` | `yes` or `no`: whether a model reads a command that the check before commands stopped once more before the owner is asked (`docs/GATE.md`, "The second look"). What only reads, only mentions an act, or, in a command that says so itself, removes the agent's own temporary things then runs, and is listed on `/let-through`. It needs the `claude` program, signed in, on the server; the text of the command goes to that model. |
| `named_acts` | `no` | `yes` or `no`: whether, in a step the owner approved, a command that differs from the one he saw runs without a new request when two models agree that it is one of the acts he approved, on the same target (`docs/GATE.md`, "One allow for a job"). Only for a push, a deploy, a service, a DNS record and deleted files; a message, a payment, data and his rules run only word for word. Each is listed on `/let-through`. It needs the `claude` program, signed in, on the server; the text of the commands and of the scripts they run goes to those models. |
| `read_words` | `yes` | `yes` or `no`: whether a model reads what the owner writes on a request (`docs/GATE.md`, "Your words"). Words that change the request hold back the command he was shown, a doubt is asked back on the same card, and words for the future are read back to him as a rule that holds only after his yes. `no`: his words go with the step as they are, and rules are made on the page of his rules by kind only. It needs the `claude` tool on the server | console |
| `refuse_browser_name` | `yes` | `yes` or `no`: whether a command-line fetch that gives a browser's name as its own (a user-agent of Firefox, Chrome and the like) is refused. An agent's fetch says what it is; a site that refuses automated reading is not read under a disguise |
| `questions_answer_first` | `yes` | `yes` or `no`: whether a message of the owner's with a "?" outside code is answered only: the agent's tool runs in its read-only mode where it has one, and the agent is told to answer and stop until his next message that means go (`docs/QUESTIONS.md`). Since 1.3.7 a runner reads it too, to mark such a message for other work that waited while he wrote it (`docs/THREADS.md`) | console, runner |
| `answer_starts_work` | `yes` | `yes` or `no`: whether pressing Answer on a ticket also sends his words, as one job carrying the ticket, to the agent that last worked it (else the chief), whose outcome comes back to the ticket. An Answer to a ticket someone else changed after his page showed it is refused whatever this says. With `no` an answer is only recorded (`docs/INTAKE.md`, section 5) | console |
| `handoff_wakes_chief` | `yes` | `yes` or `no`: whether what one agent asked of another, for something the owner began in a thread, comes back to the one that asked when it ends (`docs/THREADS.md`, "One voice"), and whether work the chief handed on (`sut handoff`) is reported back to the chief when its first turn ends, in the thread it was handed from, with a turn for the chief to move it on: start the next step, hand it on, or tell the owner what waits on him (0.9.88). With `no` the chief hears of it only when someone looks | console |
| `called_work_waits_minutes` | `30` | How long a ticket left open by work another writer called (an agent's `sut call`, the chief's handoff, a step of either the owner approved) waits for that caller to move it on, when the work ended well, before it comes back: to the chief first, or to the owner's Waiting list (`ended_work_to_chief`; `docs/INTAKE.md`, section 5; 0.9.89). The time runs from the end of the last work on the ticket, not from each job's own end. `none` (stored as `0`): it comes back at once, as before 0.9.89. Work he asked for himself (his Answer, a turn of his chat, an ask split from his message at intake) and work that failed always come back at once | console |
| `ended_work_to_chief` | `yes` | `yes` or `no`: whether a ticket left open by work that ended without saying where it stands goes to the chief first, who closes it with proof, gives the next step to an agent or asks the owner when the decision is his; at most twice in a row, then it goes to him with the reason (`docs/INTAKE.md`, section 5, "The chief looks first"; 1.3.2). With `no`, or with no chief, it goes straight to the owner's Waiting list | console |
| `stuck_after_days` | `5` | The Work page of the console shows what the agents hold. A ticket there on which nothing has moved for this many days is shown as stuck, first in its area, with who touched it last. |
| `later_days` | `7` | "Later" on a ticket that waits on the owner takes it off his list, and out of its count, for this many days. On that day it is back by itself; "Bring back" returns it at once, and an answer or a closing ends the putting off. |
| `limit_moves_work` | `no` | What happens by itself when a model reaches its limit. `no`: its work waits for the reset, and the line at the top of the page offers the choice. `model`: it goes on with the strongest other model of the same subscription that is free. `any`: the same, and when no other model of the subscription is free (or all of it is out), with another tool this machine has run. The owner is told once, and can stop it from the line at the top; then that work waits for the reset (`docs/SURVIVE.md`). |
| `fix_tries` | `2` | How often the agents try to settle what a review said must be fixed, by themselves, before the owner is asked (`docs/REVIEW.md`, "What happens by itself"). `0`: he is asked at once. |
| `tool_area` | `engineering` | The area (a ticket's lane) that holds Sutradhar's own work: its releases and its faults. Under Finished it stands last and folded, so that the owner's own work is not buried under the tool's. Empty: no area is. |
| `model_never` | `none` | Models the picker never chooses, with commas between them (`docs/ROUTING.md`). The owner's explicit choice of a model for a message still stands | console, runner |
| `fast_when` | `never` | `never`, or `live`: the faster and dearer speed only when the owner waits on a message of his (tier 1 or 2), where the tool has one (`docs/ROUTING.md`) | runner |
| `maker_by_need` | `inputs` | When the work itself decides the tool (`docs/ROUTING.md`, "What the work needs"). `inputs`: work moves to another maker's tool only when it brings or asks for something (a video, a recording, a PDF) that no model of the agent's own tool is said by its makers to take, and a model of the other is. `strengths`: also when the other's model has more of the strengths the work's lane and words point to. `never`: every agent stays on its own tool. The owner's choice for a message, a routing rule of his and a model named in a profile always come first; a value that cannot be read moves nothing | runner |
| `makers_on` | `all` | The makers' tools work may be moved to that way: `all`, or names with commas between them (`codex, grok`). A tool is moved to only when the record says it can run on that machine now and no usage window of it is nearly full, a weekly one included (1.3.1) | runner |
| `model_catalog_every` | `7` | Days between checks of the model catalog against the makers' own pages: what each model is good at, the effort they recommend for each kind of work, retirements and new models (`docs/ROUTING.md`). The model watch routine runs every day with `python -m sutradhar_agent.modelwatch --if-due` in front, which starts its model only when this many days have passed since the catalog's `checked` date or since it last reported, whichever is later, or when the machine's CLIs show a change it has not reported before | runner |
| `probe_tools` | `yes` | `yes` or `no`: whether a runner sends a small test call ("reply ok", the tool's light model at low effort) to a tool on its machine that is out of credits, broken, or past the time its limit said it resets, to learn from the tool's own report when it can run again. With `no` a tool that is out comes back only when a run on it succeeds or the owner presses Try now (`docs/ROUTING.md`, "Whether a tool can run now") | runner |
| `window_wait_at` | `90` | Percent, from 50 to 100, or `0` for never (`none` in the file reads the same). Work nobody waits on (an agent's call, a routine with no script, work handed on; never the owner's own message, what it was split into, or a step he approved) does not start on a model whose usage window on that machine is this full and resets within 6 hours: it waits for the reset, on the same model, and no other model is chosen for it. The rest of the window is the owner's. A weekly window is not waited for: work meets it as a limit. With `none` nothing waits (`docs/ROUTING.md`, "Whether a tool can run now"). Per runner under `runners` | runner |
| `probe_minutes` | `15, 30, 60, 120` | Minutes between those test calls while a tool stays out, one after another; the last repeats. Each test call uses a little of the tool's allowance (a codex "ok" read about 14,000 tokens), which is why they space out | console |
| `tools_look_hours` | `6` | How often, in hours, a runner asks the model CLIs on its machine what they are signed in as, until when, how much is used and whether a newer version is out (`docs/TOOLS.md`). No model runs for it. `0` or none: only when the Tools page is opened | console |
| `signin_notice_days` | `3` | How many days before a tool's sign-in ends the owner is told, on his phone and at the top of every page (`docs/TOOLS.md`). Only a tool that says when its sign-in ends can be told of ahead; one that has ended is always told. `0` or none: not ahead | console |
| `copy_transcripts` | `ask` | Whether the runner on this machine copies session transcripts to the server: `all`, `none`, or `ask`, which means the owner has not answered yet and nothing is copied. See "Copying session transcripts" below. Per runner under `runners` | runner |
| `files_from` | `work` | Which files on this machine its runner sends to the console when the owner, on a file's page, asks this machine for one (`docs/CONSOLE.md`, "A file on another machine"). `work`: from the home folder of the user the runner runs as, from the folders of the agents that work on this machine (their profiles' `cwd`) and from the folders of the owner's cards for work on it (`docs/SUBJECTS.md`). `home`: from that home folder only. `never`: none. Whatever is set, a file in a hidden folder or one whose name says it holds a secret is never sent, a file over 100 MB is not sent, and nothing is sent unless he asks for that file. A word the code does not know is read as `never`. Per runner under `runners` | runner |
| `helper_tool` | `ask` | One name or several in order, `"codex, grok"`: the next is used only while the one before cannot answer. Which model CLI does Sutradhar's own small jobs (splitting a long message into asks, choosing the folder work starts in): `claude`, `codex`, `grok`, or `ask`, which means the owner has not chosen: those jobs are not done, a message goes to the agent whole, and the check command says so. The tool that ran the installation is never taken as the answer. Per runner under `runners` |
| `review_with` | `auto` | Who reviews a release (`sut review`, `docs/REVIEW.md`): `auto` picks another tool that can run now, else another model of the same tool, else the same model in a fresh session; or `claude`, `codex` or `grok` to fix the choice. There is no "off" | console |
| `review_small_lines` | `40` | A change smaller than this many lines outside documents (tests count) is read with one question instead of the whole list, unless it is a hard change (`docs/ROUTING.md`); after a fix first, the fix-check and the full review at the end each take the question or the list by their own size (`docs/REVIEW.md`) | console |
| `code_reviewer` | `code-reviewer` | The agent a review runs under: its machine, its folder and its key. The tool is chosen for each review | console |
| `review_baselines` | `none` | The commits a review may start from besides those a full review already said ship for (a fix-check's ship accepts nothing, `docs/REVIEW.md`): where this installation's reviews begin. Full commit ids with commas between them. With `none` and no ship yet, every review is refused until one is set | console |

Order in the queue is first in, first out among connected jobs. There is no setting that lets a later job pass an earlier one it is connected to.

## Copying session transcripts

A runner can copy the session transcripts of the model CLIs on its machine to the server. It does so only when the owner of that machine has said so in that machine's own `settings.json`. Until the key is set, nothing is copied.

| `copy_transcripts` | What the runner on this machine does |
|---|---|
| `ask` (the default: not answered yet) | Copies nothing. The runner's log and the check command (`python -m sutradhar_agent.doctor`, the line `transcripts`) say that the owner has not been asked. A value that is neither of the two words below counts as this |
| `none` | Copies nothing |
| `all` | Copies every session transcript of Claude Code, Codex and Grok that is in this user's home folder, about every 20 seconds as the files grow. That includes sessions started by hand that have nothing to do with Sutradhar, and sessions written before the answer was given |

What is read with `all`: `*.jsonl` under `~/.claude/projects`, `*.jsonl` and `*.jsonl.zst` under `~/.codex/sessions`, and three files of each session under `~/.grok/sessions`: `chat_history.jsonl` (what was said), `summary.json` (the session's title and working folder, by which Grok lists it) and `updates.jsonl` (the log Grok resumes it from). The last two are what lets a Grok session be installed on your other machine; they are kept in the archive and are not loaded into the search store. Nothing else in a CLI's folder is opened, so no sign-in file is read. The files are only read.

With `all`, while a `claude` job runs, its runner also sends a few words of what it is doing now to the server every half minute (the name of its last tool call with what the call was told it does, the file or folder it is at, or the search pattern it uses; else the start of the model's last words; never the command itself, an address or a prompt), for the Activity page. With `none` or `ask`, nothing of it leaves the machine.

Where the copies are kept: on the server in the session archive (`~/sutradhar/archive/<runner>/<cli>/`, unchanged files) and in the search store in PostgreSQL (the words of each message, the commands run and a trimmed copy of what came back; `docs/SEARCH.md`). A second machine started with `--snapshots` mirrors the archive. Nothing is sent to anyone else.

What the copies are for, and so what is missing without them: search over session history (`sut search` and the console's Search page still search the ledger and Sutradhar's own files), the figures of what each session used, and carrying a session thread from one machine to the other.

Changing the answer needs no restart; the runner reads it again on every pass. Changing `all` to `none` stops further copies and removes nothing (if the file is left unreadable by the edit, the runner goes on with `all` and says so; see "Changing a setting from the console"): what was copied stays in the archive and in the search store until the owner deletes it, and no command does that yet (`docs/INSTALL.md`, section 13). The runner flag `--no-archive` copies nothing whatever the setting says.

## Keys read at start

| Key | What it is | Read by |
|---|---|---|
| `console_url` | The console's address, for runners, agents and `sut`. `NG_NEXT_SUTRADHAR_URL` comes first | `sutradhar_agent/client.py` |
| `access` | Sign-in through Cloudflare Access for the console: `hostname`, `team`, `aud`, `email`, and optionally `password_login` | `sutradhar_console/access.py` |
| `access_standby` | The same for the standby console on the second machine | `sutradhar_console/access.py` |
| `timezone` | The time zone schedules and reminders are read in; `UTC` when not set, and when the name is not one the machine knows, which every page of the console then says | `sutradhar_console/routines.py` |
| `machines` | Names the owner may use for a machine when he asks for a session on it, each with the runner on that machine | `sutradhar_console/app.py` |
| `mail_app_config` | Where the mail watch finds the mail application's own settings file (a path outside the repository; the file is read in place) | `tools/mail_watch.py` |
| `writer_required_from` | For ticket files from before the database: the date from which every log line must name its writer | `tools/sutradhar.py` |

## Changing a setting from the console

The console's Settings page (`/settings`, from the owner's menu) shows every key of the first table in plain words, with its value said against the default and the other machines, and a control that fits it; the key, the file and where the value comes from are behind each row's Details (`docs/CONSOLE.md`). It changes a value here, on the server, or for one runner; Reset takes a value out, and Undo under Changes puts back the value a change replaced (the last fifteen changes; each logged change has its own id).

- **The value is checked first.** A number must be a whole number from 1 to 100,000,000 (`poll_seconds`: 0.2 to 3600 seconds; a length of time typed with its unit must come to such a number, and to a year or less: <!-- limit:duration-year --> "9000 hours" is refused as over a year, though in seconds it is inside that range. Known limit, to be lifted in a later release: the two bounds are not yet one); a word must be one the key knows; `helper_tool` takes only tools Sutradhar can start; `blocked_sites` must name at least one host; `source_url` must be a web address. A value that does not fit is refused with what the key takes, and the file is not touched.
- **The file is changed safely.** The file as it was is copied into `settings-backups/` beside it first (the last 30 are kept); the new file replaces the old one in one step; only the one key changes, and every other key, those read at start included, stays as it was. A file that cannot be read is never written over.
- **A file that cannot be read** (a hand edit left a stray comma, or its owner or mode changed so the service may not read it) is never read as empty, because an empty file means every default and a default may open what the owner closed. Everything goes on with what the file last held: in a running process from memory, and in a new one from `settings-backups/last-readable.json`, a copy kept each time the file reads and changes. Every page of the console says so in a line at the top until the file reads again, and a save is refused with the reason. A runner on another machine whose own file cannot be read says so in its log, once, and with each request for work, and every page of the console then names that machine until its runner says the file reads again (kept across a restart of the console, in its config folder as `runner-settings-files.json`, with when it was last said, written at most every ten minutes; a runner not heard from for seven days is taken off, as one retired or renamed; a runner that reads the console's own file, told by a fingerprint of its host name, network card and path, is not named twice, the console's own line covers it), with when it last said so once that is ten minutes or more ago, as when every place on it is taken by long jobs, a code review among them, and it asks for no work (since 0.9.83; an older runner says nothing). A full runner with no review running still asks for one code review at each poll, and says it then (since 0.9.84). The console and the runners read the file through this one read (`sutradhar_agent/settings.py`, `load()`). Five readers stand apart and say so instead of going on with the last values: the check command (`python -m sutradhar_agent.doctor`), whose `settings file` line fails while the other checks go on; the ticket import (`tools/sutradhar.py`); the mail watcher (`tools/mail_watch.py`), which also stops on a zone name the machine does not know rather than print times in UTC (on a Python with no zone data, such as Windows without `tzdata`, it prints UTC when that is the zone, and for any other name says to install `tzdata`); and the two install scripts that read the `access` blocks (`deploy/install-tunnel.sh`, `deploy/install-standby.ps1`), which write nothing then. `settings-backups/`, the copy included, is the owner's like `settings.json`: the check before commands asks him before anything a runner starts changes it (`docs/GATE.md`). Each change is written to `settings-backups/changes.jsonl` (when, who, which key, for which runner, before and after) and the latest are listed on the page. A change whose value the file does not hold (now, for the last change of a setting; when the next change of it was made, for an earlier one) is marked **Changed since** when the record proves its save was written (since 0.9.87 a save marks the record, `{"written": ID}`, once the file holds it) and the setting was changed outside the page after it, a hand edit of the file. Without that mark nothing is proved either way (the save may have been cut off, or the process stopped between the file and the mark), so the change is marked **Not held**, with both causes it can have; the page names neither as the cause.
- **An empty box takes a value out.** The value then comes from the top of the file, or is the default.
- **A value for a runner** is kept in the server's file under `runners`. A runner on the server reads it there. A runner on another machine that keeps a working copy (`--working-copy`) copies it into its own machine's file, under `runners`, when it next syncs (every three minutes by default). A key is taken out there again only if it came from the server, so a value set by hand on that machine stays until the same key is set for that runner on the page. A runner whose file cannot be read leaves it alone and says so in its sync state (`settings_problem`).
- **What the page does not change:** an environment variable (`NG_NEXT_SUTRADHAR_<KEY>`) comes first, and the page says so beside a key set that way; the keys read at start (the second table below) are changed in the file.

Only the signed-in owner can save, and only from the console's own page: a form sent from another site is refused.

## An example

```json
{
  "console_url": "http://<server>:<port>",
  "server_name": "the server",
  "per_agent": 2,
  "copy_transcripts": "none",
  "runners": {
    "runner-second": {"parallel": 3, "job_timeout_seconds": 3600}
  }
}
```

## What is set elsewhere

| What | Where |
|---|---|
| Which actions need the owner's word, and how often | Answered on an approval card in the console; saved in the database (`docs/GATE.md`) |
| The named agents: their CLI, model, folder and rules | One file each in `<data folder>/agents/` (`sutradhar_agent/profiles.py`) |
| Standing rules for agents | Files in `<data folder>/rules/` |
| Who drafts a post for each platform, who checks it and what the check looks for | One file each in `<data folder>/platforms/` (`docs/PLATFORMS.md`) |
| What each model takes, gives and is strong at, and how a job's needs are read | The model catalog, `models.json` (`docs/ROUTING.md`) |
| Scheduled work | One file each in `<data folder>/routines/` (`docs/ROUTINES.md`) |
| Which folder on one machine is which folder on the other | `<data folder>/reference/folder-map.json` (`sutradhar_agent/threads/pathmap.py`) |
| Where the data folder is, and which writer a process is | Environment: `NG_NEXT_SUTRADHAR_DATA`, `NG_NEXT_SUTRADHAR_WRITER` |

## What a release asks for

None of this is a setting, and it is listed here so that nobody looks for one.

| What | How it is decided | As it comes |
|---|---|---|
| Whether a commit must have been proved, and must have answered on the staging console, before a switch brings it | Not a setting, and not enforced by the switch in this release: it is the procedure of whoever carries out the release (`docs/INSTALL.md`, "Releasing: prove, stage, then switch") | by procedure |
| Whether a proof may pass with a test failed, left out, or skipped for want of something on the machine | Not a setting: it never does (`deploy/prove.sh`) | never |
| Whether the suite may run in a PostgreSQL other than its own throwaway one | Not a setting: it never does. `deploy/testpg.sh` makes it one | never |
