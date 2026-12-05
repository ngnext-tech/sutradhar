# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Commands for the store that is searched. Run on the server, in the app folder.

  python -m sutradhar_memory inventory [--out FILE]   count what every transcript holds; reads only, stores nothing
  python -m sutradhar_memory load [--workers N]       read everything new in the archive into the store
  python -m sutradhar_memory docs                     bring the copy of Sutradhar's own files up to date
  python -m sutradhar_memory corpus-need KEYS --place P --out NEED    which turns of a corpus no file gave
  python -m sutradhar_memory corpus FILE --place P    store those turns, marked as not an original transcript
  python -m sutradhar_memory corpus-unheld KEYS --place P --out LIST   every turn no stored message has the time of
  python -m sutradhar_memory corpus-check TURNS [--out MISSING]        put each of those in one class, by its content
  python -m sutradhar_memory prompts HISTORY          add the owner's prompts for threads of which nothing else is left
  python -m sutradhar_memory counts                   what the store holds now
  python -m sutradhar_memory verify                   read every transcript again and check each message is in the store
  python -m sutradhar_memory usage [--workers N]      read what every session spent in tokens from the archive
  python -m sutradhar_memory usage-corpus FOLDER      take over from a corpus the figures no transcript can give again
  python -m sutradhar_memory tokens [--compare SESSIONS]   the monthly rollup; or the store beside the corpus, session by session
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

from . import check, load, parse, search


def connect():
    from sutradhar_db import signing, store
    return store.connect(signing.load_writer("console"))


def _share(rel: str, n: int) -> int:
    ids = parse.SESSION_ID.findall(rel)
    return int(hashlib.sha1((ids[0] if ids else rel).encode()).hexdigest(), 16) % n


def _load_part(args) -> dict:
    i, n = args
    return load.sweep(connect, only=lambda place, tool, rel: _share(rel, n) == i, log=lambda s: print(s, flush=True))


def _use_part(args) -> dict:
    i, n = args
    return load.sweep_use(connect, only=lambda place, tool, rel: _share(rel, n) == i, log=lambda s: print(s, flush=True))


def usage_from_corpus(c, folder: str) -> dict:
    """Take over from a corpus what no transcript can give again (`folder`: a plain export of
    that corpus: its session records and its record of each answer).

    Claude: the corpus's record of every answer and the sessions that hold it is taken
    whole. An answer is a unit under its own id, so one the files also give is the same
    unit and is not counted twice. Codex, and Claude sessions the corpus holds only as an
    estimate: the corpus's figure per model is taken as one unit, and only for a session
    of which the files give nothing."""
    import gzip
    real = lambda sid: not sid.endswith(".pre-move") and "srvtail" not in sid
    alias = {r["id"].rsplit(":", 1)[1]: r["id"] for r in c.execute("select id from mem_sessions where id like '%:agent-%'")}
    known = lambda sid: alias.get(sid, sid)
    n = {"answers": 0, "claims": 0, "sessions": 0, "sessions_new_to_the_store": 0, "taken_whole": 0, "rest_of_an_estimate_kept": 0}
    rows: list[dict] = []
    f = Path(folder) / "claude_messages.jsonl.gz"
    if f.exists():
        for line in gzip.open(f, "rt", encoding="utf-8"):
            d = json.loads(line)
            if str(d["_id"]).startswith("row:"):
                continue                       # an answer with no id of its own: not safe to match across sessions
            n["answers"] += 1
            for cl in d.get("claims") or []:
                if not real(cl["s"]):
                    continue
                n["claims"] += 1
                rows.append({"session": known(cl["s"]), "unit": f"c:{d['_id']}", "model": d.get("model") or "", "at": None,
                             "fresh": int(d.get("fi") or 0), "cache_read": int(d.get("cr") or 0), "cache_write": int(d.get("cw") or 0),
                             "output": int(d.get("ot") or 0), "reasoning": 0, "total": 0})
            if len(rows) >= load.BATCH:
                load.store_use(c, rows, "corpus")
                rows.clear()
        load.store_use(c, rows, "corpus")
    from . import tokens
    owned = tokens.by_session(c)
    have = {r["id"] for r in c.execute("select id from mem_sessions")}
    with_units = {r["session"] for r in c.execute("select distinct session from mem_use where unit not like 'corpus:%'")}
    tool = {"claude_code": "claude", "codex": "codex", "grok": "grok"}
    for line in gzip.open(Path(folder) / "sessions.jsonl.gz", "rt", encoding="utf-8"):
        d = json.loads(line)
        if not real(d["_id"]):
            continue
        sid, n["sessions"] = known(d["_id"]), n["sessions"] + 1
        if sid not in have:
            c.execute("insert into mem_sessions (id, tool, kind, folder) values (%s, %s, 'main', %s) on conflict (id) do nothing",
                      (sid, tool.get(d.get("source_agent"), "claude"), d.get("cwd") or ""))
            have.add(sid)
            n["sessions_new_to_the_store"] += 1
        started = d.get("start_ts") if isinstance(d.get("start_ts"), str) and load.WHEN.match(d["start_ts"]) else None
        c.execute("update mem_sessions set started = least(started, %s::timestamptz), parent = case when parent = '' then %s else parent end "
                  "where id = %s", (started, d.get("fork_parent_id") or "", sid))
        usage = d.get("usage") or {}
        theirs = int(usage.get("total_tokens") or 0)
        if sid in with_units and (d.get("usage_dedup") or {}).get("basis") == "estimated_ratio" and theirs:
            # The corpus knew this transcript was gone and kept an estimate of the whole. A
            # shorter copy of the file exists: what it holds is counted from it, and the
            # rest of the estimate is kept as one unit per model, so the spend is not lost.
            ours = owned.get(sid, {})
            rest = []
            for m, u in (d.get("usage_by_model") or {}).items():
                o = ours.get(m, {})
                r = {k: max(0, int(u.get(f) or 0) - int(o.get(f) or 0)) for k, f in
                     (("fresh", "fresh_input_tokens"), ("cache_read", "cache_read_tokens"), ("cache_write", "cache_write_tokens"), ("output", "output_tokens"))}
                if sum(r.values()):
                    rest.append({"session": sid, "unit": f"corpus:rest:{m}", "model": m, "at": None, **r, "reasoning": 0, "total": sum(r.values())})
            if rest and not c.execute("select 1 from mem_use where session = %s and unit like 'corpus:rest:%%'", (sid,)).fetchone():
                load.store_use(c, rest, "corpus")
                n["rest_of_an_estimate_kept"] += 1
            continue
        if sid in with_units or not theirs:
            continue
        # Two corpora may hold the same lost session, one as a counted or estimated figure
        # and one as the older sum per record, which counts an answer two or three times:
        # the smaller figure is the better one.
        was = c.execute("select coalesce(sum(case when total > 0 then total else fresh + cache_read + cache_write + output end), 0) as n "
                        "from mem_use where session = %s and unit like 'corpus:%%'", (sid,)).fetchone()["n"]
        if was and was <= theirs:
            continue
        c.execute("delete from mem_use where session = %s and unit like 'corpus:%%'", (sid,))
        by_model = d.get("usage_by_model") or {d.get("model_primary") or "<unknown>": usage}
        whole = [{"session": sid, "unit": f"corpus:{m}", "model": "" if m == "<unknown>" else m, "at": None,
                  "fresh": int(u.get("fresh_input_tokens") or 0), "cache_read": int(u.get("cache_read_tokens") or 0),
                  "cache_write": int(u.get("cache_write_tokens") or 0), "output": int(u.get("output_tokens") or 0),
                  "reasoning": int(u.get("reasoning_tokens") or 0), "total": int(u.get("total_tokens") or 0)}
                 for m, u in by_model.items() if isinstance(u, dict)]
        load.store_use(c, whole, "corpus")
        n["taken_whole"] += 1
    return n


def tokens_compare(c, path: str) -> dict:
    """The store's figures per session beside the corpus's own (`path`: the session records
    from a plain export of that corpus). Says how many sessions agree to the token."""
    import gzip
    from . import tokens
    mine = tokens.by_session(c)
    alias = {}
    for sid in mine:
        if ":agent-" in sid:
            alias[sid.rsplit(":", 1)[1]] = sid
    files = {r["session"] for r in c.execute("select distinct session from mem_use where origin = 'file'")}
    n = {"sessions_in_the_corpus_with_tokens": 0, "same_to_the_token": 0, "different": 0, "not_in_the_store": 0}
    sums = {"corpus": 0, "store_same_sessions": 0}
    worst = []
    for line in gzip.open(path, "rt", encoding="utf-8"):
        d = json.loads(line)
        theirs = int((d.get("usage") or {}).get("total_tokens") or 0)
        if not theirs:
            continue
        n["sessions_in_the_corpus_with_tokens"] += 1
        sid = d["_id"] if d["_id"] in mine else alias.get(d["_id"], d["_id"])
        sums["corpus"] += theirs
        if sid not in mine or sid not in files and sid not in mine:
            n["not_in_the_store"] += 1
            continue
        ours = sum(u["total_tokens"] for u in mine[sid].values())
        sums["store_same_sessions"] += ours
        if ours == theirs:
            n["same_to_the_token"] += 1
        else:
            n["different"] += 1
            worst.append((abs(ours - theirs), d["_id"], d.get("source_agent"), theirs, ours, (d.get("usage_dedup") or {}).get("basis") or ""))
    worst.sort(reverse=True)
    return {**n, **sums, "store_all_sessions": sum(u["total_tokens"] for m in mine.values() for u in m.values()),
            "largest_differences": [{"session": w[1], "cli": w[2], "corpus": w[3], "store": w[4], "basis": w[5]} for w in worst[:15]]}


def _count_file(args):
    place, tool, rel, f = args
    try:
        keys, sessions = [], set()
        for m in load.messages(tool, rel, Path(f))[0]:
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


def _keys_of(args):
    place, tool, rel, f = args
    try:
        return [(m["key"], m["session"]) for m in load.messages(tool, rel, Path(f))[0] if "key" in m], ""
    except Exception as e:
        return [], f"{place}/{tool}/{rel}: {e!r}"


def verify(workers: int) -> dict:
    """Read every transcript again and check that each message it holds is in the store,
    and listed under its session. Reads the sources; changes nothing but a scratch table."""
    files = [(p, t, r, str(f)) for p, t, r, f in load.transcript_files()]
    failed, n = [], 0
    with connect() as c:
        c.execute("create temp table mem_check (key text, session text) on commit drop")
        with mp.Pool(workers) as pool, c.cursor().copy("copy mem_check (key, session) from stdin") as cp:
            for keys, err in pool.imap_unordered(_keys_of, files, chunksize=8):
                if err:
                    failed.append(err)
                for k in keys:
                    cp.write_row(k)
                    n += 1
        c.execute("analyze mem_check")
        one = lambda q: c.execute(q).fetchone()["n"]
        return {"files_read": len(files), "files_that_could_not_be_read": failed[:20], "messages_read": n,
                "distinct_messages_read": one("select count(distinct key) as n from mem_check"),
                "of_them_missing_from_the_store": one("select count(*) as n from (select distinct key from mem_check) t "
                                                      "where not exists (select 1 from mem_messages m where m.key = t.key)"),
                "distinct_sessions_read": one("select count(distinct session) as n from mem_check"),
                "of_them_missing_from_the_store_sessions": one("select count(*) as n from (select distinct session from mem_check) t "
                                                               "where not exists (select 1 from mem_sessions s where s.id = t.session)"),
                "missing_are_in_sessions": {r["session"]: r["n"] for r in c.execute(
                    "select t.session, count(*) as n from (select distinct session, key from mem_check) t "
                    "where not exists (select 1 from mem_messages m where m.key = t.key) group by 1 order by 2 desc limit 12")},
                "session_listings_missing": one("select count(*) as n from (select distinct session, key from mem_check) t "
                                                "where not exists (select 1 from mem_in i where i.session = t.session and i.key = t.key)")}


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


def _held_by_time(c, path: str, place: str) -> tuple[int, int]:
    """Read a key export into a scratch table and mark each turn that a stored message
    has the exact time of. Those messages are marked as also found in this corpus."""
    seen = load.bit(place)
    c.execute("create temp table mem_key (session text, idx int, at timestamptz, held boolean not null default false) on commit drop")
    n = 0
    with open(path, encoding="utf-8") as fh, c.cursor().copy("copy mem_key (session, idx, at) from stdin") as cp:
        for line in fh:
            sid, idx, ts = json.loads(line)
            cp.write_row((sid, idx, ts if isinstance(ts, str) and load.WHEN.match(ts) else None))
            n += 1
    c.execute("create index on mem_key (at)")
    c.execute("create index on mem_key (session)")
    c.execute("analyze mem_key")
    held = c.execute("update mem_messages m set seen = m.seen | %s from (select distinct at from mem_key where at is not null) t "
                     "where m.at = t.at and m.seen & %s = 0", (seen, seen)).rowcount
    c.execute("update mem_key k set held = true where k.at is not null and exists (select 1 from mem_messages m where m.at = k.at)")
    return n, held


def corpus_unheld(c, path: str, place: str) -> tuple[dict, dict]:
    """Every turn of a corpus that no stored message has the exact time of: the ones
    `corpus-check` must account for one by one. Same shape as what `corpus-need` writes."""
    n, held = _held_by_time(c, path, place)
    out: dict = {}
    for r in c.execute("select session, idx from mem_key where not held order by session, idx"):
        out.setdefault(r["session"], []).append(r["idx"])
    left = sum(len(v) for v in out.values())
    return out, {"turns_in_corpus": n, "held_by_time": n - left, "not_held_by_time": left, "in_sessions": len(out),
                 "messages_marked_as_also_in_this_corpus": held}


def corpus_need(c, path: str, place: str) -> tuple[dict, dict]:
    """Which turns of a corpus no transcript file gave. `path` is the key export: one line
    per turn, [session, position, time].

    A turn is held already when a stored message has its exact time: that message is then
    marked as also found in this corpus. For the rest, what the files cover of a session is
    worked out: from the messages the files gave under that session's id, or, where the
    files hold the thread under another id (a subagent, a thread spliced into another),
    from the turns of it that were found by time. A turn is then wanted only if it lies
    before the first or after the last moment covered (a file that is an old snapshot of a
    longer thread). A turn inside is something the reader left out on purpose (what a CLI
    puts around a message), not lost history. A session of which the files hold nothing
    at all is wanted whole. Grok records no times: a Grok session is wanted whole only when
    no file gave that session."""
    n, held = _held_by_time(c, path, place)
    rows = c.execute(
        "with files as (select i.session, min(m.at) as a, max(m.at) as b from mem_in i join mem_messages m on m.key = i.key "
        "  where m.origin = 'file' and i.session in (select distinct session from mem_key) group by i.session), "
        "found as (select session, min(at) filter (where held) as a, max(at) filter (where held) as b, "
        "  count(*) filter (where held) as n from mem_key group by session), "
        "span as (select f.session, least(x.a, f.a) as a, greatest(x.b, f.b) as b, "
        "  (x.session is not null or f.n > 0) as known from found f left join files x on x.session = f.session) "
        "select k.session, k.idx, s.known from mem_key k join span s on s.session = k.session "
        "where not k.held and (not s.known or (k.at is not null and s.a is not null and "
        "  (k.at < s.a - interval '1 second' or k.at > s.b + interval '1 second'))) "
        "order by k.session, k.idx").fetchall()
    need: dict = {}
    whole = set()
    for r in rows:
        need.setdefault(r["session"], []).append(r["idx"])
        if not r["known"]:
            whole.add(r["session"])
    left = c.execute("select count(*) as n from mem_key where not held").fetchone()["n"] - len(rows)
    return need, {"turns_in_corpus": n, "turns_already_held_by_time": n - left - len(rows),
                  "messages_marked_as_also_in_this_corpus": held,
                  "sessions_with_no_file": len(whole), "turns_of_sessions_with_no_file": sum(len(need[x]) for x in whole),
                  "sessions_longer_in_corpus_than_in_files": len(need) - len(whole),
                  "turns_wanted_from_longer_sessions": sum(len(v) for k, v in need.items() if k not in whole),
                  "turns_inside_what_files_cover_left_out": left}


def add_corpus(c, path: str, place: str) -> dict:
    """Store the turns of a corpus export (made from what `corpus-need` asked for). They are
    marked as coming from the corpus: not an original transcript."""
    seen, rows, sids, done = load.bit(place), [], {}, {"turns": 0, "added": 0, "empty": 0}
    held = {r["id"] for r in c.execute("select id from mem_sessions")}

    def flush():
        if rows:
            done["added"] += load.store(c, rows, seen, "corpus")
            rows.clear()

    for line in open(path, encoding="utf-8"):
        t = json.loads(line)
        done["turns"] += 1
        text = parse.said_by_user(t.get("text") or "") if t.get("role") == "user" else (t.get("text") or "")
        if not (text.strip() or t.get("command") or t.get("output")):
            done["empty"] += 1
            continue
        sid = t["session"]
        key = check.corpus_key(t, text)
        rows.append({"key": key, "session": sid, "at": t.get("ts"), "role": t["role"], "text": parse.clean(text)[:parse.TEXT_UP_TO],
                     "command": parse.clean(t.get("command"))[:parse.COMMAND_UP_TO], "output": parse.trim_output(t.get("output") or ""),
                     "seq": t["idx"]})
        if sid not in sids:
            sids[sid] = (t.get("tool") or "claude", t.get("folder") or "",
                         " ".join(text.split())[:120] if t["role"] == "user" else "")
        if len(rows) >= load.BATCH:
            flush()
    flush()
    for sid, (tool, folder, title) in sids.items():
        load.note_session(c, sid, tool, "main", folder, title if sid not in held else "")
    load.tally(c, sids)
    done["sessions"] = len(sids)
    return done


def add_prompts(c, path: str) -> dict:
    """The owner's prompts for threads of which nothing else is left. `path` is a Claude
    Code prompt history (one JSON line per prompt: display, timestamp, project, sessionId).
    Only sessions that the store holds nothing of are added, and only what he typed."""
    import datetime as dt
    held = {r["id"] for r in c.execute("select id from mem_sessions where messages > 0")}
    rows, sids, skipped = [], {}, 0
    for i, line in enumerate(open(path, encoding="utf-8", errors="replace")):
        try:
            t = json.loads(line)
        except ValueError:
            continue
        sid, text = t.get("sessionId"), (t.get("display") or "").strip()
        if not sid or not text or text.startswith("/") and " " not in text:
            continue
        if sid in held:
            skipped += 1
            continue
        ts = t.get("timestamp")
        at = dt.datetime.fromtimestamp(ts / 1000, dt.timezone.utc).isoformat() if isinstance(ts, (int, float)) else None
        rows.append({"key": "p:" + hashlib.sha1(f"{sid}|{ts}|{text}".encode("utf-8", "replace")).hexdigest()[:32],
                     "session": sid, "at": at, "role": "user", "text": parse.clean(text)[:parse.TEXT_UP_TO],
                     "command": "", "output": "", "seq": i})
        if sid not in sids:
            sids[sid] = (t.get("project") or "", " ".join(text.split())[:120])
    new = 0
    for i in range(0, len(rows), load.BATCH):
        new += load.store(c, rows[i:i + load.BATCH], load.PLACE_BIT["prompts"], "prompt")
    for sid, (folder, title) in sids.items():
        load.note_session(c, sid, "claude", "main", folder, title)
    load.tally(c, sids)
    return {"prompts_of_lost_threads": len(rows), "added": new, "threads": len(sids), "prompts_of_threads_already_held": skipped}


def run_tests(c, folder: str) -> int:
    """Each case is a JSON file: {"ask": "...", "searches": ["...", ...], "must": ["...", ...]}.
    Every `must` text has to appear in what the searches return, within the first hits."""
    bad = 0
    for f in sorted(Path(folder).glob("*.json")):
        case = json.loads(f.read_text(encoding="utf-8"))
        got = ""
        for q in case["searches"]:
            res = search.search(c, q, limit=8)
            got += search.as_text(res) + "\n"
            for h in res["chats"][:4]:                 # an agent opens the best hits: the whole message counts
                got += "\n".join(m["said"] + " " + m["command"] for m in search.open_chat(c, h["ref"][2:], 0)["messages"]) + "\n"
        got = got.lower()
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
    p = sub.add_parser("verify"); p.add_argument("--workers", type=int, default=8)
    p = sub.add_parser("usage"); p.add_argument("--workers", type=int, default=6)
    p = sub.add_parser("tokens"); p.add_argument("--compare", default="")
    p = sub.add_parser("usage-corpus"); p.add_argument("folder")
    p = sub.add_parser("corpus"); p.add_argument("file"); p.add_argument("--place", required=True)
    p = sub.add_parser("corpus-need"); p.add_argument("file"); p.add_argument("--place", required=True); p.add_argument("--out", required=True)
    p = sub.add_parser("corpus-unheld"); p.add_argument("file"); p.add_argument("--place", required=True); p.add_argument("--out", required=True)
    p = sub.add_parser("corpus-check"); p.add_argument("file"); p.add_argument("--out", default="")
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
    elif a.cmd == "usage":
        start = time.time()
        with mp.Pool(a.workers) as pool:
            parts = pool.map(_use_part, [(i, a.workers) for i in range(a.workers)])
        print(json.dumps({**{k: sum(p[k] for p in parts) for k in parts[0]}, "seconds": round(time.time() - start)}))
    elif a.cmd == "verify":
        print(json.dumps(verify(a.workers), indent=1))
    elif a.cmd == "docs":
        print(load.sweep_docs(connect), "files changed")
    else:
        with connect() as c:
            if a.cmd == "counts":
                print(json.dumps(counts(c), indent=1))
            elif a.cmd == "corpus-need":
                need, said = corpus_need(c, a.file, a.place)
                Path(a.out).write_text(json.dumps(need), encoding="utf-8")
                print(json.dumps(said, indent=1))
            elif a.cmd == "corpus-unheld":
                out, said = corpus_unheld(c, a.file, a.place)
                Path(a.out).write_text(json.dumps(out), encoding="utf-8")
                print(json.dumps(said, indent=1))
            elif a.cmd == "usage-corpus":
                print(json.dumps(usage_from_corpus(c, a.folder), indent=1))
            elif a.cmd == "tokens":
                from . import tokens
                print(json.dumps(tokens_compare(c, a.compare) if a.compare else tokens.monthly(c), indent=1))
            elif a.cmd == "corpus-check":
                from . import check
                print(json.dumps(check.account(c, a.file, a.out), indent=1))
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
