# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Routines: work a named agent does on a schedule.

A routine is one file, `<NG_NEXT_SUTRADHAR_DATA>/routines/<name>.md`:

    ---
    name: weekly-brief
    agent: helper              # the named agent that does it
    schedule: "0 9 * * 1"      # minute hour day-of-month month day-of-week (0 or 7 = Sunday)
    enabled: true
    ---
    The instruction given to the agent on every run.

Times are in the zone named by `timezone` in settings.json (UTC if not set). When a
routine is due the console queues an ordinary job for its agent. The job's id is made
from the routine's name and the minute it was due, so a restart or a second look in the
same minute can never queue it twice. A minute that passes while the console is down is
skipped, not caught up.

The agent's answer goes to the owner in that agent's thread, which also reaches his
devices. An answer that is the single word NOTHING is recorded on the run and not sent:
a routine with nothing to report stays silent.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from sutradhar_agent import profiles

NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SPACE = uuid.UUID("6f1c0c7e-5a43-4b0e-9d43-3f1d5a8f2b11")
FIELDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
SILENT = ("This is a scheduled run. Your final answer is sent to the owner. If there is nothing he needs "
          "to know or do, answer with the single word NOTHING and it will not be sent.")


@dataclass
class Routine:
    name: str
    agent: str
    schedule: str
    enabled: bool
    instruction: str


def _field(spec: str, lo: int, hi: int) -> set[int]:
    out: set[int] = set()
    for part in spec.split(","):
        rng, _, step = part.partition("/")
        n = int(step) if step else 1
        if n < 1:
            raise ValueError("step must be 1 or more")
        if rng == "*":
            a, b = lo, hi
        elif "-" in rng:
            a, b = (int(x) for x in rng.split("-", 1))
        else:
            a = b = int(rng)
        if not (lo <= a <= b <= hi):
            raise ValueError(f"{part!r} is outside {lo}-{hi}")
        out.update(range(a, b + 1, n))
    return out


def parse_schedule(text: str) -> list[set[int]]:
    parts = text.split()
    if len(parts) != 5:
        raise ValueError("a schedule has five fields: minute hour day-of-month month day-of-week")
    return [_field(p, lo, hi) for p, (lo, hi) in zip(parts, FIELDS)]


def is_due(schedule: str, at: dt.datetime) -> bool:
    """Standard cron meaning: when both day fields are restricted, either may match."""
    mi, ho, dom, mon, dow = parse_schedule(schedule)
    if at.minute not in mi or at.hour not in ho or at.month not in mon:
        return False
    wd = at.isoweekday() % 7                      # Sunday is 0
    dom_ok, dow_ok = at.day in dom, wd in dow or (wd == 0 and 7 in dow)
    dom_all, dow_all = len(dom) == 31, {1, 2, 3, 4, 5, 6} <= dow and bool(dow & {0, 7})
    if dom_all or dow_all:
        return dom_ok and dow_ok
    return dom_ok or dow_ok


def folder() -> Path:
    return profiles.data_dir() / "routines"


def load(path: Path) -> Routine:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
    if not m:
        raise ValueError("missing front matter")
    d = {}
    for line in m.group(1).split("\n"):
        k, sep, v = line.partition(":")
        if sep and k.strip() and not k.lstrip().startswith("#"):
            v = v.strip()
            d[k.strip()] = json.loads(v) if v[:1] == '"' else v.split(" #")[0].strip()
    name = d.get("name", "")
    if name != path.stem or not NAME.match(name):
        raise ValueError("name must equal the file name, lower case")
    if not d.get("agent"):
        raise ValueError("no agent")
    parse_schedule(d.get("schedule", ""))
    if not m.group(2).strip():
        raise ValueError("no instruction")
    return Routine(name, d["agent"], d["schedule"], str(d.get("enabled", "true")).lower() == "true", m.group(2).strip())


def all_routines() -> tuple[dict[str, Routine], dict[str, str]]:
    """The routines that can be read, and for each file that cannot, why."""
    good, bad = {}, {}
    if folder().is_dir():
        for p in sorted(folder().glob("*.md")):
            try:
                good[p.stem] = load(p)
            except (ValueError, OSError) as e:
                bad[p.stem] = str(e)
    return good, bad


def zone() -> dt.tzinfo:
    f = profiles.data_dir() / "settings.json"
    name = (json.loads(f.read_text(encoding="utf-8")).get("timezone") if f.is_file() else "") or "UTC"
    return ZoneInfo(name)


def job_for(r: Routine, minute: dt.datetime | None) -> tuple[uuid.UUID, dict]:
    """The job id and payload of one run. With no minute it is a run asked for by hand."""
    key = minute.strftime("%Y-%m-%dT%H:%M") if minute else uuid.uuid4().hex
    return uuid.uuid5(SPACE, f"{r.name}@{key}"), {
        "instruction": f"{SILENT}\n\n{r.instruction}", "reply_thread": f"agent/{r.agent}",
        "routine": r.name, "due": key if minute else "by hand"}


class Scheduler:
    """Looks at the clock twice a minute and queues what is due."""

    def __init__(self, enqueue, log=print):
        self.enqueue, self.log = enqueue, log
        self.told: set[str] = set()
        threading.Thread(target=self._run, daemon=True).start()

    def tick(self, now: dt.datetime) -> list[str]:
        now = now.replace(second=0, microsecond=0)
        good, bad = all_routines()
        for name, why in bad.items():
            if name not in self.told:
                self.told.add(name)
                self.log(f"routines: {name}.md cannot be used: {why}", flush=True)
        agents, queued = profiles.all_profiles(), []
        for r in good.values():
            if r.enabled and is_due(r.schedule, now):
                if r.agent not in agents:
                    self.log(f"routines: {r.name} is due but there is no agent {r.agent}", flush=True)
                    continue
                jid, payload = job_for(r, now)
                if self.enqueue(agents[r.agent], jid, payload):
                    queued.append(r.name)
                    self.log(f"routines: {r.name} queued for {r.agent}", flush=True)
        return queued

    def _run(self) -> None:
        while True:
            try:
                self.tick(dt.datetime.now(zone()))
            except Exception as e:                # one bad file or a lost connection must not stop the clock
                self.log(f"routines: {e!r}", flush=True)
            time.sleep(25)
