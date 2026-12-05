# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Command line for the thread sync.

  plan     compare both machines' copies (run on workhorse, over the archive) and write a plan
  needs    list the files one machine must be given to carry out its part of a plan
  install  carry out one machine's part of a plan; a dry run unless --apply is given
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import claude, plan as planner
from .pathmap import FolderMap


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m sutradhar_agent.threads", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--laptop", required=True, help="the archive's copy of the laptop's transcripts")
    p.add_argument("--home", required=True, help="the archive's copy of workhorse's transcripts")
    p.add_argument("--map", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--tools", default="claude")
    p = sub.add_parser("needs")
    p.add_argument("--plan", required=True)
    p.add_argument("--side", required=True, choices=planner.SIDES)
    p.add_argument("--only", default="")
    p = sub.add_parser("install")
    p.add_argument("--plan", required=True)
    p.add_argument("--side", required=True, choices=planner.SIDES)
    p.add_argument("--source", required=True, help="the other machine's transcripts (the archive, or files fetched from it)")
    p.add_argument("--root", default="", help="this machine's Claude projects folder")
    p.add_argument("--backup", required=True, help="where before-copies go")
    p.add_argument("--only", default="", help="session ids, comma separated")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--report", default="")
    a = ap.parse_args(argv)

    if a.cmd == "plan":
        fmap = FolderMap.load(a.map)
        made = planner.make(a.laptop, a.home, fmap, tuple(a.tools.split(",")), log=lambda s: print(s, file=sys.stderr))
        Path(a.out).write_text(json.dumps(made, ensure_ascii=False, indent=0), encoding="utf-8")
        print(json.dumps(made["summary"], indent=1))
        return 0

    plan = json.loads(Path(a.plan).read_text(encoding="utf-8"))
    other = "workhorse" if a.side == "laptop" else "laptop"
    only = {x for x in a.only.split(",") if x}
    todo = [t for t in plan["threads"] if a.side in t["install_on"] and other in t and (not only or t["session"] in only)]

    if a.cmd == "needs":
        for t in todo:
            d, name = t[other]["rel"].split("/", 1)
            print(f"{t['tool']}/{d}/{name}")
            if t[other]["subs"]:
                print(f"{t['tool']}/{d}/{t['session']}")
        return 0

    fmap = FolderMap(plan["map"])
    root = Path(a.root) if a.root else Path.home() / ".claude" / "projects"
    results = []
    held = claude.threads(root)
    for t in todo:
        src_dir = Path(a.source) / t["tool"] / t[other]["dir"]
        if not (src_dir / f"{t['session']}.jsonl").is_file():
            results.append({"session": t["session"], "action": "skip", "why": "the other machine's file is not in --source"})
            continue
        try:
            results.append(claude.install(t["session"], src_dir, t[other]["cwd"], root, a.side, fmap, a.backup, a.apply,
                                                here=held.get(t["session"], [])))
        except Exception as e:      # one bad thread must not stop the rest; it is reported
            results.append({"session": t["session"], "action": "error", "why": repr(e)})
    count = {}
    for r in results:
        count[r["action"]] = count.get(r["action"], 0) + 1
    out = {"made": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "side": a.side, "applied": a.apply, "count": count,
           "folders_made": sorted({r["made_folder"] for r in results if r.get("made_folder")}), "results": results}
    if a.report:
        Path(a.report).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("side", "applied", "count")}, indent=1))
    print("folders this machine lacks:", len(out["folders_made"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
