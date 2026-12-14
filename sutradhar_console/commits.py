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
import time
from pathlib import Path

from sutradhar_agent import about

REPO = Path(__file__).resolve().parent.parent
ID = re.compile(r"[0-9a-f]{10,40}")
UP_TO = 30                       # ids in one question
_lock = threading.Lock()
_known: dict = {}                # (the commit that runs, id as asked) -> the answer
_missed: dict = {}               # (the commit that runs, id as asked) -> when it was last found not to be here
MISSED_FOR = 60                  # seconds an id that is not here is not asked of git again: a page of thousands of
                                 # ids that are no commits (a report full of checksums) must not start git for each,
                                 # at every opening


def _git(*args: str) -> tuple[int | None, str]:
    """(git's own answer, what it printed); None when git could not be asked or did not answer in time."""
    try:
        out = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.SubprocessError):
        return None, ""
    return out.returncode, out.stdout


def named(asked: list[str]) -> dict[str, dict]:
    """For each id this checkout holds: {"id": the whole id, "version": what its VERSION file says, "day": the
    commit's day and time (ISO), "state": "runs" (it is what runs here) | "in" (it is in what runs here) | "apart"
    (it is not) | "" (that could not be found out just now)}. An id it does not hold is left out."""
    runs = about.commit()
    out: dict[str, dict] = {}
    if not runs:
        return out                 # not a checkout (installed from an archive): nothing can be said, and nothing is
    for raw in asked[:UP_TO]:
        short = str(raw).strip().lower()
        if not ID.fullmatch(short):
            continue
        with _lock:
            got = _known.get((runs, short))
            if got is None and time.monotonic() - _missed.get((runs, short), -MISSED_FOR) >= MISSED_FOR:
                got = _one(runs, short)
                # kept only when it is whole (its version read, its place known): a question git did not answer is
                # asked again. One that is not here is asked for again after a minute: it may arrive.
                if got and got["state"] and got["version"]:
                    if len(_known) > 4000:
                        _known.clear()
                    _known[(runs, short)] = got
                elif not got:
                    if len(_missed) > 8000:
                        _missed.clear()
                    _missed[(runs, short)] = time.monotonic()
        if got:
            out[short] = got
    return out


def _one(runs: str, short: str) -> dict | None:
    code, seen = _git("show", "-s", "--format=%H%x1f%cI", f"{short}^{{commit}}")
    parts = seen.strip().split("\x1f")
    # the id of the commit itself, as written: git also reads the id of a tag and answers with the commit it points
    # to, and the page would then show, and copy, another id than the one the agent wrote
    if code != 0 or len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{40}", parts[0]) or not parts[0].startswith(short):
        return None
    whole, day = parts
    version = _git("show", f"{whole}:VERSION")[1].strip().splitlines()
    if whole == runs:
        state = "runs"
    else:
        # git says 0 for "is part of it" and 1 for "is not"; anything else is no answer, and none is given
        state = {0: "in", 1: "apart"}.get(_git("merge-base", "--is-ancestor", whole, runs)[0], "")
    return {"id": whole, "version": version[0][:20] if version else "", "day": day, "state": state}
