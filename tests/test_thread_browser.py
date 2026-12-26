# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The thread's page in a real browser: it catches up on everything said while it slept, asks one question at a time,
a send that is slow to be answered takes away only what was sent, and a tab from before places finds its way."""
import os
import pathlib
import re

import pytest

pytest.importorskip("playwright.sync_api", reason="the browser tests need the playwright package")

from sutradhar_db import store  # noqa: E402
from test_pages_browser import browser, live, page  # noqa: E402,F401

SEND = re.compile(r".*/talk/helper\?t=[^/]*$")           # the form's own address, not the page's questions
SHOWN = "document.querySelectorAll('#thread li[data-id]').length"


def room(console, page, base):
    """A new thread with the helper, open on the page. Its name."""
    page.set_viewport_size({"width": 1280, "height": 900})
    page.goto(base + "/talk/helper")
    page.locator("form.newthread button").click()
    page.wait_for_url("**/talk/helper?t=*")
    return "agent/helper/" + page.url.rsplit("=", 1)[1]


def test_a_page_that_slept_draws_everything_said_meanwhile(live, page):  # noqa: F811
    """A1 of the review of 1.3.4. The page asked for what is newer than the last message it drew and was given the
    newest 60: with 130 said while it slept, 70 were never drawn."""
    base, console = live
    thread = room(console, page, base)
    with console.S.pool.connection() as c:
        said = [str(store.say(c, console.S.owner, "helper", thread, f"Said while the page slept, {i}.")["id"]) for i in range(130)]
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_function(f"() => {SHOWN} === 130", timeout=20000)
    drawn = page.evaluate("Array.from(document.querySelectorAll('#thread li[data-id]')).map(li => li.dataset.id)")
    assert sorted(drawn) == sorted(said) and len(set(drawn)) == 130


def test_the_page_asks_one_question_at_a_time(live, page):  # noqa: F811
    """A4: the timer, a tab coming back and a send asked side by side, and answers could arrive in the wrong order.
    Now a question waits for the one that is out, and only one waits."""
    base, console = live
    room(console, page, base)
    asked = []
    page.on("request", lambda r: asked.append(r.url) if "/messages?" in r.url else None)
    page.wait_for_timeout(300)
    asked.clear()
    page.evaluate("for (var i = 0; i < 6; i++) { document.dispatchEvent(new Event('visibilitychange')); }")
    page.wait_for_timeout(1500)
    assert 1 <= len(asked) <= 3                     # one out and one waiting (and the timer, if it fell in)


def test_a_question_that_gets_no_answer_does_not_stop_the_page(live, page):  # noqa: F811
    """A phone that changes networks leaves a request hanging, with neither an answer nor an error. With one question at
    a time the page would wait for it as long as the browser does."""
    base, console = live
    page.clock.install()
    thread = room(console, page, base)
    held = {"on": True, "routes": []}
    page.route("**/messages?*", lambda r: held["routes"].append(r) if held["on"] else r.continue_())
    page.clock.run_for(4000)                        # the timer asks, and the question hangs
    page.wait_for_timeout(300)
    assert len(held["routes"]) == 1
    with console.S.pool.connection() as c:
        store.say(c, console.S.owner, "helper", thread, "Said while a question hung.")
    held["on"] = False
    page.clock.run_for(12000)
    page.wait_for_timeout(300)
    assert page.evaluate(SHOWN) == 0                # it is given its time
    page.clock.run_for(12000)                       # then it is given up, and the next one is answered
    page.wait_for_function(f"() => {SHOWN} === 1", timeout=5000)


def test_a_slow_send_takes_only_what_was_sent_and_a_second_press_does_not_send_again(live, page):  # noqa: F811
    """A4. The box stays open while a send is on its way. When the answer came, the page emptied the box and the list
    of files as they stood then; a first cure cut the sent words off the front of the box, and "Hi" sent, then
    "Hiking starts at six" written over it, was left as "king starts at six". And Enter during a slow send sent again:
    the button was shut, the form was not."""
    base, console = live
    thread = room(console, page, base)
    held = []
    page.route(SEND, lambda route: held.append(route) if route.request.method == "POST" else route.continue_())
    box = page.locator("#say textarea")
    page.locator("#say .give.photo input").set_input_files({"name": "one.png", "mimeType": "image/png", "buffer": b"\x89PNG one"})
    page.wait_for_function("() => document.querySelectorAll('#say .given li.ready').length === 1")
    box.fill("Hi")
    page.locator("#say button.send").click()
    page.wait_for_function("() => document.querySelector('#say button.send').disabled")
    assert box.input_value() == ""                  # what is sent has left the box
    box.fill("Hiking starts at six")                # he writes on while the first is on its way
    box.press("Control+Enter")                      # and presses the keyboard's send
    page.locator("#say .give.photo input").set_input_files({"name": "two.png", "mimeType": "image/png", "buffer": b"\x89PNG two"})
    page.wait_for_function("() => document.querySelectorAll('#say .given li.ready').length === 1")
    page.wait_for_timeout(300)
    assert len(held) == 1                           # one send, whatever was pressed
    held[0].continue_()
    page.wait_for_function("() => !document.querySelector('#say button.send').disabled")
    assert box.input_value() == "Hiking starts at six"
    left = page.evaluate("Array.from(document.querySelectorAll('#say .given li')).map(li => li.textContent)")
    assert len(left) == 1 and "two.png" in left[0]
    with console.S.pool.connection() as c:
        sent = c.execute("select body from messages where thread = %s and sender = 'owner'", (thread,)).fetchall()
    assert len(sent) == 1 and sent[0]["body"].startswith("Hi\n") and "one.png" in sent[0]["body"] and "two.png" not in sent[0]["body"]
    page.unroute(SEND)


def test_a_send_that_fails_puts_its_words_back_above_what_was_typed_since(live, page):  # noqa: F811
    base, console = live
    thread = room(console, page, base)
    held = []
    page.route(SEND, lambda route: held.append(route) if route.request.method == "POST" else route.continue_())
    box = page.locator("#say textarea")
    box.fill("The first thing.")
    page.locator("#say button.send").click()
    page.wait_for_function("() => document.querySelector('#say button.send').disabled")
    box.fill("A later thought.")
    held[0].abort()
    page.wait_for_function("() => !document.querySelector('#say button.send').disabled")
    assert box.input_value() == "The first thing.\nA later thought."
    assert not page.locator("#pending").is_hidden()
    with console.S.pool.connection() as c:
        assert c.execute("select count(*) as n from messages where thread = %s", (thread,)).fetchone()["n"] == 0
    page.unroute(SEND)


@pytest.mark.parametrize("box", ["an empty box", "words in its box"])
def test_a_tab_from_before_places_catches_up_by_place(live, page, box):  # noqa: F811
    """A tab that was open when the console changed runs the old script: here the script as it was released in 1.3.4
    really runs, loaded under an older version's name, against this console under its own. It asks by the time of the
    last message it drew, and from then on hands back whatever place the console gave each message. With an empty box
    it loads itself again, but only when it has drawn everything; with words in its box it never does, and still
    reads everything, a message that ended late among it, and keeps the words."""
    base, console = live
    old_script = (pathlib.Path(__file__).parent / "data" / "thread_page_script_1_3_4.js").read_text(encoding="utf-8")
    now, scripts = console.VERSION, re.compile(r".*/static/app\.js.*")
    page.route(scripts, lambda route: route.fulfill(status=200, content_type="application/javascript", body=old_script)
               if "v=1.3.4-as-it-was" in route.request.url else route.continue_())
    answers, asked = [], []

    def heard(r):
        if "/messages" in r.url and "after=" in r.url and r.ok:
            j = r.json()
            answers.append(([m["id"] for m in j["messages"]], j["version"]))

    page.on("response", heard)
    page.on("request", lambda r: asked.append(r.url))
    say = lambda c, text: store.say(c, console.S.owner, "helper", thread, text)
    console.VERSION = "1.3.4-as-it-was"
    try:
        thread = room(console, page, base)          # the page as the old console gave it, with the old script
        with console.S.pool.connection() as c:
            before = say(c, "Said before the change.")
        page.reload()
        page.wait_for_function(f"() => {SHOWN} === 1")
        page.evaluate("(t) => { document.getElementById('thread').dataset.cursor = t; }", before["recorded_at"].isoformat())   # as that page had it: a time
    finally:
        console.VERSION = now                       # the console is changed under the open tab
    if box == "words in its box":
        page.locator("#say textarea").fill("Half a thought.")
    slow = console.S.pool.getconn()
    try:
        late = str(say(slow, "Written before the rest, ended after the tab had read them.")["id"])
        with console.S.pool.connection() as c:
            said = [str(say(c, f"Said to the old tab, {i}.")["id"]) for i in range(61)]
        if box == "words in its box":
            page.wait_for_function(f"() => {SHOWN} === 62", timeout=30000)        # two answers of the old script
            slow.commit()
            page.wait_for_function(f"() => {SHOWN} === 63", timeout=30000)        # the late one, by place
            drawn = page.evaluate("Array.from(document.querySelectorAll('#thread li[data-id]')).map(li => li.dataset.id)")
            assert drawn == [str(before["id"])] + said + [late]
            assert page.locator("#say textarea").input_value() == "Half a thought."
            assert not any(u.endswith("app.js?v=" + now) for u in asked)            # it never loaded itself again
        else:
            page.wait_for_function(f"() => !!document.querySelector('script[src$=\"v={now}\"]') && {SHOWN} === 60", timeout=30000)
            got = [i for ids, _ in answers for i in ids]
            assert [i for i in got if i in said] == said                             # all 61 were drawn before it loaded itself again
            # (the answer that named the version brought nothing, and the page left before its body could be read here)
            assert all(v == "" for ids, v in answers if ids)
            slow.commit()
            page.wait_for_function(f"() => {SHOWN} === 61", timeout=30000)        # and the new script reads on by place
    finally:
        slow.rollback()
        console.S.pool.putconn(slow)
    assert all(("after=" in u or "cursor=" in u) for u in asked if "/messages" in u)


def test_a_thread_put_back_to_an_earlier_state_is_drawn_again(live, page):  # noqa: F811
    """After a restore a page may show messages of a history that is gone, and its place is not in the thread any
    more. Appending the newest to what it shows left the old ones on the page and a gap before the new. The page is
    told, loads itself again from the thread's record, keeps what stands in its box, and says what happened."""
    base, console = live
    thread = room(console, page, base)
    with console.S.pool.connection() as c:
        gone = [str(store.say(c, console.S.owner, "helper", thread, f"Of the history that is lost, {i}.")["id"]) for i in range(5)]
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_function(f"() => {SHOWN} === 5")
    page.locator("#say textarea").fill("Kept while the page is drawn again.")
    store.admin_psql("set session_replication_role = replica; "
                     f"delete from sutradhar.message_index where thread = '{thread}'; delete from sutradhar.messages where thread = '{thread}'; "
                     f"delete from sutradhar.thread_places where thread = '{thread}';", os.environ["NG_NEXT_SUTRADHAR_DB"])
    with console.S.pool.connection() as c:
        kept = [str(store.say(c, console.S.owner, "helper", thread, f"Of the history that was put back, {i}.")["id"]) for i in range(80)]
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_function(f"() => !!document.getElementById('drawnagain') && {SHOWN} === 60", timeout=20000)
    drawn = page.evaluate("Array.from(document.querySelectorAll('#thread li[data-id]')).map(li => li.dataset.id)")
    assert drawn == kept[-60:] and not set(drawn) & set(gone)
    assert page.locator("#say textarea").input_value() == "Kept while the page is drawn again."
    assert "put back to an earlier state" in page.locator("#drawnagain").inner_text()
