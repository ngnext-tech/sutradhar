# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Loads transcripts and Sutradhar's own files into the tables that are searched.

Sources are only read. A transcript is read from the archive on workhorse (a byte-for-byte
copy of what each CLI wrote), from where the last pass stopped. A message already stored
is not stored again; the kinds of place it was found in are added to it.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import time
from pathlib import Path


from . import parse

PLACE_BIT = {"runner-laptop": 1, "runner-home": 2, "corpus-laptop": 4, "corpus-workhorse": 8, "prompts": 16}
WHEN = re.compile(r"^\d{4}-\d\d-\d\d[T ]\d\d:\d\d")
BATCH = 4000
TEXT = {".md", ".txt", ".py", ".sh", ".ps1", ".yaml", ".yml", ".toml", ".csv", ".sql", ".json"}
SECRET = re.compile(r"secret|credential|passw|token|private|\.pem$|\.key$|id_rsa|id_ed25519|^keys?\.md$|\.env($|\.)|mailbox_app\.json", re.I)
SKIP_DIRS = re.compile(r"^(\.|__pycache__$|node_modules$|tickets$|working-copy$|export$|backups$|archive$|files$|before-|agents-before|agents-removed|tmp$|venv$|search-tests$)")
DOC_UP_TO = 1024 * 1024
PIECE = 1800


def archive_root() -> Path:
    return Path(os.environ.get("NG_NEXT_SUTRADHAR_ARCHIVE", Path.home() / "sutradhar" / "archive"))


def bit(place: str) -> int:
    return PLACE_BIT.get(place, 1 if "laptop" in place else 2)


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
    if f.name.endswith(".zst"):
        raw = subprocess.run(["zstd", "-dc", str(f)], capture_output=True, check=True).stdout
        return raw.decode("utf-8", "replace").splitlines(), f.stat().st_size
    with open(f, "rb") as fh:
        fh.seek(offset)
        raw = fh.read()
    end = raw.rfind(b"\n") + 1
    return raw[:end].decode("utf-8", "replace").splitlines(), end


STAGE = ("create temp table if not exists mem_stage (key text, at timestamptz, role text, said text, command text, "
         "output text, session text, seq bigint, seen int, origin text) on commit delete rows")


def store(c: psycopg.Connection, rows: list[dict], seen: int, origin: str = "file") -> int:
    """Put a batch of messages in. Returns how many were new."""
    if not rows:
        return 0
    c.execute(STAGE)
    with c.cursor().copy("copy mem_stage (key, at, role, said, command, output, session, seq, seen, origin) from stdin") as cp:
        for r in rows:
            at = r["at"] if isinstance(r["at"], str) and WHEN.match(r["at"]) else None
            cp.write_row((r["key"], at, r["role"], r["text"], r["command"], r["output"], r["session"], r["seq"], seen, origin))
    new = c.execute(
        "with put as (insert into mem_messages (key, at, role, said, command, output, origin, seen) "
        "select distinct on (key) key, at, role, said, command, output, origin, seen from mem_stage order by key "
        "on conflict (key) do update set seen = mem_messages.seen | excluded.seen, "
        " output = case when mem_messages.output = '' then excluded.output else mem_messages.output end "
        "where (mem_messages.seen & excluded.seen) = 0 or (mem_messages.output = '' and excluded.output <> '') "
        "returning (xmax = 0) as fresh) select count(*) filter (where fresh) as n from put").fetchone()
    c.execute("insert into mem_in (session, key, seq) select distinct on (session, key) session, key, seq from mem_stage "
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
    lines, used = lines_from(f, loaded)
    if tool == "grok" and loaded:          # no ids and no times: a Grok file is always read whole
        lines, used, loaded, records = lines_from(f, 0)[0], size, 0, 0
    parser = parse.PARSERS[tool]
    msgs = parser(lines, rel)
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


def sweep(connect, only=None, log=print, budget: float = 0) -> dict:
    """One pass over the archive. `connect` gives a connection; each file is its own
    transaction, so a pass that is stopped loses nothing. `only(place, tool, rel)` picks files."""
    done = {"files": 0, "read": 0, "new": 0, "failed": 0}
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
