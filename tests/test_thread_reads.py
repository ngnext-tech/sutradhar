# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Reading a thread from where it was left (docs/THREADS.md): a page that stands open, and the phone's app, are given
everything said after their place, the oldest first, however much it is and however late the transaction that wrote a
message ended. Nothing is left out without a word, nothing is drawn twice, and a thread has one order.

Every test here runs against a real PostgreSQL and through the console's own addresses. The page is played by `Page`,
which does what the script of the thread's page does; it also knows how a page asked before there were places, so the
same tests can be run against an older console to see them fail for the reason they were written for."""
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
import uuid

import psycopg
import pytest

from sutradhar_agent.gate import classify, fingerprint
from sutradhar_db import signing, store
from test_console import Via, owner_signs_in, site  # noqa: F401


class Page:
    """A page of a thread that stands open, as its script keeps it: what it shows, by id, and the place it has read to."""

    def __init__(self, client, t):
        self.client, self.t, self.asks, self.by_time, self.cards = client, t, 0, None, {}
        r = client.get("/talk/helper", params={"t": t} if t else {})
        assert r.status_code == 200
        self.place = re.search(r'<ol id="thread"[^>]*data-cursor="([^"]*)"', r.text).group(1)
        self.shown = re.findall(r'<li class="[^"]*" data-id="([0-9a-f-]{36})"', r.text)

    def _get(self, **how):
        r = self.client.get("/talk/helper/messages", params={**({"t": self.t} if self.t else {}), **how})
        assert r.status_code == 200, r.text
        return r.json()

    def _draw(self, j):
        new = [m["id"] for m in j["messages"] if m["id"] not in self.shown]        # what is shown already is left out by its id
        self.shown += new
        for a in j.get("approvals", []):
            self.cards[a["id"]] = a["html"]
        return new

    def ask(self):
        """One question. What it drew that was new, and whether to ask again at once."""
        self.asks += 1
        if not self.by_time:
            j = self._get(cursor=self.place)
            if self.by_time is None:
                self.by_time = "next_cursor" not in j
            if not self.by_time:
                new = self._draw(j)
                self.place = j["next_cursor"]
                return new, j["has_more"]
        # A console from before places: the page asked by the time of the last message it drew, and went on asking
        # every few seconds; here, until a question brings nothing.
        j = self._get(after=self.place)
        new = self._draw(j)
        for m in j["messages"]:
            self.place = m["cursor"]
        return new, bool(j["messages"])

    def catch_up(self):
        """Asks until nothing more is said to wait. What was drawn, in the order it was drawn."""
        got = []
        for _ in range(200):
            new, more = self.ask()
            got += new
            if not more:
                return got
        raise AssertionError("the page never came to the end of what waits")


class OldPage:
    """A page loaded before places, with words in its box so it does not load itself again: it asks by the time of the
    last message it drew, and moves that time only by a message it draws."""

    def __init__(self, client, t):
        self.client, self.t = client, t
        j = self._get()
        self.shown = [m["id"] for m in j["messages"]]
        self.after = j["messages"][-1]["cursor"] if j["messages"] else ""

    def _get(self, **how):
        r = self.client.get("/talk/helper/messages", params={**({"t": self.t} if self.t else {}), **how})
        assert r.status_code == 200, r.text
        return r.json()

    def ask(self):
        j = self._get(after=self.after)
        new = [m["id"] for m in j["messages"] if m["id"] not in self.shown]
        self.shown += new
        for m in j["messages"]:
            self.after = m["cursor"]
        return new, j

    def catch_up(self):
        """Asks until an answer brings nothing. What was drawn; `told` holds the version each answer named."""
        got, self.told = [], []
        for _ in range(20):
            new, j = self.ask()
            got += new
            self.told.append(j["version"])
            if not j["messages"]:
                return got
        raise AssertionError("the old page never came to the end")


class Room:
    """A thread with the helper (a new one of its own, or with `first` the helper's first thread, where its requests
    stand), and the ways a test writes into it."""

    def __init__(self, client, console, first=False):
        self.client, self.console = client, console
        self.t = "" if first else client.post("/talk/helper/new").headers["location"].rsplit("=", 1)[1]
        self.name = "agent/helper" + (f"/{self.t}" if self.t else "")

    def say(self, text, n=1):
        """`n` messages written in one transaction (one instant). Their ids."""
        with self.console.S.pool.connection() as c:
            return [str(store.say(c, self.console.S.owner, "helper", self.name, f"{text} {i}")["id"]) for i in range(n)]

    def each(self, n, text="Said"):
        """`n` messages, each in a transaction of its own. Their ids, in the order written."""
        return [self.say(f"{text} {i}")[0] for i in range(n)]

    def begin(self, text):
        """A message written by a transaction that stays open: (the connection, the message's id)."""
        conn = self.console.S.pool.getconn()
        return conn, str(store.say(conn, self.console.S.owner, "helper", self.name, text)["id"])

    def end(self, conn, keep=True):
        (conn.commit if keep else conn.rollback)()
        self.console.S.pool.putconn(conn)

    def later(self, mid, seconds):
        """Sets a message's time on by so many seconds, as the database's administrator: the message is then one that
        was written that long after another whose transaction is still open, without the test waiting that long."""
        by = f"interval '{int(seconds)} seconds'"
        store.admin_psql(
            f"set session_replication_role = replica; select sutradhar.ensure_month_partition('messages', now() + {by}); "
            f"update sutradhar.messages set recorded_at = recorded_at + {by} where id = '{uuid.UUID(mid)}'; "
            f"update sutradhar.message_index set recorded_at = recorded_at + {by} where id = '{uuid.UUID(mid)}';",
            os.environ["NG_NEXT_SUTRADHAR_DB"])

    def places(self):
        """The thread's messages by place, as a reader finds them: (place, id)."""
        with self.console.S.pool.connection() as c:
            c.execute("select place_thread(%s)", (self.name,))
            return [(r["pos"], str(r["id"])) for r in c.execute("select pos, id from message_index where thread = %s order by pos", (self.name,))]

    def page(self):
        return Page(self.client, self.t)


@pytest.fixture()
def room(site):  # noqa: F811
    client, console, _, _ = site
    owner_signs_in(site)
    return Room(client, console)


@pytest.fixture()
def desk(site):  # noqa: F811
    """The helper's first thread, a request of the helper for his yes standing there, and a way to write a step's
    report under that request: (the room, the request's id, report(text) -> the report's message id)."""
    client, console, remote, _ = site
    owner_signs_in(site)
    helper = Via(client, remote["helper"])
    with console.S.pool.connection() as c:
        c.execute("update approvals set state = 'withdrawn', decided_at = now() where state = 'pending'")
    typ, summary, detail = classify("Bash", {"command": f"rm -rf folder-{uuid.uuid4().hex[:8]}/"})
    aid = helper.call("POST", "/api/gate/check", {"type": typ, "summary": summary, "detail": detail,
                                                 "fingerprint": fingerprint(typ, detail)})["approval"]
    room = Room(client, console, first=True)

    def report(text):
        job = uuid.uuid4()
        with console.S.pool.connection() as c:              # the step that carried the request out, ended
            store.enqueue_job(c, "console", "call", agent="helper", payload={"approval": aid, "thread": room.name}, job_id=job)
            c.execute("update jobs set state = 'done', finished_at = now() where id = %s", (job,))
        return helper.message("owner", room.name, text, message_id=uuid.uuid5(job, "reply"))["id"]

    return room, aid, report


# ---------------------------------------------------------------- everything, the oldest first

@pytest.mark.parametrize("n", [0, 1, 59, 60, 61, 121])
def test_a_page_that_slept_is_given_everything_said_meanwhile(room, n):
    """The review of 1.3.4, A1: the page asked for what is newer than its place and was given the newest 60 of that.
    With 61 said meanwhile the oldest was never drawn, and no later question brought it."""
    page = room.page()                              # opened on an empty thread: it has a place all the same
    said = room.each(n)
    assert page.catch_up() == said                  # all of it, the oldest first, nothing twice
    assert page.asks <= n // 60 + 2
    assert page.catch_up() == []
    more = room.each(2)
    assert page.catch_up() == more


def test_a_page_opened_on_a_long_thread_shows_the_newest_and_goes_on_from_there(room):
    said = room.each(70)
    page = room.page()
    assert page.shown == said[-60:]
    more = room.each(3)
    assert page.catch_up() == more and page.catch_up() == []


def test_messages_written_in_one_transaction_keep_the_order_they_were_written_in(room):
    page = room.page()
    said = [i for k in range(13) for i in room.say(f"Group {k}", 7)]         # 91, seven in each transaction: one instant
    assert page.catch_up() == said                  # by the order of writing, not by their ids
    assert page.catch_up() == []
    assert room.page().shown == said[-60:]


def test_a_backlog_of_thousands_is_read_a_page_at_a_time(room):
    page = room.page()
    said = [i for k in range(15) for i in room.say(f"Batch {k}", 100)] + room.each(1)
    assert page.catch_up() == said
    assert page.asks == 26                          # 25 full answers and the last one
    assert page.catch_up() == []


# ---------------------------------------------------------------- however late the writer ended

@pytest.mark.parametrize("late", [0, 1, 29, 31, 60, 300])
def test_a_message_whose_writer_ends_late_is_not_left_out(room, late):
    """A message is stamped when it is written and can be seen only when its transaction ends. One written before the
    last message a page has drawn, and ended after, has an older time than the page's place: a place that is a time
    never comes back to it, and a look some seconds behind the place finds it only if it was not later than that."""
    first = room.each(2)
    page = room.page()
    assert page.shown == first
    writer, slow = room.begin("Written first, ended last.")
    quick = room.each(1, "Written after it, ended at once.")
    room.later(quick[0], late)                      # ... so many seconds after the slow one was written
    assert page.catch_up() == quick                 # the page reads past the slow one, which it cannot see yet
    assert page.catch_up() == []                    # and asks again while its writer is still open
    room.end(writer)
    assert page.catch_up() == [slow]                # however late it ended: given, and once
    assert page.catch_up() == []
    last = room.each(1)
    assert page.catch_up() == last
    # One order: a page loaded now shows them as the open page drew them, not by their times (the slow one's is the
    # older), and so does a third.
    assert page.shown == first + quick + [slow] + last
    assert room.page().shown == page.shown and room.page().shown == page.shown


def test_a_page_loaded_while_a_writer_is_open_is_given_its_message_when_it_ends(room):
    writer, slow = room.begin("Written before the page was loaded.")
    quick = room.each(1)
    room.later(quick[0], 120)
    page = room.page()
    assert page.shown == quick
    room.end(writer)
    assert page.catch_up() == [slow] and page.catch_up() == []
    assert room.page().shown == quick + [slow]


def test_a_writer_that_gives_up_leaves_nothing_and_no_gap(room):
    page = room.page()
    writer, _gone = room.begin("Never said after all.")
    one = room.each(1)
    assert page.catch_up() == one
    room.end(writer, keep=False)
    two = room.each(1)
    assert page.catch_up() == two and page.catch_up() == []
    assert [p for p, _ in room.places()] == [1, 2]


def test_someone_who_reads_the_database_for_a_long_time_holds_nothing_back(room):
    """A dump reads for minutes in one transaction. It writes nothing and must not delay what a page is given."""
    page = room.page()
    dump = room.console.S.pool.getconn()
    try:
        dump.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        dump.execute("select count(*) from messages").fetchone()
        said = room.each(3)
        assert page.catch_up() == said
        writer, slow = room.begin("While the dump runs.")
        more = room.each(1)
        assert page.catch_up() == more
        room.end(writer)
        assert page.catch_up() == [slow] and page.catch_up() == []
    finally:
        dump.rollback()
        dump.isolation_level = None
        room.console.S.pool.putconn(dump)


def test_places_are_given_by_the_next_reader_in_the_order_of_writing(room):
    """A message has no place until the thread is next read. Then every message that has ended gets one, in the order
    of writing; one that ends after that read stands after them, though it was written before."""
    console = room.console
    writer, slow = room.begin("Written first.")
    quick = room.say("Written second, in one transaction", 3)
    with console.S.pool.connection() as c:
        assert [r["pos"] for r in c.execute("select pos from message_index where thread = %s", (room.name,))] == [None] * 3
    assert room.places() == [(1, quick[0]), (2, quick[1]), (3, quick[2])]
    late = room.each(2)
    room.end(writer)
    assert room.places() == [(1, quick[0]), (2, quick[1]), (3, quick[2]), (4, slow), (5, late[0]), (6, late[1])]


# ---------------------------------------------------------------- the lock that gives the places

def test_two_who_write_to_the_same_threads_in_opposite_order_both_end(site):  # noqa: F811
    """No lock on a ticket in this one: nothing but the places' own locks stands between the two."""
    client, console, _, _ = site
    owner_signs_in(site)
    a, b = Room(client, console), Room(client, console)
    failed, start = [], threading.Barrier(2)

    def one(first, second):
        try:
            for i in range(60):
                with console.S.pool.connection() as c:
                    c.execute("set local lock_timeout = '20s'")
                    store.say(c, console.S.owner, "helper", first.name, f"One {i}")
                    store.say(c, console.S.owner, "helper", second.name, f"Two {i}")
                    start.wait(10)                  # both are written: the two end together
        except Exception as e:                      # noqa: BLE001
            failed.append(repr(e))
            start.abort()

    both = [threading.Thread(target=one, args=(a, b)), threading.Thread(target=one, args=(b, a))]
    for t in both:
        t.start()
    for t in both:
        t.join(120)
    assert failed == [] and not any(t.is_alive() for t in both)
    assert [p for p, _ in a.places()] == list(range(1, 121)) and [p for p, _ in b.places()] == list(range(1, 121))


def test_a_writer_that_holds_a_ticket_does_not_hold_a_place(room):
    """One writer holds the lock on a ticket and has written to the thread; its transaction stays open. Another that has
    written to the same thread ends at once: no place is locked before a transaction ends. The first then takes the
    ticket lock the second held, and ends."""
    console = room.console
    slow = console.S.pool.getconn()
    try:
        console.lock_ticket(slow, "T-0001")
        first = str(store.say(slow, console.S.owner, "helper", room.name, "From the one that holds the first ticket.")["id"])
        with console.S.pool.connection() as c:
            c.execute("set local lock_timeout = '3s'")
            console.lock_ticket(c, "T-0002")
            quick = str(store.say(c, console.S.owner, "helper", room.name, "From the one that ends at once.")["id"])
        slow.execute("set local lock_timeout = '3s'")
        console.lock_ticket(slow, "T-0002")         # free again: the other has ended
        slow.commit()
    finally:
        slow.rollback()
        console.S.pool.putconn(slow)
    assert room.places() == [(1, first), (2, quick)]            # nobody read in between: the order of writing


@pytest.mark.parametrize("how", ["a statement", "a DO block", "a function"])
@pytest.mark.parametrize("when", ["before writing", "after writing"])
def test_a_writer_cannot_come_to_hold_a_place_by_making_constraints_immediate(room, how, when):
    """The second reading: a place given by a trigger put off to the writer's commit could be had early by SET
    CONSTRAINTS, from a statement, a DO block or a function, and its lock then held while the writer asked for the lock
    on a ticket that a second writer held, who waited for the place: a ring. A writer gives no places now and takes no
    lock for them, so there is nothing to have early. Here the first writer does that and stays open holding one
    ticket; a second holds another ticket, writes to the same thread and ends at once; the first then takes the
    second's ticket and ends. No waiting, and the places have no gap."""
    console = room.console
    early = {"a statement": "set constraints all immediate",
             "a DO block": "do $$ begin set constraints all immediate; end $$",
             "a function": "select pg_temp.early()"}[how]
    slow = console.S.pool.getconn()
    try:
        slow.execute("create function pg_temp.early() returns void language plpgsql as $$ begin set constraints all immediate; end $$")
        slow.commit()
        slow.execute("set local lock_timeout = '3s'")
        console.lock_ticket(slow, "T-0001")
        if when == "before writing":
            slow.execute(early)
        first = str(store.say(slow, console.S.owner, "helper", room.name, "From the writer that stays open.")["id"])
        if when == "after writing":
            slow.execute(early)
        with console.S.pool.connection() as c:
            c.execute("set local lock_timeout = '3s'")
            console.lock_ticket(c, "T-0002")
            second = str(store.say(c, console.S.owner, "helper", room.name, "From the writer that ends at once.")["id"])
        assert room.places() == [(1, second)]       # a reader meanwhile: the open writer's message has no place yet
        console.lock_ticket(slow, "T-0002")         # free again: the other has ended
        slow.commit()
    finally:
        slow.rollback()
        slow.execute("drop function if exists pg_temp.early()")
        slow.commit()
        console.S.pool.putconn(slow)
    assert room.places() == [(1, second), (2, first)]


def test_a_reader_that_has_written_gives_no_places_and_holds_no_lock(room):
    """Places are given under a lock on the thread, by a transaction that only reads. One that has written something
    is not given that lock: it would hold it while it goes on."""
    console = room.console
    said = room.each(2)
    busy = console.S.pool.getconn()
    try:
        store.say(busy, console.S.owner, "helper", "agent/helper", "This transaction has written.")
        busy.execute("select place_thread(%s)", (room.name,))      # asked to give places: it does not
        with console.S.pool.connection() as c:
            c.execute("set local lock_timeout = '3s'")
            c.execute("select place_thread(%s)", (room.name,))     # another reader is not kept waiting
            assert [r["pos"] for r in c.execute("select pos from message_index where thread = %s order by pos", (room.name,))] == [1, 2]
    finally:
        busy.rollback()
        console.S.pool.putconn(busy)
    assert [i for _, i in room.places()] == said


def test_a_writer_held_across_the_change_to_places_still_gets_one(tmp_path, monkeypatch):
    """The function that writes a message was changed by the migration that brought places. A call of it that had
    begun before, and waited inside it, goes on with its old body afterwards and writes its index row without the
    thread. Here an old call really is held across the migration: by the lock on its message's id, which the function
    takes before it touches the index."""
    tag = uuid.uuid4().hex[:8]
    db = f"sutradhar_test_{tag}"
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_KEYS", str(tmp_path / "keys"))
    before = tmp_path / "before"
    before.mkdir()
    for f in sorted(store.MIGRATIONS.glob("*.sql")):
        if int(f.name[:4]) < 35:
            shutil.copy(f, before / f.name)
    store.init_db(db)
    try:
        monkeypatch.setattr(store, "MIGRATIONS", before)
        store.migrate(db)
        monkeypatch.undo()
        monkeypatch.setenv("NG_NEXT_SUTRADHAR_KEYS", str(tmp_path / "keys"))
        w = signing.create_writer(f"old-{tag}", with_login=False)
        store.register_writer(db, w.name, w.key_id, w.public_bytes, "agent")
        mid = uuid.uuid4()
        body = signing.make_message(w.name, "owner", "agent/old", "Said by a call that began before places.", "", mid)
        psql = shlex.split(os.environ.get("NG_NEXT_SUTRADHAR_ADMIN_PSQL", "sudo -n -u postgres psql")) + ["-X", "-q", "-v", "ON_ERROR_STOP=1", "-d", db]
        run = lambda sql: subprocess.Popen(psql + ["-c", sql], cwd="/", stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        holder = run(f"begin; select pg_advisory_xact_lock(hashtextextended('{mid}', 1)); select pg_sleep(12); commit;")
        call = run(f"select id from sutradhar.post_message($b${body}$b$, decode('{w.sign(body).hex()}', 'hex'), '{w.key_id}')")
        waiting = ("select count(*) from pg_stat_activity where datname = current_database() and wait_event_type = 'Lock' "
                   "and wait_event = 'advisory' and state = 'active' and query like 'select id from sutradhar.post_message(%'")
        for _ in range(100):                        # the database itself says the old call is inside, waiting on that lock
            if store.admin_psql(waiting, db, tuples=True).strip() == "1":
                break
            time.sleep(0.1)
        assert store.admin_psql(waiting, db, tuples=True).strip() == "1"
        old_body = store.admin_psql("select prosrc from pg_proc where proname = 'post_message'", db, tuples=True)
        assert "insert into message_index (id, recorded_at) values" in old_body         # the body it runs names no thread
        applied = store.migrate(db)                 # the migration goes through meanwhile, and has ended
        assert applied and applied[0].startswith("0035")
        assert store.admin_psql(waiting, db, tuples=True).strip() == "1" and holder.poll() is None and call.poll() is None
        assert call.wait(30) == 0, call.stderr.read()       # released only now: the old body writes its index row
        holder.wait(30)
        row = store.admin_psql(f"select sutradhar.place_thread('agent/old'); select thread, pos from sutradhar.message_index where id = '{mid}'", db, tuples=True).strip()
        assert row == "agent/old|1"
    finally:
        store.admin_psql(f'drop database "{db}" with (force)', "postgres")


# ---------------------------------------------------------------- what is folded under a card

def test_what_is_folded_under_a_card_moves_the_place_too(desk):
    """The place was the last message drawn. An answer whose messages are all folded under a card draws none, so the
    page asked from the same place again, was given the same newest 60, and never came to the one before them."""
    room, aid, report = desk
    page = room.page()
    seen = room.each(1, "To be read.")
    for i in range(60):
        report(f"Step {i} is done.")
    assert page.catch_up() == seen
    assert page.asks <= 3 and "Step 59 is done." in page.cards[aid]
    more = room.each(1)
    assert page.catch_up() == more


def test_a_report_is_put_on_its_card_only_when_the_page_has_read_it(desk):
    """61 arrive between two questions and the last is a step's report. The first answer holds the first 60: the card
    in it must not show a report that stands beyond the page's end."""
    room, aid, report = desk
    page = room.page()
    said = room.each(60)
    report("The step ended: nothing was deleted.")
    new, more = page.ask()
    assert new == said and more is True
    assert "nothing was deleted" not in page.cards[aid]
    new, more = page.ask()
    assert new == [] and more is False
    assert "nothing was deleted" in page.cards[aid]


def test_a_tab_from_before_places_reads_everything_without_loading_itself_again(desk):
    """The second and third readings. A tab that was open when the console changed runs the old script, and with words
    in its box it never loads itself again. Its script hands back whatever the last message it drew carried as its
    place: the console gives each message its place there, so from its second question the old tab reads by place.
    Here: 61 unseen, a message that ended late, a page of nothing but folded reports, and a report beyond a page's
    end. It is told no version while it still has something to draw."""
    room, aid, report = desk
    room.each(1)
    old = OldPage(room.client, room.t)              # its place is a time: the last message it drew
    writer, slow = room.begin("Written before the change, ended after the old tab asked again.")
    said = room.each(61)
    assert old.catch_up() == said                   # all 61, the oldest first
    assert old.told[-1] != "" and set(old.told[:-1]) == {""}           # no word of a new version until all is drawn
    room.end(writer)
    assert old.catch_up() == [slow]                 # however late, and though its time is before everything it drew since
    for i in range(60):
        report(f"Old step {i} is done.")
    more = room.each(60)
    report("The last step ended: nothing was deleted.")
    new, j = old.ask()
    assert new == more and "nothing was deleted" not in [a["html"] for a in j["approvals"] if a["id"] == aid][0]
    new, j = old.ask()
    assert new == [] and "nothing was deleted" in [a["html"] for a in j["approvals"] if a["id"] == aid][0]
    assert j["version"] == room.client.get("/talk/helper/messages").json()["version"]      # all drawn: now it may load itself again
    assert room.client.get("/talk/helper/messages", params={"after": "yesterday"}).status_code == 400


def test_a_tab_from_before_places_gets_what_ended_late_just_before_the_change(room):
    """Its first question after the change carries a time. A message written before the last one it drew and ended
    after its last question has an older time: the tab is read from some places before the message it names, and
    drops what it shows already."""
    first = room.each(3)
    writer, slow = room.begin("Written before, ended after.")
    quick = room.each(1)
    old = OldPage(room.client, room.t)
    assert old.shown == first + quick
    room.end(writer)
    assert old.catch_up() == [slow] and old.catch_up() == []


def test_a_tab_from_before_places_opened_on_an_empty_thread_reads_from_the_start(room):
    old = OldPage(room.client, room.t)
    said = room.each(130)
    assert old.catch_up() == said


# ---------------------------------------------------------------- places the console gave

def test_a_place_the_console_never_gave_is_refused(room):
    client, console = room.client, room.console
    other = Room(client, console)
    room.each(10)
    page = room.page()
    ask = lambda t, cursor: client.get("/talk/helper/messages", params={"t": t, "cursor": cursor})
    assert ask(room.t, page.place).status_code == 200
    what, mark = page.place.split(".")
    made_up = console._b64(b"p 100 " + console._unb64(what).split(b" ")[2]) + "." + mark     # place 100 in a thread of 10
    for bad in ("not a place", what, made_up, page.place + "x", console._b64(b"p 1 -") + "." + mark):
        assert ask(room.t, bad).status_code == 400, bad
    assert ask(other.t, page.place).status_code == 400                        # a place of another thread


def test_a_place_of_another_history_is_answered_with_a_reset_and_nothing_else(room):
    """After a restore the thread is in an earlier state and goes on from there: the place a reader holds may not be
    there any more, or another message may stand at it. What the reader shows may be of the history that is gone, so
    it is not given anything to append: it is told to start again, and draws the thread from its first view."""
    client, console = room.client, room.console
    room.each(10)
    for lost in (console.place_text(room.name, 100, uuid.uuid4()),             # beyond the thread's end
                 console.place_text(room.name, 5, uuid.uuid4())):              # another message stood at that place
        j = client.get("/talk/helper/messages", params={"t": room.t, "cursor": lost}).json()
        assert j["reset"] is True and j["messages"] == [] and j["has_more"] is False and j["next_cursor"] == ""
    assert client.get("/talk/helper/messages", params={"t": room.t, "cursor": room.page().place}).json()["reset"] is False


def test_a_threads_title_and_the_last_word_with_an_agent_go_by_place(room):
    """He writes A first and B second; B's transaction ends first. The thread opens with B, so its title is from B;
    and when A has ended it stands last, so the last word with the agent is A. Both were chosen by time."""
    console = room.console
    writer, a = room.begin("Alpha was written first and ended last.")
    b = room.each(1, "Beta was written second and ended first.")
    page = room.page()
    assert page.shown == b
    room.end(writer)
    assert page.catch_up() == [a] and room.page().shown == b + [a]
    title = room.client.get("/talk/helper/messages", params={"t": room.t, "cursor": page.place}).json()["title"]
    assert title.startswith("Beta was written second")
    with console.S.pool.connection() as c:
        last = console.last_words(c)["agent/helper"]
    assert (last["thread"], last["body"]) == (room.name, "Alpha was written first and ended last.")


def test_the_same_read_for_another_reader_of_the_thread(room):
    """What the phone's app is built on: the rows, the place to ask from next, whether more wait."""
    console = room.console
    console.placed(room.name)                   # a reader gives the places first, by itself
    with console.S.pool.connection() as c:
        rows, place, more = console.thread_read(c, room.name)
        assert (rows, more) == ([], False) and console.thread_read(c, room.name, place) == ([], place, False)
    said = room.each(5)
    console.placed(room.name)                   # a reader gives the places first, by itself
    with console.S.pool.connection() as c:
        rows, mid, more = console.thread_read(c, room.name, place, limit=3)
        assert [str(r["id"]) for r in rows] == said[:3] and more is True
    console.placed(room.name)                   # a reader gives the places first, by itself
    with console.S.pool.connection() as c:              # a reader that comes back with nothing but its place
        rows, end, more = console.thread_read(c, room.name, str(mid), limit=3)
        assert [str(r["id"]) for r in rows] == said[3:] and more is False
        assert [str(r["id"]) for r in console.thread_read(c, room.name, limit=2)[0]] == said[-2:]
        assert console.thread_read(c, room.name, limit=2)[1] == end
        assert re.fullmatch(r"[A-Za-z0-9_.-]+", end)
        writer, slow = room.begin("Not ended yet.")
        assert console.thread_read(c, room.name, end) == ([], end, False)      # an open writer's message is not read, and holds nothing up
        room.end(writer, keep=False)
        with pytest.raises(ValueError):
            console.thread_read(c, room.name, "x")
        with pytest.raises(console.PlaceLost):
            console.thread_read(c, room.name, console.place_text(room.name, 99, uuid.uuid4()))


# ---------------------------------------------------------------- the last bounded round

def test_a_message_that_ends_between_the_placing_and_the_read_is_not_in_the_first_view(room, monkeypatch):
    """A message ends its transaction after the places were given and before the newest are read. It has no place: it
    stood first among the newest, and in an empty thread the page came with a place its next question was refused
    for. What has no place is not read; the next question places and brings it."""
    console = room.console
    first = room.each(2)
    real, late = console.placed, []

    def then_one_more(*args):
        real(*args)
        late.extend(room.each(1, "Ended just after the places were given."))

    monkeypatch.setattr(console, "placed", then_one_more)
    page = room.page()
    monkeypatch.setattr(console, "placed", real)
    assert page.shown == first
    assert page.catch_up() == late[:1]              # its place was taken, and it comes with the next question
    empty = Room(room.client, console)
    monkeypatch.setattr(console, "placed", lambda *a: (real(*a), late.extend(empty.each(1))))
    page = empty.page()
    monkeypatch.setattr(console, "placed", real)
    assert page.shown == [] and page.catch_up() == late[-1:]


def test_a_reader_stuck_after_placing_does_not_keep_another_from_reading(room, monkeypatch):
    """The places are given under a lock on the thread. A reader held that lock through everything else its page
    needs; stuck there, it kept every other reader of the thread waiting, each on a connection of its own. The places
    are given in a transaction that ends at once."""
    console = room.console
    room.each(1)
    page = room.page()
    stuck, go, real = threading.Event(), threading.Event(), console.waiting_jobs

    def held(*args, **kw):
        if not stuck.is_set():
            stuck.set()
            assert go.wait(30)
        return real(*args, **kw)

    monkeypatch.setattr(console, "waiting_jobs", held)
    said = room.each(1, "Said while one reader is stuck.")
    first = threading.Thread(target=lambda: room.client.get("/talk/helper/messages", params={"t": room.t, "cursor": page.place}))
    first.start()
    assert stuck.wait(10)                           # it has given the places and is stuck in the rest of its page
    more = room.each(1, "And one more, for the second reader to place.")
    got = []
    second = threading.Thread(target=lambda: got.extend(page.catch_up()))
    second.start()
    second.join(8)
    try:
        assert not second.is_alive() and got == said + more
    finally:
        go.set()
        first.join(20), second.join(20)


def test_a_tab_from_before_places_is_read_from_the_message_it_drew_last(room):
    """The tab last drew one message. Another reader places 61 newer ones; then a transaction that began before all of
    them ends, and its message gets the last place with the oldest time. The tab was read from 60 places before the
    last place whose time is not after its own, which was that late one: the first two of the 61 were skipped."""
    writer, slow = room.begin("Written before everything, ended after the 61.")
    first = room.each(1)
    old = OldPage(room.client, room.t)
    assert old.shown == first
    said = room.each(61)
    assert room.page().shown == said[-60:]          # another reader gives them their places
    room.end(writer)
    room.page()                                     # and the late one its place, the last
    assert old.catch_up() == said + [slow]


def test_a_threads_title_is_chosen_from_what_the_page_shows(room, monkeypatch):
    """The title is how his first message in the thread begins. It was chosen before the places were given: with one
    message in sight and an earlier-written one ending in between, the page was titled from the second and showed the
    first above it."""
    console = room.console
    writer, a = room.begin("Alpha was written first.")
    b = room.each(1, "Beta was written second.")
    real = console.thread_read

    def a_ends_first(*args, **kw):
        if writer.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
            room.end(writer)
        return real(*args, **kw)

    monkeypatch.setattr(console, "thread_read", a_ends_first)
    r = room.client.get("/talk/helper", params={"t": room.t})
    shown = re.findall(r'<li class="[^"]*" data-id="([0-9a-f-]{36})"', r.text)
    title = re.search(r'id="ttitle"[^>]*>([^<]*)<', r.text).group(1)
    assert (shown == b and title.startswith("Beta")) or (shown == [a] + b and title.startswith("Alpha"))


def test_a_message_he_has_not_been_given_does_not_decide_what_his_short_reply_answers(site):  # noqa: F811
    """One thing waits on him from the agent, and the agent has asked him something else in the thread: his "Yes" is
    the answer to that question, not to the ticket. A statement of the agent's that ended late, and that no reader
    has been given yet, stood as the last thing said: the question was no longer the last, and his "Yes" was recorded
    as his answer on the ticket."""
    client, console, remote, _ = site
    owner_signs_in(site)
    helper = Via(client, remote["helper"])
    with console.S.pool.connection() as c:
        for t in console.pending_for(c, "helper"):
            console.owner_decision(c, t["id"], "drop", "cleared for the test")
        c.execute("update jobs set state = 'cancelled' where state in ('queued', 'claimed')")
    tid = helper.call("GET", "/api/next-ticket-id")["id"]
    helper.event(tid, "ticket.created", {"fields": {
        "id": tid, "title": "Pay the printer", "status": "waiting-owner", "lane": "general", "asked": "2026-12-04", "source": "test",
        "ask": "Pay the printer", "done_means": "It is paid", "next_step": "Yes or no: pay the printer", "waiting_on": "owner", "due": "", "evidence": []}})
    helper.message("owner", "agent/helper", "Shall I also look at the router while I am there" + chr(63))
    seen = Page(client, "").place                   # his page reads the thread: the question is in sight
    helper.message("owner", "agent/helper", "The backup of last night is complete.")       # ended late: his page has not been given it
    Page(client, "")                                # (another reader has, meanwhile: it has a place, and still he has not seen it)
    r = client.post("/talk/helper", data={"text": "Yes", "seen": seen}, headers={"x-requested-with": "fetch"})
    assert r.status_code == 200 and "asked" not in r.json()
    with console.S.pool.connection() as c:
        assert c.execute("select status from tickets where id = %s", (tid,)).fetchone()["status"] == "waiting-owner"
        job = c.execute("select payload from jobs where id = %s", (r.json()["id"],)).fetchone()
    assert job and "bound" not in job["payload"]


# ---------------------------------------------------------------- the place handed back with a send, and the title

@pytest.mark.parametrize("lost", ["another message stands there", "beyond the thread's end"])
def test_a_short_reply_from_a_page_that_shows_a_history_that_is_gone_is_not_sent(site, lost):  # noqa: F811
    """The page hands back the place it had read to, and his short reply is matched against what stood up to there.
    After a restore the page can still show a question that is not in the thread any more, and the place it names
    holds another message, or none: the reply was matched against the new history, where no question stood, and his
    "Yes" was recorded as his answer on a ticket that had nothing to do with what he saw. The place is checked as a
    poll's is; when the thread no longer holds it nothing is sent or bound, and he is told to look again."""
    client, console, remote, _ = site
    owner_signs_in(site)
    helper = Via(client, remote["helper"])
    with console.S.pool.connection() as c:
        for t in console.pending_for(c, "helper"):
            console.owner_decision(c, t["id"], "drop", "cleared for the test")
        c.execute("update jobs set state = 'cancelled' where state in ('queued', 'claimed')")
    tid = helper.call("GET", "/api/next-ticket-id")["id"]
    helper.event(tid, "ticket.created", {"fields": {
        "id": tid, "title": "Pay the printer", "status": "waiting-owner", "lane": "general", "asked": "2026-12-04", "source": "test",
        "ask": "Pay the printer", "done_means": "It is paid", "next_step": "Yes or no: pay the printer", "waiting_on": "owner", "due": "", "evidence": []}})
    helper.message("owner", "agent/helper", "The backup of last night is complete.")       # the history there is now
    good = Page(client, "").place
    with console.S.pool.connection() as c:
        last = c.execute("select max(pos) as pos from message_index where thread = 'agent/helper'").fetchone()["pos"]
        before = c.execute("select count(*) as n from messages where thread = 'agent/helper'").fetchone()["n"]
    # what his page shows is of the history that is gone: its place names a message that is not the one standing there
    seen = console.place_text("agent/helper", last if lost.startswith("another") else last + 40, uuid.uuid4())
    r = client.post("/talk/helper", data={"text": "Yes", "seen": seen}, headers={"x-requested-with": "fetch"})
    assert r.status_code == 409 and "look at the thread again" in r.json()["detail"]
    with console.S.pool.connection() as c:
        assert c.execute("select status from tickets where id = %s", (tid,)).fetchone()["status"] == "waiting-owner"
        assert c.execute("select count(*) as n from messages where thread = 'agent/helper'").fetchone()["n"] == before
        assert c.execute("select count(*) as n from jobs where state = 'queued' and kind = 'talk'").fetchone()["n"] == 0
    # the place of the history that is there is taken as before: one thing waits and nothing else was asked
    r = client.post("/talk/helper", data={"text": "Yes", "seen": good}, headers={"x-requested-with": "fetch"})
    assert r.status_code == 200
    with console.S.pool.connection() as c:
        assert c.execute("select payload from jobs where id = %s", (r.json()["id"],)).fetchone()["payload"]["bound"][0]["id"] == tid


def test_an_open_thread_is_not_titled_from_a_message_its_page_does_not_show_yet(room, monkeypatch):
    """The places are given first, then the thread's title is chosen: how his first message in it begins. His first
    message ended between the two: it has no place, the page shows an empty thread, and the title was taken from it
    all the same. The open thread's title is of messages that have a place."""
    console = room.console
    real, said = console.agent_threads, []

    def his_first_message_ends_now(*args, **kw):
        if not said:
            said.extend(room.each(1, "Alpha is his first message here."))
        return real(*args, **kw)

    monkeypatch.setattr(console, "agent_threads", his_first_message_ends_now)
    r = room.client.get("/talk/helper", params={"t": room.t})
    assert said and re.findall(r'<li class="[^"]*" data-id="([0-9a-f-]{36})"', r.text) == []
    assert "Alpha is his first" not in re.search(r'id="ttitle"[^>]*>([^<]*)<', r.text).group(1)
    page = room.page()                                # the next reader gives it its place: it is shown, and titles the thread
    assert page.shown == said
    assert room.client.get("/talk/helper/messages", params={"t": room.t, "cursor": page.place}).json()["title"].startswith("Alpha is his first")
