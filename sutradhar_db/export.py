# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tickets as files again: the readable copy of what the database holds.

Every ticket gets its front matter from the current fields (since 0.9.84 an imported one too,
never its file's own text, which can say other than its fields) and its log from the file's old
log, if it was imported, followed by one line per later event, each naming its writer.
The output is valid ledger format (docs/LEDGER-FORMAT.md) and passes `sutradhar.py check`.
"""
from __future__ import annotations

import datetime as dt
import json
import re

ORDER = ("id", "title", "status", "priority", "lane", "asked", "source", "ask", "done_means",
         "next_step", "waiting_on", "due", "evidence")
BARE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _value(v) -> str:
    if isinstance(v, str) and (BARE.match(v) or v == ""):
        return v if v else '""'
    return json.dumps(v, ensure_ascii=False)


def event_line(e: dict) -> str:
    p = e["payload"]
    if e["kind"] == "ticket.note":
        text = p.get("text", "")
    elif e["kind"] == "ticket.changed":
        sets = "; ".join(f"{k} = {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}"
                         for k, v in p["set"].items())
        text = f"{json.dumps(p['note'], ensure_ascii=False)} [{sets}]" if p.get("note") else f"[{sets}]"
    else:
        text = "created"
    at = e["at"].astimezone(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return f"- {at} [{e['writer']}] " + text.replace("\r", "").replace("\n", "\n  ")


def render(fields: dict, events: list[dict]) -> str:
    """`events` are the ticket's events in order, each with kind, at, writer, payload."""
    base, later = None, []
    for e in events:
        if e["kind"] == "ticket.imported":
            base, later = e, []
        else:
            later.append(e)
    # Always written from the stored fields, never the imported file's own text as it came: an import's file text can
    # say another question than its fields, and the working copy (which the standby shows him) must say what the
    # ledger holds. The file's own log is kept below.
    lines = ["---"]
    keys = [k for k in ORDER if k in fields] + sorted(k for k in fields if k not in ORDER)
    lines += [f"{k}: {_value(fields[k])}" for k in keys]
    lines += ["---", "", "## Log"]
    if base is not None:
        old = base["payload"]["file"]["text"].replace("\r\n", "\n").partition("## Log")[2].strip("\n")
        if old.strip():
            lines.append(old)
    lines += [event_line(e) for e in later]
    return "\n".join(lines) + "\n"


def all_rendered(conn, since: dt.datetime | None = None) -> list[dict]:
    """Every ticket (or those changed at or after `since`) as {id, last_seq, updated_at, text}."""
    q = "select id, fields, last_seq, updated_at from tickets"
    args: tuple = ()
    if since is not None:
        q += " where updated_at >= %s"
        args = (since,)
    tickets = conn.execute(q + " order by id", args).fetchall()
    if not tickets:
        return []
    ids = [t["id"] for t in tickets]
    by: dict[str, list] = {i: [] for i in ids}
    for e in conn.execute("select ticket_id, seq, kind, at, writer, payload from events "
                          "where ticket_id = any(%s) order by ticket_id, seq", (ids,)):
        by[e["ticket_id"]].append(e)
    return [{"id": t["id"], "last_seq": t["last_seq"], "updated_at": t["updated_at"],
             "text": render(t["fields"], by[t["id"]])} for t in tickets]
