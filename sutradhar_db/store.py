# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Reading and writing the ledger in PostgreSQL.

Writers connect as their own login over localhost. Administrative work (creating the
database, migrations, registering a writer) goes through the local superuser with
`sudo -u postgres psql`, with SQL on standard input so nothing secret is in a command line.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shlex
import subprocess
import uuid
from pathlib import Path

import psycopg
import psycopg.types.json
from psycopg.rows import dict_row

from . import signing
from .signing import Writer

STATUSES = ("open", "waiting-owner", "waiting-outside", "done", "dropped")
MIGRATIONS = Path(__file__).resolve().parent.parent / "db" / "migrations"


def default_db() -> str:
    return os.environ.get("NG_NEXT_SUTRADHAR_DB", "sutradhar")


def connect(writer: Writer, db: str | None = None) -> psycopg.Connection:
    return psycopg.connect(
        host=os.environ.get("NG_NEXT_SUTRADHAR_DB_HOST", "127.0.0.1"),
        port=int(os.environ.get("NG_NEXT_SUTRADHAR_DB_PORT", "5432")),
        dbname=db or default_db(), user=writer.role, password=writer.password,
        row_factory=dict_row, options="-c search_path=sutradhar")


# ---------------------------------------------------------------- admin

def admin_psql(sql: str, db: str, tuples: bool = False) -> str:
    cmd = shlex.split(os.environ.get("NG_NEXT_SUTRADHAR_ADMIN_PSQL", "sudo -n -u postgres psql"))
    cmd += ["-X", "-q", "-v", "ON_ERROR_STOP=1", "-d", db]
    if tuples:
        cmd += ["-At"]
    r = subprocess.run(cmd, input=sql, capture_output=True, text=True, cwd="/", encoding="utf-8")
    if r.returncode != 0:
        raise RuntimeError(f"psql failed ({r.returncode}): {r.stderr.strip()}")
    return r.stdout


def ident(name: str) -> str:
    if not name.replace("_", "").isalnum():
        raise ValueError(f"bad identifier: {name!r}")
    return '"' + name + '"'


def init_db(db: str) -> bool:
    """Create the database if it does not exist. Returns True when it was created."""
    exists = admin_psql(f"select 1 from pg_database where datname = '{ident(db)[1:-1]}'",
                        "postgres", tuples=True).strip()
    if exists:
        return False
    admin_psql(f"create database {ident(db)} encoding 'UTF8' template template0", "postgres")
    return True


def migrate(db: str) -> list[str]:
    have = admin_psql("select to_regclass('sutradhar.schema_migrations') is not null",
                      db, tuples=True).strip()
    applied = set()
    if have == "t":
        applied = set(admin_psql("select version from sutradhar.schema_migrations",
                                 db, tuples=True).split())
    done = []
    for f in sorted(MIGRATIONS.glob("*.sql")):
        if f.stem in applied:
            continue
        # (the tables only the console writes let a migration through that says it is one: 0034)
        sql = ("begin;\nset local sutradhar.migrating = 'yes';\n" + f.read_text(encoding="utf-8")
               + f"\ninsert into sutradhar.schema_migrations (version) values ('{f.stem}');\ncommit;\n")
        admin_psql(sql, db)
        done.append(f.stem)
    return done


def register_writer(db: str, name: str, key_id: str, pubkey: bytes, kind: str,
                    role: str = "", password: str = "", new_credentials: bool = False,
                    relay: bool = False) -> None:
    """Record a writer and one of its public keys in this database.

    With a role and password the writer also gets its own database login (the server's
    writers). Without them only the key is recorded: the writer signs on another machine
    and its writes arrive through the console.
    """
    if kind not in ("owner", "agent", "script"):
        raise ValueError("kind must be owner, agent or script")
    if not signing.WRITER_NAME.match(name) or not key_id.isalnum():
        raise ValueError("bad writer name or key id")
    sql = ""
    if role:
        r = ident(role)
        verifier = signing.scram_verifier(password)
        reset = f"else alter role {r} password '{verifier}';" if new_credentials else ""
        grant = f"grant sutradhar_relay to {r};" if relay else ""
        sql += f"""
do $sut$ begin
  if not exists (select from pg_roles where rolname = '{role}') then
    create role {r} login in role sutradhar_writer password '{verifier}';
  {reset}
  end if;
end $sut$;
{grant}
"""
    db_role = f"'{role}'" if role else f"'-{name}'"   # placeholder: no login for this writer
    sql += f"""
insert into sutradhar.writers (name, db_role, kind) values ('{name}', {db_role}, '{kind}')
  on conflict (name) do nothing;
insert into sutradhar.writer_keys (key_id, writer, pubkey)
  values ('{key_id}', '{name}', decode('{pubkey.hex()}', 'hex'))
  on conflict (key_id) do nothing;
"""
    admin_psql(sql, db)


# ---------------------------------------------------------------- writing

def append(conn: psycopg.Connection, w: Writer, ticket: str, kind: str, payload: dict,
           event_id: uuid.UUID | None = None, at: dt.datetime | None = None) -> dict:
    """Sign one event and store it. Safe to repeat with the same event_id."""
    body = signing.make_body(w.name, ticket, kind, payload, event_id, at)
    row = conn.execute(
        "select id, ticket_id, seq, writer, kind, at, recorded_at, hash "
        "from append_event(%s, %s, %s)", (body, w.sign(body), w.key_id)).fetchone()
    return row


def next_ticket_id(conn: psycopg.Connection) -> str:
    return conn.execute("select next_ticket_id() as id").fetchone()["id"]


# ---------------------------------------------------------------- reading

def stats_line(conn: psycopg.Connection) -> str:
    rows = conn.execute("select status, count(*) as n from tickets group by status").fetchall()
    got = {r["status"]: r["n"] for r in rows}
    total = sum(got.values())
    return f"{total} tickets: " + ", ".join(f"{s} {got.get(s, 0)}" for s in STATUSES)


def fold_step(state: dict, kind: str, payload: dict) -> dict:
    """Same rule as ticket_fold_step() in the database."""
    if kind in ("ticket.created", "ticket.imported"):
        return dict(payload["fields"])
    if kind == "ticket.changed":
        return {**state, **payload["set"]}
    return state


def verify_ledger(conn: psycopg.Connection) -> tuple[dict, list[str]]:
    """Check every signature, every hash chain and every stored ticket against its events.

    Independent of the database's own checks: signatures and hashes are recomputed here.
    """
    problems: list[str] = []
    keys = {r["key_id"]: r for r in conn.execute("select key_id, writer, pubkey from writer_keys")}
    counts = {"events": 0, "tickets": 0, "writers": len({k["writer"] for k in keys.values()})}
    state: dict[str, dict] = {}

    cur_ticket, prev, expect_seq, fields = None, signing.ZERO_HASH, 1, {}
    with conn.cursor(name="verify_events") as cur:
        cur.execute("select id, ticket_id, seq, writer, key_id, kind, at, body, payload, sig, "
                    "prev_hash, hash from events order by ticket_id, seq")
        for e in cur:
            counts["events"] += 1
            where = f"{e['ticket_id']} #{e['seq']}"
            if e["ticket_id"] != cur_ticket:
                cur_ticket, prev, expect_seq, fields = e["ticket_id"], signing.ZERO_HASH, 1, {}
            if e["seq"] != expect_seq:
                problems.append(f"{where}: sequence gap, expected {expect_seq}")
            expect_seq = e["seq"] + 1
            try:
                b = json.loads(e["body"])
            except ValueError:
                problems.append(f"{where}: body is not JSON")
                continue
            if (b.get("id") != str(e["id"]) or b.get("ticket") != e["ticket_id"]
                    or b.get("writer") != e["writer"] or b.get("kind") != e["kind"]
                    or b.get("payload") != e["payload"]
                    or dt.datetime.fromisoformat(b.get("at", "1970-01-01T00:00:00+00:00")) != e["at"]):
                problems.append(f"{where}: columns do not match the signed body")
            k = keys.get(e["key_id"])
            if not k or k["writer"] != e["writer"]:
                problems.append(f"{where}: key {e['key_id']} does not belong to {e['writer']}")
            elif not signing.verify(bytes(k["pubkey"]), e["body"], bytes(e["sig"])):
                problems.append(f"{where}: signature does not verify")
            if bytes(e["prev_hash"]) != prev:
                problems.append(f"{where}: chain broken (prev_hash)")
            h = signing.chain_hash(bytes(e["prev_hash"]), e["body"], bytes(e["sig"]))
            if h != bytes(e["hash"]):
                problems.append(f"{where}: hash does not match content")
            prev = bytes(e["hash"])
            fields = fold_step(fields, e["kind"], b.get("payload", {}))
            state[e["ticket_id"]] = {"fields": fields, "last_seq": e["seq"], "head": prev}

    for t in conn.execute("select id, fields, last_seq, head_hash from tickets order by id"):
        counts["tickets"] += 1
        s = state.pop(t["id"], None)
        if s is None:
            problems.append(f"{t['id']}: ticket has no events")
        elif s["fields"] != t["fields"]:
            problems.append(f"{t['id']}: stored state differs from its events")
        elif s["last_seq"] != t["last_seq"] or s["head"] != bytes(t["head_hash"]):
            problems.append(f"{t['id']}: stored head does not match its last event")
    for tid in sorted(state):
        problems.append(f"{tid}: events exist but the ticket row is missing")

    n_index = conn.execute("select count(*) as n from event_index").fetchone()["n"]
    if n_index != counts["events"]:
        problems.append(f"event_index has {n_index} rows for {counts['events']} events")
    conn.rollback()
    return counts, problems


# ---------------------------------------------------------------- relayed writes, messages, jobs

def relay_event(conn: psycopg.Connection, body: str, sig: bytes, key_id: str) -> dict:
    """Store an event that was signed elsewhere. The database checks the signature."""
    return conn.execute(
        "select id, ticket_id, seq, writer, kind, at, recorded_at, hash "
        "from append_event(%s, %s, %s)", (body, sig, key_id)).fetchone()


def post_message(conn: psycopg.Connection, body: str, sig: bytes, key_id: str) -> dict:
    return conn.execute(
        "select id, thread, ticket_id, sender, recipient, body, at, recorded_at "
        "from post_message(%s, %s, %s)", (body, sig, key_id)).fetchone()


def say(conn: psycopg.Connection, w: Writer, recipient: str, thread: str, text: str,
        ticket: str = "", message_id: uuid.UUID | None = None) -> dict:
    body = signing.make_message(w.name, recipient, thread, text, ticket, message_id)
    return post_message(conn, body, w.sign(body), w.key_id)


def enqueue_job(conn: psycopg.Connection, created_by: str, kind: str, agent: str | None = None,
                ticket: str | None = None, runner: str | None = None, payload: dict | None = None,
                job_id: uuid.UUID | None = None, not_before=None, front: bool = False) -> uuid.UUID:
    """`not_before`: the job is not handed to a runner until that time (a reminder).
    `front`: the job goes to the front of the line (a step the owner has approved)."""
    job_id = job_id or uuid.uuid4()
    conn.execute(
        "insert into jobs (id, kind, ticket_id, agent, runner, payload, created_by, not_before, front) "
        "values (%s, %s, %s, %s, %s, %s, %s, coalesce(%s, now()), %s) on conflict (id) do nothing",
        (job_id, kind, ticket, agent, runner, psycopg.types.json.Jsonb(payload or {}), created_by, not_before, front))
    return job_id
