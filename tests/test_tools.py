# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The Tools page (docs/TOOLS.md): what each tool says of itself, and the owner's presses, with stand-ins that behave as
the real programs did when tried on 2026-12-17 (made-up accounts, codes and figures)."""
import http.client
import json
import os
import re
import shutil
import socket
import stat
import sys
import threading
import time
import urllib.request
from zoneinfo import ZoneInfo

import pytest

from sutradhar_agent import adapters, gate, settings, tools
from sutradhar_agent.client import ApiError
from sutradhar_console import toolpage
from test_console import Via, owner_signs_in, signed, site  # noqa: F401

# (the stand-in's sign-in ends in 2099: with a day in December 2026 the suite failed from that day on, 1.3.7)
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
                      "loginExpiresAt": "2099-12-22T22:53:02.751Z" if on else None})); sys.exit(0 if on else 1)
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
MARK = "mark-of-this-sign-in-0123456789abcdefghij"
CODEX = '''import http.server, json, os, sys, threading, time, urllib.parse
home = os.environ["FAKE"]
if sys.argv[1:] == ["--version"]: print("codex-cli 0.178.0"); sys.exit()
assert sys.argv[1:] == ["app-server"]
lock = threading.Lock()
def say(d):
    with lock: sys.stdout.write(json.dumps(d) + "\\n"); sys.stdout.flush()
MARK = "mark-of-this-sign-in-0123456789abcdefghij"
class Door(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        open(home + "/asked", "a").write(self.path + "\\n")
        u = urllib.parse.urlsplit(self.path); q = urllib.parse.parse_qs(u.query)
        code, head, body = 404, [], b"no"
        if u.path == "/auth/callback" and q.get("state") != [MARK]: code, body = 400, b"State mismatch"
        elif u.path == "/auth/callback" and q.get("code") == ["good-code"]:
            open(home + "/kept", "w").close()
            code, head, body = 302, [("Location", "http://127.0.0.1:%d/success?id_token=THE-NEW-SIGN-IN" % self.server.server_address[1])], b""
        elif u.path == "/auth/callback":
            code, body = 200, b"<title>Codex Sign-in Error</title>"
            say({"method": "account/login/completed", "params": {"loginId": "l1", "success": False, "error": "Login server error: Token exchange failed: 401 Unauthorized"}})
        elif u.path == "/success" and os.path.exists(home + "/kept"):
            code, body = 200, b"Signed in"; open(home + "/cx", "w").close()
            say({"method": "account/login/completed", "params": {"loginId": "l1", "success": True}})
        self.send_response(code)
        for k, v in head: self.send_header(k, v)
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
for line in sys.stdin:
    d = json.loads(line); m, i = d.get("method"), d.get("id")
    if m == "initialize": say({"id": i, "result": {}}); say({"method": "remoteControl/status/changed", "params": {}})
    if m == "account/read": say({"id": i, "result": {"account": {"type": "chatgpt", "email": "me@example.org", "planType": "team", "workspaceName": "Lab"} if os.path.exists(home + "/cx") else None}})
    if m == "account/rateLimits/read":
        if os.path.exists(home + "/401"): say({"id": i, "error": {"message": "unexpected status 401 Unauthorized"}})
        else: say({"id": i, "result": {"rateLimits": {"primary": {"usedPercent": 0, "windowDurationMins": 300, "resetsAt": 1797525365}, "secondary": {"usedPercent": 45, "windowDurationMins": 10080, "resetsAt": 1797655229}}}})
    if m == "account/login/start":
        assert d["params"] == {"type": "chatgpt"}
        door = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Door); threading.Thread(target=door.serve_forever, daemon=True).start()
        say({"id": i, "result": {"type": "chatgpt", "loginId": "l1", "authUrl": "https://auth.openai.com/oauth/authorize?response_type=code&client_id=app_x&redirect_uri="
             + urllib.parse.quote("http://127.0.0.1:%d/auth/callback" % door.server_address[1], safe="") + "&scope=openid+email&state=" + MARK}})
    if m == "account/login/cancel": open(home + "/cancelled", "w").close(); say({"id": i, "result": {"status": "canceled"}})
'''
GROK = '''import json, os, sys, time
home = os.environ["FAKE"]; a = sys.argv[1:]
if a == ["--version"]: print("grok 1.0.112 (87734434fd21)")
elif a == ["models"]:
    open(home + "/asked", "a").write("m")
    if os.path.exists(home + "/renewing"):      # its ticket ran out: it renews it during this command, which still answers from the old one
        os.remove(home + "/renewing"); print("You are not logged in.")
    else: print("You are logged in with grok.com." if os.path.exists(home + "/gk") else "You are not authenticated.")
elif a == ["update", "--check", "--json"]: print(json.dumps({"currentVersion": "1.0.112", "latestVersion": "1.0.113"}))
elif a == ["usage"]:
    if not os.path.exists(home + "/gu"): sys.exit("Error: `grok usage` can't show your plan's usage here yet. Run /usage inside grok instead.")
    print(open(home + "/gu").read())
elif a == ["dashboard"]:
    draw = lambda t: print("\\x1b[2J\\x1b[H" + t, end="", flush=True)
    if os.path.exists(home + "/shut"): sys.exit(1)
    if os.path.exists(home + "/ask"):
        draw("Do you trust the contents of this directory?\\r\\n" + os.getcwd() + "\\r\\n  Yes, proceed  y\\r\\n")
        import termios, tty
        as_it_was = termios.tcgetattr(0); tty.setcbreak(0)
        open(home + "/answered", "w").write(os.read(0, 1).decode())
        termios.tcsetattr(0, termios.TCSANOW, as_it_was)
    draw("\\u2502 \\u276f ")
    said = input()
    open(home + "/typed", "a").write(said + "\\n")
    draw(open(home + "/screen", encoding="utf-8").read())
    time.sleep(30)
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
    assert (r["signed_in"], r["account"], r["plan"], r["ends_at"]) == (True, "me@example.org", "max_20x", 4101663182)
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
    (fakes / "shut").touch()                # a version whose window does not open
    r = tools.look("grok")
    assert r["signed_in"] is True and r["behind"] and r["newest"] == "1.0.113" and "its own window" in r["usage_note"] and "windows" not in r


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
def test_grok_shows_a_code_and_finishes_by_itself(fakes):
    s = Shown()

    def say(**d):
        s.say(**d)
        (fakes / "entered").touch()
    tools.sign_in("grok", say, lambda: "", lambda: False)
    assert s.said == [{"url": "https://accounts.x.ai/oauth2/device?user_code=2KSG-YGXT", "code": "2KSG-YGXT", "paste": False}] and (fakes / "gk").exists()


def landed(url: str, code: str = "good-code", mark: str = MARK) -> str:
    """The address a browser is sent to at the end of that sign-in page, as an address bar shows it."""
    return f"http://127.0.0.1:{tools.back_door(url)[0]}/auth/callback?code={code}&scope=openid+email&state={mark}&session=x"


@posix
def test_codex_signs_in_through_its_page_and_the_address_the_browser_ends_at_is_brought_to_it(fakes):
    s = Shown()

    def say(**d):
        s.say(**d)
        s.code = landed(d["url"])
    tools.sign_in("codex", say, lambda: s.code, lambda: False)
    (d,) = s.said
    assert d["url"].startswith("https://auth.openai.com/oauth/authorize?") and d["paste"] and d["address"] and not d["code"]
    assert (fakes / "cx").exists()
    # its listener was asked for the code and the mark and nothing else he pasted, then for its closing page, plainly
    assert (fakes / "asked").read_text().split() == ["/auth/callback?code=good-code&state=" + MARK, "/success"]


@posix
def test_a_browser_on_the_machine_itself_ends_codexs_sign_in_with_nothing_pasted(fakes):
    s = Shown()

    def say(**d):
        s.say(**d)
        threading.Thread(target=lambda: urllib.request.urlopen(landed(d["url"]), timeout=10).read(), daemon=True).start()
    tools.sign_in("codex", say, lambda: "", lambda: False)
    assert (fakes / "cx").exists()


@posix
def test_an_address_codex_does_not_take_ends_the_sign_in_in_its_words_or_ours(fakes):
    s = Shown()
    with pytest.raises(tools.Ended, match="did not accept that address"):   # a code its maker refuses
        tools.sign_in("codex", lambda **d: setattr(s, "code", landed(d["url"], "old-code")), lambda: s.code, lambda: False)
    (fakes / "asked").unlink()
    with pytest.raises(tools.Ended, match="did not take that address"):     # another sign-in's: never asked of the listener
        tools.sign_in("codex", lambda **d: setattr(s, "code", landed(d["url"], mark="the-mark-of-another-sign-in-0123456789")), lambda: s.code, lambda: False)
    assert not (fakes / "asked").exists() and (fakes / "cancelled").exists() and not (fakes / "cx").exists()


def test_the_address_a_browser_was_sent_to_is_checked_against_the_sign_in_that_waits():
    page = "https://auth.openai.com/oauth/authorize?redirect_uri=http%3A%2F%2F127.0.0.1%3A1455%2Fauth%2Fcallback&state=" + MARK
    assert tools.back_door(page) == (1455, "/auth/callback", MARK)
    good = "/auth/callback?code=c0de&state=" + MARK
    for brought in (f"http://127.0.0.1:1455/auth/callback?code=c0de&scope=a+b&state={MARK}", f"  127.0.0.1:1455/auth/callback?state={MARK}&code=c0de\n",
                    f"http://localhost:1455/auth/callback?code=c0de&state={MARK}&id_token=never-passed-on"):
        assert tools.callback_of(page, brought) == (1455, good), brought
    assert tools.callback_of(page, f"http://127.0.0.1:1455/auth/callback?error=access_denied&state={MARK}") == (1455, "/auth/callback?state=" + MARK + "&error=access_denied")
    assert tools.callback_of(page, f"http://127.0.0.1:1455/auth/callback?code=c0de&state={MARK}_life") == (1455, good + "_life")       # a word the maker's page added
    for brought in ("", "c0de", f"http://127.0.0.1:1456/auth/callback?code=c0de&state={MARK}", f"http://127.0.0.1:1455/other?code=c0de&state={MARK}",
                    f"https://127.0.0.1:1455/auth/callback?code=c0de&state={MARK}", f"http://10.0.0.5:1455/auth/callback?code=c0de&state={MARK}",
                    f"http://evil.example:1455/auth/callback?code=c0de&state={MARK}", f"http://127.0.0.1:1455/auth/callback?code=c0de&state=another-sign-in-0123456789",
                    f"http://127.0.0.1:1455/auth/callback?state={MARK}", f"http://127.0.0.1:1455/auth/callback?code=c0de HTTP/1.1\r\nX: y&state={MARK}",
                    f"http://x@127.0.0.1:1455/auth/callback?code=c0de&state={MARK}"):
        assert tools.callback_of(page, brought) is None, brought
    for page in ("https://auth.openai.com/codex/device", "https://auth.openai.com/o?redirect_uri=https%3A%2F%2Fexample.org%2Fcb&state=" + MARK,
                 "https://auth.openai.com/o?redirect_uri=http%3A%2F%2F127.0.0.1%3A80%2Fcb&state=" + MARK, "https://auth.openai.com/o?redirect_uri=http%3A%2F%2F127.0.0.1%3A1455%2Fcb&state=short"):
        assert tools.back_door(page) is None and tools.callback_of(page, f"http://127.0.0.1:1455/cb?code=c&state={MARK}") is None


def test_only_the_first_line_of_the_listeners_answer_is_read(monkeypatch):
    door = socket.socket()
    door.bind(("127.0.0.1", 0))
    door.listen(1)
    asked, got = [], [None]

    def answer() -> None:
        got[0], _ = door.accept()
        c = got[0]
        asked.append(c.recv(4096))
        c.sendall(b"HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1/success?id_token=THE-NEW-SIGN-IN\r\nContent-Length: 0\r\n\r\n")
        time.sleep(0.3)
        c.close()
    threading.Thread(target=answer, daemon=True).start()
    read, real = [], socket.socket.recv

    def recv(self, n, *a):
        b = real(self, n, *a)
        if self is not got[0]:          # what the one who asks reads, not what the listener here does
            read.append(b)
        return b
    monkeypatch.setattr(socket.socket, "recv", recv)
    assert tools.hand_back(door.getsockname()[1], "/auth/callback?code=c&state=m") == 302
    monkeypatch.undo()
    assert b"".join(read) == b"HTTP/1.1 302 Found\r\n" and asked[0].startswith(b"GET /auth/callback?code=c&state=m HTTP/1.1\r\n")
    door.close()
    assert tools.hand_back(free_port(), "/x", 1) == 0           # nobody there


class Console:
    """What a catcher is given for a console."""

    def __init__(self, ok=True):
        self.got, self.ok = [], ok

    def call(self, method, path, body):
        self.got.append((method, path, body))
        return {"ok": self.ok}


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_a_runner_on_the_browsers_machine_catches_the_address_and_gives_it_to_the_console(capfd):
    port, api = free_port(), Console()
    c = tools.Catcher(api, {"id": "press-1", "port": port, "path": "/auth/callback"})
    try:
        def get(path):
            h = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            h.request("GET", path)
            r = h.getresponse()
            return r.status, r.read().decode()
        status, body = get("/auth/callback?code=the-c0de&state=" + MARK)
        assert status == 200 and "Sutradhar has it" in body and "the-c0de" not in body
        assert api.got == [("POST", "/api/tools/caught", {"id": "press-1", "address": f"http://127.0.0.1:{port}/auth/callback?code=the-c0de&state={MARK}"})]
        get(f"/auth/callback?id_token=not-ours-to-carry&state={MARK}&code=c2&scope=a+b")          # the code and the mark, and nothing else that arrived
        assert api.got.pop()[2]["address"] == f"http://127.0.0.1:{port}/auth/callback?code=c2&state={MARK}"
        assert get("/success?id_token=x")[0] == 404 and get("/")[0] == 404 and len(api.got) == 1       # it answers nothing but that one path
        api.ok = False
        status, body = get("/auth/callback?code=x&state=another")
        assert status == 404 and "did not take that" in body
        for _ in range(25):                     # a page that guesses at the port does not get to ask the console all day
            get("/auth/callback?code=x&state=a-guess")
        assert len(api.got) == 19                # twenty in all; one was read off above
        with pytest.raises(OSError):            # never beside a listener that stands there already
            tools.Catcher(api, {"id": "press-2", "port": port, "path": "/auth/callback"})
    finally:
        c.close()
    out = capfd.readouterr()
    assert "the-c0de" not in out.out + out.err      # the request line is not logged
    for want in ({"id": "p", "port": 80, "path": "/auth/callback"}, {"id": "p", "port": port, "path": "/a b"}, {"id": "p", "port": "x", "path": "/a"}):
        with pytest.raises((ValueError, OSError)):
            tools.Catcher(api, want)
    tools.Catcher(api, {"id": "p", "port": port, "path": "/auth/callback"}).close()        # closed, the port is free again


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


def test_the_address_a_browser_ends_at_is_taken_from_him_or_from_a_runner_on_the_browsers_machine(desk, tmp_path):
    page = "https://auth.openai.com/oauth/authorize?redirect_uri=http%3A%2F%2F127.0.0.1%3A1455%2Fauth%2Fcallback&state=" + MARK
    right = f"http://127.0.0.1:1455/auth/callback?code=the-c0de&state={MARK}"
    a = desk.press("runner-t", "codex", "signin")
    desk.take("runner-t")
    assert desk.catching("runner-x") == []                          # nothing to stand in for before the page is shown
    desk.said("runner-t", {"id": a["id"], "state": "yours", "url": page, "paste": True, "address": True})
    assert a["address"] and desk.catching("runner-t") == []         # the signing machine has the tool's own listener
    assert desk.catching("runner-x") == [{"id": a["id"], "port": 1455, "path": "/auth/callback"}]       # never the page or its mark
    assert desk.paste(a["id"], "the-c0de") == toolpage.NOT_THE_ADDRESS and desk.paste(a["id"], right.replace(MARK, "another-sign-in-0123456789")) == toolpage.NOT_THE_ADDRESS
    assert not desk.caught("runner-t", a["id"], right)              # not from the machine that signs in
    assert not desk.caught("runner-x", a["id"], right.replace("1455", "1456")) and not desk.caught("runner-x", "no-such-press", right)
    assert a["state"] == "yours" and not a["pasted"]                # a wrong one changes nothing
    assert desk.caught("runner-x", a["id"], right + "&id_token=not-ours-to-carry&scope=a+b") and a["pasted"] and desk.catching("runner-x") == []
    assert not desk.caught("runner-x", a["id"], right) and desk.paste(a["id"], right) == toolpage.OVER      # once
    assert desk.asked("runner-t", a["id"]) == {"stop": False, "code": right} and desk.asked("runner-t", a["id"]) == {"stop": False}
    desk.saw("runner-t", {"cli": "codex", "installed": True, "signed_in": True}, ZoneInfo)
    assert "the-c0de" not in (tmp_path / "seen.json").read_text() and MARK not in (tmp_path / "seen.json").read_text()
    # a sign-in by a short code is not one to stand in for, whatever its runner says
    b = desk.press("runner-t", "grok", "signin")
    desk.take("runner-t")
    desk.said("runner-t", {"id": b["id"], "state": "yours", "url": "https://accounts.x.ai/oauth2/device", "code": "AB12-CD34", "address": True})
    assert not b["address"] and desk.catching("runner-x") == []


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
def test_he_signs_codex_in_from_the_page_by_bringing_the_address_his_browser_ends_at(bench, fakes, capsys):
    client, console, api, remote, rung = bench
    api.call("POST", "/api/tools/look", {"row": tools.look("codex")})
    log = []
    client.post("/tools/press", data={"runner": "runner-t", "cli": "codex", "what": "signin"})
    d = api.call("POST", "/api/tools/wanted", {})
    want, = d["asks"]
    assert d["catch"] == []
    t = threading.Thread(target=tools.one, args=(api, want, log.append), daemon=True)
    t.start()
    for _ in range(80):
        part = client.get("/tools/part").text
        if "paste it here" in part:
            break
        time.sleep(0.1)
    url = console.DESK.asks[want["id"]]["url"]
    assert "Open Codex's sign-in page</a>" in part and "starts with 127.0.0.1" in part and "this page finishes by itself" in part
    assert api.call("POST", "/api/tools/wanted", {})["catch"] == []         # its own machine does not stand in for itself
    assert api.call("POST", "/api/tools/caught", {"id": want["id"], "address": landed(url)}) == {"ok": False}
    assert "problem=address" in client.post("/tools/code", data={"id": want["id"], "code": "http://127.0.0.1:1/auth/callback?code=x&state=y"}).headers["location"]
    assert "not the address this sign-in ends at" in client.get("/tools?problem=address").text
    client.post("/tools/code", data={"id": want["id"], "code": landed(url)})
    assert "Giving the sign-in to Codex" in client.get("/tools/part").text
    t.join(20)
    part = client.get("/tools/part").text
    assert "You are signed in as me@example.org" in part
    assert [a for a, k in rung if a[0] == "Codex is signed in on t"]
    said = "\n".join(log) + capsys.readouterr().out
    assert "good-code" not in said and MARK not in said and "oauth" not in said
    with console.S.pool.connection() as c:          # nor in the database
        for t in [r["t"] for r in c.execute("select table_name as t from information_schema.tables where table_schema = 'sutradhar' and table_type = 'BASE TABLE'").fetchall()]:
            assert not c.execute(f"select 1 as n from {t} x where x::text like '%%good-code%%' or x::text like '%%{MARK}%%' limit 1").fetchone(), t


@posix
def test_a_browser_on_another_of_his_machines_ends_codexs_sign_in_with_nothing_pasted(bench, fakes):
    """The whole way: the browser, the runner on its machine, the console, the runner that signs in, Codex's listener."""
    client, console, api, remote, rung = bench
    other = Via(client, remote["runner-u"])
    api.call("POST", "/api/tools/look", {"row": tools.look("codex")})
    client.post("/tools/press", data={"runner": "runner-t", "cli": "codex", "what": "signin"})
    want, = api.call("POST", "/api/tools/wanted", {})["asks"]
    t = threading.Thread(target=tools.one, args=(api, want, lambda s: None), daemon=True)
    t.start()
    for _ in range(80):
        catch = other.call("POST", "/api/tools/wanted", {})["catch"]
        if catch:
            break
        time.sleep(0.1)
    url = console.DESK.asks[want["id"]]["url"]
    assert catch == [{"id": want["id"], "port": tools.back_door(url)[0], "path": "/auth/callback"}]
    try:        # both machines are one here, so the other one's own address is the next one along
        c = tools.Catcher(lambda: other, catch[0], host="127.0.0.2")
    except OSError:
        pytest.skip("this machine has one address of its own only")
    try:
        body = urllib.request.urlopen(landed(url).replace("//127.0.0.1:", "//127.0.0.2:"), timeout=20).read().decode()
        assert "Sutradhar has it" in body
        t.join(20)
    finally:
        c.close()
    assert "You are signed in as me@example.org" in client.get("/tools/part").text and other.call("POST", "/api/tools/wanted", {})["catch"] == []
    assert (fakes / "asked").read_text().split() == ["/auth/callback?code=good-code&state=" + MARK, "/success"]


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
    # a run then says more is used, and the next look cannot read the tool: the figures of the last look are on its row
    # still, and they do not take the run's figure back
    api.call("POST", "/api/limits/windows", {"cli": "codex", "model": "gpt-6", "windows": [{"window": "weekly", "used": 0.97, "resets_at": soon + 9000}]})
    api.call("POST", "/api/tools/look", {"row": {"cli": "codex", "installed": True, "signed_in": None, "problem": "it did not answer"}})
    assert console.DESK.rows["runner-t"]["codex"]["windows"][0]["pct"] == 45 and console.WINDOWS[("runner-t", "codex", "gpt-6", "weekly")]["used"] == 0.97
    assert "codex gpt-6 is at 97%" in client.get("/waiting").text


def test_who_may_press_and_what(bench):
    client, console, api, remote, _ = bench
    api.call("POST", "/api/tools/look", {"row": {"cli": "codex", "installed": True, "signed_in": True}})
    press = lambda **d: client.post("/tools/press", data={"runner": "runner-t", "cli": "codex", "what": "update", **d}).status_code
    assert press(what="shell") == 400 and press(cli="bash") == 400 and press(runner="runner-zz") == 400 and press(version="0.1.2") == 400
    assert client.post("/tools/press", data={"runner": "runner-t", "cli": "codex", "what": "update"}, headers={"origin": "https://evil.example"}).status_code == 403
    helper = Via(client, remote["helper"])
    for path in ("wanted", "look", "ask", "said", "caught"):      # an agent is no runner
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
              "curl -fsSL https://claude.ai/install.sh | bash", "npm update -g", "npm -g up", "cd /x && pnpm update --global --latest; ls",
              "yarn global upgrade", "sudo npm upgrade -g", "npm update -g > update.log", "npm update -g 2>&1 | tee update.log",
              "npm -g up >> a.log 2>&1", "yarn global upgrade &> y.log", "npm update -g>update.log", "npm update --global>>a.log", "npm update -g> update.log", "npm -g update>update.log",
              "pnpm -g up 2>&1|tee u.log"):
        assert re.search(kind, c, re.I), c
    for c in ("claude auth status", "codex login status", "grok update --check --json", "claude -p 'update the login page'", "git commit -m 'codex login'",
              "ls claude/install", "claude --version", "grep -rn 'claude update' docs", "claude update --help", "codex exec 'fix the login'",
              "npm view @openai/codex version", "npm install left-pad", "curl https://claude.ai/docs", "npm update", "npm update -g typescript",
              "npm ls -g", "yarn upgrade", "npm update -g typescript > a.log", "npm update > a.log"):
        assert not re.search(kind, c, re.I), c


# ---------------------------------------------------------------- how much of Grok is used (1.3.1)

GROK_SCREEN = """\u2502  Context usage  Usage limit  Session info       \u2502
\u2502  Weekly limit (SuperGrok)                       \u2502
\u2502  \u2588\u2588\u2588\u2588\u2588\u2588\u2591\u2591\u2591\u2591  %s  \u2502
\u2502  Resets: December 20, 20:07                     \u2502
\u2502  Session usage: no model calls yet in this session.  \u2502"""


def test_groks_own_words_for_its_limit_are_read_whole_or_not_at_all():
    at = lambda *a: time.mktime((*a, 0, 0, 0, -1))
    plan, w = tools.grok_usage(GROK_SCREEN % "70%", at(2026, 12, 20, 9, 0))
    assert plan == "SuperGrok" and w == [{"window": "weekly", "model": "", "pct": 70.0, "resets_at": int(at(2026, 12, 20, 20, 7))}]
    assert tools.grok_usage("Weekly limit 5%\nResets: January 2, 08:00", at(2026, 12, 30, 9, 0))[1][0]["resets_at"] == int(at(2027, 1, 2, 8, 0))
    assert [x["window"] for x in tools.grok_usage("5-hour limit\n3%\nResets: May 1, 10:00\nWeekly limit\n9.5%\nResets: May 4, 10:00", at(2026, 5, 1, 9, 0))[1]] == ["5-hour", "weekly"]
    for words in (GROK_SCREEN % "", GROK_SCREEN % "700%", "70%\nResets: December 20, 20:07", "Weekly limit\n70%", "Weekly limit\n70%\nResets: soon",
                  "Weekly limit\n70%\nResets: December 20, 8:07 pm", "Weekly limit\n70%\nResets: Smarch 20, 20:07", ""):
        assert tools.grok_usage(words, at(2026, 12, 20, 9, 0))[1] == [], words


@posix
@pytest.mark.skipif(not shutil.which("tmux"), reason="needs tmux")
def test_groks_figure_is_read_off_its_window_and_nothing_is_left(fakes, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("TMPDIR", str(tmp_path / "t")); (tmp_path / "t").mkdir()
    monkeypatch.setattr(tools.tempfile, "tempdir", None)
    (fakes / "gk").touch()
    (fakes / "screen").write_text((GROK_SCREEN % "70%").replace("\n", "\r\n"), encoding="utf-8")
    (fakes / "ask").touch()                 # the first time, it asks whether the folder is trusted
    r = tools.look("grok")
    assert (r["plan"], [(w["window"], w["pct"]) for w in r["windows"]]) == ("SuperGrok", [("weekly", 70.0)]) and "usage_note" not in r
    assert (fakes / "answered").read_text() == "y" and (fakes / "typed").read_text() == "/usage\n"
    assert list((tmp_path / "t").iterdir()) == []
    (fakes / "ask").unlink()
    (fakes / "gu").write_text("Weekly limit (SuperGrok): 71%\nResets: December 20, 20:07")     # a version that answers by itself
    assert tools.look("grok")["windows"][0]["pct"] == 71.0 and (fakes / "typed").read_text() == "/usage\n"


@posix
def test_grok_renewing_its_sign_in_is_not_read_as_signed_out(fakes, monkeypatch):
    monkeypatch.setattr(tools.shutil, "which", lambda x, **k: None if x == "tmux" else f"{fakes}/bin/{x}")
    asked = lambda: len((fakes / "asked").read_text())
    (fakes / "gk").touch()
    assert tools.look("grok")["signed_in"] is True and asked() == 1          # signed in: asked once
    (fakes / "renewing").touch()
    r = tools.look("grok")
    assert r["signed_in"] is True and "problem" not in r and asked() == 3    # "not logged in" while it renews: asked once more
    (fakes / "gk").unlink()
    assert tools.look("grok")["signed_in"] is False and asked() == 5         # really signed out: no, both times


@posix
def test_a_machine_without_a_terminal_for_it_says_so(fakes, monkeypatch):
    (fakes / "gk").touch()
    monkeypatch.setattr(tools.shutil, "which", lambda x, **k: None if x == "tmux" else f"{fakes}/bin/{x}")
    r = tools.look("grok")
    assert "windows" not in r and "a machine with tmux" in r["usage_note"]


def test_work_is_not_moved_to_a_tool_whose_week_is_nearly_used_up(bench):
    client, console, api, _, _ = bench
    from zoneinfo import ZoneInfo
    soon = int(time.time() + 3 * 86400)
    row = lambda pct=None, **k: {"cli": "grok", "installed": True, "signed_in": True, "plan": "SuperGrok",
                                 "windows": [{"window": "weekly", "model": "", "pct": pct, "resets_at": soon}] if pct is not None else [], **k}
    full = lambda q="&moving=1": api.call("GET", "/api/limits/window?cli=grok&model=&at=90" + q)["full"]
    api.call("POST", "/api/tools/look", {"row": row(70)})
    assert full() is None
    api.call("POST", "/api/tools/look", {"row": row(93)})
    assert full()["window"] == "weekly" and full()["used"] == 0.93
    assert full("") is None                 # work that is its own already is not held for a week
    # this machine cannot read it; one signed in to the same account can
    api.call("POST", "/api/tools/look", {"row": row()})
    assert full() is None
    console.DESK.saw("runner-lab", row(95), ZoneInfo)
    assert full()["used"] == 0.95
    console.DESK.saw("runner-lab", row(95, account="another@example.org"), ZoneInfo)
    assert full() is None
