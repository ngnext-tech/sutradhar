# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Commands for the store that is searched. Run on workhorse, in the app folder.

  python -m sutradhar_memory inventory [--out FILE]   count what every transcript holds; reads only, stores nothing
  python -m sutradhar_memory load [--workers N]       read everything new in the archive into the store
  python -m sutradhar_memory docs                     bring the copy of Sutradhar's own files up to date
  python -m sutradhar_memory corpus FILE --place P    add what only a corpus export holds (see docs/SEARCH.md)
  python -m sutradhar_memory prompts FILE             add the owner's prompts for threads that are lost
  python -m sutradhar_memory counts                   what the store holds now
  python -m sutradhar_memory search "words" [--open REF]
  python -m sutradhar_memory test FOLDER              run the owner's cases against the store
"""
from __future__ import annotations

import argparse
import hashlib
import json
import multiprocessing as mp
import sys
import time
from pathlib import Path

from . import load, parse, search


def connect():
    from sutradhar_db import signing, store
    return store.connect(signing.load_writer("console"))


def _share(rel: str, n: int) -> int:
    ids = parse.SESSION_ID.findall(rel)
    return int(hashlib.sha1((ids[0] if ids else rel).encode()).hexdigest(), 16) % n


def _load_part(args) -> dict:
    i, n = args
    return load.sweep(connect, only=lambda place, tool, rel: _share(rel, n) == i, log=lambda s: print(s, flush=True))


def _count_file(args):
    place, tool, rel, f = args
    try:
        lines, _ = load.lines_from(Path(f), 0)
        parser = parse.PARSERS[tool]
        keys, sessions = [], set()
        for m in parser(lines, rel):
            if "key" in m:
                keys.append(int(hashlib.sha1(m["key"].encode()).hexdigest()[:15], 16))
                sessions.add(m["session"])
        return place, tool, sorted(sessions), keys, ""
    except Exception as e:
        return place, tool, [], [], f"{rel}: {e!r}"


def inventory(workers: int) -> dict:
    files = [(p, t, r, str(f)) for p, t, r, f in load.transcript_files()]
    per: dict[tuple, dict] = {}
    keys: dict[str, set] = {}
    sessions: dict[str, set] = {}
    failed = []
    with mp.Pool(workers) as pool:
        for place, tool, sids, ks, err in pool.imap_unordered(_count_file, files, chunksize=8):
            if err:
                failed.append(err)
                continue
            d = per.setdefault((place, tool), {"files": 0, "messages": 0, "sessions": set()})
            d["files"] += 1
            d["messages"] += len(ks)
            d["sessions"].update(sids)
            keys.setdefault(place, set()).update(ks)
            sessions.setdefault(place, set()).update(sids)
    places = sorted(keys)
    everything = set().union(*keys.values()) if keys else set()
    every_session = set().union(*sessions.values()) if sessions else set()
    out = {"at": time.strftime("%Y-%m-%d %H:%M"), "files": len(files), "failed": failed[:50], "failed_count": len(failed),
           "by_place_and_tool": [{"place": p, "tool": t, "files": d["files"], "messages_read": d["messages"],
                                  "sessions": len(d["sessions"])} for (p, t), d in sorted(per.items())],
           "distinct_messages": {p: len(keys[p]) for p in places}, "distinct_sessions": {p: len(sessions[p]) for p in places},
           "distinct_messages_in_all": len(everything), "distinct_sessions_in_all": len(every_session)}
    if len(places) == 2:
        a, b = places
        out["messages_only_in"] = {a: len(keys[a] - keys[b]), b: len(keys[b] - keys[a]), "both": len(keys[a] & keys[b])}
        out["sessions_only_in"] = {a: len(sessions[a] - sessions[b]), b: len(sessions[b] - sessions[a]), "both": len(sessions[a] & sessions[b])}
    return out


def counts(c) -> dict:
    one = lambda q: c.execute(q).fetchone()["n"]
    return {
        "messages": one("select count(*) as n from mem_messages"),
        "by_origin": {r["origin"]: r["n"] for r in c.execute("select origin, count(*) as n from mem_messages group by origin")},
        "found_in": {name: one(f"select count(*) as n from mem_messages where seen & {b} <> 0") for name, b in load.PLACE_BIT.items()},
        "sessions": {f"{r['tool']}/{r['kind']}": r["n"] for r in c.execute("select tool, kind, count(*) as n from mem_sessions group by tool, kind order by 1, 2")},
        "session_lists": one("select count(*) as n from mem_in"),
        "files_read": {f"{r['place']}/{r['tool']}": [r["n"], int(r["b"])] for r in c.execute(
            "select place, tool, count(*) as n, sum(loaded) as b from mem_files group by place, tool order by 1, 2")},
        "own_files": one("select count(distinct path) as n from mem_docs"),
    }


def add_corpus(c, path: str, place: str) -> dict:
    """Add the turns of a corpus export that no transcript file gave. A turn is taken as
    already held when a message with the same time exists; the rest are stored and marked
    as coming from the corpus. The export is JSON lines: session, idx, ts, role, text,
    command, output, tool, folder."""
    seen, done = load.bit(place), {"turns": 0, "held": 0, "added": 0, "sessions": 0}
    c.execute("create temp table mem_turn (session text, idx int, at timestamptz, role text, said text, command text, output text, "
              "tool text, folder text) on commit drop")
    with open(path, encoding="utf-8") as fh, c.cursor().copy(
            "copy mem_turn (session, idx, at, role, said, command, output, tool, folder) from stdin") as cp:
        for line in fh:
            t = json.loads(line)
            at = t.get("ts") if isinstance(t.get("ts"), str) and load.WHEN.match(t["ts"]) else None
            cp.write_row((t["session"], t["idx"], at, t.get("role") or "agent", parse.clean(t.get("text"))[:parse.TEXT_UP_TO],
                          parse.clean(t.get("command"))[:parse.COMMAND_UP_TO], parse.trim_output(t.get("output") or ""),
                          t.get("tool") or "claude", t.get("folder") or ""))
            done["turns"] += 1
    c.execute("create index on mem_turn (at)")
    c.execute("analyze mem_turn")
    # A turn whose time is the time of a stored message is that message: mark where it was also found.
    done["held"] = c.execute("with t as (select distinct at from mem_turn where at is not null) "
                             "update mem_messages m set seen = m.seen | %s from t where m.at = t.at and m.seen & %s = 0", (seen, seen)).rowcount
    c.execute("delete from mem_turn t using mem_messages m where t.at is not null and m.at = t.at")
    c.execute("delete from mem_turn where said = '' and command = '' and output = ''")
    rows = c.execute("insert into mem_messages (key, at, role, said, command, output, origin, seen) "
                     "select distinct on (k) k, at, role, said, command, output, 'corpus', %s from "
                     "(select 'm:' || md5(session || '|' || coalesce(at::text, idx::text) || '|' || role || '|' || left(said, 2000) || left(command, 500)) as k, * from mem_turn) x "
                     "order by k on conflict (key) do update set seen = mem_messages.seen | excluded.seen", (seen,)).rowcount
    done["added"] = rows
    c.execute("insert into mem_in (session, key, seq) select session, "
              "'m:' || md5(session || '|' || coalesce(at::text, idx::text) || '|' || role || '|' || left(said, 2000) || left(command, 500)), idx "
              "from mem_turn on conflict do nothing")
    sids = [r["session"] for r in c.execute("select distinct session from mem_turn")]
    for r in c.execute("select session, min(tool) as tool, min(folder) as folder from mem_turn group by session").fetchall():
        load.note_session(c, r["session"], r["tool"], "main", r["folder"], "")
    load.tally(c, sids)
    done["sessions"] = len(sids)
    return done


def add_prompts(c, path: str) -> dict:
    """The owner's prompts for threads of which nothing else is left. JSON lines: session, ts, text, folder."""
    rows, sids = [], {}
    for i, line in enumerate(open(path, encoding="utf-8")):
        t = json.loads(line)
        rows.append({"key": "p:" + hashlib.sha1(f"{t['session']}|{t.get('ts')}|{t['text']}".encode()).hexdigest()[:32],
                     "session": t["session"], "at": t.get("ts"), "role": "user", "text": parse.clean(t["text"])[:parse.TEXT_UP_TO],
                     "command": "", "output": "", "seq": i})
        sids[t["session"]] = t.get("folder") or ""
    new = 0
    for i in range(0, len(rows), load.BATCH):
        new += load.store(c, rows[i:i + load.BATCH], load.PLACE_BIT["prompts"], "prompt")
    for sid, folder in sids.items():
        load.note_session(c, sid, "claude", "main", folder, "")
    load.tally(c, sids)
    return {"prompts": len(rows), "added": new, "sessions": len(sids)}


def run_tests(c, folder: str) -> int:
    """Each case is a JSON file: {"ask": "...", "searches": ["...", ...], "must": ["...", ...]}.
    Every `must` text has to appear in what the searches return, within the first hits."""
    bad = 0
    for f in sorted(Path(folder).glob("*.json")):
        case = json.loads(f.read_text(encoding="utf-8"))
        got = "\n".join(search.as_text(search.search(c, q, limit=8)) for q in case["searches"]).lower()
        missing = [m for m in case["must"] if m.lower() not in got]
        print(f"{'ok  ' if not missing else 'FAIL'} {f.stem}: {len(case['searches'])} searches" + (f"; not found: {missing}" if missing else ""))
        bad += bool(missing)
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m sutradhar_memory", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("inventory"); p.add_argument("--out", default=""); p.add_argument("--workers", type=int, default=8)
    p = sub.add_parser("load"); p.add_argument("--workers", type=int, default=6)
    sub.add_parser("docs"); sub.add_parser("counts")
    p = sub.add_parser("corpus"); p.add_argument("file"); p.add_argument("--place", required=True)
    p = sub.add_parser("prompts"); p.add_argument("file")
    p = sub.add_parser("search"); p.add_argument("q", nargs="?", default=""); p.add_argument("--open", default="")
    p.add_argument("--in", dest="where", default="all"); p.add_argument("--limit", type=int, default=8)
    p = sub.add_parser("test"); p.add_argument("folder")
    a = ap.parse_args(argv)
    if a.cmd == "inventory":
        out = json.dumps(inventory(a.workers), indent=1)
        if a.out:
            Path(a.out).parent.mkdir(parents=True, exist_ok=True)
            Path(a.out).write_text(out, encoding="utf-8")
        print(out)
    elif a.cmd == "load":
        start = time.time()
        with mp.Pool(a.workers) as pool:
            parts = pool.map(_load_part, [(i, a.workers) for i in range(a.workers)])
        total = {k: sum(p[k] for p in parts) for k in parts[0]}
        print(json.dumps({**total, "seconds": round(time.time() - start)}))
    elif a.cmd == "docs":
        print(load.sweep_docs(connect), "files changed")
    else:
        with connect() as c:
            if a.cmd == "counts":
                print(json.dumps(counts(c), indent=1))
            elif a.cmd == "corpus":
                print(json.dumps(add_corpus(c, a.file, a.place)))
            elif a.cmd == "prompts":
                print(json.dumps(add_prompts(c, a.file)))
            elif a.cmd == "test":
                return run_tests(c, a.folder)
            elif a.open:
                print(json.dumps(search.open_chat(c, a.open.removeprefix("c:")), indent=1, default=str))
            else:
                print(search.as_text(search.search(c, a.q, a.where, a.limit)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
