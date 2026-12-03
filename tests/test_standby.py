# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for the standby console. No database: it works from files, as on the laptop."""
import base64
import json
import os

import pytest

TICKET = """---
id: T-0007
title: "Pick the launch date"
status: waiting-owner
lane: web
asked: 2026-12-03
source: "test"
ask: "When do we launch"
done_means: "A date is set"
next_step: "Owner names the date"
waiting_on: owner
due: ""
evidence: ["first note"]
---

## Log
- 2026-12-03 opened
"""
PASSWORD = "a long standby password"


@pytest.fixture()
def site(tmp_path, monkeypatch):
    wc = tmp_path / "wc"
    (wc / "tickets").mkdir(parents=True)
    (wc / "tickets" / "T-0007.md").write_text(TICKET, encoding="utf-8")
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_KEYS", str(tmp_path / "keys"))
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_STATE", str(tmp_path / "state"))
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_WORKING_COPY", str(wc))
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_URL", "http://127.0.0.1:9")      # nothing listens there
    from fastapi.testclient import TestClient
    from sutradhar_console import standby
    standby.S.owner, standby.S.probe = None, (0.0, False)
    standby.S.sessions.clear(); standby.S.failures.clear()
    client = TestClient(standby.app, base_url="http://127.0.0.1:8747", client=("127.0.0.1", 50000),
                        follow_redirects=False)
    return standby, client, tmp_path


def enter(standby, client):
    r = client.post("/setup", data={"password": PASSWORD, "again": PASSWORD})
    assert r.status_code == 303 and r.headers["location"] == "/waiting"
    return r


def fetch(client, tid, action, text):
    return client.post(f"/ticket/{tid}/answer", data={"action": action, "text": text},
                       headers={"x-requested-with": "fetch"})


def test_only_this_machine(site):
    standby, client, _ = site
    assert client.get("/api/health", headers={"host": "evil.example"}).status_code == 403
    from fastapi.testclient import TestClient
    far = TestClient(standby.app, base_url="http://127.0.0.1:8747", client=("192.168.0.9", 50000))
    assert far.get("/api/health").status_code == 403
    assert client.get("/api/health").json()["standby"] is True


def test_key_rests_encrypted_and_needs_the_password(site):
    standby, client, root = site
    assert client.get("/waiting").headers["location"] == "/setup"
    assert client.post("/setup", data={"password": "short", "again": "short"}).status_code == 400
    assert client.post("/setup", data={"password": PASSWORD, "again": PASSWORD + "x"}).status_code == 400
    enter(standby, client)
    from sutradhar_db import signing
    raw = standby.S.owner.private.private_bytes_raw()
    blob = (root / "keys" / "owner.locked.json").read_bytes()
    assert base64.b64encode(raw) not in blob and raw.hex().encode() not in blob
    assert not (root / "keys" / "owner.json").exists()
    assert signing.unlock_writer("owner", "not the password") is None
    assert signing.unlock_writer("owner", PASSWORD).key_id == standby.S.owner.key_id
    client.post("/logout")
    assert standby.S.owner is None
    assert client.get("/waiting").headers["location"] == "/login"
    assert client.post("/login", data={"password": "wrong wrong wrong"}).status_code == 401
    assert client.post("/login", data={"password": PASSWORD}).status_code == 303


def test_no_answers_until_the_key_is_registered(site):
    standby, client, root = site
    enter(standby, client)
    r = fetch(client, "T-0007", "answer", "Launch on the tenth")
    assert r.status_code == 409 and "not registered" in r.json()["detail"]
    assert not (root / "state" / "outbox").exists()
    assert "not registered on the server" in client.get("/waiting").text


def test_answer_is_signed_and_queued(site):
    standby, client, root = site
    enter(standby, client)
    standby.registered_marker().write_text(standby.S.owner.key_id + "\n", encoding="utf-8")
    page = client.get("/waiting").text
    assert "T-0007" in page and "cannot be reached" in page
    assert fetch(client, "T-0007", "answer", "  ").status_code == 400
    r = fetch(client, "T-0007", "answer", "Launch on the tenth")
    assert r.status_code == 200 and r.json() == {"ticket": "T-0007", "queued": True, "status": "open"}
    files = list((root / "state" / "outbox").glob("*.json"))
    assert len(files) == 1
    item = json.loads(files[0].read_text(encoding="utf-8"))
    env, body = item["envelope"], json.loads(item["envelope"]["body"])
    from sutradhar_db import signing
    assert item["path"] == "/api/events" and env["key_id"] == standby.S.owner.key_id
    assert signing.verify(standby.S.owner.public_bytes, env["body"], base64.b64decode(env["sig"]))
    assert body["writer"] == "owner" and body["ticket"] == "T-0007" and body["kind"] == "ticket.changed"
    assert body["payload"]["note"] == "Launch on the tenth" and body["payload"]["set"]["status"] == "open"
    # It no longer asks, and the ticket page shows what is waiting to be sent.
    assert "T-0007" not in client.get("/waiting").text.split("<h1>")[1]
    assert "Launch on the tenth" in client.get("/ticket/T-0007").text
    # "Done" keeps earlier evidence and adds the owner's words.
    r = fetch(client, "T-0007", "done", "Shipped already")
    assert r.json()["status"] == "done"
    last = json.loads(sorted((root / "state" / "outbox").glob("*.json"))[-1].read_text(encoding="utf-8"))
    ev = json.loads(last["envelope"]["body"])["payload"]["set"]["evidence"]
    assert ev[0] == "first note" and "Shipped already" in ev[1]


def test_takes_no_work_while_the_home_server_is_up(site, monkeypatch):
    standby, client, root = site
    enter(standby, client)
    standby.registered_marker().write_text(standby.S.owner.key_id + "\n", encoding="utf-8")
    monkeypatch.setattr(standby, "home_reachable", lambda: True)
    r = fetch(client, "T-0007", "answer", "Launch on the tenth")
    assert r.status_code == 409 and "main console" in r.json()["detail"]
    assert not (root / "state" / "outbox").exists()
    assert "The server is reachable" in client.get("/waiting").text


def test_cross_site_post_is_refused(site):
    standby, client, _ = site
    enter(standby, client)
    standby.registered_marker().write_text(standby.S.owner.key_id + "\n", encoding="utf-8")
    r = client.post("/ticket/T-0007/answer", data={"action": "answer", "text": "x"},
                    headers={"origin": "http://evil.example"})
    assert r.status_code == 403
