# Routines

Status: built 2026-12-04. Code: `sutradhar_console/routines.py`. Tests: `tests/test_routines.py`, and one in `tests/test_console.py`.

A routine is work a named agent does on a schedule. It is one file in the private data folder, `routines/<name>.md`: front matter with `name`, `agent`, `schedule` and `enabled`, then the instruction. The format is described at the top of the code file.

- **Schedule:** five fields as in cron (minute, hour, day of month, month, day of week). Times are in the zone named by `timezone` in `settings.json`.
- **When due:** the console queues an ordinary job for the agent. The job id is made from the routine's name and the minute, so a run is never queued twice. A minute that passes while the console is down is skipped.
- **Result:** the agent's answer goes to the owner in that agent's thread and reaches his devices. An answer that is the single word NOTHING is not sent. A failed run is told to the owner.
- **By hand:** `sut routines` lists them with the last run; `sut routine NAME` runs one now, enabled or not.
- **Turning one off:** set `enabled: false` in its file. No restart is needed; files are read at every look at the clock.
- **A file that cannot be read** is named once in the console's log and in `sut routines`.

## Limits today

- A runner does a set number of jobs at once (the setting `parallel`, `docs/SETTINGS.md`). A long routine holds one of those places until it ends (at most the runner's job limit, the setting `job_timeout_seconds`, with no end when that is `none`; a routine's script, which runs first, is always given at most ten minutes); two runs of the same routine wait for each other (`docs/SURVIVE.md`). A runner whose places are all taken still takes one code review beside them, so a review is not held back by long routines.
- The Routines page lists each routine, its schedule and the model of its last run; it does not edit them yet.
- A routine carried over from an earlier system with its old instruction wants rewriting. Text written to instruct another system is not an instruction here (`docs/ops/MISTAKES.md`, 2026-12-04).

## Scripts decide when (0.9.20, 2026-12-04)

A routine may name a script. The script runs first, on the agent's machine, with no model.

| The routine has | What happens when it is due |
|---|---|
| an instruction only | The agent is started, as before. Allowed at most four times a day |
| a script and an instruction | The script runs. If it prints nothing (or NOTHING) the run ends, silently. If it prints something, it is kept on the job and the agent is started and given what the script found; if the agent meets a usage limit and the job is held, the next try gives it the same findings and does not run the script again, within the day's limit of model runs, which counts every model the routine started today, this job's own earlier try included, whatever day its job was queued: a run resumed after a hold counts its own earlier model run too (since 0.9.88). What the script found is kept on the job up to 200,000 characters. A failure that carries it puts its first 20,000 in the message to the thread; the job's own error on Activity keeps the first 1,000 characters of the whole reason, and the runner's log has the rest. When the findings cannot be kept on the job, no model starts and the run fails with what the script found in it; when even that failure cannot reach the console (it is away), they are in the runner's log |
| a script only | The script runs. What it prints is the report, posted in the agent's thread. No model at all |

- **Where scripts live:** `routines/scripts/` in the data folder, which only the owner changes (the check before commands protects it). The `script:` line is a command; if its first word is a file in that folder it is run from there, a `.py` file with the runner's own Python. The script gets `NG_NEXT_SUTRADHAR_STATE_DIR`, a folder of its own to remember things in (for example the time of its last look).
- **Face and writer:** a script's report is shown in the thread and on the phone under the face the routine belongs to, marked as a script, with the runner's name beside it. In the ledger the sender is the runner that ran the script. So you see the name you know, and the record says what really wrote it.
- **A routine that would start a model more than four times a day with no script is refused,** and named with its reason in `sut routines`. This is the pattern that costs most and is abandoned first.
- **Limits:** `max_turns` caps one model run (default 60 for a routine). `max_model_runs_a_day` caps the models a routine starts in a day (default 12), counted by the runs started today, with a script or without one, a retry's own earlier run included (since 0.9.88; before, a routine with no script was not counted); past it the run fails, with what the script found if it has one, so nothing is lost silently.
- A failing script is reported in the thread like any failed job.

## Reminders

A reminder is for something the owner himself must do at that time: it rings his phone. An agent that wants to come back to its own work uses `sut later` (`docs/THREADS.md`), which starts the agent and tells nobody. Until 1.3.3 an agent on a ticket had only the reminder, and the owner was its alarm clock.

    sut remind WHEN "text" [--as FACE] [--ticket T-0001]
    sut reminders            what is waiting
    sut reminders --cancel ID

`WHEN` is `2026-12-08 09:00`, `2026-12-08` (09:00), `tomorrow 09:00`, `+3h`, `+2d` or `+45m`, in the owner's time zone. A reminder is a queued job that no runner is given before its time. When due, the runner says it in the face's thread, which reaches the owner's devices, and notes it on the ticket if one was named. No model runs. Agents are told: a follow-up you promise is set with this in the same breath, or not promised.

## What our own runs use

    sut usage [--days 7]

Per routine or kind of job and per agent: runs, how many started a model, how many ended silently at the script, failures, turns, tokens, and the cost figure the CLI itself reports (on a flat plan that figure is an estimate, not a bill). Read from what each CLI printed at the end of its run. Runs before 0.9.20 carry no figures.

## The model watch (0.9.80; how often is a setting since 0.9.86)

An installation keeps its model catalog current with this routine (`docs/ROUTING.md`). Save it as `routines/model-watch.md` in the data folder, with the agent of the owner's choosing. Its script, `tools/model-watch.py`, comes with the tool:

```
---
name: model-watch
agent: <an agent on the server>
schedule: "0 8 * * *"
enabled: true
script: model-watch.py
---
The model watch above is this machine's side. Now read each makers' page it lists, and compare the models, prices and
retirement dates there with the catalog (`models.json` in the data folder, else the one shipped with the code). Open
one ticket for the owner with the changes you propose to the catalog, each line with the page it comes from, and the
CLI updates that wait. Change nothing yourself. If nothing differs, answer NOTHING.
```

The routine runs every day; the script prints its report, and so starts the agent, only when the catalog is due its check: `model_catalog_every` days (7 by default, the owner's word of 12 Dec 2026) since the catalog's `checked` date or since the script last reported, whichever is later, or at once when the machine's CLIs show a change it has not reported before (a model the catalog does not know, one no longer offered, one retiring within 30 days). A retry of the same job (held for a limit, or put back) reports again, since no model has read it yet; a run whose model then fails leaves the next report for the next interval (the failure is told to the owner). `model-watch.py --always` prints it every time. An installation that lets the agent update its own catalog says so in the routine's instruction; the example above asks the owner first. A routine written before 0.9.86 with a weekly schedule runs at most weekly and, when the check moves mid-week, about every other week: make it daily.
