# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A run that ends without saying where its ticket stands goes to the chief first, not to the owner's Waiting list
(1.3.2; docs/INTAKE.md, section 5, "The chief looks first"). The chief closes it with proof, gives the next step on, or
puts a real decision to him; a ticket that comes back twice with nothing settled in between goes to him with the reason.

Most tests drive the console as a runner does: they take the job, end it, and read what became of the ticket."""
import itertools
import json
import threading
import time
import uuid

import pytest

from sutradhar_agent import adapters, cli, runner
from sutradhar_console import proof
from sutradhar_db import signing, store
from test_console import FIELDS, Via, _clear_jobs, owner_signs_in, seen_now, signed, site  # noqa: F401

CHIEF = '---\nname: lead\ntitle: "The chief"\ncli: claude\n{0}runner: runner-t\nchief: true\n---\nYou lead.\n'
UNSAID = "The work on this ended without saying whether it is finished"
NUMBERS = itertools.count(3001)      # one database for the whole file: no ticket id twice
TWICE = "This came back to the chief twice and nothing was settled."


@pytest.fixture()
def desk(site, monkeypatch):  # noqa: F811
    """A console with a chief (lead), a helper, and one machine that takes work."""
    client, console, remote, root = site
    owner_signs_in(site)
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_ENDED_WORK_TO_CHIEF", "yes")
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_CALLED_WORK_WAITS_MINUTES", "0")      # a test of the caller's time sets it
    chief = root / "data" / "agents" / "lead.md"
    chief.write_text(CHIEF.format(""), encoding="utf-8")
    (chief.parent / "reviewer.md").write_text('---\nname: reviewer\ntitle: "Reads what goes out"\ncli: claude\nrunner: runner-t\n---\nYou read.\n',
                                              encoding="utf-8")
    if "lead" not in remote:
        w = signing.create_writer("lead", with_login=False)
        store.register_writer(store.default_db(), w.name, w.key_id, w.public_bytes, "agent")
        remote["lead"] = w
    _clear_jobs(console)
    monkeypatch.setitem(console.SEEN, "runner-t", time.time())
    rung = []
    monkeypatch.setattr(console.S.push, "notify", lambda *a, **k: rung.append(a))

    class Desk:
        api, helper, lead = Via(client, remote["runner-t"]), Via(client, remote["helper"]), Via(client, remote["lead"])

        def __init__(self):
            self.console, self.client, self.remote, self.rung, self.chief = console, client, remote, rung, chief

        def ticket(self, **fields):
            tid = f"T-{next(NUMBERS)}"
            with console.S.pool.connection() as c:
                store.append(c, console.S.owner, tid, "ticket.created", {"fields": {**FIELDS, "id": tid, "status": "open",
                             "waiting_on": "", "title": f"Nightly copies {tid}", "next_step": "Look at the first copy",
                             "due": "2026-12-20", **fields}})
            return tid

        def job(self, tid, by="helper", agent="helper", kind="call", **payload):
            """A job on the ticket, taken by the runner."""
            with console.S.pool.connection() as c:
                jid = store.enqueue_job(c, by, kind, agent=agent, ticket=tid or None, runner="runner-t",
                                        payload={"instruction": "x", **payload})
                c.execute("update jobs set state = 'claimed', claimed_by = 'runner-t', attempts = 1, heartbeat_at = now(), "
                          "claimed_at = now() where id = %s", (jid,))
            return jid

        def end(self, jid, said="Done, I think.", failed="", **result):
            self.api.call("POST", f"/api/jobs/{jid}/finish", {"state": "failed", "result": {"error": failed, **result}} if failed
                          else {"state": "done", "result": {"said": said, **result}})

        def take(self):
            return self.api.call("POST", "/api/jobs/claim")["job"]

        def turns(self, tid, states=("queued", "claimed")):
            """The chief's turns over this ticket because it came back."""
            with console.S.pool.connection() as c:
                return c.execute("select * from jobs where ticket_id = %s and payload ? 'came_back' and state = any(%s) "
                                 "order by created_at", (tid, list(states))).fetchall()

        def has(self, tid):
            with console.S.pool.connection() as c:
                return c.execute("select status, fields from tickets where id = %s", (tid,)).fetchone()

        def seen(self, tid):
            with console.S.pool.connection() as c:
                return c.execute("select max(seq) as n from events where ticket_id = %s", (tid,)).fetchone()["n"]

        def step(self, tid):
            t = self.has(tid)
            assert t["status"] == "waiting-owner", t["status"]
            return t["fields"]["next_step"]

        def line(self, tid):
            """The console's last words on the ticket."""
            with console.S.pool.connection() as c:
                p = c.execute("select payload from events where ticket_id = %s and writer = 'console' order by seq desc limit 1",
                              (tid,)).fetchone()["payload"]
            return p.get("note") or p.get("text")

        def sweep(self):
            with console.S.pool.connection() as c:
                return console.sweep(c, time.time())

        def sql(self, *a):
            with console.S.pool.connection() as c:
                c.execute(*a)

        def rang(self, tid):
            return [a for a in rung if any(tid in str(x) for x in a)]

        def sut(self, w, *argv):
            monkeypatch.setattr(cli, "Client", lambda: Via(client, remote[w]))
            monkeypatch.setattr("sys.argv", ["sut", *argv])
            return cli.main()

    yield Desk()
    chief.unlink(missing_ok=True)
    _clear_jobs(console)


def test_work_finished_at_night_and_left_open_for_the_morning_goes_to_the_chief(desk, monkeypatch):
    """An agent finished late in the evening and left the ticket open, due the next day, with a next step for the
    morning. Half an hour later the ticket was on the owner's Waiting list. Four earlier runs had ended on it."""
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_CALLED_WORK_WAITS_MINUTES", "30")
    tid = desk.ticket()
    early = desk.job(tid, by="lead")
    late = desk.job(tid, by="lead")
    desk.end(early, "Restored the copy in a test: it matches.")
    desk.end(late, "The schedule is on. Tomorrow after 08:30 look at the first copy, then close this.")
    assert desk.has(tid)["status"] == "open" and not desk.turns(tid)        # its caller's half hour, as before
    desk.sql("update jobs set finished_at = finished_at - interval '31 minutes' where id = any(%s)", ([early, late],))
    desk.sweep()
    t = desk.has(tid)
    assert (t["status"], t["fields"]["next_step"], t["fields"]["due"]) == ("open", "Look at the first copy", "2026-12-20")
    turn, = desk.turns(tid)
    assert (turn["agent"], turn["created_by"], turn["kind"], turn["payload"]["came_back"]["times"]) == ("lead", "console", "call", 1)
    told = turn["payload"]["instruction"]
    assert "Tomorrow after 08:30 look at the first copy" in told and "Restored the copy in a test" in told      # both answers
    assert not desk.rang(tid) and "It goes to lead, the chief, and not to the owner" in desk.line(tid)
    desk.sweep()
    assert len(desk.turns(tid)) == 1            # and the sweep does not start a second


def test_the_chief_sets_the_wait_and_the_ticket_is_nobody_elses(desk):
    tid = desk.ticket()
    desk.end(desk.job(tid, by="owner"), "Waits for the copy of tonight.")
    turn = desk.take()
    assert turn["payload"]["came_back"]["times"] == 1
    desk.lead.event(tid, "ticket.changed", {"set": {"status": "waiting-outside", "waiting_on": "the copy of 02:15"}, "job": turn["id"]})
    desk.end(turn["id"], "It waits for the copy of tonight.")
    desk.sweep()
    assert desk.has(tid)["status"] == "waiting-outside" and not desk.turns(tid) and not desk.rang(tid)
    with desk.console.S.pool.connection() as c:
        assert not c.execute("select 1 from jobs where result ? 'outcome_waits'").fetchone()        # nothing waits on it any more


def test_the_chiefs_own_silent_run_counts_and_the_second_goes_to_him(desk):
    """His words: "if the same ticket comes back to you twice without moving, it comes to me with one plain sentence
    saying why". The chief's own run is a run like any other: it comes back once, is put to him by the chief the second
    time, and by the console when the chief does not."""
    tid = desk.ticket()
    desk.end(desk.job(tid, by="owner", agent="lead"), "Looked at it.")
    first = desk.take()
    assert (first["agent"], first["payload"]["came_back"]["times"]) == ("lead", 1)
    desk.end(first["id"], "I looked again.")
    second = desk.take()
    assert second["payload"]["came_back"]["times"] == 2 and desk.has(tid)["status"] == "open"
    assert "This turn has one task" in second["payload"]["instruction"] and "sut call" not in second["payload"]["instruction"]
    assert not desk.rang(tid)
    desk.end(second["id"], "Still not sure.")
    assert desk.step(tid) == TWICE + " What was done is in the note below: say what happens next."
    assert not desk.turns(tid) and len(desk.rang(tid)) == 1 and "Still not sure." in desk.line(tid)


def test_the_chief_puts_it_to_him_the_second_time(desk):
    tid = desk.ticket()
    desk.end(desk.job(tid), "Half of it works.")
    desk.end(desk.take()["id"], "Hm.")
    second = desk.take()
    desk.lead.event(tid, "ticket.changed", {"set": {"status": "waiting-owner", "waiting_on": "owner", "next_step":
                    "Nobody can tell whether the old copies may go. May they go?"}, "job": second["id"]})
    desk.end(second["id"], "Asked him.")
    assert desk.step(tid).startswith("Nobody can tell") and len(desk.rang(tid)) == 1


def test_a_next_step_handed_on_that_ends_silently_is_the_second_time(desk):
    """Handing on is no decision on the ticket: nothing but a moved status is, so agents cannot pass it round."""
    tid = desk.ticket()
    desk.end(desk.job(tid), "Part one.")
    first = desk.take()
    desk.lead.call("POST", "/api/jobs", {"agent": "helper", "kind": "call", "ticket": tid, "job": first["id"],
                                         "payload": {"instruction": "Do part two."}})
    desk.end(first["id"], "Handed part two on.")
    assert not desk.turns(tid) and desk.has(tid)["status"] == "open"
    two = desk.take()
    assert two["agent"] == "helper"
    desk.helper.event(tid, "ticket.changed", {"set": {"next_step": "Part three"}})         # progress, not a decision
    desk.helper.event(tid, "ticket.changed", {"set": {"status": "open"}})                   # what it already was
    desk.end(two["id"], "Part two.")
    second, = desk.turns(tid)
    assert second["payload"]["came_back"]["times"] == 2
    for said in ("Part one.", "Part two.", "Handed part two on."):
        assert said in second["payload"]["instruction"], said


@pytest.mark.parametrize("who", ["an agent", "the owner's answer", "the owner's start"])
def test_a_ticket_decided_in_between_starts_to_count_again(desk, who):
    tid = desk.ticket()
    desk.end(desk.job(tid), "One.")
    first = desk.take()
    if who == "an agent":
        desk.helper.event(tid, "ticket.changed", {"set": {"status": "waiting-outside", "waiting_on": "the vendor"}})
        desk.helper.event(tid, "ticket.changed", {"set": {"status": "open"}})
    elif who == "the owner's answer":
        with desk.console.S.pool.connection() as c:
            desk.console.owner_decision(c, tid, "answer", "Go on with it")
    else:
        with desk.console.S.pool.connection() as c:
            desk.console.owner_decision(c, tid, "start", "")
    desk.sql("update jobs set state = 'cancelled' where id = %s", (first["id"],))
    desk.end(desk.job(tid), "Two.")
    assert desk.turns(tid)[-1]["payload"]["came_back"]["times"] == 1


def test_failed_work_goes_to_the_chief_with_its_reason(desk):
    tid = desk.ticket()
    desk.end(desk.job(tid), failed="the build broke")
    turn, = desk.turns(tid)
    assert "did not finish: the build broke" in turn["payload"]["instruction"] and "the build broke" in desk.line(tid)
    assert desk.has(tid)["status"] == "open" and not desk.rang(tid)


def test_his_own_instruction_that_was_not_carried_out_reaches_him(desk):
    """His Answer's run failed, or his reply in a chat was not acted on: his words would wait unseen behind the chief."""
    console = desk.console
    tid = desk.ticket(status="waiting-owner", waiting_on="owner")
    desk.sql("update jobs set claimed_at = null where ticket_id = %s", (tid,))
    r = desk.client.post(f"/ticket/{tid}/answer", data={"action": "answer", "text": "Ship it", "seen": seen_now(console, tid)},
                         headers={"X-Requested-With": "fetch"}).json()
    job = desk.take()
    assert job["id"] == r["job"]
    desk.end(job["id"], failed="it broke")
    assert desk.step(tid).startswith(UNSAID) and not desk.turns(tid)
    # bound in a chat, and not run: another ticket of the reply was closed meanwhile
    tid = desk.ticket()
    reply = desk.job(None, by="owner", kind="talk", thread="agent/helper", bound=[{"id": tid, "title": "x"}])
    desk.end(reply, "Not run: T-1 was closed; the others are back on your Waiting list.", model=False)
    assert desk.step(tid).startswith(UNSAID) and not desk.turns(tid)
    # and when other work on the ticket ends after his failed one
    tid = desk.ticket()
    his = desk.job(tid, by="owner", answer={"ticket": tid, "seq": 1})
    other = desk.job(tid)
    desk.end(his, failed="it broke")
    assert desk.has(tid)["status"] == "open"
    desk.end(other, "The logs are fine.")
    assert desk.step(tid).startswith(UNSAID) and not desk.turns(tid)
    # his Answer carried out, with nothing said of where the ticket stands, is the chief's to sort out
    tid = desk.ticket()
    desk.end(desk.job(tid, by="owner", answer={"ticket": tid, "seq": 1}), "Shipped.")
    assert desk.has(tid)["status"] == "open" and len(desk.turns(tid)) == 1


def test_a_question_of_his_and_work_he_stopped_come_to_him(desk):
    """A question is answered and stops there until he says go; work he stopped is not taken up by the chief."""
    tid = desk.ticket()
    desk.end(desk.job(tid, by="owner", answer={"ticket": tid, "seq": 1}, answer_only=True), "Yes, 30 days.")
    assert desk.step(tid).startswith(UNSAID) and not desk.turns(tid)
    tid = desk.ticket()
    desk.end(desk.job(tid), failed="stopped by the owner")
    assert desk.step(tid).startswith(UNSAID) and not desk.turns(tid)


def test_with_nobody_to_look_at_it_first_it_goes_to_him_and_says_why(desk, monkeypatch):
    console = desk.console

    def now():
        tid = desk.ticket()
        desk.end(desk.job(tid), "Done, I think.")
        step = desk.step(tid)
        assert step.startswith(UNSAID) and not desk.turns(tid) and len(desk.rang(tid)) == 1
        assert step.split("say what happens next. ")[1] in desk.line(tid)
        return step

    desk.chief.unlink()
    assert now().endswith("Nobody could look at it first: no chief is set.")
    desk.chief.write_text(CHIEF.format(""), encoding="utf-8")
    with console.S.pool.connection() as c:                                          # its tool is out on that machine
        console.availability.went_out(c, "runner-t", "claude", "", "credits", None)
    assert now().endswith("Lead, the chief, could not look at it first: claude is out of credits.")
    desk.sql("update tool_state set state = 'usable', until = null")
    with console.S.pool.connection() as c:                                          # one model's limit is not the tool's
        console.availability.went_out(c, "runner-t", "claude", "claude-fable-5-2", "limit", 90)
    tid = desk.ticket()
    desk.end(desk.job(tid), "Done.")
    assert len(desk.turns(tid)) == 1
    _clear_jobs(console)
    desk.chief.write_text(CHIEF.format("model: claude-fable-5-2\n"), encoding="utf-8")     # it is, of a chief on that model
    assert "at its limit until" in now()
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_LIMIT_MOVES_WORK", "model")               # which goes on with another by his setting
    monkeypatch.setattr(console, "models_to_carry", lambda *a, **k: [{"model": "claude-opus-5-5", "words": "claude Opus"}])
    tid = desk.ticket()
    desk.end(desk.job(tid), "Done.")
    assert len(desk.turns(tid)) == 1
    _clear_jobs(console)
    monkeypatch.undo()


def test_a_machine_that_is_away_is_said_and_one_that_is_full_is_waited_for(desk, monkeypatch):
    console = desk.console
    monkeypatch.setitem(console.SEEN, "runner-t", time.time() - 3600)
    tid = desk.ticket()
    desk.end(desk.job(tid), "Done, I think.")
    assert desk.step(tid).endswith("Lead, the chief, could not look at it first: its machine is not answering.")
    # full: it has not asked for a while, and the work it does says it is alive
    other = desk.job(desk.ticket(), agent="lead")
    tid = desk.ticket()
    desk.end(desk.job(tid), "Done, I think.")
    turn, = desk.turns(tid)
    desk.sql("update jobs set created_at = now() - interval '2 hours', not_before = now() - interval '2 hours' where id = %s", (turn["id"],))
    desk.sweep()
    assert desk.has(tid)["status"] == "open" and len(desk.turns(tid)) == 1, "a machine full of work was taken for one that is away"
    # and away after all
    desk.sql("update jobs set heartbeat_at = now() - interval '1 hour', state = 'done', finished_at = now() - interval '1 hour' where id = %s", (other,))
    desk.sql("update jobs set finished_at = now() - interval '1 hour' where ticket_id = %s and state = 'done'", (tid,))
    desk.sweep()
    assert desk.step(tid).endswith("Lead, the chief, was to look at it first and could not start: its machine is not answering.")
    assert not desk.turns(tid) and len(desk.rang(tid)) == 1


def test_a_turn_of_the_chief_held_for_a_limit_does_not_keep_the_ticket(desk):
    tid = desk.ticket()
    desk.end(desk.job(tid), "Email this draft to the customer: Dear team, ...")
    turn = desk.take()
    desk.sql("update jobs set state = 'queued', claimed_by = null, claimed_at = null, not_before = now() + interval '3 days', "
             "result = %s::jsonb where id = %s", (json.dumps({"held": "usage limit", "held_cli": "claude", "held_by": "runner-t"}), turn["id"]))
    desk.sweep()
    assert "was to look at it first and could not start: claude cannot run before" in desk.step(tid)
    assert not desk.turns(tid) and len(desk.rang(tid)) == 1
    with desk.console.S.pool.connection() as c:         # in his hands, with a draft in it: read by the fresh reader, as before
        assert c.execute("select 1 from jobs where ticket_id = %s and agent = 'reviewer' and payload->>'review' = 'true'", (tid,)).fetchone()
        assert not c.execute("select 1 from jobs where result ? 'outcome_waits'").fetchone()


def test_the_second_turn_that_cannot_run_still_brings_it_to_him(desk, monkeypatch):
    tid = desk.ticket()
    desk.end(desk.job(tid), "One.")
    desk.end(desk.take()["id"], "Two.")
    assert len(desk.turns(tid)) == 1
    monkeypatch.setitem(desk.console.SEEN, "runner-t", time.time() - 3600)
    desk.sql("update jobs set not_before = now() - interval '1 hour' where payload ? 'came_back' and state = 'queued'")
    desk.sql("update jobs set finished_at = finished_at - interval '20 minutes' where ticket_id = %s and state = 'done'", (tid,))
    desk.sweep()
    assert desk.step(tid).startswith(TWICE) and "could not start: its machine is not answering" in desk.step(tid)


def _hand_on(desk, turn, tid, t="abcdabcd"):
    env = desk.lead._envelope(desk.lead.w, signing.make_message("lead", "helper", f"agent/helper/{t}", "Build it."))
    return desk.lead.call("POST", "/api/threads/handoff", {"agent": "helper", "t": t, "title": "Build", "notes": "", "from": "agent/lead",
                                                           "message": env, "job": str(turn), "ticket": tid})["job"]


def test_handed_work_wakes_the_chief_once_for_one_coming_back(desk):
    """Work the chief handed on wakes it in the thread it handed from. That turn is work on the ticket: no second turn
    starts beside it. When it too ends with nothing settled, that is the chief's own silent run, and comes back once."""
    tid = desk.ticket()
    turn = desk.job(None, by="owner", agent="lead", kind="talk", thread="agent/lead")
    handed = _hand_on(desk, turn, tid)
    desk.end(turn, "Handed on.")
    assert desk.take()["id"] == handed
    desk.end(handed, "Built.")
    woke = desk.take()
    assert woke["payload"]["handed_back"] == handed and not desk.turns(tid) and not desk.take()
    desk.sweep()
    assert not desk.turns(tid)
    desk.end(woke["id"], "NOTHING")
    turn, = desk.turns(tid)
    assert turn["payload"]["came_back"]["times"] == 1 and "Built." in turn["payload"]["instruction"]


def test_called_work_whose_asker_is_at_it_is_not_given_to_the_chief_as_well(desk):
    """The chief called an agent for a ticket from a thread of his: the result starts the chief in that thread. While
    it is at it, the ticket waits, however long that takes."""
    tid = desk.ticket()
    turn = desk.job(None, by="owner", agent="lead", kind="talk", thread="agent/lead", home="agent/lead")
    made = desk.lead.call("POST", "/api/jobs", {"agent": "helper", "kind": "call", "ticket": tid, "job": str(turn),
                                                "payload": {"instruction": "Check it."}})["id"]
    desk.end(turn, "Asked helper.")
    assert desk.take()["id"] == made
    desk.end(made, "Checked: fine.")
    woke = desk.take()
    assert woke["payload"]["brought"] == [made]
    desk.sweep()
    assert desk.has(tid)["status"] == "open" and not desk.turns(tid), "one coming back started two turns of the chief"
    desk.end(woke["id"], "NOTHING")
    desk.sweep()
    assert len(desk.turns(tid)) == 1


def test_an_agent_given_a_result_is_told_which_of_its_tickets_stand_open(desk):
    """The asker's turn in its thread is where most of these are settled: it is told, so that the ticket does not have
    to come back for it. Nothing is said of a ticket that is settled already."""
    for status, said in (("open", True), ("done", False)):
        tid = desk.ticket()
        turn = desk.job(None, by="owner", agent="lead", kind="talk", thread="agent/lead", home="agent/lead")
        desk.lead.call("POST", "/api/jobs", {"agent": "helper", "kind": "call", "ticket": tid, "job": str(turn),
                                             "payload": {"instruction": "Check it."}})
        desk.end(turn, "Asked helper.")
        made = desk.take()
        if status == "done":
            desk.helper.event(tid, "ticket.changed", {"set": {"status": "done", "next_step": "", "evidence": [tid]}, "job": made["id"]})
        desk.end(made["id"], "Checked: fine.")
        with desk.console.S.pool.connection() as c:
            told = c.execute("select m.body from jobs j join messages m on m.id::text = j.payload->>'message' "
                             "where j.state = 'queued' and j.payload->'brought' ? %s", (made["id"],)).fetchone()["body"]
        assert (f"Still open: {tid}. Before you end, set on the ticket itself where it stands" in told) is said, told
        _clear_jobs(desk.console)


@pytest.mark.parametrize("wait", ["for a place", "for a limit", "for credits"])
def test_a_step_he_approved_that_has_not_started_is_waited_for(desk, wait):
    """Found on the real cases: the run ended while the step the owner had approved waited for a place, or for a limit to
    reset. Nobody has anything to decide then: the step runs by itself. The chief was told that nobody else held the
    ticket, and could have given the same work out again. Only a wait with no known end goes to the chief, by name."""
    tid = desk.ticket()
    jid = desk.job(tid)
    with desk.console.S.pool.connection() as c:
        step = store.enqueue_job(c, "owner", "call", agent="helper", ticket=tid, runner="runner-t",
                                 payload={"instruction": "Put the patch in.", "approval": str(uuid.uuid4())})
        c.execute("update jobs set created_at = now() - interval '40 minutes', not_before = now() + %s::interval, result = %s where id = %s",
                  ("-40 minutes" if wait == "for a place" else "8 days" if wait == "for credits" else "5 hours",
                   None if wait == "for a place" else json.dumps({"held_cli": "codex", "held_how": "credits" if wait == "for credits" else "reported"}), step))
    desk.end(jid, "The step is approved and waits.")
    desk.sql("update jobs set finished_at = now() - interval '30 minutes' where id = %s", (jid,))
    desk.sweep()
    page = desk.client.get(f"/ticket/{tid}").text
    if wait == "for credits":
        turn = desk.turns(tid)[0]
        assert (f"Not started on this ticket: job {str(step)[:8]} (helper), a step the owner approved: codex is out of credits. "
                "Do not give that work out again") in turn["payload"]["instruction"]
        return
    assert desk.has(tid)["status"] == "open" and not desk.turns(tid) and not desk.rang(tid)
    assert "Helper&#39;s work on it has not started: " in page, page
    desk.sql("update jobs set state = 'claimed', claimed_by = 'runner-t', claimed_at = now(), heartbeat_at = now(), not_before = now() where id = %s", (step,))
    desk.end(step, "The patch is in.")
    turn = desk.turns(tid)
    assert len(turn) == 1 and "The patch is in." in turn[0]["payload"]["instruction"] and "The step is approved" in turn[0]["payload"]["instruction"]


def test_agents_that_have_passed_work_too_often_are_not_started_again_this_way(desk, monkeypatch):
    """The count of turns a thread had by itself stands: at its end he is told, and the chief does not go on."""
    tid = desk.ticket()
    monkeypatch.setattr(desk.console, "turns_by_itself", lambda c, home: desk.console.COMES_BACK_MOST)
    desk.end(desk.job(tid, home="agent/lead"), "Again.")
    assert "passed this work between them 12 times" in desk.step(tid) and not desk.turns(tid)


def test_what_he_is_given_by_the_chief_is_still_read_by_a_fresh_reader(desk):
    """The draft is in the run's answer, not in the chief's words: it is read when the ticket is put in his hands, and
    not when the chief closes the ticket."""
    first = proof.REVIEW_OUTBOUND.split("{")[0]             # (a closing has a reading of its own, of its proof)

    def reader(tid):
        with desk.console.S.pool.connection() as c:
            return [r for r in c.execute("select payload from jobs where ticket_id = %s and payload->>'review' = 'true'", (tid,)).fetchall()
                    if r["payload"]["instruction"].startswith(first)]
    for put in ("waiting-owner", "done"):
        tid = desk.ticket(title="Quarter plan")
        desk.end(desk.job(tid), "Email this draft to the customer: Dear team, ...")
        assert not reader(tid)                                          # nothing is in his hands yet
        turn = desk.take()
        desk.lead.event(tid, "ticket.changed", {"set": {"status": put, "waiting_on": "owner" if put != "done" else "",
                        "next_step": "May it go?" if put != "done" else "", **({"evidence": [tid]} if put == "done" else {})}, "job": turn["id"]})
        desk.end(turn["id"], "Settled.")
        assert len(reader(tid)) == (1 if put == "waiting-owner" else 0), put
        _clear_jobs(desk.console)


def test_the_checks_at_closing_hold_for_the_chief(desk):
    """A closing with a wrong proof, and one after a review that said fix first, are refused for the chief as for any."""
    from sutradhar_agent.client import ApiError
    tid = desk.ticket()
    desk.end(desk.job(tid), "Done.")
    turn = desk.take()
    close = lambda ev: desk.lead.event(tid, "ticket.changed", {"set": {"status": "done", "next_step": "", "evidence": [ev]}, "job": turn["id"]})
    with pytest.raises(ApiError, match="does not hold"):
        close("see T-9999")
    rid = uuid.uuid4()
    desk.sql("insert into jobs (id, kind, ticket_id, agent, created_by, state) values (%s, 'codereview', %s, 'helper', 'helper', 'done')", (rid, tid))
    desk.sql("insert into code_reviews (id, ticket_id, requested_by, tool, base, head, state, verdict, findings, done_at) "
             "values (%s, %s, 'helper', 'codex', %s, %s, 'done', 'fix first', 'VERDICT: fix first', now())", (rid, tid, "a" * 40, "b" * 40))
    with pytest.raises(ApiError, match="not closed"):
        close(tid)
    assert "refused because the last review said fix first is such a decision" in turn["payload"]["instruction"]


def test_a_card_at_the_check_still_holds_the_ticket(desk):
    from sutradhar_agent.gate import classify, fingerprint
    tid = desk.ticket()
    jid = desk.job(tid)
    typ, summary, detail = classify("Bash", {"command": f"git push origin rel-{tid}"})
    aid = desk.helper.call("POST", "/api/gate/check", {"type": typ, "summary": summary, "detail": detail,
                                                       "fingerprint": fingerprint(typ, detail), "job": str(jid)})["approval"]
    desk.end(jid, "The push waits for him.")
    desk.sweep()
    assert desk.has(tid)["status"] == "open" and not desk.turns(tid)
    desk.client.post(f"/approval/{aid}", data={"action": "refuse", "text": "not today", "treat": ""})
    desk.sweep()
    assert len(desk.turns(tid)) == 1


def test_turned_off_it_is_as_it_was(desk, monkeypatch):
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_ENDED_WORK_TO_CHIEF", "no")
    tid = desk.ticket()
    desk.end(desk.job(tid), "Done.")
    assert desk.step(tid) == UNSAID + ". What it did is in the note below: say what happens next."
    assert not desk.turns(tid, ("queued", "claimed", "cancelled")) and len(desk.rang(tid)) == 1


def test_the_setting_is_yes_or_no_and_has_its_row(desk):
    from sutradhar_agent import settings
    assert settings.DEFAULTS["ended_work_to_chief"] == "yes" and settings.parse("ended_work_to_chief", " No ") == "no"
    with pytest.raises(ValueError):
        settings.parse("ended_work_to_chief", "sometimes")
    page = desk.client.get("/settings").text
    assert "Work that ends without saying whether it is finished goes to the chief first" in page


def test_his_pages_and_sut_say_the_chief_has_it(desk, capsys):
    tid = desk.ticket()
    desk.end(desk.job(tid), "Done.")
    for at in (f"/ticket/{tid}", "/work"):
        page = desk.client.get(at).text
        assert "Lead, the chief, has it: the work on it ended without saying whether it is finished." in page, at
    assert tid not in desk.client.get("/waiting").text
    assert desk.sut("helper", "now") == 0
    out = capsys.readouterr().out
    assert "With the chief (the work ended without saying where the ticket stands):" in out and f"- {tid}: " in out and "to start" in out
    assert desk.sut("helper", "ticket", tid) == 0
    assert "now: Lead, the chief, has it" in capsys.readouterr().out
    desk.end(desk.take()["id"], "Hm.")
    assert "It came back twice, so it is being put to you with the reason." in desk.client.get(f"/ticket/{tid}").text


def test_the_chiefs_turn_is_one_short_run_of_its_own(desk, monkeypatch):
    """A long job of the chief holds up the change of a machine to a new release: the turn starts no long session, is
    told to look, decide and hand on, and says nothing in a thread of the owner's."""
    tid = desk.ticket()
    desk.end(desk.job(tid), "word " * 4000 + "END")
    turn = desk.take()
    assert not {"thread", "reply_thread", "home", "handed_back"} & set(turn["payload"])
    told = {}

    def model(pr, prompt, cwd, env, timeout):
        told.update(prompt=prompt, resume=env.get("NG_NEXT_SUTRADHAR_RESUME"))
        return adapters.Result(True, "Closed.", 0, "s-1")
    monkeypatch.setitem(adapters.ADAPTERS, "claude", model)
    with desk.console.S.pool.connection() as c:
        # (the line at the top about a model that can run again, left by another test, is not this turn's)
        before = c.execute("select count(*) as n from messages where thread <> 'system'").fetchone()["n"]
    runner.handle(turn, desk.api, "runner-t", 60)
    assert "Keep this turn to a few minutes: look, decide, hand on" in told["prompt"] and not told["resume"]
    assert "Before you finish: the ticket hears the outcome" not in told["prompt"]      # it has its own rule, not two
    assert "END" in turn["payload"]["instruction"] and len(turn["payload"]["instruction"]) < 12000
    with desk.console.S.pool.connection() as c:
        assert c.execute("select count(*) as n from messages where thread <> 'system'").fetchone()["n"] == before


@pytest.mark.parametrize("how", ["closed by him", "answered by him", "set to wait"])
def test_a_turn_over_a_ticket_decided_meanwhile_is_not_started(desk, how):
    tid = desk.ticket()
    desk.end(desk.job(tid), "Done.")
    if how == "set to wait":
        desk.helper.event(tid, "ticket.changed", {"set": {"status": "waiting-outside", "waiting_on": "the vendor"}})
    else:
        desk.client.post(f"/ticket/{tid}/answer", data={"action": "done" if how == "closed by him" else "start", "text": "Go on so.",
                         "seen": seen_now(desk.console, tid)}, headers={"X-Requested-With": "fetch"})
    job = desk.take()
    assert not desk.turns(tid)
    assert (job["created_by"], job["payload"]["answer"]["ticket"]) == ("owner", tid) if how == "answered by him" else job is None
    desk.sweep()
    assert not desk.turns(tid) and not desk.rang(tid)


def test_only_the_console_marks_a_ticket_as_come_back(desk):
    r = signed(desk.client, desk.remote["helper"], "POST", "/api/jobs", {"agent": "lead", "kind": "call",
               "payload": {"instruction": "x", "came_back": {"times": 1}}})
    assert r.status_code == 400 and "came_back" in r.json()["detail"]


def test_a_run_given_up_after_its_machine_went_quiet_goes_to_the_chief_too(desk):
    tid = desk.ticket()
    jid = desk.job(tid)
    desk.sql("update jobs set attempts = 3, heartbeat_at = now() - interval '1 day' where id = %s", (jid,))
    assert desk.sweep()["gave_up"] == 1
    assert desk.has(tid)["status"] == "open" and len(desk.turns(tid)) == 1


# ---- what the second model's review of 1.3.2 found, each tried here

def test_a_ticket_closed_and_opened_again_before_the_chiefs_turn_starts_keeps_that_turn(desk):
    """The turn was set aside because the status had moved, and the run's own mark went with it: an open ticket that
    nobody held, and nothing left to bring it back."""
    tid = desk.ticket()
    desk.end(desk.job(tid), "Done.")
    desk.helper.event(tid, "ticket.changed", {"set": {"status": "done", "next_step": "", "evidence": [tid]}})
    desk.helper.event(tid, "ticket.changed", {"set": {"status": "open", "next_step": "Not finished after all"}})
    desk.sweep()
    assert desk.has(tid)["status"] == "open" and len(desk.turns(tid)) == 1


def test_a_chief_with_no_machine_of_its_own_goes_by_whether_any_machine_is_there(desk, monkeypatch):
    desk.chief.write_text(CHIEF.format("").replace("runner: runner-t\n", ""), encoding="utf-8")
    monkeypatch.setattr(desk.console, "SEEN", {"runner-t": time.time(), "runner-u": time.time() - 9000})
    tid = desk.ticket()
    desk.end(desk.job(tid), "Done.")
    turn = desk.turns(tid)
    assert len(turn) == 1 and turn[0]["runner"] is None
    monkeypatch.setattr(desk.console, "SEEN", {"runner-t": time.time() - 9000, "runner-u": time.time() - 9000})
    desk.sql("update jobs set finished_at = now() - interval '30 minutes', not_before = now() - interval '30 minutes' where ticket_id = %s", (tid,))
    desk.sweep()
    assert "could not start: no machine is answering" in desk.step(tid) and not desk.turns(tid)
    again = desk.ticket()
    desk.end(desk.job(again), "Done.")
    assert "could not look at it first: no machine is answering" in desk.step(again)


def asked(desk, tid):
    """The chief, in a thread, called the helper for this ticket; the helper is done and the chief's turn with the result
    is queued. (the helper's job, the chief's turn)"""
    turn = desk.job(None, by="owner", agent="lead", kind="talk", thread="agent/lead", home="agent/lead")
    made = desk.lead.call("POST", "/api/jobs", {"agent": "helper", "kind": "call", "ticket": tid, "job": str(turn),
                                                "payload": {"instruction": "Check it."}})["id"]
    desk.end(turn, "Asked helper.")
    assert desk.take()["id"] == made
    desk.end(made, "Checked: fine.")
    with desk.console.S.pool.connection() as c:
        return made, c.execute("select * from jobs where payload->'brought' ? %s", (made,)).fetchone()


@pytest.mark.parametrize("wait", ["for a place", "on a machine that is away"])
def test_the_chiefs_turn_with_the_result_is_the_one_turn_however_long_it_waits(desk, wait):
    """After ten minutes in the queue that turn was not counted any more, and a second one was made beside it."""
    tid = desk.ticket()
    made, woke = asked(desk, tid)
    assert woke["state"] == "queued"
    desk.sql("update jobs set not_before = now() - interval '40 minutes', created_at = now() - interval '40 minutes' where id = %s", (woke["id"],))
    desk.sql("update jobs set finished_at = now() - interval '40 minutes' where state = 'done'")
    if wait != "for a place":
        desk.console.SEEN["runner-t"] = time.time() - 9000
    desk.sweep()
    assert not desk.turns(tid), "one coming back started two turns of the chief"
    if wait == "for a place":
        assert desk.has(tid)["status"] == "open"
    else:
        assert "Lead, the chief, was to go on with it and could not start: its machine is not answering." in desk.step(tid)


def test_an_agent_that_waits_for_two_results_is_started_once_and_both_tickets_wait_for_it(desk):
    """The first result came while the one that asked still ran, so the turn it is started with later carries only the
    second. That turn is still the one for both: it is told that both tickets stand open, and neither is given out
    beside it. Left open by that turn, each comes back once."""
    one, two = desk.ticket(), desk.ticket()
    turn = desk.job(None, by="owner", agent="lead", kind="talk", thread="agent/lead", home="agent/lead")
    for tid in (one, two):
        desk.lead.call("POST", "/api/jobs", {"agent": "helper", "kind": "call", "ticket": tid, "job": str(turn), "payload": {"instruction": "Check it."}})
    first = desk.take()
    desk.end(first["id"], "The first is fine.")
    desk.sweep()
    assert not desk.turns(one)                                  # the one that asked is still at it
    desk.end(turn, "Asked helper twice.")
    second = desk.take()
    assert second["ticket_id"] == two
    desk.sweep()
    assert not desk.turns(one)                                  # its other work still runs
    desk.end(second["id"], "The second is fine.")
    desk.sweep()
    assert not desk.turns(one) and not desk.turns(two), "a turn was made beside the one that is queued"
    woke = desk.take()
    assert woke["agent"] == "lead" and second["id"] in woke["payload"]["brought"]
    with desk.console.S.pool.connection() as c:
        told = c.execute("select body from messages where id::text = %s", (woke["payload"]["message"],)).fetchone()["body"]
    assert f"Still open: {one}, {two}." in told
    desk.end(woke["id"], "NOTHING")
    desk.sweep()
    assert (len(desk.turns(one)), len(desk.turns(two))) == (1, 1)


def second_turn(desk, tid):
    desk.end(desk.job(tid), "Done.")
    desk.end(desk.take()["id"], "Hm.")
    turn = desk.take()
    assert turn["payload"]["came_back"]["times"] == 2
    return turn


@pytest.mark.parametrize("instead", ["hands it on", "sets it to wait"])
def test_a_second_turn_that_does_anything_but_ask_him_is_not_the_end_of_it(desk, instead):
    """That the second turn only puts it to him was asked of the model and checked nowhere: work it handed on held the
    ticket, and the next agent's silence could be handed on again."""
    tid = desk.ticket()
    turn = second_turn(desk, tid)
    if instead == "hands it on":
        desk.lead.call("POST", "/api/jobs", {"agent": "helper", "kind": "call", "ticket": tid, "job": turn["id"], "payload": {"instruction": "Again."}})
    else:
        desk.lead.event(tid, "ticket.changed", {"set": {"status": "waiting-outside", "waiting_on": "something"}, "job": turn["id"]})
    desk.end(turn["id"], "Moved on.")
    assert desk.step(tid).startswith(TWICE) and not desk.turns(tid)
    if instead == "hands it on":
        assert "Work on it that was handed on still goes on: helper." in desk.step(tid)


@pytest.mark.parametrize("how", ["closes it", "asks him", "he decides meanwhile"])
def test_a_second_turn_that_settles_it_is_left_alone(desk, how):
    tid = desk.ticket()
    turn = second_turn(desk, tid)
    if how == "closes it":
        desk.lead.event(tid, "ticket.changed", {"set": {"status": "done", "next_step": "", "evidence": [tid]}, "job": turn["id"]})
    elif how == "asks him":
        desk.lead.event(tid, "ticket.changed", {"set": {"status": "waiting-owner", "waiting_on": "owner", "next_step": "It did not settle because. Keep it?"}, "job": turn["id"]})
    else:
        with desk.console.S.pool.connection() as c:
            store.append(c, desk.console.S.owner, tid, "ticket.changed", {"set": {"status": "waiting-outside", "waiting_on": "the vendor"}})
    was = desk.has(tid)
    desk.end(turn["id"], "Settled.")
    desk.sweep()
    assert (desk.has(tid)["status"], desk.has(tid)["fields"]["next_step"]) == (was["status"], was["fields"]["next_step"])


def test_a_request_of_the_second_turn_at_the_check_is_the_ask(desk):
    """While a card stands it asks him; the ticket follows only if the card goes without a step."""
    from sutradhar_agent.gate import classify, fingerprint
    tid = desk.ticket()
    turn = second_turn(desk, tid)
    typ, summary, detail = classify("Bash", {"command": f"git push origin rel-{tid}"})
    aid = desk.lead.call("POST", "/api/gate/check", {"type": typ, "summary": summary, "detail": detail,
                                                     "fingerprint": fingerprint(typ, detail), "job": turn["id"]})["approval"]
    desk.end(turn["id"], "The push waits for him.")
    desk.sweep()
    assert desk.has(tid)["status"] == "open"
    desk.client.post(f"/approval/{aid}", data={"action": "refuse", "text": "not today", "treat": ""})
    desk.sweep()
    assert desk.step(tid).startswith(TWICE)


def test_a_turn_over_a_ticket_decided_in_the_moment_of_the_claim_is_not_handed_out(desk, monkeypatch):
    """The ticket is closed after the console looked for settled turns and before the queue gave one out."""
    tid, other = desk.ticket(), desk.ticket()
    desk.end(desk.job(tid), "Done.")
    with desk.console.S.pool.connection() as c:
        after = store.enqueue_job(c, "owner", "call", agent="helper", ticket=other, runner="runner-t", payload={"instruction": "x"})
    seen = desk.console.settled_turns

    def closed_just_after(c):
        n = seen(c)
        c.commit()
        with desk.console.S.pool.connection() as c2:
            store.append(c2, desk.console.S.owner, tid, "ticket.changed", {"set": {"status": "done", "next_step": "", "evidence": [tid]}})
        return n
    monkeypatch.setattr(desk.console, "settled_turns", closed_just_after)
    assert desk.take()["id"] == str(after)              # the next job in the queue, not the stale turn, and not nothing
    monkeypatch.setattr(desk.console, "settled_turns", seen)
    assert not desk.turns(tid)


def test_the_reader_finds_the_whole_draft_on_the_ticket_the_chief_puts_to_him(desk):
    """The run's own note could not be written, and its draft starts late in a long answer: the reader is sent to the
    ticket, so the ticket must hold it."""
    tid = desk.ticket(title="Quarter plan")
    long = "background " * 300 + "Email this draft to the customer: Dear team, the plan is ready. END-OF-DRAFT"
    desk.end(desk.job(tid), long[:1500], unnoted=long)
    turn = desk.take()
    desk.lead.event(tid, "ticket.changed", {"set": {"status": "waiting-owner", "waiting_on": "owner", "next_step": "May it go?"}, "job": turn["id"]})
    desk.end(turn["id"], "Put to him.")
    with desk.console.S.pool.connection() as c:
        notes = [r["t"] for r in c.execute("select payload->>'text' as t from events where ticket_id = %s and kind = 'ticket.note'", (tid,)).fetchall()]
        read = c.execute("select count(*) as n from jobs where ticket_id = %s and payload->>'review' = 'true'", (tid,)).fetchone()["n"]
    assert read == 1 and any("END-OF-DRAFT" in str(t) for t in notes)


def test_turned_off_while_the_chiefs_turn_waits_it_is_as_it_was_at_once(desk, monkeypatch):
    for times in (1, 2):
        tid = desk.ticket()
        desk.end(desk.job(tid), "Done.")
        if times == 2:
            desk.end(desk.take()["id"], "Hm.")
        assert len(desk.turns(tid)) == 1
        monkeypatch.setenv("NG_NEXT_SUTRADHAR_ENDED_WORK_TO_CHIEF", "no")
        assert desk.take() is None
        desk.sweep()
        assert desk.step(tid).startswith(UNSAID) and "chief" not in desk.step(tid).lower() and not desk.turns(tid)
        monkeypatch.setenv("NG_NEXT_SUTRADHAR_ENDED_WORK_TO_CHIEF", "yes")


def test_turned_off_an_agent_given_a_result_is_told_what_it_always_was(desk, monkeypatch):
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_ENDED_WORK_TO_CHIEF", "no")
    _, woke = asked(desk, desk.ticket())
    with desk.console.S.pool.connection() as c:
        assert "Still open" not in c.execute("select body from messages where id::text = %s", (woke["payload"]["message"],)).fetchone()["body"]


# ---- and what its reading of those fixes found

def soon(do, seconds=5):
    """What do() returns, and whether it did without waiting for anyone."""
    got = []
    t = threading.Thread(target=lambda: got.append(do()), daemon=True)
    t.start()
    t.join(seconds)
    return (got[0] if got else None), not t.is_alive()


def test_a_machine_asking_for_work_waits_for_no_tickets_lock(desk):
    """It held the lock of one ticket and asked for the next one's, which the sweep held while it asked for the first:
    neither could go on. A ticket somebody is changing is left for the next time."""
    a, b = desk.ticket(), desk.ticket()
    for tid in (a, b):
        desk.end(desk.job(tid), "Done.")
    with desk.console.S.pool.connection() as c:
        desk.console.lock_ticket(c, b)
        job, free = soon(desk.take)
        n, sweeps = soon(lambda: desk.sweep())
    assert free and job["ticket_id"] == a
    assert sweeps and len(desk.turns(b, ("queued",))) == 1


def test_a_turn_is_not_handed_out_while_its_ticket_is_being_changed(desk):
    """The ticket was read as open, and closed or set to wait before the claim was final."""
    tid = desk.ticket()
    desk.end(desk.job(tid), "Done.")
    with desk.console.S.pool.connection() as c:
        desk.console.lock_ticket(c, tid)
        job, free = soon(desk.take)
        assert free and job is None
        store.append(c, desk.console.S.owner, tid, "ticket.changed", {"set": {"status": "waiting-outside", "waiting_on": "the vendor"}})
    assert desk.take() is None and not desk.turns(tid)


def test_a_turn_being_handed_out_keeps_its_ticket_from_changing_until_it_is(desk, monkeypatch):
    tid = desk.ticket()
    desk.end(desk.job(tid), "Done.")
    seen, held = desk.console.turn_over, []

    def asked_by_another(c, t):
        over = seen(c, t)
        with desk.console.S.pool.connection() as c2:
            held.append(not c2.execute("select pg_try_advisory_xact_lock(hashtextextended(%s, 0)) as got", (t,)).fetchone()["got"])
        return over
    monkeypatch.setattr(desk.console, "turn_over", asked_by_another)
    assert desk.take()["ticket_id"] == tid and held and all(held)


@pytest.mark.parametrize("word", ["starts it", "replies in a chat"])
def test_his_word_during_the_second_turn_is_what_goes_on(desk, word):
    """He told the agents to go on while the chief was writing its question to him: the ticket is theirs again. It was
    put back on his list over his own instruction, since the status had not changed."""
    tid = desk.ticket()
    turn = second_turn(desk, tid)
    if word == "starts it":
        desk.client.post(f"/ticket/{tid}/answer", data={"action": "start", "text": "Go on with the second copy.", "seen": str(desk.seen(tid))})
    else:
        with desk.console.S.pool.connection() as c:
            store.enqueue_job(c, "owner", "talk", agent="helper", runner="runner-t", payload={"instruction": "Go on.", "bound": [{"id": tid}]})
    desk.end(turn["id"], "Hm.")
    desk.sweep()
    assert desk.has(tid)["status"] == "open" and not desk.turns(tid)
    his = desk.take()
    assert his["created_by"] == "owner"
    desk.end(his["id"], "Done as he said.")
    assert desk.has(tid)["status"] == ("open" if word == "starts it" else "waiting-owner")     # a start of his begins the count again
    assert len(desk.turns(tid)) == (1 if word == "starts it" else 0)


def test_a_step_he_approved_during_the_second_turn_runs_before_the_ticket_comes_to_him(desk):
    from sutradhar_agent.gate import classify, fingerprint
    tid = desk.ticket()
    turn = second_turn(desk, tid)
    typ, summary, detail = classify("Bash", {"command": f"git push origin rel-{tid}"})
    aid = desk.lead.call("POST", "/api/gate/check", {"type": typ, "summary": summary, "detail": detail,
                                                     "fingerprint": fingerprint(typ, detail), "job": turn["id"]})["approval"]
    for n in ("0", "1"):                                        # (a push needs his yes twice)
        desk.client.post(f"/approval/{aid}", data={"action": "approve", "text": "", "treat": "", "seen_n": n})
    desk.end(turn["id"], "The push waits for him.")
    desk.sweep()
    assert desk.has(tid)["status"] == "open"
    step = desk.take()
    assert step["payload"]["approval"] == aid
    desk.end(step["id"], "Pushed.")
    assert desk.step(tid).startswith(TWICE)


def test_a_turn_behind_work_that_waits_for_a_machine_that_is_away_does_not_hold_the_ticket(desk):
    """The chief's turn with the result stands behind another job of its thread. That job's own machine is there, but it
    stands behind a third one, whose machine is away: none of them starts."""
    tid = desk.ticket()
    made, woke = asked(desk, tid)
    with desk.console.S.pool.connection() as c:
        far, mid = (store.enqueue_job(c, "owner", "call", agent="helper", runner=r, payload={"instruction": "x"}) for r in ("runner-u", "runner-t"))
        c.execute("update jobs set links = array['x:1'], created_at = now() - interval '3 hours', not_before = now() - interval '3 hours' where id = %s", (far,))
        c.execute("update jobs set links = array['x:1', 'x:2'], created_at = now() - interval '2 hours', not_before = now() - interval '2 hours' where id = %s", (mid,))
        c.execute("update jobs set links = links || array['x:2'], created_at = now() - interval '1 hour', not_before = now() - interval '1 hour' where id = %s", (woke["id"],))
    desk.sql("update jobs set finished_at = now() - interval '1 hour' where state = 'done'")
    desk.console.SEEN["runner-u"] = time.time()
    desk.sweep()
    assert desk.has(tid)["status"] == "open" and not desk.turns(tid)
    desk.console.SEEN["runner-u"] = time.time() - 9000
    desk.sweep()
    assert "could not start: other work is ahead of it, on a machine that is not answering." in desk.step(tid)


def test_the_reader_finds_the_whole_draft_when_the_console_puts_the_ticket_to_him(desk):
    tid = desk.ticket(title="Quarter plan")
    long = "background " * 300 + "Email this draft to the customer: Dear team, the plan is ready. END-OF-DRAFT"
    desk.end(desk.job(tid), long[:1500], unnoted=long)
    for _ in (1, 2):
        desk.end(desk.take()["id"], "Hm.")
    assert desk.step(tid).startswith(TWICE)
    with desk.console.S.pool.connection() as c:
        notes = [r["t"] for r in c.execute("select payload->>'text' as t from events where ticket_id = %s and kind = 'ticket.note'", (tid,)).fetchall()]
        read = c.execute("select count(*) as n from jobs where ticket_id = %s and payload->>'review' = 'true'", (tid,)).fetchone()["n"]
    assert read == 1 and sum("END-OF-DRAFT" in str(t) for t in notes) == 1


# ---- and what its third reading found

def turn_put_back_behind_its_step(desk, tid):
    """The chief's turn asked for a step, he approved it, and the turn's machine went away before it ended: the turn is
    back in the queue, and the step, which stands in front, waits for it."""
    from sutradhar_agent.gate import classify, fingerprint
    desk.end(desk.job(tid), "Done.")
    turn = desk.take()
    typ, summary, detail = classify("Bash", {"command": f"git push origin rel-{tid}"})
    aid = desk.lead.call("POST", "/api/gate/check", {"type": typ, "summary": summary, "detail": detail,
                                                     "fingerprint": fingerprint(typ, detail), "job": turn["id"]})["approval"]
    for n in ("0", "1"):
        desk.client.post(f"/approval/{aid}", data={"action": "approve", "text": "", "treat": "", "seen_n": n})
    desk.sql("update jobs set state = 'queued', claimed_by = null, claimed_at = null where id = %s", (turn["id"],))
    return turn["id"]


def test_a_turn_handed_out_in_place_of_its_step_is_held_to_the_same(desk):
    """A step that waits for the job it was stopped in gives its place to that job. When that is the chief's turn, its
    ticket was neither locked nor looked at: it could be handed out over a ticket parked in that moment."""
    tid = desk.ticket()
    tj = turn_put_back_behind_its_step(desk, tid)
    with desk.console.S.pool.connection() as c:
        desk.console.lock_ticket(c, tid)
        job, free = soon(desk.take)
        assert free and job is None
        store.append(c, desk.console.S.owner, tid, "ticket.changed", {"set": {"status": "waiting-outside", "waiting_on": "the vendor"}})
    job = desk.take()
    assert not job or job["id"] != tj
    assert not desk.turns(tid)


def test_a_turn_in_place_of_its_step_over_a_ticket_decided_is_set_aside(desk, monkeypatch):
    tid = desk.ticket()
    tj = turn_put_back_behind_its_step(desk, tid)
    monkeypatch.setattr(desk.console, "settled_turns", lambda c: 0)         # decided after it looked
    with desk.console.S.pool.connection() as c:
        store.append(c, desk.console.S.owner, tid, "ticket.changed", {"set": {"status": "waiting-outside", "waiting_on": "the vendor"}})
    job = desk.take()
    assert not job or job["id"] != tj
    assert not desk.turns(tid)


def test_a_turn_in_place_of_its_step_is_still_handed_out(desk):
    tid = desk.ticket()
    tj = turn_put_back_behind_its_step(desk, tid)
    assert desk.take()["id"] == tj


def test_what_goes_before_a_job_is_what_the_queue_itself_says(desk):
    """The console says why a job does not start from its own reading of the queue's rule. The two are held against each
    other over made-up queues: the next job by the console's rule is the one the queue gives out, until none is left."""
    import random
    from psycopg.types.json import Jsonb
    rnd, A = random.Random(1303), desk.console
    with A.S.pool.connection() as c:
        shut = desk.ticket()
        store.append(c, A.S.owner, shut, "ticket.changed", {"set": {"status": "dropped", "evidence": ["not needed"]}})
        next_by_rule = ("select j.id from jobs j where j.state = 'queued' and j.not_before <= now() and (j.runner is null or j.runner = 'runner-t') "
                        "and not " + A.ANSWERS_CLOSED.format("j") + " and not exists (select 1 from jobs q where " + A.GOES_BEFORE + ") "
                        "order by j.front desc, j.created_at, j.seq limit 1")
        given = 0
        for _ in range(200):
            c.execute("update jobs set state = 'cancelled' where state in ('queued', 'claimed')")
            for n in range(rnd.randint(3, 7)):
                kind = rnd.choice(["call", "call", "talk", "codereview"])
                p = {"instruction": "x", **rnd.choice([{}, {}, {}, {"beside": True}, {"answer": {"ticket": shut, "seq": 1}},
                                                       {"answer": {"ticket": shut, "seq": 1}, "answer_only": True}, {"bound": [{"id": shut}]}])}
                jid = store.enqueue_job(c, rnd.choice(["owner", "owner", "lead"]), kind, agent=f"a{n}", runner=rnd.choice([None, "runner-t", "runner-t", "runner-u"]),
                                        ticket=shut if "answer" in p else None, payload=p, front=rnd.random() < .25)
                c.execute("update jobs set links = %s, result = %s, not_before = now() + make_interval(hours => %s), created_at = now() - make_interval(hours => %s) where id = %s",
                          (rnd.sample(["x:1", "x:2", "x:3"], rnd.randint(1, 2)), (lambda r: None if r is None else Jsonb(r))(rnd.choice([None, {}, {"held_cli": "codex"}, {"waits_window": "w"}, {"held_behind": "j"}])),
                           rnd.choice([-1, -1, 1]), rnd.randint(1, 4), jid))
            while True:
                want = c.execute(next_by_rule).fetchone()
                got = c.execute("select id from claim_next('runner-t', 99, null)").fetchone()
                assert (got or {}).get("id") == (want or {}).get("id")
                if not got:
                    break
                given += 1
                c.execute("update jobs set state = 'done' where id = %s", (got["id"],))
        assert given > 100
        c.rollback()


def line_ahead(desk, woke, step=None, later=False, far_runner="runner-u"):
    """Before the chief's turn with the result: a job on this machine, and before that one a third."""
    with desk.console.S.pool.connection() as c:
        far = store.enqueue_job(c, "owner", "call", agent="helper", runner=far_runner, payload={"instruction": "x"})
        mid = store.enqueue_job(c, "owner", "call", agent="helper", runner="runner-t", payload={"instruction": "x", **(step or {})})
        c.execute("update jobs set links = array['x:1'], created_at = now() - interval '3 hours', not_before = now() - interval '3 hours' where id = %s", (far,))
        c.execute("update jobs set links = array['x:1', 'x:2'], created_at = now() - interval '2 hours', not_before = now() + make_interval(hours => %s), result = '{}' where id = %s",
                  (5 if later else -2, mid))
        c.execute("update jobs set links = links || array['x:2'], created_at = now() - interval '1 hour', not_before = now() - interval '1 hour' where id = %s", (woke["id"],))
        c.execute("update jobs set finished_at = now() - interval '1 hour' where state = 'done'")
    desk.console.SEEN["runner-u"] = time.time() - 9000


def test_a_step_that_runs_beside_older_work_holds_nothing_up(desk):
    """The job before the chief's turn is a step that may run beside older work: the machine that is away holds the older
    work, not the step, so the turn will start and nothing is put to him."""
    tid = desk.ticket()
    made, woke = asked(desk, tid)
    line_ahead(desk, woke, step={"beside": True})
    desk.sweep()
    assert desk.has(tid)["status"] == "open" and not desk.turns(tid)


def test_work_set_for_a_later_time_goes_first_and_the_ticket_waits_for_it(desk):
    """A job that ran once and was set for a later time keeps its place in the line. It starts by itself at that time, so there is
    nothing to decide; but what stands before it counts, as for any other."""
    tid = desk.ticket()
    made, woke = asked(desk, tid)
    line_ahead(desk, woke, later=True, far_runner="runner-t")
    desk.sweep()
    assert desk.has(tid)["status"] == "open" and not desk.turns(tid)
    desk.sql("update jobs set runner = 'runner-u' where links = array['x:1']")
    desk.sweep()
    assert "other work is ahead of it, on a machine that is not answering" in desk.step(tid)
