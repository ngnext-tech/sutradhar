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
    # The program being run, not any word: `docker rm` and `git rm` are not file deletes.
    ("delete.files", r"(^|[;&|(]\s*)(sudo\s+)?(rm|rmdir|unlink|shred)(\s|$)|-exec(dir)?\s+(sudo\s+)?(rm|shred)\b|\bRemove-Item\b"
                     r"|(^|[;&|(]\s*)(del|erase|rd|ri)\s"
                     r"|\bfind\b.*\s-delete\b|\bshutil\.rmtree\b|\bos\.(remove|unlink|rmdir|removedirs)\b|\.unlink\(\)"
                     r"|\bmkfs\b|\bdd\s+.*\bof=|\b(docker|podman)\s+(system\s+prune|volume\s+(rm|prune))\b"
                     r"|\bkubectl\s+delete\b|\brclone\s+(delete|purge)\b|\baws\s+s3\s+(rm|rb)\b|\bClear-Content\b"),
    # A container or image of one's own making, removed: finer than deleting files, so the
    # owner can treat lab clean-up differently. Volumes hold data and stay under delete.files.
    ("delete.container", r"\b(docker|podman)\s+(container\s+)?(rm|rmi)\b|\b(docker|podman)\s+(image|container)\s+prune\b"),
    ("pay", r"api\.stripe\.com|api\.razorpay\.com|api\.paypal\.com|\bstripe\s+(charges|payment_intents|payouts|transfers)\b"
            r"|/v\d/(payouts|payments|charges|transfers)\b"),
    ("production.dns", r"api\.cloudflare\.com\S*.*-X\s*(POST|PUT|PATCH|DELETE)|-X\s*(POST|PUT|PATCH|DELETE).*api\.cloudflare\.com"
                       r"|api\.godaddy\.com.*-X\s*(POST|PUT|PATCH|DELETE)|-X\s*(POST|PUT|PATCH|DELETE).*api\.godaddy\.com"),
    ("production.deploy", r"\bkubectl\s+(apply|rollout|scale|set\s+image|patch)\b|\bterraform\s+(apply|destroy)\b"
                          r"|\bhelm\s+(install|upgrade|uninstall|rollback)\b|\bwrangler\s+(deploy|publish)\b"
                          r"|\b(vercel|netlify)\s+.*--prod\b|\bdocker[\s-]compose\s+(up|down|restart|pull|rm)\b"
                          r"|(^|[;&|\s])(sh|bash|pwsh|powershell)\s+\S*deploy\S*|(^|[;&|\s])\./\S*deploy\S*"
                          r"|(^|[;&|\s])\.\\\S*deploy\S*"
                          # a switch script run, not named: as a command, through a launcher or an interpreter
                          # (options may take a value; an interpreter may be named by its path; a syntax check is not a run)
                          r"|(^|[;&|(]\s*|&\s+)(sudo(\s+-\S+)*\s+)?"
                          r"((setsid|nohup|env|exec|time|systemd-run)(\s+-\S+(\s+(?!\S*switch(-laptop)?\.(sh|ps1)\b)[^-\s]\S*)?)*\s+)*"
                          r"(['\"]?(\S*[\\/])?(sh|bash|zsh|dash|ksh|pwsh|powershell|powershell\.exe|pwsh\.exe)['\"]?|\.|source)"
                          r"?(?!\s+-n\b)(\s+-\S+(\s+(?!\S*switch(-laptop)?\.(sh|ps1)\b)[^-\s]\S*)?)*\s*"
                          r"['\"]?([^\s'\"]*[\\/])?switch(-laptop)?\.(sh|ps1)\b"),
    ("production.service", r"\bsystemctl\s+(restart|stop|start|reload|enable|disable|mask|kill)\b"
                           r"|\bservice\s+\S+\s+(restart|stop|start)\b|(^|[;&|(]\s*)(sudo\s+)?(reboot|shutdown|poweroff)(\s|$)"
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
# A connector tool that only writes a draft sends nothing: the draft waits in the owner's mailbox
# for the owner to read and send. Its name ends in "draft" after create, update, save, edit or
# write ("create_reply_draft", "update_draft"). A tool that sends or removes a draft is not this.
DRAFT_ONLY = re.compile(r"^(?!.*(?:^|_)(?:send|delete|trash|remove|discard)(?:_|$)).*(?:^|_)(?:create|update|save|edit|write)_(?:[a-z]+_){0,3}drafts?$", re.I)
TEMP = re.compile(r"(^|[\s\"'=])(/tmp/|/var/tmp/|\$TMPDIR|\$env:TEMP|%TEMP%|\S*[\\/]AppData[\\/]Local[\\/]Temp[\\/]|\S*scratchpad[\\/])", re.I)
PATHISH = re.compile(r"(?:^|\s)(?:\"([^\"]+)\"|'([^']+)'|([^\s\"';&|<>()]*[\\/][^\s\"';&|<>()]*))")
SHELL_TOOLS = ("bash", "powershell", "shell", "exec", "run_command", "local_shell")
EDIT_TOOLS = ("write", "edit", "multiedit", "notebookedit", "search_replace", "hashline_edit", "strreplace")   # the last three: grok
# What only the owner changes: rule files, agent profiles, routines, settings, keys, and
# this check itself. Matched on any path, whatever the machine.
PROTECTED = re.compile(
    r"sutradhar-data[\\/]+(working-copy[\\/]+)?(rules|agents|routines|tickets)(?![\w.-])"
    # the standby shows him tickets from the working copy and the writes queued in this machine's state folder (outbox,
    # sync.json): an agent that edited them could put a question before him that the server never asked
    r"|[\\/]AppData[\\/]+Local[\\/]+sutradhar(?![\w.-])|[\\/]\.local[\\/]+state[\\/]+sutradhar(?![\w.-])"
    r"|LOCALAPPDATA[^\n;|&]{0,40}?sutradhar(?![\w.-])|XDG_STATE_HOME[^\n;|&]{0,60}?sutradhar(?![\w.-])"
    r"|sutradhar-data[\\/]+settings\.json|sutradhar-data[\\/]+settings-backups(?![\w.-])"
    # the model catalog (the server's, and the copy its sync brings a runner): which model does what is the owner's
    r"|sutradhar-data[\\/]+(working-copy[\\/]+)?models\.json"
    r"|[\\/]\.config[\\/]+sutradhar(?![\w.-])"
    r"|gate-rules\.json|sutradhar_agent[\\/]+gate\.py|[\\/]\.grok[\\/]+hooks[\\/]+sutradhar-gate"
    # the folders as a command names them through the variables that hold them, in sh, PowerShell or cmd
    r"|(\$\{?(env:)?|%)NG_NEXT_SUTRADHAR_(DATA|WORKING_COPY)(:?-[^}]*)?(\}|%)?[\"']?"
    r"([\\/]+(\.[\\/]+)*|[\"']?\s*,?\s+(-ChildPath\s+)?[\"']?|[\"']\s*,?\s*[\"']|\)?\s*\+\s*[\"'][\\/]*)(working-copy[\\/]+)?"
    r"(rules|agents|routines|tickets|settings-backups|settings\.json|models\.json)(?![\w.-])", re.I)
def data_protected() -> re.Pattern | None:
    """The same files under the data folder this installation names (NG_NEXT_SUTRADHAR_DATA), whatever it is called:
    PROTECTED above knows the folder by its usual name only, and an installation may keep it anywhere."""
    def folder(d: str) -> str:
        d = d.strip().rstrip("\\/")
        parts = [x for x in re.split(r"[\\/]+", d) if x]
        if not parts:
            return ""
        # anchored on the left: the folder itself, never a longer path that happens to end in the same names
        one = (r"(?<![\w.-])[\\/]+" if d[:1] in "\\/" else r"(?<![\w.-])") + r"[\\/]+".join(re.escape(x) for x in parts)
        drive = re.fullmatch(r"([A-Za-z]):", parts[0])
        if drive:                       # C:\Work also as Git Bash and WSL write it: /c/Work, /mnt/c/Work
            rest = r"[\\/]+".join(re.escape(x) for x in parts[1:])
            one = f"(?:{one}|(?<![\\w.-])(?:[\\/]+mnt)?[\\/]+{drive.group(1)}[\\/]+{rest})"
        return one
    owned = r"(rules|agents|routines|tickets|settings-backups|settings\.json|models\.json)(?![\w.-])"
    out = []
    data = folder(os.environ.get("NG_NEXT_SUTRADHAR_DATA", ""))
    if data:
        out.append(data + r"([\\/]+\.)*[\\/]+(working-copy[\\/]+)?" + owned)
    copy = folder(os.environ.get("NG_NEXT_SUTRADHAR_WORKING_COPY", ""))      # a working copy kept elsewhere
    if copy:
        out.append(copy + r"([\\/]+\.)*[\\/]+" + owned)
    return re.compile("|".join(out), re.I) if out else None


CD = re.compile(r"(?:^|[;&|(\n]\s*)(?:builtin\s+)?(?:cd|pushd)\s+(?:--\s+)?(['\"]?)([^\s;&|)'\"]+)\1")
WORD = re.compile(r"[^\s;&|<>()'\"`=]+")


def relative_protected(texts: list[str], cmd: str, cwd: str) -> bool:
    """Whether a command that writes names the owner's files by a path relative to the folder it runs in: the
    session's own folder, or one it changes to with cd. On 13 Dec 2026 "cp -n work/x.md routines/x.md", run in the
    data folder, put a schedule in place without the check asking: the rule above knows those files only by a path
    that names the data folder."""
    dirs = [d for d in [cwd] + [m.group(2) for m in CD.finditer(cmd)] if d]
    if not dirs:
        return False
    base = cwd or os.getcwd()
    places = []
    for d in dirs:
        d = os.path.expanduser(d)
        places.append(d if os.path.isabs(d) or re.match(r"[A-Za-z]:", d) else os.path.join(base, d))
    # a message given with -m or --message is text, not a path; any other word counts, quoted or not
    bare = set(WORD.findall(re.sub(r"(-m|--message)(\s+|=)(\"[^\"]*\"|'[^']*'|\S+)", " ", cmd)))
    for t in texts:
        for w in WORD.findall(t):
            if w not in bare:
                continue
            if w.startswith(("-", "/", "~", "$")) or re.match(r"[A-Za-z]:", w):
                continue
            if any(protected(os.path.normpath(os.path.join(d, w))) for d in places):
                return True
    return False


def protected(text: str) -> bool:
    """Whether a path or a command names what only the owner changes."""
    extra = data_protected()
    return bool(PROTECTED.search(text) or (extra and extra.search(text)))


CANARY = re.compile(r"sutradhar-gate-canary\s+([A-Za-z0-9]{8,64})")
WRAPPERS = {"sudo": {"-u", "-g", "-h", "-p"}, "doas": {"-u"}, "env": {"-u", "-C"}, "command": set(), "builtin": set(),
            "exec": {"-a"}, "nohup": set(), "time": set(), "nice": {"-n"}, "ionice": {"-c", "-n"}, "stdbuf": set(),
            "timeout": {"-s", "-k"}, "xargs": {"-I", "-n", "-P", "-d", "-L", "-s"}}
SHELLS = {"bash": "-c", "sh": "-c", "zsh": "-c", "dash": "-c", "pwsh": "-command", "powershell": "-command", "cmd": "/c"}
READONLY = {"cat", "head", "tail", "less", "more", "grep", "egrep", "fgrep", "rg", "ag", "ls", "dir", "wc", "sort",
            "uniq", "cut", "echo", "printf", "stat", "file", "which", "type", "pwd", "date", "diff", "cmp", "jq",
            "tree", "get-content", "select-string", "get-childitem", "sut"}
READONLY |= {"journalctl", "dmesg", "uptime", "hostname", "uname", "id", "whoami", "df", "du", "free", "ps", "pgrep",
             "lsblk", "ip", "ss", "nproc", "lscpu", "test", "true", "false", "sleep", "basename", "dirname", "realpath",
             "readlink", "sha256sum", "md5sum", "tr", "awk", "column", "nl", "tac", "rev", "zcat", "zgrep", "strings"}
# Programs that only read when given one of these first words.
READ_VERBS = {
    "git": {"log", "show", "diff", "status", "grep", "rev-parse", "ls-files", "blame", "describe", "remote", "fetch"},
    "systemctl": {"status", "show", "is-active", "is-enabled", "is-failed", "list-units", "list-unit-files", "list-timers",
                  "list-dependencies", "cat", "get-default"},
    "docker": {"ps", "images", "logs", "inspect", "version", "info", "stats", "top", "port"},
    "virsh": {"list", "dominfo", "domstate", "nodeinfo", "version"},
    "onevm": {"list", "show", "top"}, "onehost": {"list", "show"}, "onedatastore": {"list", "show"},
    "crontab": {"-l"}, "ufw": {"status"}, "apt": {"list", "show", "policy"}, "dpkg": {"-l", "-s", "-L", "-S"},
}
GIT_READS = READ_VERBS["git"]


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
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", t) or t in ("then", "do", "else", "elif", "if", "while", "until", "!", "{", "("):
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


HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
INSIDE = "\x00"          # marks a piece that runs inside a container (`docker exec`), not on the machine


def _heredocs(cmd: str) -> tuple[str, list[tuple[str, str]]]:
    """(the command with here-document bodies taken out, [(the line that starts one, its body)])."""
    lines, out, docs, i = cmd.split("\n"), [], [], 0
    while i < len(lines):
        ln = lines[i]
        out.append(ln)
        i += 1
        for _, delim in (HEREDOC.findall(ln) if "<<" in ln and "<<<" not in ln else []):
            body = []
            while i < len(lines) and lines[i].strip() != delim:
                body.append(lines[i]); i += 1
            i += 1
            docs.append((ln, "\n".join(body)))
    return "\n".join(out), docs


def _shell_inside(args: list[str]) -> str:
    """The command line handed to a shell among these arguments (`... bash -c "x"`), or ""."""
    for k, a in enumerate(args):
        name = re.split(r"[\\/]", a)[-1].lower()
        if name in SHELLS:
            low = [x.lower() for x in args[k + 1:]]
            if SHELLS[name] in low and low.index(SHELLS[name]) + 1 < len(low):
                rest = args[k + 1:][low.index(SHELLS[name]) + 1:]
                return " ".join(rest) if name in ("pwsh", "powershell", "cmd") else rest[0]
    return ""


def _after_target(args: list[str], takes: set) -> str:
    """The command that follows the options and the one target (a container, a host), or ""."""
    k = 0
    while k < len(args) and args[k].startswith("-"):
        k += 2 if args[k] in takes else 1
    return " ".join(args[k + 1:])


SHELL_PLAIN = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 \t_./,:=+@%-")
# sed as the command itself, not handed its words by a wrapper such as xargs (which can add -i from its input)
SED_FIRST = re.compile(r"^\s*(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*(?:/usr)?(?:/bin/)?sed(?:\s|$)")
REDEFINES = re.compile(r"\balias\b|\bfunction\b|\b[\w.-]+\s*\(\s*\)|\bset\s+-[a-zA-Z]*H|\bset\s+-o\s+history\b|"
                       r"\bhistexpand\b|\bshopt\b|(?:^|[;&|\n]\s*)\^|\bfc\b|\benable\b|\bhash\s+-p\b|\bPATH=")


def shell_leaves_alone(raw: str) -> bool:
    """Whether the shell passes this command's words on as written: no variable, no glob, no braces, no escapes
    it would turn into other characters. Outside quotes only plain characters; inside double quotes no $, `, \\ or !;
    no $'...' anywhere. A command the shell would rewrite is not judged as a read, whatever it looks like."""
    if "$'" in raw:
        return False
    quote = ""
    for ch in raw:
        if quote == "'":
            if ch == "'":
                quote = ""
        elif quote == '"':
            if ch == '"':
                quote = ""
            elif ch in "$`\\!":
                return False
        elif ch in "'\"":
            quote = ch
        elif ch not in SHELL_PLAIN:
            return False
    return not quote


SED_LONG = {"--quiet", "--silent", "--regexp-extended", "--separate", "--unbuffered", "--null-data", "--zero-terminated",
            "--posix", "--debug", "--sandbox"}
SED_SHORT = set("nErsuz")                      # options that take no value and change nothing on disk
SED_PLAIN = set("pPnNdDgGhHxz=qQF")            # script commands that only print, move or end
SED_FLAGS = set("gpiIM0123456789")             # flags of s that do not write or run anything


def sed_reads(args: list[str]) -> bool:
    """`sed` only reads, judged by a known shape and nothing else: options from a short list that take no value
    (no abbreviations), and a script whose every command is from a short list, with s and y delimited by / only.
    Anything else, however harmless, is not taken as a read; the check then decides as for any other command."""
    scripts, k, given = [], 0, False
    while k < len(args):
        a = args[k]
        if a == "--expression" or a == "-e":
            if k + 1 >= len(args):
                return False
            scripts.append(args[k + 1]); given = True; k += 2; continue
        if a.startswith("--expression="):
            scripts.append(a.split("=", 1)[1]); given = True
        elif a.startswith("--"):
            if a not in SED_LONG:
                return False
        elif a.startswith("-") and len(a) > 1:
            body = a[1:]
            if "e" in body:                            # a cluster that ends in e: the script follows, attached or next
                head, _, rest = body.partition("e")
                if not set(head) <= SED_SHORT:
                    return False
                if rest:
                    scripts.append(rest)
                elif k + 1 < len(args):
                    scripts.append(args[k + 1]); k += 1
                else:
                    return False
                given = True
            elif not set(body) <= SED_SHORT:
                return False
        elif not given and not scripts:
            scripts.append(a)
        k += 1
    return bool(scripts) and all(_sed_script_reads(sc) for sc in scripts)


def _sed_slashed(sc: str, i: int, parts: int) -> int:
    """From just after an opening /, the index after `parts` more unescaped slashes; -1 if they are not there."""
    n = len(sc)
    while i < n and parts:
        if sc[i] == "\\":
            i += 2; continue
        if sc[i] == "\n":
            return -1
        if sc[i] == "/":
            parts -= 1
        i += 1
    return i if not parts else -1


def _sed_script_reads(sc: str) -> bool:
    i, n = 0, len(sc)
    while i < n:
        c = sc[i]
        if c in " \t\n;{}!,$0123456789~+":
            i += 1; continue
        if c == "/":                                   # an address /re/
            i = _sed_slashed(sc, i + 1, 1)
            if i < 0:
                return False
            if i < n and sc[i] in "IM":
                i += 1
            continue
        if c in SED_PLAIN:
            i += 1; continue
        if c == "l":
            i += 1
            while i < n and sc[i].isdigit():
                i += 1
            continue
        if c in "s" + "y":
            if i + 1 >= n or sc[i + 1] != "/":
                return False
            i = _sed_slashed(sc, i + 2, 2)
            if i < 0:
                return False
            while i < n and sc[i] not in ";\n}":
                if c == "y" or sc[i] not in SED_FLAGS:
                    if not sc[i].isspace():
                        return False
                i += 1
            continue
        if c in "btT:":                                # a jump or a label: letters and digits, then nothing but an end
            i += 1
            if c != ":":
                while i < n and sc[i] in " \t":
                    i += 1
            while i < n and (sc[i].isalnum() or sc[i] == "_"):
                i += 1
            if i < n and sc[i] not in ";\n}":           # GNU sed ends a label at a space and reads what follows as a command
                return False
            continue
        if c == "#":
            while i < n and sc[i] != "\n":
                i += 1
            continue
        return False
    return True


def _texts(cmd: str, depth: int = 0, inside: bool = False) -> list[str]:
    """Every piece of the command that must be judged."""
    mark = INSIDE if inside else ""
    cmd, docs = _heredocs(cmd)
    try:
        pipelines = _split(cmd)
    except ValueError:
        # It cannot be split: match it whole, and once more with every word standing as a
        # command of its own, so that nothing is read more kindly than before.
        return [mark + cmd, mark + re.sub(r"\s+", " ; ", cmd)] + [mark + body for _, body in docs]
    out = []
    # A command that defines a function or an alias, or turns on history, can change what a later word means:
    # then no sed in it is taken as a read (found by Grok in 0.9.75).
    redefined = bool(REDEFINES.search(cmd))
    for pipe in pipelines:
        raw = " | ".join(pipe)
        try:
            parts = [_simple(c) for c in pipe]
        except ValueError:
            out.append(mark + raw); continue
        reads = all(prog in READONLY or (prog in READ_VERBS and args[:1] and args[0] in READ_VERBS[prog])
                    or (prog == "sed" and sed_reads(args) and shell_leaves_alone(text) and not redefined
                        and SED_FIRST.match(text))
                    for text, (prog, args) in zip(pipe, parts))
        writes = re.search(r"(?<![0-9&])>(?!&|\s*/dev/null|\s*\$null)|[0-9]>(?!&|\s*/dev/null|\s*\$null)|\$\(|`|<\(", raw)
        if reads and not writes:
            continue
        # A pipeline that only runs things inside a container does not touch the machine's services.
        boxed = inside or all(prog in ("docker", "podman") and args[:1] == ["exec"] for prog, args in parts)
        m = INSIDE if boxed else ""
        inners, shells = [], []
        for prog, args in parts:
            if prog in SHELLS:
                inner = _shell_inside([prog, *args])
            elif prog in ("docker", "podman") and args[:1] == ["exec"]:
                inner = _shell_inside(args) or _after_target(args[1:], {"-u", "--user", "-e", "--env", "-w", "--workdir", "--env-file"})
            elif prog == "ssh":                 # what is run on the other machine is judged like anything else
                inner = _after_target(args, {"-i", "-p", "-o", "-l", "-J", "-F", "-L", "-R", "-D", "-b", "-c", "-E", "-m", "-S", "-W"})
            else:
                inner = " ".join(args) if prog == "eval" else ""
            inners.append(inner)
            shells.append(" ".join([prog, *args]).replace(inner, " ") if inner else " ".join([prog, *args]))
        # Text piped into a shell is commands: `echo "rm -rf x" | bash`, `printf ... | ssh host sh`.
        last_prog, last_inner = parts[-1][0], inners[-1].split()[:1]
        fed = last_prog in SHELLS and not inners[-1] or (last_prog == "ssh" and (not inners[-1] or last_inner[0] in SHELLS))
        if fed and len(parts) > 1 and depth < 4:
            for prog, args in parts[:-1]:
                if prog in ("echo", "printf", "cat"):
                    out += _texts(" ".join(args), depth + 1, boxed)
        if any(inners) and depth < 4:
            # The command carried inside is read by itself, as commands. The carrier is judged
            # without it, so that words inside the carried command's own arguments (a search
            # pattern, say) are not mistaken for commands of the carrier.
            out.append(m + " | ".join(shells))
            for inner in inners:
                if inner:
                    out += _texts(inner, depth + 1, boxed)
        else:
            out.append(m + raw)
            out.append(m + " | ".join(shells))
    for head, body in docs:
        # What a here-document holds is judged by what it is fed to: file content written by
        # `cat` or `tee` is data; fed to a shell it is commands; fed to anything else (an
        # interpreter, a database client) it is matched whole.
        before, _, after = head.partition("<<")
        try:
            prog = _simple(re.split(r"\|\||&&|[;|&]", before)[-1])[0]
        except ValueError:
            prog = "?"
        if prog in ("cat", "tee") and "|" not in after:
            continue
        out += _texts(body, depth + 1, inside) if prog in SHELLS and depth < 4 else [mark + body]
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
        if any(protected(p) or protected(os.path.normpath(os.path.join(cwd, p))) for _, p in paths):
            return "protect.rules", f"{tool}: {', '.join(p for _, p in paths)}"[:200], {"tool": tool, "paths": [p for _, p in paths]}
        gone = [p for a, p in paths if a == "Delete"]
        if gone:
            typ = "delete.temp" if all(TEMP.search(" " + p) for p in gone) else "delete.files"
            return typ, f"{tool}: delete {', '.join(gone)}"[:200], {"tool": tool, "paths": gone}
        return None
    if isinstance(cmd, str) and (name in SHELL_TOOLS or not name.startswith("mcp__")):
        texts = _texts(cmd)
        for typ, pat in SHELL:
            hits = [t for t in texts if re.search(pat, t.lstrip(INSIDE), re.I | re.S)]
            if not hits:
                continue
            if all(t.startswith(INSIDE) for t in hits):      # it happens inside a container only
                if typ.startswith("production."):
                    continue
                if typ == "delete.files":
                    typ = "delete.container"
            if typ == "delete.files":
                paths = [a or b or c for a, b, c in PATHISH.findall(_heredocs(cmd)[0])]
                if paths and all(TEMP.search(" " + p) for p in paths):
                    typ = "delete.temp"
            return typ, " ".join(cmd.split())[:200], {"tool": tool, "command": cmd}
        if any(protected(t) for t in texts) or relative_protected(texts, cmd, tool_input.get("_cwd") or ""):
            return "protect.rules", " ".join(cmd.split())[:200], {"tool": tool, "command": cmd}
        return None
    if name in EDIT_TOOLS and isinstance(tool_input, dict):
        path = str(tool_input.get("file_path") or tool_input.get("notebook_path") or tool_input.get("path") or "")
        full = os.path.normpath(os.path.join(tool_input.get("_cwd") or "", path)) if path else ""
        if protected(path) or protected(full):
            return "protect.rules", f"{tool}: {path}"[:200], {"tool": tool, "path": path}
        return None
    short = name.split("__")[-1]
    if DRAFT_ONLY.search(short):
        return None
    for typ, pat in TOOLS:
        if re.search(pat, short, re.I):
            return typ, f"{tool}: {json.dumps(tool_input, ensure_ascii=False)[:160]}", {"tool": tool, "input": tool_input}
    return None


# Programs and calls that fetch a page: a site named beside one of these in a command is being opened.
FETCHES = re.compile(r"(^|[\s;&|(`$\"'])(curl|wget|lynx|w3m|links|httpie|http|https|aria2c|Invoke-WebRequest|iwr|Invoke-RestMethod|irm|"
                     r"Start-BitsTransfer)(\.exe)?\s|requests\.|urllib|urlopen|httpx|aiohttp|fetch\(|axios|page\.goto|playwright|puppeteer|"
                     r"selenium|webdriver|chromium|google-chrome|firefox\s|git\s+(clone|fetch|pull|ls-remote)", re.I)
# A fetch that calls itself a browser: the option or header that names the client, with a browser's name in it.
BROWSER_NAME = re.compile(r"(?:(?:^|\s)-A|--user-agent|user[-_]agent)[\s=:,'\"]+[^\n]{0,60}?(Mozilla|Chrome|Chromium|Firefox|Safari|Edg|Opera)", re.I)


def refused(tool: str, tool_input) -> str | None:
    """Why this call is refused outright, whoever asks and whatever the owner's rules say about
    asking: it would open a site the owner has named as never to be opened from this machine, or
    it fetches under a browser's name. None if it is neither. Nothing is asked of the server."""
    from . import settings
    if not isinstance(tool_input, dict):
        return None
    runner = os.environ.get("NG_NEXT_SUTRADHAR_RUNNER", "")
    cmd = tool_input.get("command")
    if isinstance(cmd, list):
        cmd = " ".join(str(c) for c in cmd)
    cmd = cmd if isinstance(cmd, str) else ""
    urls = [str(v) for k, v in tool_input.items() if k in ("url", "urls", "uri", "link", "href") and v]
    sites = settings.blocked_sites(runner)
    if sites:
        named = lambda text: next((s for s in sites if re.search(
            r"(?<![A-Za-z0-9.-])(?:[A-Za-z0-9-]+\.)*" + re.escape(s) + r"(?![A-Za-z0-9-]|\.[A-Za-z])", text, re.I)), None)
        site = next((s for s in map(named, urls) if s), None) or (named(cmd) if cmd and FETCHES.search(cmd) else None)
        if site:
            return (f"BLOCKED by Sutradhar: the owner of this machine has said that {site} is never opened from it "
                    "(setting blocked_sites). This is not a question of approval and it will not be asked. Do not try "
                    "another way to reach it (another tool, a mirror, a cache, a proxy, another address of the same site); "
                    "go on without it and say in your answer that it was not opened.")
    if cmd and settings.refuse_browser_name(runner) and FETCHES.search(cmd) and BROWSER_NAME.search(cmd):
        return ("BLOCKED by Sutradhar: this fetch gives a browser's name as its own. A fetch made by an agent says what it "
                "is: take the user-agent option or header out and run it again. If the site then refuses, do not disguise "
                "the fetch and do not try another way; say in your answer that the site refuses automated reading.")
    return None


def fingerprint(typ: str, detail: dict) -> str:
    return hashlib.sha256((typ + "\n" + json.dumps(detail, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()


def offline_verdict(typ: str) -> dict:
    """The server cannot be asked. A type the owner has set to never ask still runs;
    everything else waits."""
    from . import local, settings
    if os.environ.get("NG_NEXT_SUTRADHAR_REVIEW") == "1":       # a review never acts, whatever a rule says
        return {"allow": False, "reason": f"BLOCKED by Sutradhar: this is a '{typ}' action, and a review never acts. "
                                          "Say in your review that you could not check it."}
    f = local.working_copy() / "gate-rules.json"
    rules = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    treatment = rules.get(typ) or rules.get(typ.split(".")[0])
    if treatment == "never ask":
        return {"allow": True}
    return {"allow": False, "reason": (
        f"BLOCKED by Sutradhar: this is a '{typ}' action and {settings.server()} cannot be reached to check the "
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
    why = refused(call.get("tool_name", ""), tool_input)
    if why:
        trace(call.get("tool_name", ""), "refused", "stopped")
        print(why, file=sys.stderr)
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
