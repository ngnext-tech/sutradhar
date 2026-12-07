# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Compares the two machines' copies of every thread and says what each machine lacks.

Run where both copies are on disk: on the server, over the two halves of the archive. Nothing is
written except the plan file and, if asked, a cache of earlier comparisons.
"""
from __future__ import annotations

import collections
import json
import time
from pathlib import Path

from . import claude, grok
from .pathmap import FolderMap, encode_claude, is_linux, is_windows

SIDES = ("laptop", "server")


def _primary(copies: list) -> dict | None:
    return max(copies, key=lambda c: c["size"]) if copies else None


def _subs(copy: dict | None) -> dict:
    """{path below the session folder: full path} for one copy's helper runs."""
    if not copy:
        return {}
    d = Path(copy["file"]).parent
    return {s.split("/", 1)[1]: d / s for s in copy["subs"]}


def _sig(cp: dict, subs: dict) -> list:
    """What a comparison depends on: the size and time of every file of both copies. The names
    of the two sides are part of it, so a comparison remembered under other names is made again."""
    out = [list(SIDES)]
    for s in SIDES:
        out.append([cp[s]["size"], int(cp[s]["mtime"])])
        out.append(sorted([name, p.stat().st_size, int(p.stat().st_mtime)] for name, p in subs[s].items()))
    return out


def _compare_both(cp: dict, subs: dict) -> tuple[str, list, list]:
    """(status, machines that need an install, notes) for a thread both machines hold."""
    notes = []
    rel, _ = claude.relate(claude.keys(cp["laptop"]["file"]), claude.keys(cp["server"]["file"]))
    if rel == "differ":
        return "both copies changed", [], notes
    need = set()
    if rel == "ahead":
        need.add("server")
    if rel == "behind":
        need.add("laptop")
    ls, ws = subs["laptop"], subs["server"]
    for name in sorted(ls.keys() | ws.keys()):
        if name not in ws:
            need.add("server")
        elif name not in ls:
            need.add("laptop")
        else:
            r, _ = claude.relate(claude.keys(ls[name]), claude.keys(ws[name]))
            if r == "ahead":
                need.add("server")
            elif r == "behind":
                need.add("laptop")
            elif r == "differ":
                notes.append("a helper run changed on both machines: " + name)
    status = {"same": "same", "ahead": "the laptop is ahead", "behind": "the server is ahead"}[rel]
    if need and status == "same":
        status = "same, helper runs differ"
    return status, sorted(need), notes


def plan_claude(laptop_root, home_root, fmap: FolderMap, log=lambda s: None, cache: dict | None = None,
                live: dict | None = None) -> list[dict]:
    """`live` says which threads each machine holds right now: {"laptop": set of ids, "server": set}.
    The archive never forgets, so without it a thread someone removed on a machine would be
    brought back from the archive at the next pass. A thread that is in a machine's half of the
    archive but no longer on that machine was removed (or lost) there: a routine pass neither
    reinstalls it there nor spreads its archived copy. Leave `live` out to bring such threads back."""
    live = live or {}
    held = {"laptop": claude.threads(laptop_root), "server": claude.threads(home_root)}
    out = []
    ids = sorted(held["laptop"].keys() | held["server"].keys())
    compared = 0
    for sid in ids:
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
        elif not cp["laptop"] or not cp["server"]:
            have = "laptop" if cp["laptop"] else "server"
            added = fmap.learn(cwd) if cwd else None
            if added:
                e["notes"].append("pair added to the folder map: " + " = ".join(added))
            e["status"] = "only on the " + have
            e["install_on"] = ["server" if have == "laptop" else "laptop"] if cwd else []
            if not cwd:
                e["notes"].append("the thread records no working folder, so it cannot be placed on the other machine")
        else:
            lc, wc = cp["laptop"]["cwd"], cp["server"]["cwd"]
            if is_windows(lc) and is_linux(wc) and fmap.to_linux(lc) != wc and fmap.to_windows(wc) != lc:
                e["notes"].append("the two working folders are not a pair in the folder map")
            subs = {s: _subs(cp[s]) for s in SIDES}
            sig = _sig(cp, subs)
            hit = cache.get(sid) if cache is not None else None
            if hit and hit["sig"] == sig:
                status, need, notes = hit["status"], hit["install_on"], hit["notes"]
            else:
                status, need, notes = _compare_both(cp, subs)
                compared += 1
                if compared % 100 == 0:
                    log(f"claude: {compared} threads compared line by line")
                if cache is not None:
                    cache[sid] = {"sig": sig, "status": status, "install_on": need, "notes": notes}
            e["status"], e["install_on"] = status, list(need)
            e["notes"] += notes
        removed = [s for s in SIDES if cp[s] and live.get(s) is not None and sid not in live[s]]
        if removed and e["status"] != "out of scope":
            e["status"] = "removed on both machines" if len(removed) == 2 else \
                "removed on the laptop" if removed == ["laptop"] else "removed on the server"
            e["install_on"] = []
        out.append(e)
    log(f"claude: {len(ids)} threads, {compared} compared line by line, the rest known from before or held by one machine")
    return out


def _grok_sig(cp: dict) -> list:
    out = [list(SIDES)]
    for s in SIDES:
        d = Path(cp[s]["session_dir"])
        out.append([[n, (d / n).stat().st_size, int((d / n).stat().st_mtime)] for n in (grok.CHAT, grok.RESUME) if (d / n).is_file()])
    return out


def _grok_compare(cp: dict) -> tuple[str, list]:
    """(status, machines that need an install) for a Grok session both machines hold. The chat
    and the update log are each compared line by line; a line both sides changed stops the thread."""
    need, rels = set(), []
    for name in (grok.CHAT, grok.RESUME):
        lf, sf = (Path(cp[s]["session_dir"]) / name for s in SIDES)
        if not lf.is_file() and not sf.is_file():
            continue
        if not sf.is_file():
            need.add("server")
        elif not lf.is_file():
            need.add("laptop")
        else:
            rel, _ = grok.relate(grok.keys(lf), grok.keys(sf))
            if rel == "differ":
                return "both copies changed", []
            rels.append(rel)
            if rel == "ahead":
                need.add("server")
            elif rel == "behind":
                need.add("laptop")
    if len(need) == 2:
        return "both copies changed", []
    status = "the laptop is ahead" if "ahead" in rels else "the server is ahead" if "behind" in rels else "same"
    if need and status == "same":
        status = "same, one machine lacks the update log"
    return status, sorted(need)


def plan_grok(laptop_root, home_root, fmap: FolderMap, log=lambda s: None, cache: dict | None = None,
              live: dict | None = None, routine: bool = False) -> list[dict]:
    """The same comparison for Grok sessions, over the three files of each that the archive holds.

    A run under a machine's temp folder is a one-shot run: its folder is gone when it ends, so it
    could be listed on the other machine and never carried on there. Such runs stay on the machine
    that ran them unless `routine` is given; the archive and the search hold them either way.
    A session whose summary has not reached the archive yet is counted and not installed."""
    live = live or {}
    held = {"laptop": grok.threads(laptop_root, fingerprint_on=False), "server": grok.threads(home_root, fingerprint_on=False)}
    out = []
    ids = sorted(held["laptop"].keys() | held["server"].keys())
    compared = 0
    for sid in ids:
        cp = {s: _primary(held[s].get(sid, [])) for s in SIDES}
        e = {"tool": "grok", "session": sid, "install_on": [], "notes": []}
        for s in SIDES:
            c = cp[s]
            if c:
                e[s] = {"dir": c["dir"], "cwd": c["cwd"], "size": c["size"], "subs": len(c["subs"]), "rel": c["dir"] + "/" + sid,
                        "kind": c["kind"], "resumable": c["resumable"]}
        cwd = next((cp[s]["cwd"] for s in SIDES if cp[s] and cp[s]["cwd"]), "")
        listed = {s: bool(cp[s]) and grok.LISTING in cp[s]["files"] for s in SIDES}
        if cwd and fmap.out_of_scope(cwd):
            e["status"] = "out of scope"
        elif cwd and grok.is_routine_temp(cwd) and not routine:
            e["status"] = "a one-shot run, kept on the machine that ran it"
        elif not cp["laptop"] or not cp["server"]:
            have = "laptop" if cp["laptop"] else "server"
            e["status"] = "only on the " + have
            if not listed[have]:
                e["notes"].append("its summary is not in the archive yet, so it cannot be installed")
            elif not cwd:
                e["notes"].append("the session records no working folder, so it cannot be placed on the other machine")
            else:
                added = fmap.learn(cwd)
                if added:
                    e["notes"].append("pair added to the folder map: " + " = ".join(added))
                e["install_on"] = ["server" if have == "laptop" else "laptop"]
                if not cp[have]["resumable"]:
                    e["notes"].append("it has no update log, so it will be listed and cannot be resumed")
        elif not (listed["laptop"] and listed["server"]):
            e["status"] = "on both, not compared yet"
            e["notes"].append("a summary is not in the archive yet")
        else:
            sig = _grok_sig(cp)
            hit = cache.get(sid) if cache is not None else None
            if hit and hit["sig"] == sig:
                status, need = hit["status"], hit["install_on"]
            else:
                status, need = _grok_compare(cp)
                compared += 1
                if compared % 500 == 0:
                    log(f"grok: {compared} sessions compared line by line")
                if cache is not None:
                    cache[sid] = {"sig": sig, "status": status, "install_on": need}
            e["status"], e["install_on"] = status, list(need)
        removed = [s for s in SIDES if cp[s] and live.get(s) is not None and sid not in live[s]]
        if removed and e["install_on"]:
            e["status"] = "removed on both machines" if len(removed) == 2 else \
                "removed on the laptop" if removed == ["laptop"] else "removed on the server"
            e["install_on"] = []
        out.append(e)
    log(f"grok: {len(ids)} sessions, {compared} compared line by line, the rest known from before, held by one machine or left where they ran")
    return out


def summary(threads: list[dict]) -> dict:
    c = collections.Counter((t["tool"], t["status"]) for t in threads)
    need = collections.Counter((t["tool"], s) for t in threads for s in t["install_on"])
    return {"by_status": {f"{k[0]}: {k[1]}": v for k, v in sorted(c.items())},
            "to_install": {f"{k[0]} on the {k[1]}": v for k, v in sorted(need.items())},
            "with_notes": sum(1 for t in threads if t["notes"])}


def make(laptop_root, home_root, fmap: FolderMap, tools=("claude",), log=lambda s: None, cache_file=None,
         live: dict | None = None, grok_routine: bool = False) -> dict:
    cache = None
    if cache_file:
        p = Path(cache_file)
        cache = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    threads = []
    if "claude" in tools:
        threads += plan_claude(Path(laptop_root) / "claude", Path(home_root) / "claude", fmap, log,
                               None if cache is None else cache.setdefault("claude", {}), (live or {}).get("claude"))
    if "grok" in tools:
        threads += plan_grok(Path(laptop_root) / "grok", Path(home_root) / "grok", fmap, log,
                             None if cache is None else cache.setdefault("grok", {}), (live or {}).get("grok"), grok_routine)
    if cache_file:
        tmp = Path(str(cache_file) + ".tmp")
        tmp.write_text(json.dumps(cache), encoding="utf-8")
        tmp.replace(cache_file)
    return {"made": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "map": fmap.data, "summary": summary(threads), "threads": threads}
