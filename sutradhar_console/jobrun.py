# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Which run holds a job, and what may still be done with it: the one owner of that question (docs/ARCHITECTURE.md,
"Who owns which decision"; docs/SURVIVE.md).

Since 1.4.0 each time a job is taken is a run with an id of its own (`current_run`, migration 0037). Every report of the
run carries it. What a run that no longer holds the job says is refused in one place (`replaced`, asked by the console for
every signed call), and a run that goes quiet in work that may have changed something is not replaced by a second one:
whether it has ended is not known (`silent_since`). It goes on when it answers, when its runner says it holds it no more
(`let_go`), or when the owner says so (`go_on_without`).

A job is held by one runner at a time. Everything that says a held job is alive, puts it back in the queue or ends it
goes through the functions here; none of them does anything to a job the caller does not hold. A caller that writes
these states itself is caught by tests/test_jobrun.py.
"""
from __future__ import annotations

import datetime as dt
import uuid

import psycopg
from psycopg.types.json import Jsonb

HELD = "id = %(jid)s and state = 'claimed' and (%(who)s = '' or claimed_by = %(who)s)"


MINE = "its runner put it back"          # a run that gave the job back itself may still say its last words about it
LOST = "runner stopped answering, 3 attempts"
PAST = ("past_runs = past_runs || case when current_run is null then '[]'::jsonb else jsonb_build_array(jsonb_build_object("
        "'run', current_run, 'runner', claimed_by, 'at', now(), 'why', %(why)s::text)) end, current_run = null, silent_since = null")


def begin(c: psycopg.Connection, jid: uuid.UUID | str) -> str:
    """A job has just been taken by a runner that knows of runs: this taking is a run of its own. Returns its id."""
    return str(c.execute("update jobs set current_run = %s, silent_since = null where id = %s and state = 'claimed' returning current_run",
                         (uuid.uuid4(), jid)).fetchone()["current_run"])


def replaced(c: psycopg.Connection, jid: uuid.UUID | str, run: uuid.UUID | str) -> dict | None:
    """None when this run may still speak for its job; else when it was replaced and why. A job taken by a runner from
    before runs had ids says nothing either way."""
    j = c.execute("select current_run, past_runs from jobs where id = %s", (jid,)).fetchone()
    if not j or (j["current_run"] is None and not j["past_runs"]) or str(j["current_run"]) == str(run):
        return None
    past = next((x for x in reversed(j["past_runs"]) if x.get("run") == str(run)), None)
    if j["current_run"] is None and past and past is j["past_runs"][-1] and past.get("why") == MINE:
        return None
    return {"at": (past or {}).get("at", ""), "why": (past or {}).get("why", "it is not a run of this job")}


def give_up_run(c: psycopg.Connection, where: str, args: dict, why: str, tries: int = 3) -> list[dict]:
    """The runs that match are over without a report: their jobs start again (told that they were interrupted), or fail
    after `tries` of them."""
    return c.execute(
        "update jobs set state = case when attempts >= %(tries)s then 'failed' else 'queued' end, "
        "finished_at = case when attempts >= %(tries)s then now() end, "
        "result = coalesce(result, '{}'::jsonb) || case when attempts >= %(tries)s then jsonb_build_object('error', %(lost)s::text) "
        "else jsonb_build_object('interrupted', true) end, "
        "not_before = case when attempts >= %(tries)s then not_before else greatest(not_before, now()) end, "
        f"claimed_by = null, claimed_at = null, {PAST} where state = 'claimed' and current_run is not null and {where} "
        "returning id, agent, ticket_id, state", {**args, "why": why, "lost": LOST, "tries": tries}).fetchall()


def let_go(c: psycopg.Connection, who: str, holds: list[str]) -> list[dict]:
    """A runner that asks for work says which runs it still has. Any other run this console believes it has is over: the
    runner was started again, or never got the job it was handed, or could not report its end."""
    return give_up_run(c, "claimed_by = %(who)s and not (current_run::text = any(%(holds)s))", {"who": who, "holds": holds},
                       "its runner no longer has it")


def go_on_without(c: psycopg.Connection, jid: uuid.UUID | str) -> dict | None:
    """The owner says not to wait for a run that went quiet. None when it has answered, or ended, meanwhile."""
    got = give_up_run(c, "id = %(jid)s and silent_since is not null", {"jid": jid}, "the owner said to go on without it", tries=1_000_000)       # his word is not a failed try
    return got[0] if got else None


def stop_quiet(c: psycopg.Connection, jid: uuid.UUID | str) -> dict | None:
    """The owner stops a job whose run went quiet: nobody is there to end it, so the job ends here, saying what is not
    known. None when the run is not quiet: then its runner ends it."""
    return c.execute("update jobs set state = 'failed', finished_at = now(), result = coalesce(result, '{}'::jsonb) || jsonb_build_object("
                     "'error', 'stopped by the owner; whether its run on ' || claimed_by || ' had ended is not known'), "
                     f"{PAST} where id = %(jid)s and state = 'claimed' and silent_since is not null returning *",
                     {"jid": jid, "why": "the owner stopped it"}).fetchone()


def let_through(c: psycopg.Connection, jid: uuid.UUID | str) -> list[dict]:
    """The acts the check let an earlier run of this job do: each may have happened, and nothing here knows whether it
    did. Empty for a job's first run."""
    if not c.execute("select 1 from jobs where id = %s and past_runs <> '[]'::jsonb", (jid,)).fetchone():
        return []
    return c.execute(
        "select action_type, summary, at from (select x.action_type, x.summary, x.used_at as at from approval_acts x join approvals a "
        "on a.id = x.approval where x.used_at is not null and (a.job_id = %(jid)s or a.id::text = (select payload->>'approval' "
        "from jobs where id = %(jid)s)) union all select action_type, summary, at from looks where job_id = %(jid)s and passed) s "
        "order by at desc limit 20", {"jid": jid}).fetchall()


def holds(c: psycopg.Connection, jid: uuid.UUID | str, who: str, kind: str = "") -> bool:
    """Whether this runner holds this job now."""
    return c.execute(f"select 1 from jobs where {HELD} and (%(kind)s = '' or kind = %(kind)s)",
                     {"jid": jid, "who": who, "kind": kind}).fetchone() is not None


def alive(c: psycopg.Connection, jid: uuid.UUID | str, who: str, said: dict) -> dict | None:
    """The runner says the job goes on, and what it is doing now. None when it does not hold it."""
    return c.execute(f"update jobs set heartbeat_at = now(), silent_since = null, result = coalesce(result, '{{}}'::jsonb) || %(said)s where {HELD} "
                     "returning agent, attempts, coalesce(result ? 'stop_asked', false) as stop",
                     {"jid": jid, "who": who, "said": Jsonb(said)}).fetchone()


def put_back(c: psycopg.Connection, jid: uuid.UUID | str, who: str = "", *, at: dt.datetime | None = None, minutes: float = 0,
             payload: dict | None = None, drop_payload: tuple = (), result: dict | None = None, drop_result: tuple = (),
             kind: str = "", not_kind: str = "") -> dict | None:
    """A held job goes back in the queue, to start again at `at` (or `minutes` from now), and this try is not counted:
    nothing went wrong with the job itself (a limit, a full window, a job it must wait for). What it carries is changed
    by `payload` and `result` after `drop_payload` and `drop_result` are taken out. Returns the job, or None when the
    caller does not hold it."""
    return c.execute(
        "update jobs set state = 'queued', claimed_by = null, claimed_at = null, attempts = greatest(attempts - 1, 0), "
        f"{PAST}, "
        "not_before = coalesce(%(at)s::timestamptz, now() + make_interval(secs => %(secs)s)), "
        "payload = (payload - %(drop_payload)s::text[]) || %(payload)s, "
        "result = (coalesce(result, '{}'::jsonb) - %(drop_result)s::text[]) || %(result)s "
        f"where {HELD} and (%(kind)s = '' or kind = %(kind)s) and (%(not_kind)s = '' or kind <> %(not_kind)s) returning *",
        {"jid": jid, "who": who, "at": at, "secs": minutes * 60, "payload": Jsonb(payload or {}), "drop_payload": list(drop_payload),
         "result": Jsonb(result or {}), "drop_result": list(drop_result), "kind": kind, "not_kind": not_kind, "why": MINE}).fetchone()


def finish(c: psycopg.Connection, jid: uuid.UUID | str, who: str, state: str, result: dict) -> bool:
    """The runner reports how the job ended. False when it does not hold it: then nothing is changed."""
    return c.execute(f"update jobs set state = %(state)s, finished_at = now(), silent_since = null, "
                     f"result = coalesce(result, '{{}}'::jsonb) || %(result)s "
                     f"where {HELD}", {"jid": jid, "who": who, "state": state, "result": Jsonb(result)}).rowcount == 1
