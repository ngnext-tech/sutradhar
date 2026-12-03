# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for the console. Like the database tests they need a local PostgreSQL and admin
rights, and they build and remove their own database and writers."""
import base64
import json
import os
import secrets

import pytest

from sutradhar_db import signing, store

FIELDS = {
    "id": "T-0001", "title": "Pick the launch date", "status": "waiting-owner", "lane": "web",
    "asked": "2026-12-03", "source": "test", "ask": "When do we launch", "done_means": "A date is set",
    "next_step": "Owner names the date", "waiting_on": "owner", "due": "", "evidence": [],
}


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    tag = secrets.token_hex(4)
    db = f"sutradhar_test_{tag}"
    root = tmp_path_factory.mktemp("console")
    (root / "data" / "agents").mkdir(parents=True)
    (root / "data" / "agents" / "helper.md").write_text(
        '---\nname: helper\ntitle: "A test agent"\ncli: claude\nrunner: runner-t\n---\nYou help.\n',
        encoding="utf-8")
    os.environ.update(NG_NEXT_SUTRADHAR_KEYS=str(root / "keys"), NG_NEXT_SUTRADHAR_CONF=str(root / "conf"),
                      NG_NEXT_SUTRADHAR_DATA=str(root / "data"), NG_NEXT_SUTRADHAR_DB=db)
    store.init_db(db)
    store.migrate(db)
    made = []
    # The test database is new, but logins are cluster-wide: use names no real writer has.
    signing.db_role = lambda name: f"sut_t{tag}_" + name.replace("-", "_")
    for name, kind, relay in (("console", "script", True), ("owner", "owner", False)):
        w = signing.create_writer(name)
        store.register_writer(db, w.name, w.key_id, w.public_bytes, kind, w.role, w.password, True, relay)
        made.append(w)
    remote = {}
    for name, kind in (("runner-t", "script"), ("helper", "agent")):
        w = signing.create_writer(name, with_login=False)
        store.register_writer(db, w.name, w.key_id, w.public_bytes, kind)
        remote[name] = w
    from fastapi.testclient import TestClient
    from sutradhar_console import app as console
    with TestClient(console.app, base_url="http://console.test", follow_redirects=False) as client:
        with console.S.pool.connection() as c:
            store.append(c, made[1], "T-0001", "ticket.created", {"fields": FIELDS})
        yield client, console, remote, root
    store.admin_psql(f'drop database "{db}" with (force)', "postgres")
    for w in made:
        store.admin_psql(f'drop role "{w.role}"', "postgres")


def signed(client, w, method, path, data=None):
    body = json.dumps(data).encode() if data is not None else b""
    return client.request(method, path, content=body, headers=signing.sign_request(w, method, path, body))


def test_pages_need_the_owner(site):
    client, *_ = site
    client.cookies.clear()
    assert client.get("/waiting").headers["location"] == "/setup"
    assert client.post("/ticket/T-0001/answer", data={"action": "answer", "text": "x"}).status_code == 303


def test_setup_needs_the_code_from_the_server(site):
    client, console, _, root = site
    code = (root / "conf" / "console-setup-code").read_text().strip()
    assert client.post("/setup", data={"code": "wrong", "password": "a long password"}).status_code == 400
    assert client.post("/setup", data={"code": code, "password": "short"}).status_code == 400
    r = client.post("/setup", data={"code": code, "password": "a long password"})
    assert r.status_code == 303 and "sutradhar_session" in r.cookies
    assert not (root / "conf" / "console-setup-code").exists()
    assert client.post("/setup", data={"code": code, "password": "another long one"}).status_code == 400
    client.cookies.clear()
    assert client.post("/login", data={"password": "not it"}).status_code == 401
    assert client.post("/login", data={"password": "a long password"}).status_code == 303


def test_waiting_list_and_answer_in_the_owners_name(site):
    client, console, *_ = site
    page = client.get("/waiting")
    assert page.status_code == 200 and "Pick the launch date" in page.text
    assert client.post("/ticket/T-0001/answer", data={"action": "answer", "text": "  "}).status_code == 400
    r = client.post("/ticket/T-0001/answer", data={"action": "answer", "text": "Launch on the 12th"},
                    headers={"X-Requested-With": "fetch"})
    assert r.json() == {"ticket": "T-0001", "seq": 2, "status": "open"}
    with console.S.pool.connection() as c:
        e = c.execute("select writer, kind, payload from events where ticket_id = 'T-0001' and seq = 2").fetchone()
        _, problems = store.verify_ledger(c)
    assert e["writer"] == "owner" and e["payload"]["note"] == "Launch on the 12th"
    assert problems == []
    assert "Launch on the 12th" in client.get("/ticket/T-0001").text
    assert "Nothing is waiting on you" in client.get("/waiting").text


def test_cross_site_post_is_refused(site):
    client, *_ = site
    r = client.post("/ticket/T-0001/answer", data={"action": "note", "text": "x"},
                    headers={"Origin": "http://elsewhere.test"})
    assert r.status_code == 403


def test_talk_queues_a_job_and_a_runner_answers(site):
    client, console, remote, _ = site
    runner, helper = remote["runner-t"], remote["helper"]
    assert "helper" in client.get("/talk").text
    r = client.post("/talk/helper", data={"text": "What is next?"}, headers={"X-Requested-With": "fetch"})
    mid = r.json()["id"]

    assert client.post("/api/jobs/claim").status_code == 401                      # unsigned
    assert signed(client, helper, "POST", "/api/jobs/claim").status_code == 403    # not a runner
    job = signed(client, runner, "POST", "/api/jobs/claim").json()["job"]
    assert job["id"] == mid and job["agent"] == "helper" and job["state"] == "claimed"
    assert signed(client, runner, "POST", "/api/jobs/claim").json()["job"] is None

    seen = signed(client, runner, "GET", "/api/threads?thread=agent/helper").json()["messages"]
    assert [m["text"] for m in seen] == ["What is next?"]

    body = signing.make_message("helper", "owner", "agent/helper", "Ship the console.")
    msg = {"body": body, "sig": base64.b64encode(helper.sign(body)).decode(), "key_id": helper.key_id}
    assert signed(client, runner, "POST", "/api/messages", msg).status_code == 200
    forged = signing.make_message("owner", "helper", "agent/helper", "I never said this")
    bad = {"body": forged, "sig": base64.b64encode(helper.sign(forged)).decode(), "key_id": helper.key_id}
    assert signed(client, runner, "POST", "/api/messages", bad).status_code == 400

    assert signed(client, runner, "POST", f"/api/jobs/{mid}/finish", {"state": "done"}).json() == {"ok": True}
    poll = client.get("/talk/helper/messages").json()
    assert [m["sender"] for m in poll["messages"]] == ["owner", "helper"] and poll["pending"] == []


def test_an_agent_writes_to_a_ticket_through_the_api(site):
    client, console, remote, _ = site
    helper = remote["helper"]
    body = signing.make_body("helper", "T-0001", "ticket.note", {"text": "Checked the calendar."})
    ev = {"body": body, "sig": base64.b64encode(helper.sign(body)).decode(), "key_id": helper.key_id}
    r = signed(client, helper, "POST", "/api/events", ev)
    assert r.status_code == 200 and r.json()["writer"] == "helper"
    t = signed(client, helper, "GET", "/api/tickets/T-0001").json()
    assert t["fields"]["status"] == "open" and t["log"][-1]["text"] == "Checked the calendar."
