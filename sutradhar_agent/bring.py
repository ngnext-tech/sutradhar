# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A file on this machine that the owner asks for from the console (docs/CONSOLE.md, "A file on another machine").

The console opens files that are on the server. A file on another machine was reachable only after an agent there
attached it. Since 0.9.97 the owner, on a file's page, asks the machine it is on: the request stands at the console,
this machine's runner sees it within seconds, and sends the file to the console's files folder, where it opens like
any other.

The runner decides, by rules of its own, whether a file is sent. The console's asking is not enough: a path is only
text on a page, and a page can be written by an agent. A file is sent only when all of this holds:

- the setting `files_from` on this machine is not `never`;
- the path, with every link in it followed, is a file inside one of the folders this machine sends from: the home
  folder of the user the runner runs as and, with `work`, the folders of the agents that work on this machine and of
  the owner's cards for work on it;
- nothing in its path says it is never served (`served.py`: a hidden folder, a name that says it holds a secret);
- it is not larger than one upload takes.

Anything else is answered with the reason, in plain words, and nothing is sent. The runner never looks for a file
by itself and keeps no order to send one later: a request not answered in ten minutes is over at the console.
"""
from __future__ import annotations

import os
import threading
import urllib.parse
from pathlib import Path

from . import profiles, served, settings
from .client import ApiError, Client, Offline

EVERY = 4                               # seconds between looks for a request
UP_TO = 100 * 1024 * 1024               # one upload: the tunnel in front of a console refuses a larger request


def machine(name: str) -> str:
    return name.removeprefix("runner-")


def roots(name: str, api: Client | None = None) -> list[Path]:
    """The folders this machine's runner sends a file from, each with its links followed. None with `never`."""
    how = settings.files_from(name)
    if how == "never":
        return []
    out = [Path.home()]
    if how == "work":
        for pr in profiles.all_profiles().values():
            if pr.runner == name and pr.cwd:
                out.append(Path(pr.cwd).expanduser())
        if api is not None:             # the owner's cards are kept at the console: asked there, never guessed
            try:
                for s in api.call("GET", "/api/subjects").get("subjects") or []:
                    if s.get("runner") == name and s.get("folder"):
                        out.append(Path(str(s["folder"])).expanduser())
            except (ApiError, Offline, TypeError, AttributeError):
                pass
    kept = []
    for r in out:
        try:
            r = r.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        # a drive or the top of the file system is not a folder work lives in: a profile that names one sends nothing
        if r.is_dir() and len(r.parts) >= 2 and r not in kept:
            kept.append(r)
    return kept


def check(raw: str, name: str, api: Client | None = None) -> tuple[Path | None, str]:
    """(the file to send, "") or (None, why it is not sent)."""
    here = machine(name)
    if settings.files_from(name) == "never":
        return None, f"{here} sends no file to the console: its setting for files on another machine says never"
    raw = (raw or "").strip().strip('"')
    if not raw or "\x00" in raw or len(raw) > 1000:
        return None, "no file was named"
    try:
        asked = Path(raw).expanduser()
        if not asked.is_absolute():
            return None, f"that is not a full path on {here}"
        p = asked.resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return None, f"there is no such file on {here}"
    if not p.is_file():
        return None, f"that is a folder on {here}, not a file" if p.is_dir() else f"there is no such file on {here}"
    inside = None
    for r in roots(name, api):
        try:
            inside = p.relative_to(r)
            break
        except ValueError:
            continue
    if inside is None:
        return None, (f"it is outside the folders {here} sends files from: its home folder"
                      + (", its agents' folders and the folders of your cards for work there"
                         if settings.files_from(name) == "work" else " only (its setting says so)"))
    why = served.refused(p.parts[1:]) or served.refused(asked.parts[1:])       # as it is, and as it was asked for
    if why:
        return None, why
    try:
        size = p.stat().st_size
    except OSError:
        return None, f"it could not be read on {here}"
    if size > UP_TO:
        return None, (f"it is larger than {UP_TO // 1048576} MB, more than one upload takes: ask an agent on {here} to "
                      f"put it on the server and give you its path there")
    if size == 0:
        return None, "the file is empty"
    return p, ""


def answer(api: Client, name: str, want: dict, log=print) -> str:
    """Answer one request: send the file, say an unchanged copy is already there, or say why not. Returns what was
    done, in a word, for the log and the tests."""
    rid, raw = str(want.get("id") or ""), str(want.get("path") or "")
    f, why = check(raw, name, api)
    if f is None:
        api.call("POST", "/api/files/brought", {"id": rid, "problem": why})
        log(f"file asked by the owner not sent ({why}): {raw[:200]}")
        return "refused"
    try:
        with open(f, "rb") as fh:
            st = os.fstat(fh.fileno())
            have = want.get("have") if isinstance(want.get("have"), dict) else {}
            if have and have.get("bytes") == st.st_size and abs(float(have.get("mtime") or 0) - st.st_mtime) < 0.001:
                api.call("POST", "/api/files/brought", {"id": rid, "same": True, "bytes": st.st_size, "mtime": st.st_mtime})
                log(f"file asked by the owner is at the console already, unchanged: {f}")
                return "same"
            data = fh.read(UP_TO + 1)
    except OSError as e:
        api.call("POST", "/api/files/brought", {"id": rid, "problem": f"it could not be read on {machine(name)} ({type(e).__name__})"})
        log(f"file asked by the owner could not be read ({e}): {f}")
        return "refused"
    if len(data) > UP_TO or not data:   # it grew, or was emptied, between the look and the read
        api.call("POST", "/api/files/brought", {"id": rid, "problem": "the file changed while it was being read; ask again"})
        return "refused"
    q = urllib.parse.urlencode({"id": rid, "name": f.name, "mtime": repr(st.st_mtime)})
    api.call_raw("POST", "/api/files/brought/file?" + q, data, timeout=600)
    log(f"file sent to the console at the owner's asking, {len(data)} bytes: {f}")
    return "sent"


def run_forever(api: Client, name: str, log=print, stop: threading.Event | None = None) -> None:
    """Looks every few seconds for a file the owner asked this machine for, and answers each request. A console that
    cannot be reached is said once, not at every look; one bad request never stops the loop."""
    told = ""
    stop = stop or threading.Event()
    while not stop.wait(EVERY):
        try:
            wanted = api.call("GET", "/api/files/wanted").get("wanted") or []
            told = ""
        except (ApiError, Offline) as e:
            if str(e) != told:
                told = str(e)
                log(f"files: the console could not be asked which files the owner wants ({e}); will keep asking")
            continue
        for want in wanted[:5]:
            try:
                answer(api, name, want, log)
            except (ApiError, Offline) as e:
                log(f"files: a request could not be answered ({e})")
            except Exception as e:      # never stops a runner
                log(f"files: a request crashed the answer ({e!r})")
