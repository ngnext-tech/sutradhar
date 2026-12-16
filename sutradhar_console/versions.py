# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Which version runs where, and what each version brought (1.0.7).

The owner was told "both machines are on the new version" and had only the telling. This page shows it from what cannot
be told wrongly: each machine's own report (a runner says its version and the commit it was started from each time it
asks for work), and the history in the repository this console runs from. No agent writes anything shown here.

A version is every commit from the one that wrote its number into the VERSION file up to the next that did. Its words
are that first commit's message. When it reached a machine is taken from the note the machine's own runner signs on the
release's ticket when it starts again after a switch (`runner.report_switch`).
"""
from __future__ import annotations

import datetime as dt
import re
import threading

from sutradhar_agent import about

from . import commits

NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+){1,3}")
TRAILER = re.compile(r"^(?:[A-Z][a-z]+-)+[A-Za-z]+:\s")             # Co-Authored-By:, Signed-off-by:
ARRIVED = re.compile(r"^(\S+) started again after the switch: \S+ ([0-9][0-9.]*),.*?, commit ([0-9a-f]{40})\b", re.S)
_lock = threading.Lock()
_kept: dict = {}                     # the commit that runs -> its history


def paragraphs(body: str) -> list[str]:
    """A commit's message as paragraphs of whole lines, without its trailers."""
    out = []
    for block in re.split(r"\n\s*\n", (body or "").replace("\r", "").strip()):
        lines = [x.strip() for x in block.split("\n") if x.strip() and not TRAILER.match(x.strip())]
        if lines:
            out.append(" ".join(lines))
    return out


def history() -> list[dict]:
    """Every version in the repository this console runs from, newest first: {version, title, about, day, head, commits}.
    Empty when it runs from no repository, or git did not answer."""
    runs = about.commit()
    if not runs:
        return []
    with _lock:
        if runs not in _kept:
            got = _read(runs)
            if not got:
                return []               # not kept: asked again next time
            _kept.clear()
            _kept[runs] = got
        return _kept[runs]


def _read(runs: str) -> list[dict]:
    code, changed = commits._git("log", "--first-parent", "-p", "--format=%x1e%H", runs, "--", "VERSION")
    if code != 0:
        return []
    number = {}
    for entry in changed.split("\x1e")[1:]:
        sha, _, diff = entry.partition("\n")
        new = [x[1:].strip() for x in diff.splitlines() if x.startswith("+") and not x.startswith("+++")]
        if new and NUMBER.fullmatch(new[-1]):
            number[sha.strip()] = new[-1]
    code, log = commits._git("log", "--first-parent", "--format=%x1e%H%x1f%cI%x1f%s%x1f%b", runs)
    if code != 0:
        return []
    out, held = [], []
    for entry in log.split("\x1e")[1:]:
        parts = entry.split("\x1f")
        if len(parts) != 4:
            continue
        sha, day, title, body = (x.strip() for x in parts)
        held.append({"id": sha, "day": day, "title": title})
        if sha in number:
            v = number[sha]
            about_it = paragraphs(body)
            name = re.sub(rf"^(?:{about.NAME}\s+)?{re.escape(v)}\s*[:,]?\s*", "", title)
            if not name and about_it:                    # a message that opens with the number alone: its first sentence
                name = re.split(r"(?<=[.!?])\s", about_it[0], maxsplit=1)[0]
            out.append({"version": v, "title": name[:1].upper() + name[1:], "about": about_it,
                        "day": day, "head": held[0]["id"], "commits": held})
            held = []
    return out


def arrivals(notes: list[dict]) -> dict[str, list[dict]]:
    """commit -> the machines that started on it after a switch, first to last: [{runner, at}]. `notes` are events
    {writer, at, text}; one counts only when the runner it names wrote it, so no agent can say it for a machine."""
    out: dict[str, list[dict]] = {}
    for n in sorted(notes, key=lambda n: n["at"]):
        m = ARRIVED.match(n["text"] or "")
        if m and m.group(1) == n["writer"] and all(x["runner"] != n["writer"] for x in out.get(m.group(3), [])):
            out.setdefault(m.group(3), []).append({"runner": n["writer"], "at": n["at"]})
    return out


def verdict(machines: list[dict]) -> tuple[bool, str]:
    """(all is as it should be, the sentence that says so). Each machine: {name, version, commit, heard}; the console is
    the first. A machine nothing was heard from since the console started is never counted as being on the version."""
    me, rest = machines[0], machines[1:]
    silent = [m["name"] for m in rest if not m["heard"]]
    other = [m for m in rest if m["heard"] and (m["version"] != me["version"] or (m["commit"] and me["commit"] and m["commit"] != me["commit"]))]
    said = []
    if other:
        said.append("Not the same everywhere: " + ", ".join(
            f"{m['name']} runs {m['version'] or 'a version it does not say'}" + (
                " from another commit" if m["version"] == me["version"] else "") for m in other) + f"; the console runs {me['version']}.")
    if silent:
        said.append(f"Not known for {' and '.join(silent)}: no report since the console last started.")
    if said:
        return False, " ".join(said)
    if not rest:
        return True, f"The console runs {me['version']}. No runner has been seen."
    quiet = [m["name"] for m in rest if not m["commit"]]           # which commit is not known, and that is said
    return True, f"Every machine reports {me['version']}" + (
        f"; {' and '.join(quiet)} did not say from which commit." if quiet else ", the same commit." if me["commit"] else ".")


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)
