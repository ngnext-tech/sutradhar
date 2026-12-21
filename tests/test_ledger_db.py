# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for the database layer. They need a local PostgreSQL and admin rights
(`sudo -u postgres psql`), so they run on the server, not on the laptop.

Each run creates its own database and two throwaway writers, and removes them afterwards.
"""
import os
import secrets
import uuid

import psycopg
import pytest

from sutradhar_db import signing, store

FIELDS = {
    "id": "T-0001", "title": "A test ticket", "status": "open", "lane": "engineering",
    "asked": "2026-12-03", "source": "test", "ask": "Do the thing", "done_means": "The thing is done",
    "next_step": "Start", "waiting_on": "", "due": "", "evidence": [],
}


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tag = secrets.token_hex(4)
    db = f"sutradhar_test_{tag}"
    from conftest import made_in_the_cluster
    with made_in_the_cluster(db) as (patch, logins):        # put back and dropped when it ends, however it ends (1.3.5)
        patch.setenv("NG_NEXT_SUTRADHAR_KEYS", str(tmp_path_factory.mktemp("keys")))
        names = [f"test-a-{tag}", f"test-b-{tag}"]
        store.init_db(db)
        store.migrate(db)
        writers = []
        for n in names:
            w = signing.create_writer(n)
            logins.append(w.role)
            store.register_writer(db, w.name, w.key_id, w.public_bytes, "script", w.role, w.password, True)
            writers.append(w)
        yield db, writers[0], writers[1]


@pytest.fixture()
def conn(env):
    db, a, _ = env
    with store.connect(a, db) as c:
        yield c
        c.rollback()


def new_ticket(conn, w, **over):
    tid = store.next_ticket_id(conn)
    store.append(conn, w, tid, "ticket.created", {"fields": {**FIELDS, "id": tid, **over}})
    conn.commit()
    return tid


def test_create_change_note_and_fold(env, conn):
    db, a, b = env
    tid = new_ticket(conn, a)
    with store.connect(b, db) as cb:
        e = store.append(cb, b, tid, "ticket.changed",
                         {"set": {"status": "waiting-owner", "waiting_on": "owner"}})
        cb.commit()
    assert (e["seq"], e["writer"]) == (2, b.name)
    store.append(conn, a, tid, "ticket.note", {"text": "looked at it"})
    conn.commit()
    t = conn.execute("select * from tickets where id = %s", (tid,)).fetchone()
    assert t["status"] == "waiting-owner" and t["last_seq"] == 3
    rebuilt = conn.execute("select fields from tickets_from_events where id = %s", (tid,)).fetchone()
    assert rebuilt["fields"] == t["fields"]
    who = [r["writer"] for r in conn.execute(
        "select writer from events where ticket_id = %s order by seq", (tid,))]
    assert who == [a.name, b.name, a.name]


def test_writer_cannot_claim_another_name(env, conn):
    _, a, b = env
    tid = new_ticket(conn, a)
    body = signing.make_body(b.name, tid, "ticket.note", {"text": "forged"})
    with pytest.raises(psycopg.Error, match="names writer"):
        conn.execute("select append_event(%s, %s, %s)", (body, a.sign(body), a.key_id))


def test_bad_signature_is_refused(env, conn):
    _, a, b = env
    tid = new_ticket(conn, a)
    body = signing.make_body(a.name, tid, "ticket.note", {"text": "x"})
    with pytest.raises(psycopg.Error, match="signature does not verify"):
        conn.execute("select append_event(%s, %s, %s)", (body, b.sign(body), a.key_id))
    conn.rollback()
    with pytest.raises(psycopg.Error, match="names writer"):
        conn.execute("select append_event(%s, %s, %s)", (body, b.sign(body), b.key_id))


def test_replay_does_not_duplicate(env, conn):
    _, a, _ = env
    tid = new_ticket(conn, a)
    eid = uuid.uuid4()
    body = signing.make_body(a.name, tid, "ticket.note", {"text": "once"}, eid)
    for _ in range(3):
        conn.execute("select append_event(%s, %s, %s)", (body, a.sign(body), a.key_id))
        conn.commit()
    n = conn.execute("select count(*) as n from events where ticket_id = %s", (tid,)).fetchone()["n"]
    assert n == 2
    other = signing.make_body(a.name, tid, "ticket.note", {"text": "different"}, eid)
    with pytest.raises(psycopg.Error, match="already used with different content"):
        conn.execute("select append_event(%s, %s, %s)", (other, a.sign(other), a.key_id))


def test_events_cannot_be_written_around_the_function(env, conn):
    _, a, _ = env
    tid = new_ticket(conn, a)
    for sql in ("update events set kind = 'x' where ticket_id = %s",
                "delete from events where ticket_id = %s",
                "update tickets set last_seq = 9 where id = %s"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(sql, (tid,))
        conn.rollback()


def test_events_are_append_only_even_for_the_owner(env):
    db, _, _ = env
    for sql in ("update sutradhar.events set kind = 'x'", "delete from sutradhar.events",
                "truncate sutradhar.events"):
        with pytest.raises(RuntimeError, match="append-only"):
            store.admin_psql(sql, db)


def test_ledger_rules_are_enforced(env, conn):
    _, a, _ = env
    tid = new_ticket(conn, a)
    with pytest.raises(psycopg.Error, match="closed without evidence"):
        store.append(conn, a, tid, "ticket.changed", {"set": {"status": "done"}})
    conn.rollback()
    with pytest.raises(psycopg.Error, match="unknown status"):
        store.append(conn, a, tid, "ticket.changed", {"set": {"status": "almost"}})
    conn.rollback()
    store.append(conn, a, tid, "ticket.changed", {"set": {"status": "done", "evidence": ["commit abc"]}})
    conn.commit()


def test_rebuild_and_verify(env, conn):
    db, a, _ = env
    tid = new_ticket(conn, a)
    store.append(conn, a, tid, "ticket.changed", {"set": {"next_step": "Second step"}})
    conn.commit()
    counts, problems = store.verify_ledger(conn)
    assert problems == [] and counts["events"] > 0

    # Damage the stored state behind the system's back: verify sees it, rebuild repairs it.
    store.admin_psql("update sutradhar.tickets set fields = fields || '{\"next_step\": \"tampered\"}' "
                     f"where id = '{tid}'", db)
    _, problems = store.verify_ledger(conn)
    assert problems == [f"{tid}: stored state differs from its events"]
    store.admin_psql("select sutradhar.rebuild_tickets()", db)
    _, problems = store.verify_ledger(conn)
    assert problems == []
    t = conn.execute("select fields from tickets where id = %s", (tid,)).fetchone()
    assert t["fields"]["next_step"] == "Second step"


def test_tampered_event_is_detected(env, conn):
    db, a, _ = env
    tid = new_ticket(conn, a)
    store.admin_psql(
        "alter table sutradhar.events disable trigger user; "
        "update sutradhar.events set payload = jsonb_set(payload, '{fields,title}', '\"rewritten\"') "
        f"where ticket_id = '{tid}'; "
        "alter table sutradhar.events enable trigger user;", db)
    _, problems = store.verify_ledger(conn)
    assert f"{tid} #1: columns do not match the signed body" in problems


def test_an_imported_ticket_is_written_from_its_fields_not_its_file_text():
    """A signed import carried "Use production?" in its fields and "Use staging?" in its file's text; the working copy
    wrote the file's text as it came, so the standby showed staging while the ledger held production, and his Yes on a
    current version was taken against production. The working copy is written from the fields; the file's log is kept."""
    import datetime as dt
    from sutradhar_db import export
    text = "---\nid: T-0001\nnext_step: \"Use staging?\"\n---\n\n## Log\n- 2026-12-01 opened\n"
    e = {"kind": "ticket.imported", "at": dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc), "writer": "helper",
         "payload": {"fields": {"id": "T-0001", "next_step": "Use production?"}, "file": {"text": text}}}
    out = export.render({"id": "T-0001", "next_step": "Use production?"}, [e])
    assert 'next_step: "Use production?"' in out and "Use staging?" not in out and "2026-12-01 opened" in out
