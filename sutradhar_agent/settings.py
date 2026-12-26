# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Settings: how an installation behaves, in one file its owner can read and change.

The file is `settings.json` in the private data folder (`NG_NEXT_SUTRADHAR_DATA`). Nothing about a
particular installation is in the repository. Every key has a default, so the file may hold
only what differs. For one value the order is:

1. an environment variable `NG_NEXT_SUTRADHAR_<KEY IN CAPITALS>` (for a service file or a test),
2. for a runner: `"runners": {"<runner name>": {"<key>": ...}}` in the file,
3. the key at the top of the file,
4. the default below.

The file is read again when it changes; no restart is needed for the keys read here. The
keys, what each does and who reads it are listed in `docs/SETTINGS.md`. A test fails if a
key is added here and not described there.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

DEFAULTS: dict = {
    # What the texts call the machine that holds the ledger and the console.
    "server_name": "the server",
    # Whether a model reads a command the check stopped once more before the owner is asked (docs/GATE.md, "The second
    # look"): what only reads, mentions an act or removes the agent's own temporary things then runs, and is listed.
    "second_look": "no",                # "yes" or "no"
    # Whether, in a step the owner approved, a command that differs from the one he saw runs without a new request when
    # two models agree that it is one of the acts he approved, on the same target (docs/GATE.md, "One allow for a job").
    "named_acts": "no",                 # "yes" or "no"
    # Whether a model reads what the owner writes on a request, so that words which change it hold the command back, and
    # words for the future are read back to him as a rule (docs/GATE.md, "Your words").
    "read_words": "yes",                # "yes" or "no"
    # The queue. Jobs wait only for jobs they are connected to; these are the limits on the rest.
    "per_agent": 2,                 # running jobs one agent may have at once
    "parallel": 2,                  # jobs one runner works on at once
    "job_timeout_seconds": 1800,    # how long one job may run before the runner stops it; 0 ("none"): no limit
    "long_job_minutes": 60,         # the owner is told once when a job has run this long (0: never), and can stop it
    "poll_seconds": 3.0,            # how often an idle runner asks for work
    # What the console does about work that is not moving.
    "stale_job_minutes": 3,         # a running job whose runner has not been heard from is put back
    "runner_quiet_seconds": 600,    # the owner is told when a runner has not asked for work this long while work waits
    "background_tell_after": 5,     # the owner is told when a piece of the console's own work failed this often in a row (0: never)
    # The named agent that reads what is about to go out to other people before the owner is asked.
    # No agent of that name: nothing is reviewed.
    "reviewer_agent": "reviewer",
    # Where a user of the console gets the source of the copy that is running: the "Source" link at the
    # foot of every page. Whoever runs a changed copy for other people sets it to where that source is.
    "source_url": "https://github.com/ngnext-tech/sutradhar",
    # Whether a runner copies the session transcripts of the model CLIs on its machine to the server:
    # "all", "none", or "ask", which means the owner has not answered yet and nothing is copied.
    # Each machine has its own file, so each machine has its own answer.
    "copy_transcripts": "ask",
    # Sites that nothing a runner starts may open from this machine, whatever the task: host names
    # with commas between them ("example.org, other.example"); a name covers its subdomains. "none"
    # means no site is named. Each machine has its own file, so each machine has its own list.
    "blocked_sites": "none",
    # Whether a fetch that gives a browser's name as its own (a user-agent of Firefox, Chrome and
    # the like on a command-line fetch) is refused. An agent's fetch says what it is.
    "refuse_browser_name": "yes",       # "yes" or "no"
    "questions_answer_first": "yes",    # "yes" or "no": an owner's message with "?" is answered, read-only (docs/QUESTIONS.md)
    # Whether pressing Answer on a ticket also sends his words to an agent who acts on them (the agent that last worked
    # the ticket, else the chief), or only records them.
    "answer_starts_work": "yes",        # "yes" or "no"
    "handoff_wakes_chief": "yes",       # "yes" or "no": handed work that ends is reported to the chief, who moves it on
    # Work another writer than the owner called (an agent's `sut call`, the chief's handoff) that ends well and leaves
    # its ticket open: the minutes its caller has to move the ticket on before it goes to the owner's Waiting list.
    # 0 ("none"): it goes to him at once, as before 0.9.89.
    "called_work_waits_minutes": 30,
    # Whether work that ends and leaves its ticket open, saying nothing of where it stands, goes to the chief first
    # (docs/INTAKE.md, section 5): the chief closes it, hands the next step on, or asks the owner. "no": it goes to the
    # owner's Waiting list, as before 1.3.2.
    "ended_work_to_chief": "yes",       # "yes" or "no"
    # Work an agent holds that nothing has moved for this many days is shown to the owner as stuck (the Work page).
    "stuck_after_days": 5,
    # "Later" on a ticket that waits on the owner takes it off his list for this many days; then it is back by itself.
    "later_days": 7,
    # How often the agents try to settle what a review said must be fixed, by themselves, before the owner is asked
    # (docs/REVIEW.md). 0: he is asked at once.
    "limit_moves_work": "no",       # at a limit: "no" holds the work, "model" goes on with another model of the same
                                    # subscription, "any" also with another tool (docs/SURVIVE.md)
    "fix_tries": 2,
    # The area (a ticket's lane) that holds Sutradhar's own work: its releases, its faults. Under Finished it stands
    # last and folded, so that the owner's own work is not buried under the tool's. Empty: no area is.
    "tool_area": "engineering",
    # Which model CLI does Sutradhar's own small jobs (splitting a long message into asks, choosing a
    # folder): "claude", "codex", or "ask", which means the owner has not chosen yet and those jobs are not
    # done: a message is handed to the agent whole. The tool that ran the installation is never assumed.
    "helper_tool": "ask",
    # Who reviews a release (docs/REVIEW.md): "auto" picks another tool that can run now, else another model
    # of the same tool, else the same model in a fresh session; or one tool by name. There is no "off".
    "review_with": "auto",
    # A change smaller than this many lines (outside documents; tests count) gets one pass with one question.
    "review_small_lines": 40,
    # The agent whose name a review runs under: its runner, its folder, its key. Its tool is chosen per review.
    "code_reviewer": "code-reviewer",
    # The commits a review may start from besides those a review already said ship for: where an installation's
    # reviews begin ("none" or commit ids with commas between them). docs/REVIEW.md.
    "review_baselines": "none",
    "model_never": "none",              # models the picker never chooses, with commas between them (docs/ROUTING.md)
    "fast_when": "never",               # "never", or "live": the faster speed when the owner waits on a message
    # When the work itself decides the tool (docs/ROUTING.md, "What the work needs"): "inputs" moves work to another
    # maker's tool only when it brings or asks for something (a video, a recording, a PDF) that no model of the agent's
    # own tool is said by its makers to take and a model of the other is; "strengths" also when the other's model has
    # more of the strengths the work points to; "never" keeps every agent on its own tool. The owner's choice for a
    # message, a routing rule of his and a model named in a profile always come first.
    "maker_by_need": "inputs",
    # The makers' tools work may be moved to that way: "all", or names with commas between them ("codex, grok").
    "makers_on": "all",
    # How many days between checks of the model catalog against the makers' own pages (the model watch routine, run
    # every day, starts its model only when this many days have passed or something changed on the machine).
    "model_catalog_every": 7,
    # Whether a runner sends a small test call to a tool that is out (of credits, past its reset, or broken), to know
    # by the tool's own report when it can run again (docs/ROUTING.md, "Whether a tool can run now").
    "probe_tools": "yes",               # "yes" or "no"
    # Minutes between those test calls, one after another while the tool stays out; the last repeats.
    "probe_minutes": "15, 30, 60, 120",
    # How often a runner asks the model CLIs on its machine what they are signed in as, until when, how much is used and
    # whether a newer version is out (docs/TOOLS.md). No model runs for it. 0: only when the Tools page is opened.
    "tools_look_hours": 6,
    # How many days before a sign-in ends the owner is told. 0: never.
    "signin_notice_days": 3,
    # Work nobody waits on (not the owner's own message) waits for its model's usage window to reset once the window
    # is this full, in percent, rather than start and use up the rest; no other model is chosen for it. The rest of
    # the window is the owner's. 0 (none): never waits (docs/ROUTING.md, "Whether a tool can run now").
    "window_wait_at": 90,
    # Which files on this machine its runner sends to the console when the owner, on a file's page, asks this machine
    # for one (docs/CONSOLE.md, "A file on another machine"): "work", from the home folder of the user the runner runs
    # as, from the folders of the agents that work on this machine and from the folders of the owner's cards for work
    # on it; "home", from that home folder only; "never", none. Whatever is set, a file in a hidden folder or whose
    # name says it holds a secret is never sent. Each machine has its own file, so each has its own answer.
    "files_from": "work",
    # Whether what the owner writes in a thread reaches the claude run that is at work there, while it works (docs/LIVE.md).
    # Each machine's own answer: the way in is proven per machine and version. "no": it is the next turn, as before.
    "live_runs": "no",                  # "yes" or "no"
}

COPY_ANSWERS = ("all", "none")
FILES_FROM = ("work", "home", "never")
HELPER_TOOLS = ("claude", "codex", "grok")
MAKER_BY_NEED = ("inputs", "strengths", "never")

_cache: dict = {"file": None, "mtime": None, "data": {}, "good": None, "error": ""}
LAST_READABLE = "last-readable.json"     # in settings-backups/: what a restart uses while the file is broken


def _file() -> Path | None:
    d = os.environ.get("NG_NEXT_SUTRADHAR_DATA")
    return Path(d) / "settings.json" if d else None


def load() -> dict:
    """The whole file, every block of it: the one read every reader of settings.json goes through.

    A file that cannot be read as it is (a hand edit left a stray comma, or its owner or mode changed) is never
    read as empty: an empty file means every default, and a default may open what the owner closed (a reviewer,
    a blocked site, the password sign-in). What was last read stands instead, from memory, or after a restart
    from the copy kept in settings-backups/, and unreadable() says why, for the console to show on every page."""
    f = _file()
    try:
        mtime = f.stat().st_mtime if f else None
    except OSError:
        mtime = None
    if f is None or mtime is None:
        _cache.update(file=str(f) if f else None, mtime=None, data={}, error="")
        return {}
    if _cache["file"] != str(f) or _cache["mtime"] != mtime:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("it does not hold an object")
        except (OSError, ValueError) as e:
            good = _cache["good"] if _cache["file"] == str(f) else None
            if good is None:
                try:
                    good = json.loads((f.parent / "settings-backups" / LAST_READABLE).read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    good = None
            _cache.update(file=str(f), mtime=mtime, data=good if isinstance(good, dict) else {},
                          error=f"{f} cannot be read as it is ({str(e)[:200]})")
            return _cache["data"]
        _cache.update(file=str(f), mtime=mtime, data=data, good=data, error="")
        _keep_readable(f, data)
    return _cache["data"]


def file_id() -> str:
    """Which settings file this process reads, as a short fingerprint of the machine and the path (the path itself
    stays on the machine). The console leaves out a runner that reads its own file: its own line covers that."""
    import hashlib
    import socket
    f = _file()
    if f is None:
        return ""
    try:
        where = str(f.resolve())
    except OSError:
        where = str(f)
    import uuid as _uuid                 # the network card's id: two machines cloned from one image still differ
    node = _uuid.getnode()
    card = "" if node >> 40 & 1 else str(node)      # the multicast bit marks a random id made when no card was found
    return hashlib.sha256(f"{socket.gethostname().lower()}\n{card}\n{where.lower()}".encode()).hexdigest()[:16]


def unreadable() -> str:
    """Why the settings file cannot be read, or "" when it can. While it cannot, load() gives what it last held."""
    load()
    return _cache["error"]


def _keep_readable(f: Path, data: dict) -> None:
    """A copy of the file as last read, for a restart while the file is broken. Written only when it differs."""
    kept = f.parent / "settings-backups" / LAST_READABLE
    try:
        if kept.is_file() and json.loads(kept.read_text(encoding="utf-8")) == data:
            return
        kept.parent.mkdir(exist_ok=True)
        tmp = kept.with_name(f".{LAST_READABLE}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, kept)
    except (OSError, ValueError):
        pass                    # a copy that cannot be kept costs only the restart case; reading goes on


def get(key: str, runner: str = ""):
    """One setting, of the type of its default."""
    default = DEFAULTS[key]
    data = load()
    runners = data.get("runners") if isinstance(data.get("runners"), dict) else {}
    mine = runners.get(runner) if runner and isinstance(runners.get(runner), dict) else {}
    for found in (os.environ.get("NG_NEXT_SUTRADHAR_" + key.upper()),
                  mine.get(key) if runner else None,
                  data.get(key)):
        if found is None or found == "":
            continue
        if key in NONE_IS_ZERO \
                and str(found).strip().lower() in ("none", "never", "no limit"):
            return 0                    # the words the page and this file take for "no limit", read as the parser reads them
        try:
            return type(default)(found)
        except (TypeError, ValueError):
            continue
    return default


def blocked_sites(runner: str = "") -> list[str]:
    """The host names nothing started by a runner may open from this machine. Lower case, no dots at the ends."""
    said = get("blocked_sites", runner)
    text = " ".join(said) if isinstance(said, (list, tuple)) else str(said)
    return sorted({h.strip(".").lower() for h in re.findall(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", text)})


def live_runs(runner: str = "") -> bool:
    """Whether claude runs on this machine are live (docs/LIVE.md)."""
    return str(get("live_runs", runner)).strip().lower() == "yes"


def questions_answer_first() -> bool:
    return str(get("questions_answer_first")).strip().lower() not in ("no", "false", "0", "off")


def answer_starts_work() -> bool:
    return str(get("answer_starts_work")).strip().lower() not in ("no", "false", "0", "off")


def handoff_wakes_chief() -> bool:
    return str(get("handoff_wakes_chief")).strip().lower() not in ("no", "false", "0", "off")


def ended_work_to_chief() -> bool:
    return str(get("ended_work_to_chief")).strip().lower() not in ("no", "false", "0", "off")


def refuse_browser_name(runner: str = "") -> bool:
    return str(get("refuse_browser_name", runner)).strip().lower() not in ("no", "false", "0", "off")


def server() -> str:
    """What the machine that holds the ledger is called in texts: "the server" unless its owner named it."""
    return str(get("server_name")).strip() or DEFAULTS["server_name"]


def Server() -> str:
    """The same, to start a sentence with."""
    s = server()
    return s[:1].upper() + s[1:]


def helper_tools(runner: str = "") -> list[str]:
    """The CLIs the owner chose for Sutradhar's own small jobs, in the order they are tried: the
    next is used only while the one before cannot answer (not installed, not proven, at its limit).
    Empty while there is no answer. Written as one name or several with commas: "codex, grok"."""
    said = get("helper_tool", runner)
    names = said if isinstance(said, (list, tuple)) else str(said or "").replace(";", ",").split(",")
    return list(dict.fromkeys(n.strip().lower() for n in names if n.strip().lower() in HELPER_TOOLS))


def helper_tool(runner: str = "") -> str:
    """The first CLI the owner chose for Sutradhar's own small jobs, or "" while there is no answer."""
    tools = helper_tools(runner)
    return tools[0] if tools else ""


def makers_on(runner: str = "") -> list[str]:
    """The makers' tools work may be moved to when the work itself decides the tool (`maker_by_need`), in the order
    the tools are known; a name that is no tool is left out."""
    said = str(get("makers_on", runner) or "").lower()
    if said.strip() == "all":
        return list(HELPER_TOOLS)
    names = [n.strip() for n in said.replace(";", ",").split(",")]
    return [t for t in HELPER_TOOLS if t in names]


def maker_by_need(runner: str = "") -> str:
    said = str(get("maker_by_need", runner) or "").strip().lower()
    return said if said in MAKER_BY_NEED else "never"       # a value that cannot be read moves nothing


def probe_minutes(runner: str = "") -> list[int]:
    """The waits between test calls to a tool that is out, in minutes; the last repeats. A value that cannot be read
    is the default's."""
    try:
        return [int(m) for m in parse("probe_minutes", str(get("probe_minutes", runner))).split(", ")]
    except ValueError:
        return [int(m) for m in DEFAULTS["probe_minutes"].split(", ")]


def probes_on(runner: str = "") -> bool:
    return str(get("probe_tools", runner)).strip().lower() != "no"


def files_from(runner: str = "") -> str:
    """Which files this machine's runner sends to the console when the owner asks for one: "work", "home" or
    "never". A word this code does not know sends nothing."""
    said = str(get("files_from", runner)).strip().lower()
    return said if said in FILES_FROM else "never"


def copy_transcripts(runner: str = "") -> str:
    """What the owner of this machine said about copying its session transcripts to the server:
    "all" or "none". Anything else, a word this code does not know included, is "ask": the owner
    has not answered, and nothing is copied until they do."""
    said = str(get("copy_transcripts", runner)).strip().lower()
    return said if said in COPY_ANSWERS else "ask"


# ---------------------------------------------------------------- changing a setting

WHOLE_NUMBERS = ("per_agent", "parallel", "job_timeout_seconds", "stale_job_minutes", "runner_quiet_seconds", "review_small_lines",
                 "long_job_minutes", "model_catalog_every", "called_work_waits_minutes", "stuck_after_days", "later_days", "fix_tries",
                 "tools_look_hours", "signin_notice_days", "background_tell_after")
# Where "none" (kept as 0) means no limit, or never.
LIMIT_MOVES = ("no", "model", "any")
NONE_IS_ZERO = ("job_timeout_seconds", "long_job_minutes", "window_wait_at", "called_work_waits_minutes", "fix_tries",
                "tools_look_hours", "signin_notice_days", "background_tell_after")
REVIEW_WITH = ("auto", "claude", "codex", "grok")
KEPT_COPIES = 30
# The largest whole number a setting takes: far beyond any sensible value, and within what the database can count in
# minutes or seconds (a larger one was stored and then broke the sweep that reads it).
MOST_WHOLE = 100_000_000
# How a refusal names what failed: the folder of kept copies or the record of changes, not always the settings file.
KEPT_WORDS = "the folder of kept copies"
RECORD_WORDS = "the record of changes"


def plain_number(t: str) -> bool:
    """Whether a typed value is a whole number in plain digits, 0 to 9, at most twelve of them: what int() reads.
    Not isdigit(): a superscript two is a digit to it and no number to int(), so the pair "isdigit(), then int()"
    fails on it with Python's own words in place of the sentence a refusal owes him (a fix-check of 0.9.89)."""
    return bool(re.fullmatch(r"[0-9]{1,12}", t))


def parse(key: str, text: str):
    """The value the owner typed for one setting, checked, in the form the file keeps it.
    Raises ValueError with a sentence the owner can read when it cannot be used."""
    if key not in DEFAULTS:
        raise ValueError(f"there is no setting {key!r}")
    t = " ".join(str(text).split())
    if key in NONE_IS_ZERO \
            and t.lower() in ("none", "0", "never", "no limit"):
        return 0
    if key == "window_wait_at":
        if not plain_number(t.rstrip("%").strip()) or not 50 <= int(t.rstrip("%").strip()) <= 100:
            raise ValueError("a whole number of percent from 50 to 100, or none")
        return int(t.rstrip("%").strip())
    if key in WHOLE_NUMBERS:
        if not plain_number(t) or not 1 <= int(t) <= MOST_WHOLE:
            raise ValueError(f"a whole number from 1 to {MOST_WHOLE:,}")
        return int(t)
    if key == "poll_seconds":
        try:
            n = float(t)
        except ValueError:
            raise ValueError("a number of seconds, such as 3 or 0.5") from None
        if not 0.2 <= n <= 3600:
            raise ValueError("a number of seconds from 0.2 to 3600")
        return n
    word = t.lower()
    if key == "copy_transcripts":
        if word not in COPY_ANSWERS + ("ask",):
            raise ValueError("all, none or ask")
        return word
    if key == "limit_moves_work":
        if word not in LIMIT_MOVES:
            raise ValueError(", ".join(LIMIT_MOVES[:-1]) + " or " + LIMIT_MOVES[-1])
        return word
    if key == "files_from":
        if word not in FILES_FROM:
            raise ValueError(", ".join(FILES_FROM[:-1]) + " or " + FILES_FROM[-1])
        return word
    if key in ("refuse_browser_name", "questions_answer_first", "live_runs", "answer_starts_work", "probe_tools", "handoff_wakes_chief", "ended_work_to_chief",
               "second_look", "named_acts", "read_words"):
        if word not in ("yes", "no"):
            raise ValueError("yes or no")
        return word
    if key == "model_never":
        if word == "none":
            return word
        names = [n.strip() for n in word.replace(";", ",").split(",") if n.strip()]
        if not names or any(not re.fullmatch(r"[a-z0-9][a-z0-9.\-]{0,40}", n) for n in names):
            raise ValueError("model names with commas between them, such as gpt-6-astra, or none")
        return ", ".join(dict.fromkeys(names))
    if key == "probe_minutes":
        steps = [x for x in re.split(r"[,\s]+", word) if x]
        if not steps or len(steps) > 8 or any(not plain_number(x) or not 1 <= int(x) <= 10080 for x in steps):
            raise ValueError("up to eight whole numbers of minutes from 1 to 10080 with commas between them, such as 15, 30, 60, 120")
        return ", ".join(str(int(x)) for x in steps)
    if key == "fast_when":
        if word not in ("never", "live"):
            raise ValueError("never or live")
        return word
    if key == "maker_by_need":
        if word not in MAKER_BY_NEED:
            raise ValueError(", ".join(MAKER_BY_NEED[:-1]) + " or " + MAKER_BY_NEED[-1])
        return word
    if key == "makers_on":
        if word == "all":
            return word
        names = [n.strip() for n in word.replace(";", ",").split(",") if n.strip()]
        wrong = [n for n in names if n not in HELPER_TOOLS]
        if not names or wrong:
            raise ValueError("all, or names from " + ", ".join(HELPER_TOOLS) + " with commas between them")
        return ", ".join(dict.fromkeys(names))
    if key == "review_with":
        if word not in REVIEW_WITH:
            raise ValueError("auto, or one of " + ", ".join(REVIEW_WITH[1:]))
        return word
    if key == "review_baselines":
        if word == "none":
            return word
        ids = re.findall(r"[0-9a-f]{40}", word)
        if not ids or len(ids) != len([x for x in re.split(r"[,\s]+", word) if x]):
            raise ValueError("full commit ids (40 hex characters) with commas between them, or none")
        return ", ".join(dict.fromkeys(ids))
    if key == "code_reviewer":
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,29}", word):
            raise ValueError("the name of an agent")
        return word
    if key == "helper_tool":
        if word == "ask":
            return word
        names = [n.strip() for n in word.replace(";", ",").split(",") if n.strip()]
        wrong = [n for n in names if n not in HELPER_TOOLS]
        if not names or wrong:
            raise ValueError("one or more of " + ", ".join(HELPER_TOOLS) + " with commas between them, or ask"
                             + (f" ({', '.join(wrong)} is not one)" if wrong else ""))
        return ", ".join(dict.fromkeys(names))
    if key == "blocked_sites":
        if word == "none":
            return word
        hosts = list(dict.fromkeys(h.strip(".").lower() for h in re.findall(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", t)))
        if not hosts:
            raise ValueError("host names with commas between them, such as example.org, or none")
        return ", ".join(hosts)
    if key == "source_url":
        if not re.fullmatch(r"https?://[^\s\"'<>]+", t):
            raise ValueError("an address that starts with https://")
        return t
    if not t or len(t) > 80:
        raise ValueError("a short name, 1 to 80 characters")
    return t


def _raw(f: Path) -> dict:
    """The file as it is on disk now. A file that cannot be read is never written over."""
    if not f.is_file():
        return {}
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except OSError as e:                        # its owner or mode changed: refused like a broken file, never a 500
        raise ValueError(f"the service may not read it: {e.strerror or e}") from None
    if not isinstance(data, dict):
        raise ValueError("settings.json does not hold an object")
    return data


CHANGING = threading.Lock()     # one change at a time in this process: two saves at once must not lose one


def change(key: str, value, runner: str = "", who: str = "owner") -> bool:
    with CHANGING:
        return _change(key, value, runner, who)


def _change(key: str, value, runner: str = "", who: str = "owner") -> bool:
    """Set one setting in this machine's file, or take it out when value is None (the value then comes
    from the top of the file or the default). For a runner it goes under "runners". The file as it was
    is kept in settings-backups/ first, the new file replaces the old in one step, and the change is
    written to settings-backups/changes.jsonl. Returns whether anything changed."""
    f = _file()
    if f is None:
        raise ValueError("no data folder: NG_NEXT_SUTRADHAR_DATA is not set")
    if key not in DEFAULTS:
        raise ValueError(f"there is no setting {key!r}")
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        value = parse(key, str(value))      # every way in checks the value as the Settings page does
    try:
        data = _raw(f)
    except ValueError as e:
        raise ValueError(f"{f} cannot be read as it is ({e}); it is not written over") from None
    place = data
    if runner:
        if not isinstance(data.setdefault("runners", {}), dict):
            raise ValueError(f"runners in {f} is not an object; it is not written over")
        place = data["runners"].setdefault(runner, {})
        if not isinstance(place, dict):
            raise ValueError(f"runners.{runner} in {f} is not an object; it is not written over")
    before = place.get(key)
    if value is None:
        if key not in place:
            return False
        del place[key]
        if runner and not place:
            del data["runners"][runner]
            if not data["runners"]:
                del data["runners"]
    elif before == value:
        return False
    else:
        place[key] = value
    stamp = time.strftime("%Y%m%d-%H%M%S")
    kept = f.parent / "settings-backups"
    log = kept / "changes.jsonl"
    try:                                        # the record is opened first: a save it cannot record is refused before
        kept.mkdir(exist_ok=True)               # any copy is made or an older one pushed out
    except OSError as e:
        raise ValueError(f"{KEPT_WORDS} {kept} cannot be made ({e.strerror or e}); the file is not written over") from None
    try:
        record = log.open("a", encoding="utf-8")
    except OSError as e:
        raise ValueError(f"{RECORD_WORDS} {log} cannot be written ({e.strerror or e}); the file is not written over") from None
    tmp = f.with_name(f".settings.json.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    copy, done = None, False
    try:
        if f.is_file():
            try:
                copy = kept / f"settings.json.{stamp}.{time.time_ns() % 10**9:09d}"   # several in one second: each kept
                shutil.copy2(f, copy)
            except OSError as e:
                raise ValueError(f"{KEPT_WORDS} {kept}: the copy kept before a change cannot be written there "
                                 f"({e.strerror or e}); the file is not written over") from None
        try:
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except OSError as e:
            tmp.unlink(missing_ok=True)
            raise ValueError(f"{f} cannot be written ({e.strerror or e}); it is not written over") from None
        # The change is recorded before it takes effect, and the record is taken back if it then does not: a change
        # is never in force unrecorded, and never recorded unmade.
        at = record.tell()
        try:
            rid = uuid.uuid4().hex
            record.write(json.dumps({"id": rid, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "who": who,
                                     "key": key, "runner": runner, "before": before, "after": value, "marks": 1},
                                    ensure_ascii=False) + "\n")
            record.flush()
        except OSError as e:
            tmp.unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                record.truncate(at)
            raise ValueError(f"{RECORD_WORDS} {log} cannot be written ({e.strerror or e}); the file is not written over") from None
        try:
            os.replace(tmp, f)
        except OSError as e:
            tmp.unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                record.truncate(at)
            raise ValueError(f"{f} cannot be written ({e.strerror or e}); it is not written over") from None
        _cache["mtime"] = None
        done = True
        # The file now holds it: said in the record, so a value changed later by hand is never taken for a save that
        # was not written. A mark that cannot be written leaves the change in force, said as either of the two.
        with contextlib.suppress(OSError):
            record.write(json.dumps({"written": rid}) + "\n")
            record.flush()
        # Only now are the oldest kept copies let go: a refused save never pushed one out.
        with contextlib.suppress(OSError):
            for old in sorted(kept.glob("settings.json.*"))[:-KEPT_COPIES]:
                old.unlink()
    finally:
        with contextlib.suppress(OSError):
            record.close()
        if not done and copy is not None:       # a refused save leaves no copy of its own: refusals never pile up
            with contextlib.suppress(OSError):
                copy.unlink()
    return True


def changes(n: int | None = 15) -> list[dict]:
    """The latest changes made through change(), newest first; all of them when n is None."""
    f = _file()
    log = f.parent / "settings-backups" / "changes.jsonl" if f else None
    if not log or not log.is_file():
        return []
    out, written = [], set()
    for line in log.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and "written" in r:
            written.add(str(r["written"]))
        elif isinstance(r, dict):
            out.append(r)
    # Whether the record proves its save was written (the mark after the file was replaced). Without the mark nothing
    # is proved either way: the save may have been cut off, or the mark itself (the process stopped between the file
    # and the mark, or the mark could not be written); so only a proved save names its cause.
    for r in out:
        r["written"] = str(r.get("id")) in written
    # Whether each change is held: the next change of the same setting started from it (later), or, for the last one,
    # the file holds it now. One that is not is shown as not held, never as a change in force. Why is not known here:
    # its save may have been cut off before the file was replaced, or the file changed outside the page (a hand edit)
    # after it; the record of the one and the other is the same, so the page says both, never one of them.
    data = load()
    runners = data.get("runners") if isinstance(data.get("runners"), dict) else {}
    later: dict = {}
    for r in reversed(out):
        place = (runners.get(r.get("runner")) or {}) if r.get("runner") else data
        which = (r.get("key"), r.get("runner") or "")
        after = r.get("after")
        r["later"] = which in later
        if which in later:
            r["made"] = later[which] == after
        else:
            r["made"] = (place.get(r.get("key")) if isinstance(place, dict) else None) == after
        later[which] = r.get("before")
    out = out[-n:] if n else out
    return out[::-1]


def for_runner(runner: str) -> dict:
    """On the server: the values set for one runner, which the runner copies into its own machine's file."""
    runners = load().get("runners")
    own = runners.get(runner) if isinstance(runners, dict) else None
    return {k: v for k, v in own.items() if k in DEFAULTS} if isinstance(own, dict) else {}


def take_for_runner(runner: str, values: dict, taken: list) -> list:
    """On a runner's machine: make its own file hold the values the server keeps for it. A key is taken
    out again only if it came from the server before (taken), so a value set here by hand stays until
    the same key is set for this runner on the server. Returns the keys now taken from the server."""
    for key, value in values.items():
        if key in DEFAULTS:
            change(key, value, runner, who="server")
    for key in taken:
        if key not in values and key in DEFAULTS:
            change(key, None, runner, who="server")
    return sorted(k for k in values if k in DEFAULTS)


# ---------------------------------------------------------------- the console installed on this machine

CONSOLE_UNIT = Path("/etc/systemd/system/sutradhar-console.service")


def listens(unit_text: str) -> tuple[str, str]:
    """(address, port) an installed console service listens on; empty strings when the text does not say."""
    host = re.search(r"^ExecStart=.* --host (\S+)", unit_text, re.M)
    port = re.search(r"^ExecStart=.* --port (\d+)", unit_text, re.M)
    return (host.group(1) if host else "", port.group(1) if port else "")


def local_url(unit_text: str) -> str:
    """Where a console installed on this machine is reached from this machine."""
    host, port = listens(unit_text)
    if host in ("", "0.0.0.0"):
        host = "127.0.0.1"
    return f"http://{host}:{port or '8747'}"


def installed_console_url() -> str:
    """On the server itself: the address of the console service installed there, read from its unit
    file, so that nobody has to be told a port a second time. Empty on a machine with no such service."""
    try:
        return local_url(CONSOLE_UNIT.read_text(encoding="utf-8"))
    except OSError:
        return ""

