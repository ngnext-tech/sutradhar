# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The Tools page (docs/TOOLS.md): what each tool says of itself, and the owner's presses, with stand-ins that behave as
the real programs did when tried on 2026-12-17 (made-up accounts, codes and figures)."""
import json
import os
import re
import stat
import sys
import threading
import time
from zoneinfo import ZoneInfo

import pytest

from sutradhar_agent import adapters, gate, settings, tools
from sutradhar_agent.client import ApiError
from sutradhar_console import toolpage
from test_console import Via, owner_signs_in, signed, site  # noqa: F401

NOW = 1797500000.0          # 17 Dec 2026, 09:33 UTC
posix = pytest.mark.skipif(os.name != "posix", reason="the stand-ins are scripts")

CLAUDE = '''import json, os, sys, time
home = os.environ["FAKE"]; a = sys.argv[1:]
open(home + "/argv", "a").write(json.dumps(a) + "\\n")
key = [k for k in os.environ if k.startswith(("ANTHROPIC_", "OPENAI_"))]
if a == ["--version"]: print(open(home + "/v").read().strip(), "(Claude Code)")
elif key: sys.exit("an API key reached the tool")
elif a == ["auth", "status"]:
    on = os.path.exists(home + "/in")
    print(json.dumps({"loggedIn": on, "email": open(home + "/in").read() if on else None, "planTier": "max_20x" if on else None,
                      "loginExpiresAt": "2026-12-22T22:53:02.751Z" if on else None})); sys.exit(0 if on else 1)
elif a[:2] == ["-p", "/usage"]:
    print(json.dumps([{"type": "result", "local_command": "usage", "result": "You are using your subscription\\n\\nCurrent session: 7% used \\u00b7 resets 4:30pm (Asia/Kolkata)\\n"
      "Current week (all models): 32% used \\u00b7 day 5 of 7 \\u00b7 resets Dec 19, 10:30pm (Asia/Kolkata)\\nCurrent week (Fable): 23% used \\u00b7 resets Dec 19, 10:30pm (Asia/Kolkata)\\nLast 24h: 12% of it"}]))
elif a[:2] == ["auth", "login"]:
    sys.stdout.write("Opening browser to sign in\\nIf the browser didn't open, visit:\\n"); sys.stdout.flush(); time.sleep(0.4)
    sys.stdout.write("https://claude.ai/oauth/auth"); sys.stdout.flush(); time.sleep(0.5)
    print("orize?x=1"); sys.stdout.write("Paste code here if prompted > "); sys.stdout.flush()
    code = sys.stdin.readline().strip()
    if code != "good#code": print("Couldn't log in: That code wasn't accepted (" + code + ")."); sys.exit(1)
    open(home + "/in", "w").write("new@example.org"); print("Login successful")
elif a == ["update"]:
    time.sleep(0.2); open(home + "/v", "w").write("2.2.0"); print("updated")
elif a[0] == "install": open(home + "/v", "w").write(a[1])
'''
CODEX = '''import json, os, sys, time
home = os.environ["FAKE"]
if sys.argv[1:] == ["--version"]: print("codex-cli 0.178.0"); sys.exit()
assert sys.argv[1:] == ["app-server"]
say = lambda d: (sys.stdout.write(json.dumps(d) + "\\n"), sys.stdout.flush())
for line in sys.stdin:
    d = json.loads(line); m, i = d.get("method"), d.get("id")
    if m == "initialize": say({"id": i, "result": {}}); say({"method": "remoteControl/status/changed", "params": {}})
    if m == "account/read": say({"id": i, "result": {"account": {"type": "chatgpt", "email": "me@example.org", "planType": "team", "workspaceName": "Lab"} if os.path.exists(home + "/cx") else None}})
    if m == "account/rateLimits/read":
        if os.path.exists(home + "/401"): say({"id": i, "error": {"message": "unexpected status 401 Unauthorized"}})
        else: say({"id": i, "result": {"rateLimits": {"primary": {"usedPercent": 0, "windowDurationMins": 300, "resetsAt": 1797525365}, "secondary": {"usedPercent": 45, "windowDurationMins": 10080, "resetsAt": 1797655229}}}})
    if m == "account/login/start":
        assert d["params"] == {"type": "chatgptDeviceCode"}
        say({"id": i, "result": {"loginId": "l1", "verificationUrl": "https://auth.openai.com/codex/device", "userCode": "AB12-CD34E"}})
        for _ in range(100):
            if os.path.exists(home + "/entered"): open(home + "/cx", "w").close(); say({"method": "account/login/completed", "params": {"loginId": "l1", "success": True}}); break
            if os.path.exists(home + "/leave"): break
            time.sleep(0.05)
    if m == "account/login/cancel": open(home + "/cancelled", "w").close(); say({"id": i, "result": {"status": "canceled"}})
'''
GROK = '''import json, os, sys, time
home = os.environ["FAKE"]; a = sys.argv[1:]
if a == ["--version"]: print("grok 1.0.112 (87734434fd21)")
elif a == ["models"]: print("You are logged in with grok.com." if os.path.exists(home + "/gk") else "You are not authenticated.")
elif a == ["update", "--check", "--json"]: print(json.dumps({"currentVersion": "1.0.112", "latestVersion": "1.0.113"}))
elif a == ["login", "--device-auth"]:
    print("\\nTo sign in, open this URL in your browser:\\n\\n  https://accounts.x.ai/oauth2/device?user_code=2KSG-YGXT\\n\\nConfirm this code in your browser:\\n\\n  2KSG-YGXT\\n\\n\\x1b[90mOnly continue with a code you requested.\\x1b[0m", flush=True)
    while not os.path.exists(home + "/entered"): time.sleep(0.05)
    open(home + "/gk", "w").close()
'''


@pytest.fixture()
def fakes(tmp_path, monkeypatch):
    """The three programs, signed out, in a folder of their own that stands first on the path."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for name, body in (("claude", CLAUDE), ("codex", CODEX), ("grok", GROK)):
        (tmp_path / f"{name}.py").write_text(body, encoding="utf-8")
        f = bin_ / name
        f.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{tmp_path}/{name}.py" "$@"\n', encoding="utf-8")
        f.chmod(f.stat().st_mode | stat.S_IXUSR)
    (tmp_path / "v").write_text("2.1.346", encoding="utf-8")
    monkeypatch.setenv("FAKE", str(tmp_path))
    monkeypatch.setenv("PATH", f"{bin_}:{os.environ['PATH']}")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-reach-a-tool")
    real = tools.newest
    monkeypatch.setattr(tools, "newest", lambda cli, exe: real(cli, exe) if cli == "grok" else {"claude": "2.2.0", "codex": "0.178.0"}[cli])
    return tmp_path


# ---------------------------------------------------------------- what the tools say

@posix
def test_each_tool_is_asked_in_its_own_way_and_says_account_end_usage_and_version(fakes):
    assert tools.look("claude") == {"cli": "claude", "installed": True, "version": "2.1.346", "newest": "2.2.0", "behind": True,
                                    "signed_in": False, "account": "", "plan": "", "ends_at": None}
    (fakes / "in").write_text("me@example.org")
    r = tools.look("claude")
    assert (r["signed_in"], r["account"], r["plan"], r["ends_at"]) == (True, "me@example.org", "max_20x", 1797979982)
    assert [(w["window"], w["model"], w["pct"]) for w in r["windows"]] == [("5-hour", "", 7), ("weekly", "", 32), ("weekly", "Fable", 23)]
    assert r["windows"][1]["resets"] == "Dec 19, 10:30pm (Asia/Kolkata)"
    argv = [json.loads(x) for x in (fakes / "argv").read_text().splitlines()]
    assert all("--no-session-persistence" in a for a in argv if a[0] == "-p")
    assert tools.look("codex")["signed_in"] is False
    (fakes / "cx").touch()
    r = tools.look("codex")
    assert (r["account"], r["plan"], r["workspace"], r["behind"]) == ("me@example.org", "team", "Lab", False)
    assert r["windows"] == [{"window": "5-hour", "model": "", "pct": 0.0, "resets_at": 1797525365},
                            {"window": "weekly", "model": "", "pct": 45.0, "resets_at": 1797655229}]
    (fakes / "401").touch()         # a sign-in on file that its maker no longer takes is a sign-in that has ended
    assert tools.look("codex")["signed_in"] is False
    assert tools.look("grok")["signed_in"] is False
    (fakes / "gk").touch()
    r = tools.look("grok")
    assert r["signed_in"] is True and r["behind"] and r["newest"] == "1.0.113" and "its own window" in r["usage_note"]


@posix
def test_a_tool_that_is_missing_or_speaks_another_way_hides_nothing_else(fakes, monkeypatch):
    (fakes / "bin" / "grok").write_text("#!/bin/sh\necho 'a new screen'\n")
    r = tools.look("grok")
    assert r["installed"] and r["signed_in"] is None and r["problem"]
    (fakes / "claude.py").write_text("import sys\nprint('2.1.0' if sys.argv[1] == '--version' else 'unknown command')")
    assert tools.look("claude")["signed_in"] is None
    (fakes / "codex.py").write_text("import sys\nprint('0.1.2') if sys.argv[1] == '--version' else sys.exit(3)")
    assert tools.look("codex")["signed_in"] is None
    monkeypatch.setattr(adapters, "find", lambda c: (_ for _ in ()).throw(FileNotFoundError("no")))
    assert tools.look("grok") == {"cli": "grok", "installed": False}


def test_only_a_makers_own_page_is_a_sign_in_page():
    for good in ("https://claude.ai/oauth/authorize?x=1", "https://auth.openai.com/codex/device", "https://accounts.x.ai/oauth2/device?user_code=A"):
        assert tools.makers_page(good) == good
    for bad in ("http://claude.ai/x", "https://claude.ai.evil.example/x", "https://evilclaude.ai/x", "https://claude.ai@evil.example/", "https://claude.ai:8443/x",
                "javascript:alert(1)", "https://claude.ai/\"onclick=x", "", "https://[bad"):
        assert tools.makers_page(bad) == "", bad
    assert tools.wait_for_code("  abc#def \n") == "abc#def"
    assert [tools.wait_for_code(x) for x in ("", "a", "two words", "a\nb", "x" * 2001)] == [""] * 5


# ---------------------------------------------------------------- sign in and update

class Shown:
    def __init__(self, code="", stop=False):
        self.said, self.code, self.stop = [], code, stop

    def say(self, **d):
        self.said.append(d)


@posix
def test_claude_takes_the_code_he_pastes_and_a_wrong_one_is_said_without_it(fakes):
    s = Shown("good#code")
    tools.sign_in("claude", s.say, lambda: s.code, lambda: False)
    assert s.said == [{"url": "https://claude.ai/oauth/authorize?x=1", "code": "", "paste": True}]      # whole, though it came in pieces
    assert tools.look("claude")["account"] == "new@example.org"
    with pytest.raises(tools.Ended) as e:
        tools.sign_in("claude", s.say, lambda: "wrong#secret", lambda: False)
    assert "wasn't accepted" in str(e.value) and "wrong#secret" not in str(e.value)


@posix
def test_a_page_that_is_not_the_makers_ends_the_sign_in(fakes):
    (fakes / "grok.py").write_text("print('open\\n https://x.ai.evil.example/d\\n\\n  2KSG-YGXT\\n', flush=True)\nimport time; time.sleep(30)")
    s, t = Shown(), time.time()
    with pytest.raises(tools.Ended, match="not one of its maker's pages"):
        tools.sign_in("grok", s.say, lambda: "", lambda: False)
    assert not s.said and time.time() - t < 15


@posix
def test_codex_and_grok_show_a_code_and_finish_by_themselves(fakes):
    for cli, url, code, mark in (("codex", "https://auth.openai.com/codex/device", "AB12-CD34E", "cx"),
                                 ("grok", "https://accounts.x.ai/oauth2/device?user_code=2KSG-YGXT", "2KSG-YGXT", "gk")):
        s = Shown()

        def say(**d):
            s.say(**d)
            (fakes / "entered").touch()
        tools.sign_in(cli, say, lambda: "", lambda: False)
        assert s.said == [{"url": url, "code": code, "paste": False}] and (fakes / mark).exists()
        (fakes / "entered").unlink()


@posix
def test_stopping_a_sign_in_ends_the_program(fakes):
    for cli in tools.CLIS:
        s = Shown()

        def say(**d):
            s.say(**d)
            s.stop = True
            (fakes / "leave").touch()
        with pytest.raises(tools.Ended) as e:
            tools.sign_in(cli, say, lambda: "", lambda: s.stop)
        assert str(e.value) == "" and len(s.said) == 1
    assert (fakes / "cancelled").exists()


@posix
def test_an_update_waits_for_the_work_and_the_work_for_the_update(fakes, tmp_path):
    said, order, go = [], [], threading.Event()

    def run(cli):
        return adapters.run_process([str(fakes / "bin" / cli), "--version"], "", str(tmp_path), adapters.child_env({}), 30)[1]

    def say(**d):
        said.append(d)
        if d.get("state") == "waiting":
            go.set()
    with adapters.using("claude"):
        t = threading.Thread(target=lambda: order.append(tools.update("claude", say=say, prove=lambda c: "")["after"]))
        t.start()
        assert go.wait(10) and said == [{"state": "waiting", "jobs": 1}]
    t.join(20)
    assert order == ["2.2.0"] and [d["state"] for d in said] == ["waiting", "working", "testing"]
    with adapters.kept_free("claude") as free:          # while it is being changed, a run of it waits; another tool's does not
        t = threading.Thread(target=run, args=("claude",))
        t.start()
        t.join(0.6)
        assert free and t.is_alive()
        assert "1.0.112" in run("grok")
    t.join(10)
    assert not t.is_alive() and adapters.USING["claude"] == 0
    with adapters.using("claude"):
        assert tools.update("claude", over=lambda: True)["ok"] is False        # stopped while it waited: nothing is changed


@posix
def test_an_update_tests_the_check_and_can_be_put_back(fakes):
    got = tools.update("claude", prove=lambda c: "the check was not called")
    assert got["ok"] and got["proven"] is False and (got["before"], got["after"]) == ("2.1.346", "2.2.0")
    assert tools.update("claude", "2.1.346", prove=lambda c: "")["proven"] is True and (fakes / "v").read_text() == "2.1.346"
    limit = adapters.limit_reason("claude", "2.2.0", "You've hit your limit", 30)
    assert tools.update("claude", prove=lambda c: limit)["proven"] is None          # it could not be tested: not a fault
    with pytest.raises(ValueError):
        tools.update("claude", "2.1.346; rm -rf /")
    assert tools.update_argv("codex", "/opt/codex", "0.1.2") is None


def test_the_tool_a_command_line_starts():
    for argv, cli in ((["/home/x/.local/bin/claude", "-p"], "claude"), ([r"C:\Programs\Codex\bin\codex.exe"], "codex"), (["grok.cmd"], "grok"),
                      (["/usr/bin/git"], ""), ([], ""), (["/x/claude-notes"], "")):
        assert adapters.tool_of(argv) == cli


# ---------------------------------------------------------------- the console's record

class Clock:
    t = NOW

    def __call__(self):
        return self.t


@pytest.fixture()
def desk(tmp_path):
    return toolpage.Desk(tmp_path / "seen.json", Clock())


def test_a_tools_own_words_for_a_reset_are_read_as_a_time():
    import datetime as dt
    at = lambda words: toolpage.reset_time(words, NOW, ZoneInfo)
    here = lambda *a: int(dt.datetime(*a, tzinfo=ZoneInfo("Asia/Kolkata")).timestamp())
    assert at("Dec 19, 10:30pm (Asia/Kolkata)") == here(2026, 12, 19, 22, 30)
    assert at("4:30pm (Asia/Kolkata)") == here(2026, 12, 17, 16, 30) and at("2pm (Asia/Kolkata)") == here(2026, 12, 18, 14)
    assert at("Jan 2, 9am (Asia/Kolkata)") == here(2027, 1, 2, 9)            # the year it means
    assert [at(x) for x in ("", "soon", "Dec 45, 1pm", "4pm (Nowhere/Land)")] == [0] * 4


def test_a_press_is_handed_out_once_and_what_it_shows_is_never_written_down(desk, tmp_path):
    a = desk.press("runner-t", "claude", "signin")
    assert desk.press("runner-t", "claude", "signin") is a          # a second press is the first one
    assert desk.take("runner-x") == [] and [x["id"] for x in desk.take("runner-t")] == [a["id"]] and desk.take("runner-t") == []
    assert desk.said("runner-x", {"id": a["id"], "state": "done"}) is None          # another machine's runner speaks for nothing here
    desk.said("runner-t", {"id": a["id"], "state": "yours", "url": "https://claude.ai/o?x=1", "paste": True})
    assert desk.paste(a["id"], "two words") and desk.paste(a["id"], "the#code") == ""
    assert desk.asked("runner-t", a["id"]) == {"stop": False, "code": "the#code"}
    assert desk.asked("runner-t", a["id"]) == {"stop": False}       # given once, then forgotten
    desk.saw("runner-t", {"cli": "claude", "installed": True, "signed_in": True}, ZoneInfo)
    assert "the#code" not in (tmp_path / "seen.json").read_text() and "claude.ai" not in (tmp_path / "seen.json").read_text()
    if os.name == "posix":
        assert stat.S_IMODE((tmp_path / "seen.json").stat().st_mode) == 0o600
    desk.said("runner-t", {"id": a["id"], "state": "done"})
    assert a["url"] == a["code"] == a["given"] == "" and desk.paste(a["id"], "the#code")
    b = desk.press("runner-t", "codex", "signin")
    desk.take("runner-t")
    desk.said("runner-t", {"id": b["id"], "state": "yours", "url": "https://evil.example/x", "code": "AB12-CD34"})
    assert b["state"] == "failed" and not b["url"]                  # only a maker's own page reaches his


def test_a_press_nobody_answers_ends_by_itself(desk):
    a = desk.press("runner-t", "grok", "signin")
    desk.clock.t += toolpage.ASKED_FOR + 1
    assert desk.of("runner-t", "grok")["state"] == "failed" and "asleep" in a["words"]
    b = desk.press("runner-t", "grok", "update")
    desk.take("runner-t")
    desk.said("runner-t", {"id": b["id"], "state": "working"})
    desk.clock.t += 600                                             # an update says nothing while it runs
    assert desk.of("runner-t", "grok")["state"] == "working"
    desk.stop(b["id"])
    assert not b["stop"]                                            # nor is it cut short
    desk.clock.t += 200
    assert desk.of("runner-t", "grok")["state"] == "failed"
    desk.clock.t += toolpage.SHOWN_FOR + 1
    assert desk.of("runner-t", "grok") is None


def test_he_is_told_of_a_sign_in_once_before_it_ends_and_once_when_it_has(desk, tmp_path):
    row = {"cli": "claude", "installed": True, "signed_in": True, "ends_at": int(NOW + 5 * 86400)}
    desk.saw("runner-t", row, ZoneInfo)
    desk.saw("runner-t", {"cli": "grok", "installed": True, "signed_in": False}, ZoneInfo)      # never signed in to: nothing has ended
    assert desk.to_tell(3) == []
    desk.clock.t += 3 * 86400
    assert [(e["cli"], e["out"]) for e in desk.to_tell(3)] == [("claude", False)] and desk.to_tell(3) == []
    again = toolpage.Desk(tmp_path / "seen.json", desk.clock)
    assert again.to_tell(3) == [] and again.ending(0) == []         # a restart does not tell it again; 0 days: never before
    desk.clock.t += 3 * 86400
    assert [e["out"] for e in desk.to_tell(3)] == [True] and desk.to_tell(3) == []
    desk.saw("runner-t", {**row, "ends_at": int(NOW + 90 * 86400)}, ZoneInfo)
    assert desk.ending(3) == [] and desk.to_tell(3) == []
    desk.saw("runner-t", {"cli": "claude", "installed": True, "signed_in": None, "problem": "it did not answer"}, ZoneInfo)
    assert desk.rows["runner-t"]["claude"]["signed_in"] is True     # one look that failed signs nobody out


def test_a_machine_looks_when_asked_and_every_few_hours(desk):
    assert desk.look_due("runner-t", 6) == list(tools.CLIS) and desk.look_due("runner-t", 6) == []
    for c in tools.CLIS:
        desk.saw("runner-t", {"cli": c, "installed": True}, ZoneInfo)
    desk.clock.t += 3600
    assert desk.look_due("runner-t", 6) == [] and desk.want_look("runner-t", 7200) is False
    assert desk.want_look("runner-t", 600) and desk.looking("runner-t") and desk.look_due("runner-t", 6) == list(tools.CLIS)
    desk.clock.t += 7 * 3600
    assert desk.look_due("runner-t", 0) == [] and desk.look_due("runner-t", 6) == list(tools.CLIS)


# ---------------------------------------------------------------- the page, the runner and the console together

@pytest.fixture()
def bench(site, monkeypatch, tmp_path):  # noqa: F811
    client, console, remote, _ = site
    owner_signs_in(site)
    monkeypatch.setattr(console, "DESK", toolpage.Desk(tmp_path / "seen.json"))
    monkeypatch.setitem(console.SEEN, "runner-t", time.time())
    rung = []
    monkeypatch.setattr(console.S.push, "notify", lambda *a, **k: rung.append((a, k)))
    yield client, console, Via(client, remote["runner-t"]), remote, rung


@posix
def test_he_signs_in_from_the_page(bench, fakes, capsys):
    client, console, api, remote, rung = bench
    (fakes / "in").write_text("new@example.org")
    api.call("POST", "/api/tools/look", {"row": tools.look("claude")})
    (fakes / "in").unlink()
    api.call("POST", "/api/tools/look", {"row": tools.look("claude")})
    assert "Signed out" in client.get("/tools").text
    log = []
    client.post("/tools/press", data={"runner": "runner-t", "cli": "claude", "what": "signin"})
    want = api.call("POST", "/api/tools/wanted", {})["asks"][0]
    t = threading.Thread(target=tools.one, args=(api, want, log.append), daemon=True)
    t.start()
    for _ in range(80):
        part = client.get("/tools/part").text
        if "Paste the code" in part:
            break
        time.sleep(0.1)
    assert 'href="https://claude.ai/oauth/authorize?x=1"' in part and 'data-moving="1"' in part
    assert "problem=code" in client.post("/tools/code", data={"id": want["id"], "code": "not one"}).headers["location"]
    client.post("/tools/code", data={"id": want["id"], "code": "good#code"})
    assert "Checking the code" in client.get("/tools/part").text
    t.join(20)
    part = client.get("/tools/part").text
    assert "You are signed in as new@example.org" in part and "32%" in part and "Max 20x" in part and "Signed out" not in part
    (a, _), = [(a, k) for a, k in rung if a[0] == "Claude is signed in on t"]       # (the sweep may have told that it was out)
    assert "new@example.org" in a[1]
    said = "\n".join(log) + capsys.readouterr().out
    assert "good#code" not in said and "oauth" not in said and "example.org" not in said
    with console.S.pool.connection() as c:          # nor in the database
        for t in [r["t"] for r in c.execute("select table_name as t from information_schema.tables where table_schema = 'sutradhar' and table_type = 'BASE TABLE'").fetchall()]:
            assert not c.execute(f"select 1 as n from {t} x where x::text like '%%good#code%%' limit 1").fetchone(), t


@posix
def test_another_account_is_said_loudly(bench, fakes):
    client, console, api, _, rung = bench
    (fakes / "in").write_text("old@example.org")
    api.call("POST", "/api/tools/look", {"row": tools.look("claude")})
    client.post("/tools/press", data={"runner": "runner-t", "cli": "claude", "what": "signin"})
    want = api.call("POST", "/api/tools/wanted", {})["asks"][0]
    api.call("POST", "/api/tools/said", {"id": want["id"], "state": "done", "row": {**tools.look("claude"), "account": "someone@example.com"}})
    (a, k), = rung
    assert "to another account" in a[0] and "old@example.org" in a[1] and k["urgent"]
    assert "Before, it was old@example.org" in client.get("/tools/part").text


def test_the_page_shows_a_subscription_once_and_warns_before_it_ends(bench, monkeypatch):
    client, console, api, remote, rung = bench
    soon = int(time.time() + 86400)
    row = {"cli": "claude", "installed": True, "signed_in": True, "account": "me@example.org", "plan": "max_20x", "ends_at": soon, "version": "2.1.346",
           "newest": "2.1.351", "behind": True, "windows": [{"window": "weekly", "model": "", "pct": 32.4, "resets_at": soon}, {"window": "weekly", "model": "Fable", "pct": 95, "resets_at": soon}]}
    api.call("POST", "/api/tools/look", {"row": row})
    console.DESK.saw("runner-lab", row, ZoneInfo)
    monkeypatch.setattr(console, "runner_names", lambda: ["runner-t", "runner-lab"])
    page = client.get("/tools").text
    assert page.count("<span>This week, all models</span>") == 1 and page.count("me@example.org") == 1
    assert "Used on lab and t" in page and "Update to 2.1.351" in page and "Sign in and update when it is on" in page
    other = client.get("/rules").text
    assert "sign-in on t ends" in other and 'href="/tools#t-claude"' in other and 'href="/tools"' in other
    assert "95%" in other                       # his menu: the fullest window, as the tool itself said
    console.tell_sign_ins()
    console.tell_sign_ins()
    assert len(rung) == 2 and {a[2] for a, _ in rung} == {"/tools"}
    got = api.call("GET", "/api/tools")["seen"]
    assert got[0]["windows"][0]["pct"] == 32 and "example.org" not in json.dumps(got)            # the account's name is his page's


def test_a_figure_of_an_account_signed_out_since_gives_way_to_the_tools_own(bench, monkeypatch):
    client, console, api, _, _ = bench
    monkeypatch.setattr(console, "WINDOWS", {})
    soon = int(time.time() + 86400)
    for cli, model in (("codex", "gpt-6"), ("claude", "Fable")):
        api.call("POST", "/api/limits/windows", {"cli": cli, "model": model, "windows": [{"window": "weekly", "used": 0.95, "resets_at": soon}]})
    assert "codex gpt-6 is at 95%" in client.get("/waiting").text
    api.call("POST", "/api/tools/look", {"row": {"cli": "codex", "installed": True, "signed_in": True, "windows": [{"window": "weekly", "pct": 45, "resets_at": soon + 9000}]}})
    page = client.get("/waiting").text
    assert "codex gpt-6 is at" not in page and "claude Fable is at 95%" in page      # another tool's figure is left alone
    with console.S.pool.connection() as c:
        kept = console.availability.all_windows(c)
    assert kept[("runner-t", "codex", "gpt-6", "weekly")]["used"] == 0.45            # after a restart too


def test_who_may_press_and_what(bench):
    client, console, api, remote, _ = bench
    api.call("POST", "/api/tools/look", {"row": {"cli": "codex", "installed": True, "signed_in": True}})
    press = lambda **d: client.post("/tools/press", data={"runner": "runner-t", "cli": "codex", "what": "update", **d}).status_code
    assert press(what="shell") == 400 and press(cli="bash") == 400 and press(runner="runner-zz") == 400 and press(version="0.1.2") == 400
    assert client.post("/tools/press", data={"runner": "runner-t", "cli": "codex", "what": "update"}, headers={"origin": "https://evil.example"}).status_code == 403
    helper = Via(client, remote["helper"])
    for path in ("wanted", "look", "ask", "said"):      # an agent is no runner
        with pytest.raises(ApiError):
            helper.call("POST", f"/api/tools/{path}", {})
    with pytest.raises(ApiError):
        api.call("POST", "/api/tools/look", {"row": {"cli": "bash"}})
    client.post("/logout")
    for path in ("press", "code", "stop", "look"):
        assert client.post(f"/tools/{path}", data={"runner": "runner-t", "cli": "codex", "what": "update", "id": "x"}).status_code in (303, 401, 403)
    assert not console.DESK.asks
    client.post("/login", data={"password": "a long password"})


def test_a_version_that_fails_the_test_can_be_put_back_from_the_page(bench):
    client, console, api, _, _ = bench
    row = {"cli": "claude", "installed": True, "signed_in": True, "version": "2.2.0"}
    api.call("POST", "/api/tools/look", {"row": row})
    client.post("/tools/press", data={"runner": "runner-t", "cli": "claude", "what": "update"})
    want = api.call("POST", "/api/tools/wanted", {})["asks"][0]
    api.call("POST", "/api/tools/said", {"id": want["id"], "state": "waiting", "jobs": 2})
    assert "2 pieces of work are using it" in client.get("/tools/part").text
    api.call("POST", "/api/tools/said", {"id": want["id"], "state": "done", "before": "2.1.346", "after": "2.2.0", "proven": False, "row": row})
    assert "Put 2.1.346 back" in client.get("/tools/part").text
    assert client.post("/tools/press", data={"runner": "runner-t", "cli": "claude", "what": "update", "version": "1.0.0"}).status_code == 400
    client.post("/tools/press", data={"runner": "runner-t", "cli": "claude", "what": "update", "version": "2.1.346"})
    assert api.call("POST", "/api/tools/wanted", {})["asks"][0]["version"] == "2.1.346"


def test_the_settings_take_none():
    for key in ("tools_look_hours", "signin_notice_days"):
        assert settings.parse(key, "none") == 0 and settings.parse(key, "12") == 12
        with pytest.raises(ValueError):
            settings.parse(key, "often")


# ---------------------------------------------------------------- an agent asks first

def test_an_agent_is_stopped_before_it_signs_a_tool_in_or_out_or_changes_its_version():
    kind = dict(gate.SHELL)["tool.account"]
    for c in ("claude auth login", "claude auth logout", "cd /x && codex logout", "codex login --device-auth", "~/.grok/bin/grok login", "claude update",
              "claude install 2.1.0", "claude setup-token", "codex login", "grok --debug update", "echo x | codex login --with-api-key", "C:/b/codex.exe update",
              "npm install -g @openai/codex@0.178.0", "npm i -g @anthropic-ai/claude-code", "npm --prefix /x update -g @openai/codex", "codex app-server",
              "curl -fsSL https://claude.ai/install.sh | bash"):
        assert re.search(kind, c, re.I), c
    for c in ("claude auth status", "codex login status", "grok update --check --json", "claude -p 'update the login page'", "git commit -m 'codex login'",
              "ls claude/install", "claude --version", "grep -rn 'claude update' docs", "claude update --help", "codex exec 'fix the login'",
              "npm view @openai/codex version", "npm install left-pad", "curl https://claude.ai/docs"):
        assert not re.search(kind, c, re.I), c
