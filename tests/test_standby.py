# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for the standby console. No database: it works from files, as on the laptop."""
import base64
import hashlib
import json
import re
import os
import time
import uuid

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
HOST = "standby.example"


def b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


@pytest.fixture()
def site(tmp_path, monkeypatch):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    wc = tmp_path / "wc"
    (wc / "tickets").mkdir(parents=True)
    (wc / "tickets" / "T-0007.md").write_text(TICKET, encoding="utf-8")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "settings.json").write_text(json.dumps({"access_standby": {
        "hostname": HOST, "team": "team.example", "aud": "aud-standby", "email": "owner@example.org"}}), encoding="utf-8")
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path / "data"))
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_SERVER_NAME", raising=False)
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_KEYS", str(tmp_path / "keys"))
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_STATE", str(tmp_path / "state"))
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_WORKING_COPY", str(wc))
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_URL", "http://127.0.0.1:9")      # nothing listens there
    from fastapi.testclient import TestClient
    from sutradhar_console import access, standby
    standby.S.probe = (0.0, False)
    key = rsa.generate_private_key(65537, 2048)
    n = key.public_key().public_numbers()
    num = lambda i: b64(i.to_bytes((i.bit_length() + 7) // 8, "big"))
    monkeypatch.setattr(access, "fetch_certs", lambda team: {"keys": [{"kid": "k1", "kty": "RSA", "n": num(n.n), "e": num(n.e)}]})
    access._keys.update(at=0.0, team="", by_kid={})

    def statement(**change):
        claims = {"aud": ["aud-standby"], "iss": "https://team.example", "email": "owner@example.org",
                  "exp": time.time() + 600, **change}
        signed = b64(json.dumps({"alg": "RS256", "kid": "k1"}).encode()) + "." + b64(json.dumps(claims).encode())
        return signed + "." + b64(key.sign(signed.encode(), padding.PKCS1v15(), hashes.SHA256()))

    client = TestClient(standby.app, base_url=f"https://{HOST}", client=("127.0.0.1", 50000), follow_redirects=False,
                        headers={"cf-access-jwt-assertion": statement()})
    return standby, client, tmp_path, statement


def fetch(client, tid, action, text, seen="7"):
    return client.post(f"/ticket/{tid}/answer", data={"action": action, "text": text, "seen": seen},
                       headers={"x-requested-with": "fetch"})


def shown(standby, wid) -> str:
    """How the page names a queued write it showed: its id and the digest of its signed body."""
    return next(f"{e['id']}:{e['_digest']}" for e in standby.queued_events() if e["id"] == str(wid))


def register(standby):
    standby.registered_marker().write_text(standby.owner_key().key_id + "\n", encoding="utf-8")


def test_only_this_machine_and_only_the_signed_in_owner(site):
    standby, client, _, statement = site
    from fastapi.testclient import TestClient
    far = TestClient(standby.app, base_url=f"https://{HOST}", client=("192.168.0.9", 50000),
                     headers={"cf-access-jwt-assertion": statement()})
    assert far.get("/waiting").status_code == 403                                   # not from this machine
    assert client.get("/waiting", headers={"host": "evil.example"}).status_code == 403
    for bad in ("", "x.y.z", statement(email="someone@example.org"), statement(aud=["the-main-console"]),
                statement(exp=time.time() - 5)):
        r = client.get("/waiting", headers={"cf-access-jwt-assertion": bad})
        assert r.status_code == 403 and r.json()["detail"].startswith("refused:")
    # This machine's own address: the health line, and otherwise the way to the sign-in. No page, no password.
    local = TestClient(standby.app, base_url="http://127.0.0.1:8747", client=("127.0.0.1", 50001), follow_redirects=False)
    assert local.get("/api/health").json()["standby"] is True
    assert local.get("/waiting").headers["location"] == f"https://{HOST}/waiting"
    assert local.post("/ticket/T-0007/answer", data={"action": "answer", "text": "x"}).status_code == 303
    assert client.get("/waiting").status_code == 200
    assert client.post("/logout").headers["location"] == "/cdn-cgi/access/logout"


def test_the_key_is_made_at_first_sign_in_and_kept_protected(site):
    standby, client, root, _ = site
    from sutradhar_db import signing
    assert signing.kept_public("owner") is None
    assert client.get("/waiting").status_code == 200
    pub = signing.kept_public("owner")
    w = signing.load_kept_writer("owner")
    assert pub and w.key_id == pub["key_id"] and w.public_bytes.hex() == pub["public_key"]
    assert pub["public_key"] in client.get("/waiting").text            # shown, for registering on the server
    kept = json.loads((root / "keys" / "owner.kept.json").read_text(encoding="utf-8"))
    if os.name == "nt":
        raw = w.private.private_bytes_raw()
        assert kept["protection"] == "windows-dpapi" and raw not in base64.b64decode(kept["kept_key"])
    client.get("/waiting")
    assert signing.kept_public("owner") == pub                         # the same key, not a new one each time


def test_no_answers_until_the_key_is_registered(site):
    standby, client, root, _ = site
    r = fetch(client, "T-0007", "answer", "Launch on the tenth")
    assert r.status_code == 409 and "not registered" in r.json()["detail"]
    assert not (root / "state" / "outbox").exists()
    page = client.get("/waiting").text
    assert "not registered on the server" in page
    # The standby draws the console's own row for a ticket (0.9.90: it opens where it stands), without the control to
    # give a file: it keeps his words until the server is back, and has nowhere to keep a file.
    assert 'class="card wrow' in page and 'data-ticket="T-0007"' in page and 'type="file"' not in page


def test_a_ticket_whose_lane_is_not_words_does_not_take_the_waiting_page_away(site):
    """The page sorted its rows by lane; a lane the working copy holds as a list beside one held as words could not be
    compared, and the page was gone, on the machine he turns to when the server is away (a review of 0.9.90)."""
    standby, client, root, _ = site
    odd = TICKET.replace("id: T-0007", "id: T-0008").replace("lane: web", 'lane: ["a", "b"]').replace(
        'next_step: "Owner names the date"', 'next_step: ["Confirm the revised amount"]')
    (root / "wc" / "tickets" / "T-0008.md").write_text(odd, encoding="utf-8")
    page = client.get("/waiting")
    assert page.status_code == 200 and 'data-ticket="T-0008"' in page.text and 'data-ticket="T-0007"' in page.text
    assert "Confirm the revised amount" in page.text        # what it asks is shown as stored, never hidden from him


def test_answer_is_signed_and_queued(site):
    standby, client, root, _ = site
    register(standby)
    owner = standby.owner_key()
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
    assert item["path"] == "/api/events" and env["key_id"] == owner.key_id
    assert signing.verify(owner.public_bytes, env["body"], base64.b64decode(env["sig"]))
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


def test_takes_no_work_while_the_server_is_up(site, monkeypatch):
    standby, client, root, _ = site
    register(standby)
    monkeypatch.setattr(standby, "home_reachable", lambda: True)
    r = fetch(client, "T-0007", "answer", "Launch on the tenth")
    assert r.status_code == 409 and "main console" in r.json()["detail"]
    assert not (root / "state" / "outbox").exists()
    assert "The server is reachable" in client.get("/waiting").text


def test_cross_site_post_is_refused(site):
    standby, client, _, _ = site
    register(standby)
    r = client.post("/ticket/T-0007/answer", data={"action": "answer", "text": "x"},
                    headers={"origin": "https://evil.example"})
    assert r.status_code == 403


def test_a_request_through_the_tunnel_counts_as_this_machine(site):
    from sutradhar_console import standby
    """The tunnel program names the visitor in a forwarding header. The server, run the
    way main() runs it, must still see the connection as coming from this machine."""
    import socket, threading, time, urllib.request
    import uvicorn
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(standby.app, port=port, **standby.SERVER))
    t = threading.Thread(target=server.run, daemon=True); t.start()
    try:
        for _ in range(100):
            if server.started: break
            time.sleep(0.05)
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/health",
                                     headers={"X-Forwarded-For": "203.0.113.5", "X-Forwarded-Proto": "https"})
        with urllib.request.urlopen(req, timeout=5) as r:
            assert r.status == 200
    finally:
        server.should_exit = True; t.join(5)



def test_an_answer_says_which_version_of_the_ticket_it_was_given_on(site):
    """An Answer kept on the standby carried no version of the question, so the server could not
    tell that the ticket had changed after the copy it was given on. The copy's event number goes with his words."""
    standby, client, root, _ = site
    register(standby)
    (root / "state").mkdir(exist_ok=True)
    (root / "state" / "sync.json").write_text(json.dumps({"cursor": "", "reserved": [], "seqs": {"T-0007": 12}}), encoding="utf-8")
    assert 'data-seen="12"' in client.get("/ticket/T-0007").text and 'data-seen="12"' in client.get("/waiting").text
    # a browser with the script off posts the form's own fields: the version is one of them
    assert '<input type="hidden" name="seen" value="12">' in client.get("/ticket/T-0007").text
    assert '<input type="hidden" name="seen" value="12">' in client.get("/waiting").text
    r = client.post("/ticket/T-0007/answer", data={"action": "answer", "text": "Launch on the tenth"}, headers={"x-requested-with": "fetch"})
    assert r.status_code == 409 and "which version" in r.json()["detail"]
    assert not (root / "state" / "outbox").exists()
    assert fetch(client, "T-0007", "answer", "Launch on the tenth", seen="12").status_code == 200
    item = json.loads(sorted((root / "state" / "outbox").glob("*.json"))[-1].read_text(encoding="utf-8"))
    assert json.loads(item["envelope"]["body"])["payload"]["seen"] == 12
    assert fetch(client, "T-0007", "note", "a note only", seen="").status_code == 200        # a note needs none


def test_the_sync_keeps_each_tickets_event_number_and_fetches_all_once_for_it(tmp_path):
    """The standby's page needs each ticket's event number; a copy made before this was kept fetches everything once."""
    from sutradhar_agent import local
    asked = []

    class Api:
        def call(self, method, path, data=None, timeout=30):
            asked.append(path)
            if path.startswith("/api/sync"):
                return {"cursor": "2026-12-12T00:00:00+00:00", "files": [], "tickets": [{"id": "T-0007", "last_seq": 9, "text": TICKET}]}
            return {"id": "T-0999"}
    state = tmp_path / "sync.json"
    state.write_text(json.dumps({"cursor": "2026-12-01T00:00:00+00:00", "reserved": ["T-0990"] * 5}), encoding="utf-8")
    local.Sync(Api(), tmp_path / "wc", state).pull()
    assert asked[0] == "/api/sync?since=" and json.loads(state.read_text(encoding="utf-8"))["seqs"] == {"T-0007": 9}
    local.Sync(Api(), tmp_path / "wc", state).pull()
    assert asked[-1].startswith("/api/sync?since=2026-12-12")       # from then on, only what changed


def test_one_submission_sent_again_is_one_signed_write(site):
    """The standby saved an Answer, the browser lost the response and sent the same submission
    again, and the standby signed a second write with a fresh id. Both reached the server, and each started the work."""
    standby, client, root, _ = site
    register(standby)
    press = lambda sub, text="Launch on the tenth": client.post("/ticket/T-0007/answer", data={
        "action": "answer", "text": text, "seen": "7", "sub": sub}, headers={"x-requested-with": "fetch"})
    assert press("a" * 32).status_code == 200 and press("a" * 32).status_code == 200      # the response lost: pressed again
    files = sorted((root / "state" / "outbox").glob("*.json"))
    assert len(files) == 1
    body = json.loads(json.loads(files[0].read_text(encoding="utf-8"))["envelope"]["body"])
    made = lambda sub, action, text: f"{sub}-" + hashlib.sha256(f"{action}\n{text}".encode()).hexdigest()[:16]
    sub_a = made("a" * 32, "answer", "Launch on the tenth")
    assert body["id"] == str(uuid.uuid5(standby.STANDBY_WRITES, "T-0007:" + sub_a)) and body["payload"]["sub"] == sub_a
    files[0].unlink()                                       # sent, and gone from the outbox: pressed again still adds nothing
    assert press("a" * 32).status_code == 200 and not list((root / "state" / "outbox").glob("*.json"))
    assert press("b" * 32, "Another answer").status_code == 200                   # a new submission is a new write
    assert len(list((root / "state" / "outbox").glob("*.json"))) == 1
    # 0.9.88: the page itself carries the submission id, so with the script off a form sent again is one write too;
    # the same form sent with other words is a new write.
    page = client.get("/ticket/T-0007").text
    sub = re.search(r'name="sub" value="([0-9a-f-]{36})"', page).group(1)
    for f in (root / "state" / "outbox").glob("*.json"):
        f.unlink()
    plain = lambda text: client.post("/ticket/T-0007/answer", data={"action": "answer", "text": text, "seen": "7", "sub": sub})
    assert plain("Launch on the eleventh").status_code == 303 and plain("Launch on the eleventh").status_code == 303
    assert len(list((root / "state" / "outbox").glob("*.json"))) == 1
    assert plain("Launch on the twelfth").status_code == 303
    assert len(list((root / "state" / "outbox").glob("*.json"))) == 2

def test_a_submission_whose_write_failed_is_kept_when_sent_again(site, monkeypatch):
    """The standby wrote the submission's key before its write: with the disk nearly full the small key was kept and
    the write failed, the page showed an error, and when he pressed Answer again the key was found and the page said
    "Kept on this machine" while the outbox held nothing. The write is kept first, whole or not at all."""
    from sutradhar_agent import local
    standby, client, root, _ = site
    register(standby)
    press = lambda: client.post("/ticket/T-0007/answer", data={
        "action": "answer", "text": "Launch on the tenth", "seen": "7", "sub": "c" * 32}, headers={"x-requested-with": "fetch"})
    real, calls = local.Path.write_text, []

    def full_disk(self, data, *a, **k):
        if self.parent.name == "outbox" and not calls:
            calls.append(self)
            real(self, data[:10], *a, **k)          # part of it reached the disk
            raise OSError(28, "No space left on device")
        return real(self, data, *a, **k)
    monkeypatch.setattr(local.Path, "write_text", full_disk)
    try:
        r = press()
        assert r.status_code >= 500
    except OSError:
        pass                                        # the test client may raise the server's error instead
    box = root / "state" / "outbox"
    assert calls and not list(box.glob("*.json")) and not list(box.glob("*.part"))     # nothing half-kept
    assert press().status_code == 200                                                   # pressed again: kept now
    files = list(box.glob("*.json"))
    assert len(files) == 1
    body = json.loads(json.loads(files[0].read_text(encoding="utf-8"))["envelope"]["body"])
    sub_c = f"{'c' * 32}-" + hashlib.sha256("answer\nLaunch on the tenth".encode()).hexdigest()[:16]
    assert body["id"] == str(uuid.uuid5(standby.STANDBY_WRITES, "T-0007:" + sub_c))


def test_an_answer_names_the_queued_writes_its_page_showed(site):
    """While the server was away an agent on this machine asked "Deploy?" (queued in the outbox); the standby page
    showed that question, he answered "Yes", and the server, getting the agent's change first, refused his answer as
    given before a change he had in fact read. The page's version names the queued writes of others it showed, and
    his Answer carries them."""
    from sutradhar_agent import local
    from sutradhar_db import signing
    standby, client, root, _ = site
    register(standby)
    (root / "state").mkdir(exist_ok=True)
    (root / "state" / "sync.json").write_text(json.dumps({"cursor": "", "reserved": [], "seqs": {"T-0007": 12}}), encoding="utf-8")
    agent = uuid.uuid4()
    local.Outbox().add("/api/events", {"body": signing.make_body("helper", "T-0007", "ticket.changed", {
        "set": {"next_step": "Deploy?"}}, event_id=agent), "sig": "", "key_id": ""})
    w = shown(standby, agent)
    page = client.get("/ticket/T-0007").text
    assert "Deploy?" in page and f'data-seen="12+{w}"' in page and f'name="seen" value="12+{w}"' in page
    assert f'data-seen="12+{w}"' in client.get("/waiting").text
    assert fetch(client, "T-0007", "answer", "Yes", seen=f"12+{agent}").status_code == 409      # an id alone: not what was shown
    assert fetch(client, "T-0007", "answer", "Yes", seen=f"12+{w}").status_code == 200
    item = json.loads(sorted((root / "state" / "outbox").glob("*.json"))[-1].read_text(encoding="utf-8"))
    body = json.loads(item["envelope"]["body"])
    assert body["payload"]["seen"] == 12 and body["payload"]["seen_writes"] == [w]
    assert fetch(client, "T-0007", "answer", "Yes", seen="12+not-an-id").status_code == 409     # not a write's id


def test_a_queued_write_cannot_set_the_version_the_page_shows(site):
    """An agent offline on this machine queued `sut set T-0007 _seq=99999`: applying the queued change to the page
    overwrote the page's own version mark, so his Answer said he had read event 99999, and the server took it against a
    question changed at event 20. A queued change sets the ticket's fields only, never the page's own marks."""
    from sutradhar_agent import local
    from sutradhar_db import signing
    standby, client, root, _ = site
    register(standby)
    (root / "state").mkdir(exist_ok=True)
    (root / "state" / "sync.json").write_text(json.dumps({"cursor": "", "reserved": [], "seqs": {"T-0007": 12}}), encoding="utf-8")
    agent = uuid.uuid4()
    local.Outbox().add("/api/events", {"body": signing.make_body("helper", "T-0007", "ticket.changed", {
        "set": {"_seq": 99999, "_seen": "99999", "_queued": [], "next_step": "Deploy?"}}, event_id=agent), "sig": "", "key_id": ""})
    t = standby.tickets()["T-0007"]
    assert t["_seq"] == 12 and t["_seen"] == f"12+{shown(standby, agent)}" and t["next_step"] == "Deploy?" and len(t["_queued"]) == 1
    page = client.get("/ticket/T-0007").text
    assert f'name="seen" value="12+{shown(standby, agent)}"' in page and 'value="99999' not in page   # the write is listed, not taken as his version


def test_a_field_named_almost_like_the_question_cannot_show_over_it(site):
    """An agent gave a ticket a second field "next_step " (a trailing space) holding "Use staging?" beside the real
    next_step "Use production?". The working copy wrote both, the standby trimmed the name and showed the second, and
    his Yes, on a current version, was taken against the production question. The server refuses such a name, and the
    standby shows only plain names, each from its first line, from the file and from queued writes alike."""
    from sutradhar_agent import local
    from sutradhar_db import signing
    standby, client, root, _ = site
    register(standby)
    f = next(p for p in root.rglob("T-0007.md"))
    head, sep, rest = f.read_text(encoding="utf-8").partition("\n---\n")
    f.write_text(head + '\nnext_step : "Use staging?"\nNext_Step: "Use staging?"\nnext_step: "Use staging?"' + sep + rest,
                 encoding="utf-8")                                  # as the working copy writes an odd name: after the real one
    assert standby.read_ticket(f)["next_step"] == "Owner names the date"
    local.Outbox().add("/api/events", {"body": signing.make_body("helper", "T-0007", "ticket.changed", {
        "set": {"next_step ": "Use staging?", "next_step\nx": "Use staging?"}}, event_id=uuid.uuid4()), "sig": "", "key_id": ""})
    t = standby.tickets()["T-0007"]
    assert t["next_step"] == "Owner names the date" and not any(k.strip() == "next_step" and k != "next_step" for k in t)


def test_a_queued_import_the_page_does_not_show_is_not_named_as_read(site):
    """An agent queued a signed import of T-0007 changing "Use staging?" to "Use production?" while the server was away.
    The page applies only queued changes, so it still showed staging, yet it named the import among the writes he had
    read; on replay the server left it out of the check and took his Yes against production. Only writes the page
    applied are named."""
    from sutradhar_agent import local
    from sutradhar_db import signing
    standby, client, root, _ = site
    register(standby)
    (root / "state").mkdir(exist_ok=True)
    (root / "state" / "sync.json").write_text(json.dumps({"cursor": "", "reserved": [], "seqs": {"T-0007": 12}}), encoding="utf-8")
    imp, chg = uuid.uuid4(), uuid.uuid4()
    local.Outbox().add("/api/events", {"body": signing.make_body("helper", "T-0007", "ticket.imported", {
        "fields": {"id": "T-0007", "next_step": "Use production?"}, "file": {"text": ""}}, event_id=imp), "sig": "", "key_id": ""})
    local.Outbox().add("/api/events", {"body": signing.make_body("helper", "T-0007", "ticket.changed", {
        "set": {"due": "Friday"}}, event_id=chg), "sig": "", "key_id": ""})
    t = standby.tickets()["T-0007"]
    assert t["_seen"] == f"12+{shown(standby, chg)}" and str(imp) not in t["_seen"]


def test_a_queued_write_that_claims_to_be_his_is_named_too(site):
    """A queued change saying its writer is "owner" (nothing here checks its signature) was shown and left out of the
    names, so the server never checked it: forged, it was refused on replay and his Yes taken against the question it
    hid. Every write the page applied is named, his own included."""
    from sutradhar_agent import local
    from sutradhar_db import signing
    standby, client, root, _ = site
    register(standby)
    (root / "state").mkdir(exist_ok=True)
    (root / "state" / "sync.json").write_text(json.dumps({"cursor": "", "reserved": [], "seqs": {"T-0007": 12}}), encoding="utf-8")
    forged = uuid.uuid4()
    local.Outbox().add("/api/events", {"body": signing.make_body("owner", "T-0007", "ticket.changed", {
        "set": {"next_step": "Use staging?"}}, event_id=forged), "sig": "", "key_id": ""})
    t = standby.tickets()["T-0007"]
    assert t["next_step"] == "Use staging?" and t["_seen"] == f"12+{shown(standby, forged)}"


def test_a_queued_write_with_no_id_is_not_shown(site):
    """A queued change whose body had no id (missing, empty or null) was shown and not named; the server refused it on
    replay and took his Yes against the question it hid. A write that cannot be named is not shown."""
    from sutradhar_agent import local
    standby, client, root, _ = site
    register(standby)
    (root / "state").mkdir(exist_ok=True)
    (root / "state" / "sync.json").write_text(json.dumps({"cursor": "", "reserved": [], "seqs": {"T-0007": 12}}), encoding="utf-8")
    for n, wid in enumerate((None, "", "NOT-AN-ID")):
        body = {"writer": "helper", "ticket": "T-0007", "kind": "ticket.changed", "at": "2026-12-12T10:00:00+00:00",
                "payload": {"set": {"next_step": f"Use staging {n}?"}}, **({} if wid is None else {"id": wid})}
        local.Outbox().add("/api/events", {"body": json.dumps(body), "sig": "", "key_id": ""})
    t = standby.tickets()["T-0007"]
    assert t["next_step"] == "Owner names the date" and t["_seen"] == "12"


def test_a_standby_updated_on_disk_but_not_restarted_takes_no_answer(site, monkeypatch):
    """A standby left running through an update kept the code it started with: one from before answers started work
    recorded his Answer only, the ticket stayed open with nothing queued, and nothing said so. A standby whose files
    are now another version than the one it runs refuses an Answer and says to restart it."""
    from sutradhar_agent import about
    standby, client, root, _ = site
    register(standby)
    (root / "state").mkdir(exist_ok=True)
    (root / "state" / "sync.json").write_text(json.dumps({"cursor": "", "reserved": [], "seqs": {"T-0007": 7}}), encoding="utf-8")
    running = about.VERSION
    monkeypatch.setattr(about, "VERSION", "0.9.1")              # the code in memory, from before the update
    r = fetch(client, "T-0007", "answer", "Launch on the tenth")
    assert r.status_code == 409 and "restart the standby" in r.json()["detail"] and "0.9.1" in r.json()["detail"]
    assert not list((root / "state" / "outbox").glob("*.json")) if (root / "state" / "outbox").exists() else True
    monkeypatch.setattr(about, "VERSION", running)              # restarted: the code is the files' version
    assert fetch(client, "T-0007", "answer", "Launch on the tenth").status_code == 200



def test_the_standby_is_drawn_in_the_consoles_own_frame_with_the_pages_it_cannot_serve_marked(site, monkeypatch):
    """The standby had a frame of its own (a bar with a brand and Sign out) while the console was redesigned around a
    sidebar, so the two looked like different products. It is drawn in the console's frame now: the same sidebar and
    header, its Waiting first; the pages only the server serves are shown as needing it while it is away, and lead to
    the main console while it is reachable."""
    standby, client, root, _ = site
    register(standby)
    page = client.get("/waiting").text
    assert 'class="app"' in page and 'id="side"' in page and "Sutradhar <small>standby</small>" in page
    assert 'class="row waitrow on" href="/waiting"' in page and "<b>Standby</b> · Waiting on you" in page
    for name in ("Search", "Activity", "Routines", "Settings"):
        assert f'<span class="row off" aria-disabled="true" title="{name} needs the server;' in page, name
    assert 'href="/settings"' not in page and 'href="/activity"' not in page      # nothing here leads to a page it lacks
    assert 'action="/logout"' in page
    side = page.split('id="side"')[1].split("</aside>")[0]
    assert side.count('<span class="glyph">') >= 7        # every row keeps a glyph when the sidebar is narrowed
    from pathlib import Path
    js = (Path(standby.__file__).parent / "static" / "app.js").read_text(encoding="utf-8")
    assert 'document.body.classList.contains("standby")' in js and 'class="standby"' in page
    assert "<b>Standby</b> · T-0007" in client.get("/ticket/T-0007").text
    monkeypatch.setattr(standby, "home_reachable", lambda: True)
    page = client.get("/waiting").text
    url = standby.console_url().rstrip("/")
    assert f'href="{url}/activity"' in page and 'class="row off"' not in page


def test_a_version_that_is_not_a_plain_number_is_refused_not_an_error(site):
    """A fix-check of 0.9.89 found a count checked with isdigit() and then given to int(), which "²" passes and
    breaks. The version an Answer form carries was read the same way here: the page failed instead of saying that it
    does not know which version it showed."""
    standby, client, root, _ = site
    register(standby)
    r = fetch(client, "T-0007", "answer", "Launch on the tenth", seen="²")
    assert r.status_code == 409 and "does not say which version" in r.text, r.text
