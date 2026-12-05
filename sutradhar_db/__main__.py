# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Sutradhar database tool.

  python -m sutradhar_db init                      create the database and apply migrations (admin)
  python -m sutradhar_db writer-add NAME --kind K  give a writer its own login and signing key (admin)
  python -m sutradhar_db key-new NAME               make a signing key here; register it on the server
  python -m sutradhar_db import --as NAME          load the ticket files; safe to repeat
  python -m sutradhar_db compare-files --as NAME   check the database against the ticket files
  python -m sutradhar_db stats --as NAME           counts, same line as `sutradhar.py stats`
  python -m sutradhar_db show T-0001 --as NAME     a ticket's state and its events
  python -m sutradhar_db change T-0001 --as NAME --set key=value [--set ...]
  python -m sutradhar_db note T-0001 --as NAME "text"
  python -m sutradhar_db verify --as NAME          signatures, hash chains, state against events
  python -m sutradhar_db export DIR --as NAME      write every ticket as a file; commits if DIR is a git repo
  python -m sutradhar_db rebuild                   recompute every ticket from its events (admin)

--db NAME (or NG_NEXT_SUTRADHAR_DB) picks the database; the default is `sutradhar`.
Makes no model calls. Talks only to the local PostgreSQL.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import sys
import uuid
from pathlib import Path

from . import signing

try:
    from . import store
except ImportError:          # a machine without the database driver can still make its keys
    store = None

IMPORT_NS = uuid.UUID("6f0f3d4e-7a53-4c0e-9d57-3a8c1b0e5d21")


def file_tool():
    """The file-ledger tool, for its parser and checker."""
    p = Path(__file__).resolve().parent.parent / "tools" / "sutradhar.py"
    spec = importlib.util.spec_from_file_location("sutradhar_files", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read_files(ft):
    """Every ticket file as (id, fields, raw text, sha256 of the bytes)."""
    d = ft.data_dir()
    bad = 0
    tickets = ft.all_tickets(d)
    wf = ft.writer_required_from(d)
    for t in tickets:
        for msg in ft.problems(t, wf):
            print(f"{t.get('id')}: {msg}")
            bad += 1
    if bad:
        sys.exit(f"{bad} problem(s) in the ticket files; fix them before importing")
    out = []
    for t in tickets:
        raw = t["_path"].read_bytes()
        fields = {k: v for k, v in t.items() if not k.startswith("_")}
        out.append((t["id"], fields, raw.decode("utf-8"), hashlib.sha256(raw).hexdigest(),
                    t["_path"].name))
    return out


def db_import_state(conn):
    rows = conn.execute("""
        select t.id, t.fields,
               (select e.kind from events e where e.ticket_id = t.id and e.seq = t.last_seq) as last_kind,
               (select e.payload->'file'->>'sha256' from events e
                 where e.ticket_id = t.id and e.kind = 'ticket.imported'
                 order by e.seq desc limit 1) as sha
        from tickets t""").fetchall()
    return {r["id"]: r for r in rows}


def cmd_init(a):
    created = store.init_db(a.db)
    done = store.migrate(a.db)
    print(f"database {a.db}: {'created' if created else 'already there'}; "
          f"migrations applied now: {', '.join(done) if done else 'none'}")
    return 0


def cmd_writer_add(a):
    if a.pubkey:
        # The key was made on another machine (`key-new` there). Record it; no login here.
        pub = bytes.fromhex(a.pubkey)
        store.register_writer(a.db, a.name, signing.key_id_of(pub), pub, a.kind)
        print(f"writer {a.name}: key {signing.key_id_of(pub)} recorded in {a.db}, no login on this machine")
        return 0
    try:
        w, new = signing.load_writer(a.name), False
    except FileNotFoundError:
        w, new = signing.create_writer(a.name), True
    store.register_writer(a.db, w.name, w.key_id, w.public_bytes, a.kind, w.role, w.password,
                          new, a.relay)
    print(f"writer {w.name}: login {w.role}, key {w.key_id}, "
          f"{'new credential file written' if new else 'existing credential file reused'}, "
          f"registered in {a.db}{', may relay' if a.relay else ''}")
    return 0


def cmd_key_new(a):
    """Make a signing key on this machine for a writer whose database is elsewhere."""
    from sutradhar_agent import settings
    try:
        w, new = signing.load_writer(a.name), False
    except FileNotFoundError:
        w, new = signing.create_writer(a.name, with_login=False), True
    print(f"writer {w.name}: key {w.key_id} ({'new' if new else 'existing'})")
    print(f"public key: {w.public_bytes.hex()}")
    print(f"on {settings.server()}: python -m sutradhar_db writer-add {w.name} --kind KIND --pubkey {w.public_bytes.hex()}")
    return 0


def cmd_import(a):
    files = read_files(file_tool())
    w = signing.load_writer(a.writer)
    n = {"imported": 0, "re-imported": 0, "unchanged": 0, "conflict": 0}
    with store.connect(w, a.db) as conn:
        have = db_import_state(conn)
        for tid, fields, text, sha, name in files:
            cur = have.get(tid)
            if cur and cur["sha"] == sha:
                n["unchanged"] += 1
                continue
            if cur and cur["last_kind"] != "ticket.imported":
                print(f"{tid}: changed in the file and in the database; left alone")
                n["conflict"] += 1
                continue
            payload = {"fields": fields, "file": {"name": name, "sha256": sha, "text": text}}
            store.append(conn, w, tid, "ticket.imported", payload,
                         event_id=uuid.uuid5(IMPORT_NS, f"{tid}:{sha}"))
            conn.commit()
            n["re-imported" if cur else "imported"] += 1
    print(f"{len(files)} files: " + ", ".join(f"{k} {v}" for k, v in n.items()))
    return 1 if n["conflict"] else 0


def cmd_compare_files(a):
    files = read_files(file_tool())
    w = signing.load_writer(a.writer)
    with store.connect(w, a.db) as conn:
        have = db_import_state(conn)
    bad = 0
    for tid, fields, _text, sha, _name in files:
        cur = have.pop(tid, None)
        if cur is None:
            print(f"{tid}: in the files, not in the database")
        elif cur["fields"] != fields:
            print(f"{tid}: fields differ")
        elif cur["sha"] != sha:
            print(f"{tid}: file changed since import")
        else:
            continue
        bad += 1
    for tid in sorted(have):
        print(f"{tid}: in the database, not in the files")
        bad += 1
    print(f"{len(files)} files compared with the database, {bad} difference(s)")
    return 1 if bad else 0


def cmd_stats(a):
    with store.connect(signing.load_writer(a.writer), a.db) as conn:
        print(store.stats_line(conn))
    return 0


def cmd_show(a):
    with store.connect(signing.load_writer(a.writer), a.db) as conn:
        t = conn.execute("select * from tickets where id = %s", (a.ticket,)).fetchone()
        if not t:
            sys.exit(f"no such ticket: {a.ticket}")
        rebuilt = conn.execute("select fields from tickets_from_events where id = %s",
                               (a.ticket,)).fetchone()["fields"]
        print(f"{t['id']}  status={t['status']}  lane={t['lane']}  events={t['last_seq']}")
        if a.fields:
            print(json.dumps(t["fields"], indent=2, ensure_ascii=False))
        print("stored state equals state rebuilt from events:", rebuilt == t["fields"])
        print("seq  when (writer's clock, UTC)        writer      key               kind             what")
        for e in conn.execute("select seq, at at time zone 'UTC' as at, writer, key_id, kind, payload, hash "
                              "from events where ticket_id = %s order by seq", (a.ticket,)):
            p = e["payload"]
            what = (json.dumps(p["set"], ensure_ascii=False) if e["kind"] == "ticket.changed"
                    else p.get("text", "") if e["kind"] == "ticket.note"
                    else f"{len(p['fields'])} fields")
            if p.get("note"):
                what += f"  note: {p['note']}"
            print(f"{e['seq']:<4} {e['at'].isoformat(sep=' ', timespec='seconds'):<32} {e['writer']:<11} "
                  f"{e['key_id']:<17} {e['kind']:<16} {what}")
    return 0


def parse_set(pairs):
    out = {}
    for p in pairs:
        k, sep, v = p.partition("=")
        if not sep or not k:
            sys.exit(f"--set needs key=value, got {p!r}")
        out[k] = json.loads(v) if v[:1] in ('"', "[") else v
    return out


def cmd_change(a):
    w = signing.load_writer(a.writer)
    payload = {"set": parse_set(a.set)}
    if a.note:
        payload["note"] = a.note
    with store.connect(w, a.db) as conn:
        e = store.append(conn, w, a.ticket, "ticket.changed", payload)
        conn.commit()
    print(f"{e['ticket_id']} #{e['seq']} {e['kind']} by {e['writer']} at {e['at'].isoformat()} "
          f"hash {bytes(e['hash']).hex()[:16]}")
    return 0


def cmd_note(a):
    w = signing.load_writer(a.writer)
    with store.connect(w, a.db) as conn:
        e = store.append(conn, w, a.ticket, "ticket.note", {"text": a.text})
        conn.commit()
    print(f"{e['ticket_id']} #{e['seq']} {e['kind']} by {e['writer']} at {e['at'].isoformat()}")
    return 0


def cmd_verify(a):
    with store.connect(signing.load_writer(a.writer), a.db) as conn:
        counts, problems = store.verify_ledger(conn)
        drift = conn.execute("select id, problem from tickets_drift order by id").fetchall()
    for p in problems:
        print(p)
    for d in drift:
        print(f"{d['id']}: {d['problem']} (database's own check)")
    print(f"{counts['events']} events, {counts['tickets']} tickets, {counts['writers']} writers: "
          f"{len(problems)} problem(s), {len(drift)} drifted ticket(s)")
    return 1 if problems or drift else 0


def cmd_export(a):
    """Write every ticket as a file. In a git repository the result is committed."""
    import subprocess
    from . import export
    out = Path(a.dir)
    (out / "tickets").mkdir(parents=True, exist_ok=True)
    with store.connect(signing.load_writer(a.writer), a.db) as conn:
        rows = export.all_rendered(conn)
        line = store.stats_line(conn)
    keep = set()
    for r in rows:
        f = out / "tickets" / f"{r['id']}.md"
        keep.add(f.name)
        data = r["text"].encode("utf-8")
        if not f.is_file() or f.read_bytes() != data:
            f.write_bytes(data)
    stray = [f.name for f in (out / "tickets").glob("*.md") if f.name not in keep]
    print(f"{len(rows)} tickets written to {out / 'tickets'}" + (f"; {len(stray)} file(s) there are not in the database: {', '.join(stray[:5])}" if stray else ""))
    if (out / ".git").is_dir():
        git = ["git", "-C", str(out)]
        subprocess.run(git + ["add", "-A"], check=True)
        if subprocess.run(git + ["diff", "--cached", "--quiet"]).returncode:
            subprocess.run(git + ["-c", "user.name=sutradhar-export", "-c", "user.email=export@sutradhar.invalid",
                                  "commit", "-q", "-m", f"Export: {line}"], check=True)
            print("committed")
        else:
            print("no change since the last export")
    return 0


def cmd_rebuild(a):
    n = store.admin_psql("select sutradhar.rebuild_tickets()", a.db, tuples=True).strip()
    print(f"{n} tickets rebuilt from events in {a.db}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m sutradhar_db", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=os.environ.get("NG_NEXT_SUTRADHAR_DB", "sutradhar"))
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, fn, writer=True):
        p = sub.add_parser(name)
        p.set_defaults(fn=fn)
        if writer:
            p.add_argument("--as", dest="writer", default=os.environ.get("NG_NEXT_SUTRADHAR_WRITER"),
                           required=not os.environ.get("NG_NEXT_SUTRADHAR_WRITER"))
        return p

    add("init", cmd_init, writer=False)
    p = add("writer-add", cmd_writer_add, writer=False)
    p.add_argument("name")
    p.add_argument("--kind", required=True, choices=("owner", "agent", "script"))
    p.add_argument("--pubkey", default="", help="hex public key made elsewhere with key-new")
    p.add_argument("--relay", action="store_true", help="this login may store writes signed by others")
    p = add("key-new", cmd_key_new, writer=False)
    p.add_argument("name")
    add("import", cmd_import)
    add("compare-files", cmd_compare_files)
    add("stats", cmd_stats)
    p = add("show", cmd_show)
    p.add_argument("ticket")
    p.add_argument("--fields", action="store_true", help="also print the ticket's fields")
    p = add("change", cmd_change)
    p.add_argument("ticket")
    p.add_argument("--set", action="append", required=True, metavar="KEY=VALUE")
    p.add_argument("--note", default="")
    p = add("note", cmd_note)
    p.add_argument("ticket")
    p.add_argument("text")
    add("verify", cmd_verify)
    p = add("export", cmd_export)
    p.add_argument("dir")
    add("rebuild", cmd_rebuild, writer=False)

    a = ap.parse_args()
    if store is None and a.cmd != "key-new":
        sys.exit("this machine has no database driver (psycopg); only key-new works here")
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
