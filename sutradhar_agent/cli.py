# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""`sut`: the ledger from a command line, for agents and sessions.

  sut ticket T-0001                      a ticket and its last log lines
  sut tickets [--status S] [--lane L]    list tickets
  sut note T-0001 "text"                 add a log line under your name
  sut set T-0001 key=value ... [--note "why"]
  sut new --title .. --ask .. --done-means .. --next-step .. --lane .. [--status S] [--waiting-on W]
  sut call AGENT "what to do" [--ticket T-0001]

Who you are comes from NG_NEXT_SUTRADHAR_WRITER; every write is signed with that writer's key.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys

from .client import ApiError, Client, Offline


def parse_set(pairs: list[str]) -> dict:
    out = {}
    for p in pairs:
        k, sep, v = p.partition("=")
        if not sep or not k:
            sys.exit(f"needs key=value, got {p!r}")
        out[k] = json.loads(v) if v[:1] in ('"', "[") else v
    return out


def main() -> int:
    ap = argparse.ArgumentParser(prog="sut", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ticket"); p.add_argument("id"); p.add_argument("--log", type=int, default=8)
    p = sub.add_parser("tickets"); p.add_argument("--status", default=""); p.add_argument("--lane", default="")
    p = sub.add_parser("note"); p.add_argument("id"); p.add_argument("text")
    p = sub.add_parser("set"); p.add_argument("id"); p.add_argument("pairs", nargs="+"); p.add_argument("--note", default="")
    p = sub.add_parser("new")
    for f in ("title", "ask", "done-means", "next-step", "lane"):
        p.add_argument(f"--{f}", required=True)
    p.add_argument("--status", default="open"); p.add_argument("--waiting-on", default="")
    p.add_argument("--source", default=""); p.add_argument("--due", default=""); p.add_argument("--urgent", action="store_true")
    p = sub.add_parser("call"); p.add_argument("agent"); p.add_argument("instruction"); p.add_argument("--ticket", default="")
    a = ap.parse_args()

    try:
        api = Client()
        if a.cmd == "ticket":
            t = api.call("GET", f"/api/tickets/{a.id}?log={a.log}")
            print(f"# {t['id']}")
            for k, v in t["fields"].items():
                if k != "id":
                    print(f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}")
            print("\n## Log (last lines)")
            for ln in t["log"]:
                print(f"- {ln['at'][:16]} [{ln['writer']}] {ln['text']}" if ln["at"] else ln["text"])
        elif a.cmd == "tickets":
            q = "&".join(f"{k}={v}" for k, v in (("status", a.status), ("lane", a.lane)) if v)
            for t in api.call("GET", "/api/tickets" + (f"?{q}" if q else ""))["tickets"]:
                print(f"{t['id']}  {t['status']:<15} {t['lane']:<12} {t['title']}")
        elif a.cmd == "note":
            e = api.event(a.id, "ticket.note", {"text": a.text})
            print(f"{e['ticket']} #{e['seq']} noted by {e['writer']}")
        elif a.cmd == "set":
            payload = {"set": parse_set(a.pairs)}
            if a.note:
                payload["note"] = a.note
            e = api.event(a.id, "ticket.changed", payload)
            print(f"{e['ticket']} #{e['seq']} changed by {e['writer']}")
        elif a.cmd == "new":
            tid = api.call("GET", "/api/next-ticket-id")["id"]
            fields = {"id": tid, "title": a.title, "status": a.status, "lane": a.lane,
                      "asked": dt.date.today().isoformat(), "source": a.source or f"opened by {api.w.name}",
                      "ask": a.ask, "done_means": a.done_means, "next_step": a.next_step,
                      "waiting_on": a.waiting_on, "due": a.due, "evidence": []}
            if a.urgent:
                fields["priority"] = "urgent"
            e = api.event(tid, "ticket.created", {"fields": fields})
            print(f"{e['ticket']} opened by {e['writer']}")
        elif a.cmd == "call":
            payload = {"instruction": a.instruction, "reply_thread": f"agent/{a.agent}"}
            j = api.call("POST", "/api/jobs", {"agent": a.agent, "kind": "call", "ticket": a.ticket, "payload": payload})
            print(f"queued for {a.agent}: job {j['id']}")
    except ApiError as e:
        print(f"refused: {e.detail}", file=sys.stderr)
        return 1
    except Offline as e:
        print(f"the console cannot be reached: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
