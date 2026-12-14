# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The owner's cards for his clients and projects (docs/SUBJECTS.md).

A request names a person or a piece of work ("the plan for the Rao villa"). Until 0.9.97 nothing on record said who
that is, where the work lives or who usually does it: only old sessions knew, and an agent started without any of it.
One file per client or project, in `<NG_NEXT_SUTRADHAR_DATA>/subjects/<name>.md`:

    ---
    name: example-villa
    title: "Example villa interiors"
    kind: project               # client | project
    names: ["Example villa"]    # what a request calls it, besides the title
    client: example-client      # a project: the card of the client it is for (optional)
    folder: "/home/me/work/example-villa"    # where the work lives
    runner: runner-home         # the machine that folder is on
    agent: example              # who usually does this work: an agent of that machine
    ---
    Who they are and the standing rules for this work, in the owner's words. Given to the agent with every piece of
    work that names the card.

A card is found by plain matching, never by a model: its title or one of its names stands in the request as whole
words. What a card says is the owner's word: it is written by him alone, on the console's page. Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import profiles

NAME = profiles.NAME
KINDS = ("client", "project")
SHORTEST = 3            # a name of fewer letters would be found in half of what he writes
MOST_NAMES = 12
BODY_UP_TO = 8000
NAMED_UP_TO = 6         # cards one request is given


@dataclass
class Subject:
    name: str
    title: str = ""
    kind: str = "project"
    names: list = field(default_factory=list)
    client: str = ""
    folder: str = ""
    runner: str = ""
    agent: str = ""
    notes: str = ""

    def called(self) -> list[str]:
        """Everything a request may call it: the title first, then its other names."""
        return list(dict.fromkeys(x for x in [self.title] + list(self.names) if len(_plain(x)) >= SHORTEST))

    def machine(self) -> str:
        return self.runner.removeprefix("runner-")


def folder() -> Path:
    return profiles.base_dir() / "subjects"


def _plain(s: str) -> str:
    return " ".join(str(s or "").lower().split())


def check(s: Subject) -> None:
    """ValueError with the reason a card cannot be used. The same for a file read and for a card he saves."""
    if not NAME.match(s.name or "") or len(s.name) > 60:
        raise ValueError("the card's own name is lower-case letters, digits and hyphens, at most 60")
    if s.kind not in KINDS:
        raise ValueError(f"kind is one of {', '.join(KINDS)}, not {s.kind!r}")
    if not s.title.strip() or len(s.title) > 120 or "\n" in s.title:
        raise ValueError("a title of one line, at most 120 characters, is needed")
    if not isinstance(s.names, list) or len(s.names) > MOST_NAMES or not all(
            isinstance(x, str) and SHORTEST <= len(_plain(x)) <= 80 and "\n" not in x for x in s.names):
        raise ValueError(f"names is a list of at most {MOST_NAMES}, each one line of {SHORTEST} to 80 characters")
    if len(_plain(s.title)) < SHORTEST:
        raise ValueError(f"a title of at least {SHORTEST} characters is needed: it is what a request is matched against")
    for what, v, most in (("folder", s.folder, 500), ("runner", s.runner, 60), ("agent", s.agent, 60), ("client", s.client, 60)):
        if not isinstance(v, str) or "\n" in v or len(v) > most:
            raise ValueError(f"{what} is one line of at most {most} characters")
    if s.runner and not re.fullmatch(r"runner-[a-z0-9][a-z0-9-]*", s.runner):
        raise ValueError("runner is a runner's name (runner-...), or empty")
    if s.folder and not s.runner:
        raise ValueError("say which machine the folder is on (runner): a folder alone could be on any of them")
    for what, v in (("agent", s.agent), ("client", s.client)):
        if v and not NAME.match(v):
            raise ValueError(f"{what} is the name of a card or an agent: lower-case letters, digits and hyphens")
    if s.client and s.kind != "project":
        raise ValueError("only a project names its client")
    if s.client == s.name:
        raise ValueError("a card cannot be its own client")
    if len(s.notes) > BODY_UP_TO:
        raise ValueError(f"the notes are at most {BODY_UP_TO} characters")
    if s.notes.startswith("---") or "\n---" in s.notes:
        raise ValueError("the notes may not hold a line that starts with three hyphens")
    if not (s.notes.strip() or s.folder or s.agent):
        raise ValueError("a card says something: notes, a folder or the agent who usually does the work")


def parse(text: str, name: str) -> Subject:
    """A card from the text of its file; `name` is the name the file carries. ValueError says why it cannot be used."""
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text.replace("\r\n", "\n"), re.S)
    if not m:
        raise ValueError("missing front matter")
    d = {}
    for line in m.group(1).split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        k, _, v = line.partition(":")
        d[k.strip()] = profiles._value(v)
    if d.get("name", "") != name:
        raise ValueError("name must equal the file name, lower case")
    s = Subject(name=str(d.get("name")), notes=m.group(2).strip(),
                **{k: d[k] for k in ("title", "kind", "names", "client", "folder", "runner", "agent") if k in d})
    s.kind, s.runner, s.agent, s.client = (str(x).strip().lower() for x in (s.kind, s.runner, s.agent, s.client))
    s.title, s.folder = str(s.title).strip(), str(s.folder).strip()
    check(s)
    return s


def load(path: Path) -> Subject:
    """One card, or ValueError with the reason it cannot be used."""
    try:
        return parse(path.read_text(encoding="utf-8"), path.stem)
    except ValueError as e:
        raise ValueError(f"{path.name}: {e}")


def sha_of(s: Subject) -> str:
    """The fingerprint of a card as it is written to its file: of the very bytes `save` writes for it. The console
    keeps this, from the card the owner saved and not from a later read of the file (migration 0031): a file changed
    between the write and a read would otherwise be recorded as what he saved (a fix-check of 0.9.97)."""
    import hashlib
    return hashlib.sha256(text_of(s).encode("utf-8")).hexdigest()


def read_saved(name: str, sha: str) -> Subject | None:
    """The card of that name if its file is, byte for byte, the one with this fingerprint; else None. The file is
    read once: the bytes that are compared are the bytes that are parsed, so a file that changes between two reads
    cannot be checked as one text and used as another."""
    import hashlib
    if not sha or not NAME.match(name or ""):
        return None
    try:
        data = (folder() / f"{name}.md").read_bytes()
        if hashlib.sha256(data).hexdigest() != sha:
            return None
        return parse(data.decode("utf-8"), name)
    except (OSError, ValueError):
        return None


def all_subjects() -> dict[str, Subject]:
    out = {}
    d = folder()
    if d.is_dir():
        for p in sorted(d.glob("*.md")):
            try:
                s = load(p)
                out[s.name] = s
            except Exception:
                continue
    return out


def unreadable() -> dict[str, str]:
    """Card files that do not load, each with the reason: never used, and never passed over without a word."""
    out = {}
    d = folder()
    if d.is_dir():
        for p in sorted(d.glob("*.md")):
            try:
                load(p)
            except Exception as e:
                out[p.name] = f"{type(e).__name__}: {e}"[:200]
    return out


def _stands_in(name: str, text: str) -> bool:
    """Whether `name` stands in `text` as whole words: not inside a longer word or number on either side. Case and
    the spacing between its words do not matter."""
    words = [re.escape(w) for w in _plain(name).split()]
    if not words:
        return False
    return re.search(r"(?<!\w)" + r"\s+".join(words) + r"(?!\w)", text.lower()) is not None


def match(text: str, cards: dict[str, Subject] | None = None) -> list[tuple[Subject, str]]:
    """The cards a request names, each with the words it was named by: the longest name of each that stands in the
    text. Ordered by where the request is most exact (the longest words first), then by the card's name."""
    cards = all_subjects() if cards is None else cards
    text = str(text or "")
    out = []
    for s in cards.values():
        said = sorted((n for n in s.called() if _stands_in(n, text)), key=lambda n: (-len(_plain(n)), n))
        if said:
            out.append((s, said[0]))
    out.sort(key=lambda x: (-len(_plain(x[1])), x[0].name))
    return out[:NAMED_UP_TO]


def answers_to(cards: dict[str, Subject]) -> dict[str, list[str]]:
    """Each thing a request may say, in plain form, with the cards it would find: more than one is a clash."""
    out: dict[str, list[str]] = {}
    for s in cards.values():
        for n in s.called():
            out.setdefault(_plain(n), []).append(s.name)
    return out


def projects_of(client: Subject, cards: dict[str, Subject]) -> list[Subject]:
    return [s for s in cards.values() if s.kind == "project" and s.client == client.name]


def placing(found: list[Subject], cards: dict[str, Subject] | None = None) -> tuple[Subject | None, str]:
    """(the card that says where this work lives, why), or (None, why not). One place only: the folder of the one
    project named; or, when only a client is named, of that client's one project on record, or the client's own
    folder. Two cards that name different folders place nothing: the agent is told both and asks."""
    cards = all_subjects() if cards is None else cards
    same = lambda a, b: (_where(a.folder), a.runner) == (_where(b.folder), b.runner)
    placed = [s for s in found if s.kind == "project" and s.folder]
    if not placed:
        for s in (s for s in found if s.kind == "client"):
            theirs = [p for p in projects_of(s, cards) if p.folder]
            placed += theirs if len(theirs) == 1 else [s] if s.folder and not theirs else []
            if len(theirs) > 1:
                return None, f"{s.title} has {len(theirs)} projects on record and the request names none of them"
    if not placed:
        return None, ""
    if any(not same(placed[0], s) for s in placed[1:]):
        return None, "the request names cards whose work lives in different folders: " + ", ".join(s.title for s in placed)
    return placed[0], ""


def _where(p: str) -> str:
    return str(p or "").strip().replace("\\", "/").rstrip("/").lower()


def with_clients(found: list[Subject], cards: dict[str, Subject]) -> list[Subject]:
    """The cards named and, after each project, the card of its client: the client's standing rules hold for it."""
    out: list[Subject] = []
    for s in found:
        for x in [s] + ([cards[s.client]] if s.client in cards else []):
            if x.name not in {o.name for o in out}:
                out.append(x)
    return out


def told(found: list[tuple[Subject, str]], cards: dict[str, Subject], here: str = "", agent: str = "",
         history: dict | None = None, why_unplaced: str = "", placed: Subject | None = None, also: list | None = None) -> str:
    """What an agent is told of the cards its work names. `here`: the runner the work runs on; `agent`: who does it;
    `history`: for a card's name, lines about the latest sessions in its folder; `placed`: the card that says where
    the work lives, told too when the request did not name it (a client's one project); `also`: cards that bear on
    the request without being named in it (a project of a client that is), told too."""
    also = [s for s in (also or []) if s.name not in {x.name for x, _ in found}]
    if not found and not also:
        return ""
    said = {s.name: as_ for s, as_ in found}
    parts = []
    named = [s for s, _ in found]
    for s in with_clients(named + ([placed] if placed is not None and placed.name not in said else []) + also, cards):
        lines = [f"### {s.title} ({s.kind})", ""]
        lines.append(f"- Named in the request as: \"{said[s.name]}\"." if s.name in said
                     else "- Not named itself: it is the one project on record for a client that is."
                     if placed is not None and s.name == placed.name
                     else "- Not named itself: it is a project on record for a client that is."
                     if s.kind == "project" and s.name in {x.name for x in also}
                     else "- Not named itself: it is the client of a project that is.")
        if s.client:
            c = cards.get(s.client)
            lines.append(f"- Client: {c.title}." if c else f"- Client: {s.client}, whose card is not in use: its notes and "
                         "rules are not given here (see the end of this part).")
        if s.kind == "client":
            theirs = projects_of(s, cards)
            if theirs:
                lines.append("- Projects on record: " + ", ".join(p.title for p in theirs) + ".")
        if s.folder:
            away = bool(here) and bool(s.runner) and s.runner != here
            lines.append(f"- The work lives in `{s.folder}` on {s.machine() or 'a machine the card does not name'}."
                         + (f" You are running on {here.removeprefix('runner-')}, where that folder is not: do not look "
                            f"for it here, and do not make one." if away else ""))
        if s.agent:
            lines.append(f"- Usually done by: {s.agent}." + (" That is you." if s.agent == agent else
                         f" To pass work to it: `sut call {s.agent} \"...\"`." if agent else ""))
        if s.notes.strip():
            lines.append("- The owner's standing notes and rules for it. They hold for this work:\n\n"
                         + "\n".join("  > " + ln for ln in s.notes.strip().splitlines()))
        for ln in (history or {}).get(s.name) or []:
            lines.append(ln)
        parts.append("\n".join(lines))
    return ("## Who and what this names, from the owner's cards\n\nThe request names what the owner keeps a card for. "
            "Read each before you start: what a card says is his own word, and its rules hold for this work as his "
            "standing rules do. `sut subject NAME` shows one again.\n\n" + "\n\n".join(parts)
            + (f"\n\nWhere this work starts was not chosen from the cards: {why_unplaced}. Say which one you took it "
               f"for, or ask him." if why_unplaced else ""))


def as_dict(s: Subject) -> dict:
    return {"name": s.name, "title": s.title, "kind": s.kind, "names": list(s.names), "client": s.client,
            "folder": s.folder, "runner": s.runner, "machine": s.machine(), "agent": s.agent, "notes": s.notes}


def text_of(s: Subject) -> str:
    """The card as its file."""
    head = "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False) if k in ('title', 'names', 'folder') else v}" for k, v in (
        ("name", s.name), ("title", s.title), ("kind", s.kind), ("names", list(s.names)), ("client", s.client),
        ("folder", s.folder), ("runner", s.runner), ("agent", s.agent)) if v or k in ("name", "title", "kind"))
    return f"---\n{head}\n---\n{s.notes.strip()}\n"


def save(s: Subject) -> Path:
    """Write a card in place of the one of its name, whole or not at all. What is written is first read back as a
    file would be: a card that would not load, or would load as something else, replaces nothing. The copy it
    replaces is kept beside the cards, in `earlier/`."""
    check(s)
    text = text_of(s)
    if as_dict(parse(text, s.name)) != as_dict(s):
        raise ValueError("the card would not read back as it was written")
    d = folder()
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{s.name}.md"
    tmp = d / f".{s.name}.{uuid.uuid4().hex}.tmp"
    try:
        if f.is_file() and f.read_text(encoding="utf-8") != text:
            # what he wrote before is kept: a changed card's earlier copy goes to `earlier/`, with the time in its name
            import time
            kept = d / "earlier"
            kept.mkdir(parents=True, exist_ok=True)
            (kept / f"{s.name}-{time.strftime('%Y%m%d-%H%M%S')}.md").write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
        tmp.write_bytes(text.encode("utf-8"))    # bytes, not text: the fingerprint is of exactly these, on every system
        os.replace(tmp, f)
    finally:
        tmp.unlink(missing_ok=True)
    return f


def set_aside(name: str) -> Path:
    """Take a card out of use without destroying it: moved to `subjects/removed/`, with the time in its name."""
    import time
    f = folder() / f"{name}.md"
    if not NAME.match(name or "") or not f.is_file():
        raise ValueError(f"there is no card named {name}")
    gone = folder() / "removed"
    gone.mkdir(parents=True, exist_ok=True)
    to = gone / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.md"
    os.replace(f, to)
    return to
