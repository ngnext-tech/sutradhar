# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Is this installation in order? One line per check, and an exit code.

    python -m sutradhar_agent.doctor            # every check that fits this machine
    python -m sutradhar_agent.doctor --json     # the same, for a program or an agent to read
    python -m sutradhar_agent.doctor --url http://<server>:<port>     # a console that is not on this machine

Run it from the repository folder with the Python the tool uses, and with
`NG_NEXT_SUTRADHAR_DATA` set. It is made for the person or the agent who installs the tool:
each check says what it found, and a check that fails says what to do next. It changes
nothing, starts nothing and reads no login of any CLI: for a CLI it reports only whether the
command is found.

A check ends in one of four states: `ok`, `FAIL` (the installation does not work until this is
put right), `warn` (works, but something is worth knowing) and `skip` (does not apply here,
or cannot be told until an earlier check passes). The exit code is 1 if any check failed.

Which machine this is, is told from what is on it: a machine with PostgreSQL's administrative
`psql` or an installed console service is taken as the server; any other as a second machine,
where only the runner's checks are made. `--role server` or `--role second` says it outright.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

from . import about
from .settings import CONSOLE_UNIT, listens, local_url

RUNNER_UNIT = Path("/etc/systemd/system/sutradhar-runner.service")
SERVER_PACKAGES = ("psycopg", "psycopg_pool", "cryptography", "fastapi", "uvicorn", "jinja2", "multipart")
SECOND_PACKAGES = ("cryptography",)
TESTED = "Python 3.12 and PostgreSQL 16"


def _result(name: str, state: str, detail: str, fix: str = "") -> dict:
    return {"check": name, "state": state, "detail": detail, "fix": fix}


def _admin(sql: str, db: str = "postgres") -> str:
    from sutradhar_db import store
    return store.admin_psql(sql, db, tuples=True).strip()


def _unit_text() -> str:
    try:
        return CONSOLE_UNIT.read_text(encoding="utf-8")
    except OSError:
        return ""


def guess_role() -> str:
    if CONSOLE_UNIT.is_file() or shutil.which("psql"):
        return "server"
    return "second"


def python_line(v) -> tuple[str, str, str]:
    """The check command's python line: Python 3.11 or later is needed on every machine with a runner, because the
    check before commands is started with `python -P`, which an older Python refuses."""
    ok = tuple(v[:2]) >= (3, 11)
    return ("ok" if ok else "FAIL", f"{v[0]}.{v[1]}.{v[2]} at {sys.executable}",
            "" if ok else "Python 3.11 or later is needed: the check before commands is started with python -P")


def run(role: str = "", url: str = "") -> list[dict]:
    role = role or guess_role()
    out: list[dict] = []
    add = lambda *a, **k: out.append(_result(*a, **k))

    add("python", *python_line(sys.version_info))

    missing = []
    for m in (SERVER_PACKAGES if role == "server" else SECOND_PACKAGES):
        try:
            importlib.import_module(m)
        except Exception:
            missing.append(m)
    add("packages", "FAIL" if missing else "ok", f"missing: {', '.join(missing)}" if missing else "all found",
        "pip install -r requirements.txt, with the virtual environment's pip" if missing else "")

    data = os.environ.get("NG_NEXT_SUTRADHAR_DATA", "")
    if not data:
        add("data folder", "FAIL", "NG_NEXT_SUTRADHAR_DATA is not set", "set it to the private data folder (on the server: ~/sutradhar-data)")
    elif not Path(data).is_dir():
        add("data folder", "FAIL", f"{data} does not exist", f"mkdir -m 700 {data}")
    else:
        add("data folder", "ok", data)
        f = Path(data) / "settings.json"
        if f.is_file():
            try:
                held = json.loads(f.read_text(encoding="utf-8"))
                ok = isinstance(held, dict)
            except (OSError, ValueError):
                held, ok = {}, False
            zone = str(held.get("timezone") or "") if ok else ""
            zone_ok, checked = True, True
            if zone:
                from zoneinfo import ZoneInfo
                try:
                    ZoneInfo("Europe/Paris")            # a Python without zone data (Windows, no tzdata) knows no zone at all
                except Exception:
                    checked = False
                if checked:
                    try:
                        ZoneInfo(zone)
                    except Exception:
                        zone_ok = False
            if not ok:
                add("settings file", "FAIL", f"{f} is not a JSON object", "put it right; docs/SETTINGS.md lists the keys")
            elif not zone_ok:
                add("settings file", "FAIL", f"{f}: no time zone is called {zone!r}", 'use a name such as "Europe/Paris" or "UTC"')
            else:
                add("settings file", "ok", f"{f}; time zone {zone or 'UTC (none set)'}"
                    + ("" if checked else " (not checked: this Python has no zone data; schedules run on the server)"))
        else:
            add("settings file", "ok", "none; every setting has its default")

    db_ok = False
    if role == "server":
        try:
            from sutradhar_db import signing, store
        except Exception as e:
            add("database access", "skip", f"the tool's own packages do not load yet: {e}")
            store = None
        if store is not None:
            db = store.default_db()
            try:
                version = _admin("show server_version")
                add("database access", "ok", f"PostgreSQL {version}, reached with the administrative psql")
                admin = True
            except Exception as e:
                admin = False
                add("database access", "FAIL", str(e)[:200],
                    "install PostgreSQL, and let this user run `sudo -n -u postgres psql` without a password (docs/INSTALL.md, section 5)")
            if admin:
                try:
                    have = _admin("select count(*) from pg_available_extensions where name = 'plpython3u'") == "1"
                except Exception:
                    have = False
                add("PL/Python", "ok" if have else "FAIL", "available" if have else "the extension plpython3u is not available",
                    "" if have else "install the PL/Python package of your PostgreSQL version (Debian and Ubuntu: postgresql-plpython3-<version>)")
                sys_py = shutil.which("python3", path="/usr/bin:/bin") or "/usr/bin/python3"
                r = subprocess.run([sys_py, "-c", "import cryptography"], capture_output=True)
                add("cryptography for the database", "ok" if r.returncode == 0 else "FAIL",
                    f"the system Python ({sys_py}) has it" if r.returncode == 0 else f"the system Python ({sys_py}) cannot import cryptography",
                    "" if r.returncode == 0 else "install it for the system Python (Debian and Ubuntu: python3-cryptography); the database checks signatures with it")
                try:
                    exists = _admin(f"select count(*) from pg_database where datname = '{db}'") == "1"
                except Exception:
                    exists = False
                if not exists:
                    add("database", "FAIL", f"no database named {db}", "sh deploy/install-console.sh (or: python -m sutradhar_db init)")
                else:
                    files = sorted(f.stem for f in store.MIGRATIONS.glob("*.sql"))
                    try:
                        applied = set(_admin("select version from sutradhar.schema_migrations", db).split())
                    except Exception:
                        applied = set()
                    todo = [f for f in files if f not in applied]
                    add("database", "FAIL" if todo else "ok",
                        f"{db}: {len(todo)} of {len(files)} migrations not applied" if todo else f"{db}: all {len(files)} migrations applied",
                        "python -m sutradhar_db init" if todo else "")
                    if not todo:
                        try:
                            known = set(_admin("select name from sutradhar.writers", db).split())
                        except Exception:
                            known = set()
                        lacking = [n for n in ("console", "owner") if n not in known or not signing.writer_path(n).is_file()]
                        add("writers", "FAIL" if lacking else "ok",
                            f"not set up: {', '.join(lacking)}" if lacking else f"{len(known)} registered; the console's and the owner's keys are on this machine",
                            "sh deploy/install-console.sh" if lacking else "")
                        db_ok = not lacking
                        if db_ok:
                            try:
                                with store.connect(signing.load_writer("console"), db) as c:
                                    _, problems = store.verify_ledger(c)
                                    line = store.stats_line(c)
                                    busy = c.execute("select count(*) as n from sutradhar.jobs where state = 'claimed'").fetchone()["n"]
                                add("ledger", "FAIL" if problems else "ok",
                                    f"{len(problems)} problems, the first: {problems[0]}" if problems else line,
                                    "python -m sutradhar_db verify --as console" if problems else "")
                                add("jobs in hand", "ok" if not busy else "warn", f"{busy} running now",
                                    "" if not busy else "restart a service only when this is 0 (docs/INSTALL.md, section 10)")
                            except Exception as e:
                                add("ledger", "FAIL", str(e)[:200], "python -m sutradhar_db verify --as console")

    # The console, from this machine.
    if not url:
        try:
            from .client import console_url
            url = console_url()
        except Exception:
            url = local_url(_unit_text()) if (role == "server") else ""
    if not url:
        add("console answers", "FAIL", "no console address is known on this machine",
            'put "console_url" in settings.json in the data folder, or pass --url')
    else:
        try:
            with urllib.request.urlopen(url.rstrip("/") + "/api/health", timeout=6) as r:
                said = json.loads(r.read() or b"{}")
            same = said.get("version") == about.VERSION
            add("console answers", "ok" if same else "warn", f"{url} runs {said.get('version')}" + ("" if same else f"; this checkout is {about.VERSION}"),
                "" if same else "restart the console after an update, when no job is running")
        except Exception as e:
            add("console answers", "FAIL", f"{url}: {e}"[:200],
                "on the server: systemctl is-active sutradhar-console; journalctl -u sutradhar-console. From another machine: is the address reachable, and does the console listen on it?")

    if role == "server" and sys.platform.startswith("linux"):
        host, port = listens(_unit_text())
        if host:
            wide = host == "0.0.0.0"
            add("console listens on", "warn" if wide else "ok", f"{host} port {port}" + (": every interface, plain HTTP" if wide else ""),
                "allow the port only from your own networks, or install again with --host (docs/INSTALL.md, section 5)" if wide else "")
        for unit, path in (("sutradhar-console", CONSOLE_UNIT), ("sutradhar-runner", RUNNER_UNIT)):
            if not path.is_file():
                add(f"service {unit}", "FAIL" if unit.endswith("console") else "skip", "not installed",
                    f"sh deploy/install-{unit.split('-')[1]}.sh" if unit.endswith("console") else "sh deploy/install-runner.sh, when you want agent work on this machine")
                continue
            r = subprocess.run(["systemctl", "is-active", unit], capture_output=True, text=True)
            state = r.stdout.strip() or "unknown"
            add(f"service {unit}", "ok" if state == "active" else "FAIL", state, "" if state == "active" else f"journalctl -u {unit}")

    if data and Path(data).is_dir():
        try:
            from . import profiles
            good, bad = sorted(profiles.all_profiles()), profiles.unreadable()
            add("agent profiles", "FAIL" if bad else "ok",
                "; ".join(f"{f} does not load ({why})" for f, why in bad.items()) if bad
                else (", ".join(good) if good else "none yet; a named agent is a file in the data folder under agents/"),
                "put the file right: the format is in the header of sutradhar_agent/profiles.py" if bad else "")
        except Exception as e:
            add("agent profiles", "skip", str(e)[:160])

    try:
        from sutradhar_db import signing
        runners = sorted(p.stem for p in signing.keys_dir().glob("runner-*.json"))
    except Exception:
        runners = []
    add("runner key", "ok" if runners else "skip", ", ".join(runners) if runners else "no runner has a key on this machine yet")

    # What a runner here copies to the server is its owner's answer, and no answer copies nothing.
    if not runners:
        add("transcripts", "skip", "no runner on this machine, so nothing here is copied to the server")
    else:
        from . import settings, shipper
        unasked = []
        for name in runners:
            written = str(settings.get("copy_transcripts", name)).strip()
            said = settings.copy_transcripts(name)
            if said == "ask":
                unasked.append(name + ("" if written.lower() == "ask" else f" (copy_transcripts is {written!r}, which is neither \"all\" nor \"none\")"))
        if unasked:
            add("transcripts", "warn", f"{', '.join(unasked)}: {shipper.SAYS['ask'].split(' (')[0]}; search over session history has nothing from this machine",
                'ask the owner, then put "copy_transcripts": "all" or "none" in settings.json in the data folder (docs/SETTINGS.md says what each means)')
        else:
            add("transcripts", "ok", "; ".join(f"{name}: {shipper.SAYS[settings.copy_transcripts(name)]}" for name in runners))

    # Sutradhar's own small jobs are done with the tool the owner chose; none is assumed.
    if runners:
        from . import settings
        unset = [name for name in runners if not settings.helper_tool(name)]
        if unset:
            add("helper tool", "warn", f"{', '.join(unset)}: no tool is chosen for Sutradhar's own small jobs, so a long message is not split into asks and no folder is chosen for it",
                'ask the owner which of their tools does this work, then put "helper_tool": "claude", "codex" or "grok" (or several in order, "codex, grok") in settings.json in the data folder')
        else:
            add("helper tool", "ok", "; ".join(f"{name}: {', then '.join(settings.helper_tools(name))}" for name in runners))

    add("official CLIs", *tools_found())
    return out


def tools_found() -> tuple[str, str, str]:
    """(state, what was found, what to do): which model CLIs are here, of the ones `tools.CLIS` names."""
    from . import tools
    # A runner installed as a service looks on the PATH its unit file gives it, not on this shell's.
    where = os.environ.get("PATH", "")
    try:
        unit_path = re.search(r"^Environment=PATH=(.+)$", RUNNER_UNIT.read_text(encoding="utf-8"), re.M)
    except OSError:
        unit_path = None
    if unit_path:
        where = unit_path.group(1).strip() + os.pathsep + where
    found = [f"{c} ({shutil.which(c, path=where)})" for c in tools.CLIS if shutil.which(c, path=where)]
    return ("ok" if found else "warn",
            ", ".join(found) if found else f"none of {', '.join(tools.CLIS)} is found, on this shell's PATH or on the runner service's",
            "" if found else "install and sign in to at least one yourself, as the user the runner runs as; a runner starts no agent work without one. "
                             "The runner service's PATH is in its unit file (docs/INSTALL.md, section 8)")


def render(results: list[dict]) -> str:
    wide = max(len(r["check"]) for r in results)
    lines = []
    for r in results:
        line = f"{r['state']:<4} | {r['check']:<{wide}} | {r['detail']}"
        if r["fix"]:
            line += f"\n     | {'':<{wide}} | do: {r['fix']}"
        lines.append(line)
    n = {s: sum(1 for r in results if r["state"] == s) for s in ("ok", "FAIL", "warn", "skip")}
    lines.append(f"{about.line()}: {n['ok']} ok, {n['FAIL']} failed, {n['warn']} to know, {n['skip']} skipped")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m sutradhar_agent.doctor", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true", help="print the checks as JSON")
    ap.add_argument("--role", choices=("server", "second"), default="", help="which machine this is, when the guess is wrong")
    ap.add_argument("--url", default="", help="the console's address, when it is not in the settings")
    a = ap.parse_args()
    results = run(a.role, a.url)
    print(json.dumps({"version": about.VERSION, "checks": results}, indent=1) if a.json else render(results))
    return 1 if any(r["state"] == "FAIL" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
