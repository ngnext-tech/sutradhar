# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Files the owner can open from the console.

An agent's answer often names a file: a report, a draft, a table. The owner reads the
answer on his phone or his PC, where a path on the server means nothing. So a path
in a message is shown as a link, and the link is served by the console, to the owner
only, behind the same sign-in as everything else.

What is served: a file inside the service user's home folder on the server, any
size, streamed. Small text files are shown in the page; anything else is opened or
downloaded by the browser.

What is never served, whoever asks: anything in a folder or file whose name starts with
a dot (keys, logins, tool settings), and anything whose name says it holds a secret. A
link to such a file answers that it is not served and why.

A file on another machine (a laptop) is not read from here. It comes one of two ways into
the console's own files folder, and is then a file on the server like any other: an agent
there attaches it (uploaded, signed by that agent), or the owner asks that machine for it
on the file's page and its runner sends it, by that machine's own rules (0.9.97;
`sutradhar_agent/bring.py`).
"""
from __future__ import annotations

import mimetypes
import re
import uuid
from pathlib import Path

from sutradhar_agent import served, settings

SECRET = served.SECRET                  # one rule for a file here and a file a runner sends from its own machine
TEXT = {".md", ".txt", ".log", ".json", ".csv", ".tsv", ".py", ".sh", ".yaml", ".yml", ".toml", ".ini", ".conf", ".sql",
        ".js", ".ts", ".css", ".html", ".xml", ".diff", ".patch", ".ps1", ".rst", ""}
SHOW_UP_TO = 2 * 1024 * 1024            # a text file up to this size is shown in the page
ATTACH_UP_TO = 100 * 1024 * 1024        # the largest file an agent may attach in one upload
NAME = re.compile(r"[^A-Za-z0-9._ ()+-]")


def home() -> Path:
    return Path.home().resolve()


def store() -> Path:
    return home() / "sutradhar" / "files"


def private(folder: Path) -> Path:
    """Make a folder that only the service user can read."""
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    return folder


def allowed(raw: str) -> Path:
    """The file this path names, if the owner may be shown it. ValueError says why not."""
    if not raw or "\x00" in raw:
        raise ValueError("no file was named")
    p = Path(raw.replace("~", str(home()), 1) if raw.startswith("~") else raw)
    if not p.is_absolute():
        raise ValueError("give the full path of the file")
    try:
        p = p.resolve()
        rel = p.relative_to(home())
    except (OSError, ValueError):
        raise ValueError(f"only files inside the home folder on {settings.server()} are served")
    why = served.refused(rel.parts)
    if why:
        raise ValueError(why)
    if not p.is_file():
        raise ValueError(f"there is no such file on {settings.server()}")
    return p


def elsewhere(raw: str) -> str:
    """The path as another machine may be asked for it (0.9.97), or ValueError with why it is not asked at all: a full
    path, in the way of either kind of machine, of a sane length, with nothing in its name that says it is never
    served. Whether it may be sent is that machine's own decision, by its own rules; this only keeps a request that
    could never be met from being made."""
    from sutradhar_agent.threads.pathmap import is_windows
    raw = (raw or "").strip()
    if not raw or "\x00" in raw or "\n" in raw or "\r" in raw or len(raw) > 1000:
        raise ValueError("no file was named")
    if not (is_windows(raw) or raw.startswith("/")):
        raise ValueError("give the full path of the file")
    parts = [x for x in re.split(r"[\\/]+", raw[2:] if is_windows(raw) else raw) if x]
    if not parts or ".." in parts:
        raise ValueError("give the full path of the file")
    why = served.refused(parts)
    if why:
        raise ValueError(why)
    return raw


def not_here(raw: str) -> bool:
    """Whether this path cannot be a file the server holds, or names one it does not have: a path written the way
    the other kind of machine writes them, or a full path here with no file at it. Such a file is "not on the server";
    any other file the page cannot show is one the server will not serve, and the page says why."""
    import os
    from sutradhar_agent.threads.pathmap import is_windows
    raw = (raw or "").strip()
    if is_windows(raw) != (os.name == "nt"):
        return True
    try:
        return not Path(raw.replace("~", str(home()), 1) if raw.startswith("~") else raw).exists()
    except (OSError, ValueError):
        return False


def is_text(p: Path) -> bool:
    return p.suffix.lower() in TEXT and p.stat().st_size <= SHOW_UP_TO


def media_type(p: Path) -> str:
    return mimetypes.guess_type(p.name)[0] or "application/octet-stream"


def save(name: str, data: bytes) -> Path:
    """Keep an attached file. Returns where it is."""
    if len(data) > ATTACH_UP_TO:
        raise ValueError(f"larger than {ATTACH_UP_TO // 1048576} MB; put it on {settings.server()} and give its path instead")
    if not data:
        raise ValueError("the file is empty")
    safe = NAME.sub("_", Path(name.replace("\\", "/")).name).strip(". ") or "file"
    if SECRET.search(safe):
        raise ValueError("this file's name says it may hold a secret; it is not taken")
    folder = private(store()) / uuid.uuid4().hex[:12]
    folder.mkdir(exist_ok=False)
    (folder / safe).write_bytes(data)
    return folder / safe


# ---------------------------------------------------------------- what the owner gives
#
# The owner gives a file from his phone or PC: a screenshot, a video, a document. The
# browser sends it in pieces, because the tunnel in front of the console refuses one
# request larger than 100 MB. Each piece says where in the file it starts; the console
# takes it only if that is exactly how much it already holds, so a piece sent twice or
# out of order is refused and the browser carries on from what is held.

PIECE_UP_TO = 64 * 1024 * 1024            # the largest single piece
GIVEN_UP_TO = 4 * 1024 * 1024 * 1024      # the largest file the owner may give
KEEP_FREE = 5 * 1024 * 1024 * 1024        # never fill the disk below this
UPLOAD_ID = re.compile(r"^[a-f0-9]{16,32}$")


class Held(Exception):
    """The piece does not start where the held part ends. Carries how much is held."""

    def __init__(self, have: int):
        super().__init__(f"{have} bytes are held")
        self.have = have


def incoming() -> Path:
    return store() / ".incoming"


def given_name(name: str) -> str:
    """A safe name with no spaces, so that its path is one word in a message. A name that
    looks like it holds a secret would never be served back, so it is given a plain one."""
    safe = NAME.sub("_", Path(name.replace("\\", "/")).name).strip(". ").replace(" ", "_") or "file"
    if SECRET.search(safe):
        safe = "file" + Path(safe).suffix.lower()
    if SECRET.search(safe):
        safe = "file"
    return safe


def held(upload: str) -> int:
    if not UPLOAD_ID.match(upload or ""):
        raise ValueError("not an upload")
    part = incoming() / upload
    return part.stat().st_size if part.is_file() else 0


def clear_stale(now: float, older_than: float = 2 * 86400) -> None:
    """Pieces of an upload that was never finished are not kept for ever."""
    if incoming().is_dir():
        for part in incoming().iterdir():
            if part.is_file() and UPLOAD_ID.match(part.name) and now - part.stat().st_mtime > older_than:
                part.unlink()


async def take_piece(upload: str, offset: int, chunks, free=None) -> int:
    """Append one piece, read as a stream, to what is held. Returns how much is now held."""
    import shutil
    have = held(upload)
    if offset != have:
        raise Held(have)
    private(store()); private(incoming())
    room = (free if free is not None else shutil.disk_usage(incoming()).free) - KEEP_FREE
    part, got = incoming() / upload, 0
    try:
        with open(part, "ab") as fh:
            async for chunk in chunks:
                got += len(chunk)
                if got > PIECE_UP_TO:
                    raise ValueError("one piece is too large")
                if have + got > GIVEN_UP_TO:
                    raise ValueError(f"larger than {human(GIVEN_UP_TO)}")
                if got > room:
                    raise ValueError(f"{settings.server()}'s disk is too full for this file")
                fh.write(chunk)
    except BaseException:
        with open(part, "ab") as fh:          # a broken piece is not kept: back to what was held
            fh.truncate(have)
        raise
    return have + got


def finish(upload: str, name: str) -> Path:
    """The whole file has arrived: give it its name and its place."""
    if held(upload) == 0:
        raise ValueError("the file is empty")
    folder = private(store()) / uuid.uuid4().hex[:12]
    folder.mkdir(exist_ok=False)
    f = folder / given_name(name)
    (incoming() / upload).replace(f)
    return f


def in_store(raw: str) -> Path:
    """A file the console itself keeps (given by the owner or attached by an agent)."""
    p = allowed(raw)
    try:
        p.relative_to(store().resolve())
    except ValueError:
        raise ValueError("only files given through the console are fetched this way")
    return p


def human(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return ""
