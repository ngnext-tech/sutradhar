# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Grok threads: where they live, how one is told from another, how one is installed.

Written and proven by the Grok CLI's own agent (version 1.0.104), as the Claude module was by
Claude's; the folder map and the command line are the common ones (`pathmap.py`, `__main__.py`).

What decides listing and resume, from that version's user guide and from the store on disk:

  * A session is a directory `<GROK_HOME>/sessions/<url-encoded cwd>/<session id>/`.
    `GROK_HOME` defaults to `~/.grok`. The encoding is `urllib.parse.quote(cwd, safe="")`.
  * `summary.json` is the index entry: `info.cwd` is the working folder, `info.id` the id.
    A session with no `summary.json` is not listed.
  * `updates.jsonl` is the log that resume and session restore read. `chat_history.jsonl` is
    the raw model transcript. A summary with no `updates.jsonl` is listed and cannot be resumed.
  * These three files are what the archive holds of a session (`shipper.py`), and the CLI lists
    and exports a session made of them alone. The other files of a session folder (the rendered
    system prompt, tool definitions, terminal logs, fetched pages) stay on the machine that
    wrote them; where a source folder does hold them, they are installed too.
  * The `relocations` folder and its lock files are not read by the CLI. A session in use is one
    whose summary, chat or update file changed in the last hour, or that a process holds open.
  * A helper is a session with `parent_session_id` set, or a directory under `subagents/`.
    A headless session is still a person's session.
  * A run under a machine's temp folder is a one-shot run whose folder is gone when it ends.
    It is listed, and installed on the other machine only when asked.

Only placement fields are translated. What a person, a model or a tool said is copied byte for
byte. Nothing is deleted. Nothing is overwritten without a named before-copy. A dry run is the
default.

Not shown by the proof: a resume inside the CLI's own screen (its export was run instead), and
a working folder whose encoded name is longer than 255 bytes, which is refused here.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path
from urllib.parse import quote, unquote

from .pathmap import is_linux, is_windows, norm_windows

TOOL = "grok"
SESSION = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
IN_USE_SECONDS = 3600
ENCODED_NAME_MAX = 255
LISTING, RESUME, CHAT = "summary.json", "updates.jsonl", "chat_history.jsonl"

_WIN_PATH = re.compile(r"[A-Za-z]:[\\/][^\s\"'`<>|)\],;]*")
_LIN_PATH = re.compile(r"(?:/home/[^/\s\"'`<>|)\],;]+|/root|/Users/[^/\s\"'`<>|)\],;]+|/[a-z]/Users/[^/\s\"'`<>|)\],;]+|/tmp|/var/tmp)"
                       r"(?:/[^\s\"'`<>|)\],;]*)?")
_SECRET_WORD = ("token", "secret", "oauth", "password", "credential")
_SKIP_NAMES = {"auth.json", ".credentials.json", "credentials.json"}
_PLACEMENT_SUMMARY = ("grok_home", "git_root_dir", "prompt_display_cwd", "source_workspace_dir")
_PLACEMENT_PROMPT = ("working_directory", "memory_global_path", "memory_workspace_path")



def encode_cwd(cwd: str) -> str:
    """The group-directory name: URL-encoding of the working folder, uppercase hex."""
    return quote(cwd, safe="")


def is_routine_temp(cwd: str) -> bool:
    """A headless run filed under a machine temp folder. List it. Do not install it by default."""
    if is_windows(cwd):
        n = norm_windows(cwd).lower()
        return "\\appdata\\local\\temp" in n or n.endswith("\\temp") or "\\windows\\temp" in n
    if is_linux(cwd):
        return cwd == "/tmp" or cwd.startswith("/tmp/") or cwd == "/var/tmp" or cwd.startswith("/var/tmp/")
    return False


def secret_name(name: str) -> bool:
    n = name.lower()
    if n in _SKIP_NAMES:
        return True
    stem = n.rsplit(".", 1)[0]
    return any(w in stem for w in _SECRET_WORD)


# ---------------------------------------------------------------- reading

def sessions_root(root) -> Path:
    """The directory that holds `<encoded cwd>/<session id>/`.

    A Grok home has this as `sessions`. An archive copy sometimes *is* that directory
    and is not named `sessions`. An empty home still maps to `<home>/sessions`.
    """
    root = Path(root)
    if root.name.lower() == "sessions":
        return root
    child = root / "sessions"
    if child.is_dir():
        return child
    if root.is_dir():
        for p in root.iterdir():
            if p.is_dir() and ("%" in p.name or (p / ".cwd").is_file()):
                return root
    return child


def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _summary_cwd(summary: dict | None, group: str) -> str:
    info = summary.get("info") if isinstance(summary, dict) else None
    if isinstance(info, dict) and isinstance(info.get("cwd"), str) and info["cwd"]:
        return info["cwd"]
    try:
        return unquote(group)
    except Exception:
        return ""


def _parent_id(summary: dict | None) -> str:
    if not isinstance(summary, dict):
        return ""
    for src in (summary, summary.get("info") if isinstance(summary.get("info"), dict) else {}):
        v = src.get("parent_session_id")
        if isinstance(v, str) and v:
            return v
    return ""


def kind_of(summary: dict | None, session_dir: Path) -> str:
    """`helper` is a child or a subagent directory. Headless is still a person's session."""
    if session_dir.parent.name == "subagents":
        return "helper"
    if _parent_id(summary):
        return "helper"
    return "person"


def constituent_files(session_dir: Path) -> list[str]:
    out = []
    if not session_dir.is_dir():
        return out
    for p in sorted(session_dir.rglob("*")):
        if p.is_file():
            out.append(p.relative_to(session_dir).as_posix())
    return out


def _held(path: Path) -> bool:
    """True when a process already has the file open. A stale zero-byte `*.lock` is not this."""
    if not path.is_file():
        return False
    if os.name == "nt":
        import ctypes
        GENERIC_READ = 0x80000000
        OPEN_EXISTING = 3
        FILE_ATTRIBUTE_NORMAL = 0x80
        handle = ctypes.windll.kernel32.CreateFileW(
            str(path), GENERIC_READ, 0, None, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None)
        invalid = ctypes.c_void_p(-1).value
        if handle in (-1, 0xFFFFFFFF, invalid):
            return True
        ctypes.windll.kernel32.CloseHandle(handle)
        return False
    import fcntl
    try:
        fd = os.open(str(path), os.O_RDONLY)
    except OSError:
        return True
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def in_use(session_dir: Path, now: float | None = None, locks: bool = True) -> tuple[bool, str]:
    now = time.time() if now is None else now
    for name in ("summary.json", "chat_history.jsonl", "updates.jsonl"):
        p = session_dir / name
        if not p.is_file():
            continue
        age = now - p.stat().st_mtime
        if 0 <= age < IN_USE_SECONDS:
            return True, "mtime within the last hour: " + name
        if locks and _held(p):
            return True, "lock held: " + name
    return False, ""


def _ctx_kind(d) -> str | None:
    if not isinstance(d, dict):
        return None
    if d.get("type") == "system" and isinstance(d.get("content"), str) and set(d) <= {"type", "content"}:
        return "system"
    if d.get("type") == "user" and "prompt_index" not in d and not d.get("synthetic_reason"):
        c = d.get("content")
        text = c if isinstance(c, str) else ""
        if isinstance(c, list) and c and isinstance(c[0], dict):
            text = c[0].get("text") or ""
        if isinstance(text, str) and text.lstrip().startswith("<user_info>"):
            return "userinfo"
    if d.get("type") == "user" and d.get("synthetic_reason"):
        return "synthetic"
    return None


def _as_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                parts.append(block["text"])
            else:
                parts.append(json.dumps(block, sort_keys=True, ensure_ascii=False))
        return "\n".join(parts)
    if content is None:
        return ""
    return json.dumps(content, sort_keys=True, ensure_ascii=False)


def _norm_spelling(s: str) -> str:
    """Path and OS spelling only, so a continuation test does not see two machines as two histories.
    This is a comparison. It is never written back."""
    s = _WIN_PATH.sub("<P>", s)
    s = _LIN_PATH.sub("<P>", s)
    for a, b in (
        ("OS Version: windows", "OS: <os>"),
        ("OS Version: linux", "OS: <os>"),
        ("OS Version: Windows", "OS: <os>"),
        ("Shell: powershell", "Shell: <sh>"),
        ("Shell: pwsh", "Shell: <sh>"),
        ("Shell: /bin/bash", "Shell: <sh>"),
        ("powershell", "<sh>"),
        ("/bin/bash", "<sh>"),
    ):
        s = s.replace(a, b)
    return s


def _norm_obj(o):
    if isinstance(o, str):
        return _norm_spelling(o)
    if isinstance(o, list):
        return [_norm_obj(x) for x in o]
    if isinstance(o, dict):
        return {str(k): _norm_obj(v) for k, v in o.items()}
    return o


def line_mark(raw: bytes, spelling: bool) -> bytes:
    """Identity of one transcript line. Machine-context lines collapse to their kind.
    With `spelling`, path and OS words are blanked so the two machines compare equal.
    Tool text is never rewritten on disk either way. Update-log lines are identified by
    method and params, not by their write timestamps."""
    try:
        d = json.loads(raw)
    except ValueError:
        return b"RAW:" + hashlib.sha1(raw).digest()
    if not isinstance(d, dict):
        return b"RAW:" + hashlib.sha1(raw).digest()
    kind = _ctx_kind(d)
    if kind:
        return b"CTX:" + kind.encode()
    if spelling:
        if "method" in d and "content" not in d:
            keep = {"method": d.get("method"), "params": _norm_obj(d.get("params"))}
        else:
            keep = {
                "type": d.get("type"),
                "prompt_index": d.get("prompt_index"),
                "name": d.get("name"),
                "tool_call_id": d.get("tool_call_id"),
                "content": _norm_spelling(_as_text(d.get("content"))),
            }
        blob = json.dumps(keep, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return hashlib.sha1(blob).digest()
    return b"RAW:" + hashlib.sha1(raw.strip()).digest()


def marks(path, spelling: bool = False) -> list[bytes]:
    out = []
    with open(path, "rb") as fh:
        for line in fh:
            if line.strip():
                out.append(line_mark(line, spelling))
    return out


def keys(path) -> list[tuple]:
    """One `(None, mark)` per chat line. Grok lines have no `uuid`. The mark blanks
    machine-context lines and path spelling, which is what `relate` compares."""
    return [(None, m) for m in marks(path, spelling=True)]


def relate(a, b) -> tuple[str, int]:
    """How copy `a` stands to copy `b`.

    `same`    the marked lines are equal (path spelling ignored);
    `ahead`   `a` continues `b`; the number is the first line `b` lacks;
    `behind`  the reverse;
    `differ`  each side has a line the other lacks, not only as a tail.
    """
    def seq(xs):
        out = []
        for x in xs:
            out.append(x[1] if isinstance(x, tuple) else x)
        return out

    aa, bb = seq(a), seq(b)
    n = 0
    while n < len(aa) and n < len(bb) and aa[n] == bb[n]:
        n += 1
    if n == len(aa) == len(bb):
        return "same", n
    if n == len(bb) and len(aa) > len(bb):
        return "ahead", n
    if n == len(aa) and len(bb) > len(aa):
        return "behind", n
    return "differ", n


def _strip_placement(data: dict, kind: str) -> dict:
    d = json.loads(json.dumps(data))
    if kind == "summary":
        for k in _PLACEMENT_SUMMARY:
            d.pop(k, None)
        info = d.get("info")
        if isinstance(info, dict):
            info.pop("cwd", None)
    else:
        for k in _PLACEMENT_PROMPT:
            d.pop(k, None)
        for item in d.get("agents_md_files") or []:
            if isinstance(item, dict):
                item.pop("file_path", None)
    return d


def fingerprint(session_dir) -> str:
    """Content fingerprint. Placement fields are removed. Machine-context lines in
    `chat_history.jsonl` count only as their kind. Every other chat line is hashed raw,
    so translating placement does not change the fingerprint and rewriting a tool result
    would. `updates.jsonl` is not mixed in: it is the resume log and is copied unchanged."""
    session_dir = Path(session_dir)
    h = hashlib.sha256()
    chat = session_dir / "chat_history.jsonl"
    if chat.is_file():
        with open(chat, "rb") as fh:
            for line in fh:
                if not line.strip():
                    continue
                h.update(line_mark(line, spelling=False))
    summary = _load_json(session_dir / "summary.json")
    if isinstance(summary, dict):
        h.update(json.dumps(_strip_placement(summary, "summary"), sort_keys=True, ensure_ascii=False).encode("utf-8"))
    return h.hexdigest()


def threads(root, fingerprint_on: bool = True) -> dict:
    """`{session id: [{dir, file, size, mtime, cwd, subs, kind, resumable, files, fingerprint}, ...]}`.
    The same shape as the Claude module, plus the Grok fields the contract asks to list."""
    out: dict = {}
    base = sessions_root(root)
    if not base.is_dir():
        return out
    for group in sorted(base.iterdir()):
        if not group.is_dir() or group.name.endswith(".lock"):
            continue
        for child in sorted(group.iterdir()):
            if not child.is_dir() or not SESSION.match(child.name):
                continue
            summary_path = child / "summary.json"
            chat = child / "chat_history.jsonl"
            if not summary_path.is_file() and not chat.is_file():
                continue
            summary = _load_json(summary_path) if summary_path.is_file() else None
            updates = child / "updates.jsonl"
            files = constituent_files(child)
            subs = [f for f in files if f.startswith("subagents/")]
            try:
                size = chat.stat().st_size if chat.is_file() else 0
                mtime = max((p.stat().st_mtime for p in child.rglob("*") if p.is_file()), default=0)
            except OSError:
                size, mtime = 0, 0
            rec = {
                "dir": group.name,
                "file": str(chat if chat.is_file() else summary_path),
                "session_dir": str(child),
                "size": size,
                "mtime": mtime,
                "cwd": _summary_cwd(summary if isinstance(summary, dict) else None, group.name),
                "subs": subs,
                "files": files,
                "kind": kind_of(summary if isinstance(summary, dict) else None, child),
                "resumable": updates.is_file() and updates.stat().st_size > 0,
                "parent": _parent_id(summary if isinstance(summary, dict) else None),
            }
            if fingerprint_on:
                rec["fingerprint"] = fingerprint(child)
            out.setdefault(child.name, []).append(rec)
    return out


# ---------------------------------------------------------------- install

def _mutate_summary(d: dict, f) -> None:
    info = d.get("info")
    if isinstance(info, dict) and isinstance(info.get("cwd"), str):
        info["cwd"] = f(info["cwd"])
    for k in _PLACEMENT_SUMMARY:
        if isinstance(d.get(k), str):
            d[k] = f(d[k])


def _mutate_prompt(d: dict, f) -> None:
    for k in _PLACEMENT_PROMPT:
        if isinstance(d.get(k), str):
            d[k] = f(d[k])
    for item in d.get("agents_md_files") or []:
        if isinstance(item, dict) and isinstance(item.get("file_path"), str):
            item["file_path"] = f(item["file_path"])


def _write_json(src: Path, dst: Path, mutator, kind: str) -> None:
    raw = src.read_bytes()
    text = raw.decode("utf-8")
    nl = "\n" if text.endswith("\n") else ""
    body = text[:-1] if text.endswith("\n") else text
    original = json.loads(body)
    if not isinstance(original, dict):
        raise ValueError(src.name + " is not a JSON object")
    updated = json.loads(body)
    mutator(updated)
    if _strip_placement(updated, kind) != _strip_placement(original, kind):
        raise ValueError(src.name + " translation touched a field that is not placement")
    indent = 2 if "\n" in body[:400] else None
    new = json.dumps(updated, ensure_ascii=False, indent=indent) + nl
    again = json.loads(new)
    if _strip_placement(again, kind) != _strip_placement(original, kind):
        raise ValueError(src.name + " did not read back with the same non-placement fields")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(new.encode("utf-8"))
    st = src.stat()
    os.utime(dst, (st.st_atime, st.st_mtime))


def _copy_bytes(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def _before(backup: Path, dst_root: Path, src: Path) -> Path:
    rel = src.relative_to(dst_root)
    dest = backup / rel
    slot = dest
    n = 2
    while slot.exists():
        slot = dest.with_name(dest.name + f".before-{n}")
        n += 1
    slot.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, slot)
    return slot


def _append_lines(src: Path, dst: Path, skip: int, backup: Path, dst_root: Path) -> int:
    _before(backup, dst_root, dst)
    tmp = dst.with_name(dst.name + ".sync-tmp")
    n = 0
    seen = 0
    with open(dst, "rb") as old, open(src, "rb") as fin, open(tmp, "wb") as fout:
        shutil.copyfileobj(old, fout)
        old.seek(0, os.SEEK_END)
        if old.tell():
            old.seek(-1, os.SEEK_END)
            if old.read(1) != b"\n":
                fout.write(b"\n")
        for line in fin:
            if not line.strip():
                continue
            seen += 1
            if seen <= skip:
                continue
            fout.write(line if line.endswith(b"\n") else line + b"\n")
            n += 1
    st = dst.stat()
    os.replace(tmp, dst)
    os.utime(dst, (st.st_atime, st.st_mtime))
    return n


def _iter_files(session_dir: Path):
    for p in sorted(session_dir.rglob("*")):
        if p.is_symlink():
            yield p, "symlink"
        elif p.is_file():
            yield p, "file"


def install(session: str, src_dir, src_cwd: str, dst_root, side: str, fmap, backup,
            apply: bool = False, dst_cwd: str = "", now: float | None = None, here: list | None = None,
            include_temp: bool = False, create_workdir: bool = False) -> dict:
    """Install one Grok session into `dst_root` (a Grok home, or its `sessions` directory).

    `apply` defaults to false. `create_workdir` defaults to false, so that a trial against a
    copy of a store cannot create a working folder on the machine; a real pass turns it on.
    A source with no `summary.json` is not installed: the CLI would not list it.
    """
    src_dir, dst_root = Path(src_dir), Path(dst_root)
    backup = Path(backup)
    res = {"session": session, "tool": TOOL, "action": "none", "lines": 0, "files": [],
           "made_folder": "", "cwd": "", "file": "", "why": "", "fingerprint": "", "kind": "",
           "resumable": False}
    if not src_dir.is_dir():
        return {**res, "action": "skip", "why": "source session directory is missing"}
    summary = _load_json(src_dir / "summary.json")
    if not isinstance(summary, dict):
        return {**res, "action": "skip", "why": "the source holds no summary.json, so the session would not be listed"}
    if not src_cwd:
        src_cwd = _summary_cwd(summary if isinstance(summary, dict) else None, src_dir.parent.name)
    if not src_cwd:
        return {**res, "action": "skip", "why": "the thread records no working folder"}
    if fmap.out_of_scope(src_cwd):
        return {**res, "action": "skip", "why": "folder is out of scope"}
    if is_routine_temp(src_cwd) and not include_temp:
        return {**res, "action": "skip", "why": "routine temp run, left on the machine that ran it"}
    store = sessions_root(dst_root)
    home_for_rel = store.parent if store.name.lower() == "sessions" else store
    if here is None:
        here = threads(home_for_rel, fingerprint_on=False).get(session, [])
    cwd = dst_cwd or fmap.to(side, src_cwd)
    if here:
        cwd = here[0]["cwd"] or cwd
        use = fmap.with_pair(cwd, src_cwd) if side == "laptop" else fmap.with_pair(src_cwd, cwd)
    else:
        use = fmap
    if fmap.out_of_scope(cwd):
        return {**res, "action": "skip", "why": "folder is out of scope"}

    def f(s: str) -> str:
        return use.to(side, s)

    encoded = encode_cwd(cwd)
    if len(encoded.encode("utf-8")) > ENCODED_NAME_MAX:
        return {**res, "action": "refuse", "cwd": cwd,
                "why": "encoded folder name exceeds 255 bytes; the slug-and-hash formula is not in the CLI as a reproducible algorithm"}
    placed = store / encoded / session
    res["cwd"], res["file"] = cwd, str(placed)
    res["kind"] = kind_of(summary if isinstance(summary, dict) else None, src_dir)
    busy, why_busy = (False, "")
    if placed.is_dir():
        busy, why_busy = in_use(placed, now)
    if busy:
        res["files"].append({"file": str(placed), "action": "skip", "why": why_busy})
        res["action"] = "skip"
        res["why"] = why_busy
        return res

    if not placed.is_dir():
        nfiles = 0
        for src, typ in _iter_files(src_dir):
            rel = src.relative_to(src_dir).as_posix()
            if typ == "symlink" or secret_name(src.name) or src.name.endswith(".lock") or ".replaced-" in src.name:
                res["files"].append({"file": rel, "action": "skip",
                                     "why": "symlink" if typ == "symlink" else "not conversation"})
                continue
            nfiles += 1
            if apply:
                dest = placed / rel
                if src.name in ("summary.json", "prompt_context.json") and src.parent == src_dir:
                    kind = "summary" if src.name == "summary.json" else "prompt"
                    mut = _mutate_summary if kind == "summary" else _mutate_prompt
                    _write_json(src, dest, lambda d, m=mut: m(d, f), kind)
                else:
                    _copy_bytes(src, dest)
        chat = src_dir / "chat_history.jsonl"
        res["lines"] = len(marks(chat)) if chat.is_file() else 0
        res["files"].append({"file": str(placed), "action": "create", "lines": res["lines"], "files": nfiles})
        res["action"] = "create"
        if apply:
            res["fingerprint"] = fingerprint(placed)
            res["resumable"] = (placed / "updates.jsonl").is_file() and (placed / "updates.jsonl").stat().st_size > 0
        else:
            res["fingerprint"] = fingerprint(src_dir)
            res["resumable"] = (src_dir / "updates.jsonl").is_file() and (src_dir / "updates.jsonl").stat().st_size > 0
    else:
        pairs = []
        refused = False
        for name in ("chat_history.jsonl", "updates.jsonl"):
            s, d = src_dir / name, placed / name
            if not s.is_file():
                continue
            if not d.is_file():
                pairs.append((s, d, "create", 0))
                continue
            how, start = relate(keys(s), keys(d))
            if how == "differ":
                res["files"].append({"file": str(d), "action": "refuse", "why": "both copies changed",
                                     "source": str(s)})
                refused = True
            elif how == "ahead":
                pairs.append((s, d, "append", start))
            elif how == "same":
                res["files"].append({"file": str(d), "action": "none", "why": "already here"})
            else:
                res["files"].append({"file": str(d), "action": "none", "why": "this copy is ahead"})
        if refused:
            res["action"] = "refuse"
            res["why"] = "both copies changed; left both in place; " + str(src_dir) + " and " + str(placed)
            return res
        for s, d, act, start in pairs:
            if act == "create":
                if apply:
                    _copy_bytes(s, d)
                n = len(marks(s))
            else:
                n = len(marks(s)) - start
                if apply and n:
                    n = _append_lines(s, d, start, backup, home_for_rel)
            res["files"].append({"file": str(d), "action": act, "lines": n})
            res["lines"] += n
        acts = {x["action"] for x in res["files"]}
        res["action"] = "append" if "append" in acts or "create" in acts else "none"
        if apply and res["action"] != "none":
            res["fingerprint"] = fingerprint(placed)
        else:
            res["fingerprint"] = fingerprint(src_dir)
        res["resumable"] = (placed / "updates.jsonl").is_file() and (placed / "updates.jsonl").stat().st_size > 0

    if res["action"] in ("create", "append") and not os.path.isdir(cwd):
        res["made_folder"] = cwd
        if apply and create_workdir:
            os.makedirs(cwd, exist_ok=True)
        elif not (apply and create_workdir):
            res["folder_not_made"] = cwd
    return res


# ---------------------------------------------------------------- check / repair / verify

def check(root, fmap=None, now: float | None = None, locks: bool = True) -> dict:
    """Read-only. Sessions on disk that this CLI would not list, or would list and not resume."""
    base = sessions_root(root)
    problems = []
    counts = {"sessions": 0, "person": 0, "helper": 0, "resumable": 0, "temp": 0, "out_of_scope": 0}
    if not base.is_dir():
        return {"root": str(base), "counts": counts, "problems": problems}
    for group in sorted(p for p in base.iterdir() if p.is_dir()):
        if group.name == "session_search.sqlite" or group.name.endswith(".sqlite"):
            continue
        decoded = unquote(group.name)
        for child in sorted(p for p in group.iterdir() if p.is_dir() and SESSION.match(p.name)):
            counts["sessions"] += 1
            summary_path = child / "summary.json"
            summary = _load_json(summary_path) if summary_path.is_file() else None
            cwd = _summary_cwd(summary if isinstance(summary, dict) else None, group.name)
            kind = kind_of(summary if isinstance(summary, dict) else None, child)
            counts[kind] += 1
            updates = child / "updates.jsonl"
            resumable = updates.is_file() and updates.stat().st_size > 0
            if resumable:
                counts["resumable"] += 1
            if is_routine_temp(cwd):
                counts["temp"] += 1
            oos = bool(fmap and (fmap.out_of_scope(cwd) or fmap.out_of_scope(decoded)))
            if oos:
                counts["out_of_scope"] += 1
            issues = []
            if not summary_path.is_file():
                issues.append("no summary.json, not listed")
            elif not isinstance(summary, dict):
                issues.append("summary.json is not an object")
            else:
                info = summary.get("info") if isinstance(summary.get("info"), dict) else {}
                if info.get("id") and info.get("id") != child.name:
                    issues.append("info.id does not match the directory name")
                if isinstance(info.get("cwd"), str) and info["cwd"] != decoded:
                    issues.append("directory name is not the encoding of info.cwd")
            if not (child / "chat_history.jsonl").is_file():
                issues.append("no chat_history.jsonl")
            if not resumable:
                issues.append("no updates.jsonl, listed but not resumable")
            busy, why = in_use(child, now, locks=locks)
            if busy:
                issues.append(why)
            for f in constituent_files(child):
                if secret_name(Path(f).name):
                    issues.append("secret-named file present: " + Path(f).name)
            if issues:
                problems.append({"session": child.name, "cwd": cwd, "kind": kind, "issues": issues,
                                 "out_of_scope": oos, "temp": is_routine_temp(cwd)})
    return {"root": str(base), "counts": counts, "problems": problems}


def repair(root, backup, fmap=None, apply: bool = False) -> list[dict]:
    """Move a session directory so its group name is the encoding of `info.cwd`.

    Does not invent `updates.jsonl` and does not change a transcript. Dry-run by default.
    """
    base = sessions_root(root)
    backup = Path(backup)
    home = base.parent if base.name.lower() == "sessions" else base
    actions = []
    if not base.is_dir():
        return actions
    for group in sorted(p for p in base.iterdir() if p.is_dir()):
        decoded = unquote(group.name)
        for child in sorted(p for p in group.iterdir() if p.is_dir() and SESSION.match(p.name)):
            summary = _load_json(child / "summary.json")
            info = summary.get("info") if isinstance(summary, dict) else None
            if not isinstance(info, dict) or not isinstance(info.get("cwd"), str):
                continue
            if info["cwd"] == decoded:
                continue
            if fmap and fmap.out_of_scope(info["cwd"]):
                actions.append({"session": child.name, "action": "skip", "why": "folder is out of scope"})
                continue
            encoded = encode_cwd(info["cwd"])
            if len(encoded.encode("utf-8")) > ENCODED_NAME_MAX:
                actions.append({"session": child.name, "action": "refuse",
                                "why": "encoded name exceeds 255 bytes and the slug formula is not reproduced"})
                continue
            dest = base / encoded / child.name
            item = {"session": child.name, "action": "move", "from": str(child), "to": str(dest)}
            if dest.exists():
                item["action"] = "refuse"
                item["why"] = "target already exists"
                actions.append(item)
                continue
            busy, why = in_use(child)
            if busy:
                item["action"] = "skip"
                item["why"] = why
                actions.append(item)
                continue
            if apply:
                slot = backup / child.name / "before-move"
                n = 2
                while slot.exists():
                    slot = backup / child.name / f"before-move-{n}"
                    n += 1
                slot.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(child, slot)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(child), str(dest))
                item["before"] = str(slot)
            actions.append(item)
    return actions

