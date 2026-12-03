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


class Via:
    """A runner's client, wired to the test console instead of the network."""

    def __new__(cls, client, w):
        from sutradhar_agent.client import ApiError, Client

        class _Via(Client):
            def __init__(self):
                self.w, self.url = w, "http://console.test"

            def call(self, method, path, data=None, timeout=30):
                r = signed(client, self.w, method, path, data)
                if r.status_code >= 400:
                    raise ApiError(r.status_code, r.json().get("detail", ""), r.json())
                return r.json()

            def call_raw(self, method, path, body, timeout=120, content_type=""):
                r = client.request(method, path, content=body,
                                   headers=signing.sign_request(self.w, method, path, body))
                if r.status_code >= 400:
                    raise ApiError(r.status_code, r.json().get("detail", ""), r.json())
                return r.json()
        return _Via()


def test_runner_runs_a_job_and_the_agent_reports_it(site, monkeypatch):
    client, console, remote, _ = site
    from sutradhar_agent import adapters, runner
    seen = {}

    def fake_cli(profile, prompt, cwd, env, timeout):
        seen.update(prompt=prompt, env=env)
        return adapters.Result(True, "The console ships first.", 0, "session-1")

    monkeypatch.setitem(adapters.ADAPTERS, "claude", fake_cli)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-reach-the-cli")
    client.post("/talk/helper", data={"text": "Which part ships first?"})
    api = Via(client, remote["runner-t"])
    job = api.call("POST", "/api/jobs/claim")["job"]
    runner.handle(job, api, "runner-t", 60)

    last = client.get("/talk/helper/messages").json()["messages"][-1]
    assert (last["sender"], last["body"]) == ("helper", "The console ships first.")
    assert "You help." in seen["prompt"] and seen["prompt"].rstrip().endswith("Which part ships first?")
    assert "What is next?" in seen["prompt"]                      # earlier turns of the thread
    assert "ANTHROPIC_API_KEY" not in seen["env"] and seen["env"]["NG_NEXT_SUTRADHAR_WRITER"] == "helper"
    with console.S.pool.connection() as c:
        j = c.execute("select state from jobs where id = %s", (job["id"],)).fetchone()
        r = c.execute("select runner, cli, exit_code from runs where job_id = %s", (job["id"],)).fetchone()
    assert j["state"] == "done" and (r["runner"], r["cli"], r["exit_code"]) == ("runner-t", "claude", 0)


def test_a_failed_run_is_reported_by_the_runner_not_hidden(site, monkeypatch):
    client, console, remote, _ = site
    from sutradhar_agent import adapters, runner
    monkeypatch.setitem(adapters.ADAPTERS, "claude",
                        lambda *a: adapters.Result(False, "", 1, error="not signed in"))
    client.post("/talk/helper", data={"text": "Try again"})
    api = Via(client, remote["runner-t"])
    job = api.call("POST", "/api/jobs/claim")["job"]
    runner.handle(job, api, "runner-t", 60)
    last = client.get("/talk/helper/messages").json()["messages"][-1]
    assert last["sender"] == "runner-t" and "did not finish: not signed in" in last["body"]
    with console.S.pool.connection() as c:
        assert c.execute("select state from jobs where id = %s", (job["id"],)).fetchone()["state"] == "failed"


def test_sut_command_line_writes_as_the_agent(site, monkeypatch, capsys):
    client, console, remote, _ = site
    from sutradhar_agent import cli
    monkeypatch.setattr(cli, "Client", lambda: Via(client, remote["helper"]))
    monkeypatch.setattr("sys.argv", ["sut", "new", "--title", "Check the backups", "--ask", "Are backups running",
                                     "--done-means", "A restore was tested", "--next-step", "Run a restore",
                                     "--lane", "ops"])
    assert cli.main() == 0
    tid = capsys.readouterr().out.split()[0]
    monkeypatch.setattr("sys.argv", ["sut", "set", tid, "status=done"])
    assert cli.main() == 1 and "closed without evidence" in capsys.readouterr().err
    monkeypatch.setattr("sys.argv", ["sut", "note", tid, "Restore ran clean."])
    assert cli.main() == 0
    with console.S.pool.connection() as c:
        who = [r["writer"] for r in c.execute("select writer from events where ticket_id = %s order by seq", (tid,))]
    assert who == ["helper", "helper"]


def test_claude_output_is_read_in_both_shapes():
    from sutradhar_agent.adapters import parse_claude_json
    one = '{"type": "result", "result": "hello", "is_error": false}'
    many = '[{"type": "system"}, {"type": "assistant"}, {"type": "result", "result": "hello", "is_error": false}]'
    assert parse_claude_json(one)["result"] == "hello"
    assert parse_claude_json(many)["result"] == "hello"
    assert parse_claude_json("not json") is None and parse_claude_json("[]") is None


def test_transcripts_are_archived_byte_for_byte_as_they_grow(site, tmp_path, monkeypatch):
    client, console, remote, root = site
    from sutradhar_agent.shipper import Shipper
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_ARCHIVE", str(root / "archive"))
    src = tmp_path / "claude" / "projects"
    f = src / "-home-x" / "0a1b.jsonl"
    f.parent.mkdir(parents=True)
    f.write_bytes(b'{"n":1}\n{"n":2}\n')
    (src / "-home-x" / "settings.json").write_text("{}")            # not a transcript: never sent
    ship = Shipper(Via(client, remote["runner-t"]), {"claude": src}, tmp_path / "state.json")
    assert ship.sweep() == (1, 16)
    kept = root / "archive" / "runner-t" / "claude" / "-home-x" / "0a1b.jsonl"
    assert kept.read_bytes() == f.read_bytes()
    assert not (kept.parent / "settings.json").exists()
    assert ship.sweep() == (0, 0)                                     # nothing new, nothing sent

    with open(f, "ab") as fh:                                         # the session goes on
        fh.write(b'{"n":3}\n')
    assert ship.sweep() == (1, 8) and kept.read_bytes() == f.read_bytes()

    # The shipper forgets what it sent: it asks, is told where the archive is, and resumes.
    fresh = Shipper(Via(client, remote["runner-t"]), {"claude": src}, tmp_path / "state2.json")
    with open(f, "ab") as fh:
        fh.write(b'{"n":4}\n')
    assert fresh.sweep() == (1, 8) and kept.read_bytes() == f.read_bytes()

    # The source is replaced by a shorter file: the old copy is kept, not overwritten.
    f.write_bytes(b'{"new":1}\n')
    assert fresh.sweep() == (1, 10) and kept.read_bytes() == b'{"new":1}\n'
    old = [p for p in kept.parent.iterdir() if ".replaced-" in p.name]
    assert len(old) == 1 and old[0].read_bytes().count(b"\n") == 4

    with console.S.pool.connection() as c:
        t = c.execute("select runner, tool, path, bytes from transcripts").fetchall()
    assert t == [{"runner": "runner-t", "tool": "claude", "path": "-home-x/0a1b.jsonl", "bytes": 10}]
    assert "1 transcripts" in client.get("/activity").text


def test_archive_refuses_paths_that_leave_its_folder(site, monkeypatch):
    client, _, remote, root = site
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_ARCHIVE", str(root / "archive"))
    api = Via(client, remote["runner-t"])
    for bad in ("../../etc/passwd.jsonl", "/abs/x.jsonl", "a/../../b.jsonl", "creds.json"):
        r = client.request("POST", f"/api/transcripts/append?tool=claude&path={bad}&offset=0", content=b"x",
                           headers=signing.sign_request(api.w, "POST", f"/api/transcripts/append?tool=claude&path={bad}&offset=0", b"x"))
        assert r.status_code == 400, bad
    r = client.request("POST", "/api/transcripts/append?tool=claude&path=a.jsonl&offset=0", content=b"x",
                       headers=signing.sign_request(remote["helper"], "POST", "/api/transcripts/append?tool=claude&path=a.jsonl&offset=0", b"x"))
    assert r.status_code == 403                                       # an agent is not a runner
