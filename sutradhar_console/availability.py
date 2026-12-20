# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Whether each tool can run now, on each machine: one record in PostgreSQL (`tool_state`, migration 0026).

Kept true by code only, never by a model:
  - every run: a run that succeeds makes its tool (and the model it ran) usable; a limit a run meets makes it
    limited until the reset the tool reported, or out of credits;
  - a runner's test call (`probe`): a tool that is out of credits, broken, or past the time its limit said it resets
    is sent a small call ("reply ok") at the waits of the setting `probe_minutes`, and the tool's own report decides;
  - the owner's Try now.
The choice of a reviewer reads it (`blocks`, through `tool_can_run`); a carry-on ends when it says the tool is back;
`sut tools` prints it. A model, the chief included, only reads it. Work sent to a named tool is not refused because
the record has it out: it runs, meets the limit and is held as before.

model '' is the tool's account on that machine: credits and a broken install are of the account; a timed limit may
be of one model ("your Fable limit").
"""
from __future__ import annotations

import datetime as dt
import time

from psycopg.types.json import Jsonb

from sutradhar_agent import limits, settings

ACCOUNT = "(its account)"   # for blocks: only what holds the whole account counts, not one model's own limit
LEASE_MINUTES = 10          # a test call handed to a runner is not handed out again for this long


def short(model: str) -> str:
    """One name for a model in the record, whichever form a report gives: "claude-fable-5-2" and "Fable" are "fable"."""
    return limits.model_name(model or "").lower()


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _steps(runner: str = "") -> list[int]:
    return settings.probe_minutes(runner) or [15]


def wait_after(fails: int, runner: str = "") -> int:
    """Minutes to the next test call after this many failed ones in a row (0: the first test after going out)."""
    steps = _steps(runner)
    return steps[min(max(fails, 0), len(steps) - 1)]


def went_out(c, runner: str, cli: str, model: str, how: str, minutes: int | None, reason: str = "", window: str = "",
             scope: str = "") -> None:
    """A run or a test of the check met a limit (`how` "credits" for an empty account, anything else a timed limit
    of `minutes`). Out of credits is the account's; a timed limit is the model's when the tool named one."""
    evidence = Jsonb({"said": (reason or "")[:500], "how": how or "", "window": window or ""})
    if how == "credits":
        # Already known to be out: its schedule of tests stands (a second job meeting it must not push it back).
        c.execute("insert into tool_state (runner, cli, model, state, source, evidence, next_probe_at, probe_fails) "
                  "values (%s, %s, '', 'credits', 'hold', %s, now() + make_interval(mins => %s), 0) "
                  "on conflict (runner, cli, model) do update set "
                  "since = case when tool_state.state = 'credits' then tool_state.since else now() end, "
                  "next_probe_at = case when tool_state.state = 'credits' then tool_state.next_probe_at "
                  "else excluded.next_probe_at end, "
                  "probe_fails = case when tool_state.state = 'credits' then tool_state.probe_fails else 0 end, "
                  "state = 'credits', until = null, checked_at = now(), source = 'hold', evidence = excluded.evidence",
                  (runner, cli, evidence, wait_after(0, runner)))
        return
    minutes = max(1, int(minutes or 30))
    # A window of the tool's whole account (as the tool reports it: `scope`; with no report, the 5-hour window) holds
    # every model: the account is marked instead of the model, so a review is not sent on to a sibling model into the
    # same limit, and its return is one test call and one notice. One
    # model's own window (claude's recorded case: "You've hit your Fable limit ... Switch to another model", the
    # account's weekly window still allowed) marks that model only; so too whenever the tool's own words name the
    # model or point to another one.
    said = (reason or "").lower()
    account = scope == "account" or (not scope and window == "5-hour")
    whole = account and bool(short(model)) and short(model) not in said and "another model" not in said
    # The account's record alone when the limit is the account's: it keeps every model back, and its return is one
    # test call and one notice; a model's own limit is that model's record.
    _limited(c, runner, cli, "" if whole else short(model), minutes, evidence)


def _limited(c, runner: str, cli: str, model: str, minutes: int, evidence) -> None:
    c.execute("insert into tool_state (runner, cli, model, state, until, source, evidence, next_probe_at, probe_fails) "
              "values (%s, %s, %s, 'limited', now() + make_interval(mins => %s), 'hold', %s, "
              "now() + make_interval(mins => %s), 0) "
              "on conflict (runner, cli, model) do update set "
              "since = case when tool_state.state = 'limited' then tool_state.since else now() end, "
              "state = 'limited', until = excluded.until, next_probe_at = excluded.next_probe_at, probe_fails = 0, "
              "checked_at = now(), source = 'hold', evidence = excluded.evidence",
              (runner, cli, model, minutes, evidence, minutes))


def worked(c, runner: str, cli: str, model: str = "", source: str = "run", evidence: dict | None = None,
           started: dt.datetime | None = None) -> list[str]:
    """A run (or a test call, or the owner's Try now) on this tool succeeded: its account, and the model it ran, are
    usable. Returns the models ('' for the account) that were out and are back, for the caller to act on. A run that
    `started` before the tool was marked out says nothing about it since: that mark stands."""
    model = short(model)
    ev = Jsonb(evidence or {})
    after = "(state = 'usable' or %s::timestamptz is null or since < %s::timestamptz)"
    back = [r["model"] for r in c.execute(
        "select model from tool_state where runner = %s and cli = %s and state <> 'usable' and (model = '' or model = %s) "
        "and (%s::timestamptz is null or since < %s::timestamptz)", (runner, cli, model, started, started)).fetchall()]
    c.execute("insert into tool_state (runner, cli, model, state, source, evidence) values (%s, %s, '', 'usable', %s, %s) "
              "on conflict (runner, cli, model) do update set "
              "since = case when tool_state.state = 'usable' then tool_state.since else now() end, "
              "state = 'usable', until = null, next_probe_at = null, probe_fails = 0, checked_at = now(), "
              "source = excluded.source, evidence = case when excluded.evidence = '{}'::jsonb then tool_state.evidence "
              "else excluded.evidence end where " + after.replace("state", "tool_state.state").replace("since", "tool_state.since"),
              (runner, cli, source, ev, started, started))
    if model:
        c.execute("update tool_state set since = case when state = 'usable' then since else now() end, state = 'usable', "
                  "until = null, next_probe_at = null, probe_fails = 0, checked_at = now(), source = %s "
                  "where runner = %s and cli = %s and model = %s and " + after, (source, runner, cli, model, started, started))
    return back


def probed(c, runner: str, cli: str, model: str, outcome: str, minutes: int | None = None, said: str = "") -> list[str]:
    """What a runner's test call found: "ok", "credits", "limited" (with minutes), "broken" (a fault the tool itself
    showed), or "unsure" (the call showed nothing either way: it ran out of time, the network dropped). Returns the
    models that are back when it was ok. Unsure changes no state: only a shown fault keeps a tool from work; the next
    test is spaced out as after a failed one."""
    model = short(model)
    ev = {"said": (said or "")[:500], "outcome": outcome, "tested_at": time.time()}
    if outcome == "ok":
        return worked(c, runner, cli, model, "probe", ev)
    if outcome == "unsure":
        row = c.execute("select probe_fails from tool_state where runner = %s and cli = %s and model = %s",
                        (runner, cli, model)).fetchone()
        c.execute("update tool_state set probe_fails = probe_fails + 1, checked_at = now(), "
                  "evidence = evidence || %s, next_probe_at = now() + make_interval(mins => %s) "
                  "where runner = %s and cli = %s and model = %s",
                  (Jsonb({"last_test": ev}), wait_after((row["probe_fails"] if row else 0) + 1, runner), runner, cli, model))
        return []
    if outcome == "limited":
        went_out(c, runner, cli, model, "said", minutes, said)
        c.execute("update tool_state set source = 'probe' where runner = %s and cli = %s and model = %s", (runner, cli, model))
        return []
    state = "credits" if outcome == "credits" else "broken"
    row = c.execute("select probe_fails from tool_state where runner = %s and cli = %s and model = %s",
                    (runner, cli, model)).fetchone()
    fails = (row["probe_fails"] if row else 0) + 1
    c.execute("insert into tool_state (runner, cli, model, state, source, evidence, next_probe_at, probe_fails) "
              "values (%s, %s, %s, %s, 'probe', %s, now() + make_interval(mins => %s), %s) "
              "on conflict (runner, cli, model) do update set "
              "since = case when tool_state.state = excluded.state then tool_state.since else now() end, "
              "state = excluded.state, until = null, checked_at = now(), source = 'probe', evidence = excluded.evidence, "
              "next_probe_at = excluded.next_probe_at, probe_fails = excluded.probe_fails",
              (runner, cli, model, state, Jsonb(ev), wait_after(fails, runner), fails))
    return []


def owner_try(c, runner: str, cli: str, model: str = "") -> int:
    """The owner pressed Try now (he refilled it, or lifted the limit): the tool is no longer kept back, and the next
    run's outcome decides; a run that succeeds tells him it is back, one that meets the limit again marks it again.
    Nothing is tested meanwhile. Returns how many records changed."""
    return c.execute("update tool_state set state = 'limited', until = now(), next_probe_at = null, probe_fails = 0, "
                     "checked_at = now(), source = 'owner' where runner = %s and cli = %s and state <> 'usable' "
                     "and (model = '' or %s = '' or model = %s)", (runner, cli, short(model), short(model))).rowcount


def due(c, runner: str) -> list[dict]:
    """The test calls this runner should make now, each handed out once (a lease of LEASE_MINUTES): tools out of
    credits or broken whose next test is due, and timed limits past the reset the tool gave."""
    return [dict(r) for r in c.execute(
        "update tool_state set next_probe_at = now() + make_interval(mins => %s) "
        "where runner = %s and next_probe_at <= now() and (state in ('credits', 'broken') "
        "or (state = 'limited' and coalesce(until, now()) <= now())) "
        "returning cli, model, state, probe_fails", (LEASE_MINUTES, runner)).fetchall()]


def seen_windows(c, runner: str, cli: str, model: str, windows: list) -> None:
    """How full each usage window is, as a run reported it: kept with the tool's record, so a restart keeps it."""
    named = [{**w, "model": model or ""} for w in windows[:6]]       # as the tool names it: the console's key after a restart
    c.execute("insert into tool_state (runner, cli, model, state, source, windows) values (%s, %s, %s, 'usable', 'windows', %s) "
              "on conflict (runner, cli, model) do update set windows = excluded.windows, checked_at = now()",
              (runner, cli, short(model), Jsonb(named)))


def all_windows(c) -> dict:
    """Every window on record, keyed as the console's WINDOWS: (runner, cli, model, window) -> how full."""
    out = {}
    for r in c.execute("select runner, cli, model, windows from tool_state where windows <> '[]'::jsonb").fetchall():
        for w in r["windows"] or []:
            try:
                out[(r["runner"], r["cli"], str(w.get("model", r["model"]) or ""), str(w.get("window") or "")[:40])] = {
                    "used": float(w.get("used") or 0), "resets_at": int(w.get("resets_at") or 0), "stopped": bool(w.get("stopped"))}
            except (TypeError, ValueError, AttributeError):
                continue
    return out


def blocks(c, cli: str, model: str = "", runner: str = "") -> tuple[bool, float | None, str]:
    """Whether the record keeps this tool (and model) from running now: (blocked, until when if known, why).
    A model left unnamed is kept back by any model's limit: a run on the default may be that model. No runner named:
    any machine's record counts."""
    rows = c.execute(
        "select runner, model, state, until, since, next_probe_at from tool_state where cli = %s and state <> 'usable' "
        "and (%s = '' or runner = %s) and (model = '' or %s = '' or model = %s)",
        (cli, runner, runner, short(model), short(model))).fetchall()
    now = _now()
    out, until, why = False, None, ""
    for r in rows:
        if r["state"] == "limited":
            if r["until"] and r["until"] > now:
                out, until = True, min(until or r["until"].timestamp(), r["until"].timestamp())
                why = why or "at its limit"
            continue
        out = True
        why = "out of credits" if r["state"] == "credits" else "broken (it could not be run)"
    if out and any(r["state"] in ("credits", "broken") for r in rows):
        until = None                    # no time it frees up by itself is known
    return out, until, why


def state_rows(c) -> list[dict]:
    """The whole record, for `sut tools` and the Settings page."""
    return [dict(r) for r in c.execute(
        "select runner, cli, model, state, until, since, checked_at, source, evidence, next_probe_at, probe_fails, windows "
        "from tool_state order by runner, cli, model").fetchall()]
