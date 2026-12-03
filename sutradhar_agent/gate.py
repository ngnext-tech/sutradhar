# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The check that runs before each command an agent issues.

Installed as the CLI's own pre-tool hook, so it does not depend on the model remembering
to ask. It reads the tool call on standard input, decides with plain patterns whether it
is one of the high-risk types, and if so asks the console what the owner's saved rule
says. Exit 0 lets the call run. Exit 2 stops it and tells the model why.

No model is called here. A type's treatment is the owner's saved rule; the patterns below
only decide which type an action is.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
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


def classify(tool: str, tool_input: dict) -> tuple[str, str, dict] | None:
    """(type, one-line summary, detail) if this call is a high-risk type, else None."""
    name = tool.lower()
    cmd = tool_input.get("command") if isinstance(tool_input, dict) else None
    if isinstance(cmd, list):
        cmd = " ".join(str(c) for c in cmd)
    if isinstance(cmd, str) and (name in SHELL_TOOLS or not name.startswith("mcp__")):
        for typ, pat in SHELL:
            if re.search(pat, cmd, re.I | re.S):
                if typ == "delete.files":
                    paths = [a or b or c for a, b, c in PATHISH.findall(cmd)]
                    if paths and all(TEMP.search(" " + p) for p in paths):
                        typ = "delete.temp"
                return typ, " ".join(cmd.split())[:200], {"tool": tool, "command": cmd}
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


def main() -> int:
    try:
        call = json.load(sys.stdin)
    except ValueError:
        return 0
    hit = classify(call.get("tool_name", ""), call.get("tool_input") or {})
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


if __name__ == "__main__":
    sys.exit(main())
