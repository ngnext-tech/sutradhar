# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Ships session transcripts from this machine to the archive on the server, if its owner said so.

Nothing is sent until the owner of the machine has answered: the setting `copy_transcripts`
in this machine's `settings.json` is "all" or "none", and until it is set it counts as "ask",
which sends nothing (`docs/SETTINGS.md`). The setting is read again on every pass, so a
changed answer holds within one pass and needs no restart.

With "all", every transcript the model CLIs write here is sent, as it grows, whether the
session was started by the runner or by hand, and whether it was written before or after
the answer. Files are only read: never changed, moved or deleted. Only transcript files are
touched: `*.jsonl` under the Claude and Codex folders, the sessions Codex has compressed
(`*.jsonl.zst`), and three files of each Grok session: `chat_history.jsonl` (what was said),
`summary.json` (its title and working folder, by which Grok lists it) and `updates.jsonl` (the
log Grok resumes it from). Nothing else in a CLI's folder is opened, so no login or credential
file is ever read.

A transcript only grows, so only what is new is sent. Grok rewrites a session's `summary.json`
in place, so that file is sent whole each time it changes and the archive keeps the newest. For
Grok's two logs the last bytes already sent are checked before more are added: if Grok rewrote
the log, a new copy starts and the archive keeps the old one under a dated name.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.parse
from pathlib import Path

from . import settings
from .client import ApiError, Client, Offline

CHUNK = 4 * 1024 * 1024


def default_roots() -> dict[str, Path]:
    home = Path.home()
    return {"claude": home / ".claude" / "projects", "codex": home / ".codex" / "sessions",
            "grok": home / ".grok" / "sessions"}


PATTERNS = {"claude": ("*.jsonl",), "codex": ("*.jsonl", "*.jsonl.zst"),
            "grok": ("chat_history.jsonl", "summary.json", "updates.jsonl")}
WHOLE = {"grok": ("summary.json",)}     # rewritten in place by the CLI: sent whole, the archive keeps the newest
BESIDE = {"grok": ("summary.json", "updates.jsonl")}     # not transcripts: a console older than 0.9.52 refuses them
CHECKED = ("grok",)                     # logs the CLI may rewrite: the last bytes sent are checked before more are added
GUARD = 4096

# What a runner's log and the check command say for each answer.
SAYS = {
    "all": 'session transcripts on this machine are copied to the server (copy_transcripts is "all")',
    "none": 'no session transcript is copied from this machine (copy_transcripts is "none")',
    "ask": 'no session transcript is copied from this machine: its owner has not been asked yet '
           '(set copy_transcripts to "all" or "none" in settings.json)',
}


def transcripts(tool: str, root: Path):
    patterns = PATTERNS.get(tool, ("*.jsonl",))
    if all("*" not in p for p in patterns):     # whole names: one walk of the folder finds them all
        for folder, _, names in os.walk(root):
            for name in names:
                if name in patterns:
                    yield Path(folder) / name
        return
    for pattern in patterns:
        yield from root.rglob(pattern)


def _mark(fh, upto: int) -> int:
    """A number that stands for the bytes just before `upto` in an open file."""
    start = max(0, upto - GUARD)
    fh.seek(start)
    return int.from_bytes(hashlib.sha1(fh.read(upto - start)).digest()[:7], "big")


def state_dir() -> Path:
    d = os.environ.get("NG_NEXT_SUTRADHAR_STATE")
    if d:
        return Path(d)
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "sutradhar"
    return Path.home() / ".local" / "state" / "sutradhar"


class Shipper:
    def __init__(self, api: Client, roots: dict[str, Path] | None = None, state: Path | None = None):
        self.api = api
        self.roots = roots or default_roots()
        self.state_path = state or (state_dir() / f"shipped-{api.w.name}.json")
        self.sent: dict[str, int] = {}
        self.refused: set = set()       # (tool, name) the console would not take; asked again after this runner restarts
        if self.state_path.is_file():
            self.sent = json.loads(self.state_path.read_text(encoding="utf-8"))

    def _save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.sent), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def _append(self, tool: str, rel: str, offset: int, data: bytes, restart: bool) -> tuple[bool, int]:
        q = urllib.parse.urlencode({"tool": tool, "path": rel, "offset": offset, "restart": int(restart)})
        try:
            return True, self.api.call_raw("POST", f"/api/transcripts/append?{q}", data)["size"]
        except ApiError as e:
            if e.status == 409:
                return False, int(e.body.get("size", 0))
            raise

    def unchanged(self, tool: str, root: Path, f: Path) -> bool:
        key = f"{tool}/{f.relative_to(root).as_posix()}"
        st = f.stat()
        if f.name in WHOLE.get(tool, ()):
            return self.sent.get(key) == st.st_size and self.sent.get("#" + key) == st.st_mtime_ns
        return self.sent.get(key) == st.st_size

    def ship_whole(self, tool: str, root: Path, f: Path) -> int:
        """Send a small file the CLI rewrites in place; the archive's copy becomes this one."""
        rel = f.relative_to(root).as_posix()
        key = f"{tool}/{rel}"
        st = f.stat()
        if st.st_size > CHUNK:
            raise ApiError(400, "too large to be a session summary")
        data = f.read_bytes()
        q = urllib.parse.urlencode({"tool": tool, "path": rel, "offset": 0, "restart": 2})
        self.api.call_raw("POST", f"/api/transcripts/append?{q}", data)
        self.sent[key], self.sent["#" + key] = len(data), st.st_mtime_ns
        return len(data)

    def ship_file(self, tool: str, root: Path, f: Path) -> int:
        """Send what is new in one file. Returns the number of bytes sent."""
        if f.name in WHOLE.get(tool, ()):
            return self.ship_whole(tool, root, f)
        rel = f.relative_to(root).as_posix()
        key = f"{tool}/{rel}"
        size = f.stat().st_size
        done = self.sent.get(key, 0)
        if size == done:
            return 0
        restart = size < done           # the file shrank or was replaced: start a new copy
        checked = tool in CHECKED
        if checked and not restart and done and "#" + key in self.sent:
            with open(f, "rb") as fh:   # the CLI rewrote the log and it grew: what was sent is no longer its start
                restart = _mark(fh, done) != self.sent["#" + key]
        if restart:
            done = 0
        total = 0
        with open(f, "rb") as fh:
            while done < size:
                fh.seek(done)
                data = fh.read(min(CHUNK, size - done))
                if not data:
                    break
                ok, now = self._append(tool, rel, done, data, restart)
                restart = False
                if ok:
                    total += len(data)
                done = now              # on a refusal this is where the archive really is
                if done > size:         # archive is ahead of a file that was replaced
                    restart, done = True, 0
                self.sent[key] = done
            if checked and 0 < done <= size:
                self.sent["#" + key] = _mark(fh, done)
        return total

    def answer(self) -> str:
        """What the owner of this machine said about copying: "all", "none" or "ask"."""
        return settings.copy_transcripts(self.api.w.name)

    def sweep(self) -> tuple[int, int]:
        """One pass over every transcript folder. Returns (files sent, bytes sent).
        Without the owner's "all" no folder is looked at and nothing is sent."""
        files = total = 0
        if self.answer() != "all":
            return files, total
        for tool, root in self.roots.items():
            if not root.is_dir():
                continue
            for f in transcripts(tool, root):
                try:
                    if (tool, f.name) in self.refused or not f.is_file() or self.unchanged(tool, root, f):
                        continue
                    n = self.ship_file(tool, root, f)
                except ApiError as e:
                    if e.status == 400 and f.name in BESIDE.get(tool, ()):
                        self.refused.add((tool, f.name))    # an older console: nothing is marked as sent, so a newer one gets it
                        continue
                    if e.status == 400:     # a name the archive will not take; skip it for good
                        key = f"{tool}/{f.relative_to(root).as_posix()}"
                        self.sent[key], self.sent["#" + key] = f.stat().st_size, f.stat().st_mtime_ns
                        continue
                    raise
                except OSError:
                    continue                # file vanished or is locked; next pass
                if n:
                    files, total = files + 1, total + n
                    if files % 50 == 0:
                        self._save()
        self._save()
        return files, total

    def run_forever(self, interval: float = 20.0, log=print) -> None:
        told = None
        while True:
            said = self.answer()
            if said != told:                # at start, and whenever the owner changes the answer
                log("archive: " + SAYS[said])
                told = said
            try:
                files, total = self.sweep()
                if files:
                    log(f"archive: sent {files} transcript(s), {total / 1048576:.1f} MB")
            except Offline:
                pass                        # the server is unreachable; everything is still on disk here
            except Exception as e:
                log(f"archive: pass failed: {e!r}")
            time.sleep(interval)
