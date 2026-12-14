# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A commit of this program, said as a person would say it.

An agent writes a commit as its id, which is the only thing that cannot be wrong about it. A reader who is not a
programmer can do nothing with forty characters. The console therefore says, beside the id and from the repository
itself: which version the commit carries, its day and time, and whether it is what runs here, is in what runs here,
or is not. Nothing here is written by an agent, and nothing is guessed: a commit this checkout does not hold is not
named at all, and the page goes on showing its id.

Two commits can carry the same version (a change built and left out of a release carries the version of the one that
shipped; work on the next version carries the last one's number until its own is written). So the version is never
shown alone: the day and time stand with it, and "not in what runs here" marks the one that was left out. The place
of a commit among "the changes of its version" is not said: the first cut of this did say it, and called the commit a
release had shipped as "change 11 of 23", the twelve after it being the next version's first work. The id itself
always stays a press away, and it is what an approval or a switch is given.
"""
from __future__ import annotations

import re
import subprocess
import threading
from pathlib import Path

from sutradhar_agent import about

REPO = Path(__file__).resolve().parent.parent
ID = re.compile(r"[0-9a-f]{10,40}")
UP_TO = 30                       # ids in one question
_lock = threading.Lock()
_known: dict = {}                # (the commit that runs, id as asked) -> the answer, or None


def _git(*args: str) -> tuple[bool, str]:
    try:
        out = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.SubprocessError):
        return False, ""
    return out.returncode == 0, out.stdout


def named(asked: list[str]) -> dict[str, dict]:
    """For each id this checkout holds: {"id": the whole id, "version": what its VERSION file says, "day": the
    commit's day and time (ISO), "state": "runs" (it is what runs here) | "in" (it is in what runs here) | "apart"
    (it is not)}. An id it does not hold is left out."""
    runs = about.commit()
    out: dict[str, dict] = {}
    if not runs:
        return out                 # not a checkout (installed from an archive): nothing can be said, and nothing is
    for raw in asked[:UP_TO]:
        short = str(raw).strip().lower()
        if not ID.fullmatch(short):
            continue
        with _lock:
            if (runs, short) not in _known:
                _known[(runs, short)] = _one(runs, short)
                if len(_known) > 4000:
                    for k in list(_known)[:2000]:
                        _known.pop(k, None)
            got = _known[(runs, short)]
        if got:
            out[short] = got
    return out


def _one(runs: str, short: str) -> dict | None:
    ok, seen = _git("show", "-s", "--format=%H%x1f%cI", f"{short}^{{commit}}")
    parts = seen.strip().split("\x1f")
    if not ok or len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{40}", parts[0]):
        return None
    whole, day = parts
    version = _git("show", f"{whole}:VERSION")[1].strip().splitlines()
    state = "runs" if whole == runs else "in" if _git("merge-base", "--is-ancestor", whole, runs)[0] else "apart"
    return {"id": whole, "version": version[0][:20] if version else "", "day": day, "state": state}
