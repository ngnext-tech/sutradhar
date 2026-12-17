# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Whether a tool can run now is found by code: a runner's test call, read from the tool's own report."""
import os
import threading

import pytest

from sutradhar_agent import adapters, runner, settings
from sutradhar_agent.client import ApiError


def fake_run(result: adapters.Result, seen: list):
    def run(profile, prompt, cwd, env, timeout):
        seen.append({"cli": profile.cli, "model": profile.model, "effort": profile.effort, "mode": profile.mode,
                     "prompt": prompt, "turns": env.get("NG_NEXT_SUTRADHAR_MAX_TURNS")})
        return result
    return run


@pytest.fixture
def installed(monkeypatch, tmp_path):
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))     # an installation with the shipped catalog only
    monkeypatch.setattr(adapters, "find", lambda exe: f"/usr/bin/{exe}")
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_OFFERED", "none")


def test_a_test_call_that_answers_says_the_tool_can_run(installed, monkeypatch):
    seen = []
    monkeypatch.setitem(adapters.ADAPTERS, "codex", fake_run(adapters.Result(True, "ok", 0, windows=[{"window": "5-hour"}]), seen))
    got = runner.probe_once("codex")
    assert got["outcome"] == "ok" and got["windows"] == [{"window": "5-hour"}]
    # the tool's light model, at low effort, read-only, one turn, asked for one word
    assert seen[0]["effort"] == "low" and seen[0]["mode"] == "read-only" and seen[0]["turns"] == "1"
    assert seen[0]["prompt"] == runner.PROBE_PROMPT


def test_a_test_call_reads_the_tools_own_report_of_credits_a_limit_or_a_failure(installed, monkeypatch):
    seen = []
    empty = adapters.Result(False, "", 1, limit={"how": "credits", "said": "workspace_member_credits_depleted"},
                            said="ERROR: workspace_member_credits_depleted")
    monkeypatch.setitem(adapters.ADAPTERS, "codex", fake_run(empty, seen))
    assert runner.probe_once("codex")["outcome"] == "credits"
    import time
    later = adapters.Result(False, "", 1, limit={"how": "reported", "resets_at": int(time.time()) + 3600}, said="limit")
    monkeypatch.setitem(adapters.ADAPTERS, "claude", fake_run(later, seen))
    got = runner.probe_once("claude", "fable")
    assert got["outcome"] == "limited" and 55 <= got["minutes"] <= 65
    assert seen[-1]["model"] == "fable" and seen[-1]["mode"] == "plan"      # a model's own limit is tested on that model
    # a 402 from grok's own report is out of credits; a failure that names no limit is broken
    pay = adapters.Result(False, "", 1, said="API error (status 402 Payment Required): Grok Build usage balance exhausted")
    monkeypatch.setitem(adapters.ADAPTERS, "grok", fake_run(pay, seen))
    assert runner.probe_once("grok")["outcome"] == "credits"
    # a call that showed nothing either way (out of time, no words of the tool's own) is unsure, not broken
    late = adapters.Result(False, "", -9, error="stopped after 180 seconds", said="")
    monkeypatch.setitem(adapters.ADAPTERS, "claude", fake_run(late, seen))
    assert runner.probe_once("claude")["outcome"] == "unsure"
    odd = adapters.Result(False, "", 2, said="Not logged in. Run claude login")
    monkeypatch.setitem(adapters.ADAPTERS, "claude", fake_run(odd, seen))
    got = runner.probe_once("claude")
    assert got["outcome"] == "broken" and "Not logged in" in got["said"]
    # words of the work never count: a model that answered with the words of a limit still answered
    monkeypatch.setitem(adapters.ADAPTERS, "claude", fake_run(adapters.Result(True, "out of credits", 0), seen))
    assert runner.probe_once("claude")["outcome"] == "ok"


def test_a_tool_that_is_not_installed_or_that_crashes_is_broken_and_the_runner_goes_on(monkeypatch, tmp_path):
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    def missing(exe):
        raise FileNotFoundError(f"{exe} is not installed here")
    monkeypatch.setattr(adapters, "find", missing)
    assert runner.probe_once("grok") == {"outcome": "broken", "said": "grok is not installed here"}
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_OFFERED", "none")

    def boom(*a, **kw):
        raise OSError("no such file")
    monkeypatch.setitem(adapters.ADAPTERS, "codex", boom)
    assert runner.probe_once("codex")["outcome"] == "broken"


class FakeApi:
    def __init__(self, due, fail_due=False):
        self.due, self.fail_due, self.sent = due, fail_due, []

    def call(self, method, path, data=None, timeout=30):
        if path == "/api/probes/due":
            if self.fail_due:
                raise ApiError(404, "Not Found", {})
            due, self.due = self.due, []
            return {"due": due}
        self.sent.append((path, data))
        return {"ok": True}


def test_the_runner_asks_what_is_due_tests_each_and_reports_what_the_tool_said(installed, monkeypatch):
    monkeypatch.setattr(runner, "PROBE_EVERY", 0.01)
    monkeypatch.setitem(adapters.ADAPTERS, "codex", fake_run(adapters.Result(True, "ok", 0, windows=[{"window": "weekly", "used": 0.16}]), []))
    api = FakeApi([{"cli": "codex", "model": "", "state": "credits"}, {"cli": "nothing-we-run", "model": "", "state": "broken"}])
    stop = threading.Event()
    t = threading.Thread(target=runner.probe_loop, args=(api, "runner-t", stop), daemon=True)
    t.start()
    for _ in range(300):
        if any(p == "/api/probes/result" for p, _ in api.sent):
            break
        threading.Event().wait(0.01)
    stop.set()
    t.join(2)
    results = [d for p, d in api.sent if p == "/api/probes/result"]
    assert results == [{"cli": "codex", "model": "", "outcome": "ok", "minutes": None, "said": "ok"}]
    assert ("/api/limits/windows", {"cli": "codex", "model": "", "windows": [{"window": "weekly", "used": 0.16}]}) in api.sent


def test_test_calls_are_off_when_the_owner_says_so_and_an_older_console_is_said_once(installed, monkeypatch):
    monkeypatch.setattr(runner, "PROBE_EVERY", 0.01)
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_PROBE_TOOLS", "no")
    api = FakeApi([{"cli": "codex", "model": "", "state": "credits"}])
    stop = threading.Event()
    t = threading.Thread(target=runner.probe_loop, args=(api, "runner-t", stop), daemon=True)
    t.start()
    threading.Event().wait(0.2)
    stop.set()
    t.join(2)
    assert api.due and not api.sent                       # never asked
    said = []
    monkeypatch.setattr(runner, "log", lambda *a: said.append(" ".join(map(str, a))))
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_PROBE_TOOLS", "yes")
    api = FakeApi([], fail_due=True)
    stop = threading.Event()
    t = threading.Thread(target=runner.probe_loop, args=(api, "runner-t", stop), daemon=True)
    t.start()
    threading.Event().wait(0.3)
    stop.set()
    t.join(2)
    assert len([s for s in said if "could not be asked" in s]) == 1


def test_the_waits_between_test_calls_are_a_setting_checked_when_typed(monkeypatch):
    assert settings.parse("probe_minutes", "5,10 , 60") == "5, 10, 60"
    for bad in ("", "0", "5, x", "20000", "1,2,3,4,5,6,7,8,9"):
        with pytest.raises(ValueError):
            settings.parse("probe_minutes", bad)
    assert settings.parse("probe_tools", "No") == "no"
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_PROBE_MINUTES", "5, 10")
    assert settings.probe_minutes() == [5, 10]
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_PROBE_MINUTES", "not minutes")
    assert settings.probe_minutes() == [15, 30, 60, 120]        # a value that cannot be read is the default's
    pytest.importorskip("psycopg")                               # the console's part: not on a runner-only machine
    from sutradhar_console import availability
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_PROBE_MINUTES", "5, 10")
    assert [availability.wait_after(n) for n in range(4)] == [5, 10, 10, 10]


# ---------------------------------------------------------------- long jobs: no limit, what they do now, Stop


def test_a_run_with_no_time_limit_is_ended_with_everything_it_started_when_the_owner_stops_it():
    import sys
    import time
    env = {**__import__("os").environ, "NG_NEXT_SUTRADHAR_JOB": "job-long-1"}
    out = {}
    code = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); time.sleep(60)"
    t = threading.Thread(target=lambda: out.setdefault("r", adapters.run_process([sys.executable, "-c", code], "", ".", env, 0)))
    started = time.time()
    t.start()
    for _ in range(100):
        if "job-long-1" in adapters.RUNNING:
            break
        time.sleep(0.05)
    assert adapters.stop_job("job-long-1") is True
    t.join(20)
    assert not t.is_alive() and time.time() - started < 20          # not the 60 seconds it asked for: no limit, but stopped
    code_, _, err = out["r"]
    assert code_ == -15 and "stopped by the owner" in err
    assert "job-long-1" not in adapters.RUNNING and adapters.stop_job("job-long-1") is False


def test_what_a_claude_run_is_doing_now_is_read_from_the_end_of_its_session_file(tmp_path):
    import json
    f = tmp_path / "s.jsonl"
    rows = [{"type": "user", "message": {"content": "go"}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "Running the tests now."}]}},
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash",
                                                           "input": {"command": "pytest -q tests", "description": "Run the suite"}}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "content": "..."}]}}]
    f.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n", encoding="utf-8")
    assert adapters.last_step(f) == "Bash: Run the suite"
    # a command, an address or a prompt is never sent: it can hold a token
    bare = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash",
                                                          "input": {"command": "curl -H 'Authorization: Bearer abc' x"}}]}}
    f.write_text(json.dumps(bare) + "\n", encoding="utf-8")
    assert adapters.last_step(f) == "Bash"
    f.write_text(json.dumps(rows[1]) + "\n", encoding="utf-8")
    assert adapters.last_step(f) == "Running the tests now."
    assert adapters.last_step(tmp_path / "none.jsonl") == ""
    assert adapters.claude_transcript(str(tmp_path), "abc").name == "abc.jsonl"


def test_the_heartbeat_carries_the_step_and_a_stop_from_the_owner_ends_the_job(monkeypatch):
    monkeypatch.setattr(runner, "BEAT_SECONDS", 0.01)
    sent, stopped = [], []
    monkeypatch.setattr(adapters, "stop_job", lambda jid: stopped.append(jid) or True)

    class Api:
        def call(self, method, path, data=None, timeout=30):
            sent.append(data)
            return {"ok": True, "attempts": 1, **({"stop": True} if len(sent) >= 2 else {})}
    done = runner.keep_claim(Api(), "job-9", lambda: "Bash: Run the suite")
    for _ in range(300):
        if stopped:
            break
        threading.Event().wait(0.01)
    done.set()
    assert stopped == ["job-9"] and any((d or {}).get("step") == "Bash: Run the suite" for d in sent)


def test_no_time_limit_is_a_setting_typed_in_words():
    assert settings.parse("job_timeout_seconds", "none") == 0 and settings.parse("long_job_minutes", "never") == 0
    assert settings.parse("long_job_minutes", "90") == 90
    with pytest.raises(ValueError):
        settings.parse("job_timeout_seconds", "forever")


def test_stop_before_a_process_starts_means_none_starts_and_the_step_needs_the_owners_answer(monkeypatch, tmp_path):
    import sys
    adapters.STOP_BEFORE.pop("job-early", None)
    assert adapters.stop_job("job-early") is False                     # nothing ran yet (the check's own test, say)
    code, _, err = adapters.run_process([sys.executable, "-c", "print(1)"], "", ".", {"NG_NEXT_SUTRADHAR_JOB": "job-early"}, 0)
    assert code == -15 and "stopped by the owner" in err
    adapters.STOP_BEFORE.pop("job-early", None)
    # still_mine says no when the owner pressed Stop, and nothing of the job starts after that
    sent = []

    class Api:
        def call(self, method, path, data=None, timeout=30):
            sent.append((path, data))
            return {"ok": True, "attempts": 1, "stop": True}
    assert runner.still_mine(Api(), {"id": "job-late", "attempts": 1}) is False and "job-late" in adapters.STOP_BEFORE
    # and it is ended now, not left claimed until the sweep finds it silent
    assert ("/api/jobs/job-late/finish", {"state": "failed", "result": {"error": "stopped by the owner"}}) in sent
    adapters.STOP_BEFORE.pop("job-late", None)



def test_a_network_failure_in_the_tools_own_words_shows_nothing_about_the_tool(installed, monkeypatch):
    seen = []
    net = adapters.Result(False, "", 1, said="API Error: Connection error. (ECONNRESET)")
    monkeypatch.setitem(adapters.ADAPTERS, "claude", fake_run(net, seen))
    assert runner.probe_once("claude")["outcome"] == "unsure"


def test_the_catalog_report_is_made_once_per_interval_and_a_change_once(tmp_path, monkeypatch, capsys):
    """Found in review: a check that changed nothing left the catalog due every day after the interval,
    and a model retiring within 30 days made it due every day."""
    import datetime as dt
    from sutradhar_agent import modelwatch
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_STATE_DIR", str(tmp_path / "state"))
    r = {"versions": {}, "new": {}, "gone": {}, "sources": {}, "catalog_age_days": 30,
         "retiring": [{"cli": "codex", "model": "old", "retires": "2026-12-23", "replaced_by": ""}]}
    monkeypatch.setattr(modelwatch, "report", lambda: r)
    day = dt.date(2026, 12, 13)
    assert modelwatch.due(r, day)
    modelwatch.reported(r, day)
    assert not modelwatch.due(r, day + dt.timedelta(days=1))         # reported yesterday, nothing new: not again
    assert not modelwatch.due(r, day + dt.timedelta(days=6))
    assert modelwatch.due(r, day + dt.timedelta(days=7))             # the interval, from the last report
    r2 = {**r, "new": {"codex": ["gpt-7"]}}
    assert modelwatch.due(r2, day + dt.timedelta(days=1))            # a change not reported before: at once
    capsys.readouterr()
    later = day + dt.timedelta(days=8)
    monkeypatch.setattr(modelwatch, "due", lambda rep, today=None, _due=modelwatch.due: _due(rep, later))
    monkeypatch.setattr(modelwatch, "reported", lambda rep, today=None, _rep=modelwatch.reported: _rep(rep, later))
    modelwatch.main(["--if-due"])
    assert "Model watch" in capsys.readouterr().out                     # due: it printed, so the model starts
    modelwatch.main(["--if-due"])
    assert capsys.readouterr().out == ""                                # another job the same day: reported, nothing new
    # a retry of the same job (held for a limit, put back) prints again: no model has read the report yet
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_JOB", "job-1")
    modelwatch.reported(r)
    modelwatch.main(["--if-due"])
    assert "Model watch" in capsys.readouterr().out
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_JOB", "job-2")
    modelwatch.main(["--if-due"])
    assert capsys.readouterr().out == ""


@pytest.mark.skipif(os.name != "posix", reason="process groups; on Windows taskkill /T ends the tree")
def test_a_stopped_run_takes_the_command_it_was_running_with_it(tmp_path):
    """Found with a real agent (1.1.4): claude starts each command in a session of its own, so ending the run's group left
    the command running to its end. Its time limit and his Stop end both."""
    import sys
    import threading
    import time
    from sutradhar_agent import adapters
    cmd = "for i in $(seq 40); do echo x >> {f}; sleep 0.1; done"
    cli = ("import subprocess, sys, time; subprocess.Popen(['sh', '-c', sys.argv[1]], start_new_session=True); "
           "time.sleep(30)")
    env = dict(os.environ)
    size = lambda f: len(f.read_text().split()) if f.is_file() else 0

    late = tmp_path / "late"
    code, _, err = adapters.run_process([sys.executable, "-c", cli, cmd.format(f=late)], "", str(tmp_path), env, 1)
    n = size(late)
    time.sleep(0.6)
    assert code == -9 and "stopped after 1 seconds" in err and 0 < size(late) == n < 40, (n, size(late))

    his = tmp_path / "his"
    got = []
    t = threading.Thread(target=lambda: got.append(adapters.run_process(
        [sys.executable, "-c", cli, cmd.format(f=his)], "", str(tmp_path), {**env, "NG_NEXT_SUTRADHAR_JOB": "job-tree"}, 60)))
    t.start()
    for _ in range(50):
        if size(his):
            break
        time.sleep(0.1)
    assert adapters.stop_job("job-tree")
    t.join(10)
    n = size(his)
    time.sleep(0.6)
    assert got and got[0][0] == -15 and 0 < size(his) == n < 40, (got, n, size(his))
