# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Agent profiles: one file per named agent, in `<NG_NEXT_SUTRADHAR_DATA>/agents/<name>.md`.

A named agent is a profile, not a standing session. A call to it starts fresh with this
profile, does the job and ends.

    ---
    name: example
    title: "What this agent is for, one line"
    cli: claude                 # which adapter runs it: claude | codex | grok
    model: ""                   # empty: the picker chooses by the work (docs/ROUTING.md); a model of this tool fixes it
    effort: ""                  # empty: the picker's, by the work; low | medium | high | xhigh | max fixes it
    mode: ""                    # the CLI's own permission or sandbox mode; empty means its default
    runner: runner-home         # which machine's runner takes its jobs
    cwd: "/path/the/cli/starts/in"
    rules: ["knowledge.md"]     # files in <NG_NEXT_SUTRADHAR_DATA>/rules loaded on every call
    lanes: ["engineering"]      # ticket lanes it covers
    chief: true                 # optional: the chief, first in the console, who hands work on (docs/CHIEF.md)
    ---
    The brief: who the agent is and how it works. Given to the model on every call.

Values are JSON strings and lists, as in ticket files. Standard library only.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def data_dir() -> Path:
    d = os.environ.get("NG_NEXT_SUTRADHAR_DATA")
    if not d:
        raise RuntimeError("NG_NEXT_SUTRADHAR_DATA is not set")
    return Path(d)


def base_dir() -> Path:
    """Where `agents/` and `rules/` are read from: the data folder on the server,
    the working copy on a machine that keeps one."""
    d = os.environ.get("NG_NEXT_SUTRADHAR_PROFILE_DIR")
    return Path(d) if d else data_dir()


@dataclass
class Profile:
    name: str
    title: str = ""
    cli: str = "claude"
    model: str = ""
    effort: str = ""                    # low, medium, high, xhigh or max; empty: the picker's, by the work (docs/ROUTING.md)
    mode: str = ""
    chief: bool = False
    runner: str = ""
    cwd: str = ""
    rules: list = field(default_factory=list)
    lanes: list = field(default_factory=list)
    brief: str = ""

    def rules_text(self) -> str:
        out = []
        for r in self.rules:
            p = base_dir() / "rules" / r
            if p.is_file():
                out.append(f"### Rule file: {r}\n\n{p.read_text(encoding='utf-8').strip()}")
            else:
                out.append(f"### Rule file: {r}\n\n(MISSING on this machine. Say so in your answer.)")
        return "\n\n".join(out)


def _value(raw: str):
    """One value of the header. A text in quotes or a list is JSON, and may be followed by a comment
    (` # ...`), as a bare word may."""
    raw = raw.strip()
    if raw[:1] in ('"', "["):
        value, end = json.JSONDecoder().raw_decode(raw)
        rest = raw[end:].strip()
        if rest and not rest.startswith("#"):
            raise ValueError(f"unexpected text after the value: {rest[:40]}")
        return value
    return raw.split(" #")[0].strip()


def load(path: Path) -> Profile:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
    if not m:
        raise ValueError(f"{path.name}: missing front matter")
    d = {}
    for line in m.group(1).split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        k, _, v = line.partition(":")
        d[k.strip()] = _value(v)
    name = d.get("name", "")
    if name != path.stem or not NAME.match(name):
        raise ValueError(f"{path.name}: name must equal the file name, lower case")
    known = {k: d[k] for k in ("title", "cli", "model", "effort", "mode", "runner", "cwd", "rules", "lanes") if k in d}
    if "chief" in d:
        known["chief"] = d["chief"] in (True, "true", "yes")
    return Profile(name=name, brief=m.group(2).strip(), **known)


def all_profiles() -> dict[str, Profile]:
    out = {}
    d = base_dir() / "agents"
    if d.is_dir():
        for p in sorted(d.glob("*.md")):
            try:
                pr = load(p)
                out[pr.name] = pr
            except Exception:
                continue
    return out


def unreadable() -> dict[str, str]:
    """Profile files that do not load, each with the reason. `all_profiles` leaves them out without a
    word, so that one bad file does not stop the rest; the check command shows them."""
    out = {}
    d = base_dir() / "agents"
    if d.is_dir():
        for p in sorted(d.glob("*.md")):
            try:
                load(p)
            except Exception as e:
                out[p.name] = f"{type(e).__name__}: {e}"[:160]
    return out
