# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The model CLIs on this machine, for the console's Tools page (docs/TOOLS.md): what each is signed in as, until
when, how much of its subscription is used, its version and the newest one; and, at the owner's press there, its own
sign-in and its own update.

Each thing done here is one fixed command of the tool itself. Nothing the console sends becomes part of a command but
the name of a tool and a version number, each checked here.

The terms guardrails of docs/DESIGN.md hold: no login token and no file that holds one is read, copied, moved or sent.
What passes through is what the tool itself prints for a person (the address to open, the short code to type there)
and, for a tool that asks for one, the one-time code the maker's page gives him, which goes straight to the tool's
input (for Codex: inside the address his browser is sent to, which goes straight to Codex's own listener on this
machine). None of it is logged, or written to disk, a ticket or the database.

A sign-in that is started and left must not cost the one that works. Shown on 2026-12-17, with made-up sign-ins:
`claude auth login` and `grok login` keep the old one until the new one is complete; `codex login --device-auth`
deletes it as it starts. So Codex is asked through its app server, whose sign-in keeps the old one.

Codex signs in through its page in a browser, its main way (the short code did not work for the owner on the day it
shipped, 2026-12-18). That page sends the browser to a listener Codex opens on this machine's own address, so a browser
on another machine arrives nowhere: the address it was sent to is brought here instead (he pastes it, or a runner on the
browser's machine catches it), checked against the sign-in that waits, and asked of that listener. Only the first line
of the listener's answer is read, because what follows names the new sign-in.
"""
from __future__ import annotations

import json
import os
import http.server
import queue
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import adapters, settings
from .client import ApiError, Client, Offline

CLIS = ("claude", "codex", "grok")
EVERY = 4                           # seconds between asks for something to do
SIGN_IN_FOR = 15 * 60               # a sign-in not finished by then is ended (the makers' codes last about as long)
UPDATE_FOR = 10 * 60
VERSION = re.compile(r"\d+\.\d+\.\d+")
EXACT = re.compile(r"\d{1,6}\.\d{1,6}\.\d{1,6}")
# The makers' own sites: the only addresses a sign-in may send him to. Checked here and again by the console.
SITES = ("claude.ai", "claude.com", "anthropic.com", "openai.com", "chatgpt.com", "x.ai", "grok.com")
PACKAGES = {"claude": "@anthropic-ai/claude-code", "codex": "@openai/codex"}
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")


def clean(text: str) -> str:
    return ANSI.sub("", text or "").replace("\r", "")


def makers_page(url: str) -> str:
    """The address if it is a page of one of the makers over https, else ""."""
    try:
        u = urllib.parse.urlsplit(url or "")
        host = (u.hostname or "").lower()
        if u.scheme != "https" or u.username or u.password or u.port not in (None, 443) or len(url) > 3000:
            return ""
    except ValueError:
        return ""
    return url if any(host == s or host.endswith("." + s) for s in SITES) and not re.search(r"[\s\"'<>\\]", url) else ""


def environment() -> dict:
    """As for any run of a CLI: no API key, so it is the subscription that is asked about and signed in to. BROWSER: on
    a server there is no browser to open, and a program that tries must not wait for one."""
    return adapters.child_env({"BROWSER": "true"} if os.name == "posix" else {})


def ask(argv: list[str], timeout: int = 60) -> tuple[int, str, str]:
    """One short question to a CLI, in an empty folder: (exit code, stdout, stderr)."""
    kw = {} if os.name == "posix" else {"creationflags": subprocess.CREATE_NO_WINDOW}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                               stdin=subprocess.DEVNULL, cwd=tmp, env=environment(), **kw)
        return p.returncode, p.stdout or "", p.stderr or ""
    except subprocess.TimeoutExpired:
        return -9, "", "it did not answer in time"
    except OSError as e:
        return -1, "", str(e)


# ---------------------------------------------------------------- what each tool says of itself

def iso_time(v) -> int | None:
    import datetime as dt
    try:
        return int(dt.datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp())
    except (ValueError, OverflowError):
        return None


CLAUDE_WINDOW = re.compile(r"^Current (session|week)(?: \((.+?)\))?: (\d+(?:\.\d+)?)% used(.*)$")


def claude_usage(text: str) -> list[dict]:
    """The lines of claude's own /usage: [{"window": "5-hour" | "weekly", "model", "pct", "resets": its own words}]."""
    out = []
    for line in (text or "").splitlines():
        m = CLAUDE_WINDOW.match(line.strip())
        if m:
            model = m.group(2) or ""
            resets = re.search(r"resets (.+)$", m.group(4))
            out.append({"window": "5-hour" if m.group(1) == "session" else "weekly", "model": "" if model == "all models" else model,
                        "pct": float(m.group(3)), "resets": resets.group(1).strip() if resets else ""})
    return out


def look_claude(exe: str) -> dict:
    code, out, err = ask([exe, "auth", "status"])
    try:
        d = json.loads(out)
    except ValueError:
        d = None
    if not isinstance(d, dict) or "loggedIn" not in d:
        return {"signed_in": None, "problem": "this version does not say whether it is signed in"}
    row = {"signed_in": d.get("loggedIn") is True, "account": str(d.get("email") or ""),
           "plan": str(d.get("planTier") or d.get("subscriptionType") or ""), "ends_at": iso_time(d.get("loginExpiresAt")) if d.get("loginExpiresAt") else None}
    if row["signed_in"]:
        # /usage is answered by the program itself, with no model: the reply says so (local_command), and a version
        # that does not is not asked to make sense of the words of a model.
        code, out, err = ask([exe, "-p", "/usage", "--output-format", "json", "--no-session-persistence", "--strict-mcp-config",
                              "--setting-sources", ""], 90)
        r = adapters.parse_claude_json(out) or {}
        if r.get("local_command") == "usage":
            row["windows"] = claude_usage(str(r.get("result") or ""))
        else:
            row["usage_note"] = "this version does not say how much is used"
    return row


class CodexServer:
    """Codex's app server for one conversation: its own structured way to ask for the account, the limits and a
    sign-in by code."""

    def __init__(self, exe: str):
        kw = {"start_new_session": True} if os.name == "posix" else {
            "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
        self.tmp = tempfile.TemporaryDirectory()
        self.p = subprocess.Popen([exe, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True, encoding="utf-8", errors="replace", cwd=self.tmp.name, env=environment(), **kw)
        self.lines: queue.Queue = queue.Queue()
        self.told: list[dict] = []          # what it said without being asked
        self.n = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.p.stdout:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict):
                self.lines.put(d)
        self.lines.put(None)

    def __enter__(self):
        self.call("initialize", {"clientInfo": {"name": "sutradhar", "title": "Sutradhar", "version": "1"}})
        self._send({"method": "initialized"})
        return self

    def __exit__(self, *a):
        try:
            self.p.stdin.close()
        except OSError:
            pass
        try:
            self.p.wait(3)
        except subprocess.TimeoutExpired:
            adapters._kill_tree(self.p)
            self.p.wait(10)
        try:
            self.tmp.cleanup()
        except OSError:
            pass

    def _send(self, d: dict) -> None:
        try:
            self.p.stdin.write(json.dumps(d) + "\n")
            self.p.stdin.flush()
        except (OSError, ValueError):
            raise RuntimeError("codex ended before it answered")

    def call(self, method: str, params: dict | None = None, timeout: float = 45) -> dict:
        self.n += 1
        mine, until = self.n, time.time() + timeout
        self._send({"id": mine, "method": method, **({"params": params} if params is not None else {})})
        while True:
            d = self._next(until - time.time())
            if d is None:
                raise RuntimeError("codex did not answer")
            if d.get("id") == mine:
                if d.get("error"):
                    raise RuntimeError(str((d["error"] or {}).get("message") or "codex refused")[:300])
                return d.get("result") or {}
            self.told.append(d)

    def _next(self, wait: float) -> dict | None:
        try:
            return self.lines.get(timeout=max(0.0, wait))
        except queue.Empty:
            return None

    def heard(self, method: str, wait: float) -> dict | None:
        """The next thing of this name it says by itself, waiting so long at most. RuntimeError once it has ended."""
        for d in self.told:
            if d.get("method") == method:
                self.told.remove(d)
                return d.get("params") or {}
        until = time.time() + wait
        while time.time() < until:
            try:
                d = self.lines.get(timeout=max(0.01, until - time.time()))
            except queue.Empty:
                return None
            if d is None:
                raise RuntimeError("codex ended before the sign-in was finished")
            if d.get("method") == method:
                return d.get("params") or {}
        return None


def look_codex(exe: str) -> dict:
    from . import limits
    try:
        with CodexServer(exe) as s:
            a = s.call("account/read", {"refreshToken": False}).get("account")
            if not a:
                return {"signed_in": False}
            row = {"signed_in": True, "account": str(a.get("email") or ""), "plan": str(a.get("planType") or "") or str(a.get("type") or "")}
            if a.get("workspaceName"):
                row["workspace"] = str(a["workspaceName"])[:80]
            try:
                got = s.call("account/rateLimits/read")
            except RuntimeError as e:
                # it has a sign-in on file, and the maker no longer takes it
                if re.search(r"\b401\b|unauthori[sz]ed|sign in again|log ?in again|token.*(expired|revoked|invalid)", str(e), re.I):
                    return {**row, "signed_in": False, "problem": "its sign-in is no longer accepted"}
                return {**row, "usage_note": "it did not say how much is used"}
            rl = got.get("rateLimits") or {}
            row["windows"] = [{"window": limits.window_name("", int(w.get("windowDurationMins") or 0)), "model": "",
                               "pct": float(w.get("usedPercent") or 0), "resets_at": int(w.get("resetsAt") or 0)}
                              for w in (rl.get("primary"), rl.get("secondary")) if isinstance(w, dict)]
            return row
    except (OSError, RuntimeError, ValueError, TypeError) as e:
        return {"signed_in": None, "problem": f"it could not be asked: {str(e)[:200]}"}


GROK_LIMIT = re.compile(r"\b(\d+-hour|daily|weekly|monthly) limit\b(?:\s*\(([^)]{1,40})\))?", re.I)


def grok_usage(text: str, now: float | None = None) -> tuple[str, list[dict]]:
    """Grok's own words on its limits, off its screen or from `grok usage`: (the plan, its windows). A window counts
    only with its percentage and its reset both read; with anything less the figure is not known."""
    import datetime as dt
    plan, out, window, pct = "", [], "", None
    here = dt.datetime.fromtimestamp(now or time.time())
    for line in clean(text).splitlines():
        m = GROK_LIMIT.search(line)
        if m:
            window, pct, plan = m.group(1).lower(), None, m.group(2) or plan
        m = re.search(r"(?<![\d.])(\d{1,3}(?:\.\d+)?)\s?%", line)
        if m and window and pct is None and float(m.group(1)) <= 100:
            pct = float(m.group(1))
        m = re.search(r"Resets:?\s+([A-Z][a-z]+ \d{1,2}), (\d{1,2}:\d{2})\b(?! ?[ap]m)", line, re.I)
        if m and window and pct is not None:
            try:                                # (the time of the machine it runs on; it names no year and no zone)
                at = dt.datetime.strptime(f"{here.year} {m.group(1)} {m.group(2)}", "%Y %B %d %H:%M")
            except ValueError:
                continue
            if at < here - dt.timedelta(days=180):
                at = at.replace(year=at.year + 1)
            out.append({"window": window, "model": "", "pct": pct, "resets_at": int(at.timestamp())})
            window = ""
    return plan, out


def grok_screen(exe: str, wait: float = 15) -> str:
    """What Grok's own window shows for /usage, read in a terminal nobody sees (tmux, with a server of its own that ends
    with this); "" when there is none. Its dashboard is opened, which starts no session and calls no model. Enter is
    pressed only when the command stands at its prompt, so no question of another screen is ever answered by it, but
    one: whether the folder is trusted, which is an empty one made here."""
    tmux = shutil.which("tmux")
    if not tmux:
        return ""
    folder = Path.home() / ".cache" / "sutradhar" / "look"
    folder.mkdir(parents=True, exist_ok=True)
    room = tempfile.TemporaryDirectory(prefix="sutradhar-look-")        # (its socket lies in it, and goes with it)
    base = [tmux, "-u", "-S", str(Path(room.name) / "s"), "-f", os.devnull]

    def do(*words: str) -> str:
        p = subprocess.run([*base, *words], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
                           stdin=subprocess.DEVNULL, cwd=folder, env=environment())
        return p.stdout if p.returncode == 0 else ""

    def until(seen) -> str:
        end = time.time() + wait
        while time.time() < end:
            shown = do("capture-pane", "-p", "-t", "look")
            if not shown or seen(shown):
                return shown                    # (no screen any more: it ended by itself)
            time.sleep(0.4)
        return ""

    asks = lambda s: "Do you trust" in s and "/sutradhar/look" in s
    ready = lambda s: bool(re.search(r"\u276f\s*(?:\u2502|$)", s, re.M))
    try:
        do("new-session", "-d", "-s", "look", "-x", "120", "-y", "45", exe, "dashboard")
        shown = until(lambda s: asks(s) or ready(s))
        if asks(shown):
            do("send-keys", "-t", "look", "y")
            shown = until(ready)
        if not shown or not ready(shown):
            return ""
        do("send-keys", "-t", "look", "-l", "/usage")
        if not until(lambda s: re.search(r"\u276f\s*/usage\s*(?:\u2502|$)", s, re.M)):
            return ""
        do("send-keys", "-t", "look", "Enter")
        return until(lambda s: grok_usage(s)[1])
    except (OSError, subprocess.SubprocessError):
        return ""
    finally:
        try:
            do("kill-server")
        except (OSError, subprocess.SubprocessError):
            pass
        room.cleanup()


def grok_says(exe: str) -> bool | None:
    """Whether `grok models` says it is signed in; None when it does not say."""
    code, out, err = ask([exe, "models"])
    said = clean(out + "\n" + err)
    return (False if re.search(r"not (?:authenticated|logged in|signed in)", said, re.I)
            else True if re.search(r"logged in|signed in", said, re.I) else None)


def look_grok(exe: str) -> dict:
    # Grok's sign-in is a ticket of a few hours that it renews by itself, in the first command after the ticket ran
    # out; that command still answers from the ticket it started with: "not logged in", while it is (1.3.4). So an
    # answer other than yes is asked for once more. A sign-in that has really ended says no both times.
    row = {"signed_in": grok_says(exe) or grok_says(exe)}
    if row["signed_in"]:
        # `grok usage` is its own command for this. Version 1.0.116 refuses it without its background service, so its
        # window is read then; a version that answers is read without one.
        code, out, err = ask([exe, "usage"], 30)
        plan, windows = grok_usage(out) if code == 0 else ("", [])
        if not windows:
            plan, windows = grok_usage(grok_screen(exe))
        if windows:
            row.update(plan=plan, windows=windows)
        else:
            row["usage_note"] = ("How much is used could not be read. Type /usage in its own window to see it" if shutil.which("tmux")
                                 else "How much is used is read only on a machine with tmux. Type /usage in its own window to see it")
    elif row["signed_in"] is None:
        row["problem"] = "it did not say whether it is signed in"
    return row


LOOKS = {"claude": look_claude, "codex": look_codex, "grok": look_grok}


# ---------------------------------------------------------------- versions

def number(v: str) -> tuple:
    return tuple(int(x) for x in v.split(".")) if EXACT.fullmatch(v or "") else ()


def newest(cli: str, exe: str) -> str:
    """The newest version its maker offers, or "" when that could not be learnt."""
    if cli == "grok":
        code, out, err = ask([exe, "update", "--check", "--json"])
        try:
            v = str(json.loads(out).get("latestVersion") or "")
        except (ValueError, AttributeError):
            return ""
        return v if EXACT.fullmatch(v) else ""
    channel = "latest"
    if cli == "claude":                     # the channel this machine follows, as the tool's own settings say
        try:
            channel = json.loads((Path.home() / ".claude" / "settings.json").read_text(encoding="utf-8")).get("autoUpdatesChannel") or "latest"
        except (OSError, ValueError, AttributeError):
            pass
    try:
        url = f"https://registry.npmjs.org/-/package/{PACKAGES[cli]}/dist-tags"
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "sutradhar"}), timeout=15) as r:
            tags = json.loads(r.read(2_000_000))
        v = str(tags.get(channel) or tags.get("latest") or "")
        return v if EXACT.fullmatch(v) else ""
    except (OSError, ValueError, AttributeError):
        return ""


def version_here(exe: str) -> str:
    m = VERSION.search(adapters.cli_version(exe))
    return m.group(0) if m else ""


def look(cli: str) -> dict:
    """All of it for one tool. Never raises: what could not be learnt is said as such."""
    try:
        exe = adapters.find(cli)
    except FileNotFoundError:
        return {"cli": cli, "installed": False}
    try:
        row = LOOKS[cli](exe)
    except Exception as e:                  # one tool's new output must not hide the others
        row = {"signed_in": None, "problem": f"what it said could not be read ({type(e).__name__})"}
    here, new = version_here(exe), newest(cli, exe)
    return {"cli": cli, "installed": True, "version": here, "newest": new,
            "behind": bool(number(new) and number(here) and number(new) > number(here)), **row}


# ---------------------------------------------------------------- sign in

class Ended(Exception):
    """The sign-in did not come about; the words are for him."""


def finished_words(text: str, secret: str = "") -> str:
    """The last line a tool said, for him: never with the code he gave it."""
    lines = [x.strip() for x in clean(text).splitlines() if x.strip()]
    last = re.sub(r"^Paste code here[^>]*>\s*", "", lines[-1]) if lines else ""
    if secret:
        last = last.replace(secret, "(the code)")
    return re.sub(r"https://\S+", "(its page)", last)[:300]


def wait_for_code(text: str) -> str:
    """A pasted code as the tool takes it: one line, nothing around it. "" when it cannot be one."""
    t = (text or "").strip()
    return t if 4 <= len(t) <= 2000 and re.fullmatch(r"[\x21-\x7e]+", t) else ""


LOOPBACK = ("127.0.0.1", "localhost")
SENT_BACK = ("code", "state", "error", "error_description")     # what a sign-in page sends back; nothing else is passed on
PATH = re.compile(r"/[A-Za-z0-9/_.-]{1,80}")


def back_door(page: str) -> tuple[int, str, str] | None:
    """For a sign-in page that ends at a listener the tool opens on its own machine: (the port of that listener, the
    path the browser is sent to, the mark of this sign-in). None when the page names no such listener."""
    try:
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(page or "").query)
        to, mark = urllib.parse.urlsplit(q["redirect_uri"][0]), q["state"][0]
        port = to.port or 0
    except (ValueError, KeyError, IndexError):
        return None
    if to.scheme != "http" or to.hostname not in LOOPBACK or not 1024 <= port <= 65535 or not PATH.fullmatch(to.path) or not 16 <= len(mark) <= 200:
        return None
    return port, to.path, mark


def callback_of(page: str, brought: str) -> tuple[int, str] | None:
    """The address his browser was sent to after signing in, checked against the page of the sign-in that waits: (the
    port of the tool's listener here, the request to make of it). None when it is not that sign-in's: another port,
    path or machine, or the mark of another sign-in. Only the code and the mark are passed on, written out again."""
    door, t = back_door(page), (brought or "").strip()
    if not door or not 10 < len(t) <= 6000 or re.search(r"[\s\"'<>\\]", t):
        return None
    try:
        got = urllib.parse.urlsplit(t if "://" in t else "http://" + t)
        if got.scheme != "http" or got.hostname not in LOOPBACK or got.port != door[0] or got.path != door[1] or got.username or got.password:
            return None
        sent = urllib.parse.parse_qs(got.query)
    except ValueError:
        return None
    mark = (sent.get("state") or [""])[0]
    # the maker's page may add a word of its own after the mark; the tool decides on that
    if not mark.startswith(door[2]) or len(mark) > len(door[2]) + 64 or not (sent.get("code") or sent.get("error")):
        return None
    return door[0], door[1] + "?" + sent_back(got.query)


def sent_back(query: str) -> str:
    """Of what a sign-in page sent a browser back with: the code and the mark (or its word for why not), written out
    again. Whatever else stood in the address goes no further than where it arrived."""
    try:
        sent = urllib.parse.parse_qs(query or "")
    except ValueError:
        return ""
    return urllib.parse.urlencode({k: sent[k][0][:4000] for k in SENT_BACK if sent.get(k)})


def hand_back(port: int, request: str, wait: float = 45) -> int:
    """Makes that request of the listener on this machine's own address and gives the number its answer starts with (0:
    no answer). Only the first line of the answer is read: what follows can name the new sign-in, which is the tool's
    to keep and not ours to see."""
    line = b""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
            s.settimeout(wait)
            s.sendall(f"GET {request} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode("ascii"))
            while not line.endswith(b"\n") and len(line) < 40:
                b = s.recv(1)
                if not b:
                    break
                line += b
    except (OSError, UnicodeError):
        pass
    m = re.match(rb"HTTP/1\.[01] (\d{3})\b", line)
    return int(m.group(1)) if m else 0


def sign_in_by_program(cli: str, argv: list[str], say, pasted, over) -> None:
    """A tool whose own sign-in command prints the address (and a short code to type there, or asks for the one the page
    gives). `say(url=..., code=..., paste=bool)` shows it to him; `pasted()` is the code he gave, or ""; `over()` is true
    when he stopped it or the time is up. Raises Ended when it did not come about."""
    kw = {"start_new_session": True} if os.name == "posix" else {
        "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    with tempfile.TemporaryDirectory() as tmp:
        p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=tmp,
                             env=environment(), **kw)
        got: list[bytes] = []

        def read() -> None:
            while True:
                b = os.read(p.stdout.fileno(), 4096)
                if not b:
                    return
                got.append(b)
        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        shown, given = False, ""
        try:
            while p.poll() is None:
                if over():
                    raise Ended("")
                text = clean(b"".join(got).decode("utf-8", "replace"))
                if not shown:
                    # an address is whole only when something follows it: the output comes in pieces
                    m = re.search(r"(https://\S+)\s", text)
                    code = re.search(r"^\s*([A-Z0-9]{4}-[A-Z0-9]{4,5})\s*$", text, re.M)
                    if m and (cli == "claude" or code):
                        url = makers_page(m.group(1))
                        if not url:
                            raise Ended("it gave an address that is not one of its maker's pages, so it was stopped")
                        say(url=url, code="" if cli == "claude" else code.group(1), paste=cli == "claude")
                        shown = True
                elif cli == "claude" and not given:
                    given = wait_for_code(pasted())
                    if given:
                        p.stdin.write(given.encode() + b"\n")
                        p.stdin.flush()
                time.sleep(0.3)
            reader.join(3)
            if p.returncode != 0:
                raise Ended(finished_words(b"".join(got).decode("utf-8", "replace"), given) or f"it ended with code {p.returncode}")
        except (OSError, ValueError):
            raise Ended("it ended before the sign-in was finished")
        finally:
            if p.poll() is None:
                adapters._kill_tree(p)
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                pass


def sign_in_codex(exe: str, say, pasted, over) -> None:
    """Codex's sign-in through its page in a browser. The page sends the browser to Codex's listener on this machine: a
    browser here ends it by itself; from anywhere else the address it was sent to is brought here (`pasted()`), once."""
    try:
        with CodexServer(exe) as s:
            d = s.call("account/login/start", {"type": "chatgpt"})
            url = makers_page(str(d.get("authUrl") or ""))
            if not url or not back_door(url):
                raise Ended("it gave an address that could not be read, so it was stopped")
            say(url=url, code="", paste=True, address=True)

            def leave() -> None:
                try:
                    s.call("account/login/cancel", {"loginId": d.get("loginId")}, 5)
                except RuntimeError:
                    pass
            handed = 0.0
            while True:
                if over():
                    leave()
                    raise Ended("")
                brought = "" if handed else pasted()
                if brought:
                    there, handed = callback_of(url, brought), time.time()
                    n = hand_back(*there) if there else 0
                    if n == 302:
                        # Codex has kept the sign-in and now sends the browser to its closing page, which ends its
                        # listener. That page is asked for plainly, without the address the answer named
                        hand_back(there[0], "/success", 10)
                    elif n != 200:          # 200 is its own page that says why not, and it then says so here too
                        leave()
                        raise Ended("Codex did not take that address. Start the sign-in again and paste the address your browser ends at")
                done = s.heard("account/login/completed", 1)
                if done is not None:
                    if not done.get("success"):
                        why = str(done.get("error") or "")
                        if handed and "exchange" in why.lower():
                            raise Ended("OpenAI did not accept that address: it is from an earlier sign-in, or was used already. Start the sign-in again")
                        raise Ended(finished_words(why) or "it was not completed")
                    return
                if handed and time.time() - handed > 60:
                    leave()
                    raise Ended("Codex took the address but did not say that the sign-in is complete")
    except (OSError, RuntimeError) as e:
        raise Ended(str(e)[:300])


def sign_in(cli: str, say, pasted, over) -> None:
    exe = adapters.find(cli)
    if cli == "codex":
        sign_in_codex(exe, say, pasted, over)
    else:
        sign_in_by_program(cli, [exe, "auth", "login", "--claudeai"] if cli == "claude" else [exe, "login", "--device-auth"],
                           say, pasted, over)


# ---------------------------------------------------------------- update

def update_argv(cli: str, exe: str, version: str = "") -> list[str] | None:
    """The tool's own command that updates it, or puts back `version`. None: it has no such command here."""
    if version and not EXACT.fullmatch(version):
        raise ValueError("not a version number")
    if not version:
        return [exe, "update"]
    if cli == "claude":
        return [exe, "install", version]
    if cli == "grok":
        return [exe, "update", "--version", version]
    import shutil
    npm = shutil.which("npm")
    return [npm, "install", "-g", f"{PACKAGES['codex']}@{version}"] if npm and "node_modules" in str(Path(exe).resolve()) else None


def update(cli: str, version: str = "", say=lambda **k: None, over=lambda: False, prove=None) -> dict:
    """Updates a tool (or puts back an earlier version) once no work of this runner is using it, then has the check
    before commands tested on it, as before any work. {"ok", "words", "before", "after", "proven"}."""
    exe = adapters.find(cli)
    argv, before = update_argv(cli, exe, version), version_here(exe)
    if argv is None:
        return {"ok": False, "words": "it has no command of its own to put an earlier version back on this machine", "before": before}
    with adapters.kept_free(cli, over, lambda n: say(state="waiting", jobs=n)) as free:
        if not free:
            return {"ok": False, "words": "", "before": before}
        say(state="working")
        code, out, err = ask(argv, UPDATE_FOR)
        exe = adapters.find(cli)
        after = version_here(exe)
    wanted = after == version if version else code == 0
    if code != 0 or not after or not wanted:
        return {"ok": False, "words": finished_words(out + "\n" + err) or f"it ended with code {code}", "before": before, "after": after}
    if after == before:
        return {"ok": True, "words": f"{before} is the newest", "before": before, "after": after, "proven": True}
    say(state="testing")
    why = (prove or (lambda c: ""))(cli)
    # refused for a limit or for credits: nothing was shown about the check, and it is tested before the next work
    waits = bool(why) and (adapters.proof_out_of_credits(why) or adapters.proof_at_limit(why) is not None)
    return {"ok": True, "words": "", "before": before, "after": after, "proven": None if waits else not why, "why": why[:300]}


# ---------------------------------------------------------------- the runner's loop

def one(api: Client, want: dict, log=print, prove=None) -> None:
    """One press of his: a sign-in or an update, from start to end, told to the console as it goes."""
    rid, cli, what = str(want.get("id") or ""), str(want.get("cli") or ""), str(want.get("what") or "")
    tell = lambda **d: api.call("POST", "/api/tools/said", {"id": rid, **d})
    if cli not in CLIS or what not in ("signin", "update"):
        tell(state="failed", words="this runner does not know how to do that")
        return
    until, stopped, code = time.time() + (SIGN_IN_FOR if what == "signin" else 12 * 3600), [False], [""]
    asked = [0.0]

    def look_back() -> None:
        """Every second and a half while he is at it: whether he stopped it, and the code he pasted."""
        if time.time() - asked[0] < 1.5:
            return
        asked[0] = time.time()
        try:
            d = api.call("POST", "/api/tools/ask", {"id": rid})
        except (ApiError, Offline) as e:
            # not reached for a moment, or a gateway in front of it answering for it: asked again. Refused: it is over
            stopped[0] = stopped[0] or (isinstance(e, ApiError) and e.status < 500)
            return
        stopped[0] = stopped[0] or bool(d.get("stop"))
        code[0] = str(d.get("code") or "") or code[0]

    def over() -> bool:
        look_back()
        return stopped[0] or time.time() > until

    log(f"tools: {what} of {cli} at the owner's press")
    try:
        if what == "signin":
            sign_in(cli, lambda **d: tell(state="yours", **d), lambda: code[0], over)
            row = look(cli)
            if row.get("signed_in") is False:
                raise Ended("it said it was done, but it is still not signed in")
            tell(state="done", row=row)
        else:
            got = update(cli, str(want.get("version") or ""), lambda **d: tell(**d), over, prove)
            if not got["ok"] and not got["words"]:
                raise Ended("")
            tell(state="done" if got["ok"] else "failed", row=look(cli), **{k: v for k, v in got.items() if k != "ok"})
        log(f"tools: {what} of {cli} ended")
    except Ended as e:
        late = not stopped[0] and time.time() > until
        tell(state="stopped" if not str(e) else "failed", words="the time for it ran out" if late and not str(e) else str(e))
        log(f"tools: {what} of {cli} did not finish")       # never the words: they are the tool's, on his page
    except FileNotFoundError as e:
        tell(state="failed", words=str(e)[:300])
    except ValueError as e:
        tell(state="failed", words=str(e)[:300])


CAUGHT = ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><title>Sutradhar</title>"
          "<body style='font:17px system-ui;margin:15vh auto;max-width:30em;padding:0 1em'><h1 style='font-size:1.3em'>%s</h1><p>%s</p>")


class Catcher:
    """While a sign-in on another machine waits for the address a browser is sent to: a listener on this machine's own
    address at the port that address names, so that a browser on this machine arrives somewhere. Of what arrives, the
    code and the mark are given to the console, which gives them to the machine that signs in, as if he had pasted
    them. Nothing of it is logged or kept, and it answers nothing but that one path. `api` is the console's client, or what gives one for each request."""

    def __init__(self, api, want: dict, host: str = "127.0.0.1"):
        rid, port, path = str(want["id"]), int(want["port"]), str(want["path"])
        if not 1024 <= port <= 65535 or not PATH.fullmatch(path):
            raise ValueError("not a listener to stand in for")
        left = [20]             # a sign-in brings one address; a page that guesses at this port does not get to ask the console all day

        class Asked(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a) -> None:      # the request line holds the code
                pass

            def do_GET(self) -> None:
                took, asked = False, urllib.parse.urlsplit(self.path)
                if asked.path == path and len(self.path) <= 6000 and left[0] > 0:
                    left[0] -= 1
                    try:
                        mine = api() if callable(api) else api
                        took = bool(mine.call("POST", "/api/tools/caught", {"id": rid, "address": f"http://127.0.0.1:{port}{path}?{sent_back(asked.query)}"}).get("ok"))
                    except (ApiError, Offline):
                        pass
                body = (CAUGHT % (("Sutradhar has it", "Go back to the Tools page: it finishes the sign-in by itself. You can close this tab.") if took else
                                  ("Sutradhar did not take that", "Go back to the Tools page and paste this page's address there, or start the sign-in again."))).encode()
                self.send_response(200 if took else 404)
                for k, v in (("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                             ("Referrer-Policy", "no-referrer"), ("Connection", "close")):
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

        class Listener(http.server.ThreadingHTTPServer):
            # Never beside the tool's own listener: where that stands, he pastes. On Windows the option that lets a
            # closed port be taken again at once also lets a second listener in beside the first, so it is off there
            allow_reuse_address = os.name == "posix"
            daemon_threads = True

        self.port, self.server = port, Listener((host, port), Asked)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.3}, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def run_forever(api: Client, name: str, log=print, stop: threading.Event | None = None, prove=None) -> None:
    """Asks the console every few seconds what the owner wants of this machine's tools: a look, a sign-in, an update.
    One at a time for each tool. Nothing here ever stops a runner."""
    told, busy, looking, catching = "", {}, [], {}
    stop = stop or threading.Event()

    def catch(wants: list) -> None:
        """Stands in, on this machine's own address, for the sign-ins of other machines that wait for a browser."""
        wants = {str(w.get("id")): w for w in wants[:3] if isinstance(w, dict)}
        for k in [k for k in catching if k not in wants]:
            catching.pop(k).close()
        for k, w in wants.items():
            if k not in catching:
                try:
                    catching[k] = Catcher((lambda: Client(api.w.name)) if isinstance(api, Client) else api, w)
                except (OSError, ValueError, KeyError, TypeError):
                    pass            # the port is taken, by the tool's own sign-in here perhaps: he pastes the address

    def guarded(want: dict) -> None:
        try:
            one(Client(api.w.name) if isinstance(api, Client) else api, want, log, prove)
        except (ApiError, Offline) as e:
            log(f"tools: the console could not be told ({e})")
        except Exception as e:
            log(f"tools: a press crashed ({type(e).__name__})")
            try:
                api.call("POST", "/api/tools/said", {"id": str(want.get("id")), "state": "failed", "words": "the runner met an error of its own"})
            except (ApiError, Offline):
                pass

    def looked(clis: list[str]) -> None:
        for cli in clis:
            try:
                api2 = Client(api.w.name) if isinstance(api, Client) else api
                api2.call("POST", "/api/tools/look", {"row": look(cli)})
            except (ApiError, Offline) as e:
                log(f"tools: what {cli} said could not be told ({e})")
            except Exception as e:
                log(f"tools: looking at {cli} crashed ({type(e).__name__})")

    while not stop.wait(EVERY):
        try:
            d = api.call("POST", "/api/tools/wanted", {})
            told = ""
        except (ApiError, Offline) as e:
            if str(e) != told:
                told = str(e)
                log(f"tools: the console could not be asked ({e}); will keep asking")
            catch([])
            continue
        catch(d.get("catch") if isinstance(d.get("catch"), list) else [])
        clis = [c for c in d.get("look") or [] if c in CLIS]
        if clis and not any(t.is_alive() for t in looking):
            looking = [threading.Thread(target=looked, args=(clis,), daemon=True)]
            looking[0].start()
        for want in (d.get("asks") or [])[:6]:
            cli = str(want.get("cli") or "")
            if cli in busy and busy[cli].is_alive():
                continue
            busy[cli] = threading.Thread(target=guarded, args=(want,), daemon=True)
            busy[cli].start()
    catch([])
