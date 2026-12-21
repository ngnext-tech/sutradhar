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
import posixpath
import re
import contextvars
import fnmatch
import glob
import shlex
import sys
import tempfile
import textwrap
import threading
import time
import unicodedata

try:                                    # the reader of patterns that Python's own `re` is built on
    from re import _constants as _sre_names, _parser as _sre_parse
except ImportError:
    try:                                # before Python 3.11
        import sre_constants as _sre_names
        import sre_parse as _sre_parse
    except ImportError:                 # a Python that has neither: every pattern is then asked as it was before (`_Ready`)
        _sre_names = _sre_parse = None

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
                           r"|\bservice\s+\S+\s+(restart|stop|start)\b|(^|[;&|(]\s*)(sudo\s+)?(reboot|shutdown|poweroff|halt)(\s|$)"
                           r"|(^|[;&|(]\s*)(sudo\s+)?(?:tel)?init\s+[016](\s|$)"
                           # a whole machine stopped, restarted or removed by a word of another program (1.3.0)
                           r"|\bsystemctl\s+(?:-\S+\s+)*(?:reboot|soft-reboot|poweroff|halt|kexec|rescue|emergency)\b"
                           r"|\bvirsh\s+(?:-\S+\s+(?:\S+:\S+\s+)?)*(?:shutdown|destroy|reboot|reset|undefine)\b"
                           r"|\bonevm\s+(?:poweroff|reboot|shutdown|stop|suspend|undeploy|terminate)\b"
                           r"|\bvboxmanage(?:\.exe)?[\"']?\s+(?:controlvm\s+\S+\s+(?:poweroff|reset|acpipowerbutton|savestate)|unregistervm)\b"
                           r"|\b(?:qm|pct)\s+(?:stop|shutdown|reboot|reset|destroy)\s|\b(?:lxc|incus|multipass)\s+(?:stop|restart|delete)\b"
                           r"|\badb\s+(?:-\S+\s+\S+\s+)?reboot\b"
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


@functools.lru_cache(maxsize=32768)
def _verb_first(text: str) -> tuple[str, ...]:
    """The other readings of a piece: each program in it with the options before its verb taken out. Kept for the
    pieces last asked about: each line of a file the check reads is asked about once for every kind of act. With
    room for 4,096, a command that made the check read 12,000 lines worked the readings of each line out again for
    each kind, four of the eleven seconds it then took (18 Dec 2026)."""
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
    soft = _ready(SOFT.pattern, SOFT.flags)
    more_readings = [SOFT.sub(r"\1", t) if soft.may(_small(t)) else t for t in (text, *out)]
    return tuple(t for t in dict.fromkeys((*out, *more_readings)) if t != text)[:200]


# How a pattern is asked of a piece since 18 Dec 2026. Until then every pattern was run over every piece, and over
# every line of every file read, once for each type and again for each other reading of the piece. A command that
# copies files makes the check read up to 200 files: one real command made it judge 10 MB of text, a quarter of a
# million pieces, and it answered after two minutes where it stops itself after 22 seconds and the call is not run.
# The answer is the same as before, piece for piece (`re.search` decides wherever a pattern can be in a piece at
# all); what changed is how much work reaches `re.search`:
#   - a pattern cannot be in a text that holds none of certain plain strings (`git push` needs "push"). They are read
#     off the pattern itself (`_needed`), never listed by hand, and a text is asked for them first;
#   - a long piece (a whole file that cannot be split into commands) is asked one alternative of a pattern at a time,
#     and only the alternatives whose every needed string it holds (`_Ready.found`);
#   - each different piece is asked once for all types while one call is judged (`_said`).
_ONCE = contextvars.ContextVar("gate_once", default=None)       # what one call of classify has worked out already
LONG = 1024              # a piece longer than this is asked one alternative of a pattern at a time
_BOTH = re.I | re.S       # how every pattern of SHELL is read: either case, and a dot takes a line end too
_OPS = {name: getattr(_sre_names, name, None) for name in
        ("LITERAL", "NOT_LITERAL", "ANY", "IN", "GROUPREF", "SUBPATTERN", "BRANCH", "MAX_REPEAT", "MIN_REPEAT",
         "POSSESSIVE_REPEAT", "ATOMIC_GROUP", "ASSERT", "ASSERT_NOT", "AT", "GROUPREF_EXISTS")}


def _needed(seq) -> list[list[str]]:
    """Of a pattern as Python's `re` has read it (or a run of its parts): lists of plain strings, of EACH of which a
    text the pattern is found in holds at least one, whatever the case of its letters. Only what must be matched and
    takes up text counts: a run of plain characters; a group; a choice, when every way through it needs something (one
    list: the best of each way); a repeat that happens at least once. Everything else (a set of characters, a look
    ahead or behind, an optional part) adds nothing, so a list is never wrong, only shorter than it could be."""
    found: list[list[str]] = []
    run = ""
    for op, av in seq:
        if op is _OPS["LITERAL"]:
            run += chr(av)
            continue
        if run:
            found.append([run])
            run = ""
        if op is _OPS["SUBPATTERN"]:
            if not av[1] and not av[2]:                         # (a group that changes how letters are read is not followed)
                found += _needed(av[3])
        elif op is _OPS["BRANCH"]:
            each = [_best(_needed(alt)) for alt in av[1]]
            if all(each):
                found.append([w for e in each for w in e])
        elif op in (_OPS["MAX_REPEAT"], _OPS["MIN_REPEAT"], _OPS["POSSESSIVE_REPEAT"]) and op is not None:
            if av[0] >= 1:
                found += _needed(av[2])
        elif op is _OPS["ATOMIC_GROUP"] and op is not None:
            found += _needed(av)
    if run:
        found.append([run])
    return found


def _best(found: list[list[str]]) -> list[str] | None:
    """The one list that tells most: the one whose shortest string is longest; of two such, the shorter list."""
    return max(found, key=lambda ws: (min(len(w) for w in ws), -len(ws))) if found else None


def _usable(words: list[str]) -> bool:
    return all(len(w) >= 2 and w.isascii() for w in words)


def _behind(seq) -> int | None:
    """How many characters before the place where it is tried a pattern can look at: the edge of a word or of the text
    looks at one, a look behind at as many as it is wide. None: no bound is known (then nothing is concluded from it)."""
    most = 0
    for op, av in seq:
        if op is None:
            return None
        if op in (_OPS["LITERAL"], _OPS["NOT_LITERAL"], _OPS["ANY"], _OPS["IN"], _OPS["GROUPREF"]):
            continue
        if op is _OPS["AT"]:
            inner = [1]
        elif op is _OPS["SUBPATTERN"]:
            inner = [_behind(av[3])]
        elif op is _OPS["BRANCH"]:
            inner = [_behind(alt) for alt in av[1]]
        elif op in (_OPS["MAX_REPEAT"], _OPS["MIN_REPEAT"], _OPS["POSSESSIVE_REPEAT"]):
            inner = [_behind(av[2])]
        elif op is _OPS["ATOMIC_GROUP"]:
            inner = [_behind(av)]
        elif op is _OPS["GROUPREF_EXISTS"]:
            inner = [_behind(alt) for alt in av[1:] if alt is not None]
        elif op in (_OPS["ASSERT"], _OPS["ASSERT_NOT"]):
            inner = [_behind(av[1])]
            if av[0] < 0 and inner[0] is not None:              # a look behind: as far back as it is wide, and what it looks at from there
                wide = av[1].getwidth()[1]
                inner = [inner[0] + wide if wide <= 4096 else None]
        else:
            return None                 # (a part this does not know)
        if any(x is None for x in inner):
            return None
        most = max(most, *inner)
    return most


def _leads(seq) -> list[str] | None:
    """The plain strings a pattern must begin with, when it can begin with nothing else: what takes up no text before
    them (the edge of a word, a look ahead or behind) is passed over, and a run of plain characters goes on into a
    group, a choice or a repeat that follows it at once (`-(?:X|-request)` begins with "-X" or with "--request").
    None when it can begin another way."""
    run = ""
    for op, av in seq:
        if op is _OPS["LITERAL"]:
            run += chr(av)
            continue
        if not run and op in (_OPS["AT"], _OPS["ASSERT"], _OPS["ASSERT_NOT"]):
            continue
        more = None
        if op is _OPS["SUBPATTERN"]:
            more = _leads(av[3]) if not av[1] and not av[2] else None
        elif op is _OPS["BRANCH"]:
            each = [_leads(alt) for alt in av[1]]
            more = [w for e in each for w in e] if all(each) else None
        elif op in (_OPS["MAX_REPEAT"], _OPS["MIN_REPEAT"]) and op is not None and av[0] >= 1:
            more = _leads(av[2])
        if more:
            return [run + w for w in more]
        break
    return [run] if run else None


def _carried(text: str, other: str) -> int | None:
    """Where in another reading of a piece the piece's own text goes on: the reading's first `n` characters are new
    (`git push` put before the rest), and from there to its end it is the end of the piece, letter for letter. None
    when that is not so for any n up to 64."""
    for n in range(65):
        k = len(text) - (len(other) - n)
        if k >= 0 and text[k:k + 24] == other[n:n + 24] and text[k:] == other[n:]:
            return n
    return None


_ASCII: list = []                       # each ASCII character as a pattern that ignores case: made when first needed
_AS_ASCII: dict[int, str] = {}          # a character beyond ASCII that `re` takes for an ASCII one when case is ignored
_ASKED: set = set()                     # the characters beyond ASCII that `re` was asked about
_ASKING = threading.Lock()              # one thread at a time asks `re` about a character (the console judges in several)


def _small(text: str) -> str:
    """A text as it is asked for a plain string: in small letters. Which characters count as the same letter when
    case is ignored is `re`'s to say, since its answer is what this stands in front of: a character beyond ASCII is
    asked of `re` itself, once, whether it takes it for an ASCII character (the long s for s, the Kelvin sign for k),
    and is written as that one. So a string a pattern would match here in any case stands here in small letters."""
    if text.isascii():
        return text.lower()
    beyond = {ord(ch) for ch in set(text) if ch > "\x7f"}
    if not beyond <= _ASKED:
        # (under a lock, and a character is marked as asked only after its answer is kept: two threads that asked at
        # the same moment could leave a character marked as asked with no answer, and a pattern was then missed)
        with _ASKING:
            if not _ASCII:
                _ASCII.extend([(chr(n), re.compile(re.escape(chr(n)), re.I)) for n in range(32, 127)])
            for n in beyond - _ASKED:
                same = next((plain for plain, one in _ASCII if one.fullmatch(chr(n))), None)
                if same is not None:
                    _AS_ASCII[n] = same
                _ASKED.add(n)
    return (text.translate(_AS_ASCII) if any(n in _AS_ASCII for n in beyond) else text).lower()


class _Held:
    """A list of plain strings of which a text must hold one."""
    __slots__ = ("words",)

    def __init__(self, words: list[str]):
        self.words = tuple(sorted({w.lower() for w in words}))

    def held(self, low: str, seen: dict | None = None) -> bool:
        """`low`: the text in small letters (`_small`). `seen`: for a long text, what was already asked of it (string
        -> held or not), so that each string is looked for in it once, whichever patterns need it."""
        if seen is None:
            for w in self.words:
                if w in low:
                    return True
            return False
        for w in self.words:
            had = seen.get(w)
            if had is None:
                had = seen[w] = w in low
            if had:
                return True
        return False


def _cut(pattern: str) -> list[str] | None:
    """A pattern cut at each `|` that stands outside every bracket: the pattern is in a text when one of the cuts is.
    None when it is not cut: there is one cut only, or the pattern names a group by its number or name, sets how it
    or a part of it is read from inside, or holds a remark (a cut read alone could then mean something else)."""
    if re.search(r"\\[1-9]|\(\?P=|\(\?\(|\(\?[aiLmsux-]+[):]|\(\?#", pattern):
        return None
    parts, depth, i, start, n = [], 0, 0, 0, len(pattern)
    while i < n:
        c = pattern[i]
        if c == "\\":
            i += 2
            continue
        if c == "[":                                            # a set of characters: to its closing bracket
            i += 1
            if pattern[i:i + 1] == "^":
                i += 1
            if pattern[i:i + 1] == "]":
                i += 1
            while i < n and pattern[i] != "]":
                i += 2 if pattern[i] == "\\" else 1
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif c == "|" and depth == 0:
            parts.append(pattern[start:i])
            start = i + 1
        i += 1
    parts.append(pattern[start:])
    return parts if len(parts) > 1 and depth == 0 else None


class _Ready:
    """A pattern made ready once: itself; the lists of strings of each of which a text it is in holds one; how far
    back it can look; and, for a long text, each of its alternatives with the lists that one needs. A pattern `re`'s
    reader cannot take apart is asked as it always was."""
    __slots__ = ("pattern", "flags", "whole", "needs", "behind", "parts", "joined")

    def __init__(self, pattern: str, flags: int):
        self.pattern, self.flags = pattern, flags
        self.whole = re.compile(pattern, flags)
        self.parts = None               # made when a long text first needs them; False: the pattern is not cut
        self.joined: dict = {}          # some of the alternatives as one pattern, made when first asked for
        try:
            read = _sre_parse.parse(pattern, flags)
            self.needs = [_Held(ws) for ws in _needed(read) if _usable(ws)]
            self.behind = _behind(read)
        except Exception:               # noqa: BLE001
            self.needs, self.behind = [], None

    def alternatives(self):
        """(the alternatives that can begin only with certain words: how each is tried at a place, what it needs,
        those words; the other alternatives: each one's text, what it needs). False when the pattern is not cut."""
        if self.parts is None:
            try:
                placed, loose = [], []
                for cut in (None if self.flags & re.X else _cut(self.pattern)) or ():
                    read = _sre_parse.parse(cut, self.flags)
                    needs = [_Held(ws) for ws in _needed(read) if _usable(ws)]
                    leads = _leads(read)
                    if leads and _usable(leads):
                        placed.append((re.compile(cut, self.flags).match, needs, tuple(sorted({w.lower() for w in leads}))))
                    else:
                        loose.append((cut, needs))
                self.parts = (placed, loose) if placed or loose else False
            except Exception:           # noqa: BLE001
                self.parts = False
        return self.parts

    def may(self, low: str, seen: dict | None = None) -> bool:
        """False: the text (in small letters) lacks a string the pattern needs, so the pattern is not in it."""
        for need in self.needs:
            if not need.held(low, seen):
                return False
        return True

    def starts(self, text: str, within: int) -> bool:
        """Whether the pattern is found in the text beginning at one of its first `within` places."""
        tried = self.whole.match
        for at in range(min(within, len(text) + 1)):
            if tried(text, at):
                return True
        return False

    def found(self, text: str, low: str, seen: dict | None = None) -> bool:
        """Whether the pattern is in the text: what `re.search` says, asked the short way first. `low`: _small(text)."""
        for need in self.needs:
            if not need.held(low, seen):
                return False
        if len(text) > LONG and len(low) == len(text):          # (a place in `low` is then the same place in the text)
            parts = self.alternatives()
            if parts:
                return self._found_in_long(text, low, seen, *parts)
        return self.whole.search(text) is not None

    def _found_in_long(self, text: str, low: str, seen: dict | None, placed: list, loose: list) -> bool:
        """A long text, asked one alternative at a time, and only the alternatives whose every needed string it
        holds. No more is done than `re.search` over the whole pattern does: it tries every alternative at every
        place, in the order of the places, and stops at the first that fits. Here the alternatives that can begin
        in more than one way are searched as one pattern, which is that search with the other alternatives left out;
        and the ones that can begin only with certain words are tried where those words stand, also in the order of
        the places (stretch by stretch, each four times the one before), so that one which fits early is come to
        before another has been tried at every later place. (Tried one alternative after the other over the whole
        text, a text that fitted a late alternative at its start and held thousands of places where an earlier one
        begins and runs to the end took 29 seconds where the whole pattern had answered at once.)"""
        searched = tuple(k for k, (cut, needs) in enumerate(loose) if all(need.held(low, seen) for need in needs))
        if searched:
            one = self.joined.get(searched)
            if one is None:
                one = self.joined[searched] = re.compile("|".join(loose[k][0] for k in searched), self.flags)
            if one.search(text):
                return True
        tried = [(match, leads) for match, needs, leads in placed if all(need.held(low, seen) for need in needs)]
        if tried:
            lo, hi, n = 0, 1024, len(low)
            while lo < n:
                places = []
                for k, (match, leads) in enumerate(tried):
                    for lead in leads:
                        end = hi + len(lead) - 1                # (the word begins before `hi`)
                        at = low.find(lead, lo, end)
                        while at >= 0:
                            places.append((at, k))
                            at = low.find(lead, at + 1, end)
                places.sort()
                for at, k in places:
                    if tried[k][0](text, at):
                        return True
                lo, hi = hi, hi * 4
        return False


@functools.lru_cache(maxsize=None)
def _ready(pattern: str, flags: int) -> _Ready:
    return _Ready(pattern, flags)


def _in(pattern: str, flags: int, text: str) -> bool:
    """Whether a pattern is in a text, as `re.search` says."""
    return _ready(pattern, flags).found(text, _small(text), {} if len(text) > LONG else None)


def _readings(text: str, low: str) -> tuple[str, ...]:
    """`_verb_first`, worked out only for a piece that holds a string one of its two patterns needs: without a
    program that takes its verb after options, and without a `git` verb with a quiet option, there are none."""
    seen = {} if len(text) > LONG else None
    if not any(_ready(p.pattern, p.flags).may(low, seen) for p in (WITH_VERBS, SOFT)):
        return ()
    return _verb_first(text)


def says(pattern: str, text: str, flags: int = _BOTH):
    """Whether a pattern of SHELL is in a piece, also when options stand between a program and its verb."""
    return _in(pattern, flags, text) or next((True for t in _readings(text, _small(text)) if _in(pattern, flags, t)), None)


_SHELL_WAS: tuple = ((), ())            # (SHELL's entries as they stood, each one's pattern made ready)


def _shell_ready() -> tuple:
    """Each pattern of SHELL made ready, in SHELL's order; made again when SHELL no longer holds the same entries."""
    global _SHELL_WAS
    was, ready = _SHELL_WAS
    if len(was) != len(SHELL) or any(a is not b for a, b in zip(was, SHELL)):
        ready = tuple(_ready(pat, _BOTH) for _, pat in SHELL)
        _SHELL_WAS = (tuple(SHELL), ready)
    return ready


def _said(text: str) -> frozenset:
    """The place in SHELL of every pattern a piece says (`says`, for all of them at once). While one call is judged
    the answer is kept: the same piece comes again as a line of a script, and under each type."""
    once = _ONCE.get()
    kept = once["said"] if once is not None else None
    if kept is not None and text in kept:
        return kept[text]
    ready = _shell_ready()
    low = _small(text)
    seen = {} if len(text) > LONG else None
    kinds = [k for k, r in enumerate(ready) if r.found(text, low, seen)]
    for t in _readings(text, low) if len(kinds) < len(ready) else ():
        # Another reading of a long piece is a few new characters and then the rest of the piece as it stands
        # (`_carried`). A pattern that is not in the piece can be in such a reading only where the new characters are
        # in its reach: beginning among them, or so close behind them that it still looks back at them (`_behind`).
        # Tried at those places alone, the answer is what `re.search` gives over the whole reading. Until 18 Dec 2026
        # the whole reading was searched: 300,000 characters once more for each program named in a file.
        new = _carried(text, t) if len(t) > LONG else None
        t_low = t_seen = None
        for k, r in enumerate(ready):
            if k in kinds:
                continue
            if new is not None and r.behind is not None:
                if r.starts(t, new + r.behind):
                    kinds.append(k)
                continue
            if t_low is None:
                t_low, t_seen = _small(t), {} if len(t) > LONG else None
            if r.found(t, t_low, t_seen):
                kinds.append(k)
    out = frozenset(kinds)
    if kept is not None:
        kept[text] = out
    return out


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
    # the records of a release (1.3.5): a commit's proof, and that it answered on staging. Only the scripts that saw
    # those things write them; in a state folder kept somewhere of its own a record is known by its name, the full
    # commit id in one of the two folders (the folder's bare name is too common a word to go by)
    r"|[\\/](proved|staged)[\\/]+[0-9a-f]{40}\.json"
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
    return _data_protected(os.environ.get("NG_NEXT_SUTRADHAR_DATA", ""), os.environ.get("NG_NEXT_SUTRADHAR_WORKING_COPY", ""))


@functools.lru_cache(maxsize=16)
def _data_protected(data_folder: str, copy_folder: str) -> re.Pattern | None:
    """(made once for each pair of folders: it was made again for every piece asked about, a quarter of a million times
    for one command)"""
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
    data = folder(data_folder)
    if data:
        out.append(data + r"([\\/]+\.)*[\\/]+(working-copy[\\/]+)?" + owned)
    copy = folder(copy_folder)          # a working copy kept elsewhere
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
    low = _small(text)
    seen = {} if len(text) > LONG else None
    return _ready(PROTECTED.pattern, PROTECTED.flags).found(text, low, seen) or bool(
        extra and _ready(extra.pattern, extra.flags).found(text, low, seen))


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


_GAPS = re.compile(r"[ \t\r\n]+")


def _words(text: str) -> list[str]:
    """A command's words as `shlex.split` gives them (it raises ValueError where that does). Each command was split
    four times over, letter by letter. While one call is judged the words are kept; and a command with no quote and
    no backslash in it is cut at its spaces, tabs and line ends, which is all `shlex.split` does with such a one."""
    once = _ONCE.get()
    kept = once["words"] if once is not None else None
    had = kept.get(text) if kept is not None else None
    if had is None:
        if "'" not in text and '"' not in text and "\\" not in text:
            had = tuple(w for w in _GAPS.split(text) if w)
        else:
            had = tuple(shlex.split(text, posix=True))
        if kept is not None:
            kept[text] = had
    return list(had)


def _set_before(text: str) -> list[tuple[str, str]]:
    """(name, value) of each variable one command sets: for the program it runs ("PAGER=x git log", "env PAGER=x git
    log", "sudo -u a PAGER=x git log"), for what follows ("PAGER=x", "export PAGER=x", cmd's "set PAGER=x").
    Raises ValueError if the command cannot be read."""
    out, tok, wrapper = [], _words(text), ""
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


_SPLITS = re.compile(r"['\"\\;&|\n]")
_IN_DOUBLE = re.compile(r"[\"\\]")


def _split(cmd: str) -> list[list[str]]:
    """The command as pipelines, each a list of its commands. Quotes are respected.
    Raises ValueError if a quote is left open."""
    pipelines, pipe, cur, i, n = [], [], [], 0, len(cmd)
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
    # (until 18 Dec 2026 every character was looked at by itself; a file of 260,000 characters read as a script took
    # a third of a second here. Now from one character that can mean something to the next, the same rules as before.)
    while i < n:
        m = _SPLITS.search(cmd, i)
        if not m:
            cur.append(cmd[i:])
            break
        j = m.start()
        if j > i:
            cur.append(cmd[i:j])
        c = cmd[j]
        if c == "'":                                            # to the closing quote: nothing in between means anything
            k = cmd.find("'", j + 1)
            if k < 0:
                raise ValueError("open quote")
            cur.append(cmd[j:k + 1])
            i = k + 1
        elif c == '"':                                          # to the closing quote: a backslash takes the next character along
            k = j + 1
            while True:
                q = _IN_DOUBLE.search(cmd, k)
                if not q:
                    raise ValueError("open quote")
                if cmd[q.start()] == '"':
                    k = q.start()
                    break
                k = q.start() + 2
            cur.append(cmd[j:k + 1])
            i = k + 1
        elif c == "\\":
            cur.append(cmd[j:j + 2])
            i = j + 2
        elif cmd[j:j + 2] in ("&&", "||"):
            end_pipe()
            i = j + 2
        elif c in ";\n" or (c == "&" and cmd[j - 1:j] != ">" and cmd[j + 1:j + 2] != ">"):
            end_pipe()
            i = j + 1
        elif c == "|":
            end_cmd()
            i = j + 1
        else:                                                   # an & beside a > belongs to a redirection
            cur.append(c)
            i = j + 1
    end_pipe()
    return pipelines


def _simple(text: str) -> tuple[str, list[str]]:
    """(program, arguments) of one command, with assignments, wrappers and the program's
    folder taken off. Raises ValueError if it cannot be read."""
    tok = _words(text)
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
    if "<<" not in cmd:
        return cmd, []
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
        tok = _words(written)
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


# What may stand before the program of a command, and what keeps a command for later (18 Dec 2026). The patterns of
# SHELL that want their program at the start of a command (a delete, a reboot, a model CLI signed in or updated, the
# switch script), and every reading that asks which program a command runs (a shell and its -c, ssh, a script file),
# took the first word of a command for its program. Where something else stood first, nothing was seen at all, whatever
# the command did: `clean() { rm -rf x; }; clean`, `2>/dev/null rm -rf x`, `case $1 in clean) rm -rf x ;; esac`. Nor
# was a command kept for later by `trap` or under an `alias`, nor one read out of a here-string into a shell by another
# program (`cat <<< 'rm -rf x' | bash`). Found by asking the check as released in 1.2.3: 90 of 103 such forms were
# not asked about. Each is now read once more with its program first, as commands of its own, beside the reading
# there was: nothing that was asked about before is read more kindly.
FRONT_WORDS = ("then", "do", "else", "elif", "if", "while", "until", "!", "{")
A_NAME = r"[^\s;&|<>(){}'\"$`=\\]+"
FUNCTION_HEAD = re.compile(r"function\s+" + A_NAME + r"(?:\s*\(\s*\))?(?=\s|$)|" + A_NAME + r"\s*\(\s*\)")
REDIRECTION = re.compile(r"\d*(?:<<<|<<-?|<>|<&|>>|>&|>\||<|>)|&>>?")
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
CASE_IN = re.compile(r"\s+in(?=\s|$)")
OPENED_BEFORE = re.compile(r"(?<!<)<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")     # a here-document's opening, not a here-string


def _word_end(text: str, i: int) -> int:
    """Where the word of a shell command that starts at position i ends: what stands in quotes, in $( ) and in <( )
    is part of it."""
    n = len(text)
    while i < n:
        m = A_WORD.match(text, i)
        if m:
            i = m.end()
        elif text[i] == "(" and text[i - 1:i] == "$":
            i = min(n, _closing(text, i + 1) + 1)
        elif text[i] in "<>" and text[i + 1:i + 2] == "(":
            i = min(n, _closing(text, i + 2) + 1)
        else:
            break
    return i


def _arm(text: str, i: int) -> int:
    """Where the name of an arm of `case` ends that starts at position i (`clean)`, `(clean)`, `*)`): just after its
    closing bracket, which a space or the end follows. -1 if no such name stands there."""
    j = i + 1 if text[i:i + 1] == "(" else i
    k = _word_end(text, j)
    if k > j and text[k:k + 1] == ")" and (k + 1 >= len(text) or text[k + 1].isspace()):
        return k + 1
    return -1


def _front(one: str) -> tuple[str, bool]:
    """(one command with its program first, whether anything stood before the program). Taken off: the head of a
    function (`name() {`, `function name {`), the opening of `case` and the name of an arm (`case $1 in clean)`). Put
    behind the command's words: each redirection that stands before the program, also behind `sudo` and its like
    (`2>/dev/null rm x`, `> log sudo rm x`, `sudo 2>/dev/null rm x`, `<<< 'text' bash`). The words `then`, `do`, `{`
    and their like may stand among them and are dropped; a variable set for the program, and `sudo` and its like with
    their options, stay where they are. "" when nothing is left to run (`> file`, `case $1 in`, an arm's name alone)."""
    i, n = 0, len(one)
    kept, moved, found, wrapper = [], [], False, ""
    while i < n and one[i] in " \t\n":
        i += 1
    # (the name of an arm stands only where a command begins: after the `;;` of the arm before it, where the command
    # is cut, or after `case ... in`, below)
    k = _arm(one, i) if i < n else -1
    if k > 0:
        i, found = k, True
    for _ in range(64):
        while i < n and (one[i] in " \t\n" or one.startswith("\\\n", i)):
            i += 2 if one[i] == "\\" else 1
        if i >= n or one.startswith(("<(", ">("), i):
            break
        m = REDIRECTION.match(one, i)
        if m:
            j = m.end()
            while j < n and one[j] in " \t":
                j += 1
            k = _word_end(one, j)
            if k == j:
                break
            moved.append(one[i:k])
            i, found = k, True
            continue
        m = None if wrapper else FUNCTION_HEAD.match(one, i)
        if m:                                           # (before the rest: a function may be named `time` or `sudo`)
            i, found = m.end(), True
            continue
        if one[i] == "(" and one[i + 1:i + 2] != "(":
            i += 1
            continue
        w = _word_end(one, i)
        word = one[i:w]
        if not word:
            break
        if wrapper:
            # the words of `sudo` and its like, as `_simple` passes over them
            if word.startswith("-") or ASSIGNMENT.match(word) or (wrapper == "timeout" and re.fullmatch(r"[\d.]+[smhd]?", word)):
                kept.append(word)
                i = w
                if word in WRAPPERS[wrapper]:
                    j = w
                    while j < n and one[j] in " \t":
                        j += 1
                    k = _word_end(one, j)
                    if k > j and not REDIRECTION.match(one, j):
                        kept.append(one[j:k])
                        i = k
                continue
        m = ASSIGNMENT.match(one, i)
        if m:
            k = _word_end(one, m.end())
            if k < n and not one[k].isspace():
                break                                   # (`list=(a b)`, and whatever else is no plain value)
            kept.append(one[i:k])
            i = k
            continue
        name = re.split(r"[\\/]", word.strip("'\""))[-1].lower().removesuffix(".exe")
        if name in WRAPPERS:
            kept.append(word)
            i, wrapper = w, name
            continue
        if wrapper:
            break
        if word in FRONT_WORDS:
            i = w
            continue
        if word == "case":
            j = w
            while j < n and one[j] in " \t":
                j += 1
            k = _word_end(one, j)
            m = CASE_IN.match(one, k) if k > j else None
            if not m:
                break
            i = m.end()
            while i < n and one[i] in " \t\n":
                i += 1
            k = _arm(one, i) if i < n else -1
            if k < 0:
                return "", True                         # `case $1 in`, and an arm of several names, cut at its `|`
            i, found = k, True
            continue
        break
    if not found:
        return one, False
    rest = one[i:].strip()
    return (" ".join([*kept, rest, *moved]) if rest else ""), True


def _not_first(pipe: list[str]) -> list[str]:
    """The command lines to read beside one pipeline of a POSIX shell, each as commands of its own. The pipeline with
    each command's program first, where something stood before one (`_front`). Else what it keeps for later or hands
    on: the command `trap` is given for a signal or the end of the shell, the value of each name `alias` sets, and a
    here-string that a program reads before one of the pipeline that runs what it reads (`cat <<< 'rm -rf x' | bash`).
    A kept command is read when it is kept, whether or not the command goes on to call it."""
    fronts = [_front(one) for one in pipe]
    if any(found for _, found in fronts):
        plain = [text for text, _ in fronts if text.strip()]
        return [" | ".join(plain)] if plain else []
    try:
        parts = [_simple(one) for one in pipe]
    except ValueError:
        return []
    lines = []
    for prog, args in parts:
        if prog == "trap":
            words = args[1:] if args[:1] == ["--"] else args
            # (`trap - EXIT` and `trap '' INT` keep nothing; `trap -p` and `trap -l` list; `trap 2 3` is the old way
            # to take traps off)
            if len(words) > 1 and words[0].strip() and not words[0].startswith("-") and not words[0].isdigit():
                lines.append(words[0])
        elif prog == "alias":
            lines += [a.split("=", 1)[1] for a in args if not a.startswith("-") and "=" in a[1:] and a.split("=", 1)[1].strip()]
    fed = [k for k, (prog, args) in enumerate(parts) if _takes_commands(prog, args)]
    for one in pipe[:fed[-1]] if fed else []:
        for word in HERE_STRING.findall(one):
            lines.append(re.sub(r"\\(.)", r"\1", word[1:-1]) if word[:1] == '"' else word.lstrip("$").strip("'"))
    return lines


def _behind_takes(head: str) -> bool:
    """Whether the line that opens a here-document hands it to a program that runs what it reads, where that program
    is not the first word of its command: it stands behind a redirection (`2>/dev/null bash <<EOF`, `> run.log 2>&1
    bash -s <<EOF`), or the here-document stands before it (`<<EOF bash`)."""
    before, _, after = head.partition("<<")
    opened = HEREDOC.match("<<" + after)
    if not opened or before.endswith("<"):
        return False
    rest = ("<<" + after)[opened.end():].split("\n", 1)[0]
    try:
        one = next((c for pipe in _split(before + " <<\x05 " + rest) for c in pipe if "\x05" in c), "")
        plain, found = _front(one)
        return found and bool(plain) and _takes_commands(*_simple(plain))
    except ValueError:
        return False


def _acts(raw: str) -> str:
    """What of a POSIX shell command the shell itself acts on. Text in single quotes is taken out whole; of text in
    double quotes only the start of a command substitution is kept ($( or a backtick), which runs there too; a
    character after a backslash goes with it. A > inside quotes redirects nothing, and a word there is no command
    (0.9.89: a note whose quoted words held "->" and the name of a script was asked about as if it ran the script).
    A quote left open, or $'...': the text as it is, so nothing is read more kindly than before."""
    if "$'" in raw or ("'" not in raw and '"' not in raw and "\\" not in raw):
        return raw                      # (with no quote and no backslash in it, all of it is what the shell acts on)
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
    if "$(" not in raw and "<(" not in raw and ">(" not in raw and "`" not in raw:
        return []                       # (each of them begins with one of these)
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
_TYPED = contextvars.ContextVar("gate_typed", default=None)     # text handed to a program that is no shell, if it may hold a delete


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


def _name_key(name: str) -> str:
    """One key for every spelling a disk may take as the same file name: capitals and small letters, the two ways of
    writing an accented letter, and a dot or a space at the end (Windows drops them). It only chooses where the disk
    is asked: two names with one key are not thereby the same file."""
    if not name.isascii():
        name = unicodedata.normalize("NFKD", unicodedata.normalize("NFKD", name).upper().casefold())
    return name.lower().rstrip(". ")


# Names Windows answers for in every folder, whatever the folder holds (`2>nul`): no listing shows them
DEVICE_NAMES = {"con", "prn", "aux", "nul", "conin$", "conout$", *(f"{p}{n}" for p in ("com", "lpt") for n in range(10))}


class _Folder:
    """A folder a copying command names, listed once, three levels down. Until 18 Dec 2026 each name looked for in it
    was a pattern of its own (`x`, `*/x`, `*/*/x`), and each pattern listed the folders again: one real command of 228
    words that named a folder holding 59,000 folders took two minutes, where the check stops itself after 22 seconds
    and the call is not run. What is found, and how each path is written, is what the patterns found. A folder whose
    name begins with a dot is not gone into. A name is still asked of the disk itself, but only where the listing
    shows a name the disk may take for it (`_name_key`); in a folder that could not be listed; and in every folder
    for a name a listing cannot answer for (`..`, a Windows short name with `~`, a name with a colon, and on Windows
    the names it answers for everywhere)."""

    def __init__(self, top: str):
        self.levels: list[list[tuple[str, list[str], bool]]] = []      # by depth: (folder under the top, its names, listed whole)
        under = [""]
        for depth in range(3):
            level, deeper = [], []
            for rel in under:
                names, whole = [], True
                try:
                    with os.scandir(os.path.join(top, rel) if rel else top) as found:
                        for entry in found:
                            names.append(entry.name)
                            try:
                                if depth < 2 and not entry.name.startswith(".") and entry.is_dir():
                                    deeper.append(os.path.join(rel, entry.name))
                            except OSError:
                                pass
                except OSError:
                    whole = False
                level.append((rel, names, whole))
            self.levels.append(level)
            under = deeper
        self.keyed: list[dict[str, list[tuple[str, str]]]] = []         # by depth: key of a name -> (folder, the name)
        for level in self.levels:
            keyed: dict[str, list[tuple[str, str]]] = {}
            for rel, names, _ in level:
                for name in names:
                    keyed.setdefault(_name_key(name), []).append((rel, name))
            self.keyed.append(keyed)

    def ending(self, top: str, depth: int, pattern: str) -> list[str]:
        """What `*.sh` finds at one depth: as a pattern does, no name that begins with a dot."""
        return [os.path.join(top, rel, name) for rel, names, _ in self.levels[depth]
                for name in fnmatch.filter([n for n in names if not n.startswith(".")], pattern)]

    def named(self, top: str, depth: int, name: str, written: str) -> list[str]:
        """What carries this name at one depth. `written` is the folder as the command writes it: a pattern with
        nothing to fill in gives its own text back, so at the top a path is written with it."""
        key = _name_key(name)
        if any(ch in name for ch in "*?["):
            # (a pattern reads a name with such a sign off the listing, and writes it as the listing does)
            return [os.path.join(top, rel, n) for rel, n in self.keyed[depth].get(key, ()) if fnmatch.filter([n], glob.escape(name))]
        if not key or "~" in name or ":" in name or (os.name == "nt" and key.split(".")[0].rstrip() in DEVICE_NAMES):
            rels = [rel for rel, _, _ in self.levels[depth]]
        else:
            rels = [rel for rel, _ in self.keyed[depth].get(key, ())] + [rel for rel, _, whole in self.levels[depth] if not whole]
        first = written if depth == 0 and not any(ch in written for ch in "*?[") else top
        # (each path once: two names in a folder may share a key, and a name with a drive in it is no path under the folder)
        return [p for p in dict.fromkeys(os.path.join(first, rel, name) for rel in rels) if os.path.lexists(p)]


def _sent_texts(ran: list[str], cmd: str = "") -> list[str]:
    """The text of each local file a copying command names, read once for the whole command. A word may be a file, a
    pattern the shell fills in (`*.sh`) or a folder; of a folder copied whole, the files in it (three levels down)
    that carry the name of a script the command runs are read. They are read once, here, and not for each script
    looked up: read for each, one command took a minute to judge and the check gave up on harmless work. A folder
    is listed once too (`_Folder`), and not for each name looked for in it.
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
    # `.` and `..` are no file's name on any disk, and every folder answers for both. Looked for as names, each
    # folder under the one a command named was found as a file, and beyond 500 at one depth they were counted as
    # copied and not read: a harmless `git -C .. status && scp one.md host: && ssh host ls` was asked about
    # (18 Dec 2026). A folder written as `..` is still a folder the command names: that is read from _SENT, below.
    wanted -= {".", ".."}
    files: list[tuple[str, str]] = []
    over = 0                            # files a pattern fits beyond the most that are listed for it

    guessed = _GUESSED.get() or ()

    sampled: set = set()                # files found by looking through a folder that is only a variable's value
    within: set = set()                 # files found by looking through any folder

    listed: dict[str, _Folder] = {}     # the folders listed for this command, by where they really are

    def some(pattern: str, most: int, word: str = "", inside: bool = False, found: list[str] | None = None) -> list[str]:
        """The files a pattern finds, `most` at most. What it finds beyond that is counted as copied and not read,
        unless the pattern is the check's own guess, or looks through a folder that stands in the command only as
        the value of a variable (`N=/work/big; scp "$N/a.py" host:`): such a folder is named, not copied. Counted, an
        ordinary copy of three files out of a large folder was asked about (found on a session's real commands). A
        folder that stands in the command as a word of its own (`scp -r pack host:`) is counted."""
        nonlocal over
        got = sorted(glob.glob(pattern) if found is None else found)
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
                        # (listed once for the command, however it is written: `..` and the same folder by its
                        # full path are one folder. `top` is the folder as a pattern writes it in what it finds.)
                        top = os.path.split(os.path.join(one, "*"))[0]
                        real = os.path.realpath(top)
                        if real not in listed:
                            listed[real] = _Folder(top)
                        for deep in range(3):
                            for suffix in ("*.sh", "*.bash", "*.zsh", "*.ksh"):
                                files += [(f, word) for f in some("", 200, word, True, listed[real].ending(top, deep, suffix))]
                        for name in sorted(wanted):
                            for deep in range(3):
                                files += [(f, word) for f in some("", 500, word, True, listed[real].named(top, deep, name, one))]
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
        try:
            key = os.path.normcase(os.path.realpath(path))
        except (OSError, ValueError):
            # The system shows the path and will not say where it leads: `/proc/1/cwd` for another user, on which
            # realpath raises PermissionError (it leaves alone only a path it cannot see at all). Until 18 Dec 2026
            # that ended the whole check, and a failed check stops the call. The path stands for itself: it is
            # opened below if it can be, and is no more than any file that cannot be read if it cannot.
            key = os.path.normcase(os.path.abspath(path))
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
    if "/" not in written and "\\" not in written:
        return ""                       # (no word of it is a path)
    try:
        return next((t for t in _words(written)
                     if re.split(r"[\\/]", t)[-1].lower().removesuffix(".exe") == prog and re.search(r"[\\/]", t)), "")
    except ValueError:
        return ""


# every way `printf` is told to end a line: a letter, an octal number, a hexadecimal one. An octal number has three
# digits at most in the format, and one more, a leading 0, in an argument printed with %b.
LINE_END = re.compile(r"\\(?:[nr]|01[25]|1[25](?![0-7])|x0[aAdD]|x[aAdD](?![0-9a-fA-F])|[uU]0*[aAdD](?![0-9a-fA-F]))")
LINE_END_B = re.compile(r"\\001[25]|" + LINE_END.pattern)


def _printed(args: list[str]) -> str:
    """What `printf FORMAT ARG...` prints, near enough to read it as commands: the format's line ends are line ends,
    each %s (or %b, %q, %d) takes the next argument, and the format is used again while arguments are left."""
    form = LINE_END.sub("\n", args[0]).replace("\\t", " ")
    rest, holes = list(args[1:]), len(re.findall(r"%[-0-9.]*[sbqd]", args[0]))
    if not holes:
        return form
    lines = []
    for _ in range(40):
        fill = iter(rest[:holes] + [""] * holes)
        # (`%b` prints the escapes in its argument too: a `\n` there ends a line, 1.3.0)
        lines.append(re.sub(r"%[-0-9.]*([sbqd])", lambda m: LINE_END_B.sub("\n", next(fill)) if m.group(1) == "b" else next(fill), form))
        rest = rest[holes:]
        if not rest:
            break
    return "".join(lines)


# A command written in the words of a program that starts another (18 Dec 2026). The command a program carries was
# read for a shell's -c, `docker exec`, `ssh`, `ip netns exec` and `eval`, and for no other program. Behind any other
# (`kubectl exec pod -- rm -rf x`, `chroot /mnt rm -rf x`, `su - postgres -c 'rm -rf x'`, `setsid reboot`) the line was
# matched whole, and a pattern of SHELL that wants its program at the start of a command (a delete, a reboot, a model
# CLI signed in) did not see it: asked of the check as released in 1.2.3, 476 of 938 such commands were not asked about.
#
# The names those patterns want at the start of a command. A word that is one of them, among the words of a program
# nobody listed below, may be the program it starts: that word and what follows it are read as a command of their own.
# (kept in step with SHELL by tests/test_check_carried.py)
BEGINS = {"rm", "rmdir", "unlink", "shred", "reboot", "shutdown", "poweroff", "halt", "claude", "codex", "grok"}
# Programs known to run the command that stands in their words. Where it begins is not worked out (an option may take
# the next word or not; a root, a host, a user or a box is named first): each of their first words is read as the start
# of one, so that a script run by its path, or a command no pattern names by its first word, is read as after `ssh`.
CARRIES = {"chroot", "nsenter", "unshare", "sshpass", "mosh", "su", "runuser", "sg", "setsid", "flock", "systemd-run",
           "systemd-nspawn", "lxc-attach", "busybox", "toybox", "pkexec", "gosu", "su-exec", "setpriv", "fakeroot",
           "strace", "ltrace", "watch", "script", "parallel", "wsl", "plink", "autossh", "torsocks", "proxychains",
           "proxychains4", "firejail", "bwrap", "unbuffer", "chronic", "taskset", "chrt", "numactl", "prlimit",
           "faketime", "eatmydata", "dumb-init", "tini", "xvfb-run", "dbus-run-session", "systemd-inhibit", "capsh",
           "daemonize", "start-stop-daemon"}
# Programs with verbs of their own, where such a word is a verb of the program or the name of a thing and no command
# (`git rm`, `docker rm`, `npm rm`, `brew unlink`, `adb reboot`, `virsh shutdown`). The command they start, if they
# start one, stands after one of the verbs given here (`kubectl exec`, `docker run`, `pnpm exec`, `git submodule
# foreach`), or after a bare `--`.
OWN_VERBS = {
    "git": {"foreach", "run"}, "hg": set(), "svn": set(),
    "docker": {"run", "exec"}, "podman": {"run", "exec"}, "docker-compose": {"run", "exec"}, "nerdctl": {"run", "exec"},
    "kubectl": {"exec", "run", "debug"}, "oc": {"exec", "run", "debug", "rsh"}, "helm": set(),
    "lxc": {"exec"}, "incus": {"exec"}, "pct": {"exec"}, "machinectl": {"shell"}, "adb": {"shell"}, "vagrant": {"ssh"},
    "multipass": {"exec"}, "gcloud": {"ssh"}, "gh": {"ssh"}, "virsh": set(), "vboxmanage": set(), "onevm": set(),
    "onehost": set(), "onedatastore": set(), "oneimage": set(), "onetemplate": set(),
    "npm": {"exec", "x"}, "pnpm": {"exec", "dlx"}, "yarn": {"exec", "dlx"}, "bun": {"x"}, "uv": {"run"}, "conda": {"run"},
    "brew": set(), "apt": set(), "apt-get": set(), "dnf": set(), "yum": set(), "pip": set(), "pip3": set(), "snap": set(),
    "gem": set(), "cargo": set(), "systemctl": set(), "service": set(), "pm2": set(), "nginx": set(), "terraform": set(),
    "wrangler": set(), "aws": set(), "rclone": set(), "twine": set(), "stripe": set(),
}
# Programs whose bare words name files and never a program they start. What stands quoted among their words is still
# read (`rsync --rsync-path='rm -rf x; rsync'`, `tar --to-command='rm x'`).
NAMES_FILES = {"cp", "mv", "ln", "mkdir", "touch", "chmod", "chown", "chgrp", "tee", "scp", "rsync", "sftp", "tar", "zip",
               "unzip", "gzip", "gunzip", "ldd", "whereis", "man", "cd", "pushd", "install"}
# Programs and words of the shell whose words are text, a pattern, a name or a program in a language of their own, read
# where they were read before: what only reads, what sets a variable (its value is judged as a command already), a
# stream editor's script, a request's body, a prompt for a model CLI, the name of a process to end.
WORDS_ONLY = READONLY | SETS_A_VARIABLE | {"sed", "curl", "wget", "kill", "pkill", "killall", "claude", "codex", "grok",
                                           "alias", "unalias", "hash", "for", "case", "select", "function", "[", "[[",
                                           "let", "read", "return", "exit", "last", "lastb", "trap"}
STARTS = BEGINS |set(SHELLS) | set(SCRIPT_SHELLS) | CARRIES | {"ssh"} | {p for p, v in OWN_VERBS.items() if v}
CARRIED_FIRST = 8        # first words of a program that carries, each read as the start of its command
CARRIED_MOST = 32        # commands read from the words of one command
CARRIED_READ = 400       # ... and from one whole command, with all that is carried inside what is carried
_CARRIED = contextvars.ContextVar("gate_carried", default=None)     # the carried commands read so far, each once


def _starts(word: str, fold: bool) -> bool:
    """Whether this word names a program of STARTS, by its bare name or its path, as it is written. The case of its
    letters is passed over only where the shell is not a POSIX one or the name ends in .exe: REBOOT in a sentence
    is no program, `Shutdown.exe` is one."""
    name = re.split(r"[\\/]", word)[-1]
    if fold or name.lower().endswith(".exe"):
        name = name.lower().removesuffix(".exe")
    return name in STARTS


def _begins(line: str, fold: bool) -> bool:
    """Whether a command line begins with a name of STARTS, behind whatever stands before it (`sudo rm`, `cd /x &&
    rm`, `if x; then rm`): the first command of each of its pipelines. A command that stands after a `|` was matched
    before this reading, and a pattern with a `|` in it (`"reboot|shutdown"`) is no pipeline."""
    try:
        for pipe in _split(line):
            name = _simple(pipe[0])[0]
            if name in STARTS and (fold or re.search(r"(?<![\w.-])" + re.escape(name) + r"(?![\w-])", pipe[0])):
                return True
        return False
    except ValueError:
        # (prose with an apostrophe cannot be split: only the word each of its lines begins with is looked at)
        return any(_starts(ln.split()[0], fold) for ln in line.splitlines() if ln.split())


def _handed_on(prog: str, args: list[str], fold: bool = False) -> list[str]:
    """The command lines that may stand written in the words of this one command, for a program it starts. A word of
    several words (it was quoted) is a command line if the program is known to carry one, or if a command in it
    begins with a name of STARTS; so is what follows the = of such a word (`--command='rm -rf x'`). A bare word and
    what follows it are a command if the program is known to carry one and the word is among its first, or if the
    word is a name of STARTS. `fold`: the shell is not a POSIX one, and the case of a name's letters is passed over."""
    prog = prog.lstrip("({")                            # a group in brackets: the program is the word after the bracket
    if prog.startswith("$"):
        # a program held in a variable the command sets (`VB=/opt/vbox/VBoxManage; "$VB" controlvm box poweroff`)
        held = [v for n, vs in (_VARS.get() or {}).items() if n.lower() == prog.strip("${}") for v in vs]
        names = {re.split(r"[\\/]", v.strip("'\""))[-1].lower().removesuffix(".exe") for v in held}
        prog = names.pop() if len(names) == 1 else prog
    if prog.startswith("#"):                            # a comment: its words are never run
        return []
    if (not prog or prog in SHELLS or prog in SCRIPT_SHELLS or prog in WORDS_ONLY or prog in ("eval", "source", ".")
            or (prog in READ_VERBS and args[:1] and args[0] in READ_VERBS[prog])
            or (prog in ("docker", "podman") and args[:1] == ["exec"])          # read where it stands, as inside a box
            or "()" in prog or args[:1] == ["()"]):     # a function of the shell being defined: read as it was before
        return []
    every, start, verbs = prog in CARRIES, 0, OWN_VERBS.get(prog)
    if verbs is not None:
        at = next((k for k, a in enumerate(args) if a == "--" or a in verbs), None)
        if at is None:
            return []
        every, start = args[at] != "--", at + 1
    out, bare = [], 0
    for k in range(start, len(args)):
        a = args[k]
        if a.startswith("#") and not every:             # the rest of the line is a comment
            break
        if not a.startswith("-") and not re.search(r"\s", a) and prog not in NAMES_FILES:
            first = every and (bare < CARRIED_FIRST or args[k - 1:k] == ["--"])
            bare += 1
            if first or _starts(a, fold):
                out.append(shlex.join(args[k:]))
        # (a value named as a command is one whatever it begins with: `-o ProxyCommand=...`, `--command=...`)
        words = [(a, False)] if re.search(r"\s", a) else []
        if "=" in a[1:]:
            words.append((a.split("=", 1)[1], bool(re.search(r"(?:command|cmd|rsync-path)$", a.split("=", 1)[0], re.I))))
        for word, named in words:
            if word.strip() and word not in out and (every or named or (re.search(r"\s", word) and _begins(word, fold))):
                out.append(word)
        if len(out) > CARRIED_MOST:
            _unseen("more words that may be a command for another program than the check reads")
            break
    return list(dict.fromkeys(out))


def _runs(text: str) -> None:
    """This here-document text is read as commands: the paths in it count when a delete is weighed (`classify`)."""
    fed = _FED.get()
    if fed is not None:
        fed.append(text)


def _texts(cmd: str, depth: int = 0, inside: bool = False, posix: bool = True) -> list[str]:
    """Every piece of the command that must be judged. `posix`: the command is for a POSIX shell (sh, bash), whose
    quoting is known; for any other shell nothing is read from its quotes."""
    if depth == 0:
        _CARRIED.set(set())
    mark = INSIDE if inside else ""
    written = cmd
    whole = cmd.split("\n")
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
    asked = []                          # (asked once, when the first sed of this text makes it matter)
    def redefined() -> bool:
        if not asked:
            asked.append(bool(REDEFINES.search(cmd)))
        return asked[0]
    texty = []          # (a pipeline as written, whether words handed to it are text and nothing more)
    for pipe in pipelines:
        raw = " | ".join(pipe)
        # What stands before a command's program, and what a command keeps for later or hands on to a shell, is read
        # once more with the program first (`_not_first`): beside the pipeline as it is read below, never in its place.
        for line in (_not_first(pipe) if posix else []):
            out += _texts(OPENED_BEFORE.sub(" ", line), depth + 1, inside, posix) if depth < 4 else [mark + line]
        try:
            parts = [_simple(c) for c in pipe]
            loaded = [v for c in pipe for n, v in _set_before(c) if not HARMLESS_VAR.fullmatch(n)]
        except ValueError:
            out.append(mark + raw); continue
        reads = not loaded and all(
            ((prog in READONLY or (prog in READ_VERBS and args[:1] and args[0] in READ_VERBS[prog]))
             and _only_reads(prog, args))
            or (prog == "sed" and sed_reads(args) and shell_leaves_alone(text) and not redefined()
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
            if not inner and prog not in REMOVERS and prog not in RM_IS_A_VERB and prog not in READONLY and prog not in READ_VERBS:
                for a in args:                  # python3 -c "...": a script given as a word
                    if re.search(r"[\s(]", a):
                        _typed(a, depth, boxed)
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
        # A command written in the words of any other program that starts one (`kubectl exec pod -- rm -rf x`, `chroot
        # /mnt rm -rf x`, `su - postgres -c 'rm -rf x'`): read by itself, as commands, beside the line as it was
        # matched before. Each is read once for one whole command, however many words lead to it.
        seen = _CARRIED.get()
        for (prog, args), raw_one in zip(parts, pipe):
            if REDIRECTED_WORD.fullmatch((raw_one.split() or [""])[0]):
                continue            # a redirection stands first: read again with its program first (`_not_first`)
            for line in _handed_on(prog, args, not posix):
                key = (boxed, posix, depth < 4, line)       # (one that was only matched, too deep, is still read)
                if seen is not None and key in seen:
                    continue
                if seen is not None:
                    seen.add(key)
                    if len(seen) > CARRIED_READ:
                        _unseen("more commands written in the words of other programs than the check reads")
                        break
                out += _texts(line, depth + 1, boxed, posix) if depth < 4 else [m + line]
    # A Python script that only edits files, in a command that runs nothing but writes and reads (1.0.3): every script
    # in the command must be one, each under a quoted delimiter (the shell then changes nothing in it).
    quiet = bool(docs) and depth == 0 and posix and not inside and _writes_and_reads_only(cmd, pipelines) \
        and not any(MODULE_FILE.search(body) for _, body in docs) and all(
        not PYTHON.fullmatch(_fed_to(head)) or (bool(HEREDOC.search("<<" + head.partition("<<")[2]).group(1))
                                                and not _not_an_edit(body))
        for head, body in docs if HEREDOC.search("<<" + head.partition("<<")[2]))
    for head, body in docs:
        # The program a here-document is handed to may not be the first word of its command (`2>/dev/null bash <<EOF`,
        # `<<EOF bash`). The readings below name it by that first word and find no shell: the text was matched whole,
        # and only a command on its first line was seen. Where the program behind runs what it reads, the text is
        # read as commands, beside all that is done with it below.
        if posix and depth < 4 and body.strip() and _behind_takes(head):
            _runs(body)
            out += _texts(body, depth + 1, inside, True)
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
        cut = depth > 0 and not (opened and any(line.strip() == opened.group(2) for line in whole))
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
                if who != "ssh":
                    _typed(body, depth, inside, True)   # nobody is named: it may be a script for Python as well
            elif prog not in TEXT_ONLY:
                _typed(body, depth, inside, cut)        # a plain program there is handed it
            out += _texts(body, depth + 1, inside, True)
        elif prog not in TEXT_ONLY and who not in TEXT_ONLY:
            # text for a program that is no shell: what it removes is read when a delete is weighed
            _typed(body, depth, inside, cut)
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


def _commands_in(text: str, depth: int = 0, given: tuple | None = None) -> list[tuple]:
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
        # what the command before this one in its pipeline writes; for the first, what the shell that runs this text is
        # handed itself (`given`: `bash -c 'bash -s' <<EOF`, 1.3.0)
        handed = given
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
                    out += _commands_in(inner, depth + 1, fed)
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
            if found and not patches:
                # The target is named by the command and not by the patch (`patch settings.json plain.diff`): the yes is
                # for the text he was shown all the same, so each patch is kept with its checksum (1.3.0).
                for w, text in read:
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


# the programs that remove the things they are given by name (the last six: a PowerShell or cmd carried in a command)
REMOVERS = {"rm", "rmdir", "unlink", "shred", "remove-item", "clear-content", "del", "erase", "rd", "ri"}
ELSEWHERE = {"popd", "source", ".", "eval"}        # after one of these the folder a command stands in is not known
RM_IS_A_VERB = {"git", "docker", "podman", "docker-compose", "npm", "pnpm", "yarn", "bun"}    # `rm` among their words is a verb of their own
MOVES = re.compile(r"(?:^\s*|[;&|(){!\n]\s*|(?<![\w.-])(?:then|do|else|builtin|command|time)\s+)(?:cd|pushd|popd|chdir|source|eval|\.)(?:\s|$)")
LOOPS = re.compile(r"(?<![\w.$/-])(?:for|while|until|select)(?![\w./-])")
REMOVER_WORD = re.compile(r"(?<![\w.-])(?:rm|rmdir|unlink|shred|find|xargs|remove-item|clear-content|del|erase|rd|ri)(?![\w.-])", re.I)
MKTEMP = re.compile(r"(?<![\w$.{/-])([A-Za-z_][A-Za-z0-9_]*)=(\"?)(?:\$\(\s*mktemp\b([^()`]*)\)|`\s*mktemp\b([^()`]*)`)\2(?=[\s;&|)]|$)")
FIND_REMOVES = re.compile(r"\s-delete\b|\s-(?:exec|ok)(?:dir)?\s+(?:sudo\s+)?(?:\S*/)?(?:rm|rmdir|unlink|shred)\b")
# removed by a name, and no file in any folder: a volume, a thing in a cluster, a store elsewhere, the system's own log
NOT_FILES = (r"\b(docker|podman)\s+(system\s+prune|volume\s+(rm|prune))\b|\bkubectl\s+delete\b|\brclone\s+(delete|purge)\b"
             r"|\baws\s+s3\s+(rm|rb)\b|\bjournalctl\b.*\s--vacuum-|\bmkfs\b")


def _steps(text: str) -> list[tuple[str, str]]:
    """(the sign that stands before it, the command) for each command of a text, in order. The sign is "&&", "||",
    "|", "(" or ")" as written ("(" for a backtick too), and ";" for anything else that ends a command (`;`, `&`, a
    new line). Quotes are respected, a comment is left out, and a line that goes on after a backslash is one line.
    Raises ValueError if a quote is left open."""
    out, cur, quote, sign, ticks, i = [], [], "", ";", False, 0
    def end(then: str) -> None:
        nonlocal sign
        one = "".join(cur).strip()
        cur.clear()
        if one or sign in "()":
            out.append((sign, one))
        sign = then
    while i < len(text):
        c, two = text[i], text[i:i + 2]
        if quote:
            cur.append(c)
            if c == "\\" and quote == '"' and i + 1 < len(text):
                cur.append(text[i + 1]); i += 1
            elif c == quote:
                quote = ""
        elif c in "'\"":
            quote = c; cur.append(c)
        elif two == "\\\n":
            cur.append(" "); i += 1
        elif c == "\\" and i + 1 < len(text):
            cur.append(two); i += 1
        elif c == "#" and (not cur or cur[-1].isspace()):
            while i + 1 < len(text) and text[i + 1] != "\n":
                i += 1
        elif two in ("&&", "||"):
            end(two); i += 1
        elif c == "\n":
            if "".join(cur).strip() or sign not in ("&&", "||", "|"):   # `cd x &&` goes on in the next line
                end(";")
        elif c == ";" or (c == "&" and text[i - 1:i] not in (">", "<") and text[i + 1:i + 2] != ">"):
            end(";")
        elif c in "|()":
            end(c)
        elif c == "`":                          # what stands between backticks is a command of its own, and what
            ticks = not ticks                   # it prints is a word of the command around it: the sign is kept there
            if ticks:
                cur.append("`")
            end("(" if ticks else ")")
        else:
            cur.append(c)
        i += 1
    if quote:
        raise ValueError("open quote")
    end(";")
    return out


def _named(args: list[str], takes: tuple = ()) -> list[str]:
    """The things a command is given by name: its words without its options (and the word an option in `takes`
    takes) and without what the shell reads as a redirection."""
    out, k, plain = [], 0, False
    while k < len(args):
        a = args[k]
        k += 1
        m = REDIRECTED_WORD.fullmatch(a)
        if m:
            k += not m.group(1)                 # `> x`: the next word is where it goes
        elif plain or not a.startswith("-") or a == "-":
            out.append(a)
        elif a == "--":
            plain = True
        elif a in takes:
            k += 1
    return out


def _at(folder: str, name: str) -> str:
    """A name as it lies in a folder: one path written with /, its `.` and `..` worked out."""
    name = name.replace("\\", "/")
    if not (name.startswith("/") or re.match(r"[A-Za-z]:/", name)):
        name = folder.replace("\\", "/").rstrip("/") + "/" + name
    return posixpath.normpath(name)


def _lands(word: str, start: list, filled: bool = True) -> list:
    """The folders a change of folder to `word` can lead to, from each folder it may start in. None stands for a
    folder that cannot be read: one named through a variable the command does not set, `cd -`, another's home.
    `filled`: whether the variables the command sets are written out (not in a carried command)."""
    out = []
    for form in (_filled(word) if filled else [word]):
        if "$" in form or "`" in form or "%" in form or form.startswith("~") or re.fullmatch(r"-|[+-]\d+", form):
            # (a temporary folder may be named through the variable that is one, `cd "$TMPDIR/x"`, if nothing in the
            # name climbs out of it again)
            inside = TEMP.search(" " + form) and re.search(r"[\\/]", form) and ".." not in re.split(r"[\\/]", form)
            out.append(form.rstrip("/\\") if inside else None)
        elif form.startswith(("/", "\\")) or re.match(r"[A-Za-z]:[\\/]", form):
            out.append(_at("", form))
        else:
            out += [None if f is None else _at(f, form) for f in start]
    return out or [None]


def _substituted(text: str) -> list[str]:
    """The commands a text runs to make words of: what stands in `$(...)` and between backticks in it. `_steps` cuts
    those out where they stand free; in double quotes they are part of a word, and are found here."""
    out, i = [], 0
    while i < len(text):
        if text.startswith("$(", i):
            depth, j = 1, i + 2
            while j < len(text) and depth:
                depth += (text[j] == "(") - (text[j] == ")")
                j += 1
            out.append(text[i + 2:j] if depth else text[i + 2:j - 1])
            i = j
        elif text[i] == "`":
            j = text.find("`", i + 1)
            j = len(text) if j < 0 else j
            out.append(text[i + 1:j])
            i = j + 1
        else:
            i += 1
    return [one for one in out if one.strip()]


def _lies_outside(form: str, stands: list) -> bool:
    """Whether a thing a delete names is not seen to lie in a temporary folder. A path is weighed as it lies, its `..`
    worked out (`/tmp/x/../../srv` is no temporary place); a name without a folder, in each folder the command may
    stand in (None: not known). What is named through a variable nobody set or `~` is outside, unless it is written
    as a place in the temporary folder's own variable (`$TMPDIR/x`). A name that another command makes, or a part of
    one (`/tmp/$(cat name)`), is outside: what that command prints is not known, and may be `../srv`."""
    if re.search(r"\$\(|`|(?<!\$)\$$", form):     # (a `$` at the end: `_steps` has cut the command out after it)
        return True
    if "{" in form and ".." in form:            # `/tmp/{a,../../srv}`: the shell writes the braces out before the path lies
        return True
    if re.search(r"[$~%]", form):
        return not (TEMP.search(" " + form) and ".." not in re.split(r"[\\/]", form))
    if form.startswith(("/", "\\")) or re.match(r"[A-Za-z]:[\\/]", form):
        return not TEMP.search(" " + _at("", form))
    return any(f is None or not TEMP.search(" " + _at(f, form)) for f in stands)


def _made(text: str) -> set:
    """The variables a text sets, once and to nothing else, to a file or folder that `mktemp` makes in a temporary
    folder: `D=$(mktemp -d)`, `D=$(mktemp -d /tmp/job.XXXX)`. Removing it removes what the command itself made. Not
    one made where the command stands (`mktemp -d job.XXXX`) or in a folder it names that is not temporary, and not
    one where anything but `mktemp` and its words stands between the brackets, and none at all in a text that runs
    words nobody can read here (`eval`, `source`), which may set the variable again."""
    out = set()
    if re.search(r"(?<![\w.-])(?:eval|source)(?![\w.-])|(?:^|[;&|({\n])\s*\.\s", text):
        return out
    for m in MKTEMP.finditer(text):
        name, said = m.group(1), m.group(3) if m.group(3) is not None else m.group(4)
        if re.search(r"[|;&<>$\n]", said) or len(re.findall(r"(?<![\w$.{/-])" + name + r"(?:\+|:)?=", text)) != 1 or re.search(
                r"(?<![\w$.-])(?:read|for|select|getopts|mapfile|readarray|printf)\s[^;&|\n]*(?<![\w$])" + name + r"(?!\w)", text):
            continue
        try:
            words = shlex.split(said)
        except ValueError:
            continue
        fine, in_temp, bare, k = True, False, False, 0
        while k < len(words) and fine:
            w = words[k]
            k += 1
            if w in ("-p", "--tmpdir") or w.startswith("--tmpdir="):
                # `-p DIR`, `--tmpdir=DIR`: the folder it makes it in; `--tmpdir` alone is the temporary folder
                folder = w.split("=", 1)[1] if "=" in w else words[k] if w == "-p" and k < len(words) else ""
                k += w == "-p"
                fine, in_temp = w == "--tmpdir" or not _lies_outside(folder + "/x", [None]), True
            elif re.fullmatch(r"-[dqu]*t[dqut]*", w):
                in_temp = True
            elif re.fullmatch(r"-[dqu]+|--directory|--quiet|--dry-run|--suffix=[^\\/]*", w):
                pass
            elif w.startswith("-"):
                fine = False
            elif re.search(r"[\\/]", w):
                fine = not _lies_outside(w, [None])
            else:
                bare = True                     # a pattern without a folder: made where the command stands, unless -t or -p
        if fine and (in_temp or not bare):
            out.add(name)
    return out


def _find_starts(args: list[str]) -> list[str]:
    """The folders a `find` starts in: the words before its first test. None named: the one the command stands in."""
    rest = list(args)
    while rest and (rest[0] in ("-H", "-L", "-P") or rest[0].startswith("-O") or rest[0] == "-D"):
        rest = rest[2:] if rest[0] == "-D" else rest[1:]
    names = []
    while rest and not (rest[0].startswith("-") or rest[0] in ("(", ")", "!", ",")):
        names.append(rest.pop(0))
    return names or ["."]


def _moves(text: str) -> bool:
    """Whether anything in a text may change the folder its shell stands in."""
    if MOVES.search(text):
        return True
    try:
        return any(_simple(raw)[0] in ("cd", "pushd", "chdir", *ELSEWHERE) for _, raw in _steps(text) if raw)
    except ValueError:
        return True                             # what cannot be read is not read more kindly


def _outside_temp(shown: str, lines: list[str] | None, cwd: str | None) -> bool:
    """Whether a delete whose paths are all temporary still removes something that is not seen to lie in a temporary
    folder (`_named_outside`). `shown`: the command's own lines; `lines`: the deleting lines of the scripts it runs,
    where those are what is judged. The folder of the run counts for the command's own lines, and for text fed to a
    shell on this machine when nothing on the command's lines changes folder; for a script's lines and for another
    machine the folder is not known, and neither is it when the run names none."""
    cwd = cwd or None
    try:
        if lines is not None:
            return any(_named_outside(line, None) for line in lines)
        steady = None if _moves(shown) or REMOTE.search(shown) else cwd
        return _named_outside(shown, cwd) or any(_named_outside(text, steady, 1) for text in _FED.get() or ())
    except (ValueError, IndexError, TypeError, RecursionError):
        return True


def _named_outside(text: str, base: str | None, depth: int = 0) -> bool:
    """Whether a delete in this text removes something that is not seen to lie in a temporary folder though the paths
    in the command, taken as words, all look temporary. `base`: the folder the text is run in, or None where that is
    not known (a script, another machine). `depth`: 0 for the command's own lines, more for a text carried in them.

    Until this was asked, a delete was of temporary files if every word with a slash or in quotes held a temporary
    folder's name (found wanting on 18 Dec 2026 by asking the installed check). Three things that rule let through:

    1. A thing named without a folder (`build`, `*.log`, `.`, `*`) is no path and weighed nothing: `rm -rf build 2>
       /tmp/err.log` in a work folder was a delete of temporary files, the log being the one path in sight. Such a
       name lies in the folder the command stands in, and that folder is known in two cases only: nothing in the text
       changes folder, and then it is the folder of the run; or the delete stands after a `cd` in the same list joined
       by `&&`, so that it runs only if the change was made (`cd /tmp/x && rm -rf build`). In every other case the
       folder is not known and the name is not taken to be temporary: after `cd /tmp/x; rm -rf build` the delete runs
       in the old folder if the `cd` fails.
    2. A command carried in quotes was one word, and one "path": `bash -c 'rm -rf /srv/data; ls /tmp/x'` was a delete
       of temporary files, since /tmp/ stands in it. A carried command is read here by itself (`bash -c`, `ssh`,
       `eval`, a here-string, `echo ... | sh`, `"$(...)"` in double quotes, a whole command handed to another program
       as one word: `su -c`, `trap`, `alias`). In it a variable is weighed as written and not written out: which
       shell fills it, and with what, the quotes decide, and those are gone (`X=/tmp/a; ssh host 'rm -rf $X/data'`
       removes /data there; so does `ssh host 'cd $X && rm -rf build'` remove build in the home folder there).
    3. A path was weighed as written: `/tmp/../srv/data` holds /tmp/. It is weighed here as it lies.

    Weighed: what `rm`, `rmdir`, `unlink`, `shred` and the removing words of PowerShell and cmd are given by name, the
    folders `find` starts in when it deletes, the file `dd` writes over. Not known, and so outside: a name behind a
    variable the command does not set, behind `~`, or made by another command in whole or in part (`rm -rf $(cat
    list)`). Names handed on by `xargs` are those of the `find` it is fed by, or else taken to lie in the folder the
    command stands in. What `mktemp` has just made in a temporary folder, removed through the variable it was put in
    and nothing more (`D=$(mktemp -d) ...; rm -rf "$D"`), is the command's own. A thing that is no file at all (a
    volume, a thing in a cluster, a store elsewhere, the system's log, a device that is formatted) is never
    temporary. What cannot be read is not read more kindly: it counts as outside."""
    try:
        steps = []
        for sign, raw in _steps(text):
            try:
                steps.append((sign, raw, *(_simple(raw) if raw else ("", []))))
            except ValueError:
                steps.append((sign, raw, "?", []))
    except ValueError:
        return True
    moves = bool(MOVES.search(text)) or any(prog in ("cd", "pushd", "chdir", *ELSEWHERE) for _, _, prog, _ in steps)
    # A loop runs its lines again: a `cd` by a relative name leads one folder further each time round. A function runs
    # where it is called and may change folder there, and it or an alias may stand for `cd`: then no `cd` is sure.
    loops, renamed = bool(LOOPS.search(text)), bool(REDEFINES.search(text))
    made = _made(text)
    sure, moved = None, False               # the folders a `cd` earlier in this list of && led to; a move was seen
    for k, (sign, raw, prog, args) in enumerate(steps):
        if sign not in ("&&", "|"):
            sure = None
        if not raw:
            continue
        if prog == "?":
            if REMOVER_WORD.search(raw):
                return True
            continue
        stands = [None] if moves and (sure is None or renamed) else sure if moves else [base]
        here = stands[0] if len(stands) == 1 else None
        fed_on = bool(steps[k + 1:k + 2]) and steps[k + 1][0] == "|"       # what it prints is piped on
        quiet = prog in RM_IS_A_VERB or (prog in READONLY and not fed_on)      # `git rm`; words that are only read
        if says(NOT_FILES, raw) and (prog == "journalctl" or not (prog in READONLY and not fed_on)):
            return True                         # (not where the words are only read: `grep mkfs notes.txt`)
        if prog in ("docker", "podman"):
            continue                            # what it runs, it runs in a container; `docker rm` removes no file
        removes = prog in REMOVERS or prog == "dd" or (prog == "find" and bool(FIND_REMOVES.search(raw)))
        # A command carried inside another's words is read by itself (2 above), in the folder this one stands in; on
        # another machine that folder is not known.
        there = None if REMOTE.search(raw) else here
        carried = [_after_target(args, SSH_TAKES)] if prog == "ssh" else [" ".join(args)] if prog == "eval" else \
            [" ".join(args[args.index("exec") + 2:])] if prog == "ip" and "exec" in args else [_shell_inside([prog, *args])]
        if prog == "ssh" or prog in SHELLS or fed_on:   # `bash <<< 'rm -rf x'`: the one word is its commands
            carried += [re.sub(r"\\(.)", r"\1", w[1:-1]) if w[:1] == '"' else w.lstrip("$").strip("'") for w in HERE_STRING.findall(raw)]
        if prog in ("echo", "printf") and fed_on:
            carried.append(" ".join(args))      # what it prints may be commands for a shell, here or elsewhere
            there = None if REMOTE.search(text) else here
        carried = [c for c in carried if c.strip()]
        if not (carried or removes or quiet):   # a whole command handed over as one word: `su -c 'rm -rf build'`,
            carried = [a.split("=", 1)[-1] if prog == "alias" else a       # `trap 'rm -rf build' EXIT`, `alias c='rm -rf build'`
                       for a in args if re.search(r"\s", a) and REMOVER_WORD.search(a)]
        carried += _substituted(raw)            # `echo "$(rm -rf build)"`: run to make a word, whoever the word is for
        if any(depth >= 4 or _named_outside(c, there, depth + 1) for c in carried):
            return True
        if prog in ("cd", "pushd", "chdir") or prog in ELSEWHERE:
            named = _named(args)
            start = sure if sure is not None else [None] if moved or loops or renamed else [base]
            # a `cd` that is not sure to run before what follows it leads nowhere known: one of a pipeline (it runs
            # in a shell of its own), one after `||`, one whose outcome is turned round with `!`
            unsure = prog in ELSEWHERE or len(named) != 1 or sign == "|" or fed_on or sign == "||" or raw.lstrip().startswith("!")
            sure, moved = [None] if unsure else _lands(named[0], start, not depth), True
            continue
        if prog in REMOVERS:
            names = _named(args, ("-n", "-s", "--iterations", "--size", "--random-source") if prog == "shred" else ())
            if re.search(r"(?<![\w.-])xargs(?![\w.-])", raw):
                # the names come from what xargs reads: the folders of the `find` that feeds it, or anything here
                fed_by = steps[k - 1] if k and sign == "|" else None
                names += _find_starts(fed_by[3]) if fed_by and fed_by[2] == "find" else ["*"]
        elif prog == "dd":
            names = [a[3:] for a in args if a.startswith("of=")]           # the file it writes over
        elif removes:
            names = _find_starts(args)
        elif quiet or carried:
            continue                            # the carrier's own words name nothing that is removed
        elif any(re.split(r"[\\/]", a)[-1] in REMOVERS for a in args) or (FIND_REMOVES.search(raw) and "find" in args):
            return True                         # a removal behind a program that is not known here: where, nobody can say
        else:
            continue
        for name in names:
            # What `mktemp` has just made is the command's own, through the variable alone: if making it failed the
            # variable is empty, and `"$D"/cache` is /cache.
            m = VAR.fullmatch(name) or re.fullmatch(r"\$\{([A-Za-z_][A-Za-z0-9_]*):\?[^{}$`]*\}()", name)
            if m and (m.group(1) or m.group(2)) in made:
                continue
            # In a carried command a variable is weighed as written and not written out: which shell fills it, and
            # with what, the quotes decide, and those are gone.
            if any(_lies_outside(form, stands) for form in ([name] if depth else _filled(name))):
                return True
    return False


# Text typed into a command for a program that is no shell, and a command for a shell that is not POSIX (18 Dec 2026).
DELETES_FILES = dict(SHELL)["delete.files"]
# words by which Python text removes a file or a folder, also where the rule above does not know them (`p.unlink(missing_ok=True)`)
TYPED_HINT = re.compile(r"\b(?:rmtree|removedirs)\b|\.(?:unlink|rmdir)\s*\(|\bos\.(?:remove|unlink|rmdir)\b|(?<![\w.])(?:unlink|rmdir)\s*\(")
BOXED = re.compile(r"(?<![\w.-])(?:docker|podman|kubectl|nsenter|chroot|wsl|lxc|incus)(?:\.exe)?(?![\w-])", re.I)
IN_TEMP = "\x05"         # stands for the temporary folder itself in a path that Python text makes with `tempfile`
PY_REMOVERS = {"shutil.rmtree", "os.remove", "os.unlink", "os.rmdir", "os.removedirs"}
PY_REMOVING = {"unlink", "rmdir", "rmtree", "removedirs"}       # a path's own word for it, or a bare name
PY_RUNS = re.compile(r"subprocess\.\w+|os\.(?:system|popen\w*|exec\w+|spawn\w+|posix_spawn\w*)|pty\.spawn|commands\.\w+|asyncio\.create_subprocess_\w+")
PY_PATHS = {"Path", "PurePath", "pathlib.Path", "pathlib.PurePath", "pathlib.PosixPath", "pathlib.PurePosixPath",
            "pathlib.WindowsPath", "pathlib.PureWindowsPath"}
PY_SAME = {"str", "os.fspath", "os.fsdecode", "os.path.abspath", "os.path.normpath", "os.path.realpath"}
PY_GROWS = {"append", "extend", "insert", "add", "update"}
PY_GOES_THROUGH = {"sorted", "list", "reversed", "set", "tuple", "iter", "len", "print", "enumerate"}
PY_BLIND = {"globals", "locals", "vars", "setattr", "delattr", "exec", "eval", "compile", "__import__", "importlib"}
# programs that are handed text which is words and no script: a message, a note, a page that is sent
TEXT_ONLY = {"git", "gh", "sut", "curl", "wget", "mail"}


def _typed(text: str, depth: int, inside: bool = False, cut: bool = False) -> None:
    """Text handed to a program that is no shell is kept, if it may hold a delete: a here-document that is matched
    whole, a word such as the script after `python3 -c`. What it removes is read when a delete is weighed
    (`_typed_outside`). Kept with it: whether it stands on the command's own lines, whether it was found in a
    script file the command runs, and `cut`: it may be a shell's own lines. That is so for what a here-document
    with no end holds in a carried command (`ssh host 'python3 - <<"EOF"` ... `EOF` and then `rm -rf /tmp/trial'`:
    the text for Python was taken out where the command was first read, and what is found in the carried command
    are the shell's lines after it), and for text whose first line names nobody that is handed it."""
    kept = _TYPED.get()
    # (a bare `remove(` may be os's own, taken in with `from os import *`: the text is kept, and read to find out)
    if kept is None or inside or len(text) < 8 or not (TYPED_HINT.search(text) or re.search(r"(?<![\w.])remove\s*\(", text)
                                                       or says(DELETES_FILES, text)):
        return
    if all((text, cut) != (t, c) for t, _, _, c in kept):
        kept.append((text, depth == 0, bool(_OPEN.get()), cut))


def _typed_outside(shown: str, cwd: str | None, read: bool) -> bool:
    """Whether text typed into the command for a program that is no shell removes something that is not seen to lie
    in a temporary folder. Until this was asked such text was matched whole and none of its paths were weighed:
    `python3 - > /tmp/out.log <<EOF` with `shutil.rmtree('/srv/data')` in the text was a delete of temporary files,
    the log being the one path in sight (found on 18 Dec 2026 by asking the installed check). The text is read as
    Python (`_python_outside`); text for any other program cannot be read here, and what it removes is not taken to
    be temporary. A name without a folder lies where the program is started: the folder of the run, if the text
    stands on the command's own lines, nothing there changes folder, and it is not run on another machine or in a
    container; else that folder is not known. `read`: the scripts the command runs are what is judged, and only text
    found in them counts. What a here-document with no end holds in a carried command is weighed as a shell's lines
    (see `_typed`)."""
    try:
        away = not cwd or _moves(shown) or CD_OTHER.search(shown) or REMOTE.search(shown) or BOXED.search(shown)
        for text, top, opened, cut in _TYPED.get() or ():
            if opened != read:
                continue
            if cut:
                # a shell's lines, in a folder that is not known; read as Python too if it has Python's words for it
                if _named_outside(text, None, 1) or (TYPED_HINT.search(text) and _python_outside(text, None)):
                    return True
            elif _python_outside(text, None if away or read or not top else cwd):
                return True
        return False
    except (ValueError, IndexError, TypeError, KeyError, AttributeError, RecursionError):
        return True                             # what cannot be read is not read more kindly


def _python_outside(text: str, base: str | None) -> bool:
    """Whether Python text removes something that is not seen to lie in a temporary folder. `base`: the folder it is
    started in, or None where that is not known.

    Read: what `shutil.rmtree`, `os.remove`, `os.unlink`, `os.rmdir` and `os.removedirs` are given, under whatever
    name the text imports them, and the path whose own `unlink`, `rmdir` is called. What is removed is seen when it
    is written in the text: a string; strings joined with `+`, `/`, `os.path.join`, `Path(...)` or an f-string; a
    name the text gives a value once, and to such a thing; the name of a loop over a list of such things, over what
    `glob` finds by a pattern that is written, or over the names in a folder; and what `tempfile` makes in the
    temporary folder (`mkdtemp()`, `TemporaryDirectory()`). A path is weighed as it lies, its `..` worked out; a name
    without a folder lies in `base`, and nowhere known if the text changes folder (`os.chdir`).

    Not seen, and so outside: anything else. A name the text is handed (`sys.argv`, a function's own name for what
    it is given), reads from the surroundings or works out another way; a `~` or a `$` in a path; a remover that is
    handed on and not called (`map(os.remove, names)`) or kept under another name; text that Python cannot read.
    A command the text hands to another program (`subprocess.run`, `os.system`) is read as a shell would be given it
    (`_named_outside`), a word of it that is not written standing as a variable nobody set. A string in the text
    that itself holds a delete and is used in none of those ways is outside too (`exec("...")`). What cannot be read
    is not read more kindly."""
    if len(text) > 400000:
        return True
    tree = None
    for form in (text, textwrap.dedent(text)):
        try:
            tree = ast.parse(form)
            break
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            continue
    if tree is None:
        return True
    nodes = list(ast.walk(tree))
    names: dict = {}            # a name the text imports -> what it stands for
    stores: dict = {}           # a name -> how many times the text gives it a value
    binds: dict = {}            # a name -> (how it is given its value, from what)
    seen: set = set()           # the strings of the text that were read as part of a path or a command

    def stored(name: str, times: int = 1) -> None:
        stores[name] = stores.get(name, 0) + times

    for n in nodes:
        if isinstance(n, ast.Import):
            for a in n.names:
                names[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(n, ast.ImportFrom):
            for a in n.names:
                if a.name == "*":               # from os import *: its removers by their bare names
                    names.update({r.split(".", 1)[1]: r for r in PY_REMOVERS if r.split(".")[0] == n.module})
                else:
                    names[a.asname or a.name] = f"{n.module or ''}.{a.name}"
        elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            stored(n.id)
        elif isinstance(n, ast.arg):
            stored(n.arg, 2)                    # a function's own name for what it is handed: never seen
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            stored(n.name, 2)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            stored(n.name, 2)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            for x in n.names:
                stored(x, 2)
        elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.attr in PY_GROWS:
            stored(n.value.id, 2)               # a list that is added to after it is written: not all of it is seen
        elif isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            stored(n.value.id, 2)
    # the temporary folder is the one `tempfile` names only while nothing in the command says otherwise
    moved_temp = bool(re.search(r"\btempdir\b|TMPDIR|\bTE?MP\b", text)) or any(k in (_VARS.get() or {}) for k in ("TMPDIR", "TEMP", "TMP"))

    def dotted(n) -> str:
        """`shutil.rmtree`, `os.path.join`: a name as the text writes it, its first word as it was imported; "" for
        anything else, and for a name the text itself gives a value."""
        parts = []
        while isinstance(n, ast.Attribute):
            parts.append(n.attr)
            n = n.value
        if not isinstance(n, ast.Name) or stores.get(n.id):
            return ""
        return ".".join([names.get(n.id, n.id), *reversed(parts)])

    for n in nodes:
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            binds[n.targets[0].id] = ("is", n.value)
        elif isinstance(n, (ast.AnnAssign, ast.NamedExpr)) and isinstance(n.target, ast.Name) and n.value is not None:
            binds[n.target.id] = ("is", n.value)
        elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
            t = n.target
            if isinstance(t, ast.Name):
                binds[t.id] = ("each", n.iter)
            elif isinstance(t, ast.Tuple) and len(t.elts) == 3 and all(isinstance(e, ast.Name) for e in t.elts) \
                    and isinstance(n.iter, ast.Call) and dotted(n.iter.func) == "os.walk" and n.iter.args:
                binds[t.elts[0].id] = ("below", n.iter.args[0])      # for root, dirs, files in os.walk(top)
                binds[t.elts[1].id] = binds[t.elts[2].id] = ("names", None)
        elif isinstance(n, ast.withitem) and isinstance(n.optional_vars, ast.Name):
            binds[n.optional_vars.id] = ("with", n.context_expr)

    def under(a: str, b: str) -> str:
        """b as it lies in folder a: a path that begins at the top stands alone, as the path classes have it."""
        if not a or b.startswith(("/", "\\", IN_TEMP)) or re.match(r"[A-Za-z]:[\\/]", b):
            return b
        return (a.rstrip("/\\") or "") + "/" + b

    def ways(parts: list, glue) -> list | None:
        """Every way the parts go together, or None if one of them is not seen."""
        out = None
        for p in parts:
            if p is None:
                return None
            out = p if out is None else [glue(x, y) for x in out for y in p]
            if len(out) > 64:
                return None
        return out

    # A name is seen only while the text can give it no other value than the one that is written: not when the text
    # reaches names by a road that is not written (`globals()['d'] = ...`, `exec`), and not a name that is imported too.
    blind = any(isinstance(n, ast.Name) and n.id in PY_BLIND for n in nodes) \
        or any(isinstance(n, ast.Attribute) and n.attr in ("__dict__", "__builtins__") for n in nodes)
    # A written list is all there is to it only while it is used for nothing but going through it: handed to anything
    # else, or kept under a second name, it may have been added to (`extra(targets)`, `t = targets; t.append(x)`).
    plain_use: set = set()
    for n in nodes:
        if isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
            plain_use.add(id(n.iter))
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in PY_GOES_THROUGH and len(n.args) == 1 \
                and not n.keywords and not stores.get(n.func.id):
            plain_use.add(id(n.args[0]))
    loose = {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and id(n) not in plain_use}

    def bound(name: str) -> tuple:
        return binds.get(name, ("", None)) if stores.get(name) == 1 and name not in names and not blind else ("", None)

    def val(n, deep: int = 0) -> list | None:
        """The paths a piece of the text can stand for, or None when that is not seen."""
        if n is None or deep > 16:
            return None
        if isinstance(n, ast.Constant):
            seen.add(id(n))
            return [n.value] if isinstance(n.value, str) else [n.value.decode("utf-8", "replace")] if isinstance(n.value, bytes) else None
        if isinstance(n, ast.JoinedStr):
            return ways([val(p.value, deep + 1) if isinstance(p, ast.FormattedValue) and p.conversion == -1 and p.format_spec is None
                         else val(p, deep + 1) if isinstance(p, ast.Constant) else None for p in n.values], lambda x, y: x + y)
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Div)):
            return ways([val(n.left, deep + 1), val(n.right, deep + 1)], under if isinstance(n.op, ast.Div) else lambda x, y: x + y)
        if isinstance(n, ast.Name):
            how, src = bound(n.id)
            if how == "is":
                return val(src, deep + 1)
            if how == "each":
                return each(src, deep + 1)
            if how == "with":
                return made(src, deep + 1)
            if how == "below":                  # the folder a walk is in: the top, or one below it
                top = val(src, deep + 1)
                return None if top is None else top + [under(t, "*") for t in top]
            return None
        if isinstance(n, ast.Call):
            if any(isinstance(a, ast.Starred) for a in n.args) or any(k.arg is None for k in n.keywords):
                return None
            name = dotted(n.func)
            attr = n.func.attr if isinstance(n.func, ast.Attribute) else ""
            if not n.keywords:
                if name in PY_PATHS or name == "os.path.join":
                    return ways([val(a, deep + 1) for a in n.args], under) if n.args else ["."]
                if attr == "joinpath" and not name:
                    return ways([val(n.func.value, deep + 1), *[val(a, deep + 1) for a in n.args]], under)
                if name in PY_SAME and len(n.args) == 1:
                    return val(n.args[0], deep + 1)
                if attr in ("resolve", "absolute", "as_posix") and not name and not n.args:
                    return val(n.func.value, deep + 1)
                if name in ("os.getcwd", "pathlib.Path.cwd", "Path.cwd") and not n.args:
                    return ["."]
            return made(n, deep + 1)
        return None

    def made(n, deep: int = 0) -> list | None:
        """What `tempfile` makes: a folder in the temporary folder, or in the folder it is told (`dir=`). Not seen:
        one whose name is given a beginning or an end with a folder in it (`prefix='../x'`)."""
        if not isinstance(n, ast.Call):
            return None
        name = dotted(n.func)
        if name == "tempfile.gettempdir":
            return [IN_TEMP] if not n.args and not n.keywords and not moved_temp else None
        if name not in ("tempfile.mkdtemp", "tempfile.TemporaryDirectory") or len(n.args) > 3:
            return None
        where: list | None = [IN_TEMP]
        for key, v in [*zip(("suffix", "prefix", "dir"), n.args), *((k.arg, k.value) for k in n.keywords)]:
            if isinstance(v, ast.Constant) and v.value is None:
                continue
            if key == "dir":
                where = val(v, deep + 1)
            elif key in ("suffix", "prefix"):
                if not (isinstance(v, ast.Constant) and isinstance(v.value, str) and not re.search(r"[\\/]", v.value)):
                    return None
            elif key not in ("ignore_cleanup_errors", "delete"):
                return None
        return None if where is None else [under(w, "made") for w in where]

    def each(n, deep: int = 0) -> list | None:
        """What the name of a loop stands for, turn by turn."""
        if n is None or deep > 16:
            return None
        if isinstance(n, (ast.List, ast.Tuple, ast.Set)):
            out: list = []
            for e in n.elts:
                v = None if isinstance(e, ast.Starred) else val(e, deep + 1)
                if v is None:
                    return None
                out += v
            return out if len(out) <= 64 else None
        if isinstance(n, ast.Name):
            how, src = bound(n.id)
            if how == "is" and isinstance(src, (ast.List, ast.Set)) and n.id in loose:
                return None
            return each(src, deep + 1) if how == "is" else ["*"] if how == "names" else None
        if isinstance(n, ast.Call) and not any(isinstance(a, ast.Starred) for a in n.args):
            name = dotted(n.func)
            attr = n.func.attr if isinstance(n.func, ast.Attribute) else ""
            if name in ("sorted", "list", "reversed", "set", "tuple", "iter") and n.args:
                return each(n.args[0], deep + 1)
            if n.keywords:
                return None
            if name in ("glob.glob", "glob.iglob") and len(n.args) == 1:
                return val(n.args[0], deep + 1)             # the pattern stands for the names it finds
            if name == "os.listdir" and len(n.args) <= 1:
                return ["*"]                                # names without a folder, whatever folder was listed
            if attr in ("glob", "rglob") and not name and len(n.args) == 1:
                return ways([val(n.func.value, deep + 1), val(n.args[0], deep + 1)], under)
            if attr == "iterdir" and not name and not n.args:
                return ways([val(n.func.value, deep + 1), ["*"]], under)
        return None

    stand = [None] if any((isinstance(n, ast.Attribute) and n.attr in ("chdir", "fchdir"))
                          or (isinstance(n, ast.Name) and n.id in ("chdir", "fchdir")) for n in nodes) else [base or None]

    def outside(form: str) -> bool:
        if form.startswith(IN_TEMP):            # in the temporary folder, unless it climbs out of it again
            lies = posixpath.normpath("/tmp/t" + form[1:].replace("\\", "/"))
            return not (lies == "/tmp/t" or lies.startswith("/tmp/t/"))
        if IN_TEMP in form or not form.strip() or re.search(r"[$~%`\n]", form):
            return True                         # Python fills in no `$` and no `~`: such a name is not weighed as a shell's
        return _lies_outside(form, stand)

    def run_text(call) -> str | None:
        """The command a call hands to another program, as a shell would be given it; None: nothing of it is seen."""
        unseen = '"$UNSEEN"'

        def one(x) -> str | None:
            v = val(x)
            return v[0].replace(IN_TEMP, "$TMPDIR") if v and len(v) == 1 else None

        def said(x, deep: int = 0) -> str | None:
            if deep > 8:
                return None
            if isinstance(x, ast.Name) and bound(x.id)[0] == "is":
                return said(bound(x.id)[1], deep + 1)
            if isinstance(x, (ast.List, ast.Tuple)):
                words = [None if isinstance(e, ast.Starred) else one(e) for e in x.elts]
                return " ".join(unseen if w is None else shlex.quote(w) for w in words)
            if isinstance(x, ast.JoinedStr):
                return "".join(one(p.value if isinstance(p, ast.FormattedValue) else p) or unseen for p in x.values)
            if isinstance(x, ast.BinOp) and isinstance(x.op, ast.Add):
                a, b = said(x.left, deep + 1), said(x.right, deep + 1)
                return None if a is None and b is None else (unseen if a is None else a) + (unseen if b is None else b)
            return one(x)
        name = dotted(call.func)
        given = next((a for a in call.args if isinstance(a, (ast.List, ast.Tuple))), None)
        if given is None and len(call.args) > 1 and re.search(r"(?:exec|spawn)l\w*$|create_subprocess_exec$", name):
            given = ast.Tuple(elts=list(call.args), ctx=ast.Load())      # each word handed over by itself
        if given is None:
            given = call.args[0] if call.args else next((k.value for k in call.keywords if k.arg in ("args", "cmd", "command")), None)
        return None if given is None or isinstance(given, ast.Starred) else said(given)

    called = {id(n.func) for n in nodes if isinstance(n, ast.Call)}
    found = 0                   # the removals that were read
    for n in nodes:
        if isinstance(n, ast.Call):
            name = dotted(n.func)
            attr = n.func.attr if isinstance(n.func, ast.Attribute) else ""
            if name in PY_REMOVERS or (isinstance(n.func, ast.Name) and name in PY_REMOVING):
                target = n.args[0] if n.args else next((k.value for k in n.keywords if k.arg in ("path", "name")), None)
                forms = None if isinstance(target, ast.Starred) or any(k.arg in ("dir_fd", None) for k in n.keywords) else val(target)
            elif attr in PY_REMOVING:           # p.unlink(), p.rmdir(): the path itself
                # (handed a name of its own, it is some other thing's word for it: `ftp.rmdir('/srv/data')`)
                own = all(isinstance(a, ast.Constant) and isinstance(a.value, bool) for a in n.args) \
                    and all(k.arg == "missing_ok" for k in n.keywords)
                forms = val(n.func.value) if own else None
            elif PY_RUNS.fullmatch(name):
                said = run_text(n)
                if said is not None and _named_outside(said, None if any(k.arg == "cwd" for k in n.keywords) else stand[0], 1):
                    return True
                found += said is not None and bool(REMOVER_WORD.search(said))
                continue
            elif name == "getattr" and len(n.args) > 1 and isinstance(n.args[1], ast.Constant) \
                    and n.args[1].value in PY_REMOVING | {"remove", "system", "popen"}:
                return True                     # getattr(os, "remove"): a remover reached by its name as a string
            else:
                continue
            if forms is None or any(outside(f) for f in forms):
                return True
            found += 1
        elif isinstance(n, (ast.Attribute, ast.Name)) and id(n) not in called and isinstance(n.ctx, ast.Load):
            # a remover that is named and not called here: handed on, or kept under another name
            if dotted(n) in PY_REMOVERS or (isinstance(n, ast.Attribute) and n.attr in PY_REMOVING):
                return True
            # ... and so for what runs another program (`run = subprocess.run`); `subprocess.PIPE` is no such thing
            if isinstance(n, ast.Attribute) and n.attr.islower() and PY_RUNS.fullmatch(dotted(n)):
                return True
    if any(isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in seen
           and says(DELETES_FILES, n.value[:4000]) for n in nodes):
        return True
    if found:
        return False
    # No removal was read. If the text, its comments apart, still holds the words of one, it is not Python as read
    # here (`rm /srv/data/x`, text for another program, is a division to Python): what it removes is not seen.
    plain = ast.unparse(tree)
    return bool(TYPED_HINT.search(plain) or says(DELETES_FILES, plain))


# The same weighing for a shell that is not POSIX. The tool named PowerShell, and on Windows every shell tool but
# Bash, may be PowerShell or cmd: their quotes and signs mean other things, and until this was asked the words of
# such a command were not taken apart at all (`Remove-Item build -Recurse 2> $env:TEMP\err.log` in a work folder was
# a delete of temporary files).
PS_REMOVERS = {"remove-item", "ri", "rm", "rmdir", "del", "erase", "rd", "clear-content", "clc"}
PS_LISTERS = {"get-childitem", "gci", "ls", "dir", "get-item", "gi"}
PS_SIFTS = {"where-object", "where", "?", "sort-object", "sort"}       # between a listing and a removal: the names stay the listing's
PS_MOVES = {"cd", "chdir", "sl", "set-location", "push-location", "pushd", "pop-location", "popd"}
# what stands in their braces runs in another folder, or on another machine
PS_AWAY = {"invoke-command", "icm", "start-job", "sajb", "start-threadjob", "start-process", "saps", "start", "enter-pssession",
           "new-pssession", "invoke-wmimethod", "invoke-cimmethod", "wsl", "docker", "podman", "kubectl"}
PS_KEYWORDS = {"if", "elseif", "else", "foreach", "for", "while", "do", "until", "try", "catch", "finally", "switch", "return"}
# programs whose words are words: a delete named in them is not done by them
PS_SAYS = {"write-host", "write-output", "write-verbose", "write-warning", "write-error", "write-debug", "write-information",
           "echo", "select-string", "sls", "findstr", "get-content", "gc", "cat", "type", "test-path", "get-help",
           "get-command", "gcm", "get-childitem", "gci", "ls", "dir", "get-item", "gi", "where-object", "where", "?",
           "sort-object", "sort", "select-object", "select", "foreach-object", "%", "measure-object", "out-null",
           "out-string", "format-table", "ft", "format-list", "fl", "join-path", "split-path", "resolve-path"}
PS_CARRIERS = {"ssh", "bash", "sh", "zsh", "dash", "plink"}             # what they are handed is for a POSIX shell
PS_TAKES = ("path", "literalpath", "lp", "pspath", "include", "exclude", "filter", "erroraction", "ea", "warningaction", "wa",
            "informationaction", "infa", "errorvariable", "ev", "warningvariable", "wv", "outvariable", "ov", "outbuffer",
            "ob", "pipelinevariable", "pv", "stream", "credential", "depth", "attributes")
PS_NAMED = ("path", "literalpath", "lp", "pspath")
PS_REDIRECT = re.compile(r"(?:\d|\*)?>>?(&\d|.+)?", re.S)
PS_EACH = re.compile(r"\$(?:_|PSItem)(?:\.(?:FullName|PSPath|Name))?", re.I)     # the thing a pipeline hands on
PS_CALLS = re.compile(r"(?:::|\.)(?:Delete|Remove)\w*\s*\(", re.I)             # [IO.File]::Delete(...), $x.Delete()
PS_REDEFINES = re.compile(r"(?<![\w.-])(?:function|filter|set-alias|new-alias|sal|nal|set-variable|new-variable|sv|nv)(?![\w.-])", re.I)
PS_SETS = re.compile(r"(?:^|[;\n{(]\s*)\$(?!env:)([A-Za-z_]\w*)\s*=\s*(\"[^\"`\n]*\"|'[^'\n]*'|[^\s;|&(){}'\"`,]+)\s*(?=$|[;\n}])", re.I)
PS_TEMP_VAR = re.compile(r"(?:\$env:TEMP|\$\{env:TEMP\}|%TEMP%|\$TMPDIR)(?![\\/\"']|$)", re.I)    # $env:TEMPLATES is not $env:TEMP


def _ps_stages(text: str) -> list[dict]:
    """The commands of a text for PowerShell (or cmd), in order: for each its words with the quotes taken off, its
    own text (`raw`), whether a bracket or a brace stands among its words (`holed`: something there is worked out
    and not written), the first command of the pipeline that feeds it (`fed`) and those between the two (`via`).
    What stands in ( ) and in { } is read as commands of its own; in braces after a `|` it is fed by the pipeline
    the braces stand in (`Get-ChildItem x | ForEach-Object { Remove-Item $_ }`). In single quotes a `$` fills
    nothing in and is set aside (KEPT). Raises ValueError for a quote left open or a block comment."""
    out: list[dict] = []
    stack: list = []            # for each open brace: (who feeds what stands in it, those between, the pipeline around it)
    chain: list = []            # the commands of the pipeline being read
    word: list[str] = []
    inword, quote, i, n = False, "", 0, len(text)

    def fresh(start: int, piped: bool = False) -> dict:
        fed, via = (chain[0], chain[1:]) if piped and chain else (stack[-1][0], stack[-1][1]) if stack and not piped else (None, [])
        return {"words": [], "holed": False, "fed": fed, "via": list(via), "piped": piped, "from": start, "raw": ""}

    st = fresh(0)

    def end_word() -> None:
        nonlocal inword
        if inword:
            st["words"].append("".join(word))
        word.clear()
        inword = False

    def end_stage(at: int, piped: bool = False, closing: str = "") -> None:
        nonlocal st, chain
        end_word()
        st["raw"] = text[st["from"]:at] + closing
        if st["words"]:
            out.append(st)
            chain.append(st)
        if not piped:
            chain = []
        st = fresh(at + 1, piped)

    while i < n:
        c, nxt = text[i], text[i + 1:i + 2]
        if quote == "'":
            if c == "'" and nxt == "'":
                word.append("'"); i += 1
            elif c == "'":
                quote = ""
            else:
                word.append(KEPT if c == "$" else c)
        elif quote == '"':
            if c == "`" and nxt:
                word.append(KEPT if nxt == "$" else nxt); i += 1
            elif c == '"' and nxt == '"':
                word.append('"'); i += 1
            elif c == '"':
                quote = ""
            else:
                word.append(c)
        elif c in "'\"":
            quote, inword = c, True
        elif c == "`" and nxt:
            if nxt not in "\r\n":               # (a line that goes on: nothing)
                word.append(KEPT if nxt == "$" else nxt); inword = True
            i += 1
        elif c == "<" and nxt == "#":
            raise ValueError("a block comment")
        elif c == "#" and not inword:
            while i + 1 < n and text[i + 1] != "\n":
                i += 1
        elif c in " \t\r":
            end_word()
        elif c == "\n":
            if inword or st["words"] or not st["piped"]:        # (after a `|` the pipeline goes on in the next line)
                end_stage(i)
        elif c == ";":
            end_stage(i)
        elif c == "|":
            end_stage(i, nxt != "|")
            i += nxt == "|"
        elif c == "&":
            if nxt == "&":
                end_stage(i); i += 1
            elif inword:
                word.append(c)                  # 2>&1
        elif c == "(":
            if inword or st["words"]:
                st["holed"] = True
            end_stage(i, False, "(")
        elif c == ")":
            end_stage(i)
        elif c == "{" and inword and word[-1:] == ["$"] and "}" in text[i:]:
            j = text.index("}", i)              # ${name}: a variable's name in braces
            word.append(text[i:j + 1]); i = j
        elif c == "{":
            if inword or st["words"]:
                st["holed"] = True
            end_word()
            st["raw"] = text[st["from"]:i] + "{"
            if st["words"]:
                out.append(st)
                chain.append(st)
            feeds = (chain[0], chain[1:-1]) if st["piped"] and len(chain) > 1 else (stack[-1][0], stack[-1][1]) if stack else (None, [])
            stack.append((feeds[0], feeds[1], chain))
            chain = []
            st = fresh(i + 1)
        elif c == "}":
            end_stage(i)
            if stack:
                chain = stack.pop()[2]
                st = fresh(i + 1)
        else:
            word.append(c); inword = True
        i += 1
    if quote:
        raise ValueError("open quote")
    end_stage(n)
    return out


def _ps_first(words: list[str]) -> tuple[str, list[str]]:
    """(the program of a command, its words from the program on): a word of the language before it (`if`, `else`)
    and a variable the outcome is put in (`$r = `) are taken off."""
    words = list(words)
    while words and (words[0].lower() in PS_KEYWORDS or words[0] in ("&", ".")):
        words = words[1:]
    if len(words) > 2 and words[0].startswith("$") and words[1] == "=":
        words = words[2:]
    return (re.split(r"[\\/]", words[0])[-1].lower().removesuffix(".exe") if words else ""), words


def _ps_names(words: list[str]) -> list[str] | None:
    """The things a PowerShell command is given by name: its words without its options, the word an option takes
    (`-ErrorAction x`, `-Filter x`) and what is redirected; with what `-Path` and `-LiteralPath` take. A list
    (`a, b`) is each of its names. None when an option's word is missing."""
    names: list[str] = []
    k = 0

    def listed(first: str) -> list[str]:
        nonlocal k
        got = [first]
        while got[-1].endswith(",") and k < len(words):         # `-Path a, b`: the list goes on
            got.append(words[k]); k += 1
        return [x for one in got for x in one.split(",") if x]
    while k < len(words):
        w = words[k]
        k += 1
        m = PS_REDIRECT.fullmatch(w)
        if m:
            k += not m.group(1)                 # `2> x`: the next word is where it goes
        elif re.match(r"-[A-Za-z]", w):
            key, _, joined = w[1:].partition(":")
            key = key.lower()
            takes = key in PS_TAKES or (len(key) > 1 and any(t.startswith(key) for t in PS_TAKES if len(t) > 3))
            if joined:                          # -Path:x, -Confirm:$false
                names += listed(joined) if key in PS_NAMED else []
            elif takes:
                if k >= len(words):
                    return None
                k += 1
                got = listed(words[k - 1])
                names += got if key in PS_NAMED or "literalpath".startswith(key) or (len(key) > 1 and "path".startswith(key)) else []
        elif w not in ("--", "--%"):
            names += [x for x in w.split(",") if x]
    return names


def _ps_set(text: str) -> dict:
    """The variables a PowerShell command sets once, to a value that is written: {name: value}."""
    out: dict = {}
    for m in PS_SETS.finditer(text):
        name, value = m.group(1).lower(), m.group(2)
        times = len(re.findall(r"\$" + re.escape(name) + r"\s*(?:[-+*/]|\?\?)?=(?!=)", text, re.I))
        if times == 1 and not re.search(r"\$" + re.escape(name) + r"\s+in\b", text, re.I):
            out[name] = value[1:-1].replace("$", KEPT) if value[:1] == "'" else value.strip('"')
    return out


def _ps_lies_outside(name: str, here: str | None, table: dict) -> bool:
    """Whether a thing a PowerShell delete names is not seen to lie in a temporary folder: weighed as `_lies_outside`
    weighs a name for a POSIX shell, after the variables the command sets once are written out. Outside as well: a
    name whose `$` stood in single quotes (nothing is filled in there), a list handed over whole (`@names`), a place
    that is no folder (`HKLM:\\...`, `Env:\\x`), and a variable that only begins like the temporary folder's."""
    form = name
    for _ in range(6):
        new = re.sub(r"\$\{([A-Za-z_]\w*)\}|\$([A-Za-z_]\w*)(?![\w:])",
                     lambda m: table.get((m.group(1) or m.group(2)).lower(), m.group(0)), form)
        if new == form:
            break
        form = new
    if not form or KEPT in form or form[:1] in "@-" or "::" in form or re.match(r"[A-Za-z_][\w.]+:|[A-Za-z]:(?![\\/])", form) \
            or PS_TEMP_VAR.search(form):
        return True                             # (`C:build` lies in whatever folder that drive stands in: not known)
    return _lies_outside(form, [here])


def _ps_outside(text: str, base: str | None, deep: int = 0) -> bool:
    """Whether a delete in a text for PowerShell (or cmd) removes something that is not seen to lie in a temporary
    folder, though the paths in the command, taken as words, all look temporary. `base`: the folder it is run in.

    Weighed: what Remove-Item, Clear-Content and their short names (ri, rm, del, erase, rd, rmdir, clc) are given by
    name, positionally or after -Path or -LiteralPath, each name of a list. A name without a folder lies in the
    folder the command stands in, and that is the folder of the run only if nothing in the text changes folder
    (cd, Set-Location, Push-Location and their kin): PowerShell goes on to the next command when a change of folder
    fails. A variable the command sets once to a written value is written out; `$env:TEMP` is the temporary folder.
    A removal that is handed its names by a pipeline is weighed by the folders the pipeline's first command lists
    (Get-ChildItem, Get-Item), also where the removal stands in braces after it (`... | ForEach-Object { Remove-Item
    $_.FullName }`), if nothing between the two does more than sift or sort. A command for another shell is read
    there: `cmd /c`, `powershell -Command`; what ssh or bash is handed, as a POSIX shell reads it. A word that holds
    Python (`python -c "..."`) is read as Python. (A switch of cmd, `/s` or `/q`, is a word with a slash, and was
    weighed as a path that is not temporary before this was asked: with one, a removal is one of files, as it was.)

    Not seen, and so outside: a name that is worked out (in brackets, in braces, through a variable that is not
    written, a list handed over whole), names from any other pipeline, a removal by any other means (a framework's
    own call such as `[IO.File]::Delete`, text handed to Invoke-Expression), and everything in a command that
    defines a function or an alias, holds a here-string or cannot be read."""
    if deep > 3 or re.search(r"@['\"][ \t]*\r?\n|<#", text) or PS_REDEFINES.search(text):
        return True
    stages = _ps_stages(text)
    table = _ps_set(text)
    read = [_ps_first(st["words"]) for st in stages]
    here = None if any(first in PS_MOVES or first in PS_AWAY for first, _ in read) else base
    for st, (first, words) in zip(stages, read):
        if not first:
            continue
        if first in PS_REMOVERS:
            names = None if st["holed"] else _ps_names(words[1:])
            if names is None:
                return True
            if not names or all(PS_EACH.fullmatch(x) for x in names):
                # its names come down the pipeline: those of the listing that feeds it, and no others
                fed = st["fed"]
                lister, listed = _ps_first(fed["words"]) if fed else ("", [])
                if lister not in PS_LISTERS or fed["holed"] or any(_ps_first(v["words"])[0] not in PS_SIFTS for v in st["via"]) \
                        or any(x.lower().endswith(".name") for x in names) or any(re.fullmatch(r"-na(?:me?)?", w, re.I) for w in listed):
                    return True
                names = _ps_names(listed[1:])
                if names is None:
                    return True
                names = names or ["."]
            if any(_ps_lies_outside(x, here, table) for x in names):
                return True
            continue
        if first in PS_SAYS:
            continue
        raw = st["raw"]
        # a delete that is not this shell's own word: handed to another shell, written for Python, or not read
        low = [w.lower() for w in words]
        at = next((k for k, w in enumerate(low) if w in (("/c", "/k") if first == "cmd" else ("-command", "-c"))), None) \
            if first in ("cmd", "powershell", "pwsh") else None
        if at is not None:
            # (a `$` that stood in single quotes is the inner shell's to fill)
            if _ps_outside(" ".join(words[at + 1:]).replace(KEPT, "$"), here, deep + 1):
                return True
            continue
        kept, k = [], 0
        while k < len(words):
            m = PS_REDIRECT.fullmatch(words[k])
            k += 1
            if m:
                k += not m.group(1)
            else:
                kept.append(words[k - 1])
        if first in PS_CARRIERS:
            # (a `$` that stood in single quotes is the other shell's to fill, and is weighed there as written; one
            # that PowerShell fills is not seen)
            if any(re.search(r"[`$@{}%]", w) for w in kept):
                if REMOVER_WORD.search(raw):
                    return True
            elif _named_outside(" ".join(shlex.quote(w.replace(KEPT, "$")) for w in kept), None, 1):
                return True
            continue
        typed = [w for w in kept[1:] if re.search(r"[\s(]", w) and (TYPED_HINT.search(w) or says(DELETES_FILES, w))]
        if not (typed or says(DELETES_FILES, raw) or PS_CALLS.search(raw) or TYPED_HINT.search(raw)):
            continue
        if not typed or any(_python_outside(w.replace(KEPT, "$"), here) for w in typed):
            return True
    return False


def _other_outside(shown: str, cwd: str | None) -> bool:
    """`_ps_outside` for the command's own lines. What cannot be read is not read more kindly: it counts as outside."""
    try:
        return _ps_outside(shown, cwd or None)
    except (ValueError, IndexError, TypeError, KeyError, AttributeError, RecursionError):
        return True


def classify(tool: str, tool_input: dict) -> tuple[str, str, dict] | None:
    """(type, one-line summary, detail) if this call is a high-risk type, else None."""
    # What is worked out about a piece of text is kept while this one call is judged (`_ONCE`), and dropped with it.
    kept = _ONCE.set({"said": {}, "words": {}})
    try:
        return _classify(tool, tool_input)
    finally:
        _ONCE.reset(kept)


def _classify(tool: str, tool_input: dict) -> tuple[str, str, dict] | None:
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
        _TYPED.set([])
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
            said_in: dict = {}          # place in SHELL -> the pieces that say its pattern, in their order (`_said` asks each piece once)
            for t in texts:
                if not t.startswith(QUIET):
                    for place in _said(t.lstrip(INSIDE)):
                        said_in.setdefault(place, []).append(t)
            in_lines = None             # place in SHELL -> (script, line) of the lines read that say it: made when first needed
            for place, (typ, pat) in enumerate(SHELL):
                hits = said_in.get(place, [])
                if not hits and typ in ACROSS:
                    # The service's address and the word that makes the call a change may stand in different pieces:
                    # the address in a variable, the call behind a function (`cf(){ curl ... "$@"; }; cf -X PUT
                    # "$API/dns_records/x"`). On 15 Dec 2026 a change of DNS records written so was not seen as one.
                    # The command's own variables are written out first: the verb may be in one (`M=PATCH; curl -X "$M"`).
                    whole = " ; ".join(t for t in texts if not t.startswith((INSIDE, QUIET)))
                    # (every value a variable is given stands in one of the copies; the halves may stand in any two)
                    if _in(pat, re.I | re.S, " ; ".join([whole, *_written_out(whole)])):
                        hits = [whole]
                if not hits:
                    continue
                if in_lines is None:
                    in_lines = {}
                    for word, body in read:
                        # (a line holds no line end, so a dot in a pattern meets none: it is asked as a piece is)
                        for line in body.replace("\\\n", " ").splitlines():
                            line = line.strip()
                            for at in _said(line):
                                in_lines.setdefault(at, []).append((word, line))
                lines = in_lines.get(place, [])
                shown_before = read and any(place in _said(t.lstrip(INSIDE)) for t in known)
                # (a delete the command shows may be of temporary files only, and the script's of anything: the
                # script's deleting lines are judged for themselves)
                if shown_before and not (typ == "delete.files" and lines):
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
                    # A thing named without a folder (`rm -rf build 2> /tmp/err.log`) is no path: it lies where the
                    # command stands, and is weighed there (`_outside_temp`). This too can only make it the heavier
                    # kind. A command for a shell that is not POSIX is weighed by `_other_outside` (a script it runs is
                    # a POSIX shell's, and its lines are weighed as such); text for a program that is no shell (Python
                    # above all), by `_typed_outside`.
                    if paths and all(TEMP.search(" " + p) for p in paths + fed) \
                            and not ((posix or read) and _outside_temp(shown, [line for _, line in lines] if read else None, cwd)) \
                            and not (not posix and not read and _other_outside(shown, cwd)) \
                            and not _typed_outside(shown, cwd, bool(read)):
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
            return bool(table) and "$" in t and any(protected(form) for word in re.findall(r"\S*\$\S*", t)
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
            shown = set(plain)
            in_script = any(names_protected(t) for t in dict.fromkeys(texts) if t not in shown)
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
