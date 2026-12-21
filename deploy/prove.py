# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What deploy/prove.sh counts with: how the test files are shared out, what a run really ran, and the pass record.

    prove.py plan N                       one line per part: the test files it runs
    prove.py syntax                       every Python file here compiles (nothing is written)
    prove.py hashes                       lock_sha256, dev_lock_sha256, inventory_sha256 and the key of the environment
    prove.py holds FREEZE                 the environment whose `pip freeze` is in FREEZE holds exactly what the two locks name
    prove.py tally OUT                    reads OUT/collected.txt, OUT/part-*.xml and OUT/part-*.rc; prints the counts as
                                          JSON; exit 1 unless every test that was collected was run, each once, and none
                                          failed or was skipped for want of something
    prove.py record OUT STATE KEY=VALUE.. writes the signed pass record into STATE/proved/ from the tally and what the
                                          script adds (deploy/release.py signs it)

Standard library only until the record is signed: it runs before anything is known about the Python it was given.
"""
from __future__ import annotations

import collections
import hashlib
import importlib.util
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
COLLECTED = re.compile(r"^(tests/(?:[^/\s]+/)*test_[^/\s]+\.py)::(.+)$")
LOCKS = ("requirements.lock", "requirements-dev.lock")
# A test that is for another operating system than the one the proof runs on carries the mark only_on, and that mark
# skips it (tests/conftest.py). The suite lists those tests as it collects, in OUT/other-system.txt. Any other skip is
# a test that did not run for want of something (a browser, a program), whatever its message says, and that is no pass.


def release():
    spec = importlib.util.spec_from_file_location("release", Path(__file__).resolve().parent / "release.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_files(repo: Path = REPO) -> list[str]:
    """Every test file there is, in any folder under tests/, as the folders hold them: no list to keep, so none to forget."""
    return sorted(f.relative_to(repo).as_posix() for f in (repo / "tests").rglob("test_*.py"))


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def lock_hash(repo: Path, name: str) -> str:
    """The hash of a lock file as git keeps it (line ends as in the repository), or "none" where there is none."""
    f = repo / name
    return sha(f.read_bytes().replace(b"\r\n", b"\n")) if f.is_file() else "none"


def inventory_hash(files: list[str]) -> str:
    """The hash of the names of the test files, one a line, sorted: what the check of a record works out from the commit."""
    return sha("".join(f + "\n" for f in sorted(files)).encode())


def hashes(repo: Path = REPO) -> dict:
    lock, dev = lock_hash(repo, LOCKS[0]), lock_hash(repo, LOCKS[1])
    return {"lock_sha256": lock, "dev_lock_sha256": dev, "inventory_sha256": inventory_hash(test_files(repo)),
            "environment_key": sha((lock + " " + dev).encode())[:16]}


def holds(freeze: str, repo: Path = REPO) -> list[str]:
    """What is wrong between an environment and the two locks (deploy/release.py: a pin it lacks or has in another
    version, a package no lock names, an entry that is no plain pin)."""
    return release().holds(freeze, [(repo / n).read_text(encoding="utf-8") for n in LOCKS if (repo / n).is_file()])


def plan(files: dict[str, int], parts: int) -> list[list[str]]:
    """The files in `parts` groups of about the same size (the biggest first, each to the lightest group so far)."""
    groups: list[list[str]] = [[] for _ in range(max(1, min(parts, len(files) or 1)))]
    weight = [0] * len(groups)
    for name in sorted(files, key=lambda n: (-files[n], n)):
        i = weight.index(min(weight))
        groups[i].append(name)
        weight[i] += files[name]
    return [sorted(g) for g in groups if g]


def syntax(repo: Path = REPO) -> list[str]:
    """Each Python file that does not compile, with why. Nothing is written beside the files."""
    bad = []
    for f in sorted(repo.rglob("*.py")):
        rel = f.relative_to(repo).as_posix()
        if rel.startswith((".git/", ".venv/", "venv/", "tmp/")) or "/node_modules/" in rel:
            continue
        try:
            compile(f.read_text(encoding="utf-8"), rel, "exec")
        except (SyntaxError, ValueError, UnicodeDecodeError) as e:
            bad.append(f"{rel}: {e}")
    return bad


def collected(out: Path) -> list[str]:
    """The id of every test pytest found (`--collect-only -q`, kept in OUT/collected.txt), as pytest names it."""
    try:
        text = (out / "collected.txt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [line.strip() for line in text.splitlines() if COLLECTED.match(line.strip())]


def test_id(classname: str, name: str, files: set[str]) -> str:
    """The id pytest gives a test, from what its report says of it: `tests.sub.test_x.TestThing` and `test_y[a]` are
    tests/sub/test_x.py::TestThing::test_y[a]. A file that could not be read at all is named by its path alone."""
    parts = (classname or name or "").split(".")
    for i in range(len(parts), 0, -1):
        f = "/".join(parts[:i]) + ".py"
        if f in files:
            return "::".join([f, *parts[i:], *([name] if classname else [])])
    return "::".join(x for x in (classname.replace(".", "/"), name) if x)


def tally(out: Path, files: list[str]) -> dict:
    """What the parts ran, read from what pytest itself wrote (one JUnit file a part), against the files there are and
    the tests pytest found.

    A run passes only when every test file was found by pytest, every test found was run exactly once (matched one
    for one by its id, so that a test run twice cannot stand in for one that was not run), none failed, none was
    skipped for want of something on the machine, and every part ended as its report says. A test skipped by its own
    mark because it is for another operating system is listed with its reason. (On 20 Dec 2026 a run script written by
    hand left three test files out, twice, and "all pass" was said.)"""
    known = set(files)
    try:
        other_system = set((out / "other-system.txt").read_text(encoding="utf-8").split("\n"))
    except OSError:
        other_system = set()
    ran: collections.Counter = collections.Counter()
    n = {"tests": 0, "failed": 0, "errors": 0, "skipped": 0}
    problems, skips, failures, wanting = [], [], [], []
    codes = sorted(out.glob("part-*.rc"))
    if not codes:
        problems.append("no part was run")
    for rc in codes:
        code = rc.read_text(encoding="utf-8").strip()
        try:
            root = ET.parse(rc.with_suffix(".xml")).getroot()
        except (OSError, ET.ParseError) as e:
            problems.append(f"{rc.stem}: no report that can be read ({e}); it ended with code {code or '?'}")
            continue
        failed_here = 0
        for case in root.iter("testcase"):
            n["tests"] += 1
            tid = test_id(case.get("classname") or "", case.get("name") or "", known)
            ran[tid] += 1
            kinds = {child.tag: child for child in case}
            if "failure" in kinds or "error" in kinds:
                n["failed" if "failure" in kinds else "errors"] += 1
                failed_here += 1
                failures.append(tid)
            elif "skipped" in kinds:
                n["skipped"] += 1
                why = " ".join((kinds["skipped"].get("message") or "").split())
                skips.append({"test": tid, "why": why})
                if tid not in other_system:
                    wanting.append(f"{tid}: {why or 'no reason given'}")
        if code != "0" and not failed_here:
            problems.append(f"{rc.stem}: ended with code {code or '?'} though its report shows no failure")
    found = collections.Counter(collected(out))
    if not found:
        problems.append("what pytest collects could not be read (collected.txt)")
    per_file = collections.Counter(t.split("::", 1)[0] for t in found)
    not_found = [f for f in files if f not in per_file]
    not_run = sorted((found - ran).elements())
    not_collected = sorted((ran - found).elements())
    passed = n["tests"] - n["failed"] - n["errors"] - n["skipped"]
    ok = not (problems or not_found or not_run or not_collected or wanting or n["failed"] or n["errors"]) and n["tests"] > 0
    return {"result": "passed" if ok else "failed", **n, "passed": passed, "collected": sum(found.values()),
            "files": len(files), "files_run": len({t.split("::", 1)[0] for t in ran} & known), "not_found": not_found,
            "collected_but_not_run": not_run[:200], "run_but_not_collected": not_collected[:200],
            "skipped_for_want_of_something": wanting, "failures": failures[:60], "skips": skips, "problems": problems,
            "inventory": {f: per_file.get(f, 0) for f in files}}


def record(out: Path, state: Path, more: dict) -> dict:
    """The pass record of a commit: made only for a run that passed, signed with this machine's key and put in place
    whole by deploy/release.py."""
    t = tally(out, test_files())
    if t["result"] != "passed":
        raise SystemExit("not recorded: the run did not pass")
    rec = {"commit": more.pop("commit"), "version": (REPO / "VERSION").read_text(encoding="utf-8").strip(), "result": "passed",
           **{k: v for k, v in hashes().items() if k != "environment_key"},
           **{k: more.pop(k, "") for k in ("installed_sha256", "migrations_rehearsed", "rehearsal")},
           "tests": t["tests"], "collected": t["collected"], "passed": t["passed"], "skipped": t["skipped"], "failed": 0,
           "errors": 0, "files": t["files"], "parts": int(more.pop("parts", 0)), "seconds": int(more.pop("seconds", 0)),
           "python": more.pop("python", ""), "ruff": more.pop("ruff", ""), "machine": more.pop("machine", ""),
           "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "by": "deploy/prove.sh", "skips": t["skips"],
           "inventory": t["inventory"]}
    rel = release()
    try:
        return rel.write_record("proved", state / "proved" / f"{rec['commit']}.json", rec)
    except rel.Refused as e:
        raise SystemExit(f"not recorded: {e}") from None


def main(argv: list[str]) -> int:
    what = argv[1] if len(argv) > 1 else ""
    if what == "plan":
        files = {f: (REPO / f).stat().st_size for f in test_files()}
        for group in plan(files, int(argv[2])):
            print(" ".join(group))
        return 0
    if what == "syntax":
        bad = syntax()
        for line in bad:
            print(line)
        return 1 if bad else 0
    if what == "hashes":
        for k, v in hashes().items():
            print(f"{k}={v}")
        return 0
    if what == "holds":
        bad = holds(Path(argv[2]).read_text(encoding="utf-8"))
        for line in bad:
            print(line)
        return 1 if bad else 0
    if what == "tally":
        t = tally(Path(argv[2]), test_files())
        print(json.dumps(t))
        said = [f"{t['tests']} tests run of {t['collected']} collected, in {t['files_run']} of {t['files']} files: "
                f"{t['passed']} passed, {t['skipped']} skipped, {t['failed']} failed, {t['errors']} errors"]
        said += [f"skipped: {s['test']}: {s['why']}" for s in t["skips"]]
        said += [f"NOT FOUND by pytest: {f}" for f in t["not_found"]]
        said += [f"COLLECTED BUT NOT RUN: {d}" for d in t["collected_but_not_run"][:40]]
        said += [f"RUN BUT NOT COLLECTED (or run twice): {d}" for d in t["run_but_not_collected"][:40]]
        said += [f"SKIPPED FOR WANT OF SOMETHING, which is no pass: {d}" for d in t["skipped_for_want_of_something"]]
        said += [f"FAILED: {f}" for f in t["failures"]] + [f"PROBLEM: {p}" for p in t["problems"]]
        for line in said:
            print("prove:   " + line, file=sys.stderr)
        return 0 if t["result"] == "passed" else 1
    if what == "record":
        rec = record(Path(argv[2]), Path(argv[3]), dict(a.split("=", 1) for a in argv[4:]))
        print(json.dumps({k: v for k, v in rec.items() if k not in ("skips", "inventory", "signature")}))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
