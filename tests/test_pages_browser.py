# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The console's pages driven in a real browser. Every review from 0.9.90 on found that no test ran the page's
script: a line of it could be taken out and the suite still passed. These tests press what a person presses.

They need the `playwright` package and its Chromium (`requirements-dev.txt`; `python -m playwright install chromium`).
Where either is missing the tests are skipped, and they say so."""
import os
import pathlib
import secrets
import socket
import threading
import time

import pytest

sync_api = pytest.importorskip("playwright.sync_api", reason="the browser tests need the playwright package")

from sutradhar_db import signing, store   # noqa: E402

FIELDS = {"status": "waiting-owner", "lane": "web", "asked": "2026-12-03", "source": "test", "ask": "A question",
          "done_means": "It is answered", "next_step": "The owner says which", "waiting_on": "owner", "due": "", "evidence": []}
PASSWORD = "a long password"
ROWS = (("T-8001", "web", "waiting-owner", "Choose the paper for the brochure"),
        ("T-8002", "web", "waiting-owner", "Name the launch day"),
        ("T-8003", "money", "waiting-owner", "Approve the quarter's budget"),
        ("T-8004", "ops", "open", "Renew the storage plan"),
        ("T-8005", "money", "waiting-owner", "The filing: do it yourself, or use the agency?"))
CHOICES = {"T-8005": "Do it myself | Use the agency"}


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    """A console that listens on this machine, with its own database, an owner who has signed up and a few tickets."""
    import httpx
    import uvicorn
    tag = secrets.token_hex(4)
    db = f"sutradhar_test_{tag}"
    root = tmp_path_factory.mktemp("browser")
    (root / "data" / "agents").mkdir(parents=True)
    (root / "data" / "agents" / "helper.md").write_text(
        '---\nname: helper\ntitle: "A test agent"\ncli: claude\nrunner: runner-t\n---\nYou help.\n', encoding="utf-8")
    (root / "data" / "agents" / "lead.md").write_text(          # a chief, so that an answer has someone to go to
        '---\nname: lead\ntitle: "The chief"\ncli: claude\nrunner: runner-t\nchief: true\n---\nYou lead.\n', encoding="utf-8")
    from conftest import made_in_the_cluster
    with made_in_the_cluster(db) as (patch, logins):        # put back and dropped when it ends, however it ends (1.3.5)
        for key, value in dict(NG_NEXT_SUTRADHAR_KEYS=str(root / "keys"), NG_NEXT_SUTRADHAR_CONF=str(root / "conf"),
                               NG_NEXT_SUTRADHAR_DATA=str(root / "data"), NG_NEXT_SUTRADHAR_DB=db,
                               NG_NEXT_SUTRADHAR_MEMORY="0").items():
            patch.setenv(key, value)
        store.init_db(db)
        store.migrate(db)
        patch.setattr(signing, "db_role", lambda name: f"sut_t{tag}_" + name.replace("-", "_"))
        made = []
        for name, kind, relay in (("console", "script", True), ("owner", "owner", False)):
            w = signing.create_writer(name)
            logins.append(w.role)
            store.register_writer(db, w.name, w.key_id, w.public_bytes, kind, w.role, w.password, True, relay)
            made.append(w)
        for name in ("helper", "lead"):
            agent = signing.create_writer(name, with_login=False)
            store.register_writer(db, agent.name, agent.key_id, agent.public_bytes, "agent")
        from sutradhar_console import app as console
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        server = uvicorn.Server(uvicorn.Config(console.app, host="127.0.0.1", port=port, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started, "the console did not start"
            base = f"http://127.0.0.1:{port}"
            with console.S.pool.connection() as c:
                for tid, lane, status, title in ROWS:
                    store.append(c, made[1], tid, "ticket.created",
                                 {"fields": {**FIELDS, "id": tid, "lane": lane, "status": status, "title": title,
                                             "waiting_on": "owner" if status == "waiting-owner" else "",
                                             **({"choices": CHOICES[tid]} if tid in CHOICES else {})}})
            code = (root / "conf" / "console-setup-code").read_text().strip()
            assert httpx.post(base + "/setup", data={"code": code, "password": PASSWORD}).status_code in (200, 303)
            yield base, console
        finally:                        # the console stops before its database is dropped
            server.should_exit = True
            thread.join(15)
            getattr(console, "stop_workers", lambda: None)()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:                                   # the package is here and its browser is not
            pytest.skip(f"no Chromium for playwright on this machine: {str(e).splitlines()[0]}")
        yield b
        b.close()


@pytest.fixture()
def page(live, browser):
    base, _ = live
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, base_url=base)
    pg = ctx.new_page()
    pg.goto("/login")
    pg.fill("input[type=password]", PASSWORD)
    pg.press("input[type=password]", "Enter")
    pg.wait_for_url("**/waiting")
    yield pg
    ctx.close()


def status_of(console, tid):
    with console.S.pool.connection() as c:
        return c.execute("select status from tickets where id = %s", (tid,)).fetchone()["status"]


def no_sideways_scroll(pg):
    return pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_sending_needs_words_and_a_close_needs_one_tap(live, page):
    """What the owner met on 15 Dec 2026: a tap on "Already done" answered "Say something first". An answer is his
    words, so an empty one is refused and nothing changes; a close is one tap, the row says what became of it and
    how many are left, and the counts at the top and in the sidebar go down by one."""
    _, console = live
    left = int(page.inner_text("#left"))
    row = page.locator('details.wrow[data-ticket="T-8001"]')
    page.locator("details.lane", has=row).evaluate("d => { d.open = true; }")
    row.locator("summary h3").first.click()
    row.get_by_role("button", name="Send answer").click()
    result = row.locator(".result")
    result.wait_for(state="visible")
    assert "Say something first" in result.inner_text()
    assert int(page.inner_text("#left")) == left and status_of(console, "T-8001") == "waiting-owner"
    row.get_by_role("button", name="Already done, close it").click()
    page.wait_for_function("(n) => parseInt(document.getElementById('left').textContent, 10) === n", arg=left - 1)
    said = result.inner_text()
    assert "Closed as done." in said and f"{left - 1} left for you." in said
    assert status_of(console, "T-8001") == "done"
    assert not row.get_by_role("button", name="Already done, close it").is_visible()       # a row that was answered offers nothing more


def test_the_find_box_shows_the_one_row_whatever_group_it_is_in(live, page):
    """The find box is how one item is reached among many. It takes a word or a ticket's number, and shows the rows
    that match in one list, whatever group they stand in (1.1.2)."""
    budget = page.locator('details.wrow[data-ticket="T-8003"]')
    other = page.locator('details.wrow[data-ticket="T-8002"]')
    page.fill("#filter", "budget")
    budget.wait_for(state="visible")
    assert not other.is_visible() and "Showing 1 of" in page.inner_text("#wshown")
    page.fill("#filter", "8002")
    other.wait_for(state="visible")
    assert not budget.is_visible()
    page.fill("#filter", "no such words here")
    page.locator("#wnone").wait_for(state="visible")
    page.get_by_role("button", name="Show everything").click()
    page.wait_for_function("document.getElementById('wshown').hidden")
    assert no_sideways_scroll(page)


def test_a_ticket_leads_back_to_the_place_it_is_in(live, page):
    """15 Dec 2026: every ticket's page read "Waiting on you" at the top. A ticket an agent holds is reached from
    the Work page, opens with where it stands, and leads back to Work."""
    page.get_by_role("link", name="Work").first.click()
    page.wait_for_url("**/work")
    assert no_sideways_scroll(page)
    page.get_by_role("link", name="Renew the storage plan").click()
    page.wait_for_url("**/ticket/T-8004")
    assert "Where it stands" in page.inner_text("main") and no_sideways_scroll(page)
    assert page.locator('button[value="answer"]').count() == 0
    page.locator(".crumb a").click()
    page.wait_for_url("**/work")
    page.get_by_role("link", name="Finished").click()
    page.wait_for_url("**/finished")
    assert "Choose the paper for the brochure" in page.inner_text("main") or "Finished" in page.inner_text("h1")
    assert no_sideways_scroll(page)


def test_a_fixed_answer_is_one_tap(live, page):
    """A question with fixed answers is answered by a tap on one of them: no box to fill, the row says it was sent
    and how many are left, and the ticket holds that answer as the owner's words."""
    _, console = live
    left = int(page.inner_text("#left"))
    row = page.locator('details.wrow[data-ticket="T-8005"]')
    assert page.locator("details.lane.tap", has=row).count() == 1                  # it stands under "One tap", open
    row.locator("summary h3").first.click()
    row.get_by_role("button", name="Use the agency").click()
    page.wait_for_function("(n) => parseInt(document.getElementById('left').textContent, 10) === n", arg=left - 1)
    assert f"{left - 1} left for you." in row.locator(".result").inner_text()
    with console.S.pool.connection() as c:
        said = c.execute("select payload->>'note' as note from events where ticket_id = 'T-8005' and kind = 'ticket.changed' "
                         "order by seq desc limit 1").fetchone()["note"]
        assert said == "Use the agency" and status_of(console, "T-8005") == "open"


def test_later_is_one_tap_and_the_row_goes_under_later(live, page):
    """Later takes a row off the list with one tap: the count goes down, the row says it is put off, and after a
    reload it stands under Later with the way to bring it back."""
    left = int(page.inner_text("#left"))
    row = page.locator('details.wrow[data-ticket="T-8002"]')
    page.locator("details.lane", has=row).evaluate("d => { d.open = true; }")
    row.locator("summary h3").first.click()
    row.get_by_role("button", name="Later").click()
    page.wait_for_function("(n) => parseInt(document.getElementById('left').textContent, 10) === n", arg=left - 1)
    assert "Put off." in row.locator(".result").inner_text()
    page.reload()
    later = page.locator("details.lane.later")
    assert later.locator('details.wrow[data-ticket="T-8002"]').count() == 1 and int(page.inner_text("#left")) == left - 1
    later.evaluate("d => { d.open = true; }")
    later.locator('details.wrow[data-ticket="T-8002"] summary h3').first.click()
    later.locator('details.wrow[data-ticket="T-8002"]').get_by_role("button", name="Bring back").click()
    page.wait_for_function("(n) => parseInt(document.getElementById('left').textContent, 10) === n", arg=left)


def test_his_words_on_a_ticket_his_agents_hold_are_sent_from_its_page(live, page):
    """15 Dec 2026: he typed "yes make it live" on a ticket his agents held and the page had no button that sent it.
    The page's first button sends his words to an agent; the page then says who has it."""
    base, console = live
    page.goto(base + "/ticket/T-8004")
    assert "Nothing is asked of you" not in page.inner_text("main")
    page.locator('textarea[name="text"]').fill("yes, renew it")
    page.get_by_role("button", name="Start it now").click()
    page.wait_for_function("() => document.querySelector('main').innerText.includes('Lead has it now')")
    # work on it waits now: the box is folded behind one line, and opens when he wants to say more (1.3.3)
    assert page.get_by_role("button", name="Tell the agents").count() == 0 and no_sideways_scroll(page)
    page.locator("details.saymore > summary").click()
    assert page.get_by_role("button", name="Tell the agents").count() == 1 and page.locator('textarea[name="text"]').is_visible()
    with console.S.pool.connection() as c:
        job = c.execute("select agent, payload->>'instruction' as said from jobs where ticket_id = 'T-8004' and state = 'queued'").fetchone()
        assert job["agent"] == "lead" and "yes, renew it" in job["said"] and status_of(console, "T-8004") == "open"


def test_a_stuck_ticket_is_closed_or_started_where_it_stands_on_the_work_page(live, page):
    """16 Dec 2026: he had eleven finished tickets to close from the Work page, each two taps and a page away. A
    stuck row carries both buttons and acts in place: the row says what became of the ticket, the counts follow, and
    the page stays where it is."""
    base, console = live
    with console.S.pool.connection() as c:
        for tid, title in (("T-8006", "The release that went out last week"), ("T-8007", "Patch the two hosts"),
                           ("T-8008", "The fix an agent will ask about"), ("T-8009", "The release that went out today")):
            store.append(c, console.S.owner, tid, "ticket.created",
                         {"fields": {**FIELDS, "id": tid, "lane": "ops", "status": "open", "title": title, "waiting_on": ""}})
    store.admin_psql("update sutradhar.tickets set updated_at = now() - interval '9 days' where id in ('T-8006', 'T-8007', 'T-8008')",
                     os.environ["NG_NEXT_SUTRADHAR_DB"])
    page.goto(base + "/work")
    done, go = page.locator('.card.wk[data-ticket="T-8006"]'), page.locator('.card.wk[data-ticket="T-8007"]')
    total, stuck = int(page.inner_text("#wtotal")), int(page.inner_text("#wstuck"))
    tab = page.locator('.tabs3 a[href="/work"] b')
    assert done.get_by_role("button").count() == 2 and int(tab.inner_text()) == total and no_sideways_scroll(page)
    done.get_by_role("button", name="Already done, close it").click()
    page.wait_for_function("() => document.querySelector('.card.wk[data-ticket=\"T-8006\"] .result').innerText.includes('Closed as done')")
    assert page.url.endswith("/work") and done.get_by_role("button").count() == 0
    assert int(page.inner_text("#wtotal")) == total - 1 and int(page.inner_text("#wstuck")) == stuck - 1
    assert int(tab.inner_text()) == total - 1 and not done.locator(".needs").is_visible()
    assert status_of(console, "T-8006") == "done"
    go.get_by_role("button", name="Start it now").click()
    page.wait_for_function("() => document.querySelector('.card.wk[data-ticket=\"T-8007\"] .result').innerText.includes('Started')")
    assert page.url.endswith("/work") and int(page.inner_text("#wtotal")) == total - 1 and int(page.inner_text("#wstuck")) == stuck - 2
    with console.S.pool.connection() as c:
        job = c.execute("select agent from jobs where ticket_id = 'T-8007' and state = 'queued'").fetchone()
        assert job["agent"] == "lead" and status_of(console, "T-8007") == "open"
    assert no_sideways_scroll(page)
    # 1.0.5: the row is older than its ticket. Someone else has turned it into a question for him since the page
    # was drawn; his closing from the row is not taken, the row says why, and its buttons stay.
    asked = page.locator('.card.wk[data-ticket="T-8008"]')
    with console.S.pool.connection() as c:
        store.append(c, console.S.console, "T-8008", "ticket.changed", {"set": {
            "status": "waiting-owner", "waiting_on": "owner", "next_step": "Ship it, yes or no"}, "note": "A question for him."})
    asked.get_by_role("button", name="Already done, close it").click()
    page.wait_for_function("() => document.querySelector('.card.wk[data-ticket=\"T-8008\"] .result').innerText.includes('was not closed')")
    assert status_of(console, "T-8008") == "waiting-owner" and asked.get_by_role("button").count() == 2
    assert asked.get_by_role("button", name="Already done, close it").is_enabled() and no_sideways_scroll(page)
    assert int(page.inner_text("#wtotal")) == total - 1
    # 1.0.6: a ticket that is moving is closed from its row too. It has the one button; the moving count follows
    # and the stuck one does not.
    fresh = page.locator('.card.wk[data-ticket="T-8009"]')
    moving_n, stuck_n = int(page.inner_text("#wmoving")), int(page.inner_text("#wstuck"))
    assert fresh.get_by_role("button").count() == 1 and "stuck" not in (fresh.get_attribute("class") or "")
    fresh.get_by_role("button", name="Already done, close it").click()
    page.wait_for_function("() => document.querySelector('.card.wk[data-ticket=\"T-8009\"] .result').innerText.includes('Closed as done')")
    assert page.url.endswith("/work") and status_of(console, "T-8009") == "done"
    assert int(page.inner_text("#wmoving")) == moving_n - 1 and int(page.inner_text("#wstuck")) == stuck_n
    assert int(page.inner_text("#wtotal")) == total - 2 and int(tab.inner_text()) == total - 2 and no_sideways_scroll(page)
    page.goto(base + "/finished")
    assert "The release that went out last week" in page.inner_text("main")


def test_finished_work_is_found_and_opened_on_a_phone(live, page, tmp_path, monkeypatch):
    """1.0.7: the test he set: open Finished, see the brochure, open it. And every row of the page is a card: 1.0.6 took
    away a style this page still used, and its rows ran together as underlined text; only the Work page was looked at."""
    base, console = live
    monkeypatch.setattr(console.files, "home", lambda: tmp_path)
    monkeypatch.setattr(console.results, "can_draw", lambda: False)
    folder = tmp_path / "Client Work"
    folder.mkdir()
    pdf, pic = folder / "brochure ivory.pdf", folder / "plan.png"
    pdf.write_bytes(b"%PDF-1.1 made for a test")
    pic.write_bytes(bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000" "1f15c4890000000d49444154789c6360606060000000050001a5f645400000000049454e44ae426082"))
    with console.S.pool.connection() as c:
        store.append(c, console.S.console, "T-8030", "ticket.created", {"fields": {
            **FIELDS, "id": "T-8030", "lane": "content", "status": "open", "title": "A client's brochure", "waiting_on": ""}})
        store.append(c, console.S.console, "T-8030", "ticket.changed", {"set": {"status": "done", "evidence": [str(pdf), str(pic)]}, "note": "Built"})
        from sutradhar_db import signing
        store.say(c, signing.load_writer("helper"), "owner", "agent/helper",
                  f"Your brochure is ready.\n\nSend it when you like.\n\n- `~/Client Work/brochure ivory.pdf`\n- `~/bin/tool --out /tmp/x.pdf`\n- `~/run.sh a/b.pdf`\n- `~/bin/tool in.txt`\n- `~/docs/plan final.pdf`\n- `~/My Work/notes of the year/final`")
    page.goto(base + "/finished")
    row = page.locator('.card.fin[data-ticket="T-8030"]')
    assert row.is_visible() and row.evaluate("e => getComputedStyle(e).display") == "block" and no_sideways_scroll(page)
    assert row.locator(".fcard").count() == 2 and row.locator(".fkind").inner_text() == "PDF"
    href = row.locator(".fcard").first.get_attribute("href")
    assert page.request.get(base + href).body().startswith(b"%PDF")
    # in the thread: the files stand under the first words; a path with spaces is a link, a command and a folder are not
    page.goto(base + "/talk/helper")
    said = page.locator("#thread > li.them").last
    assert said.locator(".md > p + .fcards .fcard").count() == 1
    assert said.evaluate("li => li.querySelector('.md').children[1].className") == "fcards"
    assert said.locator("li a.filelink").count() == 2 and said.locator("li .exact.place").count() == 1
    assert "brochure%20ivory.pdf" in said.locator("li a.filelink").first.get_attribute("href") and no_sideways_scroll(page)
    page.goto(base + "/versions")
    assert page.locator("details.ver").count() >= 1 and page.locator(".ver.on .chip").count() == 1 and no_sideways_scroll(page)
    page.locator("details.ver").first.locator("summary").click()
    assert page.locator("details.ver").first.locator(".vbody").is_visible()
    page.goto(base + "/settings")
    page.locator("a.vline").click()
    page.wait_for_url("**/versions")


def order_of(pg):
    """The tickets in sight, top to bottom, as the page draws them."""
    return pg.evaluate("""() => Array.from(document.querySelectorAll('#wlist details.wrow, #wlist div.card.wk'))
        .filter(r => r.offsetParent && !r.hidden).sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top)
        .map(r => r.dataset.ticket)""")


def test_every_list_is_sorted_both_ways_and_narrowed(live, page):
    """16 Dec 2026: the owner asked where sorting and filtering had gone. 0.9.99 took them out with a row of marks
    that did not fit a phone. Each of the three lists has them again, in one menu: by the day a ticket was created,
    its last change, its due date, urgency and number, each way; and to one kind, area or agent."""
    base, console = live
    made = (("T-8101", "web", "waiting-owner", "", "", 9, 1), ("T-8102", "money", "waiting-owner", "2030-02-01", "", 3, 5),
            ("T-8103", "web", "waiting-owner", "2030-01-01", "urgent", 6, 3), ("T-8111", "ops", "open", "", "", 8, 7),
            ("T-8112", "web", "open", "", "", 2, 1), ("T-8113", "ops", "open", "", "urgent", 4, 2),
            ("T-8121", "web", "done", "", "", 7, 1), ("T-8122", "ops", "done", "", "", 5, 4), ("T-8123", "web", "dropped", "", "", 1, 1))
    with console.S.pool.connection() as c:
        for tid, lane, status, due, priority, _, _ in made:
            store.append(c, console.S.owner, tid, "ticket.created", {"fields": {
                **FIELDS, "id": tid, "lane": lane, "status": status, "title": f"Sorted {tid}", "due": due, "priority": priority,
                "waiting_on": "owner" if status == "waiting-owner" else "", "evidence": ["seen"] if status in ("done", "dropped") else []}})
        store.append(c, signing.load_writer("helper"), "T-8112", "ticket.note", {"text": "On it."})
        store.append(c, console.S.console, "T-8199", "ticket.imported", {"fields": {
            **FIELDS, "id": "T-8199", "title": "Sorted, brought in", "lane": "web", "asked": "2020-05-01"}, "file": {"name": "old.md", "text": ""}})
    for tid, *_, created, moved in made:
        store.admin_psql(f"update sutradhar.tickets set created_at = now() - interval '{created} days', "
                         f"updated_at = now() - interval '{moved} days' where id = '{tid}'", os.environ["NG_NEXT_SUTRADHAR_DB"])
    mine = lambda: [t for t in order_of(page) if t.startswith("T-81")]                            # noqa: E731

    def sort(by):
        page.select_option("#lsort", by)

    def way(name):
        page.locator("#ldir button", has_text=name).click()

    page.goto(base + "/waiting")
    assert page.locator("#lflat").is_hidden() and page.locator("#wshown").is_hidden() and not page.locator(".lpanel").is_visible()
    groups = page.evaluate("Array.from(document.querySelectorAll('#wlist details.lane')).map(d => [d.className, d.open, d.querySelectorAll('.wrow').length])")
    page.get_by_text("Sort and filter").click()
    assert page.locator(".lpanel").is_visible() and page.locator("#ldir").is_hidden() and no_sideways_scroll(page)
    sort("created")
    assert mine() == ["T-8102", "T-8103", "T-8101", "T-8199"]             # newest first; one brought in is as old as its ask
    assert "Sorted by created, newest first." in page.inner_text("#wshown") and no_sideways_scroll(page)
    way("Oldest first")
    assert mine() == ["T-8199", "T-8101", "T-8103", "T-8102"]
    sort("moved")
    assert mine()[:1] == ["T-8199"] and mine()[1:] == ["T-8101", "T-8103", "T-8102"]
    sort("due")
    assert order_of(page)[:2] == ["T-8103", "T-8102"]
    way("Latest first")
    assert order_of(page)[:2] == ["T-8102", "T-8103"]                                    # no due date: last both ways
    sort("urgent")
    assert order_of(page)[0] == "T-8103"
    way("Least urgent first")
    assert order_of(page)[-1] == "T-8103"
    sort("num")
    assert mine() == ["T-8101", "T-8102", "T-8103", "T-8199"]
    way("Highest first")
    assert mine() == ["T-8199", "T-8103", "T-8102", "T-8101"]
    page.select_option("#lshow", "lane:money")
    assert mine() == ["T-8102"] and "Money. Sorted by ticket number, highest first." in page.inner_text("#wshown")
    # every visit begins in the groups, with all of it: no choice made before takes them away (1.1.5)
    stands = "Array.from(document.querySelectorAll('#wlist details.lane')).map(d => [d.className, d.open, d.querySelectorAll('.wrow').length])"
    page.evaluate("localStorage.setItem('sort:waiting', 'num.down')")                     # as 1.1.2 left it on his devices
    page.reload()
    assert page.locator("#lflat").is_hidden() and groups == page.evaluate(stands) and page.input_value("#lshow") == "all"
    assert page.evaluate("localStorage.getItem('sort:waiting')") is None
    page.get_by_text("Sort and filter").click()
    assert page.locator("#larea").is_hidden()                                            # nothing chosen: it is in areas already
    # sorted, with the areas kept: each area's rows in the order, the area of the first row first
    sort("num")
    way("Highest first")
    page.get_by_label("Keep areas together").check()
    heads = lambda: page.evaluate("Array.from(document.querySelectorAll('#lflat .byarea')).filter(s => s.offsetParent)"      # noqa: E731
                                  ".map(s => [s.querySelector('h2').firstChild.textContent, +s.querySelector('.acount').textContent,"
                                  " Array.from(s.querySelectorAll('.wrow')).filter(r => !r.hidden).map(r => r.dataset.ticket).filter(t => t.startsWith('T-81'))])")
    at = [h for h in heads() if h[2]]
    assert [(h[0], h[2]) for h in at] == [("Web", ["T-8199", "T-8103", "T-8101"]), ("Money", ["T-8102"])], at
    assert all(h[1] >= len(h[2]) for h in at) and "highest first, in each area." in page.inner_text("#wshown") and no_sideways_scroll(page)
    page.select_option("#lshow", "lane:money")
    assert [h[0] for h in heads()] == ["Money"] and mine() == ["T-8102"]
    page.select_option("#lshow", "all")
    page.get_by_label("Keep areas together").uncheck()
    assert heads() == [] and mine() == ["T-8199", "T-8103", "T-8102", "T-8101"] and page.locator("#lflat .byarea").count() == 0
    page.keyboard.press("Escape")
    page.get_by_role("button", name="Reset").click()
    assert page.locator("#lflat").is_hidden() and page.locator("#wshown").is_hidden()
    assert groups == page.evaluate("Array.from(document.querySelectorAll('#wlist details.lane')).map(d => [d.className, d.open, d.querySelectorAll('.wrow').length])")
    page.goto(base + "/work")
    line = page.locator('.card.wk[data-ticket="T-8111"] .inflat')
    assert line.count() == 1 and not line.is_visible()                  # under its area's heading a row does not repeat it
    page.get_by_text("Sort and filter").click()
    sort("created")
    assert line.is_visible() and "created 8 days ago" in line.inner_text()
    assert mine() == ["T-8112", "T-8113", "T-8111"]
    way("Oldest first")
    assert mine() == ["T-8111", "T-8113", "T-8112"] and no_sideways_scroll(page)
    # a ticket opened from the list leads back to the list as it was left; a tab opens it afresh
    page.keyboard.press("Escape")
    for back in (lambda: page.locator(".crumb a").click(), lambda: page.go_back()):
        page.locator('.card.wk[data-ticket="T-8113"] a').first.click()
        page.wait_for_url("**/ticket/T-8113")
        back()
        page.wait_for_url("**/work")
        assert mine() == ["T-8111", "T-8113", "T-8112"] and page.input_value("#lsort") == "created"
    page.goto(base + "/work")
    assert page.locator("#lflat").is_hidden() and page.input_value("#lsort") == ""
    page.get_by_text("Sort and filter").click()
    sort("created")
    page.select_option("#lshow", "stuck")
    assert mine() == ["T-8111"]
    page.select_option("#lshow", "agent:helper")
    assert mine() == ["T-8112"]
    page.keyboard.press("Escape")
    assert not page.locator(".lpanel").is_visible()
    # a row closed while the list is sorted takes its count from the area it belongs to
    web = "Array.from(document.querySelectorAll('#wlist details.lane')).filter(d => d.querySelector('h2').textContent === 'Web').map(d => d.querySelector('.lcount').textContent)[0]"
    before = int(page.evaluate(web))
    page.locator('.card.wk[data-ticket="T-8112"]').get_by_role("button", name="Already done, close it").click()
    page.wait_for_function("() => document.querySelector('.card.wk[data-ticket=\"T-8112\"] .result').innerText.includes('Closed as done')")
    assert int(page.evaluate(web)) == before - 1 and "Showing 0 of" in page.inner_text("#wshown")
    page.get_by_role("button", name="Reset").click()
    page.goto(base + "/finished")
    page.get_by_text("Sort and filter").click()
    assert page.locator('#lsort option[value="due"]').count() == 0
    sort("created")
    assert [t for t in mine() if t in ("T-8121", "T-8122")] == ["T-8122", "T-8121"]
    sort("moved")
    assert [t for t in mine() if t in ("T-8121", "T-8122")] == ["T-8121", "T-8122"] and no_sideways_scroll(page)
    page.keyboard.press("Escape")
    page.fill("#filter", "8123")                                                        # folded, and found where it stands
    assert mine() == ["T-8123"] and page.locator("details.lane.keep").get_attribute("open") is not None
    page.fill("#filter", "no such words here")
    page.locator("#wnone").wait_for(state="visible")
    page.get_by_role("button", name="Reset").click()
    assert page.locator("details.lane.keep").get_attribute("open") is None


def test_one_card_for_a_job_is_answered_once_in_the_thread_and_on_waiting(live, page):
    """1.1.3: the steps of one job stand on one card. A step unticked is left out; what he typed stays when the card
    grows under him; his yes starts one step for the rest."""
    from sutradhar_agent import gate
    base, console = live
    helper = signing.load_writer("helper")

    def ask(job, command, **more):
        typ, summary, detail = gate.classify("Bash", {"command": command})
        d = {"type": typ, "summary": summary, "detail": detail, "fingerprint": gate.fingerprint(typ, detail), "job": str(job), "cwd": "/srv", **more}
        return console.gate_decision("helper", d, typ, d["fingerprint"], str(job), None, ahead=bool(more))["approval"]

    def running(words):
        with console.S.pool.connection() as c:
            jid = store.enqueue_job(c, "owner", "call", agent="helper", payload={"instruction": words, "reply_thread": "agent/helper"})
            c.execute("update jobs set state = 'claimed', claimed_by = 'runner-t', claimed_at = now(), heartbeat_at = now() where id = %s", (jid,))
            store.say(c, helper, "owner", "agent/helper", "On it.")
        return jid
    job = running("Publish the site")
    aid = ask(job, "git push origin main")
    ask(job, "ssh web1 'sudo systemctl restart shop'", why="so the new code runs")
    page.goto(base + "/talk/helper")
    card = page.locator(f"#approval-{aid}")
    assert card.locator(".jobstep").count() == 2 and "needs your yes for 2 steps of one job" in card.inner_text() and no_sideways_scroll(page)
    card.locator("textarea").fill("only after the tests pass")
    card.locator('input[name="acts"]').nth(1).uncheck()
    ask(job, "rm -rf /srv/old-build", why="it is in the way")
    page.wait_for_function("(id) => document.querySelectorAll('#approval-' + id + ' .jobstep').length === 3", arg=aid)
    assert card.locator("textarea").input_value() == "only after the tests pass"
    # the step that came while he was reading is not ticked, and the card says so: his yes is for what he has seen
    assert [x.is_checked() for x in card.locator('input[name="acts"]').all()] == [True, False, False]
    assert "A step was added while you had this card open" in card.inner_text() and card.locator(".jobstep.late").count() == 1
    ask(job, "rm -rf /srv/older-build", why="in the way too")
    page.wait_for_function("(id) => document.querySelectorAll('#approval-' + id + ' .jobstep').length === 4", arg=aid)
    assert [x.is_checked() for x in card.locator('input[name="acts"]').all()] == [True, False, False, False]
    assert "Steps were added" in card.inner_text() and card.locator(".jobstep.late").count() == 2 and card.locator(".grown").count() == 1
    card.locator('input[name="acts"]').nth(2).check()
    card.locator(".cmd summary").first.click()
    assert "git push origin main" in card.locator(".cmd pre").first.inner_text() and no_sideways_scroll(page)
    card.get_by_role("button", name="Approve").click()
    page.wait_for_function("(id) => document.querySelectorAll('#approval-' + id + ' .jobstep').length === 2", arg=aid)
    card.get_by_role("button", name="Approve again").click()
    page.wait_for_function("(id) => document.getElementById('approval-' + id).innerText.includes('The steps run next')", arg=aid)
    assert "You left out" in card.inner_text() and "only after the tests pass" in card.inner_text()
    with console.S.pool.connection() as c:
        steps = c.execute("select payload->>'instruction' as said from jobs where payload->>'approval' = %s", (aid,)).fetchall()
        assert len(steps) == 1 and "these 2 steps" in steps[0]["said"] and "systemctl" not in steps[0]["said"]
        c.execute("update jobs set state = 'cancelled', finished_at = now() where state in ('queued', 'claimed') and agent = 'helper'")
    # and on Waiting on you, where the form is sent as a page
    job = running("Clean up")
    aid = ask(job, "rm -rf /srv/one")
    ask(job, "rm -rf /srv/two")
    page.goto(base + "/waiting")
    card = page.locator(f"#approval-{aid}")
    card.locator('input[name="acts"]').nth(0).uncheck()
    ask(job, "rm -rf /srv/three")                          # added after the page was drawn: the press is not counted, and it says so
    card.get_by_role("button", name="Approve").click()
    page.wait_for_load_state()
    assert "Not counted: this card changed" in card.inner_text() and card.locator(".jobstep").count() == 3
    # what came since is marked and not ticked, so that the next press is for what he had read (the review of 1.1.7)
    assert [card.locator('input[name="acts"]').nth(i).is_checked() for i in range(3)] == [False, True, False]       # and what he had unticked stays so
    assert card.locator(".jobstep.late").count() == 1 and "/srv/three" in card.locator(".jobstep.late").text_content()
    card.get_by_role("button", name="Approve").click()
    page.wait_for_load_state()
    assert page.locator(f"#approval-{aid} .jobsteps").count() == 0 and "/srv/two" in page.locator(f"#approval-{aid}").inner_text()
    with console.S.pool.connection() as c:
        c.execute("update approvals set state = 'withdrawn', decided_at = now() where state = 'pending'")
        c.execute("update jobs set state = 'cancelled', finished_at = now() where state in ('queued', 'claimed') and agent = 'helper'")


def test_agents_and_threads_move_up_by_themselves(live, page):
    """1.1.6: the last active first, in both lists, while the page stands open."""
    base, console = live
    for n in ("alpha", "beta"):
        (pathlib.Path(os.environ["NG_NEXT_SUTRADHAR_DATA"]) / "agents" / f"{n}.md").write_text(f"---\nname: {n}\ntitle: T\nrunner: runner-t\n---\nHelps.\n", encoding="utf-8")
    for t in ("aaaaaaaa", "bbbbbbbb"):                  # each in a transaction of its own: its time is the message's
        with console.S.pool.connection() as c:
            c.execute("insert into threads (name, agent) values (%s, 'alpha')", (f"agent/alpha/{t}",))
            store.say(c, console.S.owner, "alpha", f"agent/alpha/{t}", f"Thread {t[0]}.")
    with console.S.pool.connection() as c:
        store.say(c, console.S.owner, "beta", "agent/beta", "Beta, hello.")
    agents = "Array.from(document.querySelectorAll('nav.agents a.row')).map(r => r.dataset.agent).filter(n => n === 'alpha' || n === 'beta').join()"
    threads = "Array.from(document.querySelectorAll('#threadlist .th b')).map(b => b.textContent).slice(0, 2).join()"
    page.set_viewport_size({"width": 1280, "height": 900})                                  # on a phone both are in drawers
    page.goto(base + "/talk/alpha?t=aaaaaaaa")
    assert page.evaluate(agents) == "beta,alpha" and page.evaluate(threads) == "Thread b.,Thread a."
    with console.S.pool.connection() as c:
        store.say(c, console.S.owner, "alpha", "agent/alpha/aaaaaaaa", "And again.")
    page.wait_for_function(f"() => {threads} === 'Thread a.,Thread b.'")                   # by itself, in seconds
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")                  # the sidebar asks every 15 s
    page.wait_for_function(f"() => {agents} === 'alpha,beta'")
    page.goto(base + "/waiting")
    page.locator('nav.agents a.row[data-agent="alpha"]').click()                            # the row opens the active thread
    page.wait_for_url("**/talk/alpha?t=aaaaaaaa")
    page.locator('nav.agents a.row[data-agent="beta"]').click()
    page.wait_for_url("**/talk/beta")


def test_a_tap_on_a_tag_narrows_the_list_names_it_and_leaves_the_card_shut(live, page):
    """1.2.8: a tag narrowed the list, and the line above it said "Everything" (seen on the page, not by a test)."""
    page.evaluate("document.querySelectorAll('details.lane').forEach(d => { d.open = true; })")
    page.locator('.chip.pick[data-show="lane:money"]').first.click()
    assert ": Money." in page.inner_text("#wshown") and page.input_value("#lshow") == "lane:money"
    assert page.locator("details.wrow[open]").count() == 0
    assert set(page.eval_on_selector_all("details.wrow:not([hidden])", "rs => rs.map(r => r.dataset.lane)")) == {"money"}
    page.locator("#lreset").click()
    page.locator('.chip.pick[data-show="nodate"]').first.click()
    assert ": No date." in page.inner_text("#wshown")


def test_a_ticket_the_chief_has_says_so_on_its_page_and_on_work(live, page, monkeypatch):
    """Work that ended without saying where its ticket stands goes to the chief first (1.3.2): the two places the owner
    would look say who has it and that nothing is asked of him, on a phone too."""
    _, console = live
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_ENDED_WORK_TO_CHIEF", "yes")
    monkeypatch.setitem(console.SEEN, "runner-t", time.time())
    tid = "T-8011"
    with console.S.pool.connection() as c:
        store.append(c, console.S.owner, tid, "ticket.created", {"fields": {**FIELDS, "id": tid, "lane": "ops", "status": "open",
                     "title": "Nightly copies of the photo store", "waiting_on": ""}})
        jid = store.enqueue_job(c, "owner", "call", agent="helper", ticket=tid, runner="runner-t", payload={"instruction": "x"})
        c.execute("update jobs set state = 'done', claimed_at = now(), finished_at = now() where id = %s", (jid,))
        assert console.outcome_back(c, jid, "done", {"said": "The first copy runs tonight."}) == []
    has = "Lead, the chief, has it: the work on it ended without saying whether it is finished."
    for at in ("/work", f"/ticket/{tid}"):
        page.goto(at)
        assert has in page.inner_text("main") and no_sideways_scroll(page), at
        if os.environ.get("SHOTS"):
            page.screenshot(path=os.path.join(os.environ["SHOTS"], at.strip("/").replace("/", "-") + ".png"))
    page.goto("/waiting")
    assert tid not in page.inner_html("main")


def test_a_file_named_in_what_is_asked_of_him_opens_with_one_tap(live, page):
    """20 Dec 2026: a ticket in his hands said "Open the paste sheet: /home/.../paste-sheet.md" as plain words. He could
    not open a path on the server from his phone or his laptop."""
    base, console = live
    with console.S.pool.connection() as c:
        store.append(c, console.S.owner, "T-8031", "ticket.created", {"fields": {
            **FIELDS, "id": "T-8031", "lane": "ops", "status": "waiting-owner", "waiting_on": "owner", "title": "Paste three answers",
            "next_step": "Open the paste sheet: /home/someone/work/baseline/paste-sheet.md Then do three things. 1) Ask. 2) Copy."}})
    page.goto(base + "/ticket/T-8031")
    link = page.locator("main a.filelink")
    assert link.count() == 1 and link.get_attribute("href") == "/file?path=" + "%2Fhome%2Fsomeone%2Fwork%2Fbaseline%2Fpaste-sheet.md"
    assert "Then do three things" in page.inner_text("main") and no_sideways_scroll(page)
