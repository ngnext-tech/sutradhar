# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for opening a full session. No database and no CLI: what is written for the
launcher, and the rules around names, folders and the first message."""
import json
from pathlib import Path

import pytest

from sutradhar_agent import profiles, sessions


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_KEYS", str(tmp_path / "conf" / "writers"))
    (tmp_path / ".claude" / "sessions").mkdir(parents=True)
    (tmp_path / ".claude.json").write_text(json.dumps({"projects": {}, "other": 1}), encoding="utf-8")
    return tmp_path


def test_what_the_launcher_is_given(home, tmp_path):
    pr = profiles.Profile(name="helper", title="Helps", brief="You help.")
    rec = sessions.prepare(tmp_path / "s", pr, "Helper-1", tmp_path, "Look at the build.", True, {"NG_NEXT_SUTRADHAR_WRITER": "helper"})
    a = rec["argv"]
    assert a[0] == "--dangerously-skip-permissions" and a[-1] == "Look at the build."
    assert a[a.index("--remote-control") + 1] == "Helper-1" and a[a.index("--session-id") + 1] == rec["session_id"]
    system = Path(a[a.index("--append-system-prompt-file") + 1]).read_text(encoding="utf-8")
    assert system.startswith("You are helper: Helps") and "You help." in system and "sut notify" in system
    hooks = json.loads(Path(a[a.index("--settings") + 1]).read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    assert "sutradhar_agent.gate" in hooks[0]["hooks"][0]["command"]           # the check is attached
    quiet = sessions.prepare(tmp_path / "t", pr, "Helper-2", tmp_path, "", False, {})
    assert "--dangerously-skip-permissions" not in quiet["argv"] and quiet["argv"][-2] == "--append-system-prompt-file"


def test_a_long_or_awkward_first_message_goes_into_a_file(tmp_path):
    assert sessions.first_message("  Plain words.  ", tmp_path) == "Plain words."
    for text in ('Say "hello"', "--version", "two\nlines", "x" * 1300, "cost is $5"):
        m = sessions.first_message(text, tmp_path)
        assert m.startswith("Read the file ") and (tmp_path / "first-message.md").read_text(encoding="utf-8").strip() == text


def test_folder_trust_is_recorded_once_with_a_copy_kept(home, tmp_path):
    folder = tmp_path / "work"; folder.mkdir()
    assert sessions.trust(folder) is True and sessions.trust(folder) is False
    j = json.loads((home / ".claude.json").read_text(encoding="utf-8"))
    assert j["other"] == 1 and j["projects"][str(folder).replace("\\", "/")]["hasTrustDialogAccepted"] is True
    assert len(list((home / ".claude" / "backups").glob("claude.json.before-trust-*"))) == 1


def test_a_name_in_use_or_a_missing_folder_is_refused(home, tmp_path):
    (home / ".claude" / "sessions" / "1.json").write_text(json.dumps({"name": "Helper-1", "sessionId": "x"}), encoding="utf-8")
    with pytest.raises(sessions.Failed, match="already running"):
        sessions.pick_name("helper", "Helper-1")
    with pytest.raises(sessions.Failed, match="letters"):
        sessions.pick_name("helper", "bad name;")
    assert sessions.pick_name("helper").startswith("Helper-")
    pr = profiles.Profile(name="helper")
    with pytest.raises(sessions.Failed, match="does not exist"):
        sessions.open_session("j1", pr, {"folder": str(tmp_path / "nope")}, {})
    with pytest.raises(sessions.Failed, match="claude CLI only"):
        sessions.open_session("j2", profiles.Profile(name="other", cli="codex"), {"folder": str(tmp_path)}, {})


def test_the_session_is_confirmed_by_the_clis_own_record(home, monkeypatch):
    rec = {"session_id": "abc", "name": "Helper-1"}
    monkeypatch.setattr(sessions, "screen", lambda name: "Do you trust this folder?")
    with pytest.raises(sessions.Failed, match="did not report"):
        sessions.confirm(rec, wait=1)
    (home / ".claude" / "sessions" / "9.json").write_text(json.dumps({"sessionId": "abc", "pid": 9, "status": "idle"}), encoding="utf-8")
    assert sessions.confirm(rec, wait=2)["pid"] == 9


def test_briefs_of_an_earlier_team_become_profiles(tmp_path):
    import subprocess, sys
    src, dest = tmp_path / "team", tmp_path / "agents"
    (src / "helper").mkdir(parents=True); dest.mkdir()
    (src / "helper" / "BRIEF.md").write_text("# Helper - BRIEF\n**Role:** Keeps the books: invoices, taxes. Second sentence.\n\nRules here.\n", encoding="utf-8")
    (src / "kept").mkdir(); (src / "kept" / "BRIEF.md").write_text("# Kept", encoding="utf-8")
    (dest / "kept.md").write_text("---\nname: kept\n---\nMine.\n", encoding="utf-8")
    tool = Path(__file__).resolve().parent.parent / "tools" / "import_personas.py"
    r = subprocess.run([sys.executable, str(tool), str(src), str(dest), "--names", "helper,kept,absent", "--cwd", "/work"],
                       capture_output=True, text=True)
    assert r.returncode == 0 and "left alone" in r.stdout and "skipped" in r.stdout
    pr = profiles.load(dest / "helper.md")
    assert pr.title == "Keeps the books: invoices, taxes" and pr.runner == "runner-home" and pr.cwd == "/work"
    assert "machinery is paused" in pr.brief and pr.brief.rstrip().endswith("Rules here.")
    assert (dest / "kept.md").read_text(encoding="utf-8").endswith("Mine.\n")


def test_rules_of_an_area_are_printed_from_this_machines_copy(tmp_path, monkeypatch, capsys):
    from sutradhar_agent import cli
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_PROFILE_DIR", raising=False)
    (tmp_path / "rules").mkdir(); (tmp_path / "rules" / "posting.md").write_text("Old copy.", encoding="utf-8")
    assert cli.rules("posting") == 0 and "Old copy." in capsys.readouterr().out
    wc = tmp_path / "working-copy" / "rules"; wc.mkdir(parents=True)
    (wc / "posting.md").write_text("Drafts first.", encoding="utf-8"); (wc / "mail.md").write_text("x", encoding="utf-8")
    assert cli.rules("posting") == 0 and "Drafts first." in capsys.readouterr().out      # the mirror wins
    assert cli.rules("") == 0 and capsys.readouterr().out.split() == ["mail", "posting"]
    assert cli.rules("finance") == 1 and "no rule file" in capsys.readouterr().err
    assert cli.rules("../settings") == 1
