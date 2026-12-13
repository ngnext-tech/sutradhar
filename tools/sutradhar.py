# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Sutradhar ledger tool.

  sutradhar.py check    validate every ticket against the ledger rules
  sutradhar.py views    regenerate the generated views
  sutradhar.py stats    one-line counts

The ledger folder comes from the NG_NEXT_SUTRADHAR_DATA environment variable.
Standard library only. Makes no network calls and no model calls.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

STATUSES = ("open", "waiting-owner", "waiting-outside", "done", "dropped")
REQUIRED = ("id", "title", "status", "lane", "asked", "source", "ask", "done_means", "next_step", "waiting_on", "due", "evidence")
STALE_DAYS = 7
LOG_LINE = re.compile(r"^- (\d{4}-\d{2}-\d{2})(?: \d{2}:\d{2}(?: [A-Z]{2,4})?)?( \[[a-z0-9][a-z0-9-]*\] )?", re.M)


def data_dir() -> Path:
    d = os.environ.get("NG_NEXT_SUTRADHAR_DATA")
    if not d:
        sys.exit("NG_NEXT_SUTRADHAR_DATA is not set")
    p = Path(d)
    if not (p / "tickets").is_dir():
        sys.exit(f"no tickets folder under {p}")
    return p


def writer_required_from(d: Path) -> str:
    """Date from which log lines must name their writer. No settings file means every line."""
    f = d / "settings.json"
    if not f.is_file():
        return ""
    try:
        return json.loads(f.read_text(encoding="utf-8")).get("writer_required_from", "")
    except (OSError, ValueError, AttributeError) as e:
        sys.exit(f"{f} cannot be read as it is ({e}); fix it first")


def parse_value(raw: str):
    raw = raw.strip()
    if raw == "":
        return ""
    if raw[0] in '"[{':
        return json.loads(raw)  # strings, lists and objects (a proposal) are written as JSON, which is valid YAML
    return raw


def load(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if not m:
        raise ValueError("missing front matter")
    t = {}
    for line in m.group(1).split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        k, _, v = line.partition(":")
        t[k.strip()] = parse_value(v)
    t["_body"] = m.group(2)
    t["_path"] = path
    stamps = re.findall(r"^- (\d{4}-\d{2}-\d{2})", t["_body"], re.M)
    t["_last"] = max(stamps) if stamps else ""
    return t


def all_tickets(d: Path) -> list[dict]:
    out = []
    for p in sorted((d / "tickets").glob("*.md")):
        try:
            out.append(load(p))
        except Exception as e:  # reported by check
            out.append({"id": p.stem, "_path": p, "_error": str(e)})
    return out


def problems(t: dict, writer_from: str = "") -> list[str]:
    if "_error" in t:
        return [t["_error"]]
    p = [f"missing field: {k}" for k in REQUIRED if k not in t]
    if p:
        return p
    if t["id"] != t["_path"].stem:
        p.append("id does not match file name")
    if t["status"] not in STATUSES:
        p.append(f"unknown status: {t['status']}")
    if not t["ask"]:
        p.append("ask is empty")
    if not t["done_means"]:
        p.append("done_means is empty")
    if t["status"] in ("open", "waiting-owner", "waiting-outside") and not t["next_step"]:
        p.append("next_step is empty on a live ticket")
    if t["status"].startswith("waiting") and not t["waiting_on"]:
        p.append("waiting_on is empty on a waiting ticket")
    if t["status"] in ("done", "dropped") and not t["evidence"]:
        p.append("closed without evidence")
    log = t["_body"].partition("## Log")[2]
    for m in LOG_LINE.finditer(log):
        if m.group(1) >= writer_from and not m.group(2):
            p.append(f"log line dated {m.group(1)} does not name its writer")
    return p


def cmd_check(d: Path) -> int:
    bad = 0
    tickets = all_tickets(d)
    writer_from = writer_required_from(d)
    ids = [t.get("id") for t in tickets]
    for dup in sorted({i for i in ids if ids.count(i) > 1}):
        print(f"{dup}: duplicate id")
        bad += 1
    for t in tickets:
        for msg in problems(t, writer_from):
            print(f"{t.get('id')}: {msg}")
            bad += 1
    print(f"{len(tickets)} tickets checked, {bad} problem(s)")
    return 1 if bad else 0


def one_line(s: str, n: int = 150) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def cmd_views(d: Path) -> int:
    tickets = [t for t in all_tickets(d) if "_error" not in t]
    today = dt.date.today()
    stamp = f"_Generated {today.isoformat()} by sutradhar.py. Do not edit; change the tickets and regenerate._\n"
    views = d / "views"
    views.mkdir(exist_ok=True)

    w = [t for t in tickets if t["status"] == "waiting-owner"]
    urgent = [t for t in w if t.get("priority") == "urgent"]
    rest = [t for t in w if t.get("priority") != "urgent"]
    lines = ["# Waiting on you", "", stamp, f"{len(w)} item(s): {len(urgent)} urgent.", ""]
    for title, group in (("Urgent", urgent), ("Everything else, by lane", rest)):
        if not group:
            continue
        lines += [f"## {title}", ""]
        lane = None
        for t in sorted(group, key=lambda t: (t["lane"], t["id"])):
            if title != "Urgent" and t["lane"] != lane:
                lane = t["lane"]
                lines += ["", f"### {lane}", ""]
            lines.append(f"- **{t['id']}** {one_line(t['title'], 110)}  \n  Needs: {one_line(t['next_step'])}")
        lines.append("")
    (views / "waiting-on-owner.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    lines = ["# Open and waiting-outside tickets by lane", "", stamp]
    live = [t for t in tickets if t["status"] in ("open", "waiting-outside")]
    for lane in sorted({t["lane"] for t in live}):
        lines += ["", f"## {lane}", ""]
        for t in sorted((t for t in live if t["lane"] == lane), key=lambda t: t["id"]):
            tag = "" if t["status"] == "open" else f" _(waiting on {one_line(t['waiting_on'], 40)})_"
            lines.append(f"- **{t['id']}** {one_line(t['title'], 110)}{tag}  \n  Next: {one_line(t['next_step'])}")
    (views / "open-by-lane.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    lines = ["# Stale tickets", "", stamp, f"Live tickets whose log has not moved for {STALE_DAYS} days or more.", ""]
    n = 0
    for t in sorted(tickets, key=lambda t: t["_last"]):
        if t["status"] in ("done", "dropped") or not t["_last"]:
            continue
        age = (today - dt.date.fromisoformat(t["_last"])).days
        if age >= STALE_DAYS:
            lines.append(f"- **{t['id']}** ({age} days, {t['status']}) {one_line(t['title'], 110)}")
            n += 1
    if not n:
        lines.append("None.")
    (views / "stale.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"views written to {views}: waiting-on-owner ({len(w)}), open-by-lane ({len(live)}), stale ({n})")
    return 0


def cmd_stats(d: Path) -> int:
    tickets = [t for t in all_tickets(d) if "_error" not in t]
    counts = {s: sum(1 for t in tickets if t["status"] == s) for s in STATUSES}
    print(f"{len(tickets)} tickets: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    return 0


def main() -> int:
    cmds = {"check": cmd_check, "views": cmd_views, "stats": cmd_stats}
    if len(sys.argv) != 2 or sys.argv[1] not in cmds:
        print(__doc__)
        return 2
    return cmds[sys.argv[1]](data_dir())


if __name__ == "__main__":
    sys.exit(main())
