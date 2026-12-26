# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Which run holds a job, and what may still be done with it: the one owner of that question (docs/ARCHITECTURE.md,
"Who owns which decision"; docs/SURVIVE.md).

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


def holds(c: psycopg.Connection, jid: uuid.UUID | str, who: str, kind: str = "") -> bool:
    """Whether this runner holds this job now."""
    return c.execute(f"select 1 from jobs where {HELD} and (%(kind)s = '' or kind = %(kind)s)",
                     {"jid": jid, "who": who, "kind": kind}).fetchone() is not None


def alive(c: psycopg.Connection, jid: uuid.UUID | str, who: str, said: dict) -> dict | None:
    """The runner says the job goes on, and what it is doing now. None when it does not hold it."""
    return c.execute(f"update jobs set heartbeat_at = now(), result = coalesce(result, '{{}}'::jsonb) || %(said)s where {HELD} "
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
        "not_before = coalesce(%(at)s::timestamptz, now() + make_interval(secs => %(secs)s)), "
        "payload = (payload - %(drop_payload)s::text[]) || %(payload)s, "
        "result = (coalesce(result, '{}'::jsonb) - %(drop_result)s::text[]) || %(result)s "
        f"where {HELD} and (%(kind)s = '' or kind = %(kind)s) and (%(not_kind)s = '' or kind <> %(not_kind)s) returning *",
        {"jid": jid, "who": who, "at": at, "secs": minutes * 60, "payload": Jsonb(payload or {}), "drop_payload": list(drop_payload),
         "result": Jsonb(result or {}), "drop_result": list(drop_result), "kind": kind, "not_kind": not_kind}).fetchone()


def finish(c: psycopg.Connection, jid: uuid.UUID | str, who: str, state: str, result: dict) -> bool:
    """The runner reports how the job ended. False when it does not hold it: then nothing is changed."""
    return c.execute(f"update jobs set state = %(state)s, finished_at = now(), result = coalesce(result, '{{}}'::jsonb) || %(result)s "
                     f"where {HELD}", {"jid": jid, "who": who, "state": state, "result": Jsonb(result)}).rowcount == 1
