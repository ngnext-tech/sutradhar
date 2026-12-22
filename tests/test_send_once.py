# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A send is made once, and wholly (docs/THREADS.md): a message of the owner to an agent, what the console answers, the
tickets it is bound to and the work it starts are one act. The same send arriving again is the same act; a send that
fails leaves nothing behind; and what the sender's session may not do, its words do not do either.

Against a real PostgreSQL and through the console's own addresses."""
import inspect
import os
import re
import threading
import time
import uuid

import pytest
from fastapi import HTTPException

from sutradhar_agent import intake
from sutradhar_agent.gate import classify, fingerprint
from sutradhar_db import store
from test_console import Via, _clear_jobs, owner_signs_in, site  # noqa: F401

FETCH = {"x-requested-with": "fetch"}
TALK = frozenset({"converse"})


class Desk:
    def __init__(self, site):  # noqa: F811
        self.client, self.console, remote, _ = site
        self.helper = Via(self.client, remote["helper"])

    def new(self):
        """A thread of its own: (its short name, its full name)."""
        t = self.client.post("/talk/helper/new").headers["location"].rsplit("=", 1)[1]
        return t, f"agent/helper/{t}"

    def send(self, text, t="", intent="", fetch=True):
        return self.client.post("/talk/helper", params={"t": t} if t else {}, data={"text": text, **({"intent": intent} if intent else {})},
                                headers=FETCH if fetch else {})

    def said(self, thread="agent/helper"):
        with self.console.S.pool.connection() as c:
            c.execute("select place_thread(%s)", (thread,))        # as a reader does: what has ended gets its place
            return c.execute("select m.id::text as id, m.sender, m.body from message_index i join messages m on m.id = i.id "
                             "and m.recorded_at = i.recorded_at where i.thread = %s order by i.pos", (thread,)).fetchall()

    def shown(self, t=""):
        """The messages of a thread's page as it is given now, in the order they stand on it."""
        return re.findall(r'<li class="[^"]*" data-id="([0-9a-f-]{36})"', self.client.get("/talk/helper", params={"t": t} if t else {}).text)

    def jobs(self):
        with self.console.S.pool.connection() as c:
            return c.execute("select id::text as id, payload from jobs where kind = 'talk' and created_by = 'owner' and state = 'queued' "
                             "order by created_at").fetchall()

    def receipts(self, intent):
        with self.console.S.pool.connection() as c:
            return c.execute("select count(*) as n from owner_receipts where intent = %s", (intent,)).fetchone()["n"]

    def waiting(self, title):
        """A ticket the helper put in his hands."""
        tid = self.helper.call("GET", "/api/next-ticket-id")["id"]
        fields = {"id": tid, "title": title, "status": "waiting-owner", "lane": "general", "asked": "2026-12-04", "source": "test",
                  "ask": title, "done_means": "It is done", "next_step": "Yes or no: " + title, "waiting_on": "owner", "due": "", "evidence": []}
        self.helper.event(tid, "ticket.created", {"fields": fields})
        return tid

    def ticket(self, tid):
        with self.console.S.pool.connection() as c:
            return (c.execute("select status from tickets where id = %s", (tid,)).fetchone()["status"],
                    c.execute("select count(*) as n from events where ticket_id = %s", (tid,)).fetchone()["n"])

    def card(self, what):
        """A request of the helper for his yes, standing in its first thread. Its id."""
        typ, summary, detail = classify("Bash", {"command": f"rm -rf {what}/"})
        return self.helper.call("POST", "/api/gate/check", {"type": typ, "summary": summary, "detail": detail,
                                                           "fingerprint": fingerprint(typ, detail)})["approval"]

    def card_now(self, aid):
        with self.console.S.pool.connection() as c:
            a = c.execute("select state, confirmations from approvals where id = %s", (aid,)).fetchone()
        return a["state"], a["confirmations"]

    def inner(self, text, may, t=""):
        """The step under owner_says, called as owner_says calls it after his message is written: what becomes of the
        message, for a session that may do `may`."""
        console = self.console
        pr, thread, mid = console.profiles.all_profiles()["helper"], console.thread_named("helper", t), uuid.uuid4()
        with console.S.pool.connection() as c:
            store.say(c, console.S.owner, "helper", thread, text, message_id=mid)
            return console.message_disposed(c, pr, thread, t, mid, text, {}, may)


@pytest.fixture()
def desk(site):  # noqa: F811
    """Nothing queued, nothing waiting on him from the helper, no request standing."""
    owner_signs_in(site)
    _, console, _, _ = site
    _clear_jobs(console)
    with console.S.pool.connection() as c:
        for t in console.pending_for(c, "helper"):
            console.owner_decision(c, t["id"], "drop", "cleared for the test")
        c.execute("update approvals set state = 'withdrawn', decided_at = now() where state = 'pending'")
    return Desk(site)


# ---------------------------------------------------------------- once (the review of 1.3.4, A2)

def test_a_send_that_arrives_twice_is_one_message_and_one_piece_of_work(desk):
    """The page sent only the words. A send whose answer was lost and that was sent again was a second message with a
    second id, and the agent was started twice."""
    t, thread = desk.new()
    one = desk.send("Draft the summary of the week.", t, intent="send-0001-aaaa")
    two = desk.send("Draft the summary of the week.", t, intent="send-0001-aaaa")
    assert one.status_code == two.status_code == 200 and one.json() == two.json()
    assert [m["id"] for m in desk.said(thread)] == [one.json()["id"]]
    assert [j["id"] for j in desk.jobs()] == [one.json()["id"]]


def test_the_second_of_two_same_sends_waits_for_the_first_and_is_answered_with_it(desk, monkeypatch):
    """The first is held inside its transaction, after its receipt and its message are written and before it ends. The
    second must wait there, not go on beside it: it returns only when the first has ended, with what the first came to."""
    console = desk.console
    t, thread = desk.new()
    inside, go, got = threading.Event(), threading.Event(), {}
    real = console.store.say

    def held(c, w, *rest, **kw):
        out = real(c, w, *rest, **kw)
        if not inside.is_set():
            inside.set()
            assert go.wait(20)
        return out

    monkeypatch.setattr(console.store, "say", held)
    first = threading.Thread(target=lambda: got.update(a=desk.send("Check the figures once more.", t, intent="send-0002-bbbb")))
    first.start()
    assert inside.wait(10)
    second = threading.Thread(target=lambda: got.update(b=desk.send("Check the figures once more.", t, intent="send-0002-bbbb")))
    second.start()
    waits = ("select count(*) from pg_stat_activity where datname = current_database() and wait_event_type = 'Lock' "
             "and state = 'active' and query like 'insert into owner_receipts%'")
    for _ in range(100):                            # the database itself says so: a second insert of that receipt, waiting on the first
        if store.admin_psql(waits, os.environ["NG_NEXT_SUTRADHAR_DB"], tuples=True).strip() == "1":
            break
        time.sleep(0.05)
    assert store.admin_psql(waits, os.environ["NG_NEXT_SUTRADHAR_DB"], tuples=True).strip() == "1"
    assert second.is_alive() and got == {}          # the second waits at the receipt while the first is open
    go.set()
    first.join(20), second.join(20)
    assert got["a"].status_code == got["b"].status_code == 200 and got["a"].json() == got["b"].json()
    assert len(desk.said(thread)) == 1 and len(desk.jobs()) == 1


def test_the_same_words_said_twice_on_purpose_are_two(desk):
    t, thread = desk.new()
    a = desk.send("Again, please.", t, intent="send-0003-cccc").json()["id"]
    b = desk.send("Again, please.", t, intent="send-0003-dddd").json()["id"]
    c = desk.send("Again, please.", t).json()["id"]              # a page from before ids: as it always was
    d = desk.send("Again, please.", t).json()["id"]
    assert len({a, b, c, d}) == 4 and len(desk.said(thread)) == 4 and len(desk.jobs()) == 4


def test_an_id_is_of_one_send(desk):
    console = desk.console
    t, thread = desk.new()
    first = desk.send("Send the letter.", t, intent="send-0004-eeee")
    other = desk.send("Send the other letter.", t, intent="send-0004-eeee")
    assert first.status_code == 200 and other.status_code == 409 and "already used once" in other.json()["detail"]
    assert desk.send("Send the letter.", t, intent="no").status_code == 400
    assert len(desk.said(thread)) == 1 and len(desk.jobs()) == 1
    # the authority the send was made with is part of what the id stands for
    with console.S.pool.connection() as c:
        assert console.receipt_before(c, "talk.send", "send-0004-eeee", console.send_digest("helper", thread, "", "Send the letter.", console.OWNER_MAY)) == first.json() | {"asked": ""}
        with pytest.raises(HTTPException) as refused:
            console.receipt_before(c, "talk.send", "send-0004-eeee", console.send_digest("helper", thread, "", "Send the letter.", TALK))
    assert refused.value.status_code == 409 and "sign-in" in refused.value.detail


def test_a_send_made_is_made_whatever_changed_since(desk, monkeypatch):
    """The same send arriving again is answered from its receipt before anything is read that can change between the
    two: the tools on offer, the agents' files, what waits on him. A tool taken off the list since made the repeat a
    refusal, though the first had been done."""
    console = desk.console
    t, thread = desk.new()
    one = desk.send("With the tool that was on offer then.", t, intent="send-0008-iiii")

    def gone(*a, **k):
        raise HTTPException(400, "that tool is not on offer")

    monkeypatch.setattr(console, "tool_for", gone)
    monkeypatch.setattr(console.profiles, "all_profiles", lambda: {})
    two = desk.send("With the tool that was on offer then.", t, intent="send-0008-iiii")
    assert two.status_code == 200 and one.json() == two.json() and len(desk.said(thread)) == 1 and len(desk.jobs()) == 1


def test_the_form_without_script_says_what_became_of_a_send_and_offers_it_anew(desk):
    """The form carries the id of one send. The same form arriving again is two things it cannot tell apart: its
    answer was lost and the browser sent it again, or the browser brought the page back with its spent id (Back) and
    he sent the same words on purpose. Neither is done silently: nothing is sent twice by itself, and the page that
    comes back says it was sent, holds the words in its box and a new id, so one more press sends them anew."""
    console = desk.console
    t, thread = desk.new()
    first = desk.client.get("/talk/helper", params={"t": t})
    assert first.headers["cache-control"] == "no-store"
    intent = re.search(r'<input type="hidden" name="intent" value="([A-Za-z0-9-]{8,64})">', first.text).group(1)
    assert intent not in desk.client.get("/talk/helper", params={"t": t}).text
    one = desk.send("From a page without its script.", t, intent=intent, fetch=False)
    assert one.status_code == 303 and "again" not in one.headers["location"]
    two = desk.send("From a page without its script.", t, intent=intent, fetch=False)          # the same form again
    assert two.status_code == 200 and "was already sent, so it was not sent a second time" in two.text
    assert ">From a page without its script.</textarea>" in two.text
    fresh = re.search(r'<input type="hidden" name="intent" value="([A-Za-z0-9-]{8,64})">', two.text).group(1)
    assert fresh != intent and len(desk.said(thread)) == 1 and len(desk.jobs()) == 1
    three = desk.send("From a page without its script.", t, intent=fresh, fetch=False)        # one more press: a new message
    assert three.status_code == 303 and len(desk.said(thread)) == 2 and len(desk.jobs()) == 2
    # other words from a page whose id is spent: nothing is sent, and the page says so with his words in its box
    other = desk.send("Other words from the page the browser kept.", t, intent=intent, fetch=False)
    assert other.status_code == 409 and "was already used for other words" in other.text
    assert ">Other words from the page the browser kept.</textarea>" in other.text
    assert len(desk.said(thread)) == 2 and len(desk.jobs()) == 2


def test_the_form_without_script_is_told_the_real_reason_when_a_ticket_changed_under_his_answer(desk, monkeypatch):
    """He sends "yes" while the ticket it would answer is being closed. The answer is refused and nothing is recorded;
    the page said the send's id had been used and to send again, and a new "yes" could then have been taken as his
    answer to another ticket. It says what happened, with his word in the box."""
    console = desk.console
    a = desk.waiting("Pay the printer")
    before = len(desk.said())

    def changed(*args, **kw):
        raise HTTPException(409, "That ticket was changed while you were answering. Look at it again.")

    monkeypatch.setattr(console, "owner_decision", changed)
    r = desk.send("yes", intent="send-0011-llll", fetch=False)
    assert r.status_code == 409 and "That ticket was changed while you were answering" in r.text
    assert "already used" not in r.text and ">yes</textarea>" in r.text
    assert len(desk.said()) == before and desk.jobs() == [] and desk.ticket(a) == ("waiting-owner", 1) and desk.receipts("send-0011-llll") == 0


def test_a_send_again_from_the_form_is_answered_even_when_its_thread_cannot_be_shown(desk, monkeypatch):
    """A send was made, its answer lost, and the agent's file taken away. The form sent again was led to the thread's
    page, which needs the file, and ended on "not found" though the message had been sent."""
    console = desk.console
    t, thread = desk.new()
    assert desk.send("Sent before the agent's file went.", t, intent="send-0012-mmmm", fetch=False).status_code == 303
    monkeypatch.setattr(console.profiles, "all_profiles", lambda: {})
    again = desk.send("Sent before the agent's file went.", t, intent="send-0012-mmmm", fetch=False)
    assert again.status_code == 200 and "That message was already sent" in again.text
    assert len(desk.said(thread)) == 1


def test_a_send_again_after_what_waits_has_changed_is_still_the_first_one(desk):
    """His "yes" was his answer to the one thing waiting. The same send arriving again is not read against what waits
    now: it is answered with what the first came to."""
    a = desk.waiting("Post the reply to the publisher")
    before = len(desk.said())
    one = desk.send("yes", intent="send-0005-ffff")
    assert desk.ticket(a) == ("open", 2) and desk.jobs()[0]["payload"]["bound"][0]["id"] == a
    b = desk.waiting("Order the paper")
    two = desk.send("yes", intent="send-0005-ffff")
    assert one.json() == two.json()
    assert desk.ticket(a) == ("open", 2) and desk.ticket(b) == ("waiting-owner", 1)
    assert len(desk.said()) == before + 2 and len(desk.jobs()) == 1            # his word and "recorded as your answer", once


def test_a_question_back_sent_again_after_what_waits_has_changed_is_still_the_first_one(desk):
    """Two things waited and the console asked which one his "yes" was for. Then one of them was settled. The same
    send again is not a "yes" to the one that is left."""
    console = desk.console
    a, b = desk.waiting("Pay the printer"), desk.waiting("Pay the binder")
    before = len(desk.said())
    one = desk.send("yes", intent="send-0009-jjjj")
    assert one.json()["asked"] == "which" and len(desk.said()) == before + 2
    with console.S.pool.connection() as c:
        console.owner_decision(c, a, "drop", "no longer needed")
    left = desk.ticket(b)
    two = desk.send("yes", intent="send-0009-jjjj")
    assert two.json() == one.json()
    assert len(desk.said()) == before + 2 and desk.jobs() == [] and desk.ticket(b) == left == ("waiting-owner", 1)


# ---------------------------------------------------------------- wholly (A3)

@pytest.mark.parametrize("breaks", ["the work", "the subjects", "the decision", "after the decision", "the console's answer", "the receipt"])
def test_a_send_that_fails_leaves_nothing_and_can_be_sent_again(desk, monkeypatch, breaks):
    """His message was kept by a transaction of its own and the rest by a second one. A failure in the second left his
    words in the thread with nothing done about them and nothing said: no work, no question back, no error he saw."""
    console, t, thread = desk.console, "", "agent/helper"
    intent = "send-0006-" + breaks.replace(" ", "-").replace("'", "")
    words, a, b = "Look into the invoice.", None, None
    if breaks in ("the work", "the subjects", "the receipt"):
        t, thread = desk.new()
    if breaks in ("the decision", "after the decision"):
        a, words = desk.waiting("Pay the printer"), "yes"
    if breaks == "the console's answer":
        a, b, words = desk.waiting("Pay the printer"), desk.waiting("Pay the binder"), "yes"       # two wait: "which one"
    before, events = desk.said(thread), {x: desk.ticket(x) for x in (a, b) if x}

    def fails(*args, **kw):
        raise RuntimeError("the database went away")

    with monkeypatch.context() as m:
        if breaks == "the work":
            m.setattr(console.store, "enqueue_job", fails)
        elif breaks in ("the subjects", "after the decision"):          # (with "yes": after his answer was written on the ticket)
            m.setattr(console, "name_subjects", fails)
        elif breaks == "the decision":
            m.setattr(console, "owner_decision", fails)
        elif breaks == "the receipt":
            real_json = console.Jsonb
            m.setattr(console, "Jsonb", lambda v: fails() if isinstance(v, dict) and set(v) == {"id", "asked"} else real_json(v))
        else:
            real = console.store.say
            m.setattr(console.store, "say", lambda c, w, *rest, **kw: fails() if w.name == "console" else real(c, w, *rest, **kw))
        with pytest.raises(RuntimeError):
            desk.send(words, t, intent=intent)
    assert desk.said(thread) == before and desk.jobs() == [] and desk.receipts(intent) == 0
    assert {x: desk.ticket(x) for x in events} == events            # no answer of his is left on a ticket either
    again = desk.send(words, t, intent=intent)                      # the same send, sent again
    assert again.status_code == 200
    after = desk.said(thread)[len(before):]
    assert after[0]["sender"] == "owner" and after[0]["id"] == again.json()["id"]
    if breaks == "the console's answer":
        assert again.json()["asked"] == "which" and len(after) == 2 and desk.jobs() == []
    elif breaks in ("the decision", "after the decision"):
        assert desk.ticket(a) == ("open", 2) and len(after) == 2 and len(desk.jobs()) == 1
    else:
        assert len(after) == 1 and [j["id"] for j in desk.jobs()] == [again.json()["id"]]
    assert desk.receipts(intent) == 1


def test_his_message_stands_above_what_the_console_answers_to_it(desk):
    """They are one transaction now, and have one time. They stand in the order they were written, in the record and
    on the page, however often it is loaded."""
    a = desk.waiting("Print the leaflet")
    before = len(desk.said())
    for i in range(8):
        tid = a if i == 0 else desk.waiting(f"Print the leaflet again, {i}")
        assert desk.send("yes").status_code == 200
        mine, answer = desk.said()[before + 2 * i:before + 2 * i + 2]
        assert (mine["sender"], mine["body"], answer["sender"]) == ("owner", "yes", "console") and tid in answer["body"]
        assert desk.shown()[-2:] == [mine["id"], answer["id"]] == desk.shown()[-2:]


def test_a_turn_queued_by_a_transaction_that_began_before_his_word_is_counted_after_it(desk):
    """The count of turns the agents took by themselves since his last word stops them after so many. It was told by
    two clocks: a turn's time is the start of the transaction that queued it, his word's the start of its own. A
    transaction that began, then saw his word, then queued its turn, was counted as before the word."""
    console = desk.console
    t, thread = desk.new()
    desk.send("A first word.", t)
    slow = console.S.pool.getconn()
    try:
        slow.execute("select now()").fetchone()     # the transaction that will hand work back has begun
        desk.send("A later word.", t)               # his word is recorded meanwhile
        turn = getattr(console, "owner_turn", lambda c, home: "")(slow, thread)
        store.enqueue_job(slow, "console", "talk", agent="helper",
                          payload={"thread": thread, "handed_back": "the work that ended", "home": thread, "after_turn": turn})
        slow.commit()
    finally:
        slow.rollback()
        console.S.pool.putconn(slow)
    with console.S.pool.connection() as c:
        assert console.turns_by_itself(c, thread) == 1
    desk.send("And another word.", t)
    with console.S.pool.connection() as c:
        assert console.turns_by_itself(c, thread) == 0


def test_a_turn_is_allowed_and_tagged_by_one_reading_of_his_last_word(desk, monkeypatch):
    """A hand-back was allowed against his last word, and when its job was queued his last word was read again: he
    had spoken in between, and the job was added to the new word's turns without being counted against them."""
    console = desk.console
    t, thread = desk.new()
    first = desk.send("A first word.", t).json()["id"]
    reads, real = [], console.owner_turn
    monkeypatch.setattr(console, "owner_turn", lambda c, home: reads.append(home) or real(c, home))
    slow = console.S.pool.getconn()
    try:
        turn = console.turn_to_follow(slow, thread, "helper")
        assert turn == first and reads == [thread]                  # read once, for the allowance and the tag alike
        desk.send("A later word.", t)                               # he speaks before the turn is queued
        store.enqueue_job(slow, "console", "talk", agent="helper",
                          payload={"thread": thread, "handed_back": "the work that ended", "home": thread, "after_turn": turn})
        slow.commit()
    finally:
        slow.rollback()
        console.S.pool.putconn(slow)
    with console.S.pool.connection() as c:
        assert console.turns_by_itself(c, thread) == 0 and console.turns_by_itself(c, thread, first) == 1
    monkeypatch.setattr(console, "COMES_BACK_MOST", 1)
    with console.S.pool.connection() as c:
        assert console.turn_to_follow(c, thread, "helper") is not None      # the new word has its own allowance
    source = inspect.getsource(console)
    assert '"after_turn": owner_turn(' not in source and source.count('"after_turn": turn,') == 3


# ---------------------------------------------------------------- what the sender's session may do

def test_a_session_with_less_than_the_owners_own_sends_nothing(desk):
    """Until the runner keeps such a session's words to conversation, its sends are refused before a word is recorded."""
    console = desk.console
    t, thread = desk.new()
    desk.waiting("Sign the lease")
    for may in (TALK, frozenset({"converse", "answer"}), frozenset({"answer", "approve"}), frozenset()):
        for words in ("yes", "approved", "Tell me how the week went, in a few lines.", "Is it done yet"):
            for where in (t, ""):
                with pytest.raises(HTTPException) as refused:
                    console.owner_says("helper", words, t=where, intent="send-0010-kkkk", may=may)
                assert refused.value.status_code == 403
    assert desk.said(thread) == [] and desk.jobs() == [] and desk.receipts("send-0010-kkkk") == 0
    assert console.owner_says("helper", "From his own sign-in.", t=t)["asked"] == "" and len(desk.jobs()) == 1


def test_a_short_reply_without_the_right_to_answer_answers_nothing_anywhere(desk):
    """The second line, under owner_says. In an agent's first thread a short reply is taken as his answer to what waits
    there; in any thread it is a reply to something. From a session that may not answer it is neither bound nor queued:
    with a ticket waiting, with none, in a thread he opened, and after a question of the agent's own."""
    console = desk.console
    a = desk.waiting("Sign the lease")
    t, thread = desk.new()
    assert desk.inner("yes", TALK) == "elsewhere" and desk.said()[-1]["body"] == intake.ANSWER_ELSEWHERE
    assert desk.inner("yes", TALK, t) == "elsewhere" and desk.said(thread)[-1]["body"] == intake.ANSWER_ELSEWHERE
    desk.helper.message("owner", "agent/helper", "Shall I log in to the router as well, or leave it")
    assert desk.inner("yes", TALK) == "elsewhere"
    with console.S.pool.connection() as c:
        console.owner_decision(c, a, "drop", "cleared")
    assert desk.inner("yes", TALK) == "elsewhere"                             # nothing waits: still a reply, still not queued
    assert desk.jobs() == []
    b = desk.waiting("Renew the insurance")
    assert desk.ticket(b) == ("waiting-owner", 1)
    assert desk.inner("yes", console.OWNER_MAY) == ""                         # his own sign-in: his answer, as before
    assert desk.ticket(b) == ("open", 2) and desk.jobs()[0]["payload"]["bound"][0]["id"] == b and "may" not in desk.jobs()[0]["payload"]


def test_which_one_is_asked_only_of_a_session_that_may_answer(desk):
    console = desk.console
    a, b = desk.waiting("Sign the lease"), desk.waiting("Renew the insurance")
    assert desk.inner("yes", TALK) == "elsewhere" and desk.said()[-1]["body"] == intake.ANSWER_ELSEWHERE
    assert desk.inner("yes", console.OWNER_MAY) == "which" and "Which one is that for" in desk.said()[-1]["body"]
    assert desk.inner("all", frozenset({"converse", "approve"})) == "elsewhere"
    assert desk.ticket(a) == desk.ticket(b) == ("waiting-owner", 1) and desk.jobs() == []


def test_a_bare_approved_is_shown_the_card_only_to_a_session_that_may_approve(desk):
    console = desk.console
    no_card = frozenset({"converse", "answer"})
    assert desk.inner("approved", no_card) == "elsewhere" and desk.jobs() == []       # no request stands, nothing waits: still not queued
    aid = desk.card("folder-of-the-send-test")
    assert desk.inner("approved", no_card) == "elsewhere"
    assert desk.said()[-1]["body"] == intake.APPROVAL_ELSEWHERE and aid not in desk.said()[-1]["body"]
    assert desk.inner("approved", console.OWNER_MAY) == "card" and f"#approval-{aid}" in desk.said()[-1]["body"]
    # and no message is a yes, whoever sends it and however often: the request stands as it stood
    assert desk.send("approved", intent="send-0007-hhhh").json() == desk.send("approved", intent="send-0007-hhhh").json()
    assert desk.card_now(aid) == ("pending", 0) and desk.jobs() == []


def test_a_question_is_answered_and_never_bound_whoever_asks(desk, monkeypatch):
    console = desk.console
    monkeypatch.setattr(console.settings, "questions_answer_first", lambda: True)
    asks = "Is it done" + chr(63)
    a = desk.waiting("Sign the lease")
    for may in (TALK, console.OWNER_MAY):
        _clear_jobs(console)
        assert desk.inner(asks, may) == ""
        job = desk.jobs()[0]
        assert job["payload"]["answer_only"] is True and "bound" not in job["payload"]
        assert job["payload"].get("may") == (["converse"] if may == TALK else None)
    assert desk.ticket(a) == ("waiting-owner", 1)


def test_conversation_from_a_session_that_may_only_converse_carries_that_with_its_work(desk):
    t, thread = desk.new()
    assert desk.inner("Tell me how the week went, in a few lines.", TALK, t) == ""
    assert desk.jobs()[0]["payload"]["may"] == ["converse"] and len(desk.said(thread)) == 1


# ---------------------------------------------------------------- the last bounded round

def test_a_refusal_names_the_send_it_refuses(desk):
    """The page takes a send for refused only when the console itself says so, of that send: the refusal carries the
    send's id. An error from anything between the two (a gateway) carries none and settles nothing."""
    t, thread = desk.new()
    r = desk.send("To a thread that is not there.", "0123abcd", intent="send-0013-nnnn")
    assert r.status_code == 404 and r.json()["refused"] == "send-0013-nnnn" and r.json()["detail"]
    r = desk.send("Without an id of its own.", "0123abcd")
    assert r.status_code == 404 and "refused" not in r.json()
    assert desk.said(thread) == [] and desk.receipts("send-0013-nnnn") == 0


def test_a_form_from_a_page_without_an_id_is_not_sent_and_comes_back_with_one(desk):
    """With JavaScript off, a page from before sends had ids can be brought back by the browser and sent again: both
    carried no id, so both were sent. A form a browser sends by itself (it says so in its request) and that carries no
    id is not sent: the page comes back with the words in its box and an id, and one press sends it."""
    t, thread = desk.new()
    old = desk.client.post("/talk/helper", params={"t": t}, data={"text": "From a page loaded before the change."},
                           headers={"sec-fetch-mode": "navigate", "sec-fetch-dest": "document"})
    assert old.status_code == 409 and "was loaded before" in old.text
    assert ">From a page loaded before the change.</textarea>" in old.text and desk.said(thread) == [] and desk.jobs() == []
    fresh = re.search(r'<input type="hidden" name="intent" value="([A-Za-z0-9-]{8,64})">', old.text).group(1)
    sent = desk.client.post("/talk/helper", params={"t": t}, data={"text": "From a page loaded before the change.", "intent": fresh},
                            headers={"sec-fetch-mode": "navigate", "sec-fetch-dest": "document"})
    assert sent.status_code == 303 and len(desk.said(thread)) == 1 and len(desk.jobs()) == 1
    # what is not a browser sending a form (a script, a test, another program) is taken as before
    assert desk.send("Not from a browser's form.", t, fetch=False).status_code == 303 and len(desk.said(thread)) == 2


def test_the_form_without_script_keeps_the_tool_he_chose(desk, monkeypatch):
    """He chose another tool for the message, and the form came back (sent already, or refused): the page showed the
    first tool again, and the next press would have started the work on that one."""
    console = desk.console
    monkeypatch.setattr(console, "choices_for", lambda pr: [("", "As the agent is set"), ("other-tool", "Another tool")])
    monkeypatch.setattr(console, "tool_for", lambda pr, tool: {})
    t, thread = desk.new()
    tool = "other-tool"
    send = lambda intent: desk.client.post("/talk/helper", params={"t": t}, data={"text": "With the other tool.", "tool": tool, "intent": intent})
    assert send("send-0014-oooo").status_code == 303
    again = send("send-0014-oooo")
    assert again.status_code == 200 and f'<option value="{tool}" selected>' in again.text
    spent = desk.client.post("/talk/helper", params={"t": t}, data={"text": "Other words.", "tool": tool, "intent": "send-0014-oooo"})
    assert spent.status_code == 409 and f'<option value="{tool}" selected>' in spent.text


def test_a_send_from_a_page_that_shows_a_history_that_is_gone_keeps_nothing_and_spends_no_id(desk):
    """The place a page hands back with a send is checked before a word is written (the reads' rule). Here the whole
    send is one transaction: refused for a place the thread no longer holds, it leaves no message, no work and no
    receipt, so the same id sends the same words once the page has been drawn again. The page's script is told which
    send was refused; the form without script gets the thread back with the reason and his words in the box."""
    console = desk.console
    t, thread = desk.new()
    assert desk.send("Said before.", t, "send-0020-aaaa").status_code == 200
    good = re.search(r'<ol id="thread"[^>]*data-cursor="([^"]*)"', desk.client.get("/talk/helper", params={"t": t}).text).group(1)
    lost = console.place_text(thread, 1, uuid.uuid4())             # of a history that is gone: another message stood there
    post = lambda seen, intent, headers: desk.client.post("/talk/helper", params={"t": t}, headers=headers,
                                                          data={"text": "Said after.", "intent": intent, "seen": seen})
    r = post(lost, "send-0020-bbbb", FETCH)
    assert r.status_code == 409 and r.json()["refused"] == "send-0020-bbbb" and "look at the thread again" in r.json()["detail"]
    assert len(desk.said(thread)) == 1 and len(desk.jobs()) == 1 and desk.receipts("send-0020-bbbb") == 0
    form = post(lost, "send-0020-cccc", {})
    assert form.status_code == 409 and "look at the thread again" in form.text and "Your message was not sent: This thread" not in form.text
    assert ">Said after.</textarea>" in form.text and len(desk.said(thread)) == 1 and desk.receipts("send-0020-cccc") == 0
    assert post(good, "send-0020-bbbb", FETCH).status_code == 200 and len(desk.said(thread)) == 2 and len(desk.jobs()) == 2


def test_a_pages_script_that_sends_without_an_id_is_refused_before_anything_is_written(desk):
    """A tab left open across the change runs the script from before sends had ids. Its send carried none, so it was
    taken: work was queued that no receipt stands for, and when its answer was lost the words stayed in that tab's
    box and the next press queued the same work again. A browser's script says it is one in its request, as its form
    does; without an id it is refused before a word is written, in the words that script shows under the box."""
    t, thread = desk.new()
    browser_script = {**FETCH, "sec-fetch-mode": "cors", "sec-fetch-site": "same-origin", "sec-fetch-dest": "empty"}
    for _ in range(2):          # the first press, and the press after it
        r = desk.client.post("/talk/helper", params={"t": t}, data={"text": "Restart the report.", "tool": ""}, headers=browser_script)
        assert r.status_code == 409 and "refused" not in r.json() and "was loaded before" in r.json()["detail"]
        assert "load the page again" in r.json()["detail"]
        assert desk.said(thread) == [] and desk.jobs() == []
    # with an id it is a send of the page as it is now, and taken
    sent = desk.client.post("/talk/helper", params={"t": t}, data={"text": "Restart the report.", "intent": "send-0021-aaaa"}, headers=browser_script)
    assert sent.status_code == 200 and len(desk.said(thread)) == 1 and len(desk.jobs()) == 1
    # what is not a browser (a test, another program with his sign-in) is taken as before
    assert desk.send("Not from a browser.", t).status_code == 200 and len(desk.said(thread)) == 2
