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

A file on another machine (the laptop) is not reachable from here. An agent there
attaches it: the file is uploaded, signed by that agent, into the console's own files
folder, and is then a file on the server like any other.
"""
from __future__ import annotations

import mimetypes
import re
import uuid
from pathlib import Path

SECRET = re.compile(r"secret|credential|passw|token|private|\.pem$|\.key$|\.p12$|\.pfx$|id_rsa|id_ed25519|^keys?\.md$"
                    r"|\.env($|\.)|mailbox_app\.json|\.kdbx$|wallet|\.ovpn$|wg\d*\.conf$|htpasswd|shadow$", re.I)
TEXT = {".md", ".txt", ".log", ".json", ".csv", ".tsv", ".py", ".sh", ".yaml", ".yml", ".toml", ".ini", ".conf", ".sql",
        ".js", ".ts", ".css", ".html", ".xml", ".diff", ".patch", ".ps1", ".rst", ""}
SHOW_UP_TO = 2 * 1024 * 1024            # a text file up to this size is shown in the page
ATTACH_UP_TO = 100 * 1024 * 1024        # the largest file an agent may attach in one upload
NAME = re.compile(r"[^A-Za-z0-9._ ()+-]")


def home() -> Path:
    return Path.home().resolve()


def store() -> Path:
    return home() / "sutradhar" / "files"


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
        raise ValueError("only files inside the home folder on the server are served")
    for part in rel.parts:
        if part.startswith("."):
            raise ValueError("files in hidden folders (keys, logins, tool settings) are never served")
        if SECRET.search(part):
            raise ValueError("this file's name says it may hold a secret; such files are never served")
    if not p.is_file():
        raise ValueError("there is no such file on the server. If it is on another machine, the agent must attach it")
    return p


def is_text(p: Path) -> bool:
    return p.suffix.lower() in TEXT and p.stat().st_size <= SHOW_UP_TO


def media_type(p: Path) -> str:
    return mimetypes.guess_type(p.name)[0] or "application/octet-stream"


def save(name: str, data: bytes) -> Path:
    """Keep an attached file. Returns where it is."""
    if len(data) > ATTACH_UP_TO:
        raise ValueError(f"larger than {ATTACH_UP_TO // 1048576} MB; put it on the server and give its path instead")
    if not data:
        raise ValueError("the file is empty")
    safe = NAME.sub("_", Path(name.replace("\\", "/")).name).strip(". ") or "file"
    if SECRET.search(safe):
        raise ValueError("this file's name says it may hold a secret; it is not taken")
    folder = store() / uuid.uuid4().hex[:12]
    folder.mkdir(parents=True, exist_ok=False)
    (folder / safe).write_bytes(data)
    return folder / safe


def human(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return ""
