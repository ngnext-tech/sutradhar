# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The thread's page in a real browser: it catches up on everything said while it slept, asks one question at a time,
a send that is slow to be answered takes away only what was sent, and a tab from before places finds its way."""
import json
import os
import pathlib
import re
import urllib.parse

import pytest

pytest.importorskip("playwright.sync_api", reason="the browser tests need the playwright package")

from sutradhar_db import store  # noqa: E402
from test_pages_browser import PASSWORD, browser, live, page  # noqa: E402,F401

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


def test_the_newest_message_is_not_behind_the_box(live, page):  # noqa: F811
    """The box stands over the foot of the page. A thread opened at its end, and a message just sent, had their last
    lines behind it on a phone: he had to scroll to see what he had written."""
    base, console = live
    thread = room(console, page, base)
    with console.S.pool.connection() as c:
        for i in range(12):
            store.say(c, console.S.owner, "helper", thread, f"Line {i}. " + "Some words to fill a phone's width. " * 4)
    page.set_viewport_size({"width": 412, "height": 915})
    page.goto(page.url)                             # opened anew: a reload keeps the place he had scrolled to
    clear = "() => { const l = [...document.querySelectorAll('#thread > li')].pop().getBoundingClientRect(), " \
            "b = document.querySelector('.say').getBoundingClientRect(); return l.top >= 0 && l.bottom <= b.top + 1 }"
    page.wait_for_function(clear, timeout=5000)
    page.locator("textarea[name=text]").first.fill("And one more.")
    page.locator(".say .send").click()
    page.wait_for_function(f"() => {SHOWN} >= 13", timeout=10000)
    page.wait_for_function(clear, timeout=5000)
    # nor is the line under it that says what is going on ("Waiting for a machine", "It has read your message"): it stood
    # half behind the box until 1.4.1, when a message was sent and when the page was opened
    line = "() => { const p = document.getElementById('pending').getBoundingClientRect(), b = document.querySelector('.say').getBoundingClientRect(); " \
           "return p.height > 0 && p.top >= 0 && p.bottom <= b.top + 1 }"
    page.wait_for_function(line, timeout=8000)
    page.goto(page.url)
    page.wait_for_function(line, timeout=5000)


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


def test_a_send_the_console_refused_puts_its_words_back_above_what_was_typed_since(live, page):  # noqa: F811
    """A send the console itself refused, by its id, was not made: its words go back into the box, above what he has
    typed since, and the reason is said."""
    base, console = live
    thread = room(console, page, base)
    held = []
    page.route(SEND, lambda route: held.append(route) if route.request.method == "POST" else route.continue_())
    box = page.locator("#say textarea")
    box.fill("The first thing.")
    page.locator("#say button.send").click()
    page.wait_for_function("() => document.querySelector('#say button.send').disabled")
    box.fill("A later thought.")
    intent = urllib.parse.parse_qs(held[0].request.post_data)["intent"][0]
    held[0].fulfill(status=409, content_type="application/json", body=json.dumps({"detail": "It could not be sent just now.", "refused": intent}))
    page.wait_for_function("() => !document.querySelector('#say button.send').disabled")
    assert box.input_value() == "The first thing.\nA later thought."
    assert "It could not be sent just now." in page.locator("#pending").inner_text() and page.locator("#unsure").count() == 0
    with console.S.pool.connection() as c:
        assert c.execute("select count(*) as n from messages where thread = %s", (thread,)).fetchone()["n"] == 0
    page.unroute(SEND)


def test_a_retry_that_is_answered_by_something_else_than_the_console_settles_nothing(live, page):  # noqa: F811
    """The fourth reading. A send has no answer (the console took it, the answer was lost). He types on and presses
    Send: the send goes again, and this time something between him and the console answers with an error of its own
    (a gateway). The page took any answer with an error for the console's refusal, put the first words back into the
    box above the new ones, and the next Send carried both under a new id: the first instruction ran again. Only the
    console's own refusal of that very send settles it; anything else leaves it as it was."""
    base, console = live
    thread = room(console, page, base)
    sent = []

    def on_the_way(route):
        if route.request.method != "POST":
            return route.continue_()
        form = urllib.parse.parse_qs(route.request.post_data)
        sent.append((form["text"][0], form["intent"][0]))
        if len(sent) == 1:
            page.locator("#say textarea").fill("Then tidy the folder.")
            route.fetch()                           # the console takes it, and its answer is lost
            return route.abort()
        if len(sent) == 2:                          # not the console: a gateway's own error, in JSON too
            return route.fulfill(status=502, content_type="application/json", body='{"detail": "Bad gateway"}')
        route.continue_()

    page.route(SEND, on_the_way)
    box = page.locator("#say textarea")
    box.fill("Restart the report.")
    page.locator("#say button.send").click()
    page.wait_for_selector("#unsure")
    page.wait_for_function("() => !document.querySelector('#say button.send').disabled")
    page.locator("#say button.send").click()        # again: answered by the gateway
    page.wait_for_function("() => window.__n === undefined && !document.querySelector('#say button.send').disabled")
    page.wait_for_timeout(300)
    assert page.locator("#unsure").count() == 1 and box.input_value() == "Then tidy the folder."      # nothing merged
    page.locator("#say button.send").click()        # again: the console answers with what the first came to
    page.wait_for_function("() => !document.getElementById('unsure') && document.querySelectorAll('#thread li.me').length === 1")
    page.locator("#say button.send").click()
    page.wait_for_function("() => document.querySelectorAll('#thread li.me').length === 2")
    assert [w for w, _ in sent] == ["Restart the report."] * 3 + ["Then tidy the folder."]
    assert sent[0][1] == sent[1][1] == sent[2][1] != sent[3][1]
    with console.S.pool.connection() as c:
        jobs = c.execute("select count(*) as n from jobs where kind = 'talk' and payload->>'thread' = %s", (thread,)).fetchone()["n"]
    assert jobs == 2
    page.unroute(SEND)


def test_the_page_does_not_load_itself_again_while_a_send_has_no_answer(live, page):  # noqa: F811
    """A send has no answer and the box is empty: the page holds the send, its words and its id, and nothing else
    does. The console changes its version; the page, with an empty box, loaded itself again and the send was gone:
    he would have typed it again, and it would have run twice. It waits until the send is settled."""
    base, console = live
    thread = room(console, page, base)
    now, n = console.VERSION, []

    def on_the_way(route):
        if route.request.method != "POST":
            return route.continue_()
        n.append(1)
        if len(n) == 1:
            route.fetch()
            return route.abort()
        route.continue_()

    page.route(SEND, on_the_way)
    page.locator("#say textarea").fill("Only this, and nothing after it.")
    page.locator("#say button.send").click()
    page.wait_for_selector("#unsure")
    page.evaluate("window.__same = true")           # a mark that a reload would wipe
    console.VERSION = now + "-next"
    try:
        page.wait_for_timeout(4500)                 # more than one question of the page
        assert page.evaluate("window.__same") is True and page.locator("#unsure").count() == 1
        page.wait_for_function("() => !document.querySelector('#say button.send').disabled")
        page.locator("#say button.send").click()    # the send goes again and is confirmed
        page.wait_for_function("() => window.__same === undefined", timeout=20000)      # and now the page loads itself again
        page.wait_for_selector("#thread li.me")
    finally:
        console.VERSION = now
    with console.S.pool.connection() as c:
        assert c.execute("select count(*) as n from messages where thread = %s and sender = 'owner'", (thread,)).fetchone()["n"] == 1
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


def test_a_send_with_no_answer_stays_one_send_while_he_types_on(live, page):  # noqa: F811
    """The third reading's sequence. He sends an instruction and types more while it is on its way. The console takes
    it and its answer is lost. The page had put the instruction back into the box above the new words, and the next
    Send sent both under a new id: the instruction ran a second time. The send that has no answer is kept as it was,
    with its id; the next press sends that again; what he typed since stays in the box and is a new send."""
    base, console = live
    thread = room(console, page, base)
    sent = []

    def on_the_way(route):
        if route.request.method != "POST":
            return route.continue_()
        form = urllib.parse.parse_qs(route.request.post_data)
        sent.append((form["text"][0], form["intent"][0]))
        if len(sent) == 1:
            page.locator("#say textarea").fill("And then tidy the folder.")       # he types on while it is on its way
            route.fetch()                           # the console takes it, and its answer is lost on the way back
            return route.abort()
        route.continue_()

    page.route(SEND, on_the_way)
    box = page.locator("#say textarea")
    box.fill("Restart the report.")
    page.locator("#say button.send").click()
    page.wait_for_selector("#unsure")
    page.wait_for_function("() => !document.querySelector('#say button.send').disabled")
    assert box.input_value() == "And then tidy the folder."             # not merged with what has no answer yet
    assert "Restart the report." in page.locator("#unsure").inner_text()
    page.locator("#say button.send").click()        # the send without an answer goes again, as it was
    page.wait_for_function("() => !document.getElementById('unsure') && document.querySelectorAll('#thread li.me').length === 1")
    assert box.input_value() == "And then tidy the folder."
    page.locator("#say button.send").click()        # and now the new words, as a new send
    page.wait_for_function("() => document.querySelectorAll('#thread li.me').length === 2")
    assert [w for w, _ in sent] == ["Restart the report.", "Restart the report.", "And then tidy the folder."]
    assert sent[0][1] == sent[1][1] != sent[2][1]
    with console.S.pool.connection() as c:
        said = [r["body"] for r in c.execute("select m.body from message_index i join messages m on m.id = i.id and m.recorded_at = i.recorded_at "
                                             "where m.thread = %s and m.sender = 'owner' order by i.seq", (thread,))]
        jobs = c.execute("select count(*) as n from jobs where kind = 'talk' and payload->>'thread' = %s", (thread,)).fetchone()["n"]
    assert said == ["Restart the report.", "And then tidy the folder."] and jobs == 2
    page.unroute(SEND)


def test_a_send_pressed_during_another_is_not_sent_then(live, page):  # noqa: F811
    """While a first send is on its way he types a second and presses the keyboard's send: nothing is sent then. When
    the first is answered the second is still in the box, and goes as a send of its own."""
    base, console = live
    thread = room(console, page, base)
    held, ids = [], []

    def on_the_way(route):
        if route.request.method != "POST":
            return route.continue_()
        ids.append(urllib.parse.parse_qs(route.request.post_data)["intent"][0])
        if len(ids) == 1:
            return held.append(route)
        route.continue_()

    page.route(SEND, on_the_way)
    box = page.locator("#say textarea")
    box.fill("The first.")
    page.locator("#say button.send").click()
    page.wait_for_function("() => document.querySelector('#say button.send').disabled")
    box.fill("The second.")
    box.press("Control+Enter")
    page.wait_for_timeout(300)
    assert len(ids) == 1
    held[0].continue_()
    page.wait_for_function("() => document.querySelectorAll('#thread li.me').length === 1 && !document.querySelector('#say button.send').disabled")
    assert box.input_value() == "The second."
    page.locator("#say button.send").click()
    page.wait_for_function("() => document.querySelectorAll('#thread li.me').length === 2")
    assert len(ids) == 2 and ids[0] != ids[1]
    page.unroute(SEND)


def test_without_script_a_page_brought_back_with_its_spent_id_does_not_swallow_a_second_send(live, browser):  # noqa: F811
    """With JavaScript off. A browser can bring a page back with Back exactly as it was, its form holding the id of a
    send that was made (the test's browser does not, so the form's body is put back by hand as that page would send
    it). The same words sent from it on purpose were taken for the first send again, and nothing came of them. Now
    the page that comes back says the message was sent, holds the words and a new id, and one more press sends them."""
    base, console = live
    ctx = browser.new_context(viewport={"width": 1280, "height": 900}, base_url=base, java_script_enabled=False)
    try:
        pg = ctx.new_page()
        pg.goto("/login")
        pg.fill("input[type=password]", PASSWORD)
        pg.press("input[type=password]", "Enter")
        pg.wait_for_url("**/waiting")
        pg.goto("/talk/helper")
        pg.locator("form.newthread button").click()
        pg.wait_for_url("**/talk/helper*t=*")
        thread = "agent/helper/" + pg.url.rsplit("=", 1)[1]
        bodies = []

        def as_the_kept_page_sends_it(route):
            if route.request.method != "POST":
                return route.continue_()
            bodies.append(route.request.post_data)
            if len(bodies) == 2:
                return route.continue_(post_data=bodies[0])     # the page brought back: the first form, with its spent id
            route.continue_()

        pg.route(SEND, as_the_kept_page_sends_it)
        pg.locator("#say textarea").fill("Said twice, on purpose.")
        pg.locator("#say button.send").click()
        pg.wait_for_selector("#thread li.me")
        pg.locator("#say textarea").fill("Said twice, on purpose.")
        pg.locator("#say button.send").click()      # from the kept page
        pg.wait_for_selector("#notice")
        assert "was already sent" in pg.locator("#notice").inner_text()
        assert pg.locator("#say textarea").input_value() == "Said twice, on purpose."
        assert pg.locator("#thread li.me").count() == 1
        pg.locator("#say button.send").click()      # one more press: the words go as a new message
        pg.wait_for_selector("#thread li.me >> nth=1")
        with console.S.pool.connection() as c:
            n = c.execute("select count(*) as n from messages where thread = %s and sender = 'owner'", (thread,)).fetchone()["n"]
        assert n == 2 and len(bodies) == 3
    finally:
        ctx.close()


def test_a_tab_from_before_sends_had_ids_cannot_send_and_keeps_its_words(live, page):  # noqa: F811
    """The script as it was released in 1.3.4 really runs here, in a tab that was open when the console changed. It
    sends without an id. The console took that send: work no receipt stands for, and a second press after a lost
    answer started the same work again. It is refused before anything is written; the old script shows the console's
    words under the box and leaves his words in it."""
    base, console = live
    old_script = (pathlib.Path(__file__).parent / "data" / "thread_page_script_1_3_4.js").read_text(encoding="utf-8")
    now, scripts = console.VERSION, re.compile(r".*/static/app\.js.*")
    page.route(scripts, lambda route: route.fulfill(status=200, content_type="application/javascript", body=old_script)
               if "v=1.3.4-as-it-was" in route.request.url else route.continue_())
    console.VERSION = "1.3.4-as-it-was"
    box = page.locator("#say textarea")
    try:
        thread = room(console, page, base)          # the page as the old console gave it, with the old script
        page.wait_for_function("() => !!document.querySelector('script[src$=\"v=1.3.4-as-it-was\"]')")
        page.evaluate("() => { document.getElementById('thread').dataset.cursor = ''; }")      # as that page had it, of an empty thread
        box.fill("Restart the report.")             # (with words in its box that script never loads itself again)
    finally:
        console.VERSION = now                       # the console is changed under the open tab
    for _press in (1, 2):
        with page.expect_response(SEND) as answer:
            page.locator("#say button[type=submit]").click()
        assert answer.value.status == 409 and "intent=" not in (answer.value.request.post_data or "")
        page.wait_for_function("() => { const p = document.getElementById('pending'); return !p.hidden && p.textContent.includes('was loaded before'); }")
        assert box.input_value() == "Restart the report."
        with console.S.pool.connection() as c:
            assert c.execute("select count(*) as n from messages where thread = %s", (thread,)).fetchone()["n"] == 0
            assert c.execute("select count(*) as n from jobs where kind = 'talk' and payload->>'thread' = %s", (thread,)).fetchone()["n"] == 0
    page.unroute(scripts)
