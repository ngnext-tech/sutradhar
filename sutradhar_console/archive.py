# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The session archive: every transcript, raw, on the server's disk.

A file in the archive is always a byte-for-byte prefix of the file the CLI wrote, and
becomes the whole file once the session ends. Nothing here parses or rewrites a transcript.
"""
from __future__ import annotations

import datetime as dt
import os
import re
from pathlib import Path

SAFE_PART = re.compile(r"^[A-Za-z0-9._@+=,~% -]+$")
TOOLS = ("claude", "codex", "grok")


def is_transcript(tool: str, name: str) -> bool:
    """The files of each CLI that are its sessions. Claude: every .jsonl. Codex: also the
    sessions it has compressed (.jsonl.zst). Grok: the chat history of each session folder."""
    if tool == "grok":
        return name == "chat_history.jsonl"
    return name.endswith(".jsonl") or (tool == "codex" and name.endswith(".jsonl.zst"))


def root() -> Path:
    return Path(os.environ.get("NG_NEXT_SUTRADHAR_ARCHIVE", Path.home() / "sutradhar" / "archive"))


def target(runner: str, tool: str, rel: str) -> Path:
    """Where a transcript lives in the archive. Refuses anything that could leave the folder."""
    parts = rel.replace("\\", "/").split("/")
    if tool not in TOOLS or not parts or len(rel) > 600:
        raise ValueError("bad tool or path")
    for p in parts:
        if not p or p in (".", "..") or not SAFE_PART.match(p):
            raise ValueError(f"bad path part: {p!r}")
    if not is_transcript(tool, parts[-1]):
        raise ValueError("only session transcripts are archived")
    return root() / runner / tool / Path(*parts)


def size(runner: str, tool: str, rel: str) -> int:
    p = target(runner, tool, rel)
    return p.stat().st_size if p.is_file() else 0


def append(runner: str, tool: str, rel: str, offset: int, data: bytes, restart: bool = False) -> tuple[bool, int]:
    """Add bytes at `offset`. Returns (accepted, size now). Not accepted means the offset
    is not the archive's current size; the caller reads the size and sends from there.

    `restart` is for a source file that shrank or was replaced: the copy already in the
    archive is kept under a dated name, never deleted, and a new copy starts.
    """
    p = target(runner, tool, rel)
    if not root().is_dir():             # transcripts hold whatever was on screen: owner-only
        root().mkdir(parents=True, mode=0o700)
        os.chmod(root(), 0o700)
    p.parent.mkdir(parents=True, exist_ok=True)
    have = p.stat().st_size if p.is_file() else 0
    if restart and have:
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        p.rename(p.with_name(f"{p.name}.replaced-{stamp}"))
        have = 0
    if offset != have:
        return False, have
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    return True, have + len(data)
