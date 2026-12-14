# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Platform profiles: how a post for one place is drafted and checked (docs/PLATFORMS.md).

One file per place the owner posts to, in `<NG_NEXT_SUTRADHAR_DATA>/platforms/<name>.md`:

    ---
    name: example-network
    title: "Posts for the example network"
    draft: grok                 # the tool that writes the draft: claude | codex | grok
    draft_model: ""             # empty: the picker's model for that tool; else a model of that tool
    check: claude               # the tool that reads the draft before the owner does: another maker than the drafter
    check_model: ""
    looks_for: ["what the check reads the draft for, one line each"]
    ---
    The voice: how the owner sounds in this place, what he never says there. Given to the drafter and the checker.

The platform and its context decide who drafts and who checks, not one model's price or name (the owner's word of
13 Dec 2026). The check is always by another maker than the draft: a draft is not judged by the model that wrote it.
Neither posts anything: the draft and the check's verdict go on the ticket, and the ticket to the owner.

Values are JSON strings and lists, as in agent profiles. Standard library only.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import profiles, settings

NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
TOOLS = settings.HELPER_TOOLS


@dataclass
class Platform:
    name: str
    title: str = ""
    draft: str = ""
    draft_model: str = ""
    check: str = ""
    check_model: str = ""
    looks_for: list = field(default_factory=list)
    voice: str = ""


def folder() -> Path:
    return profiles.base_dir() / "platforms"


def load(path: Path) -> Platform:
    """One platform profile, or ValueError with the reason it cannot be used. A profile whose check is by the maker
    that drafts, or that says nothing of what the check looks for, is refused: it would be a check in name only."""
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
    if not m:
        raise ValueError(f"{path.name}: missing front matter")
    d = {}
    for line in m.group(1).split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        k, _, v = line.partition(":")
        d[k.strip()] = profiles._value(v)
    name = d.get("name", "")
    if name != path.stem or not NAME.match(str(name)):
        raise ValueError(f"{path.name}: name must equal the file name, lower case")
    pf = Platform(name=name, voice=m.group(2).strip(),
                  **{k: d[k] for k in ("title", "draft", "draft_model", "check", "check_model", "looks_for") if k in d})
    pf.draft, pf.check = str(pf.draft).strip().lower(), str(pf.check).strip().lower()
    pf.draft_model, pf.check_model = str(pf.draft_model).strip().lower(), str(pf.check_model).strip().lower()
    for what, tool in (("draft", pf.draft), ("check", pf.check)):
        if tool not in TOOLS:
            raise ValueError(f"{path.name}: {what} must name a tool ({', '.join(TOOLS)}), not {tool!r}")
    if pf.check == pf.draft:
        raise ValueError(f"{path.name}: the check must be by another maker than the draft ({pf.draft} drafts)")
    if not isinstance(pf.looks_for, list) or not [x for x in pf.looks_for if str(x).strip()]:
        raise ValueError(f"{path.name}: looks_for must say what the check reads the draft for, one line each")
    pf.looks_for = [str(x).strip() for x in pf.looks_for if str(x).strip()]
    from . import routing
    for what, tool, model in (("draft_model", pf.draft, pf.draft_model), ("check_model", pf.check, pf.check_model)):
        if model and routing.belongs_elsewhere(tool, model):
            raise ValueError(f"{path.name}: {what} {model} is a model of another tool than {tool}")
    if not pf.voice:
        raise ValueError(f"{path.name}: the voice is missing (the text under the header)")
    return pf


def all_platforms() -> dict[str, Platform]:
    out = {}
    d = folder()
    if d.is_dir():
        for p in sorted(d.glob("*.md")):
            try:
                pf = load(p)
                out[pf.name] = pf
            except Exception:
                continue
    return out


def unreadable() -> dict[str, str]:
    """Platform files that do not load, each with the reason: never used, and never passed over without a word."""
    out = {}
    d = folder()
    if d.is_dir():
        for p in sorted(d.glob("*.md")):
            try:
                load(p)
            except Exception as e:
                out[p.name] = f"{type(e).__name__}: {e}"[:200]
    return out


NO_POST = ("Nothing is posted, sent or published by you, on this platform or anywhere: no command, no tool, no "
           "browser. Only the owner's own approval posts, and the check before commands holds any step that would.")


def draft_brief(pf: Platform, about: str, ticket: str) -> str:
    """What the drafter is told."""
    return (f"Write one draft post for {pf.title or pf.name}. Its subject, as asked:\n\n{about.strip()}\n\n"
            f"## The voice for this platform\n\n{pf.voice}\n\n"
            f"## What you do\n\n"
            f"1. Write the draft only: the text as it would be posted, nothing around it.\n"
            f"2. Put it on the ticket in one step, as a note that begins `DRAFT ({pf.name}):`, and mark that it waits "
            f"for its check: `sut set {ticket} status=waiting-outside waiting_on=\"the check of the draft, by "
            f"{pf.check}\" --note \"DRAFT ({pf.name}): ...\"`.\n"
            f"3. Stop. A check by another maker's model ({pf.check}) reads it next, then the owner.\n\n{NO_POST}")


def check_brief(pf: Platform, ticket: str) -> str:
    """What the checker is told. It reads the draft from the ticket: the draft is by another maker's model."""
    looks = "\n".join(f"- {x}" for x in pf.looks_for)
    return (f"Check a draft post for {pf.title or pf.name} before the owner reads it. The draft was written by another "
            f"maker's model ({pf.draft}); you did not write it and you do not rewrite it.\n\n"
            f"The draft is the latest note on ticket {ticket} that begins `DRAFT ({pf.name}):` (`sut ticket {ticket} "
            f"--log 20`). If there is none, say so on the ticket and stop: there is nothing to check.\n\n"
            f"## The voice for this platform\n\n{pf.voice}\n\n"
            f"## What this check looks for\n\n{looks}\n\n"
            f"## What you do\n\n"
            f"1. Read the draft against each line above. Quote the words a finding is about.\n"
            f"2. Give one verdict: `fine to post as it is`, or `change first` with each change in plain words.\n"
            f"3. Put the ticket in the owner's hands with the verdict, in one step: `sut set {ticket} "
            f"status=waiting-owner waiting_on=owner next_step=\"Read the draft for {pf.name} and its check; say post, "
            f"change or drop.\" --note \"CHECK ({pf.name}) by {pf.check}: ...\"`.\n\n{NO_POST}")
