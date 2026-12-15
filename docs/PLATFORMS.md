# Platform profiles: who drafts a post, who checks it

Status: built beside 0.9.89, released in 0.9.97. Code:
- `sutradhar_agent/platforms.py` (the profile's format, what makes one unusable, what the drafter and the checker are told);
- `sutradhar_console/app.py` (`api_draft`, `api_platforms`);
- `sutradhar_agent/cli.py` (`sut draft`, `sut platforms`).

Tests: `test_a_platform_profile_names_a_drafter_and_a_checker_of_another_maker` in `tests/test_routing.py`; `test_a_draft_for_a_platform_is_two_connected_jobs_and_posts_nothing` in `tests/test_console.py`.

## Why

- **The platform and its context decide, not one model.** A post is read by people, in one place, as the owner's own voice. Which model writes well for that place, and which one should judge the result, differs from place to place: a model that drafts freely may be the right drafter for one network and the wrong judge of how the draft will be read there. One model named for "posts" everywhere gets this wrong (the owner's word of 13 Dec 2026).
- **A draft is not judged by the model that wrote it.** A model reading its own draft agrees with it. The check is by another maker's model, told what to look for in that place.
- **Guardrails are followed for certain.** Nothing here posts. The draft and the check's verdict go to the owner; posting is a step of its own, and the check before commands holds it for his approval as it holds any post (`docs/GATE.md`).

## A profile

One file per place the owner posts to, in the data folder: `platforms/<name>.md`. Nothing about a real person or account is in this repository; the example is made up.

```
---
name: example-network
title: "Posts for the example network"
draft: grok
draft_model: ""
check: claude
check_model: ""
looks_for: ["social judgement: how a colleague or a client reads it", "facts: every number and name can be shown", "nothing from private life", "the network's own rules"]
---
First person, plain, no slogans. Short paragraphs. Never names a client. Never promises a date.
```

| Field | What |
|---|---|
| `name` | Equal to the file name: lower case letters, digits and hyphens |
| `title` | What the drafter and the checker are told the post is for |
| `draft` | The tool that writes the draft: `claude`, `codex` or `grok` |
| `draft_model` | Empty: the picker's model for that tool, by the work (`docs/ROUTING.md`). Else a model of that tool |
| `check` | The tool that reads the draft before the owner does. It must be another maker's than `draft` |
| `check_model` | As `draft_model`, for the checking tool |
| `looks_for` | What the check reads the draft for, one line each. At least one |
| the text under the header | The voice: how the owner sounds in this place and what he never says there. Given to both |

A profile is not used, and `sut platforms` says why, when: its check names the tool that drafts; `looks_for` is empty; a model is another tool's; the voice is missing; a tool is not one of the three. It is never used in part.

## How a draft is made

`sut draft PLATFORM "what the post is about" --ticket T-0001 [--as AGENT]`, by any agent asked for a post (an agent a runner starts is told of the command), or by the owner.

1. The console queues two jobs under one agent's name (the caller's, or `--as`) on the ticket, both in one step: either both are queued or neither, so a draft is never left with no check behind it. Both run with that agent's own brief and rules; only the tool differs. When the subject names a client or a project the owner keeps a card for, both are told the card (`docs/SUBJECTS.md`).
2. **The draft** runs on the profile's drafting tool. The agent is given the subject and the voice, writes the draft on the ticket as a note that begins `DRAFT (<platform>):`, marks the ticket as waiting for its check, and stops.
3. **The check** is connected to the draft through the ticket and is the later job of the two, and the queue is meant to start it only when the draft has ended (`docs/SURVIVE.md`). A known fault, found by a review and not yet fixed: when the draft is put back to wait for its tool (the tool's usage window is nearly full, or it is at its limit), the queue no longer keeps the check behind it. The check then starts, finds no draft on the ticket, says so and ends, and the draft that runs later reaches the owner with no verdict beside it. Nothing is posted without him either way. It runs on the profile's checking tool, reads the draft from the ticket against each line of `looks_for`, gives one verdict (`fine to post as it is`, or `change first` with each change), and puts the ticket in the owner's hands with it.
4. **The owner** reads the draft and the verdict on his Waiting list and says post, change or drop. A post he approves is an ordinary step: the agent that posts it is stopped by the check before commands, and his approval there lets that one step through.

Both jobs are told in the same words that nothing is posted, sent or published by them. That sentence is an instruction; what enforces it is the check before commands, which does not depend on the model reading it.

The tool for each job is fixed by the profile, as a tool chosen for one piece of work is (`docs/ROUTING.md`, section 5): no rule and no need of the work moves it. If that tool cannot run (out of credits, at its limit), the job is held for it, as any job is, and nothing else drafts or checks in its place.

## Limits

- The check before commands does not yet count `platforms/` among the owner's files it protects (`rules/`, `agents/`, `routines/`, the settings and the catalog are; `docs/GATE.md`). Until it does, an agent's write to a profile is not held for the owner, so a profile is his only as far as he reads it. What a profile cannot do either way: let anything post, since posting is held by the check whatever the profile says.
- There is no page in the console for making a profile or asking for a draft; the profile is a file, and the draft is asked for with `sut draft`.
- The draft reaches the check through the ticket. A drafter that does not write its note leaves the check nothing to read; the check then says so on the ticket and stops.
- The check gives a verdict and does not rewrite. A changed draft is a new `sut draft`, or the owner's own edit.
- A runner that keeps a working copy is not given the profiles: the console reads them on the server and puts what each job needs in the job itself.
