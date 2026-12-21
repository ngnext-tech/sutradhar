# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The made-up content of a demo, or of a console to try a release on (tools/seed_demo.py): it is written the way the
console's own writes go, the ledger verifies after, the console shows it, a request in it can be answered, and it is
never written over an installation that holds tickets."""
import importlib.util
import secrets
from pathlib import Path

import pytest

import conftest
from sutradhar_db import signing, store

TOOL = Path(__file__).resolve().parent.parent / "tools" / "seed_demo.py"


def tool():
    spec = importlib.util.spec_from_file_location("seed_demo", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    """An installation as the installer leaves it (a database, the console's and the owner's writers, no ticket), the
    demo written into it, and its console. What it changes in the process is put back when the file's tests end."""
    mp = pytest.MonkeyPatch()
    tag = secrets.token_hex(4)
    db = f"sutradhar_test_{tag}"
    root = tmp_path_factory.mktemp("demo")
    for k, v in (("KEYS", root / "keys"), ("CONF", root / "conf"), ("DATA", root / "data"), ("DB", db), ("MEMORY", "0")):
        mp.setenv("NG_NEXT_SUTRADHAR_" + k, str(v))
    # The test database is new, but logins are cluster-wide: names no real writer has.
    mp.setattr(signing, "db_role", lambda name: f"sut_t{tag}_" + name.replace("-", "_"))
    made = []
    try:
        conftest.own_cluster()          # before anything is made: only in a PostgreSQL that is the run's own (1.3.5)
        store.init_db(db)
        store.migrate(db)
        for name, kind, relay in (("console", "script", True), ("owner", "owner", False)):
            w = signing.create_writer(name)
            store.register_writer(db, w.name, w.key_id, w.public_bytes, kind, w.role, w.password, True, relay)
            made.append(w)
        said = []
        seed = tool()
        counts = seed.seed(db, say=said.append)
        from fastapi.testclient import TestClient
        from sutradhar_console import app as console
        with TestClient(console.app, base_url="http://console.test", follow_redirects=False) as client:
            code = root / "conf" / "console-setup-code"
            assert client.post("/setup", data={"code": code.read_text().strip(), "password": "a long password"}).status_code == 303
            yield {"client": client, "console": console, "db": db, "root": root, "counts": counts, "said": said, "seed": seed}
    finally:
        store.admin_psql(f'drop database if exists "{db}" with (force)', "postgres")
        for w in made:
            store.admin_psql(f'drop role if exists "{w.role}"', "postgres")
        mp.undo()


def test_the_demo_is_written_whole_and_the_ledger_verifies(demo):
    seed, n = demo["seed"], demo["counts"]
    assert n["tickets"] == len(seed.TICKETS) and 18 <= n["tickets"] <= 24 and n["cards"] == 2 and n["agents"] == len(seed.AGENTS)
    assert "demo written into" in demo["said"][-1]
    with demo["console"].S.pool.connection() as c:
        by = {r["status"]: r["n"] for r in c.execute("select status, count(*) as n from tickets group by 1")}
        assert set(by) == {"open", "waiting-owner", "waiting-outside", "done", "dropped"} and by["waiting-owner"] >= 5
        # each of the three tags the owner's list narrows by: an area, who raised it, and some urgent
        assert c.execute("select count(distinct lane) as n from tickets").fetchone()["n"] >= 4
        assert c.execute("select count(*) as n from tickets where priority = 'urgent'").fetchone()["n"] == 2
        first = {r["writer"] for r in c.execute("select writer from events where seq = 1")}
        assert "owner" in first and len(first) >= 4
        # a written ask with what yes and no lead to, a suggested answer, and fixed answers to tap
        assert c.execute("select count(*) as n from tickets where fields ? 'brief'").fetchone()["n"] >= 3
        assert c.execute("select count(*) as n from tickets where fields ? 'proposal'").fetchone()["n"] >= 3
        assert c.execute("select count(*) as n from tickets where fields ? 'choices'").fetchone()["n"] >= 2
        long = c.execute("select count(*) as n from messages where thread = 'agent/bodhi'").fetchone()["n"]
        assert long == seed.LONG == 150
        # both directions, and what agents tell each other
        assert c.execute("select count(*) as n from messages where sender = 'owner'").fetchone()["n"] >= 15
        assert c.execute("select count(*) as n from messages where sender <> 'owner' and recipient <> 'owner'").fetchone()["n"] >= 20
        assert c.execute("select count(*) as n from threads where name ~ '^agent/bodhi/[0-9a-f]{8}$'").fetchone()["n"] == 1
        # in the order they were said: no two messages of one thread carry one time
        assert c.execute("select count(*) as n from (select thread, recorded_at from messages group by 1, 2 having count(*) > 1) x").fetchone()["n"] == 0
        assert c.execute("select count(*) as n from jobs").fetchone()["n"] == 0            # nothing is queued: no work starts
        counts, problems = store.verify_ledger(c)
        assert problems == [], problems[:3]
    profiles = sorted(p.stem for p in (demo["root"] / "data" / "agents").glob("*.md"))
    assert profiles == sorted(a[0] for a in seed.AGENTS)
    assert "chief: true" in (demo["root"] / "data" / "agents" / "asha.md").read_text(encoding="utf-8")


def test_the_console_shows_the_demo(demo):
    client = demo["client"]
    page = client.get("/waiting")
    assert page.status_code == 200
    for words in ("Pick the day the spring catalogue goes live", "The hosting bill went up by a third", "rm -rf site/build",
                  "sudo systemctl restart shop-web", "Keep the larger", "If you say yes", "The larger server stays"):
        assert words in page.text, words
    chief = client.get("/talk/asha")
    assert chief.status_code == 200 and "Who has it?" in chief.text
    # the long thread: the newest sixty stand on the page, and the rest is in the record
    long = client.get("/talk/bodhi")
    assert long.status_code == 200 and "step 75:" in long.text and "step 1:" not in long.text
    with demo["console"].S.pool.connection() as c:
        named = c.execute("select name from threads where agent = 'bodhi'").fetchone()["name"].rsplit("/", 1)[1]
        tid = c.execute("select id from tickets where title = 'The hosting bill went up by a third'").fetchone()["id"]
    assert "Shortened to four words" in client.get(f"/talk/bodhi?t={named}").text
    ticket = client.get(f"/ticket/{tid}")
    assert ticket.status_code == 200 and "Keep the larger server, or go back to the smaller one?" in ticket.text
    for path in ("/work", "/finished", "/activity", "/settings"):
        assert client.get(path).status_code == 200, path


def test_a_request_of_the_demo_is_answered_as_any_other(demo):
    """The two requests are rows the seed wrote itself; the console must take the owner's yes on one as on any card."""
    client, console = demo["client"], demo["console"]
    with console.S.pool.connection() as c:
        a = c.execute("select id, needed from approvals where action_type = 'delete.files' and state = 'pending'").fetchone()
    assert a["needed"] == 2                                             # deleting is asked twice, as the rules say
    for seen in ("0", "1"):
        r = client.post(f"/approval/{a['id']}", data={"action": "approve", "text": "", "treat": "", "seen_n": seen})
        assert r.status_code in (200, 303), r.text[:200]
    with console.S.pool.connection() as c:
        after = c.execute("select state, confirmations from approvals where id = %s", (a["id"],)).fetchone()
        left = c.execute("select count(*) as n from approvals where state = 'pending'").fetchone()["n"]
    assert (after["state"], after["confirmations"]) == ("approved", 2) and left == 1


def test_it_is_never_written_over_an_installation_that_holds_tickets(demo):
    with demo["console"].S.pool.connection() as c:
        before = c.execute("select (select count(*) from events) as e, (select count(*) from messages) as m").fetchone()
    with pytest.raises(SystemExit) as stop:
        demo["seed"].seed(demo["db"], say=lambda s: None)
    assert "already holds tickets" in str(stop.value)
    with demo["console"].S.pool.connection() as c:
        assert c.execute("select (select count(*) from events) as e, (select count(*) from messages) as m").fetchone() == before


def test_nothing_in_the_demo_names_a_real_place():
    """Made-up content only: no address of any kind."""
    text = TOOL.read_text(encoding="utf-8")
    for word in ("@", "http://", "https://", "192.168.", ".com", ".tech"):
        assert word not in text, word
