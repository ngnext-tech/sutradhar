# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for the thread sync: the folder map, the Claude conversion and the plan. Files only."""
import json
import os
import time

import pytest

from sutradhar_agent.threads import claude, plan as planner
from sutradhar_agent.threads.pathmap import FolderMap, encode_claude

MAP = {"laptop_home": "C:\\Users\\me", "server_home": "/home/me", "holding": "/home/me/laptop-only",
       "returning": "C:\\Users\\me\\server-only",
       "pairs": [["C:\\Users\\me", "/home/me"], ["D:\\work", "/home/me", "to_linux"], ["D:\\work\\routers", "/home/me/routers"],
                 ["D:\\routers", "/home/me/routers-D"], ["C:\\Users\\me\\AppData\\Local\\Temp", "/tmp"]],
       "out_of_scope": ["D:\\private"]}
SID = "11111111-2222-3333-4444-555555555555"


@pytest.fixture()
def fmap():
    return FolderMap(MAP)


def test_map_both_ways(fmap):
    assert fmap.to_linux("D:\\work\\routers\\a b") == "/home/me/routers/a b"
    assert fmap.to_windows("/home/me/routers/a b") == "D:\\work\\routers\\a b"
    assert fmap.to_linux("\\\\?\\D:\\routers") == "/home/me/routers-D"
    assert fmap.to_windows("/home/me/routers-D") == "D:\\routers"
    assert fmap.to_linux("D:\\work\\new") == "/home/me/new"            # a one-way pair
    assert fmap.to_windows("/home/me/new") == "C:\\Users\\me\\new"     # the way back is the first pair
    assert fmap.to_linux("C:\\Users\\me\\AppData\\Local\\Temp\\x") == "/tmp/x"
    assert fmap.to_windows("/tmp/x") == "C:\\Users\\me\\AppData\\Local\\Temp\\x"


def test_a_map_file_and_a_side_named_the_older_way_still_work():
    """A folder-map file written earlier names the second home under an older key, and an earlier
    plan names that side with an older word. Both give the same mapping as the present names."""
    old = "work" + "horse"
    earlier = FolderMap({(old + "_home" if k == "server_home" else k): v for k, v in MAP.items()})
    for m in (earlier, FolderMap(MAP)):
        assert m.to("server", "D:\\work\\new") == m.to(old, "D:\\work\\new") == "/home/me/new"
        assert m.to("laptop", "/home/me/routers-D") == "D:\\routers"


def test_map_unpaired_paths_come_back(fmap):
    there = fmap.to_linux("E:\\odd\\place")
    assert there == "/home/me/laptop-only/E/odd/place"
    assert fmap.to_windows(there) == "E:\\odd\\place"
    here = fmap.to_windows("/data/thing")
    assert here == "C:\\Users\\me\\server-only\\data\\thing"
    assert fmap.to_linux(here) == "/data/thing"
    assert fmap.to_linux("/already/linux") == "/already/linux"
    assert fmap.to_windows("relative\\thing") == "relative\\thing"


def test_learn_makes_the_way_back_exact(fmap):
    assert fmap.learn("D:\\work\\routers") is None                      # already exact
    assert fmap.learn("D:\\work\\new") == ["D:\\work\\new", "/home/me/new"]
    assert fmap.to_windows("/home/me/new/sub") == "D:\\work\\new\\sub"
    # the image now belongs to D:\work\new, so the home folder of the same name goes to holding
    assert fmap.learn("C:\\Users\\me\\new") == ["C:\\Users\\me\\new", "/home/me/laptop-only/C/Users/me/new"]
    assert fmap.to_linux("C:\\Users\\me\\new\\x") == "/home/me/laptop-only/C/Users/me/new/x"
    assert fmap.to_windows("/home/me/laptop-only/C/Users/me/new/x") == "C:\\Users\\me\\new\\x"
    assert fmap.learn("/home/me/jobs/x") is None and fmap.learn("/data/thing") is None


def test_out_of_scope(fmap):
    assert fmap.out_of_scope("D:\\private\\x")
    assert fmap.out_of_scope("/home/me/laptop-only/D/private")
    assert not fmap.out_of_scope("D:\\privateer")


def rec(cwd, text, **more):
    return {"type": "user", "uuid": "u-" + text, "cwd": cwd, "message": {"role": "user", "content": f"look in {cwd} please: {text}"}, **more}


def write(path, records, spaced=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        for r in records:
            f.write((json.dumps(r, ensure_ascii=False) if spaced else json.dumps(r, ensure_ascii=False, separators=(",", ":"))).encode() + b"\n")


def test_translate_changes_state_only(fmap):
    r = rec("D:\\work\\routers", "one", attachment={"type": "environment", "snapshot": {
        "workingDirectory": "D:\\work\\routers", "additionalWorkingDirectories": ["D:\\routers"]}})
    for spaced in (False, True):
        raw = (json.dumps(r) if spaced else json.dumps(r, separators=(",", ":"))).encode() + b"\n"
        out = json.loads(claude.translate_line(raw, fmap.to_linux))
        assert out["cwd"] == "/home/me/routers"
        assert out["attachment"]["snapshot"] == {"workingDirectory": "/home/me/routers", "additionalWorkingDirectories": ["/home/me/routers-D"]}
        assert out["message"] == r["message"]                      # what was said is untouched
    assert claude.translate_line(b"not json\n", fmap.to_linux) == b"not json\n"
    plain = json.dumps({"type": "summary", "summary": "D:\\work\\routers"}).encode() + b"\n"
    assert claude.translate_line(plain, fmap.to_linux) is plain


def test_marks_equal_across_machines(fmap, tmp_path):
    win = [rec("D:\\work\\routers", str(i)) for i in range(5)]
    write(tmp_path / "w.jsonl", win)
    with open(tmp_path / "l.jsonl", "wb") as f:
        for line in (tmp_path / "w.jsonl").read_bytes().splitlines(keepends=True):
            f.write(claude.translate_line(line, fmap.to_linux))
    assert claude.marks(tmp_path / "w.jsonl") == claude.marks(tmp_path / "l.jsonl")
    a, b = claude.keys(tmp_path / "w.jsonl"), claude.keys(tmp_path / "l.jsonl")
    assert claude.relate(a, b) == ("same", 0)
    assert claude.relate(a, list(reversed(b))) == ("same", 0)           # the order of lines is not the thread
    assert claude.relate(a, b[:3]) == ("ahead", 3) and claude.relate(a[:2], b) == ("behind", 2)
    assert claude.relate(a[:3] + [("zz", None)], b)[0] == "differ"       # each holds a record the other lacks
    assert claude.relate([a[4]] + a[:4], b[:4])[0] == "differ"           # the extra record is not at the end
    changed = [(a[0][0], b"other words")] + a[1:]
    assert claude.relate(changed, b)[0] == "differ"                      # what was said differs


def tree(tmp_path, name, cwd, records, subs=()):
    root = tmp_path / name / "claude"
    write(root / encode_claude(cwd) / f"{SID}.jsonl", records)
    for s in subs:
        write(root / encode_claude(cwd) / SID / "subagents" / s, records[:2])
    return root


def test_install_creates_then_appends_then_refuses(fmap, tmp_path):
    win = [rec("D:\\work\\routers", str(i)) for i in range(4)]
    src = tree(tmp_path, "laptop", "D:\\work\\routers", win[:3], subs=("agent-a.jsonl",))
    dst = tmp_path / "home" / "projects"
    cwd = str(tmp_path / "made-folder")
    old = time.time() - 7200
    kw = dict(session=SID, src_dir=src / encode_claude("D:\\work\\routers"), src_cwd="D:\\work\\routers", dst_root=dst,
              side="server", fmap=fmap, backup=tmp_path / "before", dst_cwd=cwd)
    dry = claude.install(**kw)
    assert dry["action"] == "create" and not dst.exists() and not os.path.isdir(cwd)
    done = claude.install(**kw, apply=True)
    placed = dst / encode_claude(cwd) / f"{SID}.jsonl"
    assert done["action"] == "create" and done["made_folder"] == cwd and os.path.isdir(cwd)
    got = [json.loads(x) for x in placed.read_text(encoding="utf-8").splitlines()]
    want = cwd if cwd.startswith("/") else "/home/me/routers"      # on Linux the test folder is itself the working folder
    assert [g["cwd"] for g in got] == [want] * 3 and got[0]["message"] == win[0]["message"]
    assert (placed.parent / SID / "subagents" / "agent-a.jsonl").is_file()
    assert claude.install(**kw, apply=True)["action"] == "skip"         # just written: counts as in use
    for p in placed.parent.rglob("*.jsonl"):
        os.utime(p, (old, old))
    assert claude.install(**kw, apply=True)["action"] == "none"
    write(src / encode_claude("D:\\work\\routers") / f"{SID}.jsonl", win)   # the laptop went on
    more = claude.install(**kw, apply=True)
    assert more["action"] == "append" and more["lines"] == 1
    assert len(placed.read_bytes().splitlines()) == 4
    assert (tmp_path / "before" / encode_claude(cwd) / f"{SID}.jsonl").is_file()
    os.utime(placed, (old, old))
    write(src / encode_claude("D:\\work\\routers") / f"{SID}.jsonl", win[:2] + [rec("D:\\work\\routers", "other")] * 3)
    assert claude.install(**kw, apply=True)["action"] == "refuse"
    assert len(placed.read_bytes().splitlines()) == 4                   # left as it was


def test_plan_statuses(fmap, tmp_path):
    win = [rec("D:\\work\\routers", str(i)) for i in range(4)]
    lin = [json.loads(claude.translate_line(json.dumps(r).encode(), fmap.to_linux)) for r in win]
    lap = tree(tmp_path, "laptop", "D:\\work\\routers", win)
    home = tree(tmp_path, "home", "/home/me/routers", lin[:3])
    other = "aaaaaaaa-2222-3333-4444-555555555555"
    write(home / encode_claude("/home/me/jobs/x") / f"{other}.jsonl", [rec("/home/me/jobs/x", "a")])
    secret = "bbbbbbbb-2222-3333-4444-555555555555"
    write(lap / encode_claude("D:\\private") / f"{secret}.jsonl", [rec("D:\\private", "a")])
    made = planner.make(tmp_path / "laptop", tmp_path / "home", fmap)
    by = {t["session"]: t for t in made["threads"]}
    assert by[SID]["status"] == "the laptop is ahead" and by[SID]["install_on"] == ["server"]
    assert by[other]["status"] == "only on the server" and by[other]["install_on"] == ["laptop"]
    assert by[secret]["status"] == "out of scope" and by[secret]["install_on"] == []


def test_command_line_loads():
    """The command module itself must import and parse: it was once shipped with a broken string."""
    from sutradhar_agent.threads import __main__ as cli
    with pytest.raises(SystemExit) as stop:
        cli.main(["sync", "--help"])
    assert stop.value.code == 0


def test_a_removed_thread_is_not_brought_back(fmap, tmp_path):
    """The archive keeps every file for ever. A thread someone removed on a machine must not
    come back from it, nor be spread to the other machine from its archived copy."""
    win = [rec("D:\\work\\routers", str(i)) for i in range(3)]
    tree(tmp_path, "laptop", "D:\\work\\routers", win)                   # in the laptop's half of the archive
    (tmp_path / "home" / "claude").mkdir(parents=True)
    other = "cccccccc-2222-3333-4444-555555555555"
    write(tmp_path / "home" / "claude" / encode_claude("/home/me/jobs/y") / f"{other}.jsonl", [rec("/home/me/jobs/y", "a")])
    lin = [json.loads(claude.translate_line(json.dumps(r).encode(), fmap.to_linux)) for r in win]
    both = "dddddddd-2222-3333-4444-555555555555"
    write(tmp_path / "laptop" / "claude" / encode_claude("D:\\work\\routers") / f"{both}.jsonl", win)
    write(tmp_path / "home" / "claude" / encode_claude("/home/me/routers") / f"{both}.jsonl", lin[:2])

    def plan(live):
        made = planner.make(tmp_path / "laptop", tmp_path / "home", fmap, live={"claude": live} if live else None)
        return {t["session"]: (t["status"], t["install_on"]) for t in made["threads"]}

    everything = plan(None)
    assert everything[SID] == ("only on the laptop", ["server"])
    assert everything[both] == ("the laptop is ahead", ["server"])
    now = plan({"laptop": {both}, "server": {other, both}})              # SID was removed on the laptop
    assert now[SID] == ("removed on the laptop", [])
    assert now[other] == ("only on the server", ["laptop"])
    assert now[both] == ("the laptop is ahead", ["server"])
    gone = plan({"laptop": {SID, both}, "server": {other}})              # `both` was removed on the server
    assert gone[both] == ("removed on the server", [])
    assert gone[SID] == ("only on the laptop", ["server"])
