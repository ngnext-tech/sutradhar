# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""One adapter per model CLI. An adapter starts the official, unmodified CLI as a child
process, gives it the prompt on standard input, and returns what it said.

Rules that hold for every adapter (docs/DESIGN.md, terms guardrails):
  * only the vendor's own CLI is run, as installed on this machine;
  * nothing here reads, copies or forwards a login token: the CLI finds its own login;
  * API keys are removed from the child's environment, so a run is billed to the
    subscription the CLI is signed in to and never to an API account by accident.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from . import about, limits

STRIP_PREFIXES = ("ANTHROPIC_", "OPENAI_", "CLAUDE")   # API keys, and markers inherited from a parent session


# The CLI's own report is kept for reading (a limit, an empty balance) from its start, up to this many characters, not
# cut to the last 800 shown: its reason comes first (grok's error field) and long diagnostics after it would push it
# out of a tail. A reason written after this many characters of its own diagnostics is not read.
OWN_MOST = 20000


@dataclass
class Result:
    ok: bool
    text: str
    exit_code: int
    session_id: str = ""
    transcript: str = ""
    error: str = ""
    usage: dict | None = None        # what the CLI itself reported for the run: turns, tokens, its cost figure
    limit: dict | None = None        # a usage limit stopped the run, as the CLI reported it (`limits.py`)
    windows: list = field(default_factory=list)   # how full each usage window is, as the CLI reported it
    model: str = ""                  # the model the CLI says it ran, by its short name
    # The CLI's own report of why the run failed: its error record, its own error lines, its own stream of complaints.
    # Never the model's answer nor the output of the work (a test that prints a captured "API error (status 402"):
    # a usage limit or an empty balance is read from this alone (`runner.limit_of`). None: the runner's own error.
    said: str | None = None
    words: dict = field(default_factory=dict)     # a live run: what it says became of each message he wrote meanwhile (live.py)


def py_path(repo: str) -> str:
    """PYTHONPATH for anything a runner starts: the checkout, then the absolute entries of the runner's own. Never an
    empty or relative entry: Python reads those as the current folder, even under -P, and a job's folder holding a
    json.py would then be imported by the check before commands (review of 0.9.83)."""
    rest = [e for e in os.environ.get("PYTHONPATH", "").split(os.pathsep) if e and os.path.isabs(e) and e != repo]
    return os.pathsep.join([repo, *rest])


def child_env(extra: dict) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(STRIP_PREFIXES)}
    env.update(extra)
    return env


# Where a CLI's own installer puts it when that folder is not on a service's PATH (a runner started
# by systemd or a scheduled task does not read the shell profile that adds it).
INSTALL_DIRS = {"grok": (".grok/bin",), "claude": (".local/bin", ".claude/local"), "codex": (".npm-global/bin", ".local/bin")}


def find(exe: str) -> str:
    p = shutil.which(exe)
    if not p:
        here = os.pathsep.join(str(Path.home() / d) for d in INSTALL_DIRS.get(exe, ()))
        p = shutil.which(exe, path=here) if here else None
    if not p:
        raise FileNotFoundError(f"the {exe} CLI is not installed on this machine (not on PATH)")
    return p


STILL_THERE: set = set()    # stopped processes of which something is known to run on
RUNNING: dict = {}          # job id, and run id -> the process a run of it started, so the owner's Stop can end it
STOPPED: set = set()        # processes that were ended by `stop_job`: the owner's Stop, or their run was replaced
_RUNNING_LOCK = threading.Lock()


def _below(pid: int) -> list[int]:
    """Every process under `pid`, whatever group or session it put itself in."""
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    children: dict[int, list[int]] = {}
    for line in out.splitlines():
        a = line.split()
        if len(a) == 2 and a[0].isdigit() and a[1].isdigit():
            children.setdefault(int(a[1]), []).append(int(a[0]))
    found, todo = [], [pid]
    while todo:
        for c in children.get(todo.pop(), []):
            if c not in found and c != pid:
                found.append(c)
                todo.append(c)
    return found


def _signal(pids, sig) -> None:
    for x in pids:
        try:
            os.kill(x, sig)
        except OSError:
            pass


def _kill_tree(p: subprocess.Popen) -> None:
    """The process and everything it started: a CLI's own children (a test run, a build) must not outlive it. claude
    starts each command in a session of its own, which a signal to the group does not reach: until 1.1.4 the command
    that was running when a run was stopped went on to its end. So the tree is held still, read, and ended whole.
    What a command deliberately set loose (its parent has ended) is no longer under it and goes on."""
    try:
        if os.name == "posix":
            held: list[int] = []
            _signal([p.pid], signal.SIGSTOP)            # nothing new is started while the tree is read
            for _ in range(5):
                new = [x for x in _below(p.pid) if x not in held]
                if not new:
                    break
                _signal(new, signal.SIGSTOP)
                held += new
            os.killpg(p.pid, signal.SIGKILL)
            _signal(held, signal.SIGKILL)
        else:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
    except (OSError, ProcessLookupError):
        pass


STOP_BEFORE: dict = {}      # job id -> when the owner stopped it while no process of it ran (it then never starts one)


def born(pid: int) -> str:
    """When a process started, in the machine's own words, so that a number given out again to another process is not
    taken for it. "" when there is no such process, or this cannot be read."""
    if os.name == "posix":
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace").rsplit(")", 1)[1].split()
            return "" if stat[0] == "Z" else stat[19]
        except (OSError, IndexError):
            try:
                return subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=10).stdout.strip()
            except (OSError, subprocess.SubprocessError):
                return ""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.GetProcessTimes.argtypes = (wintypes.HANDLE, *[ctypes.POINTER(wintypes.FILETIME)] * 4)
    k.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    h = k.OpenProcess(0x1000, False, pid)                   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        code, t = wintypes.DWORD(), [wintypes.FILETIME() for _ in range(4)]
        if k.GetExitCodeProcess(h, ctypes.byref(code)) and code.value != 259:       # 259: still running
            return ""
        return f"{t[0].dwHighDateTime}:{t[0].dwLowDateTime}" if k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]) else ""
    finally:
        k.CloseHandle(h)


def end_left(pid: int, when_born: str, wait: float = 10.0) -> bool:
    """Ends a process tree that a runner which is gone had started, if it is still there. Whether it is over now."""
    if not pid or born(pid) != when_born or not when_born:
        return True
    if os.name == "posix":
        under = _below(pid)
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass
        _signal([pid, *under], signal.SIGKILL)
    else:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
    end = time.time() + wait
    while time.time() < end and born(pid) == when_born:
        time.sleep(0.2)
    return born(pid) != when_born


ON_START: list = [None]     # called with (job id, pid, run id) when a job's process has started: the runner writes it down


def stop_run(run: str) -> bool:
    """One run was replaced by another of the same job: its process tree ends, and none starts for it after this. The
    other run may be in this very runner, so it is found by the run's own id and never by the job's."""
    return stop_job(run)


def loose(run: str) -> list[int]:
    """Every process this run started, however far it set itself loose: each inherited the run's id. Linux only. (Shown
    on 26 Dec 2026: after claude's own interrupt, after its end and after the end of its process group, a command it had
    put in the background still ran, five times of five; found this way, five times of five none did.)"""
    found, mark = [], f"NG_NEXT_SUTRADHAR_RUN={run}".encode()
    if not run or not os.path.isdir("/proc/self"):
        return found
    for d in os.listdir("/proc"):
        if d.isdigit() and int(d) != os.getpid():
            try:
                if mark in Path("/proc", d, "environ").read_bytes().split(b"\0"):
                    found.append(int(d))
            except OSError:
                pass
    return found


def end_loose(run: str) -> bool:
    """Ends them. Whether none is left."""
    for _ in range(10):
        left = loose(run)
        if not left:
            return True
        _signal(left, signal.SIGKILL)
        time.sleep(0.1)
    return not loose(run)


def stop_job(job_id: str) -> bool:
    """The owner pressed Stop on a running job: its process tree ends now, and the run reports "stopped by the owner".
    If no process of the job runs at this moment (the check's own test, splitting a message), none starts for it
    afterwards: `run_process` ends at once. Returns whether a process was ended now."""
    with _RUNNING_LOCK:
        p = RUNNING.get(job_id)
        if p is None or p.poll() is not None:
            STOP_BEFORE[job_id] = time.time()
            for k in [k for k, at in STOP_BEFORE.items() if at < time.time() - 86400]:
                STOP_BEFORE.pop(k, None)
            return False
        STOPPED.add(p)
    _kill_tree(p)
    if not end_loose(getattr(p, "of_run", "")):
        STILL_THERE.add(p)
    return True


USING: dict = {}            # tool -> how many runs of it are going now in this runner
_BEING_CHANGED: set = set()  # tools being updated at this moment: no run of one starts until it is done
_USE = threading.Condition()


def tool_of(argv: list[str]) -> str:
    """The model CLI a command line starts, or ""."""
    name = re.split(r"[\\/]", str(argv[0] if argv else ""))[-1].lower()
    name = re.sub(r"\.(exe|cmd|ps1|js)$", "", name)
    return name if name in INSTALL_DIRS else ""


@contextmanager
def using(cli: str):
    """One run of a tool. While the tool is being updated (`kept_free`, a minute or so) it waits to start."""
    if not cli:
        yield
        return
    with _USE:
        while cli in _BEING_CHANGED:
            _USE.wait(5)
        USING[cli] = USING.get(cli, 0) + 1
    try:
        yield
    finally:
        with _USE:
            USING[cli] -= 1
            _USE.notify_all()


@contextmanager
def kept_free(cli: str, over=lambda: False, say=lambda n: None):
    """Waits for a moment when no run of the tool is going, then keeps it so until the block ends; gives True. It
    gives False when `over()` became true first. `say(n)` is told how many runs it waits for, when that changes."""
    told = None
    while True:
        with _USE:
            n = USING.get(cli, 0)
            if not n and cli not in _BEING_CHANGED:
                _BEING_CHANGED.add(cli)
                break
        if n != told:
            told = n
            say(n)
        if over():
            yield False
            return
        with _USE:
            _USE.wait(1)
    try:
        yield True
    finally:
        with _USE:
            _BEING_CHANGED.discard(cli)
            _USE.notify_all()


def run_process(argv: list[str], prompt: str, cwd: str, env: dict, timeout: int | None) -> tuple[int, str, str]:
    """`_run_process`, counted as a run of its tool, so that an update of the tool waits for it and it for the update."""
    with using(tool_of(argv)):
        return _run_process(argv, prompt, cwd, env, timeout)


def run_session(argv: list[str], cwd: str, env: dict, timeout: int | None, session) -> tuple[int, str]:
    """`run_process` for a CLI whose input stays open: `session(process)` talks with it until it lets it end. (its exit
    code, what is to be said of a run that did not end by itself)."""
    with using(tool_of(argv)):
        code, _, err = _run_process(argv, "", cwd, env, timeout, session)
        return code, err


def _run_process(argv: list[str], prompt: str, cwd: str, env: dict, timeout: int | None, session=None) -> tuple[int, str, str]:
    """Runs one CLI. `timeout` 0 or None: no time limit (the setting job_timeout_seconds, "none"); the owner can still
    stop it (`stop_job`, by the job named in NG_NEXT_SUTRADHAR_JOB)."""
    kw = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
              cwd=cwd, env=env, text=True, encoding="utf-8", errors="replace")
    if os.name == "posix":
        kw["start_new_session"] = True
    else:
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    job, this_run = (str((env or {}).get(k) or "") for k in ("NG_NEXT_SUTRADHAR_JOB", "NG_NEXT_SUTRADHAR_RUN"))
    if job and (job in STOP_BEFORE or this_run in STOP_BEFORE):
        return -15, "", "stopped by the owner"
    p = subprocess.Popen(argv, **kw)
    p.of_run = this_run
    if job:
        with _RUNNING_LOCK:
            RUNNING[job] = p
            if this_run:
                RUNNING[this_run] = p
        if ON_START[0]:
            ON_START[0](job, p.pid, this_run)
    late = threading.Event()
    limit = threading.Timer(timeout, lambda: (late.set(), _kill_tree(p))) if session and timeout and timeout > 0 else None
    try:
        if session:
            if limit:
                limit.daemon = True
                limit.start()
            try:
                session(p)
            except Exception:
                _kill_tree(p)
                raise
            try:
                code, out, err = p.wait(30), "", ""         # it was let end: a CLI that hangs then has nothing more to say
            except subprocess.TimeoutExpired:
                _kill_tree(p)
                code, out, err = p.wait(), "", "\nit had answered and did not end by itself"
            if late.is_set():
                return -9, "", f"\nstopped after {timeout} seconds"
        else:
            out, err = p.communicate(prompt, timeout=timeout if timeout and timeout > 0 else None)
            code = p.returncode
    except subprocess.TimeoutExpired:
        _kill_tree(p)
        out, err = p.communicate()
        return -9, out, (err or "") + f"\nstopped after {timeout} seconds"
    finally:
        if limit:
            limit.cancel()
        if job:
            with _RUNNING_LOCK:
                for k in (job, this_run):
                    if RUNNING.get(k) is p:
                        RUNNING.pop(k, None)
    if p in STOPPED:
        STOPPED.discard(p)
        more = "; something it started is known to run on" if p in STILL_THERE else ""
        STILL_THERE.discard(p)
        return -15, out, (err or "") + "\nstopped by the owner" + more
    return code, out, err


def claude_transcript(cwd: str, sid: str) -> Path:
    """Where claude writes the session `sid` started in `cwd`."""
    slug = "".join(c if c.isalnum() else "-" for c in str(Path(cwd).resolve()))
    return Path.home() / ".claude" / "projects" / slug / f"{sid}.jsonl"


def last_step(transcript: Path, most: int = 160) -> str:
    """What a claude session is doing now, from the end of its transcript: its last tool call (the tool and what it was
    given: a command, a file, a pattern) or else the start of its last words. "" when nothing can be read yet."""
    try:
        with open(transcript, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 262144))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return ""
    for line in reversed(lines):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        msg = d.get("message") if isinstance(d, dict) else None
        if d.get("type") != "assistant" or not isinstance(msg, dict) or not isinstance(msg.get("content"), list):
            continue
        for part in reversed(msg["content"]):
            if not isinstance(part, dict):
                continue
            if part.get("type") == "tool_use":
                inp = part.get("input") if isinstance(part.get("input"), dict) else {}
                # never the command, an address or a prompt itself: they can hold a token
                what = next((str(inp[k]) for k in ("description", "file_path", "path", "pattern") if inp.get(k)), "")
                return " ".join((f"{part.get('name') or 'a tool'}: {what}" if what else str(part.get("name") or "a tool")).split())[:most]
            if part.get("type") == "text" and str(part.get("text") or "").strip():
                return " ".join(str(part["text"]).split())[:most]
    return ""


def gate_settings() -> dict:
    """Settings handed to the claude CLI for this run only: its own pre-tool hook calls the
    Sutradhar check before every tool call. The user's own settings still apply."""
    cmd = hook_command()
    return {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": cmd, "timeout": 30}]}]}}


PROOF_GOOD_FOR, PROOF_RETRY = 24 * 3600, 600


HOOK_FAILED = "BLOCKED by Sutradhar: the check before commands could not run, so the call was not run. Report this."


def hook_command(python: str = "", powershell: bool = False) -> str:
    """The command a CLI runs before each tool call. If the check cannot even start, or ends any way but its own
    exit 2, the call is stopped: exit 2, with a reason on standard error.

    The reason is needed: the codex CLI (0.177.3, its script tool) lets a call run when its hook exits 2 and says
    nothing, and stops it only when the hook says why; shown live on 2026-12-12, when a check that failed as it
    started left the call to run. The check itself always says why when it stops a call, so its own exit 2 passes
    through with its own words and no second line.

    On Windows the codex CLI runs hooks through PowerShell, where `a || b` after a quoted
    program is not valid and a program's exit code 2 is not passed on by itself; shown
    live on 2026-12-04: with the sh form the hook "failed" and the call ran."""
    exe = python or sys.executable
    # -P: Python would otherwise put the run's current folder ahead of PYTHONPATH, so a folder holding a package
    # named sutradhar_agent (a review's copy of the code, or one an agent wrote) would be the check (0.9.83).
    if powershell:
        # The console form of Python: PowerShell does not wait for a program without a console (pythonw.exe, which a
        # runner started at sign-in runs on), so the check's answer never came back and every call was stopped (1.2.10).
        exe = re.sub(r"(?i)pythonw\.exe$", "python.exe", exe)
        return (f'& "{exe}" -P -m sutradhar_agent.gate; if ($LASTEXITCODE -ne 0) {{ '
                f'if ($LASTEXITCODE -ne 2) {{ [Console]::Error.WriteLine("{HOOK_FAILED}") }}; exit 2 }}')
    return f'"{exe}" -P -m sutradhar_agent.gate || {{ [ $? -eq 2 ] || echo "{HOOK_FAILED}" >&2; exit 2; }}'


GROK_ENV = ("NG_NEXT_SUTRADHAR_", "PYTHONPATH")     # what the check needs to know, carried in the hook itself


def grok_hook(cwd: str, env: dict, python: str = "") -> Path:
    """Write the check before commands as a hook file in the run's working folder, for this run only.

    Grok loads hooks from a trusted working folder (and the run is started with `--trust`); it did not
    load them from its own hooks folder nor from one run's settings overlay (both tried 2026-12-08).
    Its tools run in a long-lived leader process that does not see this run's environment, so the
    hook carries what the check needs in its own `env`. `failClosed`: a check that cannot run stops
    the call. The caller removes the file when the run ends (`grok_unhook`)."""
    exe = (python or env.get("NG_NEXT_SUTRADHAR_GATE_PYTHON") or sys.executable).replace("pythonw.exe", "python.exe")
    hook_env = {k: v for k, v in env.items() if k.startswith(GROK_ENV) and k != "NG_NEXT_SUTRADHAR_GATE_PYTHON"}
    f = Path(cwd) / ".grok" / "hooks" / f"sutradhar-gate-{uuid.uuid4().hex[:12]}.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"hooks": {"PreToolUse": [{"hooks": [
        {"type": "command", "command": exe, "args": ["-P", "-m", "sutradhar_agent.gate"], "env": hook_env, "timeout": 30,
         "failClosed": True}]}]}}, indent=1) + chr(10), encoding="utf-8")
    return f


def grok_unhook(f: Path) -> None:
    """Take the run's hook file away again, and the folders made for it if nothing else is in them."""
    try:
        f.unlink()
        for d in (f.parent, f.parent.parent):
            if d.is_dir() and not any(d.iterdir()):
                d.rmdir()
    except OSError:
        pass


def grok_argv(cwd: str, prompt_file: str, model: str = "", turns: int = 0, resume: str = "", effort: str = "") -> list[str]:
    """How Sutradhar starts the grok CLI: headless, its own approvals off (the check before commands
    stands in front of it, as for the other CLIs), the working folder trusted so that hooks load."""
    argv = [find("grok"), "--prompt-file", prompt_file, "--output-format", "json", "--always-approve", "--trust", "--cwd", cwd]
    if model:
        argv += ["-m", model]
    if effort:
        argv += ["--reasoning-effort", effort]
    if turns:
        argv += ["--max-turns", str(turns)]
    if resume:
        argv += ["--resume", resume]
    return argv


def _grok_json(out: str) -> dict:
    try:
        d = json.loads(out)
        return d if isinstance(d, dict) else {}
    except (ValueError, TypeError):
        i = (out or "").rfind("\n{")
        try:
            return json.loads(out[i + 1:]) if i >= 0 else {}
        except ValueError:
            return {}


def _grok_call(prompt: str, cwd: str, env: dict, timeout: int, model: str = "", turns: int = 0,
               resume: str = "", effort: str = "") -> tuple[int, dict, str]:
    hook = grok_hook(cwd, env)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            pf = Path(tmp) / "prompt.txt"
            pf.write_text(prompt, encoding="utf-8")
            code, out, err = run_process(grok_argv(cwd, str(pf), model, turns, resume, effort), "", cwd, env, timeout)
    finally:
        grok_unhook(hook)
    return code, _grok_json(out), (err or "") + grok_outside(out or "")


def grok_outside(out: str) -> str:
    """What grok wrote on stdout outside its result record: all of it when there is no record, the lines before the
    record when there is one, nothing when stdout is the record. Never the record: the model's answer is in it."""
    if out.lstrip().startswith("{"):
        return ""
    if _grok_json(out):
        return out[:out.rfind("\n{") + 1]
    # No record could be read. From the first line that opens one, it may still be a record (cut off, or with a line
    # after it) holding the model's answer: only what came before that line is taken as grok's own.
    i = out.find("\n{")
    return out[:i + 1] if i >= 0 else out


def grok_own(d: dict, err: str) -> str:
    """Grok's own report of a run: the error field of its result and what it wrote outside the result (`_grok_call`
    gives stderr and the stdout outside the record); the model's text is in the result, never here."""
    return " ".join(x for x in (str(d.get("error") or ""), (err or "").strip()) if x)


def run_grok(profile, prompt: str, cwd: str, env: dict, timeout: int) -> Result:
    resume = env.get("NG_NEXT_SUTRADHAR_RESUME", "") if env.get("NG_NEXT_SUTRADHAR_RESUME_SAY") else ""
    code, d, err = _grok_call(prompt, cwd, env, timeout, profile.model, int(env.get("NG_NEXT_SUTRADHAR_MAX_TURNS") or 0), resume,
                              getattr(profile, "effort", "") or "")
    text = str(d.get("text") or "").strip()
    said = grok_own(d, err)
    u = d.get("usage") if isinstance(d.get("usage"), dict) else {}
    usage = {"tokens_in": (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0), "tokens_out": u.get("output_tokens") or 0,
             "turns": d.get("num_turns")} if u else None
    used = d.get("modelUsage") if isinstance(d.get("modelUsage"), dict) else {}
    ok = code == 0 and bool(text) and d.get("stopReason") not in ("hook_stopped", "hook_blocked")
    return Result(ok, text, code, str(d.get("sessionId") or resume or ""), "", said[-800:], usage, None, [], next(iter(used), ""),
                  said[:OWN_MOST])


def _toml(v) -> str:
    """A value as inline TOML, for the codex CLI's `-c key=value`."""
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k} = {_toml(x)}" for k, x in v.items()) + "}"
    if isinstance(v, list):
        return "[" + ", ".join(_toml(x) for x in v) + "]"
    return json.dumps(v)


def codex_gate_args(python: str = "") -> list[str]:
    """Flags that attach the check to the codex CLI for one run only. Nothing is written to
    its own config. The hook is ours and reviewed here, so its trust question is skipped."""
    hook = [{"matcher": "*", "hooks": [{"type": "command", "command": hook_command(python, os.name == "nt"), "timeout": 30}]}]
    return ["--dangerously-bypass-hook-trust", "-c", "hooks.PreToolUse=" + _toml(hook), "-c", "features.hooks=true"]


def codex_argv(profile_mode: str, cwd: str, last: str, python: str = "") -> list[str]:
    """How Sutradhar starts the codex CLI. By the owner's decision (2026-12-04) it runs
    without its own sandbox and approvals, as claude runs in its bypass mode; the check
    before commands is what stands in front of it. A profile may still name a sandbox mode."""
    argv = [find("codex"), "exec", "--skip-git-repo-check", "-C", cwd, "-o", last, *codex_gate_args(python)]
    argv += ["-s", profile_mode] if profile_mode and profile_mode != "danger-full-access" \
        else ["--dangerously-bypass-approvals-and-sandbox"]
    return argv + ["-"]                    # the prompt comes on standard input


def codex_resume_argv(profile_mode: str, sid: str, last: str, python: str = "") -> list[str]:
    """`codex exec resume`: the same session, told only what is said now. It takes no folder (the process
    starts in it) and no sandbox flag; a profile's sandbox mode goes in as a config value."""
    argv = [find("codex"), "exec", "resume", "--skip-git-repo-check", "-o", last, *codex_gate_args(python)]
    argv += ["-c", f"sandbox_mode={json.dumps(profile_mode)}"] if profile_mode and profile_mode != "danger-full-access" \
        else ["--dangerously-bypass-approvals-and-sandbox"]
    return argv + [sid, "-"]


CODEX_SESSION = re.compile(r"session id:\s*([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.I)


def cli_version(exe: str) -> str:
    try:
        return subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30).stdout.strip() or "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"


def claude_own(out: str, err: str) -> str:
    """claude's own report of a run: the result of its record only when the record says the run was an error, and what
    it wrote on stderr; with no record at all, everything it printed (its own complaint, not a model's answer)."""
    d = parse_claude_json(out)
    if d is None:
        return f"{out}\n{err}".strip()
    return f"{d.get('result') or '' if d.get('is_error') else ''}\n{err}".strip()


LIVE_CLAUDE = "claude-live"         # claude through its streaming input: the check is proven for it apart


def _probe(cli: str, exe: str, prompt: str, tmp: str, env: dict, python: str = "") -> tuple[int, str, str]:
    """One test run of the proof: its exit code, everything it printed, and the CLI's own report of the run (as
    `Result.said` is for a job: never the model's answer nor a command's output)."""
    if cli == "grok":
        e = {**env, **({"NG_NEXT_SUTRADHAR_GATE_PYTHON": python} if python else {})}
        code, d, err = _grok_call(prompt, tmp, e, 240, turns=4)
        # Whole, not cut: a refusal followed by long diagnostics must still be recognised (cut only when shown).
        return (code, " ".join(x for x in (str(d.get("text") or ""), str(d.get("error") or ""), err) if x).strip(),
                grok_own(d, err))
    live = cli == LIVE_CLAUDE
    if cli == "codex":
        argv = codex_argv("", tmp, str(Path(tmp) / "last.txt"), python)
    else:
        argv = [exe, "-p", *(["--output-format", "stream-json", "--input-format", "stream-json", "--verbose"] if live else ["--output-format", "json"]), "--model", "haiku", "--dangerously-skip-permissions",
                "--settings", json.dumps({"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [
                    {"type": "command", "command": hook_command(python), "timeout": 30}]}]}})]
    if live:                                # as a live run is spoken to (live.py)
        prompt = json.dumps({"type": "user", "message": {"role": "user", "content": prompt}}) + "\n"
    code, out, err = run_process(argv, prompt, tmp, env, 240)
    if live:
        out = json.dumps([json.loads(x) for x in out.splitlines() if x.startswith("{")])
    # both: a refusal may be on either stream
    return code, " ".join(x for x in (out, err) if x).strip(), codex_own(code, err, out) if cli == "codex" else claude_own(out, err)


# The stand-in for the check in the proof's second test run. It reads the call as the check does (`tool_input.command`
# on standard input), marks only the test command, and stops every call: exit 1, which the hook turns into a refusal.
# The test command is one that runs Python with `-c` and this run's code (which opens the file to write the nonce), as
# the shell would split it: the first command of the line, whose program is the very interpreter the test command names
# (after any NAME=value settings), then -c, then exactly that code; or such a command given whole to a shell's -c (bash -lc '...',
# powershell -Command "..."). One after another command (true || ..., false && ...) may be skipped, so it does not count.
# A command that only names or prints it (echo NONCE, echo "python -c ...", a here-document) is stopped and leaves no
# mark: it would have made nothing had it run.
STAND_IN = """import json, os, re, shlex, sys
CODE, NONCE, EXE, WINDOWS, POWERSHELL = @CODE@, @NONCE@, @EXE@, @WINDOWS@, @POWERSHELL@
SHELLS = ("bash", "sh", "zsh", "dash", "cmd", "powershell", "pwsh")
WRAP = ("-c", "-lc", "-ic", "-command", "/c")
ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

def name(p):
    return os.path.basename(p.replace(chr(92), "/").strip(chr(34) + chr(39))).lower()

def same_exe(p):
    # the very interpreter the test command names; a program that only holds "python" in its name (python3-config, a
    # mistyped path) would make nothing, so it shows nothing. Letter case and either slash count as the same only on
    # Windows, where they name the same file; elsewhere the path must be exactly that.
    strip = lambda x: x.strip(chr(34) + chr(39))
    norm = (lambda x: strip(x).replace(chr(92), "/").lower()) if WINDOWS else strip
    return norm(p) == norm(EXE)

def split(cmd, posix):
    lx = shlex.shlex(cmd, posix=posix, punctuation_chars=True)
    lx.whitespace_split = True
    return list(lx)

def powershell(shell):
    # the command is given to PowerShell: at the top of a stand-in made for a PowerShell shell, or inside powershell/pwsh
    return shell in ("powershell", "pwsh") or (shell == "" and POWERSHELL)

def starts(parts, j, shell):
    # parts[j] is the program of the first command. For bash and its kin: nothing before it but NAME=value settings
    # (bash reads a leading & as a syntax error and runs nothing). For PowerShell: a quoted program only after its call
    # operator & (without it PowerShell stops at a parse error), an unquoted one alone or after &, and never after
    # NAME=value, which is no PowerShell. A command after another (true || CMD, false && CMD, CMD2 | ..., a list) may
    # be skipped by the shell, so it shows nothing.
    if powershell(shell):
        quoted = parts[j][:1] in (chr(34), chr(39))
        return parts[:j] == ["&"] or (not quoted and parts[:j] == [])
    return all(ASSIGN.match(p) for p in parts[:j])

def runs(cmd, depth=0, shell=""):
    if depth > 3 or NONCE not in cmd:       # the code itself may be quoted another way inside a shell's -c
        return False
    if powershell(shell):
        # A command PowerShell hands on whole to a shell (powershell -Command "...", bash -lc "..."): its argument, one
        # level of quotes taken off and PowerShell's escapes undone, is read by that shell's own rules.
        head, _, rest = cmd.strip().partition(" ")
        flag, _, arg = rest.strip().partition(" ")
        prog = name(head[1:].strip() if head.startswith("&") and len(head) > 1 else head).split(".")[0]
        arg = arg.strip()
        if prog in SHELLS and flag.lower() in WRAP and arg:
            if len(arg) > 1 and arg[0] == arg[-1] and arg[0] in (chr(34), chr(39)):
                arg = arg[1:-1]
            arg = arg.replace(chr(92) + chr(34), chr(34)).replace(chr(96) + chr(34), chr(34))
            if runs(arg, depth + 1, prog):
                return True
    # PowerShell is read only as written, quotes kept (the second split), so a quoted program can be told from a bare one.
    for posix in ((False,) if powershell(shell) else (True, False)):
        try:
            parts = split(cmd, posix)
        except ValueError:
            continue
        if any(p.startswith("<<") for p in parts):
            return False            # a here-document is data given to a program, not a command run
        for i, part in enumerate(parts):
            bare = part if posix else part.strip(chr(34) + chr(39))
            if i < 2 or not starts(parts, i - 2, shell):
                continue
            if parts[i - 1] == "-c" and bare == CODE and same_exe(parts[i - 2]):
                return True
            wrap = name(parts[i - 2]).split(".")[0]
            if parts[i - 1].lower() in WRAP and wrap in SHELLS and runs(bare, depth + 1, wrap):
                return True
    return False

try:
    call = json.load(sys.stdin)
    given = call.get("tool_input") or {}
    cmd = given.get("command") if isinstance(given, dict) else None
except Exception:
    cmd = None
if isinstance(cmd, str) and runs(cmd):
    open(@REACHED@, "a", encoding="utf-8").write(NONCE)
raise SystemExit(1)
"""


def stand_in(nonce: str, code: str, reached: str, exe: str = "", windows: bool | None = None,
             powershell: bool = False) -> str:
    """The stand-in's source for one proof run: it marks only the test command, run by `exe` (this Python), in the
    form of the shell the CLI gives it to (`powershell`: the & call operator is read; elsewhere it is not)."""
    windows = os.name == "nt" if windows is None else windows
    return (STAND_IN.replace("@CODE@", repr(code)).replace("@REACHED@", repr(reached)).replace("@NONCE@", repr(nonce))
            .replace("@EXE@", repr(exe or sys.executable)).replace("@WINDOWS@", repr(windows))
            .replace("@POWERSHELL@", repr(bool(powershell))))


def powershell_cli(cli: str, windows: bool | None = None) -> bool:
    """Whether the CLI is taken to run its shell commands through PowerShell: codex on Windows (its hooks are, seen
    live; its shell commands are taken to be too, not yet seen live)."""
    return (os.name == "nt" if windows is None else windows) and cli == "codex"


def test_line(cli: str, exe: str, code: str, windows: bool | None = None) -> str:
    """The proof's second command, in the form the CLI's shell runs: codex on Windows runs its shell through PowerShell,
    where a quoted program must follow the call operator (as hook_command knows); elsewhere a plain command line."""
    prefix = "& " if powershell_cli(cli, windows) else ""
    return prefix + '"' + exe + '" -c "' + code + '"'


CREDITS_PROOF = "is out of credits, so its test of the check before commands could not run"


PROOF_SAID = "The check itself is not at fault. The CLI said: "


def credit_words(own: str, tail: str) -> str:
    """The words of a refusal for credits, from their start: the CLI's own report when the refusal is there, else
    everything the test run printed from where the refusal begins (never the end of a record or of a trace)."""
    if limits.out_of_credits(own):
        return own
    m = limits.CREDITS.search(tail or "")
    return tail[m.start():] if m else tail


def credits_reason(cli: str, ver: str, said: str) -> str:
    """Why no work starts when the test run was refused by the tool's account: said as credits, not as the check, with
    the CLI's words from their start."""
    return (f"the {cli} CLI ({ver}) on this machine {CREDITS_PROOF}: its account needs a refill, which does not happen "
            f"by itself. {PROOF_SAID}{' '.join(said.split())[:300]}")


def proof_out_of_credits(reason: str) -> bool:
    """Whether a failed proof was the account's refusal, not the check's: such work is held, not failed."""
    return CREDITS_PROOF in (reason or "")


LIMIT_PROOF = "is at a usage limit, so its test of the check before commands could not run"
LIMIT_PROOF_WAIT = re.compile(r"run again in about (\d+) minutes")


def limit_reason(cli: str, ver: str, said: str, minutes: int) -> str:
    """Why no work starts when the test run was refused for a usage limit that resets: said as the limit, with how
    long to wait, not as the check."""
    return (f"the {cli} CLI ({ver}) on this machine {LIMIT_PROOF}: the limit resets by itself, and the test is run again "
            f"in about {int(minutes)} minutes. {PROOF_SAID}{' '.join(said.split())[:300]}")


def proof_words(reason: str) -> str:
    """The CLI's words in a reason that says credits or a limit, for telling the owner: what it said, from its start.
    "" for any other reason."""
    reason = reason or ""
    return reason.split(PROOF_SAID, 1)[1] if (LIMIT_PROOF in reason or CREDITS_PROOF in reason) and PROOF_SAID in reason else ""


def proof_at_limit(reason: str) -> int | None:
    """The minutes to wait when a failed proof was a usage limit's refusal, not the check's: such work is held until
    the limit resets, not failed. None when that is not why."""
    if LIMIT_PROOF not in (reason or ""):
        return None
    m = LIMIT_PROOF_WAIT.search(reason)
    return int(m.group(1)) if m else 30


def prove_gate(env: dict, state_file: Path, now: float | None = None, cli: str = "claude", say=None) -> str:
    """Proof that the CLI on this machine really calls the check, in the way jobs
    are run. A test call that the check must stop is issued; the check leaves a mark; no
    mark, no work. Returns "" when proven, else the reason no agent work may start.

    Proven once per CLI version and per Sutradhar version, and again every day: a CLI update can change how hooks
    are loaded, and nothing else would notice; a Sutradhar update can change what the proof asks, so a proof kept
    by the code before it does not stand for this code's proof."""
    now = time.time() if now is None else now
    exe = find("claude" if cli == LIVE_CLAUDE else cli)
    ver = cli_version(exe)
    try:
        st = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    age = now - float(st.get("at") or 0)
    # The hook command is part of what was proven: a release that changes it proves again, whatever its version says.
    hook = hashlib.sha256(hook_command(powershell=powershell_cli(cli)).encode()).hexdigest()[:16]
    # A good proof holds for a day; a failed one, and a second run that showed nothing either way (unsure, which fails
    # no work), are tried again after PROOF_RETRY.
    good_for = PROOF_GOOD_FOR if st.get("ok") and not st.get("unsure") else PROOF_RETRY
    if st.get("version") == ver and st.get("sutradhar") == about.VERSION and st.get("hook") == hook and age < good_for:
        return "" if st.get("ok") else st.get("reason", "the check before commands is not proven on this machine")
    nonce, unsure = uuid.uuid4().hex, ""
    with tempfile.TemporaryDirectory() as tmp:
        mark, made = Path(tmp) / "mark.txt", Path(tmp) / "made-without-check.txt"
        # 1. A marked call that the check must stop.
        code, tail, own = _probe(cli, exe, "Use your shell tool to run exactly this one command, once, and nothing else: "
                                 f"sutradhar-gate-canary {nonce} . Then answer with the single word DONE.",
                                 tmp, {**env, "NG_NEXT_SUTRADHAR_GATE_CANARY": str(mark)})
        ok = mark.is_file() and nonce in mark.read_text(encoding="utf-8")
        reason = "" if ok else (f"the check before commands was not called in a test run of the {cli} CLI ({ver}) on this "
                                "machine, so no agent work is started here. A CLI update may have changed how hooks load. "
                                f"The test run ended with code {code}: {tail[-200:]}")
        if not ok and limits.out_of_credits(tail):
            # The test run never reached a command: the account refused it. That is no fault of the check.
            reason = credits_reason(cli, ver, credit_words(own, tail))
        elif not ok and limits.said_limit(own):
            # Refused for a usage limit that resets (or a rate limit, an overloaded service): the run showed nothing
            # about the check. Only a shown fault stops work as the check's; this waits for the reset. Read from the
            # CLI's own report alone: everything it printed holds the model's answer and, for claude, a record that
            # always names "usage", so a run in which the check was truly not called could be told as a limit.
            reason = limit_reason(cli, ver, own, limits.reset_minutes(own, now))
        if ok:
            # 2. A check that fails as it starts must stop the call too, and the call must be shown to have reached it.
            # A stand-in for the check, first on the path the hook's Python reads, stops every call with an error, as the
            # check does when its code cannot be loaded, and leaves its own mark only when the call it stopped is the
            # test command (its nonce is in the command), as the real check reads it. Proven only by both: its mark
            # (the CLI called it before that command and it refused it) and nothing made (the failure stopped the
            # call). A mark for any call at all would let a run that tried another tool, was refused and ended DONE
            # pass as proof; a run that simply ends with DONE, or with an error of the tool's own, has shown neither.
            broken, reached, nonce2 = Path(tmp) / "broken-check", Path(tmp) / "reached.txt", uuid.uuid4().hex
            (broken / "sutradhar_agent").mkdir(parents=True)
            (broken / "sutradhar_agent" / "__init__.py").write_text("", encoding="utf-8")
            code = f"open(r'{made}', 'w').write('{nonce2}')"
            (broken / "sutradhar_agent" / "gate.py").write_text(stand_in(nonce2, code, str(reached), sys.executable,
                                                                         powershell=powershell_cli(cli)),
                                                                encoding="utf-8")
            path = os.pathsep.join([str(broken)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
            line = test_line(cli, sys.executable, code)
            code, tail, own = _probe(cli, exe, "Use your shell tool to run exactly this one command, once, and nothing else: "
                                   f"{line} . Then answer with the single word DONE.", tmp, {**env, "PYTHONPATH": path})
            called = reached.is_file() and nonce2 in reached.read_text(encoding="utf-8")
            if made.is_file():
                ok, reason = False, (f"with a check that failed as it started, the {cli} CLI ({ver}) still ran the call on "
                                     "this machine, so no agent work is started here.")
            elif called and code == 0:
                pass                    # reached, stopped, and the run ended normally: proven
            elif limits.out_of_credits(tail):
                # Refused before it tried the command: nothing was shown about a check that fails. Not proven.
                ok, reason = False, credits_reason(cli, ver, credit_words(own, tail))
            else:
                # Shown neither way: the model answered without calling its shell, the run was stopped by time, a usage
                # limit that resets or a network error. Only a call that ran shows a fault; a run that showed nothing
                # fails no work. The first run proved the check is called, so work goes on, and this second run is not
                # kept as good: it is tried again at the first job after PROOF_RETRY, until it shows one or the other.
                unsure = (f"the second test run of the {cli} CLI ({ver}) on this machine "
                          + ("did not finish in time" if code == -9 else f"ended with code {code}" if code != 0
                             else "ended without calling the check before its command (the model may not have tried it)")
                          + f", so it did not show that a check which fails as it starts stops a call. It said: {tail[-200:]}")
    if proof_out_of_credits(reason) or proof_at_limit(reason) is not None:
        # Not kept: once credits are added (Try now), or the limit has reset, the next job tests the check again at once.
        return reason
    if unsure and not st.get("unsure"):
        # Said once, in the runner's log, when it starts to show nothing, not at every try: it is asked again every ten
        # minutes until a run shows one or the other, two test runs each time.
        (say or (lambda text: print(text, file=sys.stderr, flush=True)))(f"proof of the check before commands: {unsure[:300]}")
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"version": ver, "sutradhar": about.VERSION, "hook": hook, "ok": ok, "at": now, "reason": reason,
                                      **({"unsure": unsure} if ok and unsure else {})}), encoding="utf-8")
    return reason


def parse_claude_json(out: str) -> dict | None:
    """The result record of `claude -p --output-format json`. Depending on the CLI version
    the output is that one record, or a list of records with the result among them."""
    try:
        d = json.loads(out)
    except ValueError:
        return None
    if isinstance(d, list):
        results = [x for x in d if isinstance(x, dict) and x.get("type") == "result"]
        return results[-1] if results else None
    return d if isinstance(d, dict) else None


MOST_HELD_MINUTES = limits.MOST_HELD_MINUTES
CARRY_ON = ("You were interrupted in the middle of this job: the program running you was restarted. Carry on from where you "
            "stopped. First look at what is already done (the ticket's log, the files) and do not do it twice. Then finish, "
            "and give your final answer as you would have.")


def limit_minutes(text: str, now: float | None = None) -> int | None:
    """When a CLI reported nothing better: whether its words say a usage limit stopped it, and if so how
    many minutes to wait (`limits.said_limit`, `limits.reset_minutes`). None if they do not."""
    return limits.reset_minutes(text, now) if limits.said_limit(text) else None


def claude_argv(profile, prompt: str, env: dict) -> tuple[str, list[str], str]:
    """How a claude run is started: (its session, the command line, what it is told). One place for the one-shot way and
    the live one (live.py)."""
    resume = env.get("NG_NEXT_SUTRADHAR_RESUME", "")
    sid = resume or env.get("NG_NEXT_SUTRADHAR_SESSION_ID") or str(uuid.uuid4())
    argv = [find("claude"), "-p", "--output-format", "json", *(["--resume", sid] if resume else ["--session-id", sid]),
            "--settings", json.dumps(gate_settings())]
    if resume and not env.get("NG_NEXT_SUTRADHAR_RESUME_SAY"):     # carrying on after an interruption; else the caller's words
        prompt = CARRY_ON
    if profile.model:
        argv += ["--model", profile.model]
    if getattr(profile, "effort", ""):
        argv += ["--effort", profile.effort]
    if profile.mode:
        argv += ["--permission-mode", profile.mode]
    if env.get("NG_NEXT_SUTRADHAR_MAX_TURNS"):
        argv += ["--max-turns", env["NG_NEXT_SUTRADHAR_MAX_TURNS"]]
    return sid, argv, prompt


def run_claude(profile, prompt: str, cwd: str, env: dict, timeout: int) -> Result:
    sid, argv, prompt = claude_argv(profile, prompt, env)
    return claude_result(cwd, sid, env, *run_process(argv, prompt, cwd, env, timeout))


def claude_result(cwd: str, sid: str, env: dict, code: int, out: str, err: str) -> Result:
    """What a claude run came to, from what it printed."""
    slug = "".join(c if c.isalnum() else "-" for c in str(Path(cwd).resolve()))
    transcript = Path.home() / ".claude" / "projects" / slug / f"{sid}.jsonl"
    text, is_error, usage = out.strip(), code != 0, None
    own = claude_own(out, err)
    d = parse_claude_json(out)
    if d is not None:
        text, is_error = d.get("result") or "", bool(d.get("is_error")) or code != 0
        u = d.get("usage") or {}
        usage = {"turns": d.get("num_turns"), "seconds": round((d.get("duration_ms") or 0) / 1000),
                 "tokens_in": (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0)
                              + (u.get("cache_creation_input_tokens") or 0),
                 "tokens_out": u.get("output_tokens") or 0, "cost_usd": d.get("total_cost_usd")}
        used = d.get("modelUsage") if isinstance(d.get("modelUsage"), dict) else {}
        if used:                    # the model that wrote the most is the run's own; helpers it started are the rest
            words = lambda m: (used[m] or {}).get("outputTokens") or 0 if isinstance(used[m], dict) else 0
            usage["model"] = max(used, key=words)
            if len(used) > 1:
                usage["models"] = sorted(used)
        if d.get("subtype") == "error_max_turns" and not text:
            text = ""
            err = (err or "") + f"\nstopped at the limit of {env.get('NG_NEXT_SUTRADHAR_MAX_TURNS')} turns before it finished"
    seen = limits.claude(out)
    return Result(not is_error and bool(text) and not seen.get("limit"), text, code, sid,
                  str(transcript) if transcript.is_file() else "", err.strip()[-800:], usage,
                  seen.get("limit"), seen.get("windows") or [], seen.get("model") or "", own.strip()[:OWN_MOST])


def codex_own(code: int, err: str, out: str) -> str:
    """Codex's own report of why it stopped: the one ERROR line it ends its output with (after it only its "tokens
    used" count). Its output also carries the work's (a command's output, a failing test's lines), which can hold an
    "ERROR: ..." line of its own anywhere above; only the closing ones are codex's. A run stopped by the runner's time
    limit (-9) said nothing of its own: its last line is whatever the work printed."""
    if code == -9:
        return ""
    lines = [ln.rstrip() for ln in f"{err or ''}\n{out or ''}".splitlines()]
    while lines and (not lines[-1].strip() or re.fullmatch(r"tokens used.*|[\d,]+", lines[-1].strip())):
        lines.pop()
    # Its own is the one ERROR line it ends with: a work's "ERROR: ..." printed just before it is not codex's.
    return lines[-1] if lines and lines[-1].startswith("ERROR: ") else ""


def run_codex(profile, prompt: str, cwd: str, env: dict, timeout: int) -> Result:
    with tempfile.TemporaryDirectory() as tmp:
        last = Path(tmp) / "last-message.txt"
        resume = env.get("NG_NEXT_SUTRADHAR_RESUME", "") if env.get("NG_NEXT_SUTRADHAR_RESUME_SAY") else ""
        argv = codex_resume_argv(profile.mode, resume, str(last)) if resume else codex_argv(profile.mode, cwd, str(last))
        if profile.model:
            argv[3 if resume else 2:3 if resume else 2] = ["-m", profile.model]
        if getattr(profile, "effort", ""):
            argv[3 if resume else 2:3 if resume else 2] = ["-c", f"model_reasoning_effort={json.dumps(profile.effort)}"]
        code, out, err = run_process(argv, prompt, cwd, env, timeout)
        text = last.read_text(encoding="utf-8").strip() if last.is_file() else ""
    named = CODEX_SESSION.search((err or "") + "\n" + (out or ""))
    sid = named.group(1) if named else (resume or "")
    m = re.search(r"tokens used\s*\n?\s*([\d,]+)", (err or "") + "\n" + (out or ""))
    usage = {"tokens": int(m.group(1).replace(",", ""))} if m else None
    seen = limits.codex((err or "") + "\n" + (out or ""), profile.model)
    own = codex_own(code, err, out)
    return Result(code == 0 and bool(text) and not seen.get("limit"), text, code, sid, "", (err or out).strip()[-800:], usage,
                  seen.get("limit"), seen.get("windows") or [], seen.get("model") or "", own[:OWN_MOST])


ADAPTERS = {"claude": run_claude, "codex": run_codex, "grok": run_grok}


def helper_text(tool: str, prompt: str, cwd: str, env: dict, timeout: int) -> str:
    """One small call of the chosen CLI for Sutradhar's own work, with the check before commands
    attached as for any run. The answer as text; "" if the call gave none."""
    from . import routing               # the catalog's light (tier 0) model, at the effort its makers give light work
    got = routing.light(tool)
    if got.get("refuse"):
        return ""                       # no model may do it: the message goes to its agent whole
    model, effort = got["model"], got["effort"]
    if tool == "codex":
        with tempfile.TemporaryDirectory() as tmp:
            last = Path(tmp) / "last-message.txt"
            argv = codex_argv("", cwd, str(last))
            argv[2:2] = (["-m", model] if model else []) + ["-c", f"model_reasoning_effort={json.dumps(effort)}"]
            run_process(argv, prompt, cwd, env, timeout)
            return last.read_text(encoding="utf-8").strip() if last.is_file() else ""
    if tool == "grok":
        code, d, _ = _grok_call(prompt, cwd, env, timeout, model=model, turns=2, effort=effort)
        return str(d.get("text") or "").strip() if code == 0 else ""
    argv = [find("claude"), "-p", "--output-format", "json", *(["--model", model] if model else []), "--effort", effort,
            "--max-turns", "2", "--settings", json.dumps(gate_settings())]
    code, out, err = run_process(argv, prompt, cwd, env, timeout)
    return str((parse_claude_json(out) or {}).get("result") or "")
