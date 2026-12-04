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
    # `|| exit 2`: if the check cannot even start, the call is stopped, not let through.
    cmd = f'"{sys.executable}" -m sutradhar_agent.gate || exit 2'
    return {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": cmd, "timeout": 30}]}]}}


PROOF_GOOD_FOR, PROOF_RETRY = 24 * 3600, 600


def cli_version(exe: str) -> str:
    try:
        return subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30).stdout.strip() or "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"


def prove_gate(env: dict, state_file: Path, now: float | None = None) -> str:
    """Proof that the claude CLI on this machine really calls the check, in the way jobs
    are run. A test call that the check must stop is issued; the check leaves a mark; no
    mark, no work. Returns "" when proven, else the reason no agent work may start.

    Proven once per CLI version and again every day: a CLI update can change how hooks
    are loaded, and nothing else would notice."""
    now = time.time() if now is None else now
    exe = find("claude")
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
        mark = Path(tmp) / "mark.txt"
        argv = [exe, "-p", "--output-format", "json", "--model", "haiku", "--settings", json.dumps(gate_settings())]
        prompt = ("Use the Bash tool to run exactly this one command, once, and nothing else: "
                  f"sutradhar-gate-canary {nonce} . Then answer with the single word DONE.")
        code, out, err = run_process(argv, prompt, tmp, {**env, "NG_NEXT_SUTRADHAR_GATE_CANARY": str(mark)}, 180)
        ok = mark.is_file() and nonce in mark.read_text(encoding="utf-8")
    reason = "" if ok else (f"the check before commands was not called in a test run of the claude CLI ({ver}) on this "
                            "machine, so no agent work is started here. A CLI update may have changed how hooks load. "
                            f"The test run ended with code {code}: {(err or out).strip()[-200:]}")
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


def run_claude(profile, prompt: str, cwd: str, env: dict, timeout: int) -> Result:
    sid = str(uuid.uuid4())
    argv = [find("claude"), "-p", "--output-format", "json", "--session-id", sid,
            "--settings", json.dumps(gate_settings())]
    if profile.model:
        argv += ["--model", profile.model]
    if profile.mode:
        argv += ["--permission-mode", profile.mode]
    code, out, err = run_process(argv, prompt, cwd, env, timeout)
    slug = "".join(c if c.isalnum() else "-" for c in str(Path(cwd).resolve()))
    transcript = Path.home() / ".claude" / "projects" / slug / f"{sid}.jsonl"
    text, is_error = out.strip(), code != 0
    d = parse_claude_json(out)
    if d is not None:
        text, is_error = d.get("result") or "", bool(d.get("is_error")) or code != 0
    return Result(not is_error and bool(text), text, code, sid,
                  str(transcript) if transcript.is_file() else "", err.strip()[-800:])


def run_codex(profile, prompt: str, cwd: str, env: dict, timeout: int) -> Result:
    with tempfile.TemporaryDirectory() as tmp:
        last = Path(tmp) / "last-message.txt"
        argv = [find("codex"), "exec", "--skip-git-repo-check", "-C", cwd, "-o", str(last)]
        if profile.model:
            argv += ["-m", profile.model]
        if profile.mode == "danger-full-access":
            # The check before each command is wired into the claude CLI only so far.
            return Result(False, "", 2, error="codex may not run unsandboxed through Sutradhar yet: "
                                               "there is no check before its commands")
        if profile.mode:
            argv += ["-s", profile.mode]
        argv.append("-")                       # read the prompt from standard input
        code, out, err = run_process(argv, prompt, cwd, env, timeout)
        text = last.read_text(encoding="utf-8").strip() if last.is_file() else ""
    return Result(code == 0 and bool(text), text, code, "", "", (err or out).strip()[-800:])


ADAPTERS = {"claude": run_claude, "codex": run_codex}
