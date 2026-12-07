# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Command line for the thread sync.

  plan     compare both machines' copies (run on the server, over the archive) and write a plan
  needs    list the files one machine must be given to carry out its part of a plan
  install  carry out one machine's part of a plan; a dry run unless --apply is given
  sync     one whole pass, driven from the laptop over ssh (see sync.py)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import claude, grok, plan as planner
from .pathmap import FolderMap


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m sutradhar_agent.threads", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--laptop", required=True, help="the archive's copy of the laptop's transcripts")
    p.add_argument("--home", required=True, help="the archive's copy of the server's transcripts")
    p.add_argument("--map", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--tools", default="claude", help="claude, grok or both with a comma")
    p.add_argument("--cache", default="", help="remember comparisons of files that have not changed")
    p.add_argument("--live-laptop", default="", help="a JSON file: the ids of the threads on the laptop now "
                                                     "(a list of Claude ids, or one list for each tool)")
    p.add_argument("--live-home", default="", help="the server's own Claude projects folder, to see what is there now")
    p.add_argument("--live-home-grok", default="", help="the server's own Grok folder, to see what is there now")
    p.add_argument("--grok-routine", action="store_true",
                   help="also install Grok's one-shot runs from a machine's temp folder on the other machine")
    p = sub.add_parser("needs")
    p.add_argument("--plan", required=True)
    p.add_argument("--side", required=True, choices=planner.SIDES)
    p.add_argument("--only", default="")
    p = sub.add_parser("install")
    p.add_argument("--plan", required=True)
    p.add_argument("--side", required=True, choices=planner.SIDES)
    p.add_argument("--source", required=True, help="the other machine's transcripts (the archive, or files fetched from it)")
    p.add_argument("--root", default="", help="this machine's Claude projects folder")
    p.add_argument("--grok-root", default="", help="this machine's Grok folder")
    p.add_argument("--backup", required=True, help="where before-copies go; one folder below it for each tool but Claude")
    p.add_argument("--only", default="", help="session ids, comma separated")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--report", default="")
    p.add_argument("--json", action="store_true", help="print the counts as one JSON object")
    p = sub.add_parser("sync")
    p.add_argument("--host", required=True, help="the ssh name of the server")
    p.add_argument("--map", required=True, help="the folder map on this machine")
    p.add_argument("--backup", required=True, help="where before-copies go on this machine")
    p.add_argument("--state", default="", help="where this machine keeps the plan, reports and log")
    p.add_argument("--remote-root", default="~/sutradhar", help="Sutradhar's folder on the server")
    p.add_argument("--remote-map", default="~/sutradhar-data/reference/folder-map.json")
    p.add_argument("--artifacts", default="", help="this machine's corpus artifact folder")
    p.add_argument("--remote-artifacts", default="", help="the same folder on the server; needed with --artifacts")
    p.add_argument("--dry", action="store_true")
    p.add_argument("--bring-back", action="store_true",
                   help="also reinstall threads a machine once held and no longer does (after a reset or a loss)")
    p.add_argument("--tools", default="claude", help="claude, grok or both with a comma")
    p.add_argument("--grok-routine", action="store_true",
                   help="also install Grok's one-shot runs from a machine's temp folder on the other machine")
    a = ap.parse_args(argv)

    if a.cmd == "sync":
        from . import sync
        from ..shipper import state_dir
        r = a.remote_root
        remote = sync.Remote(a.host, f"{r}/app", f"{r}/venv/bin/python", f"{r}/work/thread-sync", f"{r}/archive",
                             a.remote_map, f"{r}/backups/thread-sync")
        state = Path(a.state) if a.state else state_dir() / "thread-sync"
        try:
            out = sync.one_pass(remote, state, Path(a.map), Path(a.backup),
                                artifacts=(Path(a.artifacts), a.remote_artifacts) if a.artifacts and a.remote_artifacts else None, apply=not a.dry,
                                bring_back=a.bring_back, tools=tuple(x for x in a.tools.split(",") if x),
                                grok_routine=a.grok_routine)
        except Exception as e:      # a scheduled run has no screen: the log is where a failure is seen
            state.mkdir(parents=True, exist_ok=True)
            with open(state / "sync.log", "a", encoding="utf-8") as f:
                f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "failed": repr(e)[:600]}) + "\n")
            raise
        if sys.stdout:
            print(json.dumps(out, indent=1, ensure_ascii=False))
        return 0

    if a.cmd == "plan":
        fmap = FolderMap.load(a.map)
        live = {"claude": {}, "grok": {}}
        if a.live_laptop:
            there = json.loads(Path(a.live_laptop).read_text(encoding="utf-8"))
            for tool, ids in (there if isinstance(there, dict) else {"claude": there}).items():
                live.setdefault(tool, {})["laptop"] = set(ids)
        if a.live_home:
            live["claude"]["server"] = set(claude.threads(a.live_home))
        if a.live_home_grok:
            live["grok"]["server"] = set(grok.threads(Path(a.live_home_grok).expanduser(), fingerprint_on=False))
        made = planner.make(a.laptop, a.home, fmap, tuple(a.tools.split(",")), log=lambda s: print(s, file=sys.stderr),
                            cache_file=a.cache or None, live={k: v for k, v in live.items() if v} or None,
                            grok_routine=a.grok_routine)
        Path(a.out).write_text(json.dumps(made, ensure_ascii=False, indent=0), encoding="utf-8")
        print(json.dumps(made["summary"], indent=1))
        return 0

    plan = json.loads(Path(a.plan).read_text(encoding="utf-8"))
    other = "server" if a.side == "laptop" else "laptop"
    only = {x for x in a.only.split(",") if x}
    todo = [t for t in plan["threads"] if a.side in t["install_on"] and other in t and (not only or t["session"] in only)]

    if a.cmd == "needs":
        for t in todo:
            d, name = t[other]["rel"].split("/", 1)
            print(f"{t['tool']}/{d}/{name}")            # a Claude transcript; for Grok, the session's folder
            if t["tool"] == "claude" and t[other]["subs"]:
                print(f"{t['tool']}/{d}/{t['session']}")
        return 0

    fmap = FolderMap(plan["map"])
    root = Path(a.root) if a.root else Path.home() / ".claude" / "projects"
    results = []
    held = claude.threads(root)
    grok_root = Path(a.grok_root) if a.grok_root else Path.home() / ".grok"
    grok_held = grok.threads(grok_root, fingerprint_on=False) if any(t["tool"] == "grok" for t in todo) else {}
    for t in todo:
        src_dir = Path(a.source) / t["tool"] / t[other]["dir"]
        if t["tool"] == "grok":
            try:
                results.append(grok.install(t["session"], src_dir / t["session"], t[other]["cwd"], grok_root, a.side, fmap,
                                            Path(a.backup) / "grok", a.apply, here=grok_held.get(t["session"], []),
                                            include_temp=True, create_workdir=a.apply))     # the plan already left one-shot runs out
            except Exception as e:
                results.append({"session": t["session"], "tool": "grok", "action": "error", "why": repr(e)})
            continue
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
    if a.json:
        print(json.dumps({"count": count, "folders_made": out["folders_made"]}))
        return 0
    print(json.dumps({k: out[k] for k in ("side", "applied", "count")}, indent=1))
    print("folders this machine lacks:", len(out["folders_made"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
