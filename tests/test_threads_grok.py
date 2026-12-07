# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for Grok threads in the thread sync: the install, and the plan. Files only."""
import json
import os
import time
from urllib.parse import quote

import pytest

from sutradhar_agent.threads import grok, plan as planner
from sutradhar_agent.threads.pathmap import FolderMap

MAP = {"laptop_home": "C:\\Users\\me", "server_home": "/home/me", "holding": "/home/me/laptop-only",
       "returning": "C:\\Users\\me\\server-only",
       "pairs": [["C:\\Users\\me", "/home/me"], ["D:\\work\\routers", "/home/me/routers"]],
       "out_of_scope": ["D:\\private"]}
SID = "01a16b9f-2820-78b3-bfa6-eb9a9e0be13e"
OLD = time.time() - 3 * 86400


@pytest.fixture()
def fmap():
    return FolderMap(MAP)


def chat(n, where="D:\\work\\routers"):
    lines = [{"type": "system", "content": "you are a model"},
             {"type": "user", "content": [{"type": "text", "text": f"<user_info>\nOS Version: windows\nfolder {where}"}]}]
    for i in range(n):
        lines.append({"type": "user", "prompt_index": i, "content": f"question {i}"})
        lines.append({"type": "assistant", "prompt_index": i, "content": f"answer {i}"})
    return "".join(json.dumps(x) + "\n" for x in lines).encode()


def updates(n):
    return "".join(json.dumps({"timestamp": 1000 + i, "method": "session/update", "params": {"turn": i}}) + "\n" for i in range(n)).encode()


def session(store, cwd, sid=SID, turns=2, log=True, summary=True, extra=()):
    """One Grok session folder as the CLI writes it, last touched days ago."""
    d = store / quote(cwd, safe="") / sid
    d.mkdir(parents=True)
    if summary:
        (d / "summary.json").write_text(json.dumps({"info": {"id": sid, "cwd": cwd}, "title": "routers", "git_root_dir": cwd}),
                                        encoding="utf-8")
    (d / "chat_history.jsonl").write_bytes(chat(turns, cwd))
    if log:
        (d / "updates.jsonl").write_bytes(updates(turns))
    for name, text in extra:
        (d / name).write_text(text, encoding="utf-8")
    for f in d.iterdir():
        os.utime(f, (OLD, OLD))
    return d


def test_a_grok_session_is_installed_from_the_three_files_the_archive_holds(tmp_path, fmap):
    """The archive holds a session's summary, chat and update log. Installed on the other machine
    it is filed under that machine's name for the folder, its placement fields say that folder,
    and what was said is the same bytes. A dry run writes nothing."""
    src = session(tmp_path / "archive" / "runner-laptop" / "grok", "D:\\work\\routers")
    (src / "chat_history.jsonl.replaced-20260101T000000Z").write_bytes(b"an older copy the archive kept\n")
    home = tmp_path / "server-home" / ".grok"
    r = grok.install(SID, src, "", home, "server", fmap, tmp_path / "backup")
    assert r["action"] == "create" and r["cwd"] == "/home/me/routers" and not home.exists()
    r = grok.install(SID, src, "", home, "server", fmap, tmp_path / "backup", apply=True)
    placed = home / "sessions" / quote("/home/me/routers", safe="") / SID
    assert r["action"] == "create" and r["resumable"] and r["file"] == str(placed)
    assert sorted(p.name for p in placed.iterdir()) == ["chat_history.jsonl", "summary.json", "updates.jsonl"]
    assert (placed / "chat_history.jsonl").read_bytes() == (src / "chat_history.jsonl").read_bytes()
    assert (placed / "updates.jsonl").read_bytes() == (src / "updates.jsonl").read_bytes()
    summary = json.loads((placed / "summary.json").read_text(encoding="utf-8"))
    assert summary == {"info": {"id": SID, "cwd": "/home/me/routers"}, "title": "routers", "git_root_dir": "/home/me/routers"}
    assert set(grok.threads(home)) == {SID} and grok.threads(home)[SID][0]["cwd"] == "/home/me/routers"
    # again: it is here already. And a session someone is in (its files changed within the hour) is left alone.
    assert grok.install(SID, src, "", home, "server", fmap, tmp_path / "backup", apply=True)["action"] == "none"
    (src / "chat_history.jsonl").write_bytes(chat(3))
    os.utime(placed / "updates.jsonl")
    r = grok.install(SID, src, "", home, "server", fmap, tmp_path / "backup", apply=True)
    assert r["action"] == "skip" and "within the last hour" in r["why"]


def test_a_grok_session_that_went_on_is_added_to_and_one_changed_on_both_machines_is_left(tmp_path, fmap):
    src = session(tmp_path / "archive" / "grok", "D:\\work\\routers", turns=2)
    home = tmp_path / "home" / ".grok"
    later = time.time() + 7200
    assert grok.install(SID, src, "", home, "server", fmap, tmp_path / "backup", apply=True)["action"] == "create"
    placed = home / "sessions" / quote("/home/me/routers", safe="") / SID
    before = (placed / "chat_history.jsonl").read_bytes()
    # the session goes on, on the machine it came from
    (src / "chat_history.jsonl").write_bytes(chat(4))
    (src / "updates.jsonl").write_bytes(updates(4))
    r = grok.install(SID, src, "", home, "server", fmap, tmp_path / "backup", apply=True, now=later)
    assert r["action"] == "append" and r["lines"] == 4 + 2
    assert (placed / "chat_history.jsonl").read_bytes().startswith(before)
    assert len((placed / "chat_history.jsonl").read_bytes().splitlines()) == 2 + 8
    kept = [p for p in (tmp_path / "backup").rglob("chat_history.jsonl")]
    assert len(kept) == 1 and kept[0].read_bytes() == before                 # the before-copy
    # now each machine says something the other did not hear
    with open(placed / "chat_history.jsonl", "ab") as f:
        f.write(json.dumps({"type": "user", "prompt_index": 9, "content": "said only here"}).encode() + b"\n")
    (src / "chat_history.jsonl").write_bytes(chat(5))
    held = (placed / "chat_history.jsonl").read_bytes()
    r = grok.install(SID, src, "", home, "server", fmap, tmp_path / "backup", apply=True, now=later)
    assert r["action"] == "refuse" and "both copies changed" in r["why"]
    assert (placed / "chat_history.jsonl").read_bytes() == held


def test_what_the_grok_install_will_not_do(tmp_path, fmap):
    arch = tmp_path / "archive" / "grok"
    home = tmp_path / "home" / ".grok"
    args = (home, "server", fmap, tmp_path / "backup")
    private = session(arch, "D:\\private\\deal", sid=SID[:-1] + "1")
    assert grok.install(private.name, private, "", *args, apply=True)["why"] == "folder is out of scope"
    oneshot = session(arch, "C:\\Users\\me\\AppData\\Local\\Temp\\run-7", sid=SID[:-1] + "2")
    assert "left on the machine that ran it" in grok.install(oneshot.name, oneshot, "", *args, apply=True)["why"]
    assert grok.install(oneshot.name, oneshot, "", *args, apply=True, include_temp=True)["action"] == "create"
    bare = session(arch, "D:\\work\\routers", sid=SID[:-1] + "3", summary=False)       # only its chat reached the archive
    assert "would not be listed" in grok.install(bare.name, bare, "", *args, apply=True)["why"]
    long = session(arch, "D:\\work\\routers", sid=SID[:-1] + "4")           # a folder name the store cannot hold
    assert grok.install(long.name, long, "D:\\work\\routers\\" + "x" * 250, *args, apply=True)["action"] == "refuse"
    secret = session(arch, "D:\\work\\routers", sid=SID[:-1] + "5", extra=[("auth.json", "{}"), ("notes.txt", "kept")])
    r = grok.install(secret.name, secret, "", *args, apply=True)
    placed = home / "sessions" / quote("/home/me/routers", safe="") / secret.name
    assert r["action"] == "create" and not (placed / "auth.json").exists() and (placed / "notes.txt").read_text() == "kept"
    assert not (home / "sessions" / quote("/home/me/laptop-only/D/private/deal", safe="")).exists()


def test_two_machines_spell_the_same_grok_session_differently_and_it_is_still_the_same(tmp_path):
    """Machine-context lines and the spelling of paths differ between a Windows and a Linux copy
    of one session. That is not a change to the conversation."""
    a, b = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    a.write_bytes(chat(3, "D:\\work\\routers"))
    b.write_bytes(chat(3, "/home/me/routers").replace(b"OS Version: windows", b"OS Version: linux"))
    assert grok.relate(grok.keys(a), grok.keys(b))[0] == "same"
    b.write_bytes(chat(4, "/home/me/routers"))
    assert grok.relate(grok.keys(a), grok.keys(b)) == ("behind", 8)
    assert grok.relate(grok.keys(b), grok.keys(a)) == ("ahead", 8)


def test_the_plan_for_grok_sessions(tmp_path, fmap):
    lap, srv = tmp_path / "runner-laptop" / "grok", tmp_path / "runner-home" / "grok"
    sid = lambda n: SID[:-2] + f"{n:02d}"
    session(lap, "D:\\work\\routers", sid(1))                                          # only on the laptop
    session(srv, "/home/me/notes", sid(2))                                             # only on the server
    session(lap, "C:\\Users\\me\\AppData\\Local\\Temp\\run-1", sid(3))                 # a one-shot run
    session(srv, "/tmp/run-2", sid(4))
    session(lap, "D:\\work\\routers", sid(5), summary=False, log=False)                # the archive has only its chat so far
    session(lap, "D:\\work\\routers", sid(6), turns=2)                                 # on both, the same
    session(srv, "/home/me/routers", sid(6), turns=2)
    session(lap, "D:\\work\\routers", sid(7), turns=2)                                 # on both, the server went on
    session(srv, "/home/me/routers", sid(7), turns=3)
    session(lap, "D:\\private\\deal", sid(8))                                          # out of scope
    session(lap, "D:\\work\\routers", sid(9), log=False)                               # the CLI wrote no update log
    made = planner.make(tmp_path / "runner-laptop", tmp_path / "runner-home", fmap, ("grok",))
    t = {x["session"]: x for x in made["threads"]}
    assert all(x["tool"] == "grok" for x in t.values()) and len(t) == 9
    assert (t[sid(1)]["status"], t[sid(1)]["install_on"]) == ("only on the laptop", ["server"])
    assert (t[sid(2)]["status"], t[sid(2)]["install_on"]) == ("only on the server", ["laptop"])
    for n in (3, 4):
        assert (t[sid(n)]["status"], t[sid(n)]["install_on"]) == ("a one-shot run, kept on the machine that ran it", [])
    assert t[sid(5)]["install_on"] == [] and "not in the archive yet" in t[sid(5)]["notes"][0]
    assert (t[sid(6)]["status"], t[sid(6)]["install_on"]) == ("same", [])
    assert (t[sid(7)]["status"], t[sid(7)]["install_on"]) == ("the server is ahead", ["laptop"])
    assert (t[sid(8)]["status"], t[sid(8)]["install_on"]) == ("out of scope", [])
    assert t[sid(9)]["install_on"] == ["server"] and "cannot be resumed" in t[sid(9)]["notes"][0]
    assert made["summary"]["to_install"] == {"grok on the laptop": 2, "grok on the server": 2}
    # the owner may ask for the one-shot runs too
    again = planner.make(tmp_path / "runner-laptop", tmp_path / "runner-home", fmap, ("grok",), grok_routine=True)
    t = {x["session"]: x for x in again["threads"]}
    assert t[sid(3)]["install_on"] == ["server"] and t[sid(4)]["install_on"] == ["laptop"]
    # a session removed on the machine it came from is not spread from the archive
    gone = planner.make(tmp_path / "runner-laptop", tmp_path / "runner-home", fmap, ("grok",),
                        live={"grok": {"laptop": {sid(6)}, "server": {sid(2), sid(6), sid(7)}}})
    t = {x["session"]: x for x in gone["threads"]}
    assert (t[sid(1)]["status"], t[sid(1)]["install_on"]) == ("removed on the laptop", [])
    assert t[sid(2)]["install_on"] == ["laptop"]


def test_the_plan_carries_claude_and_grok_together_and_grok_only_when_named(tmp_path, fmap):
    session(tmp_path / "runner-laptop" / "grok", "D:\\work\\routers")
    (tmp_path / "runner-laptop" / "claude").mkdir()
    (tmp_path / "runner-home" / "claude").mkdir(parents=True)
    assert planner.make(tmp_path / "runner-laptop", tmp_path / "runner-home", fmap)["threads"] == []
    both = planner.make(tmp_path / "runner-laptop", tmp_path / "runner-home", fmap, ("claude", "grok"))
    assert [x["tool"] for x in both["threads"]] == ["grok"]
