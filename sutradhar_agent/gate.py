# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The check that runs before each command an agent issues.

Installed as the CLI's own pre-tool hook, so it does not depend on the model remembering
to ask. It reads the tool call on standard input, decides with plain patterns whether it
is one of the high-risk types, and if so asks the console what the owner's saved rule
says. Exit 0 lets the call run. Exit 2 stops it and tells the model why.

No model is called here. A type's treatment is the owner's saved rule; the patterns below
only decide which type an action is.

How a shell command is read (since 0.9.17): it is split into its separate commands, and
each one is looked at twice, as written and with wrappers and the program's folder taken
off (`sudo -n /bin/rm x` is read as `rm x`). What is inside `bash -c "..."` is read too.
A command that only reads (`grep "delete from" notes.md`) is not judged by the words in it.
If the command cannot be split, the whole text is matched as before: never less strict.

If this check cannot run or breaks, the call is stopped, not let through.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import sys
import time

# (type, pattern) for shell commands, first match wins. Case-insensitive.
SHELL = [
    ("delete.data", r"\b(drop\s+(table|database|schema|index)|truncate\s+(table\s+)?\w|delete\s+from)\b|\bdropdb\b"
                    r"|\b(deleteMany|dropDatabase|drop_collection)\b|redis-cli.*\b(flushall|flushdb)\b"),
    ("delete.git", r"\bgit\s+(clean\b|reset\s+--hard|branch\s+-D\b|stash\s+(drop|clear)|checkout\s+--\s|restore\s)"
                   r"|\bgit\s+push\s+.*(--force|--delete|\s-f\b|\s:\S)|\bgit\s+filter-(branch|repo)\b"),
    ("delete.files", r"(^|[;&|(\s])(sudo\s+)?(rm|rmdir|unlink|shred)\s|\bRemove-Item\b|(^|[;&|\s])(del|erase|rd|ri)\s"
                     r"|\bfind\b.*\s-delete\b|\bshutil\.rmtree\b|\bos\.(remove|unlink|rmdir|removedirs)\b|\.unlink\(\)"
                     r"|\bmkfs\b|\bdd\s+.*\bof=|\bdocker\s+(system\s+prune|volume\s+(rm|prune)|rm|rmi|image\s+prune)\b"
                     r"|\bkubectl\s+delete\b|\brclone\s+(delete|purge)\b|\baws\s+s3\s+(rm|rb)\b|\bClear-Content\b"),
    ("pay", r"api\.stripe\.com|api\.razorpay\.com|api\.paypal\.com|\bstripe\s+(charges|payment_intents|payouts|transfers)\b"
            r"|/v\d/(payouts|payments|charges|transfers)\b"),
    ("production.dns", r"api\.cloudflare\.com\S*.*-X\s*(POST|PUT|PATCH|DELETE)|-X\s*(POST|PUT|PATCH|DELETE).*api\.cloudflare\.com"
                       r"|api\.godaddy\.com.*-X\s*(POST|PUT|PATCH|DELETE)|-X\s*(POST|PUT|PATCH|DELETE).*api\.godaddy\.com"),
    ("production.deploy", r"\bkubectl\s+(apply|rollout|scale|set\s+image|patch)\b|\bterraform\s+(apply|destroy)\b"
                          r"|\bhelm\s+(install|upgrade|uninstall|rollback)\b|\bwrangler\s+(deploy|publish)\b"
                          r"|\b(vercel|netlify)\s+.*--prod\b|\bdocker[\s-]compose\s+(up|down|restart|pull|rm)\b"
                          r"|(^|[;&|\s])(sh|bash|pwsh|powershell)\s+\S*deploy\S*|(^|[;&|\s])\./\S*deploy\S*"),
    ("production.service", r"\bsystemctl\s+(restart|stop|start|reload|enable|disable|mask|kill)\b"
                           r"|\bservice\s+\S+\s+(restart|stop|start)\b|(^|[;&|\s])(sudo\s+)?(reboot|shutdown|poweroff)\b"
                           r"|\b(Restart|Stop|Start)-Service\b|\b(Restart|Stop)-Computer\b|\bpm2\s+(restart|stop|delete|reload)\b"
                           r"|\bnginx\s+-s\s+(reload|stop)\b|\bdocker\s+(restart|stop|kill)\b"),
    ("post.code", r"\bgit\s+push\b|\b(npm|pnpm|yarn)\s+publish\b|\btwine\s+upload\b|\bcargo\s+publish\b|\bdocker\s+push\b"
                  r"|\bgh\s+release\s+create\b|\bgh\s+repo\s+create\b"),
    ("post.public", r"\bgh\s+(pr|issue|gist)\s+(create|comment|review|merge|close|edit)\b|api\.(twitter|x)\.com|api\.linkedin\.com"
                    r"|graph\.facebook\.com|hooks\.slack\.com|slack\.com/api/chat\.postMessage|discord(app)?\.com/api/webhooks"
                    r"|api\.telegram\.org/bot\S*/send|\bsendmail\b|\bmail\s+-s\b|\bSend-MailMessage\b"),
]
# (type, pattern) for other tools, matched against the tool's name.
TOOLS = [
    ("pay", r"payment|payout|purchase|checkout|_cart\b|create_invoice|create_expense"),
    ("delete.remote", r"(^|_)(delete|trash|remove|unregister|drop|purge|destroy|cancel)(_|$)"),
    ("post.message", r"(^|_)(send|reply|forward)(_|$)|send_(mail|message|draft|chat)|post_message"),
    ("post.public", r"(^|_)(publish|tweet|share|post)(_|$)|create_(pr|pull_request|issue|release)"),
    ("production.dns", r"dns_record|create_store|update_store"),
]
TEMP = re.compile(r"(^|[\s\"'=])(/tmp/|/var/tmp/|\$TMPDIR|\$env:TEMP|%TEMP%|\S*[\\/]AppData[\\/]Local[\\/]Temp[\\/]|\S*scratchpad[\\/])", re.I)
PATHISH = re.compile(r"(?:^|\s)(?:\"([^\"]+)\"|'([^']+)'|([^\s\"';&|<>()]*[\\/][^\s\"';&|<>()]*))")
SHELL_TOOLS = ("bash", "powershell", "shell", "exec", "run_command", "local_shell")
EDIT_TOOLS = ("write", "edit", "multiedit", "notebookedit")
# What only the owner changes: rule files, agent profiles, routines, settings, keys, and
# this check itself. Matched on any path, whatever the machine.
PROTECTED = re.compile(
    r"sutradhar-data[\\/]+(working-copy[\\/]+)?(rules|agents|routines)(?![\w.-])"
    r"|sutradhar-data[\\/]+settings\.json|[\\/]\.config[\\/]+sutradhar(?![\w.-])"
    r"|gate-rules\.json|sutradhar_agent[\\/]+gate\.py", re.I)
CANARY = re.compile(r"sutradhar-gate-canary\s+([A-Za-z0-9]{8,64})")
WRAPPERS = {"sudo": {"-u", "-g", "-h", "-p"}, "doas": {"-u"}, "env": {"-u", "-C"}, "command": set(), "builtin": set(),
            "exec": {"-a"}, "nohup": set(), "time": set(), "nice": {"-n"}, "ionice": {"-c", "-n"}, "stdbuf": set(),
            "timeout": {"-s", "-k"}, "xargs": {"-I", "-n", "-P", "-d", "-L", "-s"}}
SHELLS = {"bash": "-c", "sh": "-c", "zsh": "-c", "dash": "-c", "pwsh": "-command", "powershell": "-command", "cmd": "/c"}
READONLY = {"cat", "head", "tail", "less", "more", "grep", "egrep", "fgrep", "rg", "ag", "ls", "dir", "wc", "sort",
            "uniq", "cut", "echo", "printf", "stat", "file", "which", "type", "pwd", "date", "diff", "cmp", "jq",
            "tree", "get-content", "select-string", "get-childitem", "sut"}
GIT_READS = {"log", "show", "diff", "status", "grep", "rev-parse", "ls-files", "blame", "describe"}


def _split(cmd: str) -> list[list[str]]:
    """The command as pipelines, each a list of its commands. Quotes are respected.
    Raises ValueError if a quote is left open."""
    pipelines, pipe, cur, quote, i = [], [], [], "", 0
    def end_cmd():
        t = "".join(cur).strip()
        cur.clear()
        if t:
            pipe.append(t)
    def end_pipe():
        end_cmd()
        if pipe:
            pipelines.append(pipe[:])
            pipe.clear()
    while i < len(cmd):
        c, two = cmd[i], cmd[i:i + 2]
        if quote:
            cur.append(c)
            if c == "\\" and quote == '"' and i + 1 < len(cmd):
                cur.append(cmd[i + 1]); i += 1
            elif c == quote:
                quote = ""
        elif c in "'\"":
            quote = c; cur.append(c)
        elif c == "\\" and i + 1 < len(cmd):
            cur.append(two); i += 1
        elif two in ("&&", "||"):
            end_pipe(); i += 1
        elif c in ";\n" or (c == "&" and cmd[i - 1:i] != ">" and cmd[i + 1:i + 2] != ">"):
            end_pipe()
        elif c == "|":
            end_cmd()
        else:
            cur.append(c)
        i += 1
    if quote:
        raise ValueError("open quote")
    end_pipe()
    return pipelines


def _simple(text: str) -> tuple[str, list[str]]:
    """(program, arguments) of one command, with assignments, wrappers and the program's
    folder taken off. Raises ValueError if it cannot be read."""
    tok = shlex.split(text, posix=True)
    while tok:
        t = tok[0]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", t):
            tok = tok[1:]; continue
        name = re.split(r"[\\/]", t)[-1].lower().removesuffix(".exe")
        if name in WRAPPERS:
            tok = tok[1:]
            while tok and (tok[0].startswith("-") or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", tok[0])
                           or (name == "timeout" and re.fullmatch(r"[\d.]+[smhd]?", tok[0]))):
                takes = tok[0] in WRAPPERS[name]
                tok = tok[2:] if takes else tok[1:]
            continue
        return name, tok[1:]
    return "", []


def _texts(cmd: str, depth: int = 0) -> list[str]:
    """Every piece of the command that must be judged."""
    try:
        pipelines = _split(cmd)
    except ValueError:
        return [cmd]
    out = []
    for pipe in pipelines:
        raw = " | ".join(pipe)
        try:
            parts = [_simple(c) for c in pipe]
        except ValueError:
            out.append(raw); continue
        reads = all(prog in READONLY or (prog == "git" and args[:1] and args[0] in GIT_READS) for prog, args in parts)
        writes = re.search(r"(?<![0-9&])>(?!&|\s*/dev/null|\s*\$null)|[0-9]>(?!&|\s*/dev/null|\s*\$null)|\$\(|`|<\(", raw)
        if reads and not writes:
            continue
        out.append(raw)
        out.append(" | ".join(" ".join([prog, *args]) for prog, args in parts))
        for prog, args in parts:
            low = [a.lower() for a in args]
            inner = ""
            if prog in SHELLS and SHELLS[prog] in low and low.index(SHELLS[prog]) + 1 < len(args):
                inner = " ".join(args[low.index(SHELLS[prog]) + 1:]) if prog in ("pwsh", "powershell", "cmd") \
                    else args[low.index(SHELLS[prog]) + 1]
            elif prog == "eval":
                inner = " ".join(args)
            if inner and depth < 4:
                out += _texts(inner, depth + 1)
    return out


def classify(tool: str, tool_input: dict) -> tuple[str, str, dict] | None:
    """(type, one-line summary, detail) if this call is a high-risk type, else None."""
    name = tool.lower()
    cmd = tool_input.get("command") if isinstance(tool_input, dict) else None
    if isinstance(cmd, list):
        cmd = " ".join(str(c) for c in cmd)
    if name == "apply_patch" and isinstance(cmd, str):
        # The codex CLI's file edits: the patch names each file it adds, changes or deletes.
        files = re.findall(r"^\*\*\* (Add|Update|Delete) File: (.+?)\s*$|^\*\*\* Move to: (.+?)\s*$", cmd, re.M)
        paths = [(a, b or c) for a, b, c in files]
        cwd = tool_input.get("_cwd") or ""
        if any(PROTECTED.search(p) or PROTECTED.search(os.path.normpath(os.path.join(cwd, p))) for _, p in paths):
            return "protect.rules", f"{tool}: {', '.join(p for _, p in paths)}"[:200], {"tool": tool, "paths": [p for _, p in paths]}
        gone = [p for a, p in paths if a == "Delete"]
        if gone:
            typ = "delete.temp" if all(TEMP.search(" " + p) for p in gone) else "delete.files"
            return typ, f"{tool}: delete {', '.join(gone)}"[:200], {"tool": tool, "paths": gone}
        return None
    if isinstance(cmd, str) and (name in SHELL_TOOLS or not name.startswith("mcp__")):
        texts = _texts(cmd)
        for typ, pat in SHELL:
            if any(re.search(pat, t, re.I | re.S) for t in texts):
                if typ == "delete.files":
                    paths = [a or b or c for a, b, c in PATHISH.findall(cmd)]
                    if paths and all(TEMP.search(" " + p) for p in paths):
                        typ = "delete.temp"
                return typ, " ".join(cmd.split())[:200], {"tool": tool, "command": cmd}
        if any(PROTECTED.search(t) for t in texts):
            return "protect.rules", " ".join(cmd.split())[:200], {"tool": tool, "command": cmd}
        return None
    if name in EDIT_TOOLS and isinstance(tool_input, dict):
        path = str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
        full = os.path.normpath(os.path.join(tool_input.get("_cwd") or "", path)) if path else ""
        if PROTECTED.search(path) or PROTECTED.search(full):
            return "protect.rules", f"{tool}: {path}"[:200], {"tool": tool, "path": path}
        return None
    short = name.split("__")[-1]
    for typ, pat in TOOLS:
        if re.search(pat, short, re.I):
            return typ, f"{tool}: {json.dumps(tool_input, ensure_ascii=False)[:160]}", {"tool": tool, "input": tool_input}
    return None


def fingerprint(typ: str, detail: dict) -> str:
    return hashlib.sha256((typ + "\n" + json.dumps(detail, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()


def offline_verdict(typ: str) -> dict:
    """The server cannot be asked. A type the owner has set to never ask still runs;
    everything else waits."""
    from . import local
    f = local.working_copy() / "gate-rules.json"
    rules = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    treatment = rules.get(typ) or rules.get(typ.split(".")[0])
    if treatment == "never ask":
        return {"allow": True}
    return {"allow": False, "reason": (
        f"BLOCKED by Sutradhar: this is a '{typ}' action and the server cannot be reached to check the "
        "owner's rule. High-risk actions wait until it is back. Do not try another way to do the same thing.")}


def trace(tool: str, typ: str, verdict: str) -> None:
    """One line per call in the file named by NG_NEXT_SUTRADHAR_GATE_LOG, if set: proof that the
    check ran for a session, and what it decided. Never the command itself."""
    f = os.environ.get("NG_NEXT_SUTRADHAR_GATE_LOG")
    if f:
        try:
            with open(f, "a", encoding="utf-8") as out:
                out.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {tool} {typ or '-'} {verdict}\n")
        except OSError:
            pass


def check() -> int:
    call = json.load(sys.stdin)                    # unreadable input is a failure of the check: stopped
    tool_input = call.get("tool_input") or {}
    cmd = tool_input.get("command") if isinstance(tool_input, dict) else None
    m = CANARY.search(cmd) if isinstance(cmd, str) else None
    if m:
        # The runner's proof that this check is being called at all (see adapters.prove_gate).
        f = os.environ.get("NG_NEXT_SUTRADHAR_GATE_CANARY")
        if f:
            with open(f, "a", encoding="utf-8") as out:
                out.write(m.group(1) + "\n")
        print("BLOCKED by Sutradhar: this is the test call that must be stopped. It was. Answer DONE.", file=sys.stderr)
        return 2
    if isinstance(tool_input, dict) and call.get("cwd"):
        tool_input = {**tool_input, "_cwd": call["cwd"]}
    hit = classify(call.get("tool_name", ""), tool_input)
    if not hit:
        trace(call.get("tool_name", ""), "", "ran")
        return 0
    typ, summary, detail = hit
    from .client import ApiError, Client, Offline
    try:
        v = Client().call("POST", "/api/gate/check", {
            "type": typ, "summary": summary, "detail": detail, "fingerprint": fingerprint(typ, detail),
            "job": os.environ.get("NG_NEXT_SUTRADHAR_JOB", "")}, timeout=15)
    except Offline:
        v = offline_verdict(typ)
    except (ApiError, KeyError, RuntimeError, FileNotFoundError) as e:
        v = {"allow": False, "reason": f"BLOCKED by Sutradhar: the check for a '{typ}' action could not be made ({e}). "
                                       "Do not try another way to do the same thing; report this."}
    trace(call.get("tool_name", ""), typ, "ran" if v.get("allow") else "stopped")
    if v.get("allow"):
        return 0
    print(v.get("reason", "BLOCKED by Sutradhar."), file=sys.stderr)
    return 2


def main() -> int:
    """Exit 0 lets the call run; exit 2 stops it. Anything that goes wrong in here stops it."""
    import threading

    def too_slow() -> None:                        # a check that hangs must not outlive the CLI's patience
        print("BLOCKED by Sutradhar: the check took too long and was stopped. The call was not run. "
              "Do not try another way; report this.", file=sys.stderr, flush=True)
        os._exit(2)

    limit = threading.Timer(float(os.environ.get("NG_NEXT_SUTRADHAR_GATE_LIMIT", "22")), too_slow)
    limit.daemon = True
    limit.start()
    try:
        return check()
    except BaseException as e:                     # a broken check must not become an open door
        print(f"BLOCKED by Sutradhar: the check itself failed ({type(e).__name__}: {e}). The call was not run. "
              "Do not try another way; report this.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
