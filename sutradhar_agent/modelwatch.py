# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The weekly model watch, its local half (docs/ROUTING.md): what this machine's CLIs offer against the catalog.

    python -m sutradhar_agent.modelwatch [--json]

It reports, with no model and changing nothing:
- each CLI's version here, and the latest where the CLI or its package can say so;
- models a CLI offers that the catalog does not know, and catalog models this machine's CLI no longer offers;
- catalog models that retire within 30 days, and the replacement their maker names;
- how old the catalog's check is.

The routine that runs it gives this to an agent, which reads the makers' pages listed in the catalog and proposes the
catalog's changes as one ticket for the owner. Nothing in the catalog changes without his word.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from . import routing, settings


def _run(argv: list[str], timeout: int = 60) -> str:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.SubprocessError):
        return ""


def versions() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for cli, ver_cmd in (("claude", ["--version"]), ("codex", ["--version"]), ("grok", ["--version"])):
        exe = shutil.which(cli) or (str(routing.Path.home() / ".grok" / "bin" / "grok") if cli == "grok" else "")
        if not exe:
            continue
        here = re.search(r"\d+\.\d+\.\d+", _run([exe, *ver_cmd]))
        row = {"here": here.group(0) if here else ""}
        if cli == "codex" and shutil.which("npm"):
            latest = re.search(r"\d+\.\d+\.\d+", _run([shutil.which("npm"), "view", "@openai/codex", "version"]))
            row["latest"] = latest.group(0) if latest else ""
        if cli == "grok":
            said = _run([exe, "update", "--check"])
            newer = re.search(r"->\s*(\d+\.\d+\.\d+)", said)
            row["latest"] = newer.group(1) if newer else row["here"]
        out[cli] = row
    return out


def report(today: dt.date | None = None) -> dict:
    today = today or dt.date.today()
    cat = routing.catalog()
    rows = cat.get("models", [])
    offered = routing.offered_here(max_age=0)
    known = {(r.get("cli"), str(r.get("model"))) for r in rows}
    new = {cli: [m for m in ms if (cli, m) not in known and not m.endswith("-fast")] for cli, ms in offered.items()}
    gone = {cli: [r["model"] for r in rows if r.get("cli") == cli and routing.usable(r, today) and r.get("tiers")
                  and r["model"] not in ms] for cli, ms in offered.items() if cli != "claude"}
    soon = []
    for r in rows:
        try:
            when = dt.date.fromisoformat(str(r.get("retires") or ""))
        except ValueError:
            continue
        if today <= when <= today + dt.timedelta(days=30):
            soon.append({"cli": r.get("cli"), "model": r.get("model"), "retires": str(when), "replaced_by": r.get("replaced_by", "")})
    try:
        age = (today - dt.date.fromisoformat(str(cat.get("checked")))).days
    except ValueError:
        age = None
    return {"versions": versions(), "new": {k: v for k, v in new.items() if v}, "gone": {k: v for k, v in gone.items() if v},
            "retiring": soon, "catalog_age_days": age, "sources": cat.get("sources", {})}


def words(r: dict) -> str:
    lines = ["Model watch, this machine:"]
    for cli, v in sorted(r["versions"].items()):
        behind = v.get("latest") and v.get("here") and v["latest"] != v["here"]
        lines.append(f"- {cli} {v.get('here') or '?'}" + (f", latest {v['latest']}: an update waits for the owner's word" if behind else ""))
    for cli, ms in sorted(r["new"].items()):
        lines.append(f"- {cli} offers models the catalog does not know: {', '.join(ms)}")
    for cli, ms in sorted(r["gone"].items()):
        lines.append(f"- {cli} here no longer offers catalog models: {', '.join(ms)}")
    for s in r["retiring"]:
        lines.append(f"- {s['cli']} {s['model']} retires {s['retires']}" + (f"; its maker names {s['replaced_by']}" if s["replaced_by"] else ""))
    if r["catalog_age_days"] is not None:
        lines.append(f"- the catalog was last checked {r['catalog_age_days']} days ago")
    lines.append("Makers' pages to read: " + "; ".join(u for us in r["sources"].values() for u in us))
    return "\n".join(lines)


def _kept() -> Path:
    """Where the script keeps what it last reported (the routine's state folder, else the data folder's state)."""
    d = os.environ.get("NG_NEXT_SUTRADHAR_STATE_DIR")
    from . import profiles
    return (Path(d) if d else profiles.data_dir() / "state") / "model-watch.json"


def _changes(r: dict) -> list:
    return sorted([f"new {k}: {v}" for k, v in sorted(r.get("new", {}).items())]
                  + [f"gone {k}: {v}" for k, v in sorted(r.get("gone", {}).items())]
                  + [f"retiring {x.get('cli')} {x.get('model')} {x.get('retires')}" for x in r.get("retiring", [])])


def due(r: dict, today: dt.date | None = None) -> bool:
    """Whether the catalog is due its check: `model_catalog_every` days since it was last checked or last reported,
    whichever is later; or the machine shows a change not reported before (a new model, one gone, one retiring). A
    check that changed nothing in the catalog still counts: the same report is not made again the next day."""
    today = today or dt.date.today()
    every = max(1, int(settings.get("model_catalog_every")))
    try:
        kept = json.loads(_kept().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        kept = {}
    try:
        since = (today - dt.date.fromisoformat(str(kept.get("reported")))).days
    except ValueError:
        since = None
    ages = [a for a in (r.get("catalog_age_days"), since) if a is not None]
    if not ages or min(ages) >= every:
        return True
    # A report made for this very job (a retry after it was held or put back): no model has read it yet, so again.
    job = os.environ.get("NG_NEXT_SUTRADHAR_JOB", "")
    if job and kept.get("job") == job:
        return True
    return _changes(r) != kept.get("changes", [])


def reported(r: dict, today: dt.date | None = None) -> None:
    f = _kept()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"reported": str(today or dt.date.today()), "changes": _changes(r),
                             "job": os.environ.get("NG_NEXT_SUTRADHAR_JOB", "")}), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    """`--if-due`: print nothing unless the catalog is due its check (`due`), so a routine run every day starts its
    model only when the setting `model_catalog_every` says so, or when something changed (docs/ROUTINES.md)."""
    argv = sys.argv[1:] if argv is None else argv
    r = report()
    if "--if-due" in argv:
        if not due(r):
            return 0
        reported(r)
    print(json.dumps(r, indent=2) if "--json" in argv else words(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
