# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What a model CLI reports about its usage limits, read from the fields it reports them in.

A CLI's sentences change from version to version and from model to model ("You've hit your limit",
"You've hit your Fable limit", "usage balance exhausted"). What it reports as data does not change
as often, so that is read first:

  claude  `claude -p --output-format json` gives a `rate_limit_event` record on every run, with
          the state of each usage window (how full, when it resets, `allowed` or `rejected`), and
          a result record that says `api_error_status: 429`, `api_error: usage_limit_reached` when
          a limit stopped the run. The init record names the model.
  codex   `codex exec` names its session in the header it prints; the session's file in the
          CLI's own folder holds `rate_limits`: each window with the percent used and when it
          resets.

Only when a CLI reports nothing usable are its words read, by one general rule (`said_limit`) and
one general reader of times (`reset_minutes`), not one pattern for each sentence ever seen.

Nothing here talks to the console; the runner sends on what is found.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
from pathlib import Path

MOST_HELD_MINUTES = 8 * 1440        # a weekly limit can be days away; a job is never held longer than this
# An account out of credits (a team workspace, prepaid use) does not come back at a reset: someone must add
# credits. The runner asks for this long; the console holds such a job until the owner presses Try now (at most
# MOST_HELD_MINUTES) and moves a review to another tool at once (docs/ROUTING.md).
# A prepaid balance that is used up says so too: grok answers "API error (status 402 Payment Required): Grok Build
# usage balance exhausted"; HTTP 402 is "payment required", never a window that resets. Only the CLI's own report of
# its API's 402 counts ("API error (status 402"): a "402 Payment Required" or an "http_status": 402 anywhere else in a
# run's output (a curl of a payments API the agent was working on) says nothing about the tool's account.
CREDITS = re.compile(r"out of credits|insufficient credits?|credit balance is too low|no credits? (?:left|remaining)|ask your workspace owner to refill"
                     r"|usage balance (?:is |has been |was )?exhausted|\bapi error \(status 402\b", re.I)
CREDITS_WAIT_MINUTES = 180


def out_of_credits(text: str) -> bool:
    return bool(CREDITS.search(text or ""))
WARN_AT = 0.9                       # a window this full is told to the owner before it runs out
MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
DAYS = {d: i for i, d in enumerate(("mon", "tue", "wed", "thu", "fri", "sat", "sun"))}


def model_name(model_id: str) -> str:
    """"claude-fable-5-2" -> "Fable"; a name that is not of that form is given as it is."""
    parts = (model_id or "").split("-")
    return parts[1].capitalize() if len(parts) > 2 and parts[0] == "claude" else (model_id or "")


def window_name(name: str = "", minutes: int = 0) -> str:
    """How the owner reads a window: "weekly", "5-hour", or the CLI's own name."""
    n = (name or "").lower()
    if n.startswith("seven_day_") and not n[len("seven_day_"):].startswith("overage"):
        # one model's own weekly window (seven_day_opus): its model stays in the name, so it is never read as the
        # account's plain weekly window (an overage one is the account's, read as weekly)
        return "weekly " + n[len("seven_day_"):].replace("_", " ")
    if n.startswith("seven_day") or minutes == 10080:
        return "weekly"
    if n.startswith("five_hour") or minutes == 300:
        return "5-hour"
    if minutes:
        return f"{minutes // 60}-hour" if minutes % 60 == 0 else f"{minutes}-minute"
    return n.replace("_", " ")


def _records(out: str) -> list:
    try:
        d = json.loads(out)
    except (ValueError, TypeError):
        return []
    return [r for r in (d if isinstance(d, list) else [d]) if isinstance(r, dict)]


ACCOUNT_WINDOWS = ("five_hour", "seven_day")      # claude's windows that hold every model of the account


def claude(out: str) -> dict:
    """From the output of `claude -p --output-format json`:
    {"model": "Fable", "windows": [...], "limit": {...} or None}. Empty when the output is not that."""
    recs = _records(out)
    if not recs:
        return {}
    model, info, result = "", None, {}
    for r in recs:
        if r.get("type") == "system" and r.get("subtype") == "init":
            model = r.get("model") or model
        elif r.get("type") == "rate_limit_event" and isinstance(r.get("rate_limit_info"), dict):
            info = r["rate_limit_info"]
        elif r.get("type") == "result":
            result = r
    if not model and isinstance(result.get("modelUsage"), dict) and result["modelUsage"]:
        model = next(iter(result["modelUsage"]))
    windows = []
    for name, w in ((info or {}).get("unifiedWindows") or {}).items():
        if isinstance(w, dict) and w.get("utilization") is not None:
            windows.append({"window": window_name(name), "key": name, "used": float(w["utilization"]),
                            "resets_at": int(w.get("resetsAt") or 0), "stopped": w.get("status") == "rejected"})
    stopped = (info or {}).get("status") == "rejected" or result.get("api_error_status") == 429 \
        or result.get("api_error") == "usage_limit_reached" or result.get("api_error_type") == "rate_limit_error"
    limit = None
    if stopped:
        # The record names the window it rejected (rateLimitType); with several rejected, that one decides the window,
        # its scope and its reset together, so the three always agree.
        named = str((info or {}).get("rateLimitType") or "")
        hit = next((w for w in windows if w["key"] == named), None) or next((w for w in windows if w["stopped"]), None)
        resets = int((hit or {}).get("resets_at") or (info or {}).get("resetsAt") or 0)
        key = (hit or {}).get("key") or named
        limit = {"model": model_name(model), "window": hit["window"] if hit else window_name((info or {}).get("rateLimitType", "")),
                 "resets_at": resets, "said": str(result.get("result") or "")[:300], "how": "reported",
                 # the plain 5-hour and weekly windows are the account's; any other (one model's, an overage) is not
                 "scope": "account" if key in ACCOUNT_WINDOWS else "model" if key else ""}
    return {"model": model_name(model), "windows": windows, "limit": limit}


def codex_session_file(header: str, home: Path | None = None, now: float | None = None) -> Path | None:
    """The session file of a `codex exec` run, from the session id its header names."""
    m = re.search(r"session id:\s*([0-9a-f-]{36})", header or "", re.I)
    if not m:
        return None
    root = (home or Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")) / "sessions"
    now = time.time() if now is None else now
    for back in (0, 1, 2):                          # its file is filed under the day it started, in either zone
        for when in (dt.datetime.fromtimestamp(now - back * 86400), dt.datetime.fromtimestamp(now - back * 86400, dt.timezone.utc)):
            day = root / f"{when:%Y}" / f"{when:%m}" / f"{when:%d}"
            found = sorted(day.glob(f"rollout-*{m.group(1)}.jsonl")) if day.is_dir() else []
            if found:
                return found[-1]
    found = sorted(root.glob(f"*/*/*/rollout-*{m.group(1)}.jsonl")) if root.is_dir() else []    # a session resumed days later
    return found[-1] if found else None


def _find(obj, key: str):
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            got = _find(v, key)
            if got is not None:
                return got
    elif isinstance(obj, list):
        for v in obj:
            got = _find(v, key)
            if got is not None:
                return got
    return None


def codex(header: str, model: str = "", home: Path | None = None, now: float | None = None) -> dict:
    """From a `codex exec` run: the last `rate_limits` its session file holds. A window at 100%
    or more is a limit, reset when that window resets."""
    f = codex_session_file(header, home, now)
    last = None
    if f:
        try:
            for line in open(f, encoding="utf-8", errors="replace"):
                if '"rate_limits"' not in line:
                    continue
                try:
                    got = _find(json.loads(line), "rate_limits")
                except ValueError:
                    continue
                if isinstance(got, dict):
                    last = got
        except OSError:
            pass
    if not last:
        return {}
    windows = []
    for name in ("primary", "secondary"):
        w = last.get(name)
        if isinstance(w, dict) and w.get("used_percent") is not None:
            used = float(w["used_percent"]) / 100
            windows.append({"window": window_name("", int(w.get("window_minutes") or 0)), "key": name, "used": used,
                            "resets_at": int(w.get("resets_at") or 0), "stopped": used >= 1})
    m = re.search(r"^model:\s*(\S+)", header or "", re.M)
    name = model or (m.group(1) if m else "")
    hit = [w for w in windows if w["stopped"]]
    limit = None
    if hit:
        w = max(hit, key=lambda x: x["resets_at"])
        limit = {"model": name, "window": w["window"], "resets_at": w["resets_at"], "said": "", "how": "reported",
                 "scope": "account"}          # codex's windows are its account's
    # Codex names the limit it reached in the same record ("workspace_member_credits_depleted" when a team member's
    # allowance is used up, with no window full): a credits kind is out of credits, any other a limit.
    reached = str(last.get("rate_limit_reached_type") or "")
    if reached and not limit:
        limit = {"model": name, "window": "", "resets_at": 0,      # no window says when: a test call finds out
                 "said": reached, "how": "credits" if "credit" in reached.lower() else "reported"}
    elif reached and "credit" in reached.lower():
        limit = {**limit, "said": reached, "how": "credits"}
    return {"model": name, "windows": windows, "limit": limit}


# ---------------------------------------------------------------- the words, when nothing better is reported

STRONG = re.compile(r"usage limit|rate[- ]limit|limit (?:was |has been )?reached|hit (?:your|the) [\w .-]{0,40}?limit|quota exceeded|"
                    r"out of (?:[\w ]{0,20})?(?:usage|credits)|too many requests|\b429\b|overloaded|insufficient[_ ](?:credits|quota|balance)|exceeded your (?:current )?quota", re.I)
WEAK = re.compile(r"\b(limit|quota|credits?|usage|balance|exhausted)\b", re.I)
WAIT = re.compile(r"\b(resets?|retry|try again|again (?:at|in|after)|until|wait|exhausted|upgrade|buy|top up)\b", re.I)


def said_limit(text: str) -> bool:
    """Whether a CLI's words say that a usage limit stopped it. One general rule: a phrase that
    says so outright, or a word of limits together with a word of waiting or resetting."""
    if not text:
        return False
    return bool(STRONG.search(text) or (WEAK.search(text) and WAIT.search(text)) or CREDITS.search(text))


def reset_minutes(text: str, now: float | None = None) -> int:
    """How long to wait, read from any way a time is written: a clock value, an ISO time, "in 3
    hours", a month and day with a time, a weekday with a time, a time alone. 30 minutes when
    none is given. Never more than MOST_HELD_MINUTES."""
    now = time.time() if now is None else now
    held = lambda mins: max(5, min(int(mins), MOST_HELD_MINUTES))
    zone = None
    z = re.search(r"\(([A-Za-z]+/[A-Za-z_]+)\)", text)
    if z:
        try:
            from zoneinfo import ZoneInfo
            zone = ZoneInfo(z.group(1))
        except Exception:
            zone = None
    local = dt.datetime.fromtimestamp(now, zone) if zone else dt.datetime.fromtimestamp(now).astimezone()
    m = re.search(r"(?<!\d)(1[6-9]\d{8})(?!\d)", text)                      # a clock value in seconds
    if m:
        return held((int(m.group(1)) - now) // 60 + 2)
    m = re.search(r"\b(20\d\d-\d\d-\d\dT\d\d:\d\d(?::\d\d)?(?:\.\d+)?(?:Z|[+-]\d\d:?\d\d)?)", text)
    if m:
        try:
            at = dt.datetime.fromisoformat(m.group(1).replace("Z", "+00:00"))
            at = at if at.tzinfo else at.replace(tzinfo=local.tzinfo)
            return held((at - local).total_seconds() // 60 + 2)
        except ValueError:
            pass
    m = re.search(r"\bin\s+(\d+)\s*(second|sec|minute|min|hour|hr|day)s?\b", text, re.I)
    if m:
        n, unit = int(m.group(1)), m.group(2).lower()
        return held(n / 60 if unit.startswith("s") else n if unit.startswith("m") else n * 60 if unit.startswith("h") else n * 1440)
    clock = r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b"
    m = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s*(?:at\s*)?" + clock, text, re.I)
    if m:
        hour = int(m.group(3)) % 12 + (12 if m.group(5).lower() == "pm" else 0)
        try:
            at = local.replace(month=MONTHS[m.group(1).lower()[:3]], day=int(m.group(2)), hour=hour, minute=int(m.group(4) or 0),
                               second=0, microsecond=0)
        except ValueError:
            return 30
        if at < local - dt.timedelta(days=1):
            at = at.replace(year=at.year + 1)
        return held((at - local).total_seconds() // 60 + 2)
    m = re.search(r"\b(mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s*(?:at\s*)?" + clock, text, re.I)
    if m:
        hour = int(m.group(2)) % 12 + (12 if m.group(4).lower() == "pm" else 0)
        ahead = (DAYS[m.group(1).lower()[:3]] - local.weekday()) % 7
        at = (local + dt.timedelta(days=ahead)).replace(hour=hour, minute=int(m.group(3) or 0), second=0, microsecond=0)
        if at <= local:
            at += dt.timedelta(days=7)
        return held((at - local).total_seconds() // 60 + 2)
    m = re.search(r"resets?\s*(?:at\s*)?" + clock, text, re.I) or re.search(r"\b(?:at|until)\s+" + clock, text, re.I)
    if m:
        hour = int(m.group(1)) % 12 + (12 if m.group(3).lower() == "pm" else 0)
        mins = (hour * 60 + int(m.group(2) or 0)) - (local.hour * 60 + local.minute)
        return held(mins + (1440 if mins <= 0 else 0) + 2)
    return 30


def minutes_until(epoch: int, now: float | None = None) -> int:
    now = time.time() if now is None else now
    return max(5, min(int((epoch - now) // 60) + 2, MOST_HELD_MINUTES)) if epoch else 30
