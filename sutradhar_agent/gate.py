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

import ast
import builtins
import hashlib
import functools
import json
import os
import re
import contextvars
import glob
import shlex
import sys
import tempfile
import time

# (type, pattern) for shell commands, first match wins. Case-insensitive.
# The console's own record in the database: his rules, his approvals, the ledger. Only the console writes it. Until 1.1.7
# a command that wrote there, or that called the tool's own function for changing a setting, was not asked about.
OWN_TABLES = r"(only\s+)?[\"']?(sutradhar[\"']?\s*\.\s*[\"']?\w+|risk_rules|owner_rules|approvals|approval_acts|settings_seen)\b[\"']?"
SHELL = [
    ("protect.rules", r"\b(insert\s+into|delete\s+from|truncate(\s+table)?|alter\s+table(\s+if\s+exists)?|drop\s+table(\s+if\s+exists)?|copy)\s+" + OWN_TABLES
                      + r"(?!\s+to\b)|\bupdate\s+" + OWN_TABLES + r"(\s+(as\s+)?\w+)?\s+set\b"
                      # ... or where the table's name is not written out, and what would put the tables' own lock aside
                      r"|\bpsql\b[\s\S]*?\b(insert\s+into|update|delete\s+from|truncate(\s+table)?|alter\s+table|merge\s+into)\s+(only\s+)?[\"'\\\w.]*[$`]"
                      r"|\bsession_replication_role\b|\bsession\s+authorization\b|\bsutradhar\.migrating\b|\bonly_the_console\b|\bsutradhar_relay\b"
                      r"|\bsutradhar_agent\b[\s\S]{0,400}?\bsettings\b[\s\S]{0,4000}?\b_?change\s*\("),
    ("delete.data", r"\b(drop\s+(table|database|schema|index)|truncate\s+(table\s+)?\w|delete\s+from)\b|\bdropdb\b"
                    r"|\b(deleteMany|dropDatabase|drop_collection)\b|redis-cli.*\b(flushall|flushdb)\b"),
    ("delete.git", r"\bgit\s+(clean\b|reset\s+--hard|branch\s+-D\b|stash\s+(drop|clear)|checkout\s+--\s|restore\s)"
                   r"|\bgit\s+push\s+.*(--force|--delete|\s-f\b|\s:\S)|\bgit\s+filter-(branch|repo)\b"),
    # The program being run, not any word: `docker rm` and `git rm` are not file deletes.
    ("delete.files", r"(^|[;&|(]\s*)(sudo\s+)?(rm|rmdir|unlink|shred)(\s|$)|-exec(dir)?\s+(sudo\s+)?(rm|shred)\b|\bRemove-Item\b"
                     r"|(^|[;&|(]\s*)(del|erase|rd|ri)\s"
                     r"|\bfind\b.*\s-delete\b|\bshutil\.rmtree\b|\bos\.(remove|unlink|rmdir|removedirs)\b|\.unlink\(\)"
                     r"|\bmkfs\b|\bdd\s+.*\bof=|\b(docker|podman)\s+(system\s+prune|volume\s+(rm|prune))\b"
                     r"|\bkubectl\s+delete\b|\brclone\s+(delete|purge)\b|\baws\s+s3\s+(rm|rb)\b|\bClear-Content\b"
                     r"|\bjournalctl\b.*\s--vacuum-"),
    # A container or image of one's own making, removed: finer than deleting files, so the
    # owner can treat lab clean-up differently. Volumes hold data and stay under delete.files.
    ("delete.container", r"\b(docker|podman)\s+(container\s+)?(rm|rmi)\b|\b(docker|podman)\s+(image|container)\s+prune\b"),
    # A model CLI signed in or out, or replaced by another version: the owner does that on the Tools page (docs/TOOLS.md).
    ("tool.account", r"(^|[;&|(\n]\s*)(sudo\s+)?(\S*[\\/])?(claude|codex|grok)(\.exe|\.cmd)?['\"]?(\s+-\S+)*\s+"
                     r"(auth\s+(login|logout)|login(?!\s+(status|--help|-h)\b)|logout|setup-token|(update|upgrade|install)(?!\s+(--check|--help|-h)\b)|app-server)(?![\w-])"
                     # ... or by the package manager or the maker's install script that puts it there
                     r"|\b(npm|pnpm|yarn|bun)\b[^;|&\n]*?\s(install|i|add|update|upgrade|up|uninstall|remove|rm)\b[^;|&\n]*?(@openai/codex|@anthropic-ai/claude-code|@xai-official/grok)\b"
                     # ... or by bringing every global package up to date, which names none and takes them along
                     r"|\b(npm|pnpm|bun)\b(?=[^;|&\n]*\s(-g|--global)(?![\w-]))(?:\s+-[^\s<>;|&]+)*\s+(update|upgrade|up)(?![\w-])(?:\s+-[^\s<>;|&]+|\s*(?:\d*>&\d+|\d*>>?\s*[^\s;|&]+|&>>?\s*[^\s;|&]+))*\s*($|(?=[;|&\n)]))"
                     r"|\byarn\s+global\s+(upgrade|update)(?![\w-])(?:\s+-[^\s<>;|&]+|\s*(?:\d*>&\d+|\d*>>?\s*[^\s;|&]+|&>>?\s*[^\s;|&]+))*\s*($|(?=[;|&\n)]))"
                     r"|https://(\S+\.)?(claude\.ai|claude\.com|anthropic\.com|openai\.com|chatgpt\.com|x\.ai)/\S*install\S*\.(sh|ps1|cmd)\b"),
    ("pay", r"api\.stripe\.com|api\.razorpay\.com|api\.paypal\.com|\bstripe\s+(charges|payment_intents|payouts|transfers)\b"
            r"|/v\d/(payouts|payments|charges|transfers)\b"),
    ("production.dns", r"api\.cloudflare\.com\S*.*(?:-X|--request)[\s=]*['\"]?(POST|PUT|PATCH|DELETE)|(?:-X|--request)[\s=]*['\"]?(POST|PUT|PATCH|DELETE).*api\.cloudflare\.com"
                       r"|api\.godaddy\.com.*(?:-X|--request)[\s=]*['\"]?(POST|PUT|PATCH|DELETE)|(?:-X|--request)[\s=]*['\"]?(POST|PUT|PATCH|DELETE).*api\.godaddy\.com"),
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
                  r"|\bgh\s+release\s+create\b|\bgh\s+repo\s+create\b"
                  # a verb given another name in the same command can be any verb (1.1.3)
                  r"|\bgit\s[^;|&\n]*?-c\s*['\"]?alias\."),
    ("post.public", r"\bgh\s+(pr|issue|gist)\s+(create|comment|review|merge|close|edit)\b|api\.(twitter|x)\.com|api\.linkedin\.com"
                    r"|graph\.facebook\.com|hooks\.slack\.com|slack\.com/api/chat\.postMessage|discord(app)?\.com/api/webhooks"
                    r"|api\.telegram\.org/bot\S*/send|\bsendmail\b|\bmail\s+-s\b|\bSend-MailMessage\b"),
]
# A program may be given options before the word that says what it does: `git -C /srv/app push`, `systemctl --user
# restart x`, `docker compose -f a.yml up`. The patterns above want the two together, and until 1.1.3 such a command was
# not asked about at all. Here an option is known to stand alone, or to take the next word; of any other the two readings
# are both tried, so that one nobody listed asks rather than passes.
ALONE = {
    "git": {"--no-pager", "-p", "-P", "--paginate", "--bare", "--no-replace-objects", "--literal-pathspecs", "--glob-pathspecs",
            "--noglob-pathspecs", "--icase-pathspecs", "--no-optional-locks", "--no-advice", "-v", "--version", "-h", "--help"},
    "docker": {"-D", "--debug", "--tls", "--tlsverify", "-v", "--version", "--help", "--compatibility", "--dry-run", "--verbose",
               "--all-resources", "-a", "--all"},
    "kubectl": {"--insecure-skip-tls-verify", "--match-server-version", "--warnings-as-errors", "--help", "-A", "--all-namespaces"},
    "systemctl": {"--user", "--system", "--global", "--runtime", "--now", "-q", "--quiet", "--no-block", "--no-pager", "-f", "--force",
                  "--no-wall", "-a", "--all", "-l", "--full", "--no-legend", "--plain", "--wait", "--no-ask-password", "--failed",
                  "--no-reload", "--version", "--help", "--show-transaction", "-r", "--recursive"},
    "npm": {"-g", "--global", "-s", "--silent", "--quiet", "-q", "-y", "--yes", "--workspaces", "-ws", "-r", "--recursive", "--json", "-v",
            "--version", "--verbose", "-d", "-dd", "--offline"},
    "gh": {"--help", "--version"},
    "other": {"--help", "--version", "-v", "-vv", "-q", "--quiet", "--debug", "--verbose", "-n", "-P", "--dryrun", "--dry-run", "-i"},
}
TAKES = {                       # options that take the next word
    "git": {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env", "--attr-source", "--list-cmds"},
    "docker": {"-H", "--host", "-c", "--context", "--config", "-l", "--log-level", "--tlscacert", "--tlscert", "--tlskey", "-f", "--file", "-p",
               "--project-name", "--profile", "--env-file", "--project-directory", "--ansi", "--progress", "--parallel"},
    "kubectl": {"-n", "--namespace", "--context", "--cluster", "--user", "--kubeconfig", "-s", "--server", "--token", "--as", "--as-group",
                "--request-timeout", "-v", "--v", "--cache-dir", "--certificate-authority", "--client-certificate", "--client-key"},
    "systemctl": {"-H", "--host", "-M", "--machine", "-t", "--type", "-s", "--signal", "-p", "--property", "-n", "--lines", "-o", "--output",
                  "--root", "--state", "--kill-whom", "--job-mode"},
    "npm": {"--prefix", "-C", "--dir", "--cwd", "-w", "--workspace", "-F", "--filter", "--registry", "--userconfig", "--loglevel", "--cache"},
    "gh": {"-R", "--repo", "--hostname"},
    "helm": {"-n", "--namespace", "--kube-context", "--kubeconfig", "--kube-apiserver", "--kube-token", "--registry-config"},
    "wrangler": {"-c", "--config", "-e", "--env", "--cwd"},
    "aws": {"--profile", "--region", "--endpoint-url", "--output", "--query", "--color", "--ca-bundle"},
    "rclone": {"--config", "--log-file", "--log-level", "--transfers", "--checkers", "--bwlimit", "--filter", "--include", "--exclude"},
    "nginx": {"-c", "-p", "-g", "-e"},
}
TAKES.update({"podman": TAKES["docker"], "docker-compose": TAKES["docker"], "pnpm": TAKES["npm"], "yarn": TAKES["npm"]})
ALONE.update({"podman": ALONE["docker"], "docker-compose": ALONE["docker"], "pnpm": ALONE["npm"], "yarn": ALONE["npm"]})
WITH_VERBS = re.compile(r"(?<![\w./\\-])(?:[\w.~$/\\:-]*[/\\])?(git|docker-compose|docker|podman|kubectl|systemctl|npm|pnpm|yarn|gh|helm|terraform|"
                        r"wrangler|aws|rclone|cargo|twine|stripe|pm2|nginx|service)(?:\.exe)?['\"]?(?=\s+-)|"
                        r"\b(docker|podman)\s+(?=compose\s+-|compose['\"]?\s+-)|\b(gh)\s+(?=(?:pr|issue|gist|release|repo)\s+-)", re.I)
A_WORD = re.compile(r"""(?:"(?:[^"\\]|\\.)*"|'[^']*'|\\.|[^\s"'\\;|&<>()])+""", re.S)
A_GAP = re.compile(r"(?:\s|\\\n)+")
SOFT = re.compile(r"\b(git\s+(?:reset|branch|checkout|restore|clean|stash|push))((?:\s+(?:-q|--quiet|-v|--verbose|--no-progress|--progress))+)(?=\s)", re.I)


@functools.lru_cache(maxsize=4096)
def _verb_first(text: str) -> tuple[str, ...]:
    """The other readings of a piece: each program in it with the options before its verb taken out."""
    out: list[str] = []
    for m in list(WITH_VERBS.finditer(text))[:40]:
        prog = (m.group(1) or m.group(2) or m.group(3)).lower()
        alone, takes = ALONE.get(prog, ALONE["other"]), TAKES.get(prog, set())
        places: list[tuple[int, str]] = [(m.end(), "")]     # where the next word is read, and the word a verb stands under
        if not m.group(1):                                  # `docker compose -f x up`, `gh pr -R a/b create`
            w = A_WORD.match(text, m.end())
            places = [(w.end(), w.group(0).strip("'\""))] if w else []
        seen: set[tuple[int, str]] = set()
        while places and len(seen) < 400:
            at, under = places.pop()
            if (at, under) in seen:
                continue
            seen.add((at, under))
            gap = A_GAP.match(text, at)
            w = A_WORD.match(text, gap.end()) if gap else None
            if not w:
                continue
            word = w.group(0).strip("'\"")
            if not word.startswith("-"):
                out.append(" ".join(x for x in (prog, under, text[gap.end():]) if x))
                if not under and word.lower() in ("compose", "pr", "issue", "gist", "release", "repo"):
                    places.append((w.end(), word))
                continue
            more = "=" not in word and word not in alone and A_GAP.match(text, w.end())
            v = A_WORD.match(text, more.end()) if more else None
            if v:
                places.append((v.end(), under))
            if not v or word not in takes:                  # an option nobody listed may take the next word, or not
                places.append((w.end(), under))
    more_readings = [SOFT.sub(r"\1", t) for t in (text, *out)]
    return tuple(t for t in dict.fromkeys((*out, *more_readings)) if t != text)[:200]


def says(pattern: str, text: str, flags: int = re.I | re.S):
    """Whether a pattern of SHELL is in a piece, also when options stand between a program and its verb."""
    return re.search(pattern, text, flags) or next((True for t in _verb_first(text) if re.search(pattern, t, flags)), None)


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
READ_TOOLS = ("read", "grep", "glob", "read_file", "view", "cat", "notebookread", "search", "grep_search", "list_dir", "ls")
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
# The files that hold the owner's key and the console's: what they sign counts as his word (1.1.7), so reading one is
# asked about too, by any tool. An agent's own key file, named, is its own. (`\2`: the folder without a file in it: it
# is copied or listed whole.)
KEYS = re.compile(r"writers[\\/]+(owner|console)\.json|[\\/]\.config[\\/]+sutradhar[\\/]+writers\b(?![\\/]+(?!owner\b|console\b)[a-z0-9][a-z0-9-]*\.json)"
                  r"|\bload_(kept_)?writer\s*\(\s*['\"](owner|console)\b|NG_NEXT_SUTRADHAR_KEYS\}?[\\/]", re.I)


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


# The folder a cd or pushd names: in double quotes, in single quotes (either may hold spaces), or bare, where a
# backslash keeps the character after it (a space, say). 0.9.89; before, a quoted folder with a space was not read.
CD = re.compile(r"(?:^|[;&|(\n]\s*)(?:builtin\s+)?(?:cd|pushd)\s+(?:--\s+)?"
                r"(?:\"([^\"]+)\"|'([^']+)'|((?:\\.|[^\s;&|)'\"\\])+))")
# The same for a shell that is not POSIX (PowerShell, cmd): there a backslash separates folders and escapes nothing,
# so a bare folder is read to the next space or separator and kept as written, as it was until 0.9.89.
# PowerShell and cmd also change folder by other names (0.9.96): Set-Location and Push-Location with their short names,
# with or without -Path or -LiteralPath, and cmd's chdir, in any case of letters.
CD_OTHER = re.compile(r"(?:^|[;&|({\n]\s*)(?:builtin\s+)?(?:cd|pushd|chdir|sl|set-location|push-location)\s+"
                      r"(?:--\s+|/d\s+|-(?:literal)?path\s+)?"
                      r"(?:\"([^\"]+)\"|'([^']+)'|([^\s;&|)}'\"]+))", re.I)
WORD = re.compile(r"[^\s;&|<>()'\"`=]+")


def _cd_folders(cmd: str, posix: bool = True) -> list[str]:
    """The folders a command changes to, in order, as its shell reads them. Only a POSIX shell takes a backslash off a
    bare folder ("cd my\\ data"); for PowerShell and cmd "cd C:\\Work\\Store" is that folder, separators and all."""
    if not posix:
        return [m.group(1) or m.group(2) or m.group(3) or "" for m in CD_OTHER.finditer(cmd)]
    def as_read(m: re.Match) -> str:
        # In single quotes the shell fills nothing in, and after a backslash a $ is the character: such a $ is set
        # aside (KEPT) so that no variable is written out there (1.0.3; `cd '$DIR'` is the folder named $DIR).
        # ... and a ~ in quotes, or after a backslash, is the character: `cd '~/x'` is the folder named ~ (TILDE).
        def tilde(s: str) -> str:
            return TILDE + s[1:] if s.startswith("~") else s
        if m.group(2) is not None:
            return tilde(m.group(2)).replace("$", KEPT)
        if m.group(1) is not None:
            return tilde(m.group(1)).replace("\\$", KEPT)
        bare = (m.group(3) or "").replace("\\$", KEPT)
        return re.sub(r"\\(.)", r"\1", TILDE + bare[2:] if bare.startswith("\\~") else bare)
    return [as_read(m) for m in CD.finditer(cmd)]


def _home(folder: str) -> str:
    """A folder as the shell reads a leading ~: the home folder, unless the ~ stood in quotes (TILDE)."""
    return folder.replace(TILDE, "~") if TILDE in folder else os.path.expanduser(folder)


def relative_protected(texts: list[str], cmd: str, cwd: str, posix: bool = True) -> bool:
    """Whether a command that writes names the owner's files by a path relative to the folder it runs in: the
    session's own folder, or one it changes to with cd. On 13 Dec 2026 "cp -n work/x.md routines/x.md", run in the
    data folder, put a schedule in place without the check asking: the rule above knows those files only by a path
    that names the data folder."""
    dirs = [d for d in [cwd] + _cd_folders(cmd, posix) if d]
    if not dirs:
        return False
    base = cwd or os.getcwd()
    places, at = [], base
    for d in dirs:
        forms = [_home(x) for x in (_filled(d, at) if posix else [d])]
        for extra in forms[1:]:         # a variable the command sets more than once: each folder it can mean
            places.append(extra if os.path.isabs(extra) or re.match(r"[A-Za-z]:", extra) else os.path.join(at, extra))
        d = forms[0]
        whole = os.path.isabs(d) or bool(re.match(r"[A-Za-z]:", d))
        # each change of folder starts from the one before it ("cd /srv/place && cd store" ends in /srv/place/store;
        # until 0.9.89 each was read from the folder the command started in). Read from the starting folder as well,
        # as before, for a cd in a part of the command that the one before it does not reach (a subshell, an "or").
        at = d if whole else os.path.normpath(os.path.join(at, d))
        places.append(at)
        if not whole:
            places.append(os.path.join(base, d))
    if posix:
        # a bare folder with a backslash in it, also as it is written, the way every shell was read until 0.9.89: so
        # that no command is read more kindly than before, whatever the shell makes of the backslash
        for d in _cd_folders(cmd, posix=False):
            if "\\" in d:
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
            "timeout": {"-s", "-k"}, "xargs": {"-I", "-n", "-P", "-d", "-L", "-s", "-a", "-E", "--arg-file", "--delimiter",
                                               "--max-args", "--max-procs", "--max-chars",
                                               "--process-slot-var"}}
SHELLS = {"bash": "-c", "sh": "-c", "zsh": "-c", "dash": "-c", "ksh": "-c", "ksh93": "-c", "mksh": "-c", "ash": "-c",
          "fish": "-c", "csh": "-c", "tcsh": "-c", "pwsh": "-command", "powershell": "-command", "cmd": "/c"}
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
# Programs on the list above whose words are a program of their own, which the program runs: awk 'BEGIN { print "x" >
# "file" }' writes that file, though the shell sees one quoted word. What stands in their quotes is read as it was
# until 0.9.89: a > there counts as a redirect, and a here-document handed to them is matched whole.
RUNS_ITS_WORDS = {"awk"}
# What a program on the lists above still does when given one of these (0.9.96; each was read as a read until then): it
# writes a file with no redirect (sort -o FILE, tree -o FILE, less -o FILE, git diff --output=FILE, awk -i inplace), or
# runs a command of its own (rg --pre CMD, ag --pager CMD, less "+!cmd", git grep -O CMD, git fetch --upload-pack=CMD or
# from an ext:: address, an awk program read from a file), or removes what it keeps (journalctl --vacuum-*). With one,
# the program is not one that only reads, and its command is judged like any other. Matched at the start of each word.
NOT_A_READ = {
    "sort": r"-[A-Za-z]*o|--output|--compress-program",
    "tree": r"-[A-Za-z]*o",
    "less": r"-[A-Za-z]*[oO]|--log-file|--LOG-FILE|\+.*!",
    "more": r"\+.*!",
    "rg": r"--pre(?!-glob)|--hostname-bin",
    "ag": r"--pager",
    "awk": r"-[iflopdDE]|--(?:include|file|load|pretty-print|profile|dump-variables|debug|exec)",
    "journalctl": r"--vacuum|--rotate|--flush|--relinquish|--smart-relinquish",
    "git": r"--output\b|--upload-pack|--exec\b|-O|--open-files-in-pager|--ext-diff|.*ext::",
}
# awk runs a command with system(...), through a pipe ("cmd" | getline, print | "cmd") or a co-process
AWK_RUNS = re.compile(r"\bsystem\s*\(|\||\bgetline\b")
# A variable set in front of a program can make it run another one (PAGER, GIT_EXTERNAL_DIFF, LESSOPEN, GIT_SSH_COMMAND,
# PATH, LD_PRELOAD ...). Only these are known to do no such thing; with any other, the program is not taken as a read
# and the value is judged as a command of its own.
HARMLESS_VAR = re.compile(r"LC_[A-Z]+|LANG|LANGUAGE|TZ|COLUMNS|LINES|TERM|NO_COLOR|CLICOLOR|CLICOLOR_FORCE|FORCE_COLOR"
                          r"|PYTHONIOENCODING|PYTHONUTF8|PYTHONUNBUFFERED|GIT_TERMINAL_PROMPT|NG_NEXT_SUTRADHAR_[A-Z0-9_]+")
ASSIGNED = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", re.S)
SETS_A_VARIABLE = {"export", "declare", "typeset", "readonly", "local", "set", "setx"}
ENV_SET = re.compile(r"\$env:(\w+)\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s;|&]+)", re.I)      # PowerShell's way to set one


def _only_reads(prog: str, args: list[str]) -> bool:
    """Whether a program on the read-only lists, with these words, does no more than read (see NOT_A_READ)."""
    pat = NOT_A_READ.get(prog)
    if pat and any(re.match(pat, a) for a in (args[1:] if prog == "git" else args)):
        return False
    if prog == "uniq":                  # its second file is the one it writes
        named, after = 0, False         # "-" is its input (standard input); after "--" every word is a file
        for a in args:
            if a == "--" and not after:
                after = True
            elif after or a == "-" or not a.startswith("-"):
                named += 1
        return named < 2
    if prog == "awk":
        return not AWK_RUNS.search(" ".join(a for a in args if not a.startswith("-")))
    if prog == "git" and args[:1] == ["remote"]:
        named = [a for a in args[1:] if not a.startswith("-")]
        return not named or named[0] in ("show", "get-url")
    if prog == "ip":
        # only a listing: "ip a", "ip -br addr show", "ip route get 1.1.1.1". Anything else changes the network, runs a
        # command in another namespace ("ip netns exec"), or reads its commands from a file ("ip -batch FILE").
        if any(a.startswith("-") and "batch".startswith(a.lstrip("-") or "?") for a in args):
            return False
        named = [a for a in args if not a.startswith("-")]
        return len(named) < 2 or named[1] in ("show", "list", "ls", "lst", "get", "help")
    return True


def _set_before(text: str) -> list[tuple[str, str]]:
    """(name, value) of each variable one command sets: for the program it runs ("PAGER=x git log", "env PAGER=x git
    log", "sudo -u a PAGER=x git log"), for what follows ("PAGER=x", "export PAGER=x", cmd's "set PAGER=x").
    Raises ValueError if the command cannot be read."""
    out, tok, wrapper = [], shlex.split(text, posix=True), ""
    while tok:
        t = tok[0]
        m = ASSIGNED.fullmatch(t)
        name = re.split(r"[\\/]", t)[-1].lower().removesuffix(".exe")
        if m and wrapper in ("set", "setx"):       # cmd: the value is the rest of the line, spaces and all
            out.append((m.group(1), " ".join([m.group(2)] + tok[1:])))
            break
        if m:
            out.append((m.group(1), m.group(2)))
        elif wrapper and t.startswith("-"):
            if t in WRAPPERS.get(wrapper, ()):        # an option of the wrapper that takes a value
                tok = tok[1:]
        elif wrapper == "timeout" and re.fullmatch(r"[\d.]+[smhd]?", t):
            pass
        elif name in WRAPPERS or name in SETS_A_VARIABLE:
            wrapper = name
        elif t not in ("then", "do", "else", "elif", "if", "while", "until", "!", "{", "("):
            break
        tok = tok[1:]
    return out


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


def _open_quote(text: str) -> str:
    """The quote that is still open where this text ends (' or "), or "". Read as `_split` reads quotes."""
    quote, i = "", 0
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\" and quote == '"':
                i += 1
            elif c == quote:
                quote = ""
        elif c in "'\"":
            quote = c
        elif c == "\\":
            i += 1
        i += 1
    return quote


def _heredocs(cmd: str, quoted: bool = True) -> tuple[str, list[tuple[str, str]]]:
    """(the command with here-document bodies taken out, [(the line that starts one, its body)]). `quoted`: a
    here-document inside quotes ends where the quote closes after its delimiter (False: as it was read before)."""
    lines, out, docs, i = cmd.split("\n"), [], [], 0
    while i < len(lines):
        ln = lines[i]
        out.append(ln)
        i += 1
        for _, delim in (HEREDOC.findall(ln) if "<<" in ln and "<<<" not in ln else []):
            # A here-document that stands inside the quotes of a command for a shell (`ssh host 'bash -s <<"EOF"`)
            # ends at its delimiter there too, and the quote may close right after it: `EOF'`. Until 18 Dec 2026 only
            # a delimiter alone on its line ended one; with `EOF'` the text ran on to the end of the command, the quote
            # it had swallowed left the command unreadable, and its text was matched whole. What stands after the
            # delimiter on that line is the command's again.
            # (a delimiter with a quote after it ends one only where that quote is open; outside it is a line of text)
            body, shut = [], None
            while i < len(lines) and lines[i].strip() != delim:
                after = lines[i].strip()[len(delim):] if lines[i].strip().startswith(delim) else ""
                if quoted and after[:1] in ("'", '"'):
                    shut = _open_quote("\n".join(out)) if shut is None else shut
                    if after[0] == shut:
                        break
                body.append(lines[i]); i += 1
            if i < len(lines) and lines[i].strip() != delim:
                lines[i] = lines[i].strip()[len(delim):]
            else:
                i += 1
            docs.append((ln, "\n".join(body)))
    return "\n".join(out), docs


def _shell_inside(args: list[str]) -> str:
    """The command line handed to a shell among these arguments (`... bash -c "x"`), or ""."""
    for k, a in enumerate(args):
        name = re.split(r"[\\/]", a)[-1].lower()
        if name in SHELLS:
            low = [x.lower() for x in args[k + 1:]]
            if SHELLS[name] == "-c":
                # sh and its kin take -c among other one-letter options (`bash -lc "x"`, `sh -ec "x"`): until 0.9.98
                # only a -c standing alone was seen, and the command after `bash -lc` was never read
                low = ["-c" if re.fullmatch(r"-[a-z]*c[a-z]*", x) else x for x in low]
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


SSH_TAKES = {"-i", "-p", "-o", "-l", "-J", "-F", "-L", "-R", "-D", "-b", "-c", "-E", "-m", "-S", "-W"}
# a redirection of this machine's shell as it stands among the words handed to ssh: the sign, and its target if joined
REDIRECTED_WORD = re.compile(r"\d*(?:<<<|<<-?|<>|<&|>>|>&|>\||&>>?|<|>)(.*)", re.S)
HERE_STRING = re.compile(r"<<<\s*(\"(?:\\.|[^\"\\])*\"|\$?'[^']*'|[^\s;&|<>()]+)")


# A program that starts a shell when it is given no command of its own: for another root, in another name space, on
# another machine, in a box. (the verb it does so under, if it needs one; how many of its words name where, before a
# command would begin; its options that take a value)
ENTERS = {
    "chroot": ("", 1, {"--userspec", "--groups"}),
    "nsenter": ("", 0, {"-t", "--target", "-S", "--setuid", "-G", "--setgid"}),
    "unshare": ("", 0, {"-S", "--setuid", "-G", "--setgid", "-R", "--root", "-w", "--wd", "--map-user", "--map-group",
                        "--map-users", "--map-groups", "--propagation", "--setgroups"}),
    "mosh": ("", 1, {"-p", "--port"}),
    "wsl": ("", 0, {"-d", "--distribution", "-u", "--user", "--cd", "--shell-type"}),
    "lxc": ("shell", 1, set()), "incus": ("shell", 1, set()),
    "lxc-attach": ("", 1, {"-n", "--name", "-a", "--arch", "-e", "--elevated-privileges", "-s", "--namespaces",
                           "-v", "--set-var", "-u", "--uid", "-g", "--gid", "-P", "--lxcpath", "-f", "--rcfile"}),
    "machinectl": ("shell", 1, {"-M", "--machine", "-H", "--host", "--uid", "-E", "--setenv"}),
    "adb": ("shell", 0, set()),
}
# ... and the programs that give a shell to another user: with a command (`-c`) they run it, with none they read
USERS = ("su", "runuser", "sg", "newgrp", "login")
# A word among another program's words that may be the program it starts (`docker exec -i box bash`, `kubectl exec -i
# pod -- su - app`, `sshpass -p x ssh host`, `flock /run/x.lock sh`). Not `login`: it is a verb of many programs
# (`docker login --password-stdin`), and what they are fed is a password.
STARTED = {"ssh", "sudo", "doas", "su", "runuser"}
# Programs whose words are never a program they start: they read, or write and copy files.
ONLY_TEXT = READONLY | {"tee", "scp", "rsync", "sftp"}


SUDO_TAKES = {"--user", "--group", "--host", "--prompt", "--chdir", "--chroot", "--role", "--type", "--other-user",
              "--close-from", "--command-timeout"}


def _sudo_alone(written: str) -> bool:
    """`sudo -i`, `sudo -s`, `sudo -iu postgres`, `doas -s`: sudo with options and no command, which starts a shell
    for the other user. Its options are read as sudo reads them: in a cluster the last letter may take a value."""
    try:
        tok = shlex.split(written)
    except ValueError:
        return False
    while tok and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", tok[0]):
        tok = tok[1:]
    if not tok or re.split(r"[\\/]", tok[0])[-1] not in ("sudo", "doas"):
        return False
    k = 1
    while k < len(tok):
        own = REDIRECTED_WORD.fullmatch(tok[k])
        if own:
            k += 1 if own.group(1) else 2
        elif tok[k] == "--" or not tok[k].startswith("-") or tok[k] == "-":
            return tok[k] == "--" and k + 1 >= len(tok)
        else:
            k += 2 if tok[k] in SUDO_TAKES or (not tok[k].startswith("--") and tok[k][-1] in "ughpCDRTUrt") else 1
    return True


def _line_takes(line: str, depth: int) -> bool:
    """Whether any command of this command line runs what it reads on its standard input (`cd /srv && bash -s`)."""
    try:
        return any(_takes_commands(*_simple(one), one, depth + 1) for pipe in _split(line) for one in pipe)
    except ValueError:
        return True                                             # what cannot be read is not read more kindly


def _takes_commands(prog: str, args: list[str], written: str = "", depth: int = 0) -> bool:
    """Whether what this program reads on its standard input is run as commands. `written`: the one command as it
    stands, for the case that nothing is left of it but `sudo` and its options. A shell that was given no command of
    its own, or a command that has such a program in it (`sh -c 'cd /srv && bash -s'`); `ssh` whose command on the
    other machine is none at all (a login shell reads the input) or has such a program anywhere in it, behind whatever
    stands before it (`sudo bash -s`, `cd /srv && bash -s`, `sudo -i`, `su - postgres`, `docker exec -i box bash`);
    and every other way into a shell: for another user (`sudo -i`, `su - postgres`), in another root or name space
    (`chroot /mnt`, `nsenter -t 1 -m`), in a box (`docker exec -i box bash`, `kubectl exec -i pod -- sh`, `lxc exec
    box -- bash`), on another machine behind a helper (`sshpass -p x ssh host`, `mosh host`), at a later time (`at`).
    Until 18 Dec 2026 this was asked in one place only, of the last program of a pipeline, and for ssh only where the
    first word there was a shell; a here-document was not asked it at all. Then it was asked of a shell and of ssh
    alone, and text typed for any other way in was matched as one block: a delete after its first line ran unasked."""
    if depth > 6 or (written and _sudo_alone(written)):
        return True
    if prog and REDIRECTED_WORD.fullmatch(prog):                # nothing is left of the command but a redirection
        prog = ""
    if prog in SHELLS:
        inner = _shell_inside([prog, *args])
        # given its command, a shell reads none from its input, but a program of that command may. (What PowerShell
        # or cmd is handed is not read: their quotes mean other things.)
        return _line_takes(inner, depth) if inner and SHELLS[prog] == "-c" else not inner
    if not prog:                                                # sudo with nothing after it that `_simple` keeps
        return bool(re.match(r"\s*(?:sudo|doas)\b", written))
    if prog in ONLY_TEXT:
        return False
    # The words handed to the program still hold this shell's own redirections (`< x.sh`, `<<< 'text'`, `2>/dev/null`,
    # the `<<EOF` that opens a here-document): each is taken out with the word it names.
    kept, k = [], 0
    while k < len(args):
        own = REDIRECTED_WORD.fullmatch(args[k])
        k += 1 if not own or own.group(1) else 2
        kept += [] if own else [args[k - 1]]
    if prog == "ssh":
        # What is left after the options and the host is the command for the other machine, read with regard to its
        # own quotes.
        there = _after_target(kept, SSH_TAKES)
        if not there.strip():
            return True
        try:
            for pipe in _split(there):
                for one in pipe:
                    name, rest = _simple(one)
                    if name in ("su", "login") or _takes_commands(name, rest, one, depth + 1):
                        return True                             # (su there, with a command or without, as before)
        except ValueError:
            return True                                         # what cannot be read is not read more kindly
        return False
    if prog in ("sudo", "doas"):                                # as a word of another program: `lxc exec box -- sudo -i`
        again = " ".join(shlex.quote(a) for a in [prog, *kept])
        return _takes_commands(*_simple(again), again, depth + 1)
    if prog in USERS:
        for k, a in enumerate(kept):                            # su - postgres -c 'psql app': that command is run
            if a.startswith("--command=") or a.startswith("--session-command="):
                return _line_takes(a.split("=", 1)[1], depth)
            if re.fullmatch(r"-[A-Za-z]*c|--command|--session-command", a) and k + 1 < len(kept):
                return _line_takes(kept[k + 1], depth)
        if prog == "runuser" and any(a in ("-u", "--user") or a.startswith("--user=") for a in kept):
            pass                                                # runuser -u postgres -- psql app: the command follows
        elif prog == "sg" and len([a for a in kept if not a.startswith("-")]) > 1:
            return _line_takes(" ".join([a for a in kept if not a.startswith("-")][1:]), depth)
        else:
            return True
    if prog in ("at", "batch"):
        return True                                             # what they read is run by a shell, later
    # the program this one starts, if a word of it is a shell or another way in
    for k, a in enumerate(kept):
        name = re.split(r"[\\/]", a)[-1].lower().removesuffix(".exe")
        if (name in SHELLS or name in STARTED) and _takes_commands(name, kept[k + 1:], "", depth + 1):
            return True
    if prog in ENTERS:                                          # given no command, it starts a shell
        verb, places, takes = ENTERS[prog]
        if verb and verb not in kept:
            return False
        rest = kept[kept.index(verb) + 1:] if verb else kept
        if "--" in rest:
            return not rest[rest.index("--") + 1:]
        words, k = 0, 0
        while k < len(rest):
            if rest[k].startswith("-") and len(rest[k]) > 1:
                k += 2 if rest[k] in takes else 1
            else:
                words, k = words + 1, k + 1
        return words <= places
    return False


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


REDIRECT = r"(?<![0-9&])>(?!&|\s*/dev/null|\s*\$null)|[0-9]>(?!&|\s*/dev/null|\s*\$null)|<\("


def _acts(raw: str) -> str:
    """What of a POSIX shell command the shell itself acts on. Text in single quotes is taken out whole; of text in
    double quotes only the start of a command substitution is kept ($( or a backtick), which runs there too; a
    character after a backslash goes with it. A > inside quotes redirects nothing, and a word there is no command
    (0.9.89: a note whose quoted words held "->" and the name of a script was asked about as if it ran the script).
    A quote left open, or $'...': the text as it is, so nothing is read more kindly than before."""
    if "$'" in raw:
        return raw
    out, quote, i, n = [], "", 0, len(raw)
    while i < n:
        c = raw[i]
        if quote == "'":
            if c == "'":
                quote = ""
        elif c == "\\" and i + 1 < n:
            i += 1
        elif quote == '"':
            if c == '"':
                quote = ""
            elif c == "`":
                out.append("`")
            elif raw[i:i + 2] == "$(":
                out.append("$("); i += 1
        elif c in "'\"":
            quote = c
        else:
            out.append(c)
        i += 1
    return raw if quote else "".join(out)


def _closing(raw: str, i: int) -> int:
    """Where the bracket opened just before position i closes (quotes and inner brackets passed over), else the end."""
    depth, quote, n = 1, "", len(raw)
    while i < n:
        c = raw[i]
        if quote:
            if c == "\\" and quote == '"' and i + 1 < n:
                i += 1
            elif c == quote:
                quote = ""
        elif c == "\\" and i + 1 < n:
            i += 1
        elif c in "'\"":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n


def _substitutions(raw: str, posix: bool = True, quotes: bool | None = None) -> list[str]:
    """The commands a shell runs to fill in a command: what stands in $( ), <( ) and >( ) and, in a POSIX shell, between
    backticks; in a POSIX shell nothing that stands in single quotes. Each is read as commands of its own (0.9.89):
    until then a command there was judged only where it stood at the very start of the brackets, so one between
    backticks, or on a second line inside $( ), ran without being asked about."""
    out, quote, i, n = [], "", 0, len(raw)
    # $'...' keeps a quote after a backslash, which the reading below does not follow: with one in the command no
    # quote is read, and everything that could be a substitution is taken as one (0.9.96: a backtick after
    # $'a\'b' was read as standing in quotes, and what it ran was not asked about)
    quotes = (posix and "$'" not in raw) if quotes is None else quotes
    while i < n:
        c = raw[i]
        if quotes and quote == "'":
            if c == "'":
                quote = ""
        elif quotes and c == "\\" and i + 1 < n:
            i += 1
        elif quotes and c == "'" and not quote:
            quote = "'"
        elif quotes and c == '"':
            quote = "" if quote else '"'
        elif raw[i:i + 2] == "$(" or (raw[i:i + 2] in ("<(", ">(") and not quote):
            # in double quotes only $( ) and backticks run; "<(...)" there is text (0.9.96: one card too many until then)
            j = _closing(raw, i + 2)
            out.append(raw[i + 2:j])
            i = j
        elif posix and c == "`":
            j = raw.find("`", i + 1)
            j = n if j < 0 else j
            out.append(raw[i + 1:j])
            i = j
        i += 1
    return [s for s in out if s.strip()]


# A script file a command runs or sends is opened and its lines are judged like the command's own (0.9.98). Until then
# only the call was read: `ssh host 'bash -s' < cleanup.sh` showed the check "ssh ... bash -s" and nothing of the
# delete inside the file, and the delete ran unasked.
SCRIPT_MAX = 262144                     # bytes of a script that are read; what stands after them is not judged
SCRIPT_SHELLS = ("bash", "sh", "zsh", "dash", "ksh")
SCRIPT_NAME = re.compile(r"\.(?:sh|bash|zsh|ksh)$", re.I)
SHEBANG = re.compile(r"#!\s*\S*?(?:env\s+)?(?:\S*/)?(?:bash|sh|zsh|dash|ksh)\b")
STDIN_FILE = re.compile(r"(?<![<0-9&])<\s*(?![<(&])(\"[^\"]+\"|'[^']+'|[^\s;&|<>()]+)")
COPIES = re.compile(r"(?<![\w.-])(?:scp|rsync|sftp)(?:\.exe)?(?![\w-])")
NAMED = re.compile(r"\"([^\"\n]*)\"|'([^'\n]*)'|([^\s;&|<>()'\"`]+)")
_CWD = contextvars.ContextVar("gate_cwd", default=())            # the folders a relative script name is tried in
_SENT = contextvars.ContextVar("gate_sent", default=())         # the local files a command that copies to another machine names
_READ = contextvars.ContextVar("gate_read", default=None)       # (the word as written, the text) of each script read
_RAN = contextvars.ContextVar("gate_ran", default=None)         # each script file a shell in the command is given
_INNER = contextvars.ContextVar("gate_inner", default=None)     # words from inside a quoted string of several words
_OPEN = contextvars.ContextVar("gate_open", default=True)       # False: no script file is opened (the command alone is read)
_FED = contextvars.ContextVar("gate_fed", default=None)         # here-document text that is read as commands


def _sent_files(cmd: str) -> list[str]:
    """The words of a command that can name a local file, when the command copies files to another machine: `scp`,
    `rsync` or `sftp` stands in it anywhere. `scp x.sh host:/tmp/run.sh && ssh host 'bash /tmp/run.sh'` runs x.sh
    there, and its text is here to be read. The copy's own words are not taken apart: four passes of review of
    0.9.98 each found a spelling that hid the file from a reading of them. Every word of the whole command is kept
    instead: as the shell would split it (a name with a space in it stays whole), a quoted string whole and in its
    pieces, and what stands after `NAME=`. Not kept: an option, and a place on another machine (`host:/path`)."""
    if not COPIES.search(cmd):
        return []
    out: list[str] = []

    alone: set = set()          # words that stand in the command on their own

    def add(w: str) -> None:
        w = w.strip().strip("'\"").rstrip(";")
        m = re.match(r"[A-Za-z_][A-Za-z0-9_]*=(.+)", w, re.S)
        if m:
            w = m.group(1).strip("'\"")
        if not w or len(w) > 400 or "\n" in w or w.startswith("-"):
            return
        only = _VALUES.get()
        if only is not None:
            # a word that is only ever the value given to a variable names a place, and is not thereby copied
            if not m:
                alone.add(w)
                only.discard(w)
            elif w not in alone:
                only.add(w)
        if ":" in w and not re.match(r"[A-Za-z]:[\\/]", w):          # host:/path, user@host:path, an address
            return
        cut: list = []
        forms = _braces(w, cut=cut)                             # {a,b}.sh is two names to the shell
        guessed = _GUESSED.get()
        if guessed is not None:
            guessed.discard(w)                                  # a pattern the command itself writes is no guess
            # The "any name" pattern that stands last is the check's own guess. When every name of the braces was
            # written out above, the shell copies those names and no others: files the pattern finds beyond them are
            # read while there is room, and are not counted as copied and unread.
            if not cut and len(forms) > 1 and forms[-1] != w and forms[-1] not in out:
                guessed.add(forms[-1])
        for form in forms:
            if form not in out:
                out.append(form)
    inner = _INNER.get()
    for quoted, single, bare in NAMED.findall(cmd):
        if bare:
            add(bare)
        else:
            add(quoted or single)
            pieces = (quoted or single).split()
            for piece in pieces:
                add(piece)
                # A word inside a quoted string of several words is most often part of the command for the other
                # machine ('ls -la /tmp'): it may name a file here (`sftp host <<< 'put x.sh /tmp/x.sh'`), but it is
                # not read as a folder or a pattern of this machine. Read so, a harmless `ls /tmp` there had this
                # machine's own /tmp searched for scripts.
                if len(pieces) > 1 and inner is not None:
                    inner.add(piece.strip().strip("'\"").rstrip(";"))
    try:
        for word in shlex.split(cmd, posix=True):
            add(word)
    except ValueError:
        pass
    return out


def _named_vars(text: str) -> list[str]:
    """The variables of the command's own that a piece names, and those their values name in turn."""
    table = _VARS.get() or {}
    found, todo = [], [m.group(1) or m.group(2) for m in VAR.finditer(text)]
    while todo:
        n = todo.pop()
        if n in table and n not in found:
            found.append(n)
            todo += [m.group(1) or m.group(2) for v in table[n] for m in VAR.finditer(v)]
    return found


def _written_out(text: str) -> list[str]:
    """A whole piece of a command with the variables the command sets written out, in as many copies as the
    most-set variable has values: the first copy holds each variable's first value, the second each one's second, a
    variable with fewer going round again. Every value of every variable so stands in one of the copies, in its
    place. Which value stands with which is not followed, so a rule that needs two things side by side that come from
    two variables cannot rely on the copies: the owner's own files are read word by word in every combination
    (_filled). A rule whose halves may stand anywhere is matched over all copies together. Quotes are
    not followed: this is used only where reading too much asks a question, never where it lets something pass."""
    table = _VARS.get() or {}
    named = _named_vars(text) if table and "$" in text else []
    out = []
    for k in range(max((len(table[n]) for n in named), default=0)):
        def value(m: re.Match, k: int = k) -> str:
            had = table.get(m.group(1) or m.group(2))
            return had[k % len(had)] if had else m.group(0)
        t = text
        for _ in range(8):
            new = VAR.sub(value, t)
            if new == t:
                break
            t = new
        else:
            _unseen("names a variable through more variables than are written out")
        t = t.replace(KEPT, "$")
        if t != text and t not in out:
            out.append(t)
    return out


def _braces(word: str, most: int = 256, cut: list | None = None) -> list[str]:
    """A word as the shell writes it out when it holds braces: `{a,b}.sh` is a.sh and b.sh, and `{1..9..2}.sh` is
    1.sh, 3.sh ... 9.sh. A step is counted as bash counts it (1.0.3; before, the step was dropped and every number
    written out, so a long stepped range ran out of names before the file that runs). The word itself comes first
    (a file may be named with braces in it). `cut` is given a True when not every name could be written out (a range
    longer than `most`, or more names in all than four times that)."""
    out, todo = [word], [word]
    while todo and len(out) < most * 4:
        one = todo.pop(0)
        m = re.search(r"\{([^{}]*,[^{}]*)\}", one)
        rng = re.search(r"\{(-?\d+|[A-Za-z])\.\.(-?\d+|[A-Za-z])(?:\.\.(-?\d+))?\}", one)
        if rng and (not m or rng.start() < m.start()):          # {1..3}, {01..03}, {a..c}, {1..9..2}: each name of the range
            lo, hi = rng.group(1), rng.group(2)
            step = abs(int(rng.group(3) or 1)) or 1             # bash does not use the sign of a step, and counts 0 as 1
            if lo.lstrip("-").isdigit() and hi.lstrip("-").isdigit():
                width = max(len(lo), len(hi)) if (lo.lstrip("-").startswith("0") and len(lo.lstrip("-")) > 1) or (hi.lstrip("-").startswith("0") and len(hi.lstrip("-")) > 1) else 0
                a, b = int(lo), int(hi)
                count = range(a, b + 1, step) if a <= b else range(a, b - 1, -step)
                parts = [str(n).zfill(width) for n in count[:most]]
                if len(count) > most and cut is not None:
                    cut.append(True)
            elif not lo.isdigit() and not hi.isdigit() and len(lo) == 1 and len(hi) == 1:
                a, b = ord(lo), ord(hi)
                parts = [chr(n) for n in (range(a, b + 1, step) if a <= b else range(a, b - 1, -step))]
            else:
                parts = []
            for part in parts:
                made = one[:rng.start()] + part + one[rng.end():]
                if made not in out and len(out) < most * 4:
                    out.append(made)
                    todo.append(made)
            continue
        if not m:
            continue
        for part in m.group(1).split(","):
            made = one[:m.start()] + part + one[m.end():]
            if made not in out:
                out.append(made)
                todo.append(made)
    if todo and cut is not None:
        cut.append(True)
    if re.search(r"\{[^{}]*(?:,|\.\.)[^{}]*\}", word):
        # ... and last, the word with each pair of braces as "any name": the files a long range can make are found
        # as a pattern, however many the shell would write out. Last, so that the names written out above are read
        # first: put first, a folder full of other files that fit the pattern used up the files read, and a name
        # the shell does write out was never reached (the eighth pass).
        out.append(re.sub(r"\{[^{}]*(?:,|\.\.)[^{}]*\}", "*", word))
    return out


# A variable the command itself sets to a plain value (`DIR=sub; cd "$DIR"`, `export OUT=/srv/x`): the value as written.
SETS = re.compile(r"(?:^|[;&|({\n]\s*|(?<![\w.-])(?:export|declare|typeset|local|readonly)\s+(?:-\w+\s+)*)"
                  r"([A-Za-z_][A-Za-z0-9_]*)=(?:\"([^\"`\n]*)\"|'([^'\n]*)'|([^\s;&|()<>'\"`]*))")
VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")
_VARS = contextvars.ContextVar("gate_vars", default=None)       # NAME -> the values the command sets it to
_UNREAD = contextvars.ContextVar("gate_unread", default=0)      # files a copying command names that were not read
_GUESSED = contextvars.ContextVar("gate_guessed", default=None)  # patterns made from braces that were written out in full
_VALUES = contextvars.ContextVar("gate_values", default=None)    # words that stand in a command only as the value of a variable
TILDE = "\x04"           # stands for a ~ that the shell leaves alone (in quotes)
_UNSEEN = contextvars.ContextVar("gate_unseen", default=None)    # why something a command names was not read to the end
VALUES_MOST = 64         # values of one variable that are kept
FORMS_MOST = 2048        # combinations of its variables' values that one word is tried in
KEPT = "\x03"            # stands for a $ that the shell leaves alone (in single quotes) while variables are written out


def _unseen(why: str) -> None:
    """Something a command names could not be read to the end: kept, and the command is asked about for it."""
    notes = _UNSEEN.get()
    if notes is not None and why not in notes:
        notes.append(why)


def _set_in(cmd: str) -> dict:
    """The variables a command sets to a value that can be read from the command: {NAME: [values]}, every value in
    the order set (the shell uses the last; which one stands at which place is not followed, so all are kept). Not
    read: a value the shell works out (`X=$(...)`), one set by `read`, a loop or another program, `${X:-other}`, a
    value added to with `+=`. Of a variable set more than VALUES_MOST times the first and the last values are kept,
    and the command is asked about."""
    out: dict = {}
    for m in SETS.finditer(_heredocs(cmd)[0]):
        name, double, single, bare = m.groups()
        value = single.replace("$", KEPT) if single is not None else double if double is not None else bare or ""
        if "$(" in value:
            continue
        # a variable that names itself in its new value (PATH=$PATH:/x) means the value it had: that one is set
        # elsewhere, and is left as written
        value = re.sub(r"\$\{?" + name + r"\}?(?![A-Za-z0-9_])", lambda m: m.group(0).replace("$", KEPT), value)
        seen = out.setdefault(name, [])
        if value in seen:
            seen.remove(value)          # given again: it is now the latest, and the latest are the ones kept
        seen.append(value)
    for name, seen in out.items():
        if len(seen) > VALUES_MOST:
            out[name] = seen[:VALUES_MOST // 2] + seen[-(VALUES_MOST // 2):]
            _unseen(f"sets {name} more than {VALUES_MOST} times, and not every value is read")
    return out


def _filled(word: str, here: str = "") -> list[str]:
    """A word with the variables written out that the command itself sets, and $PWD as the folder it stands in
    (`here`): every combination of their values. 1.0.3: `DIR=sub; cd "$DIR"` was looked for as a folder named $DIR,
    and the letters $PWD were replaced inside a longer name, so $PWD_DIR became <folder>_DIR. A variable the command
    does not set stays as written. More than FORMS_MOST combinations are not tried, and the command is asked about."""
    table = _VARS.get() or {}
    forms = [word]
    for _ in range(12):
        nxt, changed = [], False
        for f in forms:
            m = next((m for m in VAR.finditer(f)
                      if (m.group(1) or m.group(2)) in table or ((m.group(1) or m.group(2)) == "PWD" and here)), None)
            if not m:
                nxt.append(f)
                continue
            values = table.get(m.group(1) or m.group(2)) or [here]
            nxt += [f[:m.start()] + v + f[m.end():] for v in values]
            changed = True
        forms = list(dict.fromkeys(nxt))
        if len(forms) > FORMS_MOST:
            forms = forms[:FORMS_MOST]
            _unseen("names a path through more values of its variables than are tried")
        if not changed:
            break
    else:
        _unseen("names a path through more variables than are written out")
    return [f.replace(KEPT, "$") for f in forms]


def _local_paths(word: str) -> list[str]:
    """Where on this machine a word of a command may lie: as written, as the Bash tool on Windows writes a drive or
    its temporary folder, and under each folder the command runs in or moves to."""
    bases = [b for b in _CWD.get() if b]
    # $PWD is the folder the command stands in when the word is read: the folder of the run, or one it moved to
    # ... and a variable the command sets is written out (1.0.3). The word as written is tried too: it reaches this
    # place with its quotes taken off, and in single quotes or after a backslash the shell leaves the name as it is.
    # (a \$ inside double quotes arrives with its backslash: the name the shell reads has none)
    forms = list(dict.fromkeys([word, word.replace("\\$", "$"), *(x for b in (bases or [""]) for x in _filled(word, b))]))
    tries: list[str] = []
    # Each form with the variables of this process written out, as before, and exactly as it stands: in single quotes
    # the shell fills nothing in, so `bash '$PWD/x.sh'` is the file in a folder named $PWD (1.0.3; written out only,
    # that file was never opened).
    # (and with no ~ filled in either: `bash '~/x.sh'` is the file in a folder named ~)
    for first in dict.fromkeys(x for form in forms for x in (os.path.expanduser(os.path.expandvars(form)), os.path.expanduser(form), form)):
        tries.append(first)
        if os.name == "nt":                                     # the Bash tool on Windows writes /c/Users/... and /tmp/...
            m = re.match(r"/([A-Za-z])/(.*)", first)
            if m:
                tries.append(f"{m.group(1)}:/{m.group(2)}")
            elif first.startswith("/tmp/"):
                tries.append(os.path.join(tempfile.gettempdir(), first[5:]))
        if not os.path.isabs(first) and not re.match(r"[A-Za-z]:[\\/]", first):
            tries += [os.path.join(base, first) for base in bases]
    return list(dict.fromkeys(tries))


def _read_script(path: str, named: str) -> str:
    """The text of one file, or "": the first SCRIPT_MAX bytes; a file with a zero byte in them is not a script."""
    try:
        if not os.path.isfile(path):
            return ""
        with open(path, "rb") as f:
            data = f.read(SCRIPT_MAX)
    except OSError:
        return ""
    if b"\0" in data:
        return ""
    text = data.decode("utf-8", "replace").replace("\r\n", "\n")
    seen = _READ.get()
    if seen is not None and (named, text) not in seen:
        seen.append((named, text))
    return text


def _script_text(word: str) -> str:
    """The text of the script file a command names, or "" when it cannot be read on this machine (it is on another
    machine, or does not exist yet): then nothing is known of it, as before 0.9.98, and docs/GATE.md says so."""
    word = word.strip().strip("'\"")
    if not _OPEN.get() or not word or word.startswith("-") or "\n" in word:
        return ""
    # Every file the word can name is read, not the first that exists: after `cd a && cd b`, `bash x.sh` runs b's
    # file, and which folder the command stands in when it reaches the word is not followed here.
    found, seen = [], set()
    for path in _local_paths(word):
        key = os.path.normcase(os.path.abspath(path))
        if key not in seen:
            seen.add(key)
            text = _read_script(path, word)
            if text:
                found.append(text)
    return "\n".join(dict.fromkeys(found))


SENT_FILES_MOST = 200                   # local files read for one command that copies to another machine


def _sent_texts(ran: list[str], cmd: str = "") -> list[str]:
    """The text of each local file a copying command names, read once for the whole command. A word may be a file, a
    pattern the shell fills in (`*.sh`) or a folder; of a folder copied whole, the files in it (three levels down)
    that carry the name of a script the command runs are read. They are read once, here, and not for each script
    looked up: read for each, one command took a minute to judge and the check gave up on harmless work.
    Read first: the files named outright, then the files a pattern finds whose name the command also writes (the
    script it runs there), then the rest. At most SENT_FILES_MOST are read; how many were left is kept (_UNREAD),
    and a command that leaves any is asked about (1.0.3: before, they were passed over in silence)."""
    wanted = {re.split(r"[\\/]", w.rstrip("\\/"))[-1] for w in ran} - {""}
    # ... and the last part of every word of the command: what is run there may be named by a path on that machine,
    # by a bare name, or as a word handed to another program
    for quoted, single, bare in NAMED.findall(cmd):
        for w in ([bare] if bare else (quoted or single).split()):
            name = re.split(r"[\\/:]", w.strip("'\"").rstrip("\\/;"))[-1]
            if name and not name.startswith("-") and len(name) < 200:
                wanted.add(name)
    files: list[tuple[str, str]] = []
    over = 0                            # files a pattern fits beyond the most that are listed for it

    guessed = _GUESSED.get() or ()

    sampled: set = set()                # files found by looking through a folder that is only a variable's value
    within: set = set()                 # files found by looking through any folder

    def some(pattern: str, most: int, word: str = "", inside: bool = False) -> list[str]:
        """The files a pattern finds, `most` at most. What it finds beyond that is counted as copied and not read,
        unless the pattern is the check's own guess, or looks through a folder that stands in the command only as
        the value of a variable (`N=/work/big; scp "$N/a.py" host:`): such a folder is named, not copied. Counted, an
        ordinary copy of three files out of a large folder was asked about (found on a session's real commands). A
        folder that stands in the command as a word of its own (`scp -r pack host:`) is counted."""
        nonlocal over
        got = sorted(glob.glob(pattern))
        if inside:
            within.update(got[:most])
        if inside and word in (_VALUES.get() or ()):
            sampled.update(got[:most])
        elif word not in guessed:
            over += max(0, len(got) - most)
        return got[:most]
    for word in _SENT.get():
        for path in _local_paths(word):
            try:
                # the path as written first: a folder may be named "Client [old]", which a pattern reads as a set
                loose = word not in (_INNER.get() or ())        # not a word of a command quoted for the other machine
                found = [path] + (some(path, 500, word) if loose and any(ch in path for ch in "*?[") else [])
                for one in found:
                    if os.path.isfile(one):
                        files.append((one, word))
                    elif loose and os.path.isdir(one) and len([x for x in re.split(r"[\\/]", os.path.abspath(one)) if x and not x.endswith(":")]) > 1:
                        # (not a folder at the top of the disk: /tmp, /opt, /etc named in a command are places on
                        # the other machine far more often than a folder being copied)
                        # its shell scripts, whatever the command calls them (`for f in dir/*.sh; do bash "$f"`,
                        # `run-parts dir` name none of them), and then the files that carry a word of the command
                        for deep in ("", "*", os.path.join("*", "*")):
                            for suffix in ("*.sh", "*.bash", "*.zsh", "*.ksh"):
                                files += [(f, word) for f in some(os.path.join(glob.escape(one), deep, suffix), 200, word, True)]
                        for name in sorted(wanted):
                            for deep in ("", "*", os.path.join("*", "*")):
                                files += [(f, word) for f in some(os.path.join(glob.escape(one), deep, glob.escape(name)), 500, word, True)]
            except (OSError, ValueError):
                continue
    out, seen, left = [], set(), 0

    def rank(i: int) -> tuple:
        path, word = files[i]
        if not any(ch in word for ch in "*?") and path not in within:
            return (0, i)               # a file named outright
        if re.split(r"[\\/]", path)[-1] in wanted:
            return (1, i)               # found by a pattern or in a folder, under a name the command writes
        return (3 if word in guessed else 2, i)
    for path, word in (files[i] for i in sorted(range(len(files)), key=rank)):
        key = os.path.normcase(os.path.realpath(path))
        if key in seen:
            continue
        seen.add(key)
        if len(seen) > SENT_FILES_MOST:
            left += word not in guessed and path not in sampled
            continue
        text = _read_script(path, word)
        if text:
            out.append(text)
    _UNREAD.set(left + over)
    return out


def _script_word(prog: str, args: list[str], written: str) -> str:
    """The script file this one command runs with a POSIX shell, or "": `bash x.sh`, `sh -e x.sh arg`, `source x.sh`,
    `. x.sh`, and a file run by its path whose name or first line says it is a shell script (`./x.sh`)."""
    if prog in SCRIPT_SHELLS:
        k = 0
        while k < len(args):
            a = args[k]
            if re.match(r"\d*[<>]", a):                         # a redirection is not the script
                k += 1 if len(a.lstrip("0123456789<>&")) else 2
                continue
            if a == "--":
                return args[k + 1] if k + 1 < len(args) else ""
            if re.fullmatch(r"-[A-Za-z]*[csn][A-Za-z]*", a):    # -c: its command is read elsewhere; -s: from standard
                return ""                                       # input; -n: the script is only checked, not run
            if a.startswith(("-", "+")):
                k += 2 if a in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file") else 1
                continue
            return a
        return ""
    if prog in ("source", "."):
        return next((a for a in args if not re.match(r"\d*[<>]", a)), "")
    first = _by_path(prog, written)
    if first and (SCRIPT_NAME.search(first) or SHEBANG.match(_script_text(first)[:200])):
        return first
    return ""


REMOTE = re.compile(r"(?<![\w.-])(?:ssh|mosh|sshpass|plink|pdsh|ansible|dsh)(?:\.exe)?(?![\w-])")
QUIET = "\x02"           # marks a piece that is file content and no command: only the names of protected files are looked for in it
ACROSS = ("production.dns",)    # types whose two halves (the service's address, the verb) may stand in different pieces
PYTHON = re.compile(r"python(\d+(\.\d+)*)?|py")
# What a Python script that only edits files is made of (1.0.3). Anything else in it, and it is read as before.
EDIT_MODULES = {"pathlib", "re", "json", "textwrap", "io", "sys"}
EDIT_CALLS = {"Path", "PurePath", "print", "len", "str", "repr", "int", "float", "bool", "list", "dict", "set", "tuple",
              "sorted", "reversed", "enumerate", "range", "zip", "min", "max", "sum", "any", "all", "abs", "isinstance",
              "open", "map", "filter", "iter", "next", "chr", "ord", "hex", "round", "bytes", "frozenset", "hash",
              "exit", "quit", "SystemExit", "ValueError", "RuntimeError", "AssertionError", "KeyError", "IndexError",
              "TypeError", "FileNotFoundError", "OSError", "Exception"}
EDIT_ATTRS = {
    # text
    "replace", "index", "rindex", "find", "rfind", "split", "rsplit", "splitlines", "join", "strip", "lstrip", "rstrip",
    "startswith", "endswith", "format", "count", "lower", "upper", "title", "partition", "rpartition", "encode",
    "decode", "removeprefix", "removesuffix", "expandtabs", "ljust", "rjust", "zfill", "center", "casefold",
    "capitalize", "isdigit", "isalpha", "isalnum", "isspace", "islower", "isupper",
    # lists, dictionaries, sets
    "append", "extend", "insert", "pop", "sort", "reverse", "copy", "items", "keys", "values", "get", "setdefault",
    "update", "add", "discard", "clear",
    # a path, and a file opened for reading or writing
    "read_text", "write_text", "read_bytes", "write_bytes", "exists", "is_file", "is_dir", "mkdir", "touch", "open",
    "resolve", "expanduser", "absolute", "with_suffix", "with_name", "with_stem", "relative_to", "joinpath",
    "as_posix", "glob", "rglob", "iterdir", "parent", "parents", "name", "stem", "suffix", "suffixes", "parts", "cwd",
    "home", "Path", "PurePath", "read", "write", "readline", "readlines", "writelines", "close", "seek", "tell",
    "truncate", "flush",
    # re, json, textwrap, sys, io
    "sub", "subn", "search", "match", "fullmatch", "findall", "finditer", "compile", "escape", "group", "groups",
    "groupdict", "start", "end", "span", "string", "pattern", "lastindex", "S", "M", "I", "X", "DOTALL", "MULTILINE",
    "IGNORECASE", "VERBOSE", "ASCII", "loads", "dumps", "load", "dump", "JSONDecodeError", "dedent", "indent", "fill",
    "wrap", "shorten", "exit", "argv", "stdout", "stderr", "stdin", "StringIO", "getvalue"}
BUILT_IN = set(dir(builtins))   # eval, exec, getattr and the rest: a script that names one outside EDIT_CALLS is no edit
EDIT_NODES = (ast.Module, ast.Expr, ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Name, ast.Constant, ast.JoinedStr,
              ast.FormattedValue, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.If, ast.For,
              ast.While, ast.Break, ast.Continue, ast.Pass, ast.Tuple, ast.List, ast.Dict, ast.Set, ast.Subscript,
              ast.Slice, ast.Attribute, ast.Call, ast.keyword, ast.Starred, ast.ListComp, ast.SetComp, ast.DictComp,
              ast.GeneratorExp, ast.comprehension, ast.With, ast.withitem, ast.FunctionDef, ast.arguments, ast.arg,
              ast.Return, ast.Lambda, ast.Import, ast.ImportFrom, ast.alias, ast.Assert, ast.Raise, ast.Try,
              ast.ExceptHandler, ast.NamedExpr, ast.expr_context, ast.operator, ast.unaryop, ast.boolop, ast.cmpop)


def _not_an_edit(body: str) -> str:
    """"" when a Python script can do nothing but read and write files and work on text; else what in it could do more.
    Agents change files with such scripts (`python3 - <<'PY' ... p.write_text(s.replace(a, b)) ... PY`), and the text
    they write is file content: a line of source that calls `sendMail`, a sentence that says "git push". Matched as
    commands, as every text fed to an interpreter was until 1.0.3, that content put cards before the owner for acts
    nobody was doing. The rule is closed, not a list of what is harmful: the script may name only what it makes itself
    and the words below; every attribute it touches is one of the words below; it imports only pathlib, re, json,
    textwrap, io and sys; and it holds no class, no decorator and no name with two underscores. A name Python itself
    provides (`eval`, `exec`, `getattr`) is refused wherever it stands, also as a name the script gives to something of
    its own: which of the two a later line means is not followed here. Nothing reachable from what is left can start
    a program or delete a file, so a call, however it is written, calls one of them. What it can do: read any file;
    write or overwrite any file, as `cat > file` can; and move or copy one file over another, as `mv` and `cp` can
    (`replace` and `copy` are the text's and the list's words, and a path's too: which object carries them is not
    followed, so both are allowed and the document says so). None of those is an act the check asks about in a shell
    command either. A script with anything else (`import os`, `subprocess`, `.unlink()`, `getattr`) is not such a
    script and is matched whole."""
    if len(body) > 400000:
        return "too long"
    try:
        tree = ast.parse(body)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return "not read as Python"
    nodes = list(ast.walk(tree))
    made = set()
    for n in nodes:                                 # the names the script makes for itself
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            made.add(n.id)
        elif isinstance(n, ast.arg):
            made.add(n.arg)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            made.add(n.name)
        elif isinstance(n, ast.FunctionDef):
            made.add(n.name)
        elif isinstance(n, ast.Import):
            for a in n.names:
                if a.name not in EDIT_MODULES:
                    return f"import {a.name}"
                made.add(a.asname or a.name)
        elif isinstance(n, ast.ImportFrom):
            if n.level or n.module not in EDIT_MODULES:
                return f"from {n.module} import"
            for a in n.names:
                if a.name not in EDIT_ATTRS and a.name not in EDIT_CALLS:
                    return f"from {n.module} import {a.name}"
                made.add(a.asname or a.name)
    for n in nodes:
        if not isinstance(n, EDIT_NODES):
            return type(n).__name__
        if isinstance(n, ast.FunctionDef) and n.decorator_list:
            return "a decorator"
        for word in (getattr(n, "id", None), getattr(n, "attr", None), getattr(n, "arg", None),
                     getattr(n, "name", None), getattr(n, "asname", None)):
            if isinstance(word, str) and "__" in word and word not in ("__file__", "__name__"):
                return word
        if isinstance(n, ast.Attribute) and n.attr not in EDIT_ATTRS:
            return "." + n.attr
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in made and n.id not in EDIT_CALLS \
                and n.id not in ("__file__", "__name__"):
            return n.id
        for word in (getattr(n, "id", None), getattr(n, "arg", None) if isinstance(n, ast.arg) else None,
                     getattr(n, "name", None) if isinstance(n, (ast.FunctionDef, ast.ExceptHandler)) else None,
                     getattr(n, "asname", None)):
            if isinstance(word, str) and word in BUILT_IN and word not in EDIT_CALLS:
                return word
    return ""


# The owner's own files as a script may name them in pieces (`Path(root) / "rules" / "team.md"`): a piece that names a
# folder they lie in, and a piece that names one of them. Each is read as the rule for a path in one piece reads the
# two halves (PROTECTED): the folder's name ends its piece, the owner's name begins the other (a file of the same name
# deeper down is not the owner's), and a name ends where that rule ends it (settings.json.bak is the settings file's).
ROOTS = re.compile(r"(?:sutradhar-data|NG_NEXT_SUTRADHAR_(?:DATA|WORKING_COPY)[})%]?)[\\/]*$", re.I)
OWNED = re.compile(r"^[\\/]*(?:working-copy[\\/]+)?(?:(?:rules|agents|routines|tickets|settings-backups)(?![\w.-])|settings\.json|models\.json)", re.I)
STATE_ROOTS = re.compile(r"AppData|\.config|\.local|LOCALAPPDATA|XDG_STATE_HOME|XDG_CONFIG_HOME", re.I)
OURS = re.compile(r"(?:^|[\\/])sutradhar(?:$|[\\/])", re.I)


def _named_in_pieces(words: list[str]) -> bool:
    """Whether a list of pieces names one of the owner's own files between them: one piece names the data folder and
    another begins with the name of one of the owner's folders or files in it (or holds it after a slash); or one
    names where a machine keeps the tool's state or settings and another the tool's folder there; or the pieces name
    this check's own file. Which pieces are joined is not followed: both standing anywhere is enough."""
    named = [re.split(r"[\\/]+", d.strip().rstrip("\\/"))[-1].lower()
             for d in (os.environ.get("NG_NEXT_SUTRADHAR_DATA", ""), os.environ.get("NG_NEXT_SUTRADHAR_WORKING_COPY", "")) if d.strip()]

    def data_folder(w: str) -> bool:
        return bool(ROOTS.search(w)) or any(n and re.split(r"[\\/]+", w.rstrip("\\/"))[-1].lower() == n for n in named)
    def two(first, second) -> bool:
        """One piece is the first thing and another piece the second: a single piece that is both is a path in one
        piece, which the rule for every text judges (a file named models.json somewhere else under the data folder
        is not the owner's catalog)."""
        a = [i for i, w in enumerate(words) if first(w)]
        b = [i for i, w in enumerate(words) if second(w)]
        return any(i != j for i in a for j in b)
    return (two(data_folder, OWNED.search) or two(STATE_ROOTS.search, OURS.search)
            or two(lambda w: "sutradhar_agent" in w, lambda w: re.search(r"gate\.py", w))
            or two(lambda w: ".grok" in w, lambda w: "sutradhar-gate" in w))


def _pieces_protected(body: str) -> bool:
    """Whether a Python script that only edits files names one of the owner's own files in pieces
    (`Path(root) / "rules" / "team.md"`). A path in one piece is found by the rule for every text (protected()).
    Not found: a name the script works out another way (parts of a word joined, a name read from a file), in this
    reading or any other."""
    try:
        words = [n.value.decode("utf-8", "replace") if isinstance(n.value, bytes) else n.value
                 for n in ast.walk(ast.parse(body)) if isinstance(n, ast.Constant) and isinstance(n.value, (str, bytes))]
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return True
    # (a piece of a path holds no line break and is short: the text a script writes into a file is not a piece)
    return _named_in_pieces([w for w in words if len(w) <= 260 and "\n" not in w])


# A file that Python would run in place of a module such a script imports: fed a script on standard input, Python looks
# in the folder it stands in first.
MODULE_FILE = re.compile(r"(?<![\w.-])(?:pathlib|re|json|textwrap|io|sys)(?:\.py|[\\/]+__init__\.py)(?!\w)")


def _stand_ins(body: str) -> list[tuple[str, str]]:
    """(module, path) of each file, in a folder the command stands in, that Python would run in place of one of the
    six modules this script imports."""
    try:
        tree = ast.parse(body)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    names: list[str] = []
    for n in ast.walk(tree):
        for a in (n.names if isinstance(n, ast.Import) else [ast.alias(name=n.module or "")] if isinstance(n, ast.ImportFrom) else []):
            top = a.name.split(".")[0]
            if top in EDIT_MODULES and top not in names:
                names.append(top)
    return [(name, path) for name in names for base in _CWD.get() or () if base
            for path in (os.path.join(base, name + ".py"), os.path.join(base, name, "__init__.py")) if os.path.exists(path)]


def _shadows(body: str) -> list[str]:
    """The text of each file, in a folder the command stands in, that Python would run in place of one of the six
    modules a script fed on standard input imports (pathlib.py, json/__init__.py). It is opened and matched whole,
    as the script is (1.0.3: it was noticed, and not read). One that cannot be read is asked about."""
    if not _OPEN.get():
        return []
    out = []
    for name, path in _stand_ins(body):
        text = _read_script(path, "/".join(re.split(r"[\\/]", path)[-2:]) if path.endswith("__init__.py") else name + ".py")
        if text:
            out.append(text)
        else:
            _unseen(f"imports {name}, and the file of that name in its folder cannot be read")
    return out


def _writes_and_reads_only(cmd: str, pipelines: list) -> bool:
    """Whether a command (its here-document texts taken out) runs nothing but programs that read, `cat`, `echo` or
    `printf` writing a file, a change of folder, `mkdir`, `set`, and Python fed a script on standard input. Only in
    such a command is a Python script that only edits files read as file content: with anything else in it (`npm
    test`, `bash x.sh`) the file just written may be run by the same command, and everything is matched as before."""
    if REDEFINES.search(cmd) or re.search(r"\$\(|`|[<>]\(", cmd) or MODULE_FILE.search(cmd):
        return False            # (a command that names pathlib.py or its like may be writing the file Python then runs)
    for pipe in pipelines:
        try:
            parts = [_simple(c) for c in pipe]
            if any(not HARMLESS_VAR.fullmatch(n) for c in pipe for n, _ in _set_before(c)):
                return False
        except ValueError:
            return False
        for prog, args in parts:
            if len(parts) == 1 and prog in ("cd", "pushd", "popd", "set", "mkdir", ":"):
                continue
            if len(parts) == 1 and PYTHON.fullmatch(prog) and all(a == "-" or a.startswith("<<") for a in args):
                continue
            if prog not in RUNS_ITS_WORDS and _only_reads(prog, args) and (
                    prog in READONLY or (prog in READ_VERBS and args[:1] and args[0] in READ_VERBS[prog])):
                continue
            return False
    return True


def _fed_to(head: str) -> str:
    """The program a here-document is handed to, from the line that starts it; "?" when it cannot be read."""
    try:
        return _simple(re.split(r"\|\||&&|[;|&]", head.partition("<<")[0])[-1])[0]
    except ValueError:
        return "?"
CARRIERS = ("scp", "rsync", "sftp", "ssh")      # the programs that copy or connect: never the script that was copied


def _by_path(prog: str, written: str) -> str:
    """The word a command names its program by, when that is a path (`/tmp/run`, `./x.sh`); "" for a bare name."""
    try:
        return next((t for t in shlex.split(written, posix=True)
                     if re.split(r"[\\/]", t)[-1].lower().removesuffix(".exe") == prog and re.search(r"[\\/]", t)), "")
    except ValueError:
        return ""


def _printed(args: list[str]) -> str:
    """What `printf FORMAT ARG...` prints, near enough to read it as commands: the format's line ends are line ends,
    each %s (or %b, %q, %d) takes the next argument, and the format is used again while arguments are left."""
    form = re.sub(r"\\[nr]", "\n", args[0]).replace("\\t", " ")
    rest, holes = list(args[1:]), len(re.findall(r"%[-0-9.]*[sbqd]", args[0]))
    if not holes:
        return form
    lines = []
    for _ in range(40):
        fill = iter(rest[:holes] + [""] * holes)
        lines.append(re.sub(r"%[-0-9.]*[sbqd]", lambda m: next(fill), form))
        rest = rest[holes:]
        if not rest:
            break
    return "".join(lines)


def _runs(text: str) -> None:
    """This here-document text is read as commands: the paths in it count when a delete is weighed (`classify`)."""
    fed = _FED.get()
    if fed is not None:
        fed.append(text)


def _texts(cmd: str, depth: int = 0, inside: bool = False, posix: bool = True) -> list[str]:
    """Every piece of the command that must be judged. `posix`: the command is for a POSIX shell (sh, bash), whose
    quoting is known; for any other shell nothing is read from its quotes."""
    mark = INSIDE if inside else ""
    written = cmd
    cmd, docs = _heredocs(cmd)

    def unsplit(cmd: str, docs: list) -> list[str]:
        # It cannot be split: match it whole, and once more with every word standing as a
        # command of its own, so that nothing is read more kindly than before.
        # (a backtick too starts a command: 0.9.96, for a command whose $'...' leaves a quote open to this reading)
        # and what stands in any substitution, read without regard to quotes, as commands of its own
        inner = [x for sub in _substitutions(cmd, posix, quotes=False)
                 for x in (_texts(HEREDOC.sub(" ", sub), depth + 1, inside, posix) if depth < 4 else [mark + sub])]
        return [mark + cmd, mark + re.sub(r"[\s`]+", " ; ", cmd)] + [mark + body for _, body in docs] + inner

    try:
        pipelines = _split(cmd)
    except ValueError:
        return unsplit(cmd, docs)
    out = []
    # A here-document inside quotes now ends where the quote closes after its delimiter. Until then such a command
    # could not be split and was matched whole, with every word as a command. It is matched so still, beside its new
    # reading: run over real commands, one that unpacked the owner's rule files on another machine was asked about
    # only through that whole match, and would not have been asked about with the new reading alone.
    if "<<" in written:
        as_before = _heredocs(written, False)
        if as_before[0] != cmd:
            try:
                _split(as_before[0])
            except ValueError:
                out += unsplit(*as_before)
    if not posix and depth < 4:
        for m in ENV_SET.finditer(cmd):
            if not HARMLESS_VAR.fullmatch(m.group(1)):
                out += _texts(m.group(2).strip("'\""), depth + 1, inside, posix)
    # A command that defines a function or an alias, or turns on history, can change what a later word means:
    # then no sed in it is taken as a read (found by Grok in 0.9.75).
    redefined = bool(REDEFINES.search(cmd))
    texty = []          # (a pipeline as written, whether words handed to it are text and nothing more)
    for pipe in pipelines:
        raw = " | ".join(pipe)
        try:
            parts = [_simple(c) for c in pipe]
            loaded = [v for c in pipe for n, v in _set_before(c) if not HARMLESS_VAR.fullmatch(n)]
        except ValueError:
            out.append(mark + raw); continue
        reads = not loaded and all(
            ((prog in READONLY or (prog in READ_VERBS and args[:1] and args[0] in READ_VERBS[prog]))
             and _only_reads(prog, args))
            or (prog == "sed" and sed_reads(args) and shell_leaves_alone(text) and not redefined
                and SED_FIRST.match(text))
            for text, (prog, args) in zip(pipe, parts))
        # commands that stand in a word and are run by the program it is handed to, not by the shell: the value of a
        # variable that names a program to run, a string in an awk program (system("..."), print | "...")
        carried = loaded + [w for prog, args in parts if prog in RUNS_ITS_WORDS
                            for a in args for w in re.findall(r'"((?:\\.|[^"\\])*)"', a)]
        # ... and a word of a program from the read-only lists that is not only reading this time: the command it is
        # given to run (rg --pre CMD, git grep -OCMD, git fetch --upload-pack=CMD, an ext:: address)
        for prog, args in parts:
            if (prog in READONLY or prog in READ_VERBS) and not _only_reads(prog, args):
                carried += [a.split("=", 1)[1] if a.startswith("--") and "=" in a
                            else a[2:] if re.match(r"-[A-Za-z].", a) else a.split("ext::", 1)[-1] for a in args]
        # a pipeline of programs that only read, or one `git commit` alone: its words are words (a note, a message)
        # ... unless one of them runs its words as a program of its own (awk): those words can write
        worded = any(prog in RUNS_ITS_WORDS for prog, _ in parts)
        texty.append((raw, (bool(reads) and not worded)
                      or (len(parts) == 1 and parts[0][0] == "git" and parts[0][1][:1] == ["commit"])))
        subs = _substitutions(raw, posix)
        redirects = re.search(REDIRECT, _acts(raw) if posix and not worded else raw)
        # PowerShell runs what stands in ( ) and { } as well as in $( ): Get-Content (Remove-Item x) removes x (0.9.96)
        writes = redirects or (not posix and re.search(r"\$\(|`|[({]", raw))
        if reads and not writes:
            # Nothing is written and every program only reads: its own words are not judged. What the shell runs to
            # fill them in is, as commands of its own.
            for s in subs:
                out += _texts(HEREDOC.sub(" ", s), depth + 1, inside, posix) if depth < 4 else [mark + s]
            continue
        for s in subs + [w for w in carried if w.strip()]:
            out += _texts(HEREDOC.sub(" ", s), depth + 1, inside, posix) if depth < 4 else [mark + s]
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
                inner = _after_target(args, SSH_TAKES)
                # A command is run there. If this command also copies files there, any of them may be what runs: by a
                # shell, by its path, behind another program (`setsid /tmp/run`), or by its bare name once it lies on
                # the PATH. How it is run is not read; that something is run there is enough (0.9.98, the seventh pass).
                if inner.strip() and _RAN.get() is not None and "(a command on another machine)" not in _RAN.get():
                    _RAN.get().append("(a command on another machine)")
            elif prog == "ip" and "exec" in args:   # ip netns exec NAME command: the command runs on this machine
                inner = " ".join(args[args.index("exec") + 2:])
            else:
                inner = " ".join(args) if prog == "eval" else ""
            inners.append(inner)
            shells.append(" ".join([prog, *args]).replace(inner, " ") if inner else " ".join([prog, *args]))
        # Text piped into a shell is commands: `echo "rm -rf x" | bash`, `printf ... | ssh host sh`. Any program of
        # the pipeline may be the one that is fed, not only its last (`cat x.sh | ssh host bash | tee run.log`).
        # (`ssh host bash -c "x"` as the last of them still counts, as it did before the question was asked this way.)
        fed = [k for k, (prog, args) in enumerate(parts) if _takes_commands(prog, args, pipe[k])
               or (k == len(parts) - 1 and prog == "ssh" and inners[k].split()[:1] and inners[k].split()[0] in SHELLS)]
        if fed and fed[-1] > 0 and depth < 4:
            to = parts[fed[-1]][0]
            for prog, args in parts[:fed[-1]]:
                if prog in ("echo", "printf", "cat"):
                    out += _texts(" ".join(args), depth + 1, boxed, posix and to not in ("pwsh", "powershell", "cmd"))
                if prog == "printf" and args:   # what printf prints: its format filled in, line by line
                    out += _texts(_printed(args), depth + 1, boxed, posix and to not in ("pwsh", "powershell", "cmd"))
                    for a in args[1:]:          # (and each argument by itself, as a line of its own)
                        out += _texts(a, depth + 1, boxed, posix and to not in ("pwsh", "powershell", "cmd"))
                if prog == "cat":                               # cat x.sh | bash: the file's lines are the commands
                    for a in args:
                        body = _script_text(a)
                        if body:
                            out += _texts(body, depth + 1, boxed, True)
        if posix and depth < 4:
            bodies = []
            for k in fed:                                       # bash < x.sh, ssh host 'bash -s' < x.sh
                bodies += [_script_text(w) for w in STDIN_FILE.findall(pipe[k])]
                # bash <<< 'rm -rf x': the one word is its commands. Double quotes keep what a backslash guards.
                for word in HERE_STRING.findall(pipe[k]):
                    said = re.sub(r"\\(.)", r"\1", word[1:-1]) if word[:1] == '"' else word.lstrip("$").strip("'")
                    out += _texts(said, depth + 1, boxed, True)
            for text, (prog, args) in zip(pipe, parts):         # bash x.sh, source x.sh, ./x.sh
                word = _script_word(prog, args, text)
                # What may be a copied script being run: a file a shell is given, and any program named by a path
                # (`ssh host /tmp/run` runs what was copied to /tmp/run, whatever it is called there). Not the
                # programs that do the copying, named by a path or not: a file that is only copied is not run.
                ran = _RAN.get()
                for one in (word, "" if prog in CARRIERS else _by_path(prog, text)):
                    if one and ran is not None and one not in ran:
                        ran.append(one)
                if word:
                    bodies.append(_script_text(word))
            for body in bodies:
                if body:
                    out += _texts(body, depth + 1, boxed, True)
        if any(inners) and depth < 4:
            # The command carried inside is read by itself, as commands. The carrier is judged
            # without it, so that words inside the carried command's own arguments (a search
            # pattern, say) are not mistaken for commands of the carrier.
            out.append(m + " | ".join(shells))
            for (prog, _args), inner in zip(parts, inners):
                if inner:       # what PowerShell or cmd is handed is not POSIX: nothing is read from its quotes
                    out += _texts(inner, depth + 1, boxed, posix and prog not in ("pwsh", "powershell", "cmd"))
        else:
            out.append(m + raw)
            out.append(m + " | ".join(shells))
    # A Python script that only edits files, in a command that runs nothing but writes and reads (1.0.3): every script
    # in the command must be one, each under a quoted delimiter (the shell then changes nothing in it).
    quiet = bool(docs) and depth == 0 and posix and not inside and _writes_and_reads_only(cmd, pipelines) \
        and not any(MODULE_FILE.search(body) for _, body in docs) and all(
        not PYTHON.fullmatch(_fed_to(head)) or (bool(HEREDOC.search("<<" + head.partition("<<")[2]).group(1))
                                                and not _not_an_edit(body))
        for head, body in docs if HEREDOC.search("<<" + head.partition("<<")[2]))
    for head, body in docs:
        # What a here-document holds is judged by what it is fed to: file content written by
        # `cat` or `tee` is data; fed to a shell it is commands; fed to anything else (an
        # interpreter, a database client) it is matched whole.
        before, _, after = head.partition("<<")
        try:
            prog = _simple(re.split(r"\|\||&&|[;|&]", before)[-1])[0]
        except ValueError:
            prog = "?"
        # Who is handed the text, found once more with regard to quotes: the cut above is made at every && and & of
        # the line, also inside the quotes of a command for another machine (`ssh host 'cd /srv && bash -s' <<EOF`,
        # `ssh host 'bash -s > run.log 2>&1' <<EOF`), and then names nobody. It still decides all it decided before.
        try:
            last = _split(before)[-1][-1]
            who, given = _simple(last)
        except (ValueError, IndexError):
            who, given, last = "?", [], ""
        # Where a quote is open before the `<<`, the here-document stands inside the quotes of a command for a shell
        # (`sudo bash -c 'bash -s <<EOF`, `docker exec -i box sh -c 'sh <<EOF`): the line is read once more with the
        # quote closed, and the text is commands if a program of that quoted command runs what it reads.
        quoted = False
        if who == "?" and posix and _open_quote(before):
            try:
                shut = _split(before + _open_quote(before))[-1][-1]
                quoted = _takes_commands(*_simple(shut), shut)
            except (ValueError, IndexError):
                quoted = False
        opened = HEREDOC.search("<<" + after)
        if posix and depth < 4 and not (opened and opened.group(1)):
            # The delimiter is not quoted, so the shell fills the text in before anything is handed it: what stands in
            # $( ) and between backticks there runs, whatever the text is for, and a quote in it quotes nothing
            # (0.9.96: `cat <<EOF` with a command in its text was passed as data, and the command ran unasked).
            for sub in _substitutions(body, posix, quotes=False):
                _runs(sub)
                out += _texts(HEREDOC.sub(" ", sub), depth + 1, inside, posix)
        if prog in ("cat", "tee") and "|" not in after:
            continue
        # `cat <<'EOF' | ssh host bash`: cat is handed the text and passes it on. What stands after the delimiter on
        # the opening line is the rest of that pipeline; if a program there runs what it reads, the text is commands.
        onward = after.split("\n", 1)[0]
        onward = HEREDOC.sub(" ", "<<" + onward, 1) if opened else onward
        passed_on = False
        if prog in ("cat", "tee") and posix and depth < 4:
            try:
                passed_on = any(_takes_commands(*_simple(one), one) for pipe in _split("true " + onward) for one in pipe[1:])
            except (ValueError, IndexError, TypeError):
                passed_on = "|" in onward               # what cannot be read is not read more kindly
        if passed_on:
            _runs(body)
            out.append(mark + body)
            out += _texts(body, depth + 1, inside, True)
            continue
        # "$(cat <<'EOF' ... EOF)" hands the text to the command it stands in, as one of its words. Where that whole
        # pipeline only reads (a note written with `sut note`), or is one `git commit` alone (its message), the words
        # are text (0.9.89: a note that named a script in brackets was asked about as if it ran the script). Only when
        # the shell changes nothing in the text: the delimiter is quoted, or the text holds no command substitution.
        # In every other case the text is matched whole, as before.
        sub = before.rfind("$(") if posix else -1
        if sub >= 0 and "|" not in after:
            try:
                inner = _simple(re.split(r"\|\||&&|[;|&]", before[sub + 2:])[-1])[0]
            except ValueError:
                inner = "?"
            named = HEREDOC.search("<<" + after)
            inert = bool(named and named.group(1)) or not re.search(r"\$\(|`", body)
            holders = [words for raw, words in texty if head.strip() and head.strip() in raw]
            if inner == "cat" and inert and holders and all(holders):
                continue
        if depth == 0 and posix and PYTHON.fullmatch(prog):
            # a file in the folder of the run that Python would run in place of a module the script imports
            out += [mark + text for text in _shadows(body)]
        if quiet and PYTHON.fullmatch(prog):
            # What it writes is file content, as with `cat > file`: not matched as commands. It is still looked
            # through for the names of the owner's own files, whole and in pieces.
            out.append(QUIET + body)
            if not _stand_ins(body):
                continue
            # ... unless a file in the folder of the run would be run in place of a module it imports: then the script
            # is matched whole as well, as before, beside that file's own text (above).
        # (the shell on this machine is found both ways: the first cut ends at the & of `bash -s 2>&1 <<EOF` and of
        # `bash -s &> run.log <<EOF`, named nobody, and a delete after the first line of that text ran unasked)
        if (prog in SHELLS or (who in SHELLS and _takes_commands(who, given))) and depth < 4:
            _runs(body)
            out += _texts(body, depth + 1, inside, posix)
            continue
        out.append(mark + body)
        # Fed to a shell on another machine (`ssh host 'bash -s' <<'EOF'`, `ssh host <<EOF`), its lines are commands
        # there. Matched whole, as above and as before, only a command on the first line was seen: after `set -e` a
        # delete ran unasked (found on 18 Dec 2026 by asking the installed check). The whole text stays as
        # well, so nothing that was asked about before is read more kindly. A first line that cannot be read and has
        # the word ssh in it is taken for one that feeds ssh.
        # And so for every other way into a shell (`docker exec -i box bash <<EOF`, `sudo -i <<EOF`, `su - postgres
        # <<EOF`, `sshpass -p x ssh host <<EOF`): until then such text was matched whole and nothing more.
        if posix and depth < 4 and (_takes_commands(who, given, last) if who != "?"
                                    else quoted or re.search(r"(?<![\w./-])ssh(?![\w.-])", before)):
            # (its paths are weighed where it is known to be commands, and where the line could not be read unless
            # the first cut names a plain program that is handed it: `ssh host 'cd x && python3 - <<"EOF"` is a
            # script for Python there, and a clearing of temporary files after it is still one)
            if who != "?" or quoted or prog in ("?", "", "su", "login"):
                _runs(body)
            out += _texts(body, depth + 1, inside, True)
    return out


# One of the owner's own files that a command writes for certain (found on 18 Dec 2026). The check named such a command
# rightly, and where the owner had switched the second look on, two models then read it and could call a copy of this
# check in a work folder "the agent's own code copy": a Python script that rewrote that copy ran unasked, while the
# same change through an edit tool was the owner's alone. A patch was not opened at all: `git apply x.patch` names no
# file. Where the command itself shows that one of his files is written, that is said in what is sent (`own`), and no
# model's reading passes it (`sutradhar_console/second_look.py`). Three ways are read: a patch that is applied, a
# Python script that is fed or run, and a plain write of the shell's (a redirect, `tee`, `cp`, `mv`, `sed -i`, `dd`).
# A command that only names one of his files (a note, a search, a copy out of his folder) is what it was before.
_PATCHES = contextvars.ContextVar("gate_patches", default=None)   # (the word, the text) of each patch found to change his files
PATCH_MAX = 4 * 1024 * 1024         # bytes of a patch file that are read; a longer one is not read to the end
PATCHES_MOST = 50                   # files one word of a command may name (`git am 00*.patch`)
PATCH_HEADS = re.compile(r"^diff --git (.+)$|^(?:rename|copy) (?:from|to) (.+)$|^Index: (.+)$"
                         r"|^\*\*\* (?:Add|Update|Delete) File: (.+?)\s*$|^\*\*\* Move to: (.+?)\s*$", re.M)
# the two lines that name the file before a change: `--- a/x` then `+++ b/x`, or a context diff's `*** x` then `--- x`
PATCH_PAIR = re.compile(r"^(?:---|\*\*\*) ([^\n]+)\n(?:\+\+\+|---) ([^\n]+)$", re.M)
GIT_OWN_TAKES = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env", "--super-prefix"}
APPLY_TAKES = {"--directory", "--exclude", "--include", "--whitespace", "--build-fake-ancestor", "--patch-format", "-p", "-C"}
AM_ONLY_GOES_ON = ("--abort", "--continue", "--skip", "--quit", "--resolved", "--retry", "--allow-empty", "--show-current-patch")
PATCH_TAKES = {"-p", "--strip", "-D", "--ifdef", "-B", "--prefix", "-Y", "--basename-prefix", "-z", "--suffix", "-V",
               "--version-control", "-F", "--fuzz", "-g", "--get", "-r", "--reject-file", "--read-only", "--quoting-style"}
SENT_OUT = re.compile(r"\d*(?:&>>?|>>|>\||>)(?!&)(.*)", re.S)        # a redirect that writes a file, and its target if joined
IN_PLACE = re.compile(r"-(?!-)[A-Za-z]*i|--in-place")       # sed -i, sed -i.bak, perl -pi
# What in a Python script writes, removes or starts something. `copy` and `replace` are also a list's and a text's words:
# they count only as a path's (see _script_changes_own).
PY_WRITES = {"write_text", "write_bytes", "write", "writelines", "truncate", "touch", "dump", "rename", "renames",
             "unlink", "rmdir", "remove", "removedirs", "rmtree", "mkdir", "makedirs", "symlink_to", "hardlink_to",
             "link_to", "symlink", "link", "chmod", "chown", "copy", "copy2", "copyfile", "copyfileobj", "copytree",
             "move", "system", "popen", "run", "call", "check_call", "check_output", "Popen", "execv", "execvp",
             "spawnv", "startfile", "fdopen", "mkstemp", "save"}
PY_TAKES_ITS_TARGET = {"replace", "rename", "renames", "symlink_to", "hardlink_to", "link_to", "copy", "move"}


def _without_redirects(args: list[str]) -> list[str]:
    """The words of one command without the shell's own redirections (`< x`, `2>&1`, `> out`, `<<EOF`) and what
    each of them names."""
    kept, k = [], 0
    while k < len(args):
        own = REDIRECTED_WORD.fullmatch(args[k])
        k += 1 if not own or own.group(1) else 2
        kept += [] if own else [args[k - 1]]
    return kept


def _commands_in(text: str, depth: int = 0) -> list[tuple]:
    """Each command of a text of commands with what it is handed on its standard input: (program, words, fed, as
    written). `fed` is None (nothing the command shows), ("text", the text) for a here-document, a here-string or what
    `echo` and `printf` print, ("files", [words]) for `< file` and `cat file |`, or ("unseen", the program) for what
    another program writes. The command handed to a shell on this machine (`bash -c "..."`, `eval`, text fed to
    `bash`, a script file it runs) is read as commands of its own, four deep; what `ssh` or `docker exec` carries
    runs elsewhere and is not read here."""
    stripped, docs = _heredocs(text)
    docs = [body for _, body in docs]
    try:
        pipelines = _split(stripped)
    except ValueError:
        return []
    out = []
    for pipe in pipelines:
        handed = None                   # what the command before this one in its pipeline writes
        for c in pipe:
            try:
                prog, args = _simple(c)
            except ValueError:
                handed = ("unseen", "?")
                continue
            fed, body = handed, None
            if "<<" in c and "<<<" not in c:
                for _ in HEREDOC.finditer(c):
                    body = docs.pop(0) if docs else body
            if body is not None:
                fed = ("text", body)
            elif STDIN_FILE.search(c):
                fed = ("files", [w.strip("'\"") for w in STDIN_FILE.findall(c)])
            elif HERE_STRING.search(c):
                word = HERE_STRING.search(c).group(1)
                fed = ("text", re.sub(r"\\(.)", r"\1", word[1:-1]) if word[:1] == '"' else word.lstrip("$").strip("'"))
            words = _without_redirects(args)
            out.append((prog, words, fed, c))
            if depth < 4:
                inner = _shell_inside([prog, *args]) if prog in SHELLS else " ".join(args) if prog == "eval" else ""
                if inner:
                    out += _commands_in(inner, depth + 1)
                elif prog in SHELLS and fed and fed[0] == "text":
                    out += _commands_in(fed[1], depth + 1)
                elif prog in SHELLS and fed and fed[0] == "files":
                    for w in fed[1]:
                        out += _commands_in(_script_text(w), depth + 1)
                script = _script_word(prog, args, c) if prog not in CARRIERS else ""
                if script:
                    out += _commands_in(_script_text(script), depth + 1)
            named = [a for a in words if not a.startswith("-")]
            if prog == "cat":
                handed = ("files", named) if named else fed
            elif prog == "echo":
                handed = ("text", " ".join(named).replace("\\n", "\n"))
            elif prog == "printf" and words:
                handed = ("text", _printed(words))
            else:
                handed = ("unseen", prog)
    return out


def _applies_patch(prog: str, words: list[str]) -> dict | None:
    """What a command that applies a patch is given: the patch files it names, whether it reads the patch on its
    standard input, the folders it names to work in, and the files it names as the ones to change. None for any other
    command, and for one that only checks a patch (`git apply --check`, `--stat`, `patch --dry-run`)."""
    files, dirs, targets = [], [], []
    if prog == "git":
        k = 0
        while k < len(words) and words[k].startswith("-"):
            a = words[k]
            if a in ("-C", "--work-tree") and k + 1 < len(words):
                dirs.append(words[k + 1])
            elif a.startswith("--work-tree="):
                dirs.append(a.split("=", 1)[1])
            k += 2 if a in GIT_OWN_TAKES else 1
        verb, rest = (words[k], words[k + 1:]) if k < len(words) else ("", [])
        if verb not in ("apply", "am"):
            return None
        checks = applies = False
        j, handed = 0, False
        while j < len(rest):
            a = rest[j]
            if a == "--":
                files += rest[j + 1:]
                break
            if verb == "am" and a.split("=")[0] in AM_ONLY_GOES_ON:
                return None             # it goes on with, or drops, a mailbox given earlier: nothing is named here
            if verb == "apply" and a in ("--check", "--stat", "--numstat", "--summary"):
                checks = True
            elif a == "--apply":
                applies = True
            elif a.startswith("--directory="):
                dirs.append(a.split("=", 1)[1])
            elif a in APPLY_TAKES and j + 1 < len(rest):
                if a == "--directory":
                    dirs.append(rest[j + 1])
                j += 1
            elif a == "-":
                handed = True           # the text it is handed is one of its patches, beside any it names
            elif not a.startswith("-"):
                files.append(a)
            j += 1
        if checks and not applies:
            return None
        return {"files": files, "stdin": handed or not files, "dirs": dirs, "targets": targets}
    if prog not in ("patch", "gpatch"):
        return None
    named, j = [], 0
    while j < len(words):
        a = words[j]
        nxt = words[j + 1] if j + 1 < len(words) else ""
        if a in ("--dry-run", "--check", "-C"):
            return None
        for short, long, into in (("-i", "--input", files), ("-d", "--directory", dirs), ("-o", "--output", targets)):
            if a in (short, long):
                into.append(nxt)
                j += 1
                break
            if a.startswith(long + "=") or (a.startswith(short) and len(a) > 2 and not a.startswith("--")):
                into.append(a.split("=", 1)[1] if a.startswith("--") else a[2:])
                break
        else:
            if a in PATCH_TAKES:
                j += 1
            elif not a.startswith("-"):
                named.append(a)
        j += 1
    targets += named[:1]                 # patch FILE: the file to change, named outright
    files += named[1:2]                  # patch FILE PATCHFILE
    return {"files": [f for f in files if f], "stdin": not files, "dirs": [d for d in dirs if d], "targets": [t for t in targets if t]}


def _patch_names(text: str) -> list[str]:
    """The files a patch names as the ones it changes, from the lines that name them (`diff --git`, the `---` and
    `+++` pair, `rename to`, `Index:`, and the headers of a patch for codex's own tool). A line of the change itself
    that names a file (a sentence of a document the patch edits) is not one of them."""
    names: list[str] = []
    def add(n: str) -> None:
        n = re.sub(r"\s+\d{4}-\d\d-\d\d[ T]\d\d:\d\d.*$", "", n.split("\t")[0].strip())       # a date after the name
        if len(n) > 1 and n[0] == n[-1] == '"':
            n = n[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        if n and n != "/dev/null" and n not in names:
            names.append(n)
    for m in PATCH_HEADS.finditer(text):
        if m.group(1):                  # diff --git a/x b/x: both names, also where a name holds a space
            rest, mid = m.group(1), (len(m.group(1)) - 1) // 2
            if rest.startswith('"'):
                halves = re.findall(r'"(?:[^"\\]|\\.)*"', rest)
            elif rest[mid:mid + 1] == " " and rest[:mid][2:] == rest[mid + 1:][2:]:
                halves = [rest[:mid], rest[mid + 1:]]           # the same name twice, whatever stands in it
            else:
                left, _, right = rest.rpartition(" b/")
                halves = [left, "b/" + right] if left else rest.split()
            for half in halves:
                add(half)
        for n in m.groups()[1:]:
            if n:
                add(n)
    for m in PATCH_PAIR.finditer(text):
        add(m.group(1))
        add(m.group(2))
    return names


def _is_own(word: str, folders: list[str]) -> bool:
    """Whether a word names one of the owner's own files: as written, with the variables the command sets written out,
    or as a path from one of the folders the command stands in or names."""
    for f in dict.fromkeys(x for form in _filled(word) for x in (form, os.path.expanduser(form))):
        if protected(f) or any(protected(os.path.normpath(os.path.join(d, f))) for d in folders if d):
            return True
    return False


def _own_names(names: list[str], folders: list[str]) -> list[str]:
    """Those of the files a patch names that are the owner's own: as written, or with leading folders taken off as
    `-p` takes them off (`a/rules/team.md` applied in the data folder is its `rules/team.md`). How many are taken off
    is not read from the command: each count is tried, so a patch is asked about rather than passed."""
    out = []
    for n in names:
        parts = [x for x in re.split(r"[\\/]+", n) if x and x != "."]
        if any(_is_own(f, folders) for f in dict.fromkeys([n, *("/".join(parts[k:]) for k in range(min(len(parts), 6)))])):
            out.append(n)
    return out


def _holds_own(folders: list[str]) -> bool:
    """Whether one of these folders is a place where the owner's own files lie: the data folder or a folder of his in
    it, or a copy of this tool's code (the check's own file lies in it, or in a folder above it)."""
    for d in folders:
        if not d:
            continue
        d = os.path.normpath(d)
        if protected(d + "/") or protected(os.path.join(d, "rules", "x")):
            return True
        up = d
        for _ in range(8):
            if os.path.isfile(os.path.join(up, "sutradhar_agent", "gate.py")):
                return True
            if os.path.dirname(up) == up:
                break
            up = os.path.dirname(up)
    return False


def _patch_files(word: str, folders: list[str]) -> tuple[list[str], bool]:
    """(the text of each patch file a word can name on this machine, whether something of it was left unread). A word
    with `*`, `?` or `[` in it is filled in as the shell fills it in. Unread: no such file here, a folder (a mail
    folder for `git am`), a file that cannot be opened, more files than are read, or what stands after PATCH_MAX."""
    word = word.strip().strip("'\"")
    if not word or "\n" in word or not _OPEN.get():
        return [], True
    tries = _local_paths(word) + [os.path.join(d, word) for d in folders if d and not os.path.isabs(word)]
    paths: list[str] = []
    for t in dict.fromkeys(tries):
        found = sorted(glob.glob(t)) if re.search(r"[*?\[]", t) else [t]
        paths += [p for p in found if os.path.exists(p)]
    paths = list(dict.fromkeys(os.path.abspath(p) for p in paths))
    texts, unread = [], not paths or len(paths) > PATCHES_MOST
    for p in paths[:PATCHES_MOST]:
        try:
            if not os.path.isfile(p):
                unread = True
                continue
            with open(p, "rb") as f:
                data = f.read(PATCH_MAX + 1)
        except OSError:
            unread = True
            continue
        unread = unread or len(data) > PATCH_MAX
        texts.append(data[:PATCH_MAX].decode("utf-8", "replace").replace("\r\n", "\n"))
    return texts, unread


def _written_by_shell(prog: str, words: list[str], args: list[str], raw: str) -> list[str]:
    """The files one command writes, as far as its own words show it: the target of a redirect, what `tee` is given,
    the files `sed -i` and `perl -i` change, where `cp`, `install`, `ln` and `rsync` put things, everything `mv`
    names (it removes what it moves), `dd of=`, `truncate`, and the files `git checkout` or `git restore` brings back
    after `--`. A file a command only reads (the source of a copy, what `cat` prints) is not among them."""
    out = []
    if ">" in _acts(raw):
        for k, w in enumerate(args):
            m = SENT_OUT.fullmatch(w)
            if m:
                out.append(m.group(1) or (args[k + 1] if k + 1 < len(args) else ""))
    named = [w for w in words if not w.startswith("-")]
    if prog in ("tee", "truncate", "mv"):
        out += named
    elif prog in ("sed", "perl", "ruby") and any(IN_PLACE.match(w) for w in words):
        # (not the program they are given: after -e or -f, or the first word when there is neither)
        own_script = [words[k + 1] for k, w in enumerate(words[:-1]) if re.fullmatch(r"-[A-Za-z]*[ef]|--expression|--file", w)]
        files = [w for w in named if w not in own_script]
        out += files if own_script or any(w.startswith(("--expression=", "--file=")) for w in words) else files[1:]
    if prog in ("cp", "mv", "install", "ln", "rsync"):
        to = next((w.split("=", 1)[1] for w in words if w.startswith("--target-directory=")), "") \
            or next((words[k + 1] for k, w in enumerate(words[:-1]) if w == "-t"), "")
        if not to and len(named) > 1:
            to = named[-1]
            out.append(to)
        if to:
            base = re.split(r"[\\/]", to.rstrip("\\/"))[-1]
            out += [os.path.join(to, last) for s in named if s != to
                    for last in [re.split(r"[\\/]", s.rstrip("\\/"))[-1]] if last != base]
    elif prog == "dd":
        out += [w[3:] for w in words if w.startswith("of=")]
    elif prog == "git" and "--" in words and any(v in words[:words.index("--")] for v in ("checkout", "restore")):
        out += words[words.index("--") + 1:]
    return [w for w in out if w]


NOT_A_PATH = re.compile(r"[`|(){}<>;=\"'!]|,\s|:\s|\s{2}")        # what a sentence or a line of code holds, and a path does not


def _own_pieces(pieces: list[str], folders: list[str], together: bool = True) -> list[str]:
    """Those of the short texts of a script that name one of the owner's own files as a path: whole, as a path from
    one of the folders the command stands in (a text with a folder in it, or the bare name of his settings or his
    catalog), or joined from the texts that stand together in what is written (`Path("rules") / "team.md"`)."""
    # (a text that can be a path: short, on one line, with nothing of a sentence or a line of code in it. A script that
    # edits a document in which one of his files is spoken of names none of them)
    short = [p for p in pieces if p and len(p) <= 260 and "\n" not in p and not NOT_A_PATH.search(p) and p.count(" ") < 5]
    out = []
    def relative(p: str) -> bool:
        return not (p.startswith(("/", "~", "$", "-")) or re.match(r"[A-Za-z]:", p)) \
            and any(protected(os.path.normpath(os.path.join(d, p))) for d in folders if d)
    for p in short:
        if protected(p) or ((re.search(r"[\\/]", p) or re.fullmatch(r"(?:settings|models)\.json", p, re.I)) and relative(p)):
            out.append(p)
    for a, b in zip(short, short[1:]) if together else ():
        joined = a.rstrip("\\/") + "/" + b.lstrip("\\/")
        if not out and (protected(joined) or relative(joined)):
            out.append(joined)
    # (this check's own file in two pieces: the second piece is the file's name and nothing more, so that
    # `question-gate.py` beside a file of this package is not taken for it)
    exact = [p for p in short if not re.search(r"gate\.py", p) or re.fullmatch(r"[\\/]*gate\.py", p) or "sutradhar_agent" in p]
    if not out and _named_in_pieces(exact):
        out.append("a path joined from pieces")
    return out


def _script_changes_own(body: str, folders: list[str]) -> list[str]:
    """The owner's own files a Python script writes, as far as the script shows it. Each place where the script writes,
    removes, moves or starts something is looked at for the file it is about: what `open` is given with a mode that
    writes, the path `write_text` and its like are called on, the words handed to `shutil`, `os` or `subprocess`. A
    name the script made is followed to the texts it was given (`p = Path("rules/team.md")` ... `p.write_text(s)`,
    `with open(name, "w") as f:` ... `f.write(s)`). Where a place cannot be followed (a helper's parameter, a name set
    in a way not read here), any of the owner's files the script names as a path may be what is written, and is said.
    A script that only reads his files, or reads one and writes elsewhere, writes none of them. A script that cannot
    be read as Python says nothing here: it is matched whole, as before."""
    if len(body) > 400000:
        return []
    try:
        tree = ast.parse(body)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    nodes = list(ast.walk(tree))

    def texts(node) -> list[str]:
        """(in the order they are written: the pieces of a path stand side by side)"""
        found = sorted((n for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, (str, bytes))),
                       key=lambda n: (n.lineno, n.col_offset))
        return [n.value.decode("utf-8", "replace") if isinstance(n.value, bytes) else n.value for n in found]
    modules, given, uses = set(), {}, {}
    def bind(target, value) -> None:
        for t in ast.walk(target):
            if isinstance(t, ast.Name):
                given.setdefault(t.id, []).extend(texts(value))
                uses.setdefault(t.id, set()).update(n.id for n in ast.walk(value) if isinstance(n, ast.Name))
    for n in nodes:
        if isinstance(n, ast.Import):
            modules.update((a.asname or a.name).split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            modules.update(a.asname or a.name for a in n.names)
        elif isinstance(n, ast.Assign):
            for t in n.targets:
                bind(t, n.value)
        elif isinstance(n, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and n.value is not None:
            bind(n.target, n.value)
        elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
            bind(n.target, n.iter)
        elif isinstance(n, ast.withitem) and n.optional_vars is not None:
            bind(n.optional_vars, n.context_expr)

    def held(node) -> tuple[list[str], bool]:
        """(the texts this expression can hold, whether every name in it could be followed)"""
        pieces, known, todo, seen = texts(node), True, [n.id for n in ast.walk(node) if isinstance(n, ast.Name)], set()
        while todo:
            name = todo.pop()
            if name in seen:
                continue
            seen.add(name)
            if name in given:
                pieces += given[name]
                todo += uses[name]
            elif name not in modules and name not in BUILT_IN:
                known = False
        return pieces, known

    def mode_writes(call, k: int) -> bool:
        mode = call.args[k] if len(call.args) > k else next((w.value for w in call.keywords if w.arg == "mode"), None)
        if mode is None:
            return False
        return not (isinstance(mode, ast.Constant) and isinstance(mode.value, str)) or any(c in mode.value for c in "wax+")

    sure, blind = [], False
    for n in nodes:
        if not isinstance(n, ast.Call):
            continue
        f, about = n.func, None
        handed = list(n.args) + [w.value for w in n.keywords]
        if isinstance(f, ast.Name):
            if f.id == "open" and mode_writes(n, 1):
                about = handed[:1]
            elif f.id in modules and (f.id in PY_WRITES or f.id in PY_TAKES_ITS_TARGET):
                about = handed                                      # from shutil import copy; copy(a, b). from os import replace
        elif isinstance(f, ast.Attribute):
            a, on_module = f.attr, isinstance(f.value, ast.Name) and f.value.id in modules
            if a == "open":
                if on_module and (mode_writes(n, 1) or f.value.id == "os"):
                    about = handed[:1]
                elif not on_module and mode_writes(n, 0):
                    about = [f.value]
            elif a in ("write", "writelines") and isinstance(f.value, ast.Attribute) and f.value.attr in ("stdout", "stderr"):
                pass                                                # printing
            elif a == "replace":
                # a path's replace moves the file over another, and so does os.replace; a text's takes two words and
                # writes nothing
                if len(n.args) == 1 or on_module:
                    about = [f.value] + handed
            elif a == "copy" and not handed:
                pass                                                # a list's or a dictionary's copy
            elif a in PY_WRITES:
                about = handed if on_module else [f.value] + (handed if a in PY_TAKES_ITS_TARGET else [])
        if about is None:
            continue
        pieces, known = [], bool(about)
        for part in about:
            p, k = held(part)
            pieces += p
            known = known and k
        found = _own_pieces(pieces, folders)
        sure += found
        blind = blind or (not found and not known)
    if blind and not sure:
        sure += _own_pieces(texts(tree), folders, together=False)
    return list(dict.fromkeys(sure))


def _own_changed(cmd: str) -> dict | None:
    """What of the owner's own files a command writes for certain, or None: {"own": the files, as the command, the
    patch or the script names them; "patch": each patch file that changes one, with the checksum of its text, so that
    a yes given for a patch does not hold for another text under the same name}. Read after the command's pieces:
    the folders it stands in and the variables it sets are those of this call."""
    stands = [f for f in (_CWD.get() or ()) if f]
    own, patches, kept = [], [], _PATCHES.get()
    for prog, words, fed, raw in _commands_in(cmd):
        try:
            args = _simple(raw)[1]
        except ValueError:
            args = words
        how = _applies_patch(prog, words)
        if how:
            # the folders the patch is applied in: where the command stands, and each folder it names from there
            dirs, at = list(stands) or [""], list(stands) or [""]
            for d in how["dirs"]:
                at = [os.path.normpath(os.path.join(b, x)) for b in at for x in dict.fromkeys(os.path.expanduser(y) for y in _filled(d))]
                dirs += at
            dirs = list(dict.fromkeys(dirs))
            where = at if how["dirs"] else dirs         # where its names are read from: the folder it names, if it names one
            read, unread = [], False
            given = list(how["files"]) + (fed[1] if how["stdin"] and fed and fed[0] == "files" else [])
            for w in given:
                texts, cut = _patch_files(w, dirs)
                unread = unread or cut
                read += [(w, t) for t in texts]
            if how["stdin"] and fed and fed[0] == "text":
                read.append(("(the text it is handed)", fed[1]))
            elif how["stdin"] and not (fed and fed[0] == "files"):
                unread = True           # another program writes the patch, or nothing in the command shows it
            found = _own_names(how["targets"], where)
            for w, text in read:
                names = _own_names(_patch_names(text), where)
                if names:
                    found += names
                    patches.append({"file": w[:300], "sha": hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()})
                    if kept is not None and not w.startswith("(") and (w, text) not in kept:
                        kept.append((w, text))
            if unread and not found and _holds_own(where):
                found.append("a patch the check cannot read, applied where the owner's own files lie")
            own += found
            continue
        if PYTHON.fullmatch(prog):
            bodies, k = [], 0
            while k < len(words):
                a = words[k]
                if a == "-c":
                    bodies += words[k + 1:k + 2]
                    break
                if a == "-m":
                    break
                if a in ("-W", "-X"):
                    k += 2
                    continue
                if a == "-" or not a.startswith("-"):
                    if a != "-":
                        bodies.append(_script_text(a))
                    break
                k += 1
            if fed and fed[0] == "text":
                bodies.append(fed[1])
            elif fed and fed[0] == "files":
                bodies += [_script_text(w) for w in fed[1]]
            for body in bodies:
                own += _script_changes_own(body, stands or [""]) if body else []
            # (and where its output is sent: the redirect is the shell's, whatever the script itself does)
            own += [w for w in _written_by_shell(prog, [], args, raw) if _is_own(w, stands or [""])]
            continue
        own += [w for w in _written_by_shell(prog, words, args, raw) if _is_own(w, stands or [""])]
    own = list(dict.fromkeys(own))
    if not own:
        return None
    return {"own": [o[:200] for o in own[:12]], **({"patch": patches[:12]} if patches else {})}


def classify(tool: str, tool_input: dict) -> tuple[str, str, dict] | None:
    """(type, one-line summary, detail) if this call is a high-risk type, else None."""
    name = tool.lower()
    cmd = tool_input.get("command") if isinstance(tool_input, dict) else None
    if isinstance(cmd, list):
        cmd = " ".join(str(c) for c in cmd)
    looked = "\n".join(str(v) for v in tool_input.values() if isinstance(v, str)) if isinstance(tool_input, dict) else ""
    if KEYS.search(cmd if isinstance(cmd, str) and cmd else looked if name in READ_TOOLS else ""):
        return ("protect.keys", f"{tool}: {' '.join((cmd if isinstance(cmd, str) and cmd else looked).split())}"[:200],
                {"tool": tool, "command": cmd} if isinstance(cmd, str) and cmd else {"tool": tool, "input": tool_input})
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
        # The Bash tool is a POSIX shell on every machine; another shell tool is one only off Windows (there it may be
        # PowerShell or cmd, whose quotes mean other things, and nothing is read from them).
        posix = name == "bash" or (os.name != "nt" and name != "powershell")
        cwd = str(tool_input.get("_cwd") or "")
        # the folders the command stands in, in turn: each `cd` starts from where the one before it led ($PWD in it
        # is that folder), and, as before, from the folder of the run
        _UNSEEN.set([])
        _VARS.set(_set_in(cmd) if posix else {})
        _UNREAD.set(0)
        stands, here = [cwd], cwd
        for f in _cd_folders(cmd, posix):
            # (a folder named through a variable the command sets is that folder: `DIR=sub; cd "$DIR"`, 1.0.3)
            forms = [_home(x) for x in _filled(f, here)]
            for other in forms[1:]:     # a variable the command sets more than once: each folder it can mean
                stands += [os.path.normpath(os.path.join(here, other)), os.path.normpath(os.path.join(cwd, other))]
            f = forms[0]
            here = os.path.normpath(os.path.join(here, f))
            stands += [here, os.path.normpath(os.path.join(cwd, f))]
        _CWD.set(tuple(dict.fromkeys(stands)))
        _INNER.set(set())
        _GUESSED.set(set())
        _VALUES.set(set())
        _SENT.set(_sent_files(cmd))
        _FED.set([])
        _PATCHES.set([])
        said = " ".join(cmd.split())[:200]
        kinds: list[str] = []

        def judged(texts: list[str], read: list, known: list[str]):
            """The first high-risk type among these pieces. With scripts read, only what the scripts add counts: a
            type the command already shows by itself (`known`, its pieces read without opening any file) was judged
            before. Every kind found goes into `kinds`: a command can hold several kinds of act, and which of them
            the owner wants to be asked about most is his rules' to say, not the order of this list (1.2.3)."""
            found = None
            for typ, pat in SHELL:
                hits = [t for t in texts if not t.startswith(QUIET) and says(pat, t.lstrip(INSIDE))]
                if not hits and typ in ACROSS:
                    # The service's address and the word that makes the call a change may stand in different pieces:
                    # the address in a variable, the call behind a function (`cf(){ curl ... "$@"; }; cf -X PUT
                    # "$API/dns_records/x"`). On 15 Dec 2026 a change of DNS records written so was not seen as one.
                    # The command's own variables are written out first: the verb may be in one (`M=PATCH; curl -X "$M"`).
                    whole = " ; ".join(t for t in texts if not t.startswith((INSIDE, QUIET)))
                    # (every value a variable is given stands in one of the copies; the halves may stand in any two)
                    if re.search(pat, " ; ".join([whole, *_written_out(whole)]), re.I | re.S):
                        hits = [whole]
                lines = [(word, line.strip()) for word, body in read for line in body.replace("\\\n", " ").splitlines()
                         if says(pat, line.strip(), re.I)]
                shown_before = read and any(says(pat, t.lstrip(INSIDE)) for t in known)
                # (a delete the command shows may be of temporary files only, and the script's of anything: the
                # script's deleting lines are judged for themselves)
                if not hits or (shown_before and not (typ == "delete.files" and lines)):
                    continue
                if all(t.startswith(INSIDE) for t in hits):      # it happens inside a container only
                    if typ.startswith("production."):
                        continue
                    if typ == "delete.files":
                        typ = "delete.container"
                if typ == "delete.files":
                    # in a script the paths that count are the ones on its deleting lines, not the script's own
                    # place: a script kept in a temporary folder can delete anything
                    shown = "\n".join(line for _, line in lines) if read else _heredocs(cmd)[0]
                    paths = [x or y or z for x, y, z in PATHISH.findall(shown)]
                    # Here-document text that is read as commands has paths of its own, and they are weighed with
                    # the command's: with the command's own lines alone, a log kept in /tmp or a key read from there
                    # made a delete of anything, written in the text fed to a shell, a delete of temporary files.
                    # They can only make it the heavier kind; what was a delete of files without them stays one.
                    fed = [] if read else [x or y or z for x, y, z in PATHISH.findall("\n".join(_FED.get() or ()))]
                    if paths and all(TEMP.search(" " + p) for p in paths + fed):
                        typ = "delete.temp"
                if typ not in kinds:
                    kinds.append(typ)
                if found:
                    continue
                if not read:
                    found = (typ, said, {"tool": tool, "command": cmd})
                    continue
                # what stands in a script file is not in the command: the card names the file and the line
                word, line = lines[0] if lines else (read[0][0], "")
                found = (typ, f"{said[:90]} [in {re.split(r'[/]', word.replace(chr(92), '/'))[-1]}: {line[:80] or 'see the script'}]"[:200],
                         {"tool": tool, "command": cmd, "script": word, "line": line[:400]})
            return found

        def told(hit):
            """The answer, with every kind of act that was found beside the one it is named by."""
            if hit and len(kinds) > 1:
                hit[2]["kinds"] = [hit[0], *[k for k in kinds if k != hit[0]]]
            return hit

        # The command is read by itself first, as before 0.9.98: what it shows decides, and a deploy script that also
        # clears a folder is still asked about as a deploy. Only then are the script files it runs or sends opened.
        _OPEN.set(False)
        plain = _texts(cmd, posix=posix)
        first = judged(plain, [], plain)
        def names_protected(t: str) -> bool:
            """(also through a variable the command sets: `D=/srv/sutradhar-data; cp x.md "$D/rules/x.md"`, 1.0.3)"""
            if t.startswith(QUIET) and _pieces_protected(t[len(QUIET):]):
                return True
            if protected(t):
                return True
            # Each word of the piece that names a variable the command sets, in every combination of the values
            # they are given (`cp x "$D/$F"`): a path is one word, so nothing wider is read. Read wider (the data
            # folder named anywhere and one of the owner's names anywhere), ordinary commands that keep a folder in
            # a variable were asked about by the dozen; found by running the check over a session's real commands.
            table = _VARS.get() or {}
            return bool(table) and any(protected(form) for word in re.findall(r"\S*\$\S*", t)
                                       if any((m.group(1) or m.group(2)) in table for m in VAR.finditer(word))
                                       for form in _filled(word))
        if any(names_protected(t) for t in plain) or relative_protected(plain, cmd, cwd, posix):
            # (said beside whatever else the command does: a push set to run unasked, with a copy into his rules
            # folder behind it, was named a push alone)
            if "protect.rules" not in kinds:
                kinds.append("protect.rules")
            first = first or ("protect.rules", said, {"tool": tool, "command": cmd})
        # What the command shows by itself names it, as before. The scripts it runs are opened all the same, for the
        # kinds of act they add (`git clean -fd && bash maintenance.sh`, whose script restarts a service).
        heavy = first if first and first[0] not in ("delete.temp", "delete.container") else None
        read = []
        _READ.set(read)
        ran: list[str] = []
        _RAN.set(ran)
        _OPEN.set(True)
        try:
            texts = _texts(cmd, posix=posix)
            # (or a program that connects there stands in it anywhere: `ssh -o RemoteCommand=...`, `sshpass -p x ssh`,
            # `mosh host -- ...` run a command there without it being read as one here)
            if _SENT.get() and (ran or REMOTE.search(cmd)):
                # A script runs and the command copies files to another machine: whichever script runs there, each
                # local file the command names can be it. Their texts are judged once, as scripts.
                for body in _sent_texts(list(ran), cmd):
                    texts += _texts(body, 1, False, True)
        finally:
            _READ.set(None)
            _RAN.set(None)
        if read:
            second = judged(texts, read, plain)
            in_script = any(names_protected(t) for t in texts if t not in plain)
            if in_script and "protect.rules" not in kinds:
                kinds.append("protect.rules")
            if heavy:
                pass                    # named by what the command itself shows; the scripts' kinds are said beside it
            elif second and (not first or second[0] not in ("delete.temp", "delete.container")):
                first = second          # a lighter kind in the command does not hide a heavier one in its script
            elif not first and not second and in_script:
                first = ("protect.rules", f"{said[:120]} [in {re.split(r'[/]', read[0][0].replace(chr(92), '/'))[-1]}]"[:200],
                         {"tool": tool, "command": cmd, "script": read[0][0]})
        # One of the owner's own files that the command writes for certain: by a patch it applies, by a Python script
        # it feeds or runs, or by a plain write of the shell's (found on 18 Dec 2026: a patch was not opened at all).
        # Said in what is sent (`own`), so that no model's reading passes it, and the command is asked about for it
        # whatever else it holds. This reading must not end the check: what it could not read is asked about.
        try:
            sure = _own_changed(cmd) if posix else None
        except Exception as e:
            sure = None
            _unseen(f"what it writes could not be read to the end ({type(e).__name__})")
        if sure:
            if "protect.rules" not in kinds:
                kinds.append("protect.rules")
            if not first or first[0] in ("delete.temp", "delete.container"):
                first = heavy = ("protect.rules", f"{said[:110]} [changes {', '.join(sure['own'])}]"[:200],
                                 {"tool": tool, "command": cmd})
            first[2].update(sure)
        # (after the scripts are judged, and before a lighter kind found in one of them is answered with: what was read
        # may be the mild script, and the one left unread the other)
        unread, unseen = _UNREAD.get(), list(_UNSEEN.get() or ())
        if (unread or unseen) and "production.deploy" not in kinds:
            kinds.append("production.deploy")
        if heavy:
            return told(heavy)
        if (unread or unseen) and (not first or first[0] in ("delete.temp", "delete.container")):
            # More files are copied than are read, and something runs where they go: it may be one of the unread. Or
            # something else the command names was not read to the end. Asked about as a change to what runs on a
            # machine, and the card says why (1.0.3): a reader that stops early tells, and the command is not passed.
            why = f"copies more files than the check reads: {unread} not read" if unread else unseen[0]
            return told(("production.deploy", f"{said[:110]} [{why}]"[:200],
                         {"tool": tool, "command": cmd, "unread": unread, "unseen": unseen}))
        return told(first)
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


SCRIPTS_MOST = 24_000        # characters of script text sent with a stopped command; more than this is said, not sent in part


def scripts_of(tool: str, tool_input: dict) -> tuple[list[dict], bool]:
    """(the script files a stopped command runs, each with its text, whether some of it is missing). Read after
    `classify`, which leaves the folders and the variables of the command set. A script that cannot be read here (it
    is on another machine, or not written yet) is not among them, and nothing says it is missing: whoever is shown the
    command sees that it runs one."""
    cmd = tool_input.get("command") if isinstance(tool_input, dict) else None
    cmd = " ".join(str(c) for c in cmd) if isinstance(cmd, list) else cmd
    if not isinstance(cmd, str) or tool.lower().startswith("mcp__") or tool.lower() == "apply_patch":
        return [], False
    read: list = []
    _READ.set(read)
    _RAN.set([])
    _OPEN.set(True)
    try:
        _texts(cmd, posix=tool.lower() == "bash" or (os.name != "nt" and tool.lower() != "powershell"))
    finally:
        _READ.set(None)
        _RAN.set(None)
        _OPEN.set(False)
    read += [p for p in (_PATCHES.get() or []) if p not in read]        # a patch that changes one of his files
    if sum(len(text) for _, text in read) > SCRIPTS_MOST or any(len(text.encode("utf-8", "replace")) >= SCRIPT_MAX for _, text in read):
        return [{"path": word[:300], "text": "", "sha": hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()} for word, text in read][:40], True
    return [{"path": word[:300], "text": text} for word, text in read], False


def request_of(tool: str, tool_input: dict, cwd: str = "") -> dict | None:
    """What the console is told of a call the check stops, or None for one it lets run. The hook sends this when the
    call is made; `sut allow` sends the same of a step that is still to come, so that the two are known as one."""
    if isinstance(tool_input, dict) and cwd:
        tool_input = {**tool_input, "_cwd": cwd}
    hit = classify(tool, tool_input)
    if not hit:
        return None
    typ, summary, detail = hit
    scripts, cut = scripts_of(tool, tool_input)
    return {"type": typ, "summary": summary, "detail": detail, "fingerprint": fingerprint(typ, detail),
            "job": os.environ.get("NG_NEXT_SUTRADHAR_JOB", ""), "cwd": cwd, "scripts": scripts, "scripts_cut": cut}


def fingerprint(typ: str, detail: dict) -> str:
    return hashlib.sha256((typ + "\n" + json.dumps(detail, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()


def offline_verdict(typ: str, kinds: list | None = None) -> dict:
    """The server cannot be asked. A type the owner has set to never ask still runs;
    everything else waits. A command that holds several kinds of act runs only if he set every one of them so."""
    from . import local, settings
    if os.environ.get("NG_NEXT_SUTRADHAR_REVIEW") == "1":       # a review never acts, whatever a rule says
        return {"allow": False, "reason": f"BLOCKED by Sutradhar: this is a '{typ}' action, and a review never acts. "
                                          "Say in your review that you could not check it."}
    f = local.working_copy() / "gate-rules.json"
    rules = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    every = [typ, *[k for k in (kinds if isinstance(kinds, list) else []) if isinstance(k, str) and k != typ]]
    if all((rules.get(k) or rules.get(k.split(".")[0])) == "never ask" for k in every):
        return {"allow": True}
    typ = next(k for k in every if (rules.get(k) or rules.get(k.split(".")[0])) != "never ask")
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
    asked = request_of(call.get("tool_name", ""), tool_input, str(call.get("cwd") or ""))
    if not asked:
        trace(call.get("tool_name", ""), "", "ran")
        return 0
    typ = asked["type"]
    from .client import ApiError, Client, Offline
    try:
        v = Client().call("POST", "/api/gate/check", asked, timeout=15)
    except Offline:
        v = offline_verdict(typ, (asked.get("detail") or {}).get("kinds"))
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
