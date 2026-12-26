# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The Sutradhar console: the owner's one place to answer, ask and see.

Browser pages are for the owner (password, then a session cookie). The /api routes are
for runners and agents; each request is signed with the caller's own writer key.

Makes no model calls. It stores what was said and queues jobs; runners do the work.
"""
from __future__ import annotations

import base64
import contextlib
import datetime as dt
import hashlib
import html
import json
import logging
import os
import re
import threading
import time
import urllib.parse
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
from fastapi import Depends, FastAPI, Form, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from sutradhar_agent import gate, profiles
from sutradhar_agent import questions
from sutradhar_agent import routing
from sutradhar_db import export, signing, store

from sutradhar_agent import about, intake, limits, platforms, settings, subjects
from sutradhar_memory import load as memload, search as memsearch
from . import access, archive, auth, availability, background, commits, decisions, logs, files, his_words, proof, push, results, routines, second_look, toolpage, versions, jobrun, hearing
from sutradhar_agent import gittree, review
from sutradhar_agent.notes import take_notes

HERE = Path(__file__).resolve().parent
VERSION = (HERE.parent / "VERSION").read_text(encoding="utf-8").strip()
COOKIE = "sutradhar_session"

templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals["made"] = about.foot      # the foot of every page: what this is, who makes it, where its source is
# a submission id made with the page, so a form sent again with the page's script off is one write (0.9.88)
templates.env.globals["new_sub"] = lambda: str(uuid.uuid4())


class State:
    pool: ConnectionPool
    owner: signing.Writer
    console: signing.Writer
    auth: auth.OwnerAuth
    push: push.Sender
    routines: routines.Scheduler
    workers: background.Workers | None = None     # the background threads of this console, from its start to its end
    keys: dict = {}


S = State()


def load_keys() -> None:
    with S.pool.connection() as c:
        S.keys = {r["key_id"]: r for r in c.execute(
            "select k.key_id, k.writer, k.pubkey, w.kind from writer_keys k "
            "join writers w on w.name = k.writer where k.retired_at is null and w.retired_at is null")}


# ---------------------------------------------------------------- what the console does by itself
# Each is a task of its own (background.py): one that fails is logged with its name, counted and tried again at its
# next turn, and the ones beside it still run. Until 1.3.4 the two loops caught every error and said nothing: one
# fault in the minute's sweep would have stopped every part of it, every minute, with no line anywhere.

def sweep_once() -> None:
    """The minute's look at work that is not moving, in one transaction."""
    with S.pool.connection() as c:
        sweep(c, time.time())


def routines_once() -> None:
    S.routines.tick(dt.datetime.now(routines.zone()))


UNREAD_FILES: dict[str, int] = {}       # per pass of what search reads: how many files could not be read last time


def read_for_search(name: str, read, budget: int) -> str:
    """One pass of what search reads from the archive, every file its own transaction. A file that cannot be read
    does not stop the pass: how many could not is a note on the Settings page, and one log line when that number
    changes, which gives the count and nothing of the files."""
    bad = int(read(S.pool.connection, log=lambda s: None, budget=budget, keeper=True).get("failed", 0))
    if bad != UNREAD_FILES.get(name, 0):
        logs.line(f"background: {name}: {bad} file{'' if bad == 1 else 's'} could not be read this time",
                  logging.WARNING if bad else logging.INFO)
    UNREAD_FILES[name] = bad
    return f"{bad} file{'' if bad == 1 else 's'} could not be read." if bad else ""


def files_for_search() -> None:
    memload.sweep_docs(S.pool.connection)


def background_loops() -> list[tuple[str, float, list, bool]]:
    """(the loop's name, seconds between its turns, its tasks, whether the first turn comes at once). The times are
    the ones the console always kept: the sweep and what search reads every minute, Sutradhar's own files every
    five, the clock for routines twice a minute."""
    T = background.Task
    loops = [("housekeeping", 60, [T("sweep", "The check of work that is not moving",
                                     "work is not put back when a runner stops, and you are not told of a runner that is off "
                                     "or of a job that runs long", sweep_once)], False),
             ("routines", 25, [T("routines", "Starting routines", "no routine is started", routines_once)], True)]
    if os.environ.get("NG_NEXT_SUTRADHAR_MEMORY", "1") != "0":
        loops.append(("memory", 60, [
            T("memory", "Reading session history for search", "new session history is not found by search",
              lambda: read_for_search("memory", memload.sweep, 45)),
            T("usage", "Counting the tokens used", "the count of tokens used is not brought up to date",
              lambda: read_for_search("usage", memload.sweep_use, 15)),
            T("files", "Reading Sutradhar's own files for search", "changes to Sutradhar's own files are not found by search",
              files_for_search, every=5)], False))
    return loops


def background_said(task: background.Task, back: bool) -> None:
    """To the owner, once each: a piece of the console's own work keeps failing; it works again."""
    what = task.label[0].lower() + task.label[1:]
    if back:
        text, title = f"Background work is running again: {what}.", "Background work is running again"
    else:
        text = (f"Background work is failing: {what} has failed {task.failing} times in a row. Until it works again, {task.means}. "
                f"Settings, under Background work, shows when it last worked; each failure is in the console's log ({task.error}).")
        title = "Background work is failing"
    with S.pool.connection() as c:
        tell_owner(c, "", text, title=title, tag=f"background-{task.name}", urgent=not back)


def background_view() -> list[dict]:
    return S.workers.view() if S.workers else []


def stop_workers(timeout: float = 10.0) -> list[str]:
    """Ends this console's background threads and waits for them (at most `timeout` seconds in all), so that nothing
    of it uses the pool once the pool is closed. Safe to call again. Returns the names of threads still at work."""
    w, S.workers = S.workers, None
    return w.stop(timeout) if w else []


SEEN: dict = {}               # runner -> when it last asked for work
UP_SINCE = dt.datetime.now(dt.timezone.utc)     # when this console started
TOLD_DOWN: set = set()        # runners the owner has been told about, until they are back
TOLD_LIMIT: dict = {}         # (runner, cli, model) -> until when the owner need not be told again
WINDOWS: dict = {}            # (runner, cli, model, window) -> how full, as the runner last reported it
TOLD_WARN: dict = {}          # (runner, cli, model, window) -> the reset the owner was warned about
TOLD_REPEAT: dict = {}        # (runner, cli, error) -> until when a repeated failure need not be told again
STARTED = time.time()


def tell_owner(c, agent: str, text: str, ticket: str = "", title: str = "Sutradhar", tag: str = "", urgent: bool = False) -> None:
    """Something the system itself must say to the owner: in the thread of the face it concerns."""
    thread = f"agent/{agent}" if agent else "system"
    store.say(c, S.console, "owner", thread, text, ticket or "")
    S.push.notify(title, " ".join(text.split()), f"/talk/{agent}" if agent else "/activity", tag=tag or thread, urgent=urgent)


def settings_moved(c, by_page: bool = False) -> list[str]:
    """Says to him what changed in the settings other than by his own hand on the console (1.1.7): the settings are a file,
    and the check before commands cannot know every way to write one. `by_page`: he has just changed them there himself,
    so they are only remembered. Returns the sentences, for tests."""
    if settings.unreadable():
        return []
    now = settings.load()
    was = c.execute("select held from settings_seen for update").fetchone()
    if was and was["held"] == now:
        return []
    c.execute("insert into settings_seen (held) values (%s) on conflict (one) do update set held = excluded.held, at = now()", (Jsonb(now),))
    if by_page or not was:
        return []

    def flat(d: dict) -> dict:
        own = {("", k): v for k, v in d.items() if k != "runners"}
        return {**own, **{(r, k): v for r, vs in (d.get("runners") or {}).items() if isinstance(vs, dict) for k, v in vs.items()}}
    old, new = flat(was["held"]), flat(now)
    said = []
    for at in sorted(set(old) | set(new)):
        if old.get(at) != new.get(at):
            unit = isinstance((SETTING_ROWS.get(at[1]) or ("", "", ""))[2], str)
            shown = ["as it comes" if v in (None, "") else " ".join(x for x in in_units(at[1], v) if x) if unit else str(v)[:120]
                     for v in (old.get(at), new.get(at))]
            said.append(f"{(SETTING_ROWS.get(at[1]) or (at[1],))[0]}{' on ' + short_runner(at[0]) if at[0] else ''}: {shown[0]} -> {shown[1]}")
    if said:
        tell_owner(c, next((n for n, pr in profiles.all_profiles().items() if pr.chief), ""), "Settings were changed, and not on this console's page:\n" + "\n".join(f"- {x}" for x in said[:20])
                   + "\nIf that was not you or done at your word, set them back on the Settings page.", title="Settings changed", urgent=True)
    return said


def limits_now(c) -> list[dict]:
    """The tools that have reached their subscription's limit and still have work waiting for it:
    one entry for each tool on each runner, with how many jobs wait and when the first starts again.
    Read from the held jobs themselves, so it is true after a restart of the console too."""
    rows = c.execute("select result->>'held_by' as runner, result->>'held_cli' as cli, coalesce(result->>'held_model', '') as model, "
                     "coalesce(max(result->>'held_window'), '') as window, count(*) as jobs, min(not_before) as until "
                     "from jobs where state = 'queued' and not_before > now() and result ? 'held_cli' "
                     "group by 1, 2, 3 order by 1, 2, 3").fetchall()
    for r in rows:
        r["text"] = limit_text(r["cli"], r["runner"], r["jobs"], r["until"], r["model"], r["window"])
        r["models_offered"] = models_to_carry(c, r["runner"], r["cli"], r["model"])
    # A tool the record has out of credits or broken, with no work held for it (a review moved on, say), still has its
    # line: Try now is how it comes back when the runners' test calls are off (probe_tools no).
    held = {(r["runner"], r["cli"]) for r in rows}           # a tool with work held already has its line
    for t in c.execute("select runner, cli, model, state, since from tool_state where state in ('credits', 'broken') "
                       "order by runner, cli, model").fetchall():
        if (t["runner"], t["cli"]) in held:
            continue
        what = "is out of credits" if t["state"] == "credits" else "could not be run"
        rows.append({"runner": t["runner"], "cli": t["cli"], "model": t["model"], "window": "", "jobs": 0, "until": None,
                     "text": f"{tool_words(t['cli'], t['model'])} {what} on {t['runner']} since {when_words(t['since'])}; no "
                             "work waits for it, and no review is sent to it. " + (
                                 "A runner tests it by itself and it is used again once it answers." if settings.probes_on(t["runner"])
                                 else "Press Try now when it can run again.")})
    return rows


def carry_file() -> Path:
    return profiles.data_dir() / "state" / "carry-on.json"


def carries() -> list[dict]:
    """The owner's standing choices to carry work on with another tool while one is at its limit:
    [{"cli", "model", "tool", "until"}], those not yet past. Kept in the data folder, so a restart keeps them."""
    try:
        rules = json.loads(carry_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [r for r in rules if isinstance(r, dict) and float(r.get("until") or 0) > time.time()]


def carry_for(cli: str, model: str) -> str:
    """The tool the owner chose to carry on with for this CLI and model, or ""."""
    return carry_rule(cli, model)[0]


def carry_here(r: dict, cli: str, model: str, runner: str = "") -> bool:
    """Whether a kept choice is about this CLI and model, on this machine. One kept without a machine is for all of
    them; since 1.3.0 a choice names the machine it was made for, since a model can be free on one and out on another."""
    return (r.get("cli") == cli and availability.short(str(r.get("model") or "")) in ("", availability.short(model or ""))
            and (not runner or not r.get("runner") or r["runner"] == runner))


def carry_rule(cli: str, model: str, runner: str = "") -> tuple[str, str]:
    """The tool and the model the owner chose to carry on with for this CLI and model: ("", "") when none. The model
    is set only for a carry within the same subscription (Fable at its limit, carried on with Opus of the same
    account); for another tool it is "", and that tool's own choice of model stands. A model he has since put on the
    list of those never to use (`model_never`) is no choice any more."""
    for r in carries():
        if carry_here(r, cli, model, runner):
            tool, to_model = str(r.get("tool") or ""), str(r.get("to_model") or "")
            if to_model and not may_be_used(tool, to_model):
                return "", ""
            return tool, to_model
    return "", ""


def may_be_used(cli: str, model: str) -> bool:
    rows = [r for r in routing.catalog().get("models", []) if r.get("cli") == cli
            and availability.short(str(r.get("model") or "")) == availability.short(model)]
    return not rows or any(routing.usable(r) for r in rows)


def models_to_carry(c, runner: str, cli: str, model: str, most: int = 2) -> list[dict]:
    """The other models of the same subscription that a limit of one model leaves free, strongest first: those the
    catalog lists for the tool and lets be chosen (not retired, not on the never list), less any the record has out on
    this runner. None when the whole account is out (its other models are out with it)."""
    if not model:
        return []
    out = {availability.short(r["model"]) for r in c.execute(
        "select model from tool_state where runner = %s and cli = %s and state <> 'usable'", (runner, cli)).fetchall()}
    if "" in out:
        return []
    own = availability.short(model)
    rows = [r for r in routing.catalog().get("models", []) if r.get("cli") == cli and routing.usable(r)
            and availability.short(str(r.get("model") or "")) not in out | {own, ""}]
    rows.sort(key=lambda r: (-max([int(t) for t in r.get("tiers") or [0] if str(t).isdigit()] or [0]), -float(r.get("out") or 0)))
    return [{"model": str(r["model"]), "words": tool_words(cli, str(r["model"]))} for r in rows[:most]]


def carry_model_ok(c, runner: str, cli: str, model: str, to_model: str) -> bool:
    """Whether a model may be carried on with: one the line offers for this limit, on any runner when none is named."""
    runners = [runner] if runner else [r["runner"] for r in c.execute(
        "select distinct runner from tool_state where cli = %s", (cli,)).fetchall()] or [""]
    return any(to_model in {m["model"] for m in models_to_carry(c, r, cli, model, most=99)} for r in runners)


def he_said_wait(cli: str, model: str, runner: str = "") -> bool:
    """He ended a carry for this CLI and model while `limit_moves_work` is on: its work waits for the reset."""
    return any(r.get("wait") and carry_here(r, cli, model, runner) for r in carries())


def next_to_carry(c, runner: str, cli: str, model: str) -> tuple[str, str]:
    """What the work of a tool at its limit goes on with by itself (`limit_moves_work`; 1.2.9): the strongest other model
    of the same subscription that is free on this runner; with "any", when the whole subscription is out, the first
    other tool this runner has run and that is free. ("", ""): nothing is, and the work waits."""
    how = settings.get("limit_moves_work")
    if how not in ("model", "any") or he_said_wait(cli, model, runner):
        return "", ""
    same = models_to_carry(c, runner, cli, model, most=1)
    if same:
        return cli, same[0]["model"]
    if how == "any":
        for t in TOOLS_OFFERED:
            if t != cli and not availability.blocks(c, t, "", runner)[0] and c.execute(
                    "select 1 from tool_state where runner = %s and cli = %s and state = 'usable' limit 1", (runner, t)).fetchone():
                return t, ""
    return "", ""


# A job the owner gave to a model other than the one that wrote a rejected change is never moved by a limit: the one it
# would go on with may be the writer. It waits.
NOT_MOVED = "not coalesce((payload->>'other_model')::boolean, false)"


def carry_on(c, cli: str, model: str, tool: str, to_model: str, until: float | None = None, by: str = "", runner: str = "") -> int:
    """Work of this CLI and model goes on with another until the reset: the held jobs now, new work as it comes. On one
    machine when one is named."""
    mine = ("state = 'queued' and not_before > now() and result->>'held_cli' = %s and coalesce(result->>'held_model', '') = %s "
            "and (%s = '' or result->>'held_by' = %s) and " + NOT_MOVED)
    held = c.execute("select max(not_before) as u from jobs where " + mine, (cli, model, runner, runner)).fetchone()["u"]
    moved = c.execute("update jobs set not_before = now(), payload = (payload - 'model') || jsonb_build_object('cli', %s::text) "
                      "|| (case when %s = '' then '{}'::jsonb else jsonb_build_object('model', %s::text) end), "
                      "result = result || jsonb_build_object('carried_from', %s::text) where " + mine,
                      (tool, to_model, to_model, f"{cli} {model}".strip(), cli, model, runner, runner)).rowcount
    ends = max([x for x in (held.timestamp() if held else None, until) if x] or [time.time() + 7 * 86400])
    save_carries([r for r in carries() if not same_carry(r, cli, model, runner)] + [
        {"cli": cli, "model": model, "tool": tool, **({"to_model": to_model} if to_model else {}),
         **({"runner": runner} if runner else {}), **({"by": by} if by else {}), "until": ends, "set_at": time.time()}])
    return moved


def same_carry(r: dict, cli: str, model: str, runner: str = "") -> bool:
    return (r.get("cli") == cli and availability.short(str(r.get("model") or "")) == availability.short(model or "")
            and (not runner or str(r.get("runner") or "") in ("", runner)))


def carry_back(c, r: dict) -> int:
    """He stopped a carry: the jobs it moved that no runner has taken go back to their own model and wait for its reset
    (until a review of 1.2.9 they stayed ready to run on the other one). Returns how many."""
    cli, model = str(r.get("cli") or ""), str(r.get("model") or "")
    return c.execute(
        "update jobs set not_before = to_timestamp(%s), payload = (payload - 'model') || jsonb_build_object('cli', %s::text) "
        "|| (case when %s = '' then '{}'::jsonb else jsonb_build_object('model', %s::text) end), "
        "result = (result - 'carried_from' - 'carried_reason') || jsonb_build_object('held', 'the owner stopped its work on another model', "
        "'held_cli', %s::text, 'held_model', %s::text, 'held_by', coalesce(result->>'held_by', runner, '')) "
        "where state = 'queued' and lower(result->>'carried_from') = lower(%s) and (%s = '' or coalesce(result->>'held_by', runner, '') = %s)",
        (float(r["until"]), cli, model, availability.short(model), cli, model, f"{cli} {model}".strip(),
         str(r.get("runner") or ""), str(r.get("runner") or ""))).rowcount


def save_carries(rules: list[dict]) -> None:
    f = carry_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(rules, indent=1), encoding="utf-8")
    os.replace(tmp, f)


def warnings_now() -> list[dict]:
    """Usage windows that are nearly full but not yet out, as the runners last reported them."""
    now = time.time()
    out = []
    for (runner, cli, model, window), w in sorted(WINDOWS.items()):
        if w["used"] >= limits.WARN_AT and not w["stopped"] and w["resets_at"] > now:
            at = when_words(dt.datetime.fromtimestamp(w["resets_at"], dt.timezone.utc))
            out.append({"text": f"{tool_words(cli, model)} is at {round(w['used'] * 100)}% of its {window} limit on {runner}. "
                                f"It resets at about {at}."})
    return out


def tool_words(cli: str, model: str = "") -> str:
    """"claude", "Fable" -> "claude Fable"; the model is left out when there is none or it is the CLI itself."""
    return f"{cli or 'A model CLI'}{' ' + model if model and model.lower() != (cli or '').lower() else ''}"


def when_words(at: dt.datetime) -> str:
    """A time the owner reads: the clock today, the day and the clock if not today."""
    local, today = at.astimezone(routines.zone()), dt.datetime.now(routines.zone()).date()
    return local.strftime("%H:%M") if local.date() == today else local.strftime("%a %d %b, %H:%M")


def limit_text(cli: str, runner: str, jobs: int, until: dt.datetime, model: str = "", window: str = "") -> str:
    at = when_words(until)
    return (f"{tool_words(cli, model)} has reached its {window + ' ' if window else ''}usage limit on {runner or 'a runner'}. "
            f"{jobs} job{'' if jobs == 1 else 's'} wait{'s' if jobs == 1 else ''} for it and start{'s' if jobs == 1 else ''} again "
            f"by {'itself' if jobs == 1 else 'themselves'} at about {at} (one your answer started that already changed its ticket comes "
            "back to you instead).")


def sweep(c, now: float) -> dict:
    """Once a minute: put back jobs whose runner stopped answering, and say what the owner
    should know about work that is not moving. Returns what it did, for tests."""
    did = {"requeued": c.execute("select requeue_stale_jobs(%s::interval) as n", (f"{min(max(1, settings.get('stale_job_minutes')), YEAR_SECONDS // 60)} minutes",)).fetchone()["n"],
           "gave_up": 0, "down": []}
    did["closed"] = close_what_runs_everywhere(c)
    # A job that was given up after three attempts: said once, in the face's thread.
    for j in c.execute("select id, agent, ticket_id, kind, payload from jobs where state = 'failed' "
                       "and result->>'error' like 'runner stopped answering%%' and result->>'told' is null").fetchall():
        what = (j["payload"] or {}).get("routine") or j["kind"]
        tell_owner(c, j["agent"] or "", f"A {what} job for {j['agent'] or 'an agent'} was given up: the runner stopped answering "
                   "three times while working on it. Nothing more will happen to it unless it is started again.", j["ticket_id"] or "")
        c.execute("update jobs set result = result || '{\"told\": true}'::jsonb where id = %s", (j["id"],))
        job_ended(c, j["id"], "failed", {"error": "the runner stopped answering three times while working on it"})
        did["gave_up"] += 1
    # His Answer's job not yet started on a ticket closed since by a way that did not stop it: stopped now.
    did["stopped"] = closed_stops_answers(c)
    did["silent"] = silent_jobs(c)
    hearing.clean(c)
    # A job running longer than the owner's mark: he is told once, with what it is doing now, and that he can stop it.
    did["long"] = long_jobs(c)
    # A request for his word about a step of work on a ticket that has been closed since: withdrawn, so a tap on it
    # later starts nothing (the work it was part of is over).
    did["stale"] = stale_approvals(c)
    did["told"] = tell_cards(c)
    did["settings"] = settings_moved(c)
    tell_sign_ins()
    did["unsigned"] = unsigned_rules(c)
    did["back"] = results_left(c)
    # An ended job whose ticket could not hear of it then: tried again now.
    for j in c.execute("select id, state, result from jobs where result->>'outcome_due' = 'true' "
                       "and state in ('done', 'failed')").fetchall():
        bring_back(c, j["id"], j["state"], j["result"] or {})
    did["settled"] = settled_turns(c)
    # An ended job whose outcome waited on other work on its ticket that is no longer moving: the ticket comes back.
    did["released"] = release_waits(c)
    # A review whose job ended without its result (given up, failed) does not stand as running.
    for r in c.execute("update code_reviews r set state = 'failed', why = 'its job ended without a result', done_at = now() "
                       "from jobs j where j.id = r.id and j.state in ('failed', 'cancelled') and r.state in ('waiting', 'running') "
                       "returning r.ticket_id").fetchall():
        store.append(c, S.console, r["ticket_id"], "ticket.note", {"text": "The review did not finish: its job ended without a "
                     "result. Ask for it again with sut review."})
    # A runner that has stopped asking for work while work waits for it.
    waiting = c.execute("select runner, count(*) as n, min(not_before) as oldest from jobs where state = 'queued' "
                        "and runner is not null and not_before < now() - interval '10 minutes' group by runner").fetchall()
    for w in waiting:
        quiet = now - SEEN.get(w["runner"], STARTED)
        # A runner that is working is not off: one whose places are all taken, or that a switch of its machine has asked
        # to take no new job, may ask for nothing for a long time while its jobs go on saying they are alive (a review
        # of 0.9.89: a switch that waited 12 minutes for a long job had him told "the machine may be off").
        working = quiet > settings.get("runner_quiet_seconds") and c.execute(
            "select 1 from jobs where state = 'claimed' and claimed_by = %s and heartbeat_at > now() - make_interval(secs => %s) "
            "limit 1", (w["runner"], settings.get("runner_quiet_seconds"))).fetchone()
        if quiet > settings.get("runner_quiet_seconds") and not working and w["runner"] not in TOLD_DOWN:
            TOLD_DOWN.add(w["runner"])
            tell_owner(c, "", f"{w['runner']} has not asked for work for {int(quiet // 60)} minutes and {w['n']} job(s) wait for it. "
                       "The machine may be off, asleep or without network. The jobs stay queued and start by themselves when it is back.")
            did["down"].append(w["runner"])
    return did


def silent_jobs(c) -> int:
    """A run that went quiet in work that may have changed something, and has stayed quiet: the owner is told once that it
    waits, for what, and that he can go on without it. (Most come back before that: a restart, a dropped network.)"""
    rows = c.execute("update jobs set result = coalesce(result, '{}'::jsonb) || '{\"silent_told\": true}'::jsonb where state = 'claimed' "
                     "and silent_since < now() - make_interval(secs => %s) and not coalesce(result, '{}'::jsonb) ? 'silent_told' "
                     "returning id, agent, ticket_id, kind, claimed_by, silent_since, payload->>'routine' as routine",
                     (settings.get("runner_quiet_seconds"),)).fetchall()
    for j in rows:
        machine = (j["claimed_by"] or "").removeprefix("runner-")
        tell_owner(c, j["agent"] or "", f"{machine} went quiet at {when_words(j['silent_since'])} while {j['agent'] or 'a job'} was at work there"
                   f"{' on ' + j['routine'] if j['routine'] else ''}. Whether that work has ended is not known, so it is not started a second "
                   f"time. It goes on by itself when {machine} answers. If you do not want to wait, press \"Go on without it\": "
                   f"/activity#job-{j['id']}", j["ticket_id"] or "", title=f"Work waits for {machine}")
    return len(rows)


def said_repeat(c, who: str, jid, error: str) -> None:
    """Never silent: a tool that keeps failing on one runner with the same message, which is not a
    usage limit Sutradhar knows, is told to the owner once, so that it is not found days later."""
    key_text = re.sub(r"\d+", "#", " ".join(error.split()))[:80]
    if not key_text:
        return
    run = c.execute("select cli from runs where job_id = %s order by started_at desc limit 1", (jid,)).fetchone()
    cli = run["cli"] if run else ""
    same = [r for r in c.execute(
        "select result->>'error' as e from jobs where state = 'failed' and claimed_by = %s and finished_at > now() - interval '30 minutes'",
        (who,)).fetchall() if re.sub(r"\d+", "#", " ".join(str(r["e"] or "").split()))[:80] == key_text]
    key = (who, cli, key_text)
    if len(same) >= 2 and TOLD_REPEAT.get(key, 0) < time.time():
        TOLD_REPEAT[key] = time.time() + 6 * 3600
        tell_owner(c, "", f"{cli or 'A model CLI'} on {who} has failed {len(same)} times in 30 minutes with the same message, which is not "
                   f"a usage limit Sutradhar knows: {error[:200]} . The jobs are marked failed and are not tried again. If this is a limit, "
                   "say so and its words are added; meanwhile another model or tool can be picked for a message.",
                   title=f"{cli or 'A model CLI'} keeps failing on {who}", tag=f"repeat-{who}-{cli}", urgent=True)


def long_jobs(c) -> int:
    """Jobs running longer than `long_job_minutes` (0: never told): the owner is told once each, with what the job is
    doing now and where to stop it. A job has no time limit when job_timeout_seconds is 0, so this is how he knows."""
    mark = settings.get("long_job_minutes")
    if mark <= 0:
        return 0
    rows = c.execute("select id, agent, ticket_id, kind, claimed_by, claimed_at, payload, result->>'step' as step from jobs "
                     "where state = 'claimed' and claimed_at < now() - make_interval(mins => %s) "
                     "and not coalesce(result ? 'long_told', false)", (min(mark, YEAR_SECONDS // 60),)).fetchall()
    for j in rows:
        what = j["ticket_id"] or (j["payload"] or {}).get("routine") or j["kind"]
        tell_owner(c, j["agent"] or "", f"{j['agent'] or 'A job'} has been working on {what} on {j['claimed_by']} for "
                   f"{_for((dt.datetime.now(dt.timezone.utc) - j['claimed_at']).total_seconds())}. "
                   + (f"It goes on until it ends; what it is doing now, and Stop, are on its line: [Activity](/activity#job-{j['id']})."
                      if runner_can_stop(j["claimed_by"] or "") else
                      f"It goes on until it ends. Its runner is older than {'.'.join(map(str, STOP_SINCE))} and cannot stop it "
                      "from the console; stop that runner on its machine if it should not go on."),
                   j["ticket_id"] or "", title=f"{j['agent'] or 'A job'} is running long", tag=f"long-{j['id']}")
        c.execute("update jobs set result = coalesce(result, '{}'::jsonb) || '{\"long_told\": true}'::jsonb where id = %s", (j["id"],))
    return len(rows)


STALE_WHY = "withdrawn: its ticket {tid} was closed before it was answered, so the step it asked for is not started"


def stale_approvals(c, aid: uuid.UUID | None = None) -> int:
    """Open requests whose job has ended and was on a ticket that is done or dropped: the work they were part of is
    over, so each is withdrawn with the reason, and a tap on its card starts nothing. A job still running keeps its
    request open (one that closed its ticket and then asked for its last action; since 0.9.86, and so for a ticket
    closed by anyone while the job runs: a stated limit). One request (`aid`), or every one.
    The tickets a job is on: the one it carries, the one it is marked as for, those a reply of his was bound to (until
    0.9.96 only the first, so a request of handed work outlived its ticket). One action cannot be cut down to the
    tickets that are left: with several, the closing of any one of them withdraws the request."""
    mine = ("(t.id = j.ticket_id or t.id = j.payload->>'for_ticket' or (j.kind = 'talk' "
            "and j.created_by = 'owner' and j.payload->'bound' @> jsonb_build_array(jsonb_build_object('id', t.id))))")
    return c.execute(
        "update approvals a set state = 'withdrawn', decided_at = now(), answer = replace(%s, '{tid}', x.tid) "
        "from jobs j join lateral (select t.id as tid from tickets t where t.status in ('done', 'dropped') and " + mine + " "
        "order by t.id limit 1) x on true "
        "where a.state = 'pending' and a.job_id = j.id and j.state not in ('queued', 'claimed') "
        "and (%s::uuid is null or a.id = %s::uuid)",
        (STALE_WHY, aid, aid)).rowcount


def device_gone(label: str) -> None:
    """A device's browser no longer takes notifications (it was unsubscribed, reset or uninstalled): it is
    taken off the list, and the owner is told, on the devices left and on the Activity page."""
    with S.pool.connection() as c:
        tell_owner(c, "", f"A device stopped taking Sutradhar's notifications and was taken off the list: {label[:90] or 'a browser'}. "
                   "Nothing more will reach it until notifications are turned on again from that device (Settings, Notifications).",
                   title="A device stopped taking notifications", tag="device-gone", urgent=True)


def push_contact() -> str:
    """How a push service can reach whoever runs this console: the console's public address."""
    conf = access.settings()
    return f"https://{conf['hostname']}" if conf else "https://localhost"


def startup() -> None:
    logs.setup()
    logs.line(f"console: {about.line()}")
    S.console = signing.load_writer("console")
    S.owner = signing.load_writer("owner")
    S.fetch = proof.url_answers            # how a web address in evidence is checked; tests replace it
    S.auth = auth.OwnerAuth()
    S.pool = ConnectionPool(
        kwargs=dict(host=os.environ.get("NG_NEXT_SUTRADHAR_DB_HOST", "127.0.0.1"),
                    port=int(os.environ.get("NG_NEXT_SUTRADHAR_DB_PORT", "5432")),
                    dbname=store.default_db(), user=S.console.role, password=S.console.password,
                    row_factory=dict_row, options="-c search_path=sutradhar"),
        min_size=1, max_size=6, open=True)
    load_keys()
    try:                                # how full each window was, as last reported: a restart keeps it (migration 0026)
        with S.pool.connection() as c:
            WINDOWS.update(availability.all_windows(c))
    except psycopg.Error as e:
        logs.warn(f"console: usage windows on record could not be read: {e}")
    S.push = push.Sender(S.pool, push_contact, on_gone=device_gone)
    S.routines = routines.Scheduler(queue_routine)
    S.workers = background.Workers(tell=background_said, tell_after=lambda: settings.get("background_tell_after"))
    S.workers.own(S.push)
    for name, seconds, tasks, at_once in background_loops():
        S.workers.loop(name, seconds, tasks, at_once)
    S.workers.start()


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI):
    startup()
    try:
        yield
    finally:
        stop_workers()                  # first the threads that use the pool, then the pool
        S.pool.close()


app = FastAPI(title="Sutradhar", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


# ---------------------------------------------------------------- the public name

@app.middleware("http")
async def public_name_needs_access(request: Request, call_next):
    """A request that came through Cloudflare (it is addressed to the public name, or
    carries Cloudflare's headers) must carry a valid Access statement for the owner.
    Checked here on every such request, whatever the Access rule says. Requests on the
    private networks are not affected and sign in as before."""
    conf = access.settings()
    h = request.headers
    host = (h.get("host") or "").rsplit(":", 1)[0].lower()
    token = h.get("cf-access-jwt-assertion")
    if token or "cf-ray" in h or (conf and host == conf["hostname"]):
        if not conf:
            return JSONResponse({"detail": "sign-in through Cloudflare Access is not set up on this console"}, status_code=403)
        try:
            request.state.access_owner = access.admit(token or "", conf, log=logs.line)
        except ValueError as err:
            return JSONResponse({"detail": f"refused: {err}"}, status_code=403)
    return await call_next(request)


def public_only() -> bool:
    """True when sign-in is through the public name only and the console's own password is off."""
    conf = access.settings()
    return bool(conf) and not conf["password_login"]


def password_off(request: Request):
    """For the password pages: where to send the browser instead, or None."""
    if via_access(request):
        return RedirectResponse("/waiting", status_code=303)
    if public_only():
        return RedirectResponse(f"https://{access.settings()['hostname']}/", status_code=303)
    return None


def via_access(request: Request) -> bool:
    return bool(getattr(request.state, "access_owner", ""))


# ---------------------------------------------------------------- owner session

class NeedLogin(Exception):
    pass


@app.exception_handler(NeedLogin)
def need_login(request: Request, exc: NeedLogin):
    if public_only():
        return RedirectResponse(f"https://{access.settings()['hostname']}{request.url.path}", status_code=303)
    return RedirectResponse("/setup" if S.auth.setup_pending() else "/login", status_code=303)


def owner(request: Request) -> str:
    if not via_access(request) and (public_only() or not S.auth.valid(request.cookies.get(COOKIE))):
        raise NeedLogin()
    if request.method == "POST":
        origin = request.headers.get("origin")
        if origin and origin.split("://", 1)[-1] != request.headers.get("host"):
            raise HTTPException(403, "cross-site request refused")
    return "owner"


def page(request: Request, name: str, **ctx) -> HTMLResponse:
    with S.pool.connection() as c:
        n = c.execute("select (select count(*) from tickets where status = 'waiting-owner' and " + not_later() + ") + "
                      "(select count(*) from approvals where state = 'pending') as n").fetchone()["n"]
        held = limits_now(c)
        side = sidebar(c)
        side["setup_left"] = ctx["left"] if "left" in ctx and "steps" in ctx else steps_left(c, side["agents"])
    carrying = [{**r, "text": f"Work for {tool_words(r['cli'], r.get('model', ''))} is carried on with "
                             f"{tool_words(r['tool'], r.get('to_model', ''))} until about "
                             f"{when_words(dt.datetime.fromtimestamp(r['until'], dt.timezone.utc))}, "
                             + ("by itself, as your settings say." if r.get("by") == "setting" else "by your choice.")} for r in carries() if r.get("tool")]
    return templates.TemplateResponse(request, name, {"waiting_count": n, "version": VERSION, "server_name": settings.server(),
                                                      "limits": held, "warnings": warnings_now(), "carrying": carrying,
                                                      "sign_ins": sign_ins_now() if name != "tools.html" else [],
                                                      "settings_broken": settings.unreadable(), "zone_bad": routines.zone_problem(),
                                                      "catalog_bad": routing.catalog_unreadable(),
                                                      "broken_on": broken_files(),
                                                      "tools_offered": TOOLS_OFFERED, "side": side, "usage": usage_now(),
                                                      "grown": request.query_params.get("grown", ""),
                                                      "had": request.query_params.get("had", "").split("."),
                                                      "ticked": request.query_params.get("on", "").split("."), **ctx})


# ---------------------------------------------------------------- the frame of every page
# A sidebar of agents (pinned first, then by last activity), the page in the centre, and on an
# agent's thread a panel of that agent. See docs/CONSOLE.md.
AWAKE_FOR = 30                 # seconds since a runner last asked for work: it is awake (they ask every few seconds)
ASLEEP_FOR = 3 * 3600          # after that and up to this it is asleep (a laptop closed); after this, down
COLOURS = ("#8a5a2b", "#3d5a80", "#6b4c7a", "#2f6b3d", "#7a6a2b", "#80423d", "#3f6b6b", "#5a5f2b")
# as app.js links a path in a message: a path on the server, or a file on a Windows machine (its name ends in an
# extension; a folder is not a file to open), whose page asks that machine for it (0.9.97)
FILE_NAMED = re.compile(r"`((?:~|/home/[a-z0-9_-]+)/(?:[^\s`\"'<>|]+|[^\n`\"'<>|]+/[^\n`\"'<>|/]+\.[A-Za-z0-9]{1,8})"
                        r"|(?:\\\\\?\\)?[A-Za-z]:[\\/](?:[^`\n]*[\\/])?[^`\n\\/]+\.[A-Za-z0-9]{1,8})`", re.I)


def pins_file() -> Path:
    return profiles.data_dir() / "state" / "pins.json"


def pinned() -> list[str]:
    """The agents the owner pinned to the top of the sidebar, in the order he pinned them."""
    try:
        names = json.loads(pins_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [str(n) for n in names if isinstance(n, str)] if isinstance(names, list) else []


PINNING = threading.Lock()      # two pins at once (two tabs) must not lose one of them


def save_pins(names: list[str]) -> None:
    f = pins_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f".pins-{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(names), encoding="utf-8")
    os.replace(tmp, f)


def ago(at: dt.datetime | None, now: dt.datetime | None = None) -> str:
    """How long ago, in the fewest characters: "now", "5m", "3h", "2d", "7 Dec"."""
    if not at:
        return ""
    s = ((now or dt.datetime.now(dt.timezone.utc)) - at).total_seconds()
    if s < 60:
        return "now"
    if s < 3600:
        return f"{int(s // 60)}m"
    if s < 86400:
        return f"{int(s // 3600)}h"
    if s < 7 * 86400:
        return f"{int(s // 86400)}d"
    local = at.astimezone(routines.zone())
    return f"{local.day} {local:%b}"


templates.env.globals["ago"] = ago
templates.env.filters["short_runner"] = lambda name: str(name or "").removeprefix("runner-")
# each machine as he calls it: the server by its name, any other by its runner's name without "runner-"
templates.env.filters["machine_words"] = lambda text: re.sub(r"\brunner-[\w.-]*\w", lambda m: machine_name(m.group(0)), str(text or ""))

# What a page says in place of the ledger's own short words (0.9.90). The short word stays in the record and beside it.
PLAIN_ACTIONS = {
    "delete.files": "delete files", "delete.temp": "delete temporary files", "delete.container": "remove a container or an image, or delete files inside a container",
    "delete.remote": "delete something on another machine or service", "delete.git": "discard work in a repository",
    "delete.data": "delete data in a database", "pay": "pay or buy something", "protect.keys": "read the keys that sign your word", "protect.rules": "change a protected file (rules, settings or the check itself)",
    "production.dns": "change DNS records", "production.service": "stop, start or change a running service",
    "production.deploy": "change what runs on a machine",
    "post.public": "post or send something to other people (a pull request, an issue, a post, a mail)",
    "post.message": "send a message to someone", "post.code": "send code or a package out, or make a repository (a push, a publish, a release)",
    "trust.folder": "open a session in a folder it has not used before",
    "tool.account": "sign a tool in or out, or change its version",
}
PLAIN_STATUS = {"waiting-owner": "Waiting on you", "waiting-outside": "Waiting on someone else", "open": "In hand",
                "done": "Done", "dropped": "Dropped"}
PLAIN_RULE = {"ask twice": "needs your yes twice", "always ask": "needs your yes each time", "never ask": "runs without asking"}
templates.env.filters["plain_action"] = lambda t: PLAIN_ACTIONS.get(str(t), str(t).replace(".", " "))
templates.env.filters["card_stamp"] = lambda a: (f"{a['state']}-{a['confirmations']}" + (f"-v{a['version']}" if a["version"] > 1 else "")
                                                   + ("-working" if a.get("working") and a["state"] == "pending" else "")
                                                   + (f"-said{len(a['report'])}" if a.get("report") else "")
                                                   + ("-asked" if a.get("question") else "") + ("-chosen" if a.get("wanted") else "")
                                                   + (f"-{a['offer']['id'][:8]}-{a['offer']['state']}" if a.get("offer") else ""))
templates.env.filters["plain_kinds"] = lambda ks: " and ".join(dict.fromkeys(PLAIN_ACTIONS.get(k, k) for k in ks or []))
templates.env.tests["always_kind"] = lambda k: his_words.always(str(k))
templates.env.tests["named_kind"] = lambda k: second_look.named() and str(k) in second_look.NAMED
templates.env.filters["plain_status"] = lambda s: PLAIN_STATUS.get(str(s), str(s))
templates.env.filters["plain_rule"] = lambda s: PLAIN_RULE.get(str(s), str(s))
templates.env.filters["you"] = lambda name: "You" if str(name) == "owner" else str(name)
templates.env.filters["whole"] = lambda v: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, indent=1)
templates.env.filters["plain_job"] = lambda s: {"queued": "waiting", "claimed": "running"}.get(str(s), str(s))


def day_of(text) -> dt.date | None:
    """The day a field of a ticket names, when it starts with one (2026-12-03); a field in other words names none."""
    try:
        return dt.date.fromisoformat(str(text or "").strip()[:10])
    except ValueError:
        return None


def ago_words(day: dt.date | None, today: dt.date) -> str:
    if not day:
        return ""
    n = (today - day).days
    if n < 0:
        return day.strftime("%d %b").lstrip("0")
    if n < 2:
        return ("today", "yesterday")[n]
    if n < 14:
        return f"{n} days ago"
    if n < 60:
        return f"{n // 7} weeks ago"
    return f"{n // 30} months ago" if n < 365 else day.strftime("%d %b %Y").lstrip("0")


def due_words(day: dt.date | None, today: dt.date) -> tuple[str, bool, bool]:
    """(the words, it is late, it is soon: late or within a week)."""
    if not day:
        return "", False, False
    n = (day - today).days
    if n < 0:
        return (f"{-n} day{'s' if n < -1 else ''} late", True, True)
    if n < 2:
        return (("due today", "due tomorrow")[n], False, True)
    return (f"due in {n} days", False, True) if n <= 7 else ("due " + day.strftime("%d %b").lstrip("0"), False, False)


# A ticket he put off with "Later" is not on his list, and not in its count, until its day has come (1.0.1).
def today_iso() -> str:
    """Today in the installation's time zone (`timezone` in the settings): the one clock a day is read by."""
    return dt.datetime.now(routines.zone()).date().isoformat()


def not_later() -> str:
    """SQL that is true of a ticket not put off, or whose day has come, by the installation's own day. Until a
    review of 1.0.1 the day was written by the console's clock and read by the database's and by the settings', three
    clocks that can differ for hours around midnight."""
    return "(coalesce(fields->>'later_until', '') = '' or fields->>'later_until' <= '" + today_iso() + "')"


def choices_of(v) -> list[str]:
    """The fixed answers an agent gave with its question (1.0.1): a list, or one line with " | " between them. Two to
    four, each short. Anything else is no choices, and the row has its box as before."""
    items = v if isinstance(v, list) else str(v or "").split("|")
    out = list(dict.fromkeys(" ".join(str(x).split())[:40] for x in items if str(x).strip()))
    return out if 2 <= len(out) <= 4 else []


# The next step of a ticket whose work ended without saying where it stands, in words (1.2.6), and the line it replaces.
OUTCOME_WORDS = "The work on this ended without saying whether it is finished{more}. What it did is in the note below: say what happens next."
# ... and of one the chief had first (1.3.2): given back to him after it came back twice with nothing settled in between.
TWICE_WORDS = ("This came back to the chief twice and nothing was settled. What was done is in the note below: "
               "say what happens next.")
OLD_OUTCOME = re.compile(r"Read the outcome of job [0-9a-f]{8}\b.* and say what next$")


def waiting_row(r: dict, today: dt.date) -> dict:
    """A ticket as the waiting list shows it: what the page sorts and filters by, and the words for when."""
    asked, due = day_of(r.get("asked")), day_of(r.get("due"))
    words, late, soon = due_words(due, today)
    if not due and str(r.get("due") or "").strip():        # a due field in other words ("after the supplier confirms") is shown as written
        words = "due " + " ".join(str(r["due"]).split())
    num = re.sub(r"\D", "", str(r["id"]))
    # a lane, a title or a need the ledger holds as nothing is drawn as nothing: one such ticket must not break the page
    r = {**r, "lane": str(r.get("lane") or ""), "title": str(r.get("title") or ""), "needs": str(r.get("needs") or "")}
    if OLD_OUTCOME.match(r["needs"]):       # written before 1.2.6, and still on its ticket
        r["needs"] = OUTCOME_WORDS.format(more="")
    return {**r, "asked_on": asked.isoformat() if asked else "", "asked_words": ago_words(asked, today),
            "due_on": due.isoformat() if due else "", "due_words": words, "due_late": late, "due_soon": soon,
            "num": int(num) if num else 0, "choices": choices_of(r.get("choices")),
            # a write-up the ledger would not take now is not drawn (one written by hand into the store, an old form)
            "brief": r.get("brief") if r.get("brief") and not brief_refused(r["id"], r.get("brief")) else None,
            "brief_old": bool(r.get("brief_old")),
            # put off until a day still to come; on that day it is on the list again
            "later": str(r.get("later_until") or "") if str(r.get("later_until") or "") > today.isoformat() else ""}
templates.env.globals["own_model"] = lambda a: routing.own_model(a.cli or "claude", a.model)   # never another tool's


def runner_state(runner: str, now: float | None = None) -> str:
    """"awake", "asleep" or "down" from when the runner last asked for work; "" for an agent with no runner.
    Right after the console starts nothing has asked yet: every runner reads as asleep until it does."""
    if not runner:
        return ""
    quiet = (now or time.time()) - SEEN.get(runner, STARTED - AWAKE_FOR)
    return "awake" if quiet <= AWAKE_FOR else "asleep" if quiet <= ASLEEP_FOR else "down"


STATE_WORDS = {"awake": "its machine is on and taking work", "asleep": "its machine has not asked for work for a while",
               "down": "its machine has not asked for work for hours", "": "no runner named"}


def initials(names: list[str]) -> dict[str, str]:
    """One letter for each agent, two where two agents begin with the same letter."""
    firsts: dict[str, int] = {}
    for n in names:
        firsts[n[:1].lower()] = firsts.get(n[:1].lower(), 0) + 1
    return {n: (n[:2] if firsts[n[:1].lower()] > 1 else n[:1]).capitalize() for n in names}


def colour(name: str) -> str:
    return COLOURS[sum(map(ord, name)) % len(COLOURS)]


# The thread a job is a turn of, or answers in.
JOB_THREAD = "coalesce(j.payload->>'thread', j.payload->>'reply_thread')"
# The thread of his that a piece of work began in (`home`; docs/THREADS.md, "One voice"), else the job's own.
JOB_HOME = f"coalesce(nullif(j.payload->>'home', ''), {JOB_THREAD})"


def home_of(job: dict | None) -> str:
    """The thread of the owner's that this job's work began in: carried from job to job, and begun by his own message."""
    p = (job or {}).get("payload") or {}
    home = str(p.get("home") or "") or (str(p.get("thread") or "") if job and job.get("kind") == "talk" and job.get("created_by") == "owner" else "")
    return home if THREAD_NAME.fullmatch(home) else ""


def voice_of(home: str) -> str:
    """The agent he opened that thread with: the one that speaks to him about the work."""
    m = THREAD_NAME.fullmatch(home or "")
    return m.group(1) if m else ""


def asking_job(c: psycopg.Connection, who: str, jid) -> dict | None:
    """The running job of this agent that a request of its names as the one it comes from; None when it is not that."""
    if not UUID_TEXT.fullmatch(str(jid or "")):
        return None
    return c.execute("select id, kind, created_by, ticket_id, payload from jobs where id = %s and agent = %s and state = 'claimed'",
                     (str(jid), who)).fetchone()


def sidebar(c: psycopg.Connection) -> dict:
    """The sidebar: every agent with its runner's state, what waits on the owner from it, whether it is
    working, and when it was last spoken with; pinned ones first in the owner's order, then the rest by activity."""
    agents = profiles.all_profiles()
    # when each was last spoken with, and in which thread: the row opens that one, not the agent's first (1.1.6)
    said = {r["agent"]: r for r in c.execute(
        "select distinct on (split_part(thread, '/', 2)) split_part(thread, '/', 2) as agent, thread, recorded_at as at "
        "from messages m where thread like 'agent/%%' and (split_part(thread, '/', 3) = '' "
        "or exists (select 1 from threads t where t.name = m.thread)) order by split_part(thread, '/', 2), recorded_at desc")}
    last = {a: r["at"] for a, r in said.items()}
    inside = {r["agent"]: r["thread"] for r in c.execute(      # a thread an agent works in now is the one that is active
        f"select distinct on (t.agent) t.agent, t.name as thread from jobs j join threads t on t.name = {JOB_HOME} "
        "where j.state = 'claimed' and j.kind <> 'routine' order by t.agent, j.claimed_at desc")}
    asks = {r["voice"]: r["n"] for r in c.execute(          # under the agent he opened the thread with, whoever asks
        "select coalesce(split_part(nullif(j.payload->>'home', ''), '/', 2), a.requested_by) as voice, count(*) as n "
        "from approvals a left join jobs j on j.id = a.job_id where a.state = 'pending' group by 1")}
    tickets = {r["w"]: r["n"] for r in c.execute(       # who put each waiting ticket in his hands (as pending_for decides)
        "select (select e.writer from events e where e.ticket_id = t.id and "
        " (e.payload->'set'->>'status' = 'waiting-owner' or e.payload->'fields'->>'status' = 'waiting-owner') "
        " order by e.seq desc limit 1) as w, count(*) as n from tickets t where t.status = 'waiting-owner' group by 1")}
    busy = {r["agent"]: r["n"] for r in c.execute(
        "select agent, count(*) as n from jobs where state = 'claimed' and agent is not null group by 1")}
    marks = initials(list(agents))
    now = time.time()
    rows = {}
    for name, pr in agents.items():
        st = runner_state(pr.runner, now)
        rows[name] = {"name": name, "title": pr.title, "initials": marks[name], "colour": colour(name), "runner": pr.runner,
                      "state": st, "state_words": STATE_WORDS[st], "waits": asks.get(name, 0) + tickets.get(name, 0),
                      "busy": busy.get(name, 0), "last_at": last.get(name), "ago": ago(last.get(name)),
                      "href": thread_page(inside.get(name) or (said[name]["thread"] if name in said else thread_of(name)))}
    chief = [rows[n] for n, pr in agents.items() if pr.chief]
    pins = [rows[n] for n in pinned() if n in rows and not agents[n].chief]
    never = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    up = {r["name"] for r in pins + chief}
    rest = sorted(sorted((r for n, r in rows.items() if n not in up), key=lambda r: r["name"]),
                  key=lambda r: r["last_at"] or never, reverse=True)
    return {"chief": chief, "pinned": pins, "recent": rest, "rows": rows, "agents": agents}


def usage_now() -> list[dict]:
    """How full each tool's usage is, as the runners last reported it: per tool, the fullest window
    not yet reset, with when it resets. For the profile menu."""
    now = time.time()
    best: dict[str, dict] = {}
    asked = {cli: x for cli in TOOLS_OFFERED if (x := fullest_window(cli, now))}       # asked of the tool itself (1.2.0)
    for (runner, cli, model, window), w in WINDOWS.items():
        if cli in asked:
            continue
        if w["resets_at"] and w["resets_at"] <= now:
            continue
        used = 1.0 if w["stopped"] else w["used"]
        if cli not in best or used > best[cli]["used"]:
            best[cli] = {"cli": cli, "model": model, "window": window, "runner": runner, "used": used,
                         "pct": round(used * 100), "warn": used >= limits.WARN_AT,
                         "resets": when_words(dt.datetime.fromtimestamp(w["resets_at"], dt.timezone.utc)) if w["resets_at"] else ""}
    return [asked.get(t) or best.get(t) or {"cli": t, "used": None} for t in TOOLS_OFFERED]


def set_cookie(resp: Response, request: Request, token: str) -> None:
    resp.set_cookie(COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True,
                    samesite="strict", secure=request.url.scheme == "https")


@app.get("/setup", response_class=HTMLResponse)
def setup_form(request: Request):
    if (r := password_off(request)):
        return r
    if not S.auth.setup_pending():
        return RedirectResponse("/login", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"mode": "setup", "error": "", "version": VERSION, "server_name": settings.server()})


@app.post("/setup")
def setup(request: Request, code: str = Form(...), password: str = Form(...)):
    if (r := password_off(request)):
        return r
    err = S.auth.set_password(code, password)
    if err:
        return templates.TemplateResponse(request, "login.html",
                                          {"mode": "setup", "error": err, "version": VERSION, "server_name": settings.server()}, status_code=400)
    resp = RedirectResponse("/", status_code=303)
    set_cookie(resp, request, S.auth.new_session())
    return resp


@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    if (r := password_off(request)):
        return r
    if S.auth.setup_pending():
        return RedirectResponse("/setup", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"mode": "login", "error": "", "version": VERSION})


@app.post("/login")
def login(request: Request, password: str = Form(...)):
    if (r := password_off(request)):
        return r
    if not S.auth.check_password(password):
        return templates.TemplateResponse(
            request, "login.html",
            {"mode": "login", "error": "That did not match.", "version": VERSION}, status_code=401)
    resp = RedirectResponse("/", status_code=303)
    set_cookie(resp, request, S.auth.new_session())
    return resp


@app.post("/logout")
def logout(request: Request, _: str = Depends(owner)):
    S.auth.drop(request.cookies.get(COOKIE))
    # Signed in through Cloudflare: signing out is ending that session, at Cloudflare.
    resp = RedirectResponse("/cdn-cgi/access/logout" if via_access(request) else "/login", status_code=303)
    resp.delete_cookie(COOKIE)
    return resp


@app.get("/sw.js")
def service_worker():
    return FileResponse(HERE / "static" / "sw.js", media_type="text/javascript",
                        headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------- waiting on me

@app.get("/", response_class=HTMLResponse)
def home(_: str = Depends(owner)):
    # A new installation opens on what is left to set up; one with agents (or agent files, even unreadable), on what
    # waits for the owner.
    return RedirectResponse("/welcome" if not profiles.all_profiles() and not profiles.unreadable() else "/waiting",
                            status_code=303)


def setup_steps(c: psycopg.Connection, agents: dict | None = None) -> list[dict]:
    """What a new installation still needs from its owner, in the order to do it: each step with whether it is
    done, whether it is needed or only advised, why it matters and where to do it. Read from the installation
    itself every time, through the same readers the rest of the tool uses."""
    agents = profiles.all_profiles() if agents is None else agents
    # A live runner asks for work every few seconds, so SEEN fills soon after a restart. Until it does, only a job a
    # runner touched in the last two minutes counts; an older one is named with its time, never as "taking work".
    last = c.execute("select max(heartbeat_at) as t from jobs").fetchone()["t"]
    held = c.execute("select max(heartbeat_at) as t from jobs where state = 'claimed'").fetchone()["t"]
    seen = bool(SEEN) or bool(held and held > dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=2))
    devices = c.execute("select count(*) as n from push_subscriptions").fetchone()["n"]
    reviewer = settings.get("reviewer_agent")
    folder = profiles.base_dir() / "agents"
    runners = sorted(r.removeprefix("runner-") for r in SEEN) or ["a runner"]
    pushes = devices
    steps = [
        {"id": "name", "need": True, "done": settings.server() != settings.DEFAULTS["server_name"],
         "title": "Name the server", "why": "What the console, sut and the agents call the machine that holds the ledger.",
         "go": "/settings#setting-server_name", "act": "Name it"},
        {"id": "copy", "need": True, "done": settings.copy_transcripts() != "ask",
         "title": "Say whether the server's session transcripts are copied",
         "why": "Until you answer, nothing is copied and search finds nothing from past sessions. Each other machine "
                "answers in its own settings file, or here under Settings for its runner.",
         "go": "/settings#setting-copy_transcripts", "act": "Answer"},
        {"id": "helper", "need": True, "done": bool(settings.helper_tool()),
         "title": "Choose the tool for Sutradhar's own small jobs",
         "why": "Splitting a long message into asks and choosing a folder use a model. Until you choose a tool it "
                "can use, a message goes to its agent whole.",
         "go": "/settings#setting-helper_tool", "act": "Choose"},
        {"id": "agent", "need": True, "done": bool(agents), "title": "Add a first agent",
         "why": f"An agent is a short file on the server, in {folder}: its name, a one-line title, its tool, machine "
                "and folder, then a few sentences on who it is. The install guide's section 7 shows one. It appears "
                "here as soon as the file is saved.",
         "go": "/talk", "act": "See agents"},
        {"id": "runner", "need": True, "done": seen, "title": "Start a runner",
         "why": "A runner on each machine takes the work and starts the model tools. None has asked for work yet.",
         "go": "/activity", "act": "See runners"},
        {"id": "chief", "need": False, "done": any(pr.chief for pr in agents.values()), "title": "Add the chief",
         "why": "Advised. One agent marked chief: true stands first, takes any request, says where it belongs and asks "
                "before it starts.",
         "go": "/talk", "act": "See agents"},
        {"id": "reviewer", "need": False, "done": reviewer in agents, "title": "Name the agent that reads what goes out",
         "why": "Advised. Mail, posts and other work for other people are read by a second agent first. "
                + (f"The agent {reviewer} does this." if reviewer in agents else
                   f"The setting names {reviewer}, which is not an agent here, so nothing is reviewed."),
         "go": "/settings#setting-reviewer_agent", "act": "Choose"},
        {"id": "push", "need": False, "done": devices > 0, "title": "Turn on notifications on your phone",
         "why": "Advised. Approvals, limits and answers reach you as notifications. A browser offers them only over "
                "https; the button is under Settings, Notifications.",
         "go": "/settings#notifications", "act": "Turn on"},
    ]
    now = {"name": f"The server is called {settings.server()}.",
           "copy": f"The server's transcripts: {settings.copy_transcripts()}.",
           "helper": f"Sutradhar's own small jobs are done with {', '.join(settings.helper_tools())}.",
           "agent": f"{len(agents)} agent{'s' if len(agents) != 1 else ''}: {', '.join(sorted(agents)[:6])}{'…' if len(agents) > 6 else ''}.",
           "runner": (f"{' and '.join(runners)} {'are' if len(runners) > 1 else 'is'} taking work." if SEEN else
                      f"A runner is at work: a job it holds reported at {when_words(held)}." if seen else
                      f"A runner took work at {when_words(last) if last else 'an unknown time'}; none has asked since the console started."),
           "chief": "The chief is " + ", ".join(sorted(n for n, pr in agents.items() if pr.chief)) + ".",
           "reviewer": f"{reviewer} reads what goes out.",
           "push": f"{pushes} device{'s' if pushes != 1 else ''} take{'s' if pushes == 1 else ''} notifications."}
    for st in steps:                        # a done step says what is true now, never its "not yet" sentence
        if st["done"]:
            st["why"] = now[st["id"]]
        elif st["id"] == "runner" and last:  # not at work now, but one has worked: say when, not "none has asked"
            st["why"] = (f"No runner has asked for work since the console started. One last took work at "
                         f"{when_words(last)}; start it again if it stopped.")
    return steps


def steps_left(c: psycopg.Connection, agents: dict | None = None) -> int:
    """The needed steps not yet done, for the sidebar. A failure here never takes a page down."""
    try:
        return sum(1 for s in setup_steps(c, agents) if s["need"] and not s["done"])
    except (psycopg.Error, OSError, ValueError) as e:
        logs.warn(f"setup: its steps could not be read: {e}")
        return 0


@app.get("/side/counts")
def side_counts(_: str = Depends(owner)):
    """The sidebar's counts as they are now, so an open page follows them without a reload."""
    with S.pool.connection() as c:
        n = c.execute("select (select count(*) from tickets where status = 'waiting-owner' and " + not_later() + ") + "
                      "(select count(*) from approvals where state = 'pending') as n").fetchone()["n"]
        side = sidebar(c)
    return {"waiting": n, "order": [r["name"] for r in side["recent"]],
            "agents": {name: {"waits": r["waits"], "busy": r["busy"], "state": r["state"], "ago": r["ago"], "href": r["href"]}
                       for name, r in side["rows"].items()}}


@app.get("/welcome", response_class=HTMLResponse)
def welcome(request: Request, _: str = Depends(owner)):
    with S.pool.connection() as c:
        steps = setup_steps(c)
    return page(request, "welcome.html", steps=steps, left=sum(1 for s in steps if s["need"] and not s["done"]),
                advised=sum(1 for s in steps if not s["need"] and not s["done"]))


def list_marks(c: psycopg.Connection, rows: list[dict]) -> None:
    """Gives each row of a list of tickets what the page sorts and narrows by (`mk`; 1.1.2): when the ticket was
    created and last moved, its day, whether it is urgent, its number and its agent (who put it in the owner's hands,
    else the agent that touched it last). A ticket brought in from an older system is as old as the day its ask names,
    not as the day it was brought in, when every one of them was written to the ledger in one minute."""
    agents, zone = list(profiles.all_profiles()), routines.zone()
    today = dt.datetime.now(zone).date()
    held = {x["id"]: x for x in c.execute(
        "select t.id, t.created_at, t.updated_at, t.priority, t.fields->>'asked' as asked, t.fields->>'due' as due, "
        "exists (select 1 from events e where e.ticket_id = t.id and e.kind = 'ticket.imported') as brought_in, "
        "(select e.writer from events e where e.ticket_id = t.id and e.writer = any(%s) order by e.seq desc limit 1) as agent, "
        "(select e.writer from events e where e.ticket_id = t.id order by e.seq limit 1) as first_writer, "
        "(select e.kind from events e where e.ticket_id = t.id order by e.seq limit 1) as first_kind "
        "from tickets t where t.id = any(%s)", (agents, [r["id"] for r in rows])).fetchall()}
    for r in rows:
        x = held[r["id"]]
        came, came_words = origin_of(str(x["first_writer"] or ""), str(x["first_kind"] or ""), agents)
        made, asked, due = x["created_at"].astimezone(zone), day_of(x["asked"]), day_of(x["due"])
        created = made.strftime("%Y-%m-%dT%H:%M:%S")
        if x["brought_in"] and asked and asked < made.date():
            created = asked.isoformat()
        words, late, soon = due_words(due, today)
        num = re.sub(r"\D", "", str(r["id"]))
        r["mk"] = {"created": created, "created_words": ago_words(dt.date.fromisoformat(created[:10]), today),
                   "moved": x["updated_at"].astimezone(zone).strftime("%Y-%m-%dT%H:%M:%S"),
                   "due": due.isoformat() if due else "", "due_words": words, "late": late, "soon": soon,
                   "urgent": x["priority"] == "urgent", "num": int(num) if num else 0,
                   "agent": str(r.get("asker") or x["agent"] or "").lower(), "from": came, "from_words": came_words}


def origin_of(writer: str, kind: str, agents: list[str]) -> tuple[str, str]:
    """Who raised a ticket, from the first event in its log (1.2.6): the key a list narrows by, and its words. A ticket
    brought in from an older list is said as that, whoever wrote it in."""
    if kind == "ticket.imported":
        return "import", "Old list"
    if writer == S.owner.name:
        return "you", "You"
    if writer == S.console.name:
        return "console", "The console"
    return (writer, writer.capitalize()) if writer else ("", "")


# A ticket's write-up (1.2.6): what the owner reads when he opens it on his list, so that opening it is enough to
# decide. An agent writes it from the ticket's own log; what it proposes he say stays the ticket's `proposal`.
BRIEF_PARTS = {"what": "What it is", "how": "How it came", "yes": "If you say yes", "no": "If you say no"}
BRIEF_MOST = 1200
templates.env.globals["brief_parts"] = list(BRIEF_PARTS.items())


def brief_refused(tid: str, b) -> str:
    """Why a write-up is refused, or "". `{}` takes one back."""
    if b == {}:
        return ""
    if not isinstance(b, dict) or set(b) != set(BRIEF_PARTS):
        return f"{tid}: a write-up is an object with exactly these parts: {', '.join(BRIEF_PARTS)}"
    for k in BRIEF_PARTS:
        if not isinstance(b[k], str) or not 0 < len(b[k].strip()) <= BRIEF_MOST:
            return f"{tid}: each part of a write-up is words, at most {BRIEF_MOST:,} characters ({k})"
    return ""


# Whether a ticket's write-up was written before the ticket last changed, or it has none: then it is due again.
BRIEF_OLD = ("coalesce((select max(b.seq) from events b where b.ticket_id = tickets.id and (b.payload->'set' ? 'brief' "
             "or b.payload->'fields' ? 'brief') and b.kind in ('ticket.changed', 'ticket.imported', 'ticket.created')), 0) < coalesce((select max(e.seq) from events e where e.ticket_id = tickets.id "
             "and e.kind in ('ticket.changed', 'ticket.imported', 'ticket.created')), 0)")


WAITING_ROWS = (
    "select id, title, lane, priority, fields->>'next_step' as needs, last_seq as seen, "
    "fields->>'waiting_on' as waiting_on, fields->>'asked' as asked, fields->>'due' as due, "
    "fields->'proposal' as proposal, fields->'choices' as choices, fields->>'later_until' as later_until, "
    "fields->>'fix_card' as card, fields->'brief' as brief, " + BRIEF_OLD + " as brief_old, "
    "(select e.writer from events e where e.ticket_id = tickets.id and (e.payload->'set'->>'status' = 'waiting-owner' "
    " or e.payload->'fields'->>'status' = 'waiting-owner') order by e.seq desc limit 1) as asker "
    "from tickets where status = 'waiting-owner' order by lane, id")


@app.get("/waiting", response_class=HTMLResponse)
def waiting(request: Request, _: str = Depends(owner)):
    with S.pool.connection() as c:
        rows = c.execute(WAITING_ROWS).fetchall()
        work_n = c.execute("select count(*) as n from tickets where status in ('open', 'waiting-outside')").fetchone()["n"]
        agents = set(profiles.all_profiles())
        for r in rows:          # an agent that put it in his hands is named; a machine's writer or the console is not
            r["asker"] = r["asker"].capitalize() if r.get("asker") in agents else ""
        today = dt.datetime.now(routines.zone()).date()
        rows = [waiting_row(dict(r), today) for r in rows]
        list_marks(c, rows)
        not_shipped = stopped_by_review(c)
        for r in rows:          # what an agent offers for work whose review said fix first is not put before him (1.3.0)
            if r["id"] in not_shipped and not review_card_stands(c, r["id"], {"fix_card": r["card"]}):
                r["proposal"], r["choices"] = None, []
        # An agent's proposed outcome for a ticket, shown by outcome so he can approve a whole group (0.9.88)
        proposed: dict[str, list] = {}
        for r in rows:
            p = r["proposal"]
            # spent by any word of his after it was made, the standby's included
            spent = c.execute("select coalesce(max(seq) filter (where writer = %s), 0) > coalesce(max(seq) filter "
                              "(where payload->'set' ? 'proposal' or payload->'fields' ? 'proposal'), 0) as s "
                              "from events where ticket_id = %s", (S.owner.name, r["id"])).fetchone()["s"]
            if not spent and isinstance(p, dict) and isinstance(p.get("outcome"), str) and p.get("outcome") in PROPOSALS \
                    and not proposal_refused(c, r["id"], p):
                proposed.setdefault(p["outcome"], []).append(r)
        mine = {r["id"] for g in proposed.values() for r in g}
        rows_left = [r for r in rows if r["id"] not in mine]
        approvals = c.execute(APPROVAL_ROWS + "where a.state = 'pending' order by a.requested_at").fetchall()
        # What he answered in the last day, here or in a chat, with what became of it: no guessing.
        answered = c.execute(APPROVAL_ROWS + "where a.state in ('approved', 'used', 'refused') "
                             "and a.decided_at >= now() - interval '1 day' order by a.decided_at desc limit 30").fetchall()
        passed_n = c.execute("select count(*) as n from looks where passed and at >= now() - interval '1 day'").fetchone()["n"]
        # a sentence read from his words on a request he has answered: it waits for his yes or no where he is
        offers = [r for r in spoken_rules(c, ("offered",)) if r["approval"] and r["approval"] not in {a["id"] for a in approvals}]
    later = sorted((r for r in rows_left if r["later"]), key=lambda r: (r["later"], r["num"]))
    rows_left = [r for r in rows_left if not r["later"]]
    urgent = [r for r in rows_left if r["priority"] == "urgent"]
    # One list, as he would take it with no choice made: what is urgent, then what has a day (the nearest first), then
    # what has waited longest. The page's own bar sorts and narrows it from there (0.9.90; until then a section per
    # lane, each folded shut, and an answer box open on every ticket).
    far = dt.date.max.isoformat()
    listed = sorted(rows_left, key=lambda r: (r["priority"] != "urgent", r["due_on"] or far, r["asked_on"] or far, r["num"]))
    # every ticket counts in its area and by its day, one with a proposal too: the marks narrow both lists
    lane_counts: dict[str, int] = {}
    for r in rows:
        if r["lane"]:
            lane_counts[r["lane"]] = lane_counts.get(r["lane"], 0) + 1
    # an urgent ticket with a proposal stands in its group, and still counts as urgent (0.9.89: it left the count)
    urgent_proposed = sum(1 for g in proposed.values() for r in g if r["priority"] == "urgent")
    lanes: dict[str, list] = {}
    for r in rows_left:
        if r["priority"] != "urgent":
            lanes.setdefault(r["lane"], []).append(r)
    groups = [(k, PROPOSALS[k], proposed[k]) for k in PROPOSALS if proposed.get(k)]
    # The list in groups (0.9.99): what is urgent or has a day near, then one group for each area. Until then one flat
    # list under a row of marks, one for each area, of which two fitted on a phone.
    week = [r for r in listed if r["priority"] == "urgent" or r["due_soon"] or r["due_late"]]
    # ... then what an agent gave fixed answers for: one tap each (1.0.1)
    ready = [r for r in listed if is_ready(r["choices"]) and r["id"] not in not_shipped and r not in week]         # the agents' work, waiting only for his tap
    tap = [r for r in listed if r["choices"] and r not in week and r not in ready]
    rest: dict[str, list] = {}
    for r in listed:
        if r not in week and r not in tap and r not in ready:
            rest.setdefault(r["lane"], []).append(r)
    areas = sorted(rest.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    # the notice says only what the ledger shows he did in the last minutes: an address cannot make it claim more
    said = [x.strip() for x in request.query_params.get("applied", "").split(",") if re.fullmatch(r"T-\d{4,}", x.strip())]
    more = request.query_params.get("more", "")
    # What it is held to is an approval, not any change of his: the event apply_proposal writes when it carries one out
    # (APPROVED). Until a fix-check of 0.9.89 a note of his on another ticket counted as "1 more", and named a ticket
    # he had only written on as done as he approved.
    with S.pool.connection() as c:
        applied = [x for x in said if c.execute("select 1 from events where ticket_id = %s and " + APPROVED + " limit 1",
                                                 (x, [S.owner.name, S.console.name])).fetchone()]
        # "and N more" is held to the ledger too: never more than the other tickets whose proposal he approved in
        # those minutes (until a review of 0.9.89 the number was shown as the address gave it). The count is read
        # only when it is plain digits: "²" is a digit to isdigit() and no number to int(), and broke the page.
        more_n = int(more) if applied and re.fullmatch(r"[0-9]{1,6}", more) else 0
        if more_n:
            more_n = min(more_n, c.execute("select count(distinct ticket_id) as n from events where ticket_id <> all(%s) and "
                                           + APPROVED, (applied, [S.owner.name, S.console.name])).fetchone()["n"])
    return page(request, "waiting.html", urgent=urgent, lanes=lanes, total=len(rows) - len(later) + len(approvals), later=later,
                listed=listed, lane_counts=sorted(lane_counts.items()), due_count=sum(1 for r in rows if r["due_soon"]),
                approvals=approvals, answered=answered, offers=offers, passed_n=passed_n, back="/waiting", groups=groups, urgent_count=len(urgent) + urgent_proposed,
                week=week, ready=ready, tap=tap, areas=areas, work_n=work_n,
                applied=", ".join(applied) + (f" and {more_n} more" if applied and more_n else ""),
                skipped=request.query_params.get("skipped", "")[:6000])


@app.post("/waiting/approve")
def approve_proposals(outcome: str = Form(...), pick: list[str] = Form([]), only: str = Form(""),
                      _: str = Depends(owner)):
    """He approved the ticked tickets of one group of proposals on the Waiting page: each is carried out in his name,
    alone (one that cannot be is named, the others still are). Each tick carries the version of the ticket he saw.
    "Do just this one" on a ticket (1.2.6) carries out that one alone, whatever else is ticked."""
    if outcome not in PROPOSALS:
        raise HTTPException(400, "unknown outcome")
    if only:
        pick = [only]
    done, skipped = [], []
    # every ticked ticket, however many (until 0.9.89 the first 200; the rest were left, and named only as far as the
    # page's message held): each in a transaction of its own, so a long list is slow, never half done
    for v in pick:
        tid, _sep, seq = v.partition(":")
        if not re.fullmatch(r"T-\d{4,}", tid) or not re.fullmatch(r"[0-9]{1,18}", seq):     # (plain digits: see the notice)
            continue
        with S.pool.connection() as c:
            try:
                with c.transaction():       # all of it for this ticket, or none: a refused Answer keeps nothing
                    why = apply_proposal(c, tid, int(seq), outcome)
            except (HTTPException, psycopg.Error) as err:
                why = f"{tid}: {getattr(err, 'detail', None) or err}"
        (skipped if why else done).append(why or tid)
    # The notice names what an address can hold and counts the rest: an entry is never cut in the middle, and nothing
    # left undone goes unsaid (the tickets not done are still on the page, under their group).
    kept, used = [], 0
    for why in skipped:
        if used + len(why) > 4000:
            break
        kept.append(why); used += len(why) + 3
    if len(kept) < len(skipped):
        kept.append(f"and {len(skipped) - len(kept)} more, left as they were: they are still listed below")
    q = urllib.parse.urlencode({"applied": ", ".join(done[:150]), "skipped": " | ".join(kept),
                                **({"more": len(done) - 150} if len(done) > 150 else {})})
    return RedirectResponse(f"/waiting?{q}", status_code=303)


def lock_ticket(c: psycopg.Connection, tid: str) -> None:
    """One change to a ticket's state at a time, until the transaction ends: his answer and a job's outcome
    coming back cannot cross (a ticket he has just closed is never put back on his list). It is the very lock the
    ledger takes for every event on the ticket (append_event), so a signed closing from anywhere waits for it too,
    and there is one lock, never two taken in opposite orders."""
    c.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (tid,))


def try_lock_ticket(c: psycopg.Connection, tid: str) -> bool:
    """The same lock, when nobody has it; False when somebody is changing the ticket now. For whoever holds other locks
    already, or goes through several tickets: it waits for nobody, so it can never stand in a ring of waiting."""
    return bool(c.execute("select pg_try_advisory_xact_lock(hashtextextended(%s, 0)) as got", (tid,)).fetchone()["got"])


NOT_TAKEN = {"done": "It was not closed", "drop": "It was not closed", "start": "It was not started", "later": "It was not put off"}


def changed_since(c: psycopg.Connection, tid: str, seen: int, shown: list[str] | None = None, act: str = "") -> str:
    """Why an Answer given on a page that showed the ticket at event `seen` is not taken, or "": someone other than
    the owner has changed the ticket since (its question, its status, its fields), so his words may answer a question
    that is no longer the one asked. His own changes (a note, an answer in another tab) do not count, nor do the
    writes `shown`: the standby's page showed them applied (writes queued on that machine while the server was away,
    which reach it before his answer), so he read the ticket as they left it. `act`: the same for a tap with no words
    of his (a closing since 1.0.5, a start and a Later since 1.0.7), said as what was not done: the ticket may by now
    ask him something else, or hold another next step."""
    r = c.execute("select writer from events where ticket_id = %s and seq > %s and kind in ('ticket.changed', 'ticket.imported') "
                  "and writer <> %s and not (id::text = any(%s)) order by seq desc limit 1",
                  (tid, seen, S.owner.name, list(shown or []))).fetchone()
    if r and act:
        return (f"{tid} was changed by {r['writer']} after this page was opened, so it may not stand as you read it. "
                f"{NOT_TAKEN[act]}: open it and see how it stands now.")
    return (f"{tid} was changed by {r['writer']} after this page was opened, so the question may not be the one you read. "
            "Your answer was not taken: reload the page and answer the question as it stands now.") if r else ""


def seen_of(value) -> int | None:
    """The ticket's event number a page showed, as the form or a signed answer carries it; None when it has none."""
    if isinstance(value, bool):
        return None
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def shown_writes_stored(c: psycopg.Connection, tid: str, writes: list[str], seen: int) -> list[str]:
    """The ids of the writes a standby Answer names ("id:digest") that are stored on this ticket with that very body,
    and either after the version its page showed (`seen`), or at or before it with no change by anyone but him after
    it: a copy of an older write queued again and shown over a later question is not what the ticket asks."""
    named = dict(w.partition(":")[::2] for w in writes)
    rows = c.execute("select id::text as id, body, seq from events where ticket_id = %s and id::text = any(%s)",
                     (tid, list(named))).fetchall()
    # One stored at or before `seen` was in that version already; shown again it says the same only if nobody but him
    # changed the ticket after it (a write whose response was lost and that was sent again, say). Else it would show an
    # older question over the one the ticket asks.
    return [r["id"] for r in rows if named.get(r["id"]) and
            hashlib.sha256(r["body"].encode("utf-8")).hexdigest()[:32] == named[r["id"]] and (r["seq"] > seen or not c.execute(
                "select 1 from events where ticket_id = %s and seq > %s and seq <= %s and kind in ('ticket.changed', "
                "'ticket.imported') and writer <> %s limit 1", (tid, r["seq"], seen, S.owner.name)).fetchone())]


NOT_STORED = ("A change to {tid} that your standby page showed is not one the server stored after the version that page "
              "showed (it refused it, or it was an older change sent again), so the question you answered is not the one "
              "the ticket asks. Your answer was not taken: open the ticket and answer "
              "the question as it stands now.")
NO_SEEN = ("This page does not say which version of {tid} it showed (it was opened before an update). Your answer was "
           "not taken: reload the page and answer again.")


# An event that carried out a proposal he approved on the Waiting page, in the last ten minutes: written by the console
# or in his name by apply_proposal, and marked `approved` with the outcome. An agent signs as itself, so it cannot write
# one. (Parameters: the two writers' names.)
APPROVED = ("writer = any(%s) and payload ? 'approved' and recorded_at > now() - interval '10 minutes'")


def owner_decision(c: psycopg.Connection, tid: str, action: str, text: str, sub: str = "", seen: int | None = None,
                   also: dict | None = None, approved: str = "") -> dict:
    """Record the owner's answer in the owner's words, signed as the owner. With seen (the Answer button), an answer
    to a ticket someone else changed after the page showed it is refused (changed_since). `approved`: the outcome of
    the proposal this decision carries out, when it is one he approved on the Waiting page (APPROVED)."""
    lock_ticket(c, tid)
    t = c.execute("select fields, status from tickets where id = %s", (tid,)).fetchone()
    if not t:
        raise HTTPException(404, "no such ticket")
    if action == "answer" and t["status"] in ("done", "dropped"):
        raise HTTPException(409, f"{tid} is {t['status']} since this page was opened. Reload it; a note can still be added.")
    if action == "done":
        open_stage = next((s.get("name") for s in (t["fields"].get("stages") or []) if s.get("state") != "done"), None)
        if open_stage:
            raise HTTPException(409, f"{tid} is not closed as done: its stage {open_stage} is not done. Close it as not needed instead, "
                                     "or let the stages finish.")
    # A closing is his word on the ticket as the page showed it (1.0.5): a list that stays on screen while he
    # clears it can show a row older than its ticket, and an agent may since have turned the ticket into a
    # question for him. Such a closing is not taken, as an answer is not.
    # A start with no words and a Later are the same (1.0.7).
    if action in ("answer", "start", "done", "drop", "later") and seen is not None:
        stale = changed_since(c, tid, seen, act="" if action == "answer" or (action == "start" and text.strip()) else action)
        if stale:
            raise HTTPException(409, stale)
    try:
        kind, payload = decisions.owner_change(t["fields"], action, text, today=today_iso(), later_days=settings.get("later_days"))
    except ValueError as err:
        raise HTTPException(400, str(err))
    if payload.get("set") is not None and (t["fields"].get("proposal") or {}):
        payload["set"]["proposal"] = {}     # his own decision spends any proposal for the ticket (a review of 0.9.88)
    if also and payload.get("set") is not None:
        payload["set"].update(also)     # fields the console changes with his decision, in the same signed event
    if sub and payload.get("via") == "answer":
        payload["sub"] = sub        # which submission of the form this was: the same one sent again starts nothing
    if seen is not None and payload.get("via") == "answer":
        payload["seen"] = seen      # the ticket as he read it when he answered, kept with his words
    if approved:
        payload["approved"] = approved
    e = store.append(c, S.owner, tid, kind, payload)
    if payload.get("set", {}).get("status") in ("done", "dropped"):
        closed_stops_answers(c, tid, his=True)
    return e


# Writer names the ledger treats as more than an agent: an agent never takes one (a review of 0.9.88: an agent named
# "import" would have been exempt from the checks that keep his answers).
RESERVED_WRITERS = {"owner", "console", "import"}

PROPOSALS = {"done": "Close as done", "drop": "Drop", "merge": "Merge into another ticket",
             "agent": "Hand back to an agent", "answer": "Take the recommendation"}


NEXT_STEP_MOST = 4000         # a hand-back's next step, whole: what he approved is what the agent is given


def proposal_refused(c: psycopg.Connection, tid: str, prop) -> str:
    """Why a proposed outcome for a ticket waiting on the owner is refused, or "" (0.9.88). An agent that sorts his list
    proposes one outcome per ticket with its reason; the Waiting page shows them by outcome, and he approves a group or
    single tickets there. {} takes a proposal back."""
    if prop == {}:
        return ""
    if not isinstance(prop, dict) or not isinstance(prop.get("outcome"), str) or prop.get("outcome") not in PROPOSALS:
        return f"{tid}: a proposal is an object with an outcome: {', '.join(PROPOSALS)}"
    if not 0 < len(str(prop.get("reason") or "").strip()) <= 1000:
        return f"{tid}: a proposal says why, in at most 1000 characters (reason)"
    o = prop["outcome"]
    if o == "merge":
        into = str(prop.get("merge_into") or "")
        if into == tid or not re.fullmatch(r"T-\d{4,}", into) or not c.execute(
                "select 1 from tickets where id = %s and status not in ('done', 'dropped')", (into,)).fetchone():
            return f"{tid}: merge_into names another ticket that is not closed"
    if o == "agent" and not 0 < len(str(prop.get("next_step") or "").strip()) <= NEXT_STEP_MOST:
        # refused here, where the agent that proposes can shorten it; until 0.9.89 a longer one was cut when approved
        return (f"{tid}: a hand-back says the agent's next step (next_step), in at most {NEXT_STEP_MOST:,} characters; "
                "what is longer goes in a note on the ticket")
    if o == "answer" and not str(prop.get("recommendation") or "").strip():
        return f"{tid}: taking the recommendation needs one (recommendation)"
    return ""


def apply_proposal(c: psycopg.Connection, tid: str, seq: int, outcome: str) -> str:
    """Carry out, in the owner's name, the proposal he approved on the Waiting page for one ticket; "" when done, else
    why not. Only the proposal he saw: a ticket changed since his page showed it is left for him to read again."""
    lock_ticket(c, tid)
    t = c.execute("select title, status, last_seq, fields from tickets where id = %s", (tid,)).fetchone()
    if not t or t["status"] != "waiting-owner":
        return f"{tid}: no longer waiting on you"
    if t["last_seq"] != seq:
        return f"{tid}: changed since your page showed it; read it again"
    if tid in stopped_by_review(c):
        return f"{tid}: its last review said fix first; open it and answer that"
    prop = t["fields"].get("proposal") or {}
    if prop.get("outcome") != outcome or proposal_refused(c, tid, prop):
        return f"{tid}: the proposal is not what your page showed"
    reason = " ".join(str(prop["reason"]).split())
    agent = worker_of(c, tid) if outcome == "agent" else ""
    if outcome == "agent" and not agent:
        return f"{tid}: no agent has worked this ticket and there is no chief, so nobody could take it; answer it instead"
    if outcome != "answer":
        # spent before his decision is written (an answer spends it in its own event, below)
        store.append(c, S.console, tid, "ticket.changed", {"set": {"proposal": {}}, "note": f"Proposal {outcome} approved by him.",
                                                           "approved": outcome})
    if outcome in ("done", "drop"):
        owner_decision(c, tid, outcome, f"approved the proposal: {reason}")
    elif outcome == "merge":
        into = prop["merge_into"]
        owner_decision(c, tid, "drop", f"approved the proposal: merged into {into}: {reason}")
        store.append(c, S.owner, into, "ticket.note", {"text": f"Merged in from {tid} ({t['title']}), approved by the "
                                                                f"owner: {reason}"})
    elif outcome == "agent":
        step = str(prop["next_step"]).strip()
        store.append(c, S.owner, tid, "ticket.changed", {"set": {"status": "open", "waiting_on": "", "next_step": step},
                     "note": f"approved the proposal: hand back to an agent: {reason}"})
        store.enqueue_job(c, "owner", "call", agent=agent, ticket=tid,
                          runner=getattr(profiles.all_profiles().get(agent), "runner", None) or None, payload={
            "instruction": f"The owner approved handing {tid} back to you, with this next step: {step}\nDo it, then "
                           "write the outcome on the ticket."})
    else:
        text = f"Yes, as recommended: {prop['recommendation']} (approved from the proposal: {reason})"
        # his Answer, signed against the version he saw, spends the proposal in the same event
        e = owner_decision(c, tid, "answer", text, seen=seq, also={"proposal": {}}, approved=outcome)
        answer_starts_work(c, tid, e["seq"], text, go=True)
    return ""


STAGE_STATES = ("waiting", "done", "failed")


def stages_refused(c: psycopg.Connection, tid: str, change: dict) -> str:
    """Why a change to a ticket's stages is refused, or "" (0.9.88). Stages are a release's steps in order (build, tests,
    review, ... verify): a stage is done or failed only once every stage before it is done, a done one says what shows
    it, a stage once done is not undone, and a ticket with stages is closed done only when every stage is done."""
    cur = c.execute("select fields from tickets where id = %s", (tid,)).fetchone()
    had = list(((cur or {}).get("fields") or {}).get("stages") or [])
    new = change["stages"] if "stages" in change else had
    if not isinstance(new, list) or len(new) > 30 or not all(
            isinstance(s, dict) and 0 < len(str(s.get("name") or "").strip()) <= 60 and s.get("state") in STAGE_STATES
            for s in new):
        return f"{tid}: stages are a list of at most 30, each with a name and a state ({', '.join(STAGE_STATES)})"
    st = ((cur or {}).get("fields") or {}).get("status") if cur else None
    if "stages" in change and st in ("done", "dropped") and change["stages"] != had:
        return f"{tid} is {st}: its stages do not change any more"
    names = [" ".join(str(s.get("name")).split()).lower() for s in new]
    if len(set(names)) != len(names):
        return f"{tid}: each stage has its own name"
    if had and [s.get("name") for s in new] != [s.get("name") for s in had]:
        return f"{tid}: the stages are set once; their names and order do not change"
    for i, s in enumerate(new):
        if s["state"] != "waiting" and any(x["state"] != "done" for x in new[:i]):
            first = next(x["name"] for x in new[:i] if x["state"] != "done")
            return f"{tid}: stage {s['name']} cannot be {s['state']} before stage {first} is done"
        if s["state"] == "done" and not str(s.get("shows") or "").strip():
            return f"{tid}: stage {s['name']} is done only with what shows it"
        if i < len(had) and had[i].get("state") == "done" and s != had[i]:
            return f"{tid}: stage {s['name']} is done already; it is not undone or rewritten"
    if change.get("status") == "done" and any(s["state"] != "done" for s in new):
        return f"{tid} is not closed: stage {next(s['name'] for s in new if s['state'] != 'done')} is not done"
    return ""


def his_answer_comes_first(c: psycopg.Connection, tid: str, change: dict, p: dict, writer: str = "") -> str:
    """Why an agent's change to a ticket is refused, or "": his answers come before it (0.9.88; on 13 Dec 2026 a
    closing cancelled his "Keep both" before any job read it, and a later run put the closed ticket back in his hands
    with a question already overtaken, so he was asked again).
    - Closing (done, dropped) while an answer of his waits to be acted on: that work would be cancelled unread.
    - Asking him (waiting-owner) while an answer of his waits: it is about to be acted on; he is not asked again.
    - Asking him while a request of this ticket's stands at the check (waiting for his answer, or approved with its
      step not yet ended), whichever job asks: the card is the only ask (0.9.89; until then only the job that had
      raised the card was held to it, and another job on the ticket asked him to tap what he had tapped).
    - Asking him on a ticket that is closed: only on purpose (reopen), never as a side effect of a stale run.
    - Asking him when he answered after this job started, unless the job says it read that answer (read = its number)."""
    status = change.get("status")
    waiting = c.execute("select id from jobs where state = 'queued' and created_by = 'owner' and ("
                        "(ticket_id = %s and payload ? 'answer') or (kind = 'talk' and payload->'bound' @> %s)) "
                        "order by created_at limit 1", (tid, Jsonb([{"id": tid}]))).fetchone()
    # The step that closes the ticket itself is the one job left out of this: a running job of this writer's. A job
    # the writer only names is not (0.9.96: an agent that named the waiting step as its own job was let through, since
    # the job was checked to be its own running one only further down, for another status).
    me = str(p.get("job") or "")
    own_job = bool(me and c.execute("select 1 from jobs where id::text = %s and agent = %s and state = 'claimed'",
                                    (me, writer)).fetchone())
    step = c.execute("select j.id from jobs j where j.state in ('queued', 'claimed') and " + STEP_ON_TICKET + " "
                     "and j.id::text <> %(me)s limit 1", on_ticket(tid, me=me if own_job else "")).fetchone() \
        if status in ("done", "dropped") else None
    if step:
        return (f"{tid}: a step the owner approved waits to run (job {str(step['id'])[:8]}); closing now would leave it "
                "unrun. Leave the ticket open: the step runs after this job ends.")
    if waiting:
        return (f"{tid}: an answer of the owner's waits to be acted on (job {str(waiting['id'])[:8]}); "
                + ("closing now would drop it unread. Leave the ticket as it is: that job acts on his answer next."
                   if status in ("done", "dropped") else "it is acted on next, so he is not asked again. Add a note instead."))
    if status != "waiting-owner":
        return ""
    if (p.get("reopen") or p.get("read")) and len(str(p.get("note") or "").strip()) < 12:
        return f"{tid}: asking him again says why, in the note (--note), whenever --reopen or --read is used"
    t = c.execute("select status from tickets where id = %s", (tid,)).fetchone()
    if t and t["status"] in ("done", "dropped") and not p.get("reopen"):
        return (f"{tid} is {t['status']}: it is not put back in the owner's hands as a side effect. Add a note; if he "
                "must decide again, say why in the note and repeat with --reopen.")
    job = str(p.get("job") or "")
    # The card is the ask: a job that asked him at the check does not put the ticket in his hands for that card too.
    # On 13 Dec 2026 a job wrote "tap approve" ten seconds after he had approved; the ticket stood on his list until
    # the step closed it, and his answer there was refused as stale.
    if job:
        card = c.execute("select id, state from approvals where job_id::text = %s and state in ('pending', 'approved') "
                         "order by requested_at desc limit 1", (job,)).fetchone()
        if card:
            return (f"{tid}: this job's request {str(card['id'])[:8]} is {card['state']} at the check; the card asks him, "
                    "and an approved step runs after this job ends. Do not put the ticket in his hands for it: add a note.")
    # ... and so does every other writer on the ticket, while a request of the ticket's stands at the check: one a job
    # on it raised (a job that carries it, a reply of his bound to it, work the chief handed on for it). On 13 Dec 2026
    # the chief's turn put a ticket in his hands to "tap Approve" 35 seconds after he had approved the card another
    # agent's job had raised for it.
    card = card_waiting(c, tid, but_step=job)
    if card:
        return (f"{tid}: request {str(card['id'])[:8]} of {card['requested_by']} is {card['state']} at the check for this "
                "ticket; the card asks him, and an approved step runs by itself. Do not put the ticket in his hands as "
                "well: add a note. If something else must be asked, write it in the note; he reads it with the step's "
                "outcome.")
    started = c.execute("select claimed_at, agent, state, kind from jobs where id::text = %s", (job,)).fetchone() if job else None
    if job and (not started or started["agent"] != writer or not (
            started["state"] == "claimed" or (started.get("kind") == "session" and started["state"] == "done"))):
        return f"{tid}: job {job[:8]} is not a running job of {writer}'s"
    if started and started["claimed_at"]:
        # by the server's own record of when each answer was stored, against when the job was taken
        last = c.execute("select max(seq) as n from events where ticket_id = %s and writer = %s and kind = 'ticket.changed' "
                         "and payload->>'via' = 'answer' and recorded_at > %s",
                         (tid, S.owner.name, started["claimed_at"])).fetchone()["n"]
        if last and int(p.get("read") or 0) < last:
            return (f"{tid}: the owner answered at #{last}, after this job started. Read it (sut ticket {tid}) and act on "
                    f"it; if he must still be asked, say why in the note and repeat with --read {last}.")
    return ""


def closed_stops_answers(c: psycopg.Connection, tid: str | None = None, his: bool = False) -> int:
    """A ticket closed (Already done, Drop, or anyone's signed closing) while the job his Answer started has not
    begun: that job is cancelled, and the ticket says so. It would otherwise start later, on a ticket he has closed,
    told that he approved the work. tid None: every closed ticket (the sweep). The claim refuses such a job too
    (migration 0021), for the moments between the closing and this. Returns how many were stopped."""
    # (a question is still answered: it changes nothing, and is answered from the ticket as it stands, closed included)
    rows = c.execute("update jobs j set state = 'cancelled', finished_at = now() from tickets t "
                     "where j.state = 'queued' and j.created_by = 'owner' and j.payload ? 'answer' and t.id = j.ticket_id "
                     "and not coalesce((j.payload->>'answer_only')::boolean, false) "
                     "and t.status in ('done', 'dropped') and (%s::text is null or j.ticket_id = %s) "
                     "returning j.id, j.agent, j.ticket_id, t.status", (tid, tid)).fetchall()
    for r in rows:
        store.append(c, S.console, r["ticket_id"], "ticket.note", {"text": f"Job {str(r['id'])[:8]} for {r['agent']}, from "
                     f"his answer, was waiting to run and will not: the ticket is {r['status']}.", "job": str(r["id"])})
    # a step he approved for work on a ticket that is closed since does not run either (a review of 0.9.88)
    # (only on his own closing: an agent's closing is refused while his approved step waits)
    # (0.9.96: a step of work handed on for the ticket, or of a reply of his bound to it, is one of its steps too)
    # (a step waiting to run, not one a runner has taken: that one is running work, which no closing stops, and its
    # row is the runner's to write; docs/INTAKE.md states it as a limit)
    found = c.execute("select j.id, j.kind, j.created_by, j.ticket_id, j.payload, t.status from jobs j, tickets t "
                      "where j.state = 'queued' and t.id = %(tid)s and t.status in ('done', 'dropped') and " + STEP_ON_TICKET + " "
                      "for update of j", on_ticket(tid)).fetchall() if his and tid else []
    steps = []
    for r in found:
        c.execute("update jobs set state = 'cancelled', finished_at = now() where id = %s", (r["id"],))
        # its card says what became of it: approved, then set aside (it said "the step runs next" for a step that will not)
        c.execute("update approvals set state = 'withdrawn', answer = concat_ws(' | ', nullif(answer, ''), %s::text) "
                  "where id::text = %s and state = 'approved'",
                  (f"approved, then set aside: {tid} was closed before its step ran", str((r["payload"] or {}).get("approval") or "")))
        store.append(c, S.console, tid, "ticket.note", {"text": f"Step {str(r['id'])[:8]}, which he approved, "
                     f"was waiting to run and will not: the ticket is {r['status']}.", "job": str(r["id"])})
        steps.append({"id": r["id"], "ticket_id": tid, "status": r["status"]})
    if tid:
        stale_approvals(c)      # a request of work on it that has ended goes with the closing, not at the next sweep
    rows = rows + steps
    return len(rows) + closed_unbinds_replies(c, tid)


def closed_unbinds_replies(c: psycopg.Connection, tid: str | None = None) -> int:
    """The other way his answer queues work: a short reply in a chat, bound to tickets (payload.bound) before a runner
    took the turn. A bound ticket closed since is taken off the turn, which would otherwise be told to act on his answer
    there; a turn left bound to nothing open is cancelled, and its thread says so. tid None: every closed ticket (the
    sweep). The claim refuses a turn whose bound tickets are all closed (migration 0023). Returns how many turns were
    changed or stopped."""
    n = 0
    for j in c.execute("select j.id, j.agent, j.payload from jobs j where j.state = 'queued' and j.kind = 'talk' "
                       "and j.created_by = 'owner' and jsonb_typeof(j.payload->'bound') = 'array' and exists ("
                       "select 1 from jsonb_array_elements(j.payload->'bound') b join tickets t on t.id = b->>'id' "
                       "where t.status in ('done', 'dropped') and (%s::text is null or t.id = %s)) for update of j",
                       (tid, tid)).fetchall():
        p = j["payload"] or {}
        bound = [b for b in p["bound"] if isinstance(b, dict)]
        status = {r["id"]: r["status"] for r in c.execute("select id, status from tickets where id = any(%s)",
                                                          ([str(b.get("id")) for b in bound],)).fetchall()}
        closed = [b for b in bound if status.get(str(b.get("id"))) in ("done", "dropped")]
        keep = [b for b in bound if b not in closed]
        if keep:
            c.execute("update jobs set payload = jsonb_set(payload, '{bound}', %s) where id = %s", (Jsonb(keep), j["id"]))
        else:
            c.execute("update jobs set state = 'cancelled', finished_at = now() where id = %s", (j["id"],))
        short = str(j["id"])[:8]
        for b in closed:
            store.append(c, S.console, str(b["id"]), "ticket.note", {"job": str(j["id"]), "text": (
                f"His chat reply to {j['agent']} was bound to this ticket; the ticket is {status[str(b['id'])]}, so turn "
                f"{short} " + ("will not act on it here." if keep else "was waiting to run and will not."))})
        if not keep and p.get("thread"):
            store.say(c, S.console, "owner", p["thread"], "Your reply was taken as your answer on "
                      + ", ".join(f"{b['id']} ({b.get('title') or ''})" for b in closed)
                      + ", which " + ("is" if len(closed) == 1 else "are") + " now closed, so nothing more will run for it.")
        n += 1
    return n


NOBODY = ("Nobody can act on an answer to {tid}: no agent has worked this ticket and no chief is set. Your answer was "
          "not taken. Send your words to an agent on Talk, or set a chief; a note and the two closing buttons still work.")
ANSWER_JOBS = uuid.UUID("2f7c1e0a-84d4-4c55-9a8e-0b9840000984")      # one job per answer, whoever retries
# The kinds of job that do work on a ticket: what an answer is sent on to, and what reports its outcome back.
WORK_KINDS = ("talk", "call")
ANSWERS_HEAD = ("He answered more than once before any of it was acted on. His answers, oldest first, each marked as "
                "he gave it:\n\n")
ANSWER_ASK = (
    "The owner answered on ticket {tid} ({title}) with the Answer button, in his own words:\n\n{text}\n\n"
    "Read the ticket and its log with `sut ticket {tid}`, then do what his answer says, for this ticket only and "
    "nothing wider. His words are his approval for what they say; the check before commands still holds, and a step "
    "it stops waits for his own tap. Do not ask him what he meant unless his words truly allow two readings.{others}")
START_ASK = (
    "The owner tapped Start it now on ticket {tid} ({title}) and added no words. Read the ticket and its log with "
    "`sut ticket {tid}`, then do its next step, for this ticket only and nothing wider. His tap asks for the work to "
    "start. It approves nothing the ticket does not already record him as approving: where the next step needs a yes "
    "of his that the ticket does not hold in his own words, do not act on it; put the ticket to him with one clear "
    "question (status=waiting-owner, with choices where the answer is one of a few). The check before commands "
    "still holds, and a step it stops waits for his own tap. When the work is done, close the ticket with evidence."
    "{others}")
ANSWER_OTHERS = (" Act only on the answer quoted above: another answer of his on this ticket is being acted on by a job of "
                 "its own now.")


def worker_of(c: psycopg.Connection, tid: str) -> str:
    """Who an answer on this ticket goes to: the agent that last worked it (a job on it, or a chat turn of his own the
    console bound to it, that a runner took; a binding on any other job, such as one from before 0.9.84, is not), else the chief. "" when there is neither. A fresh reader's run (marked review) or a
    code review (its own kind), and a job that was never started, are not working it; an ordinary job of the agent
    that also reads or reviews is. Work the chief handed on for the ticket, and the chief's turn when that work ended,
    are work on it here as everywhere (ON_TICKET: until a fix-check of 0.9.89 this was the one place that did not
    count them, so his Answer went to whoever had worked the ticket before it was handed on)."""
    agents = profiles.all_profiles()
    r = c.execute("select j.agent from jobs j where j.agent = any(%(agents)s) and j.kind = any(%(kinds)s) "
                  "and j.claimed_at is not null and j.state in ('claimed', 'done', 'failed') "
                  "and coalesce(j.payload->>'review', '') <> 'true' and " + ON_TICKET + " order by j.claimed_at desc limit 1",
                  {"agents": sorted(agents), "kinds": list(WORK_KINDS), "tid": tid, "bound": Jsonb([{"id": tid}])}).fetchone()
    if r:
        return r["agent"]
    chief = sorted(n for n, pr in agents.items() if pr.chief)
    return chief[0] if chief else ""


def work_waiting(c: psycopg.Connection, tid: str, but: uuid.UUID | None = None, running: bool = False) -> dict | None:
    """Work on this ticket not yet started (and, with running, started and not ended): a job, or a chat turn his reply
    was bound to. A fresh reader's or a reviewer's run is not work on it. With running, work that is not moving is not
    counted: a job held for a limit or credits (its not_before still ahead), or one free to start for ten minutes that
    no runner took (its machine is off or full), as the sweep tells it; a ticket is never kept silent behind it. A job
    is free to start from the latest of its own time (not_before: the end of its hold, the moment Try now or a carry
    freed it, or the moment it was put back after its runner went quiet) and the end of the last job connected to it
    (claim_next starts none while a connected one runs); while a connected job runs it waits behind that, and counts
    as moving. The `held` mark a hold leaves in its result is history and decides nothing here: a hold that has ended
    is a job about to start. The job `but` (the one ending now) is neither. Work the chief handed on for this ticket,
    and the chief's turn when that work has ended, are work on it too (for_ticket, set by the console alone; 0.9.89)."""
    found = c.execute("select j.id, j.agent from jobs j where j.state = any(%(states)s) and j.kind = any(%(kinds)s) "
                     "and j.id is distinct from %(but)s and coalesce(j.payload->>'review', '') <> 'true' "
                     + ("and (j.state = 'claimed' or (j.not_before <= now() and ("
                        "exists (select 1 from jobs e where e.state = 'claimed' and e.id <> j.id "
                        "and e.id is distinct from %(but)s and e.links && j.links) "
                        "or greatest(j.not_before, (select max(e.finished_at) from jobs e where e.id <> j.id "
                        "and e.links && j.links and e.finished_at is not null)) > now() - interval '10 minutes'))) "
                        if running else "") +
                     "and " + ON_TICKET + " order by j.created_at limit 1",
                     {"states": ["queued", "claimed"] if running else ["queued"], "kinds": list(WORK_KINDS), "but": but,
                      "tid": tid, "bound": Jsonb([{"id": tid}])}).fetchone()
    if found or not running:
        return found
    # The chief's turn over a ticket that came back (1.3.2) waits for a free place as long as its machine is there: a
    # machine full of work is not away, and the ticket does not go to the owner for it.
    turn = chiefs_turn(c, tid, but)
    return turn if turn and not turn_stuck(c, turn) else None


# ---- a ticket that comes back goes to the chief first (1.3.2; docs/INTAKE.md, section 5, "The chief looks first")
# His words, 20 Dec 2026: a run that ends without saying where its ticket stands must come back to the chief and not to
# his Waiting list; only a decision that is really his is put to him; and "if the same ticket comes back to you twice
# without moving, it comes to me with one plain sentence saying why".
CHIEF_TIMES = 2             # how often in a row one ticket comes to the chief: to settle it, then only to put it to him
AWAY, NONE_THERE = "its machine is not answering", "no machine is answering"
CHIEF_READS = 6000          # characters of each answer the chief is given; the whole of it is on the ticket
CHIEF_FIRST = (
    "Ticket {tid} ({title}) has come back to you, the chief: work on it ended and nothing says where the ticket stands. "
    "The owner has not been told, and no work on it is running.\n\n{text}\n\n{answers}\n\n"
    "Read the ticket with `sut ticket {tid}`, then do one of these three in this turn:\n\n"
    "1. The work is finished: look for yourself that it holds, and close the ticket with proof "
    "(`sut set {tid} status=done evidence='[\"...\"]' --note \"...\"`: a commit in a named repository, a web address that "
    "answers, a file).\n"
    "2. Something is left to do: give the next step to the agent who should do it (`sut call AGENT \"...\" --ticket {tid}`), "
    "say in it that the agent sets where the ticket stands before it ends, and leave the status open. Or, when the work "
    "only waits for a known time or event, set that wait, so that the ticket is not open with nobody holding it: "
    "`sut set {tid} status=waiting-outside waiting_on=\"what it waits for\" due=YYYY-MM-DD next_step=\"what is done then, "
    "and by whom\" --note \"...\"`.\n"
    "3. Only when the decision is really the owner's: put it to him with a plain write-up and the answer you suggest: "
    "`sut set {tid} status=waiting-owner waiting_on=owner next_step=\"the question in plain words, and what you suggest\" "
    "brief='{{\"what\": \"...\", \"how\": \"...\", \"yes\": \"...\", \"no\": \"...\"}}' --note \"...\"` (what it is, how it "
    "came, what his yes does, what his no does; `choices=\"A | B\"` when the answer is one of a few). A closing that is "
    "refused because the last review said fix first is such a decision: put it to him with that reason.\n\n"
    "What needs his yes still needs it, and a request of his that waits at the check is not asked again. Keep this turn "
    "to a few minutes: look, decide, hand on. Work that takes longer goes to an agent, since a machine waits for this turn "
    "before it can change to a new release. If this ticket comes back once more with nothing settled, it goes to the owner.")
CHIEF_AGAIN = (
    "Ticket {tid} ({title}) has come back to you, the chief, a second time, and nothing in between decided where it "
    "stands.\n\n{text}\n\n{answers}\n\n"
    "Do not try again, and do not hand it on. This turn has one task: read the ticket with `sut ticket {tid}` and put it "
    "to the owner, beginning with one plain sentence that says why it did not settle: `sut set {tid} status=waiting-owner "
    "waiting_on=owner next_step=\"why it did not settle, in one plain sentence; then the question, and what you suggest\" "
    "brief='{{\"what\": \"...\", \"how\": \"...\", \"yes\": \"...\", \"no\": \"...\"}}' --note \"...\"` (what it is, how it "
    "came, what his yes does, what his no does). If this turn ends without it, the console puts the ticket on his list "
    "with a fixed sentence.")


TURN_WAITS = 2.0        # seconds a machine's ask for work goes on while the ticket of the chief's turn is being changed


def the_chief() -> str:
    """The chief, the first by name when there are several, as for an Answer nobody else can act on. "" with none."""
    return next(iter(sorted(n for n, pr in profiles.all_profiles().items() if pr.chief)), "")


def chiefs_turn(c: psycopg.Connection, tid: str, but=None) -> dict | None:
    """The chief's turn over this ticket after it came back (came_back, set by the console alone), not ended yet."""
    return c.execute("select j.id, j.agent, j.state, j.runner, j.not_before, j.result, j.payload, j.links, j.created_at, j.seq "
                     "from jobs j where j.ticket_id = %s and j.payload ? 'came_back' and j.state in ('queued', 'claimed') "
                     "and j.id is distinct from %s order by j.created_at desc limit 1", (tid, but)).fetchone()


def runner_away(c: psycopg.Connection, runner: str | None) -> bool:
    """Whether this machine takes no work now, read as the sweep reads it before it tells the owner: it has not asked
    for work for runner_quiet_seconds and no job on it says it is alive. One that is only full is not away. Work that any
    machine may take (no runner named) has none when every machine that ever asked is away."""
    quiet = settings.get("runner_quiet_seconds")
    if not runner:
        return all(runner_away(c, r) for r in list(SEEN)) if SEEN else time.time() - STARTED > quiet
    return time.time() - SEEN.get(runner, STARTED) > quiet and not c.execute(
        "select 1 from jobs where state = 'claimed' and claimed_by = %s and heartbeat_at > now() - make_interval(secs => %s) "
        "limit 1", (runner, quiet)).fetchone()


# Which queued job q goes before queued job j, as claim_next has it (migration 0029, the same rule in the same order; the
# test test_what_goes_before_a_job_is_what_the_queue_itself_says holds the two against each other, so a change of one
# that is not made in the other fails). An answer or a reply of his for a closed ticket is never started, so it holds
# nothing up; a job held for a limit, a window or the job it was stopped in does not either, until its time has come. Nor
# does one set for a later time that has no result yet (`sut later`, a reminder): the condition is null there, in both.
ANSWERS_CLOSED = ("(({0}.created_by = 'owner' and {0}.payload ? 'answer' and not coalesce(({0}.payload->>'answer_only')::boolean, false) "
                  "and exists (select 1 from tickets t where t.id = {0}.ticket_id and t.status in ('done', 'dropped'))) "
                  "or coalesce({0}.created_by = 'owner' and {0}.kind = 'talk' and jsonb_typeof({0}.payload->'bound') = 'array' "
                  "and exists (select 1 from jsonb_array_elements({0}.payload->'bound') b join tickets t on t.id = b->>'id' "
                  "where t.status in ('done', 'dropped')), false))")
GOES_BEFORE = ("coalesce(j.payload->>'beside', '') <> 'true' and q.state = 'queued' and q.id <> j.id and q.links && j.links "
               "and (j.kind <> 'codereview' or q.kind = 'codereview') "
               "and not (q.not_before > now() and (q.result ? 'held_cli' or q.result ? 'waits_window' or q.result ? 'held_behind' "
               "or q.kind = 'codereview')) and not " + ANSWERS_CLOSED.format("q") + " "
               "and (q.front and not j.front or (q.front = j.front and (q.created_at, q.seq) < (j.created_at, j.seq)))")


def goes_before(c: psycopg.Connection, jid) -> list[dict]:
    """The queued jobs that start before this one does, and what starts before those, all the way along."""
    return c.execute("with recursive a(id) as (select %s::uuid union select q.id from a join jobs j on j.id = a.id join jobs q on "
                     + GOES_BEFORE + ") select j.id, j.runner, j.not_before from jobs j join a on a.id = j.id where j.id <> %s",
                     (jid, jid)).fetchall()


def in_line(c: psycopg.Connection, j: dict) -> str:
    """What a job that nothing is wrong with waits for, in the owner's words."""
    later = [q["not_before"] for q in goes_before(c, j["id"]) if q["not_before"] > dt.datetime.now(dt.timezone.utc)]
    return f"other work goes before it, and that starts at {when_words(max(later))}" if later else "it waits for a free place"


def turn_stuck(c: psycopg.Connection, j: dict) -> str:
    """Why a turn of the chief that waits to start will not start now, in the owner's words; "" when it is running, or
    waits only for a free place."""
    if j["state"] == "claimed":
        return ""
    r = j["result"] or {}
    if j["not_before"] > dt.datetime.now(dt.timezone.utc):
        cli = str(r.get("held_cli") or r.get("window_cli") or "")
        if cli and r.get("held_how") == "credits":
            return f"{tool_words(cli, str(r.get('held_model') or ''))} is out of credits"
        return (f"{tool_words(cli, str(r.get('held_model') or r.get('window_model') or '')) if cli else 'its tool'} cannot run "
                f"before {when_words(j['not_before'])}")
    if runner_away(c, j["runner"]):
        return AWAY if j["runner"] else NONE_THERE
    # One job ahead of it on a machine that is away holds it, however many steps before it. One set for a later time is
    # in line like any other: it starts by itself then, and only then is its machine asked for.
    now = dt.datetime.now(dt.timezone.utc)
    if any(q["not_before"] <= now and runner_away(c, q["runner"]) for q in goes_before(c, j["id"])):
        return "other work is ahead of it, on a machine that is not answering"
    return ""


def not_started(c: psycopg.Connection, tid: str, but=None) -> tuple[str, list[str]]:
    """The work on this ticket that has not started, other than the chief's turn over it: (why the first of it that runs
    by itself waits, "" when none does; a line for each that will not, or at no known time). Work that waits for a free
    place, or for a limit that resets at a known time, leaves nobody anything to decide."""
    by_itself, lines = "", []
    for j in c.execute("select j.id, j.agent, j.state, j.runner, j.not_before, j.result, j.payload, j.links, j.created_at, j.seq from jobs j "
                       "where j.state = 'queued' and j.kind = any(%(kinds)s) and j.id is distinct from %(but)s and not j.payload ? 'came_back' "
                       "and coalesce(j.payload->>'review', '') <> 'true' and " + ON_TICKET + " order by j.created_at",
                       on_ticket(tid, kinds=list(WORK_KINDS), but=but)).fetchall():
        stuck = turn_stuck(c, j)
        timed = j["not_before"] > dt.datetime.now(dt.timezone.utc) and (j["result"] or {}).get("held_how") != "credits"
        if not stuck or (timed and not runner_away(c, j["runner"])):
            by_itself = by_itself or f"{str(j['agent'] or 'an agent').capitalize()}'s work on it has not started: " + (
                stuck or in_line(c, j)) + "."
        else:
            lines.append(f"job {str(j['id'])[:8]} ({j['agent'] or 'a job'})" + (
                ", a step the owner approved" if (j["payload"] or {}).get("approval") else "") + f": {stuck}")
    return by_itself, lines


def chief_out(c: psycopg.Connection, chief: str) -> str:
    """Why the chief cannot take a ticket that came back now, in the owner's words; "" when it can."""
    if not chief:
        return "no chief is set"
    pr = profiles.all_profiles()[chief]
    runner = pr.runner or ""
    if runner_away(c, runner):
        return AWAY if runner else NONE_THERE
    cli, model = pr.cli or "claude", routing.own_model(pr.cli or "claude", pr.model)
    tool, to_model = carry_rule(cli, model, runner)
    if tool:                        # its work goes on with another for now, by his choice or by limit_moves_work
        cli, model = tool, to_model
    out, until, why = availability.blocks(c, cli, model or availability.ACCOUNT, runner)
    if out and not next_to_carry(c, runner, cli, model)[0]:
        return f"{tool_words(cli, model)} is {why}" + (
            f" until {when_words(dt.datetime.fromtimestamp(until, dt.timezone.utc))}" if until else "")
    at = int(settings.get("window_wait_at", runner) or 0)
    full = window_full(cli, model, runner, at) if at and not out else None
    if full:
        return (f"the usage window of {tool_words(cli, model)} is nearly full until "
                f"{when_words(dt.datetime.fromtimestamp(full['until'], dt.timezone.utc))}")
    return ""


def times_at_chief(c: psycopg.Connection, tid: str) -> int:
    """How often in a row this ticket has come to the chief: 0 when it never did, or when its place was decided since,
    by a status anyone but the console moved, or by an answer or a start of the owner's."""
    last = c.execute("select seq, payload->>'to_chief' as n from events where ticket_id = %s and writer = %s "
                     "and kind = 'ticket.note' and payload ? 'to_chief' order by seq desc limit 1",
                     (tid, S.console.name)).fetchone()
    if not last:
        return 0
    moved = c.execute(REPORTED, (tid, S.console.name, EVER, tid, last["seq"])).fetchone() or c.execute(
        "select 1 from events where ticket_id = %s and writer = %s and kind = 'ticket.changed' and seq > %s limit 1",
        (tid, S.owner.name, last["seq"])).fetchone()
    return 0 if moved else int(last["n"])


def turn_over(c: psycopg.Connection, tid: str) -> bool:
    """Whether a ticket that came back leaves the chief nothing to do: it is not open any more."""
    t = c.execute("select status from tickets where id = %s", (tid,)).fetchone()
    return not t or t["status"] != "open"


def turn_not_needed(c: psycopg.Connection, j: dict, on: bool) -> bool:
    """Whether the chief's turn `j` over a ticket that came back is not to start: the setting is off (`on`), the ticket
    was decided since (closed, put in the owner's hands, set to wait), or it was taken up again on his word and that
    work is on it. A ticket that is open and that no other work is on keeps its turn, whatever moved it in between
    (closed and opened again): nobody else would look at it. Read with the ticket's lock held."""
    tid = j["ticket_id"]
    return not on or turn_over(c, tid) or (not times_at_chief(c, tid) and c.execute(
        "select 1 from jobs j where j.state in ('queued', 'claimed') and j.kind = any(%(kinds)s) and j.id <> %(but)s "
        "and coalesce(j.payload->>'review', '') <> 'true' and " + ON_TICKET + " limit 1",
        on_ticket(tid, kinds=list(WORK_KINDS), but=j["id"])).fetchone() is not None)


def settled_turns(c: psycopg.Connection) -> int:
    """The chief's turns that have not started and are not needed any more: set aside, so the chief is not started over
    nothing. Asked before work is handed out, and by the sweep. With the setting turned off none is kept; the sweep then
    brings those tickets to the owner. A ticket somebody is changing at this moment is left for the next time: this goes
    through several tickets, and waiting for one while holding another is how two of them stood against each other."""
    n, on = 0, settings.ended_work_to_chief()
    for j in c.execute("select id, agent, ticket_id from jobs where state = 'queued' and payload ? 'came_back'").fetchall():
        # the ticket first, then its jobs, as everywhere
        if not try_lock_ticket(c, j["ticket_id"]) or not turn_not_needed(c, j, on):
            continue
        if c.execute("update jobs set state = 'cancelled', finished_at = now() where id = %s and state = 'queued'",
                     (j["id"],)).rowcount:
            store.append(c, S.console, j["ticket_id"], "ticket.note", {"job": str(j["id"]), "text": (
                f"{str(j['agent']).capitalize()} was to look at this ticket and " + ("does not need to: it was decided meanwhile."
                if on else "will not: that work which ended goes to the chief first was turned off."))})
            n += 1
    return n


def turn_may_start(c: psycopg.Connection, j: dict) -> str:
    """Asked of every chief's turn over a ticket that came back, in the claim that would hand it out, whichever way it was
    chosen: "yes", and its ticket is locked until the claim is final, so nothing closes or parks it in between; "busy",
    somebody is changing the ticket now (undo the claim: never wait for that lock with the queue's in hand); "over", it
    is not needed any more and has been set aside."""
    if not try_lock_ticket(c, j["ticket_id"]):
        return "busy"
    if not turn_not_needed(c, j, settings.ended_work_to_chief()):
        return "yes"
    c.execute("update jobs set state = 'cancelled', finished_at = now(), result = coalesce(result, '{}'::jsonb) || %s where id = %s",
              (Jsonb({"error": "its ticket was decided before it started"}), j["id"]))
    return "over"


def his_to_hear(c: psycopg.Connection, tid: str, jobs: list[dict]) -> bool:
    """Whether one of these ended jobs is the owner's own to hear of, with no chief in between: his Answer, or a reply
    of his bound to this ticket, that failed or was not acted on (his instruction would be lost, or be carried on with
    by someone he did not say it to); a question of his, which is answered and stops there until he says go; or work he
    stopped himself."""
    for j in jobs:
        r, p = j.get("result") or {}, j.get("payload") or {}
        if r.get("stop_asked") or "stopped by the owner" in str(r.get("error") or ""):
            return True
        bound = j["kind"] == "talk" and j["created_by"] == "owner" and any(
            isinstance(b, dict) and str(b.get("id")) == tid for b in p.get("bound") or [])
        if (bound or answer_of(j).get("ticket") == tid) and (
                j["state"] == "failed" or r.get("model") is False or p.get("answer_only")):
            return True
    return False


def asker_at_it(c: psycopg.Connection, jobs: list[dict], chief: str) -> tuple[bool, str]:
    """Whether the agent that asked for any of this work is at it or will be by itself: its own job still runs, other work
    it asked for with this has not ended (it is started once, with all of it), or it was started with the result. One
    coming back is one turn, so the ticket waits for that one, however long the queue is (docs/THREADS.md, "One voice").
    The turn it is started with is for all it asked for in one run, also what ended before that run did and is not in it
    (say_where names those tickets to it). When that turn is the chief's and cannot start, why: a second turn beside it
    would be two for one coming back."""
    ids = [str(j["id"]) for j in jobs]
    askers = [a for a in (str((j.get("payload") or {}).get("asked_in") or "") for j in jobs) if a]
    stuck = ""
    for x in c.execute("select id, agent, state, runner, not_before, result, links, created_at, seq, "
                       "(payload ? 'handed_back' and created_by = %s) as back from jobs where state in ('queued', 'claimed') and ("
                       "(created_by = %s and (payload->>'handed_back' = any(%s) or payload->'brought' ?| %s or exists (select 1 from jobs b "
                       "where jobs.payload->'brought' ? b.id::text and b.payload->>'asked_in' = any(%s)))) "
                       "or id::text = any(%s) or (kind = 'call' and payload ? 'home' and payload->>'asked_in' = any(%s))) and id::text <> all(%s)",
                       (S.console.name, S.console.name, ids, ids, askers, askers, askers, ids)).fetchall():
        why = turn_stuck(c, x)
        if not why:
            return True, ""
        if x["back"] and x["agent"] == chief:
            stuck = why
    return False, stuck


def to_the_chief(c: psycopg.Connection, tid: str, title: str, j: dict, held: list[dict], text: str,
                 answers: list[tuple[str, str]], last: bool = False) -> tuple[str, str]:
    """A ticket comes back with nothing deciding it: ("chief", ""), it is with the chief now, in one turn that carries
    it; ("wait", ""), a turn over it is going already; else ("owner", why), in his words, "" when there is nothing to
    add to what he has always read. `last`: the chief's second turn has ended without putting it to him, so nothing is
    waited for. Called with the ticket's lock held."""
    if last:
        return "owner", "twice"
    jobs, times = [j, *held], times_at_chief(c, tid)
    turn = chiefs_turn(c, tid, j["id"])
    if turn:
        # It was to look at this and has not started: no work on the ticket moves, or this would not be asked.
        stuck = turn_stuck(c, turn) or "its turn did not start"
        if not c.execute("update jobs set state = 'cancelled', finished_at = now() where id = %s and state = 'queued'",
                         (turn["id"],)).rowcount:
            return "wait", ""           # a runner took it in this moment
        if his_to_hear(c, tid, jobs):
            return "owner", ""
        return "owner", f"{turn['agent'].capitalize()}, the chief, was to look at it first and could not start: {stuck}."
    if not settings.ended_work_to_chief() or his_to_hear(c, tid, jobs):
        return "owner", ""
    chief = the_chief()
    by_itself, stopped = not_started(c, tid, j["id"])
    at_it, stuck = asker_at_it(c, jobs, chief)
    if by_itself or at_it:
        return "wait", ""
    if stuck:
        return "owner", f"{chief.capitalize()}, the chief, was to go on with it and could not start: {stuck}."
    if times >= CHIEF_TIMES:
        return "owner", "twice"
    home = next((str(x["payload"]["home"]) for x in jobs if (x.get("payload") or {}).get("home")), "")
    if home and turns_by_itself(c, home) >= COMES_BACK_MOST:
        return "owner", (f"The agents passed this work between them {COMES_BACK_MOST} times since your last word in its "
                         "thread, so it does not go to the chief again.")
    why = chief_out(c, chief)
    if why:
        return "owner", (f"{chief.capitalize()}, the chief, could not look at it first: {why}." if chief else
                         f"Nobody could look at it first: {why}.")
    times += 1
    given = "\n\n".join(f"{who} answered:\n\n" + (
        said if len(said) <= CHIEF_READS else said[:CHIEF_READS * 2 // 3] + "\n\n[... cut here: the whole answer is on the "
        "ticket ...]\n\n" + said[-CHIEF_READS // 3:]) for who, said in answers if said) or "None of it gave an answer."
    if stopped:
        given += (f"\n\nNot started on this ticket: {'; '.join(stopped)}. Do not give that work out again: it starts by "
                  "itself once that is put right.")
    ask = CHIEF_FIRST if times == 1 else CHIEF_AGAIN
    # No thread and no home: what it does is on the ticket, and nothing is said to the owner unless it asks him.
    jid = store.enqueue_job(c, S.console.name, "call", agent=chief, ticket=tid, runner=profiles.all_profiles()[chief].runner or None,
                            payload={"instruction": ask.format(tid=tid, title=title, text=text, answers=given),
                                     "came_back": {"times": times, "jobs": [str(x["id"]) for x in jobs]}})
    store.append(c, S.console, tid, "ticket.note", {"job": str(jid), "to_chief": times, "text": text + (
        f" It goes to {chief}, the chief, and not to the owner: {chief} closes it with proof, gives the next step to an "
        "agent, or asks the owner when the decision is his." if times == 1 else
        f" It came back a second time with nothing decided in between, so {chief}, the chief, now puts it to the owner and says why.")})
    return "chief", ""


def with_the_chief(c: psycopg.Connection, tid: str) -> str:
    """What the ticket's page and `sut ticket` say while the chief has a ticket that came back; "" otherwise."""
    j = chiefs_turn(c, tid)
    if not j:
        return ""
    who, stuck = str(j["agent"]).capitalize(), turn_stuck(c, j)
    return (f"{who}, the chief, has it: the work on it ended without saying whether it is finished. " + (
            "It came back twice, so it is being put to you with the reason." if int(j["payload"]["came_back"].get("times") or 1) > 1 else
            f"{who} closes it, gives the next step to an agent, or asks you.")
            + ("" if j["state"] == "claimed" else f" Not started: {stuck}." if stuck else
               " Waiting for a free place to start." if (line := in_line(c, j)) == "it waits for a free place" else f" Not started yet: {line}."))


# The jobs a ticket's cards come from, and the jobs that are work on it: one that carries it, a chat reply of his the
# console bound to it, or work marked as for it (for_ticket, which only the console sets, in every version that reads
# it: work the chief handed on for the ticket, the chief's turn after it, a step of either, and since 0.9.96 a step he
# approved for a reply of his bound to that one ticket, which until then carried neither the ticket nor the binding).
ON_TICKET = ("(j.ticket_id = %(tid)s or j.payload->>'for_ticket' = %(tid)s "
             "or (j.kind = 'talk' and j.created_by = 'owner' and j.payload->'bound' @> %(bound)s))")
# A step he approved that belongs to this ticket: it is a job on the ticket in one of the ways above, or the request it
# runs for was raised by one (a step queued by a release before 0.9.96 says nothing of the ticket itself). Until 0.9.96
# the closing of a ticket looked only for a step that carried it: a step of work the chief handed on for it, or of a
# reply of his bound to it, was not seen, so an agent could close the ticket over it and it ran on the closed ticket.
STEP_ON_TICKET = ("j.payload ? 'approval' and (" + ON_TICKET + " or exists (select 1 from approvals a join jobs r on "
                  "r.id = a.job_id where a.id::text = j.payload->>'approval' and "
                  + ON_TICKET.replace("j.", "r.") + "))")


def on_ticket(tid: str, **more) -> dict:
    """The parameters ON_TICKET and STEP_ON_TICKET read."""
    return {"tid": tid, "bound": Jsonb([{"id": tid}]), **more}


def tickets_of(j: dict | None) -> list[str]:
    """The tickets a job is on, in the order every reader takes them: the one it carries, those a reply of the owner's
    was bound to (only on his own chat reply, where the console made the binding), and the one it is marked as for."""
    p = (j or {}).get("payload") or {}
    if not j:
        return []
    own = j.get("kind") == "talk" and j.get("created_by") == "owner"
    out = ([j["ticket_id"]] if j.get("ticket_id") else []) \
        + [str(b.get("id")) for b in ((p.get("bound") if own else None) or []) if isinstance(b, dict) and b.get("id")] \
        + ([p["for_ticket"]] if isinstance(p.get("for_ticket"), str) and p["for_ticket"] else [])
    return list(dict.fromkeys(out))


def outcome_due(c: psycopg.Connection, tid: str, but=None) -> dict | None:
    """An ended job on this ticket whose own outcome could not be written when it ended, and which the sweep tries again
    within the minute (result.outcome_due). While one stands, no other job brings the ticket back: that job's outcome
    waits like any outcome behind work that is going, and the second try then brings the ticket back with every job
    named and every answer read (0.9.96: until then another job ending in that minute brought the ticket back with the
    first job neither named nor counted, and its answer unread for something outbound). For ten minutes from the job's
    end, so that an outcome which can never be written does not keep the ticket from him."""
    return c.execute("select j.id from jobs j where j.state in ('done', 'failed') and j.result->>'outcome_due' = 'true' "
                     "and j.id is distinct from %(but)s and j.finished_at > now() - interval '10 minutes' and " + ON_TICKET
                     + " order by j.finished_at limit 1", on_ticket(tid, but=but)).fetchone()


def card_waiting(c: psycopg.Connection, tid: str, pending: bool = False, but_step: str = "") -> dict | None:
    """A request at the check that stands for this ticket: asked by a job on it, and still waiting for his answer, or
    approved with its step not yet ended (`pending`: only one still waiting for his answer). While one stands, the card
    is what asks him: the ticket is not put in his hands as well, by an agent or by the console (0.9.89; on 13 Dec 2026
    a second job on a ticket asked him to "tap Approve" 35 seconds after he had approved, and a ticket whose job had
    ended with its request still waiting was put on his list beside the card). `but_step`: a job that is the step
    made for a card is not held by that card: it may find that what it acts on has changed, and must be able to ask."""
    return c.execute(
        "select a.id, a.state, a.requested_by from approvals a join jobs j on j.id = a.job_id where " + ON_TICKET
        + " and (a.state = 'pending'" + ("" if pending else
          " or (a.state = 'approved' and exists (select 1 from jobs s where s.payload->>'approval' = a.id::text "
          "and s.state in ('queued', 'claimed')))") + ") and not exists (select 1 from jobs m where m.id::text = %(step)s "
        "and m.payload->>'approval' = a.id::text) order by a.requested_at desc limit 1",
        {"tid": tid, "bound": Jsonb([{"id": tid}]), "step": but_step}).fetchone()


def asked_by(c: psycopg.Connection, j: dict) -> str:
    """Who asked for the work a job does: the writer that made it; for a step the owner approved, whoever made the job
    that was stopped on it (his yes lets the step run; the work is still that caller's)."""
    by, p = str(j.get("created_by") or ""), j.get("payload") or {}
    for _ in range(6):
        if by != "owner" or not p.get("approval") or not UUID_TEXT.fullmatch(str(p["approval"])):
            break
        o = c.execute("select o.created_by, o.payload from approvals a join jobs o on o.id = a.job_id where a.id = %s",
                      (str(p["approval"]),)).fetchone()
        if not o:
            break
        by, p = str(o["created_by"] or ""), o["payload"] or {}
    # An ask the runner's intake split from his own message is his: the runner only carried it. route_as is set by a
    # runner alone, for exactly that (api_jobs refuses it from anyone else). Until this was read, such a ticket waited
    # the caller's time for a caller that never acts (a review of 0.9.89).
    if by.startswith("runner-") and p.get("route_as") and p.get("from_message"):
        return "owner"
    return by


def called_work_waits(c: psycopg.Connection, j: dict) -> int:
    """For how many minutes an ended job's open ticket waits for whoever called the job, before it goes to the owner:
    the setting called_work_waits_minutes when another writer than the owner or the console asked for the work (an
    agent's `sut call`, the chief's handoff, a step of either), else 0. Such work is its caller's to move on: the caller
    reads the answer on the ticket and closes it, asks him, or starts the next piece. The owner is asked only when
    nobody has by then (0.9.89; before, he was asked at once to "read the outcome and say what next" on a ticket its
    caller closed nine minutes later)."""
    wait = settings.get("called_work_waits_minutes")
    return wait if wait > 0 and asked_by(c, j) not in ("owner", "console", "") else 0


def answer_starts_work(c: psycopg.Connection, tid: str, seq: int, text: str, go: bool = False, started: bool = False) -> dict:
    """His answer on a ticket is sent on to an agent who acts on it, as one job that carries the ticket; the ticket's
    log says to whom. What the page tells him is in "said". Nothing is sent when the setting says no. When work on the
    ticket is already waiting to start (the same answer sent twice, a second tab), that work reads his words in the
    log: no second job. Called in the transaction that records the answer, so the two stand or fall together."""
    if not settings.answer_starts_work():
        return {}
    lock_ticket(c, tid)
    t = c.execute("select title from tickets where id = %s", (tid,)).fetchone()
    if not t:
        return {}
    # His answers given before any of them started go in one job, each in his own words and marked as he gave it (a
    # question is answered only, never acted on), and it stands only while nobody else has changed the ticket since the
    # earliest of them: run one after the other, the first one's work would change the ticket and the next would be
    # refused, and a later answer must not carry an earlier approval past a change he never read. A job a runner took,
    # or one held for a limit, may have done part of its work: it is never replaced, and the new answer gets its own
    # job (which comes back to him if that work changes the ticket first). Other work waiting on the ticket (an agent's
    # call) keeps its own instruction and does not take his answer.
    # (go: his approval of a recommendation is a go-ahead, whatever its quoted words hold, a "?" included)
    mine = {"seq": seq, "text": text.strip(),
            "question": bool(not go and settings.questions_answer_first() and questions.asks(text))}
    # Only answers of the same kind go together: a question is never carried into a job that writes, nor a go-ahead
    # into one that only answers.
    waiting = c.execute("select id, payload from jobs where state = 'queued' and created_by = 'owner' and ticket_id = %s "
                        "and jsonb_typeof(payload->'answers') = 'array' and claimed_at is null and coalesce(attempts, 0) = 0 "
                        "and not coalesce(result, '{}'::jsonb) ? 'held'", (tid,)).fetchall()
    same = [w["id"] for w in waiting if all(bool(a.get("question")) == mine["question"]
                                            for a in w["payload"]["answers"] if isinstance(a, dict))]
    # A waiting go-ahead that someone else's change has made stale would be refused when it ran: it is set aside, with a
    # note, not merged, so it never holds back the answer he has just given on the ticket as it now stands.
    stale = [w["id"] for w in waiting if w["id"] in same and not mine["question"] and c.execute(
        "select 1 from events where ticket_id = %s and seq > %s and seq < %s and kind in ('ticket.changed', 'ticket.imported') "
        "and writer <> %s limit 1", (tid, int(w["payload"].get("stands_from") or 0), seq, S.owner.name)).fetchone()]
    if stale:
        c.execute("update jobs set state = 'cancelled', finished_at = now() where id = any(%s)", (stale,))
        for sid in stale:
            store.append(c, S.console, tid, "ticket.note", {"text": f"Job {str(sid)[:8]}, from an earlier answer of his, "
                         "had not started and the ticket was changed after it, so it is set aside; his new answer, given on "
                         "the ticket as it now stands, is the one acted on.", "job": str(sid)})
        same = [x for x in same if x not in stale]
    merged = c.execute("update jobs set state = 'cancelled', finished_at = now() where id = any(%s) "
                       "returning id, agent, payload", (same,)).fetchall() if same else []
    answers = sorted([a for m in merged for a in m["payload"]["answers"] if isinstance(a, dict)], key=lambda a: a.get("seq", 0)) + [mine]
    for m in merged:
        store.append(c, S.console, tid, "ticket.note", {"text": f"Job {str(m['id'])[:8]} for {m['agent']}, from an earlier "
                     "answer, had not started: it is replaced by one job that carries each of his answers as he gave it.",
                     "job": str(m["id"])})
    before = c.execute("select count(*) as n from jobs where state in ('queued', 'claimed') and created_by = 'owner' "
                       "and ticket_id = %s and payload ? 'answer'", (tid,)).fetchone()["n"]
    agent = worker_of(c, tid)
    if not agent:
        # Recorded and sent to nobody, the ticket would leave his list with nothing to move it on. Refused instead, in
        # the transaction that would have recorded it: the ticket stays as it was, on his list, and his words in the box.
        raise HTTPException(409, NOBODY.format(tid=tid))
    pr = profiles.all_profiles()[agent]
    jid = uuid.uuid5(ANSWER_JOBS, f"answer:{tid}:{seq}")
    if len(answers) == 1:
        said_text = text.strip()
    else:
        said_text = ANSWERS_HEAD + "\n\n".join(
            f"{n}. ({'a question: answer it, never act on it' if a.get('question') else 'to act on'}) {a.get('text', '')}"
            for n, a in enumerate(answers, 1))
    # A start with no words (1.0.2) says so to the agent and approves nothing: it is never given as words of his.
    ask = START_ASK if started and len(answers) == 1 else ANSWER_ASK
    payload = {"instruction": ask.format(tid=tid, title=t["title"], text=said_text, others=ANSWER_OTHERS if before else ""),
               "reply_thread": thread_of(agent), "for_owner": True, "answer": {"ticket": tid, "seq": seq},
               "answers": answers, "stands_from": min(int(a.get("seq") or seq) for a in answers),
               **({"answer_only": True} if all(a.get("question") for a in answers) else {})}
    store.enqueue_job(c, "owner", "call", agent=agent, ticket=tid, runner=pr.runner or None, payload=payload, job_id=jid)
    if not answer_job(c, jid, tid, seq):
        # The id was already taken by a job that is not this answer's (a writer may choose its jobs' ids): this answer
        # gets a fresh id, so it is never reported sent with no job of its own behind it.
        jid = store.enqueue_job(c, "owner", "call", agent=agent, ticket=tid, runner=pr.runner or None, payload=payload)
    store.append(c, S.console, tid, "ticket.note", {"text": f"{'Started: sent' if started else 'Answer sent'} to {agent}, job {str(jid)[:8]}. "
                                                            "The outcome comes back to this ticket.", "job": str(jid)})
    return {"sent_to": agent, "job": str(jid), "said": f"Sent to {agent}" + (
        ", with your earlier answer, which had not started; each is given as you wrote it" if merged else
        ("; an earlier answer of yours has its own job, which may run first; a question is answered from the ticket as "
         "it then stands, and a go-ahead comes back to you if that work changes the ticket first") if before else "")
        + "; the outcome will come back to this ticket."}


def answer_of(job: dict) -> dict:
    """The Answer a job was made for, {"ticket", "seq"}: only on a job the console made for him (created by the owner)
    and only in the form the console writes it. Anything else (a string an older writer put there) is no answer, and
    is never read as one: a job's end must always reach its ticket."""
    a = (job.get("payload") or {}).get("answer")
    if job.get("created_by") != "owner" or not isinstance(a, dict) or not isinstance(a.get("ticket"), str) \
            or not isinstance(a.get("seq"), int) or isinstance(a.get("seq"), bool):
        return {}
    return a


def final_answer(c: psycopg.Connection, tid: str, j: dict, result: dict) -> tuple[str, bool]:
    """(what an ended job answered, whether the runner's note of it is on this ticket). The whole answer: the runner's
    note of this job's final answer on the ticket, else the whole answer the runner kept when such a note was refused
    (unnoted), else the answer as the job said it in its own thread, else the runner's 1,500-character cut. A progress
    note the agent wrote earlier is not its answer. (The thread's copy: a job that does not carry this ticket, work
    handed on for it, is noted on it only by a runner of 0.9.89 or later; one taken by an older runner while the
    machines are being switched leaves its whole answer in its thread alone, where the chief's wake-up reads it too.)"""
    since = j["claimed_at"] or j["created_at"]
    noted = c.execute("select payload->>'text' as text from events where ticket_id = %s and kind = 'ticket.note' "
                      "and writer = %s and recorded_at >= %s and payload->>'job' = %s order by seq desc limit 1",
                      (tid, j["agent"] or "", since, str(j["id"]))).fetchone()
    if noted and " ".join(str(noted["text"] or "").split()):
        return " ".join(str(noted["text"]).split()), True
    whole = str(result.get("unnoted") or "")
    if not whole:
        p = j.get("payload") or {}
        said = c.execute("select body from messages where id = %s and sender = %s and thread = %s",       # the id the runner
                         (uuid.uuid5(uuid.UUID(str(j["id"])), "reply"), j["agent"] or "",                 # gives the answer
                          str(p.get("thread") or p.get("reply_thread") or ""))).fetchone()
        whole = str(said["body"] or "") if said else ""
    return " ".join((whole or str(result.get("said") or "")).split()), bool(noted)


def cut_shown(said: str) -> str:
    """An answer the ticket does not hold in a note, as the console's own line shows it: its first 1,500 characters,
    and, when that is not all of it, the plain statement that it is cut and where the rest is. The line is what the
    owner and the fresh reader read; a cut that does not say it is one reads as the whole answer."""
    return said[:1500] + (" [cut here: the whole answer is kept with the job, and in its thread when it has one]"
                          if len(said) > 1500 else "")


def waits_on(c: psycopg.Connection, jid, tid: str, waiting: bool) -> None:
    """Mark (or unmark) that an ended job's outcome has not yet brought its ticket back, because other work on the
    ticket was going when it ended (result.outcome_waits, a list of tickets). The job that brings the ticket back reads
    the answers of those held for it; the sweep brings it back when nothing on it moves any more."""
    if waiting:
        c.execute("update jobs set result = jsonb_set(coalesce(result, '{}'::jsonb), '{outcome_waits}', "
                  "coalesce(result->'outcome_waits', '[]'::jsonb) || to_jsonb(%s::text)) "
                  "where id = %s and not coalesce(result->'outcome_waits', '[]'::jsonb) ? %s", (tid, jid, tid))
    else:
        c.execute("update jobs set result = case when jsonb_array_length((result->'outcome_waits') - %s::text) = 0 "
                  "then result - 'outcome_waits' else jsonb_set(result, '{outcome_waits}', (result->'outcome_waits') - %s::text) end "
                  "where id = %s and jsonb_typeof(result->'outcome_waits') = 'array' and result->'outcome_waits' ? %s",
                  (tid, tid, jid, tid))


# An event that decided where its ticket stands (outcome_back): a status other than the one the ticket had just before
# it (done, in his hands, dropped, open again). Evidence alone is not: a job that gives evidence and leaves the ticket
# open has put nothing in his hands, and a question it asked only in its answer would wait for nobody. What it had is
# the last earlier event that gave the status (its creation or import, or a change that set it).
EVER = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)      # REPORTED's "since", where only the event's number counts
REPORTED = (
    "select 1 from events e where e.ticket_id = %s and e.kind in ('ticket.changed', 'ticket.imported') "
    "and e.writer <> %s and e.recorded_at > %s and (e.ticket_id <> %s or e.seq > %s) "
    "and coalesce(e.payload->'set', e.payload->'fields') ? 'status' and coalesce(e.payload->'set', e.payload->'fields')->>'status'"
    "   is distinct from (select coalesce(p.payload->'set', p.payload->'fields')->>'status' from events p"
    "     where p.ticket_id = e.ticket_id and p.seq < e.seq and p.kind in ('ticket.created', 'ticket.imported', 'ticket.changed')"
    "     and coalesce(p.payload->'set', p.payload->'fields') ? 'status' order by p.seq desc limit 1) limit 1")


def his_word_since(c: psycopg.Connection, tid: str, since: dt.datetime) -> bool:
    """Whether the owner has spoken on this ticket since then: he changed or started it (a start of an open ticket moves
    no status), or work of his making on it (a reply of his bound to it, a step he approved) still goes."""
    return c.execute("select 1 from events where ticket_id = %s and writer = %s and kind = 'ticket.changed' and recorded_at > %s limit 1",
                     (tid, S.owner.name, since)).fetchone() is not None or c.execute(
        "select 1 from jobs j where j.created_by = 'owner' and j.state in ('queued', 'claimed') and j.kind = any(%(kinds)s) "
        "and j.created_at > %(since)s and " + ON_TICKET + " limit 1",
        on_ticket(tid, kinds=list(WORK_KINDS), since=since)).fetchone() is not None


def outcome_back(c: psycopg.Connection, jid: uuid.UUID, state: str, result: dict, only: str = "") -> list[str]:
    """A job that carried a ticket has ended: make sure the ticket heard. The reason a job failed is always put on the
    ticket. When the job failed, or ended without anyone but the console setting the ticket's status or evidence since it
    started to another status than it had (a changed next step, the same status or evidence alone is progress, not an
    outcome), its answer is put there too, and a ticket still
    open goes to the chief (1.3.2, to_the_chief: the setting ended_work_to_chief), at most twice in a row, and else
    back to the owner's Waiting list, with the same
    check for something outbound as any ticket put in his hands. While other work on it is still going, the job's
    outcome waits for it (waits_on): the last to end brings the ticket back and reads every held answer for something
    outbound; the sweep brings it back if that other work stops moving. A request of the ticket's that waits for his
    answer at the check holds it the same way: the card is the ask, and the ticket comes back only if the card goes
    without a step (refused, withdrawn). A job another writer called, that ended well, leaves its ticket to that caller
    for called_work_waits_minutes first (called_work_waits). `only`: the sweep bringing back one ticket the job's
    outcome waited on. Returns the tickets brought back to the owner."""
    j = c.execute("select id, kind, agent, ticket_id, payload, created_at, claimed_at, created_by, result from jobs where id = %s",
                  (jid,)).fetchone()
    p = (j or {}).get("payload") or {}
    if not j or j["kind"] not in WORK_KINDS or p.get("review"):
        return []
    if j["created_by"] == S.console.name and p.get("after_review"):
        # work a verdict started (go_on_from_review): what comes of it is the next verdict, or his card; a ticket in
        # between is the agents', never put on his list for being open
        if state == "failed" and j["ticket_id"]:
            store.append(c, S.console, j["ticket_id"], "ticket.note", {"job": str(jid), "text": f"Job {str(jid)[:8]} ({j['agent']}) did not "
                         f"finish: {' '.join(str(result.get('error') or 'no reason given').split())[:600]}"})
        return []
    # A binding counts only on the owner's own chat reply, where the console made it (not one an agent supplied).
    mine = j["kind"] == "talk" and j["created_by"] == "owner"
    bound = [str(b.get("id")) for b in ((p.get("bound") if mine else None) or []) if isinstance(b, dict) and b.get("id")]
    # The ticket work was handed on for hears of its end as well (for_ticket, which only the console sets: the chief's
    # handoff, the chief's turn after it, a step of either). Until this was read here, a ticket named with --ticket
    # from a turn that did not carry it was held by no job: the chain could stop and nobody was told (a review of 0.9.89).
    handed_for = [p["for_ticket"]] if isinstance(p.get("for_ticket"), str) and p["for_ticket"] else []
    tids = ([j["ticket_id"]] if j["ticket_id"] else []) + bound + handed_for
    # From when the job started, by the server's clock (a writer's own clock may run fast). A job given up has lost its
    # claimed_at, so it counts from its creation; the change made in that same transaction (his Answer that made the
    # job) is not after it, and an Answer's own event is never what the job said.
    since, short, who = j["claimed_at"] or j["created_at"], str(j["id"])[:8], j["agent"] or "the job"
    made_for = answer_of(j)
    after = made_for.get("seq") or 0
    back = []
    for tid in dict.fromkeys(tids):
        if only and tid != only:
            continue
        lock_ticket(c, tid)
        t = c.execute("select status, title, fields->>'next_step' as next_step from tickets where id = %s", (tid,)).fetchone()
        if not t:
            waits_on(c, jid, tid, False)
            continue
        # The job reported when, since it started, someone other than the console decided where the ticket stands: moved
        # its status to another than it had. A status set to what it already was, evidence, a changed next step or
        # another field alone is progress, not an outcome; and a job that failed has not reported whatever it touched, so
        # an open ticket comes back to the owner either way. (A decision on a ticket is its status: done, in his hands,
        # dropped.)
        heard = state != "failed" and c.execute(REPORTED, (tid, S.console.name, since, made_for.get("ticket") or "", after)).fetchone()
        busy = work_waiting(c, tid, but=jid, running=True) or card_waiting(c, tid, pending=True) or outcome_due(c, tid, but=jid)
        # The chief's second turn over a ticket that came back has one task: to put it to the owner. When it has done
        # something else (handed it on, set it to wait) and nobody but the chief has moved the ticket since, the ticket
        # goes to him now: work it handed on does not hold it, a request of its own at the check does (that asks him). Not
        # when he has spoken on the ticket since: his own word is what goes on, whether it moved the status or not.
        came = p.get("came_back") if j["created_by"] == S.console.name and settings.ended_work_to_chief() else None
        last = bool(came) and int(came.get("times") or 1) >= CHIEF_TIMES and t["status"] in ("open", "waiting-outside") and not c.execute(
            REPORTED.replace("e.writer <> %s", "e.writer <> all(%s)"), (tid, [S.console.name, j["agent"] or ""], since, "", 0)).fetchone() \
            and not his_word_since(c, tid, j["created_at"])
        if last:
            heard, busy = False, card_waiting(c, tid, pending=True) or outcome_due(c, tid, but=jid)
        said, noted = final_answer(c, tid, j, result)
        if state == "failed":
            text = (f"Job {short} ({who}) did not finish; why is in the note above, and no other work on this ticket is "
                    "moving." if only else
                    f"Job {short} ({who}) did not finish: {' '.join(str(result.get('error') or 'no reason given').split())[:600]}")
        elif heard:
            waits_on(c, jid, tid, False)
            # It put the ticket in his hands itself, perhaps in neutral words ("please check the result"), and gave the
            # draft only in its final answer: that answer is read for something outbound too, as any ticket put in his
            # hands is, whatever the ticket's status is by now (he may have answered already). Once per ticket and job:
            # not when a fresh reader was already asked for it since the job began.
            # The answers held for this ticket (jobs that ended while other work on it was going, this one included
            # when the sweep brings it here) are read with it, and put on the ticket when it does not hold them: this
            # outcome decides the ticket, so nothing else would read them.
            reviewer = proof.reviewer()
            put = c.execute("select 1 from events where ticket_id = %s and kind = 'ticket.changed' and writer = %s "
                            "and payload->'set'->>'status' = 'waiting-owner' and recorded_at > %s and seq > %s limit 1",
                            (tid, j["agent"] or "", since, after if made_for.get("ticket") == tid else 0)).fetchone()
            # (and on the second try of an outcome that could not be written: another job may have put the ticket in
            # his hands in between, and this job's answer was then read by nobody; 0.9.96)
            read = [said] if said and (put or only or result.get("outcome_due")) else []
            for h in c.execute("select id, kind, agent, ticket_id, payload, created_at, claimed_at, created_by, state, result "
                               "from jobs where id <> %s and state in ('done', 'failed') and result->'outcome_waits' ? %s "
                               "order by finished_at", (jid, tid)).fetchall():
                # A failed one's reason is on the ticket already; this outcome decides the ticket, so its mark goes too
                # (else the sweep would later pull back a ticket this work parked on purpose).
                h_said, h_noted = final_answer(c, tid, h, h["result"] or {}) if h["state"] == "done" else ("", True)
                if h_said and p.get("came_back") and j["created_by"] == S.console.name:
                    # the chief settled what came back: those answers are on the ticket, or in the line that gave it to
                    # him, and are read for something outbound only when he put the ticket in the owner's hands. One that
                    # no note holds was shown there in part: the reader is sent to the ticket, so it holds the whole now
                    read += [h_said] if put else []
                    if put and not h_noted:
                        store.append(c, S.console, tid, "ticket.note", {"job": str(h["id"]), "text": (
                            f"The whole answer of job {str(h['id'])[:8]} ({h['agent'] or 'a job'}), which this ticket came back with: {h_said}")})
                elif h_said:
                    read.append(h_said)
                    if not h_noted:
                        store.append(c, S.console, tid, "ticket.note", {"job": str(h["id"]), "text": (
                            f"Job {str(h['id'])[:8]} ({h['agent'] or 'a job'}) ended while other work on this ticket was "
                            f"going; its answer: {cut_shown(h_said)}")})
                waits_on(c, h["id"], tid, False)
            if read and reviewer in profiles.all_profiles() and reviewer != j["agent"] \
                    and proof.is_outbound(" ".join(read)) and not c.execute(
                        "select 1 from jobs where ticket_id = %s and agent = %s and payload->>'review' = 'true' "
                        "and created_at >= %s limit 1", (tid, reviewer, since)).fetchone():
                last = c.execute("select last_seq from tickets where id = %s", (tid,)).fetchone()["last_seq"]
                ask_review(c, reviewer, {"ticket_id": tid, "seq": last}, proof.REVIEW_OUTBOUND.format(tid=tid, who=who))
            continue
        else:
            # What is true of it: its answer is on the ticket (the runner's note), so it did write; what it did not do
            # is say where the ticket stands. (Until 0.9.89 the line said it "ended without writing its outcome",
            # beside the agent's own notes.)
            # A line about a job says only what was checked of it (MISTAKES, 13 Dec 2026). When the sweep brings the
            # ticket back, what it checked is said: nothing on the ticket runs or is about to, and no request of it
            # waits at the check. It did not check that "nothing has moved it since", which the line said until a
            # review of 0.9.89: other jobs may have ended on it since, and their answers are named below.
            text = (f"Job {short} ({who}) ended " + (
                        "and left this ticket open, without saying where it stands (done, or in your hands with a question). "
                        if t["status"] == "open" else f"without changing where this ticket stands ({t['status']}). ")
                    + ("Checked now: no work on this ticket is running or about to start, and no request of it waits for "
                       "your answer at the check. " if only else "")
                    + (("Its answer is in its note on this ticket." if only else "Its answer is the note above.") if noted
                       else f"Its answer: {cut_shown(said)}" if said else "It gave no answer."))
        # A failed job his answer was for (his Answer, or his chat reply bound to it), this one or one held for this
        # ticket, brings it back whatever its earlier attempt left it as (waiting-outside, for one), now or when the other
        # work on it ends: his instruction is otherwise lost with nobody told.
        his = made_for.get("ticket") == tid or (mine and tid in bound)
        owed = (state == "failed" and his) or bool(c.execute(
            "select 1 from jobs where id <> %s and state = 'failed' and created_by = 'owner' and result->'outcome_waits' ? %s "
            "and (payload->'answer'->>'ticket' = %s or (kind = 'talk' and payload->'bound' @> %s)) limit 1",
            (jid, tid, tid, Jsonb([{"id": tid}]))).fetchone())
        returns = last or t["status"] == "open" or (owed and t["status"] not in ("done", "dropped", "waiting-owner"))
        if returns and not busy and not last and callers_time(c, tid, j, state):
            # Its caller moves it on; the sweep brings it back if nobody has. Held exactly as by work still going:
            # the mark is set, a failed job's reason is still put on the ticket below, and nothing else is written.
            busy = True
        if returns and not heard and not busy:
            # The answers of other jobs that ended on it while this one was going are read with this one, and the
            # owner reads those the ticket does not already hold. One that failed is named too, with where its reason
            # is (its own note, written when it failed): until a fix-check of 0.9.89 only those that ended well were
            # named and counted, so a ticket whose handed work had failed told him to read just the chief's outcome.
            held = c.execute("select id, kind, agent, ticket_id, payload, created_at, claimed_at, created_by, state, result "
                             "from jobs where id <> %s and state in ('done', 'failed') and result->'outcome_waits' ? %s "
                             "order by finished_at", (jid, tid)).fetchall()
            also, answers = [], [(f"Job {short} ({who})", said)]
            for h in held:
                if h["state"] == "failed":
                    text += (f" Job {str(h['id'])[:8]} ({h['agent'] or 'a job'}) did not finish before it; why is in "
                             "the note about it on this ticket.")
                    continue
                h_said, h_noted = final_answer(c, tid, h, h["result"] or {})
                also.append(h_said)
                # each is named, so the line never reads as if this job were all that happened on the ticket
                text += f" Job {str(h['id'])[:8]} ({h['agent'] or 'a job'}) ended before it; " + (
                    f"its answer: {cut_shown(h_said)}" if h_said and not h_noted else
                    "its answer is in its note on this ticket." if h_said else "it gave no answer.")
                answers.append((f"Job {str(h['id'])[:8]} ({h['agent'] or 'a job'}), before it,", h_said))
            # (its end as it is being reported now: the row may not hold it yet)
            ended = {**j, "state": state, "result": {**(j["result"] or {}), **(result or {})}}
            where, why = to_the_chief(c, tid, t["title"], ended, held, text, answers, last)
            if where != "owner":
                # The outcomes wait for the chief's turn as for any work on the ticket: his turn's own end reads them,
                # and the sweep brings the ticket back to the owner when that turn cannot run.
                waits_on(c, jid, tid, True)
                if where == "wait" and state == "failed" and not only:      # its reason is put on the ticket all the same
                    store.append(c, S.console, tid, "ticket.note", {"text": text, "job": str(jid)})
                continue
            for h in c.execute("select id from jobs where id <> %s and result->'outcome_waits' ? %s", (jid, tid)).fetchall():
                waits_on(c, h["id"], tid, False)
            waits_on(c, jid, tid, False)
            # the next step names how many outcomes there are to read, not only the last job's
            # in words, not job numbers (1.2.6): the note below the line names each job for whoever needs them
            next_step = TWICE_WORDS if why == "twice" or (
                settings.ended_work_to_chief() and times_at_chief(c, tid) >= CHIEF_TIMES) else OUTCOME_WORDS.format(
                more=f" (and {len(held)} earlier run{'s' if len(held) != 1 else ''} with it)" if held else "")
            on_it = work_waiting(c, tid, but=jid, running=True) if last else None
            if on_it:
                why = f"Work on it that was handed on still goes on: {on_it['agent']}."
            # The line shows the beginning of an answer no note holds. The owner, and the fresh reader who is sent to the
            # ticket, find the whole there: a draft may stand at its end.
            for one, its, has in [(j, said, noted), *((h, *final_answer(c, tid, h, h["result"] or {})) for h in held if h["state"] == "done")]:
                if settings.ended_work_to_chief() and (state if one is j else "done") != "failed" and not has and cut_shown(its) != its:
                    store.append(c, S.console, tid, "ticket.note", {"job": str(one["id"]), "text": (
                        f"The whole answer of job {str(one['id'])[:8]} ({one['agent'] or 'a job'}): {its}")})
            if why and why != "twice":
                next_step += " " + why
                text += " " + why
            e = store.append(c, S.console, tid, "ticket.changed", {"set": {
                "status": "waiting-owner", "waiting_on": "owner", "next_step": next_step}, "note": text})
            back.append(tid)
            reviewer = proof.reviewer()
            # Read for something outbound in the answers themselves, this job's and those held for it, not in the line
            # that only points to them.
            if reviewer in profiles.all_profiles() and reviewer != j["agent"] and proof.is_outbound(
                    t["title"], t["next_step"] or "", " ".join([text, said, *also])):
                ask_review(c, reviewer, {"ticket_id": tid, "seq": e["seq"]},
                           proof.REVIEW_OUTBOUND.format(tid=tid, who=who))
            continue
        if returns and not heard and busy:
            waits_on(c, jid, tid, True)         # the ticket comes back when that work ends, or stops moving
        else:
            waits_on(c, jid, tid, False)
        if (state == "failed" and not only) or (state != "failed" and not busy):
            store.append(c, S.console, tid, "ticket.note", {"text": text, "job": str(jid)})
    return back


def last_ended(c: psycopg.Connection, tid: str) -> dict | None:
    """The work on this ticket that ended last (a job that carries it, his chat reply bound to it, work handed on for
    it; not a review): its state, who made it, and for how many minutes it has been over."""
    return c.execute("select j.id, j.state, j.created_by, j.payload, extract(epoch from now() - j.finished_at) / 60 as ended_for "
                     "from jobs j where j.state in ('done', 'failed') and j.finished_at is not null and j.kind = any(%(kinds)s) "
                     "and coalesce(j.payload->>'review', '') <> 'true' and " + ON_TICKET + " order by j.finished_at desc limit 1",
                     {"kinds": list(WORK_KINDS), "tid": tid, "bound": Jsonb([{"id": tid}])}).fetchone()


def callers_time(c: psycopg.Connection, tid: str, j: dict, state: str) -> bool:
    """Whether this ticket is still its caller's to move on, as job `j` (ending now, or ended earlier and read again)
    asks to bring it back. The time is the ticket's: it runs from the end of the last work on the ticket, it is that
    work's caller who has it (called_work_waits), and only work that ended well gives it. Asked in outcome_back
    itself, so every way a ticket is brought back passes it: a job's own end, the sweep's release of a waiting
    outcome, and the sweep's second try of an outcome that could not be written. (A fix-check of 0.9.89: the rule
    stood in the release alone, and the second try of an earlier job's outcome, a job the owner's own Answer had
    made, brought the ticket back a minute after work that job had called had ended.)"""
    mine = c.execute("select extract(epoch from now() - finished_at) / 60 as ended_for from jobs where id = %s "
                     "and state in ('done', 'failed') and finished_at is not null", (j["id"],)).fetchone()
    # (a job whose end is being reported in this moment may not be marked ended yet: it is the last to end)
    last = last_ended(c, tid) if mine else None
    if not last or last["id"] == j["id"]:
        who, how, ended_for = j, state, float(mine["ended_for"]) if mine else 0.0
    else:
        who, how, ended_for = last, last["state"], float(last["ended_for"])
    return how == "done" and ended_for < called_work_waits(c, who)


def release_waits(c: psycopg.Connection) -> int:
    """The sweep's part: an ended job's outcome that waited on other work on its ticket, where that work is no longer
    moving (held for a limit or credits, or not taken by any runner for ten minutes: work_waiting), no request of the
    ticket's waits for his answer at the check, and the time its caller had to move it on is over: its ticket is
    brought back now, as the last job to end would have. Each in its own savepoint; one that cannot be written now
    keeps its mark and is tried again next minute. Returns how many tickets came back."""
    n = 0
    # The job that ended last is taken first: it is the one that brings its ticket back, and it reads the answers of
    # those that ended before it (a line about "job X" is then about the last thing that happened on the ticket).
    for j in c.execute("select id, state, result, created_by, payload from jobs where state in ('done', 'failed') "
                       "and jsonb_typeof(result->'outcome_waits') = 'array' order by finished_at desc nulls last").fetchall():
        for tid in list(j["result"]["outcome_waits"]):
            # (a job taken earlier in this sweep may have brought the ticket back and taken this mark with it)
            if not isinstance(tid, str) or not c.execute("select 1 from jobs where id = %s and result->'outcome_waits' ? %s",
                                                         (j["id"], tid)).fetchone() \
                    or work_waiting(c, tid, but=j["id"], running=True) or card_waiting(c, tid, pending=True) \
                    or outcome_due(c, tid, but=j["id"]):
                continue
            # The caller's time is the ticket's, not each job's: it runs from the end of the last work on the ticket,
            # and it is that work's caller who has it. Counted per ended job, an older job's mark brought the ticket
            # back a minute after a later called job ended, and a job his own Answer made brought it back at once
            # although work that job had called had only just ended (a review of 0.9.89). outcome_back asks it too,
            # for every way a ticket comes back; asked here first, so a ticket in its caller's time is not locked
            # and read every minute.
            if callers_time(c, tid, j, j["state"]):
                continue
            try:
                with c.transaction():
                    back = outcome_back(c, j["id"], j["state"], j["result"] or {}, only=tid)
            except Exception as err:
                logs.warn(f"jobs: {str(j['id'])[:8]}: its ticket {tid} could not be brought back yet: {err}")
                continue
            for b in back:
                n += 1
                t = c.execute("select title from tickets where id = %s", (b,)).fetchone()
                try:
                    S.push.notify("Waiting on you", f"{b} {t['title'] if t else ''}", f"/ticket/{b}", tag=b)
                except Exception as err:
                    logs.warn(f"tickets: {b} is back on the Waiting list; the notification could not be sent: {err}")
    return n


def bring_back(c: psycopg.Connection, jid: uuid.UUID, state: str, result: dict) -> bool:
    """outcome_back in a savepoint of the caller's transaction. When it cannot be written now, the job is marked so the
    sweep tries again (an ended job is never reported twice, and never left unreported). True when it was written."""
    try:
        with c.transaction():
            back = outcome_back(c, jid, state, result)
    except Exception as err:        # any error, not only the database's: the job's own end is never taken back by it
        logs.warn(f"jobs: {str(jid)[:8]} ended, but its outcome could not be put on its ticket yet: {err}")
        c.execute("update jobs set result = coalesce(result, '{}'::jsonb) || '{\"outcome_due\": true}'::jsonb where id = %s", (jid,))
        return False
    c.execute("update jobs set result = result - 'outcome_due' where id = %s and result ? 'outcome_due'", (jid,))
    for tid in back:
        t = c.execute("select title from tickets where id = %s", (tid,)).fetchone()
        try:
            S.push.notify("Waiting on you", f"{tid} {t['title'] if t else ''}", f"/ticket/{tid}", tag=tid)
        except Exception as err:    # the ticket is on his list whatever the phone hears
            logs.warn(f"tickets: {tid} is back on the Waiting list; the notification could not be sent: {err}")
    return True


def job_ended(c: psycopg.Connection, jid: uuid.UUID, state: str, result: dict) -> bool:
    """A job has ended, however it ended (the runner's report, given up by the sweep, stopped before it started): the
    chief is woken when it was handed work, and then its tickets hear. In that order, and only here: the chief's turn
    counts as work on the ticket the work was handed for, so the ticket is asked whether anything on it still moves
    only once that turn is queued. (A fix-check of 0.9.89: two of the three places that end a job did it the other
    way round, put the ticket on the owner's list and then woke the chief to act on it. Three copies of one order
    is two too many.) True when the tickets heard; else the sweep tries again."""
    tell_cards(c, jid)
    handed_back(c, jid, state, result)
    for t in c.execute("select ticket_id as id from jobs where id::text = %(j)s and ticket_id is not null union "
                       "select r.ticket_id from code_reviews r join jobs j on j.id = r.id "
                       "where j.payload->'review'->>'asked_in' = %(j)s", {"j": str(jid)}).fetchall():
        try:
            with c.transaction():
                go_on_from_review(c, t["id"])
        except Exception as err:        # the job's own end is never taken back by it
            logs.warn(f"reviews: {t['id']}: its review's verdict could not be moved on: {err}")
    return bring_back(c, jid, state, result)


def answer_job(c: psycopg.Connection, jid: uuid.UUID, tid: str, seq: int) -> bool:
    """True when that job is the one the console made for his answer at seq on this ticket."""
    return bool(c.execute("select 1 from jobs where id = %s and created_by = 'owner' and ticket_id = %s "
                          "and payload->'answer' = %s", (jid, tid, Jsonb({"ticket": tid, "seq": seq}))).fetchone())


SUBMISSION = re.compile(r"[A-Za-z0-9-]{8,64}")


def resubmitted(c: psycopg.Connection, tid: str, sub: str) -> tuple[dict, dict] | None:
    """The same submission of the Answer form arriving again (its response was lost and the page sent it again, even
    after the work it started has ended): what the first did, and nothing new. Each submission carries its own id."""
    if not SUBMISSION.fullmatch(sub or ""):
        return None
    lock_ticket(c, tid)
    e = c.execute("select seq from events where ticket_id = %s and writer = %s and kind = 'ticket.changed' "
                  "and payload->>'sub' = %s order by seq desc limit 1", (tid, S.owner.name, sub)).fetchone()
    if not e:
        return None
    j = c.execute("select id, agent from jobs where created_by = 'owner' and ticket_id = %s and payload->'answer' = %s "
                  "order by created_at desc limit 1", (tid, Jsonb({"ticket": tid, "seq": e["seq"]}))).fetchone()
    return {"seq": e["seq"]}, ({"sent_to": j["agent"], "job": str(j["id"]), "said": f"Already sent to {j['agent']}; "
                               "not sent again. The outcome comes back to this ticket."} if j else
                              {"said": "Already recorded; not recorded or sent again."})


def repeated_answer(c: psycopg.Connection, tid: str, text: str) -> tuple[dict, dict] | None:
    """The same answer sent again while the work his last answer started has not ended (a response lost on the way
    and the form sent again, a second tab): what the first one did, and nothing new. A new answer in other words, or
    the same words once that work has ended, is a new answer."""
    lock_ticket(c, tid)
    last = c.execute("select seq, payload from events where ticket_id = %s and writer = %s and kind = 'ticket.changed' "
                     "order by seq desc limit 1", (tid, S.owner.name)).fetchone()
    p = (last or {}).get("payload") or {}
    if not last or p.get("via") != "answer" or " ".join(str(p.get("note") or "").split()) != " ".join(text.split()):
        return None
    j = c.execute("select id, agent from jobs where created_by = 'owner' and ticket_id = %s and payload->'answer' = %s "
                  "and state in ('queued', 'claimed')", (tid, Jsonb({"ticket": tid, "seq": last["seq"]}))).fetchone()
    if not j:
        return None
    return {"seq": last["seq"]}, {"sent_to": j["agent"], "job": str(j["id"]),
                                  "said": f"Already sent to {j['agent']}; not sent again. The outcome will come back to this ticket."}


@app.post("/ticket/{tid}/answer")
def answer(request: Request, tid: str, action: str = Form(""), text: str = Form(""), sub: str = Form(""),
           seen: str = Form(""), choice: str = Form(""), _: str = Depends(owner)):
    sent = {}
    if choice.strip():
        # One of the fixed answers an agent gave (1.0.1): the button itself carries it, so the tap answers with or
        # without the page's script. It is his answer, with anything he typed under it. Only an answer offered on
        # the ticket is taken: the form's word for it is checked against the ticket's own choices below.
        action = "answer"
    if not action:
        raise HTTPException(400, "nothing was chosen")
    with S.pool.connection() as c:      # his answer and the work it starts are stored together, or neither is
        if choice.strip():
            offered = c.execute("select fields->'choices' as ch, fields->>'fix_card' as card, status from tickets where id = %s", (tid,)).fetchone()
            said = " ".join(choice.split())
            if offered and offered["status"] == "waiting-owner" and tid in stopped_by_review(c) \
                    and not review_card_stands(c, tid, {"fix_card": offered["card"]}):
                raise HTTPException(409, f"The last review of {tid} said fix first, and you have not been asked about it yet. Nothing was sent: "
                                         "its card comes, or answer in your own words.")
            if not offered or offered["status"] != "waiting-owner" or said not in choices_of(offered["ch"]):
                raise HTTPException(409, f"That answer is not offered on {tid} any more. Reload the page.")
            if offered["card"] and said in (FIX, FIX_OTHER, ACCEPT, GO_BACK):
                shown = seen_of(seen)
                if shown is None:
                    raise HTTPException(409, NO_SEEN.format(tid=tid))
                lock_ticket(c, tid)
                sent = review_choice(c, tid, said, text.strip() if text.strip() != said else "", sub if SUBMISSION.fullmatch(sub or "") else "", shown)
                status = c.execute("select status from tickets where id = %s", (tid,)).fetchone()["status"]
                c.commit()
                if request.headers.get("x-requested-with") == "fetch":
                    return JSONResponse({"ticket": tid, "status": status, **sent})
                return RedirectResponse(request.headers.get("referer") or "/waiting", status_code=303)
            text = said + ("\n\n" + text.strip() if text.strip() and text.strip() != said else "")
        try:
            if SUBMISSION.fullmatch(sub or ""):
                # the same submission is the same action and words: the same form sent with other words is new
                sub = f"{sub[:47]}-" + hashlib.sha256(f"{action}\n{text.strip()}".encode("utf-8")).hexdigest()[:16]
            # A form with a submission id says itself whether it was sent before; the words are compared only
            # for a form without one (a page from before 0.9.84): the same "Yes" to a new question is a new answer.
            again = (resubmitted(c, tid, sub) or (None if SUBMISSION.fullmatch(sub or "") else repeated_answer(c, tid, text))
                     ) if action in ("answer", "start") else None
            if again:
                e, sent = again
            else:
                # An Answer is his approval of what he read: the page says which version of the ticket that was.
                shown = seen_of(seen)
                # His words on a ticket his agents hold (1.0.2) are his approval of what he read, as an Answer is;
                # a start with no words approves nothing and needs no page.
                worded = action == "answer" or (action == "start" and bool(text.strip()))
                if worded and shown is None:
                    raise HTTPException(409, NO_SEEN.format(tid=tid))
                if action == "start":
                    lock_ticket(c, tid)
                    may_start(c, tid, bool(text.strip()))
                e = owner_decision(c, tid, action, text, sub if SUBMISSION.fullmatch(sub or "") else "",
                                   seen=shown if worded or action in ("done", "drop", "start", "later") else None)
                if action == "answer":
                    sent = answer_starts_work(c, tid, e["seq"], text)
                elif action == "start":
                    sent = answer_starts_work(c, tid, e["seq"], text.strip() or decisions.START_WORDS,
                                              go=not text.strip(), started=not text.strip())
        except psycopg.Error as err:
            raise db_error(err)
        status = c.execute("select status from tickets where id = %s", (tid,)).fetchone()["status"]
    if request.headers.get("x-requested-with") == "fetch":
        return JSONResponse({"ticket": tid, "seq": e["seq"], "status": status, **sent})
    return RedirectResponse(request.headers.get("referer") or "/waiting", status_code=303)


@app.post("/ticket/{tid}/start")
def start_now(request: Request, tid: str, seen: str = Form(""), _: str = Depends(owner)):
    """A ticket his agents hold is started with one tap. Since 1.0.2 this is so for any such ticket on which no work
    waits or runs: where his own words are the last on it they are sent on, as below; where they are not (nobody
    ever worked it, or an agent wrote last and it stopped), the tap is recorded as a start with no words and the
    agent is told to do the ticket's next step, with no approval beyond what the ticket already holds. On 15 Dec
    2026 the first ticket he opened was one that had never been started, and its page had no button for his words.

    His last word on a ticket an agent holds is sent on now (1.0.1). On 15 Dec 2026 four tickets were found on
    which the owner had answered days before and nobody had acted: an answer given in a chat or before answers
    started work, with nothing behind it. The Work page shows such a ticket as stuck with "Start it now"; this sends
    his own last words on it to whoever worked it (else the chief), as an answer is sent, and starts nothing when
    someone has written on the ticket since, or work on it is already waiting or running."""
    with S.pool.connection() as c:
        lock_ticket(c, tid)
        t = c.execute("select status from tickets where id = %s", (tid,)).fetchone()
        if not t:
            raise HTTPException(404, "no such ticket")
        if t["status"] != "open":
            raise HTTPException(409, f"{tid} is not with your agents now. Open it to see where it stands.")
        shown = seen_of(seen)
        stale = changed_since(c, tid, shown, act="start") if shown is not None else ""
        if stale:                       # its next step, or whose words are last on it, is not what the row said
            raise HTTPException(409, stale)
        last = c.execute("select seq, writer, payload from events where ticket_id = %s order by seq desc limit 1", (tid,)).fetchone()
        p = (last["payload"] or {}) if last else {}
        said = str(p.get("note") or p.get("text") or "").strip()
        may_start(c, tid, False)
        if last and last["writer"] == S.owner.name and said and not p.get("start"):
            sent = answer_starts_work(c, tid, last["seq"], said, go=True)
        else:
            # nothing of his waits on it: a start and nothing more, recorded as his tap
            e = owner_decision(c, tid, "start", "")
            sent = answer_starts_work(c, tid, e["seq"], decisions.START_WORDS, go=True, started=True)
    if request.headers.get("x-requested-with") == "fetch":
        return JSONResponse({"ticket": tid, **sent})
    return RedirectResponse(f"/ticket/{tid}", status_code=303)


def may_start(c: psycopg.Connection, tid: str, worded: bool) -> None:
    """Refuses, in words fit to show, a start that would do nothing or do it twice: where answers start no work in
    this installation, and (for a start with no words) where work on the ticket already waits or runs. His words on
    a ticket that is being worked are taken: they get a job of their own, as a second answer does."""
    if not settings.answer_starts_work():
        raise HTTPException(409, "Answers do not start work in this installation (Settings); say it to an agent on Talk.")
    if not worded and work_waiting(c, tid, running=True):
        raise HTTPException(409, f"Work on {tid} is already waiting to start or running. Write what they should know, "
                                 "then tell them.")


def never_worked(c: psycopg.Connection, tid: str) -> bool:
    """True when no agent ever took work on this ticket: no job on it was ever taken by a runner."""
    return not c.execute("select 1 from jobs j where j.claimed_at is not null and j.kind = any(%(kinds)s) and "
                         "coalesce(j.payload->>'review', '') <> 'true' and " + ON_TICKET + " limit 1",
                         on_ticket(tid, kinds=list(WORK_KINDS))).fetchone()


def how_it_stands(status: str, quiet: int, stuck: bool, untouched: bool, last_his: bool, last_start: bool, who: str,
                  when: str, on: str) -> tuple[str, str]:
    """(what the Work page and the ticket's page say of a ticket his agents hold, what Start it now does there or "").
    One wording in both places (1.0.2)."""
    if status == "waiting-outside":
        # waiting on someone else is no reason to lose sight of it: unmoved for as long, it is stuck too
        return (f"Stuck: waiting on {on} for {quiet} days, with nothing moved." if stuck
                else f"Waiting on {on}. Last moved {when}."), ""
    if stuck and last_his and not last_start:
        return (f"Stuck. You wrote on it {when} and nobody has picked it up.",
                "Sends your last words on it to the agent who worked it, or to the chief.")
    starts = "Starts its next step with the agent who worked it, or the chief."
    if stuck and last_his:
        return f"Stuck. You started it {when} and nobody has picked it up.", starts
    if stuck and untouched:
        return f"Never started. It has been on the list for {quiet} days and no agent has worked on it.", starts
    if stuck:
        return f"Stuck: nothing has moved for {quiet} days." + (f" {who} touched it last." if who else ""), starts
    return (f"{who} moved it {when}." if who else f"Moved {when}."), ""


NOT_RIGHT_ASK = (
    "The owner looked at finished work, ticket {old} ({title}), and says of it, in his own words:\n\n{text}\n\n"
    "This is a new ask, on its own ticket {new}. {old} stays closed: it is the record of what was delivered. Read the "
    "log of {old} first, then put right what he found, or tell him plainly why it stands as it is. Close {new} with "
    "evidence when that is done.")


@app.post("/ticket/{tid}/not-right")
def not_right(request: Request, tid: str, text: str = Form(""), _: str = Depends(owner)):
    """What the owner has to say about finished work opens a new ticket for whoever did the work (1.0.1). Finished
    work is read, never answered; his words on it are a new ask, and the finished ticket stays closed as the record of
    what was delivered. The new ticket names the one it follows, and work on it starts at once, as with an answer."""
    text = text.strip()
    if not text:
        raise HTTPException(400, "Say what is wrong, missing or should be different: the new ticket carries your words.")
    with S.pool.connection() as c:
        lock_ticket(c, tid)
        old = c.execute("select title, lane, status from tickets where id = %s", (tid,)).fetchone()
        if not old:
            raise HTTPException(404, "no such ticket")
        if old["status"] not in ("done", "dropped"):
            raise HTTPException(409, f"{tid} is not finished: say it on the ticket itself.")
        agent = worker_of(c, tid)
        if not agent:
            raise HTTPException(409, f"Nobody can take this up: no agent worked {tid} and no chief is set. Your words were "
                                     "not taken. Send them to an agent on Talk, or set a chief.")
        pr = profiles.all_profiles()[agent]
        new = store.next_ticket_id(c)
        title = " ".join(str(old["title"] or tid).split())
        today = dt.datetime.now(routines.zone()).date().isoformat()
        fields = {"id": new, "title": ("Not right: " + title)[:140], "status": "open", "lane": str(old["lane"] or "general"),
                  "asked": today, "source": f"owner, on finished work {tid}", "follows": tid,
                  "ask": f"The owner, {today}, on {tid} ({title}), which was closed: {text}",
                  "done_means": f"What he found wrong with {tid} is put right, with evidence, or he is told plainly why it stands.",
                  "next_step": f"{agent} acts on his words; they are in the ask.", "waiting_on": "", "due": "", "evidence": []}
        store.append(c, S.owner, new, "ticket.created", {"fields": fields})
        jid = store.enqueue_job(c, "owner", "call", agent=agent, ticket=new, runner=pr.runner or None, payload={
            "instruction": NOT_RIGHT_ASK.format(old=tid, new=new, title=title, text=text),
            "reply_thread": thread_of(agent), "for_owner": True})
        store.append(c, S.console, tid, "ticket.note", {
            "text": f"The owner said of this finished work: “{text[:400]}”. {new} is opened for {agent} with his words "
                    f"(job {str(jid)[:8]}); this ticket stays closed.", "job": str(jid)})
    if request.headers.get("x-requested-with") == "fetch":
        return JSONResponse({"ticket": new, "sent_to": agent, "said": f"{new} is opened with {agent}. This one stays closed."})
    return RedirectResponse(f"/ticket/{new}", status_code=303)


def said_and_changed(e: dict) -> tuple[str, list[tuple[str, str]]]:
    """An event as the ticket's page shows it: the words said, and beside them, smaller, each field it changed
    (0.9.90). `describe` gives the same as one line, for an agent and for the record; until then the page showed
    that line, and a picture given with an answer stood inside quotes and brackets as its path."""
    p = e["payload"]
    if e["kind"] != "ticket.changed" or not isinstance(p.get("set"), dict):
        return take_notes(describe(e))[0], []
    changed = [(k.replace("_", " "), (json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v or "(empty)"))
               for k, v in p["set"].items()]
    return str(p.get("note") or ""), changed


NOT_A_RESULT = re.compile(r"^(?:" + re.escape(proof.MARK) + r"|\S+ started again after the switch:|Checked at closing\.)")


def result_said(events: list[dict]) -> tuple[str, list[str]]:
    """(the note an agent closed a ticket with, what agents wrote on it, newest first): what `results.words` says the
    result from. Not the console's lines, the owner's own, a fresh reader's verdict or a machine's report."""
    closing, said = "", []
    for e in reversed(events):
        p = e["payload"] or {}
        text = take_notes(str(p.get("note") or p.get("text") or ""))[0].strip()
        if not text or e["writer"] in (S.owner.name, S.console.name) or NOT_A_RESULT.match(text):
            continue
        if not closing and isinstance(p.get("set"), dict) and p["set"].get("status") == "done":
            closing = text
        else:
            said.append(text)
    return closing, said[:12]


def describe(e: dict) -> str:
    p = e["payload"]
    if e["kind"] == "ticket.changed":
        s = "; ".join(f"{k} → {json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v or '(empty)'}"
                      for k, v in p["set"].items())
        return (f"“{p['note']}”  [{s}]") if p.get("note") else s
    if e["kind"] == "ticket.note":
        return p.get("text", "")
    if e["kind"] == "ticket.imported":
        return f"imported from {p.get('file', {}).get('name', 'a file')}"
    return "created"


@app.get("/ticket/{tid}", response_class=HTMLResponse)
def ticket(request: Request, tid: str, _: str = Depends(owner)):
    with S.pool.connection() as c:
        reviews, review_now = ticket_reviews(c, tid)
    with S.pool.connection() as c:
        t = c.execute("select * from tickets where id = %s", (tid,)).fetchone()
        if not t:
            raise HTTPException(404, "no such ticket")
        events = c.execute("select seq, at, writer, kind, payload from events "
                           "where ticket_id = %s order by seq", (tid,)).fetchall()
        held = t["status"] in ("open", "waiting-outside")
        busy = work_waiting(c, tid, running=True) if held else None
        chief_has = (with_the_chief(c, tid) or (not_started(c, tid)[0] if not busy else "")) if held else ""
        untouched = held and len(events) <= 1 and never_worked(c, tid)
    old_log = ""
    for e in events:
        e["what"] = describe(e)
        e["said"], e["changes"] = said_and_changed(e)
        if e["kind"] == "ticket.imported":
            old_log = e["payload"].get("file", {}).get("text", "").partition("## Log")[2].strip()
    today = dt.datetime.now(routines.zone()).date()
    due_said, due_late, _soon = due_words(day_of(t["fields"].get("due")), today)
    moved = ago_words(t["updated_at"].astimezone(routines.zone()).date(), today)
    evidence = [str(x) for x in (t["fields"].get("evidence") or []) if str(x).strip()]
    # what a finished ticket shows first: the proof it was closed on, else the last words said on it
    result = ""
    if t["status"] == "done":                    # in words, then the work itself (1.0.7)
        closing, said = result_said(events)
        result = results.words(evidence, closing, said) or (
            "You closed it, with no words added." if any(results.SAID_FOR_HIM.match(x) for x in evidence) else "")
    elif t["status"] == "dropped":
        result = evidence[-1] if evidence else next((e["said"] for e in reversed(events) if e.get("said")), "")
    made_files = results.of_ticket(evidence) if t["status"] == "done" else []
    made_pages = results.pages_of(evidence) if t["status"] == "done" else []
    # A ticket his agents hold (1.0.2): its page says how it stands in the words of the Work page, shows what was
    # asked, his own earlier words in it included, and takes his word: sent on to an agent, or a start with a tap.
    stands, asked = "", ""
    offered = choices_of(t["fields"].get("choices")) if t["status"] == "waiting-owner" else []
    if offered:         # an agent's answers for work whose review said fix first are not offered (1.3.0)
        with S.pool.connection() as c:
            if tid in stopped_by_review(c) and not review_card_stands(c, tid, t["fields"]):
                offered = []
    if held:
        quiet = (dt.datetime.now(dt.timezone.utc) - t["updated_at"]).days
        last = events[-1] if events else {"writer": "", "payload": {}}
        who = ("You" if last["writer"] == S.owner.name else str(last["writer"]).capitalize()
               if last["writer"] in set(profiles.all_profiles()) else "")
        if chief_has:
            stands = chief_has
        elif busy:
            stands = f"{str(busy['agent']).capitalize()} has it now: work on it is waiting to start or running."
        else:
            stands = how_it_stands(t["status"], quiet, quiet >= max(1, int(settings.get("stuck_after_days") or 5)), untouched,
                                   last["writer"] == S.owner.name and bool(str((last["payload"] or {}).get("note")
                                                                                or (last["payload"] or {}).get("text") or "").strip()),
                                   bool((last["payload"] or {}).get("start")), who, moved,
                                   " ".join(str(t["fields"].get("waiting_on") or "someone else").split())[:120])[0]
        asked, title = str(t["fields"].get("ask") or "").strip(), str(t["title"] or "").strip()
        if title and asked.startswith(title):
            asked = asked[len(title):].lstrip(" \n.:")      # an imported ask opens with its own title: said once
    return page(request, "ticket.html", t=t, f=t["fields"], events=events, old_log=old_log, reviews=reviews, review_now=review_now,
                asked_words=ago_words(day_of(t["fields"].get("asked")), today), due_said=due_said, due_late=due_late,
                moved=moved, result=result, cards=made_files, pages=made_pages, stands=stands, asked=asked, busy=bool(busy), choices=offered,
                later=str(t["fields"].get("later_until") or "") if str(t["fields"].get("later_until") or "") > today.isoformat() else "")


READY = re.compile(r"\s*start\b", re.I)


def is_ready(choices) -> bool:
    """Work that is the agents' and needs only his tap to begin: the first of its fixed answers starts it (1.1.9)."""
    got = choices_of(choices)
    return bool(got) and bool(READY.match(got[0]))


def stopped_by_review(c: psycopg.Connection) -> set[str]:
    """Tickets on his list whose last review said fix first, and which he has not accepted so: whatever answers an agent
    wrote for one, it is not work that only needs a tap to begin (1.2.0)."""
    last = c.execute("select distinct on (r.ticket_id) r.ticket_id, r.verdict, r.head from code_reviews r join tickets t on t.id = r.ticket_id "
                     "where t.status = 'waiting-owner' and r.state = 'done' order by r.ticket_id, coalesce(r.done_at, r.created_at) desc").fetchall()
    return {r["ticket_id"] for r in last if r["verdict"] == "fix first" and not accepted_by_him(c, r["ticket_id"], r["head"])}


@app.get("/work", response_class=HTMLResponse)
def work(request: Request, _: str = Depends(owner)):
    """What his agents hold, by area, with what is stuck first (0.9.99). A ticket is stuck when nothing has moved on
    it for `stuck_after_days`; why is read from who moved it last."""
    days = max(1, int(settings.get("stuck_after_days") or 5))
    with S.pool.connection() as c:
        rows = c.execute(
            "select t.id, t.title, t.lane, t.status, t.updated_at, t.fields->>'waiting_on' as waiting_on, "
            "(select e.writer from events e where e.ticket_id = t.id order by e.seq desc limit 1) as last_writer, "
            "(select e.payload ? 'start' from events e where e.ticket_id = t.id order by e.seq desc limit 1) as last_start, "
            "(select coalesce(e.payload->>'note', e.payload->>'text', '') from events e where e.ticket_id = t.id "
            "order by e.seq desc limit 1) as last_said, "
            "(select count(*) from events e where e.ticket_id = t.id) as n_events, "
            "(select max(e.seq) from events e where e.ticket_id = t.id) as last_seq, "
            "exists (select 1 from jobs j where j.claimed_at is not null and j.kind = any(%(kinds)s) and "
            "coalesce(j.payload->>'review', '') <> 'true' and (j.ticket_id = t.id or j.payload->>'for_ticket' = t.id "
            "or (j.kind = 'talk' and j.created_by = 'owner' and j.payload->'bound' @> jsonb_build_array("
            "jsonb_build_object('id', t.id))))) as worked "
            "from tickets t where t.status in ('open', 'waiting-outside') order by t.updated_at",
            {"kinds": list(WORK_KINDS)}).fetchall()
        list_marks(c, rows)
        chief_has = {x["ticket_id"]: with_the_chief(c, x["ticket_id"]) for x in c.execute(
            "select distinct ticket_id from jobs where payload ? 'came_back' and state in ('queued', 'claimed')").fetchall()}
        # what is his agents' to do and needs only his tap to begin stands here too, as on his own list (1.1.9)
        day = dt.datetime.now(routines.zone()).date()
        not_shipped = stopped_by_review(c)
        ready = [waiting_row(dict(r), day) for r in c.execute(WAITING_ROWS).fetchall() if is_ready(r["choices"]) and r["id"] not in not_shipped]
        ready = [r for r in ready if not r["later"]]
        list_marks(c, ready)
        for r in ready:
            r["asker"] = str(r["asker"] or "").capitalize() if r.get("asker") in profiles.all_profiles() else ""
    now = dt.datetime.now(dt.timezone.utc)
    today = dt.datetime.now(routines.zone()).date()
    agents = set(profiles.all_profiles())
    areas: dict[str, list] = {}
    for r in rows:
        quiet = (now - r["updated_at"]).days
        r["stuck"] = quiet >= days
        when = ago_words(r["updated_at"].astimezone(routines.zone()).date(), today)
        # an agent is named; a machine's own writer (the console, a runner) is not a "who"
        who = "You" if r["last_writer"] == S.owner.name else str(r["last_writer"]).capitalize() if r["last_writer"] in agents else ""
        # one tap starts anything of his agents' that is stuck (1.0.2): his last words where they are the last on it,
        # else its next step and nothing more
        r["why"], r["start"] = how_it_stands(
            r["status"], quiet, r["stuck"], r["n_events"] <= 1 and not r["worked"],
            # his words, not his name on the event that opened the ticket: only words can be sent on
            r["last_writer"] == S.owner.name and bool(str(r["last_said"] or "").strip()),
            bool(r["last_start"]), who, when, " ".join(str(r["waiting_on"] or "someone else").split())[:120])
        if chief_has.get(r["id"]):
            r["why"], r["start"], r["stuck"] = chief_has[r["id"]], "", False
        r["title"] = str(r["title"] or r["id"])
        areas.setdefault(str(r["lane"] or ""), []).append(r)
    shown = []
    for lane, group in areas.items():
        group.sort(key=lambda r: (not r["stuck"], r["updated_at"]))
        shown.append((lane, group, sum(1 for r in group if r["stuck"])))
    shown.sort(key=lambda a: (-a[2], -len(a[1]), a[0]))
    return page(request, "work.html", ready=ready, areas=shown, total=len(rows), stuck_n=sum(a[2] for a in shown), days=days,
                work_n=len(rows))


FINISHED_DAYS = 30
FINISHED_SHOWN = 4               # rows of an area shown before "show the rest"


@app.get("/finished", response_class=HTMLResponse)
def finished(request: Request, _: str = Depends(owner)):
    """What was finished in the last days, to be read and never to be answered (0.9.99). Since 1.0.7 it shows the work:
    by area, the area something was last finished in first, each row with what became of it in words and the files and
    pages it left. Until then it was sorted by a guess at who had asked (the word "owner" in a ticket's source), which
    put a client's finished brochure under "your agents' own work", folded, below forty releases of the tool. The
    tool's own area (the setting `tool_area`) stands last, folded; then what was closed as not needed."""
    with S.pool.connection() as c:
        rows = c.execute(
            "select t.id, t.title, t.status, t.lane, t.updated_at, t.fields->'evidence' as evidence "
            "from tickets t where t.status in ('done', 'dropped') and t.updated_at > now() - make_interval(days => %s) "
            "order by t.updated_at desc", (FINISHED_DAYS,)).fetchall()
        said: dict[str, list] = {}
        for e in c.execute("select ticket_id, writer, payload from events where ticket_id = any(%s) and "
                           "kind in ('ticket.note', 'ticket.changed') order by seq",
                           ([r["id"] for r in rows if r["status"] == "done"],)):
            said.setdefault(e["ticket_id"], []).append(e)
        list_marks(c, rows)
        work_n = c.execute("select count(*) as n from tickets where status in ('open', 'waiting-outside')").fetchone()["n"]
    tool = str(settings.get("tool_area") or "").strip().lower()
    areas: dict[str, list] = {}
    own, dropped = [], []
    for r in rows:
        proofs = [str(x) for x in r["evidence"] if str(x).strip()] if isinstance(r["evidence"], list) else []
        r["title"], r["cards"], r["pages"] = str(r["title"] or r["id"]), [], []
        lane = str(r["lane"] or "").strip()
        if r["status"] == "dropped":
            r["result"] = results.short(proofs[-1]) if proofs else ""
            dropped.append(r)
            continue
        closing, words = result_said(said.get(r["id"], []))
        r["result"] = results.words(proofs, closing, words) or (
            "You closed it." if any(results.SAID_FOR_HIM.match(x) for x in proofs) else "")
        mine = not (tool and lane.lower() == tool)
        if mine:                                   # the tool's own proofs are reports and dumps, not work to look at
            r["cards"], r["pages"] = results.of_ticket(proofs, 3), results.pages_of(proofs)
        (areas.setdefault(lane, []) if mine else own).append(r)
    return page(request, "finished.html", areas=list(areas.items()), own=own, dropped=dropped, days=FINISHED_DAYS,
                total=len(rows), first=FINISHED_SHOWN, tool_area=tool, work_n=work_n)


# ---------------------------------------------------------------- what runs where, and what each version brought

def machines_now() -> list[dict]:
    """The console, then each runner it knows, with what each one itself says it runs. `heard`: when it last said so to
    this console; None when it has not since the console started, and then nothing is claimed for it."""
    out = [{"name": settings.server(), "what": "the console", "runner": "", "version": VERSION, "commit": about.commit(),
            "heard": UP_SINCE, "since": UP_SINCE}]
    for r in sorted(set(SEEN) | set(RUNNER_VERSIONS) | set(runner_names())):
        # (a runner at work on a review does not ask for more, and says its version with each sign of life)
        heard = dt.datetime.fromtimestamp(RUNNER_SAID[r], dt.timezone.utc) if r in RUNNER_SAID else None
        out.append({"name": short_runner(r), "what": "its runner", "runner": r, "version": RUNNER_VERSIONS.get(r, ""),
                    "commit": RUNNER_COMMITS.get(r, ""), "heard": heard, "since": None})
    return out


@app.get("/versions", response_class=HTMLResponse)
def versions_page(request: Request, all: int = 0, _: str = Depends(owner)):  # noqa: A002
    """Which version runs on which machine, by that machine's own report, and the history of versions (versions.py)."""
    machines = machines_now()
    with S.pool.connection() as c:
        notes = c.execute("select writer, at, payload->>'text' as text from events where kind = 'ticket.note' "
                          "and payload->>'text' like '%%started again after the switch:%%'").fetchall()
    came = versions.arrivals(notes)
    for m in machines[1:]:
        m["since"] = next((x["at"] for x in reversed(came.get(m["commit"], [])) if x["runner"] == m["runner"]), None)
    past = versions.history()
    for v in past:
        v["came"] = [{"name": short_runner(x["runner"]), "at": x["at"]} for k in v["commits"] for x in came.get(k["id"], [])]
        v["runs"] = any(m["commit"] and any(m["commit"] == k["id"] for k in v["commits"]) for m in machines)
    same, said = versions.verdict(machines)
    return page(request, "versions.html", machines=machines, same=same, verdict=said, total=len(past),
                past=past if all else past[:VERSIONS_SHOWN])


VERSIONS_SHOWN = 20


# ---------------------------------------------------------------- talk to a named agent

def thread_of(agent: str) -> str:
    return f"agent/{agent}"


THREAD_ID = re.compile(r"[0-9a-f]{8}")
THREAD_NAME = re.compile(r"agent/([^/]+)(?:/([0-9a-f]{8}))?")


def thread_named(agent: str, t: str = "") -> str:
    """An agent's thread: its first (`agent/<name>`) or one opened later (`agent/<name>/<8 hex>`)."""
    if not t:
        return thread_of(agent)
    if not THREAD_ID.fullmatch(t):
        raise HTTPException(404, "no such thread")
    return f"{thread_of(agent)}/{t}"


def thread_page(thread: str) -> str:
    """The console page of a thread, for links and notifications."""
    m = THREAD_NAME.fullmatch(thread)
    if not m:
        return "/talk"
    return f"/talk/{m.group(1)}" + (f"?t={m.group(2)}" if m.group(2) else "")


def agent_threads(c: psycopg.Connection, agent: str, here: str = "") -> list[dict]:
    """An agent's threads, the last active first: one it works in now, then by the last word said or the last request
    for his yes, whichever is later (1.1.6). Its first thread is always there; one opened and never written in only
    while it is the one open (`here`). A thread's title is the one it was given, else how his first message in it begins;
    for the one open, his first message that has a place, as its page shows no other."""
    first = thread_of(agent)
    rows = c.execute(
        "select *, coalesce(case when busy then now() else greatest(last_at, asked_at) end, "
        "  case when given = '' and name <> %(first)s and name <> %(here)s then null else made end) as active from ("
        "select n.name, coalesce(th.title, '') as given, th.notes, th.notes_at, th.session_cli, th.session_runner, "
        f"  (select left(regexp_replace(m.body, %(given)s, '', 'g'), {TITLE_FROM}) from messages m join message_index i on i.recorded_at = m.recorded_at and i.id = m.id "
        "   where m.thread = n.name and m.sender = 'owner' and (i.pos is not null or n.name <> %(here)s) order by i.pos nulls last, i.seq limit 1) as first_said, "
        "  (select m.body ~ %(given)s from messages m join message_index i on i.recorded_at = m.recorded_at and i.id = m.id "
        "   where m.thread = n.name and m.sender = 'owner' and (i.pos is not null or n.name <> %(here)s) order by i.pos nulls last, i.seq limit 1) as first_gave, "
        "  (select max(m.recorded_at) from messages m where m.thread = n.name) as last_at, "
        f"  exists (select 1 from jobs j where j.state = 'claimed' and j.kind <> 'routine' and (j.payload->>'home' = n.name or {JOB_THREAD} = n.name)) as busy, "
        "  a.n as asks, a.at as asked_at, th.created_at as made "
        "from (select %(first)s::text as name union select name from threads where agent = %(agent)s) n "
        "left join threads th on th.name = n.name "
        # what waits for his yes, in the thread it came from; with no thread known, in the agent's first
        "left join lateral (select count(*) as n, max(p.requested_at) as at from approvals p left join jobs j on j.id = p.job_id "
        f"  where p.state = 'pending' and case when coalesce(j.payload->>'home', '') <> '' then j.payload->>'home' when p.requested_by <> %(agent)s then '' "
        f"  when exists (select 1 from threads x where x.name = {JOB_THREAD} and x.agent = %(agent)s) then {JOB_THREAD} else %(first)s end = n.name) a on true) q "
        "order by active desc nulls last, last_at desc nulls last, name",
        {"first": first, "agent": agent, "given": GIVEN_SQL, "here": here}).fetchall()
    rows = [r for r in rows if r["active"] is not None or r["name"] in (first, here)]
    out = []
    for r in rows:
        t = r["name"][len(first) + 1:] if r["name"] != first else ""
        # a thread named by its first message is named by his words, not by the line of a file he gave with them
        # the line of a file is the whole line "Attached: `PATH` (size)", a path on the server; the same word in a
        # sentence of his is his sentence. (0.9.93 kept these words in a variable named as the one above, which holds
        # the agent's first thread: every thread after the first in the list then led to the wrong thread, or to none.)
        said = title_words(r["first_said"] or "", bool(r["first_gave"]))
        out.append({**r, "t": t, "title": r["given"] or (said[:60] + ("…" if len(said) > 60 else "")) or
                    ("First thread" if not t else "Nothing said yet")})
    return out


def thread_exists(c: psycopg.Connection, thread: str) -> bool:
    return THREAD_NAME.fullmatch(thread) is not None and (
        thread.count("/") == 1 or c.execute("select 1 from threads where name = %s", (thread,)).fetchone() is not None)


WORKING_ON = {"talk": "your message", "routine": "a scheduled run", "session": "opening a session"}


def waiting_jobs(c: psycopg.Connection, agent: str, thread: str = "") -> list[dict]:
    """Every job of this agent that has not ended, of every kind: the running ones first; and, in a thread, the work
    other agents do for what was begun there."""
    return c.execute("select id, agent, agent <> %(agent)s as other, result->>'step' as step, "
                     "state, claimed_by, kind, ticket_id, not_before > now() as held, result->>'cwd' as folder, silent_since, "
                     "result->>'live' = 'true' as live, (select r.taken_at is not null from message_runs r join jobs w on w.current_run = r.run and w.state = 'claimed' "
                     "where r.turn = jobs.id order by r.made_at desc limit 1) as taken, "
                     "claimed_at, heartbeat_at, not_before, result->>'held_cli' as held_cli, result->>'held_by' as held_by, "
                     "result->>'waits_window' as waits_window, "
                     "payload->>'routine' as routine, payload ? 'approval' as approved, "
                     "nullif(concat_ws(' · ', payload->>'cli', payload->>'model'), '') as with_tool, "
                     "payload ? 'review' as review, left(payload->>'instruction', 200) as instruction, "
                     "left(payload->>'text', 200) as reminder, "
                     "(select left(m.body, 200) from messages m where m.id::text = jobs.payload->>'message') as said "
                     "from jobs where (agent = %(agent)s or (%(thread)s <> '' and payload->>'home' = %(thread)s)) "
                     "and state in ('queued', 'claimed') order by (agent = %(agent)s) desc, (state = 'claimed') desc, created_at",
                     {"agent": agent, "thread": thread}).fetchall()


APPROVAL_ROWS = ("select a.*, (select what from looks k where k.approval = a.id order by k.at desc limit 1) as what, case when t.rule = 'never ask' and a.action_type = 'trust.folder' then 'always ask' "
                 "else t.rule end as treatment, (select coalesce(jsonb_agg(jsonb_build_object('n', x.n, 'type', x.action_type, 'summary', x.summary, "
                 "'command', x.detail->>'command', 'what', x.what, 'why', x.why, 'used', x.used_at is not null, 'dropped', x.dropped_at is not null, "
                 "'by', x.dropped_by, 'ruled', x.ruled) order by x.n), '[]'::jsonb) from approval_acts x where x.approval = a.id) as acts, "
                 "(select to_jsonb(o) from (select id, state, effect, plain, kinds, closed from owner_rules w where w.approval = a.id "
                 "order by w.offered_at desc limit 1) o) as offer, "
                 "exists (select 1 from jobs j where j.id = a.job_id and j.state = 'claimed' and j.kind <> 'session') as working "
                 "from approvals a cross join lateral (select coalesce("   # a folder is asked
                 "(select treatment from risk_rules r where r.action_type = a.action_type), "            # every time (0.9.88)
                 "(select treatment from risk_rules r where r.action_type = split_part(a.action_type, '.', 1)), "
                 "'always ask') as rule) t ")


# The line of a file he gave, as the page writes it: a whole line, the path, and the size as the console says a size
# ("3.4 KB"). In PostgreSQL's form (newline-sensitive, so ^ and $ are the ends of a line) and in Python's, and a test
# holds the two to the same lines.
GIVEN_SQL = r"(?n)^Attached: `[~/][^`]*` \(\d+(\.\d)? (bytes|KB|MB|GB)\)[ \t]*$"
GIVEN_LINE = re.compile(r"Attached: `[~/][^`\n]*` \(\d+(?:\.\d)? (?:bytes|KB|MB|GB)\)[ \t]*")
TITLE_FROM = 400        # the characters of his words, the lines of files taken out, a thread's title is made from


def title_words(said: str, gave: bool = False) -> str:
    """What a thread is named by: his first words in it, without the lines of files he gave with them (`said`, as the
    database returns it: those lines taken out of the whole message first, then its start). Until 0.9.96 the start of
    the message was cut first and the lines looked for in what was left: a line cut short could not be told from his
    own words, whichever way it was read. `gave`: the message held such a line."""
    return " ".join(said.split()) or ("A file you gave" if gave else "")


def without_given(words: str) -> tuple[str, bool]:
    """A message without the lines of files given with it, and whether it held one: what the database does for a
    thread's title, in Python (for the tests, which hold the two to the same answer)."""
    lines = words.split("\n")
    return "\n".join(line for line in lines if not GIVEN_LINE.fullmatch(line)), any(GIVEN_LINE.fullmatch(line) for line in lines)


def approvals_of(c: psycopg.Connection, agent: str, since: dt.datetime | None = None, thread: str = "") -> list[dict]:
    """The approval requests an agent's thread shows, oldest first: every one still open, those
    asked since `since`, and those answered or let through in the last hour (so that a card on
    an open page learns its outcome). A request withdrawn more than a day ago is left out.
    `thread`: a thread he opened, which shows the requests made in it; the agent's first thread shows all."""
    since = since or dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)
    # In any thread, the first too, the requests of other agents for work he began there (1.1.9).
    mine = "a.requested_by = %s " + (f"and exists (select 1 from jobs j where j.id = a.job_id and {JOB_THREAD} = %s) " if thread else "")
    only = f"({mine}or exists (select 1 from jobs j where j.id = a.job_id and j.payload->>'home' = %s)) "
    # Every request that still waits (one pressed once of two is still waiting), however many there are, and the
    # thirty newest of the others. Until 0.9.96 the thirty newest of all: a request pressed once went out of the thread
    # when thirty newer were made.
    args = (agent, *([thread] if thread else []), thread or thread_of(agent))
    waiting = c.execute(APPROVAL_ROWS + "where " + only + "and a.state = 'pending'", args).fetchall()
    others = c.execute(
        APPROVAL_ROWS + "where " + only + "and a.state <> 'pending' and (a.requested_at >= %s "
        "or a.decided_at >= now() - interval '1 hour' or a.used_at >= now() - interval '1 hour') "
        "and not (a.state = 'withdrawn' and a.decided_at < now() - interval '1 day') "
        "order by a.requested_at desc limit 30", (*args, since)).fetchall()
    return sorted(waiting + others, key=lambda r: r["requested_at"])


def fold_reports(c: psycopg.Connection, cards: list[dict], msgs: list[dict], thread: str = "", upto: int | None = None) -> list[dict]:
    """What a step of his yes reported stands under its card, not as one more message (1.1.9): it is put on the card
    (`report`) and taken out of the messages. A report of a card that is not shown here stays a message.
    `thread`, `upto`: the thread being read and the place it was read to. A report placed after that is not put on its
    card yet: the reader has not come to it, and a card must not show what stands beyond the page."""
    if not cards:
        return msgs
    said = {}
    for j in c.execute("select id, payload->>'approval' as card from jobs where payload->>'approval' = any(%s)", ([str(a["id"]) for a in cards],)).fetchall():
        said[uuid.uuid5(j["id"], "reply")] = j["card"]           # the id the runner gives a job's own answer
    by = {}
    for m in c.execute("select m.id, m.sender, m.body, m.at from message_index i join messages m on m.recorded_at = i.recorded_at "
                       "and m.id = i.id where i.id = any(%s) and (%s::bigint is null or i.thread <> %s or i.pos <= %s) "
                       "order by i.thread, i.pos", (list(said), upto, thread, upto)).fetchall():
        by.setdefault(said[m["id"]], []).append(take_notes(m["body"])[0] or "")
    for a in cards:
        a["report"] = "\n\n".join(by.get(str(a["id"]), [])).strip()
    return [m for m in msgs if m["id"] not in said]


def card_page(c: psycopg.Connection, who: str, job: str | None) -> str:
    """Where a request of `who` stands: the thread its job came from, if he opened that thread; else its first thread."""
    j = c.execute("select payload from jobs where id = %s", (job,)).fetchone() if job else None
    p = (j or {}).get("payload") or {}
    if THREAD_NAME.fullmatch(str(p.get("home") or "")) and thread_exists(c, p["home"]):
        return thread_page(p["home"])           # where he began the work, whoever asks
    m = THREAD_NAME.fullmatch(str(p.get("thread") or p.get("reply_thread") or ""))
    return thread_page(f"agent/{who}/{m.group(2)}") if m and m.group(1) == who and m.group(2) else f"/talk/{who}"


def card_links(c: psycopg.Connection, agent: str) -> list[str]:
    """Links to the agent's requests that wait for his answer, oldest first."""
    rows = c.execute("select id, job_id from approvals where requested_by = %s and state = 'pending' "
                     "order by requested_at", (agent,)).fetchall()
    return [f"{card_page(c, agent, r['job_id'])}#approval-{r['id']}" for r in rows]


SILENT_AFTER = 180          # seconds without a sign of life from a running job before the line says so


def _short(text: str, n: int = 48) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[:n].rstrip() + "…"


def _for(seconds: float) -> str:
    m = int(seconds // 60)
    return "just started" if m < 1 else f"{m} min" if m < 90 else f"{m // 60} h {m % 60} min"


def job_name(j: dict) -> tuple[str, str]:
    """(what a job is, in words its owner knows; the page that shows it). A ticket is named by
    its id and leads to the ticket; anything else leads to its line on the Activity page."""
    get = j.get
    href = f"/activity#job-{get('id')}" if get("id") else ""
    if j["ticket_id"]:
        return ("a review of " if get("review") else "the step you approved on " if get("approved") else "") + j["ticket_id"], \
            f"/ticket/{j['ticket_id']}"
    kind = j["kind"]
    if kind == "routine":
        return ("the routine " + get("routine")) if get("routine") else WORKING_ON["routine"], href
    if kind == "talk":
        return "your message" + (f" “{_short(get('said'))}”" if get("said") else "") + (f", with {get('with_tool')}" if get("with_tool") else ""), href
    if kind == "remind":
        return "a reminder" + (f" “{_short(get('reminder'))}”" if get("reminder") else ""), href
    if kind in WORKING_ON:
        return WORKING_ON[kind], href
    if get("approved"):
        return "the step you approved", href
    return "a task" + (f": “{_short(get('instruction'))}”" if get("instruction") else ""), href


def waiting_parts(jobs: list[dict], home: str = "", now: dt.datetime | None = None) -> list[tuple[str, str]]:
    """The line the Talk page shows about this agent's work, as pieces of (text, link or "").

    It names each thing that is running, on which runner and for how long, and then what waits
    behind it, so that a message that waits is never shown as "waiting for a runner" while the
    runner is at work, and the owner can see what it waits for. A running job that has given no
    sign of life for some minutes says so. Work started outside the agent's own folder (`home`)
    says where."""
    same = lambda p: (p or "").replace("/", "\\").rstrip("\\").lower()
    now = now or dt.datetime.now(dt.timezone.utc)
    if any(j.get("other") for j in jobs):           # the work of others for this thread, each in a few words, in the same line
        line = waiting_parts([j for j in jobs if not j.get("other")], home, now)
        for j in (j for j in jobs if j.get("other")):
            about = _short(j.get("instruction") or j.get("said") or "") or job_name(j)[0]
            how = (f"{_for((now - j['claimed_at']).total_seconds())}" + (f", now: {_short(j['step'])}" if j.get("step") else "")
                   if j["state"] == "claimed" and j.get("claimed_at") and not j.get("silent_since") else
                   f"its machine went quiet at {when_words(j['silent_since'])}" if j.get("silent_since") else "waiting for its turn")
            line += [((" " if line else "") + f"{j['agent']}: ", ""), (f"“{about}”", f"/activity#job-{j['id']}"), (f" ({how}).", "")]
        return line
    running = [j for j in jobs if j["state"] == "claimed"]
    queued = [j for j in jobs if j["state"] == "queued"
              # a reminder set for later is no work that waits (1.1.0: one set for next year had an idle agent shown as
              # "On hold. It starts again by itself" in every thread)
              and not (j.get("kind") == "remind" and j["held"])]
    out: list[tuple[str, str]] = []

    def listed(items: list[list[tuple[str, str]]]) -> None:
        for i, item in enumerate(items):
            if i:
                out.append((" and " if i == len(items) - 1 else ", ", ""))
            out.extend(item)

    if running:
        runners = list(dict.fromkeys(j["claimed_by"] for j in running))
        for n, runner in enumerate(runners):
            out.append((("" if not n else " ") + f"{runner} is working on ", ""))
            items = []
            for j in (j for j in running if j["claimed_by"] == runner):
                item = [job_name(j)]
                if j.get("folder") and same(j["folder"]) != same(home):
                    item.append((f" in {j['folder']}", ""))
                if j.get("claimed_at"):
                    note = _for((now - j["claimed_at"]).total_seconds())
                    seen = j.get("heartbeat_at") or j["claimed_at"]
                    if j.get("silent_since"):       # not started a second time: whether it has ended is not known
                        machine = runner.removeprefix("runner-")
                        item.append((f" ({machine} went quiet at {when_words(j['silent_since'])}; it goes on when {machine} answers, or ", ""))
                        item += [("go on without it", f"/activity#job-{j['id']}"), (")", "")]
                        items.append(item)
                        continue
                    if (now - seen).total_seconds() > SILENT_AFTER:
                        note += f", no sign of life for {_for((now - seen).total_seconds())}"
                    elif j.get("step"):         # what this agent itself is doing: until 1.3.7 only other agents' was said
                        note += f", now: {_short(j['step'])}"
                    item.append((f" ({note})", ""))
                items.append(item)
            listed(items)
            out.append((".", ""))
        live = next((j for j in running if j.get("live")), None)
        read = [j for j in queued if live and j.get("taken") is not None]       # his words, given to the run at work
        for j in read:
            about = f"your message“{_short(j['said'])}”".replace("message“", "message “") if j.get("said") else "your message"
            out.append((f" It has read {about}." if j["taken"] else f" It reads {about} when its current step ends", ""))
            if not j["taken"]:
                out += [(", or ", ""), ("read it now", f"/activity#job-{live['id']}"), (".", "")]
        queued = [j for j in queued if j not in read]
        if live and not read:
            out.append((" What you write here reaches it while it works.", ""))
        if queued:
            out.append((" Waiting behind it: ", ""))
            listed([[job_name(j)] for j in queued[:3]]
                   + ([[(f"{len(queued) - 3} more", "")]] if len(queued) > 3 else []))
            out.append((".", ""))
        return out
    if not queued:
        return out
    if all(j["held"] for j in queued):
        limited = next((j for j in queued if j.get("held_cli") and j.get("not_before")), None)
        if limited:
            at = when_words(min(j["not_before"] for j in queued if j.get("not_before")))
            return [(f"On hold: {limited['held_cli']} has reached its usage limit on {limited.get('held_by') or 'its runner'}. "
                     f"It starts again by itself at about {at}…", "")]
        window = next((j for j in queued if j.get("waits_window") and j.get("not_before")), None)
        if window:
            return [(f"Waiting for a usage window: {window['waits_window']}. It starts by itself at about "
                     f"{when_words(window['not_before'])}…", "")]
        return [("On hold. It starts again by itself…", "")]
    return [("Sent. Waiting for a machine to start on it…", "")]


def waiting_line(jobs: list[dict], home: str = "", now: dt.datetime | None = None) -> str:
    return "".join(text for text, _ in waiting_parts(jobs, home, now))


def waiting_html(jobs: list[dict], home: str = "", now: dt.datetime | None = None) -> str:
    """The same line for a page: every named thing is a link to where it can be seen."""
    return "".join(f'<a href="{html.escape(href)}">{html.escape(text)}</a>' if href else html.escape(text)
                   for text, href in waiting_parts(jobs, home, now))


# Reading a thread from where it was left (docs/THREADS.md). A page that stands open, and the phone's app, hold a place
# in the thread and ask for what comes after it. The place is the number a message is given when the transaction that
# wrote it ends (migration 0035): 1, 2, 3 in the order the transactions ended. A place that was a time lost messages
# for good: the oldest, when more had been said than one answer holds, and any message written before the place and
# ended after it, however late.
MESSAGE_ROWS = "select id, sender, recipient, body, at, recorded_at, ticket_id from messages where thread = %s "
PLACED_ROWS = ("select m.id, m.sender, m.recipient, m.body, m.at, m.recorded_at, m.ticket_id, i.pos from message_index i "
               "join messages m on m.recorded_at = i.recorded_at and m.id = i.id where i.thread = %s and i.pos is not null ")


PLACE_KEYS: dict[str, bytes] = {}


class PlaceLost(ValueError):
    """A place this console gave, of a thread that no longer holds it: the database was put back to an earlier state
    (a restore), and the message that stood at that place is not there, or another one is."""


def place_key() -> bytes:
    """The key the console marks its places with: made from its own signing key, so only this console makes them."""
    key = PLACE_KEYS.get(S.console.key_id)
    if not key:
        key = PLACE_KEYS[S.console.key_id] = hashlib.sha256(S.console.sign("sutradhar: a place in a thread")).digest()
    return key


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def place_text(thread: str, pos: int, mid=None) -> str:
    """A place in a thread as a reader carries it: nothing to take apart, safe in an address, of this thread only, and
    marked by the console so that a place it never gave is not taken for one. It names the message that stands there
    (`mid`; none at the place before every message), so a place from another history of the thread is known as such."""
    what = f"p {pos} {mid or '-'}"
    mark = hashlib.blake2b(f"{thread}\n{what}".encode(), key=place_key(), digest_size=12).digest()
    return _b64(what.encode()) + "." + _b64(mark)


def place_of(thread: str, cursor: str) -> tuple[int, str]:
    """(the place, the id of the message there or "-"). ValueError for what this console never gave for this thread."""
    from hmac import compare_digest
    try:
        what64, mark64 = cursor.split(".")
        what = _unb64(what64).decode()
        kind, pos, mid = what.split(" ")
        good = hashlib.blake2b(f"{thread}\n{what}".encode(), key=place_key(), digest_size=12).digest()
        if kind != "p" or not pos.isascii() or not pos.isdigit() or len(pos) > 18 or not compare_digest(_unb64(mark64), good):
            raise ValueError
        return int(pos), mid
    except (ValueError, UnicodeDecodeError):         # a broken encoding is a ValueError too
        raise ValueError("not a place this console gave for this thread") from None


def placed(thread: str) -> None:
    """Every message of the thread whose transaction has ended gets its place now, in the order of writing (migration
    0035). A reader calls this before it opens the transaction it reads in. It is a transaction of its own that ends
    at once: the lock on the thread's places is held for that statement and not through whatever else the reader
    does, so a reader that is slow, or stuck, keeps no other reader of the thread waiting. What ends after this has
    no place and is not read (PLACED_ROWS): the next reader places it."""
    with S.pool.connection() as c:
        c.execute("select place_thread(%s)", (thread,))


OLD_PAGE_BACK = 60      # places behind the last message it drew from which a page from before places is read, once


def old_page_read(c: psycopg.Connection, thread: str, after: str, cards: list[dict]) -> tuple[list[dict], bool]:
    """For a tab that was open when the console changed and runs the script from before places: (what to draw, whether
    more waits). Its script hands back, as `after`, whatever the last message it drew carried as `cursor`: so each
    message is given its place there, and from its second question on the old tab reads by place like a new one,
    without loading itself again and whatever stands in its box. Its first question carries a time (of the last
    message it drew before the change) or nothing (it was opened on an empty thread). From a time it is read from
    OLD_PAGE_BACK places before that message: it drops what it shows already by id, and a message that ended late
    just before the change is among those. It moves its place only by a message it draws, so an answer whose rows are
    all folded under cards is read on past, here."""
    if not after:
        pos = 0
    else:
        try:
            pos, mid = place_of(thread, after)
            there = c.execute("select id from message_index where thread = %s and pos = %s", (thread, pos)).fetchone() if pos else None
            if pos and (not there or str(there["id"]) != mid):      # of another history: the newest again, it cannot be told more
                pos = max(0, (c.execute("select last from thread_places where thread = %s", (thread,)).fetchone() or {"last": 0})["last"] - OLD_PAGE_BACK)
        except ValueError:
            when = dt.datetime.fromisoformat(after)
            if when.tzinfo is None:
                raise ValueError("not a time") from None
            # The message it drew last is the one with exactly that time (the first of them by place, when several
            # were written in one instant). Not the last place among times up to it: a message that ended late has an
            # old time and a late place, and from there the tab skipped what stood between. With no such message any
            # more the tab is read from the start.
            drawn = c.execute("select min(pos) as pos from message_index where thread = %s and recorded_at = %s and pos is not null",
                              (thread, when)).fetchone()["pos"]
            pos = max(0, drawn - OLD_PAGE_BACK) if drawn else 0
    msgs, more = [], False
    for _ in range(500):
        rows = c.execute(PLACED_ROWS + "and i.pos > %s order by i.pos limit %s", (thread, pos, 61)).fetchall()
        more, rows = len(rows) > 60, rows[:60]
        if not rows:
            break
        pos = rows[-1]["pos"]
        msgs = fold_reports(c, cards, dressed(c, thread, rows), thread, pos)      # a report only when the page has read it
        if msgs or not more:
            break
    return msgs, more


PLACE_GONE = ("This thread was put back to an earlier state since this page was drawn, so your message was not sent. "
              "Please look at the thread again, then send it.")


def seen_place(c: psycopg.Connection, thread: str, seen: str) -> int | None:
    """The place a page says it had read to when it sent something (the page's own place, handed back), or None when
    it says nothing or nothing this console gave. Checked as a poll's place is (thread_read): the message the place
    names must still stand there. When the thread no longer holds it (a restore), what the page showed is of a
    history that is gone and nothing may be matched against it: PlaceLost."""
    if not seen:
        return None
    try:
        pos, mid = place_of(thread, seen)
    except ValueError:
        return None
    if pos:
        there = c.execute("select id from message_index where thread = %s and pos = %s", (thread, pos)).fetchone()
        if not there or str(there["id"]) != mid:
            raise PlaceLost("the thread no longer holds this place")
    elif mid != "-":
        return None
    return pos


def thread_read(c: psycopg.Connection, thread: str, cursor: str = "", limit: int = 60) -> tuple[list[dict], str, bool]:
    """A thread's messages for whoever reads it over time: (the rows, the oldest first; the place to ask from next;
    whether more wait there now). Without a place: the newest `limit`, and the place after them (the first view; an
    empty thread has a place too). With one: what was placed after it, the oldest first, `limit` at a time; the reader
    asks again at once while more wait. The place is that of the last row read, whatever a page then draws of it (a
    report folded under its card moves the place as well). A message whose transaction is still open has no place yet
    and gets a later one, so nothing can come to stand behind a reader's place. Only what has a place is read: the
    caller gives the places first, with placed(thread), before it opens the transaction it passes here.
    Raises ValueError for a place this console never gave for this thread, and PlaceLost (a ValueError) for one it gave
    that the thread no longer holds: the reader then starts again from the first view."""
    limit = max(1, min(limit, 200))
    if not cursor:
        rows = c.execute(PLACED_ROWS + "order by i.pos desc limit %s", (thread, limit)).fetchall()[::-1]
        return dressed(c, thread, rows), (place_text(thread, rows[-1]["pos"], rows[-1]["id"]) if rows else place_text(thread, 0)), False
    pos, mid = place_of(thread, cursor)
    if pos:
        there = c.execute("select id from message_index where thread = %s and pos = %s", (thread, pos)).fetchone()
        if not there or str(there["id"]) != mid:
            raise PlaceLost("the thread no longer holds this place")
    elif mid != "-":
        raise ValueError("not a place this console gave for this thread")
    rows = c.execute(PLACED_ROWS + "and i.pos > %s order by i.pos limit %s", (thread, pos, limit + 1)).fetchall()
    more, rows = len(rows) > limit, rows[:limit]
    return dressed(c, thread, rows), place_text(thread, rows[-1]["pos"], rows[-1]["id"]) if rows else cursor, more


def thread_messages(c: psycopg.Connection, thread: str, limit: int = 60) -> list[dict]:
    """The newest messages of a thread, the oldest first, in the order of their places: the one order of a thread."""
    rows = c.execute(PLACED_ROWS + "order by i.pos desc limit %s", (thread, limit)).fetchall()
    return dressed(c, thread, rows[::-1])


def dressed(c: psycopg.Connection, thread: str, rows: list[dict]) -> list[dict]:
    """Messages as a page shows them: who speaks, what is an aside, what was searched, the cards in an answer."""
    named = THREAD_NAME.fullmatch(thread)
    face = named.group(1) if named else ""
    mine =[str(r["id"]) for r in rows if r["sender"] == "owner"]
    ran: dict[str, list] = {}
    if mine:                      # what was searched for each of his messages (the job carries the message's id)
        for s in c.execute("select job, q from mem_searches where job = any(%s) order by id", (mine,)):
            if s["q"] not in ran.setdefault(s["job"], []):
                ran[s["job"]].append(s["q"])
    for r in rows:
        r["who"] = shown_as(r["sender"], face)
        # what one agent, or the console, tells another is in the record of the thread and is not said to him: folded
        r["aside"] = r["sender"] != "owner" and r["recipient"] != "owner"
        r["searched"] = ran.get(str(r["id"]), [])[:12]
        r["cards"] = []
        if r["sender"] not in ("owner", "console"):
            r["body"] = take_notes(r["body"])[0] or "(The answer held only the thread's notes.)"     # stored before 1.0.7
            r["cards"] = results.in_answer(r["body"])
    return rows


def agent_asked_other(c: psycopg.Connection, agent: str, thread: str, mid: uuid.UUID, text: str, pending: list[dict],
                      upto: int | None = None) -> bool:
    """Whether his short reply answers the question the agent asked last in this thread rather than a ticket waiting on
    him (0.9.88): the agent's last message asks something and names none of the pending tickets, and his reply names
    no ticket, no number from the list and not "all". On 13 Dec 2026 a "Yes" to "shall I log in to the router?" was
    recorded as his answer on the one ticket pending there, whose question it did not answer."""
    if intake.TICKET.search(text) or intake.ALL.search(text) or re.search(r"(?<![\w-])\d{1,2}(?![\w-])", text):
        return False
    # `upto`: the place his page had read to when he sent the reply. The last thing said is then the last one up to
    # that place: what he was shown. A message that ended after it (late, or simply since) is not what he answers;
    # taken for the last thing said, a late statement stood in front of the question in sight and his "yes" went to
    # a ticket. A sender that does not say what it was shown (a program, a page from before places) is answered as
    # before: by the last message there is, one that has no place yet being later than all that have.
    if upto is None:
        last = c.execute("select m.sender, m.body from message_index i join messages m on m.recorded_at = i.recorded_at and m.id = i.id "
                         "where i.thread = %s and i.id <> %s and m.sender <> 'console' order by i.pos desc nulls first, i.seq desc limit 1",
                         (thread, mid)).fetchone()
    else:
        last = c.execute("select m.sender, m.body from message_index i join messages m on m.recorded_at = i.recorded_at and m.id = i.id "
                         "where i.thread = %s and i.id <> %s and i.pos <= %s and m.sender <> 'console' order by i.pos desc limit 1",
                         (thread, mid, upto)).fetchone()
    if not last or last["sender"] != agent:
        return False
    try:
        said = str(json.loads(last["body"]).get("text") or "")
    except (ValueError, TypeError, AttributeError):
        said = str(last["body"] or "")
    return questions.asks(said) and not any(re.search(rf"(?<![\w-]){re.escape(p['id'])}(?![\w-])", said) for p in pending)


def pending_for(c: psycopg.Connection, agent: str) -> list[dict]:
    """What waits on the owner in this agent's thread: the tickets that this agent put in
    his hands, oldest first. The order is the numbering he may answer with."""
    return c.execute(
        "select t.id, t.title, t.fields->>'next_step' as next_step from tickets t where t.status = 'waiting-owner' and "
        "(select e.writer from events e where e.ticket_id = t.id and "
        " (e.payload->'set'->>'status' = 'waiting-owner' or e.payload->'fields'->>'status' = 'waiting-owner') "
        " order by e.seq desc limit 1) = %s order by t.id", (agent,)).fetchall()


def shown_as(sender: str, face: str) -> str:
    """How a message's writer is shown in a face's thread. The owner and the agent itself
    are shown as they are. A script or a runner speaking in that thread is shown under the
    face, with the real writer beside it; the stored sender is never changed."""
    if sender == "owner":
        return "You"                      # the page is his: his own messages are his (0.9.90; until then "owner")
    if not face or sender == face:
        return sender
    if sender == "console":
        return "the console"
    return f"{face} · script ({sender})" if sender.startswith("runner-") else f"{face} · {sender}"


@app.get("/talk", response_class=HTMLResponse)
def talk_index(request: Request, _: str = Depends(owner)):
    agents = profiles.all_profiles()
    with S.pool.connection() as c:
        # The last word with each agent, in whichever of its threads it was said.
        last = last_words(c)
    # Whoever was last spoken with comes first; an agent with no message yet comes after, by name.
    never = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    when = lambda a: last[thread_of(a.name)]["recorded_at"] if thread_of(a.name) in last else never
    ordered = sorted(sorted(agents.values(), key=lambda a: a.name), key=when, reverse=True)
    return page(request, "talk.html", agents=ordered, last=last, thread_of=thread_of)


def last_words(c: psycopg.Connection) -> dict:
    """The last word with each agent, in whichever of its threads it was said: within a thread the last message by
    place (a message with no place yet is later than all that have one), among an agent's threads the one whose last
    message is the latest in time."""
    return {thread_of(r["agent"]): r for r in c.execute(
        "select distinct on (agent) agent, thread, sender, body, recorded_at from ("
        " select distinct on (m.thread) split_part(m.thread, '/', 2) as agent, m.thread, m.sender, m.body, m.recorded_at "
        " from messages m join message_index i on i.recorded_at = m.recorded_at and i.id = m.id where m.thread like 'agent/%%' "
        " order by m.thread, i.pos desc nulls first, i.seq desc) x order by agent, recorded_at desc")}


@app.get("/talk/{agent}", response_class=HTMLResponse)
def talk(request: Request, agent: str, t: str = "", _: str = Depends(owner)):
    return thread_view(request, agent, t)


def thread_view(request: Request, agent: str, t: str = "", notice: str = "", draft: str = "", status: int = 200,
                tool: str = "") -> HTMLResponse:
    """A thread's page. `notice`: one plain line above the box (what became of a send made by the form without
    script); `draft`: words to stand in the box. The page is never kept by the browser: its form carries the id of one
    send, and a page brought back by Back would carry one that is spent."""
    pr = profiles.all_profiles().get(agent)
    if not pr:
        raise HTTPException(404, "no such agent")
    thread = thread_named(agent, t)
    placed(thread)                  # first, and by itself: the title, the list and the messages below are of one state
    with S.pool.connection() as c:
        if not thread_exists(c, thread):
            raise HTTPException(404, "no such thread")
        threads = agent_threads(c, agent, thread)
        msgs, place, _more = thread_read(c, thread)          # the place is taken before a report is folded under its card
        pending = waiting_html(waiting_jobs(c, agent, thread), pr.cwd)
        cards = approvals_of(c, agent, min(m["recorded_at"] for m in msgs) if msgs else None, thread if t else "")
        msgs = fold_reports(c, cards, msgs, thread, msgs[-1]["pos"] if msgs else 0)
        panel = agent_panel(c, pr)
    here = next((x for x in threads if x["name"] == thread), {})
    # The messages stand in the order of their places, as a page that stands open draws them: by their times, one that
    # ended late stood above what had been drawn before it once the page was loaded again. A request stands among them
    # by the time it was made, before the first message that is later; one that still waits for him stands at the
    # foot, where he reads and types, however long ago it was made.
    foot = dt.datetime.max.replace(tzinfo=dt.timezone.utc)
    asks = sorted(cards, key=lambda a: (foot if a["state"] == "pending" else a["requested_at"], a["requested_at"]))
    items, k = [], 0
    for m in msgs:
        while k < len(asks) and asks[k]["state"] != "pending" and asks[k]["requested_at"] < m["recorded_at"]:
            items.append(("asks", asks[k]))
            k += 1
        items.append(("said", m))
    items += [("asks", a) for a in asks[k:]]
    out = page(request, "thread.html", agent=pr, msgs=msgs, pending=pending, back=thread_page(thread), tools=choices_for(pr),
               items=items, threads=threads, thread=thread, t=t, here=here,
               panel=panel, pinned_here=agent in pinned(), cursor=place, notice=notice, draft=draft, chosen=tool)
    out.status_code = status
    out.headers["Cache-Control"] = "no-store"
    return out


def agent_panel(c: psycopg.Connection, pr) -> dict:
    """What the panel of an agent shows besides its threads: its work (running, waiting, lately ended),
    the files named in what it said lately, and its machine."""
    jobs = c.execute(
        "select id, kind, state, ticket_id, created_at, finished_at, claimed_by, payload->>'routine' as routine, "
        "coalesce(left(payload->>'instruction', 90), (select left(m.body, 90) from messages m "
        " where m.id::text = jobs.payload->>'message')) as what, left(result->>'error', 120) as error "
        "from jobs where agent = %s order by (state in ('claimed', 'queued')) desc, created_at desc limit 12",
        (pr.name,)).fetchall()
    seen, named = set(), []
    for r in c.execute("select body, recorded_at from messages where thread like %s and sender = %s "
                       "order by recorded_at desc limit 80", (thread_of(pr.name) + "%", pr.name)):
        for path in FILE_NAMED.findall(r["body"] or ""):
            if path not in seen and len(named) < 20:
                seen.add(path)
                named.append({"path": path, "name": path.replace(chr(92), "/").rstrip("/").rsplit("/", 1)[-1], "at": r["recorded_at"]})
    # What the sidebar's number on this agent counts, so the number is explained where he clicks: the tickets it put in
    # his hands (as the sidebar decides) and its requests for approval.
    waits = [{"href": f"/ticket/{r['id']}", "what": r["title"], "id": r["id"], "at": r["updated_at"]} for r in c.execute(
        "select t.id, t.title, t.updated_at from tickets t where t.status = 'waiting-owner' and "
        "(select e.writer from events e where e.ticket_id = t.id and (e.payload->'set'->>'status' = 'waiting-owner' or "
        " e.payload->'fields'->>'status' = 'waiting-owner') order by e.seq desc limit 1) = %s order by t.updated_at",
        (pr.name,))] + [{"href": f"{thread_page(r['home'] or thread_of(pr.name))}#approval-{r['id']}", "what": f"Your yes for {r['steps']} steps of one job" if r["steps"] > 1 else r["what"] or r["summary"],
                         "id": "approval", "at": r["requested_at"]} for r in c.execute(
        "select a.id, a.summary, a.requested_at, count(x.n) as steps, coalesce(min(x.what), '') as what, "
        "coalesce(min(j.payload->>'home'), '') as home from approvals a left join jobs j on j.id = a.job_id left join "
        "approval_acts x on x.approval = a.id and x.dropped_at is null where a.state = 'pending' and "
        "coalesce(split_part(nullif(j.payload->>'home', ''), '/', 2), a.requested_by) = %s "
        "group by a.id order by a.requested_at", (pr.name,))]
    st = runner_state(pr.runner)
    return {"jobs": jobs, "files": named, "state": st, "state_words": STATE_WORDS[st], "waits": waits,
            "busy": sum(1 for j in jobs if j["state"] == "claimed"), "initials": initials(list(profiles.all_profiles()))[pr.name],
            "colour": colour(pr.name)}


@app.post("/talk/{agent}/pin")
def talk_pin(agent: str, t: str = "", _: str = Depends(owner)):
    """Pin an agent to the top of the sidebar, or take it off again; the owner stays in the thread he was in."""
    pr = profiles.all_profiles().get(agent)
    if not pr:
        raise HTTPException(404, "no such agent")
    if pr.chief:
        raise HTTPException(400, "the chief always stands first; it is not pinned")
    back = thread_page(thread_named(agent, t))
    with PINNING:
        names = pinned()
        save_pins([n for n in names if n != agent] if agent in names else names + [agent])
    return RedirectResponse(back, status_code=303)


@app.post("/talk/{agent}/new")
def talk_new_thread(agent: str, _: str = Depends(owner)):
    """A new thread with an agent: its own conversation, notes and model session."""
    if agent not in profiles.all_profiles():
        raise HTTPException(404, "no such agent")
    t = uuid.uuid4().hex[:8]
    with S.pool.connection() as c:
        c.execute("insert into threads (name, agent) values (%s, %s)", (thread_named(agent, t), agent))
    return RedirectResponse(f"/talk/{agent}?t={t}", status_code=303)


TOOLS_OFFERED = ("claude", "codex", "grok")      # the model CLIs a runner has an adapter for (`sutradhar_agent/adapters.py`)
# Other models of one CLI that can be picked for a message: when one model has reached its own limit, another of the
# same CLI often has not. Names the CLI itself takes for --model.
MODELS_OFFERED = {"claude": ("opus", "sonnet", "fable")}


def choices_for(pr) -> list[tuple[str, str]]:
    """(value, label) of what the owner can pick for one message: the agent's own first."""
    own = pr.cli or "claude"
    mine = routing.own_model(own, pr.model)      # a model of another tool in the profile is not its model
    out = [("", f"{own} · {mine} (its own)" if mine else f"{own}, best model for the work")]
    out += [(f"{own}:{m}", f"{own} · {m}") for m in MODELS_OFFERED.get(own, ()) if m != mine]
    out += [(t, t) for t in TOOLS_OFFERED if t != own]
    return out


def tool_for(pr, asked: str) -> dict:
    """What one piece of work is to be done with, if the owner picked something other than the agent's own:
    {"cli": ...} and/or {"model": ...}; {} for the agent's own."""
    asked = (asked or "").strip().lower()
    cli, _, model = asked.partition(":")
    if not cli:
        return {}
    if cli not in TOOLS_OFFERED or (model and model not in MODELS_OFFERED.get(cli, ())):
        raise HTTPException(400, f"no such tool or model: {asked[:30]}")
    out = {}
    if cli != (pr.cli or "claude"):
        out["cli"] = cli
    if model and model != (pr.model or ""):
        out["model"] = model
    return out


# What the owner's own sign-in on the console may do with a message: say it to an agent, have a short reply taken as his
# answer to what waits on him, and be shown the way to a request's card for a bare "approved". This is where a session's
# authority meets the message path. A session with less (the phone's app, later) is refused outright by owner_says for
# now: the runner does not yet keep such a session's words to conversation (docs/state/NOW.md, pending milestones).
# message_disposed holds the second line all the same: without "answer" words are never bound to a ticket, recorded as
# a decision or queued as a reply; without "approve" they are never met with a card.
OWNER_MAY = frozenset({"converse", "answer", "approve"})


class SendSpent(HTTPException):
    """The id of a send that was already used for another act: said apart from every other refusal of a send."""


def send_digest(agent: str, thread: str, tool: str, text: str, may: frozenset) -> str:
    """What one send is, for its receipt: to whom, where, with which tool, with what authority, in which words."""
    return hashlib.sha256(json.dumps([agent, thread, tool, text, sorted(may)]).encode("utf-8")).hexdigest()


def receipt_before(c: psycopg.Connection, operation: str, intent: str, digest: str) -> dict | None:
    """One deliberate act of his is done once (migration 0036). The first time an id is seen its row is written, in the
    transaction of what the act does, and None is returned: go on. The same id again waits until the first has ended;
    if that one was kept, what it came to is returned and nothing is done again; if it was undone, this one is the
    first. The same id for anything else (other words, another place, another tool, another authority) is refused:
    an id is of one act."""
    if c.execute("insert into owner_receipts (operation, intent, payload) values (%s, %s, %s) on conflict do nothing returning intent",
                 (operation, intent, digest)).fetchone():
        return None
    was = c.execute("select payload, result from owner_receipts where owner = 'owner' and operation = %s and intent = %s",
                    (operation, intent)).fetchone()
    if not was or was["payload"] != digest:
        raise SendSpent(409, "This page's send was already used once, for other words or for another place, tool or sign-in, "
                             "so nothing was sent now. Load the page again and send it from there.")
    return was["result"]


def message_disposed(c: psycopg.Connection, pr, thread: str, t: str, mid: uuid.UUID, text: str, with_tool: dict,
                     may: frozenset = OWNER_MAY, upto: int | None = None) -> str:
    """What becomes of a message of his that has just been written, in the same transaction: the console's answer to
    it, the tickets it is bound to as his answer, the work it starts. Returns "" (work was queued), "card", "which", or
    "elsewhere" (the sender's session may not do what these words would have done: nothing was done, and no agent is
    started on them, since an agent that read "yes" in its thread would act on it, which is the answer by another
    door)."""
    agent = pr.name
    if "approve" not in may and intake.is_bare_approval(text):
        store.say(c, S.console, "owner", thread, intake.APPROVAL_ELSEWHERE)
        return "elsewhere"
    payload = {"thread": thread, "message": str(mid), **with_tool,
               **({"answer_only": True} if settings.questions_answer_first() and questions.asks(text) else {})}
    if "answer" not in may and intake.is_short_reply(text) and not payload.get("answer_only"):
        # a reply of a few words is an answer to something, in any thread and whatever waits: not from this session
        store.say(c, S.console, "owner", thread, intake.ANSWER_ELSEWHERE)
        return "elsewhere"
    cards = card_links(c, agent) if intake.is_bare_approval(text) else []
    if cards:
        store.say(c, S.console, "owner", thread, intake.card_text(cards))
        return "card"
    # A short reply is bound to what is pending by rule, before any agent reads it.
    # ("T-0042 in D:\x" names a folder for a ticket: that is for the agent, not an answer to bind.)
    # Only in the agent's first thread, where its questions to him stand: in a thread he opened,
    # a "yes" is the next turn of that conversation, not an answer to some other ticket.
    pending = (pending_for(c, agent) if not t and intake.is_short_reply(text) and not intake.named_folders(text)
               and not payload.get("answer_only")      # a question is answered, never taken as his decision
               else [])
    if pending and agent_asked_other(c, agent, thread, mid, text, pending, upto):      # upto: what his page had shown him
        pending = []
    how, ids = intake.resolve(text, pending)
    if how != "none" and "answer" not in may:
        store.say(c, S.console, "owner", thread, intake.ANSWER_ELSEWHERE)
        return "elsewhere"
    if how == "which":
        store.say(c, S.console, "owner", thread, intake.which_text(pending))
        return "which"
    if how == "bind":
        items = [p for p in pending if p["id"] in ids]
        seqs = {p["id"]: owner_decision(c, p["id"], "answer", text)["seq"] for p in items}
        store.say(c, S.console, "owner", thread, intake.bound_text(text, items))
        # Each with the number of his answer's event there: the runner acts on it only if nobody changed it after.
        payload["bound"] = [{"id": p["id"], "title": p["title"], "seq": seqs[p["id"]]} for p in items]
    # the cards his message names (docs/SUBJECTS.md): who and what it is about, and where that work lives
    payload = name_subjects(c, text, payload, pr)
    if may != OWNER_MAY:
        payload["may"] = sorted(may)        # said by a session with less than the owner's own: kept with the work
    store.enqueue_job(c, "owner", "talk", agent=agent, runner=pr.runner or None, payload=payload, job_id=mid)
    return ""


def owner_says(agent: str, text: str, tool: str = "", t: str = "", intent: str = "", may: frozenset = OWNER_MAY,
               seen: str = "") -> dict:
    """A message of the owner to an agent and everything that becomes of it, as one act in one transaction: the message,
    what the console answers, the tickets it is bound to as his answer, and the work it starts. Either all of it is on
    record or none: before this the message was kept by a transaction of its own, and a failure after it left his words
    in the thread with nothing done about them and nothing said.
    `intent`: the id the page gave this send. The same send arriving again (its answer was lost) is answered with what
    the first came to and starts nothing. It is looked up before anything that can change between the two (the agents'
    files, the tools on offer, what waits on him): a send that was made is made, whatever changed since.
    `may`: what the caller's session may do. Anything less than the owner's own is refused here, before a word is
    recorded.
    Returns {"id": the message, "asked": "" or "card", "which", "elsewhere", "thread", and "again" for a repeat}."""
    if not may >= OWNER_MAY:
        raise HTTPException(403, "this sign-in may not send messages to agents yet")
    text = text.strip()
    if not text:
        raise HTTPException(400, "empty message")
    if intent and not SUBMISSION.fullmatch(intent):
        raise HTTPException(400, "not the id of a send")
    thread = thread_named(agent, t)
    with S.pool.connection() as c:
        if intent:
            was = receipt_before(c, "talk.send", intent, send_digest(agent, thread, tool, text, may))
            if was is not None:
                return {**was, "thread": thread, "again": True}
        pr = profiles.all_profiles().get(agent)
        if not pr:
            raise HTTPException(404, "no such agent")
        with_tool = tool_for(pr, tool)
        if not thread_exists(c, thread):
            raise HTTPException(404, "no such thread")
        try:
            upto = seen_place(c, thread, seen)      # before a word is written: what his page showed must still be there
        except PlaceLost:
            raise HTTPException(409, PLACE_GONE) from None
        mid = uuid.uuid4()
        # His message first: within one transaction messages are placed in the order they were written (0035), so
        # what the console answers below stands under it.
        store.say(c, S.owner, agent, thread, text, message_id=mid)
        out = {"id": str(mid), "asked": message_disposed(c, pr, thread, t, mid, text, with_tool, may, upto)}
        if intent:
            c.execute("update owner_receipts set result = %s where owner = 'owner' and operation = 'talk.send' and intent = %s",
                      (Jsonb(out), intent))
    return {**out, "thread": thread}


ALREADY_SENT = ("That message was already sent, so it was not sent a second time. "
                "To send the same words again as a new message, press Send.")
ALREADY_SENT_PLAIN = "That message was already sent; it was not sent a second time."
SEND_SPENT = ("This page's send was already used for other words. These words were not sent: they are back in the box below, "
              "send them from here.")
NO_SEND_ID = ("This page was loaded before the console was changed, so your message was not sent from it. "
              "It is in the box below: press Send.")
# the same, in words for the script of such a page, which shows them under the box and leaves his words in it
NO_SEND_ID_OLD_PAGE = ("This page was loaded before the console was changed, so your message was not sent from it. "
                       "Your words are still in the box: copy them, load the page again, then send them from there.")


@app.post("/talk/{agent}")
def talk_send(request: Request, agent: str, text: str = Form(...), tool: str = Form(""), t: str = "",
              _: str = Depends(owner), intent: str = Form(""), seen: str = Form("")):
    """The thread's message box. The form and the page's script send the same thing; owner_says does all of it.
    The page's script is answered in JSON and says what happened itself. The form without script is answered with a
    page, and what happened is said on it: a refusal with its own reason and his words back in the box; the same send
    again with the thread, a line that it was sent already, and the words in the box under a new id. That last case
    is two things the form cannot tell apart: its answer was lost and the browser sent it again, or the browser
    brought the page back with its spent id and he sent the same words on purpose. Neither is done silently: nothing
    is sent twice by itself, and one more press sends it anew.
    A browser that sends without an id, by its form or by a page's script, is a page from before sends had ids: it
    is refused before anything is written, in the way that page can show."""
    script = request.headers.get("x-requested-with") == "fetch"
    if script and not intent and request.headers.get("sec-fetch-mode"):
        # A browser's script sending without an id (a browser says of every request how it was made): a tab left open
        # across the change, running the script from before sends had ids. Taken, it started work no receipt stands
        # for, and its next press after a lost answer started the same work again. It is not sent, and nothing is
        # written: that script shows these words under its box and keeps his words in it.
        return JSONResponse({"detail": NO_SEND_ID_OLD_PAGE}, status_code=409)
    if not script and not intent and request.headers.get("sec-fetch-mode") == "navigate":
        # A browser sending the form by itself, without an id: a page from before sends had ids, which the browser can
        # bring back and send again as often as it likes. It is not sent; the page comes back with an id.
        return thread_view(request, agent, t, notice=NO_SEND_ID, draft=text, status=409, tool=tool)
    try:
        out = owner_says(agent, text, tool, t, intent, seen=seen)
    except HTTPException as e:
        if script:
            if not intent:
                raise
            # The console's own refusal of this very send: it names the send, so the page can tell it from an error
            # of something that stands between the two, which settles nothing.
            return JSONResponse({"detail": e.detail, "refused": intent}, status_code=e.status_code)
        notice = SEND_SPENT if isinstance(e, SendSpent) else e.detail if e.detail == PLACE_GONE else f"Your message was not sent: {e.detail}"
        try:
            return thread_view(request, agent, t, notice=notice, draft=text, status=e.status_code, tool=tool)
        except HTTPException:
            raise e from None       # the thread itself cannot be shown: the refusal as it is
    if script:
        return JSONResponse({"id": out["id"], **({"asked": out["asked"]} if out["asked"] else {})})
    if out.get("again"):
        try:
            return thread_view(request, agent, t, notice=ALREADY_SENT, draft=text, tool=tool)
        except HTTPException:       # the thread cannot be shown any more (its agent's file is gone): said all the same
            return HTMLResponse("<!doctype html><meta charset=\"utf-8\"><title>Sutradhar</title><p>" + html.escape(ALREADY_SENT_PLAIN)
                                + "</p><p><a href=\"/waiting\">Back to what waits on you</a></p>")
    return RedirectResponse(thread_page(out["thread"]), status_code=303)


@app.get("/talk/{agent}/messages")
def talk_poll(request: Request, agent: str, after: str = "", t: str = "", cursor: str = "", _: str = Depends(owner)):
    """What is new in a thread for a page that stands open. `cursor`: the place the page has read to (the one the page
    came with, then `next_cursor` of each answer); the answer holds what was placed after it, the oldest first, and
    says with `has_more` that the page should ask again at once, or with `reset` that the place is of another history
    of the thread and the page must be drawn again. `after`: from a tab that runs the script from before places
    (old_page_read)."""
    thread = thread_named(agent, t)
    old_page = "after" in request.query_params and not cursor
    reset = False
    placed(thread)
    with S.pool.connection() as c:
        # An agent's approval requests stand in its first thread.
        cards = approvals_of(c, agent, dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1), thread if t else "")
        try:
            if old_page:
                msgs, more = old_page_read(c, thread, after, cards)
                place = ""
            else:
                try:
                    msgs, place, more = thread_read(c, thread, cursor)
                except PlaceLost:           # the thread was put back to an earlier state: the page is drawn again
                    msgs, place, more, reset = [], "", False, True
                msgs = fold_reports(c, cards, msgs, thread, place_of(thread, place)[0] if place else 0)
        except ValueError:
            raise HTTPException(400, "not a place this console gave for this thread") from None
        jobs = waiting_jobs(c, agent, thread)
        threads = agent_threads(c, agent, thread)
        pr = profiles.all_profiles().get(agent)
        panel = agent_panel(c, pr) if pr else None
    card = templates.get_template("_approval.html")
    here = next((x for x in threads if x["name"] == thread), {})
    parts = {} if not panel else {
        k: templates.get_template(f"_{k}.html").render(panel=panel, agent=pr, ago=ago) for k in ("work", "files", "machine", "waitcard")}
    return {"status": waiting_line(jobs, pr.cwd if pr else ""), "status_html": waiting_html(jobs, pr.cwd if pr else ""),
            # A page left open (an installed app is resumed, not reloaded) learns here that the
            # console has changed under it, and loads itself again.
            # A tab from before places loads itself again when it hears of another version (unless words stand in its
            # box), and the page it then gets shows the newest 60: it is told the version only when it has drawn
            # everything, so that nothing it has not seen lies beyond those.
            "version": "" if old_page and (msgs or more) else VERSION,
            # Where to ask from next, by the last row read (not the last one drawn: a report folded under its card is
            # read too), and whether more waits there already. `reset`: the place the reader gave is of another
            # history of this thread (a restore); what follows is the first view again, and its place.
            "next_cursor": place, "has_more": more, "reset": reset,
            "messages": [{"id": str(m["id"]), "sender": m["sender"], "who": m["who"], "body": m["body"], "searched": m["searched"],
                          "aside": m["aside"], "to": m["recipient"], "at": m["at"].isoformat(), "ticket": m["ticket_id"] or "",
                          # what a tab from before places hands back as its place: the message's own place
                          "cursor": place_text(thread, m["pos"], m["id"]) if old_page else m["recorded_at"].isoformat(),
                          "cards": templates.get_template("_cards.html").render(cards=m["cards"]) if m["cards"] else ""} for m in msgs],
            "pending": [{"state": j["state"], "runner": j["claimed_by"], "kind": j["kind"], "ticket": j["ticket_id"]} for j in jobs],
            # The cards of this agent's approval requests, as the page draws them: a card that
            # is new is added, one whose stamp has changed (answered here or elsewhere) is redrawn.
            "approvals": [{"id": str(a["id"]), "stamp": templates.env.filters["card_stamp"](a),
                           "html": card.render(a=a, back=thread_page(thread))} for a in cards],
            # The thread list of the panel and this thread's title, which change once a message is said.
            "title": here.get("title", ""),
            "threads_html": templates.get_template("_threads.html").render(threads=threads, thread=thread, here=here,
                                                                           agent={"name": agent}),
            "panel": parts}


# ---------------------------------------------------------------- activity

@app.get("/activity", response_class=HTMLResponse)
def activity(request: Request, _: str = Depends(owner)):
    with S.pool.connection() as c:
        events = c.execute(
            "select e.ticket_id, e.seq, e.at, e.writer, e.kind, e.payload, t.title from events e "
            "join tickets t on t.id = e.ticket_id "
            "where e.recorded_at > now() - interval '30 days' and e.kind <> 'ticket.imported' "
            "order by e.recorded_at desc limit 60").fetchall()
        jobs = c.execute(
            "select j.id, j.kind, j.agent, j.ticket_id, j.runner, j.state, j.created_at, j.claimed_by, j.claimed_at, "
            "j.finished_at, j.attempts, j.result->>'error' as error, j.payload->>'routine' as routine, "
            "j.result->>'step' as step, j.result ? 'stop_asked' as stop_asked, j.not_before, j.silent_since, "
            "case when j.state = 'queued' and j.not_before > now() then coalesce(j.result->>'waits_window', j.result->>'held') end as waits_why, "
            "(select r.summary from runs r where r.job_id = j.id order by r.started_at desc limit 1) as summary "
            "from jobs j where j.state = 'claimed' or j.id in (select id from jobs order by created_at desc limit 40) "
            "order by j.created_at desc").fetchall()
        for j in jobs:
            j["can_stop"] = runner_can_stop(j.get("claimed_by") or "")
            j["steps"] = c.execute("select at, step from run_steps where job = %s order by at desc, n desc limit 60", (j["id"],)).fetchall()
            j["unread"] = j["state"] == "claimed" and hearing.unread(c, j["id"])
        counts = c.execute("select status, count(*) as n from tickets group by status").fetchall()
        runners = c.execute(
            "select claimed_by as runner, max(heartbeat_at) as seen from jobs "
            "where claimed_by is not null group by claimed_by").fetchall()
        devices = c.execute("select label, created_at, last_ok_at, failures from push_subscriptions "
                            "order by created_at").fetchall()
        shipped = c.execute(
            "select runner, count(*) filter (where tool <> 'grok' or right(path, 18) = 'chat_history.jsonl') as files, "
            "sum(bytes) as bytes, max(last_at) as last_at "       # a Grok session is one transcript, though three files
            "from transcripts group by runner order by runner").fetchall()
    for e in events:
        e["what"] = describe(e)
    return page(request, "activity.html", events=events, jobs=jobs, runners=runners, shipped=shipped, devices=devices,
                counts={r["status"]: r["n"] for r in counts}, statuses=store.STATUSES)


STOP_SINCE = (0, 9, 86)       # a runner older than this does not act on Stop


def runner_can_stop(runner: str) -> bool:
    """Whether the runner holding a job acts on the owner's Stop: it says its version when it asks for work."""
    got = re.match(r"(\d+)\.(\d+)\.(\d+)", RUNNER_VERSIONS.get(runner) or "")
    return bool(got) and tuple(int(x) for x in got.groups()) >= STOP_SINCE


@app.post("/jobs/{jid}/stop")
def job_stop(request: Request, jid: uuid.UUID, _: str = Depends(owner)):
    """The owner stops a running job: its runner ends the job's process tree at its next heartbeat (within half a
    minute), the job ends as failed with "stopped by the owner", and its ticket says he stopped it."""
    with S.pool.connection() as c:
        j = c.execute("update jobs set result = coalesce(result, '{}'::jsonb) || jsonb_build_object('stop_asked', now()::text) "
                      "where id = %s and state = 'claimed' returning ticket_id, agent, claimed_by, "
                      "(select coalesce(o.result ? 'stop_asked', false) from jobs o where o.id = jobs.id) as again", (jid,)).fetchone()
        if j and j["ticket_id"] and not j["again"]:
            store.append(c, S.owner, j["ticket_id"], "ticket.note",
                         {"text": f"The owner pressed Stop on the running job {str(jid)[:8]} of {j['agent'] or 'an agent'} on "
                                  f"{j['claimed_by']}. Its runner ends it at its next sign of life; if the job is put back "
                                  "first, it is not started again."})
        gone = jobrun.stop_quiet(c, jid)
        if gone:
            job_ended(c, jid, "failed", gone["result"])
    if request.headers.get("x-requested-with") == "fetch":
        return JSONResponse({"stopping": bool(j)})
    return RedirectResponse(f"/activity#job-{jid}", status_code=303)


@app.post("/jobs/{jid}/read-now")
def job_read_now(request: Request, jid: uuid.UUID, _: str = Depends(owner)):
    """What he wrote to work that is going on is read now: the command it is running is interrupted, and the run goes on
    from his words."""
    with S.pool.connection() as c:
        n = hearing.interrupt(c, jid)
    if request.headers.get("x-requested-with") == "fetch":
        return JSONResponse({"asked": n})
    return RedirectResponse(request.headers.get("referer") or f"/activity#job-{jid}", status_code=303)


@app.get("/asked")
def asked_page(request: Request, _: str = Depends(owner)):
    """What became of what he asked: every message of his of the last week, and where it stands."""
    with S.pool.connection() as c:
        rows = hearing.became(c)
    for m in rows:
        named = THREAD_NAME.fullmatch(m["thread"])
        m["agent"], m["page"] = named.group(1) if named else "", thread_page(m["thread"])
        try:
            d = json.loads(m["body"])
            m["body"] = str(d["text"]) if isinstance(d, dict) and "text" in d else m["body"]
        except ValueError:
            pass
        m["words"] = " ".join(ASKED_WORDS[m["state"]].format(at=when_words(m["silent_since"]) if m["silent_since"] else "").split())
        m["said"] = " ".join((take_notes(m["said"])[0] or "").split())[:220]
    first = ("needs you", "nothing", "failed", "quiet")
    groups = [("Needs a look", [m for m in rows if m["state"] in first]), ("Going on", [m for m in rows if m["state"] in ("running", "waiting")]),
              ("Answered", [m for m in rows if m["state"] in ("done", "answered")])]
    return page(request, "asked.html", groups=groups, total=len(rows))


# What a state means, in his words. "Answered" is what the agent says; it is never called checked.
ASKED_WORDS = {"done": "Answered", "answered": "Answered", "needs you": "Waits on you", "failed": "It failed", "quiet": "Its machine went quiet at {at}",
               "running": "Being worked on now", "waiting": "Waits for its turn", "nothing": "Nothing happened with this"}


@app.post("/jobs/{jid}/go-on")
def job_go_on(request: Request, jid: uuid.UUID, _: str = Depends(owner)):
    """The owner does not wait for a run whose machine went quiet: the job starts again, and what that run may still say
    is marked as old. Nothing happens when it has answered meanwhile."""
    with S.pool.connection() as c:
        j = jobrun.go_on_without(c, jid)
        if j and j["ticket_id"]:
            store.append(c, S.owner, j["ticket_id"], "ticket.note",
                         {"text": f"The owner said to go on without the machine that went quiet on job {str(jid)[:8]}. It starts again; "
                                  "what the earlier run did up to then is not known."})
    if request.headers.get("x-requested-with") == "fetch":
        return JSONResponse({"going_on": bool(j)})
    return RedirectResponse(f"/activity#job-{jid}", status_code=303)


# ---------------------------------------------------------------- notifications on the owner's devices

@app.get("/push/key")
def push_key(_: str = Depends(owner)):
    return {"key": push.public_key()}


@app.post("/push/subscribe")
async def push_subscribe(request: Request, _: str = Depends(owner)):
    d = await request.json()
    keys = d.get("keys") or {}
    endpoint = str(d.get("endpoint", ""))
    try:
        ok = push.allowed_endpoint(endpoint) and len(push.unb64(keys["p256dh"])) == 65 and len(push.unb64(keys["auth"])) == 16
    except (KeyError, ValueError, TypeError):
        ok = False
    if not ok:
        raise HTTPException(400, "that is not a push subscription")
    with S.pool.connection() as c:
        c.execute("insert into push_subscriptions (endpoint, p256dh, auth, label) values (%s, %s, %s, %s) "
                  "on conflict (endpoint) do update set p256dh = excluded.p256dh, auth = excluded.auth, "
                  "label = excluded.label, failures = 0",
                  (endpoint, keys["p256dh"], keys["auth"], str(request.headers.get("user-agent", ""))[:200]))
    return {"ok": True}


@app.post("/push/unsubscribe")
async def push_unsubscribe(request: Request, _: str = Depends(owner)):
    d = await request.json()
    with S.pool.connection() as c:
        c.execute("delete from push_subscriptions where endpoint = %s", (str(d.get("endpoint", "")),))
    return {"ok": True}


@app.post("/push/test")
def push_test(_: str = Depends(owner)):
    """Send a sample to every device now and say what each push service answered."""
    sent = S.push.deliver({"title": "Sutradhar", "body": "Notifications work on this device.", "url": "/waiting",
                           "tag": "test"})
    return {"sent": sent}


# ---------------------------------------------------------------- API for runners and agents

async def signed_raw(request: Request) -> tuple[str, bytes]:
    body = await request.body()
    path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    for attempt in (0, 1):
        try:
            return auth.verify_signed_request(S.keys, request.headers, request.method, path, body), body
        except ValueError as err:
            if attempt == 0 and "unknown writer" in str(err):
                load_keys()          # a writer registered since startup
                continue
            raise HTTPException(401, str(err))


async def signed(request: Request) -> tuple[str, dict]:
    who, body = await signed_raw(request)
    said = request.headers.get(RUN_HEADER, "")
    if said and request.method != "GET":
        await run_in_threadpool(refuse_replaced, said)
    try:
        return who, (json.loads(body) if body else {})
    except ValueError:
        raise HTTPException(400, "body is not JSON")


RUN_HEADER = "x-sutradhar-run"          # "job id:run id" (sutradhar_agent/client.py)


def refuse_replaced(said: str) -> None:
    """Whatever a run that no longer holds its job wants to write (an answer, a note, an end, an act the check would let
    through) is refused, here and nowhere else (jobrun.replaced). What it had to say is kept by its runner, marked as old."""
    jid, _, run = said.partition(":")
    try:
        jid, run = str(uuid.UUID(jid)), str(uuid.UUID(run))
    except ValueError:
        return
    with S.pool.connection() as c:
        old = jobrun.replaced(c, jid, run)
    if old:
        at = when_words(dt.datetime.fromisoformat(old["at"])) if old["at"] else ""
        raise HTTPException(409, {"said": f"This run was replaced{' at ' + at if at else ''} ({old['why']}): another one has its job "
                                          "now. Nothing more of it is taken. Stop here.", "replaced": at or "an earlier time"})


RUNNERS: dict[str, bool] = {}       # writer name -> is a runner (a script writer named runner-...)


def runner_writer(who: str) -> bool:
    """Whether a writer is a runner: its name says so and it is registered as a script, not an agent."""
    try:
        runner_only(who)
        return True
    except HTTPException:
        return False


def runner_only(who: str) -> str:
    if not who.startswith("runner-"):
        raise HTTPException(403, "only a runner may do this")
    if who not in RUNNERS:
        with S.pool.connection() as c:
            row = c.execute("select kind from writers where name = %s", (who,)).fetchone()
        RUNNERS[who] = bool(row) and row["kind"] == "script"
    if not RUNNERS[who]:
        raise HTTPException(403, "only a runner may do this")
    return who


def db_error(err: psycopg.Error) -> HTTPException:
    """A refusal by the database of what was sent (a ledger rule, which raises P0001; a constraint; a value of the
    wrong form) is the caller's 400. Anything else is a failure of the server, not of what was sent (a lost connection,
    a restart, a deadlock, a role missing a permission, a table missing after a bad update): 503, so a sender that
    keeps what failed for the server (the standby outbox) sends it again instead of setting it aside as refused."""
    refused = isinstance(err, (psycopg.errors.RaiseException, psycopg.IntegrityError, psycopg.DataError))
    return HTTPException(400 if refused else 503, str(err).split("\n")[0])


def jsonable(row: dict) -> dict:
    out = {}
    for k, v in row.items():
        if isinstance(v, (dt.datetime, dt.date)):
            v = v.isoformat()
        elif isinstance(v, uuid.UUID):
            v = str(v)
        elif isinstance(v, (bytes, memoryview)):
            v = bytes(v).hex()
        out[k] = v
    return out


@app.get("/api/health")
def health():
    with S.pool.connection() as c:
        c.execute("select 1")
    # (the commit this process started from: deploy/stage.sh signs its record only for a console that says the commit)
    return {"ok": True, "version": VERSION, "commit": about.commit()}


@app.post("/api/notify")
def api_notify(ctx=Depends(signed)):
    """An agent or script asks for the owner's attention on his devices."""
    who, d = ctx
    text = " ".join(str(d.get("text", "")).split())
    if not text:
        raise HTTPException(400, "say what the notification is about")
    url = str(d.get("url") or "/waiting")
    if not url.startswith("/") or url.startswith("//"):
        raise HTTPException(400, "url must be a path on this console")
    with S.pool.connection() as c:
        n = c.execute("select count(*) as n from push_subscriptions").fetchone()["n"]
    S.push.notify(f"From {who}", text, url, tag=f"notify-{who}", urgent=bool(d.get("urgent")))
    return {"devices": n}


@app.get("/api/whoami")
def api_whoami(ctx=Depends(signed)):
    """Which writer the caller's key belongs to: how a machine checks its key is registered."""
    return {"writer": ctx[0]}


FIELD_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")


@app.post("/api/events")
def api_event(ctx=Depends(signed)):
    _, d = ctx
    try:
        b = json.loads(d["body"])
        p = b.get("payload") or {}
    except (ValueError, AttributeError, TypeError):
        b, p = {}, {}
    change = p.get("set") if isinstance(p.get("set"), dict) else {}
    if b.get("kind") == "ticket.imported" and isinstance(p.get("fields"), dict):
        change = p["fields"]            # an import that rewrites a ticket's fields is judged like a change
    writer, tid = str(b.get("writer", "")), str(b.get("ticket", ""))
    # A field's name is plain (lowercase letters, digits, _): "next_step " with a space, or a name with a line break,
    # is written to the working copy beside the real field, and a reader that trims names shows the owner its value
    # as the question he answers.
    named = [*change, *(p.get("fields") if b.get("kind") == "ticket.created" and isinstance(p.get("fields"), dict) else {})]
    odd = [k for k in named if not FIELD_NAME.fullmatch(str(k))]
    if odd:
        raise HTTPException(400, f"{tid}: a field's name is lowercase letters, digits and _ only; refused: "
                                 + ", ".join(repr(str(k))[:40] for k in odd[:5]))
    agents = writer not in ("owner", "console", "")
    ours = [k for k in named if k in ("fix_card", "step_before")]
    if agents and ours:
        raise HTTPException(400, f"{tid}: {' and '.join(ours)} is written by the console alone (the card of a review, docs/REVIEW.md)")
    with S.pool.connection() as c:
        # Any field, not a list of some: what he is asked, and where it stands, is made of many (a proposal, a day it is
        # put off to), and each one left out was a way to take the question from him (two passes of the review of 1.1.0).
        if agents and change:
            lock_ticket(c, tid)
            t = c.execute("select status, fields from tickets where id = %s", (tid,)).fetchone()
            if t and t["status"] == "waiting-owner" and review_card_stands(c, tid, t["fields"]):
                raise HTTPException(409, f"{tid} asks the owner what to do about its review; that question stands until he has answered, "
                                         "and nothing on the ticket is changed before. A note can be added.")
        # What stands behind "done": an agent's closing is checked by rule before it is stored.
        judged = None
        if b.get("kind") in ("ticket.changed", "ticket.imported") and change.get("status") == "done" and writer not in ("owner", "import", ""):
            cur = c.execute("select fields from tickets where id = %s", (tid,)).fetchone()
            had = list((cur["fields"].get("evidence") or [])) if cur else []
            new = [x for x in (change.get("evidence") or []) if x not in had]
            exists = lambda t: bool(c.execute("select 1 from tickets where id = %s", (t,)).fetchone())
            judged = proof.judge(new, exists, S.fetch)
            if judged["failed"]:
                raise HTTPException(400, f"{tid}: {proof.refusal(judged)}")
            lock_ticket(c, tid)             # a review asked at this moment is seen, never passed over
            blocked = review_blocks_closing(c, tid, list(change.get("evidence") or []) + had)
            if blocked:
                raise HTTPException(400, f"{tid} is not closed: {blocked}")
        made = p.get("fields") if b.get("kind") == "ticket.created" and isinstance(p.get("fields"), dict) else {}
        if "proposal" in made or (b.get("kind") in ("ticket.changed", "ticket.imported") and "proposal" in change):
            bad = proposal_refused(c, tid, made["proposal"] if "proposal" in made else change["proposal"])
            if bad:
                raise HTTPException(400, bad)
        if "brief" in made or (b.get("kind") in ("ticket.changed", "ticket.imported") and "brief" in change):
            bad = brief_refused(tid, made["brief"] if "brief" in made else change["brief"])
            if bad:
                raise HTTPException(400, bad)
        if "stages" in made:
            bad = stages_refused(c, tid, {"stages": made["stages"], **({"status": made["status"]} if "status" in made else {})})
            if bad:
                raise HTTPException(400, bad)
        if b.get("kind") == "ticket.imported" and "stages" not in change:
            had = c.execute("select fields->'stages' as s from tickets where id = %s", (tid,)).fetchone()
            if had and had["s"]:
                raise HTTPException(400, f"{tid}: an import keeps the ticket's stages; this file has none")
        if b.get("kind") in ("ticket.changed", "ticket.imported") and ("stages" in change or change.get("status") == "done"):
            lock_ticket(c, tid)         # two writers never both pass the order check on the same stages
            out_of_order = stages_refused(c, tid, change)
            if out_of_order:
                raise HTTPException(400, out_of_order)
        if b.get("kind") in ("ticket.changed", "ticket.imported") and writer not in ("owner", "console", "") and (
                change.get("status") in ("done", "dropped", "waiting-owner")):
            lock_ticket(c, tid)
            refused = his_answer_comes_first(c, tid, change, p, writer)
            if refused:
                raise HTTPException(409, refused)
        try:
            answered = writer == "owner" and b.get("kind") == "ticket.changed" and p.get("via") == "answer"
            replay = False
            if answered:
                # His answer from the standby: the ticket's lock first (the one the ledger takes); a replay of an answer
                # already stored starts nothing (its first arrival did what it does, whatever the setting says now);
                # an answer to a ticket closed since is refused, as the ticket page refuses it.
                lock_ticket(c, tid)
                replay = bool(c.execute("select 1 from event_index where id::text = %s",
                                        (str(b.get("id") or ""),)).fetchone())
                st = c.execute("select status from tickets where id = %s", (tid,)).fetchone()
                if not replay and st and st["status"] in ("done", "dropped"):
                    raise HTTPException(409, f"{tid} is {st['status']}: this answer from the standby was not applied. "
                                             "Open the ticket; a note can still be added.")
                # Given on a standby page that showed the ticket as it was at that machine's last refresh: refused when
                # someone else changed the ticket after that, as the ticket page refuses it (the standby keeps it aside,
                # in its list of refused writes, with this reason).
                shown = seen_of(p.get("seen"))
                writes = [str(w) for w in p.get("seen_writes") or [] if isinstance(w, str)] \
                    if isinstance(p.get("seen_writes"), list) else []
                # A write his page showed applied is left out of the check only once that very write is stored on this
                # ticket: its id and the digest of its signed body, as the page named it. One the server refused (a field
                # name it does not take, a retired key, a new ticket over an existing one, a second write under an id
                # already used) was shown to him and never happened, so his words answer a question it does not ask.
                stored = shown_writes_stored(c, tid, writes, shown) if shown is not None else []
                stale = "" if replay else (NO_SEEN.format(tid=tid) if shown is None else NOT_STORED.format(tid=tid)
                                           if len(stored) < len(writes) else changed_since(c, tid, shown, stored))
                if stale:
                    raise HTTPException(409, f"From the standby console: {stale}")
            e = store.relay_event(c, d["body"], base64.b64decode(d["sig"]), d["key_id"])
            # An answer he gave on the standby console while the server could not be reached arrives here, signed by
            # him: it starts work as one given on the ticket page does, in the same transaction, so a failure leaves
            # it in the standby's outbox to be sent again instead of stored with nobody sent.
            if answered and not replay:
                answer_starts_work(c, e["ticket_id"], e["seq"], str(p.get("note") or ""))
            if change.get("status") in ("done", "dropped"):
                closed_stops_answers(c, e["ticket_id"], his=writer == S.owner.name)
        except psycopg.Error as err:
            raise db_error(err)
        try:
            now_waiting = (change or p.get("fields") or {}).get("status") == "waiting-owner"
            t = c.execute("select title, fields->>'next_step' as next_step from tickets where id = %s", (e["ticket_id"],)).fetchone()
            who = proof.reviewer()
            reviewer = who if who in profiles.all_profiles() and e["writer"] != who else ""
            if now_waiting and e["writer"] != "owner":      # a ticket someone else just put in the owner's hands
                S.push.notify("Waiting on you", f"{e['ticket_id']} {t['title'] if t else ''}",
                              f"/ticket/{e['ticket_id']}", tag=e["ticket_id"])
                if reviewer and proof.is_outbound(t["title"] if t else "", t["next_step"] if t else "", str(p.get("note", ""))):
                    ask_review(c, reviewer, e, proof.REVIEW_OUTBOUND.format(tid=e["ticket_id"], who=e["writer"]))
            if judged and (judged["confirmed"] or judged["unchecked"]):
                store.append(c, S.console, e["ticket_id"], "ticket.note", {"text": proof.closing_note(judged)})
                if reviewer and not judged["confirmed"]:   # nothing could be checked by rule: a fresh reader checks
                    ask_review(c, reviewer, e, proof.REVIEW_CLOSING.format(
                        tid=e["ticket_id"], who=e["writer"], what="; ".join(judged["unchecked"])[:600]))
        except (ValueError, AttributeError, psycopg.Error):
            pass
    return {"ticket": e["ticket_id"], "seq": e["seq"], "writer": e["writer"]}


def ask_review(c: psycopg.Connection, reviewer: str, e: dict, instruction: str) -> None:
    """Queue one fresh-context review of this change. Once per event, whoever retries."""
    pr = profiles.all_profiles()[reviewer]
    payload = {"instruction": instruction, "reply_thread": f"agent/{reviewer}", "review": True}
    # The id is derived, so a retry queues it once; but a writer may choose its own jobs' ids, and one that took this
    # id first would leave the fresh reading unqueued. Only the console's own reading of this ticket counts as it; when
    # the id is taken by anything else, the next derived id is tried (still once per event, whoever retries).
    for n in range(8):
        jid = uuid.uuid5(uuid.UUID("6f1c0c7e-5a43-4b0e-9d43-3f1d5a8f2b12"),
                         f"review:{e['ticket_id']}:{e['seq']}" + (f":{n}" if n else ""))
        store.enqueue_job(c, S.console.name, "call", agent=reviewer, ticket=e["ticket_id"], runner=pr.runner or None,
                          payload=payload, job_id=jid)
        if c.execute("select 1 from jobs where id = %s and created_by = %s and agent = %s and ticket_id = %s "
                     "and payload->>'review' = 'true'", (jid, S.console.name, reviewer, e["ticket_id"])).fetchone():
            return
    store.enqueue_job(c, S.console.name, "call", agent=reviewer, ticket=e["ticket_id"], runner=pr.runner or None,
                      payload=payload)


@app.post("/api/messages")
def api_message(ctx=Depends(signed)):
    _, d = ctx
    with S.pool.connection() as c:
        try:
            m = store.post_message(c, d["body"], base64.b64decode(d["sig"]), d["key_id"])
        except psycopg.Error as err:
            raise db_error(err)
    if m["recipient"] == "owner":
        named = THREAD_NAME.fullmatch(m["thread"])
        agent = named.group(1) if named else ""
        script = agent and m["sender"].startswith("runner-")
        # What another agent reports in a thread of his stands folded under its card, and the agent he speaks to there
        # tells him what came of it: his phone rings for that one, not for both (1.1.9).
        if agent and m["sender"] != agent and m["sender"] in profiles.all_profiles():
            return {"id": str(m["id"]), "thread": m["thread"]}
        S.push.notify(agent.capitalize() if script else f"{m['sender']} replied", " ".join(m["body"].split()),
                      thread_page(m["thread"]), tag=m["thread"])
    return {"id": str(m["id"]), "thread": m["thread"]}


@app.get("/api/next-ticket-id")
def api_next_id(ctx=Depends(signed)):
    with S.pool.connection() as c:
        return {"id": store.next_ticket_id(c)}


@app.get("/api/tickets")
def api_tickets(status: str = "", lane: str = "", brief: str = "", ctx=Depends(signed)):
    q = "select id, title, status, lane, priority, fields->>'next_step' as next_step from tickets where true"
    args = []
    if brief == "due":      # waiting on the owner, with no write-up or one older than the ticket's last change (1.2.6)
        q += (" and status = 'waiting-owner' and (coalesce(fields->'brief', '{}'::jsonb) = '{}'::jsonb or " + BRIEF_OLD + ")")
    elif brief:
        raise HTTPException(400, "brief is due or nothing")
    if status:
        q += " and status = %s"
        args.append(status)
    if lane:
        q += " and lane = %s"
        args.append(lane)
    with S.pool.connection() as c:
        rows = c.execute(q + " order by id", args).fetchall()
        if brief == "due":      # (while the card of a review stands no agent may write on the ticket, a write-up neither)
            cards = {r["id"]: r["card"] for r in c.execute("select id, fields->>'fix_card' as card from tickets where id = any(%s)",
                                                           ([r["id"] for r in rows],)).fetchall()}
            rows = [r for r in rows if not (cards[r["id"]] and review_card_stands(c, r["id"], {"fix_card": cards[r["id"]]}))]
        return {"tickets": rows}


@app.get("/api/tickets/{tid}")
def api_ticket(tid: str, log: int = 8, since: int | None = None, ctx=Depends(signed)):
    """A ticket, its last log lines, and with `since` (an event number) who last changed it after that event, other
    than the owner ("" when nobody did): a runner asks it before acting on his Answer, given at that event, so a
    question changed since is not taken as answered."""
    with S.pool.connection() as c:
        t = c.execute("select id, fields, last_seq, updated_at from tickets where id = %s", (tid,)).fetchone()
        if not t:
            raise HTTPException(404, "no such ticket")
        after = c.execute("select writer from events where ticket_id = %s and seq > %s and kind in "
                          "('ticket.changed', 'ticket.imported') and writer <> %s order by seq desc limit 1",
                          (tid, since, S.owner.name)).fetchone() if since is not None else None
        ev = c.execute("select seq, at, writer, kind, payload from events where ticket_id = %s "
                       "order by seq desc limit %s", (tid, max(1, min(log, 50)))).fetchall()
        # his answers on this ticket that a job of their own is acting on now, so other work on it is told so
        hand = c.execute("select count(*) as n, count(*) filter (where coalesce((payload->>'answer_only')::boolean, false)) "
                         "as q from jobs where ticket_id = %s and created_by = %s and payload ? 'answer' "
                         "and state in ('queued', 'claimed')", (tid, S.owner.name)).fetchone()
        in_hand, questions_in_hand = hand["n"], hand["q"]
        chief_has = with_the_chief(c, tid)
    lines = []
    for e in ev[::-1]:
        if e["kind"] == "ticket.imported":      # the file's own log, last few lines only
            old = e["payload"].get("file", {}).get("text", "").partition("## Log")[2].strip().split("\n")
            lines += [{"seq": e["seq"], "writer": "file", "at": "", "text": ln} for ln in old[-log:]]
        else:
            lines.append({"seq": e["seq"], "writer": e["writer"], "at": e["at"].isoformat(),
                          "text": describe(e), "answer": (e["payload"] or {}).get("via") == "answer"
                          and settings.answer_starts_work()})       # an answer with no job of its own is for this job
    return {"id": t["id"], "fields": t["fields"], "last_seq": t["last_seq"], "log": lines,
            "answers_in_hand": in_hand, "questions_in_hand": questions_in_hand, **({"with_chief": chief_has} if chief_has else {}),
            **({"changed_by": after["writer"] if after else ""} if since is not None else {})}


@app.get("/api/pending")
def api_pending(agent: str, ctx=Depends(signed)):
    with S.pool.connection() as c:
        return {"pending": pending_for(c, agent)}


STOP_WORDS = set("about after again also been before being could does doing done each from have having here into just "
                 "know like make many more most much need only other over please same should some such than that their "
                 "them then there these they this those what when where which while will with would your yours owner "
                 "ticket tickets".split())


@app.get("/api/lookup")
def api_lookup(q: str, ctx=Depends(signed)):
    """What is already on record about these words: tickets, the owner's own messages and
    the rule files. Plain matching; no model. So that nobody asks him what he already said."""
    import re as _re
    words = list(dict.fromkeys(w for w in _re.findall(r"[a-z0-9][a-z0-9.@_-]{3,}", q.lower()) if w not in STOP_WORDS))[:10]
    # the owner's cards the words name come first: who that is and where the work lives (0.9.97, docs/SUBJECTS.md).
    # Matched on what was asked as written, so a name of two short words is found too.
    with S.pool.connection() as c:
        cards = saved_cards(c)
    named = [{**subjects.as_dict(s), "as": said} for s, said in subjects.match(q, cards)]
    if not words:
        return {"words": [], "tickets": [], "said": [], "rules": [], "subjects": named}
    like = [f"%{w}%" for w in words]
    score = " + ".join(["(case when hay ilike %s then 1 else 0 end)"] * len(words))
    need = 1 if len(words) < 3 else 2
    with S.pool.connection() as c:
        tickets = c.execute(
            f"select id, status, title, n from (select id, status, title, {score} as n from "
            "(select id, status, title, title || ' ' || fields::text as hay from tickets) x) y "
            "where n >= %s order by n desc, id desc limit 6", (*like, need)).fetchall()
        said = c.execute(
            f"select thread, at, body, n from (select thread, at, body, {score} as n from "
            "(select thread, at, body, body as hay from messages where sender = 'owner') x) y "
            "where n >= %s order by n desc, at desc limit 5", (*like, need)).fetchall()
        notes = c.execute(
            f"select ticket_id, writer, at, txt, n from (select ticket_id, writer, at, txt, {score} as n from "
            "(select ticket_id, writer, at, coalesce(payload->>'text', payload->>'note', '') as txt, "
            " coalesce(payload->>'text', payload->>'note', '') as hay from events where writer = 'owner') x) y "
            "where n >= %s order by n desc, at desc limit 5", (*like, need)).fetchall()
    rules = []
    folder = profiles.base_dir() / "rules"
    for f in sorted(folder.glob("*.md")) if folder.is_dir() else []:
        for line in f.read_text(encoding="utf-8").splitlines():
            if sum(w in line.lower() for w in words) >= max(2, need):
                rules.append({"file": f.stem, "line": line.strip()[:240]})
    return {"words": words,
            "tickets": [{"id": t["id"], "status": t["status"], "title": t["title"]} for t in tickets],
            "said": [{"where": s["thread"], "at": s["at"].isoformat()[:16], "text": " ".join(s["body"].split())[:240]} for s in said]
                    + [{"where": n["ticket_id"], "at": n["at"].isoformat()[:16], "text": " ".join(n["txt"].split())[:240]} for n in notes],
            "rules": rules[:6], "subjects": named}


def run_search(c, who: str, q: str, where: str = "all", limit: int = 8, since: str = "", until: str = "", tool: str = "",
               folder: str = "", session: str = "", by: str = "", digests: int = 0, job: str = "") -> dict:
    """One search, recorded with who ran it and for which job."""
    def day(s):
        try:
            return dt.datetime.fromisoformat(s).replace(tzinfo=routines.zone()) if s else None
        except ValueError:
            raise HTTPException(400, f"not a date: {s} (write it as 2026-12-05)")
    if where not in ("all", "ledger", "files", "chats"):
        raise HTTPException(400, "search in: all, ledger, files or chats")
    res = memsearch.search(c, q, where, max(1, min(int(limit), 30)), since=day(since), until=day(until), tool=tool,
                           folder=folder, session=session, who=by, digests=bool(digests))
    c.execute("insert into mem_searches (writer, job, q, hits) values (%s, %s, %s, %s)",
              (who, job[:80], q[:500], len(res["own"]) + len(res["chats"])))
    return res


@app.get("/api/search")
def api_search(q: str, where: str = "all", limit: int = 8, since: str = "", until: str = "", tool: str = "", folder: str = "",
               session: str = "", by: str = "", digests: int = 0, job: str = "", ctx=Depends(signed)):
    """Search the ledger, Sutradhar's own files and all session history. See docs/SEARCH.md."""
    with S.pool.connection() as c:
        res = run_search(c, ctx[0], q, where, limit, since, until, tool, folder, session, by, digests, job)
    return {**res, "text": memsearch.as_text(res)}


@app.get("/api/search/open")
def api_search_open(ref: str, around: int = 6, session: str = "", ctx=Depends(signed)):
    with S.pool.connection() as c:
        got = memsearch.open_chat(c, ref.removeprefix("c:"), max(1, min(int(around), 40)), session)
    if not got:
        raise HTTPException(404, "no such message in the store")
    return got


@app.get("/search", response_class=HTMLResponse)
def search_page(request: Request, q: str = "", where: str = "all", digests: int = 0, _: str = Depends(owner)):
    res = None
    # A ticket's number alone opens that ticket: "T-0244", "t244", "#244" or "244" (0.9.90). In quotes it is searched for.
    # Only where tickets are searched: with "Session history" or "Sutradhar's files" chosen, the number is searched for there.
    asked = re.fullmatch(r"\s*#?\s*[tT]?\s*-?\s*0*(\d{1,7})\s*", q) if where in ("all", "ledger") else None
    if asked:
        tid = f"T-{int(asked.group(1)):04d}"
        with S.pool.connection() as c:
            if c.execute("select 1 from tickets where id = %s", (tid,)).fetchone():
                return RedirectResponse(f"/ticket/{tid}", status_code=303)
    if q.strip():
        with S.pool.connection() as c:
            res = run_search(c, "owner", q, where, 12, digests=digests)
            held = c.execute("select count(*) as n, max(at) as newest from mem_messages").fetchone()
    else:
        with S.pool.connection() as c:
            held = c.execute("select count(*) as n, max(at) as newest from mem_messages").fetchone()
    named = []
    if q.strip():
        with S.pool.connection() as c:
            named = [{**subjects.as_dict(x), "as": said} for x, said in subjects.match(q, saved_cards(c))]
    return page(request, "search.html", q=q, where=where, digests=digests, res=res, held=held, named=named)


@app.get("/search/open", response_class=HTMLResponse)
def search_open_page(request: Request, ref: str, around: int = 10, session: str = "", _: str = Depends(owner)):
    with S.pool.connection() as c:
        got = memsearch.open_chat(c, ref.removeprefix("c:"), max(1, min(int(around), 80)), session)
    if not got:
        raise HTTPException(404, "no such message in the store")
    return page(request, "search_open.html", s=got, ref=ref, around=around)


@app.get("/commits")
def commits_named(ids: str = "", _: str = Depends(owner)):
    """What the page says of the commits written in what it shows: each one's version, its place in that version and
    its day, from the repository this console runs from (`commits.py`). An id it does not hold is not in the answer,
    and the page goes on showing the id. Read-only; ids are 10 to 40 hexadecimal characters and nothing else."""
    return {"commits": commits.named([x for x in ids.split(",") if x][:commits.UP_TO])}


SHOWN_IN_PLACE = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/avif", "image/bmp", "application/pdf",
                  "video/mp4", "video/webm", "video/ogg", "video/quicktime",
                  "audio/mpeg", "audio/mp4", "audio/ogg", "audio/wav", "audio/x-wav", "audio/webm", "audio/aac", "audio/flac"}


@app.get("/file")
def file_view(request: Request, path: str = "", raw: int = 0, _: str = Depends(owner)):
    """A file named in an agent's answer, opened by the owner from wherever he is."""
    try:
        f = files.allowed(path)
    except ValueError as e:
        # Not a file the server has, or serves. If its path could be a file on another machine, that machine can be
        # asked for it (0.9.97): the page offers each, and the machine decides by its own rules whether it is sent.
        try:
            asked = bool(files.elsewhere(path))
        except ValueError:
            asked = False                   # a path nobody is asked for: never served by its name, or not a full path
        return page(request, "file.html", fname=path.replace(chr(92), "/").rsplit("/", 1)[-1] or "file", path=path,
                    problem=str(e), offer=bring_from() if asked else [], not_here=asked and files.not_here(path))
    if raw or not files.is_text(f):
        # Shown in the page only when it is a kind that cannot carry a script: a picture of one of these kinds, sound,
        # video, a PDF. An SVG is a document that can; shown in place it would run with his sign-in, whoever made
        # the file (a review of 0.9.93; so before it too). It, and anything else, is handed over as a download, and
        # the browser is told not to guess another kind from the content.
        kind = files.media_type(f)
        inline = kind in SHOWN_IN_PLACE
        if not raw and not inline:
            # Not a kind the page shows: its own page, with its name, its size and a Download to press. A press on a
            # file's name in an answer started the download at once, whatever its size (0.9.95: a database dump of
            # half a gigabyte was one press away).
            st = f.stat()
            return page(request, "file.html", fname=f.name, path=str(f), problem="", markdown=False, text="", unshown=True,
                        size=files.human(st.st_size),
                        changed=dt.datetime.fromtimestamp(st.st_mtime, routines.zone()).strftime("%d %b %Y %H:%M"))
        return FileResponse(f, media_type=kind, filename=f.name, headers={"X-Content-Type-Options": "nosniff"},
                            content_disposition_type="inline" if inline and not raw else "attachment")
    st = f.stat()
    return page(request, "file.html", fname=f.name, path=str(f), problem="", markdown=f.suffix.lower() == ".md",
                text=f.read_text(encoding="utf-8", errors="replace"), size=files.human(st.st_size),
                changed=dt.datetime.fromtimestamp(st.st_mtime, routines.zone()).strftime("%d %b %Y %H:%M"))


@app.get("/file/preview")
def file_preview(path: str = "", _: str = Depends(owner)):
    """The first page of a PDF he may open, as a picture (results.py)."""
    try:
        return FileResponse(results.preview(path), media_type="image/jpeg",
                            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=86400"})
    except ValueError as e:
        raise HTTPException(404, str(e))


# ---------------------------------------------------------------- a file on another machine
# docs/CONSOLE.md, "A file on another machine". He asks a machine for a file from the file's page; its runner sends it
# to the console's files folder (sutradhar_agent/bring.py), where it opens like any other. One row per request
# (migration 0030).
BRING_FOR = 600                 # seconds a request stands: after that nobody is asked for it and no answer is taken


def bring_from() -> list[dict]:
    """The machines he can ask for a file: each runner, as he calls its machine, awake ones first."""
    rows = [{"runner": r, "word": word, "state": runner_state(r)} for r, word in card_machines()]
    return sorted(rows, key=lambda m: (m["state"] != "awake", m["word"]))


@app.post("/file/bring")
def file_bring(request: Request, path: str = Form(""), runner: str = Form(""), _: str = Depends(owner)):
    """He asks one of his machines for a file. The request stands for ten minutes; the same file asked of the same
    machine again within that time is the same request."""
    try:
        path = files.elsewhere(path)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if runner not in {m["runner"] for m in bring_from()}:
        raise HTTPException(400, "that machine is not one of yours")
    with S.pool.connection() as c:
        got = c.execute("select id from file_requests where runner = %s and path = %s and state = 'asked' "
                        "and asked_at > now() - make_interval(secs => %s) order by asked_at desc limit 1",
                        (runner, path, BRING_FOR)).fetchone()
        rid = got["id"] if got else uuid.uuid4()
        if not got:
            c.execute("insert into file_requests (id, runner, path) values (%s, %s, %s)", (rid, runner, path))
    return RedirectResponse(f"/file/brought/{rid}", status_code=303)


@app.get("/file/brought/{rid}")
def file_brought(request: Request, rid: str, _: str = Depends(owner)):
    """Where a request stands: still asked (the page looks again by itself), here (it opens), or why not."""
    if not UUID_TEXT.fullmatch(rid):
        raise HTTPException(404, "no such request")
    with S.pool.connection() as c:
        r = c.execute("select *, extract(epoch from now() - asked_at) as waited from file_requests where id = %s", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "no such request")
    if r["state"] == "here":
        return RedirectResponse("/file?path=" + urllib.parse.quote(r["stored"], safe=""), status_code=303)
    word = short_runner(r["runner"])
    fname = r["path"].replace(chr(92), "/").rsplit("/", 1)[-1] or "file"
    over = r["state"] == "asked" and r["waited"] > BRING_FOR
    problem = (r["problem"] or "it was not sent") if r["state"] == "refused" else (
        f"{word} did not answer in ten minutes: it is asleep, off, or runs an older Sutradhar. Ask again when it is on" if over else "")
    out = page(request, "file.html", fname=fname, path=r["path"], problem=problem, offer=[], asked_of=word,
               waiting=r["state"] == "asked" and not over, waited=int(r["waited"]), awake=runner_state(r["runner"]) == "awake",
               again=bring_from() if problem else [])
    if r["state"] == "asked" and not over:
        out.headers["Refresh"] = "2"            # the page looks again by itself, with or without its script
    return out


@app.get("/api/files/wanted")
def api_files_wanted(ctx=Depends(signed)):
    """The files the owner asks this runner's machine for now. With each, the copy of it the console already keeps
    (its size and time), so that an unchanged file is not sent twice."""
    who = runner_only(ctx[0])
    out = []
    with S.pool.connection() as c:
        for r in c.execute("select id, path from file_requests where runner = %s and state = 'asked' "
                           "and asked_at > now() - make_interval(secs => %s) order by asked_at limit 5", (who, BRING_FOR)).fetchall():
            have = None
            for k in c.execute("select stored, bytes, mtime from file_requests where runner = %s and path = %s and state = 'here' "
                               "and bytes is not null and mtime is not null order by answered_at desc limit 3", (who, r["path"])).fetchall():
                try:
                    if files.in_store(k["stored"]).stat().st_size == k["bytes"]:
                        have = {"bytes": k["bytes"], "mtime": k["mtime"]}
                        break
                except (ValueError, OSError):
                    continue
            out.append({"id": str(r["id"]), "path": r["path"], **({"have": have} if have else {})})
    return {"wanted": out}


def file_request_of(c, who: str, rid: str) -> dict:
    """The request a runner answers: its own, and still asked. Anything else is refused: a runner answers only what
    it was asked, once."""
    if not UUID_TEXT.fullmatch(rid or ""):
        raise HTTPException(400, "id must be a request's id")
    r = c.execute("select * from file_requests where id = %s for update", (rid,)).fetchone()
    if not r or r["runner"] != who:
        raise HTTPException(404, "no such request of this runner")
    if r["state"] != "asked":
        raise HTTPException(409, "that request is answered already")
    # over after its ten minutes, for an answer as for the page: a machine that took the request and slept does not
    # send the file hours later, and the page never says "did not answer" of a request that can still be answered
    if (dt.datetime.now(dt.timezone.utc) - r["asked_at"]).total_seconds() > BRING_FOR:
        raise HTTPException(409, "that request is over: it was not answered in time")
    return r


@app.post("/api/files/brought")
def api_files_brought(ctx=Depends(signed)):
    """A runner answers a request without sending: why the file is not sent, or that the copy the console keeps is
    the file as it is now."""
    who, d = runner_only(ctx[0]), ctx[1] if isinstance(ctx[1], dict) else {}
    with S.pool.connection() as c:
        r = file_request_of(c, who, str(d.get("id") or ""))
        if d.get("same") is True:
            for k in c.execute("select stored, bytes, mtime from file_requests where runner = %s and path = %s and state = 'here' "
                               "and bytes is not null and mtime is not null order by answered_at desc limit 3", (who, r["path"])).fetchall():
                try:
                    kept = files.in_store(k["stored"])
                except ValueError:
                    continue
                if kept.stat().st_size == k["bytes"] == d.get("bytes") and abs(float(d.get("mtime") or 0) - k["mtime"]) < 0.001:
                    c.execute("update file_requests set state = 'here', answered_at = now(), stored = %s, bytes = %s, mtime = %s "
                              "where id = %s", (k["stored"], k["bytes"], k["mtime"], r["id"]))
                    return {"ok": True, "stored": k["stored"]}
            raise HTTPException(409, "the console keeps no such copy: send the file")
        why = " ".join(str(d.get("problem") or "").split())[:400] or "it was not sent"
        c.execute("update file_requests set state = 'refused', answered_at = now(), problem = %s where id = %s", (why, r["id"]))
    return {"ok": True}


@app.post("/api/files/brought/file")
async def api_files_brought_file(request: Request, id: str = "", name: str = "", mtime: str = ""):
    """A runner sends the file it was asked for. Kept in the console's files folder, as a file an agent attaches is."""
    who, body = await signed_raw(request)
    who = runner_only(who)
    try:
        at = float(mtime)
    except ValueError:
        raise HTTPException(400, "mtime must be the file's time")
    with S.pool.connection() as c:
        r = file_request_of(c, who, id)
        try:
            f = files.save(name or r["path"].replace(chr(92), "/").rsplit("/", 1)[-1], body)
        except ValueError as e:
            c.execute("update file_requests set state = 'refused', answered_at = now(), problem = %s where id = %s",
                      (str(e)[:400], r["id"]))
            return {"ok": False, "problem": str(e)}
        c.execute("update file_requests set state = 'here', answered_at = now(), stored = %s, bytes = %s, mtime = %s where id = %s",
                  (str(f), len(body), at, r["id"]))
    logs.line(f"files: {who} sent {len(body)} bytes of {r['path'][:200]} at the owner's asking")
    return {"ok": True, "stored": str(f), "bytes": len(body)}



@app.post("/give")
async def give(request: Request, upload: str = "", offset: int = 0, name: str = "", last: int = 0,
               _: str = Depends(owner)):
    """The owner gives a file, in pieces. The last piece gives it its name and its place."""
    try:
        if offset == 0:
            files.clear_stale(time.time())
        have = await files.take_piece(upload, offset, request.stream())
        if not last:
            return {"have": have}
        f = files.finish(upload, name)
    except files.Held as e:
        return JSONResponse({"detail": "this piece does not follow what is held", "have": e.have}, status_code=409)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"path": str(f), "name": f.name, "bytes": have, "size": files.human(have)}


@app.get("/api/files/get")
def api_file_get(path: str, offset: int = 0, ctx=Depends(signed)):
    """An agent on another machine fetches a file the console keeps, a part at a time."""
    try:
        f = files.in_store(path)
    except ValueError as e:
        raise HTTPException(400, str(e))
    with open(f, "rb") as fh:
        fh.seek(offset)
        return Response(fh.read(8 * 1024 * 1024), media_type="application/octet-stream",
                        headers={"X-File-Bytes": str(f.stat().st_size)})


@app.post("/api/files")
async def api_file_attach(request: Request, name: str = ""):
    """An agent attaches a file from its own machine. Signed; kept on the server."""
    who, body = await signed_raw(request)
    try:
        f = files.save(name, body)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"path": str(f), "bytes": len(body), "by": who}


@app.get("/api/threads")
def api_thread(thread: str, limit: int = 12, message: str = "", ctx=Depends(signed)):
    """The newest messages of a thread, oldest first; or, with `message`, that one message of it whole, however much
    was said after it (0.9.97: what a job needs is read from the message it was made for, not from a cut list)."""
    if not message:
        placed(thread)
    with S.pool.connection() as c:
        if message:
            if not UUID_TEXT.fullmatch(message):
                raise HTTPException(400, "message must be a message's id")
            msgs = c.execute("select id, sender, recipient, body, at from messages where thread = %s and id = %s",
                             (thread, message)).fetchall()
        else:
            msgs = thread_messages(c, thread, limit=max(1, min(limit, 100)))
    return {"messages": [{"id": str(m["id"]), "sender": m["sender"], "recipient": m["recipient"],
                          "text": m["body"], "at": m["at"].isoformat()} for m in msgs]}


THREAD_KEEPS = ("notes", "notes_at", "session", "session_cli", "session_runner", "session_cwd", "session_rules", "session_at", "title")
MOVED = {"notes": "from the thread's notes", "fresh": ""}


@app.get("/api/threads/state")
def api_thread_state(thread: str, ctx=Depends(signed)):
    """What a runner needs to carry a thread on: its notes, the model session it last ran in, and `cut` when its last
    turn was ended by the time limit or by the owner, so that the next one is told (1.1.4)."""
    if not THREAD_NAME.fullmatch(thread):
        raise HTTPException(400, "not a thread name")
    with S.pool.connection() as c:
        r = c.execute(f"select {', '.join(THREAD_KEEPS)} from threads where name = %s", (thread,)).fetchone() or {}
        last = c.execute("select result from jobs where payload->>'thread' = %s and finished_at is not null "
                         "and state in ('done', 'failed') order by finished_at desc limit 1", (thread,)).fetchone()
    out = {k: (v.isoformat() if isinstance(v, dt.datetime) else v) for k, v in r.items()}
    was = (last or {}).get("result") or {}
    why = str(was.get("error") or "")
    if "stopped by the owner" in why or re.search(r"stopped after \d+ seconds", why):
        out["cut"] = {"why": why[-200:], **{k: str(was.get(k) or "") for k in ("session", "cwd", "cli")}}
    return out


@app.post("/api/threads/state")
def api_thread_keep(ctx=Depends(signed)):
    """A runner records, after a turn, the session the thread is now in and the notes the agent wrote.
    When the thread could not continue its last session, a line in the thread says so and why."""
    who, d = ctx
    runner_only(who)
    thread = str(d.get("thread") or "")
    named = THREAD_NAME.fullmatch(thread)
    if not named:
        raise HTTPException(400, "not a thread name")
    notes = d.get("notes")
    if notes is not None and (not isinstance(notes, str) or len(notes) > 20000):
        raise HTTPException(400, "notes must be text of at most 20000 characters")
    sets, vals = [], []
    if notes is not None and notes.strip():
        sets += ["notes = %s", "notes_at = now()"]
        vals.append(notes.strip())
    if d.get("forget"):
        sets += ["session = ''", "session_at = now()"]
    elif "session" in d and d.get("cli"):
        # Recorded even when the turn's tool left no session (codex, grok): the thread's last turn was there,
        # so an older session of another tool is not continued past it.
        sets += ["session = %s", "session_cli = %s", "session_runner = %s", "session_cwd = %s", "session_rules = %s",
                 "session_at = now()"]
        vals += [str(d.get("session") or "")[:100], str(d.get("cli") or "")[:20], who, str(d.get("cwd") or "")[:500],
                 str(d.get("rules") or "")[:64]]
    with S.pool.connection() as c:
        c.execute("insert into threads (name, agent) values (%s, %s) on conflict (name) do nothing", (thread, named.group(1)))
        if sets:
            c.execute(f"update threads set {', '.join(sets)} where name = %s", (*vals, thread))
        how, why = str(d.get("how") or ""), " ".join(str(d.get("why") or "").split())[:200]
        if how == "notes":
            # Said by the console in the thread, not to his phone: a line he sees when he reads it.
            store.say(c, S.console, "owner", thread,
                      f"New {d.get('cli') or 'model'} session on {who.removeprefix('runner-')}, carried on {MOVED['notes']}"
                      + (f": {why}" if why else "") + ".")
    return {"ok": True}


# ---------------------------------------------------------------- the chief: handing work on, new agents
# docs/CHIEF.md. Only an agent whose profile says `chief: true` may do these.
def chief_only(who: str):
    pr = profiles.all_profiles().get(who)
    if not pr or not pr.chief:
        raise HTTPException(403, "only the chief may do this")
    return pr


@app.get("/api/agents")
def api_agents(ctx=Depends(signed)):
    """Every agent and what it is for: whom work can be handed to."""
    return {"agents": [{"name": pr.name, "title": pr.title, "cli": pr.cli, "model": routing.own_model(pr.cli, pr.model),
                        "runner": pr.runner, "cwd": pr.cwd, "lanes": pr.lanes, "chief": pr.chief} for pr in profiles.all_profiles().values()]}


@app.post("/api/threads/handoff")
def api_handoff(ctx=Depends(signed)):
    """The chief hands agreed work to another agent: a new thread of that agent, its title and first notes
    from what was agreed, the chief's message in it, and a turn queued. A line in the chief's thread links it."""
    who, d = ctx
    chief_only(who)
    target = profiles.all_profiles().get(str(d.get("agent") or ""))
    if not target or target.name == who:
        raise HTTPException(404, "no such agent to hand to")
    t = str(d.get("t") or "")
    if not THREAD_ID.fullmatch(t):
        raise HTTPException(400, "t must be 8 hex characters")
    thread = thread_named(target.name, t)
    title = " ".join(str(d.get("title") or "").split())[:120]
    notes = str(d.get("notes") or "").strip()
    if len(notes) > 20000:
        raise HTTPException(400, "notes of at most 20000 characters")
    src = str(d.get("from") or "")
    m = THREAD_NAME.fullmatch(src)
    src = src if m and m.group(1) == who else ""
    env = d.get("message") or {}
    try:
        body = json.loads(env.get("body") or "")
    except ValueError:
        raise HTTPException(400, "message must be a signed message")
    if (body.get("sender"), body.get("recipient"), body.get("thread")) != (who, target.name, thread) or not str(body.get("text") or "").strip():
        raise HTTPException(400, "the message must be the chief's, to that agent, in the new thread, and say something")
    with S.pool.connection() as c:
        if c.execute("select 1 from threads where name = %s", (thread,)).fetchone():
            raise HTTPException(409, "that thread exists")
        # The ticket the handed work is for: the one named (--ticket), else the one the chief's own running job is on
        # or was itself handed for. The work does not carry the ticket (its answer goes to the chief, and it does not
        # wait behind the ticket's other jobs); it counts as work on it, so the ticket is not put in the owner's hands
        # while the handed work, the chief's turn after it, or a request of either at the check is still going (0.9.89).
        tid = str(d.get("ticket") or "").strip()
        if tid and not c.execute("select 1 from tickets where id = %s", (tid,)).fetchone():
            raise HTTPException(404, f"there is no ticket {tid} to hand this work on for")
        home = home_of(asking_job(c, who, d.get("job"))) or src
        if not tid and UUID_TEXT.fullmatch(str(d.get("job") or "")):
            mine = c.execute("select ticket_id, kind, created_by, payload from jobs where id = %s and agent = %s "
                             "and state = 'claimed'", (str(d["job"]), who)).fetchone()
            mp = (mine or {}).get("payload") or {}
            tid = (mine["ticket_id"] or str(mp.get("for_ticket") or "")) if mine else ""
            if mine and not tid:
                # The chief's turn acts on a reply of his that the console bound to one ticket: the work is for that
                # ticket (0.9.96; it was handed on for none, and the ticket could come back to him while the work went
                # on). A step he approved for such a reply is marked for the ticket already. Bound to more than one,
                # the ticket is named: --ticket.
                on = [str(b.get("id")) for b in (mp.get("bound") or []) if isinstance(b, dict) and b.get("id")] \
                    if mine["kind"] == "talk" and mine["created_by"] == "owner" else []
                tid = on[0] if len(on) == 1 else ""
        c.execute("insert into threads (name, agent, title, notes, notes_at) values (%s, %s, %s, %s, %s)",
                  (thread, target.name, title, notes, dt.datetime.now(dt.timezone.utc) if notes else None))
        try:
            msg = store.post_message(c, env["body"], base64.b64decode(env.get("sig") or ""), str(env.get("key_id") or ""))
        except psycopg.Error as err:
            raise db_error(err)
        # work handed on that names a card of his starts where that work lives, when this agent is on that machine
        handed = name_subjects(c, "\n".join([title, str(body.get("text") or ""), notes]),
                               {"thread": thread, "message": str(msg["id"]), "handoff": {"by": who, "from": src},
                                **({"home": home} if home else {}), **({"for_ticket": tid} if tid else {})}, target, tid)
        store.enqueue_job(c, who, "talk", agent=target.name, runner=target.runner or None, payload=handed,
                          job_id=uuid.UUID(str(msg["id"])))
    # The console's lines after the chief's message, not in the same moment: a thread reads in order.
    with S.pool.connection() as c:
        if src:
            store.say(c, S.console, "owner", src, f"Handed to {target.name}, in a new thread: {title or body['text'][:80]} "
                                                  f"[open it]({thread_page(thread)})")
        store.say(c, S.console, "owner", thread, f"Handed over by {who}" + (f" from [its thread]({thread_page(src)})" if src else "")
                  + ". The notes start from what was agreed there.")
    return {"thread": thread, "page": thread_page(thread), "job": str(msg["id"]), **({"ticket": tid} if tid else {})}


NEW_AGENT_CLIS = ("claude", "codex", "grok")
WORD = re.compile(r"[A-Za-z0-9._-]{0,40}")


@app.post("/api/agents/new")
def api_agent_new(ctx=Depends(signed)):
    """The chief writes a new agent, on the owner's yes: its profile file and its signing key on this machine,
    registered for the agent's own writes. An agent whose runner is on another machine needs its key made there."""
    who, d = ctx
    name = str(d.get("name") or "").strip().lower()
    if name in RESERVED_WRITERS:            # said to anyone, before who may ask: the ledger's own names are never an agent's
        raise HTTPException(400, f"{name} is a name the ledger keeps for itself")
    chief = chief_only(who)
    if not profiles.NAME.match(name) or len(name) > 30 or name.startswith("runner-") or name in RESERVED_WRITERS:
        raise HTTPException(400, "a name of lower-case letters, digits and hyphens, at most 30, not runner-... and not "
                                 + ", ".join(sorted(RESERVED_WRITERS)))
    folder = profiles.base_dir() / "agents"
    if name in profiles.all_profiles() or (folder / f"{name}.md").exists():
        raise HTTPException(409, f"an agent named {name} exists")
    title = " ".join(str(d.get("title") or "").split())
    brief = str(d.get("brief") or "").strip()
    if brief.startswith("---") or "\n---" in brief:
        raise HTTPException(400, "the brief may not hold a line of three hyphens")
    if not title or len(title) > 120 or not brief or len(brief) > 8000:
        raise HTTPException(400, "a title (at most 120) and a brief (at most 8000) are needed")
    cli = str(d.get("cli") or chief.cli).lower()
    model, mode = str(d.get("model") or ""), str(d.get("mode") or "")
    if cli not in NEW_AGENT_CLIS or not WORD.fullmatch(model) or not WORD.fullmatch(mode):
        raise HTTPException(400, f"cli is one of {', '.join(NEW_AGENT_CLIS)}; model and mode are single words")
    if model and routing.belongs_elsewhere(cli, model):
        raise HTTPException(400, f"{model} is a model of another tool than {cli}: name a model of {cli}, or none")
    runner = str(d.get("runner") or chief.runner)
    if runner not in set(machines().values()):
        raise HTTPException(400, "runner must be one of " + ", ".join(sorted(set(machines().values()))))
    cwd = str(d.get("cwd") or chief.cwd)
    rules = d.get("rules") if isinstance(d.get("rules"), list) else chief.rules
    lanes = d.get("lanes") if isinstance(d.get("lanes"), list) else []
    if "\n" in cwd or len(cwd) > 500 or not all(isinstance(x, str) and WORD.fullmatch(x) for x in list(rules) + list(lanes)):
        raise HTTPException(400, "cwd is one line; rules and lanes are lists of single words")
    with S.pool.connection() as c:
        if c.execute("select 1 from writers where name = %s", (name,)).fetchone() or signing.writer_path(name).exists():
            raise HTTPException(409, f"a writer named {name} exists")
    head = "\n".join(f"{k}: {json.dumps(v) if not isinstance(v, str) or k in ('title', 'model', 'mode', 'cwd') else v}"
                     for k, v in (("name", name), ("title", title), ("cli", cli), ("model", model), ("mode", mode),
                                  ("runner", runner), ("cwd", cwd), ("rules", list(rules)), ("lanes", list(lanes))))
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / f"{name}.md"
    tmp = folder / f".{name}.{uuid.uuid4().hex}.tmp"
    tmp.write_text(f"---\n{head}\n---\n{brief}\n", encoding="utf-8")
    try:
        w = signing.create_writer(name, with_login=False)
    except Exception:
        tmp.unlink(missing_ok=True)
        signing.writer_path(name).unlink(missing_ok=True)       # a key half written (it did not exist before: checked above)
        raise
    try:
        os.replace(tmp, f)                  # in place before the key is registered: nothing registered points at no profile
        with S.pool.connection() as c:
            c.execute("select register_agent_key(%s, %s, %s)", (name, w.key_id, w.public_bytes))
    except Exception:
        f.unlink(missing_ok=True)
        tmp.unlink(missing_ok=True)
        signing.writer_path(name).unlink(missing_ok=True)
        raise
    log_line = f"New agent {name} ({title}), written by {who}: {cli}{' · ' + model if model else ''} on {runner}."
    with S.pool.connection() as c:
        store.say(c, S.console, "owner", thread_of(who), log_line + f" [Talk to it](/talk/{name})")
    return {"name": name, "file": str(folder / f"{name}.md"), "key_id": w.key_id, "runner": runner}


# ---------------------------------------------------------------- reviews of a release by a second model
# docs/REVIEW.md. `sut review` asks; the console picks the reviewer and queues the job; the runner reports.
REVIEW_HOW = {"tool": "another tool", "model": "another model of the same tool", "fresh": "the same model in a fresh session"}


def tool_can_run(cli: str, model: str = "", runner: str = "") -> tuple[bool, float | None]:
    """Whether a tool can take a review now: the record of what each tool can do (`availability`, kept true by runs,
    by the runners' test calls and by Try now) does not keep it back, it is not held for a limit, and no window of it
    is at 90% or more. With it, when it frees up (a time, or None when not known)."""
    now = time.time()
    with S.pool.connection() as c:
        if not c.execute("select 1 from runs where cli = %s and exit_code = 0 and started_at > now() - interval '30 days' "
                         "and (%s = '' or runner = %s) limit 1", (cli, runner, runner)).fetchone():
            return False, None              # never ran here lately: not installed, not signed in, or not used
        out, until, _ = availability.blocks(c, cli, model, runner)
        if out:
            return False, until             # out of credits or broken (None: tested again by itself), or at its limit
        held = c.execute("select min(not_before) as until from jobs where state = 'queued' and not_before > now() "
                         "and result->>'held_cli' = %s and (%s = '' or lower(coalesce(result->>'held_model', '')) in ('', lower(%s))) "
                         "and (%s = '' or result->>'held_by' = %s)",
                         (cli, model, model, runner, runner)).fetchone()["until"]
    if held:
        return False, held.timestamp()
    full = [w for (r, c_, m, win), w in WINDOWS.items() if c_ == cli and (not runner or r == runner)
            and (account_window(cli, win) or not model or not m or availability.short(m) == availability.short(model))
            and w["resets_at"] > now and (w["stopped"] or w["used"] >= limits.WARN_AT)]
    if full:
        return False, min(w["resets_at"] for w in full)
    return True, None


WINDOW_WAIT_HOURS = 6       # only a window that resets within this keeps work back; a weekly one is met as a limit


def account_window(cli: str, window: str) -> bool:
    """Whether a usage window holds every model of the tool: every codex window is its account's, and claude's 5-hour
    one (sutradhar_agent/limits.py). Any other names one model's own."""
    return cli == "codex" or window in ("5-hour", "weekly")


def window_full(cli: str, model: str, runner: str, at: float) -> dict | None:
    """The usage window that keeps new work nobody waits on from this tool's model on a runner: stopped, or `at` or
    more of it used, resetting within WINDOW_WAIT_HOURS, and never a weekly one (work meets that as a limit). A 5-hour
    window is the account's (claude's and codex's alike), so it holds every model of the tool whichever model's run
    reported it; any other window holds the model it was reported for. The one that resets last, so the work starts
    once all have. None when there is none (docs/ROUTING.md, "Whether a tool can run now")."""
    now = time.time()
    full = [(w, win) for (r, c_, m, win), w in list(WINDOWS.items()) if r == runner and c_ == cli and not win.startswith("weekly")
            and (account_window(cli, win) or not model or not m or availability.short(m) == availability.short(model))
            and now < w["resets_at"] <= now + WINDOW_WAIT_HOURS * 3600 and (w["stopped"] or w["used"] >= at)]
    if not full:
        return None
    w, win = max(full, key=lambda x: x[0]["resets_at"])
    return {"until": w["resets_at"], "window": win, "used": w["used"]}


@app.post("/api/jobs/{jid}/found")
def api_found(jid: uuid.UUID, ctx=Depends(signed)):
    """The runner holding a routine keeps what its script found on the job before a model runs on it: if the model
    meets a limit and the job is held, the next try uses this and does not run the script again."""
    who, d = runner_only(ctx[0]), ctx[1] or {}
    text = str(d.get("text") or "")[:200_000]
    with S.pool.connection() as c:
        j = c.execute("update jobs set payload = payload || jsonb_build_object('found', %s::text) where id = %s "
                      "and kind = 'routine' and state = 'claimed' and claimed_by = %s returning id", (text, jid, who)).fetchone()
    return {"ok": bool(j)}


def account_nearly_full(cli: str, runner: str, at: float) -> dict | None:
    """For work that could be moved to this tool: a window of its account, a weekly one too, that the tool itself says
    is `at` or more used. Work that only waits for a 5-hour window goes on soon; work sent to a tool whose week is
    used up has to be moved again. A machine that cannot read the tool's figures goes by one signed in to the same
    account, as the Tools page shows them (docs/TOOLS.md)."""
    now, mine = time.time(), (DESK.rows.get(runner) or {}).get(cli) or {}
    if not mine.get("signed_in"):
        return None
    rows = [mine] if mine.get("windows") else [
        r for r in ((x or {}).get(cli) or {} for x in list(DESK.rows.values()))
        if r.get("signed_in") and (r.get("account"), r.get("workspace")) == (mine.get("account"), mine.get("workspace"))]
    full = [w for r in rows if now - r.get("at", 0) <= 86400 for w in r.get("windows") or []
            if not w["model"] and w["resets_at"] > now and w["pct"] >= at * 100]
    if not full:
        return None
    w = max(full, key=lambda x: x["resets_at"])
    return {"until": w["resets_at"], "window": w["window"], "used": w["pct"] / 100}


@app.get("/api/limits/window")
def api_limit_window(cli: str = "", model: str = "", at: int = 90, moving: int = 0, ctx=Depends(signed)):
    """For a runner about to start work nobody waits on: whether its model's usage window keeps it back, and until when.
    With `moving`, for work that could be moved to this tool: a weekly window counts then too."""
    who, part = runner_only(ctx[0]), max(50, min(at, 100)) / 100
    return {"full": window_full(cli.lower(), model, who, part) or (account_nearly_full(cli.lower(), who, part) if moving else None)}


@app.post("/api/jobs/{jid}/later")
def api_later(jid: uuid.UUID, ctx=Depends(signed)):
    """A runner keeps work nobody waits on back until its model's usage window resets: it waits on the same model.
    The tool's record is not changed, since it can still run: the rest of the window is the owner's."""
    who, d = runner_only(ctx[0]), ctx[1] or {}
    try:
        until = float(d.get("until"))
    except (TypeError, ValueError):
        raise HTTPException(400, "until: the time the window resets")
    until = max(time.time(), min(until, time.time() + WINDOW_WAIT_HOURS * 3600))
    reason = " ".join(str(d.get("reason") or "").split())[:300]
    with S.pool.connection() as c:
        # Marked as a wait for a window, never as a hold for a limit: no page says the tool reached its limit and the
        # reviewer chooser does not pass the tool over for it. The model it waited for is kept on the job, so the same
        # model runs it after the reset, whatever the catalog says by then.
        model = str(d.get("model") or "")[:40]
        named = c.execute("select coalesce(payload->>'model', '') as m from jobs where id = %s", (jid,)).fetchone()
        j = jobrun.put_back(c, jid, who, at=dt.datetime.fromtimestamp(until, dt.timezone.utc), not_kind="codereview",
                          payload={"keep_model": model} if model and named and not named["m"] else {},
                          drop_result=ATTEMPT_MARKS + HOLD_MARKS,
                          result={"waits_window": reason, "window_cli": str(d.get("cli") or "")[:20], "window_by": who,
                                  "window_model": model, "window_name": str(d.get("window") or "")[:40]})
    return {"ok": bool(j)}


def out_words(cli: str, model: str = "", runner: str = "") -> str:
    """Why a tool with no known time to free up cannot take work now, in the owner's words."""
    with S.pool.connection() as c:
        out, _, why = availability.blocks(c, cli, model, runner)
    if out:
        return why + ("; a runner tests it by itself and it is used again once it answers" if settings.probes_on(runner)
                      else "; it is used again once a run on it succeeds or you press Try now")
    return "not run here lately"


def choose_reviewer(author_cli: str, author_model: str = "", worked: list | None = None, worked_models: list | None = None,
                    tier: int = 2, raise_by: int = 0, ticket: str = "") -> dict:
    """Who reviews a change written with author_cli/author_model: {"cli", "model", "effort", "how", "why"}, or
    {"wait": time, "why"} when every allowed choice is at its limit or near it. Inside each step the catalog model
    its makers name for the review's kind of work (a release, a review, a fix-check pass), else the first that fits the
    tier (docs/ROUTING.md); grok only as a second opinion on a hard change. The effort is
    never above `high`, and an effort in a routing rule of the owner's for reviews is a ceiling on it."""
    want = settings.get("review_with")
    # The ticket's own runs say which model wrote it; what the caller says only adds to the models left out.
    told = short_model(author_model)
    author_model = worked_models[0] if worked_models and len(worked_models) == 1 else told
    agent = profiles.all_profiles().get(settings.get("code_reviewer"))
    own_cli, own_model = (agent.cli, agent.model) if agent else ("", "")
    author_cli, author_model = (author_cli or "claude").lower(), (author_model or "").lower()
    worked_models = list(worked_models or ()) + ([told] if told else [])
    work = routing.work_for("codereview", tier, second_pass=raise_by > 0)
    fit = lambda t: routing.fit_models(t, tier, "review", routing.offered_check, work=work)
    # The reviewing agent's own model goes first when the catalog lets it do this tier's work; otherwise the catalog
    # decides (a model marked never, retired, or not fit for the tier is not used because a profile names it).
    # A tool the catalog knows but whose every model is excluded is passed over; only a tool it does not know at all
    # runs on its own default.
    models_of = lambda t: (sorted(fit(t), key=lambda m: m != own_model) if t == own_cli else fit(t)) or \
        ([] if routing.catalog_knows(t) else [""])
    below = ""
    if want != "auto":
        # The pinned tool wrote some of it: a model that wrote none of it first, as in auto; a writer's model only in a
        # fresh session after those. Writers unknown: every model is a fresh session of the same tool.
        writers = set(worked_models) | ({author_model} if author_model else set())
        same = want == author_cli or want in (worked or ())
        cands = [(want, m, "tool" if not same else "model" if writers and m and m not in writers else "fresh")
                 for m in models_of(want)]
        cands.sort(key=lambda c: c[2] == "fresh")
        how = "tool" if not same else "fresh"
        if not cands:
            # The owner pinned this tool. With no model of it at the tier or above here, its strongest weaker model
            # does the review rather than none, and the review says so.
            weaker = [r["model"] for t in range(tier - 1, -1, -1) for r in routing.candidates(want, t, "review")
                      if routing.offered_check(want, r["model"])]
            cands = [(want, m, how) for m in dict.fromkeys(weaker)]
            below = f"review_with is {want}, which has no model for this tier here; a weaker one reviews"
            if not cands:
                return {"wait": time.time() + 1800,
                        "why": f"review_with is {want} and no model of it that the catalog allows is offered here; "
                               "set review_with to auto or change model_never"}
    else:
        # A tool the owner chose to carry another one on with (docs/SURVIVE.md) is asked first, at any tier.
        carried = {str(r.get("tool")) for r in carries() if r.get("tool") and r.get("tool") != r.get("cli")}
        others = sorted((t for t in TOOLS_OFFERED if t != author_cli and t not in (worked or ())
                         and (t != "grok" or tier >= 3 or t in carried)), key=lambda t: (t not in carried, t != own_cli))
        cands = [(t, m, "tool") for t in others for m in models_of(t)]
        # Another model only when the writers are known: the author's model, or the models the ticket's runs name.
        cands += [(author_cli, m, "model") for m in fit(author_cli)
                  if (author_model or worked_models) and m != author_model and m not in worked_models]
        # A fresh session: of the author's model when it is known and the catalog allows it; else of any model of
        # that tool that fits and can run now. A tool the catalog knows never gets a bare-default fresh session.
        row = routing.row_of(author_cli, author_model)
        own_ok = author_model and (routing.usable(row) if row else not routing.catalog_knows(author_cli))
        cands += ([(author_cli, author_model, "fresh")] if own_ok else
                  [(author_cli, m, "fresh") for m in fit(author_cli)]
                  + ([] if routing.catalog_knows(author_cli) else [(author_cli, "", "fresh")]))
    frees, passed = [], []
    for cli, model, how in cands:
        ok, free = tool_can_run(cli, model, agent.runner if agent else "")
        if ok:
            # a fix-check pass is read at the effort its makers give that work, not raised as a harder read
            effort, capped = routing.review_effort(tier, routing.row_of(cli, model), raise_by=0 if work == "fix_check" else raise_by, work=work,
                                                   agent=agent.name if agent else "", ticket=ticket)
            why = "; ".join(([below] if below else []) + passed + ([capped] if capped else []))
            return {"cli": cli, "model": model, "how": REVIEW_HOW[how], "why": why, "effort": effort}
        passed.append(f"{tool_words(cli, model)} " + (f"at or near its limit until {when_words(dt.datetime.fromtimestamp(free, dt.timezone.utc))}"
                                                     if free else out_words(cli, model, agent.runner if agent else "")))
        if free:
            frees.append(free)
    until = min(frees) if frees else time.time() + 1800
    return {"wait": until, "why": "; ".join(passed)}


def review_is_small(lines: int, special: bool, tier: int, changed) -> bool:
    """Whether a review gets the one question rather than the whole list: a small change that touches no hard path.
    A hard change gets the whole list on every pass (it is also tier 3 on every pass)."""
    return (lines < settings.get("review_small_lines") and not special and tier < 3
            and not any(routing.hard_path(str(x)) for x in changed))


def review_line(r: dict, runs: int, tokens: int) -> str:
    """The one line a review leaves on its ticket."""
    if r["state"] == "not-reviewed":
        return r["why"] or "Not reviewed: the change is to documents only."
    if r["state"] == "failed":
        return f"The review did not finish ({r['why'] or 'no reason given'}). Ask for it again with sut review."
    if r["state"] in ("waiting", "running"):
        return (f"Review {'waiting for a limit' if r['state'] == 'waiting' else 'running'}: "
                f"{tool_words(r['tool'], r['model']) if r['tool'] else 'reviewer to be picked'}"
                + (f" ({r['how']})" if r["how"] else "")
                + (f"; {r['why']}" if r["state"] == "waiting" and r["why"] else "") + ".")
    if r.get("kind") == "fix-check":
        return (f"Fix-check of {r['since'][:7]}..{r['head'][:7]}, what changed since the last review, by "
                f"{tool_words(r['tool'], r['model'])} ({r['how']}" + (f"; {r['why']}" if r["why"] else "") + "). "
                + (f"The fixes check out; the full review from {r['base'][:7]} is next (sut review)." if r["verdict"] == "ship"
                   else "Fix first.")
                + f" {runs} run{'s' if runs != 1 else ''}, {tokens:,} tokens.")
    return (f"Reviewed {r['base'][:7]}..{r['head'][:7]} by {tool_words(r['tool'], r['model'])} ({r['how']}"
            + (f"; {r['why']}" if r["why"] else "") + "). "
            + ("Second pass after fixes. " if r["pass"] > 1 else "")
            + ("Ship." if r["verdict"] == "ship" else "Fix first.")
            + f" {runs} run{'s' if runs != 1 else ''}, {tokens:,} tokens.")


def ticket_reviews(c: psycopg.Connection, tid: str) -> tuple[list[dict], str]:
    rows = c.execute("select * from code_reviews where ticket_id = %s order by created_at", (tid,)).fetchall()
    if not rows:
        return [], ""
    done = [r for r in rows if r["state"] == "done"]
    # The line names a review still in hand first; else the one that finished last, as the closing gate reads them.
    active = [r for r in rows if r["state"] in ("waiting", "running")]
    fin = sorted((r for r in rows if r["state"] in ("done", "failed")), key=lambda r: r["done_at"] or r["created_at"])
    open_ = unresolved(c, tid)          # a fix first no ship has covered stands over any unrelated ship
    checked = bool(fin) and fin[-1]["verdict"] == "ship" and fin[-1]["kind"] == "fix-check"
    stands = (active[-1] if active else fin[-1] if checked else open_[-1] if open_ and fin and fin[-1]["verdict"] == "ship"
              else fin[-1] if fin else rows[-1])
    return rows, review_line(stands, len(done), sum(r["tokens"] for r in rows))


COMMIT = re.compile(r"\b[0-9a-f]{7,40}\b")


def archive_commit(path: Path) -> str:
    """The commit a tree was made from, as `git archive` of a commit records it in the archive's header; "" if none."""
    import tarfile
    try:
        with tarfile.open(path) as tf:
            return str(tf.pax_headers.get("comment") or "").strip().lower()
    except (tarfile.TarError, OSError, ValueError):
        return ""


UNRECORDED = "another tool than the one named; no runs on record, so the author is the caller's word"


def unrecorded_label(pick: dict, unrecorded: bool) -> dict:
    """With no runs on the ticket, who wrote the change is a claim: a review is never labelled "another tool" as a
    fact, and the runner gives it the fresh-session question as well (found by the product's own review of 0.9.78)."""
    if unrecorded and pick.get("how") == REVIEW_HOW["tool"]:
        return {**pick, "how": UNRECORDED}
    return pick


def possible_authors(named: str, asker_cli: str) -> list[str]:
    """With no runs on record: the tool the caller names and the asking agent's own may each have written it."""
    return sorted({t.lower() for t in (named, asker_cli) if t})


def unresolved(c: psycopg.Connection, tid: str) -> list[dict]:
    """The ticket's fix-first reviews that no later ship from the same base answers, oldest first. The one rule the
    closing gate, the ticket's line and the second pass all read (docs/REVIEW.md). A later ship from the same base
    read the whole change since that base, whatever survived of the rejected commit included; and a closing must
    name the commit that ship read, so a rejected commit that was set aside is not what ships. A fix-check's ship
    answers nothing: it read only what changed since the last review, and the full review still has to say ship."""
    done = c.execute("select verdict, head, base, findings, coalesce(done_at, created_at) as at, * from code_reviews "
                     "where ticket_id = %s and state = 'done' order by at", (tid,)).fetchall()
    return [f for f in done if f["verdict"] == "fix first" and not any(
        s["verdict"] == "ship" and s["kind"] == "full" and s["at"] > f["at"] and s["base"] == f["base"] for s in done)]


def fix_check_since(c: psycopg.Connection, tid: str, base: str) -> str:
    """The commit a fix-check reads from: the head the ticket's last finished review from this base read, when that
    review said fix first. "" when the next pass reads the whole range: no review from this base yet, or the last one
    said ship (after a fix-check's ship comes the full review, once; after a full review's ship, a new change)."""
    r = c.execute("select verdict, head from code_reviews where ticket_id = %s and base = %s and state = 'done' "
                  "order by coalesce(done_at, created_at) desc, created_at desc limit 1", (tid, base)).fetchone()
    return r["head"] if r and r["verdict"] == "fix first" else ""


def review_blocks_closing(c: psycopg.Connection, tid: str, evidence: list | None = None) -> str:
    """Why an agent may not close this ticket because of its review; "" if nothing stands in the way. A review of
    documents only never clears an earlier verdict. "Ship" holds for the commit it reviewed: the closing names it."""
    # Any review still waiting or running blocks, whatever was asked after it; of the finished ones, the one that
    # finished last stands (found by the product's own review of 0.9.78: a ship asked later but finished first
    # cleared a fix first that came in after it).
    if c.execute("select 1 from code_reviews where ticket_id = %s and state in ('waiting', 'running') limit 1", (tid,)).fetchone():
        return "its review has not finished; close it when a full review has said ship"
    r = c.execute("select state, verdict, head, kind, base from code_reviews where ticket_id = %s and state <> 'not-reviewed' "
                  "order by coalesce(done_at, created_at) desc, created_at desc limit 1", (tid,)).fetchone()
    if not r:
        return ""
    if r["state"] == "failed":
        return "its review did not finish; ask for it again (sut review)"
    if r["verdict"] == "fix first" and accepted_by_him(c, tid, r["head"]):
        named = {m.lower() for e in (evidence or []) for m in COMMIT.findall(str(e))}
        head = r["head"].lower()
        return "" if any(head.startswith(n) or n.startswith(head) for n in named) else (
            f"the owner accepted the review of commit {head[:12]}; name that commit in the evidence")
    if r["verdict"] == "fix first":
        return "its last review said fix first; fix, ask for the next pass (sut review), and close it when the full review says ship"
    if r["kind"] == "fix-check":
        return (f"its fixes checked out, but a fix-check reads only what changed since the last review; the full review "
                f"from {r['base'][:12]} must say ship: ask for it (sut review)")
    # Every commit a review said fix first for must be covered by a later ship: a ship for some other commit does
    # not clear it (found by the product's own review of 0.9.75 to 0.9.77).
    # It must also start from the same base: then its diff shows everything since that base, the rejected changes
    # included, whereas a ship from a later base would only prove the commit is an ancestor, not that it was read.
    for f in unresolved(c, tid)[:1]:
        return (f"a review from {f['base'][:12]} said fix first and no later review from that base has said ship; "
                "fix, and ask for a review from the same base (sut review)")
    named = {m.lower() for e in (evidence or []) for m in COMMIT.findall(str(e))}
    head = (r["head"] or "").lower()
    if head and not any(head.startswith(n) or n.startswith(head) for n in named):
        return (f"the review said ship for commit {head[:12]}; name that commit in the evidence, or, if the code changed "
                "since, ask for a review of the change (sut review)")
    return ""


DOC_FILE = re.compile(r"\.(md|markdown|rst)$|(^|/)(LICENSE|COPYING|NOTICE|CITATION\.cff)$", re.I)
MOST_DIFF_BYTES = 5 * 2**20


def close_what_runs_everywhere(c) -> list[str]:
    """A ticket that names the commit it is finished at (`closes_at_commit`, the full commit) is closed by the console
    when that commit runs on the console and on every runner (1.0.1). Nobody has to remember to close it, and it never
    waits on the owner for a look: finished work is read, and his word on it opens a new ticket. Not closed here: a
    ticket with a stage still open, and one whose review stands in the way of a closing (an agent's closing would be
    refused for the same reason: the rule of docs/REVIEW.md is not loosened here. A first form let a commit the owner
    named as trusted clear a review; it broke the rule that a named commit starts reviews and clears nothing, which
    the suite holds, and was taken out). Such a ticket stays with the agents, in sight on the Work page, until a
    review says ship or the owner closes it. Returns the tickets it closed."""
    live = (about.commit() or "").lower()
    names = runner_names()
    same = lambda x: len(x) >= 12 and (live.startswith(x) or x.startswith(live))
    if len(live) < 12 or not names or not all(same(str(RUNNER_COMMITS.get(n) or "").lower()) for n in names):
        return []
    closed = []
    for t in c.execute("select id, status, fields from tickets where status not in ('done', 'dropped') "
                       "and fields->>'closes_at_commit' ~ '^[0-9a-f]{40}$' order by id").fetchall():
        f = t["fields"]
        if not same(f["closes_at_commit"]):
            continue
        if any(isinstance(s, dict) and s.get("state") != "done" for s in (f.get("stages") or [])):
            continue
        day = dt.datetime.now(routines.zone()).date().isoformat()
        proof = [str(x) for x in (f.get("evidence") or [])] + [
            f"commit {f['closes_at_commit']} runs on the console and on every runner ({', '.join(sorted(names))}); "
            f"seen by the console on {day}"]
        why = review_blocks_closing(c, t["id"], proof)
        if why:
            # Not closed past its review. But finished work is not left in the owner's hands either: one that waits
            # on him goes back to the agents, once, with the reason (the fix-check of 1.0.1: it stayed on his list,
            # and the documents sent him to the Work page for it). Not the card of a review the agents could not settle
            # (1.0.11): that asks him something. This rule, older than the card, took it off his list a second after it
            # was put there, for every release that runs.
            if t["status"] == "waiting-owner" and not review_card_stands(c, t["id"], f):
                lock_ticket(c, t["id"])
                store.append(c, S.console, t["id"], "ticket.changed", {
                    "set": {"status": "open", "waiting_on": "",
                            "next_step": "It runs on every machine and is not closed by itself: " + why[:300] + ". "
                                         "Close it when a review says ship; the owner can close it himself."},
                    "note": "Back with the agents: the commit it names runs on every machine, and its review stands in "
                            "the way of closing it. Nothing is asked of the owner."})
            continue
        lock_ticket(c, t["id"])
        store.append(c, S.console, t["id"], "ticket.changed", {
            "set": {"status": "done", "waiting_on": "", "evidence": proof},
            "note": "Closed by itself: the commit it names runs on every machine. Nothing is asked of the owner; if it "
                    "is not right, his words on it open a new ticket."})
        closed.append(t["id"])
    return closed


def accepted_commit(c: psycopg.Connection, sha: str) -> bool:
    """A commit whose tree has been accepted: a review said ship for it, or the owner set it as a baseline. Nothing
    else is: with no baseline and no ship, no review can start until the owner names the commit he trusts. A commit
    some review on any ticket said fix first for, and that no later ship from the same base answered, is not accepted
    whatever another ticket's review said (found by the product's own review of 0.9.75 to 0.9.78)."""
    if sha in re.findall(r"[0-9a-f]{40}", str(settings.get("review_baselines"))):
        return True
    if any(f["head"] == sha for f in unresolved_anywhere(c, head=sha)):
        return False
    return bool(c.execute("select 1 from code_reviews where head = %s and verdict = 'ship' and kind = 'full'",
                          (sha,)).fetchone())


def console_reason(why) -> str:
    """The part of a review's line that says why the console itself turned it to fix first, "" when it did not (the
    rest of the line says why a tool was passed over, which is no reason for the verdict)."""
    parts = [p for p in str(why or "").split("; ") if p]
    return "; ".join(p for p in parts if p.startswith(("a submodule moved", "the review ended without a verdict line", "it said ship and marked")))


def unresolved_anywhere(c: psycopg.Connection, base: str = "", head: str = "") -> list[dict]:
    """Fix-first reviews on any ticket that bear on a review of base..head, oldest first: those of this very commit
    that no later ship of it from the same base answered, and those of another commit from this base that no later
    ship from the base answered. A commit rejected on one ticket stays rejected on every other: a review of it is
    given these findings, and it is not an accepted base until a ship of it answers them. Rejection follows the
    commit id, not the change: the same change under a new id is a new commit (docs/REVIEW.md, Limits)."""
    rows = c.execute("select r.verdict, r.kind, r.head, r.base, r.findings, r.ticket_id, r.why, coalesce(r.done_at, r.created_at) as at, "
                     "coalesce(t.fields->>'status', '') as ticket_status from code_reviews r left join tickets t on t.id = r.ticket_id "
                     "where r.state = 'done' and (r.base = %s or r.head = %s or r.verdict = 'ship') order by at",
                     (base, head)).fetchall()
    def answered(f: dict) -> bool:
        later = [s for s in rows if s["verdict"] == "ship" and s["kind"] == "full" and s["at"] > f["at"] and s["base"] == f["base"]]
        if f["head"] == head:       # this very commit: only a ship of it answers
            return any(s["head"] == f["head"] for s in later)
        # another commit from this base: any later ship from it answers, as on its ticket; and a ticket closed
        # without one (the owner set the change aside) leaves nothing standing for other changes
        return bool(later) or f["ticket_status"] in ("done", "dropped")
    return [f for f in rows if f["verdict"] == "fix first" and (f["base"] == base or f["head"] == head) and not answered(f)]


def short_model(name: str) -> str:
    """"claude-opus-4-5" -> "opus": the names the picker offers, whatever a run recorded."""
    return limits.model_name(name or "").lower()


def ticket_work(c: psycopg.Connection, tid: str) -> tuple[list, list]:
    """The tools and the models that ran the ticket's own work (its reviews do not count), from its runs."""
    # (0.9.96: also the runs of work the chief handed on for it and of a reply of his bound to it, whose runs do not
    # name the ticket; until then the tool a helper wrote the change with could be chosen to review it)
    rows = c.execute("select distinct r.cli, coalesce(r.model, '') as model from runs r left join jobs j on j.id = r.job_id "
                     "where (r.ticket_id = %(tid)s or " + ON_TICKET + ") and coalesce(j.kind, '') <> 'codereview'",
                     on_ticket(tid)).fetchall()
    return sorted({r["cli"] for r in rows}), sorted({short_model(r["model"]) for r in rows if r["model"]})


def bound_end(d: dict, end: str) -> tuple[str, Path, dict]:
    """One end of a change, checked: its commit object hashes to the commit named, and the files sent hash, git's
    way, to the tree that object names. (commit, archive, {path: (mode, blob)})."""
    sha = str(d.get(end) or "").lower()
    obj = str(d.get(f"{end}_object") or "").encode("utf-8", "surrogateescape")
    tree = gittree.commit_tree(obj)
    if not re.fullmatch(r"[0-9a-f]{40}", sha) or not obj or gittree.commit_id(obj) != sha or not tree:
        raise HTTPException(400, f"a review is of two commits: send {end} and its commit object (sut review does)")
    try:
        archive = files.in_store(str(d.get(f"{end}_archive") or ""))
    except ValueError:
        raise HTTPException(400, "the files of a review are the ones sut review sends (kept by the console)")
    links = d.get(f"{end}_gitlinks") if isinstance(d.get(f"{end}_gitlinks"), dict) else {}
    try:
        got, index = gittree.archive_index(archive, links)
    except gittree.Refused as e:
        raise HTTPException(400, f"the files sent for {end} cannot be reviewed: {e}")
    except (OSError, ValueError, EOFError) as e:
        raise HTTPException(400, f"the files sent for {end} are not an archive: {str(e)[:120]}")
    if got != tree:
        raise HTTPException(400, f"the files sent are not the tree of commit {sha[:12]}: a review is of the commits it names")
    return sha, archive, index


def plain(x: bytes) -> bool:
    """Bytes that read as themselves: valid UTF-8, no null anywhere."""
    if b"\0" in x:
        return False
    try:
        x.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def change_between(base: tuple, head: tuple) -> tuple[list[str], int, bytes, bool]:
    """What changed from base to head, worked out here from the two checked trees: the paths, the lines added and
    removed outside documents (tests count), the diff the reviewer reads, and whether anything in it is not plain text
    (a mode, a link, a submodule, a binary file), which always gets a full review."""
    import difflib
    import tarfile
    (_, base_arc, base_ix), (_, head_arc, head_ix) = base, head
    changed = sorted(p for p in set(base_ix) | set(head_ix) if base_ix.get(p) != head_ix.get(p))
    names = {"100644": "file", "100755": "executable file", "120000": "link", "160000": "submodule"}

    # Each archive is opened once, and only the changed paths are read from it, not the whole archive per path.
    tars = {id(base_arc): tarfile.open(base_arc), id(head_arc): tarfile.open(head_arc)}
    wanted = set(changed)
    members = {k: {m.name: m for m in tf.getmembers() if m.name in wanted} for k, tf in tars.items()}

    def raw(arc: Path, ix: dict, path: str) -> bytes | None:
        if path not in ix:
            return None
        mode = ix[path][0]
        if mode == b"160000":
            return ix[path][1].hex().encode()
        m = members[id(arc)][path]
        return m.linkname.encode("utf-8", "surrogateescape") if m.issym() else tars[id(arc)].extractfile(m).read()

    out, lines, special = [], 0, False
    for path in changed:
        a_mode = base_ix[path][0].decode() if path in base_ix else ""
        b_mode = head_ix[path][0].decode() if path in head_ix else ""
        a, b = raw(base_arc, base_ix, path), raw(head_arc, head_ix, path)
        header = [f"diff {path}\n"]
        if a_mode != b_mode:
            header.append(f"{names.get(a_mode, a_mode) or 'nothing'} ({a_mode or '-'}) -> {names.get(b_mode, b_mode) or 'nothing'} ({b_mode or '-'})\n")
        # Text is valid UTF-8 with no null anywhere: anything else would be decoded with replacements, and two
        # different bytes would read the same (found by the product's own review of 0.9.77).
        text = all(m in ("", "100644", "100755") for m in (a_mode, b_mode)) and all(x is None or plain(x) for x in (a, b))
        if not text or a_mode != b_mode and a_mode and b_mode or "100755" in (a_mode, b_mode):
            special = True                      # a mode, an executable, a link, a submodule or a binary: never small
        if text:
            ta = (a or b"").decode("utf-8").splitlines(keepends=True)
            tb = (b or b"").decode("utf-8").splitlines(keepends=True)
            hunk = [x if x.endswith("\n") else x + "\n\\ No newline at end of file\n"
                    for x in difflib.unified_diff(ta, tb, f"a/{path}", f"b/{path}")]

            body = hunk[2:]                     # the two header lines; every later + or - line is a change, whatever follows it
            n = sum(1 for x in body if x[:1] in "+-")
            out.extend(header + hunk)
        else:
            show = lambda x: "(none)" if x is None else (x.decode("utf-8") if plain(x) and len(x) < 4096 else
                                                          f"(binary, {len(x)} bytes, sha1 {hashlib.sha1(x).hexdigest()})")
            out.extend(header + [f"- {show(a)}\n", f"+ {show(b)}\n"])
            n = max(1, len(a or b"") // 80 + len(b or b"") // 80)
        if not DOC_FILE.search(path):                # tests count: deleting an assertion is a change like any other
            lines += n
        if sum(len(x.encode("utf-8", "replace")) for x in out) + 100 * len(changed) > MOST_DIFF_BYTES:
            for tf in tars.values():
                tf.close()
            # Never a cut diff: what is past the cut would be shipped unread (found by the product's own review of 0.9.77).
            raise HTTPException(400, f"the change is larger than one review reads ({MOST_DIFF_BYTES // 2**20} MB of diff, "
                                     f"{len(changed)} paths); review it in smaller ranges, each starting where the last shipped")
    for tf in tars.values():
        tf.close()
    kind = lambda p: "added" if p not in base_ix else "deleted" if p not in head_ix else "changed"
    paths = [f"Every path this change touches ({len(changed)}):\n"] + [f"  {kind(p)}: {p}\n" for p in changed] + ["\n"]
    return changed, lines, "".join(paths + out).encode("utf-8", "replace"), special


@app.post("/api/reviews")
def api_review_ask(ctx=Depends(signed)):
    """Ask for a review of a change on a ticket. Both ends were sent to the server (sut review); the console
    checks each against its commit and works out the change itself: nothing is taken on the caller's word."""
    who, d = ctx
    tid = str(d.get("ticket") or "")
    with S.pool.connection() as c:
        if not c.execute("select 1 from tickets where id = %s", (tid,)).fetchone():
            raise HTTPException(404, "no such ticket")
    base, head = bound_end(d, "base"), bound_end(d, "head")
    since = bound_end(d, "since") if d.get("since") else None
    whole = change_between(base, head)
    changed, lines, diff, special = whole
    rid = uuid.uuid4()
    with S.pool.connection() as c:
        # One review of a ticket at a time: a pass is told the findings of every pass before it, which it could not be
        # while another is still running (a full review asked beside a fix-check would clear findings it never had).
        # The ticket's lock is taken first, so two asks at the same moment cannot both find none running.
        lock_ticket(c, tid)
        c.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", ("review-base:" + base[0],))
        if c.execute("select 1 from code_reviews where ticket_id = %s and state in ('waiting', 'running')", (tid,)).fetchone():
            raise HTTPException(409, f"a review of {tid} is still waiting or running; ask for the next one when it has ended")
        # nor beside a review of any ticket from the same base: a ship of one clears what the other rejects
        other = c.execute("select ticket_id from code_reviews where base = %s and state in ('waiting', 'running') limit 1",
                          (base[0],)).fetchone()
        if other:
            raise HTTPException(409, f"a review from {base[0][:12]} (on {other['ticket_id']}) is still waiting or running; "
                                     "ask for this one when it has ended")
        # 1: a ship covers the change it read. After a ticket's first review, a review starts where the ticket's
        # reviews started, or where a shipped one ended, so nothing slips in below the base the caller picks.
        if not accepted_commit(c, base[0]):
            raise HTTPException(400, f"a review starts at an accepted commit: one a review said ship for, or one of the "
                                     f"baselines in Settings (review_baselines); {base[0][:12]} is neither, so what lies "
                                     "between it and what was accepted would not be read. Before the first ship, the "
                                     "owner names in review_baselines the commit he trusts, such as the one running")
        # A link, a mode, a submodule or a binary file is never "documents", whatever its name.
        if not changed or (not special and all(DOC_FILE.search(p) for p in changed)):
            line = ("Not reviewed: nothing changed between the two commits." if not changed
                    else "Not reviewed: the change is to documents only.")
            c.execute("insert into code_reviews (id, ticket_id, state, verdict, head, base, why, requested_by) "
                      "values (%s, %s, 'not-reviewed', 'not reviewed', %s, %s, %s, %s)",
                      (rid, tid, head[0], base[0], line, who))
            store.append(c, S.console, tid, "ticket.note", {"text": line})
            return {"id": str(rid), "line": line}
        agent = profiles.all_profiles().get(settings.get("code_reviewer"))
        if not agent:
            raise HTTPException(400, f"there is no agent named {settings.get('code_reviewer')!r} for reviews; add one, "
                                     "or name another in Settings (code_reviewer)")
        # A fix-check reads what changed since the commit the last review read, both ends bound by their hashes like
        # any review; the whole range still sets the tier, so a hard change stays hard (docs/REVIEW.md).
        kind, wpath = "full", None
        if since:
            want = fix_check_since(c, tid, base[0])
            if since[0] != want:
                raise HTTPException(400, f"a fix-check starts at the commit the ticket's last review from {base[0][:12]} "
                                         "read, when that review said fix first" + (f": {want[:12]}" if want else
                                         "; there is none, so ask for the whole range (sut review --full)"))
            changed, lines, diff, special = change_between(since, head)
            if not changed:
                raise HTTPException(400, f"nothing changed since {since[0][:12]}, the commit the last review read")
            kind, wpath = "fix-check", files.save(f"{tid}-whole.diff", whole[2] or b"(only modes or links changed)\n")
        dpath = files.save(f"{tid}-changes.diff", diff or b"(only modes or links changed; see code/)\n")
        # The second pass is told every fix first no ship has covered yet, whatever finished after it.
        # All of them, whole, in a file of the review's own: nothing is cut to fit a prompt.
        open_ = unresolved(c, tid)
        seen_heads = {(f["base"], f["head"], f["at"]) for f in open_}
        elsewhere = [f for f in unresolved_anywhere(c, base=base[0], head=head[0]) if (f["base"], f["head"], f["at"]) not in seen_heads]
        open_ = open_ + [f for f in elsewhere if f["head"] == head[0]]     # this very commit, rejected on another ticket
        context = [f for f in elsewhere if f["head"] != head[0]]           # another commit from this base, still in hand
        earlier = "\n\n".join(f"## Review of {f['base'][:12]}..{f['head'][:12]}"
                              + (f" (on {f['ticket_id']})" if f.get("ticket_id") and f["ticket_id"] != tid else "")
                              + f" said fix first" + (f" ({console_reason(f.get('why'))})" if console_reason(f.get("why")) else "")
                              + f"\n\n{f['findings']}"
                              for f in open_)
        if context:
            earlier += ("\n\n# For context only: another commit from this base, rejected on a ticket not yet closed\n\n"
                        "These are not findings on this change. Read them only to see whether this change repeats them.\n\n"
                        + "\n\n".join(f"## {f['ticket_id']}: {f['base'][:12]}..{f['head'][:12]}"
                                        + (f" ({console_reason(f.get('why'))})" if console_reason(f.get("why")) else "")
                                        + f"\n\n{f['findings']}" for f in context))
        last = {"verdict": "fix first", "findings": earlier} if open_ else None
        second = bool(open_)
        epath = files.save(f"{tid}-earlier-findings.md", earlier.encode("utf-8")) if (open_ or context) else None
        asker = profiles.all_profiles().get(who)
        # Whatever the caller says, a tool that did work on this ticket is not "another tool" for its review. With no
        # runs on record, an agent that asks is taken to have written it with its own tool, whatever it names.
        worked, worked_models = ticket_work(c, tid)
        if asker and not d.get("author_cli"):
            d["author_cli"], d["author_model"] = asker.cli, asker.model
        unrecorded = not worked
        if not worked:                  # no runs to go by: the tool named and the asking agent's own may each have written it
            worked = possible_authors(str(d.get("author_cli") or ""), asker.cli if asker else "")
            if not worked:
                raise HTTPException(400, "who wrote this change is not known: the ticket has no runs, and the caller is "
                                         "not an agent; say which tool wrote it (sut review --author-cli)")
        # The tier is the whole change's: a fix-check of a hard change is still read at tier 3. Only a fix-check is
        # read as one; the full review at the end is read at the tier of a first pass.
        check = kind == "fix-check"
        tier, tier_why = routing.tier_for("codereview", lines=whole[1], special=whole[3], paths=whole[0], second_pass=check)
        pick = unrecorded_label(choose_reviewer(str(d.get("author_cli") or ""), str(d.get("author_model") or ""), worked,
                                                worked_models, tier=tier, raise_by=1 if check else 0, ticket=tid), unrecorded)
        small = review_is_small(lines, special, tier, changed)
        moved = sorted(head[2][p][1].hex() for p in changed if p in head[2] and head[2][p][0] == b"160000")
        review = {"ticket": tid, "archive": str(head[1]), "base_archive": str((since or base)[1]), "changed": changed,
                  "kind": kind, "since": since[0] if since else "", "whole_diff": str(wpath or ""),
                  "diff": str(dpath), "worked": worked, "unrecorded": unrecorded, "submodules": moved,
                  "tier": tier, "tier_why": tier_why,
                  "author_cli": str(d.get("author_cli") or ""), "author_model": str(d.get("author_model") or ""),
                  "head": head[0], "base": base[0], "lines": lines, "small": small, "pass": 2 if second else 1,
                  "before": (earlier[:6000] if epath else ""), "before_file": str(epath or ""), "id": str(rid)}
        # asked from inside the asking agent's own run: the console goes on from the verdict (go_on_from_review)
        asked_in = str(d.get("job") or "")
        if asked_in and c.execute("select 1 from jobs where id::text = %s and agent = %s and state = 'claimed'", (asked_in, who)).fetchone():
            review |= {"asked_in": asked_in, "repo": " ".join(str(d.get("repo") or "").split())[:300]}
        waits = "wait" in pick
        payload = {"review": review, **({} if waits else {"cli": pick["cli"], **({"model": pick["model"]} if pick["model"] else {})})}
        store.enqueue_job(c, who, "codereview", agent=agent.name, ticket=tid, runner=agent.runner or None, payload=payload,
                          job_id=rid, not_before=dt.datetime.fromtimestamp(pick["wait"], dt.timezone.utc) if waits else None)
        c.execute("insert into code_reviews (id, ticket_id, pass, state, tool, model, how, why, head, base, lines, "
                  "requested_by, kind, since) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                  (rid, tid, review["pass"], "waiting" if waits else "running", pick.get("cli", ""), pick.get("model", ""),
                   pick.get("how", ""), pick["why"][:300], head[0], base[0], lines, who, kind, review["since"]))
        if waits:
            store.append(c, S.console, tid, "ticket.note", {"text": f"Review waiting for a limit until about "
                         f"{when_words(dt.datetime.fromtimestamp(pick['wait'], dt.timezone.utc))}: {pick['why']}."})
    return {"id": str(rid), "pass": review["pass"], "small": small, "lines": lines, "changed": len(changed),
            "kind": kind, "since": review["since"],
            **({"wait": pick["wait"], "why": pick["why"]} if waits else {"cli": pick["cli"], "model": pick["model"], "how": pick["how"]})}


@app.get("/api/reviews/since")
def api_review_since(ticket: str = "", base: str = "", ctx=Depends(signed)):
    """The commit `sut review` starts a fix-check from on this ticket and base; "" when the next pass reads the whole
    range. The console checks it again when the review is asked for."""
    with S.pool.connection() as c:
        return {"since": fix_check_since(c, ticket, base.lower())}


@app.post("/api/reviews/{rid}/choose")
def api_review_choose(rid: uuid.UUID, ctx=Depends(signed)):
    """A review that waited for a limit asks again, when its time comes, who can do it now."""
    who = runner_only(ctx[0])
    d = ctx[1] or {}
    with S.pool.connection() as c:
        if not jobrun.holds(c, rid, who, "codereview"):
            raise HTTPException(409, "this runner does not hold that review now")
    with S.pool.connection() as c:
        row = c.execute("select ticket_id from code_reviews where id = %s", (rid,)).fetchone()
        worked, worked_models = ticket_work(c, row["ticket_id"]) if row else ([], [])
        got = c.execute("select payload->'review' as r from jobs where id = %s", (rid,)).fetchone()
        kept = (got or {}).get("r") or {}
        if not worked:                  # as decided when it was asked: the possible authors kept with the job
            worked = [str(t) for t in (kept.get("worked") or [])]
    pick = unrecorded_label(choose_reviewer(str(d.get("author_cli") or ""), str(d.get("author_model") or ""), worked,
                                            worked_models, tier=int(kept.get("tier") or 2),
                                            # a fix-check is read as one; the full review at the end as a first pass,
                                            # whatever its pass number (a review asked before 0.9.87 has no kind)
                                            raise_by=1 if kept.get("kind") == "fix-check" or (
                                                not kept.get("kind") and int(kept.get("pass") or 1) > 1) else 0,
                                            ticket=str((row or {}).get("ticket_id") or "")), bool(kept.get("unrecorded")))
    with S.pool.connection() as c:
        if "wait" not in pick:
            c.execute("update code_reviews set state = 'running', tool = %s, model = %s, how = %s, why = %s "
                      "where id = %s and state in ('waiting', 'running')",
                      (pick["cli"], pick["model"], pick["how"], pick["why"][:300], rid))
    return pick


@app.post("/api/reviews/{rid}/wait")
def api_review_wait(rid: uuid.UUID, ctx=Depends(signed)):
    """The runner holding a review found every reviewer near its limit: the review waits, as a review."""
    who, d = runner_only(ctx[0]), ctx[1] or {}
    try:
        asked = float(d.get("until") or 0)
    except (TypeError, ValueError):
        asked = 0.0
    if asked != asked or asked in (float("inf"), float("-inf")):      # nan or infinite: not a time
        asked = 0.0
    until = dt.datetime.fromtimestamp(min(max(asked, time.time() + 300), time.time() + 8 * 86400), dt.timezone.utc)
    with S.pool.connection() as c:
        j = jobrun.put_back(c, rid, who, at=until, kind="codereview")
        if not j:
            raise HTTPException(409, "this runner does not hold that review now")
        c.execute("update code_reviews set state = 'waiting', why = %s where id = %s", (str(d.get("why") or "")[:300], rid))
    return {"ok": True}


REVIEW_MOST_CHARS = 1_000_000         # what the record keeps of a review's answer, whole (migration 0027)


@app.post("/api/reviews/{rid}/result")
def api_review_result(rid: uuid.UUID, ctx=Depends(signed)):
    """The runner reports what a review said. The verdict line goes on the ticket."""
    who = runner_only(ctx[0])
    d = ctx[1] or {}
    text = str(d.get("text") or "")
    if len(text) > REVIEW_MOST_CHARS and not d.get("failed"):
        # Never cut: a finding past the cut would not be in the next pass's earlier findings, and so never checked.
        d = {"failed": f"the review's answer is {len(text):,} characters, more than the record keeps "
                       f"({REVIEW_MOST_CHARS:,}); ask for it again in smaller ranges"}
    judged = review.judge(text)
    verdict, note = judged["verdict"], judged["note"]
    with S.pool.connection() as c:
        job = c.execute("select payload->'review'->'submodules' as subs from jobs where id = %s", (rid,)).fetchone()
        unread = [x for x in ((job or {}).get("subs") or []) if not accepted_commit(c, x)]
    if verdict == "ship" and unread:            # what a submodule moved to was not in this review: not a ship
        verdict, note = "fix first", ("a submodule moved to a commit no review accepted (" + ", ".join(x[:12] for x in unread)
                                      + "); review it where it lives first")
    with S.pool.connection() as c:
        if not jobrun.holds(c, rid, who, "codereview"):
            raise HTTPException(409, "this runner does not hold that review now")
        if d.get("failed"):
            r = c.execute("update code_reviews set state = 'failed', why = %s, done_at = now() where id = %s and state in "
                          "('waiting', 'running') returning ticket_id", (str(d["failed"])[:300], rid)).fetchone()
            if r:
                store.append(c, S.console, r["ticket_id"], "ticket.note", {"text": f"The review did not finish: {str(d['failed'])[:300]}. "
                             "Ask for it again with sut review."})
            # a runner that sent an answer and is told it failed ends the job as failed, never as a verdict
            return {"ok": bool(r), **({"failed": str(d["failed"])[:300]} if "text" in (ctx[1] or {}) else {})}
        r = c.execute("update code_reviews set state = 'done', verdict = %s, findings = %s, tokens = %s, done_at = now(), "
                      "why = case when %s <> '' then why || case when why = '' then '' else '; ' end || %s else why end "
                      "where id = %s and state = 'running' returning *",
                      (verdict, text, int(d.get("tokens") or 0), note, note[:200], rid)).fetchone()
        if not r:
            raise HTTPException(409, "that review is not running")
        _, line = ticket_reviews(c, r["ticket_id"])
        whole = str(d.get("text") or "")
        store.append(c, S.console, r["ticket_id"], "ticket.note", {"text": line + "\n\n" + whole[:20000] + (
            f"\n\n(The first 20,000 of {len(whole):,} characters; the whole answer is kept with the review, under the "
            "review line at the top of this ticket's page.)" if len(whole) > 20000 else "")})
        # What can wait is kept on a ticket beside this one, and the work moves on from the verdict (1.0.8).
        kept = keep_findings(c, r["ticket_id"], judged["wait"], f"Found by the review of {r['ticket_id']} at commit {r['head'][:12]}; none of it holds that work.")
        if kept:
            store.append(c, S.console, r["ticket_id"], "ticket.note", {
                "text": f"{len(judged['wait'])} of the review's findings can wait; they are kept on {kept}."})
        try:                                # the verdict stands whatever becomes of the next step
            with c.transaction():
                go_on_from_review(c, r["ticket_id"])
        except Exception as err:
            logs.warn(f"reviews: {r['ticket_id']}: its review's verdict could not be moved on: {err}")
    return {"ok": True, "line": line, "verdict": verdict}


# ---------------------------------------------------------------- after a review (1.0.8)
# docs/REVIEW.md, "What happens by itself". The owner closed seventeen finished releases by hand because a review had
# said "fix first" about things that could wait, and one agent's change lay for hours because its verdict came when
# nobody was there to read it. A verdict now moves the work on.

FIX, FIX_OTHER, ACCEPT, GO_BACK = "Fix it", "Fix it with another model", "Accept it as it is", "Go back to the previous version"
FIX_ASK = (
    "The review of your change on ticket {tid} ({title}) found what must be fixed. It read commit {head}, from {base}{repo}. "
    "Fix these, and nothing else:\n\n{must}\n\n"
    "For each: write a test that fails without the fix, then fix it. Run the project's tests, commit, and ask for the next "
    "review (sut review {tid} --repo ... --range {base}..HEAD), as the ticket's log says it was asked before. Then end: the "
    "verdict moves the work on by itself. Do not push or release anything for this.\n"
    "Findings marked \"can wait\" are kept on a ticket of their own; leave them.\n"
    "If a finding is wrong, or fixing it would change what the owner asked for, or you cannot settle it, do not work around it: "
    "run `sut stuck {tid} \"why, in plain words for a person who does not write code\"` and end.{words}")
AFTER_CHECK = (
    "The fixes on ticket {tid} ({title}) checked out: the review of what changed said ship for commit {head}. Ask for the full "
    "review of the whole change, which must say ship too: sut review {tid} --repo ... --range {base}..{head}{repo}. Then end.")
AFTER_SHIP = (
    "The review of ticket {tid} ({title}) says ship for commit {head}. Go on with the ticket's next step: {step}\n"
    "If that needs the owner's word (a release or a post he has not agreed to), put the question to him on the ticket in plain "
    "words, with choices. If nothing is left to do, close the ticket with the commit as evidence.")


def last_review(c: psycopg.Connection, tid: str) -> dict | None:
    """The ticket's review that finished last, with what its job was asked with ({asked_in, repo}) beside it."""
    return c.execute("select r.*, j.payload->'review' as ask from code_reviews r left join jobs j on j.id = r.id "
                     "where r.ticket_id = %s and r.state = 'done' order by coalesce(r.done_at, r.created_at) desc, "
                     "r.created_at desc limit 1", (tid,)).fetchone()


def keep_findings(c: psycopg.Connection, tid: str, items: list[dict], why: str) -> str:
    """Findings that do not hold the work are kept on one ticket beside it, which the agents hold; each once."""
    if not items:
        return ""
    t = c.execute("select title, lane from tickets where id = %s", (tid,)).fetchone()
    key = lambda s: re.sub(r"\W+", " ", s.lower())[:160].strip()
    lines = lambda xs: "\n\n".join(f"- {x['text']}" for x in xs)
    kept = c.execute("select id from tickets where fields->>'kept_from' = %s and status not in ('done', 'dropped') "
                     "order by id limit 1", (tid,)).fetchone()
    if kept:
        held = {key(x) for e in c.execute("select payload from events where ticket_id = %s", (kept["id"],))
                for x in re.split(r"\n\n- |^- ", str((e["payload"].get("fields") or {}).get("ask") or e["payload"].get("text") or ""), flags=re.M)}
        new = [x for x in items if key(x["text"]) not in held]
        if new:
            store.append(c, S.console, kept["id"], "ticket.note", {"text": f"{why}\n\n{lines(new)}"[:60000]})
        return kept["id"]
    new_id = store.next_ticket_id(c)
    title = str((t or {}).get("title") or tid)
    store.append(c, S.console, new_id, "ticket.created", {"fields": {
        "id": new_id, "title": f"Can wait, from the review of: {title}"[:140], "status": "open",
        "lane": str((t or {}).get("lane") or "general"), "asked": today_iso(), "source": f"the review of {tid}", "kept_from": tid,
        "ask": f"{why}\n\n{lines(items)}"[:60000],
        "done_means": "Each is fixed with a test, or struck out here with the reason.",
        "next_step": "Take these up with the next change that touches the same part.", "waiting_on": "", "due": "", "evidence": []}})
    return new_id


def live_here(head: str) -> bool:
    return bool(head) and (about.commit() or "").lower() == head.lower()


def version_before(head: str) -> str:
    """The commit of the version before the one this commit belongs to; "" when that cannot be said."""
    past = versions.history() if live_here(head) else []
    return past[1]["head"] if len(past) > 1 else ""


def ask_him_of_review(c: psycopg.Connection, tid: str, r: dict, why: str) -> None:
    """The one case that reaches him: the ticket is put in his hands with what is wrong in plain words and the choices
    as buttons. `why`: what the agents tried, as a sentence."""
    t = c.execute("select title, status, fields->>'next_step' as step, fields->>'step_before' as kept, fields from tickets where id = %s", (tid,)).fetchone()
    if not t or t["status"] not in ("open", "waiting-owner"):
        return
    asked = ""
    if t["status"] == "waiting-owner":
        # An agent's own question stood on his list first, and the review's card was not put there: he answered the
        # question and never saw that the review said fix first (1.3.3). The card takes its place and carries it.
        if review_card_stands(c, tid, t["fields"] or {}):
            return                          # (the card of a review is there already)
        by = c.execute("select writer from events where ticket_id = %s and payload->'set'->>'status' = 'waiting-owner' order by seq desc limit 1", (tid,)).fetchone()
        own = bool(by) and by["writer"] != S.console.name     # (the console's own sentence, "the work ended without saying", is no question of an agent)
        asked = " ".join(str(t["step"] or "").split())[:600] if own else ""
    # a card shown again after he chose to go back: the step now is the sentence his answer left, not the ticket's own,
    # and the one kept with the card before it stands (1.1.0)
    step = t["kept"] if t["kept"] and str(t["step"] or "").startswith(decisions.ANSWER_STEP) else t["step"]
    if t["status"] == "waiting-owner":      # the step kept before stands; else the agent's question, never the console's sentence
        step = t["kept"] or (t["step"] if asked else "")
    must = review.judge(r["findings"] or "")["must"]
    turned = console_reason(r.get("why"))
    listed = "\n".join(f"{i}. {review.first_sentence(f['text'])}" for i, f in enumerate(must[:6], 1)) or (
        f"The review itself found nothing that must be fixed, but {turned}." if turned else
        "The review did not say in a readable way what must be fixed; its text is in the record below.")
    live = live_here(r["head"])
    picks = [FIX, FIX_OTHER, ACCEPT] + ([GO_BACK] if version_before(r["head"]) else [])
    store.append(c, S.console, tid, "ticket.changed", {"set": {
        "status": "waiting-owner", "waiting_on": "owner", "choices": picks, "fix_card": str(r["id"]),
        "proposal": "", "later_until": "",      # what an agent put there before the card does not stand in front of it
        "step_before": step or "",         # the card takes the place of the ticket's next step; his choice puts it back
        "next_step": f"A review found what must be fixed, and {why.rstrip('.')}.\n\n{listed}\n\n"
                     + ("It is already running." if live else "It is not released yet.")
                     + f" “{ACCEPT}” keeps these on a ticket and " + ("closes this one." if live else "lets the work go on.")
                     + (f"\n\nBefore the review an agent had asked you this, which still stands: {asked}" if asked else "")},
        "note": f"Put to the owner: {why}"})
    S.push.notify("Waiting on you", f"{tid} {t['title']}", f"/ticket/{tid}", tag=tid)


def queue_after_review(c: psycopg.Connection, tid: str, r: dict, agent: str, text: str, mark: dict, pick: dict | None = None) -> None:
    pr = profiles.all_profiles()[agent]
    store.enqueue_job(c, S.console.name, "call", agent=agent, ticket=tid, runner=pr.runner or None, payload={
        # no thread: what it did is a note on the ticket; his phone does not ring for work that asks nothing of him
        "instruction": text, "after_review": str(r["id"]), **mark,
        **({"cli": pick["cli"], **({"model": pick["model"]} if pick.get("model") else {})} if pick else {})})


def go_on_from_review(c: psycopg.Connection, tid: str, words: str = "", pick: dict | None = None, his: bool = False) -> str:
    """Move a ticket on from its last review's verdict. Called when a review has reported and when a job on the ticket
    has ended; does nothing while anything on the ticket still moves. Only for a review an agent asked for from inside
    its own run: one a person's session asked for by hand is that session's to act on, and a second writer on the same
    files would spoil both. Returns what was done: "", "fix", "full review", "go on" or "asked".
    (his: he chose it on the card; the tries begin again.)"""
    lock_ticket(c, tid)
    t = c.execute("select title, status, fields from tickets where id = %s", (tid,)).fetchone()
    r = last_review(c, tid)
    if not t or t["status"] not in ("open", "waiting-owner") or not r:
        return ""
    asked = str((r["ask"] or {}).get("asked_in") or "")
    if not asked and not his:
        return ""
    if c.execute("select 1 from code_reviews where ticket_id = %s and state in ('waiting', 'running')", (tid,)).fetchone() or \
            work_waiting(c, tid, running=True) or card_waiting(c, tid, pending=True):
        return ""
    if c.execute("select 1 from jobs where state in ('queued', 'claimed') and (id::text = %s or (ticket_id = %s and payload ? 'after_review')) "
                 "limit 1", (asked, tid)).fetchone():
        return ""                               # the run that asked goes on itself (it may be waiting for this very verdict),
                                                # and one a verdict started counts also while it is held for a limit
    if t["status"] == "waiting-owner" and (r["verdict"] != "fix first" or review_card_stands(c, tid, t["fields"] or {})):
        return ""               # in his hands: nothing but the card of a fix first is put there, and only once
    agent = r["requested_by"]
    if agent not in profiles.all_profiles():
        agent = next((p.name for p in profiles.all_profiles().values() if p.chief), "")
        if not agent:
            return ""
    repo = str((r["ask"] or {}).get("repo") or "")
    say = {"tid": tid, "title": t["title"], "head": r["head"], "base": r["base"], "repo": f", in `{repo}`" if repo else ""}
    if r["verdict"] != "fix first":
        if c.execute("select 1 from jobs where ticket_id = %s and payload->>'after_review' = %s", (tid, str(r["id"]))).fetchone():
            return ""                           # once for a verdict
        if r["kind"] == "fix-check":
            queue_after_review(c, tid, r, agent, AFTER_CHECK.format(**say), {})
            return "full review"
        queue_after_review(c, tid, r, agent, AFTER_SHIP.format(**say, step=str(t["fields"].get("next_step") or "(none is written)")), {})
        return "go on"
    if accepted_by_him(c, tid, r["head"]):
        return ""
    # counted from his last choice on a card, read from his own signed event: a field on the ticket can be set by an
    # agent, which could so keep him from ever being asked (a review found it before it shipped)
    tried = c.execute("select count(*) as n from jobs where ticket_id = %(t)s and created_by = %(c)s and payload ? 'fix' and created_at >= "
                      "coalesce((select max(recorded_at) from events where ticket_id = %(t)s and writer = %(o)s and "
                      "payload->'set' ? 'fix_from'), '-infinity')",     # (>=: the job his tap starts is made in the same instant)
                      {"t": tid, "c": S.console.name, "o": S.owner.name}).fetchone()["n"]
    most = max(0, int(settings.get("fix_tries") or 0))
    stuck = c.execute("select payload->>'why' as why from events where ticket_id = %s and writer = %s and kind = 'ticket.note' "
                      "and payload->>'stuck' = %s and seq > coalesce((select max(seq) from events where ticket_id = %s and writer = %s "
                      "and payload->'set' ? 'fix_from'), 0) order by seq desc limit 1",      # spent once he has chosen
                      (tid, S.console.name, str(r["id"]), tid, S.owner.name)).fetchone()
    if stuck and not his:
        ask_him_of_review(c, tid, r, stuck["why"])
        return "asked"
    if not his and left_by_him(c, tid, r["head"]):
        return ""               # (after the agent's word: one that cannot switch back says so, and he gets the choices again)
    if t["status"] == "waiting-owner":
        # In his hands already, with a question that is not this review's card: no agent goes on with a fix while he
        # holds the ticket, so what the review said is put before him, with the question (1.3.3). Until then he
        # answered the question and never saw the verdict. Not for what he has settled himself (above).
        ask_him_of_review(c, tid, r, "the ticket was in your hands with another question when the review came")
        return "asked"
    if not his and tried >= most:
        bad = c.execute("select result->>'error' as e from jobs where ticket_id = %s and payload ? 'fix' and state = 'failed' "
                        "order by created_at desc limit 1", (tid,)).fetchone()
        ask_him_of_review(c, tid, r, ("The agents do not try by themselves in this installation" if not most else
                                      f"{tried} {'try' if tried == 1 else 'tries'} by the agents did not settle it"
                                      + (f" (the last one did not finish: {' '.join(str(bad['e'] or '').split())[:160]})" if bad else "")))
        return "asked"
    j = review.judge(r["findings"] or "")
    turned = console_reason(r.get("why"))
    must = "\n\n".join(f"{i}. {f['text']}" for i, f in enumerate(j["must"], 1)) or (
        (f"The verdict is fix first because {turned}.\n\n" if turned else "") + "The review's own text:\n\n" + (r["findings"] or "")[:20000])
    queue_after_review(c, tid, r, agent, FIX_ASK.format(**say, must=must[:40000], words=f"\n\nThe owner adds: {words}" if words else ""),
                       {"fix": tried + 1, **({"other_model": True} if pick else {})}, pick)
    return "fix"


def accepted_by_him(c: psycopg.Connection, tid: str, head: str) -> bool:
    """He said of this very commit's review that it is accepted as it is. Read from his own signed event: the field on
    the ticket alone proves nothing, since an agent can set a field."""
    return bool(head) and bool(c.execute("select 1 from events where ticket_id = %s and writer = %s and kind = 'ticket.changed' "
                                         "and payload->'set'->>'fix_accepted' = %s limit 1", (tid, S.owner.name, head)).fetchone())


def left_by_him(c: psycopg.Connection, tid: str, head: str) -> bool:
    """His last choice on a card was to go back from this very commit: nobody is sent to fix it, until he chooses
    otherwise. Read from his own signed event, as above."""
    r = c.execute("select payload->'set'->>'fix_left' as left from events where ticket_id = %s and writer = %s and kind = 'ticket.changed' "
                  "and payload->'set' ? 'fix_from' order by seq desc limit 1", (tid, S.owner.name)).fetchone()
    return bool(head) and bool(r) and r["left"] == head


def review_card_stands(c: psycopg.Connection, tid: str, fields: dict) -> bool:
    """The ticket waits on him with the card of its last review, which the console itself put there: the newest change
    of the card is the console's own. An older one proves nothing (1.1.0: an agent could put back the fields of a card
    that had been answered, and his tap on it would have counted). No agent can write the card, or change what he is
    asked while it stands: api_event refuses it."""
    card = str(fields.get("fix_card") or "")
    e = c.execute("select writer, payload->'set'->>'fix_card' as card from events where ticket_id = %s "
                  "and payload->'set' ? 'fix_card' order by seq desc limit 1", (tid,)).fetchone()
    return bool(card) and bool(e) and e["writer"] == S.console.name and e["card"] == card


def review_choice(c: psycopg.Connection, tid: str, choice: str, words: str, sub: str, seen: int | None) -> dict:
    """His tap on the card of a review (ask_him_of_review). {seq, said}."""
    t = c.execute("select fields from tickets where id = %s", (tid,)).fetchone()
    r = last_review(c, tid)
    if not r or str(r["id"]) != str(t["fields"].get("fix_card") or "") or not review_card_stands(c, tid, t["fields"]):
        raise HTTPException(409, f"Another review of {tid} has ended since. Reload the page.")
    text = choice + ("\n\n" + words if words else "")
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    # what the ticket was to do next stands again: a ship that comes later starts that step, not "act on his answer"
    step = {"next_step": str(t["fields"]["step_before"])} if str(t["fields"].get("step_before") or "").strip() else {}
    if choice == ACCEPT:
        kept = keep_findings(c, tid, review.judge(r["findings"] or "")["must"], f"The owner accepted {tid} as it is, with these findings of its review open.")
        tail = f" What the review found is kept on {kept}." if kept else ""
        if live_here(r["head"]):
            e = owner_decision(c, tid, "done", text, sub, seen=seen, also={"fix_accepted": r["head"], "fix_card": "", "choices": "", "step_before": ""})
            return {"seq": e["seq"], "said": "Accepted and closed." + tail}
        e = owner_decision(c, tid, "answer", text, sub, seen=seen, also={"fix_accepted": r["head"], "fix_card": "", "step_before": "", **step})
        sent = answer_starts_work(c, tid, e["seq"], f"I accept the review's findings on commit {r['head']} as they are."
                                  f"{tail} Go on with the ticket.\n\n{words}".strip(), go=True)
        return {"seq": e["seq"], **sent, "said": "Accepted; the work goes on." + tail}
    e = owner_decision(c, tid, "answer", text, sub, seen=seen, also={
        "fix_card": "", "fix_from": now,
        # going back keeps the ticket's own step with the ticket, for the card that comes if the switch cannot be done
        **({"fix_left": r["head"], "step_before": str(t["fields"].get("step_before") or "")} if choice == GO_BACK else {"step_before": "", **step})})
    if choice == GO_BACK:
        to = version_before(r["head"])
        sent = answer_starts_work(c, tid, e["seq"], f"Go back to the previous version, commit {to}: switch every machine to it with the "
                                  "release's own scripts, verify what each then reports, and say here what is undone by it. If a "
                                  f"database change stands in the way, stop and tell me.\n\n{words}".strip(), go=True)
        return {"seq": e["seq"], **sent, "said": "Sent: the agents go back to the previous version. Switching still asks you."}
    pick = None
    if choice == FIX_OTHER:
        worked, models = ticket_work(c, tid)
        asker = profiles.all_profiles().get(r["requested_by"])
        mine = worked or ([asker.cli] if asker else ["claude"])
        pick = choose_reviewer(mine[0], "", mine, models, tier=3, ticket=tid)
        if "wait" in pick:
            raise HTTPException(409, f"No other model can take it now: {pick['why']}. Nothing was changed; choose “{FIX}”, or try again later.")
    done = go_on_from_review(c, tid, words, pick, his=True)
    who = r["requested_by"] if r["requested_by"] in profiles.all_profiles() else "the chief"
    return {"seq": e["seq"], "sent_to": who, "said": (f"Sent to {who}" + (f", with {tool_words(pick['cli'], pick.get('model', ''))}" if pick else "") + ". You hear of it when it is settled.")
            if done == "fix" else f"Recorded. Work on {tid} is already under way."}


@app.post("/api/reviews/stuck")
def api_review_stuck(ctx=Depends(signed)):
    """An agent cannot settle what its review said must be fixed, or disagrees: the owner gets the card with the choices.
    It can only ask: nothing is closed, accepted or released by it."""
    who, d = ctx
    tid, why = str(d.get("ticket") or ""), " ".join(str(d.get("why") or "").split())
    if len(why) < 10:
        raise HTTPException(400, "say why, in plain words: the owner reads it")
    with S.pool.connection() as c:
        lock_ticket(c, tid)
        r = last_review(c, tid)
        if not r or r["verdict"] != "fix first":
            raise HTTPException(400, f"the last review of {tid} did not say fix first; a question of another kind is put on the ticket itself")
        if c.execute("select 1 from code_reviews where ticket_id = %s and state in ('waiting', 'running')", (tid,)).fetchone():
            raise HTTPException(409, f"a review of {tid} is waiting or running; wait for what it says")
        t = c.execute("select status, fields from tickets where id = %s", (tid,)).fetchone()
        # (in his hands with a question of another kind, the word is still taken: the card of the review then stands there)
        if t["status"] != "open" and not (t["status"] == "waiting-owner" and not review_card_stands(c, tid, t["fields"] or {})):
            raise HTTPException(409, f"{tid} is {t['status']}, not in the agents' hands")
        chief = getattr(profiles.all_profiles().get(who), "chief", False)
        if who != r["requested_by"] and not chief and not c.execute(
                "select 1 from jobs where ticket_id = %s and agent = %s and payload ? 'fix' limit 1", (tid, who)).fetchone():
            raise HTTPException(403, f"only who asked for the review of {tid}, or was given its fixes, says this")
        said = f"{who} says: {why[:600]}"
        # While a run on it is going (the caller's own, for one) the owner is not asked yet: what he chose would act on
        # files that are still being changed. The word is kept, and his card comes when that run has ended.
        # (any job on it, also one no runner has taken for a while: a switch he chose must not start after his next choice)
        going = work_waiting(c, tid, running=True) or c.execute(
            "select 1 from jobs where ticket_id = %s and state in ('queued', 'claimed') and kind = 'call' limit 1", (tid,)).fetchone()
        if going:
            store.append(c, S.console, tid, "ticket.note", {"text": f"{said} The owner is asked when this run has ended.", "stuck": str(r["id"]), "why": said})
            return {"ok": True, "later": True}
        ask_him_of_review(c, tid, r, said)
    return {"ok": True}


def queue_routine(pr, jid: uuid.UUID, payload: dict) -> bool:
    """Queue one run of a routine for its agent. False if that run was already queued."""
    with S.pool.connection() as c:
        n = c.execute("insert into jobs (id, kind, agent, runner, payload, created_by) values (%s, 'routine', %s, %s, %s, %s) "
                      "on conflict (id) do nothing", (jid, pr.name, pr.runner or None, Jsonb(payload), S.console.name)).rowcount
    return n == 1


def schedule_words(schedule: str) -> str:
    """A five-field schedule said the way a person would: the times of day, and the days if not all."""
    mi, ho, dom, mon, dow = routines.parse_schedule(schedule)
    times = sorted((h, m) for h in ho for m in mi)
    if len(times) <= 6:
        when = "at " + ", ".join(f"{h:02d}:{m:02d}" for h, m in times)
    elif len(mi) == 1:
        when = f"every hour at :{min(mi):02d}, from {min(ho):02d}:{min(mi):02d} to {max(ho):02d}:{min(mi):02d}"
    else:
        when = f"{len(times)} times a day, from {times[0][0]:02d}:{times[0][1]:02d} to {times[-1][0]:02d}:{times[-1][1]:02d}"
    names = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    days = "every day" if len(dow) >= 7 else "on " + ", ".join(names[d % 7] for d in sorted(dow))
    if len(dom) < 31:
        days = "on day " + ", ".join(str(d) for d in sorted(dom)) + " of the month" + ("" if len(dow) >= 7 else " and " + days)
    if len(mon) < 12:
        days += ", in month " + ", ".join(str(m) for m in sorted(mon))
    return f"{when}, {days}"


def routine_rows(c, only: str = "") -> tuple[list[dict], dict]:
    """Every routine that can be read, as the Routines page shows it: what it is, how it runs
    (script, script then model, model every time), on which tool and model, and what it last did."""
    good, bad = routines.all_routines()
    faces = profiles.all_profiles()
    start = dt.datetime.now(routines.zone()).replace(hour=0, minute=0, second=0, microsecond=0)
    last = {r["name"]: r for r in c.execute(
        "select distinct on (payload->>'routine') payload->>'routine' as name, state, created_at, result->>'error' as error "
        "from jobs where kind = 'routine' order by payload->>'routine', created_at desc")}
    today = {r["name"]: r for r in c.execute(
        "select j.payload->>'routine' as name, count(distinct j.id) as jobs, count(r.id) as runs from jobs j "
        "left join runs r on r.job_id = j.id where j.kind = 'routine' and j.created_at >= %s group by 1", (start,))}
    ran = {r["name"]: r for r in c.execute(
        "select distinct on (j.payload->>'routine') j.payload->>'routine' as name, r.cli, r.model from runs r "
        "join jobs j on j.id = r.job_id where j.kind = 'routine' order by j.payload->>'routine', (r.model is null), r.started_at desc")}
    rows = []
    for r in good.values():
        if only and r.agent != only:
            continue
        pr = faces.get(r.agent)
        cli = (pr.cli if pr else "") or "claude"
        if r.script and not r.instruction:
            how, model = "a script only; no model is started", "none"
        else:
            seen = (ran.get(r.name) or {}).get("model") or ""
            cli = ((ran.get(r.name) or {}).get("cli") or cli) if seen else cli     # the tool that ran that model
            said = routing.own_model(cli, pr.model) if pr else ""
            model = (f"{cli}, {seen} in its last run" if seen else f"{cli}, {said} by the agent's profile (no run has recorded one yet)" if said
                     else f"{cli}, the model the work calls for (no run has recorded which yet)")
            how = ("a script first; a model is started only when the script finds something" if r.script
                   else "a model every time it comes due")
        rows.append({"name": r.name, "agent": r.agent, "enabled": r.enabled, "schedule": r.schedule, "when": schedule_words(r.schedule),
                     "most": routines.runs_a_day(r.schedule), "how": how, "model": model, "script": r.script, "cap": r.max_model_runs_a_day,
                     "last_state": (last.get(r.name) or {}).get("state", ""), "last_at": (last.get(r.name) or {}).get("created_at"),
                     "last_error": (last.get(r.name) or {}).get("error") or "",
                     "today": (today.get(r.name) or {}).get("jobs", 0), "model_today": (today.get(r.name) or {}).get("runs", 0)})
    return sorted(rows, key=lambda x: (x["agent"], x["name"])), bad


def setting_texts() -> dict[str, str]:
    """What each setting does, from the table in docs/SETTINGS.md: the one place it is written."""
    out = {}
    doc = Path(__file__).resolve().parent.parent / "docs" / "SETTINGS.md"
    try:
        for line in doc.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\| `([a-z_]+)` \| `[^|]*` \| (.*?) \|(?: [^|]* \|)?\s*$", line)
            if m and m.group(1) not in out:
                out[m.group(1)] = re.sub(r"`([^`]*)`", r"\1", m.group(2))
    except OSError:
        pass
    return out


# Settings in sections, each a group of rows: a plain label, its key in small print, the control.
# (key, label, control, choices or unit). A key not listed here still shows, under "Other".
SETTING_ROWS = {
    "server_name": ("What the console calls the server", "text", ""),
    "source_url": ("Where the Source link at the foot of a page leads", "text", ""),
    "parallel": ("Jobs a machine works on at once", "number", ""),
    "per_agent": ("Jobs one agent works on at once", "number", ""),
    "job_timeout_seconds": ("Stop a job that runs longer than (none: never stop it)", "number", "seconds"),
    "long_job_minutes": ("Tell me when a job has run for (none: never)", "number", "minutes"),
    "stale_job_minutes": ("Take a running job's machine for quiet after", "number", "minutes"),
    "runner_quiet_seconds": ("Tell me when a runner with work waiting has been quiet for", "number", "seconds"),
    "background_tell_after": ("Tell me when the console's own background work has failed this many times in a row (none: never)", "number", "times"),
    "poll_seconds": ("An idle runner looks for work every", "number", "seconds"),
    "helper_tool": ("Tool for Sutradhar's own small jobs (splitting a message, choosing a folder)", "text", ""),
    "reviewer_agent": ("Agent that reads what goes out to other people before you are asked", "agent", ""),
    "blocked_sites": ("Sites nothing a runner starts may open", "text", ""),
    "refuse_browser_name": ("Refuse a fetch that gives a browser's name as its own", "choice", ("yes", "no")),
    "questions_answer_first": ("A message of yours with a question mark is answered, not acted on", "choice", ("yes", "no")),
    "answer_starts_work": ("Your answer on a ticket is sent to an agent who acts on it", "choice", ("yes", "no")),
    "limit_moves_work": ("When a model reaches its limit, go on with another by itself", "choice", ("no", "model", "any")),
    "handoff_wakes_chief": ("What one agent asks of another comes back to the one that asked when it ends", "choice", ("yes", "no")),
    "called_work_waits_minutes": ("A ticket left open by work an agent called waits for that agent for (none: comes to me at once)",
                                  "number", "minutes"),
    "ended_work_to_chief": ("Work that ends without saying whether it is finished goes to the chief first, and to me only when the decision is mine",
                            "choice", ("yes", "no")),
    "stuck_after_days": ("Work an agent holds is called stuck when nothing has moved for", "number", "days"),
    "later_days": ("\"Later\" on something that waits on me takes it off my list for", "number", "days"),
    "tool_area": ("The area of Sutradhar's own work, shown last under Finished", "text", ""),
    "model_never": ("Models never to use", "text", ""),
    "fast_when": ("The faster, dearer speed", "choice", ("never", "live")),
    "maker_by_need": ("Move work to another maker's tool when the work needs what the agent's own lacks", "choice",
                      ("inputs", "strengths", "never")),
    "makers_on": ("Tools work may be moved to that way (all, or names with commas)", "text", ""),
    "model_catalog_every": ("Check the model catalog against the makers' own pages every", "number", "days"),
    "probe_tools": ("Test a tool that is out, to know when it can run again", "choice", ("yes", "no")),
    "probe_minutes": ("Minutes between those tests (the last repeats)", "text", ""),
    "tools_look_hours": ("Ask each tool about its sign-in, usage and version every (none: only when I open Tools)", "number", "hours"),
    "signin_notice_days": ("Tell me before a tool's sign-in ends, by (none: never)", "number", "days"),
    "window_wait_at": ("Work you are not waiting on waits for a usage window to reset once it is this full (0: never)",
                       "number", "percent"),
    "copy_transcripts": ("Copy this machine's session transcripts to the server", "choice", ("all", "none", "ask")),
    "second_look": ("A model reads a stopped command once more, and only what would really change something comes to me", "choice", ("yes", "no")),
    "read_words": ("What I write on a request is read: a change to it holds the command back, and a rule is read back to me", "choice", ("yes", "no")),
    "named_acts": ("After my yes to a job, a changed command of it runs when two models agree it is one of the acts I approved", "choice", ("yes", "no")),
    "live_runs": ("What I write reaches the work that is going on, while it works (Claude on this machine)", "choice", ("yes", "no")),
    "files_from": ("When I ask this machine for a file from a file's page, it sends one from", "choice", ("work", "home", "never")),
    "review_with": ("Who reviews a release", "choice", ("auto", "claude", "codex", "grok")),
    "review_small_lines": ("A change smaller than this gets one question, unless it is a hard change", "number", "lines"),
    "code_reviewer": ("The agent a review runs under", "agent", ""),
    "fix_tries": ("Tries the agents get at what a review says must be fixed, before I am asked (none: at once)", "number", "tries"),
}
CHOICE_LABELS = {"auto": "Sutradhar picks (another tool if one is free)", "claude": "Claude", "codex": "Codex", "grok": "Grok",
                 "all": "Copy all of them", "none": "Copy none", "model": "Yes, another model of the same subscription",
                 "any": "Yes, and another tool when the whole subscription is out", "ask": "Ask first",
                 "work": "Its home folder and the folders work lives in", "home": "Its home folder only"}
SETTING_SECTIONS = (
    ("general", "General", (("Names and links", ("server_name", "source_url")),)),
    ("machines", "Machines", (("Work at once", ("parallel", "per_agent")),
                              ("When something hangs", ("job_timeout_seconds", "long_job_minutes", "stale_job_minutes", "runner_quiet_seconds",
                                                        "background_tell_after")),
                              ("Checking for work", ("poll_seconds",)))),
    ("tools", "Tools", (("Sutradhar's own work", ("helper_tool", "reviewer_agent")),
                        ("Your questions and answers", ("questions_answer_first", "answer_starts_work", "handoff_wakes_chief",
                                                        "called_work_waits_minutes", "ended_work_to_chief", "stuck_after_days", "later_days", "tool_area")),
                        ("Which model does the work", ("model_never", "fast_when", "maker_by_need", "makers_on",
                                                       "model_catalog_every", "window_wait_at")),
                        ("Whether a tool can run now", ("limit_moves_work", "probe_tools", "probe_minutes")),
                        ("The Tools page", ("tools_look_hours", "signin_notice_days")))),
    ("permissions", "Permissions", (("What I am asked", ("second_look", "named_acts", "read_words")),
                                    ("What runners may reach", ("blocked_sites", "refuse_browser_name")),
                                    ("Session transcripts", ("copy_transcripts",)),
                                    ("Writing to work that is going on", ("live_runs",)), ("Files on another machine", ("files_from",)))),
    ("review", "Review", (("A release is read by a second model before it ships", ("review_with", "review_small_lines", "code_reviewer", "fix_tries")),)),
)


def review_pick_words() -> str:
    """What `auto` would pick right now, for a change written with claude: one sentence for Settings."""
    try:
        p = choose_reviewer("claude", "")
    except (psycopg.Error, OSError):
        return ""
    if "wait" in p:
        return f"Now: every choice is at or near its limit; a review would wait until about {when_words(dt.datetime.fromtimestamp(p['wait'], dt.timezone.utc))}."
    return f"Now, for a change written with Claude: {tool_words(p['cli'], p['model'])} ({p['how']})."


NONE_IS_ZERO = settings.NONE_IS_ZERO        # where "none" (kept as 0) means no limit, or never
NONE_WORDS = ("none", "never", "no limit", "0")
TIME_UNITS = {"seconds": (("seconds", 1), ("minutes", 60), ("hours", 3600)), "minutes": (("minutes", 1), ("hours", 60))}
# The settings a runner reads for itself (settings.get with its name, or an accessor that takes one). Only these are
# offered on a runner's view: a value for a runner of anything else would be kept and never read.
RUNNER_KEYS = ("parallel", "job_timeout_seconds", "poll_seconds", "blocked_sites", "refuse_browser_name", "helper_tool",
               "copy_transcripts", "probe_tools", "window_wait_at", "files_from", "live_runs")


def label_of(key: str) -> str:
    """A setting as the page names it, never its key."""
    return (SETTING_ROWS.get(key) or (str(key).replace("_", " ").capitalize(),))[0]


def short_runner(name: str) -> str:
    """A runner as he calls the machine: `runner-home` is home."""
    return str(name or "").removeprefix("runner-")


def in_units(key: str, value) -> tuple[str, str]:
    """A length of time as a number and the largest unit it is a whole number of: 1800 seconds is (30, minutes)."""
    unit = (SETTING_ROWS.get(key) or ("", "", ""))[2]
    if unit not in TIME_UNITS or value in (None, ""):
        return ("" if value is None else str(value)), unit
    try:
        v = float(value)
    except (TypeError, ValueError, OverflowError):
        return str(value), unit
    if v != v or v in (float("inf"), float("-inf")) or v > 10 ** 12:
        return str(value), unit
    name, size = next(((n, s) for n, s in reversed(TIME_UNITS[unit]) if v >= s and v % s == 0), TIME_UNITS[unit][0])
    n = v / size
    return (str(int(n)) if n == int(n) else f"{n:g}"), name


DURATION = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?)\s*$", re.I)
UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600}
YEAR_SECONDS = 366 * 24 * 3600


def parse_duration(text: str, base: str) -> str:
    """ "45 minutes", "2 hours", "90 s" as a number in the setting's own unit. A number with no unit is refused:
    which unit he meant cannot be guessed."""
    from decimal import Decimal
    m = DURATION.match(text or "")
    if not m:
        raise ValueError("a length of time with its unit, as in 45 minutes, 2 hours or 30 seconds")
    from decimal import InvalidOperation
    if len(m.group(1)) > 24:                # longer than any length of time: refused in words, never a 500
        raise ValueError("a length of time of a sensible size, as in 45 minutes, 2 hours or 30 seconds")
    try:
        seconds = Decimal(m.group(1)) * UNIT_SECONDS[m.group(2)[0].lower()]
        if seconds > YEAR_SECONDS:          # past a year no wait means anything, and the database cannot always hold it
            raise ValueError("a length of time of a year or less, as in 45 minutes, 2 hours or 30 seconds")
        n = seconds / dict(TIME_UNITS[base]).get(base, 1) if base == "seconds" else seconds / 60
        if base == "minutes" and n != n.to_integral_value():
            raise ValueError(f"whole minutes: {' '.join(text.split())} is about {n.quantize(Decimal('0.01')).normalize():f} minutes; "
                             "type 1 minute or more, as in 2 minutes or 1 hour")
        return str(int(n)) if n == n.to_integral_value() else str(n.normalize())
    except InvalidOperation:                # a number too long to work with: refused in words, never a 500
        raise ValueError("a length of time of a sensible size, as in 45 minutes, 2 hours or 30 seconds") from None


def value_words(key: str, value) -> str:
    """A value as he would say it: "30 minutes", "Yes", "Sutradhar picks"."""
    if value is None or value == "":
        return "nothing"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    label, control, extra = SETTING_ROWS.get(key, ("", "text", ""))
    if isinstance(extra, tuple):
        return CHOICE_LABELS.get(str(value), str(value).capitalize())
    if isinstance(value, (list, tuple)):
        return ", ".join(str(x) for x in value) or "nothing"
    if key in NONE_IS_ZERO and str(value) == "0":
        return "none"
    if extra in TIME_UNITS:
        n, unit = in_units(key, value)
        return f"{n} {unit[:-1] if n == '1' else unit}"
    try:
        if extra and isinstance(value, (int, float)):
            return f"{value:g} {extra}"
        return f"{value:g}" if isinstance(value, float) else str(value)
    except (OverflowError, ValueError):
        return str(value)


def unset_words(c: dict, side: str) -> str:
    """One side of a change under Changes. A value taken out is said as what then applies, not as "nothing"."""
    key, v = c.get("key"), c.get(side)
    if v not in (None, ""):
        return value_words(key, v)
    if c.get("runner"):
        return "nothing set here (that machine's own file, else the default, decides)"
    return f"the default ({value_words(key, settings.DEFAULTS[key])})" if key in settings.DEFAULTS else "nothing"


def refusal(key: str, why: str) -> str:
    """Why a save was refused, in one sentence for the page and the script alike. A file that cannot be used
    is named under Details, never here: the path means nothing in the middle of a sentence."""
    if why.startswith("Undo did nothing"):
        return why[:300]
    if "not written over" in why and why.startswith((settings.KEPT_WORDS, settings.RECORD_WORDS)):
        what = ("the folder that keeps a copy of the settings file before each change" if why.startswith(settings.KEPT_WORDS)
                else "the record of changes (the list under Changes)")
        return (f"Not saved: {what} cannot be written on the server (a full disk, or a change of its owner), so nothing "
                "was changed. Details on the server: the settings-backups folder beside the file named under any row's Details.")
    if "not written over" in why:
        return ("Not saved: the settings file cannot be read or written as it is (a hand edit, or a change of its owner, "
                "may have broken it), so it was not written over. Details on the server: the file named under any row's Details.")
    return f"Not saved: “{label_of(key)}” takes {why[:300]}."


def first_sentence(text: str) -> str:
    """The help line under a setting: its description up to the first full stop."""
    m = re.match(r"(.+?\.)(\s|$)", text or "")
    line = m.group(1) if m else (text or "")
    # a pointer to a document is for the reader of the documents, not for this page
    return re.sub(r"\s*\([^()]*docs/[^()]*\)", "", line)


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, saved: str = "", runner: str = Query("", alias="for"), _: str = Depends(owner)):
    return settings_view(request, saved, on=runner if runner in runner_names() else "")


def settings_view(request: Request, saved: str = "", refused: str = "", why: str = "", on: str = "") -> HTMLResponse:
    texts, data = setting_texts(), settings.load()
    per_runner = data.get("runners") if isinstance(data.get("runners"), dict) else {}
    rows = []
    for key, default in settings.DEFAULTS.items():
        kept_here = on and isinstance(per_runner.get(on), dict) and key in per_runner[on]
        if on and key not in RUNNER_KEYS and not kept_here:     # a value from before 0.9.83 stays until taken out
            continue
        value = settings.get(key)
        mine = (per_runner.get(on) or {}).get(key) if on and isinstance(per_runner.get(on), dict) else None
        env = os.environ.get("NG_NEXT_SUTRADHAR_" + key.upper(), "")
        label, control, extra = SETTING_ROWS.get(key, (key.replace("_", " ").capitalize(), "text", ""))
        if on:          # that runner's own value kept here; without one, its own machine's file or the default applies
            shown = "" if mine is None else mine
            source = (f"set for {on} on this page" if mine is not None else
                      f"not set for {on} here: its own machine's file applies, else the default ({default})")
        else:
            shown = data[key] if key in data else ""
            source = ("the environment of this machine" if env else "settings.json" if key in data
                      else f"the default ({default})")
        others = [(short_runner(r), value_words(key, v[key])) for r, v in sorted(per_runner.items())
                  if isinstance(v, dict) and key in v and r != on and str(v[key]) != str(value)]
        if on and key not in RUNNER_KEYS:
            state, reset = (f"Kept here for {short_runner(on)} from before, but a runner does not read this setting, "
                            "so it changes nothing. Reset takes it out"), True
        elif on:
            state = (f"Set here for {short_runner(on)}, which its runner takes when it reads this server's file or keeps a working copy" if mine is not None
                     else f"Not set here for {short_runner(on)}: its own machine's settings file decides, else the default "
                          f"({value_words(key, default)}). On {settings.server()} that file says "
                          + (value_words(key, data[key]) if key in data else f"nothing, so the default, {value_words(key, default)}")
                          + f", which a runner on {settings.server()} uses"
                          + (f" (this console's own environment says {value_words(key, env)}; a runner does not read it)" if env else ""))
            flag = {"parallel": "--parallel", "job_timeout_seconds": "--timeout", "poll_seconds": "--poll",
                    "copy_transcripts": "--no-archive"}.get(key)
            if flag:
                state += f". A runner started with {flag} goes by that instead"
            reset = mine is not None
        elif env:
            state, reset = "Set on this machine by its environment", False
        elif key in data and str(data[key]) != str(default):
            state, reset = f"Changed from {value_words(key, default)}", True
        else:
            state, reset = "", key in data
        state = "; ".join(x for x in [state] + [f"set for {r}: {v}" for r, v in others] if x)
        num, unit_now = in_units(key, shown)
        rows.append({"key": key, "default": default, "value": value, "shown": shown, "changed": str(value) != str(default),
                     "state": state, "reset": reset, "num": num, "unit_now": unit_now,
                     "units": [n for n, _ in TIME_UNITS.get(extra if isinstance(extra, str) else "", ())],
                     "unit_sizes": ",".join(f"{n}:{s}" for n, s in TIME_UNITS.get(extra if isinstance(extra, str) else "", ())),
                     "default_num": in_units(key, default)[0] if not on else "", "default_unit": in_units(key, default)[1],
                     "switch": isinstance(extra, tuple) and set(extra) == {"yes", "no"},
                     "is_yes": str(shown if (shown != "" or on) else value).strip().lower() not in ("no", "false", "0", "off"),
                     "dur": value_words(key, shown) if shown != "" else "", "dur_default": value_words(key, default),
                     "in_file": key in data, "env": env, "source": source, "label": label, "control": control,
                     "choices": extra if isinstance(extra, tuple) else (), "unit": extra if isinstance(extra, str) else "",
                     "runners": [(r, v[key]) for r, v in sorted(per_runner.items()) if isinstance(v, dict) and key in v],
                     "what": texts.get(key, ""), "help": first_sentence(texts.get(key, ""))})
    notice = ""
    if refused in settings.DEFAULTS:
        notice = refusal(refused, why)
    elif saved in settings.DEFAULTS:
        notice = f"Saved “{label_of(saved)}”."
    good, _bad = routines.all_routines()
    count = {}
    for r in good.values():
        count[r.agent] = count.get(r.agent, 0) + 1
    agents = [{"name": p.name, "title": p.title, "cli": p.cli or "claude", "model": p.model,
               "own_model": routing.own_model(p.cli or "claude", p.model), "runner": p.runner, "cwd": p.cwd,
               "routines": count.get(p.name, 0)} for p in sorted(profiles.all_profiles().values(), key=lambda p: p.name)]
    by_key = {r["key"]: r for r in rows}
    listed = {k for _, _, groups in SETTING_SECTIONS for _, keys in groups for k in keys}
    sections = [{"id": sid, "name": name, "groups": [(g, items) for g, keys in groups
                                                     if (items := [by_key[k] for k in keys if k in by_key])]}
                for sid, name, groups in SETTING_SECTIONS]
    if on:                          # a runner's view: a section with nothing a runner reads is not drawn
        sections = [s for s in sections if s["groups"]]
    other = [r for r in rows if r["key"] not in listed]
    if other:
        sections.append({"id": "other", "name": "Other", "groups": [("", other)]})
    with S.pool.connection() as c:
        held = limits_now(c)
        devices = c.execute("select label, created_at, last_ok_at, failures from push_subscriptions "
                            "order by created_at").fetchall()
    changes = [{**c, "label": (SETTING_ROWS.get(c.get("key")) or (str(c.get("key") or "").replace("_", " ").capitalize(),))[0],
                "who_words": "You" if c.get("who") in ("owner", "console", None) else str(c.get("who")),
                "on": short_runner(c.get("runner") or ""), "before_words": unset_words(c, "before"),
                "after_words": unset_words(c, "after"),
                "when": change_when(c.get("at"))}
               for c in settings.changes()]
    for c in changes:
        c["undo_id"] = c.get("id") or c.get("at")
        c["shown"] = json.dumps(c.get("before"), sort_keys=True)
        try:
            c["iso"] = dt.datetime.strptime(str(c.get("at")), "%Y-%m-%dT%H:%M:%S%z").isoformat()
        except ValueError:
            c["iso"] = ""
    machines = machines_now()
    same, verdict = versions.verdict(machines)
    return page(request, "settings.html", background=background_view(), devices=devices, machines=machines, same=same, verdict=verdict, change_rows=changes, server_label=settings.server(), rows=rows, sections=sections, agents=agents, runners=runner_names(), notice=notice,
                changes=settings.changes(), refused=refused, file=str(settings._file() or "settings.json"), on=on, source_url=settings.get("source_url"),
                choice_labels=CHOICE_LABELS, review_pick=review_pick_words(),
                agent_names=sorted(profiles.all_profiles()), usage=usage_now(), held=held, carries_now=[
                    {**r, "until_words": when_words(dt.datetime.fromtimestamp(r["until"], dt.timezone.utc)),
                     "with_words": tool_words(r.get("tool", ""), r.get("to_model", ""))} for r in carries() if r.get("tool")])


def change_when(at) -> str:
    """When a change was made, as "9 Dec, 11:20"."""
    try:
        d = dt.datetime.strptime(str(at), "%Y-%m-%dT%H:%M:%S%z").astimezone(routines.zone())
    except ValueError:
        return str(at or "")
    return f"{d.day} {d.strftime('%b')}, {d.strftime('%H:%M')} {d.tzname() or ''}".rstrip()


RUNNER_VERSIONS: dict[str, str] = {}     # the version each runner says it runs, when it asks for work
RUNNER_SAID: dict[str, float] = {}       # when each last said so: asking for work, or at work on a long job
RUNNER_COMMITS: dict[str, str] = {}      # the git commit each runner says it runs from (0.9.87 and later)
RUNNER_FILE_BROKEN: dict[str, bool] = {}  # a runner whose own machine's settings file cannot be read, as it says
RUNNER_FILE_ID: dict[str, str] = {}       # which file that is (settings.file_id), to leave out the console's own
RUNNER_FILE_SAID: dict[str, float] = {}   # when that runner last said it, kept across a restart
RUNNER_FILE_WRITTEN: dict[str, float] = {}  # when that was last written to the kept file
FILE_LINE_DAYS = 7                        # a runner not heard from for this long is taken off: retired or renamed


def runner_files_path() -> Path:
    return auth.conf_dir() / "runner-settings-files.json"


def load_runner_files() -> None:
    """What each runner last said about its settings file, kept across a restart of the console: a runner busy with
    long jobs asks for no work, and its line must not vanish only because the console started again."""
    try:
        held = json.loads(runner_files_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(held, dict):
        for r, v in held.items():
            if isinstance(v, dict):
                RUNNER_FILE_BROKEN[str(r)] = v.get("broken") is True
                RUNNER_FILE_ID[str(r)] = str(v.get("file") or "")
                RUNNER_FILE_SAID[str(r)] = float(v.get("said") or 0) if isinstance(v.get("said"), (int, float)) else 0.0


def save_runner_files() -> None:
    f = runner_files_path()
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f".{f.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({r: {"broken": b, "file": RUNNER_FILE_ID.get(r, ""), "said": RUNNER_FILE_SAID.get(r, 0)}
                                   for r, b in RUNNER_FILE_BROKEN.items()}), encoding="utf-8")
        os.replace(tmp, f)
    except OSError:
        pass                         # costs only the restart case; the next claim says it again


load_runner_files()


def broken_files() -> list[dict]:
    """Each machine whose runner last said its settings file cannot be read. It stays until that runner says the file
    reads again: a runner busy with long jobs asks for no work, and its copying goes on all the same. A runner that
    reads the console's own file is left out: the line for the console's own file covers it, and goes with it."""
    out = []
    mine = settings.file_id()
    now = time.time()
    for r, b in sorted(RUNNER_FILE_BROKEN.items()):
        said = RUNNER_FILE_SAID.get(r) or SEEN.get(r) or now
        if not b or (mine and RUNNER_FILE_ID.get(r) == mine) or now - said > FILE_LINE_DAYS * 86400:
            continue
        quiet = int((now - said) // 60)
        out.append({"name": short_runner(r), "since": "" if quiet < 10 else f"{quiet} minutes ago" if quiet < 120
                    else f"{quiet // 60} hours ago" if quiet < 2880 else f"{quiet // 1440} days ago"})
    return out


def runner_names() -> list[str]:
    """The runners the owner can set a value for: those that took work in the last 30 days, those
    named by an agent, and those that already have values of their own."""
    held = settings.load().get("runners")
    names = set(held.keys()) if isinstance(held, dict) else set()
    names |= {p.runner for p in profiles.all_profiles().values() if p.runner}
    with S.pool.connection() as c:
        names |= {r["claimed_by"] for r in c.execute(
            "select distinct claimed_by from jobs where claimed_by is not null and claimed_at > now() - interval '30 days'")}
    return sorted(n for n in names if n and re.fullmatch(r"[A-Za-z0-9._-]{1,64}", n))


def settings_known() -> None:
    """What he has just changed on the page is not told to him as a change made elsewhere."""
    try:
        with S.pool.connection() as c:
            settings_moved(c, by_page=True)
    except psycopg.Error:
        pass                    # the change is made; at worst he is told of it once


@app.post("/settings/set")
def settings_set(request: Request, key: str = Form(...), value: str = Form(""), where: str = Form(""), _: str = Depends(owner)):
    """The owner changes one setting from the Settings page: in this server's file, or for one runner
    (kept here under "runners" and copied to that runner's own machine at its next sync). An empty
    value takes the setting out, so the value comes from the top of the file or the default."""
    if key not in settings.DEFAULTS:
        raise HTTPException(400, "no such setting")
    if where and where not in runner_names():
        raise HTTPException(400, "no such runner")
    base = (SETTING_ROWS.get(key) or ("", "", ""))[2]
    try:
        if key in NONE_IS_ZERO and " ".join(value.lower().split()) in NONE_WORDS:
            value = "none"
        elif isinstance(base, str) and base in TIME_UNITS and value.strip():
            value = parse_duration(value, base)
        settings.change(key, settings.parse(key, value) if value.strip() else None, where)
        settings_known()
    except ValueError as e:                        # said on the page itself; the reason never travels in a link
        if request.headers.get("x-requested-with") == "fetch":
            return JSONResponse({"detail": refusal(key, str(e))}, status_code=400)
        resp = settings_view(request, refused=key, why=str(e), on=where)
        resp.status_code = 400
        return resp
    if request.headers.get("x-requested-with") == "fetch":       # what was stored at that level, not what applies here
        return JSONResponse({"ok": True, "value": str(settings.parse(key, value)) if value.strip() else ""})
    return RedirectResponse(f"/settings?saved={key}" + (f"&for={where}" if where else "") + f"#setting-{key}", status_code=303)


@app.post("/settings/reset")
def settings_reset(request: Request, key: str = Form(...), where: str = Form(""), _: str = Depends(owner)):
    """Reset: the value is taken out at that level: the default applies on the server; a runner then uses its own
    machine's settings file, else the default."""
    if key not in settings.DEFAULTS or (where and where not in runner_names()):
        raise HTTPException(400, "no such setting or runner")
    try:
        settings.change(key, None, where)
        settings_known()
    except ValueError as e:
        resp = settings_view(request, refused=key, why=str(e), on=where)
        resp.status_code = 400
        return resp
    return RedirectResponse(f"/settings" + (f"?for={where}" if where else "") + f"#setting-{key}", status_code=303)


@app.post("/settings/undo")
def settings_undo(request: Request, at: str = Form(...), key: str = Form(...), where: str = Form(""), shown: str = Form(""),
                  on: str = Form(""), _: str = Depends(owner)):
    """Undo one change listed under Changes: the value before it is put back, and that is a change of its own."""
    # The value to put back is the one the page showed him, sent with the click; the record must still say the same,
    # so a history file changed since is refused, not applied in his name. A change made before ids, in the same second
    # as another of the same key, cannot be told apart and is refused too.
    found = [c for c in settings.changes(None) if (c.get("id") == at if c.get("id") else c.get("at") == at)
             and c.get("key") == key and (c.get("runner") or "") == where]
    matched = bool(found)
    found = [c for c in found if json.dumps(c.get("before"), sort_keys=True) == shown] if shown else found
    if len(found) != 1 or key not in settings.DEFAULTS:
        if key not in settings.DEFAULTS:
            raise HTTPException(404, "no such setting")
        resp = settings_view(request, refused=key, why="Undo did nothing: that change cannot be told apart from another, or its "
                                                       "record has changed since the page showed it. Set the value by hand.",
                             on=on if on in runner_names() else "")
        resp.status_code = 409 if matched else 404
        return resp
    c = found[0]
    back = f"/settings?for={on}#changes" if on and on in runner_names() else "/settings#changes"
    before = c.get("before")
    try:
        if before is not None:
            settings.parse(key, before if isinstance(before, str) else json.dumps(before) if isinstance(before, (list, dict))
                           else str(before).lower() if isinstance(before, bool) else str(before))
        settings.change(key, before, where)
        settings_known()
    except ValueError as e:
        resp = settings_view(request, refused=key, why=f"{e} (the value before, {value_words(key, before)}, is not one it takes now)", on=on)
        resp.status_code = 400
        return resp
    return RedirectResponse(back, status_code=303)


@app.get("/routines", response_class=HTMLResponse)
def routines_page(request: Request, agent: str = "", _: str = Depends(owner)):
    with S.pool.connection() as c:
        rows, bad = routine_rows(c, agent)
    return page(request, "routines.html", rows=rows, problems={} if agent else bad, only=agent, timezone=str(routines.zone()))


@app.get("/api/routines")
def api_routines(ctx=Depends(signed)):
    good, bad = routines.all_routines()
    with S.pool.connection() as c:
        last = {r["name"]: r for r in c.execute(
            "select distinct on (payload->>'routine') payload->>'routine' as name, state, created_at from jobs "
            "where kind = 'routine' order by payload->>'routine', created_at desc")}
    return {"timezone": str(routines.zone()), "problems": bad, "routines": [
        {"name": r.name, "agent": r.agent, "schedule": r.schedule, "enabled": r.enabled,
         "last_state": (last.get(r.name) or {}).get("state", ""),
         "last_at": last[r.name]["created_at"].isoformat() if r.name in last else ""} for r in good.values()]}


@app.post("/api/routines/{name}/run")
def api_routine_run(name: str, ctx=Depends(signed)):
    """Run a routine now, whatever its schedule and whether or not it is enabled."""
    r = routines.all_routines()[0].get(name)
    if not r:
        raise HTTPException(404, "no such routine, or its file cannot be read")
    pr = profiles.all_profiles().get(r.agent)
    if not pr:
        raise HTTPException(400, f"routine {name} names an agent that does not exist: {r.agent}")
    jid, payload = routines.job_for(r, None)
    queue_routine(pr, jid, {**payload, "asked_by": ctx[0]})
    return {"id": str(jid), "agent": r.agent}


def machines() -> dict:
    """Names the owner uses for his machines, each mapped to the runner there. From the
    `machines` block of settings.json; a runner's own name always works too."""
    profiles.data_dir()
    named = settings.load().get("machines") or {}          # the one guarded read: a broken file keeps its last names
    out = {str(k).lower(): str(v) for k, v in (named.items() if isinstance(named, dict) else ())}
    with S.pool.connection() as c:
        for r in c.execute("select name from writers where name like 'runner-%%'"):
            out.setdefault(r["name"], r["name"])
    return out


@app.post("/api/jobs")
def api_enqueue(ctx=Depends(signed)):
    """Any writer may call a named agent: the call is a queued job."""
    who, d = ctx
    pr = profiles.all_profiles().get(d.get("agent", ""))
    if not pr:
        raise HTTPException(404, "no such agent")
    runner, payload = pr.runner or None, d.get("payload") or {}
    if not isinstance(payload, dict) or "handoff" in payload:
        raise HTTPException(400, "work is handed on only by the chief, with sut handoff")
    if d.get("kind") == "codereview" or "review" in payload:
        raise HTTPException(400, "a review is asked for with sut review")
    # Other kinds are made by the console itself (a routine with its script, intake, a turn of his chat): a writer that
    # could queue one would run a script under the runner's name, or work exempt from what calls are held to.
    if d.get("kind", "call") not in ("call", "session", "remind"):
        raise HTTPException(400, "a writer queues a call, a session or a reminder; the console makes every other kind of job")
    tool = str(payload.get("cli") or pr.cli).lower()
    if payload.get("model") and routing.belongs_elsewhere(tool, str(payload["model"])):
        # refused here, so the caller is never told it was queued on a model that would not run
        raise HTTPException(400, f"{payload['model']} is a model of another tool than {tool}: name the tool with "
                                 f"--tool, or a model of {tool}")
    if "route_as" in payload:           # an ask split from his message is marked by a runner's intake alone
        try:
            runner_only(who)
        except HTTPException:
            raise HTTPException(400, "route_as is set only by a runner, for an ask split from the owner's message")
    reserved = sorted({"approval", "resume_session", "beside", "keep_model", "script", "routine", "found", "handed_back",
                       "for_ticket", "draft", "came_back", "home", "asked_in", "asked_thread", *SUBJECT_KEYS} & set(payload))
    if reserved:            # only the console queues these, for a step the owner approved (docs/GATE.md)
        raise HTTPException(400, f"{', '.join(reserved)} is set only by the console or a runner, not by a caller")
    if "answer" in payload:  # the job made for his Answer on a ticket, and only that one, carries it (docs/INTAKE.md)
        raise HTTPException(400, "answer is set only by the console, for the owner's Answer on a ticket")
    if "bound" in payload:  # a reply bound to tickets is his own, bound by the console as it arrives in a chat
        raise HTTPException(400, "bound is set only by the console, for a reply of the owner's in a chat")
    if d.get("kind") == "session":
        # A session an agent opens is always told to him, with its folder (it is marked trusted at launch): only his
        # own request may be quiet. A folder not trusted yet waits for his own word at the check (0.9.88, the runner).
        if who != S.owner.name:
            payload = {k: v for k, v in payload.items() if k != "quiet"}
        # A session opens on the machine the owner names, whatever machine the agent's
        # one-shot runs go to.
        runner = machines().get(str(payload.get("on", "")).strip().lower())
        if not runner:
            raise HTTPException(400, "say which machine with a name from this list: " + ", ".join(sorted(machines())))
        if not str(payload.get("folder", "")).strip():
            raise HTTPException(400, "say which folder the session starts in")
    when = None
    if d.get("kind") == "remind":
        if not str(payload.get("text", "")).strip():
            raise HTTPException(400, "a reminder needs its text")
        try:
            when = routines.parse_when(str(d.get("when", "")), dt.datetime.now(routines.zone()))
        except ValueError as e:
            raise HTTPException(400, str(e))
        payload = {**payload, "set_by": who, "due": when.strftime("%Y-%m-%d %H:%M %Z")}
    with S.pool.connection() as c:
        if d.get("kind", "call") == "call" and str(payload.get("instruction") or "").strip():
            # called work that names a card of his is told it, and starts where that work lives (docs/SUBJECTS.md)
            payload = name_subjects(c, str(payload["instruction"]), payload, pr, str(d.get("ticket") or ""))
        # Work asked for in a run that itself belongs to a thread of his belongs there too: what it has for him goes
        # there, and what it finds goes back to the one that asked (docs/THREADS.md, "One voice").
        mine = asking_job(c, who, d.get("job")) if d.get("kind", "call") in ("call", "remind") else None
        if home_of(mine):
            p = mine["payload"] or {}
            at = THREAD_NAME.fullmatch(str(p.get("thread") or p.get("reply_thread") or ""))
            payload = {**payload, "home": home_of(mine), "asked_in": str(mine["id"]),
                       "asked_thread": at.group(0) if at and at.group(1) == who else thread_of(who)}
        jid = store.enqueue_job(c, who, d.get("kind", "call"), agent=pr.name, ticket=d.get("ticket") or None,
                                runner=runner, payload=payload,
                                job_id=uuid.UUID(d["id"]) if d.get("id") else None, not_before=when)
    return {"id": str(jid), **({"due": payload["due"]} if when else {})}


# ---------------------------------------------------------------- the owner's cards for clients and projects
# docs/SUBJECTS.md. A request that names a client or a project is marked with its card as it is queued, by plain
# matching: the agent is then told who that is, where the work lives and his standing rules for it, and the work
# starts in the card's folder when the agent it goes to is on the machine that folder is on.
SUBJECT_KEYS = ("subjects", "subjects_placed", "subjects_unplaced", "subjects_out")


def saved_cards(c) -> dict:
    """The cards that count: each file that reads as a card and is, byte for byte, what the owner last saved on the
    page (migration 0031). A card written by hand in the data folder, or changed since his Save, is in nobody's
    brief and places no work until he saves it on the page: what a card says is given to agents as his word, and a
    file can be written by anything that can write the folder."""
    out = {}
    for r in c.execute("select name, sha256 from subject_cards where sha256 <> '' order by name").fetchall():
        s = subjects.read_saved(r["name"], r["sha256"])       # one read: the bytes compared are the bytes parsed
        if s is not None:
            out[s.name] = s
    return out


def unsaved_cards(c) -> list[str]:
    """Card files that read as cards and are not what he saved: shown to him on the page, used nowhere."""
    return sorted(set(subjects.all_subjects()) - set(saved_cards(c)))


def accept_card(c, s) -> None:
    """This card, as it was written from what the owner typed, is what he saved: only his Save on the page, signed
    in, calls this. The fingerprint kept is of the card he saved (`subjects.sha_of`), never of the file read back."""
    c.execute("insert into subject_cards (name, sha256) values (%s, %s) on conflict (name) do update "
              "set sha256 = excluded.sha256, saved_at = now()", (s.name, subjects.sha_of(s)))


def broken_cards(c, cards: dict) -> list[str]:
    """Cards he saved whose file is gone or no longer reads as a card. No word of a request can be matched to such a
    card, so nobody can tell which request names it: each bears on every request until he saves it again or sets it
    aside. A review of 0.9.98 found one passed over in silence: a line of three hyphens added to a saved card's notes
    made the file unreadable, and work for that client went on without its rules and without a word that they were
    missing."""
    readable = subjects.all_subjects()
    return [r["name"] for r in c.execute("select name from subject_cards where sha256 <> '' order by name").fetchall()
            if r["name"] not in cards and r["name"] not in readable]


def cards_out(found: list, cards: dict, text: str = "", broken: list | None = None) -> list[dict]:
    """Cards that bear on a request and are not in use: a file that reads as a card and is not as he saved it (or is
    not there at all) which the text names, which is the client of a card that is named, or which is a project of a
    client that is named. Their rules may hold for the work and cannot be given: the agent is told that much. Each
    with the words it was named by ("" for one that bears on the request without being named in it), so that a card
    he saves before the work starts can be told then as the named card it is."""
    off = {n: s for n, s in subjects.all_subjects().items() if n not in cards}
    out = {s.name: said for s, said in subjects.match(text, off)} if text and off else {}
    for s in found:
        if s.client and s.client not in cards:
            out.setdefault(s.client, "")
        if s.kind == "client":
            for p in off.values():
                if p.kind == "project" and p.client == s.name:
                    out.setdefault(p.name, "")
    # A card that cannot be read comes first, and when more are out of use than can be named, the last place says how
    # many more: the fix-check of 0.9.98 found the seventh unreadable card left off, and its client's work unwarned.
    # (the next pass: put first, they pushed the card a request names off the mark, and a Save of that card before
    # the work started no longer told it. A card the request names keeps its place; what bears on it without being
    # named follows; the unreadable ones last, and the count says how many are not named here.)
    rows = sorted(({"name": n, "as": said} for n, said in out.items()), key=lambda r: not r["as"]) \
        + [{"name": n, "as": ""} for n in (broken or ()) if n not in out]
    if len(rows) > subjects.NAMED_UP_TO:
        more = len(rows) - (subjects.NAMED_UP_TO - 1)
        rows = rows[:subjects.NAMED_UP_TO - 1] + [{"name": f"and {more} more cards (the page Clients and projects lists them)", "as": ""}]
    return rows


def name_subjects(c, text: str, payload: dict, pr, ticket: str = "") -> dict:
    """The payload of a job being queued, with the cards its request names (`subjects`, each with the words it was
    named by) and, where the cards give one place and nothing more exact does, the folder the work starts in. More
    exact than a card: a folder he names in the message, one the caller gave, one recorded on the ticket the work is
    on or on a ticket his reply was bound to. The chief is told the cards and stays in its own folder: it hands work
    on. A broken card folder never stops a message."""
    payload = {k: v for k, v in payload.items() if k not in SUBJECT_KEYS}
    try:
        cards = saved_cards(c)
        found = subjects.match(text, cards) if cards else []
    except Exception as e:
        logs.warn(f"cards: not read for a request ({type(e).__name__}: {e})")
        return payload
    try:
        out = cards_out([s for s, _ in found], cards, text, broken_cards(c, cards))
    except Exception:
        out = []
    if out:                             # said to the agent, never passed over: a card that bears on this is not in use
        payload["subjects_out"] = out
    if not found:
        return payload
    payload["subjects"] = [{"name": s.name, "as": said} for s, said in found]
    if out:
        return payload                  # nothing is placed from half of what bears on it: the agent asks
    place, why = subjects.placing([s for s, _ in found], cards)
    if place is None:
        if why:
            payload["subjects_unplaced"] = why
        return payload
    payload["subjects_placed"] = place.name
    if payload.get("cwd") or getattr(pr, "chief", False) or intake.named_folders(text):
        return payload
    if not place.runner or place.runner != (getattr(pr, "runner", "") or ""):
        return payload                  # the folder is on another machine than the one this agent works on
    on = [ticket] + [str(b.get("id") or "") for b in (payload.get("bound") or []) if isinstance(b, dict)]
    for tid in (t for t in on if t):
        t = c.execute("select fields->>'folder' as f from tickets where id = %s", (tid,)).fetchone()
        if t and (t["f"] or "").strip():
            return payload
    return {**payload, "cwd": place.folder, "cwd_why": f"the owner's card for {place.title} names it"}


def sessions_in(c, folder: str, limit: int = 3) -> list[dict]:
    """The latest sessions in the archive that ran in this folder or under it, newest first."""
    key = subjects._where(folder)
    if not key:
        return []
    under = key.replace("%", r"\%").replace("_", r"\_") + "/%"
    norm = "rtrim(lower(replace(folder, chr(92), '/')), '/')"
    return c.execute(f"select id, tool, title, last_at, messages from mem_sessions where kind = 'main' and "
                     f"({norm} = %s or {norm} like %s) order by last_at desc nulls last limit %s",
                     (key, under, max(1, min(int(limit), 10)))).fetchall()


def history_lines(c, s) -> list[str]:
    """What an agent is told of the earlier work in a card's folder: how to search all of it, and its latest sessions."""
    if not s.folder:
        return []
    try:
        rows = sessions_in(c, s.folder)
    except psycopg.Error:
        return []
    how = f"`sut search \"words\" --folder \"{s.folder}\"` searches every session that ran there"
    if not rows:
        return [f"- Earlier work: no session in the archive ran in that folder yet ({how}, once there are some)."]
    return [f"- Earlier work, from the session archive: {how}. The latest there, newest first:"] + [
        f"  - {r['last_at'].astimezone(routines.zone()).strftime('%Y-%m-%d') if r['last_at'] else 'no date'}, {r['tool']}, "
        f"{r['messages']} messages: {(' '.join((r['title'] or '').split()) or 'no title')[:120]} "
        f"(`sut search \"words\" --session {r['id']}`)" for r in rows]


def subjects_told(c, job: dict) -> dict:
    """What the job's agent is told of the cards its request names, from the cards as they are now. `gone`: cards the
    job was marked with that are not there any more (set aside since, or their file cannot be read)."""
    p = job.get("payload") or {}
    named = [x for x in (p.get("subjects") or []) if isinstance(x, dict) and isinstance(x.get("name"), str)][:subjects.NAMED_UP_TO]
    marked_out = [x for x in (p.get("subjects_out") or []) if isinstance(x, dict) and isinstance(x.get("name"), str)][:subjects.NAMED_UP_TO]
    if not named and not marked_out:
        return {"text": "", "gone": []}
    cards = saved_cards(c)
    found = [(cards[x["name"]], str(x.get("as") or cards[x["name"]].title)[:120]) for x in named if x["name"] in cards]
    # A card that was not in use when the work was asked and is in use now (he read it on the page and saved it
    # before the runner started): told as the card it is, named by the words it was named by, or as one that bears
    # on a named card. Passed over, the job would start with nothing said of it at all (a fix-check of 0.9.97).
    back = [x for x in marked_out if x["name"] in cards and x["name"] not in {s.name for s, _ in found}]
    found += [(cards[x["name"]], str(x["as"])[:120]) for x in back if x.get("as")]
    also = [cards[x["name"]] for x in back if not x.get("as")]
    gone = [x["name"][:60] for x in named + marked_out if x["name"] not in cards]
    # and what bears on it now without being in use: marked so when it was queued (if still so), or so since
    gone = list(dict.fromkeys(gone + [x["name"] for x in cards_out([s for s, _ in found], cards, "", broken_cards(c, cards))]))
    placed = cards.get(str(p.get("subjects_placed") or ""))
    shown = subjects.with_clients([s for s, _ in found] + ([placed] if placed else []) + also, cards)
    history = {s.name: history_lines(c, s) for s in shown}
    unplaced = str(p.get("subjects_unplaced") or "")[:300] or (
        "a card that bears on this work was not in use when it was asked, so no folder was taken from the cards" if marked_out else "")
    text = subjects.told(found, cards, here=str(job.get("claimed_by") or job.get("runner") or ""), agent=str(job.get("agent") or ""),
                         history=history, why_unplaced=unplaced, placed=placed, also=also)
    if gone:
        text += ("\n\n" if text else "## Who and what this names, from the owner's cards\n\n") + (
            "Not in use, and so not given to you: " + ", ".join(gone) + ". Each is a card that bears on this request (it "
            "is named in it, or is the client or a project of a card that is) or one whose file cannot be read, so that "
            "nobody can tell whether this request names it. It is not there any more, cannot be read, "
            "or was written or changed outside the owner's page. Its rules may hold for this work and you do not have "
            "them. Say so at the top of your answer, and until he has said, do nothing that goes out to that client or "
            "commits him. `sut subjects` lists the cards in use.")
    return {"text": text, "gone": gone}


@app.get("/api/subjects")
def api_subjects(q: str = "", name: str = "", ctx=Depends(signed)):
    """The owner's cards for his clients and projects (docs/SUBJECTS.md): all of them, the ones a text names (`q`),
    or one by its name; and the files that cannot be used, each with the reason."""
    with S.pool.connection() as c:
        cards, unsaved = saved_cards(c), unsaved_cards(c)
        if name:
            s = cards.get(name.strip().lower())
            if not s:
                bad = subjects.unreadable().get(f"{name.strip().lower()}.md")
                raise HTTPException(404, f"that card cannot be used: {bad}" if bad else
                                    "that card was written or changed outside the owner's page; it is used once he has "
                                    "saved it there" if name.strip().lower() in unsaved else
                                    "no card of that name; there are: " + (", ".join(sorted(cards)) or "none"))
            return {"subjects": [{**subjects.as_dict(s), "history": history_lines(c, s),
                                  "projects": [p.name for p in subjects.projects_of(s, cards)]}], "unreadable": {}, "unsaved": []}
    rows = [{**subjects.as_dict(s), "as": said} for s, said in subjects.match(q, cards)] if q.strip() else \
        [subjects.as_dict(s) for s in cards.values()]
    return {"subjects": rows, "unreadable": subjects.unreadable(), "unsaved": unsaved}


@app.get("/api/subjects/told")
def api_subjects_told(job: str, ctx=Depends(signed)):
    """What a job's agent is told of the cards its request names. Asked by the runner as the job starts."""
    if not UUID_TEXT.fullmatch(job or ""):
        raise HTTPException(400, "job must be a job's id")
    with S.pool.connection() as c:
        j = c.execute("select agent, runner, claimed_by, payload from jobs where id = %s", (job,)).fetchone()
        if not j:
            raise HTTPException(404, "no such job")
        return subjects_told(c, j)



# The page: the owner writes his cards himself, signed in. No agent writes one: what a card says is given to every
# agent as his word, so only he may say it.
def card_machines() -> list[tuple[str, str]]:
    """Each runner with the word for its machine, for the page's lists: the word every other page uses for it (the
    runner's name without `runner-`), as agents are told it too. One word per machine, whatever other names the
    owner's `machines` setting gives it: those are for his commands."""
    return sorted(((r, short_runner(r)) for r in set(machines().values())), key=lambda x: x[1])


def card_slug(title: str, taken) -> str:
    """A file name for a new card from its title; a title with no letter of the file names' alphabet gets a plain one."""
    base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:50].strip("-") or "card"
    name, n = base, 1
    while name in taken or not subjects.NAME.match(name):
        n += 1
        name = f"{base}-{n}"
    return name


def cards_view(c, cards: dict) -> list[dict]:
    rows = []
    for s in sorted(cards.values(), key=lambda s: s.title.lower()):
        try:
            sess = sessions_in(c, s.folder) if s.folder else []
        except psycopg.Error:
            sess = []
        rows.append({**subjects.as_dict(s), "client_title": cards[s.client].title if s.client in cards else s.client,
                     "projects": [p.name for p in subjects.projects_of(s, cards)],
                     "sessions": [{"day": r["last_at"].astimezone(routines.zone()).strftime("%d %b %Y") if r["last_at"] else "no date",
                                   "tool": r["tool"], "title": (" ".join((r["title"] or "").split()) or "no title")[:80]} for r in sess]})
    return rows


def cards_page(request: Request, problem: str = "", said: str = "", open_: str = "", draft=None, edited=None, status: int = 200):
    cards = subjects.all_subjects()
    with S.pool.connection() as c:
        rows = cards_view(c, cards)
        outside = set(unsaved_cards(c))
    for r in rows:
        r["unsaved"] = r["name"] in outside
    agents = [{"name": a.name, "machine": short_runner(a.runner)} for a in profiles.all_profiles().values()]
    r = page(request, "subjects.html", cards=rows, unreadable=subjects.unreadable(), problem=problem, said=said, open=open_,
             draft=draft, edited=edited, blank=subjects.as_dict(subjects.Subject(name="")), machines=card_machines(),
             agents=sorted(agents, key=lambda a: a["name"]),
             clients=[r for r in rows if r["kind"] == "client" and not r["unsaved"]])    # only a client whose rules can be given
    r.status_code = status
    return r


@app.get("/subjects", response_class=HTMLResponse)
def subjects_page(request: Request, saved: str = "", aside: str = "", _: str = Depends(owner)):
    cards = subjects.all_subjects()
    said = (f"Saved: {cards[saved].title}." if saved in cards else
            "Set aside. Its file is kept in the folder removed, beside the cards." if aside else "")
    return cards_page(request, said=said, open_=saved if saved in cards else "")


@app.post("/subjects/save")
def subjects_save(request: Request, name: str = Form(""), title: str = Form(""), kind: str = Form("project"),
                  names: str = Form(""), client: str = Form(""), folder: str = Form(""), runner: str = Form(""),
                  agent: str = Form(""), notes: str = Form(""), _: str = Depends(owner)):
    """The owner adds a card or changes one. Refused, with the reason and what he typed kept: a card that could not be
    read back, a machine or agent that is not there, an agent of another machine than the folder's, and a name that
    already finds another card (one request would then name both)."""
    cards = subjects.all_subjects()
    name = name.strip().lower()
    new = not name
    if not new and name not in cards:
        raise HTTPException(404, "no such card")
    s = subjects.Subject(name=name or card_slug(title, set(cards) | {f[:-3] for f in subjects.unreadable()}),
                         title=" ".join(title.split()), kind=kind.strip().lower(),
                         names=list(dict.fromkeys(" ".join(x.split()) for x in names.replace("\n", ",").split(",") if x.strip())),
                         client=client.strip().lower(), folder=folder.strip().strip('"'), runner=runner.strip().lower(),
                         agent=agent.strip().lower(), notes=notes.replace("\r\n", "\n").strip())
    def no(why: str):
        d = subjects.as_dict(s)
        return cards_page(request, problem=why, open_="" if new else s.name, draft=d if new else None,
                          edited=None if new else d, status=400)
    try:
        subjects.check(s)
    except ValueError as e:
        return no(f"Not saved: {e}.")
    if s.runner and s.runner not in set(machines().values()):
        return no("Not saved: that machine is not one of yours.")
    pr = profiles.all_profiles().get(s.agent) if s.agent else None
    if s.agent and not pr:
        return no(f"Not saved: there is no agent named {s.agent}.")
    if pr and s.runner and pr.runner and pr.runner != s.runner:
        return no(f"Not saved: {s.agent} works on {short_runner(pr.runner)} and the folder is on {short_runner(s.runner)}. "
                  f"Choose an agent of {short_runner(s.runner)}, or nobody in particular.")
    if s.client and (s.client not in cards or cards[s.client].kind != "client"):
        return no("Not saved: the client is not one of your client cards.")
    with S.pool.connection() as c:
        in_use = saved_cards(c)
    if s.client and s.client not in in_use:
        return no(f"Not saved: the card of the client, {cards[s.client].title}, is not in use: it was changed outside this "
                  "page. Open it, read it and save it first; its rules cannot be given with this project until then.")
    if s.kind == "project" and not new and subjects.projects_of(cards[s.name], cards):
        return no("Not saved: this card is the client of other cards, so it stays a client.")
    others = subjects.answers_to({k: v for k, v in cards.items() if k != s.name})
    for said_as in s.called():
        if subjects._plain(said_as) in others:
            return no(f"Not saved: \"{said_as}\" already finds the card {cards[others[subjects._plain(said_as)][0]].title}. "
                      "One message would then name both; give this one other words.")
    try:
        subjects.save(s)
        with S.pool.connection() as c:
            accept_card(c, s)               # the card he saved, by its own fingerprint: not the file read back
    except (OSError, ValueError, psycopg.Error) as e:
        return no(f"Not saved: {e}.")
    logs.line(f"cards: {s.name} {'added' if new else 'changed'} by the owner")
    return RedirectResponse(f"/subjects?saved={s.name}#card-{s.name}", status_code=303)


@app.post("/subjects/{name}/aside")
def subjects_aside(request: Request, name: str, _: str = Depends(owner)):
    """A card is taken out of use, never destroyed: its file moves to `removed` beside the cards."""
    cards = subjects.all_subjects()
    if name not in cards:
        raise HTTPException(404, "no such card")
    theirs = subjects.projects_of(cards[name], cards)
    if theirs:
        return cards_page(request, problem=f"Not set aside: {cards[name].title} is the client of "
                                           + ", ".join(p.title for p in theirs) + ". Change those first.", open_=name, status=400)
    try:
        subjects.set_aside(name)
        with S.pool.connection() as c:      # a file put back under that name later is not his word until he saves it
            c.execute("update subject_cards set sha256 = '', saved_at = now() where name = %s", (name,))
    except (OSError, ValueError, psycopg.Error) as e:
        return cards_page(request, problem=f"Not set aside: {e}.", open_=name, status=400)
    logs.line(f"cards: {name} set aside by the owner")
    return RedirectResponse("/subjects?aside=1", status_code=303)



@app.get("/api/platforms")
def api_platforms(ctx=Depends(signed)):
    """The platform profiles (docs/PLATFORMS.md): who drafts a post for each place, who checks it, what the check
    looks for; and the files that cannot be used, each with the reason."""
    return {"platforms": [{"name": p.name, "title": p.title, "draft": p.draft, "draft_model": p.draft_model,
                           "check": p.check, "check_model": p.check_model, "looks_for": p.looks_for}
                          for p in platforms.all_platforms().values()],
            "unreadable": platforms.unreadable()}


@app.post("/api/drafts")
def api_draft(ctx=Depends(signed)):
    """A draft post for one platform, by its profile: two connected jobs under one agent's name on one ticket. The
    first writes the draft on the platform's drafting tool; the second, which starts when the first has ended, reads
    it on another maker's tool for what the profile says to look for and puts the ticket in the owner's hands with
    the draft and the verdict. Nothing is posted by either: posting is a step of its own, held at the check before
    commands for his approval, as any post is."""
    who, d = ctx
    pf = platforms.all_platforms().get(str(d.get("platform") or "").strip().lower())
    if not pf:
        bad = platforms.unreadable().get(f"{str(d.get('platform') or '').strip().lower()}.md")
        raise HTTPException(404, f"that platform's profile cannot be used: {bad}" if bad else
                            "no profile for that platform; there are: " + (", ".join(sorted(platforms.all_platforms())) or "none"))
    pr = profiles.all_profiles().get(str(d.get("agent") or who))
    if not pr:
        raise HTTPException(400, "say which agent drafts it (--as NAME): a draft is written under a named agent")
    about, tid = str(d.get("about") or "").strip(), str(d.get("ticket") or "").strip()
    if not about:
        raise HTTPException(400, "say what the post is about")
    with S.pool.connection() as c:
        t = c.execute("select status from tickets where id = %s", (tid,)).fetchone()
    if not t or t["status"] in ("done", "dropped"):
        raise HTTPException(400, "a draft needs an open ticket (--ticket): the draft and its check are written on it")
    mark = {"platform": pf.name}
    jobs, made = [], []
    for step, tool, model, brief in (("draft", pf.draft, pf.draft_model, platforms.draft_brief(pf, about, tid)),
                                     ("check", pf.check, pf.check_model, platforms.check_brief(pf, tid))):
        payload = {"instruction": brief, "reply_thread": f"agent/{pr.name}", "cli": tool,
                   **({"model": model} if model else {}), "draft": {**mark, "step": step}}
        made.append(payload)
    # Both in one transaction, the draft first: the check is the later job by its number (migration 0029), so it
    # starts only when the draft has ended, and a draft is never left queued with no check behind it (a review of
    # 0.9.97: with a transaction each, a failure between them left a draft that nothing would check).
    with S.pool.connection() as c:
        for payload in made:
            if jobs:
                payload["draft"]["of"] = jobs[0]
            # the cards the subject names are told to the drafter and to the checker (docs/SUBJECTS.md)
            payload = name_subjects(c, about, payload, pr, tid)
            jobs.append(str(store.enqueue_job(c, who, "call", agent=pr.name, ticket=tid, runner=pr.runner or None,
                                              payload=payload)))
    return {"draft": jobs[0], "check": jobs[1], "agent": pr.name, "platform": pf.name,
            "drafts": tool_words(pf.draft, pf.draft_model), "checks": tool_words(pf.check, pf.check_model)}


@app.get("/api/reminders")
def api_reminders(ctx=Depends(signed)):
    with S.pool.connection() as c:
        rows = c.execute("select id, agent, ticket_id, payload, not_before from jobs where kind = 'remind' "
                         "and state = 'queued' order by not_before").fetchall()
    return {"reminders": [{"id": str(r["id"]), "face": r["agent"], "ticket": r["ticket_id"] or "",
                           "due": r["payload"].get("due", ""), "text": r["payload"].get("text", ""),
                           "set_by": r["payload"].get("set_by", "")} for r in rows]}


@app.post("/api/reminders/{jid}/cancel")
def api_reminder_cancel(jid: uuid.UUID, ctx=Depends(signed)):
    with S.pool.connection() as c:
        n = c.execute("update jobs set state = 'cancelled', finished_at = now(), result = %s "
                      "where id = %s and kind = 'remind' and state = 'queued'",
                      (Jsonb({"cancelled_by": ctx[0]}), jid)).rowcount
    if not n:
        raise HTTPException(404, "no reminder with that id is waiting")
    return {"ok": True}


@app.get("/api/routines/{name}/model-runs-today")
def api_model_runs_today(name: str, job: str = "", ctx=Depends(signed)):
    start = dt.datetime.now(routines.zone()).replace(hour=0, minute=0, second=0, microsecond=0)
    with S.pool.connection() as c:
        # model runs started today, whatever day their job was queued (a held one that resumes today counts today),
        # this job's own earlier attempts included: it asks before its next model starts, so none of its runs is new
        n = c.execute("select count(*) as n from runs r join jobs j on j.id = r.job_id where j.kind = 'routine' "
                      "and j.payload->>'routine' = %s and r.started_at >= %s", (name, start)).fetchone()["n"]
    return {"count": n}


@app.get("/api/usage")
def api_usage(days: int = 7, ctx=Depends(signed)):
    """What our own runs used, from what each CLI reported at the end of its run."""
    since = dt.datetime.now(routines.zone()).replace(hour=0, minute=0, second=0, microsecond=0) - dt.timedelta(days=max(0, days - 1))
    with S.pool.connection() as c:
        rows = c.execute(
            "select coalesce(payload->>'routine', case kind when 'codereview' then 'review' else kind end) as what, agent, "
            "count(*) as runs, count(*) filter (where result->>'model' = 'true') as model_runs, "
            "count(*) filter (where result->>'nothing' = 'true') as silent, "
            "count(*) filter (where state = 'failed') as failed, "
            "coalesce(sum((result->'usage'->>'turns')::numeric), 0) as turns, "
            "coalesce(sum((result->'usage'->>'tokens_in')::numeric), 0) + coalesce(sum((result->'usage'->>'tokens_out')::numeric), 0) "
            " + coalesce(sum((result->'usage'->>'tokens')::numeric), 0) as tokens, "
            "coalesce(sum((result->'usage'->>'cost_usd')::numeric), 0) as cost "
            "from jobs where created_at >= %s and state in ('done', 'failed') and kind <> 'session' "
            "group by 1, 2 order by tokens desc, runs desc", (since,)).fetchall()
    return {"since": since.date().isoformat(), "rows": [
        {"what": r["what"], "agent": r["agent"] or "", "runs": r["runs"], "model_runs": r["model_runs"],
         "silent": r["silent"], "failed": r["failed"], "turns": int(r["turns"]), "tokens": int(r["tokens"]),
         "cost_usd": round(float(r["cost"]), 2)} for r in rows]}


@app.post("/api/jobs/claim")
def api_claim(ctx=Depends(signed)):
    """The next job for this runner. A job waits only for a running or older job it is connected
    to (the same ticket, chat thread, message it was split from, routine, session or project
    folder: `links`, set in the database). Anything else starts at once, up to `per_agent` running
    jobs for one agent (a setting). See migration 0011 and docs/SURVIVE.md."""
    who = runner_only(ctx[0])
    SEEN[who] = time.time()
    said = (ctx[1] or {}).get("version") if isinstance(ctx[1], dict) else None
    sha = str((ctx[1] or {}).get("commit") or "") if isinstance(ctx[1], dict) else ""
    RUNNER_COMMITS[who] = sha if re.fullmatch(r"[0-9a-f]{40}", sha) else ""
    # a runner before 0.9.83 says nothing: that is said too, so an old one is never left off the list
    RUNNER_SAID[who] = time.time()
    RUNNER_VERSIONS[who] = str(said) if said and re.fullmatch(r"[0-9][0-9A-Za-z.+-]{0,30}", str(said)) else ""
    broken = isinstance(ctx[1], dict) and ctx[1].get("settings_unreadable") is True
    fid = str((ctx[1] or {}).get("settings_file") or "")[:64] if isinstance(ctx[1], dict) else ""
    RUNNER_FILE_SAID[who] = time.time()
    if RUNNER_FILE_BROKEN.get(who) != broken or RUNNER_FILE_ID.get(who) != fid or (
            broken and time.time() - RUNNER_FILE_WRITTEN.get(who, 0) > 600):
        RUNNER_FILE_WRITTEN[who] = time.time()
        RUNNER_FILE_BROKEN[who], RUNNER_FILE_ID[who] = broken, fid      # kept: written on a change, and every ten minutes
        save_runner_files()                                             # while a broken file is said, for its age
    has = ctx[1].get("holds") if isinstance(ctx[1], dict) else None     # since 1.4.0: the runs this runner still has
    with S.pool.connection() as c:
        if isinstance(has, list):
            for g in jobrun.let_go(c, who, [str(x) for x in has[:500]]):
                logs.line(f"jobs: {who} no longer has job {str(g['id'])[:8]}: {'given up' if g['state'] == 'failed' else 'it starts again'}")
        if who in TOLD_DOWN:
            TOLD_DOWN.discard(who)
            tell_owner(c, "", f"{who} is back and taking work again.")
        # A runner with every place taken asks only for a code review (migration 0020): a builder waiting on its
        # review must not hold the one place the review could run in.
        only = "codereview" if isinstance(ctx[1], dict) and ctx[1].get("only") == "codereview" else None
        # a step held behind its job is let go as soon as that job has ended, however early (Try now, a probe)
        # (only a step held back for that reason, marked held_behind: one held for a limit or a window keeps its hold)
        c.execute("update jobs s set not_before = now(), result = s.result - 'held_behind' where s.state = 'queued' "
                  "and s.result ? 'held_behind' and s.not_before > now() and exists (select 1 from jobs o where "
                  "o.id::text = s.result->>'held_behind' and o.state in ('done', 'failed', 'cancelled'))")
        settled_turns(c)        # a turn of the chief over a ticket decided since is not handed out
        c.commit()              # (its tickets' locks are let go: none is held while the queue's own lock is asked for)
        until = time.monotonic() + TURN_WAITS
        while True:
            j = c.execute("select * from claim_next(%s, %s, %s)", (who, max(1, settings.get("per_agent")), only)).fetchone()
            if not j or "came_back" not in (j.get("payload") or {}):
                break
            may = turn_may_start(c, j)
            if may == "yes":
                break
            if may == "over":
                c.commit()      # set aside for good; the next job in the queue is asked for
                continue
            c.rollback()        # its ticket is being changed: asked again in a moment
            if time.monotonic() > until:
                return {"job": None}
            time.sleep(0.1)
        if j and (j.get("payload") or {}).get("approval") and any(
                c.execute("select 1 from jobs where id::text = %s and state in ('queued', 'claimed')", (ln[4:],)).fetchone()
                for ln in (j.get("links") or []) if ln.startswith("job:") and ln[4:] != str(j["id"])):
            # a step he approved waits for the job it was stopped in to end, also when that job was put back after its
            # runner restarted (a review of 0.9.88): it goes back, unclaimed, and runs after that job
            # held until the job it waits for can run, and that job, if this runner may take it, is taken now instead
            first = next(ln[4:] for ln in (j.get("links") or []) if ln.startswith("job:") and ln[4:] != str(j["id"]))
            at = c.execute("select greatest(now(), coalesce((select o.not_before from jobs o where o.id::text = %s), now())) "
                           "+ interval '30 seconds' as at", (first,)).fetchone()["at"]
            jobrun.put_back(c, j["id"], who, at=at, result={"held_behind": first})
            j = None if only else c.execute("update jobs set state = 'claimed', claimed_by = %s, claimed_at = now(), heartbeat_at = now(), "
                          "attempts = attempts + 1 where id::text = %s and state = 'queued' and not_before <= now() "
                          "and (runner is null or runner = %s) returning *", (who, first, who)).fetchone()
            may = turn_may_start(c, j) if j and "came_back" in (j.get("payload") or {}) else "yes"
            if may == "busy":
                c.rollback()    # as it was; the next ask finds both again
            if not j or may != "yes":
                return {"job": None}
        if j and (j.get("result") or {}).get("held_behind"):
            # handed out at last: the mark of its hold behind the job ends here, so a later hold of its own stays held
            c.execute("update jobs set result = result - 'held_behind' where id = %s", (j["id"],))
        if j and (j.get("result") or {}).get("stop_asked"):
            # He stopped it, and it was put back before its runner could end it: it is not started again.
            why = {"error": "stopped by the owner"}
            c.execute("update jobs set state = 'failed', finished_at = now(), result = coalesce(result, '{}'::jsonb) || %s "
                      "where id = %s", (Jsonb(why), j["id"]))
            job_ended(c, j["id"], "failed", why)    # its ticket hears; handed work that ended this way wakes the chief too
            return {"job": None}
        if j and j["kind"] in ("routine", "intake") and j.get("created_by") not in (S.console.name, S.owner.name):
            # Only the console makes these (a routine's script runs under the runner's name), or the owner himself. One
            # another writer queued before 0.9.87 refused it is never handed out: it fails, with the reason.
            why = {"error": f"a {j['kind']} job is made by the console only; {j.get('created_by')} queued this one, so it "
                            "was not run"}
            c.execute("update jobs set state = 'failed', finished_at = now(), result = coalesce(result, '{}'::jsonb) || %s "
                      "where id = %s", (Jsonb(why), j["id"]))
            return {"job": None}
        if j and j["kind"] == "session" and (j.get("payload") or {}).get("quiet") and j.get("created_by") != S.owner.name:
            # only his own session may be quiet: one an agent queued (before 0.9.87 refused it) is told to him
            j = c.execute("update jobs set payload = payload - 'quiet' where id = %s returning *", (j["id"],)).fetchone()
        if j and "route_as" in (j.get("payload") or {}) and j.get("created_by") != S.owner.name \
                and not runner_writer(str(j.get("created_by") or "")):
            # an ask split from his message is marked by a runner's intake alone: a mark from any other writer (one
            # queued before 0.9.87 refused it) is taken off, so it gets no treatment of his
            j = c.execute("update jobs set payload = payload - 'route_as' where id = %s returning *", (j["id"],)).fetchone()
        if j and any(k in (j.get("result") or {}) for k in ATTEMPT_MARKS):
            # What an earlier attempt was doing, and whether he was told it ran long, is not this attempt's.
            j = c.execute("update jobs set result = result - %s::text[] where id = %s returning *",
                          (list(ATTEMPT_MARKS), j["id"])).fetchone()
        if j and isinstance(has, list):
            j["current_run"] = jobrun.begin(c, j["id"])
            if ctx[1].get("live") is True:
                hearing.begin(c, j["id"])       # in the same transaction: nothing he writes can be taken in between
        if j and j["kind"] == "talk" and hearing.had_before(c, j["id"]):
            j["payload"] = {**j["payload"], "had_it": True}     # said to the run; the check asks for itself
    return {"job": jsonable(j) if j else None}


ATTEMPT_MARKS = ("step", "step_at", "long_told", "silent_told", "live", "yes_watched")      # true of one attempt of a job only
# What a hold for a limit leaves, and what a wait for a window leaves: each clears the other's, so a page never gives
# an old one as the reason for the new.
HOLD_MARKS = ("held", "held_cli", "held_by", "held_model", "held_window", "held_how")
WAIT_MARKS = ("waits_window", "window_cli", "window_by", "window_model", "window_name")


@app.get("/api/jobs/alongside")
def api_alongside(job: uuid.UUID, ctx=Depends(signed)):
    """The other unfinished jobs of the same agent: what an agent is told is going on beside it."""
    with S.pool.connection() as c:
        rows = c.execute("select o.state, o.kind, o.ticket_id, o.result->>'cwd' as folder from jobs j join jobs o "
                         "on o.agent = j.agent and o.id <> j.id and o.state in ('queued', 'claimed') and o.kind <> 'remind' "
                         "where j.id = %s order by (o.state = 'claimed') desc, o.created_at limit 12", (job,)).fetchall()
    return {"jobs": [{"state": "running" if r["state"] == "claimed" else "waiting", "kind": r["kind"],
                      "ticket": r["ticket_id"] or "", "folder": r["folder"] or ""} for r in rows]}


@app.post("/api/jobs/{jid}/words")
def api_words(jid: uuid.UUID, ctx=Depends(signed)):
    """The runner of a live run: what he has written since, and what the tool has taken in (docs/LIVE.md)."""
    runner_only(ctx[0])
    d = ctx[1] or {}
    with S.pool.connection() as c:
        got = hearing.give(c, jid, uuid.UUID(str(d.get("run"))), [str(x) for x in (d.get("taken") or [])[:200]], bool(d.get("closing")))
    return {**got, "words": [{**w, "at": w["at"].isoformat()} for w in got["words"]]}


@app.post("/api/jobs/{jid}/account")
def api_account(jid: uuid.UUID, ctx=Depends(signed)):
    """The runner of a live run that has ended: what it says became of each message it took in."""
    runner_only(ctx[0])
    d = ctx[1] or {}
    said = d.get("said") if isinstance(d.get("said"), dict) else {}
    with S.pool.connection() as c:
        return {"answered": hearing.account(c, jid, uuid.UUID(str(d.get("run"))), said)}


@app.post("/api/jobs/{jid}/steps")
def api_steps(jid: uuid.UUID, ctx=Depends(signed)):
    """What a run does, a few words a step: for him to look at while it works, and for two weeks after."""
    runner_only(ctx[0])
    d = ctx[1] or {}
    with S.pool.connection() as c:
        hearing.step(c, jid, uuid.UUID(str(d.get("run"))), [str(x) for x in d.get("steps") or []])
    return {"ok": True}


@app.post("/api/jobs/{jid}/pass-on")
def api_pass_on(jid: uuid.UUID, ctx=Depends(signed)):
    """The agent he speaks to gives his message to the run that works for the same conversation (sut pass-on)."""
    who, d = ctx
    try:
        mine = uuid.UUID(str((d or {}).get("from_job")))
    except ValueError:
        raise HTTPException(400, "from_job: the job this is called from")
    with S.pool.connection() as c:
        why = hearing.pass_on(c, jid, who, mine)
    if why:
        raise HTTPException(409, why)
    return {"ok": True}


@app.get("/api/jobs/{jid}/at-work")
def api_at_work(jid: uuid.UUID, ctx=Depends(signed)):
    """The live runs at work for the conversation this job's message was written in."""
    with S.pool.connection() as c:
        rows = c.execute("select o.id, o.agent, o.result->>'step' as step, left(o.payload->>'instruction', 160) as about from jobs j join jobs o on "
                         "o.payload->>'home' = j.payload->>'thread' and o.state = 'claimed' and o.result->>'live' = 'true' and o.id <> j.id "
                         "where j.id = %s order by o.claimed_at limit 6", (jid,)).fetchall()
    return {"jobs": [{"id": str(r["id"]), "agent": r["agent"], "step": r["step"] or "", "about": r["about"] or ""} for r in rows]}


@app.get("/api/jobs/{jid}/let-through")
def api_let_through(jid: uuid.UUID, ctx=Depends(signed)):
    """What the check let an earlier run of this job do, for the run that carries on: each may already have happened."""
    with S.pool.connection() as c:
        rows = jobrun.let_through(c, jid)
    return {"acts": [{"type": r["action_type"], "summary": r["summary"], "at": when_words(r["at"])} for r in rows]}


@app.post("/api/jobs/{jid}/heartbeat")
def api_heartbeat(jid: uuid.UUID, ctx=Depends(signed)):
    who = runner_only(ctx[0])
    said = (ctx[1] or {}).get("version") if isinstance(ctx[1], dict) else None
    if said and re.fullmatch(r"[0-9][0-9A-Za-z.+-]{0,30}", str(said)):
        sha = str(ctx[1].get("commit") or "")
        RUNNER_COMMITS[who] = sha if re.fullmatch(r"[0-9a-f]{40}", sha) else RUNNER_COMMITS.get(who, "") if RUNNER_VERSIONS.get(who) == str(said) else ""
        RUNNER_SAID[who] = time.time()
        RUNNER_VERSIONS[who] = str(said)        # a busy runner may not ask for work for hours after a console restart
    extra = {k: str(v)[:300] for k, v in (ctx[1] or {}).items() if k in ("session", "cli", "cwd", "routing", "ran_model", "ran_effort", "step", "live")} if isinstance(ctx[1], dict) else {}
    if extra.get("step"):
        extra["step_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    with S.pool.connection() as c:
        j = jobrun.alive(c, jid, who, extra)
        if j and extra.get("session"):
            step_session(c, jid, extra["session"], who)
        # The project folder a job turned out to work in connects it to other work in that
        # folder. The agent's own folder connects nothing: it is where unplaced work starts.
        if j and extra.get("cwd"):
            pr = profiles.all_profiles().get(j["agent"] or "")
            same = lambda p: (p or "").replace("\\", "/").rstrip("/").lower()
            if not pr or same(pr.cwd) != same(extra["cwd"]):
                c.execute("update jobs set links = array_append(links, folder_link(%s)) "
                          "where id = %s and not (folder_link(%s) = any(links))", (extra["cwd"], jid, extra["cwd"]))
    # The owner pressed Stop on it: the runner ends its process tree (`keep_claim`).
    return {"ok": bool(j), "attempts": j["attempts"] if j else 0, **({"stop": True} if j and j["stop"] else {})}


@app.post("/api/jobs/{jid}/hold")
def api_hold(jid: uuid.UUID, ctx=Depends(signed)):
    """The runner could not do this job now for a reason that passes by itself (the
    subscription's limit was reached). The job goes back in the queue until then."""
    who, d = runner_only(ctx[0]), ctx[1]
    minutes = max(5, min(int(d.get("minutes") or 30), 8 * 1440))
    reason, cli = " ".join(str(d.get("reason", "")).split())[:300], str(d.get("cli", ""))[:20]
    model, window = str(d.get("model") or "")[:40], str(d.get("window") or "")[:40]
    how, by_itself = str(d.get("how") or ""), False
    with S.pool.connection() as c:
        # First, whatever happens to the job: the record says the tool is out, so the review picker and the runners'
        # test calls know (a carry below must not keep them from knowing). Migration 0026.
        if jobrun.holds(c, jid, who):
            availability.went_out(c, who, cli, model, how, minutes, reason, window, str(d.get("scope") or "")[:10])
    other, to_model = carry_rule(cli, model, who)
    with S.pool.connection() as c:
        # A review is not moved by a carry: it is chosen again at once (the tool carried on with is asked first there,
        # unless it wrote the change or cannot run), so the owner is never told of a reviewer it may not get.
        if c.execute("select 1 from jobs where id = %s and kind = 'codereview'", (jid,)).fetchone():
            other = ""
        elif c.execute("select 1 from jobs where id = %s and not " + NOT_MOVED, (jid,)).fetchone():
            other = ""
        elif not other or availability.blocks(c, other, to_model, who)[0]:
            # Nothing was chosen, or what was chosen has reached its own limit: by itself on to the next that is free, as
            # his settings say (1.2.9); with none free, or the setting off, the work waits and is not sent where it cannot run.
            other, to_model = next_to_carry(c, who, cli, model)
            if other and jobrun.holds(c, jid, who):
                by_itself = True
                n = carry_on(c, cli, model, other, to_model, time.time() + (8 * 1440 if how == "credits" else minutes) * 60, "setting", who)
                tell_owner(c, "", f"{tool_words(cli, model)} " + ("is out of credits" if how == "credits" else "reached its limit")
                           + f" on {who}. Its work goes on with {tool_words(other, to_model)} "
                           f"by itself, as your settings say{f'; {n} held job' + ('s' if n != 1 else '') + ' went with it' if n else ''}. "
                           + ("Its account needs a refill, which does not happen by itself. " if how == "credits" else "")
                           + "Stop it from the line at the top of any page if you would rather wait.",
                           title=f"{tool_words(cli, model)} at its limit; {tool_words(other, to_model)} carries on", tag=f"limit-{who}-{cli}-{model}")
    if other and (other != cli or to_model):
        with S.pool.connection() as c:
            j = jobrun.put_back(c, jid, who, drop_payload=("model",), payload={"cli": other, **({"model": to_model} if to_model else {})},
                              drop_result=ATTEMPT_MARKS,
                              result={"carried_from": f"{cli} {model}".strip(), "carried_reason": reason[:200]})
            if j and str(d.get("how") or "") == "credits" and not by_itself:
                tell_owner(c, "", f"{tool_words(cli, model)} on {who} is out of credits: its account needs a refill, which does not "
                           f"happen by itself. Its work is being carried on with {other}, as you chose; once credits are added, press "
                           "\"Try now\" so it is used again." + (f" The CLI said: {reason[:160]}" if reason else ""),
                           title=f"{tool_words(cli, model)} out of credits on {who}", tag=f"limit-{who}-{cli}-{model}", urgent=True)
                c.execute("update code_reviews set state = 'waiting', why = %s where id = %s and state in ('running', 'waiting')",
                          (f"{cli} out of credits; carried on with {other}"[:300], jid))
        return {"ok": bool(j), "minutes": 0, "carried": tool_words(other, to_model)} if j else {"ok": False}
    credits = how == "credits"
    with S.pool.connection() as c:
        # A review held because its tool cannot run, for any reason, is asked again at once: it moves to another tool
        # that can run now, or waits as a review for the first that frees up. Its tool's record says why.
        review = bool(c.execute("select 1 from jobs where id = %s and kind = 'codereview'", (jid,)).fetchone())
        if review:
            c.execute("update code_reviews set state = 'waiting', why = %s where id = %s and state in ('running', 'waiting')",
                      (f"{cli} held: {reason}"[:300], jid))
        j = jobrun.put_back(c, jid, who, minutes=0 if review else 8 * 1440 if credits else minutes, drop_result=ATTEMPT_MARKS + WAIT_MARKS,
                          result={"held": reason, "held_cli": cli, "held_by": who, "held_model": model, "held_window": window,
                                  "held_how": str(d.get("how") or "")[:10]})
        if not j:
            return {"ok": False}
        name = tool_words(cli, model)
        if review:
            # A review is chosen again at once (it is queued for now): the time the tool is expected back is the
            # limit's, and no Try now line stands for it. An ordinary job meeting the same limit is still told.
            back = when_words(dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=minutes))
            tell_owner(c, j["agent"] or "", f"{name} on {who} " + ("is out of credits: its account needs a refill. " if credits else
                       f"has reached its {window + ' ' if window else ''}usage limit; it is expected back at about {back}. ")
                       + "This review moves to another reviewer now." + (f" The CLI said: {reason[:160]}" if reason else ""),
                       j["ticket_id"] or "", title=f"{name} {'out of credits' if credits else 'limit reached'} on {who}",
                       tag=f"limit-review-{who}-{cli}-{model}")
            return {"ok": True, "minutes": 0}
        if TOLD_LIMIT.get((who, cli, model), 0) < time.time():       # said once per hold, not once per job
            TOLD_LIMIT[(who, cli, model)] = time.time() + minutes * 60
            until = when_words(j["not_before"])
            if str(d.get("how") or "") == "credits":
                tell_owner(c, j["agent"] or "", f"{name} on {who} is out of credits: its account needs a refill, which does not happen "
                           "by itself. Work for it is held until credits are added, or until a runner's test call finds it can run "
                           "again; press \"Try now\" on the line at the top of any console page to try it at once. Meanwhile another model or tool can be picked for a message, or its work carried on with another "
                           "tool from that line." + (f" The CLI said: {reason[:160]}" if reason else ""),
                           j["ticket_id"] or "", title=f"{name} out of credits on {who}", tag=f"limit-{who}-{cli}-{model}", urgent=True)
                return {"ok": True, "minutes": 8 * 1440}
            tell_owner(c, j["agent"] or "", f"{name} has reached its {window + ' ' if window else ''}usage limit on {who}: "
                       f"work for it is on hold until about {until}. Held jobs start again by themselves (one your answer started that already changed its ticket comes back to you instead); if you lift the limit sooner, press \"Try now\" on the line "
                       "at the top of any console page. Meanwhile another model or tool can be picked for a message beside its Send button."
                       + (f" The CLI said: {reason[:160]}" if reason else ""), j["ticket_id"] or "",
                       title=f"{name} limit reached on {who}", tag=f"limit-{who}-{cli}-{model}", urgent=True)
    return {"ok": True, "minutes": 0 if review else 8 * 1440 if credits else minutes}


@app.post("/api/limits/windows")
def api_limit_windows(ctx=Depends(signed)):
    """How full each usage window of a CLI is, as a run reported it. A window that passes the
    warning mark is told to the owner once before it runs out."""
    who, d = runner_only(ctx[0]), ctx[1] or {}
    cli, model = str(d.get("cli") or "")[:20], str(d.get("model") or "")[:40]
    kept = [w for w in (d.get("windows") or [])[:6] if isinstance(w, dict)]
    if cli and kept:
        with S.pool.connection() as c:          # kept with the tool's record: a restart keeps it (migration 0026)
            availability.seen_windows(c, who, cli, model, [{k: w.get(k) for k in ("window", "used", "resets_at", "stopped")}
                                                            for w in kept])
    for w in (d.get("windows") or [])[:6]:
        try:
            key = (who, cli, model, str(w.get("window") or "")[:40])     # whole: "weekly overage included"
            seen = {"used": float(w.get("used") or 0), "resets_at": int(w.get("resets_at") or 0), "stopped": bool(w.get("stopped"))}
        except (TypeError, ValueError, AttributeError):
            continue
        WINDOWS[key] = seen
        if seen["used"] >= limits.WARN_AT and not seen["stopped"] and TOLD_WARN.get(key) != seen["resets_at"]:
            TOLD_WARN[key] = seen["resets_at"]
            at = when_words(dt.datetime.fromtimestamp(seen["resets_at"], dt.timezone.utc)) if seen["resets_at"] else "its reset"
            with S.pool.connection() as c:
                tell_owner(c, "", f"{tool_words(cli, model)} is at {round(seen['used'] * 100)}% of its {key[3]} usage limit on {who}. "
                           f"It resets at about {at}. When it runs out, work for it waits; another model or tool can be picked for a message.",
                           title=f"{tool_words(cli, model)} at {round(seen['used'] * 100)}% of its {key[3]} limit", tag=f"warn-{'-'.join(key)}")
    return {"ok": True}


@app.post("/limits/carry")
def limits_carry(request: Request, cli: str = Form(...), model: str = Form(""), tool: str = Form(""), runner: str = Form(""),
                 to_model: str = Form(""), _: str = Depends(owner)):
    """The owner's one tap: while this CLI (and model) is at its limit, its work is done with another
    tool, or with another model of the same subscription (to_model), the held jobs at once and new work as it comes,
    until the limit's reset. An empty tool and model end it."""
    to_model = to_model.strip()
    if to_model:
        # Another model of the same account: only one the line offered, one the record has usable on a runner.
        tool = cli
        with S.pool.connection() as c:
            ok = bool(model) and carry_model_ok(c, runner, cli, model, to_model)
        if not ok:
            raise HTTPException(400, "no such model to carry on with")
    elif tool and (tool not in TOOLS_OFFERED or tool == cli):
        raise HTTPException(400, "no such tool")
    moved = 0
    if tool:
        with S.pool.connection() as c:
            moved = carry_on(c, cli, model, tool, to_model, runner=runner)
    else:
        ended = [r for r in carries() if same_carry(r, cli, model, runner)]
        # With `limit_moves_work` on, his ending it is a choice to wait: the next hold must not start it again.
        waits = [{"cli": cli, "model": model, "tool": "", "wait": True, **({"runner": runner} if runner else {}),
                  "until": max(float(r["until"]) for r in ended), "set_at": time.time()}] if ended and settings.get("limit_moves_work") != "no" else []
        save_carries([r for r in carries() if not same_carry(r, cli, model, runner)] + waits)
        with S.pool.connection() as c:
            for r in ended:
                if r.get("tool"):
                    carry_back(c, r)
    if request.headers.get("x-requested-with") == "fetch":
        return JSONResponse({"moved": moved, "carrying": bool(tool)})
    return RedirectResponse(request.headers.get("referer") or "/activity", status_code=303)


def let_go(c: psycopg.Connection, runner: str, cli: str, model: str = "", all_models: bool = False) -> int:
    """He says a tool can run again (refilled, lifted, signed in anew): the next run decides, and the jobs held for it
    may start now. Returns how many."""
    availability.owner_try(c, runner, cli, model)
    # The tool's own line (no model) is its account: every job held for its credits starts too, whatever model.
    return c.execute("update jobs set not_before = now() where state = 'queued' and not_before > now() and result->>'held_by' = %s "
                     "and result->>'held_cli' = %s and (%s or coalesce(result->>'held_model', '') = %s "
                     "or (%s = '' and result->>'held_how' = 'credits'))", (runner, cli, all_models, model, model)).rowcount


@app.post("/limits/release")
def limits_release(request: Request, runner: str = Form(...), cli: str = Form(...), model: str = Form(""), _: str = Depends(owner)):
    """The owner says a limit is over sooner (he bought credits, or reset it): the held jobs of that
    tool on that runner may start now. If it is not over, the first of them is held again."""
    with S.pool.connection() as c:
        n = let_go(c, runner, cli, model)
    if request.headers.get("x-requested-with") == "fetch":
        return JSONResponse({"released": n})
    return RedirectResponse(request.headers.get("referer") or "/activity", status_code=303)


@app.post("/api/jobs/{jid}/finish")
def api_finish(jid: uuid.UUID, ctx=Depends(signed)):
    who, d = runner_only(ctx[0]), ctx[1]
    state = d.get("state")
    if state not in ("done", "failed"):
        raise HTTPException(400, "state must be done or failed")
    with S.pool.connection() as c:
        # What was recorded while it ran (the model session it was in) is kept beside the outcome:
        # a step the owner approves later is carried out in that session.
        n = int(jobrun.finish(c, jid, who, state, d.get("result") or {}))
        if n == 1 and state == "failed" and "stopped by the owner" not in str((d.get("result") or {}).get("error") or ""):
            said_repeat(c, who, jid, str((d.get("result") or {}).get("error") or ""))
        if n == 1 and state == "failed":
            # A job he stopped: its ticket hears that it has ended, as well as that he pressed Stop.
            ended = c.execute("select ticket_id from jobs where id = %s and result ? 'stop_asked'", (jid,)).fetchone()
            if ended and ended["ticket_id"]:
                store.append(c, S.console, ended["ticket_id"], "ticket.note",
                             {"text": f"The job {str(jid)[:8]} that the owner stopped has ended: stopped by the owner."})
        # A scheduled run that has ended cannot use an approval that comes later, and the
        # follow-up would run out of its context. Its open requests leave the waiting list.
        gone = c.execute("update approvals set state = 'withdrawn', decided_at = now(), "
                         "answer = 'withdrawn: the scheduled run that asked has ended' "
                         "where state = 'pending' and job_id = %s and exists "
                         "(select 1 from jobs where id = %s and kind = 'routine')", (jid, jid)).rowcount if n == 1 else 0
        if n == 1:      # its ticket hears how it ended, in this transaction; if that cannot be written, the sweep tries again
            job_ended(c, jid, state, d.get("result") or {})
        if n == 1:
            ses = str((d.get("result") or {}).get("session") or (d.get("result") or {}).get("session_id") or "")
            if ses:
                step_session(c, jid, ses, who)
    return {"ok": n == 1, **({"withdrawn": gone} if gone else {})}


def step_session(c: psycopg.Connection, jid, session: str, runner: str) -> int:
    """A step he approved while its job ran, before that job's tool had said its session: it learns the session now,
    so it resumes that session on that machine instead of starting a fresh one (a review of 0.9.88)."""
    return c.execute("update jobs set payload = payload || jsonb_build_object('resume_session', %s::text), runner = %s "
                     "where state = 'queued' and kind = 'call' and payload ? 'approval' and not payload ? 'resume_session' "
                     "and %s = any(links)", (session[:300], runner, f"job:{jid}")).rowcount


def handed_back(c: psycopg.Connection, jid: uuid.UUID, state: str, result: dict) -> uuid.UUID | None:
    """Work the chief handed on (sut handoff) has ended: the chief is told in the thread it handed it from, and given a
    turn there to move it on, so a stage does not wait for the owner or anyone else to notice (0.9.88). Only the first
    turn of a handed thread, the one the handoff queued, reports back, and a step of that turn the owner approved at the
    check (0.9.89: the chief asked for a push, he approved it, and the step's end reached nobody); the setting
    handoff_wakes_chief turns it off."""
    if not settings.handoff_wakes_chief():
        return None
    j = c.execute("select agent, payload from jobs where id = %s", (jid,)).fetchone()
    h = (j["payload"] or {}).get("handoff") if j else None
    if not isinstance(h, dict) or not h.get("by"):
        return results_come_back(c, jid)
    if state == "done" and under_way(c, jid):
        return None         # it waits for work it asked of others: its turn after that reports, once
    chief, src = str(h["by"]), str(h.get("from") or f"agent/{h['by']}")      # else the chief's own first thread
    m = THREAD_NAME.fullmatch(src)
    if not m or m.group(1) != chief or chief not in profiles.all_profiles():
        return None
    thread = str((j["payload"] or {}).get("thread") or (j["payload"] or {}).get("reply_thread") or "")
    # the agent's whole answer, as it said it in its thread (the job's result keeps only the start of it)
    reply = uuid.uuid5(uuid.UUID(str(jid)), "reply")          # the id the runner gives the job's own answer
    last = c.execute("select body from messages where id = %s and sender = %s and thread = %s",
                     (reply, j["agent"], thread)).fetchone() if thread and state == "done" else None
    full = str(last["body"] or "") if last else ""          # a message's text is stored as it was said
    said = (full or str(result.get("said") or result.get("error") or "")).strip()
    if len(said) > 20000:       # the end of a long report says how it ended: kept, with the start
        said = said[:12000] + "\n\n[... the middle of the report is in its thread ...]\n\n" + said[-8000:]
    text = (f"{j['agent']} has {'finished' if state == 'done' else 'stopped, failed,'} the work you handed on"
            + (f" ([its thread]({thread_page(thread)}))" if thread else "") + ":\n\n" + (said or "nothing was said")
            + "\nMove it on: start the next step, hand it to whoever does it, or tell the owner what waits on him."
            + say_where(c, [(j["payload"] or {}).get("for_ticket")]) + BACK_RULE)
    home = str((j["payload"] or {}).get("home") or src)
    turn = turn_to_follow(c, home, chief)
    if turn is None:
        return None
    msg = store.say(c, S.console, chief, src, text)
    tid = str((j["payload"] or {}).get("for_ticket") or "")
    return store.enqueue_job(c, "console", "talk", agent=chief, runner=profiles.all_profiles()[chief].runner or None,
                             payload={"thread": src, "message": str(msg["id"]), "handed_back": str(jid), "home": home, "after_turn": turn,
                                      **({"for_ticket": tid} if tid else {})},
                             job_id=uuid.UUID(str(msg["id"])))


BACK_RULE = (" You are the one who speaks to him about this work. If there is something he should know or decide now, say it in a "
             "few sentences, with the result first. If there is not, answer only: NOTHING")
COMES_BACK_MOST = 12        # turns the console starts by itself for one thread of his after his last word in it


def say_where(c: psycopg.Connection, tids: list) -> str:
    """Told to an agent that gets a result back: which tickets the work was on stand open with nothing saying where they
    stand. An agent that answers only in its thread leaves them so, and they come back (1.3.2)."""
    if not settings.ended_work_to_chief():
        return ""
    left = [r["id"] for r in c.execute("select id from tickets where id = any(%s) and status = 'open' order by id",
                                       (sorted({str(t) for t in tids if t}),)).fetchall()]
    return (f" Still open: {', '.join(left)}. Before you end, set on the ticket itself where it stands (closed with proof, set to "
            "wait, or put to the owner when the decision is his), or give its next step to an agent." if left else "")


def under_way(c: psycopg.Connection, jid) -> bool:
    """Whether work this job asked of others has not ended yet: a job of it is there, or a request of one waits for his
    answer (the agent that asked is not started to say only that he has been asked: the card says it)."""
    return c.execute("select 1 from jobs j where j.payload->>'asked_in' = %s and j.kind = 'call' and (j.state in ('queued', 'claimed') or exists "
                     "(select 1 from approvals a where a.job_id = j.id and a.state = 'pending')) limit 1", (str(jid),)).fetchone() is not None


def results_left(c: psycopg.Connection) -> int:
    """Once a minute: called work that ended while something of it still waited (a request he has refused since, or that
    was withdrawn) goes back to the agent that asked, as it would have at its end."""
    return sum(1 for r in c.execute("select id from jobs where kind = 'call' and payload ? 'asked_in' and payload ? 'home' and state in ('done', 'failed') "
                                    "and finished_at > now() - interval '1 day' order by finished_at").fetchall() if results_come_back(c, r["id"]))


def owner_turn(c: psycopg.Connection, home: str) -> str:
    """His last word in a thread, as the id of that message ("" when he has said nothing there). By place; a message
    of this very transaction has no place yet and is later than all that have."""
    r = c.execute("select i.id from message_index i join messages m on m.recorded_at = i.recorded_at and m.id = i.id "
                  "where i.thread = %s and m.sender = 'owner' order by i.pos desc nulls first, i.seq desc limit 1", (home,)).fetchone()
    return str(r["id"]) if r else ""


def turns_by_itself(c: psycopg.Connection, home: str, turn: str | None = None) -> int:
    """The turns the console started for a thread of his since his last word in it. Each such turn says which word of
    his it follows (`after_turn`, read when the turn is queued). It was told by times: the turn's from the start of
    the transaction that queued it, his word's from its own, and a turn queued by a transaction that began before his
    word and saw it was counted as before it. A turn from before `after_turn` is still told by its time."""
    return c.execute("select count(*) as n from jobs where kind = 'talk' and created_by = 'console' and payload ? 'handed_back' and "
                     "payload->>'home' = %s and (payload->>'after_turn' = %s or (not payload ? 'after_turn' and created_at > "
                     "coalesce((select max(recorded_at) from messages where thread = %s and sender = 'owner'), 'epoch')))",
                     (home, owner_turn(c, home) if turn is None else turn, home)).fetchone()["n"]


def turn_to_follow(c: psycopg.Connection, home: str, voice: str) -> str | None:
    """For a turn the console is about to start by itself in a thread of his: the word of his it follows (the id of
    his last message there, "" when he has said nothing), or None when the agents have had their turns since that
    word. Agents that answer each other could go on for ever: after so many turns since his last word he is told,
    once. His last word is read once, here, and the turn that is then queued is tagged with what this returns: read a
    second time when the job is queued, it could be a later word than the one the allowance was counted for."""
    turn = owner_turn(c, home)
    n = turns_by_itself(c, home, turn)
    # told already since his last word: of his words and these lines, the last one in the thread is such a line
    last = c.execute("select m.sender from message_index i join messages m on m.recorded_at = i.recorded_at and m.id = i.id "
                     "where i.thread = %s and (m.sender = 'owner' or (m.sender = %s and m.body like 'The agents have passed this work%%')) "
                     "order by i.pos desc nulls first, i.seq desc limit 1", (home, S.console.name)).fetchone()
    if n >= COMES_BACK_MOST and not (last and last["sender"] == S.console.name):
        tell_owner_in(c, home, f"The agents have passed this work between them {n} times since your last word here, so I stopped it. "
                               f"Say how to go on, or ask {voice} where it stands.")
    return turn if n < COMES_BACK_MOST else None


def tell_owner_in(c: psycopg.Connection, thread: str, text: str) -> None:
    store.say(c, S.console, "owner", thread, text)
    S.push.notify(voice_of(thread).capitalize() or "Sutradhar", " ".join(text.split())[:300], thread_page(thread), tag=thread)


def results_come_back(c: psycopg.Connection, jid: uuid.UUID) -> uuid.UUID | None:
    """Work one agent asked of another, for something the owner began in a thread, has ended: when the one that asked is
    no longer at it, and nothing else it asked for is still under way, it gets one turn in its own thread with all of
    the results. Until 1.1.9 the answer lay in the other agent's thread: the asker waited in its run until a limit cut
    it, or nobody came back to it."""
    j = c.execute("select kind, agent, created_by, payload from jobs where id = %s", (jid,)).fetchone()
    p = (j or {}).get("payload") or {}
    home, at = str(p.get("home") or ""), str(p.get("asked_thread") or "")
    asker = voice_of(at)                    # whose thread it was asked from (a step of his yes is queued in the owner's name)
    if not j or j["kind"] != "call" or not home or not p.get("asked_in") or asker not in profiles.all_profiles() or not THREAD_NAME.fullmatch(at):
        return None
    was = c.execute("select state, finished_at, payload from jobs where id = %s for update", (p["asked_in"],)).fetchone()
    if not was or was["state"] in ("queued", "claimed") or under_way(c, p["asked_in"]):
        return None
    ended = c.execute("select id, agent, ticket_id, state, payload, result from jobs j where payload->>'asked_in' = %s and kind = 'call' and state in ('done', 'failed') "
                      "and finished_at >= %s and not exists (select 1 from jobs b where b.payload->'brought' ? j.id::text) order by finished_at",
                      (p["asked_in"], was["finished_at"])).fetchall()
    if not ended:
        return None
    turn = turn_to_follow(c, home, asker)
    if turn is None:
        return None
    parts = []
    # (the tickets of all it asked for in that run, also of what ended while it still ran: this turn is the one for them)
    asked = [x["tid"] for x in c.execute("select coalesce(ticket_id, payload->>'for_ticket') as tid from jobs where payload->>'asked_in' = %s "
                                         "and kind = 'call'", (p["asked_in"],)).fetchall()]
    for x in ended:
        m = c.execute("select body from messages where id = %s", (uuid.uuid5(x["id"], "reply"),)).fetchone()
        said = (str(m["body"]) if m else str((x["result"] or {}).get("said") or (x["result"] or {}).get("error") or "")).strip()
        step = bool((x["payload"] or {}).get("approval"))
        parts.append((f"{x['agent']} has {'carried out' if x['state'] == 'done' else 'stopped, failed, in'} the step the owner approved (he has read this under its card):\n\n" if step else
                      f"{x['agent']} has {'finished' if x['state'] == 'done' else 'stopped, failed,'} what you asked "
                      f"(“{_short((x['payload'] or {}).get('instruction') or '')}”):\n\n")
                     + (said[:12000] + "\n\n[... cut ...]\n\n" + said[-6000:] if len(said) > 18000 else said or "nothing was said"))
    msg = store.say(c, S.console, asker, at, "\n\n".join(parts) + "\n\nGo on with the work from here."
                    + say_where(c, asked) + (BACK_RULE if at == home else
                    f" Your answer goes to {voice_of(home)}, who speaks to the owner about this work: say what came of it and what is left."))
    q = was["payload"] or {}
    return store.enqueue_job(c, "console", "talk", agent=asker, runner=profiles.all_profiles()[asker].runner or None,
                             payload={"thread": at, "message": str(msg["id"]), "handed_back": str(jid), "brought": [str(x["id"]) for x in ended], "home": home, "after_turn": turn,
                                      **({"handoff": q["handoff"]} if isinstance(q.get("handoff"), dict) else {}),
                                      **({"for_ticket": q["for_ticket"]} if q.get("for_ticket") else {})},
                             job_id=uuid.UUID(str(msg["id"])))


LOOKS_ON_A_TICKET = 3       # looks an agent may set for itself on one ticket after the owner's last word on it


def look_again_on_ticket(c: psycopg.Connection, who: str, tid: str, when: dt.datetime, what: str) -> dict:
    """An agent working on a ticket is started again on it at the time it names (1.3.3). Until then its only way to
    come back to something was a reminder, and a reminder is said to the owner: he was the alarm clock of his agents.
    One look is set for a ticket by one agent at a time, and so many after his last word on it; then it must say
    where the work stands instead."""
    c.execute("select pg_advisory_xact_lock(hashtext(%s))", (f"later:{who}:{tid}",))     # two asks at once are taken one after the other
    his = c.execute("select coalesce(max(recorded_at), 'epoch') as at from events where ticket_id = %s and writer = %s", (tid, S.owner.name)).fetchone()["at"]
    n = c.execute("select count(*) as n from jobs where agent = %s and ticket_id = %s and payload ? 'later' and state <> 'cancelled' and created_at > %s",
                  (who, tid, his)).fetchone()["n"]
    if n >= LOOKS_ON_A_TICKET:
        raise HTTPException(409, f"you have looked again at {tid} {n} times by yourself since his last word on it: write on the ticket where it stands")
    c.execute("update jobs set state = 'cancelled', finished_at = now() where agent = %s and ticket_id = %s and state = 'queued' and payload ? 'later'", (who, tid))
    jid = store.enqueue_job(c, S.console.name, "call", agent=who, ticket=tid, runner=profiles.all_profiles()[who].runner or None, not_before=when,
                            payload={"later": what, "instruction": f"You set yourself to look at this on {when.strftime('%d %b, %H:%M')}: {what}\n\n"
                                     f"That time has come. Look now, go on with the work on {tid}, and write on the ticket what you found. "
                                     "Nobody else was told: what the owner must know or decide, you put on the ticket."})
    return {"id": str(jid), "due": when.strftime("%Y-%m-%d %H:%M %Z")}


@app.post("/api/later")
def api_look_again(ctx=Depends(signed)):
    """An agent that must wait for something (a check that runs at a set time, a build) ends its run and looks again at
    the time it names, in the same thread of his (`sut later`; 1.1.9). Until then it waited inside its run."""
    who, d = ctx
    what = " ".join(str(d.get("what") or "").split())[:1000]
    if not what:
        raise HTTPException(400, "say what to look at then")
    try:
        when = routines.parse_when(str(d.get("when", "")), dt.datetime.now(routines.zone()))
    except ValueError as e:
        raise HTTPException(400, str(e))
    with S.pool.connection() as c:
        mine = asking_job(c, who, d.get("job"))
        home = home_of(mine)
        p = (mine or {}).get("payload") or {}
        at = THREAD_NAME.fullmatch(str(p.get("thread") or p.get("reply_thread") or ""))
        if not home or not at or at.group(1) != who:
            tid = str((mine or {}).get("ticket_id") or "")
            if not tid:
                raise HTTPException(400, "sut later is for work the owner began in a thread, or for work on a ticket")
            return look_again_on_ticket(c, who, tid, when, what)
        turn = turn_to_follow(c, home, who)
        if turn is None:
            raise HTTPException(409, "this thread has had as many turns by itself as are allowed since his last word: tell him where it stands")
        # one look is set for a thread at a time: a new one takes the place of the one before it (a time set wrong)
        c.execute("update jobs set state = 'cancelled', finished_at = now() where agent = %s and state = 'queued' and payload ? 'later' and payload->>'thread' = %s",
                  (who, at.group(0)))
        msg = store.say(c, S.console, who, at.group(0), f"To look at on {when.strftime('%d %b, %H:%M')}: {what}\n\nThat time has come when you read this as your message. "
                        "Look now, and go on with the work." + (BACK_RULE if at.group(0) == home else ""))
        jid = store.enqueue_job(c, "console", "talk", agent=who, runner=profiles.all_profiles()[who].runner or None, not_before=when,
                                payload={"thread": at.group(0), "message": str(msg["id"]), "handed_back": "later", "home": home, "after_turn": turn, "later": what,
                                         **({"handoff": p["handoff"]} if isinstance(p.get("handoff"), dict) else {}),
                                         **({"for_ticket": p["for_ticket"]} if p.get("for_ticket") else {})}, job_id=uuid.UUID(str(msg["id"])))
    return {"id": str(jid), "due": when.strftime("%Y-%m-%d %H:%M %Z")}


@app.get("/api/approvals")
def api_approvals(ctx=Depends(signed)):
    with S.pool.connection() as c:
        rows = c.execute("select id, action_type, requested_by, requested_at, summary from approvals "
                         "where state = 'pending' order by requested_at").fetchall()
        steps: dict = {}
        for x in c.execute("select approval, n, action_type, summary from approval_acts where approval = any(%s) and dropped_at is null "
                           "order by n", ([r["id"] for r in rows],)):
            steps.setdefault(x["approval"], []).append({"n": x["n"], "type": x["action_type"], "summary": x["summary"]})
    return {"approvals": [{"id": str(r["id"]), "type": r["action_type"], "by": r["requested_by"],
                           "at": r["requested_at"].isoformat(), "summary": r["summary"], "steps": steps.get(r["id"], [])} for r in rows]}


@app.post("/api/approvals/{aid}/withdraw")
def api_withdraw(aid: uuid.UUID, ctx=Depends(signed)):
    """The writer that asked takes its own request back. Nobody else's."""
    who, d = ctx
    why = " ".join(str(d.get("why", "")).split())[:300]
    if not why:
        raise HTTPException(400, "say why")
    step = str(d.get("step") or "")
    with S.pool.connection() as c:
        if step:            # one step of a card: the others stay, and the card he saw is no longer this one
            if not c.execute("select 1 from approvals where id = %s and requested_by = %s and state = 'pending' for update", (aid, who)).fetchone() \
                    or not re.fullmatch(r"[0-9]{1,4}", step) or not c.execute(
                        "update approval_acts set dropped_at = now(), dropped_by = %s where approval = %s and n = %s and dropped_at is null",
                        (who, aid, int(step))).rowcount:
                raise HTTPException(404, "no waiting request of yours has that step")
            left = c.execute("select max(needed) as needed from approval_acts where approval = %s and dropped_at is null", (aid,)).fetchone()["needed"]
            if left:
                c.execute("update approvals set version = version + 1, needed = %s, confirmations = 0 where id = %s", (left, aid))
                return {"ok": True}
        n = c.execute("update approvals set state = 'withdrawn', decided_at = now(), answer = %s "
                      "where id = %s and requested_by = %s and state = 'pending'",
                      (f"withdrawn by {who}: {why}", aid, who)).rowcount
    if not n:
        raise HTTPException(404, "no waiting request of yours has that id")
    return {"ok": True}


@app.post("/api/runs")
def api_run_start(ctx=Depends(signed)):
    who, d = runner_only(ctx[0]), ctx[1]
    with S.pool.connection() as c:
        c.execute("insert into runs (id, job_id, ticket_id, agent, runner, cli, model, cwd) "
                  "values (%s, %s, %s, %s, %s, %s, %s, %s) on conflict (id) do nothing",
                  (d["id"], d.get("job_id"), d.get("ticket") or None, d.get("agent"), who,
                   d["cli"], d.get("model") or None, d.get("cwd") or None))
    return {"ok": True}


@app.post("/api/runs/{rid}/end")
def api_run_end(rid: uuid.UUID, ctx=Depends(signed)):
    who, d = runner_only(ctx[0]), ctx[1]
    with S.pool.connection() as c:
        run = c.execute("update runs set ended_at = now(), exit_code = %s, summary = %s, transcript_path = %s, "
                        "model = coalesce(%s, model) "         # the model the CLI says it used, where it says
                        "where id = %s and runner = %s returning cli, model, started_at",
                        (d.get("exit_code"), (d.get("summary") or "")[:2000], d.get("transcript_path"),
                         str(d.get("model") or "")[:80] or None, rid, who)).fetchone()
        # A run that succeeded: its tool can run. If the record had it out, it is back (migration 0026).
        if run and d.get("exit_code") == 0:
            came = availability.worked(c, who, run["cli"], str(run["model"] or ""), "run", started=run["started_at"])
            if came:
                came_back(c, who, run["cli"], came, "a run on it succeeded")
    return {"ok": True}


def came_back(c, runner: str, cli: str, models: list[str], how: str) -> dict:
    """A tool the record had out can run again (`how`: what showed it). Work held for it starts now, a review that
    waits is chosen again, a carry the owner set for it ends (its work goes back to it), and the owner is told once."""
    account = "" in models
    named = [m for m in models if m]
    # Models of this tool whose own limit still stands (a Fable weekly limit outlives the account's 5-hour one).
    still = {r["model"] for r in c.execute("select model from tool_state where runner = %s and cli = %s and model <> '' "
                                           "and state <> 'usable' and coalesce(until, now() + interval '1 second') > now()",
                                           (runner, cli)).fetchall()}
    # The account back starts every job held for this tool whose model has no limit of its own still standing: a job
    # holds the model its run used, though an account-wide limit is recorded on the account alone. A model back
    # starts work held for that model.
    held = c.execute("select id, coalesce(result->>'held_model', '') as model from jobs "
                     "where state = 'queued' and not_before > now() and result->>'held_by' = %s and result->>'held_cli' = %s",
                     (runner, cli)).fetchall()
    go = [j["id"] for j in held if availability.short(j["model"]) in named
          or (account and availability.short(j["model"]) not in still)]
    released = c.execute("update jobs set not_before = now() where id = any(%s)", (go,)).rowcount if go else 0
    # A review that waits is asked again who can do it: this tool may be the one it waited for.
    c.execute("update jobs set not_before = now() where kind = 'codereview' and state = 'queued' and not_before > now()")
    rules = carries()
    # A carry set for one model ends when that model is back, or when the account is back and the model has no limit
    # of its own still standing (a Fable weekly limit outlives the account's 5-hour one).
    ended = [r for r in rules if r.get("cli") == cli and (availability.short(str(r.get("model") or "")) in named or (
        account and availability.short(str(r.get("model") or "")) not in still))]
    if ended:
        save_carries([r for r in rules if r not in ended])
    for key in [k for k in TOLD_LIMIT if k[:2] == (runner, cli)]:
        TOLD_LIMIT.pop(key, None)                   # a later limit is told again
    name = tool_words(cli, named[0] if len(named) == 1 and not account else "")
    tell_owner(c, "", f"{name} can run again on {runner}: {how}."
               + (f" {released} held job{'s' if released != 1 else ''} start{'s' if released == 1 else ''} now." if released else "")
               + (" Work you had carried on with " + ", ".join(sorted({str(r.get('tool')) for r in ended})) + " goes back to it."
                  if ended else ""),
               title=f"{name} is back on {runner}", tag=f"limit-{runner}-{cli}-{named[0] if named else ''}")
    return {"released": released, "carries_ended": len(ended)}


@app.post("/api/probes/due")
def api_probes_due(ctx=Depends(signed)):
    """The test calls this runner should make now (tools out of credits, broken, or past their reset)."""
    who = runner_only(ctx[0])
    with S.pool.connection() as c:
        return {"due": [{"cli": r["cli"], "model": r["model"], "state": r["state"]} for r in availability.due(c, who)]}


@app.post("/api/probes/result")
def api_probe_result(ctx=Depends(signed)):
    """What a runner's test call found, from the tool's own report: ok, credits, limited (with minutes) or broken."""
    who, d = runner_only(ctx[0]), ctx[1] or {}
    cli, model = str(d.get("cli") or "")[:20], str(d.get("model") or "")[:40]
    outcome = str(d.get("outcome") or "")
    if cli not in TOOLS_OFFERED or outcome not in ("ok", "credits", "limited", "broken", "unsure"):
        raise HTTPException(400, "a tool and an outcome of ok, credits, limited, broken or unsure")
    try:
        minutes = max(1, min(int(d.get("minutes") or 30), 8 * 1440))
    except (TypeError, ValueError):
        minutes = 30
    with S.pool.connection() as c:
        came = availability.probed(c, who, cli, model, outcome, minutes, " ".join(str(d.get("said") or "").split())[:500])
        if came:
            came_back(c, who, cli, came, "a test call to it answered")
    return {"ok": True, "back": came}


@app.get("/api/now")
def api_now(ctx=Depends(signed)):
    """What is in flight, from the ledger and what the runners said: `sut now` prints it, and the in-flight part of an
    installation's NOW.md is made from it, so it is never written by hand by two writers at once."""
    utc = lambda v: v.astimezone(dt.timezone.utc).isoformat() if isinstance(v, dt.datetime) else None
    machines = sorted(set(SEEN) | set(RUNNER_VERSIONS) | set(runner_names()))
    with S.pool.connection() as c:
        running = c.execute("select id, agent, kind, ticket_id, claimed_by, claimed_at, result->>'step' as step, "
                            "result->>'ran_model' as model from jobs where state = 'claimed' order by claimed_at").fetchall()
        # held for a limit or credits, or waiting for a usage window; a reminder set for later is not held
        held = c.execute("select id, agent, kind, ticket_id, not_before, coalesce(result->>'held', result->>'waits_window') as why, "
                         "case when result ? 'waits_window' then 'window' else result->>'held_how' end as how "
                         "from jobs where state = 'queued' and not_before > now() and (result ? 'held' or result ? 'waits_window') "
                         "order by not_before").fetchall()
        reviews = c.execute("select ticket_id, base, head, since, kind, state, verdict, tool, model, "
                            "coalesce(done_at, created_at) as at from code_reviews where state in ('waiting', 'running') "
                            "or coalesce(done_at, created_at) > now() - interval '3 days' order by at").fetchall()
        # as routing acts on it: a limit past its reset keeps nothing back (as /api/tools says)
        tools = c.execute("select runner, cli, model, state, until from tool_state where state <> 'usable' "
                          "and not (state = 'limited' and coalesce(until, now()) <= now()) order by runner, cli, model").fetchall()
        approvals = c.execute("select id, requested_by, summary from approvals where state = 'pending' "
                              "order by requested_at").fetchall()
        waiting = c.execute("select count(*) as n from tickets where status = 'waiting-owner' and " + not_later()).fetchone()["n"]
        recent = c.execute("select id, title from tickets where status = 'waiting-owner' and updated_at > now() - "
                           "interval '7 days' order by updated_at desc limit 25").fetchall()
        recent_total = c.execute("select count(*) as n from tickets where status = 'waiting-owner' and updated_at > now() - "
                                 "interval '7 days'").fetchone()["n"]
        # tickets that came back with nothing saying where they stand, and are with the chief (1.3.2)
        chiefs = c.execute("select j.agent, j.ticket_id, j.state, j.created_at, t.title, j.payload->'came_back'->>'times' as times "
                           "from jobs j join tickets t on t.id = j.ticket_id where j.payload ? 'came_back' "
                           "and j.state in ('queued', 'claimed') order by j.created_at").fetchall()
        releases = c.execute("select id, title, status from tickets where status not in ('done', 'dropped') "
                             "and title ~ '(^|[^0-9A-Za-z.])[vV]?[0-9]+\\.[0-9]+\\.[0-9]+($|[^0-9.])' order by id").fetchall()
    return {"at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "console": {"version": about.VERSION, "commit": about.commit()},
            "machines": [{"runner": m, "version": RUNNER_VERSIONS.get(m, ""), "commit": RUNNER_COMMITS.get(m, ""),
                          "seen": utc(dt.datetime.fromtimestamp(SEEN[m], dt.timezone.utc)) if m in SEEN else None}
                         for m in machines],
            "releases": [dict(r) for r in releases],
            "with_chief": [{"ticket": r["ticket_id"], "title": r["title"], "agent": r["agent"], "state": r["state"],
                            "times": int(r["times"] or 1), "since": utc(r["created_at"])} for r in chiefs],
            "running": [{"id": str(r["id"]), "agent": r["agent"], "kind": r["kind"], "ticket": r["ticket_id"] or "",
                         "runner": r["claimed_by"] or "", "since": utc(r["claimed_at"]), "step": r["step"] or "",
                         "model": r["model"] or ""} for r in running],
            "held": [{"id": str(r["id"]), "agent": r["agent"], "kind": r["kind"], "ticket": r["ticket_id"] or "",
                      "until": utc(r["not_before"]), "why": r["why"] or "", "how": r["how"] or ""} for r in held],
            "reviews": [{"ticket": r["ticket_id"], "range": f"{(r['since'] or r['base'])[:7]}..{r['head'][:7]}",
                         "kind": r["kind"], "state": r["state"], "verdict": r["verdict"], "by": tool_words(r["tool"], r["model"]),
                         "at": utc(r["at"])} for r in reviews],
            "tools": [{"runner": r["runner"], "cli": r["cli"], "model": r["model"], "state": r["state"],
                       "until": utc(r["until"])} for r in tools],
            "owner": {"approvals": [{"id": str(r["id"]), "by": r["requested_by"], "summary": r["summary"]} for r in approvals],
                      "waiting": waiting, "recent": [dict(r) for r in recent], "recent_total": recent_total}}


@app.get("/api/tools")
def api_tools(ctx=Depends(signed)):
    """Whether each tool can run now, on each machine, as the record says: what `sut tools` prints."""
    with S.pool.connection() as c:
        rows = availability.state_rows(c)
    local = lambda v: v.astimezone(routines.zone()) if isinstance(v, dt.datetime) else v     # the owner's clock
    now = dt.datetime.now(dt.timezone.utc)
    for r in rows:
        # What routing acts on: a limit past its reset keeps nothing back, whether or not a test has confirmed it yet.
        r["acts_as"], r["note"] = r["state"], ""
        if r["state"] == "limited" and (r["until"] is None or r["until"] <= now):
            r["acts_as"] = "usable"
            r["note"] = (f"you pressed Try now at {when_words(r['checked_at'])}; the next run decides" if r["source"] == "owner"
                         else f"its limit reset at {when_words(r['until'])}; not yet confirmed by a run or a test call")
    # what each tool says of itself, for `sut tools`: never the account's name, which is his page's
    seen = [{"runner": r, **{k: v.get(k) for k in ("cli", "installed", "signed_in", "ends_at", "plan", "version", "newest", "behind", "windows",
                                                   "usage_note", "at")}} for r, x in sorted(list(DESK.rows.items()), key=lambda i: i[0]) for v in list(x.values())]
    return {"tools": [jsonable({k: local(v) for k, v in r.items()}) for r in rows], "seen": seen}



# ---------------------------------------------------------------- the Tools page
# docs/TOOLS.md. What each machine's model CLIs are signed in as, until when, how much is used and which version runs;
# and the owner's presses: sign in again, update. The runner does them with the tool's own commands
# (sutradhar_agent/tools.py); what a sign-in shows, and the code he pastes, stays in memory (toolpage.py).
DESK = toolpage.Desk(auth.conf_dir() / "tools-seen.json")
TOOL_NAMES = {"claude": "Claude", "codex": "Codex", "grok": "Grok"}
LOOK_AGAIN = 600                # seconds after which opening the page asks the machines again


def machine_name(runner: str) -> str:
    """A runner's machine as he calls it: the server by its name, for the runner that works on the server."""
    mine = settings.file_id()
    return settings.server() if mine and RUNNER_FILE_ID.get(runner) == mine else short_runner(runner)


def plan_words(plan: str) -> str:
    """"max_20x" as Max 20x, "team" as Team."""
    return " ".join(plan.replace("_", " ").split()).capitalize()


def window_words(w: dict) -> str:
    span = {"weekly": "This week", "5-hour": "This 5-hour window"}.get(w["window"], w["window"].capitalize() or "Now")
    return span + (f", {w['model']}" if w["model"] else ", all models" if w["window"] == "weekly" else "")


def day_words(ts: float) -> str:
    return when_words(dt.datetime.fromtimestamp(ts, dt.timezone.utc)) if ts else ""


def window_view(w: dict, now: float) -> dict:
    over = bool(w["resets_at"] and w["resets_at"] <= now)
    return {**w, "words": window_words(w), "over": over, "full": w["pct"] >= round(limits.WARN_AT * 100),
            "when": "" if over else day_words(w["resets_at"]) or w["resets"]}


def fullest_window(cli: str, now: float) -> dict | None:
    """For the owner's menu: the fullest window a tool itself told of in the last day, over all machines."""
    best = None
    for runner, rows in list(DESK.rows.items()):
        r = rows.get(cli) or {}
        if not r.get("signed_in") or now - r.get("at", 0) > 86400:
            continue
        for w in r.get("windows") or []:
            if (w["resets_at"] and w["resets_at"] <= now) or (best and w["pct"] <= best["pct"]):
                continue
            best = {"cli": cli, "model": w["model"], "window": w["window"], "runner": runner, "used": w["pct"] / 100, "pct": w["pct"],
                    "warn": w["pct"] >= round(limits.WARN_AT * 100), "resets": day_words(w["resets_at"]) or w["resets"]}
    return best


def sign_ins_now() -> list[dict]:
    """The line at the top of every page for a sign-in that has ended or is about to."""
    return [{**e, "href": f"/tools#{short_runner(e['runner'])}-{e['cli']}", "text": f"{TOOL_NAMES[e['cli']]} is signed out on {machine_name(e['runner'])}, so it does no work there." if e["out"]
             else f"{TOOL_NAMES[e['cli']]}'s sign-in on {machine_name(e['runner'])} ends {day_words(e['ends_at'])}."}
            for e in DESK.ending(settings.get("signin_notice_days"))]


def its_own_word(who: str, row: dict) -> None:
    """What a tool itself says of its account's windows stands in place of what a run of it reported earlier: that can
    be of another account, signed out since, and its "90%" stood on every page until its own reset (1.2.1). Not when
    the tool could not be read this time: the figures on its row are then those of the last look, and a run since may
    know better."""
    if row.get("unread"):
        return
    said = {w["window"]: w for w in row.get("windows") or [] if not w["model"] and w["resets_at"]}
    changed: dict[str, list] = {}
    for (r, cli, model, win), w in list(WINDOWS.items()):
        if (r, cli) == (who, row["cli"]) and win in said and account_window(cli, win):
            own = {"used": said[win]["pct"] / 100, "resets_at": said[win]["resets_at"], "stopped": w["stopped"] and said[win]["pct"] >= 100}
            if own != w:
                WINDOWS[(r, cli, model, win)] = own
                changed.setdefault(model, [])
    with S.pool.connection() as c:
        for model in changed:
            availability.seen_windows(c, who, row["cli"], model, [{"window": win, **w} for (r, cli, m, win), w in list(WINDOWS.items())
                                                                  if (r, cli, m) == (who, row["cli"], model)])


def tell_sign_ins() -> None:
    """On his phone, once for each sign-in: that it ends soon, and that it has ended."""
    for e in DESK.to_tell(settings.get("signin_notice_days")):
        where, tool = machine_name(e["runner"]), TOOL_NAMES[e["cli"]]
        S.push.notify(f"{tool} is signed out on {where}" if e["out"] else f"{tool}'s sign-in on {where} ends {day_words(e['ends_at'])}",
                      "Sign in again on the Tools page.", "/tools", tag=f"signin-{e['runner']}-{e['cli']}")


def ask_view(a: dict | None) -> dict | None:
    """A press as the page shows it. `stamp` changes whenever what is shown does."""
    if not a:
        return None
    a = {**a, "given": "", "name": TOOL_NAMES[a["cli"]], "where": machine_name(a["runner"]), "live": a["state"] in toolpage.LIVE}
    a["back"] = a.get("before") if a["what"] == "update" and a["state"] == "done" and a.get("proven") is False and a.get("before") != a.get("after") else ""
    a["stamp"] = f"{a['id'][:8]}-{a['state']}-{a['jobs']}-{int(a['pasted'])}-{int(a['stop'])}"
    return a


def tools_view() -> dict:
    """The page: his subscriptions once each, however many machines use them, then each machine with its tools."""
    now, subs, places = time.time(), {}, []
    names = sorted(runner_names(), key=lambda r: (machine_name(r) != settings.server(), machine_name(r)))
    for runner in names:
        seen, rows, state = DESK.rows.get(runner) or {}, [], runner_state(runner)
        for cli in TOOLS_OFFERED:
            r = seen.get(cli)
            if not r or not r.get("installed"):
                continue
            ask = ask_view(DESK.of(runner, cli))
            ended = r["signed_in"] is False or 0 < r["ends_at"] <= now
            rows.append({**r, "name": TOOL_NAMES[cli], "ask": ask, "out": ended, "ends": day_words(r["ends_at"]),
                         "soon": not ended and 0 < r["ends_at"] and r["ends_at"] - now < settings.get("signin_notice_days") * 86400,
                         "stamp": f"{int(r['at'])}-{state}-{ask['stamp'] if ask else ''}"})
            if ended or r["signed_in"] is None:
                continue
            sub = subs.setdefault((TOOLS_OFFERED.index(cli), r["account"].lower(), r["workspace"].lower()),
                                  {"name": TOOL_NAMES[cli], "cli": cli, "account": r["account"], "plan": "", "workspace": r["workspace"], "on": [], "at": 0, "windows": [], "note": ""})
            sub["on"].append(machine_name(runner))
            sub["plan"] = sub["plan"] or plan_words(r["plan"])
            # the same subscription on two machines has one usage: the machine that asked last says it
            if r["windows"] and (r["at"] > sub["at"] or not sub["windows"]):
                sub.update(windows=[window_view(w, now) for w in r["windows"]], at=r["at"], note="")
            elif not sub["windows"]:
                sub["note"] = r["usage_note"]
        places.append({"runner": runner, "name": machine_name(runner), "state": state, "rows": rows, "looking": state == "awake" and DESK.looking(runner),
                       "at": min((r["at"] for r in rows), default=0)})
    subs = [{**s, "stamp": f"{int(s['at'])}-{len(s['on'])}"} for _, s in sorted(subs.items())]
    for p in places:
        p["asked"] = day_words(p["at"])
    return {"subs": subs, "places": places,
            "moving": any(p["looking"] or any(r["ask"] and r["ask"]["live"] for r in p["rows"]) for p in places)}


@app.get("/tools", response_class=HTMLResponse)
def tools_page(request: Request, problem: str = "", _: str = Depends(owner)):
    for r in runner_names():
        DESK.want_look(r, LOOK_AGAIN)       # what is shown is at most ten minutes old once the machines have answered
    return page(request, "tools.html", problem=PASTE_PROBLEMS.get(problem, ""), **tools_view())


@app.get("/tools/part", response_class=HTMLResponse)
def tools_part(request: Request, _: str = Depends(owner)):
    """The page's moving part, which its script asks for again while something is under way."""
    out = templates.TemplateResponse(request, "_tools.html", tools_view())
    out.headers["Cache-Control"] = "no-store"
    return out


def tool_of_his(runner: str, cli: str) -> dict:
    row = (DESK.rows.get(runner) or {}).get(cli)
    if runner not in runner_names() or not row or not row.get("installed"):
        raise HTTPException(400, "that tool is not on that machine")
    return row


PASTE_PROBLEMS = toolpage.PASTE_PROBLEMS


@app.post("/tools/look")
def tools_look(request: Request, _: str = Depends(owner)):
    for r in runner_names():
        DESK.want_look(r)
    return RedirectResponse("/tools", status_code=303)


@app.post("/tools/press")
def tools_press(request: Request, runner: str = Form(...), cli: str = Form(...), what: str = Form(...), version: str = Form(""),
                _: str = Depends(owner)):
    """His press: one of two fixed things. A version is named only to put back the one his last update replaced."""
    tool_of_his(runner, cli)
    if what not in ("signin", "update"):
        raise HTTPException(400, "there is no such press")
    if version:
        last = ask_view(DESK.of(runner, cli))
        if what != "update" or not last or last["back"] != version:
            raise HTTPException(400, "that version is not the one the last update replaced")
    DESK.press(runner, cli, what, version)
    logs.line(f"tools: the owner pressed {what} for {cli} on {runner}")
    return RedirectResponse(f"/tools#{short_runner(runner)}-{cli}", status_code=303)


@app.post("/tools/code")
def tools_code(request: Request, id: str = Form(...), code: str = Form(""), _: str = Depends(owner)):  # noqa: A002
    why = DESK.paste(id, code)
    return RedirectResponse("/tools" + (f"?problem={next(k for k, v in PASTE_PROBLEMS.items() if v == why)}" if why else ""), status_code=303)


@app.post("/tools/stop")
def tools_stop(request: Request, id: str = Form(...), _: str = Depends(owner)):  # noqa: A002
    DESK.stop(id)
    return RedirectResponse("/tools", status_code=303)


@app.post("/api/tools/wanted")
def api_tools_wanted(ctx=Depends(signed)):
    """What the owner wants of this runner's tools now: which to look at, and his presses, each handed out once."""
    who = runner_only(ctx[0])
    return {"look": DESK.look_due(who, settings.get("tools_look_hours")), "asks": DESK.take(who), "catch": DESK.catching(who)}


@app.post("/api/tools/look")
def api_tools_look(ctx=Depends(signed)):
    who, d = runner_only(ctx[0]), ctx[1] or {}
    kept = DESK.saw(who, d.get("row"), ZoneInfo)[1]
    if not kept:
        raise HTTPException(400, "row must say what one tool is")
    logs.line(look_line(who, d["row"]))
    its_own_word(who, kept)
    return {"ok": True}


def look_line(who: str, row: dict) -> str:
    """What one tool answered when a machine asked it about itself, for the log: whether it is there, what it said of
    its sign-in this time (not what was known before), its version, whether its usage was read, and a problem it
    named. Never the account, the plan or an address: a search for why a page said "signed out" needs the answer,
    not who is signed in."""
    cli = str(row.get("cli") or "")[:20]
    if not row.get("installed"):
        return f"tools: {cli} on {who}: not installed"
    said = {True: "signed in", False: "not signed in"}.get(row.get("signed_in"), "it did not say whether it is signed in")
    windows = row.get("windows") if isinstance(row.get("windows"), list) else []
    parts = [said, f"version {str(row.get('version') or 'not read')[:30]}",
             f"usage read ({len(windows)} window{'' if len(windows) == 1 else 's'})" if windows else "usage not read"]
    if row.get("problem"):
        parts.append("problem: " + re.sub(r"\S+@\S+", "(an address)", " ".join(str(row["problem"]).split()))[:160])
    return f"tools: {cli} on {who}: " + ", ".join(parts)


@app.post("/api/tools/ask")
def api_tools_ask(ctx=Depends(signed)):
    """A runner at a press asks whether he stopped it, and for the code he pasted: given once, never kept."""
    return DESK.asked(runner_only(ctx[0]), (ctx[1] or {}).get("id"))


@app.post("/api/tools/caught")
def api_tools_caught(ctx=Depends(signed)):
    """A runner on another machine caught the address a browser was sent to at the end of a sign-in (toolpage.Desk.caught):
    given to the signing machine as if he had pasted it, never kept."""
    d = ctx[1] or {}
    return {"ok": DESK.caught(runner_only(ctx[0]), d.get("id"), d.get("address"))}


@app.post("/api/tools/said")
def api_tools_said(ctx=Depends(signed)):
    """How a press goes. When a sign-in is complete he is told on his phone as whom, so that one he did not make would
    be seen; and the work held for that tool may start."""
    who, d = runner_only(ctx[0]), ctx[1] or {}
    a = DESK.said(who, d)
    if not a:
        raise HTTPException(409, "that press is over")
    if a["state"] in ("done", "failed") and isinstance(d.get("row"), dict) and d["row"].get("cli") == a["cli"]:
        was, now = DESK.saw(who, d["row"], ZoneInfo)
        if now:
            its_own_word(who, now)
        if a["state"] == "done" and a["what"] == "signin" and now:
            tool, where = TOOL_NAMES[a["cli"]], machine_name(who)
            before = str((was or {}).get("account") or "")
            changed = bool(before and now["account"] and before.lower() != now["account"].lower())
            a["changed_from"] = before if changed else ""
            S.push.notify(f"{tool} is signed in on {where}" + (" to another account" if changed else ""),
                          (f"As {now['account']}" if now["account"] else "Done") + (f", until {day_words(now['ends_at'])}" if now["ends_at"] else "")
                          + (f". It was {before}." if changed else "."), "/tools", tag=f"signin-{who}-{a['cli']}", urgent=changed)
            with S.pool.connection() as c:
                let_go(c, who, a["cli"], all_models=True)
    return {"ok": True}


# ---------------------------------------------------------------- session archive

@app.get("/api/transcripts/size")
def api_transcript_size(tool: str, path: str, ctx=Depends(signed)):
    who = runner_only(ctx[0])
    try:
        return {"size": archive.size(who, tool, path)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/transcripts/append")
def api_transcript_append(tool: str, path: str, offset: int, restart: int = 0, ctx=Depends(signed_raw)):
    """Raw bytes of a transcript, to be added at `offset`. 409 with the real size if the
    archive is somewhere else, so the runner can pick up from there."""
    who, data = runner_only(ctx[0]), ctx[1]
    try:
        ok, size = archive.append(who, tool, path, offset, data, restart == 1, whole=restart == 2)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not ok:
        return JSONResponse({"size": size}, status_code=409)
    with S.pool.connection() as c:
        c.execute("insert into transcripts (runner, tool, path, bytes) values (%s, %s, %s, %s) "
                  "on conflict (runner, tool, path) do update set bytes = excluded.bytes, last_at = now()",
                  (who, tool, path.replace("\\", "/"), size))
    return {"size": size}


# ---------------------------------------------------------------- the laptop: working copy and snapshots

def backups_dir() -> Path:
    return Path(os.environ.get("NG_NEXT_SUTRADHAR_BACKUPS", Path.home() / "sutradhar" / "backups" / "nightly"))


@app.get("/api/sync")
def api_sync(since: str = "", ctx=Depends(signed)):
    """What a working copy needs: tickets changed since the cursor, as ledger-format files,
    and the agent profiles and rules as they are on the server."""
    runner_only(ctx[0])
    try:
        when = dt.datetime.fromisoformat(since) if since else None
    except ValueError:
        raise HTTPException(400, "bad cursor")
    with S.pool.connection() as c:
        rows = export.all_rendered(c, when)
        ids = [r["id"] for r in c.execute("select id from tickets order by id")]
    cursor = max((r["updated_at"] for r in rows), default=when)
    files = []
    data = profiles.data_dir()
    for folder in ("agents", "rules"):
        if (data / folder).is_dir():
            for f in sorted((data / folder).glob("*.md")):
                files.append({"path": f"{folder}/{f.name}", "text": f.read_text(encoding="utf-8")})
    with S.pool.connection() as c:
        gate = {r["action_type"]: r["treatment"] if r["treatment"] != "never ask" else rule_for(c, r["action_type"])[0]
                for r in c.execute("select action_type, treatment from risk_rules").fetchall()}
        # a machine that cannot reach the server asks nobody: where a sentence of his wants him asked, and for what is
        # asked every time, no "never ask" goes with it
        told = {k for r in c.execute("select kinds from owner_rules where state = 'kept' and effect = 'ask'") for k in r["kinds"]}
        gate.update({k: "always ask" for k in {*PLAIN_ACTIONS, *gate, *his_words.ALWAYS} if his_words.always(k) or any(k == x or k.startswith(x + ".") for x in told)
                     if (gate.get(k) or gate.get(k.split(".")[0])) == "never ask"})
    # The installation's model catalog, so every runner chooses from the same one: None when the server keeps none
    # (a runner then uses its own or the shipped one), and a reason when it keeps one that cannot be read, so a runner
    # keeps the copy it has rather than taking a broken file for "none".
    catalog, catalog_bad = None, routing.catalog_unreadable()
    if (data / "models.json").exists() and not catalog_bad:
        catalog = json.loads((data / "models.json").read_text(encoding="utf-8"))
    return {"cursor": cursor.isoformat() if cursor else "", "ids": ids, "files": files, "gate": gate, "catalog": catalog,
            **({"catalog_unreadable": catalog_bad} if catalog_bad else {}),
            "settings": {"runner": ctx[0], "values": settings.for_runner(ctx[0])},
            "tickets": [{"id": r["id"], "last_seq": r["last_seq"], "text": r["text"]} for r in rows]}


@app.get("/api/backup/name")
def api_backup_name(ctx=Depends(signed)):
    runner_only(ctx[0])
    dumps = sorted(backups_dir().glob("sutradhar-*.dump")) if backups_dir().is_dir() else []
    if not dumps:
        raise HTTPException(404, "no nightly dump exists yet")
    return {"name": dumps[-1].name, "bytes": dumps[-1].stat().st_size}


@app.get("/api/backup/latest")
def api_backup(ctx=Depends(signed)):
    runner_only(ctx[0])
    dumps = sorted(backups_dir().glob("sutradhar-*.dump")) if backups_dir().is_dir() else []
    if not dumps:
        raise HTTPException(404, "no nightly dump exists yet")
    return FileResponse(dumps[-1], media_type="application/octet-stream",
                        headers={"X-Sutradhar-Name": dumps[-1].name})


@app.get("/api/archive/list")
def api_archive_list(ctx=Depends(signed)):
    runner_only(ctx[0])
    with S.pool.connection() as c:
        return {"files": c.execute("select runner, tool, path, bytes from transcripts order by 1, 2, 3").fetchall()}


@app.get("/api/archive/file")
def api_archive_file(runner: str, tool: str, path: str, offset: int = 0, ctx=Depends(signed)):
    runner_only(ctx[0])
    try:
        f = archive.target(runner, tool, path)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not signing.WRITER_NAME.match(runner) or not f.is_file():
        raise HTTPException(404, "not in the archive")
    with open(f, "rb") as fh:
        fh.seek(offset)
        return Response(fh.read(8 * 1024 * 1024), media_type="application/octet-stream")


# ---------------------------------------------------------------- the double-question method

TREATMENTS = ("never ask", "always ask", "ask twice")          # from the loosest to the strictest
CAME_AS = {"delete": "ask twice", "pay": "ask twice", "post": "ask twice", "production": "ask twice"}     # as the first release set them
UUID_TEXT = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
STOP = ("Do not try another way to do the same thing. Finish what you can without it, and say in your "
        "final answer that this step is waiting on the owner.")
AHEAD = (" Everything this job is stopped on stands on one card, which he answers once. So before you end, name each further "
         "step you already know this job needs and the check would stop, as you would run it: "
         "sut allow --why 'what it is for' --command 'THE COMMAND' (or --file PATH, a file that holds the command). "
         "Name only what this job needs.")
ACTS_MOST = 20              # steps on one card; one more starts a card of its own
TOLD_AFTER = 10             # minutes after which he is told of a card although its job still runs
COVERED_FOR = 24            # hours a yes covers a changed command, and only in the steps made for it
COVERED_MOST = 30           # changed commands that run within one piece of work before he is asked again


def his_mark(*said) -> str:
    """The owner's signature under what he has just decided on the console (1.1.7). The database is open to whoever can
    use its administrator's login, agents with sudo among them: what loosens the check counts only with this mark."""
    return base64.b64encode(S.owner.sign(signing.canonical([str(x) for x in said]))).decode()


def is_his(mark: str, *said) -> bool:
    try:
        sig = base64.b64decode(mark or "", validate=True)
    except ValueError:
        return False
    return bool(sig) and signing.verify(S.owner.public_bytes, signing.canonical([str(x) for x in said]), sig)


def save_rule(c: psycopg.Connection, kind: str, treatment: str, note: str = "", by: str = "owner") -> None:
    """How a kind of action is treated from now on, by his word, under his mark."""
    c.execute("insert into risk_rules (action_type, treatment, decided_by, note, mark) values (%s, %s, %s, %s, %s) on conflict (action_type) "
              "do update set treatment = excluded.treatment, decided_by = excluded.decided_by, decided_at = now(), note = excluded.note, mark = excluded.mark",
              (kind, treatment, by, note, his_mark("rule", kind, treatment)))


def yes_of(a: dict, steps: list[dict]) -> tuple:
    """What his yes is given for: this request, how his words stand to it, and each step as it was shown to him."""
    return ("yes", a["id"], a["settled"], a["answer"], *(f"{s['n']} {s['action_type']} {s['fingerprint']}" for s in steps if not s["dropped_at"]))


def is_his_yes(c: psycopg.Connection, a: dict) -> bool:
    return is_his(a["mark"], *yes_of(a, c.execute("select * from approval_acts where approval = %s order by n", (a["id"],)).fetchall()))


RULES_TOLD: set = set()


def unsigned_rules(c: psycopg.Connection) -> list[str]:
    """He is told, once for each, of a rule in the database that would loosen the check and is not under his mark. It is
    not followed."""
    out = [f"{PLAIN_ACTIONS.get(r['action_type'], r['action_type'])}: {PLAIN_RULE[r['treatment']]}" for r in c.execute("select * from risk_rules").fetchall()
           if TREATMENTS.index(r["treatment"]) < TREATMENTS.index(CAME_AS.get(r["action_type"].split(".")[0], "always ask")) and not is_his(r["mark"], "rule", r["action_type"], r["treatment"])]
    out += [r["plain"] for r in c.execute("select * from owner_rules where state = 'kept' and effect = 'run'").fetchall() if not is_his(r["mark"], *spoken(r))]
    new = [x for x in out if x not in RULES_TOLD]
    RULES_TOLD.update(new)
    if new:
        tell_owner(c, next((n for n, pr in profiles.all_profiles().items() if pr.chief), ""), "These rules are in the database and were not made by you on the console, "
                   "so they are not followed:\n" + "\n".join(f"- {x}" for x in new[:20]) + "\nIf you did make them (before 1.1.7), say them again on the page of your rules.",
                   title="A rule that is not yours", urgent=True)
    return new


def spoken(r: dict) -> tuple:
    return ("sentence", r["id"], r["effect"], r["whole"], r["plain"], *r["kinds"])


def rule_for(c: psycopg.Connection, typ: str) -> tuple[str, bool]:
    """(treatment, first time this type is seen). A type with no rule yet is asked about."""
    for t in (typ, typ.split(".")[0]):
        r = c.execute("select treatment, mark from risk_rules where action_type = %s", (t,)).fetchone()
        came = CAME_AS.get(typ.split(".")[0], "always ask")
        if (r and TREATMENTS.index(r["treatment"]) < TREATMENTS.index(came) and not is_his(r["mark"], "rule", t, r["treatment"])) \
                or (not r and t in CAME_AS):
            # Asked less than it came, and not under his mark, or the row it came with is gone: nobody's word. It is
            # asked as it came. (The check of 1.1.7: only "do not ask" was held to his mark, and twice became once.)
            return came, False
        if r:
            # what is asked every time, whatever rule was saved: a folder to be trusted (0.9.88); data in a database, a
            # payment and a change to his rules too (1.1.7)
            return ("always ask" if his_words.always(typ) and r["treatment"] == "never ask" else r["treatment"]), False
    return "always ask", True


KINDS = {t for t, _ in gate.SHELL} | {"delete.temp"}       # (the check makes "delete.temp" of a delete of files)


def asked_as(typ: str, detail: dict) -> str:
    """A command that holds several kinds of act is asked about as the kind he wants to be asked about most. The check
    names a command by the first kind in its own list, and until 1.2.3 that one kind's rule decided alone: with deleting
    in git set to "never ask", `git reset --hard && rm -rf /srv/data` ran unasked, as an act in git. The check now says
    every kind it found (`detail["kinds"]`); the strictest of their rules decides, and at a tie the check's own name
    stands. A check older than that says one kind, and is taken at its word as before."""
    said = detail.get("kinds") if isinstance(detail.get("kinds"), list) else []
    kinds = [typ, *[k for k in said[:20] if isinstance(k, str) and k in KINDS and k != typ]]
    if len(kinds) < 2:
        return typ
    with S.pool.connection() as c:
        return max(kinds, key=lambda k: TREATMENTS.index(rule_for(c, k)[0]))       # the first of the strictest


def asked_for(d: dict) -> tuple[str, str, str | None, dict, list, bool]:
    """(type, fingerprint, job, detail, scripts, scripts cut) of a call the check stopped, as the hook sent it."""
    typ, fp = str(d.get("type", ""))[:60], str(d.get("fingerprint", ""))[:64]
    if not typ or not fp:
        raise HTTPException(400, "type and fingerprint are required")
    job = d.get("job") or None
    job = job if job and UUID_TEXT.fullmatch(str(job)) else None
    detail = d.get("detail") if isinstance(d.get("detail"), dict) else {}
    typ = asked_as(typ, detail)
    scripts = [{"path": str(s.get("path") or "")[:300], "text": str(s.get("text") or "").replace("\x00", ""),
                **({"sha": str(s["sha"])[:64]} if s.get("sha") else {})}
               for s in (d.get("scripts") if isinstance(d.get("scripts"), list) else []) if isinstance(s, dict)][:40]
    return typ, fp, job, detail, scripts, bool(d.get("scripts_cut"))


@app.post("/api/gate/check")
def api_gate_check(ctx=Depends(signed)):
    """Called before a command runs. Says whether it may, by the owner's saved rule."""
    who, d = ctx
    typ, fp, job, detail, scripts, cut = asked_for(d)
    # Only where a card would be made now: a rule, an answer, a refusal, a card that waits and a review all decide
    # before any model is asked. The database is not held while the models read.
    said, acts = None, []
    command, cwd = detail.get("command"), str(d.get("cwd") or "")[:300]
    # A command that holds several kinds of act is not passed by a model's reading: the reading is made for one kind,
    # and what lets the lightest of them through (one model saying the files are the agent's own temporary ones) says
    # nothing of the rest. He is asked.
    mixed = isinstance(detail.get("kinds"), list) and len(detail["kinds"]) > 1
    could = not mixed and second_look.named() and second_look.could_cover(typ, command, scripts, cut, detail)
    looked = not mixed and second_look.on() and bool(second_look.asked_of(typ, detail))
    his = his_rules(typ, detail, scripts, cut)
    if could or looked or his["rules"]:
        first = gate_decision(who, d, typ, fp, job, None, dry=True, his=his)
        if first is not None:
            return first
        if could:
            with S.pool.connection() as c:
                acts, words = covered_acts(c, who, job, typ)
                step = step_of(c, who, job)
        with ThreadPoolExecutor(1) as pool:
            weighed = pool.submit(weigh_rules, who, typ, detail, scripts, cwd, his)
            if acts and step:       # inside a step he approved: is it one of the acts he said yes to? (reading is always within)
                said = second_look.within(who, typ, command, scripts, cwd, acts, words)
                said = {**said, "within": step["ap"]} if said else None
            elif looked:
                said = second_look.look(who, typ, detail, cwd, scripts, cut)
            his = weighed.result()
    return gate_decision(who, d, typ, fp, job, said, his=his)


def his_rules(typ: str, detail: dict, scripts: list, cut: bool) -> dict:
    """The rules in his own words that may speak of this call: those for any kind of act found in it, not only for the
    one it was stopped on. `held`: he wants to be asked of it, until a model has read that the rule does not speak of it
    (None: not weighed yet)."""
    command = detail.get("command") if isinstance(detail.get("command"), str) else ""
    whole = "\n".join([command, *(str(s.get("text") or "") for s in scripts)])
    kinds = {typ} | ({t for t, pat in gate.SHELL if gate.says(pat, whole)} if command else set())
    if typ == "delete.temp":            # the check found every deleted thing in a temporary place
        kinds.discard("delete.files")
    of = lambda r: {k for k in kinds if any(k == x or k.startswith(x + ".") for x in r["kinds"])}      # noqa: E731
    with S.pool.connection() as c:
        kept = [r for r in c.execute("select * from owner_rules where state = 'kept' and effect in ('run', 'ask') order by kept_at").fetchall()
                if of(r) and (r["effect"] == "ask" or is_his(r["mark"], *spoken(r)))]
    asks = [r for r in kept if r["effect"] == "ask"]
    seen = bool(command) and not cut and not detail.get("unread") and not detail.get("unseen") and not gate.protected(whole)
    closed = any(his_words.always(k) for k in kinds)
    runs = [r for r in kept if r["effect"] == "run"] if not closed and (seen or not command) else []
    if kinds - set().union(*map(of, runs), set()):          # something in it is of a kind no rule of his speaks of
        runs = []
    sure = [r for r in asks if r["whole"]]
    return {"rules": asks + runs if not sure else [], "asks": asks, "runs": runs, "held": True if sure else None if asks else False,
            "by": sure[0] if sure else None, "said": None}


def weigh_rules(who: str, typ: str, detail: dict, scripts: list, cwd: str, his: dict) -> dict:
    """`his` with what two models found: whether one of his sentences wants him asked (no answer, or a doubt, is yes),
    and whether his sentences let all of it run."""
    if not his["rules"] or len(his["rules"]) > his_words.RULES_MOST:
        return {**his, "held": his["held"] is not False}
    command = detail["command"] if isinstance(detail.get("command"), str) and detail["command"].strip() else json.dumps(detail, ensure_ascii=False)
    w = his_words.weigh(who, typ, command, scripts, cwd, his["rules"])
    asks = bool(his["asks"])
    held = asks and (w is None or w["verdict"] in ("asks", "unclear"))
    return {**his, "held": held, "by": his["asks"][0] if held else None, "said": w if w and w["passed"] and his["runs"] else None}


@app.post("/api/gate/ahead")
def api_gate_ahead(ctx=Depends(signed)):
    """A step that is still to come, named by the agent so that the owner is asked once for the whole job (`sut allow`;
    1.1.3). It is put on the job's card as a stopped call is, and nothing is let through by it: the call itself comes
    to the check when it is made."""
    who, d = ctx
    typ, fp, job, detail, scripts, cut = asked_for(d)
    said, cwd = None, str(d.get("cwd") or "")[:300]
    looked, his = second_look.on() and bool(second_look.asked_of(typ, detail)), his_rules(typ, detail, scripts, cut)
    if looked or his["rules"]:
        first = gate_decision(who, d, typ, fp, job, None, dry=True, ahead=True, his=his)
        if first is not None:
            return first
        with ThreadPoolExecutor(1) as pool:
            weighed = pool.submit(weigh_rules, who, typ, detail, scripts, cwd, his)
            said = second_look.look(who, typ, detail, cwd, scripts, cut) if looked else None
            his = weighed.result()
    return gate_decision(who, d, typ, fp, job, said, ahead=True, his=his)


def work_root(c: psycopg.Connection, job: str | None) -> str | None:
    """The job a piece of work began with: for a step he approved, the one its request came from."""
    j = c.execute("select payload->>'approval' as ap, created_by, kind from jobs where id = %s", (job,)).fetchone() if job else None
    if j and j["ap"] and j["created_by"] == "owner" and j["kind"] == "call" and UUID_TEXT.fullmatch(j["ap"]):
        r = c.execute("select coalesce(root_job, job_id) as root from approvals where id = %s", (j["ap"],)).fetchone()
        if r and r["root"]:
            return str(r["root"])
    return job


def step_of(c: psycopg.Connection, who: str, job: str | None) -> dict | None:
    """The running step, made for a yes of his, that this call comes from; None for any other job. `work`: it carries out
    steps of a job (a session opened in a folder he approved is made for a yes too, and carries out nothing)."""
    j = c.execute("select payload->>'approval' as ap, kind = 'call' and created_by = 'owner' as work from jobs where id = %s "
                  "and (agent = %s or claimed_by = %s) and state = 'claimed' and payload ? 'approval'", (job, who, who)).fetchone() if job else None
    return {"ap": j["ap"], "root": work_root(c, job), "work": j["work"]} if j else None


def covered_acts(c: psycopg.Connection, who: str, job: str | None, typ: str) -> tuple[list[dict], list[str]]:
    """(the acts his yes covers in this piece of work, his words with it): only inside a running step made for his yes,
    for a day from it, and only when one of them is of the same kind as the call. A kind he refused or left out in this
    piece of work is covered by nothing, and after COVERED_MOST changed commands he is asked again."""
    step = step_of(c, who, job)
    if not step or not step["work"] or not step["root"]:
        return [], []
    if hearing.changed_his_mind(c, job, (c.execute("select decided_at from approvals where id = %s", (step["ap"],)).fetchone() or {}).get("decided_at")):
        return [], []           # he wrote to this run while it worked: what his yes covered is asked again
    rows = c.execute(
        "select x.*, a.state as asked_state, a.answer, a.id as card from approval_acts x join approvals a on a.id = x.approval where a.root_job = %s "
        "and a.requested_by = %s and (a.state = 'refused' or (a.state in ('approved', 'used') and a.decided_at > now() - make_interval(hours => %s))) "
        "order by a.decided_at, x.n", (step["root"], who, COVERED_FOR)).fetchall()
    his = {i: is_his_yes(c, c.execute("select * from approvals where id = %s", (i,)).fetchone()) for i in {r["card"] for r in rows if r["asked_state"] != "refused"}}
    rows = [r for r in rows if r["asked_state"] == "refused" or his[r["card"]]]
    no = {r["action_type"] for r in rows if r["asked_state"] == "refused" or r["dropped_by"] == "owner"}
    acts = [r for r in rows if r["asked_state"] != "refused" and r["dropped_at"] is None
            and r["action_type"] in second_look.NAMED and r["action_type"] not in no]
    if not any(r["action_type"] == typ for r in acts):
        return [], []
    if c.execute("select count(*) as n from looks l join approvals a on a.id = l.within where a.root_job = %s and l.passed",
                 (step["root"],)).fetchone()["n"] >= COVERED_MOST:
        return [], []
    return ([{**r, "n": i} for i, r in enumerate(acts[:ACTS_MOST * 2], 1)],
            list(dict.fromkeys(r["answer"] for r in rows if r["answer"] and r["asked_state"] != "refused")))


def gate_decision(who: str, d: dict, typ: str, fp: str, job: str | None, said: dict | None, dry: bool = False,
                  ahead: bool = False, his: dict | None = None) -> dict | None:
    """The answer to one check. `said`: what the models said of it, if they were asked (second_look.py). With `dry`,
    None in place of a new card: nothing has decided this request yet, and nothing is written. With `ahead`, the call
    is not being made now: what would let it run is said and not spent. `his`: the rules in his own words that speak of
    it (his_rules, weigh_rules)."""
    scripts = asked_for(d)[4]
    his = his or {"asks": [], "runs": [], "held": False, "by": None, "said": None}
    if his["said"] and not his["held"]:                 # his own sentence lets it run
        said = {**his["said"], "rules": [r["id"] for r in his["runs"]]}
    elif his["held"] and said and said["passed"]:       # a sentence of his wants him asked, whatever a look found
        said = {**said, "passed": False}
    with S.pool.connection() as c:
        # A review reads; it never acts and never asks him. Any step the check classifies is refused at once, before
        # any rule or approval could let it through: a "never ask" rule and an approval given for another run are not
        # for a review (found by the reviews of 0.9.81).
        if job and c.execute("select 1 from jobs where id = %s and kind = 'codereview'", (job,)).fetchone():
            return {"allow": False, "reason":
                    f"BLOCKED by Sutradhar: this is a '{typ}' action, and a review never acts: a review reads. Do not "
                    "try it another way; say in your review that you could not check it, and what you would have checked."}
        if not ahead and hearing.unread(c, job):
            return None if dry else {"allow": False, "reason":
                    f"NOT NOW, from Sutradhar: the owner has just written to you, and you have not read it yet. This '{typ}' step is held until "
                    "you have. His message reaches you with your next step. Read it, then decide again whether to do this and how."}
        treatment, first = rule_for(c, typ)
        if treatment == "never ask" and hearing.had_before(c, job):
            treatment = "always ask"        # his message was given to a run before this one, and nobody saw what it did with it
        # the newest request that holds this exact action, as its first step or a later one (`act_n` is null for a
        # request written without its steps); a step the agent took back itself is not one
        a = c.execute("select a.*, x.n as act_n, x.used_at as act_used, x.dropped_at as act_dropped, x.scripts as act_scripts "
                      "from approvals a left join approval_acts x on x.approval = a.id and x.fingerprint = %(fp)s "
                      "where a.requested_by = %(who)s and a.state <> 'withdrawn' and (x.n is not null or (a.fingerprint = %(fp)s and not exists "
                      "(select 1 from approval_acts y where y.approval = a.id))) and (x.dropped_at is null or x.dropped_by = 'owner') "
                      "order by a.requested_at desc, x.n desc limit 1 for update of a", {"who": who, "fp": fp}).fetchone()
        if a and a["state"] in ("approved", "used") and not a["act_dropped"] and not is_his_yes(c, a):
            a = None                                    # a yes that is not under his mark, or for other steps than he was shown, is none
        left_out = bool(a and a["act_dropped"])          # he said yes to the card without this step
        refused = (a and (a["state"] == "refused" or left_out)
                   and (a["act_dropped"] or a["decided_at"]) > dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1))
        # a refusal of this exact action outranks the rule, and so does a sentence of his that wants him asked
        if not refused and treatment == "never ask" and his["held"] is False:
            return {"allow": True, "treatment": treatment}
        if left_out and not refused:
            a = None
        fresh = bool(a and a["state"] in ("approved", "used") and not refused and (
            a["act_used"] is None if a["act_n"] else a["state"] == "approved"))      # a yes this exact action has not spent
        if fresh and hearing.changed_his_mind(c, job, a["decided_at"]):
            a, fresh = None, False          # he wrote to this run after he had said yes: the step is put to him as it is now
        if fresh and a["job_id"]:
            # His yes for a step of a job is used only by the step made for it: the job that asked (still running),
            # another job, or a later run of the same writer may not use it (a review of 0.9.88). A later step of the
            # same piece of work may, once the step made for it has ended.
            step, ap = step_of(c, who, job), str(a["id"])
            live = c.execute("select 1 from jobs where payload->>'approval' = %s and state in ('queued', 'claimed') limit 1", (ap,)).fetchone()
            ended = not live and c.execute("select 1 from jobs where payload->>'approval' = %s limit 1", (ap,)).fetchone()
            if not (step and (step["ap"] == ap or (ended and step["root"] == str(a["root_job"] or "")))):
                if not ended:
                    return {"allow": False, "approval": ap, "reason":
                            f"BLOCKED by Sutradhar: the owner approved this '{typ}' action; it runs as its own step after this "
                            "job ends, in this session. Do not run it here."}
                if a["state"] == "approved" and not dry:
                    # the step made for his yes ended without using it: the card is spent, and this request is asked afresh
                    c.execute("update approvals set state = 'withdrawn', answer = concat_ws(' | ', answer, "
                              "'withdrawn: its step ended without carrying it out') where id = %s", (a["id"],))   # his words kept
                a, fresh = None, False
            elif a["settled"] == "change" and not ahead:
                return {"allow": False, "approval": ap, "reason":
                        f"BLOCKED by Sutradhar: the owner said yes to this '{typ}' action with a change: {json.dumps(a['answer'], ensure_ascii=False)}. "
                        "As he was shown it, it does not run. Change the command to fit his words, then run that."}
            elif second_look.named() and not ahead and scripts and scripts != (a["act_scripts"] or []) and a["act_n"]:
                fresh = False           # the same words, and the script they run is not the one he said yes to
        if fresh:
            if ahead:
                return {"allow": True, "approval": str(a["id"]), "reason": "The owner has already said yes to this step."}
            c.execute("update approvals set state = 'used', used_at = coalesce(used_at, now()) where id = %s", (a["id"],))
            if a["act_n"]:
                c.execute("update approval_acts set used_at = now() where approval = %s and n = %s", (a["id"], a["act_n"]))
            return {"allow": True, "treatment": treatment, "approval": str(a["id"])}
        if a and a["state"] == "pending" and not refused:
            return {"allow": False, "approval": str(a["id"]), "reason":
                    "This step is on the owner's card already." if ahead else
                    f"BLOCKED by Sutradhar: this '{typ}' action is still waiting for the owner's answer. " + STOP}
        if refused:
            words = f' The owner said: "{a["answer"]}".' if a["answer"] else ""
            return {"allow": False, "approval": str(a["id"]), "reason":
                    f"BLOCKED by Sutradhar: the owner refused this '{typ}' action.{words} Do not attempt it again."}
        if job and not c.execute("select 1 from jobs where id = %s and (agent = %s or claimed_by = %s) and "
                                 "(state = 'claimed' or (kind = 'session' and state = 'done'))", (job, who, who)).fetchone():
            # (an interactive session's launching job is done once the session is open; the session goes on asking)
            job = None          # a request is tied only to a running job of the writer's own (a review of 0.9.88)
        if dry:
            return None
        if said and said["passed"] and said.get("within") and not covered_acts(c, who, job, typ)[0]:
            said = {**said, "passed": False}            # what covered it has gone while the models read
        if said:
            lid, within = uuid.uuid4(), said.get("within") if said["passed"] else None
            c.execute("insert into looks (id, action_type, fingerprint, summary, detail, requested_by, job_id, passed, what, answers, within, rules) "
                      "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::uuid[])",
                      (lid, typ, fp, str(d.get("summary", ""))[:300], Jsonb(d.get("detail") or {}), who, job,
                       said["passed"] and not ahead, said["what"], Jsonb(said["answers"]), within, [str(x) for x in said.get("rules") or []]))
            if within:          # his yes is being carried out, in another form than he saw
                c.execute("update approvals set state = 'used', used_at = coalesce(used_at, now()) where id = %s and state = 'approved'", (within,))
            if said["passed"]:
                return {"allow": True, "treatment": treatment, "look": str(lid)}
        # One card for a job (1.1.3): a step stopped, or named ahead, while this job's card still waits is put on that
        # card. A yes given once of two is taken back: it was for a card without this step. An interactive session,
        # which may stay open for days, and a folder to be trusted are asked one by one as before.
        kind = c.execute("select kind from jobs where id = %s", (job,)).fetchone() if job else None
        whole = bool(kind) and kind["kind"] != "session" and typ != "trust.folder"
        card = c.execute("select a.id, (select coalesce(max(x.n), 0) from approval_acts x where x.approval = a.id) as n from approvals a "
                         "where a.job_id = %s and a.requested_by = %s and a.state = 'pending' and a.action_type <> 'trust.folder' "
                         "order by a.requested_at desc limit 1 for update of a", (job, who)).fetchone() if whole else None
        needed, grown = 2 if treatment == "ask twice" else 1, bool(card) and 0 < card["n"] < ACTS_MOST
        if grown:
            aid, n = card["id"], card["n"] + 1
            c.execute("update approvals set version = version + 1, confirmations = 0, needed = greatest(needed, %s), "
                      "first_of_type = first_of_type or %s where id = %s", (needed, first, aid))
        else:
            aid, n = uuid.uuid4(), 1
            c.execute("insert into approvals (id, action_type, fingerprint, summary, detail, requested_by, job_id, "
                      "first_of_type, needed, root_job, told_at) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                      (aid, typ, fp, str(d.get("summary", ""))[:300], Jsonb(d.get("detail") or {}), who, job, first, needed,
                       work_root(c, job), None if whole else dt.datetime.now(dt.timezone.utc)))
        c.execute("insert into approval_acts (approval, n, action_type, fingerprint, summary, detail, scripts, cwd, why, what, needed, ruled) "
                  "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                  (aid, n, typ, fp, str(d.get("summary", ""))[:300], Jsonb(d.get("detail") or {}), Jsonb(scripts),
                   str(d.get("cwd") or "")[:300], " ".join(str(d.get("why") or "").split())[:300] if ahead else "",
                   said["what"] if said else "", needed, his["by"]["plain"] if his["held"] and his["by"] else ""))
        if said:
            c.execute("update looks set approval = %s where id = %s", (aid, lid))
        where = card_page(c, who, job) if who in profiles.all_profiles() else ""
    if not whole:           # else he is told when the job ends (tell_cards), once, of the whole card
        tell_card(aid, who, typ, where)
    link = (f" When you say that this step waits for his approval, give him the link to it, written exactly so: "
            f"[the request]({where}#approval-{aid}). He approves there, not by a message.") if where else ""
    if ahead:
        return {"allow": False, "approval": str(aid), "added": True, "reason":
                f"It is step {n} on the owner's card for this job. Do not run it in this job: it runs after his yes." + link}
    return {"allow": False, "approval": str(aid), "reason":
            f"BLOCKED by Sutradhar: this is a '{typ}' action, which needs the owner's own word ({treatment}). "
            + ("It is on the card this job already has with him." if grown else "The owner has been asked on the console.")
            + link + " " + STOP + (AHEAD if whole else "")}


def tell_card(aid, who: str, typ: str, where: str, steps: int = 1) -> None:
    """The push opens the request where it is asked: in the thread of the agent that asked, if it has one."""
    S.push.notify("Approval needed", f"{who} wants to: {typ}" if steps < 2 else f"{who} needs your yes for {steps} steps of one job",
                  f"{where}#approval-{aid}" if where else "/waiting", tag=f"approval-{aid}", urgent=True)


def tell_cards(c: psycopg.Connection, jid=None) -> int:
    """He is told of a job's card when the job has ended, so that he is told once and finds it whole; or after
    TOLD_AFTER minutes, when the job goes on for longer. `jid`: the job that has just ended; else every card that is due."""
    rows = c.execute(
        "update approvals a set told_at = now() where a.state = 'pending' and a.told_at is null and (a.job_id = %s::uuid or "
        "(%s::uuid is null and (a.requested_at < now() - make_interval(mins => %s) or not exists (select 1 from jobs j where "
        "j.id = a.job_id and j.state in ('queued', 'claimed'))))) returning a.id, a.requested_by, a.action_type, a.job_id, "
        "(select count(*) from approval_acts x where x.approval = a.id and x.dropped_at is null) as steps", (jid, jid, TOLD_AFTER)).fetchall()
    for r in rows:
        tell_card(r["id"], r["requested_by"], r["action_type"],
                  card_page(c, r["requested_by"], r["job_id"]) if r["requested_by"] in profiles.all_profiles() else "", r["steps"])
    return len(rows)


def read_words(aid: uuid.UUID, action: str, text: str, settle: str) -> dict | None:
    """What his words on a request mean (his_words.py), read before anything is locked or counted. None: there are no
    words, they are the ones read with the first press, the setting is off, or no model answered; his words then go with
    the step as they are."""
    if not text or action not in ("approve", "refuse") or not his_words.on():
        return None
    with S.pool.connection() as c:
        a = c.execute("select state, answer, confirmations, question from approvals where id = %s", (aid,)).fetchone()
        if not a or a["state"] != "pending" or (a["answer"] == text and (a["confirmations"] or settle)):
            return None
        steps = c.execute("select action_type as type, what, coalesce(detail->>'command', summary) as command from approval_acts "
                          "where approval = %s and dropped_at is null order by n", (aid,)).fetchall()
    return his_words.read(text, action, steps, PLAIN_ACTIONS)


def offer_rule(c: psycopg.Connection, aid, words: str, rule: dict, of_card: list[str]) -> str:
    """A rule read from his words, put to him as one sentence: nothing is in force until he says yes to it."""
    if aid:
        c.execute("update owner_rules set state = 'declined', ended_at = now() where approval = %s and state in ('offered', 'closed')", (aid,))
    kinds, whole = rule["kinds"], rule["whole"]
    if rule["effect"] == "run" and kinds:
        kinds, whole = his_words.widened(kinds, of_card), False
    rid = uuid.uuid4()
    nothing = rule["effect"] == "run" and not kinds         # he named only what is asked every time
    # a rule he has already, or one that waits for his answer on the page, is not put to him a second time
    if aid and c.execute("select 1 from owner_rules where state = 'kept' and effect = %s and lower(plain) = lower(%s)", (rule["effect"], rule["plain"])).fetchone():
        return ""
    c.execute("insert into owner_rules (id, state, effect, kinds, whole, plain, words, closed, approval) values (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
              (rid, "closed" if nothing else "offered", rule["effect"], kinds, whole, rule["plain"], words[:his_words.MOST_WORDS], rule["closed"], aid))
    return str(rid)


def refused_words(c: psycopg.Connection, a: dict, steps: list[dict], text: str) -> None:
    """He refused and wrote why, or what he wants in its place: his words go to the agent that asked, in the thread it
    asked from, as his message there (1.1.7: until then the agent read them only if it tried the same thing again)."""
    pr = profiles.all_profiles().get(a["requested_by"])
    if not pr:
        return
    j = c.execute("select payload, ticket_id from jobs where id = %s", (a["job_id"],)).fetchone() if a["job_id"] else None
    p = (j or {}).get("payload") or {}
    thread = str(p.get("thread") or p.get("reply_thread") or "")
    if thread.split("/")[:2] != ["agent", pr.name] or not thread_exists(c, thread):
        thread = thread_of(pr.name)
    what = "; ".join(s["what"] or PLAIN_ACTIONS.get(s["action_type"], s["action_type"]) for s in steps[:5]) or a["summary"]
    said, mid = f"I refused your request ({what[:400]})" + (f", on {j['ticket_id']}" if j and j["ticket_id"] else "") + f". {text}", uuid.uuid4()
    store.say(c, S.owner, pr.name, thread, said, message_id=mid)
    home = home_of({"payload": p})
    store.enqueue_job(c, "owner", "talk", agent=pr.name, runner=pr.runner or None, job_id=mid,
                      payload={"thread": thread, "message": str(mid), **({"home": home} if home else {}),
                               **({"answer_only": True} if settings.questions_answer_first() and questions.asks(text) else {})})


def kinds_now(c: psycopg.Connection) -> list[dict]:
    """How each kind of action is treated now, in plain words, and what he changed."""
    held = {r["action_type"]: r for r in c.execute("select * from risk_rules").fetchall()}
    out = []
    for k, plain in PLAIN_ACTIONS.items():
        if "." not in k and any(x.startswith(k + ".") for x in PLAIN_ACTIONS):
            continue                                        # a family stands by its kinds
        r = held.get(k)
        now, family = rule_for(c, k)[0], k.split(".")[0]
        came = held[family]["treatment"] if family != k and family in held else CAME_AS.get(k, "always ask")
        out.append({"kind": k, "plain": plain, "now": now, "always": his_words.always(k), "note": r["note"] if r else "",
                    "his": bool(r and r["decided_by"] == "owner"), "at": r["decided_at"] if r else None, "came": came})
    return out


def spoken_rules(c: psycopg.Connection, states=("kept",)) -> list[dict]:
    return c.execute("select w.*, a.requested_by, (select count(*) from looks k where k.passed and w.id = any(k.rules)) as used from owner_rules w "
                     "left join approvals a on a.id = w.approval where w.state = any(%s) order by coalesce(w.kept_at, w.offered_at) desc",
                     (list(states),)).fetchall()


@app.get("/rules", response_class=HTMLResponse)
def rules_page(request: Request, _: str = Depends(owner)):
    """Every rule of his on one page, in plain words, each with a way to take it back."""
    with S.pool.connection() as c:
        kinds, kept, offered = kinds_now(c), spoken_rules(c), spoken_rules(c, ("offered",))
        closed = spoken_rules(c, ("closed",))
    try:
        models = json.loads((profiles.data_dir() / "routing-rules.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        models = []
    models = [r for r in models if isinstance(r, dict) and str(r.get("owner_words") or "").strip()] if isinstance(models, list) else []
    folder = profiles.data_dir() / "rules"
    given = [{"name": f.name, "path": str(f)} for f in sorted(folder.glob("*.md"))] if folder.is_dir() else []
    said = {"unread": "Your words could not be read just now: no model answered. Nothing was saved. Try again in a minute.",
            "none": "That did not read as a rule, so nothing was saved. Say what should run, be asked, or be done from now on."}.get(request.query_params.get("said", ""), "")
    day = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)
    return page(request, "rules.html", kinds=kinds, kept=kept, offered=offered, closed=[r for r in closed if not r["approval"] and r["offered_at"] > day],
                models=models, given=given, said=said, reads=his_words.on())


@app.post("/rules/new")
def rule_new(request: Request, text: str = Form(""), _: str = Depends(owner)):
    """A rule in his own words: read, and put back to him as one sentence."""
    text = text.strip()
    if not text:
        raise HTTPException(400, "Write the rule in your words.")
    got = his_words.read(text, "", [], PLAIN_ACTIONS) if his_words.on() else None
    if not got or not got["rule"]:
        return RedirectResponse("/rules?said=" + ("none" if got else "unread"), status_code=303)
    with S.pool.connection() as c:
        rid = offer_rule(c, None, text, got["rule"], [])
    return RedirectResponse(f"/rules#rule-{rid}", status_code=303)


@app.post("/rules/kind")
def rule_kind(request: Request, kind: str = Form(...), treat: str = Form(""), _: str = Depends(owner)):
    """One kind of action: how he wants it asked, or (no `treat`) taken back to how it came."""
    if kind not in PLAIN_ACTIONS or (treat and treat not in TREATMENTS):
        raise HTTPException(400, "no such kind, or no such way to treat it")
    if treat == "never ask" and his_words.always(kind):
        raise HTTPException(400, "This is asked every time, whatever is saved.")
    with S.pool.connection() as c:
        family = kind.split(".")[0]
        if treat or kind in CAME_AS:
            save_rule(c, kind, treat or CAME_AS[kind], "Set on the page of your rules" if treat else "", "owner" if treat else "seed")
        else:
            c.execute("delete from risk_rules where action_type = %s", (kind,))
        now = rule_for(c, kind)[0]
        store.say(c, S.owner, "console", f"rules/{family}", f"{PLAIN_ACTIONS[kind]}: {PLAIN_RULE[now]}" + ("" if treat else " (taken back to how it came)"))
    return RedirectResponse(f"/rules#kind-{kind}", status_code=303)


@app.post("/rules/{rid}")
def rule_answer(request: Request, rid: uuid.UUID, action: str = Form(...), back: str = Form(""), _: str = Depends(owner)):
    """His Yes or No to a sentence read back to him, or a rule of his taken back."""
    back = back if re.fullmatch(r"/talk/[A-Za-z0-9_.-]+(\?t=[0-9a-f]{8})?|/waiting", back) else "/rules"
    state, was = {"keep": ("kept", "offered"), "decline": ("declined", "offered"), "take_back": ("taken back", "kept")}.get(action, ("", ""))
    if not state:
        raise HTTPException(400, "unknown action")
    with S.pool.connection() as c:
        r = c.execute("update owner_rules set state = %s, kept_at = case when %s = 'kept' then now() else kept_at end, "
                      "mark = '', ended_at = case when %s = 'kept' then null else now() end where id = %s and state = %s returning *",
                      (state, state, state, rid, was)).fetchone()
        if r and state == "kept":
            c.execute("update owner_rules set mark = %s where id = %s", (his_mark(*spoken(r)), rid))
        if r:               # in his name, signed, as every decision of his is
            store.say(c, S.owner, "console", f"rules/{rid}", {"keep": "From now on: ", "decline": "Not a rule, this time only: ", "take_back": "Taken back: "}[action]
                      + r["plain"] + (f" | he wrote: {r['words']}" if r["words"] else ""))
    if request.headers.get("x-requested-with") == "fetch":
        if not r:
            raise HTTPException(409, "This was answered already. Load the page again.")
        return JSONResponse({"state": state})
    return RedirectResponse(back + (f"#approval-{r['approval']}" if r and r["approval"] and back != "/rules" else f"#rule-{rid}"), status_code=303)


@app.get("/api/rules/told")
def api_rules_told(since: str = "", ctx=Depends(signed)):
    """What he said of how work is to be done, and what he always wants to be asked, for an agent's run. With `since`,
    only what was kept or taken back after it: a session that goes on was told the rest."""
    try:
        when = dt.datetime.fromisoformat(since) if since else None
    except ValueError:
        raise HTTPException(400, "bad time")
    with S.pool.connection() as c:
        rows = c.execute("select effect, plain, words, state from owner_rules where effect in ('tell', 'ask') and "
                         "((state = 'kept' and (%s::timestamptz is null or kept_at > %s)) or (state = 'taken back' and ended_at > %s)) "
                         "order by kept_at", (when, when, when)).fetchall()
    return {"rules": [{"effect": r["effect"], "plain": r["plain"], "holds": r["state"] == "kept"} for r in rows]}


LET_THROUGH_SHOWN = 200


@app.get("/let-through", response_class=HTMLResponse)
def let_through(request: Request, _: str = Depends(owner)):
    """What the second look let run without asking him, newest first, with the reason (second_look.py)."""
    with S.pool.connection() as c:
        total = c.execute("select count(*) as n from looks where passed").fetchone()["n"]
        rows = c.execute("select * from looks where passed order by at desc limit %s", (LET_THROUGH_SHOWN,)).fetchall()
    return page(request, "let_through.html", rows=rows, total=total, on=second_look.on(), named=second_look.named())


@app.get("/approval/{aid}/whole", response_class=HTMLResponse)
def approval_whole(request: Request, aid: uuid.UUID, _: str = Depends(owner)):
    """All of what a request asks to do, whole: the input of an action through a connector, every path of a change to
    several files. The card shows the first line the check made of it and leads here (0.9.90: until then only that
    line could be read, and a recipient or a file beyond it was approved unseen). A page of its own, because a card is
    drawn again at every look of an open thread and must not carry a file's worth of input each time."""
    with S.pool.connection() as c:
        a = c.execute(APPROVAL_ROWS + "where a.id = %s", (aid,)).fetchone()
        steps = c.execute("select * from approval_acts where approval = %s order by n", (aid,)).fetchall()
        ran = c.execute("select * from looks where within = %s order by at", (aid,)).fetchall()
    if not a:
        raise HTTPException(404, "no such request")
    # the whole record of the action, as the step it lets through is given it: no part is chosen, so none is left out
    return page(request, "approval_whole.html", a=a, steps=steps, ran=ran, back="/waiting", what=a["detail"] if a["detail"] not in (None, "", {}) else a["summary"])


def step_words(a: dict, steps: list[dict], aid, words: str) -> str:
    """What the step made for his yes is told: what he approved, in order, his own words with it, and what it may do
    when a command has to change."""
    one = len(steps) < 2
    names = second_look.named() and any(s["action_type"] in second_look.NAMED for s in steps)
    shown = lambda x: json.dumps(x, ensure_ascii=False)                                               # noqa: E731
    return (("The owner approved this action, which you were stopped on earlier: " + shown(steps[0]["detail"] if steps else a["detail"]) + "\n" if one else
             f"The owner approved these {len(steps)} steps of one job, which you were stopped on or named earlier:\n"
             + "\n".join(f"{i}. {shown(s['detail'])}" + (f" ({s['why']})" if s["why"] else "") for i, s in enumerate(steps, 1)) + "\n")
            + f"This is your owner's own answer on the console, recorded and signed in his name (approval {aid}); it is not "
              "relayed by another agent. "
            + (f"He wrote with it: {shown(words)}. " + ("That changes what he was shown: as it stands it does not run. Change it to fit his words, "
                "then run the changed form; a part he does not want is left out, and a thing he wants first is done first. If that form is "
                "stopped, it is asked of him once more, with the change in it. " if a.get("settled") == "change" else "Keep to that. ") if words else "")
            + ("This run has write access for " + ("this step. " if one else "these steps. ") + "Then report what happened. " if a.get("settled") == "change" else
               "This run has write access for this step. Carry out exactly that action now, unchanged (it will pass the check "
               "once), then report what happened. " if one else
               "This run has write access for these steps. Carry them out now, in an order that is safe, each unchanged (each "
               "passes the check once), and stop if one fails in a way that makes the next one wrong. Then finish the job and "
               "report what happened. ")
            + "If what it acts on has changed since you were stopped (your session shows what you did after), "
              "do not run it: say what changed, and ask again with the action as it now stands."
            + (" When a command has to be corrected to do the same act on the same target (a wrong path, a fault in your script), "
               "correct it and run it: the check reads whether it is still what he approved. Another target, a harder form or "
               "anything more is asked again." if names else "")
            + " If the job needs a further step the check would stop, name it before you end (sut allow), so that he is asked once.")


@app.post("/approval/{aid}")
def approval_answer(request: Request, aid: uuid.UUID, action: str = Form(...), text: str = Form(""),
                    treat: str = Form(""), treat_on: str = Form(""), seen_n: str = Form(""), back: str = Form(""),
                    seen_v: str = Form(""), picked: str = Form(""), acts: list[str] = Form([]), treat_type: str = Form(""),
                    had: str = Form(""), _: str = Depends(owner)):
    """The owner's answer to one request, from "Waiting on you" or from the card in the agent's
    thread: the same record, so the two places cannot disagree."""
    # "From now on" is his only when he ticked the box that shows the choice (0.9.90): the choice stands folded away
    # on the card, and a value left in it, unseen, must not become the rule.
    if treat_on != "1":
        treat = ""
    text = text.strip()
    back = back if re.fullmatch(r"/talk/[A-Za-z0-9_.-]+(\?t=[0-9a-f]{8})?", back) else "/waiting"
    # his answer to the one question he was asked back about his words (1.1.7)
    settle = {"run_shown": "as shown", "change_first": "change"}.get(action, "")
    action = "approve" if settle else action
    read = read_words(aid, action, text, settle)
    if action == "approve":
        with S.pool.connection() as c:              # the work it was part of is over: withdrawn, and nothing starts
            gone = stale_approvals(c, aid)
        if gone:
            with S.pool.connection() as c:
                why = c.execute("select answer from approvals where id = %s", (aid,)).fetchone()["answer"]
            raise HTTPException(409, why[0].upper() + why[1:])
    with S.pool.connection() as c:
        if action == "approve":
            # One change to a ticket at a time: the tickets of the asking job are locked (the lock every closing
            # takes) before the request's own row is, in the order a closing takes the two, so that an approval and a
            # closing wait for each other and neither holds what the other needs.
            asker = c.execute("select j.kind, j.created_by, j.ticket_id, j.payload from approvals a join jobs j on j.id = a.job_id "
                              "where a.id = %s", (aid,)).fetchone()
            for t in tickets_of(asker):
                lock_ticket(c, t)
        a = c.execute("select * from approvals where id = %s for update", (aid,)).fetchone()
        if a and a["state"] != "pending" and request.headers.get("x-requested-with") != "fetch":
            # Settled already (the last press sent again after a lost answer, answered in the other place, withdrawn by
            # the agent): nothing changes, and he is shown what became of it. Not an error page.
            # To the request's own page, which is there whatever became of it: a list shows a withdrawn request not at
            # all, and an answered one for a day.
            return RedirectResponse(f"/approval/{aid}/whole", status_code=303)
        if not a or a["state"] != "pending":
            raise HTTPException(404, "this approval is no longer open")
        if action == "approve" and a["job_id"]:
            # With the tickets locked (above), the work is asked once more whether it is over. Until 0.9.96 that was
            # asked only before this transaction: a closing that came between the question and the step found no step
            # to set aside or to be refused for, and the step then ran on the closed ticket.
            if stale_approvals(c, aid):
                why = c.execute("select answer from approvals where id = %s", (aid,)).fetchone()["answer"]
                if request.headers.get("x-requested-with") == "fetch":
                    return JSONResponse({"detail": why[0].upper() + why[1:]}, status_code=409)
                return RedirectResponse(f"/approval/{aid}/whole", status_code=303)
        steps = c.execute("select * from approval_acts where approval = %s and dropped_at is null order by n", (aid,)).fetchall()
        if action == "approve" and (a["version"] > 1 or len(steps) > 1) and seen_v != str(a["version"]):
            # A yes is for the card he saw. This one has changed since: a step was added, or taken back.
            if request.headers.get("x-requested-with") == "fetch":
                raise HTTPException(409, "Not counted: this card has changed since your page showed it. Load the page again, "
                                         "then press on the card as it stands.")
            # which steps that page showed him: what came since stands on the next page marked new and not ticked
            seen, on = (".".join(re.findall(r"[0-9]+", x)[:ACTS_MOST]) for x in (had, " ".join(acts) if picked == "1" else had))
            return RedirectResponse(f"{back}{'&' if '?' in back else '?'}grown={aid}&had={seen}&on={on}#approval-{aid}", status_code=303)
        if action == "approve" and picked == "1" and len(steps) > 1:
            ticked = set(re.findall(r"[0-9]+", " ".join(acts)))
            out = [s["n"] for s in steps if str(s["n"]) not in ticked]
            if len(out) == len(steps):
                raise HTTPException(400, "Nothing is ticked. Tick the steps that may run, or press Refuse.")
            if out:             # he left these out: each is refused, and his yes is for the rest
                c.execute("update approval_acts set dropped_at = now(), dropped_by = 'owner' where approval = %s and n = any(%s)", (aid, out))
                steps = [s for s in steps if s["n"] not in out]
                a = c.execute("update approvals set version = version + 1, needed = %s where id = %s returning *",
                              (max(s["needed"] for s in steps), aid)).fetchone()
        if read and read["rule"]:           # read back to him; a rule only on his own Yes
            offer_rule(c, aid, text, read["rule"], [s["action_type"] for s in steps] or [a["action_type"]])
        if action == "approve" and read and read["now"] == "unclear" and not settle:
            # nothing is counted: one short question on the same card, with his words kept in its box
            c.execute("update approvals set question = %s, answer = %s where id = %s", (read["ask"], text, aid))
            store.say(c, S.console, "owner", f"gate/{aid}", f"Asked back about your words \"{text[:300]}\": {read['ask']}")
            if request.headers.get("x-requested-with") == "fetch":
                return JSONResponse({"outcome": "asked back", "ask": read["ask"]})
            return RedirectResponse(f"{back}#approval-{aid}", status_code=303)
        if action == "refuse":
            c.execute("update approvals set state = 'refused', answer = %s, decided_at = now(), question = '' where id = %s", (text, aid))
            outcome = "refused"
            if text:
                refused_words(c, a, steps, text)
        elif action == "approve" and a["needed"] > 1 and not (re.fullmatch(r"[0-9]{1,3}", seen_n) and int(seen_n) == a["confirmations"]):
            # A request that needs more than one yes takes an Approve only from a card that showed the count the record
            # holds now. The same press sent again (a lost answer, a double press) showed an older count, and a page
            # from before this field carries none: neither is a further yes. Nothing changes; the page he comes back
            # to shows where the request stands, and its card can be pressed. (0.9.90: until then the same form sent
            # twice was both approvals.)
            if request.headers.get("x-requested-with") == "fetch":
                # said in words: a thread page from before this release shows what a refusal says and frees its
                # buttons; told "done", it waited for a change of the card that never came
                raise HTTPException(409, "Not counted: this page is older than the console, or this press was already "
                                         "counted. Load the page again, then press on the card as it stands.")
            return RedirectResponse((back if back.startswith("/talk/") or back == "/waiting" else "/waiting") + f"#approval-{aid}",
                                    status_code=303)
        elif action == "approve":
            n = a["confirmations"] + 1
            done = n >= a["needed"]
            settled = settle or ("change" if read["now"] == "changes" else "as shown") if settle or read else a["settled"]
            a = c.execute("update approvals set confirmations = %s, answer = %s, state = %s, decided_at = %s, settled = %s, question = '' "
                          "where id = %s returning *", (n, text or a["answer"], "approved" if done else "pending",
                                                       dt.datetime.now(dt.timezone.utc) if done else None, settled, aid)).fetchone()
            if done:
                c.execute("update approvals set mark = %s where id = %s", (his_mark(*yes_of(a, steps)), aid))
            outcome = "approved" if done else "approved once"
        else:
            raise HTTPException(400, "unknown action")
        # The second question: how this type is treated from now on. Saved as the owner's rule.
        # Saved when the request is settled, not on the first of two presses (0.9.90: "never ask" given with the first
        # press was the rule at once, and the same action asked again passed while its card still waited for the second).
        # Kept on the card from the first press, and saved with the last one (1.1.7: until then it was thrown away, and
        # he had to choose it again).
        ruled = treat_type if treat_type in {s["action_type"] for s in steps} else a["action_type"]
        if outcome == "approved once":
            if treat in TREATMENTS:
                c.execute("update approvals set wanted = %s where id = %s", (Jsonb({"kind": ruled, "treat": treat}), aid))
            treat = ""
        elif outcome == "approved" and treat not in TREATMENTS and isinstance(a["wanted"], dict):     # a refusal drops it
            ruled, treat = str(a["wanted"].get("kind") or ruled), str(a["wanted"].get("treat") or "")
        if treat == "never ask" and his_words.always(ruled):
            treat = ""          # asked every time, whatever is saved (a folder to be trusted: 0.9.88; data, payments, his rules: 1.1.7)
        if treat in TREATMENTS:
            save_rule(c, ruled, treat, text)
        # The decision is recorded in the owner's name, signed.
        said = f"{outcome}: " + (" || ".join(f"{s['n']}. {s['summary']}" for s in steps) if len(steps) > 1 else steps[0]["summary"] if steps else a["summary"]) \
               + (f" | rule for {ruled} from now on: {treat}" if treat in TREATMENTS else "") \
               + (f" | {text}" if text else "")
        store.say(c, S.owner, a["requested_by"], f"gate/{aid}", said)
        if outcome == "approved" and a["job_id"] and a["action_type"] == "trust.folder":
            # a session that waited for his word on its folder is opened now, as it was asked for (0.9.88)
            j = c.execute("select agent, runner, payload, created_by, ticket_id from jobs where id = %s and kind = 'session'",
                          (a["job_id"],)).fetchone()
            if j:
                store.enqueue_job(c, j["created_by"], "session", agent=j["agent"], ticket=j["ticket_id"], runner=j["runner"],
                                  front=True, payload={**(j["payload"] or {}), "approval": str(aid)})
        elif outcome == "approved" and a["job_id"]:      # hand the step back to the agent that was stopped
            j = c.execute("select agent, kind, ticket_id, runner, payload, state, claimed_by, result, created_by from jobs where id = %s",
                          (a["job_id"],)).fetchone()
            if j and j["agent"]:
                p, was = j["payload"] or {}, j["result"] or {}
                if j["kind"] == "session" and not was.get("cwd"):
                    # an interactive session works in the folder it was opened in: its step runs there, never in the
                    # agent's own folder (a review of 0.9.88)
                    was = {**was, "cwd": str(was.get("folder") or p.get("folder") or "")}
                if j["state"] == "claimed":
                    # a job still running keeps what the runner learned of it (its session, tool, model, effort,
                    # folder) on its payload until it ends; read there as if it had ended
                    was = {**{k: v for k, v in p.items() if k in ("session", "cli", "ran_model", "ran_effort", "cwd")}, **was}
                # His yes does not wait behind whatever else is queued for that agent: the step
                # goes to the front. It is carried out in the stopped job's own session, on the
                # machine that holds it, so the agent has its context. If that job is still
                # running, the step waits until it ends and is never run beside it: two runs on
                # one ticket at once act on a stale view of each other's work (13 Dec 2026:
                # five runs on one answer; an approved edit failed because the asking
                # job was rewriting the same file). Only a stopped interactive session, which may
                # stay open for hours, still has its step run beside it.
                running = j["state"] == "claimed"
                beside = running and j["kind"] == "session"
                session = "" if j["kind"] == "session" else str(was.get("session") or was.get("session_id") or "")
                how = {"beside": True} if beside else {"resume_session": session} if session else {}
                # A step of a reply of his that the console bound to one ticket, still open, is work on that ticket
                # (0.9.96: it carried neither the ticket nor the binding, and the ticket could be put on his list while
                # the step ran). A reply bound to several tickets is left as it was: one action cannot be said to be
                # for each of them, or for those of them still open (a known limit, docs/INTAKE.md).
                replied = [str(b["id"]) for b in (p.get("bound") or []) if isinstance(b, dict) and b.get("id")] \
                    if j["kind"] == "talk" and j["created_by"] == "owner" and isinstance(p.get("bound"), list) else []
                one = replied[0] if len(replied) == 1 and not j["ticket_id"] and not p.get("for_ticket") and c.execute(
                    "select 1 from tickets where id = %s and status not in ('done', 'dropped')", (replied[0],)).fetchone() else ""
                step = store.enqueue_job(c, "owner", "call", agent=j["agent"], ticket=j["ticket_id"], front=True,
                                  runner=(j["claimed_by"] if session or (running and not beside) else None) or j["runner"],
                                  payload={
                    # His own answer, not a relay: a model that reads "approved" from another agent rightly refuses it,
                    # so the step says where the approval was given and names its record.
                    "instruction": step_words(a, steps, aid, text or a["answer"])
                                   + ("" if j["ticket_id"] else " If this finishes work recorded on a ticket, write what "
                                      "happened on that ticket (sut note), so he is never asked about work already done."),
                    "reply_thread": p.get("thread") or p.get("reply_thread") or f"agent/{j['agent']}",
                    "approval": str(aid), **how, **({"home": home_of(j)} if home_of(j) else {}),
                    # a step of work another agent asked for is that work still: its end goes back with the rest (1.1.9)
                    **({k: p[k] for k in ("asked_in", "asked_thread") if p.get(k)}),
                    # the tool the stopped job ran on: its session is that tool's, and a choice beside Send or a
                    # routing rule must not send the step to another tool's store (found by the review of 0.9.81)
                    # (the runner records it when the job starts; a choice beside Send is on the job's payload too)
                    **({"cli": str(was.get("cli") or p.get("cli"))} if was.get("cli") or p.get("cli") else {}),
                    # the model and effort that job ran on (it resumes that session: a question, a routine or a message
                    # each had its own), else his choice for it; and the rules for his messages if it was one
                    **{k: str(was.get("ran_" + k) or p.get(k)) for k in ("model", "effort") if was.get("ran_" + k) or p.get(k)},
                    # routed as the job it was stopped in (if its model was not recorded, the same kind and tier pick it)
                    "route_as": str(p.get("route_as") or j["kind"]) if j["kind"] in ("talk", "routine", "call") else "call",
                    **({"was_question": True} if p.get("answer_only") or p.get("was_question") else {}),
                    # a step of work the chief handed on is that work still: it counts on the ticket it was handed for,
                    # and its end wakes the chief as the turn's own end does (0.9.89)
                    **({"handoff": p["handoff"]} if isinstance(p.get("handoff"), dict) else {}),
                    **({"for_ticket": str(p["for_ticket"])} if p.get("for_ticket") else {}),
                    **({"for_ticket": one} if one else {}),
                    # the same folder as the job it was stopped in: its session lives under that folder
                    **({"cwd": str(was["cwd"]), "cwd_why": "the folder of the job this step was stopped in"} if was.get("cwd") else {})})
                if one:
                    # connected to that ticket, as the reply it comes from was: other work on the ticket and this step
                    # wait for each other (the database makes links from the ticket a job carries and from a reply's
                    # binding, and this step has neither)
                    c.execute("update jobs set links = array_append(links, %s) where id = %s and not (%s = any(links))",
                              (f"ticket:{one}", step, f"ticket:{one}"))
                if running and not beside:
                    # connected to the job it was stopped in, so claim_next starts it only when that job has ended
                    c.execute("update jobs set links = array_append(links, %s) where id = any(%s) and not (%s = any(links))",
                              (f"job:{a['job_id']}", [a["job_id"], step], f"job:{a['job_id']}"))
    if request.headers.get("x-requested-with") == "fetch":
        return JSONResponse({"outcome": outcome})
    # back to the card itself, not to the top of the page: with many requests waiting, the one he pressed on is the
    # one he sees (and presses again, when it needs two)
    return RedirectResponse(f"{back}#approval-{aid}", status_code=303)
