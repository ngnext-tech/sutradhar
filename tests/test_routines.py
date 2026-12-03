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
