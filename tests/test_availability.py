# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Whether a tool can run now is found by code: a runner's test call, read from the tool's own report."""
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
