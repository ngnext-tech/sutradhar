# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The work itself, where the owner looks for it (1.0.7).

A finished ticket said "done" and gave the path of one of its files as plain text; the reply that announced three
finished documents named them as text as well, because their folder had a space in its name. The owner had to ask
where the work was. So the files an agent names are found here, whole, and shown as what they are: a picture, the
first page of a PDF, a document with its name and size, each opened by a press.

Nothing is shown that the console would not serve (`files.allowed`), and nothing is taken from the agent's words but
the path: the name, the size and the kind come from the file.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import threading
import urllib.parse
from pathlib import Path

from . import files

START = re.compile(r"(?<![\w:/.~-])(?:~|/(?:home|srv|var|etc|opt|tmp|usr))/")
STOP = re.compile(r"[\"'`<>|,;\n]")                 # a path written in a sentence or a list ends here
EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,8}$")
CUTS = 40                                           # words a path with spaces is tried over
# What an agent makes for a person to look at. A log, a script or a data file is proof, and stays in the record.
KINDS = {".pdf": "PDF", ".md": "Text", ".doc": "Document", ".docx": "Document", ".odt": "Document", ".rtf": "Document",
         ".xls": "Sheet", ".xlsx": "Sheet", ".ods": "Sheet", ".csv": "Sheet", ".ppt": "Slides", ".pptx": "Slides",
         ".odp": "Slides", ".zip": "Archive", ".epub": "Book",
         **dict.fromkeys((".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".bmp"), "Picture"),
         **dict.fromkeys((".mp4", ".webm", ".mov", ".mkv"), "Video"),
         **dict.fromkeys((".mp3", ".m4a", ".ogg", ".wav", ".flac"), "Sound")}
CARDS = 6                                           # at most this many files under one answer
PREVIEW_UP_TO = 200 * 1024 * 1024
_drawing = threading.Semaphore(2)                   # first pages drawn at one time


def _exists(p: str) -> bool:
    try:
        return Path(p).expanduser().exists()
    except (OSError, ValueError, RuntimeError):
        return False


def path_at(text: str, start: int) -> str:
    """The path that begins at `start`, whole, when something is there; "" when nothing is or it cannot be told.

    A folder's name may hold spaces, and a path in a sentence ends at one. So the longest reading that exists is taken.
    A shorter one is taken only when what follows does not read as the rest of the path: a check that cut
    "/home/x/My Work/report.pdf" at the space once found the folder "/home/x/My" and called the report confirmed."""
    seg = STOP.split(text[start:], maxsplit=1)[0]
    nxt = START.search(seg, 1)
    seg = (seg[:nxt.start()] if nxt else seg).rstrip()
    cuts = [len(seg)] + [m.start() for m in re.finditer(r"\s+", seg)][:CUTS][::-1]
    for cut in cuts:
        cand = seg[:cut].rstrip(" .:)]")
        if not cand or not _exists(cand):
            continue
        rest = seg[cut:].split()
        # what follows may be the rest of the name: "report final.pdf" beside a folder "report" (a review of 1.0.7), or
        # the rest of the way to it. A path that already ends as a file's name does is whole.
        if rest and not EXTENSION.search(cand) and ("/" in rest[0] or any(EXTENSION.search(w.rstrip(".,:)]")) for w in rest)):
            return ""
        return cand
    return ""


def paths_in(text: str) -> list[str]:
    """Every path named in a text that is there, whole, once each, in order."""
    out, at, text = [], 0, str(text or "")
    while True:
        m = START.search(text, at)
        if not m:
            return out
        got = path_at(text, m.start())
        if got and got not in out:
            out.append(got)
        at = m.start() + max(len(got), 1)


def can_draw() -> bool:
    return bool(shutil.which("pdftoppm"))


def card(raw: str) -> dict | None:
    """One file as it is shown: {name, path, kind, size, picture}. None for one that is not served or not of a kind
    made to be looked at. `picture` is the address of what stands for it, or ""."""
    try:
        f = files.allowed(raw)
        kind = KINDS.get(f.suffix.lower())
        if not kind:
            return None
        st = f.stat()
        size = st.st_size
    except (OSError, ValueError):
        return None
    q = urllib.parse.quote(str(f), safe="")
    picture = (f"/file?path={q}" if kind == "Picture"
               # (its time of change in the address: a browser keeps the picture for a day, and the file may be made anew)
               else f"/file/preview?path={q}&v={st.st_mtime_ns // 10**6}" if kind == "PDF" and size <= PREVIEW_UP_TO and can_draw() else "")
    return {"name": f.name, "path": str(f), "kind": kind, "size": files.human(size), "picture": picture}


def cards(paths: list[str], most: int = CARDS) -> list[dict]:
    out: list[dict] = []
    for p in paths:
        got = card(p)
        if got and all(got["path"] != x["path"] for x in out):
            out.append(got)
            if len(out) >= most:
                break
    return out


NAMED = re.compile(r"`([^`\n]+)`|\]\(([^()\n]+)\)")
RECORD = re.compile(r"^\W*Details, for the record\b", re.I | re.M)


def in_answer(body: str) -> list[dict]:
    """The files an answer hands over: those it names as code or as a link. The evidence at its end ("Details, for the
    record") counts only when nothing before it does: what an answer is about stands before its evidence."""
    cut = RECORD.search(body or "")
    for part in ((body or "")[:cut.start()], body) if cut else (body or "",):
        named = [(a or b).strip() for a, b in NAMED.findall(part)]
        got = cards([p for p in named if START.match(p)])
        if got:
            return got
    return []


def of_ticket(evidence: list[str], most: int = CARDS) -> list[dict]:
    return cards([p for e in evidence for p in paths_in(str(e))], most)


PAGE = re.compile(r"https?://[^\s\"'<>)\],;]+")


def pages_of(evidence: list[str], most: int = 2) -> list[dict]:
    """The web pages a finished ticket points at, shortest first: the page itself before a file on it."""
    found = list(dict.fromkeys(u.rstrip(".") for e in evidence for u in PAGE.findall(str(e))))
    hosts: dict[str, str] = {}
    for u in sorted(found, key=len):
        hosts.setdefault(urllib.parse.urlsplit(u).netloc, u)
    return [{"href": u, "name": h} for h, u in list(hosts.items())[:most]]


PLAIN = re.compile(r"\bPLAIN:\s*(.+?)(?=\s*\bTECHNICAL\b|\Z)", re.S)
SAID_FOR_HIM = re.compile(r"^owner said it is (?:done|not needed)", re.I)


def short(text: str, most: int = 260) -> str:
    """A text in one line, cut where a sentence ends when it is long."""
    t = " ".join(str(text or "").replace("**", "").split())
    if len(t) <= most:
        return t
    head = t[:most]
    end = max(head.rfind(". "), head.rfind("? "), head.rfind("! "))
    return head[:end + 1] if end > most // 3 else head.rsplit(" ", 1)[0] + "…"


def words(evidence: list[str], closing: str, said: list[str]) -> str:
    """What became of it, in words. `closing`: the note an agent closed it with; `said`: what agents wrote on it, newest
    first. The plain words an agent wrote for the owner come first, then the closing note, then evidence that is a
    sentence, then the last thing said. "" when there is nothing but paths and the owner's own closing."""
    for s in [closing, *said]:
        m = PLAIN.search(s or "")
        if m:
            return short(m.group(1)[:1].upper() + m.group(1)[1:])
    if (closing or "").strip():
        return short(closing)
    for e in reversed(evidence):
        e = str(e).strip()
        if e and not SAID_FOR_HIM.match(e) and not START.match(e) and not PAGE.match(e) and " " in e:
            return short(e)
    return short(said[0]) if said else ""


# ---------------------------------------------------------------- the first page of a PDF, as a picture

def preview(raw: str) -> Path:
    """The first page of a PDF he may open, drawn once and kept. ValueError says why there is none. Kept in a folder
    whose name starts with a dot, so it is never served by its own path."""
    f = files.allowed(raw)
    st = f.stat()
    if f.suffix.lower() != ".pdf" or st.st_size > PREVIEW_UP_TO:
        raise ValueError("there is no picture of this file")
    folder = files.private(files.store()) / ".previews"
    files.private(folder)
    mark = hashlib.sha256(f"{f}|{st.st_size}|{st.st_mtime_ns}".encode("utf-8", "replace")).hexdigest()[:32]
    out = folder / f"{mark}.jpg"
    if out.is_file():
        return out
    tool = shutil.which("pdftoppm")
    if not tool:
        raise ValueError("the program that draws a page (pdftoppm) is not installed on the server")
    with _drawing:
        if not out.is_file():
            made = folder / f"{mark}-{threading.get_ident()}"
            try:
                # a photograph as PNG was half a megabyte for a card the size of a stamp (1.0.8)
                subprocess.run([tool, "-jpeg", "-jpegopt", "quality=78", "-singlefile", "-f", "1", "-l", "1", "-scale-to", "480", str(f), str(made)],
                               capture_output=True, timeout=20, check=True)
                made.with_suffix(".jpg").replace(out)
            except (OSError, subprocess.SubprocessError):
                made.with_suffix(".jpg").unlink(missing_ok=True)
                raise ValueError("its first page could not be drawn") from None
    return out
