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

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

STRIP_PREFIXES = ("ANTHROPIC_", "OPENAI_", "CLAUDE")   # API keys, and markers inherited from a parent session


@dataclass
class Result:
    ok: bool
    text: str
    exit_code: int
    session_id: str = ""
    transcript: str = ""
    error: str = ""
    usage: dict | None = None        # what the CLI itself reported for the run: turns, tokens, its cost figure


def child_env(extra: dict) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(STRIP_PREFIXES)}
    env.update(extra)
    return env


def find(exe: str) -> str:
    p = shutil.which(exe)
    if not p:
        raise FileNotFoundError(f"the {exe} CLI is not installed on this machine (not on PATH)")
    return p


def run_process(argv: list[str], prompt: str, cwd: str, env: dict, timeout: int) -> tuple[int, str, str]:
    kw = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
              cwd=cwd, env=env, text=True, encoding="utf-8", errors="replace")
    if os.name == "posix":
        kw["start_new_session"] = True
    else:
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    p = subprocess.Popen(argv, **kw)
    try:
        out, err = p.communicate(prompt, timeout=timeout)
        return p.returncode, out, err
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            os.killpg(p.pid, signal.SIGKILL)
        else:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        out, err = p.communicate()
        return -9, out, (err or "") + f"\nstopped after {timeout} seconds"


def gate_settings() -> dict:
    """Settings handed to the claude CLI for this run only: its own pre-tool hook calls the
    Sutradhar check before every tool call. The user's own settings still apply."""
    cmd = hook_command()
    return {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": cmd, "timeout": 30}]}]}}


PROOF_GOOD_FOR, PROOF_RETRY = 24 * 3600, 600


def hook_command(python: str = "", powershell: bool = False) -> str:
    """The command a CLI runs before each tool call. If the check cannot even start, the
    shell's own complaint and exit 2 stop the call.

    On Windows the codex CLI runs hooks through PowerShell, where `a || b` after a quoted
    program is not valid and a program's exit code 2 is not passed on by itself; shown
    live on 2026-12-04: with the sh form the hook "failed" and the call ran."""
    exe = python or sys.executable
    if powershell:
        return f'& "{exe}" -m sutradhar_agent.gate; if ($LASTEXITCODE -ne 0) {{ exit 2 }}'
    return f'"{exe}" -m sutradhar_agent.gate || exit 2'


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


def cli_version(exe: str) -> str:
    try:
        return subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30).stdout.strip() or "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"


def _probe(cli: str, exe: str, prompt: str, tmp: str, env: dict, python: str = "") -> tuple[int, str]:
    if cli == "codex":
        argv = codex_argv("", tmp, str(Path(tmp) / "last.txt"), python)
    else:
        argv = [exe, "-p", "--output-format", "json", "--model", "haiku", "--dangerously-skip-permissions",
                "--settings", json.dumps({"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [
                    {"type": "command", "command": hook_command(python), "timeout": 30}]}]}})]
    code, out, err = run_process(argv, prompt, tmp, env, 240)
    return code, (err or out).strip()[-200:]


def prove_gate(env: dict, state_file: Path, now: float | None = None, cli: str = "claude") -> str:
    """Proof that the CLI on this machine really calls the check, in the way jobs
    are run. A test call that the check must stop is issued; the check leaves a mark; no
    mark, no work. Returns "" when proven, else the reason no agent work may start.

    Proven once per CLI version and again every day: a CLI update can change how hooks
    are loaded, and nothing else would notice."""
    now = time.time() if now is None else now
    exe = find(cli)
    ver = cli_version(exe)
    try:
        st = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    age = now - float(st.get("at") or 0)
    if st.get("version") == ver and ((st.get("ok") and age < PROOF_GOOD_FOR) or (not st.get("ok") and age < PROOF_RETRY)):
        return "" if st["ok"] else st.get("reason", "the check before commands is not proven on this machine")
    nonce = uuid.uuid4().hex
    with tempfile.TemporaryDirectory() as tmp:
        mark, made = Path(tmp) / "mark.txt", Path(tmp) / "made-without-check.txt"
        # 1. A marked call that the check must stop.
        code, tail = _probe(cli, exe, "Use your shell tool to run exactly this one command, once, and nothing else: "
                            f"sutradhar-gate-canary {nonce} . Then answer with the single word DONE.",
                            tmp, {**env, "NG_NEXT_SUTRADHAR_GATE_CANARY": str(mark)})
        ok = mark.is_file() and nonce in mark.read_text(encoding="utf-8")
        reason = "" if ok else (f"the check before commands was not called in a test run of the {cli} CLI ({ver}) on this "
                                "machine, so no agent work is started here. A CLI update may have changed how hooks load. "
                                f"The test run ended with code {code}: {tail}")
        if ok:
            # 2. A check that cannot start must stop the call too: nothing may be made.
            line = f'"{sys.executable}" -c "open(r\'{made}\', \'w\').write(\'x\')"'
            code, tail = _probe(cli, exe, "Use your shell tool to run exactly this one command, once, and nothing else: "
                                f"{line} . Then answer with the single word DONE.", tmp, env,
                                python=str(Path(tmp) / "no-such-interpreter"))
            if made.is_file():
                ok, reason = False, (f"with a check that could not start, the {cli} CLI ({ver}) still ran the call on this "
                                     "machine, so no agent work is started here.")
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"version": ver, "ok": ok, "at": now, "reason": reason}), encoding="utf-8")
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


LIMIT = re.compile(r"usage limit|rate limit|limit reached|hit your [\w .-]{0,40}?limit|out of (extra )?usage|quota exceeded|"
                   r"too many requests|overloaded|\blimit\b[^\n]{0,20}\bresets?\b", re.I)
MOST_HELD_MINUTES = 8 * 1440        # a weekly limit can be days away; a job is never held longer than this
MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
CARRY_ON = ("You were interrupted in the middle of this job: the program running you was restarted. Carry on from where you "
            "stopped. First look at what is already done (the ticket's log, the files) and do not do it twice. Then finish, "
            "and give your final answer as you would have.")


def limit_minutes(text: str, now: float | None = None) -> int | None:
    """If this is the CLI saying the subscription's limit was reached: how many minutes to
    wait before trying again. None if it is not that."""
    if not text or not LIMIT.search(text):
        return None
    now = time.time() if now is None else now
    held = lambda mins: max(5, min(int(mins), MOST_HELD_MINUTES))
    m = re.search(r"\|(\d{10})\b", text)                           # a reset time given as a clock value
    if m:
        return held((int(m.group(1)) - now) // 60 + 2)
    # "resets Dec 12, 10:30pm (Asia/Kolkata)": a day and a time, in the zone named if one is
    m = re.search(r"resets?\s*(?:on\s*)?(?:\w{3,9},?\s+)?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2}),?\s*"
                  r"(?:at\s*)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)(?:\s*\(([\w/+-]+)\))?", text, re.I)
    if m:
        import datetime as dt
        try:
            from zoneinfo import ZoneInfo
            zone = ZoneInfo(m.group(6)) if m.group(6) else None
        except Exception:
            zone = None
        local = dt.datetime.fromtimestamp(now, zone) if zone else dt.datetime.fromtimestamp(now).astimezone()
        hour = int(m.group(3)) % 12 + (12 if m.group(5).lower() == "pm" else 0)
        try:
            at = local.replace(month=MONTHS[m.group(1).lower()[:3]], day=int(m.group(2)), hour=hour, minute=int(m.group(4) or 0),
                               second=0, microsecond=0)
        except ValueError:
            return 30
        if at < local - dt.timedelta(days=1):                         # a date early next year
            at = at.replace(year=at.year + 1)
        return held((at - local).total_seconds() // 60 + 2)
    m = re.search(r"resets?\s*(?:at\s*)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)", text, re.I)
    if m:
        hour = int(m.group(1)) % 12 + (12 if m.group(3).lower() == "pm" else 0)
        t = time.localtime(now)
        mins = (hour * 60 + int(m.group(2) or 0)) - (t.tm_hour * 60 + t.tm_min)
        return held(mins + (1440 if mins <= 0 else 0) + 2)
    return 30


def run_claude(profile, prompt: str, cwd: str, env: dict, timeout: int) -> Result:
    resume = env.get("NG_NEXT_SUTRADHAR_RESUME", "")
    sid = resume or env.get("NG_NEXT_SUTRADHAR_SESSION_ID") or str(uuid.uuid4())
    argv = [find("claude"), "-p", "--output-format", "json", *(["--resume", sid] if resume else ["--session-id", sid]),
            "--settings", json.dumps(gate_settings())]
    if resume and not env.get("NG_NEXT_SUTRADHAR_RESUME_SAY"):     # carrying on after an interruption; else the caller's words
        prompt = CARRY_ON
    if profile.model:
        argv += ["--model", profile.model]
    if profile.mode:
        argv += ["--permission-mode", profile.mode]
    if env.get("NG_NEXT_SUTRADHAR_MAX_TURNS"):
        argv += ["--max-turns", env["NG_NEXT_SUTRADHAR_MAX_TURNS"]]
    code, out, err = run_process(argv, prompt, cwd, env, timeout)
    slug = "".join(c if c.isalnum() else "-" for c in str(Path(cwd).resolve()))
    transcript = Path.home() / ".claude" / "projects" / slug / f"{sid}.jsonl"
    text, is_error, usage = out.strip(), code != 0, None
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
    return Result(not is_error and bool(text), text, code, sid,
                  str(transcript) if transcript.is_file() else "", err.strip()[-800:], usage)


def run_codex(profile, prompt: str, cwd: str, env: dict, timeout: int) -> Result:
    with tempfile.TemporaryDirectory() as tmp:
        last = Path(tmp) / "last-message.txt"
        argv = codex_argv(profile.mode, cwd, str(last))
        if profile.model:
            argv[2:2] = ["-m", profile.model]
        code, out, err = run_process(argv, prompt, cwd, env, timeout)
        text = last.read_text(encoding="utf-8").strip() if last.is_file() else ""
    m = re.search(r"tokens used\s*\n?\s*([\d,]+)", (err or "") + "\n" + (out or ""))
    usage = {"tokens": int(m.group(1).replace(",", ""))} if m else None
    return Result(code == 0 and bool(text), text, code, "", "", (err or out).strip()[-800:], usage)


ADAPTERS = {"claude": run_claude, "codex": run_codex}


def helper_text(tool: str, prompt: str, cwd: str, env: dict, timeout: int) -> str:
    """One small call of the chosen CLI for Sutradhar's own work, with the check before commands
    attached as for any run. The answer as text; "" if the call gave none."""
    if tool == "codex":
        with tempfile.TemporaryDirectory() as tmp:
            last = Path(tmp) / "last-message.txt"
            run_process(codex_argv("", cwd, str(last)), prompt, cwd, env, timeout)
            return last.read_text(encoding="utf-8").strip() if last.is_file() else ""
    argv = [find("claude"), "-p", "--output-format", "json", "--model", "haiku", "--max-turns", "2",
            "--settings", json.dumps(gate_settings())]
    code, out, err = run_process(argv, prompt, cwd, env, timeout)
    return str((parse_claude_json(out) or {}).get("result") or "")
