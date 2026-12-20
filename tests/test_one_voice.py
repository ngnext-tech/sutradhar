# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""One voice (docs/THREADS.md): whatever work the owner begins in a thread, its requests, results and questions come to
him there, from the agent he opened it with, whoever does the work. And "Ready to start"."""
import uuid

import pytest

from sutradhar_agent import adapters, runner
from sutradhar_db import signing, store
from test_console import FIELDS, Via, _clear_jobs, owner_signs_in, signed, site  # noqa: F401
from test_one_allow import work  # noqa: F401

PROFILE = '---\nname: {0}\ntitle: "Helps too"\ncli: claude\nrunner: runner-t\n---\nYou are {0}.\n'


@pytest.fixture()
def thread(site, work, monkeypatch):  # noqa: F811
    """A thread he opened with the helper, with his message in it at work, and a second agent to bring in."""
    client, console, remote, _ = site
    console.profiles.base_dir().joinpath("agents", "second.md").write_text(PROFILE.format("second"), encoding="utf-8")
    if "second" not in remote:
        w = signing.create_writer("second", with_login=False)
        store.register_writer(console.S.owner.db if hasattr(console.S.owner, "db") else __import__("os").environ["NG_NEXT_SUTRADHAR_DB"], w.name, w.key_id, w.public_bytes, "agent")
        remote["second"] = w
    _clear_jobs(console)
    monkeypatch.setattr(runner, "split_message", lambda *a: False)

    class Thread:
        t = client.post("/talk/helper/new").headers["location"].rsplit("=", 1)[1]
        name, page = f"agent/helper/{t}", f"/talk/helper?t={t}"
        api, helper, second = Via(client, remote["runner-t"]), Via(client, remote["helper"]), Via(client, remote["second"])

        def say(self, text):
            client.post(self.page, data={"text": text})
            return self.take()

        def take(self):
            return self.api.call("POST", "/api/jobs/claim")["job"]

        def run(self, job, said, ok=True):
            """The runner carries a job out; the model says `said`."""
            self.prompt = ""

            def model(pr, prompt, cwd, env, timeout):
                self.prompt = prompt
                return adapters.Result(ok, said, 0 if ok else 1, "s-1", error="" if ok else "it broke")
            monkeypatch.setitem(adapters.ADAPTERS, "claude", model)
            runner.handle(job, self.api, "runner-t", 60)

        def said(self, name=""):
            with console.S.pool.connection() as c:
                return c.execute("select sender, recipient, body from messages where thread = %s order by recorded_at", (name or self.name,)).fetchall()

        def jobs(self, **want):
            with console.S.pool.connection() as c:
                return c.execute("select * from jobs where state in ('queued', 'claimed') order by created_at").fetchall()

        def ask_second(self, job, what="Draw the logo", who=None):
            return (who or self.helper).call("POST", "/api/jobs", {"agent": "second", "kind": "call", "payload": {
                "instruction": what, "reply_thread": "agent/second"}, "job": job["id"]})["id"]
    yield Thread()
    _clear_jobs(console)
    console.profiles.base_dir().joinpath("agents", "second.md").unlink()


def test_work_asked_of_another_agent_belongs_to_his_thread_and_comes_back_once(site, thread):  # noqa: F811
    client, console, *_ = site
    mine = thread.say("Make me a logo and a slogan.")
    thread.ask_second(mine), thread.ask_second(mine, "Write the slogan")
    assert [j["payload"]["home"] for j in thread.jobs() if j["agent"] == "second"] == [thread.name] * 2
    thread.run(mine, "I asked Second for both.")
    first, other = thread.take(), thread.take()
    line = client.get(thread.page).text
    assert "second: " in line and "Draw the logo" in line and "Write the slogan" in line                # who does what, in one line
    thread.run(first, "The logo is at `/srv/logo.svg`.")
    assert "## helper speaks to the owner about this work" in thread.prompt and "sut allow" in thread.prompt
    assert not [j for j in thread.jobs() if j["agent"] == "helper"]                                     # the slogan is not there yet
    thread.run(other, "Slogan: We hold the thread.")
    back = thread.take()
    assert back["agent"] == "helper" and back["payload"]["thread"] == thread.name and not thread.jobs()[1:]
    told = thread.said()[-1]
    assert told["recipient"] == "helper" and "/srv/logo.svg" in told["body"] and "We hold the thread" in told["body"]
    thread.run(back, "Your logo and slogan are ready.")
    assert (thread.said()[-1]["sender"], thread.said()[-1]["recipient"]) == ("helper", "owner")
    # the page: what agents tell each other is folded, what is for him is not; nothing of Second's was said to him
    page = client.get(thread.page).text
    assert page.count('class="sys aside"') == 1 and "Your logo and slogan are ready." in page
    assert not [m for m in thread.said("agent/second") if m["recipient"] == "owner"] and not thread.jobs()


def test_nothing_to_say_is_not_said(site, thread):  # noqa: F811
    mine = thread.say("Look into it.")
    thread.ask_second(mine)
    thread.run(mine, "Second looks into it.")
    thread.run(thread.take(), "Still the same as before.")
    thread.run(thread.take(), "NOTHING")
    assert [m["body"] for m in thread.said() if m["sender"] == "helper"] == ["Second looks into it."]


def test_an_asker_still_at_work_is_not_started_a_second_time(site, thread):  # noqa: F811
    mine = thread.say("Make me a logo.")
    thread.ask_second(mine)
    thread.run(thread.take(), "Here it is.")
    thread.run(mine, "The logo is ready.")
    assert not thread.jobs()


def test_another_agents_request_and_its_report_stand_in_his_thread(site, thread, work):  # noqa: F811
    client, console, *_ = site
    mine = thread.say("Publish it.")
    thread.ask_second(mine, "Push the release")
    thread.run(mine, "Second does it.")
    job = thread.take()
    typ, summary, detail = runner_gate("git push origin main")
    said = thread.second.call("POST", "/api/gate/check", {"type": typ, "summary": summary, "detail": detail, "fingerprint": uuid.uuid4().hex, "job": job["id"]})
    aid = said["approval"]
    assert f"({thread.page}#approval-{aid})" in said["reason"]
    page = client.get(thread.page).text
    assert f'id="approval-{aid}"' in page and "second wants to" in page
    side = client.get("/side/counts").json()["agents"]
    assert side["helper"]["waits"] >= 1 and side["helper"]["href"] == thread.page
    with console.S.pool.connection() as c:
        assert [x["asks"] for x in console.agent_threads(c, "helper", thread.name) if x["name"] == thread.name] == [1]
        assert not [x for x in console.agent_threads(c, "second") if x["asks"]]
    thread.run(job, "One step waits for your yes.")
    while work.card(aid)["state"] == "pending":
        assert work.press(aid).status_code == 200
    step = next(j for j in iter(thread.take, None) if j["payload"].get("approval") == aid)
    assert not [j for j in thread.jobs() if j["agent"] == "helper"]         # nobody is started only to say that he was asked
    work.told.clear()
    thread.run(step, "I pushed it: commit abc1234.\n\nNothing else changed.")
    assert not work.told                                                    # his phone rings for the one he speaks to
    back = thread.take()                                                    # and the one he speaks to goes on, with both
    assert back["agent"] == "helper" and "One step waits for your yes." in thread.said()[-1]["body"] and "carried out the step the owner approved" in thread.said()[-1]["body"]
    thread.run(back, "NOTHING")
    assert [m["body"][:11] for m in thread.said() if m["sender"] == "second"] == ["I pushed it"]                        # in his thread, not in Second's
    page = client.get(thread.page).text
    card = page[page.index(f'id="approval-{aid}"'):]
    card = card[:card.index("</article>")]
    assert "second reports: I pushed it: commit abc1234." in card and page.count("I pushed it: commit abc1234.") == 3   # its first line, all of it folded, and in the folded word to the helper
    live = client.get(f"/talk/helper/messages?t={thread.t}").json()
    assert not [m for m in live["messages"] if "I pushed it" in m["body"] and not m["aside"]] and any("I pushed it" in a["html"] for a in live["approvals"])


def runner_gate(command):
    from sutradhar_agent import gate
    return gate.classify("Bash", {"command": command})


def test_a_refusal_goes_back_to_the_one_he_speaks_to(site, thread, work):  # noqa: F811
    _, console, *_ = site
    mine = thread.say("Publish it.")
    thread.ask_second(mine, "Push the release")
    thread.run(mine, "Second does it.")
    job = thread.take()
    typ, summary, detail = runner_gate("git push origin main")
    aid = thread.second.call("POST", "/api/gate/check", {"type": typ, "summary": summary, "detail": detail, "fingerprint": uuid.uuid4().hex, "job": job["id"]})["approval"]
    thread.run(job, "One step waits for your yes.")
    work.press(aid, action="refuse")
    with console.S.pool.connection() as c:
        assert console.results_left(c) == 1 and console.results_left(c) == 0
    assert thread.take()["agent"] == "helper"


def test_agents_do_not_pass_work_between_them_for_ever(site, thread, monkeypatch):  # noqa: F811
    _, console, *_ = site
    monkeypatch.setattr(console, "COMES_BACK_MOST", 2)
    job, rounds = thread.say("Agree on a name."), 0
    while job and rounds < 9:
        thread.ask_second(job, "And now?")
        thread.run(job, "I asked again.")
        thread.run(thread.take(), "Hm.")
        job, rounds = thread.take(), rounds + 1
    stops = [m for m in thread.said() if m["body"].startswith("The agents have passed this work")]
    assert rounds == 3 and len(stops) == 1 and stops[0]["recipient"] == "owner"
    assert thread.say("Go on then.")["created_by"] == "owner"


def test_it_looks_again_at_the_time_it_names(site, thread):  # noqa: F811
    _, console, *_ = site
    mine = thread.say("See if the 09:15 check runs.")
    got = thread.helper.call("POST", "/api/later", {"when": "+2h", "what": "whether the check ran", "job": mine["id"]})
    got = thread.helper.call("POST", "/api/later", {"when": "+1h", "what": "whether the check ran", "job": mine["id"]})     # takes its place
    thread.run(mine, "I look at 09:16.")
    assert thread.take() is None and [str(j["id"]) for j in thread.jobs()] == [got["id"]]
    with console.S.pool.connection() as c:
        c.execute("update jobs set not_before = now() where id = %s", (got["id"],))
    again = thread.take()
    thread.run(again, "It ran.")
    assert thread.said()[-1]["body"] == "It ran." and thread.said()[-1]["recipient"] == "owner"
    for d in ({"when": "+2h", "what": "x", "job": ""}, {"when": "never", "what": "x", "job": mine["id"]}, {"when": "+1h", "what": ""}):
        assert signed(site[0], site[2]["helper"], "POST", "/api/later", d).status_code == 400


def test_a_time_of_day_is_the_next_one():
    import datetime as dt
    from sutradhar_console import routines
    now = dt.datetime(2026, 12, 17, 9, 0, tzinfo=dt.timezone.utc)
    assert [routines.parse_when(t, now).isoformat()[:16] for t in ("09:15", "8:30", "09:00")] == ["2026-12-17T09:15", "2026-12-18T08:30", "2026-12-18T09:00"]
    for bad in ("24:30", "9:75", "09.15"):
        with pytest.raises(ValueError):
            routines.parse_when(bad, now)


def test_only_the_console_says_where_work_belongs(site, thread):  # noqa: F811
    client, _, remote, _ = site
    for k in ("home", "asked_in", "asked_thread"):
        r = signed(client, remote["helper"], "POST", "/api/jobs", {"agent": "second", "kind": "call", "payload": {"instruction": "x", k: "agent/helper"}})
        assert r.status_code == 400 and k in r.json()["detail"]
    mine = thread.say("Work.")
    other = thread.second.call("POST", "/api/jobs", {"agent": "helper", "kind": "call", "payload": {"instruction": "x"}, "job": mine["id"]})["id"]
    assert "home" not in next(j for j in thread.jobs() if str(j["id"]) == other)["payload"]             # another's job is not its own


def test_work_that_needs_only_his_tap_stands_on_both_pages(site, work):  # noqa: F811
    client, console, *_ = site
    with console.S.pool.connection() as c:
        for tid, choices in (("T-7301", "Start it | Not needed"), ("T-7302", "Blue | Green")):
            store.append(c, signing.load_writer("helper"), tid, "ticket.created", {"fields": {
                **FIELDS, "id": tid, "title": f"Ask {tid}", "lane": "web", "status": "waiting-owner", "waiting_on": "owner", "due": "", "priority": "", "choices": choices, "evidence": []}})
    for path in ("/waiting", "/work"):
        page = client.get(path).text
        block = page[page.index("<h2>Ready to start</h2>"):]
        block = block[:block.index('<details class="lane', 10) if '<details class="lane' in block[10:] else len(block)]
        assert "Ask T-7301" in block and "Ask T-7302" not in block and 'value="Start it"' in block, path
    assert "Ask T-7302" not in client.get("/work").text
    # its review says it is not to ship: then it is no work that only needs a tap to begin, whatever answers were written
    with console.S.pool.connection() as c:
        c.execute("insert into code_reviews (id, ticket_id, state, verdict, head, base, requested_by, kind, done_at) "
                  "values (%s, 'T-7301', 'done', 'fix first', %s, %s, 'helper', 'full', now())", (uuid.uuid4(), "a" * 40, "b" * 40))
    for path in ("/waiting", "/work"):
        page = client.get(path).text
        assert "Ready to start" not in page or "Ask T-7301" not in page[page.index("<h2>Ready to start</h2>"):][:page[page.index("<h2>Ready to start</h2>"):].index("</section>")], path
    assert "Ask T-7301" in client.get("/waiting").text          # it is still his to answer


def test_an_agent_on_a_ticket_wakes_itself_and_not_the_owner(site, monkeypatch):  # noqa: F811
    """1.3.3. An agent's only way to come back to its own work on a ticket was a reminder, which is said to the owner."""
    client, console, remote, _ = site
    rung = []
    monkeypatch.setattr(console.S.push, "notify", lambda *a, **k: rung.append(a))
    with console.S.pool.connection() as c:
        tid = c.execute("select next_ticket_id() as t").fetchone()["t"]
        store.append(c, remote["helper"], tid, "ticket.created", {"fields": {**FIELDS, "id": tid, "title": "A mail goes at night", "status": "open", "waiting_on": ""}})
        mine = store.enqueue_job(c, "owner", "call", agent="helper", ticket=tid, payload={"instruction": "see that it went"})
        c.execute("update jobs set state = 'claimed', claimed_by = 'runner-t', claimed_at = now() where id = %s", (mine,))
        said = c.execute("select count(*) as n from messages where recipient = 'owner'").fetchone()["n"]
    ask = lambda when="+2h": signed(client, remote["helper"], "POST", "/api/later", {"when": when, "what": "whether the mail went", "job": str(mine)})
    first, second = ask(), ask("+1h")
    assert first.status_code == 200 and second.status_code == 200
    with console.S.pool.connection() as c:
        rows = c.execute("select id, kind, agent, ticket_id, state, created_by, payload, not_before > now() as later from jobs where payload ? 'later' and ticket_id = %s order by created_at", (tid,)).fetchall()
    assert [(str(r["id"]), r["state"]) for r in rows] == [(first.json()["id"], "cancelled"), (second.json()["id"], "queued")]      # one look at a time
    look = rows[1]
    assert (look["kind"], look["agent"], look["ticket_id"], look["later"]) == ("call", "helper", tid, True) and "whether the mail went" in look["payload"]["instruction"]
    assert rung == []                                   # nobody's phone rings for it
    with console.S.pool.connection() as c:
        assert said == c.execute("select count(*) as n from messages where recipient = 'owner'").fetchone()["n"]
    def looked():                                       # the look that was set has run (one put in its place does not count)
        with console.S.pool.connection() as c:
            c.execute("update jobs set state = 'done', finished_at = now() where ticket_id = %s and payload ? 'later' and state = 'queued'", (tid,))
    codes = []
    for _ in range(3):
        looked()
        codes.append(ask().status_code)
    assert codes == [200, 200, 409]                     # three by itself, then it says where the work stands
    with console.S.pool.connection() as c:
        store.append(c, console.S.owner, tid, "ticket.note", {"text": "Look once more."})
    assert ask().status_code == 200                     # his word on the ticket opens it again
    # a run that belongs to no ticket and no thread of his has nowhere to come back to
    with console.S.pool.connection() as c:
        loose = store.enqueue_job(c, "owner", "call", agent="helper", payload={"instruction": "x"})
        c.execute("update jobs set state = 'claimed', claimed_by = 'runner-t', claimed_at = now() where id = %s", (loose,))
    assert signed(client, remote["helper"], "POST", "/api/later", {"when": "+1h", "what": "x", "job": str(loose)}).status_code == 400


def test_a_ticket_that_needs_nothing_from_him_does_not_hold_out_an_answer_box(site):  # noqa: F811
    """1.3.3. A card that said "nothing is needed from you" still showed a box and "Tell the agents": he typed "proceed"."""
    client, console, remote, _ = site
    owner_signs_in(site)
    with console.S.pool.connection() as c:
        tid = c.execute("select next_ticket_id() as t").fetchone()["t"]
        store.append(c, remote["helper"], tid, "ticket.created", {"fields": {**FIELDS, "id": tid, "title": "Being carried out", "status": "waiting-outside",
                                                                             "waiting_on": "the report", "next_step": "Nothing is needed from you."}})
        job = store.enqueue_job(c, "owner", "call", agent="helper", ticket=tid, payload={"instruction": "do it"})
    page = client.get(f"/ticket/{tid}").text
    assert '<details class="saymore">' in page and page.index('<details class="saymore">') < page.index('class="answer"') and "Tell the agents" in page
    with console.S.pool.connection() as c:
        c.execute("update jobs set state = 'done' where id = %s", (job,))
    assert "saymore" not in client.get(f"/ticket/{tid}").text and "Start it now" in client.get(f"/ticket/{tid}").text       # nothing runs: the box is there
    with console.S.pool.connection() as c:
        store.append(c, remote["helper"], tid, "ticket.changed", {"set": {"status": "waiting-owner", "waiting_on": "owner"}, "note": "asked"})
    assert "saymore" not in client.get(f"/ticket/{tid}").text and "Send answer" in client.get(f"/ticket/{tid}").text
