# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What the console does by itself (sutradhar_console/background.py): a piece of it that fails is said, the pieces
beside it still run, and a console that ends takes its threads with it. And the console's one way of logging."""
import secrets
import threading
import time

import pytest

import conftest
from sutradhar_console import background, logs, push, routines, toolpage
from sutradhar_db import signing, store


def ours() -> list[str]:
    """The console's background threads alive in this process."""
    return sorted(t.name for t in threading.enumerate() if t.name.startswith("sutradhar-"))


# ---------------------------------------------------------------- the workers by themselves (no database)

def three(ran: list, broken: list):
    """Three tasks of one loop: the middle one fails while `broken` says so, with words that must never be repeated."""
    def bad():
        if broken[0]:
            raise ValueError("what a ticket said, which nobody else should read; write to me@example.org")
        ran.append("second")
    T = background.Task
    return [T("first", "The first thing", "the first thing is not done", lambda: ran.append("first")),
            T("second", "The second thing", "the second thing is not done", bad),
            T("third", "The third thing", "the third thing is not done", lambda: ran.append("third"), every=2)]


def test_a_stage_that_fails_does_not_stop_the_others_and_is_said_once_at_five_and_once_when_it_is_back(capsys):
    ran, broken, told = [], [True], []
    w = background.Workers(tell=lambda task, back: told.append((task.name, back, task.failing)), tell_after=lambda: 5)
    tasks = three(ran, broken)
    w.loop("made-up", 60, tasks)                    # not started: the turns are taken by hand
    for n in range(4):
        w.turn(tasks, n)
    assert ran == ["first", "third", "first", "first", "third", "first"]     # the ones beside it ran, each at its own turns
    assert tasks[1].failing == 4 and told == []                               # counted; not yet said
    w.turn(tasks, 4)
    assert told == [("second", False, 5)]                                     # said at the fifth in a row
    w.turn(tasks, 5), w.turn(tasks, 6)
    assert told == [("second", False, 5)] and tasks[1].failing == 7           # once, however long it goes on
    rows = {r["name"]: r for r in w.view()}
    assert rows["second"]["failing"] and not rows["first"]["failing"]
    assert rows["second"]["words"].startswith("Failing: 7 times in a row, for under a minute. It has not worked since the console started. "
                                              "Until it works again, the second thing is not done.")
    assert rows["first"]["words"] == "Last ran under a minute ago and took under a second."
    broken[0] = False
    w.turn(tasks, 7)
    assert told[-1] == ("second", True, 0) and len(told) == 2 and tasks[1].failing == 0      # said once that it is back
    w.turn(tasks, 8)
    assert len(told) == 2 and ran[-3:] == ["first", "second", "third"]
    assert {r["name"]: r["words"] for r in w.view()}["second"] == "Last ran under a minute ago and took under a second."
    out = capsys.readouterr().out
    assert "WARNING background: second failed, 1 in a row (ValueError at background.py:" in out
    assert "WARNING background: second failed, 7 in a row (ValueError" in out
    assert "INFO background: second works again, after 7 failures in a row" in out
    # nothing private: an error is said by its kind and place, never by its words
    assert "nobody else should read" not in out and "example.org" not in out
    assert all("nobody else" not in r["words"] and "example.org" not in r["words"] for r in rows.values())


def test_when_he_cannot_be_told_it_is_tried_again_and_none_means_never(capsys):
    ran, told, down = [], [], [True]

    def tell(task, back):
        if down[0]:
            raise ConnectionError("the database is what is down")
        told.append((task.name, back))
    w = background.Workers(tell=tell, tell_after=lambda: 2)
    tasks = three(ran, [True])
    for n in range(3):
        w.turn(tasks, n)
    assert told == [] and not tasks[1].told                 # telling failed too: he has not been told
    assert "WARNING background: the owner could not be told that second is failing (ConnectionError" in capsys.readouterr().out
    down[0] = False
    w.turn(tasks, 3)
    assert told == [("second", False)] and tasks[1].told    # tried again at the task's next turn
    w.turn(tasks, 4)
    assert told == [("second", False)]
    # "none" (0): he is never told; it is still counted, logged and shown
    quiet = background.Workers(tell=lambda *a: told.append("never"), tell_after=lambda: 0)
    tasks = three(ran, [True])
    for n in range(8):
        quiet.turn(tasks, n)
    assert "never" not in told and tasks[1].failing == 8
    # a setting that cannot be read: the number it comes with
    odd = background.Workers(tell=lambda task, back: told.append("odd"), tell_after=lambda: int("many"))
    tasks = three(ran, [True])
    for n in range(5):
        odd.turn(tasks, n)
    assert told.count("odd") == 1


def test_the_loops_run_on_threads_that_end_when_they_are_told_to():
    ran, broken = [], [True]
    w = background.Workers()
    w.loop("made-up", 0.01, three(ran, broken), at_once=True)
    late: list = []
    w.loop("later", 30, [background.Task("late", "Later", "nothing", lambda: late.append(1))])      # its first turn is after the first wait
    assert ours() == []                                     # making it starts nothing
    w.start()
    until = time.time() + 5
    while ran.count("first") < 5 and time.time() < until:
        time.sleep(0.01)
    assert ran.count("first") >= 5 and ran.count("third") >= 2 and "second" not in ran
    assert ours() == ["sutradhar-later", "sutradhar-made-up"] and w.alive() == ["sutradhar-made-up", "sutradhar-later"]
    assert w.stop() == [] and ours() == [] and w.alive() == []
    n = len(ran)
    time.sleep(0.05)
    assert len(ran) == n and late == []                     # nothing runs after the stop; a loop that was waiting never began


def test_a_thread_in_the_middle_of_long_work_is_named_not_waited_for_without_end(capsys):
    go_on = threading.Event()
    w = background.Workers()
    w.loop("slow", 0.01, [background.Task("slow", "Slow", "nothing", lambda: go_on.wait(10))], at_once=True)
    w.start()
    time.sleep(0.05)
    start = time.time()
    assert w.stop(0.2) == ["sutradhar-slow"] and time.time() - start < 2
    assert "still in the middle of its work when the console stopped: sutradhar-slow" in capsys.readouterr().out
    go_on.set()
    for t in w.threads:
        t.join(5)
    assert ours() == []
    # what a task meets after the console has stopped (a closed pool) is not counted against it, and nobody is told
    told = []
    late = background.Workers(tell=lambda task, back: told.append(task.name), tell_after=lambda: 1)
    task = background.Task("cut", "Cut off", "nothing", lambda: 1 / 0)
    late.stopping.set()
    assert not late.go(task) and task.failing == 0 and told == []
    assert "INFO background: cut was cut off as the console stopped" in capsys.readouterr().out


def test_the_sender_and_the_scheduler_start_no_thread_by_being_made(monkeypatch):
    before = threading.active_count()
    s = push.Sender(None, lambda: "https://console.example")
    r = routines.Scheduler(lambda *a: True)
    assert threading.active_count() == before and not s.alive() and r.told == set()
    sent = []
    monkeypatch.setattr(s, "deliver", lambda payload, urgent=False: sent.append(payload["title"]))
    s.notify("One", "body")
    s.start(), s.start()                                    # a second start is the first
    until = time.time() + 5
    while not sent and time.time() < until:
        time.sleep(0.01)
    assert sent == ["One"] and s.alive() and ours() == ["sutradhar-push"]
    assert s.stop() and not s.alive() and ours() == []
    s.notify("After the stop", "body")                      # kept in the queue, sent by nobody: no error, no thread
    assert sent == ["One"] and s.stop() and ours() == []
    s.start()                                               # started again: the word to stop left behind is not for it
    until = time.time() + 5
    while len(sent) < 2 and time.time() < until:
        time.sleep(0.01)
    assert sent == ["One", "After the stop"] and s.alive() and s.stop()


def test_one_line_one_format_and_an_error_by_its_kind_and_place(capsys):
    logs.line("tools: the owner pressed signin\n for grok   on runner-lab", flush=True)
    logs.warn("push: queue full, a notification was dropped")
    assert capsys.readouterr().out == ("INFO tools: the owner pressed signin for grok on runner-lab\n"
                                       "WARNING push: queue full, a notification was dropped\n")
    try:
        routines.parse_schedule("a b c d e")                # fails inside this program, with words of its own
    except ValueError as e:
        said = logs.where(e)
    assert said.startswith("ValueError at routines.py:") and said.split(":")[1].isdigit()


# ---------------------------------------------------------------- in a console

@pytest.fixture(scope="module")
def ground(tmp_path_factory):
    """A console's database, folders and writers with no console started: each test starts and ends its own.
    What it changes in this process (the environment, how a login is named) is put back at the end."""
    mp = pytest.MonkeyPatch()
    tag = secrets.token_hex(4)
    db = f"sutradhar_test_{tag}"
    root = tmp_path_factory.mktemp("background")
    (root / "data" / "agents").mkdir(parents=True)
    (root / "data" / "agents" / "helper.md").write_text(
        '---\nname: helper\ntitle: "A test agent"\ncli: claude\nrunner: runner-t\n---\nYou help.\n', encoding="utf-8")
    for k, v in (("KEYS", root / "keys"), ("CONF", root / "conf"), ("DATA", root / "data"), ("DB", db), ("MEMORY", "0"), ("OFFERED", "none")):
        mp.setenv("NG_NEXT_SUTRADHAR_" + k, str(v))
    mp.setattr(signing, "db_role", lambda name: f"sut_t{tag}_" + name.replace("-", "_"))
    made, console = [], None
    try:
        conftest.own_cluster()          # before anything is made: only in a PostgreSQL that is the run's own (1.3.5)
        store.init_db(db)
        store.migrate(db)
        for name, kind, relay in (("console", "script", True), ("owner", "owner", False)):
            w = signing.create_writer(name)
            store.register_writer(db, w.name, w.key_id, w.public_bytes, kind, w.role, w.password, True, relay)
            made.append(w)
        lab = signing.create_writer("runner-t", with_login=False)
        store.register_writer(db, lab.name, lab.key_id, lab.public_bytes, "script")
        from sutradhar_console import app as console
        mp.setattr(console, "DESK", toolpage.Desk(root / "conf" / "tools-seen.json"))
        yield console, root, lab
    finally:
        if console is not None:
            console.stop_workers()
        store.admin_psql(f'drop database if exists "{db}" with (force)', "postgres")
        for w in made:
            store.admin_psql(f'drop role if exists "{w.role}"', "postgres")
        mp.undo()


def started(console):
    from fastapi.testclient import TestClient
    return TestClient(console.app, base_url="http://console.test", follow_redirects=False)


def signs_in(client, root) -> None:
    code = root / "conf" / "console-setup-code"
    if code.exists():
        assert client.post("/setup", data={"code": code.read_text().strip(), "password": "a long password"}).status_code == 303
    assert client.post("/login", data={"password": "a long password"}).status_code == 303


def test_a_console_that_ends_takes_its_background_threads_with_it(ground):
    console, _, _ = ground
    assert ours() == []
    with started(console):
        first, pool = console.S.workers, console.S.pool
        assert ours() == ["sutradhar-housekeeping", "sutradhar-push", "sutradhar-routines"]
        assert [t.name for t in first.tasks] == ["sweep", "routines"]
    # ended: its threads first, then its pool; nothing of the first console is left to use a closed pool
    assert ours() == [] and first.alive() == [] and console.S.workers is None and pool.closed
    with started(console):
        second = console.S.workers
        assert second is not first and ours() == ["sutradhar-housekeeping", "sutradhar-push", "sutradhar-routines"]
        assert console.stop_workers() == [] and console.stop_workers() == []       # asked twice: done once
        assert ours() == []
    assert ours() == []


def test_with_search_on_what_it_reads_are_tasks_of_their_own(ground, monkeypatch):
    console, _, _ = ground
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_MEMORY", "1")
    loops = {name: (seconds, [(t.name, t.every) for t in tasks], at_once) for name, seconds, tasks, at_once in console.background_loops()}
    assert loops == {"housekeeping": (60, [("sweep", 1)], False), "routines": (25, [("routines", 1)], True),
                     "memory": (60, [("memory", 1), ("usage", 1), ("files", 5)], False)}       # the times the console always kept


def test_the_owner_is_told_once_that_the_sweep_keeps_failing_and_once_that_it_is_back(ground, monkeypatch, capsys):
    console, root, _ = ground
    with started(console) as client:
        signs_in(client, root)
        rung = []
        monkeypatch.setattr(console.S.push, "notify", lambda title, body, url="/waiting", tag="", urgent=False: rung.append((title, tag, urgent)))
        def said():
            with console.S.pool.connection() as c:
                return [m["body"] for m in c.execute("select body from messages where thread = 'system' and recipient = 'owner' "
                                                     "and body like 'Background work%%' order by recorded_at")]
        sweep = next(t for t in console.S.workers.tasks if t.name == "sweep")
        assert "Not run yet since the console started." in client.get("/settings").text
        assert console.S.workers.go(sweep) and "Last ran under a minute ago" in client.get("/settings").text      # the real sweep, once
        with monkeypatch.context() as broken:
            def fails(c, now):
                raise RuntimeError("the title of a ticket nobody else should read")
            broken.setattr(console, "sweep", fails)
            for _ in range(4):
                assert not console.S.workers.go(sweep)
            assert said() == [] and rung == []
            console.S.workers.go(sweep)
            assert said() == ["Background work is failing: the check of work that is not moving has failed 5 times in a row. "
                              "Until it works again, work is not put back when a runner stops, and you are not told of a runner that is off "
                              "or of a job that runs long. Settings, under Background work, shows when it last worked; each failure is in "
                              f"the console's log ({sweep.error})."]
            assert sweep.error.startswith("RuntimeError at app.py:")           # its kind and where in the console, not its words
            assert rung == [("Background work is failing", "background-sweep", True)]
            console.S.workers.go(sweep), console.S.workers.go(sweep)
            assert len(said()) == 1 and len(rung) == 1                              # once
            page = client.get("/settings").text
            assert 'id="background"' in page and "The check of work that is not moving" in page and "Starting routines" in page
            assert '<p class="notice" role="status">Failing: 7 times in a row' in page
            assert "Failing: 7 times in a row, for under a minute. It last worked under a minute ago. Until it works again, work is not put back" in page
            assert "nobody else should read" not in page and "nobody else should read" not in said()[0]
        assert console.S.workers.go(sweep)
        assert said()[1:] == ["Background work is running again: the check of work that is not moving."]
        assert rung[1:] == [("Background work is running again", "background-sweep", False)]
        console.S.workers.go(sweep)
        assert len(said()) == 2 and "Failing" not in client.get("/settings").text
        # how many failures before he is told is a setting; none: never
        monkeypatch.setenv("NG_NEXT_SUTRADHAR_BACKGROUND_TELL_AFTER", "2")
        with monkeypatch.context() as broken:
            broken.setattr(console, "sweep", lambda c, now: 1 / 0)
            console.S.workers.go(sweep)
            assert len(said()) == 2
            console.S.workers.go(sweep)
            assert len(said()) == 3 and "has failed 2 times in a row" in said()[2]
        assert console.S.workers.go(sweep) and len(said()) == 4
        monkeypatch.setenv("NG_NEXT_SUTRADHAR_BACKGROUND_TELL_AFTER", "0")
        with monkeypatch.context() as broken:
            broken.setattr(console, "sweep", lambda c, now: 1 / 0)
            for _ in range(6):
                console.S.workers.go(sweep)
            assert len(said()) == 4
        assert console.S.workers.go(sweep) and len(said()) == 4                     # never told it failed: not told it is back
    out = capsys.readouterr().out
    assert "WARNING background: sweep failed, 5 in a row (RuntimeError at app.py:" in out and "nobody else should read" not in out


def test_what_a_tool_answered_to_a_look_is_logged_without_who_is_signed_in(ground, capsys):
    console, _, lab = ground
    row = {"cli": "grok", "installed": True, "signed_in": False, "version": "1.0.116", "account": "me@example.org", "plan": "SuperGrok",
           "windows": [], "problem": "it wrote to me@example.org\nand stopped"}
    assert console.look_line("runner-lab", row) == ("tools: grok on runner-lab: not signed in, version 1.0.116, usage not read, "
                                                    "problem: it wrote to (an address) and stopped")
    assert console.look_line("runner-lab", {"cli": "codex", "installed": False}) == "tools: codex on runner-lab: not installed"
    assert console.look_line("runner-lab", {"cli": "claude", "installed": True, "windows": [{"window": "weekly", "pct": 3}]}) == (
        "tools: claude on runner-lab: it did not say whether it is signed in, version not read, usage read (1 window)")
    import json
    with started(console) as client:
        capsys.readouterr()
        body = json.dumps({"row": {**row, "signed_in": True, "problem": ""}}).encode()
        r = client.request("POST", "/api/tools/look", content=body, headers=signing.sign_request(lab, "POST", "/api/tools/look", body))
        assert r.status_code == 200, r.text
    out = capsys.readouterr().out
    assert "INFO tools: grok on runner-t: signed in, version 1.0.116, usage not read\n" in out
    assert "example.org" not in out and "SuperGrok" not in out


def test_a_file_search_cannot_read_is_a_note_and_one_line_not_a_failure(ground, capsys):
    console, _, _ = ground
    with started(console):
        capsys.readouterr()
        bad = [2]
        read = lambda connect, log, budget, keeper: {"files": 1, "failed": bad[0]}
        assert console.read_for_search("made-up", read, 45) == "2 files could not be read."
        assert console.read_for_search("made-up", read, 45) == "2 files could not be read."
        bad[0] = 1
        assert console.read_for_search("made-up", read, 45) == "1 file could not be read."
        bad[0] = 0
        assert console.read_for_search("made-up", read, 45) == "" and console.read_for_search("made-up", read, 45) == ""
    out = [l for l in capsys.readouterr().out.splitlines() if "made-up" in l]
    assert out == ["WARNING background: made-up: 2 files could not be read this time",        # when the number changes, not every minute
                   "WARNING background: made-up: 1 file could not be read this time",
                   "INFO background: made-up: 0 files could not be read this time"]
