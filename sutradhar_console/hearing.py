# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What became of the owner's words when he writes to work that is already going on: the one owner of that question
(docs/LIVE.md; docs/ARCHITECTURE.md, "Who owns which decision").

A message of his always has a job of its own, saved with it. While a live run of the same thread is at work, the message
is also given to that run. Its own job is taken away only when the run ends and says what became of it. So whatever
happens to the run, a message is never lost: at worst it is read twice, and then the second reader is told so."""
from __future__ import annotations

import uuid

import psycopg
from psycopg.types.json import Jsonb

ACCOUNTS = ("done", "needs you", "not mine")
STEPS_KEPT_DAYS = 14
# His queued messages that the live run `j` may be given: of its own thread, for its own agent, that neither name another
# tool or model (that is a run of its own), nor are his answer to a ticket or an approved step, nor may only be answered.
# A step he approved runs as a job of its own: the conversation it was asked in is the thread it reports to. He may write
# "wait" while it runs, and that is when it matters most that it is read.
THREAD = "coalesce(j.payload->>'thread', case when j.payload ? 'approval' then j.payload->>'reply_thread' end)"
FOR_IT = ("w.state = 'queued' and w.kind = 'talk' and w.created_by = 'owner' and w.agent = j.agent and w.payload ? 'message' "
          f"and w.payload->>'thread' = {THREAD} and not w.payload ?| array['bound', 'approval', 'answer', 'model', 'later'] "
          "and coalesce(w.payload->>'answer_only', '') <> 'true' and coalesce(w.payload->>'cli', j.result->>'cli', '') = coalesce(j.result->>'cli', '') "
          # one message, one run: not what another run that is still at work in the conversation was given
          "and not exists (select 1 from message_runs x join jobs o on o.current_run = x.run and o.state = 'claimed' "
          "where x.turn = w.id and x.run is distinct from j.current_run)")
LIVE = "j.state = 'claimed' and j.result->>'live' = 'true' and j.current_run is not null"


def begin(c: psycopg.Connection, jid: uuid.UUID) -> None:
    """A step he approved has just been taken by a runner whose runs are live. From here it has its place among the
    messages of its conversation, so that what he writes there waits behind it (and is given to it) and does not start a
    run of its own beside it; and his yes is held against what he writes from now, whether or not this very run turns out
    to be one that can be spoken to (another tool, a check not proven for it)."""
    c.execute(f"update jobs j set result = coalesce(result, '{{}}'::jsonb) || '{{\"yes_watched\": \"true\"}}'::jsonb, "
              f"links = case when {THREAD} is null or ('thread:' || {THREAD}) = any(links) then links else array_append(links, 'thread:' || {THREAD}) end "
              "where j.id = %s and j.state = 'claimed' and j.payload ? 'approval'", (jid,))


def give(c: psycopg.Connection, jid: uuid.UUID, run: uuid.UUID, taken: list[str], closing: bool) -> dict:
    """The runner of a live run asks what he has written since. `taken`: the messages the tool has put into its
    conversation. `closing`: the run is about to end; when nothing more is there, nothing more is given to it after this
    answer, and the runner may let it end."""
    j = c.execute(f"select j.*, {THREAD} as of_thread from jobs j where j.id = %s and j.current_run = %s and j.state = 'claimed' for update", (jid, run)).fetchone()
    if not j:
        return {"words": [], "closed": True, "interrupt": False}
    # two runs of one conversation (a talk, and a step he approved in it) ask one after the other
    c.execute("select pg_advisory_xact_lock(hashtext('sutradhar.hearing:' || %s))", (j["of_thread"] or str(jid),))
    if taken:
        c.execute("update message_runs set taken_at = coalesce(taken_at, now()), interrupt = false where run = %s and message::text = any(%s)", (run, taken))
    c.execute("insert into message_runs (message, run, job, turn) select (w.payload->>'message')::uuid, j.current_run, j.id, w.id "
              f"from jobs j join jobs w on {FOR_IT} where j.id = %s and {LIVE} on conflict do nothing", (jid,))
    rows = c.execute("update message_runs r set offered_at = now() from messages m where r.run = %s and r.offered_at is null and m.id = r.message "
                     "returning r.message, m.body, m.at, r.turn is null as passed", (run,)).fetchall()
    rows.sort(key=lambda r: r["at"])
    state = c.execute("select count(*) filter (where taken_at is null) as unread, bool_or(interrupt and taken_at is null) as now from message_runs where run = %s", (run,)).fetchone()
    closed = closing and not rows and not state["unread"]
    if closed:
        c.execute("update jobs set result = result || '{\"live\": \"closed\"}'::jsonb where id = %s", (jid,))
    return {"words": [{"id": str(r["message"]), "text": r["body"], "at": r["at"], "passed": r["passed"]} for r in rows],
            "closed": closed, "interrupt": bool(state["now"])}


def account(c: psycopg.Connection, jid: uuid.UUID, run: uuid.UUID, said: dict) -> int:
    """The run has ended and says what became of each message it took in. One that is done, or that waits on him now, is
    answered: its own job is taken away. Any other keeps its job, and is the next turn. Returns how many were answered."""
    n = 0
    for r in c.execute("select message, turn from message_runs where run = %s and job = %s and taken_at is not null", (run, jid)).fetchall():
        what = said.get(str(r["message"])) or {}
        state = str(what.get("state") or "")
        if state not in ACCOUNTS:
            continue
        c.execute("update message_runs set account = %s, said = %s where run = %s and message = %s",
                  (state, str(what.get("said") or "")[:300], run, r["message"]))
        if state != "not mine" and r["turn"]:
            n += c.execute("update jobs set state = 'cancelled', finished_at = now(), result = coalesce(result, '{}'::jsonb) || %s "
                           "where id = %s and state = 'queued'", (Jsonb({"answered_by": str(jid), "account": state}), r["turn"])).rowcount
    return n


def unread(c: psycopg.Connection, jid: str | uuid.UUID | None) -> bool:
    """Whether he has written something to this live run that it has not taken in yet. Typing does not stop the next step
    from starting; so until the run has read him, no step the check asks about goes through (the brake)."""
    if not jid:
        return False
    return c.execute(f"select 1 from jobs j where j.id = %s and {LIVE} and (exists (select 1 from message_runs r where r.run = j.current_run and r.taken_at is null) "
                     f"or exists (select 1 from jobs w where {FOR_IT} and not exists (select 1 from message_runs r where r.run = j.current_run and r.message::text = w.payload->>'message')))",
                     (str(jid),)).fetchone() is not None


def changed_his_mind(c: psycopg.Connection, jid: str | uuid.UUID | None, since) -> bool:
    """Whether he wrote anything in the conversation of this step after `since`, when he said yes to it: what he allowed
    then may not be what he wants now, so the step is put to him again. Two facts decide it, when he said yes and when he
    wrote. Never who was given his words, nor when: a rule that asked that let a "wait" through that another run had, and
    asked him again without end for one that no run had answered (two readings by another maker's model)."""
    return bool(jid and since) and c.execute(
        f"select 1 from jobs j join messages m on m.sender = 'owner' and m.thread in ({THREAD}, j.payload->>'home') and m.recorded_at > %s "
        "where j.id = %s and j.state = 'claimed' and (j.result->>'yes_watched' = 'true' or j.result->>'live' in ('true', 'closed')) limit 1",
        (since, str(jid))).fetchone() is not None


def had_before(c: psycopg.Connection, jid: str | uuid.UUID | None) -> bool:
    """Whether the message this job is for was already given to a run that never said what became of it."""
    return bool(jid) and c.execute("select 1 from message_runs r join jobs j on j.id = r.turn where j.id = %s and r.offered_at is not null "
                                   "and r.account is null and r.run is distinct from j.current_run limit 1", (str(jid),)).fetchone() is not None


def pass_on(c: psycopg.Connection, jid: uuid.UUID, who: str, from_job: uuid.UUID) -> str:
    """The agent he speaks to gives his message, itself and not its own version of it, to the run at work for the same
    conversation. Returns "" or why not."""
    j = c.execute(f"select j.* from jobs j where j.id = %s and {LIVE}", (jid,)).fetchone()
    mine = c.execute("select * from jobs where id = %s and agent = %s and state = 'claimed'", (from_job, who)).fetchone()
    if not j:
        return "that work is not running where words can be given to it; it has ended, waits, or its tool takes none"
    mid, thread = ((mine or {}).get("payload") or {}).get("message"), ((mine or {}).get("payload") or {}).get("thread")
    if not mid or not thread or thread not in (j["payload"].get("home"), j["payload"].get("thread")):
        return "only the message you were given now can be passed on, and only to work begun in the same conversation"
    m = c.execute("select sender from messages where id = %s", (mid,)).fetchone()
    if not m or m["sender"] != "owner":
        return "only the owner's own message is passed on"
    c.execute("insert into message_runs (message, run, job) values (%s, %s, %s) on conflict do nothing", (mid, j["current_run"], jid))
    return ""


def interrupt(c: psycopg.Connection, jid: uuid.UUID) -> int:
    """He does not want to wait for the running command to end before he is read."""
    return c.execute(f"update message_runs r set interrupt = true from jobs j where j.id = %s and {LIVE} and r.run = j.current_run and r.taken_at is null", (jid,)).rowcount


def step(c: psycopg.Connection, jid: uuid.UUID, run: uuid.UUID, steps: list[str]) -> None:
    n = c.execute("select coalesce(max(n), 0) as n from run_steps where run = %s", (run,)).fetchone()["n"]
    for i, s in enumerate(steps[:50], n + 1):
        c.execute("insert into run_steps (run, n, job, step) values (%s, %s, %s, %s) on conflict do nothing", (run, i, jid, str(s)[:200]))
    if steps:           # the line in his thread says it now, not with the next sign of life
        c.execute("update jobs set result = coalesce(result, '{}'::jsonb) || jsonb_build_object('step', %s::text, 'step_at', now()::text) "
                  "where id = %s and current_run = %s and state = 'claimed'", (str(steps[-1])[:200], jid, run))


def clean(c: psycopg.Connection) -> int:
    return c.execute("delete from run_steps where at < now() - make_interval(days => %s)", (STEPS_KEPT_DAYS,)).rowcount


def became(c: psycopg.Connection, days: int = 7, most: int = 200) -> list[dict]:
    """Every message of his to an agent in these days, the newest first, and what became of it, from the records of the
    jobs themselves: `state` is one of done, failed, running, waiting, quiet, needs you, answered, nothing."""
    rows = c.execute(
        "select m.id, m.at, m.thread, m.body, j.id as job, j.state as jstate, j.agent, j.result, j.silent_since, j.not_before > now() as held, "
        "j.ticket_id, r.account, r.said as rsaid, r.taken_at, r.offered_at, "
        "(select t.id from tickets t where t.status = 'waiting-owner' and (t.id = j.ticket_id or t.id = any(select substr(l, 8) from unnest(j.links) l where l like 'ticket:%%')) limit 1) as asks, "
        "(select a.body from messages a where a.thread = m.thread and a.sender not in ('owner', 'console') and a.recipient = 'owner' and a.at > m.at order by a.at limit 1) as answer, "
        "(select a.body from messages a where a.thread = m.thread and a.sender = 'console' and a.at >= m.at and a.at < m.at + interval '5 seconds' order by a.at limit 1) as console_said, "
        "(select count(*) from jobs k where k.payload->>'home' = m.thread and k.state in ('queued', 'claimed') and k.created_at > m.at) as others "
        "from messages m left join lateral (select * from jobs x where x.payload->>'message' = m.id::text and x.kind = 'talk' order by x.created_at desc limit 1) j on true "
        "left join lateral (select * from message_runs y where y.message = m.id order by y.made_at desc limit 1) r on true "
        "where m.sender = 'owner' and m.thread like 'agent/%%' and m.at > now() - make_interval(days => %s) order by m.at desc limit %s", (days, most)).fetchall()
    for m in rows:
        res = m["result"] or {}
        if m["asks"]:
            m["state"] = "needs you"
        elif m["jstate"] == "claimed":
            m["state"] = "quiet" if m["silent_since"] else "running"
        elif m["jstate"] == "queued":
            m["state"] = "waiting"
        elif m["jstate"] == "failed":
            m["state"] = "failed"
        elif m["account"] in ("done", "needs you") and m["jstate"] in ("cancelled", None):
            m["state"] = "answered" if m["account"] == "done" else "needs you"
        elif m["jstate"] == "done":
            m["state"] = "running" if m["others"] else "done"
        elif m["jstate"] is None and (m["console_said"] or m["answer"]):
            m["state"] = "answered"
        else:
            m["state"] = "nothing"
        m["said"] = m["rsaid"] or str(res.get("error") or res.get("said") or m["console_said"] or "")
    return rows
