# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""He writes to work that is going on (docs/LIVE.md): his words reach the run, no risky step goes through before they are
read, and whatever happens to the run, no message of his is lost or done twice in silence.

The claude here is a stand-in that speaks the CLI's streaming protocol as the real one was seen to on 26 Dec 2026: it
repeats a message back when it takes it in, which is after the step that is running. Everything else is real."""
import json
import os
import sys
import threading
import time
import uuid

import pytest

from sutradhar_agent import adapters, live, runner, settings
from sutradhar_console import hearing
from test_console import Via, _clear_jobs, site  # noqa: F401
from test_jobrun import FETCH, desk  # noqa: F401

pytestmark = pytest.mark.skipif(os.name != "posix", reason="live runs are for a Linux runner")

CLAUDE = r'''
import json, os, queue, subprocess, sys, threading, time, pathlib
plan = json.loads(pathlib.Path(os.environ["PLAN"]).read_text()); seen = pathlib.Path(os.environ["PLAN"]).with_name("seen.txt")
box, stop = queue.Queue(), threading.Event()
def read():
    for l in sys.stdin:
        d = json.loads(l)
        if d["type"] == "control_request": open(seen, "a").write("INTERRUPT\n"); stop.set(); print(json.dumps({"type": "control_response"}), flush=True)
        else: box.put(d)
    box.put(None)
threading.Thread(target=read, daemon=True).start()
out = lambda d: print(json.dumps(d), flush=True)
out({"type": "system", "subtype": "init", "model": "claude-sonnet"}); first = box.get(); out(first); heard = []
def take():
    while True:
        try: d = box.get_nowait()
        except queue.Empty: return
        if d: heard.append(d["message"]["content"]); out(d)
def turn(steps):
    for n, (name, secs) in enumerate(steps):
        out({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"description": name, "command": "secret --token=abc"}}]}})
        end = time.time() + secs
        while time.time() < end and not stop.is_set(): time.sleep(0.02)
        with open(seen, "a") as f: f.write(name + (" cut" if stop.is_set() else "") + "\n")
        out({"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}})
        if stop.is_set(): stop.clear(); out({"type": "result", "subtype": "error_during_execution", "is_error": True, "result": ""}); return False
        take()
    return True
def answer(text):
    ids = [h.split(": ", 1)[1][:8] for h in heard][:plan.get("speaks_of", 99)]
    out({"type": "result", "subtype": "success", "result": text + ("" if not plan.get("account") else "\n\n" + "\n".join(f"WORDS {i}: {plan['account']} - as he asked" for i in ids))})
if plan.get("die"): turn(plan["steps"][:1]); take(); time.sleep(0.3); os._exit(1)
if turn(plan["steps"]): answer("The first answer." if not heard else "Done, with what you wrote.")
while True:
    d = box.get()
    if d is None: break
    time.sleep(plan.get("slow", 0)); heard.append(d["message"]["content"]); out(d); answer("Then this, for what you wrote after.")
'''


@pytest.fixture
def studio(desk, monkeypatch, tmp_path):  # noqa: F811
    exe = tmp_path / "claude.py"
    exe.write_text(CLAUDE, encoding="utf-8")
    real = adapters.claude_argv
    monkeypatch.setattr(adapters, "claude_argv", lambda pr, prompt, env: (lambda sid, argv, said: (sid, [sys.executable, str(exe), *argv[1:]], said))(*real(pr, prompt, env)))
    monkeypatch.setattr(adapters, "find", lambda e: e)
    monkeypatch.setattr(settings, "live_runs", lambda runner="": True)
    monkeypatch.setattr(live, "ASK_EVERY", 0.05)
    monkeypatch.setenv("PLAN", str(tmp_path / "plan.json"))

    class S(type(desk)):
        seen = tmp_path / "seen.txt"

        def plan(self, **k):
            (tmp_path / "plan.json").write_text(json.dumps({"steps": [["one", 0.6], ["two", 0.6]], **k}))

        def say(self, text):
            return desk.web.post("/talk/helper", data={"text": text}, headers=FETCH).json()["id"]

        def begin(self, text="Make the book"):
            mid = self.say(text)
            job = desk.take()
            assert job["payload"]["message"] == mid
            t = threading.Thread(target=runner.work, args=(job, desk.line, "runner-t", 60), daemon=True)
            t.start()
            self.until(lambda: desk.job(job["id"])["result"] and desk.job(job["id"])["result"].get("step"))
            return job, t

        @staticmethod
        def until(what, secs=10):
            end = time.time() + secs
            while time.time() < end:
                if what():
                    return True
                time.sleep(0.03)
            raise AssertionError("it did not come to that")

        def turn_of(self, mid):
            return desk.sql("select * from jobs where payload->>'message' = %s", mid)[0]

        def given(self, mid):
            r = desk.sql("select * from message_runs where message::text = %s", mid)
            return r[0] if r else None
    yield S()


def check(desk, job, typ="post.message", fp="f-1"):  # noqa: F811
    from sutradhar_db import signing  # noqa: F401
    return desk.app.gate_decision("helper", {"summary": "send it", "detail": {}, "type": typ, "fingerprint": fp}, typ, fp, job["id"], None)


def test_what_he_writes_reaches_the_run_and_is_answered_once(studio, desk):  # noqa: F811
    studio.plan(account="done")
    job, t = studio.begin()
    mid = studio.say("arre use the earlier cover")
    studio.until(lambda: studio.given(mid) and studio.given(mid)["taken_at"])
    page = desk.web.get("/talk/helper").text
    assert "It has read your message" in page
    t.join(15)
    j = desk.job(job["id"])
    assert j["state"] == "done" and j["result"]["said"] == "Done, with what you wrote."
    turn = studio.turn_of(mid)
    assert turn["state"] == "cancelled" and turn["result"]["answered_by"] == job["id"] and studio.given(mid)["account"] == "done"
    assert "WORDS" not in desk.thread()[0] and desk.take() is None, "his message was done a second time, or the console's line was shown to him"
    steps = [r["step"] for r in desk.sql("select step from run_steps where job = %s order by n", job["id"])]
    assert steps == ["Bash: one", "Read what you wrote", "Bash: two"] and "token" not in json.dumps(steps)
    assert "Bash: two" in desk.web.get("/activity").text


def test_a_step_that_matters_waits_until_he_is_read(studio, desk):  # noqa: F811
    studio.plan(steps=[["one", 1.0], ["two", 1.0]], account="done")
    job, t = studio.begin()
    assert "NOT NOW" not in check(desk, job)["reason"]
    mid = studio.say("wait, send it to Asha and not to Ravi")
    v = check(desk, job)
    assert not v["allow"] and "NOT NOW" in v["reason"], "the step went to the check before he was read"
    studio.until(lambda: studio.given(mid) and studio.given(mid)["taken_at"])
    assert "NOT NOW" not in check(desk, job)["reason"]
    t.join(15)


@pytest.mark.parametrize("he_writes", ("", "while it runs", "before it is up", "before it is up, to a runner that does not say live"))
def test_a_step_running_on_his_yes_is_held_and_asked_again_when_he_writes_wait(studio, desk, site, monkeypatch, he_writes):  # noqa: F811
    """The words "before it is up": the check is being proven for the step, which takes minutes, when he writes (found by
    another maker's model: his message started a run of its own, and the old yes let the step through). He approved the restart on its card. The step runs, and he writes "wait": it must not go through on the old yes.
    Without his words it goes through, so it is his words that hold it."""
    from sutradhar_agent import gate
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_SECOND_LOOK", "no")
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_NAMED_ACTS", "no")
    helper = Via(desk.web, site[2]["helper"])
    typ, summary, detail = gate.classify("Bash", {"command": f"ssh web1 'sudo systemctl restart shop-{uuid.uuid4().hex[:6]}'"})      # a card of its own

    def ask(job):
        return helper.call("POST", "/api/gate/check", {"type": typ, "summary": summary, "detail": detail, "job": job,
                                                       "fingerprint": gate.fingerprint(typ, detail), "cwd": "/srv/shop"})
    page = "/talk/helper?t=" + desk.web.post("/talk/helper/new").headers["location"].rsplit("=", 1)[1]
    say = lambda text: desk.web.post(page, data={"text": text}, headers=FETCH).json()["id"]         # noqa: E731
    say("Restart the shop when you are ready")
    first = desk.take()
    aid = ask(first["id"])["approval"]
    desk.line.of_run(first["id"], first["current_run"]).call("POST", f"/api/jobs/{first['id']}/finish", {"state": "done", "result": {"cli": "claude"}})
    while desk.sql("select state from approvals where id = %s", aid)[0]["state"] == "pending":
        a = desk.sql("select * from approvals where id = %s", aid)[0]
        assert desk.web.post(f"/approval/{aid}", data={"action": "approve", "seen_n": str(a["confirmations"]), "seen_v": str(a["version"])}, headers=FETCH).status_code == 200
    studio.plan(steps=[["one", 1.2], ["two", 1.2]], account="done")
    step = desk.take(live="not say" not in he_writes)
    assert step["payload"]["approval"] == aid
    if he_writes.startswith("before"):
        mid = say("wait, not today")
        beside = desk.take(holds=[step["current_run"]], live=True)
        assert (beside is None) is ("not say" not in he_writes), "his words started a run beside the step they are about"
    t = threading.Thread(target=runner.work, args=(step, desk.line, "runner-t", 60), daemon=True)
    t.start()
    studio.until(lambda: desk.sql("select 1 from run_steps where job = %s", step["id"]))
    if "not say" in he_writes:          # his words are with another run: this one never reads them, and the yes is still over
        v = ask(step["id"])
        assert not v["allow"] and v["approval"] != aid, "his old yes let it through after he said wait"
        t.join(15)
        return
    if he_writes:
        if he_writes == "while it runs":
            mid = say("wait, not today")
            assert "NOT NOW" in ask(step["id"])["reason"], "the approved step went through though he had just written"
        studio.until(lambda: studio.given(mid) and studio.given(mid)["taken_at"])
        v = ask(step["id"])
        assert not v["allow"] and "NOT NOW" not in v["reason"] and v["approval"] != aid, "his old yes let it through after he said wait"
    else:
        assert ask(step["id"])["allow"]
    t.join(15)
    if he_writes:
        assert studio.turn_of(mid)["state"] == "cancelled" and studio.given(mid)["account"] == "done"


@pytest.fixture
def shop(studio, desk, site, monkeypatch):  # noqa: F811
    """A step at the check, his yes on its card, and the step taken by a runner whose runs are live."""
    from sutradhar_agent import gate
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_SECOND_LOOK", "no")
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_NAMED_ACTS", "no")
    helper = Via(desk.web, site[2]["helper"])
    typ, summary, detail = gate.classify("Bash", {"command": f"ssh web1 'sudo systemctl restart shop-{uuid.uuid4().hex[:6]}'"})
    page = "/talk/helper?t=" + desk.web.post("/talk/helper/new").headers["location"].rsplit("=", 1)[1]

    class Shop:
        @staticmethod
        def say(text):
            return desk.web.post(page, data={"text": text}, headers=FETCH).json()["id"]

        @staticmethod
        def ask(job):
            return helper.call("POST", "/api/gate/check", {"type": typ, "summary": summary, "detail": detail, "job": job,
                                                           "fingerprint": gate.fingerprint(typ, detail), "cwd": "/srv/shop"})

        @staticmethod
        def end(job):
            desk.line.of_run(job["id"], job["current_run"]).call("POST", f"/api/jobs/{job['id']}/finish", {"state": "done", "result": {"cli": "claude"}})

        @staticmethod
        def yes(aid):
            while desk.sql("select state from approvals where id = %s", aid)[0]["state"] == "pending":
                a = desk.sql("select * from approvals where id = %s", aid)[0]
                assert desk.web.post(f"/approval/{aid}", data={"action": "approve", "seen_n": str(a["confirmations"]), "seen_v": str(a["version"])}, headers=FETCH).status_code == 200
            step = desk.take(live=True)
            assert step["payload"]["approval"] == aid
            return step
    s = Shop()
    s.say("Restart the shop when you are ready")
    first = desk.take(live=True)
    aid = s.ask(first["id"])["approval"]
    s.end(first)
    s.aid, s.step = aid, s.yes(aid)
    return s


def test_a_step_that_cannot_be_spoken_to_does_not_go_on_an_old_yes(shop, desk):  # noqa: F811
    """Another tool, or a machine where the check is not proven for live runs: his "wait" cannot reach the step. It is
    held to his words all the same."""
    shop.say("wait, not today")
    v = shop.ask(shop.step["id"])
    assert not v["allow"] and v["approval"] != shop.aid


def test_a_new_yes_after_his_words_is_the_end_of_it(shop, desk):  # noqa: F811
    """His words stayed unanswered (the run said "not mine", or nothing), and were given to the next step too: his new yes,
    said after them, must let that step through, once and for good."""
    mid = shop.say("why is the shop slow on Sundays, by the way")
    again = shop.ask(shop.step["id"])["approval"]
    assert again != shop.aid
    shop.end(shop.step)
    step = shop.yes(again)
    run = uuid.UUID(step["current_run"])
    with desk.app.S.pool.connection() as c:
        c.execute("update jobs set result = result || '{\"live\": \"true\", \"cli\": \"claude\"}' where id = %s", (step["id"],))
        assert [w["id"] for w in hearing.give(c, uuid.UUID(step["id"]), run, [], False)["words"]] == [mid]
    assert "NOT NOW" in shop.ask(step["id"])["reason"]
    with desk.app.S.pool.connection() as c:
        hearing.give(c, uuid.UUID(step["id"]), run, [mid], False)
    assert shop.ask(step["id"])["allow"], "his new yes was asked again"


def test_two_runs_of_one_conversation_are_not_both_given_a_message(studio, desk):  # noqa: F811
    studio.plan(account="done")
    job, t = studio.begin()
    mid = studio.say("the earlier cover")
    studio.until(lambda: studio.given(mid) and studio.given(mid)["offered_at"])
    with desk.app.S.pool.connection() as c:
        from sutradhar_db import store
        other = store.enqueue_job(c, "owner", "call", agent="helper", runner="runner-t", payload={"instruction": "x", "approval": str(uuid.uuid4()), "reply_thread": "agent/helper"})
        run = uuid.uuid4()
        c.execute("update jobs set state = 'claimed', claimed_by = 'runner-t', claimed_at = now(), heartbeat_at = now(), current_run = %s, result = '{\"live\": \"true\"}' where id = %s", (run, other))
        assert hearing.give(c, other, run, [], False)["words"] == [] and not hearing.unread(c, other), "given twice, or the other run is held for ever by it"
        c.execute("update jobs set state = 'cancelled' where id = %s", (other,))
    t.join(15)
    assert studio.given(mid)["account"] == "done"


def test_a_kind_he_never_wants_asked_is_asked_in_a_turn_that_may_have_been_done(studio, desk, monkeypatch):  # noqa: F811
    studio.plan(die=True)
    job, t = studio.begin()
    studio.say("and make it A5")
    t.join(15)
    nxt = desk.take()
    monkeypatch.setattr(desk.app, "is_his", lambda *a: True)          # the rule is under his mark
    desk.sql("insert into risk_rules (action_type, treatment, decided_by) values ('live.test', 'never ask', 'owner') on conflict (action_type) do update set treatment = 'never ask'")
    try:
        assert check(desk, job, "live.test", "f-2")["allow"] and not check(desk, nxt, "live.test", "f-3")["allow"]
    finally:
        desk.sql("delete from risk_rules where action_type = 'live.test'")


def test_a_message_the_run_says_nothing_about_is_the_next_turn(studio, desk):  # noqa: F811
    for account in ("", "not mine"):
        _clear_jobs(desk.app)
        studio.plan(account=account)
        job, t = studio.begin()
        mid = studio.say("why is my internet slow, look at the router when you can")
        t.join(15)
        assert desk.job(job["id"])["state"] == "done" and studio.turn_of(mid)["state"] == "queued"
        nxt = desk.take()
        assert nxt["payload"]["message"] == mid and bool(nxt["payload"].get("had_it")) is (account == "")


def test_of_two_messages_the_one_it_says_nothing_about_has_its_own_turn(studio, desk):  # noqa: F811
    studio.plan(steps=[["one", 1.0], ["two", 0.3]], account="done", speaks_of=1)
    job, t = studio.begin()
    a, b = studio.say("the earlier cover"), studio.say("and tell Asha when it is sent")
    t.join(15)
    assert desk.job(job["id"])["state"] == "done" and studio.given(b)["taken_at"] and studio.given(b)["account"] is None
    assert studio.turn_of(a)["state"] == "cancelled" and studio.turn_of(b)["state"] == "queued"


def test_a_run_that_dies_with_his_words_loses_none_of_them(studio, desk):  # noqa: F811
    studio.plan(die=True)
    job, t = studio.begin()
    mid = studio.say("and make it A5")
    t.join(15)
    assert desk.job(job["id"])["state"] == "failed"
    nxt = desk.take()
    assert nxt["payload"]["message"] == mid and nxt["payload"]["had_it"], "the next run is not told that it may be done already"


def test_what_he_writes_as_it_ends_is_answered_too(studio, desk):  # noqa: F811
    studio.plan(steps=[["one", 0.8]], account="done")
    job, t = studio.begin()
    real, said = desk.line._call_once, []

    def at_the_close(method, path, body, *a):
        if path.endswith("/words") and b'"closing": true' in body and not said:
            said.append(studio.say("one more thing: put my name on it"))
        return real(method, path, body, *a)
    type(desk.line)._call_once, keep = lambda self, m, p, b, *a: at_the_close(m, p, b, *a), type(desk.line)._call_once
    real = lambda *a: keep(desk.line, *a)       # noqa: E731
    try:
        t.join(15)
    finally:
        type(desk.line)._call_once = keep
    assert said and studio.given(said[0])["account"] == "done" and studio.turn_of(said[0])["state"] == "cancelled"
    assert "The first answer." in desk.thread()[0] and "for what you wrote after" in desk.thread()[0]


def test_read_it_now_interrupts_the_running_command(studio, desk):  # noqa: F811
    studio.plan(steps=[["long", 20], ["two", 0.1]], account="done")
    job, t = studio.begin()
    mid = studio.say("stop that, do the small one")
    studio.until(lambda: studio.given(mid) and studio.given(mid)["offered_at"])
    assert not studio.given(mid)["taken_at"] and "It reads your message" in desk.web.get("/talk/helper").text
    assert desk.web.post(f"/jobs/{job['id']}/read-now", headers=FETCH).json()["asked"] == 1
    t.join(10)
    assert not t.is_alive() and "long cut" in studio.seen.read_text() and studio.given(mid)["account"] == "done"


def test_one_press_interrupts_once_whatever_waits(studio, desk):  # noqa: F811
    """Two messages waited; the first was read and the second got an interrupt of its own, which cut off the reading of
    both and ended the run as failed (seen with the real CLI on 26 Dec 2026)."""
    studio.plan(steps=[["long", 20], ["two", 0.1]], account="done", slow=0.4)       # the real one takes a while to read each
    job, t = studio.begin()
    a, b = studio.say("stop that, do the small one"), studio.say("and put the date on it")
    studio.until(lambda: all(studio.given(m) and studio.given(m)["offered_at"] for m in (a, b)))
    desk.web.post(f"/jobs/{job['id']}/read-now", headers=FETCH)
    t.join(15)
    assert studio.seen.read_text().count("INTERRUPT") == 1 and desk.job(job["id"])["state"] == "done"
    assert [studio.given(m)["account"] for m in (a, b)] == ["done", "done"]


def test_a_message_for_another_tool_is_a_turn_of_its_own(studio, desk):  # noqa: F811
    studio.plan(account="done")
    job, t = studio.begin()
    r = desk.web.post("/talk/helper", data={"text": "do this part with codex", "tool": "codex"}, headers=FETCH).json()["id"]
    t.join(15)
    assert studio.given(r) is None and studio.turn_of(r)["state"] == "queued"


def test_his_message_is_handed_on_itself(studio, desk):  # noqa: F811
    """The agent he speaks to handed the work on. What he then says of it goes to the run that does it, in his words."""
    studio.plan(steps=[["one", 1.5], ["two", 0.4]], account="done")
    jid = desk.ask("Make the book", home="agent/helper/ab12", thread="agent/helper/cd34")
    job = desk.take()
    assert job["id"] == jid
    t = threading.Thread(target=runner.work, args=(job, desk.line, "runner-t", 60), daemon=True)
    t.start()
    studio.until(lambda: (desk.job(jid)["result"] or {}).get("step"))
    mid = str(uuid.uuid4())
    with desk.app.S.pool.connection() as c:
        from sutradhar_db import store
        store.say(c, desk.app.S.owner, "helper", "agent/helper/ab12", "the earlier cover, bro", message_id=uuid.UUID(mid)) if "message_id" in store.say.__code__.co_varnames else None
        mid = str(c.execute("select id from messages where thread = 'agent/helper/ab12' order by recorded_at desc limit 1").fetchone()["id"])
        chief = store.enqueue_job(c, "owner", "talk", agent="helper", runner="runner-t", payload={"thread": "agent/helper/ab12", "message": mid})
        c.execute("update jobs set state = 'claimed', claimed_by = 'runner-t', claimed_at = now(), heartbeat_at = now() where id = %s", (chief,))
        assert hearing.pass_on(c, uuid.UUID(jid), "helper", uuid.uuid4()).startswith("only the message")
        assert hearing.pass_on(c, uuid.UUID(jid), "helper", chief) == ""
    t.join(15)
    r = studio.given(mid)
    assert r["account"] == "done" and r["turn"] is None


def test_what_became_of_everything_he_asked(studio, desk):  # noqa: F811
    studio.plan(account="done")
    job, t = studio.begin("Make the calendar")
    mid = studio.say("with the festivals in it")
    t.join(15)
    waits = studio.say("and later the envelopes")
    with desk.app.S.pool.connection() as c:
        rows = {str(r["id"]): r["state"] for r in hearing.became(c)}
    assert rows[job["payload"]["message"]] == "done" and rows[mid] == "answered" and rows[waits] == "waiting"
    page = desk.web.get("/asked").text
    assert all(x in page for x in ("Make the calendar", "with the festivals in it", "and later the envelopes", "Waits for its turn", "does not mean that anyone checked"))


def test_the_closing_lines_are_read_and_taken_out():
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    text, said = live.accounts(f"All is done.\n\nWORDS {a[:8]}: done - the earlier cover is in\n- `WORDS {b[:8]}`: Not mine — needs a look\nWORDS 00000000: done", [a, b])
    assert text == "All is done." and said == {a: {"state": "done", "said": "the earlier cover is in"}, b: {"state": "not mine", "said": "needs a look"}}


def test_a_stopped_run_leaves_nothing_running(tmp_path):
    """A command a run put in the background, out of its process tree, went on after every other way of ending it."""
    env = {**os.environ, "NG_NEXT_SUTRADHAR_JOB": "j-loose", "NG_NEXT_SUTRADHAR_RUN": "r-" + uuid.uuid4().hex}
    f = tmp_path / "beat"
    out = {}
    cmd = f"(setsid sh -c 'while :; do echo x >> {f}; sleep 0.05; done' &) ; sleep 30"
    t = threading.Thread(target=lambda: out.update(r=adapters.run_process(["sh", "-c", cmd], "", str(tmp_path), env, None)))
    t.start()
    end = time.time() + 5
    while not f.exists() and time.time() < end:
        time.sleep(0.02)
    assert adapters.stop_job("j-loose")
    t.join(10)
    n = f.stat().st_size
    time.sleep(0.4)
    assert out["r"][0] == -15 and "known to run on" not in out["r"][2] and f.stat().st_size == n and not adapters.loose(env["NG_NEXT_SUTRADHAR_RUN"])


def test_without_the_setting_it_is_the_next_turn_as_before(studio, desk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "live_runs", lambda runner="": False)
    desk.model(lambda prompt, env: (time.sleep(0.5), adapters.Result(True, "Done.", 0))[1])
    mid = studio.say("Make the book")
    job = desk.take()
    t = threading.Thread(target=runner.work, args=(job, desk.line, "runner-t", 60), daemon=True)
    t.start()
    later = studio.say("the earlier cover")
    t.join(15)
    assert mid and studio.given(later) is None and studio.turn_of(later)["state"] == "queued"
