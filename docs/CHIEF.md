# The chief

Status: built in 0.9.70. Code:
- `sutradhar_agent/profiles.py` (the field `chief`);
- `sutradhar_console/app.py` (`chief_only`, `/api/agents`, `/api/threads/handoff`, `/api/agents/new`, the sidebar);
- `sutradhar_agent/cli.py` (`sut agents`, `sut handoff`, `sut agent-new`);
- `sutradhar_agent/runner.py` (a handed-over turn is a thread turn);
- `db/migrations/0015_chief.sql`.

Tests: `tests/test_console.py` (`test_the_chief_stands_first_hands_work_on_in_a_new_thread_and_writes_a_new_agent`).

## Why

With many agents, the owner had to know which agent a request belonged to, in which folder and on which machine, before he could ask. A long request, the kind given to a coding assistant in one message, has no single agent. The chief takes it as a person would:
1. it understands the request;
2. it says where the work belongs and how it would go about it;
3. it waits for the owner's yes;
4. then it does the work, or hands it to the right agent.

## What the chief is

An agent like the others: a profile in `agents/`, with `chief: true` in its header.
- It stands first in the console's sidebar, under "Chief", and cannot be pinned or moved.
- Its threads keep notes and continue their session like any thread (`docs/THREADS.md`).
- Only an agent marked as chief may hand work on or write a new agent; the console refuses anyone else.
- It works in its own folder whatever folder a request names: it proposes where the work goes, it does not move there.
- One installation has one chief. If several profiles are marked, all of them stand under "Chief".
- An **Answer** on a ticket that no agent has worked yet (no job on it, no chat turn of his bound to it) goes to the chief, as
  one job carrying the ticket (since 0.9.84, `docs/INTAKE.md` section 5). With several chiefs, the first by name; with none,
  the Answer is refused and the ticket stays on his list as it was, so it is not sent to nobody. <!-- limit:away-runner-answer --> What is not guaranteed
  (known limit, to be lifted in a later release): when the agent's runner (the chief's, or the last worker's) is away, the job
  waits for it, and the ticket stays open and off his Waiting list until that runner takes the job; nothing brings it
  back sooner (`docs/INTAKE.md`, Limits).

## How it works

1. **The owner writes a request** in the chief's thread, as long as he likes.
2. **The chief replies without starting.** It finds out what it can itself first: the state files, `sut search`, `sut lookup`, `sut tickets`, `sut agents`. Then it says:
   - what it understood;
   - where the work belongs: the folder, the machine, the agent;
   - how it would go about it;
   - what it will not touch.

   It ends with one question: go ahead?
3. **On his yes** it either does the work itself, or hands it on:

   ```
   sut handoff AGENT "what to do, with everything agreed" --title "short title" --notes "goal, where, how, limits" [--ticket T-0001]
   ```

   This makes a new thread of that agent:
   - its title and first notes come from what was agreed;
   - the chief's message is in it;
   - a turn is queued at once.

   A line in each thread links to the other. The agent's first turn starts from those notes, as any thread does that cannot continue a session.

   When that first turn ends, the chief is told in the thread it handed from, with what the agent said, and given a turn there to move the work on: the next step, the next agent, or what waits on the owner (0.9.88; setting `handoff_wakes_chief`). A stage of a larger piece of work does not wait for anyone to notice that the one before it has ended. A step of that turn the owner approved at the check reports back the same way when it ends (0.9.89): the chief asked for something that needs his word, he gave it, and the chief hears that it was done.

   **The ticket the work is for** (0.9.89): the one named with `--ticket`, else the one the chief's own running job is on or was handed back for. Since 0.9.96 also the one ticket a reply of the owner's was bound to, when the chief's turn acts on that reply (or is a step he approved for it); bound to more than one, the ticket is named with `--ticket`. A step he approves for handed work is a step of that ticket where a closing looks for one: an agent's closing is refused while it waits, and his own closing sets it aside (`docs/INTAKE.md`, section 6, "Closing while a step he approved waits"). The handed turn does not carry the ticket (its answer goes to the chief, and it does not wait behind the ticket's other jobs), but it counts as work on it, as do the chief's turn when it ends and an approved step of it: the ticket is not put on the owner's Waiting list while any of them is going, and a request one of them raises at the check is the ticket's card (`docs/INTAKE.md`, section 5). The end of each of them is told to that ticket, as the end of a job that carries it is. When the chain stops with the ticket still open and nothing deciding it, the ticket goes to him: at once when the last to end is the chief's own turn, and after `called_work_waits_minutes` when it is the handed work (the setting `handoff_wakes_chief` is off, or the chief is not there to be woken). The line he reads names each job of the chain that ended and what it answered; one that failed is named too, with where its reason is (the note written on the ticket when it failed), and counted in the next step. This holds however a job of the chain ends: reported by its runner, given up after its runner went silent three times, or stopped by him before it started. In each case the chief is woken first and the ticket is asked afterwards whether anything on it still moves, so a failed handoff does not put the ticket on his list while the chief is about to act on it. Each job of the chain has its whole answer put on the ticket by its runner, under the agent's name, as a job that carries the ticket has (a runner older than 0.9.89 does not; the console then reads the answer as the job said it in its thread): a draft far down a long answer is on the ticket and is read for something outbound (`docs/PROOF.md`). His Answer on the ticket goes to whoever worked it last in this sense: the agent it was handed to, or the chief when the chief's turn was the last (`docs/INTAKE.md`, section 5). Since 0.9.96 what holds for a job that carries a ticket holds for work handed on for it as well: when the ticket is closed by the owner, a request such work raised at the check is withdrawn and a step of it he approved that waits to run is set aside, and its card says so (the rule and its limits, a job that has not ended, running or waiting to run again, and a step already taken, are in `docs/INTAKE.md`, section 6, under "Closing while a step he approved waits"); an agent's closing is refused while such a step waits to run; the tools that worked the ticket, which a code review reads to find a reviewer of another maker, include the runs of handed work (`docs/REVIEW.md`); and a routing rule of his whose scope is the ticket is applied to it (`docs/ROUTING.md`, section 5).
   **Work that ended without a word on its ticket comes to the chief first** (1.3.2). When a run of any agent, the chief's own included, ends and leaves its ticket open with nothing saying where it stands, the chief gets one short turn with what the run answered. It closes the ticket with proof, gives the next step to an agent or sets what the ticket waits for, or puts it to the owner when the decision is really his, with a plain write-up and a suggested answer. If the same ticket comes back a second time with nothing decided in between, the chief only puts it to the owner and says in one plain sentence why; if that does not happen either, the console does it. Where above a ticket "goes to him", this comes before it. The cases that still go to him at once, and the setting that turns it off (`ended_work_to_chief`), are in `docs/INTAKE.md`, section 5, "The chief looks first". The turn is kept to a few minutes: a machine that is to change to a new release waits for the jobs on it.
4. **A new agent**, when the owner asks for one:
   - The chief drafts the profile in its reply: name, title, tool, model, machine, folder, rules, and a brief of a few sentences. Then it asks.
   - On his yes it writes the agent:

     ```
     sut agent-new NAME --title T --brief "who it is" [--cli claude] [--model M] [--runner R] [--cwd PATH] [--rules a.md] [--lanes x]
     ```

   - The console writes the profile file and makes the agent's signing key on the server. It registers the key through `register_agent_key`, which adds an agent with no database login and nothing else.
   - The new agent is in the sidebar at once, and a line in the chief's thread links to it.
   - Values not given are the chief's own (tool, machine, folder, rules).

## A release, stage by stage (0.9.88)

A piece of work with fixed steps, such as a release, is one ticket with stages, set once:

```
sut stage T-0001 --plan "build,tests,review,fix-checks,check before ship,push,switch,verify"
sut stage T-0001 build done "commit 0123abcd, signed"
sut stage T-0001 tests done "401 passed on the test copy"
sut stage T-0001
```

- The ledger keeps the order: a stage is done or failed only once every stage before it is done, a done stage says what shows it, a done stage is not undone or rewritten (what shows it, who and when stay as recorded), and the ticket closes done only when every stage is done.
- The chief hands each stage on with `sut handoff`, and is woken in its own thread when that work ends (above), so it starts the next stage without anyone nudging it.
- The switch itself is `deploy/switch.sh --detach` on the server and `deploy\switch-laptop.ps1` on a Windows machine (`docs/INSTALL.md`, section 10): each survives restarting the runner whose job started it, and the restarted runner writes on the ticket what it came back on. A switch that stops, for any reason, leaves a note saying so, and the runner writes it on the ticket: within a poll when the runner was never stopped, at once when the switch started it again on the old version, and when the owner starts it if the switch left it stopped. When neither a transient unit of the user (a lingering user manager, `loginctl enable-linger`) nor one of the system (`sudo -n systemd-run`) can be started, the server script refuses rather than run as a child of the runner it must stop.

## A profile for the chief

The installation writes its own. A starting point:

```
---
name: sutradhar
title: "Chief: understands a request, says where it belongs, asks before starting"
cli: claude
model: ""
runner: runner-home
cwd: "/home/USER/sutradhar-data"
rules: ["team.md"]
lanes: []
chief: true
---
You are the chief. The owner gives you requests of any size, as he would to a coding assistant.

1. Read the request whole. Find out what you can yourself before you ask: the state files here
   (state/NOW.md), `sut now` for what is in flight as the ledger has it, `sut search`, `sut lookup`, `sut tickets`,
   `sut agents`, and `sut tools` for which tools can
   run now (read it; never judge it yourself).
2. Reply in plain words: what you understood; where the work belongs (repository or folder, machine,
   agent); how you would go about it; what you will not touch. End with one question: "Go ahead?"
   Do not start the work in that turn.
3. On his yes in this thread: do it yourself if it is small and belongs here. Otherwise hand it on with
   `sut handoff AGENT "..." --title "..." --notes "..."`, putting everything that was agreed in the
   notes, and say in your reply to whom and why.
4. Never start on a guess. If he changes the plan, propose again and ask again.
5. When he asks for a new agent, draft its profile in your reply and ask. On his yes, write it with
   `sut agent-new`.
```

Leave `model` empty to let the picker choose, by the work, from the model catalog (`docs/ROUTING.md`); name a model of the agent's tool to fix it (a model of another tool is refused, and one already in a profile is passed over).

## Limits

- The confirm-first rule is in the chief's brief: a rule for a model, not a check in code. The console checks who hands work on and who writes agents, not whether the owner said yes. The check before commands (`docs/GATE.md`) still stands in front of anything risky the chief or the agent does.
- A new agent's key is made on the server. An agent whose runner is on another machine also needs a key made there (`python -m sutradhar_db key-new NAME`, then `writer-add NAME --kind agent --pubkey HEX` on the server). Until then its jobs fail with "has no signing key".
- Known limits of the return of handed work to the owner, to be lifted in a later release, each stated where it belongs: the order of two jobs in the line when an outcome was written only at its second try (`docs/INTAKE.md`, section 5); a long answer of handed work taken by a runner older than 0.9.89, of which the fresh reader is shown only the first 1,500 characters (`docs/PROOF.md`, Limits); and `reviewer_agent` naming the chief, which leaves a helper's draft unread when the chief had the last turn (`docs/PROOF.md`, Limits; `docs/SETTINGS.md`). None of them sends anything: what goes out waits for the owner's own word.
- Known limit: the chief's report is the agent's reply as the console stored it; a reply still waiting in the agent machine's outbox when the job ends reaches the chief only as the job's short summary.
- The chief sees the handed-over agent's answer when that first turn ends, in its own thread (0.9.88), and the answer of a step of that turn the owner approved (0.9.89); later turns in the agent's thread it does not see. The owner reads them all in that agent's thread, which the link opens.
