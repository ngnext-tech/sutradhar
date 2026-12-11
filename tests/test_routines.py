# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for routines: reading the files, the schedule, and what is queued. No database."""
import datetime as dt
import json

import pytest
from zoneinfo import ZoneInfo

from sutradhar_agent import profiles
from sutradhar_console import routines

FILE = """---
name: {name}
agent: helper
schedule: "{schedule}"
enabled: {enabled}
---
Look at the week and report.
"""


@pytest.fixture
def data(tmp_path, monkeypatch):
    try:
        ZoneInfo("Asia/Kolkata")
    except Exception:                    # a machine without the time zone database (the console's has it)
        pytest.skip("no time zone database on this machine")
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_PROFILE_DIR", raising=False)
    (tmp_path / "routines").mkdir(); (tmp_path / "agents").mkdir()
    (tmp_path / "agents" / "helper.md").write_text("---\nname: helper\n---\nYou help.\n", encoding="utf-8")
    (tmp_path / "settings.json").write_text(json.dumps({"timezone": "Asia/Kolkata"}), encoding="utf-8")
    return tmp_path


def put(data, name, schedule="0 9 * * 1", enabled="true"):
    (data / "routines" / f"{name}.md").write_text(FILE.format(name=name, schedule=schedule, enabled=enabled), encoding="utf-8")


def test_the_schedule_means_what_cron_means():
    mon9 = dt.datetime(2026, 12, 7, 9, 0)                                # a Monday
    assert routines.is_due("0 9 * * 1", mon9) and not routines.is_due("0 9 * * 1", mon9.replace(day=8))
    assert not routines.is_due("0 9 * * 1", mon9.replace(minute=1))
    assert routines.is_due("*/30 3-20 * * *", mon9.replace(minute=30)) and not routines.is_due("*/30 3-20 * * *", mon9.replace(hour=21))
    assert routines.is_due("30 9,17 * * *", mon9.replace(hour=17, minute=30))
    sun = dt.datetime(2026, 12, 6, 5, 0)
    assert routines.is_due("0 5 * * 0", sun) and routines.is_due("0 5 * * 7", sun)
    assert routines.is_due("0 9 1,8 12 *", dt.datetime(2026, 12, 8, 9, 0))
    assert routines.is_due("0 9 13 * 5", dt.datetime(2026, 12, 11, 9, 0))  # a Friday, or the 13th: either
    for bad in ("0 9 * *", "61 9 * * *", "0 9 * * 8", "a b c d e", "*/0 * * * *"):
        with pytest.raises(ValueError):
            routines.parse_schedule(bad)


def test_what_is_due_is_queued_once_and_a_bad_file_is_named(data):
    put(data, "weekly-brief"); put(data, "off-one", enabled="false"); put(data, "other-hour", schedule="0 10 * * 1")
    (data / "routines" / "broken.md").write_text("no front matter", encoding="utf-8")
    seen, said = {}, []
    def enqueue(pr, jid, payload):
        new = jid not in seen
        seen[jid] = (pr.name, payload)
        return new
    s = routines.Scheduler.__new__(routines.Scheduler)
    s.enqueue, s.log, s.told = enqueue, lambda *a, **k: said.append(a[0]), set()
    now = dt.datetime(2026, 12, 7, 9, 0, 20, tzinfo=routines.zone())
    assert s.tick(now) == ["weekly-brief"] and s.tick(now.replace(second=50)) == []       # same minute: once
    (agent, payload), = seen.values()
    assert agent == "helper" and payload["routine"] == "weekly-brief" and payload["reply_thread"] == "agent/helper"
    assert payload["instruction"].endswith("Look at the week and report.") and "NOTHING" in payload["instruction"]
    assert s.tick(now.replace(minute=1)) == []
    assert sum("broken.md cannot be used" in x for x in said) == 1                         # said once, not every tick
    assert str(routines.zone()) == "Asia/Kolkata"


def test_a_routine_for_a_missing_agent_is_not_queued(data):
    put(data, "weekly-brief")
    (data / "agents" / "helper.md").unlink()
    said = []
    s = routines.Scheduler.__new__(routines.Scheduler)
    s.enqueue, s.log, s.told = lambda *a: True, lambda *a, **k: said.append(a[0]), set()
    assert s.tick(dt.datetime(2026, 12, 7, 9, 0, tzinfo=routines.zone())) == [] and "no agent helper" in said[0]


def routine(data, name, head, body=""):
    (data / "routines" / f"{name}.md").write_text("---" + chr(10) + f"name: {name}" + chr(10) + "agent: helper" + chr(10)
                                                  + head + chr(10) + "---" + chr(10) + body, encoding="utf-8")
    return routines.load(data / "routines" / f"{name}.md")


def test_a_frequent_routine_needs_a_script_in_front_of_it(data):
    with pytest.raises(ValueError, match="13 times a day"):
        routine(data, "hourly", 'schedule: "0 9-21 * * *"', "Check the inbox.")
    with pytest.raises(ValueError, match="no instruction and no script"):
        routine(data, "empty", 'schedule: "0 9 * * *"')
    assert routines.runs_a_day("0 9,13,17,21 * * *") == 4 and routines.runs_a_day("*/5 3-21 * * *") == 228
    four = routine(data, "four", 'schedule: "0 9,13,17,21 * * *"', "Check the inbox.")          # four a day may go ungated
    gated = routine(data, "watch", 'schedule: "0 9-21 * * *"' + chr(10) + 'script: "watch.py --since-last"'
                    + chr(10) + "max_turns: 20" + chr(10) + "max_model_runs_a_day: 3", "Summarise what arrived.")
    only = routine(data, "meter", 'schedule: "*/10 * * * *"' + chr(10) + 'script: "meter.py"')
    assert not four.script and gated.max_turns == 20 and only.instruction == ""
    _, p = routines.job_for(gated, None)
    assert p["script"] == "watch.py --since-last" and p["max_turns"] == 20 and p["max_model_runs_a_day"] == 3
    assert "A script ran first" in p["instruction"] and p["instruction"].endswith("Summarise what arrived.")
    _, p = routines.job_for(only, None)
    assert p["instruction"] == "" and p["script"] == "meter.py" and p["reply_thread"] == "agent/helper"


def test_when_a_reminder_is_due():
    now = dt.datetime(2026, 12, 4, 10, 30, tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))
    w = lambda t: routines.parse_when(t, now).strftime("%Y-%m-%d %H:%M")
    assert w("2026-12-08 09:15") == "2026-12-08 09:15" and w("2026-12-08") == "2026-12-08 09:00"
    assert w("tomorrow 7:05") == "2026-12-05 07:05" and w("today 18:00") == "2026-12-04 18:00"
    assert w("+3h") == "2026-12-04 13:30" and w("+2d") == "2026-12-06 10:30" and w("+45m") == "2026-12-04 11:15"
    for bad in ("next week", "2026-12-01 09:00", "today 09:00", ""):
        with pytest.raises(ValueError):
            routines.parse_when(bad, now)


def test_a_script_is_run_without_a_model(data):
    import sys
    from sutradhar_agent import runner
    class Api: url = "http://x"
    scripts = data / "routines" / "scripts"; scripts.mkdir()
    (scripts / "found.py").write_text("import sys, os" + chr(10) + "print('2 replies', sys.argv[1], os.environ['NG_NEXT_SUTRADHAR_WRITER'])", encoding="utf-8")
    (scripts / "quiet.py").write_text("pass", encoding="utf-8")
    (scripts / "broken.py").write_text("raise SystemExit('the mailbox said no')", encoding="utf-8")
    assert runner.run_script("found.py since-last", Api, "runner-t", 30) == "2 replies since-last runner-t"
    assert runner.run_script("quiet.py", Api, "runner-t", 30) == ""
    with pytest.raises(runner.ScriptFailed, match="the mailbox said no"):
        runner.run_script("broken.py", Api, "runner-t", 30)
    with pytest.raises(runner.ScriptFailed, match="was not found"):
        runner.run_script("no-such-program-anywhere", Api, "runner-t", 30)


def test_the_tools_that_read_settings_alone_stop_with_the_reason(tmp_path, monkeypatch):
    """Review 163f5978 of 0.9.83: the mail watcher and the ticket import read settings.json on their own. A file that
    cannot be read, or a zone the machine does not know, stops them with a sentence; never a guessed UTC."""
    import importlib.util
    import pytest
    from pathlib import Path
    tools = Path(__file__).resolve().parent.parent / "tools"
    spec = importlib.util.spec_from_file_location("mail_watch", tools / "mail_watch.py")
    mw = importlib.util.module_from_spec(spec); spec.loader.exec_module(mw)
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    f = tmp_path / "settings.json"
    f.write_text('{"timezone": "Asia/Kolkata",}', encoding="utf-8")         # broken: stops before any zone is looked up
    with pytest.raises(SystemExit) as e:
        mw.zone_for("")
    assert "cannot be read as it is" in str(e.value), e.value
    try:
        ZoneInfo("Asia/Kolkata"); have_zones = True
    except Exception:
        have_zones = False
    if have_zones:
        f.write_text('{"timezone": "Asia/Kolkata"}', encoding="utf-8")
        assert str(mw.zone_for("")) == "Asia/Kolkata" and str(mw.zone_for("UTC")) == "UTC"
        f.write_text('{"timezone": "Asia/Kolkatta"}', encoding="utf-8")
        with pytest.raises(SystemExit) as e:
            mw.zone_for("")
        assert "no time zone is called 'Asia/Kolkatta'" in str(e.value), e.value
    # a Python with no zone data at all (Windows without tzdata): UTC still works, another name says what is missing
    import zoneinfo

    def none_known(name):
        raise zoneinfo.ZoneInfoNotFoundError(f"No time zone found with key {name}")
    monkeypatch.setattr(zoneinfo, "ZoneInfo", none_known)
    f.unlink()
    assert mw.zone_for("") == dt.timezone.utc and mw.zone_for("UTC") == dt.timezone.utc
    with pytest.raises(SystemExit) as e:
        mw.zone_for("Asia/Kolkata")
    assert "no time zone data" in str(e.value) and "tzdata" in str(e.value), e.value
    spec = importlib.util.spec_from_file_location("sutradhar_tool", tools / "sutradhar.py")
    st = importlib.util.module_from_spec(spec); spec.loader.exec_module(st)
    f.write_text('{"writer_required_from": "2026-01-01",}', encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        st.writer_required_from(tmp_path)
    assert "cannot be read as it is" in str(e.value)


def test_a_watch_report_names_the_zone_its_times_are_in(tmp_path, monkeypatch, capsys):
    """Review 050b0460 of 0.9.83: with no --tz the report's first line read "times are ;"."""
    import importlib.util
    import sys
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("mail_watch", Path(__file__).resolve().parent.parent / "tools" / "mail_watch.py")
    mw = importlib.util.module_from_spec(spec); spec.loader.exec_module(mw)
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_STATE_DIR", str(tmp_path / "state"))
    cfg = tmp_path / "app.json"
    cfg.write_text('{"allowed_mailboxes": ["a@example.org"]}', encoding="utf-8")
    monkeypatch.setattr(mw, "config_path", lambda _: cfg)
    monkeypatch.setattr(mw, "token", lambda _: "t")
    monkeypatch.setattr(mw, "ipv4_first", lambda: None)
    one = {"id": "m1", "receivedDateTime": "2026-12-04T05:10:00Z", "subject": "Hello", "bodyPreview": "Hi",
           "from": {"emailAddress": {"address": "x@example.com"}}}
    monkeypatch.setattr(mw, "fetch", lambda tok, box, folder, since: [one] if folder == "inbox" else [])
    try:
        ZoneInfo("Asia/Kolkata"); cases = [("", "UTC"), ('{"timezone": "Asia/Kolkata"}', "Asia/Kolkata")]
    except Exception:
        cases = [("", "UTC")]
    for held, zone in cases:
        (tmp_path / "settings.json").write_text(held or "{}", encoding="utf-8")
        monkeypatch.setattr(sys, "argv", ["mail_watch", "--name", f"n-{zone[:3]}", "--mailbox", "a@example.org",
                                          "--since", "2026-12-04T00:00:00Z", "--from", "example.com", "--dry"])
        assert mw.main() == 0
        first = capsys.readouterr().out.splitlines()[0]
        assert f"(times are {zone};" in first, first


def test_which_mail_a_watch_reports():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("mail_watch", Path(__file__).resolve().parent.parent / "tools" / "mail_watch.py")
    mw = importlib.util.module_from_spec(spec); spec.loader.exec_module(mw)
    hit = lambda sender, subject="", preview="": mw.matches(sender, subject, preview, ["example.com", "one@shared.net"], ["a quick check before"])
    assert hit("anyone@example.com") and hit("X@Mail.Example.com") and hit("one@shared.net")
    assert not hit("two@shared.net") and not hit("someone@notexample.com")
    assert hit("mailer-daemon@elsewhere.org", "Undeliverable: A quick check before it scales")       # a bounce names the subject
    m = {"receivedDateTime": "2026-12-04T05:10:00Z", "subject": "Re: hello", "bodyPreview": "Thanks,  not  for us.",
         "from": {"emailAddress": {"address": "a@example.com"}}}
    assert mw.line(m, "inbox", dt.timezone(dt.timedelta(hours=5, minutes=30))) ==         "- 2026-12-04 10:40 | inbox | a@example.com | Re: hello | Thanks, not for us."
