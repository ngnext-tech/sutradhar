# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for reading usage limits from what the CLIs report. The claude outputs in tests/data are
real ones (8 Dec 2026), with only what identifies the machine taken out. No database."""
import datetime as dt
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from sutradhar_agent import adapters, limits

DATA = Path(__file__).parent / "data"
try:
    KOLKATA = ZoneInfo("Asia/Kolkata")
except Exception:                        # a machine without the time zone database (the console's has it)
    pytest.skip("no time zone database on this machine", allow_module_level=True)
AT = dt.datetime(2026, 12, 8, 16, 50, tzinfo=KOLKATA).timestamp()


def test_a_limit_is_read_from_the_record_claude_reports_not_its_sentence():
    out = (DATA / "claude-limit-reached.json").read_text(encoding="utf-8")
    seen = limits.claude(out)
    assert seen["model"] == "Fable"
    lim = seen["limit"]
    assert lim["how"] == "reported" and lim["model"] == "Fable" and lim["window"] == "weekly overage included" and lim["resets_at"] == 1797094800
    assert limits.minutes_until(lim["resets_at"], AT) == (1797094800 - int(AT)) // 60 + 2
    # the same record with the sentence changed beyond recognition is still a limit
    recs = json.loads(out)
    for r in recs:
        if r["type"] == "result":
            r["result"] = "Something else entirely."
    assert limits.claude(json.dumps(recs))["limit"]["resets_at"] == 1797094800
    # the account's plain weekly window and the overage one are kept apart: only the overage one is stopped
    assert {w["window"]: w["stopped"] for w in seen["windows"]} == {"weekly": False, "weekly overage included": True}
    assert sorted(round(w["used"], 2) for w in seen["windows"]) == [0.64, 1.0]


def test_a_normal_run_reports_how_full_each_window_is_and_is_no_limit():
    seen = limits.claude((DATA / "claude-run-ok.json").read_text(encoding="utf-8"))
    assert seen["limit"] is None and seen["model"] == "Sonnet"
    assert seen["windows"] == [{"window": "weekly", "key": "seven_day", "used": 0.64, "resets_at": 1797094800, "stopped": False}]
    assert limits.claude("not json") == {} and limits.claude("") == {}


def test_the_adapter_marks_a_reported_limit_as_not_ok(monkeypatch, tmp_path):
    out = (DATA / "claude-limit-reached.json").read_text(encoding="utf-8")
    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(adapters, "run_process", lambda *a: (1, out, ""))
    from sutradhar_agent import profiles
    res = adapters.run_claude(profiles.Profile(name="helper"), "hi", str(tmp_path), {}, 30)
    assert not res.ok and res.limit["model"] == "Fable" and res.model == "Fable" and res.windows


def test_codex_windows_are_read_from_its_session_file(tmp_path):
    sid = "01a253d5-13d0-7e61-873d-b85e2d51d6ff"
    now = dt.datetime(2026, 12, 8, 12, 0).timestamp()
    day = tmp_path / "sessions" / "2026" / "12" / "08"
    day.mkdir(parents=True)
    line = lambda primary, secondary: json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
        "limit_id": "codex", "primary": {"used_percent": primary, "window_minutes": 300, "resets_at": 1796717762},
        "secondary": {"used_percent": secondary, "window_minutes": 10080, "resets_at": 1797063557}}}})
    (day / f"rollout-2026-12-08T09-36-43-{sid}.jsonl").write_text(line(20.0, 47.0) + "\n" + line(35.0, 92.0) + "\n", encoding="utf-8")
    header = f"OpenAI Codex v0.174.0\n--------\nmodel: gpt-6.1-sol\nsession id: {sid}\n--------\n"
    seen = limits.codex(header, home=tmp_path, now=now)
    assert seen["model"] == "gpt-6.1-sol" and seen["limit"] is None
    assert [(w["window"], w["used"]) for w in seen["windows"]] == [("5-hour", 0.35), ("weekly", 0.92)]   # the last report counts
    with open(day / f"rollout-2026-12-08T09-36-43-{sid}.jsonl", "a", encoding="utf-8") as f:
        f.write(line(100.0, 92.0) + "\n")
    lim = limits.codex(header, home=tmp_path, now=now)["limit"]
    assert lim["window"] == "5-hour" and lim["resets_at"] == 1796717762
    assert limits.codex("no header here", home=tmp_path, now=now) == {}


@pytest.mark.parametrize("text", [
    "You've hit your Fable limit · resets Dec 12, 10:30pm (Asia/Kolkata).",
    "You've hit your limit - resets 1:30 pm",
    "Claude usage limit reached. Resets at 3pm",
    "Your usage balance is exhausted. Top up to continue.",
    "Rate limit reached for requests. Please try again in 20s.",
    "429 Too Many Requests",
    "You have run out of credits; they renew on Sat 10:30 PM",
    "insufficient_quota: You exceeded your current quota",
    "API Error: 529 overloaded",
])
def test_the_general_rule_knows_a_limit_in_words_no_list_has_seen(text):
    assert limits.said_limit(text)


@pytest.mark.parametrize("text", [
    "", "the file was not found", "permission denied", "stopped at the limit of 60 turns before it finished",
    "TypeError: unsupported operand", "git push failed: rejected", "usage: foo [-h]",
])
def test_the_general_rule_does_not_call_an_ordinary_failure_a_limit(text):
    assert not limits.said_limit(text)


def test_a_reset_is_read_however_it_is_written():
    now = dt.datetime(2026, 12, 8, 16, 50, tzinfo=KOLKATA).timestamp()
    r = lambda text: limits.reset_minutes(text, now)
    assert r("resets Dec 12, 10:30pm (Asia/Kolkata)") == 4 * 1440 + 5 * 60 + 40 + 2
    assert r("try again in 20 minutes") == 20 and r("try again in 3 hours") == 180 and r("wait 5") == 30
    assert r("retry after 2026-12-08T12:20:00Z (Asia/Kolkata)") == 60 + 2         # 16:50 in Kolkata is 11:20 UTC
    assert r("they renew on Sat 10:30 PM (Asia/Kolkata)") == 4 * 1440 + 5 * 60 + 40 + 2
    assert r("limit resets at 6pm (Asia/Kolkata)") == 70 + 2
    assert r(f"usage limit reached|{int(now) + 3600}") == 62
    assert r("resets Mar 30, 1am (Asia/Kolkata)") == limits.MOST_HELD_MINUTES      # never longer than eight days
    assert adapters.limit_minutes("the file was not found", now) is None


@pytest.mark.parametrize("text", [
    'Error: Internal error: { "message": "API error (status 402 Payment Required): Grok Build usage balance exhausted", "http_status": 402 }',
    "Your usage balance is exhausted. Top up to continue.",
    "Credit balance is too low",
])
def test_an_empty_balance_is_out_of_credits_not_a_limit_that_resets(text):
    """0.9.84: grok's 402 "usage balance exhausted" was read as a limit that resets on a timer, so its work was tried
    again every half hour. A used-up balance comes back only when someone pays: it is out of credits."""
    assert limits.out_of_credits(text) and limits.said_limit(text)


def test_a_number_402_alone_is_not_an_empty_balance():
    assert not limits.out_of_credits("stopped at line 402 of the file")


@pytest.mark.parametrize("text", [
    "curl -i https://pay.example/charge\nHTTP/1.1 402 Payment Required\ncontent-type: application/json",
    '{"error": "card declined", "http_status": 402}',
    "The test expects 402 Payment Required when the card is declined; it got 200.",
])
def test_a_402_in_the_work_itself_is_not_the_tools_account(text):
    """An agent working on a payments API ended with curl output "HTTP/1.1 402 Payment Required" in its run's tail:
    the job was held for eight days as out of credits, its tool passed over, and the owner told to refill an account
    that was full. Only the CLI's own report of its API's 402 is the tool's account."""
    assert not limits.out_of_credits(text) and not limits.said_limit(text)
    assert limits.out_of_credits("API error (status 402 Payment Required): Grok Build usage balance exhausted")
    assert limits.out_of_credits('Error: { "message": "API error (status 402 Payment Required)", "http_status": 402 }')



def test_codex_says_which_limit_it_reached_and_a_used_up_member_allowance_is_out_of_credits(tmp_path):
    """Codex ran out of a team member's allowance with no window full: its record named the limit
    ("workspace_member_credits_depleted") and only its words were read. The record itself now says it."""
    sid = "01a2695a-81a8-7023-8618-5f7d94d2b42a"
    now = dt.datetime(2026, 12, 12, 14, 0).timestamp()
    day = tmp_path / "sessions" / "2026" / "12" / "12"
    day.mkdir(parents=True)
    rec = lambda reached, used=10.0: json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
        "limit_id": "premium", "primary": {"used_percent": used, "window_minutes": 300, "resets_at": 1796717762},
        "secondary": None, "credits": {"has_credits": False}, "rate_limit_reached_type": reached}}})
    f = day / f"rollout-2026-12-12T13-54-28-{sid}.jsonl"
    header = f"OpenAI Codex v0.180.0\n--------\nmodel: gpt-6.3-astra\nsession id: {sid}\n--------\n"
    f.write_text(rec("workspace_member_credits_depleted") + "\n", encoding="utf-8")
    lim = limits.codex(header, home=tmp_path, now=now)["limit"]
    assert lim["how"] == "credits" and lim["said"] == "workspace_member_credits_depleted" and lim["resets_at"] == 0
    f.write_text(rec(None) + "\n", encoding="utf-8")         # back: no limit, and a team pool's has_credits false is not one
    assert limits.codex(header, home=tmp_path, now=now)["limit"] is None
    f.write_text(rec("something_new") + "\n", encoding="utf-8")
    assert limits.codex(header, home=tmp_path, now=now)["limit"]["how"] == "reported"
    f.write_text(rec("workspace_member_credits_depleted", 100.0) + "\n", encoding="utf-8")
    lim = limits.codex(header, home=tmp_path, now=now)["limit"]
    assert lim["how"] == "credits" and lim["window"] == "5-hour"


def test_claudes_window_scope_and_reset_come_from_the_window_its_record_names():
    """Found in review: with two windows rejected, the window and scope came from the first listed and the reset from
    the record's own, so the account could be marked out until a model's weekly reset."""
    recs = [{"type": "system", "subtype": "init", "model": "claude-fable-5-2"},
            {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 2000000000,
             "rateLimitType": "seven_day_fable", "unifiedWindows": {
                 "five_hour": {"utilization": 1, "resetsAt": 1900000000, "status": "rejected"},
                 "seven_day_fable": {"utilization": 1, "resetsAt": 2000000000, "status": "rejected"}}}},
            {"type": "result", "is_error": True, "api_error_status": 429, "result": "limit"}]
    lim = limits.claude(json.dumps(recs))["limit"]
    assert (lim["scope"], lim["resets_at"]) == ("model", 2000000000), lim
    recs[1]["rate_limit_info"]["rateLimitType"] = "five_hour"
    lim = limits.claude(json.dumps(recs))["limit"]
    assert (lim["window"], lim["scope"], lim["resets_at"]) == ("5-hour", "account", 1900000000), lim


def test_claudes_plain_weekly_window_is_the_accounts_and_a_models_own_keeps_its_name():
    """Claude's plain weekly window (seven_day) and one model's own (seven_day_opus) were both kept as "weekly", so a
    Sonnet run reporting the account's weekly window at 93% left Opus free for a review on that account."""
    from sutradhar_agent import limits
    assert limits.window_name("seven_day") == "weekly" and limits.window_name("seven_day_opus") == "weekly opus"
    # the overage window is one model's too (limits reads its scope as the model's): never stored over the account's
    assert limits.window_name("seven_day_overage_included") == "weekly overage included" and limits.window_name("five_hour") == "5-hour"
