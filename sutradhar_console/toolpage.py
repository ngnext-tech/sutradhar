# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The Tools page's record (docs/TOOLS.md): what each machine last said of its model CLIs, and the owner's presses that
are going now.

What a machine said (account, plan, when a sign-in ends, usage, versions) is kept in one file beside the console's own
(`tools-seen.json`, readable by its user alone), so that a restart keeps it.

A press (a sign-in, an update) is kept in memory only. The address and the short code a sign-in shows, and the code he
pastes (for Codex the address his browser is sent to, pasted by him or caught by a runner on the browser's machine), are
never in the database, a file, a log or a message: a press that a restart of the console interrupts is simply pressed
again.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

from sutradhar_agent import tools

ASKED_FOR = 90              # seconds a press waits for its machine to take it
LIVE = ("asked", "starting", "yours", "waiting", "working", "testing")
# Seconds without a word from the runner after which a press is over. While he signs in, and while an update waits for
# work to end, the runner asks every second or two; while the tool's own update or the check's test runs, it does not.
QUIET = {"starting": 120, "yours": 90, "waiting": 90, "working": tools.UPDATE_FOR + 120, "testing": 20 * 60}
SHOWN_FOR = 30 * 60         # how long the end of a press stays on the page
STATES = LIVE[1:] + ("done", "failed", "stopped")
OVER = "That sign-in is over. Start it again for a new code."
NOT_THE_CODE = "That does not look like the code from the page. Copy it whole and paste it again."
NOT_THE_ADDRESS = ("That is not the address this sign-in ends at. After you sign in, copy the whole address your browser shows "
                   "(it starts with 127.0.0.1) and paste it here.")
PASTE_PROBLEMS = {"over": OVER, "code": NOT_THE_CODE, "address": NOT_THE_ADDRESS}


def reset_time(words: str, now: float, zones) -> int:
    """A tool's own words for when a window resets ("Dec 19, 10:30pm (Asia/Kolkata)", "4pm (Europe/Paris)") as a time,
    0 when they cannot be read. `zones(name)` gives the zone or raises."""
    m = re.fullmatch(r"(?:([A-Z][a-z]{2}) (\d{1,2}),? (?:at )?)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)(?: \(([A-Za-z0-9_+/-]+)\))?", (words or "").strip())
    if not m:
        return 0
    try:
        zone = zones(m.group(6)) if m.group(6) else dt.timezone.utc
        here = dt.datetime.fromtimestamp(now, zone)
        hour = int(m.group(3)) % 12 + (12 if m.group(5) == "pm" else 0)
        if m.group(1):
            month = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec").index(m.group(1)) + 1
            at = here.replace(month=month, day=int(m.group(2)), hour=hour, minute=int(m.group(4) or 0), second=0, microsecond=0)
            if at < here - dt.timedelta(days=180):          # said in December of a day in January
                at = at.replace(year=at.year + 1)
        else:
            at = here.replace(hour=hour, minute=int(m.group(4) or 0), second=0, microsecond=0)
            if at < here - dt.timedelta(minutes=5):
                at += dt.timedelta(days=1)
        return int(at.timestamp())
    except Exception:                       # an unknown zone, a day that is none: his words are shown as they are
        return 0


def told_row(row: dict, now: float, zones) -> dict | None:
    """What a runner says of one tool, cut to what the page knows. None when it is not that."""
    if not isinstance(row, dict) or row.get("cli") not in tools.CLIS:
        return None
    text = lambda k, n: " ".join(str(row.get(k) or "").split())[:n]
    version = lambda k: str(row.get(k) or "") if tools.EXACT.fullmatch(str(row.get(k) or "")) else ""
    out = {"cli": row["cli"], "installed": row.get("installed") is True, "signed_in": row.get("signed_in") if isinstance(row.get("signed_in"), bool) else None,
           "account": text("account", 120), "plan": text("plan", 40), "workspace": text("workspace", 80), "problem": text("problem", 240),
           "usage_note": text("usage_note", 160), "version": version("version"), "newest": version("newest"), "behind": row.get("behind") is True,
           "ends_at": int(row["ends_at"]) if isinstance(row.get("ends_at"), (int, float)) and 0 < row["ends_at"] < 1e11 else 0, "windows": [], "at": now}
    for w in (row.get("windows") or [])[:8] if isinstance(row.get("windows"), list) else []:
        try:
            pct = min(100.0, max(0.0, float(w.get("pct") or 0)))
            words = " ".join(str(w.get("resets") or "").split())[:60]
            out["windows"].append({"window": str(w.get("window") or "")[:30], "model": str(w.get("model") or "")[:40], "pct": round(pct),
                                   "resets_at": int(w.get("resets_at") or 0) or reset_time(words, now, zones), "resets": words})
        except (TypeError, ValueError, AttributeError):
            continue
    return out


class Desk:
    def __init__(self, file: Path, clock=time.time):
        self.file, self.clock, self.lock = file, clock, threading.RLock()
        self.rows: dict = {}        # runner -> {cli: what it last said}
        self.told: dict = {}        # what he was told of a sign-in, so it is said once
        self.asks: dict = {}        # press id -> the press, in memory only
        self.wanted: dict = {}      # runner -> when a look was asked for
        self.handed: dict = {}      # runner -> when a look was last handed out
        try:
            d = json.loads(file.read_text(encoding="utf-8"))
            self.rows = {str(r): {c: v for c, v in x.items() if c in tools.CLIS and isinstance(v, dict)} for r, x in d["rows"].items() if isinstance(x, dict)}
            self.told = dict(d.get("told") or {})
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass

    def save(self) -> None:
        with self.lock:
            try:
                self.file.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.file.with_name(f".{self.file.name}.{uuid.uuid4().hex[:8]}.tmp")
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump({"rows": self.rows, "told": self.told}, f)
                os.replace(tmp, self.file)
            except OSError:
                pass                # costs only what a restart would keep; the next look says it again

    # ---- looks
    def want_look(self, runner: str, older: float = 0) -> bool:
        """Asks a machine to look again when what it said is older than so many seconds."""
        with self.lock:
            if older and self.rows.get(runner) and all(self.clock() - v.get("at", 0) < older for v in self.rows[runner].values()):
                return False
            self.wanted[runner] = self.clock()
            return True

    def looking(self, runner: str) -> bool:
        """Whether a look that was asked for has not all come in: at most two minutes, then the page stops waiting."""
        with self.lock:
            at = self.wanted.get(runner, 0)
            seen = self.rows.get(runner) or {}
            return self.clock() - at < 120 and any(seen.get(c, {}).get("at", 0) < at for c in tools.CLIS)

    def look_due(self, runner: str, hours: float) -> list[str]:
        """The tools this machine should look at now; handed out once in two minutes."""
        with self.lock:
            now, seen = self.clock(), self.rows.get(runner) or {}
            if now - self.handed.get(runner, 0) < 120 and self.handed.get(runner, 0) >= self.wanted.get(runner, 0):
                return []
            at = self.wanted.get(runner, 0) if now - self.wanted.get(runner, 0) < 600 else 0
            due = [c for c in tools.CLIS if c not in seen or seen[c].get("at", 0) < at or (hours and now - seen[c].get("at", 0) > hours * 3600)]
            if due:
                self.handed[runner] = now
            return due

    def saw(self, runner: str, row: dict, zones) -> tuple[dict | None, dict | None]:
        """Keeps what a machine says of one tool: (before, now)."""
        with self.lock:
            kept = told_row(row, self.clock(), zones)
            if not kept:
                return None, None
            was = (self.rows.get(runner) or {}).get(kept["cli"])
            # a tool nobody ever signed in to is not one whose sign-in has ended
            kept["was_in"] = kept["signed_in"] is True or bool((was or {}).get("was_in"))
            if kept["signed_in"] is None and kept["installed"] and was and was.get("signed_in") is not None:
                # it could not be read this time: what was known of the sign-in stands, and the page says it could not be read
                kept = {**kept, **{k: was.get(k) for k in ("signed_in", "account", "plan", "workspace", "ends_at", "windows")}, "unread": True}
            self.rows.setdefault(runner, {})[kept["cli"]] = kept
        self.save()
        return was, kept

    # ---- presses
    def settle(self) -> None:
        with self.lock:
            now = self.clock()
            for k, a in list(self.asks.items()):
                if a["state"] == "asked" and now - a["at"] > ASKED_FOR:
                    self._end(a, "failed", "the machine did not answer: it is asleep or off, or runs an older Sutradhar. Press again when it is on")
                elif a["state"] in QUIET and now - a["heard"] > QUIET[a["state"]]:
                    self._end(a, "failed", "nothing more was heard from the machine; its runner may have been started again. Press again")
                elif a["state"] not in LIVE and now - a["ended"] > SHOWN_FOR:
                    del self.asks[k]

    def _end(self, a: dict, state: str, words: str = "") -> None:
        a.update(state=state, words=" ".join(words.split())[:400], ended=self.clock(), url="", code="", paste=False, address=False, given="")

    def press(self, runner: str, cli: str, what: str, version: str = "") -> dict:
        """His press. The same tool on the same machine has one at a time: a second press is the first one."""
        with self.lock:
            self.settle()
            for a in self.asks.values():
                if (a["runner"], a["cli"]) == (runner, cli) and a["state"] in LIVE:
                    return a
            for k in [k for k, a in self.asks.items() if (a["runner"], a["cli"]) == (runner, cli)]:
                del self.asks[k]
            now = self.clock()
            a = {"id": str(uuid.uuid4()), "runner": runner, "cli": cli, "what": what, "version": version, "state": "asked", "at": now, "heard": now,
                 "ended": 0, "url": "", "code": "", "paste": False, "address": False, "given": "", "pasted": False, "words": "", "jobs": 0, "stop": False}
            self.asks[a["id"]] = a
            return a

    def of(self, runner: str, cli: str) -> dict | None:
        with self.lock:
            self.settle()
            return next((a for a in self.asks.values() if (a["runner"], a["cli"]) == (runner, cli)), None)

    def take(self, runner: str) -> list[dict]:
        """The presses for this machine, each handed out once."""
        with self.lock:
            self.settle()
            out = []
            for a in self.asks.values():
                if a["runner"] == runner and a["state"] == "asked":
                    a.update(state="starting", heard=self.clock())
                    out.append({k: a[k] for k in ("id", "cli", "what", "version")})
            return out

    def mine(self, runner: str, aid) -> dict | None:
        """The press a runner speaks of: its own, and still going."""
        a = self.asks.get(str(aid or ""))
        return a if a and a["runner"] == runner and a["state"] in LIVE and a["state"] != "asked" else None

    def said(self, runner: str, d: dict) -> dict | None:
        """A runner says how a press goes. Returns the press, or None when it is none of its."""
        with self.lock:
            a, state = self.mine(runner, d.get("id")), d.get("state")
            if not a or state not in STATES:
                return None
            a["heard"] = self.clock()
            if state in ("done", "failed", "stopped"):
                self._end(a, state, str(d.get("words") or ""))
                a.update({k: str(d.get(k) or "") if tools.EXACT.fullmatch(str(d.get(k) or "")) else "" for k in ("before", "after")},
                         proven=d.get("proven") if isinstance(d.get("proven"), bool) else None, why=" ".join(str(d.get("why") or "").split())[:300])
                return a
            a["state"] = state
            if state == "yours":
                url = tools.makers_page(str(d.get("url") or ""))        # only a maker's own page is ever put on his
                code = str(d.get("code") or "")
                if not url:
                    a["stop"] = True
                    self._end(a, "failed", "the address it gave is not one of its maker's pages, so it is not shown")
                    return a
                # `address`: what he brings back is the address his browser is sent to, on the signing machine's own address
                a.update(url=url, code=code if re.fullmatch(r"[A-Z0-9-]{4,20}", code) else "", paste=d.get("paste") is True,
                         address=d.get("paste") is True and d.get("address") is True and bool(tools.back_door(url)))
            if state == "waiting":
                a["jobs"] = int(d["jobs"]) if isinstance(d.get("jobs"), int) else 0
            return a

    def asked(self, runner: str, aid) -> dict:
        """The runner asks whether he stopped it, and for the code he pasted: given once, then forgotten here."""
        with self.lock:
            a = self.mine(runner, aid)
            if not a:
                return {"stop": True}
            a["heard"] = self.clock()
            given, a["given"] = a["given"], ""
            return {"stop": a["stop"], **({"code": given} if given else {})}

    def paste(self, aid: str, code: str) -> str:
        """The code he pasted. "" when it is on its way, else why not."""
        with self.lock:
            a = self.asks.get(aid)
            if not a or a["state"] != "yours" or not a["paste"] or a["pasted"]:
                return OVER
            if a["address"]:
                there = tools.callback_of(a["url"], code)
                if not there:
                    return NOT_THE_ADDRESS
                # kept, and given to the signing machine, with the code and the mark only: not as it was pasted
                code = f"http://127.0.0.1:{there[0]}{there[1]}"
            else:
                code = tools.wait_for_code(code)
                if not code:
                    return NOT_THE_CODE
            a.update(given=code, pasted=True)
            return ""

    def catching(self, runner: str) -> list[dict]:
        """The sign-ins of other machines that wait for a browser to be sent to the signing machine's own address: where
        a runner on the browser's machine can stand in. Never the page or its mark, which only the signing runner has."""
        with self.lock:
            self.settle()
            out = []
            for a in self.asks.values():
                door = tools.back_door(a["url"]) if a["runner"] != runner and a["state"] == "yours" and a["address"] and not a["pasted"] else None
                if door:
                    out.append({"id": a["id"], "port": door[0], "path": door[1]})
            return out[:3]

    def caught(self, runner: str, aid, address) -> bool:
        """A runner on another machine caught the address a browser was sent to: taken as if he had pasted it, by the
        same check. A wrong one changes nothing, so that a page that guesses at the port cannot end his sign-in."""
        with self.lock:
            a = self.asks.get(str(aid or ""))
            return bool(a and a["runner"] != runner and self.paste(a["id"], str(address or "")) == "")

    def stop(self, aid: str) -> None:
        with self.lock:
            a = self.asks.get(aid)
            if a and a["state"] in ("asked", "starting", "yours", "waiting"):     # an update under way is not cut short
                a["stop"] = True
                if a["state"] == "asked":
                    self._end(a, "stopped")

    # ---- what he should know of a sign-in
    def ending(self, days: float) -> list[dict]:
        """The sign-ins that have ended, and those that end within so many days: the soonest first."""
        with self.lock:
            now, out = self.clock(), []
            for runner, rows in self.rows.items():
                for cli, r in rows.items():
                    if not r.get("installed"):
                        continue
                    if r.get("was_in") and (r.get("signed_in") is False or 0 < (r.get("ends_at") or 0) <= now):
                        out.append({"runner": runner, "cli": cli, "out": True, "ends_at": 0})
                    elif r.get("signed_in") and r.get("ends_at") and days and r["ends_at"] - now < days * 86400:
                        out.append({"runner": runner, "cli": cli, "out": False, "ends_at": r["ends_at"]})
            return sorted(out, key=lambda x: (x["ends_at"], x["runner"], x["cli"]))

    def to_tell(self, days: float) -> list[dict]:
        """Of those, the ones he has not been told of yet."""
        with self.lock:
            now_on = {f"{e['runner']} {e['cli']}": "out" if e["out"] else str(e["ends_at"]) for e in self.ending(days)}
            new = [e for e in self.ending(days) if self.told.get(f"{e['runner']} {e['cli']}") != now_on[f"{e['runner']} {e['cli']}"]]
            if now_on != self.told:
                self.told = now_on
                self.save()
            return new
