#!/usr/bin/env python3
# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Make agent profiles from a folder of briefs written for another agent system.

    python tools/import_personas.py SRC DEST --names a,b,c --runner runner-home --cwd /path

SRC holds one folder per agent with a BRIEF.md in it. DEST is `<NG_NEXT_SUTRADHAR_DATA>/agents`.
Only BRIEF.md is read; nothing in SRC is changed. A profile that already exists in DEST
is left alone. The brief is copied whole, under a short note that says where it came from
and that the machinery it describes is not to be used. Standard library only.
"""
import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

NOTE = """Imported on {day} from a brief written for another agent system, unchanged below the line.
That system is not in use here. Do not start anything it names (its bots, browsers, schedulers
or notify scripts), and do not write into its folders; read them only when the owner asks.
Where the brief says to report or hand work to another agent, use `sut call` and `sut note`.
Where the brief and the section on how you work here differ, the section on how you work here wins.

---

"""


def title_of(text: str, name: str) -> str:
    m = re.search(r"^(?:\*\*)?Role:(?:\*\*)?\s*(.+)$", text, re.M)
    t = m.group(1) if m else (text.strip().splitlines() or [name])[0].lstrip("# ")
    t = re.split(r"(?<=[a-z)])[.;] |, reports to ", t.strip())[0].rstrip(".")
    return t[:117] + "..." if len(t) > 120 else t


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src"); ap.add_argument("dest"); ap.add_argument("--names", required=True)
    ap.add_argument("--runner", default="runner-home"); ap.add_argument("--cwd", required=True)
    ap.add_argument("--cli", default="claude")
    a = ap.parse_args()
    src, dest = Path(a.src), Path(a.dest)
    day = dt.date.today().isoformat()
    for name in [n.strip() for n in a.names.split(",") if n.strip()]:
        if not re.match(r"^[a-z0-9][a-z0-9-]*$", name):
            sys.exit(f"{name}: a profile name is lower-case letters, digits and -")
        brief, out = src / name / "BRIEF.md", dest / f"{name}.md"
        if not brief.is_file():
            print(f"{name}: no BRIEF.md in {src / name}, skipped"); continue
        if out.exists():
            print(f"{name}: profile exists, left alone"); continue
        text = brief.read_text(encoding="utf-8").replace("\r\n", "\n").strip()
        front = {"name": name, "title": title_of(text, name), "cli": a.cli, "model": "", "mode": "",
                 "runner": a.runner, "cwd": a.cwd, "rules": [], "lanes": []}
        head = "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False) if not (k in ('name', 'cli', 'runner')) else v}"
                         for k, v in front.items())
        out.write_text(f"---\n{head}\n---\n{NOTE.format(day=day)}{text}\n", encoding="utf-8")
        print(f"{name}: profile written ({len(text)} characters of brief)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
