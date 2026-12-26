# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""One job, one run (docs/SURVIVE.md; sutradhar_console/jobrun.py): a machine that goes quiet in the middle of work is not
replaced by a second run that does the same work again, and what a replaced run still says changes nothing.

The runner here is the real one with the real client; only the network and the model are stood in for."""
import ast
import json
import time
import uuid
from pathlib import Path

import pytest

from sutradhar_agent import adapters, client as wire, runner
from sutradhar_console import jobrun
from sutradhar_db import store
from test_console import Via, _clear_jobs, owner_signs_in, site  # noqa: F401

FETCH = {"X-Requested-With": "fetch"}


class Line(wire.Client):
    """The runner's own client over a line that can be cut: its headers, its patience, its errors are the real ones."""

    def __init__(self, web, w):
        self.web, self.w, self.url, self.run, self.patient, self.cut = web, w, "http://console.test", "", 0.0, {"off": False}

    def _call_once(self, method, path, body, timeout, content_type):
        if self.cut["off"]:
            raise wire.Offline("the network is away")
        r = self.web.request(method, path, content=body or None, headers=self._headers(method, path, body, content_type))
        if r.status_code >= 400:
            d = r.json()
            why = d.get("detail", "")
            raise wire.ApiError(r.status_code, str(why.get("said") if isinstance(why, dict) else why), d)
        return r.json()


@pytest.fixture
def desk(site, monkeypatch):  # noqa: F811
    client, console, remote, _ = site
    owner_signs_in(site)
    _clear_jobs(console)
    monkeypatch.setattr(runner, "gate_unproven", lambda cli: "")
    monkeypatch.setattr(runner, "folder_map", lambda: None)
    monkeypatch.setattr(wire, "PATIENT_EVERY", 0.02)

    class D:
        web, app, line = client, console, Line(client, remote["runner-t"])

        @staticmethod
        def sql(q, *a):
            with console.S.pool.connection() as c:
                r = c.execute(q, a)
                return r.fetchall() if r.description else r.rowcount

        def ask(self, text="Send the brochure to the client", **p):
            with console.S.pool.connection() as c:
                return str(store.enqueue_job(c, "owner", "call", agent="helper", runner="runner-t",
                                             payload={"instruction": text, "reply_thread": "agent/helper", **p}))

        def take(self, holds=(), **more):
            return self.line.call("POST", "/api/jobs/claim", {"version": "1.4.0", "holds": list(holds), **more})["job"]

        def job(self, jid):
            return self.sql("select * from jobs where id = %s", jid)[0]

        def quiet(self, jid, minutes=10):
            """Its machine said nothing for so long, and the minute's look has passed."""
            self.sql("update jobs set heartbeat_at = now() - make_interval(mins => %s) where id = %s", minutes, jid)
            with console.S.pool.connection() as c:
                console.sweep(c, time.time())

        def model(self, act):
            monkeypatch.setitem(adapters.ADAPTERS, "claude", lambda pr, prompt, cwd, env, t: act(prompt, env))

        def thread(self):
            return [json.loads(r["body"])["text"] if r["body"].startswith("{") else r["body"] for r in
                    self.sql("select body from messages where thread = 'agent/helper' order by recorded_at desc limit 6")]
    yield D()
    _clear_jobs(console)


def test_work_whose_machine_goes_quiet_is_not_started_a_second_time_and_its_result_counts(desk):
    """The network drops in the middle of a send. Until 1.4.0 the job was put back after three quiet minutes and a second
    run did it again beside the first."""
    jid, seen = desk.ask(), []

    def model(prompt, env):
        desk.line.cut["off"] = True             # the network goes; the machine and its model go on
        desk.quiet(jid)
        seen.append(desk.job(jid))
        assert Line(desk.web, desk.line.w).call("POST", "/api/jobs/claim", {"holds": [env["NG_NEXT_SUTRADHAR_RUN"]]})["job"] is None
        desk.quiet(jid, 60)                     # an hour of it
        seen.append(desk.job(jid))
        page = desk.web.get("/activity").text
        assert "went quiet at" in page and "Go on without it" in page
        desk.line.cut["off"] = False
        return adapters.Result(True, "The brochure is sent.", 0)
    desk.model(model)
    job = desk.take()
    assert job["id"] == jid and job["current_run"]
    runner.work(job, desk.line, "runner-t", 60)
    assert [(j["state"], j["attempts"], j["silent_since"] is not None) for j in seen] == [("claimed", 1, True)] * 2
    end = desk.job(jid)
    assert end["state"] == "done" and end["attempts"] == 1 and end["silent_since"] is None and end["past_runs"] == []
    assert desk.thread()[0] == "The brochure is sent."
    assert any("is not started a second" in x for x in desk.thread()), "he was not told that it waits"


def test_an_answer_that_finds_no_console_is_handed_in_when_it_is_back(desk):
    jid = desk.ask()
    desk.model(lambda prompt, env: (desk.line.cut.update(off=True), adapters.Result(True, "Sent at noon.", 0))[1])
    job, tries = desk.take(), []
    real = desk.line.cut

    class Back(dict):                           # the console is away for the first tries of the first report
        def __getitem__(self, k):
            tries.append(1)
            if real["off"] and len(tries) > 40:
                real["off"] = False
            return real[k]

        def update(self, **k):
            real.update(**k)
    desk.line.cut = Back()
    runner.work(job, desk.line, "runner-t", 60)
    assert desk.job(jid)["state"] == "done" and desk.thread()[0] == "Sent at noon." and len(tries) > 40


def test_a_runner_started_again_gives_back_what_it_no_longer_has(desk):
    """Its machine was restarted: the run is known to be over, so the job goes on at once, in no doubt, and the new run is
    told what the old one had been allowed to do."""
    jid = desk.ask()
    desk.model(lambda prompt, env: adapters.Result(True, "Done.", 0))
    job = desk.take()
    run = job["current_run"]
    desk.sql("insert into runs (id, job_id, agent, runner, cli) values (%s, %s, 'helper', 'runner-t', 'claude')", run, jid)
    aid = uuid.uuid4()
    desk.sql("insert into approvals (id, action_type, fingerprint, summary, requested_by, job_id, needed, state) values "
             "(%s, 'post.message', 'f1', 'send the brochure to the client', 'helper', %s, 1, 'used')", aid, jid)
    desk.sql("insert into approval_acts (approval, n, action_type, fingerprint, summary, used_at) values "
             "(%s, 1, 'post.message', 'f1', 'send the brochure to the client', now())", aid)
    assert desk.take(holds=[run]) is None and desk.job(jid)["state"] == "claimed", "a run it still has was taken from it"
    again = desk.take(holds=[])
    assert again["id"] == jid and again["current_run"] != run and again["attempts"] == 2
    said = []
    desk.model(lambda prompt, env: (said.append(prompt), adapters.Result(True, "It had gone out already.", 0))[1])
    runner.work(again, desk.line, "runner-t", 60)
    assert "send the brochure to the client" in said[0] and "may already have happened" in said[0]
    assert desk.job(jid)["state"] == "done"


def test_he_goes_on_without_a_quiet_machine_and_what_it_says_later_is_old(desk):
    """He does not wait. The new run finishes; then the old one wakes up with an answer of its own, and with calls to end
    the job, to write on it and to be let through the check."""
    jid = desk.ask()
    heard = []

    def slow(prompt, env):
        desk.quiet(jid)
        r = desk.web.post(f"/jobs/{jid}/go-on", headers=FETCH)
        assert r.json() == {"going_on": True}
        other = Line(desk.web, desk.line.w)
        new = other.call("POST", "/api/jobs/claim", {"holds": [env["NG_NEXT_SUTRADHAR_RUN"]]})["job"]
        assert new["id"] == jid and new["current_run"] != env["NG_NEXT_SUTRADHAR_RUN"]
        with pytest.MonkeyPatch.context() as m:
            m.setitem(adapters.ADAPTERS, "claude", lambda *a: adapters.Result(True, "The new run did it.", 0))
            runner.work(new, other, "runner-t", 60)
        mine = desk.line.of_run(jid, env["NG_NEXT_SUTRADHAR_RUN"])      # as anything this old run starts would call
        for path, d in ((f"/api/jobs/{jid}/finish", {"state": "failed", "result": {}}), (f"/api/jobs/{jid}/heartbeat", {}),
                        (f"/api/jobs/{jid}/hold", {"minutes": 5}), ("/api/gate/check", {"type": "post.message", "fingerprint": "x"})):
            with pytest.raises(wire.ApiError) as e:
                mine.call("POST", path, d)
            heard.append((e.value.status, wire.replaced(e.value) != "", "Stop here" in e.value.detail))
        return adapters.Result(True, "The old run says: is it all right to send it now?", 0)
    desk.model(slow)
    runner.work(desk.take(), desk.line, "runner-t", 60)
    assert heard == [(409, True, True)] * 4
    end = desk.job(jid)
    assert end["state"] == "done" and end["result"]["said"] == "The new run did it."
    assert desk.thread()[0].startswith("*From an earlier run of this, replaced at ") and "The old run says" in desk.thread()[0]
    assert "The new run did it." in desk.thread()


def test_work_that_changed_nothing_yet_starts_again_as_before(desk):
    """Between the taking of a job and the start of its model nothing has happened: no reason to wait. Neither for a
    runner from before 1.4.0, which has no run id."""
    jid = desk.ask()
    desk.take()
    desk.quiet(jid)
    j = desk.job(jid)
    assert j["state"] == "queued" and j["current_run"] is None and len(j["past_runs"]) == 1
    _clear_jobs(desk.app)
    old = desk.ask()
    got = desk.line.call("POST", "/api/jobs/claim", {"version": "1.3.9"})["job"]
    assert got["id"] == old and got["current_run"] is None
    desk.sql("insert into runs (id, job_id, agent, runner, cli) values (%s, %s, 'helper', 'runner-t', 'claude')", uuid.uuid4(), old)
    desk.line.call("POST", "/api/jobs/claim", {"version": "1.3.9"})
    assert desk.job(old)["state"] == "claimed"
    desk.quiet(old)
    assert desk.job(old)["state"] == "queued" and desk.job(old)["past_runs"] == []


def test_stop_on_a_quiet_machine_ends_the_job_and_says_what_is_not_known(desk):
    jid = desk.ask()
    job = desk.take()
    desk.sql("insert into runs (id, job_id, agent, runner, cli) values (%s, %s, 'helper', 'runner-t', 'claude')", job["current_run"], jid)
    desk.quiet(jid)
    desk.web.post(f"/jobs/{jid}/stop", headers=FETCH)
    j = desk.job(jid)
    assert j["state"] == "failed" and "is not known" in j["result"]["error"] and "stopped by the owner" in j["result"]["error"]


def test_a_long_script_says_it_is_alive_and_runs_once(desk, monkeypatch):
    """A routine's script gave no sign of life: one longer than three minutes was started a second time beside itself."""
    ran = []
    monkeypatch.setattr(runner, "BEAT_SECONDS", 0.05)
    with desk.app.S.pool.connection() as c:
        jid = str(store.enqueue_job(c, "console", "routine", agent="helper", runner="runner-t",
                                    payload={"routine": "watch", "script": "watch.py", "reply_thread": "agent/helper"}))

    def script(*a):
        desk.sql("update jobs set heartbeat_at = now() - interval '12 minutes' where id = %s", jid)
        time.sleep(0.4)
        with desk.app.S.pool.connection() as c:
            desk.app.sweep(c, time.time())
        ran.append((desk.job(jid)["state"], desk.job(jid)["silent_since"]))
        return "NOTHING"
    monkeypatch.setattr(runner, "run_script", script)
    runner.work(desk.take(), desk.line, "runner-t", 60)
    assert ran == [("claimed", None)] and desk.job(jid)["state"] == "done" and desk.job(jid)["attempts"] == 1


def test_a_script_is_ended_like_a_model_when_its_run_is_replaced_or_its_runner_started_again(desk, monkeypatch):
    """Found by the reading of 1.4.0 by another maker's model: a script's process was known to nobody, so after "Go on
    without it" the first went on beside the second, and a runner started again took it for over."""
    import threading
    folder = desk.app.profiles.data_dir() / "routines" / "scripts"
    folder.mkdir(parents=True, exist_ok=True)
    mark = folder / "ran.txt"
    (folder / "slow.py").write_text("import os, sys, time, pathlib\np = pathlib.Path(__file__).with_name('ran.txt')\n"
                                    "open(p, 'a').write(os.environ.get('NG_NEXT_SUTRADHAR_RUN', '') + '\\n')\ntime.sleep(20)\nprint('found')\n", encoding="utf-8")
    with desk.app.S.pool.connection() as c:
        jid = str(store.enqueue_job(c, "console", "routine", agent="helper", runner="runner-t",
                                    payload={"routine": "slow", "script": "slow.py", "reply_thread": "agent/helper"}))
    held = runner.Held(folder / "runs.json")
    monkeypatch.setattr(adapters, "ON_START", [held.started])
    job = desk.take()
    held.add(job)
    t = threading.Thread(target=runner.work, args=(job, desk.line, "runner-t", 60), daemon=True)
    t.start()
    end = time.time() + 15
    while not (mark.exists() and mark.read_text().strip()) and time.time() < end:
        time.sleep(0.05)
    assert mark.read_text().split() == [job["current_run"]], "the script does not say which run it belongs to"
    pid = json.loads((folder / "runs.json").read_text())[job["current_run"]]["pid"]
    assert adapters.born(pid)
    desk.quiet(jid)
    assert desk.web.post(f"/jobs/{jid}/go-on", headers=FETCH).json()["going_on"]
    new = desk.take(holds=held.now())
    assert new["id"] == jid
    assert held.others(new) == [job["current_run"]] and all(adapters.stop_run(x) for x in held.others(new))
    t.join(10)
    assert not adapters.born(pid) and not t.is_alive() and desk.job(jid)["state"] == "claimed", "the old script still runs, or ended the new run's job"


def test_his_go_on_is_not_a_failed_try(desk):
    jid = desk.ask()
    job = desk.take()
    desk.sql("insert into runs (id, job_id, agent, runner, cli) values (%s, %s, 'helper', 'runner-t', 'claude')", job["current_run"], jid)
    desk.sql("update jobs set attempts = 3 where id = %s", jid)
    desk.quiet(jid)
    desk.web.post(f"/jobs/{jid}/go-on", headers=FETCH)
    assert desk.job(jid)["state"] == "queued"


def test_a_report_the_console_fails_on_is_made_again(monkeypatch):
    monkeypatch.setattr(wire, "PATIENT_EVERY", 0.01)
    line, said = Line(None, None), []

    def once(*a):
        said.append(1)
        if len(said) < 4:
            raise wire.ApiError(503, "the database is starting")
        return {"ok": True}
    line._call_once = once
    line.patient = time.time() + 60
    assert line.call("POST", "/x", {}) == {"ok": True} and len(said) == 4
    line._call_once = lambda *a: (_ for _ in ()).throw(wire.ApiError(400, "no"))
    with pytest.raises(wire.ApiError):
        line.call("POST", "/x", {})


def test_a_hold_for_a_limit_leaves_its_run_free_to_say_its_last_words(desk):
    jid = desk.ask()
    job = desk.take()
    mine = desk.line.of_run(jid, job["current_run"])
    assert mine.call("POST", f"/api/jobs/{jid}/hold", {"minutes": 5, "cli": "claude", "reason": "limit"})["ok"]
    mine.call("POST", "/api/limits/windows", {"cli": "claude", "windows": []})
    j = desk.job(jid)
    assert j["state"] == "queued" and j["attempts"] == 0 and j["past_runs"][0]["why"] == jobrun.MINE
    desk.sql("update jobs set not_before = now() where id = %s", jid)
    assert desk.take()["id"] == jid
    with pytest.raises(wire.ApiError):
        mine.call("POST", "/api/limits/windows", {"cli": "claude", "windows": []})


def test_what_a_runner_left_running_is_ended_when_it_starts_again(tmp_path):
    import subprocess
    import sys
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        one = runner.Held(tmp_path / "runs.json")
        one.add({"id": "j1", "current_run": "r1"})
        one.started("j1", p.pid)
        one.add({"id": "j2", "current_run": "r2"})
        assert one.now() == ["r1", "r2"]
        two = runner.Held(tmp_path / "runs.json")
        two.left_before()
        assert two.now() == [] and p.wait(10) is not None
        # a number given out again to another process is not that run's
        q = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
        try:
            assert adapters.end_left(q.pid, "another time") and q.poll() is None
        finally:
            q.kill()
    finally:
        p.kill()


def test_ending_a_replaced_run_leaves_the_new_run_of_the_same_job_alone():
    """Both can be in one runner: he went on without a run whose network was back a moment later."""
    import sys
    import threading
    out = {}

    def run(name):
        out[name] = adapters._run_process([sys.executable, "-c", "import time; time.sleep(1.5); print('whole')"], "", ".",
                                          {**__import__("os").environ, "NG_NEXT_SUTRADHAR_JOB": "job-x", "NG_NEXT_SUTRADHAR_RUN": name}, None)
    ts = [threading.Thread(target=run, args=(n,)) for n in ("run-old", "run-new")]
    for t in ts:
        t.start()
        time.sleep(0.4)
    assert adapters.stop_run("run-old")
    for t in ts:
        t.join(20)
    assert out["run-old"][0] == -15 and out["run-new"][0] == 0 and "whole" in out["run-new"][1]
    assert not adapters.stop_run("run-late")                # replaced before its model started: none starts
    assert adapters._run_process([sys.executable, "-c", "print(1)"], "", ".", {"NG_NEXT_SUTRADHAR_JOB": "job-x", "NG_NEXT_SUTRADHAR_RUN": "run-late"}, None)[0] == -15


def test_only_one_module_says_who_holds_a_job():
    """Every statement that hands a held job back, or ends one its runner holds, is in sutradhar_console/jobrun.py. The few
    others that end a job name why they may: no runner holds it (it is queued), or the console refuses to hand it out."""
    src = Path(jobrun.__file__).with_name("app.py").read_text(encoding="utf-8")
    bad = []
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and "update jobs" in n.value:
            q = " ".join(n.value.split())
            if "state = 'queued', claimed_by" in q or "heartbeat_at = now() -" in q or "current_run" in q or "silent_since =" in q:
                bad.append((n.lineno, q[:120]))
    assert not bad, f"a job is put back or given a run outside jobrun.py; use its functions: {bad}"


def test_the_console_may_read_what_an_old_page_asks_after_a_restore(desk):
    """Found by a review of 1.3.8 by another maker's model: the console's own login had no right to read thread_places,
    which only a page from before places needs, and only when the thread's history was put back."""
    desk.sql("select last from thread_places where thread = 'agent/helper'")
