# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Compares the two machines' copies of every thread and says what each machine lacks.

Run where both copies are on disk: on workhorse, over the two halves of the archive. Nothing is
written except the plan file.
"""
from __future__ import annotations

import collections
import time
from pathlib import Path

from . import claude
from .pathmap import FolderMap, encode_claude, is_linux, is_windows

SIDES = ("laptop", "workhorse")


def _primary(copies: list) -> dict | None:
    return max(copies, key=lambda c: c["size"]) if copies else None


def _subs(copy: dict | None) -> dict:
    """{path below the session folder: full path} for one copy's helper runs."""
    if not copy:
        return {}
    d = Path(copy["file"]).parent
    return {s.split("/", 1)[1]: d / s for s in copy["subs"]}


def plan_claude(laptop_root, home_root, fmap: FolderMap, log=lambda s: None) -> list[dict]:
    held = {"laptop": claude.threads(laptop_root), "workhorse": claude.threads(home_root)}
    out = []
    ids = sorted(held["laptop"].keys() | held["workhorse"].keys())
    for i, sid in enumerate(ids):
        if i and i % 200 == 0:
            log(f"claude: {i} of {len(ids)} threads compared")
        cp = {s: _primary(held[s].get(sid, [])) for s in SIDES}
        e = {"tool": "claude", "session": sid, "install_on": [], "notes": []}
        for s in SIDES:
            c = cp[s]
            if c:
                e[s] = {"dir": c["dir"], "cwd": c["cwd"], "size": c["size"], "subs": len(c["subs"]),
                        "rel": Path(c["file"]).parent.name + "/" + Path(c["file"]).name}
                if len(held[s][sid]) > 1:
                    e["notes"].append(f"filed under {len(held[s][sid])} folder names on the {s}: "
                                      + ", ".join(sorted(x["dir"] for x in held[s][sid])))
                if c["cwd"] and encode_claude(c["cwd"]) != c["dir"]:
                    e["notes"].append(f"on the {s} it is filed under a folder name that is not its working folder's")
        cwd = next((cp[s]["cwd"] for s in SIDES if cp[s] and cp[s]["cwd"]), "")
        if cwd and fmap.out_of_scope(cwd):
            e["status"] = "out of scope"
        elif not cp["laptop"] or not cp["workhorse"]:
            have = "laptop" if cp["laptop"] else "workhorse"
            added = fmap.learn(cwd) if cwd else None
            if added:
                e["notes"].append("pair added to the folder map: " + " = ".join(added))
            e["status"] = "only on the " + have
            e["install_on"] = ["workhorse" if have == "laptop" else "laptop"] if cwd else []
            if not cwd:
                e["notes"].append("the thread records no working folder, so it cannot be placed on the other machine")
        else:
            lc, wc = cp["laptop"]["cwd"], cp["workhorse"]["cwd"]
            if is_windows(lc) and is_linux(wc) and fmap.to_linux(lc) != wc and fmap.to_windows(wc) != lc:
                e["notes"].append("the two working folders are not a pair in the folder map")
            rel, _ = claude.relate(claude.keys(cp["laptop"]["file"]), claude.keys(cp["workhorse"]["file"]))
            need = set()
            if rel == "differ":
                e["status"] = "both copies changed"
            else:
                e["status"] = {"same": "same", "ahead": "the laptop is ahead", "behind": "workhorse is ahead"}[rel]
                if rel == "ahead":
                    need.add("workhorse")
                if rel == "behind":
                    need.add("laptop")
                ls, ws = _subs(cp["laptop"]), _subs(cp["workhorse"])
                for name in sorted(ls.keys() | ws.keys()):
                    if name not in ws:
                        need.add("workhorse")
                    elif name not in ls:
                        need.add("laptop")
                    else:
                        r, _ = claude.relate(claude.keys(ls[name]), claude.keys(ws[name]))
                        if r == "ahead":
                            need.add("workhorse")
                        elif r == "behind":
                            need.add("laptop")
                        elif r == "differ":
                            e["notes"].append("a helper run changed on both machines: " + name)
                if need and e["status"] == "same":
                    e["status"] = "same, helper runs differ"
            e["install_on"] = sorted(need)
        out.append(e)
    return out


def summary(threads: list[dict]) -> dict:
    c = collections.Counter((t["tool"], t["status"]) for t in threads)
    need = collections.Counter((t["tool"], s) for t in threads for s in t["install_on"])
    return {"by_status": {f"{k[0]}: {k[1]}": v for k, v in sorted(c.items())},
            "to_install": {f"{k[0]} on the {k[1]}": v for k, v in sorted(need.items())},
            "with_notes": sum(1 for t in threads if t["notes"])}


def make(laptop_root, home_root, fmap: FolderMap, tools=("claude",), log=lambda s: None) -> dict:
    threads = []
    if "claude" in tools:
        threads += plan_claude(Path(laptop_root) / "claude", Path(home_root) / "claude", fmap, log)
    return {"made": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "map": fmap.data, "summary": summary(threads), "threads": threads}
