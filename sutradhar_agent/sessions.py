# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Opening a full session of the model CLI on this machine, for the owner to work in.

A normal job is a one-shot run: the runner starts the CLI, takes its answer and the CLI
ends. A `session` job is different. The runner starts the same official CLI the way the
owner starts it by hand: interactive, visible, with remote control on so it also shows in
the vendor's own apps. On Windows that is a new tab of Windows Terminal; elsewhere it is a
tmux session on a socket of Sutradhar's own, which the owner can attach to.

What the runner adds at launch, and only for this one session (nothing is written to the
CLI's own settings, so sessions the owner starts by hand behave exactly as before):
  * the named agent's brief, as an addition to the system prompt;
  * the check before each command (`gate.py`), as the CLI's own pre-tool hook;
  * the agent's identity for the `sut` command.

Every launch gets a name that is not in use and a session id chosen here, and is confirmed
by the CLI's own record of running sessions, not by guessing from a process list.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

from sutradhar_db import signing

from . import adapters, settings

REPO = Path(__file__).resolve().parent.parent
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")
SOCKET = "sutradhar"                    # tmux socket of our own: other tmux sessions on the machine are never touched
# Left in the environment by a parent session or an agent shell; they do not belong in a
# session a person will use (the first turns transcript saving off).
LEAKED = ("NO_COLOR", "AI_AGENT", "GIT_EDITOR", "GIT_TERMINAL_PROMPT", "GIT_ASKPASS", "GCM_INTERACTIVE",
          "COREPACK_ENABLE_AUTO_PIN", "PSExecutionPolicyPreference", "PYTHONIOENCODING",
          "NoDefaultCurrentDirectoryInExePath")
HOW = """## How this session works
- You were started through Sutradhar as a full interactive session for the owner. He talks to you here, in the terminal or through the CLI's own apps.
- The ledger is the record. The `sut` command reads and writes it under your name: `sut ticket T-0001`, `sut tickets --status open`, `sut note T-0001 "text"`, `sut set T-0001 key=value --note "why"`, `sut new ...`, `sut call AGENT "what to do"`, `sut notify "text"` (the only way to notify the owner's phone), `sut remind WHEN "text"` (a follow-up you promise is set with this, or not promised).
- You do the whole of what you are asked, yourself. Before working in an area that is not your usual one, read its rules: `sut rules` lists the areas, `sut rules AREA` prints one.
- A line "Attached: `PATH`" in the owner's message is a file he gave you (a screenshot, a document, a video), kept on {server}. Open it and use it; never answer as if you had seen it when you have not. An image, a PDF or a text file can be read directly. If this machine is not {server}, `sut fetch PATH` brings it here and prints where it is. A video cannot be watched: take frames or sound out of it with the tools on the machine, and say that is what you did.
- Search before you investigate and before you ask the owner: `sut search "words"` covers the ledger, Sutradhar's own files and every past session on both machines. Exact text first (an alert's words, a path, an address, an id). A hit is a lead with a date, not proof: check the live system before acting, and say in your answer which facts are from the record and which you checked now. No guess is written as a fact.
- A file you mention to the owner must be one he can open from his phone: a full path on {server} becomes a link in the console; a file on any other machine needs `sut attach FILE` first.
- He reads your answer on a phone as often as on a PC, in a narrow column, and the reader may not be technical. Write your final answer in this order. First, in a sentence or two: what happened or what you found, and whether he must do anything. Then what he will see next, and when. Then, each under its own plain label, what you did not check and anything you said earlier that was wrong. Last, under "Details, for the record", the evidence, a line each. A reader who stops before the details must have lost nothing he has to act on.
- Say a state in plain words ("it is set up and has not run yet"), not in a tool's ("state Ready", "the trigger fires"). No decoration: no boxes, rules or headings drawn with symbols.
- Write an exact value exactly, once, as code: a commit as its id (12 characters or all of it), a file or a folder as its full path, an exact time with its date and offset (`2026-12-13T17:20:15+05:30`). The console shows each in a plain form, made from the value itself: a commit as its version, its day and time, and whether it is what runs; a path as its name and where it lives; a time as a clock reads it. The exact value stays a press away, and other agents and the search read what you wrote. Do not write the version beside a commit ("0.9.94 at ..."): the console shows the version with the commit, and it would be read twice. Never write a plain name of your own in place of the value ("the 13 Dec release" for a commit): a name can be wrong, the value cannot. When two times are seconds apart and that is the point, say the difference in words. Do not give him an address or a name that only this machine can use (`http://127.0.0.1:...`, a setting's key such as `review_baselines`): say what answered and what it said, and name a setting as its row on the Settings page names it, saying it is under Settings (a few settings have no row there and are changed in the settings file: say that, and which file).
- Before each command you issue, a check runs. If it stops a command it tells you why. Do not try another way to do the same thing; tell the owner.
- Do not call something done unless you checked it, and say what the evidence is."""


class Failed(Exception):
    pass


def sessions_dir() -> Path:
    return signing.keys_dir().parent / "sessions"


def cli_records() -> list[dict]:
    """The CLI's own record of sessions running on this machine, one file per process."""
    out = []
    for f in (Path.home() / ".claude" / "sessions").glob("*.json"):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return out


def is_trusted(folder: Path) -> bool:
    """Whether the CLI already counts the folder as trusted (its own flag)."""
    p = Path.home() / ".claude.json"
    try:
        j = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (j.get("projects") or {}).get(str(folder).replace("\\", "/"), {}).get("hasTrustDialogAccepted") is True


def trust(folder: Path) -> bool:
    """Record the folder as trusted for the CLI (the flag its own trust question sets), so
    no question waits at the machine. The owner naming the folder is the approval. Returns
    True if the file was changed; a copy of it is kept first."""
    p = Path.home() / ".claude.json"
    if not p.is_file():
        return False
    j = json.loads(p.read_text(encoding="utf-8"))
    proj = j.setdefault("projects", {}).setdefault(str(folder).replace("\\", "/"), {})
    if proj.get("hasTrustDialogAccepted") is True:
        return False
    bak = Path.home() / ".claude" / "backups"
    bak.mkdir(parents=True, exist_ok=True)
    shutil.copy2(p, bak / ("claude.json.before-trust-" + time.strftime("%Y%m%d-%H%M%S")))
    proj["hasTrustDialogAccepted"] = True
    tmp = p.with_name(p.name + ".tmp-trust")
    tmp.write_text(json.dumps(j, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)
    return True


def pick_name(agent: str, wanted: str = "") -> str:
    name = wanted or f"{agent.capitalize()}-{time.strftime('%d%H%M')}"
    if not NAME.match(name):
        raise Failed(f"session name {name!r}: use letters, digits, - and _ only")
    if any(r.get("name") == name for r in cli_records()):
        raise Failed(f"a session named {name} is already running on this machine; pick another name")
    return name


def first_message(text: str, folder: Path) -> str:
    """The first message is handed to the CLI on its command line, so it is kept short and
    plain. Anything long or with awkward characters goes into a file the message points to."""
    text = text.strip()
    if not text:
        return ""
    if len(text) <= 1200 and not text.startswith("-") and not re.search(r'["`$\r\n]', text):
        return text
    (folder / "first-message.md").write_text(text + "\n", encoding="utf-8")
    return f"Read the file {folder / 'first-message.md'} and do what it asks."


def prepare(sdir: Path, profile, name: str, folder: Path, prompt: str, bypass: bool, env: dict) -> dict:
    """Write what the launcher needs into the session's own folder and return the record."""
    sdir.mkdir(parents=True, exist_ok=True)
    sid = str(uuid.uuid4())
    parts = [f"You are {profile.name}: {profile.title}".rstrip(": "), profile.brief]
    rules = profile.rules_text()
    if rules:
        parts.append("## Standing rules\n\n" + rules)
    parts.append(HOW.format(server=settings.server()))
    (sdir / "system.md").write_text("\n\n".join(x for x in parts if x) + "\n", encoding="utf-8")
    (sdir / "settings.json").write_text(json.dumps(adapters.gate_settings()), encoding="utf-8")
    argv = ["--remote-control", name, "-n", name, "--session-id", sid,
            "--settings", str(sdir / "settings.json"), "--append-system-prompt-file", str(sdir / "system.md")]
    if bypass:
        argv.insert(0, "--dangerously-skip-permissions")
    if profile.model:
        argv += ["--model", profile.model]
    first = first_message(prompt, sdir)
    if first:
        argv.append(first)
    env = {**env, "NG_NEXT_SUTRADHAR_GATE_LOG": str(sdir / "gate.log")}
    rec = {"name": name, "session_id": sid, "folder": str(folder), "argv": argv, "env": env, "unset": list(LEAKED)}
    (sdir / "session.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    return rec


def run_in_place(sdir: Path) -> None:
    """Runs inside the tmux session: become the CLI, with the session's environment."""
    rec = json.loads((sdir / "session.json").read_text(encoding="utf-8"))
    env = adapters.child_env(rec["env"])
    for k in rec["unset"]:
        env.pop(k, None)
    env.setdefault("LANG", "C.UTF-8")
    exe = adapters.find("claude")
    os.chdir(rec["folder"])
    os.execve(exe, [exe, *rec["argv"]], env)


def tmux(*a: str, check: bool = True) -> subprocess.CompletedProcess:
    exe = shutil.which("tmux")
    if not exe:
        raise Failed("tmux is not installed on this machine; a session cannot be shown without it")
    r = subprocess.run([exe, "-L", SOCKET, *a], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise Failed(f"tmux {a[0]} failed: {r.stderr.strip()[:300]}")
    return r


def screen(name: str) -> str:
    """What the session's terminal shows now (tmux only)."""
    r = tmux("capture-pane", "-p", "-t", f"={name}:", check=False)
    return "\n".join(ln.rstrip() for ln in r.stdout.splitlines() if ln.strip())[-1500:]


def outside_the_service() -> list[str]:
    """A prefix that starts the tmux server in a unit of its own. Started plainly, the
    server and every session in it would belong to the runner's service, and restarting
    the runner would end the owner's open sessions."""
    run, rt = shutil.which("systemd-run"), f"/run/user/{os.getuid()}"
    if not run or not Path(rt).is_dir():
        return []
    os.environ.setdefault("XDG_RUNTIME_DIR", rt)
    probe = subprocess.run([run, "--user", "--scope", "--quiet", "true"], capture_output=True)
    return [run, "--user", "--scope", "--quiet", "--collect"] if probe.returncode == 0 else []


def start_tmux(sdir: Path, rec: dict) -> None:
    if tmux("has-session", "-t", f"={rec['name']}", check=False).returncode == 0:
        raise Failed(f"a tmux session named {rec['name']} already exists")
    apart = outside_the_service()
    env = adapters.child_env({"PYTHONPATH": str(REPO)})
    exe = shutil.which("tmux") or "tmux"
    # remain-on-exit: if the CLI stops at once, what it printed can still be read.
    r = subprocess.run([*apart, exe, "-u", "-L", SOCKET, "new-session", "-d", "-s", rec["name"], "-x", "200", "-y", "50",
                        "-c", rec["folder"], sys.executable, "-P", "-m", "sutradhar_agent.sessions", "run", str(sdir),
                        ";", "set-option", "-t", rec["name"], "remain-on-exit", "on"],
                       capture_output=True, text=True, env=env)
    if r.returncode != 0:
        raise Failed(f"tmux could not start the session: {r.stderr.strip()[:300]}")


def start_tab(sdir: Path, rec: dict) -> None:
    wt, pwsh = shutil.which("wt"), shutil.which("pwsh")
    if not wt or not pwsh:
        raise Failed("Windows Terminal (wt) or PowerShell 7 (pwsh) is not on this runner's PATH")
    adapters.find("claude")
    # No semicolon may appear on this command line: Windows Terminal splits at them.
    argv = [wt, "-w", "0", "new-tab", "-p", "PowerShell", "--title", rec["name"], "-d", rec["folder"],
            pwsh, "-NoExit", "-ExecutionPolicy", "Bypass", "-File", str(Path(__file__).with_name("session-tab.ps1")),
            "-Dir", str(sdir)]
    if any(";" in a for a in argv):
        raise Failed("a path with a semicolon cannot be passed to Windows Terminal")
    subprocess.Popen(argv, env=adapters.child_env({}), creationflags=subprocess.CREATE_NO_WINDOW,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def confirm(rec: dict, wait: int = 60) -> dict:
    """Wait for the CLI's own record of this exact session. That record exists only while
    the process runs, and carries the session id chosen at launch."""
    end = time.time() + wait
    while time.time() < end:
        for r in cli_records():
            if r.get("sessionId") == rec["session_id"]:
                return r
        time.sleep(1)
    raise Failed("the CLI did not report a running session within "
                 f"{wait} seconds" + (f". Its screen shows:\n{screen(rec['name'])}" if os.name == "posix" else
                                      ". Look at the new terminal tab: it may be showing a question or an error"))


def open_session(job_id: str, profile, payload: dict, env: dict) -> dict:
    folder = Path(str(payload.get("folder") or profile.cwd or "")).expanduser()
    if not str(folder) or not folder.is_dir():
        raise Failed(f"folder {str(folder)!r} does not exist on this machine")
    folder = folder.resolve()
    if profile.cli != "claude":
        raise Failed(f"opening a session is built for the claude CLI only; {profile.name} uses {profile.cli}")
    name = pick_name(profile.name, str(payload.get("name") or ""))
    sdir = sessions_dir() / job_id
    rec = prepare(sdir, profile, name, folder, str(payload.get("prompt") or ""), payload.get("bypass") is not False, env)
    rec["trust_recorded"] = trust(folder)
    (start_tmux if os.name == "posix" else start_tab)(sdir, rec)
    seen = confirm(rec)
    out = {"name": name, "session_id": rec["session_id"], "folder": str(folder), "pid": seen.get("pid"),
           "status": seen.get("status", ""), "trust_recorded": rec["trust_recorded"]}
    if os.name == "posix":
        time.sleep(4)
        out["screen"] = screen(name)
        out["attach"] = f"tmux -L {SOCKET} attach -t {name}"
    return out


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "run":
        run_in_place(Path(sys.argv[2]))
    sys.exit("usage: python -m sutradhar_agent.sessions run DIR")
