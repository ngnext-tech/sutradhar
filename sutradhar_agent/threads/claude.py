# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Claude Code threads: where they live, how one is told from another, how one is installed.

Written by Claude Code for its own files. What decides placement, from the CLI's behaviour and
from an earlier move between machines (when the same fields were translated and each thread was then
resumed by the CLI itself):

  * a thread is one file `<projects>/<folder name>/<session id>.jsonl`; the folder name is the
    working folder with every character that is not a letter or digit turned into a dash;
  * helper runs of a thread sit below it in `<session id>/subagents/`;
  * the CLI lists, for the folder it is started in, the threads filed under that folder's name;
  * each record carries the working folder in `cwd`, and a few records carry it in other state
    fields (the environment snapshot, the file-history records, the classifier context).

Only those state fields are translated when a thread moves. `message`, tool results and
attachments, which hold what was said and shown, are never touched.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path

from .pathmap import FolderMap, encode_claude, is_linux, is_windows

TOOL = "claude"
SESSION = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
IN_USE_SECONDS = 3600


# ---------------------------------------------------------------- state fields

def fix_record(r: dict, f, changes: list) -> None:
    """Apply `f` to every state field of one record that holds a folder. `changes` collects
    (old, new) for each value that changed. The field set is the one proven in an earlier month."""

    def setv(obj, k):
        old = obj.get(k)
        if isinstance(old, str):
            new = f(old)
            if new != old:
                obj[k] = new
                changes.append((old, new))

    def setlist(obj, k):
        v = obj.get(k)
        if isinstance(v, list):
            new = [f(x) if isinstance(x, str) else x for x in v]
            if new != v:
                changes.extend((a, b) for a, b in zip(v, new) if a != b)
                obj[k] = new
        else:
            setv(obj, k)

    setv(r, "cwd")
    wic = r.get("wireIngestContext")
    if isinstance(wic, dict):
        for v in wic.values():
            if isinstance(v, dict):
                setv(v, "cwd")
    scc = r.get("serverClassifierContext")
    if isinstance(scc, dict) and isinstance(scc.get("context"), dict):
        ctx = scc["context"]
        setv(ctx, "live_cwd")
        gs = ctx.get("git_state")
        if isinstance(gs, dict):
            setv(gs, "cwd")
            setv(gs, "root")
    att = r.get("attachment")
    if isinstance(att, dict) and att.get("type") == "environment":
        snap = att.get("snapshot")
        if isinstance(snap, dict):
            setv(snap, "workingDirectory")
            setv(snap, "scratchpadDirectory")
            setlist(snap, "additionalWorkingDirectories")
        for ch in att.get("changes") or []:
            if isinstance(ch, dict) and ch.get("field") in ("workingDirectory", "scratchpadDirectory",
                                                            "additionalWorkingDirectories"):
                setlist(ch, "from")
                setlist(ch, "to")
    if r.get("type") in ("file-history-snapshot", "file-history-delta"):
        setv(r, "trackingPath")
        b = r.get("backup")
        if isinstance(b, dict):
            setv(b, "realParentDir")
        snap = r.get("snapshot")
        tfb = snap.get("trackedFileBackups") if isinstance(snap, dict) else None
        if isinstance(tfb, dict):
            newd = {}
            for k, v in tfb.items():
                nk = f(k)
                if nk != k:
                    changes.append((k, nk))
                if nk in newd:
                    raise ValueError("two tracked files would get one name: " + nk)
                if isinstance(v, dict):
                    setv(v, "realParentDir")
                newd[nk] = v
            if list(newd) != list(tfb):
                snap["trackedFileBackups"] = newd


def _dumps(o) -> str:
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"))


def translate_line(raw: bytes, f) -> bytes:
    """One transcript line with its state fields passed through `f`. A line that is not a JSON
    record, or has nothing to translate, comes back byte for byte."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw
    body, nl = (text[:-1], "\n") if text.endswith("\n") else (text, "")
    if body.endswith("\r"):
        body, nl = body[:-1], "\r" + nl
    try:
        r = json.loads(body)
    except ValueError:
        return raw
    if not isinstance(r, dict):
        return raw
    changes: list = []
    fix_record(r, f, changes)
    if not changes:
        return raw
    if _dumps(json.loads(body)) == body:
        new = _dumps(r)
    else:                                   # keep the line's own spelling: swap only the changed values
        new = body
        for old, nw in changes:
            new = new.replace(json.dumps(old, ensure_ascii=False), json.dumps(nw, ensure_ascii=False))
        if json.loads(new) != r:
            new = _dumps(r)
    if json.loads(new) != r:
        raise ValueError("a rewritten line does not read back as the intended record")
    return (new + nl).encode("utf-8")


def _mark(s: str) -> str:
    return "<folder>" if is_windows(s) or is_linux(s) else s


def line_mark(raw: bytes) -> bytes:
    """A mark of one line that is the same on both machines: the record with every state folder
    blanked. Two copies of a thread are the same thread exactly when their marks are equal."""
    try:
        r = json.loads(raw)
    except ValueError:
        return hashlib.sha1(raw.strip()).digest()[:10]
    if not isinstance(r, dict):
        return hashlib.sha1(raw.strip()).digest()[:10]
    snap = r.get("snapshot")
    if r.get("type") == "file-history-snapshot" and isinstance(snap, dict) and isinstance(snap.get("trackedFileBackups"), dict):
        snap["trackedFileBackups"] = sorted(
            json.dumps({k: (_mark(x) if isinstance(x, str) else x) for k, x in v.items()} if isinstance(v, dict) else v,
                       sort_keys=True, ensure_ascii=False)
            for v in snap["trackedFileBackups"].values())
    fix_record(r, _mark, [])
    return hashlib.sha1(json.dumps(r, sort_keys=True, ensure_ascii=False).encode("utf-8")).digest()[:10]


def marks(path) -> list[bytes]:
    with open(path, "rb") as fh:
        return [line_mark(line) for line in fh if line.strip()]


def keys(path) -> list[tuple]:
    """One (record id, mark of what was said) per line. The record id is the CLI's own `uuid`;
    lines without one (state the CLI keeps beside the conversation) get None. What was said is
    marked for the records a person or a model wrote, so a change to it is seen."""
    out = []
    with open(path, "rb") as fh:
        for line in fh:
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except ValueError:
                out.append((None, None))
                continue
            if not isinstance(r, dict) or not isinstance(r.get("uuid"), str):
                out.append((None, None))
                continue
            said = None
            if r.get("type") in ("user", "assistant"):
                said = hashlib.sha1(json.dumps(r.get("message"), sort_keys=True, ensure_ascii=False).encode("utf-8")).digest()[:10]
            out.append((r["uuid"], said))
    return out


def first_cwd(path, limit: int = 400) -> str:
    try:
        with open(path, "rb") as fh:
            for i, line in enumerate(fh):
                if i > limit:
                    break
                if b'"cwd"' in line:
                    try:
                        c = json.loads(line).get("cwd")
                    except (ValueError, AttributeError):
                        continue
                    if c:
                        return c
    except OSError:
        pass
    return ""


# ---------------------------------------------------------------- what a machine holds

def threads(root) -> dict:
    """Every thread under a projects folder (or its copy in the archive):
    {session id: [{"dir", "file", "size", "mtime", "cwd", "subs": [relative paths]}, ...]}.
    A session filed under two folder names appears with both copies."""
    out: dict = {}
    root = Path(root)
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        if not d.is_dir():
            continue
        for f in d.glob("*.jsonl"):
            if not SESSION.match(f.stem):
                continue
            st = f.stat()
            sub = d / f.stem
            subs = sorted(p.relative_to(d).as_posix() for p in sub.rglob("*.jsonl")) if sub.is_dir() else []
            out.setdefault(f.stem, []).append({"dir": d.name, "file": str(f), "size": st.st_size, "mtime": st.st_mtime,
                                               "cwd": first_cwd(f), "subs": subs})
    return out


def relate(a: list[tuple], b: list[tuple]) -> tuple[str, int]:
    """How copy `a` stands to copy `b`, by the records each holds:

      "same"    both hold the same records (the order of lines may differ);
      "ahead"   `a` holds everything `b` holds and goes on after it; the number returned is the
                line of `a` from which `b` lacks everything;
      "behind"  the reverse (the number is the line of `b`);
      "differ"  each holds a record the other lacks, or the extra records are not all at the
                end, or a record both hold says something different.
    """
    ia = {u: i for i, (u, _) in enumerate(a) if u}
    ib = {u: i for i, (u, _) in enumerate(b) if u}
    if not ia and not ib:
        return ("same" if len(a) == len(b) else "differ"), 0
    common = ia.keys() & ib.keys()
    for u in common:
        sa, sb = a[ia[u]][1], b[ib[u]][1]
        if sa is not None and sb is not None and sa != sb:
            return "differ", 0
    if len(common) == len(ia) == len(ib):
        return "same", 0
    for x, ix, iy, name in ((a, ia, ib, "ahead"), (b, ib, ia, "behind")):
        if len(common) == len(iy) and len(ix) > len(iy):
            last = max((ix[u] for u in common), default=-1)
            if not common and iy:
                return "differ", 0
            if all(i > last for u, i in ix.items() if u not in common):
                return name, last + 1
            return "differ", 0
    return "differ", 0


# ---------------------------------------------------------------- installing

def _write_translated(src: Path, dst: Path, f, skip_lines: int = 0, append: bool = False) -> int:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".sync-tmp")
    n = 0
    with open(src, "rb") as fin, open(tmp, "wb") as fout:
        if append:
            with open(dst, "rb") as old:
                shutil.copyfileobj(old, fout)
                old.seek(0, os.SEEK_END)
                if old.tell():
                    old.seek(-1, os.SEEK_END)
                    if old.read(1) != b"\n":
                        fout.write(b"\n")
        seen = 0
        for line in fin:
            if not line.strip():
                if not append:
                    fout.write(line)
                continue
            seen += 1
            if seen <= skip_lines:
                continue
            fout.write(translate_line(line, f))
            n += 1
    st = src.stat()
    os.utime(tmp, (st.st_atime, st.st_mtime))
    os.replace(tmp, dst)
    return n


def install(session: str, src_dir, src_cwd: str, dst_root, side: str, fmap: FolderMap, backup, apply: bool = False,
            dst_cwd: str = "", now: float | None = None, here: list | None = None) -> dict:
    """Install one thread on this machine from the other machine's files.

    `src_dir` holds the other machine's copy: `<session>.jsonl` and, if any, `<session>/subagents/`.
    `side` is this machine ("laptop" or "workhorse"). A thread that is new here goes under the
    folder name of the mapped working folder, and that folder is created if this machine lacks
    it. A thread that is already here stays where it is, with the working folder it has here,
    and is brought up to date only when the other copy continues it. `here` is this machine's
    copies of the thread if the caller has already listed them."""
    src_dir, dst_root = Path(src_dir), Path(dst_root)
    src = src_dir / f"{session}.jsonl"
    res = {"session": session, "tool": TOOL, "action": "none", "lines": 0, "files": [], "made_folder": ""}
    if not src_cwd:
        return {**res, "action": "skip", "why": "the thread records no working folder"}
    if fmap.out_of_scope(src_cwd):
        return {**res, "action": "skip", "why": "folder is out of scope"}
    here = threads(dst_root).get(session, []) if here is None else here
    cwd = dst_cwd or fmap.to(side, src_cwd)
    placed = dst_root / encode_claude(cwd) / f"{session}.jsonl"
    if here and not placed.exists():
        cur = max(here, key=lambda c: c["size"])
        placed = Path(cur["file"])
        cwd = cur["cwd"] or cwd
    use = fmap.with_pair(cwd, src_cwd) if side == "laptop" else fmap.with_pair(src_cwd, cwd)
    f = (lambda s: use.to(side, s))
    res["cwd"], res["file"] = cwd, str(placed)
    jobs = [(src, placed)]
    sub = src_dir / session
    if sub.is_dir():
        jobs += [(p, placed.parent / session / p.relative_to(sub)) for p in sorted(sub.rglob("*.jsonl"))]
    now = now or time.time()
    for s, d in jobs:
        if not d.exists():
            n = _write_translated(s, d, f) if apply else sum(1 for line in open(s, "rb") if line.strip())
            res["files"].append({"file": str(d), "action": "create", "lines": n})
            res["lines"] += n
            continue
        if now - d.stat().st_mtime < IN_USE_SECONDS:
            res["files"].append({"file": str(d), "action": "skip", "why": "in use here"})
            continue
        ks = keys(s)
        how, start = relate(ks, keys(d))
        if how in ("same", "behind"):
            res["files"].append({"file": str(d), "action": "none", "why": "already here" if how == "same" else "this copy is ahead"})
        elif how == "differ":
            res["files"].append({"file": str(d), "action": "refuse", "why": "both copies changed"})
        else:
            if apply:
                b = Path(backup) / d.relative_to(dst_root)
                b.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(d, b)
                n = _write_translated(s, d, f, skip_lines=start, append=True)
            else:
                n = len(ks) - start
            res["files"].append({"file": str(d), "action": "append", "lines": n})
            res["lines"] += n
    acts = {x["action"] for x in res["files"]}
    res["action"] = "refuse" if "refuse" in acts else "create" if "create" in acts else "append" if "append" in acts \
        else "skip" if "skip" in acts else "none"
    if res["action"] in ("create", "append") and not os.path.isdir(cwd):
        res["made_folder"] = cwd
        if apply:
            try:
                os.makedirs(cwd, exist_ok=True)
            except OSError as e:            # a folder this user may not make; the thread is installed all the same
                res["made_folder"] = ""
                res["folder_not_made"] = f"{cwd}: {e.strerror}"
    return res
