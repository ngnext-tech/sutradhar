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

import json
import os
import re
from pathlib import Path

DEFAULTS: dict = {
    # What the texts call the machine that holds the ledger and the console.
    "server_name": "the server",
    # The queue. Jobs wait only for jobs they are connected to; these are the limits on the rest.
    "per_agent": 2,                 # running jobs one agent may have at once
    "parallel": 2,                  # jobs one runner works on at once
    "job_timeout_seconds": 1800,    # how long one job may run before the runner stops it
    "poll_seconds": 3.0,            # how often an idle runner asks for work
    # What the console does about work that is not moving.
    "stale_job_minutes": 3,         # a running job whose runner has not been heard from is put back
    "runner_quiet_seconds": 600,    # the owner is told when a runner has not asked for work this long while work waits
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
    # Which model CLI does Sutradhar's own small jobs (splitting a long message into asks, choosing a
    # folder): "claude", "codex", or "ask", which means the owner has not chosen yet and those jobs are not
    # done: a message is handed to the agent whole. The tool that ran the installation is never assumed.
    "helper_tool": "ask",
}

COPY_ANSWERS = ("all", "none")
HELPER_TOOLS = ("claude", "codex", "grok")

_cache: dict = {"file": None, "mtime": None, "data": {}}


def _file() -> Path | None:
    d = os.environ.get("NG_NEXT_SUTRADHAR_DATA")
    return Path(d) / "settings.json" if d else None


def load() -> dict:
    """The file's content, or {} when there is none or it cannot be read."""
    f = _file()
    try:
        mtime = f.stat().st_mtime if f else None
    except OSError:
        mtime = None
    if f is None or mtime is None:
        return {}
    if _cache["file"] != str(f) or _cache["mtime"] != mtime:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        _cache.update(file=str(f), mtime=mtime, data=data if isinstance(data, dict) else {})
    return _cache["data"]


def get(key: str, runner: str = ""):
    """One setting, of the type of its default."""
    default = DEFAULTS[key]
    data = load()
    for found in (os.environ.get("NG_NEXT_SUTRADHAR_" + key.upper()),
                  ((data.get("runners") or {}).get(runner) or {}).get(key) if runner else None,
                  data.get(key)):
        if found is None or found == "":
            continue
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


def copy_transcripts(runner: str = "") -> str:
    """What the owner of this machine said about copying its session transcripts to the server:
    "all" or "none". Anything else, a word this code does not know included, is "ask": the owner
    has not answered, and nothing is copied until they do."""
    said = str(get("copy_transcripts", runner)).strip().lower()
    return said if said in COPY_ANSWERS else "ask"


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

