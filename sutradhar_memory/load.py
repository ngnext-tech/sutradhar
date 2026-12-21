# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Loads transcripts and Sutradhar's own files into the tables that are searched.

Sources are only read. A transcript is read from the archive on the server (a byte-for-byte
copy of what each CLI wrote), from where the last pass stopped. A message already stored
is not stored again; the kinds of place it was found in are added to it.
"""
from __future__ import annotations

import datetime as dt
import functools
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING


from . import parse

if TYPE_CHECKING:           # named in annotations only: this module is read on machines without the database driver too
    import psycopg

PLACE_BIT = {"runner-laptop": 1, "runner-home": 2, "corpus-laptop": 4, "corpus-server": 8, "prompts": 16}
WHEN = re.compile(r"^\d{4}-\d\d-\d\d[T ]\d\d:\d\d")
BATCH = 4000
TEXT = {".md", ".txt", ".py", ".sh", ".ps1", ".yaml", ".yml", ".toml", ".csv", ".sql"}
SECRET = re.compile(r"secret|credential|passw|token|private|\.pem$|\.key$|id_rsa|id_ed25519|^keys?\.md$|\.env($|\.)|mailbox_app\.json", re.I)
SKIP_DIRS = re.compile(r"^(\.|__pycache__$|node_modules$|tickets$|working-copy$|export$|backups$|archive$|files$|before-|agents-before|agents-removed|tmp$|venv$|search-tests$)")
DOC_UP_TO = 1024 * 1024
PIECE = 1800


def archive_root() -> Path:
    return Path(os.environ.get("NG_NEXT_SUTRADHAR_ARCHIVE", Path.home() / "sutradhar" / "archive"))


def bit(place: str) -> int:
    """The mark for a place a message was found in. A runner's name is a place of files:
    one this module does not know by name is taken by which machine it is. Anything else
    must be one of the names above: a misspelt corpus name was once taken for a machine's
    files and marked every message of one machine wrongly (docs/ops/MISTAKES.md, 2026-12-05)."""
    if place in PLACE_BIT:
        return PLACE_BIT[place]
    if place.startswith("runner-"):
        return 1 if "laptop" in place else 2
    raise ValueError(f"unknown place {place!r}: one of {', '.join(PLACE_BIT)}")


def wanted(tool: str, name: str) -> bool:
    if ".replaced-" in name:
        return False
    if tool == "claude":
        return name.endswith(".jsonl")
    if tool == "codex":
        return name.endswith(".jsonl") or name.endswith(".jsonl.zst")
    if tool == "grok":
        return name == "chat_history.jsonl"
    return False


def transcript_files(root: Path | None = None):
    """Every transcript in the archive: (place, tool, path below the tool's folder, file)."""
    root = root or archive_root()
    if not root.is_dir():
        return
    for place in sorted(p for p in root.iterdir() if p.is_dir()):
        for tool in parse.PARSERS:
            base = place / tool
            if not base.is_dir():
                continue
            for dirpath, _dirs, names in os.walk(base):
                for n in names:
                    if wanted(tool, n):
                        f = Path(dirpath) / n
                        yield place.name, tool, f.relative_to(base).as_posix(), f


def lines_from(f: Path, offset: int):
    """(text lines from `offset`, bytes that were complete lines). A last line with no
    line end is left for the next pass: the CLI may still be writing it."""
    # A record ends at a line feed and nowhere else. `splitlines` also breaks at the other
    # line-break characters of Unicode, which a record may hold inside its text: such a
    # record was cut in two and lost (docs/ops/MISTAKES.md, 2026-12-05).
    if f.name.endswith(".zst"):
        raw = subprocess.run(["zstd", "-dc", str(f)], capture_output=True, check=True).stdout
        return raw.decode("utf-8", "replace").split("\n"), f.stat().st_size
    with open(f, "rb") as fh:
        fh.seek(offset)
        raw = fh.read()
    end = raw.rfind(b"\n") + 1
    return raw[:end].decode("utf-8", "replace").split("\n"), end


# ---------------------------------------------------------------- a forked Codex session

_codex_files: dict[str, Path] = {}
_codex_files_at = 0.0
_origin_busy: set[str] = set()


def codex_file(sid: str) -> Path | None:
    """The archive's file of a Codex session, the largest copy if both machines have one."""
    global _codex_files_at
    if sid not in _codex_files and time.time() - _codex_files_at > 60:
        found: dict[str, Path] = {}
        for _place, tool, rel, f in transcript_files():
            if tool == "codex":
                ids = parse.SESSION_ID.findall(f.name)
                if ids and (ids[-1] not in found or f.stat().st_size > found[ids[-1]].stat().st_size):
                    found[ids[-1]] = f
        _codex_files.clear()
        _codex_files.update(found)
        _codex_files_at = time.time()
    return _codex_files.get(sid)


def fork_of(lines) -> tuple[str, str]:
    """(the parent a Codex file was forked from, the moment of the fork), or two empty texts."""
    for line in lines[:5]:
        if '"session_meta"' in line:
            try:
                r = json.loads(line)
            except ValueError:
                return "", ""
            p = r.get("payload") if isinstance(r.get("payload"), dict) else {}
            src = p.get("source") if isinstance(p.get("source"), dict) else {}
            spawn = ((src.get("subagent") or {}) if isinstance(src.get("subagent"), dict) else {}).get("thread_spawn") or {}
            parent = p.get("forked_from_id") or (spawn.get("parent_thread_id") if isinstance(spawn, dict) else "") or ""
            return str(parent), str(r.get("timestamp") or p.get("timestamp") or "")
    return "", ""


@functools.lru_cache(maxsize=4)
def _origin_messages(sid: str) -> tuple:
    f = codex_file(sid)
    if f is None or sid in _origin_busy:
        return ()
    _origin_busy.add(sid)
    try:
        return tuple((m["sig"], m["key"], m["at"]) for m in messages("codex", f.name, f)[0] if "key" in m)
    finally:
        _origin_busy.discard(sid)


def origin_of(parent: str, before: str) -> dict | None:
    """What a fork may repeat of its parent: (what a message is, which time it occurs) ->
    (the parent's key, the parent's time), for the parent's messages up to the fork."""
    out: dict = {}
    n: dict[str, int] = {}
    for sig, key, at in _origin_messages(parent):
        n[sig] = n.get(sig, 0) + 1
        if at and at <= before:
            out[(sig, n[sig])] = (key, at)
    return out or None


def messages(tool: str, rel: str, f: Path, offset: int = 0):
    """(the messages in a transcript from `offset`, bytes that were complete lines)."""
    lines, used = lines_from(f, offset)
    if tool == "codex" and not offset:
        parent, when = fork_of(lines)
        if parent and when:
            return parse.codex(lines, rel, origin_of(parent, when)), used
    return parse.PARSERS[tool](lines, rel), used


STAGE = ("create temp table if not exists mem_stage2 (key text, at timestamptz, role text, said text, command text, copy boolean, "
         "output text, session text, seq bigint, seen int, origin text) on commit delete rows")


def store(c: psycopg.Connection, rows: list[dict], seen: int, origin: str = "file") -> int:
    """Put a batch of messages in. Returns how many were new. A message marked `copy` is
    one a fork's file repeats of its parent: the parent's own file stores it, and here it
    is only listed under the fork. (Storing it again from every fork made twenty files
    wait on one another for the same rows.)"""
    if not rows:
        return 0
    c.execute(STAGE)
    c.execute("truncate mem_stage2")       # it is emptied only at commit, and a file is one transaction of many batches
    with c.cursor().copy("copy mem_stage2 (key, at, role, said, command, output, session, seq, seen, origin, copy) from stdin") as cp:
        for r in rows:
            at = r["at"] if isinstance(r["at"], str) and WHEN.match(r["at"]) else None
            cp.write_row((r["key"], at, r["role"], r["text"], r["command"], r["output"], r["session"], r["seq"], seen, origin, bool(r.get("copy"))))
    new = c.execute(
        "with put as (insert into mem_messages (key, at, role, said, command, output, origin, seen) "
        "select distinct on (key) key, at, role, said, command, output, origin, seen from mem_stage2 where not copy order by key "
        "on conflict (key) do update set seen = mem_messages.seen | excluded.seen, "
        " output = case when mem_messages.output = '' then excluded.output else mem_messages.output end "
        "where (mem_messages.seen & excluded.seen) = 0 or (mem_messages.output = '' and excluded.output <> '') "
        "returning (xmax = 0) as fresh) select count(*) filter (where fresh) as n from put").fetchone()
    c.execute("insert into mem_in (session, key, seq) select distinct on (session, key) session, key, seq from mem_stage2 "
              "order by session, key, seq on conflict do nothing")
    return new["n"] if isinstance(new, dict) else new[0]


def note_session(c, sid: str, tool: str, kind: str, folder: str, title: str) -> None:
    c.execute("insert into mem_sessions (id, tool, kind, folder, title) values (%s, %s, %s, %s, %s) "
              "on conflict (id) do update set folder = case when mem_sessions.folder = '' then excluded.folder else mem_sessions.folder end, "
              "title = case when excluded.title <> '' then excluded.title else mem_sessions.title end, "
              "kind = case when excluded.kind = 'digest' then 'digest' else mem_sessions.kind end",
              (sid, tool, kind, folder, title))


def tally(c, sessions) -> None:
    for sid in sessions:
        c.execute("update mem_sessions s set messages = x.n, first_at = x.a, last_at = x.b from "
                  "(select count(*) as n, min(m.at) as a, max(m.at) as b from mem_in i join mem_messages m on m.key = i.key "
                  " where i.session = %s) x where s.id = %s", (sid, sid))


def load_file(c: psycopg.Connection, place: str, tool: str, rel: str, f: Path) -> tuple[int, int]:
    """Read what is new in one transcript. Returns (messages read, of them new)."""
    size = f.stat().st_size
    row = c.execute("select loaded, records from mem_files where place = %s and tool = %s and path = %s",
                    (place, tool, rel)).fetchone()
    loaded, records = (row["loaded"], row["records"]) if row else (0, 0)
    if size == loaded:
        return 0, 0
    if size < loaded:                      # the file was replaced: read it again; what is stored is kept
        loaded, records = 0, 0
    if tool == "grok" and loaded:          # no ids and no times: a Grok file is always read whole
        loaded, records = 0, 0
    if tool == "codex" and not loaded and time.time() - f.stat().st_mtime < 20:
        return 0, 0                        # a fork's file is still being written with its parent's history: next pass
    msgs, used = messages(tool, rel, f, loaded)
    if tool == "grok":
        used = size
    seen, read, new, batch = bit(place), 0, 0, []
    sessions: dict[str, dict] = {}
    for m in msgs:
        sid = m["session"]
        s = sessions.setdefault(sid, {"folder": "", "title": "", "kind": "subagent" if ":" in sid else "main", "first": None})
        if "key" not in m:                 # something about the session, not a message
            s["folder"] = s["folder"] or m.get("folder", "")
            s["title"] = m.get("title") or s["title"]
            continue
        s["folder"] = s["folder"] or m["folder"]
        if s["first"] is None and m["role"] in ("user", "brief"):
            s["first"] = m["text"]
            if not loaded and parse.is_digest(m["text"]):
                s["kind"] = "digest"
        if not s["title"] and m["role"] in ("user", "brief") and not m["text"].lstrip().startswith("<"):
            s["title"] = " ".join(m["text"].split())[:120]
        m["seq"] = records + read
        read += 1
        batch.append(m)
        if len(batch) >= BATCH:
            new += store(c, batch, seen)
            batch = []
    new += store(c, batch, seen)
    main = ""
    for sid, s in sessions.items():
        note_session(c, sid, tool, s["kind"], s["folder"], s["title"] if not loaded else "")
        main = main or sid
    tally(c, sessions)
    c.execute("insert into mem_files (place, tool, path, session, loaded, records) values (%s, %s, %s, %s, %s, %s) "
              "on conflict (place, tool, path) do update set loaded = excluded.loaded, records = excluded.records, "
              "session = case when excluded.session <> '' then excluded.session else mem_files.session end, loaded_at = now()",
              (place, tool, rel, main, loaded + used if not f.name.endswith(".zst") and tool != "grok" else size, records + read))
    return read, new


def hold_file() -> Path:
    return archive_root().parent / "memory-hold"


def sweep(connect, only=None, log=print, budget: float = 0, keeper: bool = False) -> dict:
    """One pass over the archive. `connect` gives a connection; each file is its own
    transaction, so a pass that is stopped loses nothing. `only(place, tool, rel)` picks files.
    `keeper` is the console's own pass every minute: it stands back while a file named
    `memory-hold` lies beside the archive, which is how a reload by hand keeps it away."""
    done = {"files": 0, "read": 0, "new": 0, "failed": 0}
    if keeper and hold_file().exists():
        return done
    start = time.time()
    with connect() as c:
        have = {(r["place"], r["tool"], r["path"]): r["loaded"] for r in c.execute("select place, tool, path, loaded from mem_files")}
    for place, tool, rel, f in transcript_files():
        if only and not only(place, tool, rel):
            continue
        try:
            if have.get((place, tool, rel)) == f.stat().st_size:
                continue
            with connect() as c:
                read, new = load_file(c, place, tool, rel, f)
        except Exception as e:             # one bad file must not stop the rest
            done["failed"] += 1
            log(f"memory: {place}/{tool}/{rel}: {e!r}")
            continue
        if read:
            done["files"] += 1
            done["read"] += read
            done["new"] += new
        if budget and time.time() - start > budget:
            break
    return done


# ---------------------------------------------------------------- what a session spent

USE_STAGE = ("create temp table if not exists mem_use_stage (session text, unit text, model text, at timestamptz, fresh bigint, "
             "cache_read bigint, cache_write bigint, output bigint, reasoning bigint, total bigint) on commit delete rows")


def store_use(c: psycopg.Connection, rows: list[dict], origin: str = "file") -> None:
    if not rows:
        return
    c.execute(USE_STAGE)
    c.execute("truncate mem_use_stage")
    with c.cursor().copy("copy mem_use_stage (session, unit, model, at, fresh, cache_read, cache_write, output, reasoning, total) from stdin") as cp:
        for r in rows:
            at = r["at"] if isinstance(r["at"], str) and WHEN.match(r["at"]) else None
            cp.write_row((r["session"], r["unit"], r["model"], at, r["fresh"], r["cache_read"], r["cache_write"], r["output"],
                          r["reasoning"], r["total"]))
    c.execute("insert into mem_use (session, unit, model, at, fresh, cache_read, cache_write, output, reasoning, total, origin) "
              "select session, unit, max(model), min(at), max(fresh), max(cache_read), max(cache_write), max(output), max(reasoning), max(total), "
              f" '{'corpus' if origin == 'corpus' else 'file'}' from mem_use_stage group by session, unit "
              "on conflict (session, unit) do update set fresh = greatest(mem_use.fresh, excluded.fresh), "
              " cache_read = greatest(mem_use.cache_read, excluded.cache_read), cache_write = greatest(mem_use.cache_write, excluded.cache_write), "
              " output = greatest(mem_use.output, excluded.output), reasoning = greatest(mem_use.reasoning, excluded.reasoning), "
              " total = greatest(mem_use.total, excluded.total), model = case when mem_use.model = '' then excluded.model else mem_use.model end")


def load_use_file(c: psycopg.Connection, place: str, tool: str, rel: str, f: Path) -> int:
    """Read what is new in one transcript for usage. Returns the units read."""
    from . import usage
    size = f.stat().st_size
    row = c.execute("select use_loaded, use_state from mem_files where place = %s and tool = %s and path = %s", (place, tool, rel)).fetchone()
    loaded, state = (row["use_loaded"], row["use_state"]) if row else (0, None)
    if size == loaded:
        return 0
    whole = f.name.endswith(".zst")
    if size < loaded or whole:
        loaded, state = 0, None
    lines, used = lines_from(f, loaded)
    if tool == "claude":
        units, about = usage.claude(lines, rel)
        state = None
    else:
        units, about, state = usage.codex(lines, rel, state)
    for i in range(0, len(units), BATCH):
        store_use(c, units[i:i + BATCH])
    sids = {u["session"] for u in units} | {about["session"]}
    for sid in sids:
        if units:
            c.execute("insert into mem_sessions (id, tool, kind) values (%s, %s, %s) on conflict (id) do nothing",
                      (sid, tool, "subagent" if ":" in sid else "main"))
        started = about["started"] if isinstance(about.get("started"), str) and WHEN.match(about["started"]) else None
        c.execute("update mem_sessions set started = least(started, %s::timestamptz), "
                  "parent = case when parent = '' then %s else parent end, "
                  "first_model = case when first_model = '' then %s else first_model end where id = %s",
                  (started, about.get("parent") or "", about.get("first_model") or "", sid))
    c.execute("insert into mem_files (place, tool, path, use_loaded, use_state) values (%s, %s, %s, %s, %s::jsonb) "
              "on conflict (place, tool, path) do update set use_loaded = excluded.use_loaded, use_state = excluded.use_state",
              (place, tool, rel, size if whole else loaded + used, json.dumps(state) if state else None))
    return len(units)


def sweep_use(connect, only=None, log=print, budget: float = 0, keeper: bool = False) -> dict:
    """One pass over the archive for usage: like `sweep`, each file its own transaction."""
    done = {"files": 0, "units": 0, "failed": 0}
    if keeper and hold_file().exists():
        return done
    start = time.time()
    with connect() as c:
        have = {(r["place"], r["tool"], r["path"]): r["use_loaded"] for r in c.execute("select place, tool, path, use_loaded from mem_files")}
    for place, tool, rel, f in transcript_files():
        if tool not in ("claude", "codex") or (only and not only(place, tool, rel)):
            continue
        try:
            if have.get((place, tool, rel)) == f.stat().st_size:
                continue
            with connect() as c:
                n = load_use_file(c, place, tool, rel, f)
        except Exception as e:
            done["failed"] += 1
            log(f"usage: {place}/{tool}/{rel}: {e!r}")
            continue
        done["files"] += 1
        done["units"] += n
        if budget and time.time() - start > budget:
            break
    return done


# ---------------------------------------------------------------- Sutradhar's own files

def doc_roots() -> list[Path]:
    home = Path.home()
    roots = [Path(os.environ["NG_NEXT_SUTRADHAR_DATA"])] if os.environ.get("NG_NEXT_SUTRADHAR_DATA") else []
    roots += [home / "sutradhar" / "work", Path(__file__).resolve().parent.parent / "docs",
              Path(__file__).resolve().parent.parent / "tools"]
    return [r for r in roots if r.is_dir()]


def doc_files(roots=None):
    for root in roots or doc_roots():
        for dirpath, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if not SKIP_DIRS.search(d)]
            for n in names:
                f = Path(dirpath) / n
                if f.suffix.lower() in TEXT and not SECRET.search(n) and not n.startswith(("settings.json", ".")):
                    try:
                        if f.stat().st_size <= DOC_UP_TO:
                            yield f
                    except OSError:
                        continue


def pieces(text: str) -> list[str]:
    """A file in pieces of a few paragraphs, so that a hit can be shown whole."""
    out, cur = [], ""
    for para in re.split(r"\n\s*\n", text):
        if cur and len(cur) + len(para) > PIECE:
            out.append(cur)
            cur = ""
        while len(para) > PIECE * 2:
            out.append(para[:PIECE * 2])
            para = para[PIECE * 2:]
        cur = (cur + "\n\n" + para) if cur else para
    if cur.strip():
        out.append(cur)
    return out


def sweep_docs(connect, roots=None) -> int:
    """Bring the copy of Sutradhar's own files up to date. Returns how many files changed."""
    changed = 0
    with connect() as c:
        have = {r["path"]: r["changed"] for r in c.execute("select path, max(changed) as changed from mem_docs group by path")}
        seen = set()
        for f in doc_files(roots):
            path = str(f)
            seen.add(path)
            when = dt.datetime.fromtimestamp(f.stat().st_mtime, dt.timezone.utc).replace(microsecond=0)
            if have.get(path) == when:
                continue
            try:
                text = parse.clean(f.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            c.execute("delete from mem_docs where path = %s", (path,))
            for i, body in enumerate(pieces(text)):
                c.execute("insert into mem_docs (path, part, changed, body) values (%s, %s, %s, %s)", (path, i, when, body))
            changed += 1
        for path in set(have) - seen:
            c.execute("delete from mem_docs where path = %s", (path,))
            changed += 1
    return changed
