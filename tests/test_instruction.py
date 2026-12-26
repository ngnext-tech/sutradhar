# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A job works from the message it was made for (sutradhar_agent/instruction.py), whatever is written after it.

One afternoon, as a person has it: a job for a book, with a file, waits; he asks about his internet and names another
folder; he corrects the book. Each caller that needs his words is then made to look at the newest message instead, one
at a time, and this test must fail for each: a test that passes with a caller gone wrong shows nothing."""
import ast
import dataclasses
import json
import sys
import uuid
from pathlib import Path

import pytest

from sutradhar_agent import adapters, doctor, instruction, runner, tools
from test_console import Via, _clear_jobs, owner_signs_in, site  # noqa: F401

FETCH = {"X-Requested-With": "fetch"}
FIX = "arre use the earlier cover"


def an_afternoon(site, monkeypatch, tmp_path, split_last=True):  # noqa: F811
    """Three messages while the runner is held, then the first job run. Everything it did, looked at."""
    client, console, remote, _ = site
    owner_signs_in(site)
    _clear_jobs(console)
    api = Via(client, remote["runner-t"])
    home, net = tmp_path / "home", tmp_path / "net"
    for d in (home, net):
        d.mkdir(exist_ok=True)
    pr = runner.profiles.all_profiles()["helper"]
    monkeypatch.setattr(runner.profiles, "all_profiles", lambda: {"helper": dataclasses.replace(pr, cwd=str(home))})
    monkeypatch.setattr(runner, "folder_map", lambda: None)
    monkeypatch.setattr(runner, "gate_unproven", lambda cli: "")
    asked, ran, needed = [], [], []

    def helper(prompt, cwd, t):         # the tool that splits: it finds two asks in the last message, if it is given it
        asked.append(prompt)
        return json.dumps([{"words": "Check my internet", "title": "Internet", "done_means": "", "lane": "infra"},
                           {"words": "tell me the cause", "title": "Cause", "done_means": "", "lane": "infra"}])
    monkeypatch.setattr(runner, "helper", helper)
    needs = runner.job_needs
    monkeypatch.setattr(runner, "job_needs", lambda *a: (needed.append(needs(*a)), needed[-1])[1])
    monkeypatch.setitem(adapters.ADAPTERS, "claude", lambda pr, prompt, cwd, env, t: (
        ran.append((cwd, prompt)), adapters.Result(True, "Done.", 0))[1])
    t = client.post("/talk/helper/new").headers["location"].rsplit("=", 1)[1] if not split_last else ""
    page = f"/talk/helper?t={t}" if t else "/talk/helper"
    say = lambda text: client.post(page, data={"text": text}, headers=FETCH).json()["id"]
    book = say("Make the book from this\nAttached: `/files/pages.mp4` (3 MB)")
    say(FIX)
    say(f"Check my internet in {net} and also tell me the cause, please, and also look at the router")
    with console.S.pool.connection() as c:
        before = {r["id"] for r in c.execute("select id from tickets").fetchall()}
    job = api.call("POST", "/api/jobs/claim")["job"]
    assert job["id"] == book
    runner.handle(job, api, "runner-t", 60)
    with console.S.pool.connection() as c:
        kids = c.execute("select id from jobs where payload->>'from_message' = %s", (book,)).fetchall()
        opened = {r["id"] for r in c.execute("select id from tickets").fetchall()} - before
    assert not kids and not opened, "the book's job was split into the asks of a later message"
    assert len(ran) == 1, "the book's job ran once"
    cwd, prompt = ran[0]
    assert cwd == str(home), f"the book started in a folder a later message named: {cwd}"
    assert needed and needed[0] and "video" in " ".join(needed[0]["why"]), "what the work needs was not read from its own file"
    ask = prompt.rsplit("## The ask, from owner", 1)[1]
    assert ask.lstrip().startswith("Make the book from this") and "pages.mp4" in ask, "the book did not get its own words"
    return prompt, api, client, console


def test_a_job_that_waited_works_from_its_own_message(site, monkeypatch, tmp_path):  # noqa: F811
    an_afternoon(site, monkeypatch, tmp_path)
    an_afternoon(site, monkeypatch, tmp_path, split_last=False)     # and in a thread he opened


@pytest.mark.parametrize("caller, seen", [("split_message", "split into the asks"), ("job_folder", "started in a folder"),
                                          ("job_needs", "what the work needs"), ("build_prompt", "did not get its own words")])
def test_each_caller_gone_back_to_the_newest_message_is_caught(site, monkeypatch, tmp_path, caller, seen):  # noqa: F811
    real = instruction.of

    def newest(job, api):
        f, names = sys._getframe(1), []
        while f and len(names) < 6:
            names.append(f.f_code.co_name)
            f = f.f_back
        if caller not in names:
            return real(job, api)
        return api.call("GET", f"/api/threads?thread={job['payload']['thread']}&limit=1")["messages"][-1]
    monkeypatch.setattr(instruction, "of", newest)
    with pytest.raises(AssertionError, match=seen):
        an_afternoon(site, monkeypatch, tmp_path)


def test_nothing_else_reads_the_messages_of_a_thread():
    """The rule has one owner. If this fails for a file: ask `instruction.of(job, api)`, `his` or `around` there, and do
    not read the thread to find what a job is for."""
    folder = Path(instruction.__file__).parent
    readers = sorted({f.relative_to(folder).as_posix() for f in folder.rglob("*.py") for n in ast.walk(ast.parse(f.read_text(encoding="utf-8")))
                      if isinstance(n, ast.Constant) and isinstance(n.value, str) and "/api/threads?" in n.value})
    assert readers == ["instruction.py"], f"{readers}: only instruction.py may read a thread's messages"


def test_what_he_wrote_meanwhile_is_given_apart_from_the_ask(site, monkeypatch, tmp_path):  # noqa: F811
    prompt, api, client, console = an_afternoon(site, monkeypatch, tmp_path, split_last=False)
    part = prompt.split("## Said here after the message this work is for", 1)[1]
    assert FIX in part and "is handled apart" in part and "approves" in part and "question of his" not in part
    assert FIX not in prompt.split("## Said here after", 1)[0].split("## Conversation so far", 1)[-1]
    # his correction still has its turn: nothing of his is dropped because another run was told of it
    job = api.call("POST", "/api/jobs/claim")["job"]
    assert instruction.his(job, api) == FIX


def test_a_continued_turn_is_told_too(site, monkeypatch, tmp_path):  # noqa: F811
    """The next message of a thread goes into the session that holds the conversation, with little else: what he wrote
    after it, while it waited, goes with it."""
    _, api, client, console = an_afternoon(site, monkeypatch, tmp_path, split_last=False)
    _clear_jobs(console)
    monkeypatch.setattr(runner, "session_here", lambda *a, **k: True)
    ran = []
    monkeypatch.setitem(adapters.ADAPTERS, "claude", lambda pr, prompt, cwd, env, t: (
        ran.append((env.get("NG_NEXT_SUTRADHAR_RESUME"), prompt)), adapters.Result(True, "Done.", 0, "s-1"))[1])
    t = client.post("/talk/helper/new").headers["location"].rsplit("=", 1)[1]
    for said in (["Begin the book"], ["Now the second chapter", "and make it A5"]):
        for text in said:
            client.post(f"/talk/helper?t={t}", data={"text": text}, headers=FETCH)
        runner.handle(api.call("POST", "/api/jobs/claim")["job"], api, "runner-t", 60)
    resumed, prompt = ran[1]
    assert resumed == "s-1" and prompt.startswith("Now the second chapter")
    assert "and make it A5" in prompt.split("## Said here after the message this work is for", 1)[1]


def msg(sender, text, to="owner", mid=None):
    return {"id": mid or str(uuid.uuid4()), "sender": sender, "recipient": to if sender != "owner" else "helper", "text": text, "at": "2026-01-01T10:00:00+00:00"}


class Thread:
    """A console that holds one thread, for what needs no database."""

    def __init__(self, msgs):
        self.msgs, self.asked = msgs, []

    def call(self, method, path, data=None):
        self.asked.append(path)
        if "&message=" in path:
            return {"messages": [m for m in self.msgs if m["id"] == path.rsplit("=", 1)[1]]}
        return {"messages": self.msgs[-min(100, int(path.rsplit("=", 1)[1])):]}


def test_five_hundred_messages_later_it_is_still_its_own():
    first = msg("owner", "The book\nAttached: `/files/a.pdf` (3 MB)")
    api = Thread([msg("helper", "earlier")] + [first] + [msg("owner", f"number {i}") for i in range(500)])
    job = {"id": str(uuid.uuid4()), "payload": {"thread": "agent/helper", "message": first["id"]}}
    assert instruction.his(job, api) == first["text"]
    mine, before, after = instruction.around(job, api)
    assert mine["id"] == first["id"] and before == [] and len(after) == 100
    part = instruction.after_part(job, after)
    assert "number 499" in part and "(88 earlier ones are left out)" in part and "number 400\n" not in part


def test_a_message_that_is_gone_is_never_replaced_by_another():
    api = Thread([msg("owner", "something else")])
    job = {"id": str(uuid.uuid4()), "payload": {"thread": "agent/helper", "message": str(uuid.uuid4())}}
    assert instruction.of(job, api) is None and instruction.his(job, api) == ""
    assert instruction.around(job, api) == (None, [], [])


def test_what_is_told_of_later_words(monkeypatch):
    job = {"id": str(uuid.uuid4()), "payload": {}}
    own = msg("helper", "my first try's answer", mid=str(uuid.uuid5(uuid.UUID(job["id"]), "reply")))
    assert instruction.after_part(job, []) == ""
    assert instruction.after_part(job, [own, msg("helper", "about something else"), msg("owner", "approved")]) == ""
    part = instruction.after_part(job, [own, msg("console", "the console's line"), msg("second", "between agents", to="helper"),
                                        msg("owner", "x" * 2000), msg("helper", "y" * 2000), msg("owner", "approved"), msg("owner", "stop the book")])
    assert "stop the book" in part and "x" * 2000 in part and "y" * 600 + " [...]" in part and "y" * 601 not in part
    assert not any(w in part for w in ("first try", "console's line", "between agents", ": approved"))
    assert "follow that now" in part
    # what the console takes as a question is answered in its own turn, and steers nothing (docs/QUESTIONS.md)
    asked = [msg("owner", "Why the new cover? Use the earlier one"), msg("owner", "make it A5")]
    lines = instruction.after_part(job, asked).split("\n\n")
    assert instruction.QUESTION in lines[-2] and instruction.QUESTION not in lines[-1] and "A5" in lines[-1]
    monkeypatch.setattr(instruction.settings, "questions_answer_first", lambda: False)      # his setting: the rule is off
    assert instruction.QUESTION not in instruction.after_part(job, asked)
    long = instruction.after_part(job, [msg("owner", "z" * 9000)])
    assert "z" * 6000 + " [...]" in long and "z" * 6001 not in long
    # a run that may only read is not told to act on what he wrote since
    for mark in ("answer_only", "read_only_told"):
        part = instruction.after_part({**job, "payload": {mark: True}}, [msg("owner", "delete the old folder")])
        assert "change nothing for it" in part and "follow that now" not in part


def test_the_thread_shows_what_its_own_agent_does():
    import datetime as dt
    from sutradhar_console.app import waiting_line
    now = dt.datetime(2026, 1, 1, 10, 0, tzinfo=dt.timezone.utc)
    job = {"id": "x", "state": "claimed", "claimed_by": "runner-t", "kind": "talk", "ticket_id": None, "held": False, "said": "Make the book",
           "claimed_at": now - dt.timedelta(minutes=3), "heartbeat_at": now, "step": "Bash: Look for the earlier cover"}
    assert waiting_line([job], now=now) == "runner-t is working on your message “Make the book” (3 min, now: Bash: Look for the earlier cover)."
    quiet = dict(job, heartbeat_at=now - dt.timedelta(minutes=3) + dt.timedelta(seconds=1), claimed_at=now - dt.timedelta(minutes=20))
    assert "now:" not in waiting_line([quiet], now=now + dt.timedelta(minutes=20))       # a step of a run that went quiet is old


def test_the_health_check_knows_every_tool(monkeypatch, tmp_path):
    """Its list was typed a second time and left one tool out: with only that one installed it said none was found."""
    for one in tools.CLIS:
        monkeypatch.setattr(doctor.shutil, "which", lambda c, path=None, one=one: f"/bin/{c}" if c == one else None)
        state, found, _ = doctor.tools_found()
        assert state == "ok" and found.startswith(one), (one, found)
    monkeypatch.setattr(doctor.shutil, "which", lambda c, path=None: None)
    state, found, _ = doctor.tools_found()
    assert state == "warn" and all(c in found for c in tools.CLIS), found
