# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""`sut`: the ledger from a command line, for agents and sessions.

  sut ticket T-0001                      a ticket and its last log lines
  sut tickets [--status S] [--lane L]    list tickets
  sut tickets --brief-due                what waits on the owner with no write-up, or an old one (docs/CONSOLE.md)
  sut note T-0001 "text"                 add a log line under your name
  sut set T-0001 key=value ... [--note "why"]
  sut stage T-0001 [--plan "build,tests,review,..."] [NAME done|failed "what shows it"]
                                         a ticket's stages, in order: each is done only after the one before it
  sut new --title .. --ask .. --done-means .. --next-step .. --lane .. [--status S] [--waiting-on W]
  sut call AGENT "what to do" [--ticket T-0001] [--tool codex]   --tool: do it once with another model CLI than the agent's own
  sut open --on MACHINE --folder PATH ["first message"] [--as AGENT] [--name NAME] [--ask-each-time]
                                                           a full interactive session on that machine
  sut routines | sut routine NAME                          the scheduled routines | run one now
  sut notify "text" [--url /ticket/T-0001] [--urgent]    a notification on the owner's devices
  sut remind WHEN "text" [--as FACE] [--ticket T-0001]    a reminder to the owner at that time; no model runs.
                                         WHEN: 2026-12-08 09:00 | 2026-12-08 | tomorrow 09:00 | +3h | +2d
  sut reminders | sut reminders --cancel ID              what is waiting | take one back
  sut usage [--days 7]                   what our own runs used: runs, model runs, turns, tokens
  sut approvals | sut approvals --withdraw ID[.STEP] --why "text"   what waits for the owner's word | take your own request back
  sut allow --why "what it is for" --command 'THE COMMAND'   name a step this job still needs and the check would stop, so
                                          the owner is asked once for the whole job (--file PATH: a file that holds it)
  sut attach FILE [--ticket T-0001]      put a file from this machine where the owner can open it (up to 100 MB);
                                         prints the path to give him. A file already on the server needs no attaching
  sut fetch PATH [--to DIR]              bring a file the owner gave (a path under the console's files folder on
                                         the server) to this machine; prints where it is. Not needed on the server
  sut search "words" [--in ledger|files|chats] [--since 2026-11-01] [--until ..] [--tool claude|codex|grok]
             [--folder TEXT] [--by owner|agent|tool] [--limit N]
                                         search the ledger, Sutradhar's own files and all session history. An address,
                                         a path or an id is matched exactly; put a phrase in double quotes
  sut search --open c:KEY [--around N]   the messages around a hit in its session
  sut lookup "words"                     what is already on record about them: the owner's cards for the clients
                                         and projects they name, tickets, the owner's own words, rules
  sut subjects | sut subject NAME        the owner's cards for his clients and projects | one of them: who that is,
                                         where the work lives, on which machine, who usually does it, his standing
                                         rules for it, the latest sessions there (docs/SUBJECTS.md)
  sut agents                             every agent: what it is for, its tool, machine and folder
  sut tools                              whether each tool can run now on each machine, as code keeps it (runs, test
                                         calls, Try now); read it, never guess it (docs/ROUTING.md)
  sut platforms                          the platform profiles: who drafts a post for each place, who checks it
  sut draft PLATFORM "what it is about" --ticket T-0001 [--as AGENT]
                                         a draft post by that platform's profile: drafted, checked by another maker's
                                         model, then in the owner's hands; nothing is posted (docs/PLATFORMS.md)
  sut review T-0001 --repo PATH --range A..B [--author-cli claude] [--author-model opus] [--full]
                                         a second model reviews that change; run again after fixes for the second
                                         pass. The verdict goes on the ticket (docs/REVIEW.md)
  sut stuck T-0001 "why, in plain words"  the review said fix first and you cannot settle it: the owner gets the choices
  sut handoff AGENT "what to do" --title T [--notes "what was agreed"] [--ticket T-0001]
                                         the chief only: hand agreed work to an agent in a new thread of its own.
                                         --ticket: the ticket the work is for (not given: the one this job is on)
  sut agent-new NAME --title T --brief "who it is" [--cli claude] [--model M] [--runner R] [--cwd PATH]
                [--rules a.md,b.md] [--lanes x,y]  the chief only, on the owner's yes: write a new agent
  sut rules [AREA]                       the rule files there are | the rules of one area, to
                                         read before working in it (posting, mail, engineering ...)

Who you are comes from NG_NEXT_SUTRADHAR_WRITER; every write is signed with that writer's key.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.parse
import uuid

from . import about, intake, settings
from .client import ApiError, Client, Offline
from sutradhar_db import signing


def parse_set(pairs: list[str]) -> dict:
    out = {}
    for p in pairs:
        k, sep, v = p.partition("=")
        if not sep or not k:
            sys.exit(f"needs key=value, got {p!r}")
        out[k] = json.loads(v) if v[:1] in ('"', "[", "{") else v
    return out


def queued() -> str:
    return f"queued in the outbox: {settings.server()} is unreachable; it will be stored when it is back"


def offline(a, api) -> int:
    """The server cannot be reached. Read from the working copy; queue what can wait."""
    import os
    from . import local
    wc = local.working_copy()
    if os.environ.get("NG_NEXT_SUTRADHAR_OUTBOX") != "1" or not (wc / "tickets").is_dir():
        print("the console cannot be reached and this machine keeps no working copy", file=sys.stderr)
        return 2
    synced = (wc / "SYNCED").read_text(encoding="utf-8").strip() if (wc / "SYNCED").is_file() else "unknown"
    note = f"({settings.server()} unreachable: this is the working copy, last synced {synced})"
    if a.cmd == "ticket":
        f = wc / "tickets" / f"{a.id}.md"
        if not f.is_file():
            print(f"{a.id} is not in the working copy {note}", file=sys.stderr)
            return 1
        print(note + "\n" + f.read_text(encoding="utf-8"))
        return 0
    if a.cmd == "tickets" and a.brief_due:
        # Which write-ups are due only the console knows. Nothing on standard output: a routine that asks this before it
        # starts a model starts none.
        print(f"sut: which write-ups are due is known only while the console answers {note}", file=sys.stderr)
        return 0
    if a.cmd == "tickets":
        print(note)
        for f in sorted((wc / "tickets").glob("T-*.md")):
            head = dict(ln.partition(":")[::2] for ln in f.read_text(encoding="utf-8").split("---")[1].strip().split("\n") if ":" in ln)
            st, lane, title = (head.get(k, "").strip().strip('"') for k in ("status", "lane", "title"))
            if (not a.status or st == a.status) and (not a.lane or lane == a.lane):
                print(f"{f.stem}  {st:<15} {lane:<12} {title}")
        return 0
    if a.cmd == "new":
        a.reserved_id = local.Sync(api).take_reserved_id()
        if not a.reserved_id:
            print(f"no ticket number is reserved for offline use; try again when {settings.server()} is reachable", file=sys.stderr)
            return 2
        return None        # carry on: the write goes to the outbox
    print(f"an agent cannot be called while {settings.server()} is unreachable", file=sys.stderr)
    return 2


def show_subject(g: dict, out=None, whole: bool = False) -> None:
    """One card of the owner's for a client or a project, in lines."""
    out = out or sys.stdout
    print(f"card    {g['name']} ({g['kind']}): {g['title']}" + (f"  [named as \"{g['as']}\"]" if g.get("as") else ""), file=out)
    if g.get("names"):
        print(f"        also called: {', '.join(g['names'])}", file=out)
    if g.get("client"):
        print(f"        client: {g['client']}", file=out)
    if g.get("projects"):
        print(f"        projects on record: {', '.join(g['projects'])}", file=out)
    if g.get("folder"):
        print(f"        the work lives in {g['folder']} on {g.get('machine') or 'a machine the card does not name'}", file=out)
    if g.get("agent"):
        print(f"        usually done by {g['agent']}", file=out)
    notes = (g.get("notes") or "").strip().splitlines()
    for ln in notes if whole else notes[:4]:
        print(f"        > {ln}", file=out)
    if not whole and len(notes) > 4:
        print(f"        > ... {len(notes) - 4} more lines: sut subject {g['name']}", file=out)
    for ln in g.get("history") or []:
        print("        " + ln, file=out)


def show_lookup(d: dict, out=None) -> None:
    out = out or sys.stdout
    for g in d.get("subjects", []):
        show_subject(g, out)
    if not (d.get("tickets") or d.get("said") or d.get("rules")):
        if not d.get("subjects"):
            print("nothing on record for: " + " ".join(d.get("words", [])), file=out)
        return
    for t in d.get("tickets", []):
        print(f"ticket  {t['id']} [{t['status']}] {t['title'][:110]}", file=out)
    for s in d.get("said", []):
        print(f"he said {s['at']} in {s['where']}: {s['text'][:200]}", file=out)
    for r in d.get("rules", []):
        print(f"rule    {r['file']}: {r['line'][:200]}", file=out)


def rules_dir():
    """Where rule files are read on this machine: the working copy if it keeps one (it
    mirrors the server), else the data folder."""
    from . import profiles
    if os.environ.get("NG_NEXT_SUTRADHAR_PROFILE_DIR"):
        return profiles.base_dir() / "rules"
    wc = profiles.data_dir() / "working-copy" / "rules"
    return wc if wc.is_dir() else profiles.data_dir() / "rules"


def rules(area: str) -> int:
    d = rules_dir()
    names = sorted(p.stem for p in d.glob("*.md")) if d.is_dir() else []
    if not area:
        print(chr(10).join(names) if names else "no rule files on this machine")
        return 0
    f = d / f"{area}.md"
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", area) or not f.is_file():
        print(f"no rule file for {area!r}. There are: {', '.join(names) or 'none'}. "
              "Work by the shared rules, and say in your answer that this area has no rule file.", file=sys.stderr)
        return 1
    print(f.read_text(encoding="utf-8").strip())
    return 0




def committed_tree(repo: str, head: str) -> tuple[bytes, dict]:
    """The tree of a commit as a tar.gz of its committed blobs, byte for byte: not `git archive`, which applies the
    repository's .gitattributes (line endings, export-ignore, export-subst) and this machine's settings. With it the
    submodules, {path: commit id}, which a tar cannot hold."""
    import io
    import subprocess
    import tarfile
    rows = subprocess.run(["git", "-C", repo, "ls-tree", "-r", "-z", "--full-tree", head], capture_output=True, check=True).stdout
    entries, links = [], {}
    for row in rows.split(b"\0"):
        if not row:
            continue
        meta, _, path = row.partition(b"\t")
        mode, kind, sha = meta.decode().split()
        name = path.decode("utf-8", "surrogateescape")
        if kind == "commit":
            links[name] = sha
        elif kind == "blob":
            entries.append((mode, sha, name))
    cat = subprocess.Popen(["git", "-C", repo, "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.PAX_FORMAT) as tf:
        for mode, sha, name in entries:
            cat.stdin.write(sha.encode() + b"\n"); cat.stdin.flush()
            size = int(cat.stdout.readline().split()[2])
            data = cat.stdout.read(size); cat.stdout.read(1)
            info = tarfile.TarInfo(name)
            if mode == "120000":
                info.type, info.linkname = tarfile.SYMTYPE, data.decode("utf-8", "surrogateescape")
                tf.addfile(info)
            else:
                info.size, info.mode = size, 0o755 if mode == "100755" else 0o644
                tf.addfile(info, io.BytesIO(data))
    cat.stdin.close(); cat.wait()
    return buf.getvalue(), links


def review_request(a) -> dict:
    """What `sut review` sends: both ends of the change, each as its commit object and its committed files. The
    server works out from them what changed, whether it is documents only, and its size: nothing is taken on the
    caller's word."""
    import subprocess
    base, _, head = a.range.partition("..")
    if not base or not head:
        raise SystemExit("--range is BASE..HEAD")
    git = lambda *x: subprocess.run(["git", "-C", a.repo, *x], capture_output=True, check=True).stdout
    out = {"ticket": a.ticket, "author_cli": a.author_cli, "author_model": a.author_model}
    # asked from inside an agent's own run: the console goes on from the verdict by itself (docs/REVIEW.md, 1.0.8)
    if os.environ.get("NG_NEXT_SUTRADHAR_JOB"):
        out["job"], out["repo"] = os.environ["NG_NEXT_SUTRADHAR_JOB"], os.path.abspath(a.repo)
    for end, rev in (("base", base), ("head", head)):
        sha = git("rev-parse", rev).decode().strip()
        out[end] = sha
        out[f"{end}_object"] = git("cat-file", "commit", sha).decode("utf-8", "surrogateescape")
        out[f"{end}_tree"], out[f"{end}_gitlinks"] = committed_tree(a.repo, sha)
    return out


def add_since(a, d: dict, since: str) -> str:
    """A pass after a fix first is a fix-check: it sends the commit the last review read as a third end, and reads only
    what changed since. Without that commit here (a history rewritten and collected), the pass reads the whole range."""
    import subprocess
    if not since or since == d["head"] or getattr(a, "full", False):
        return ""
    git = lambda *x: subprocess.run(["git", "-C", a.repo, *x], capture_output=True, check=True).stdout
    try:
        d["since_object"] = git("cat-file", "commit", since).decode("utf-8", "surrogateescape")
        d["since_tree"], d["since_gitlinks"] = committed_tree(a.repo, since)
    except subprocess.CalledProcessError:
        d.pop("since_object", None)
        print(f"the commit the last review read ({since[:12]}) is not in this repository; the whole range is reviewed")
        return ""
    d["since"] = since
    return since


def now_text(n: dict) -> str:
    """What `sut now` prints: the in-flight part of an installation's NOW.md, as the ledger has it now, in Markdown."""
    short = lambda s: (s or "")[:16].replace("T", " ")
    # one line, and no Markdown of a writer's: never a heading, a link, an image or markup in the document it goes in
    one = lambda s: re.sub(r"([\\`*_\[\]()!#|>~])", r"\\\1", " ".join(str(s or "").split()).replace("<", "&lt;"))
    out = [f"## In flight (from the ledger, {short(n['at'])} UTC)", "", "Machines:"]
    con = n.get("console") or {}
    out.append(f"- console: {con.get('version') or '?'}" + (f" at {con['commit'][:12]}" if con.get("commit") else ""))
    for m in n.get("machines") or []:
        out.append(f"- {one(m['runner'])}: " + (m["version"] or "version not said") + (f" at {m['commit'][:12]}" if m["commit"] else "")
                   + (f", last asked for work {short(m['seen'])} UTC" if m.get("seen") else ", not heard from since the console started"))
    def block(title, rows, line):
        out.extend(["", f"{title}:"] + ([line(r) for r in rows] or ["- none"]))
    block("Releases open (tickets named with a version)", n.get("releases") or [], lambda r: f"- {r['id']} ({one(r['status'])}): {one(r['title'])}")
    block("With the chief (the work ended without saying where the ticket stands)", n.get("with_chief") or [],
          lambda r: f"- {one(r['ticket'])}: {one(r['title'])} ({one(r['agent'])}, " + ("at it" if r["state"] == "claimed" else "to start")
          + (", for the second time: to be put to the owner" if r["times"] > 1 else "") + f", since {short(r['since'])} UTC)")
    block("Running", n.get("running") or [], lambda r: f"- {r['id'][:8]} {one(r['agent'])} {one(r['kind'])}"
          + (f" on {one(r['ticket'])}" if r["ticket"] else "") + f", {one(r['runner'])}" + (f", {one(r['model'])}" if r["model"] else "")
          + f", since {short(r['since'])} UTC" + (f": {one(r['step'])}" if r["step"] else ""))
    block("Held", n.get("held") or [], lambda r: f"- {r['id'][:8]} {one(r['agent'])} {one(r['kind'])}"
          + (f" on {one(r['ticket'])}" if r["ticket"] else "") + f", until {short(r['until'])} UTC" + (f": {one(r['why'])}" if r["why"] else ""))
    block("Reviews (in hand, or finished in the last 3 days)", n.get("reviews") or [], lambda r: f"- {one(r['ticket'])} {r['range']}"
          + (" fix-check" if r["kind"] == "fix-check" else "") + f" by {r['by'] or 'a reviewer to be picked'}: "
          + (r["verdict"] if r["state"] == "done" else r["state"]) + f" ({short(r['at'])} UTC)")
    block("Tools that cannot run now", n.get("tools") or [], lambda r: f"- {one(r['runner'])} {one(r['cli'])}" + (f" {one(r['model'])}" if r["model"] else "")
          + f": {one(r['state'])}" + (f" until {short(r['until'])} UTC" if r["until"] else ""))
    own = n.get("owner") or {}
    block("Waiting on the owner: approvals", own.get("approvals") or [], lambda r: f"- {r['id'][:8]} from {one(r['by'])}: {one(r['summary'])}")
    recent = own.get("recent") or []
    out.extend(["", f"Waiting on the owner: {own.get('waiting', 0)} ticket(s); changed in the last 7 days"
                + (f" ({len(recent)} shown of {own.get('recent_total')})" if own.get("recent_total", 0) > len(recent) else "") + ":"]
               + ([f"- {r['id']}: {one(r['title'])}" for r in own.get("recent") or []] or ["- none"]))
    return "\n".join(out)


def any_text_prints() -> None:
    """Whatever a ticket holds can be printed. On Windows a pipe or a file is written in the machine's old code page,
    which cannot hold an arrow or a name in another script, and printing one stopped `sut` with an error. Such a
    stream is written in UTF-8 instead; a console window already takes any text and is left as it is."""
    for stream in (sys.stdout, sys.stderr):
        enc = (getattr(stream, "encoding", "") or "").lower().replace("-", "")
        if enc != "utf8" and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def main() -> int:
    any_text_prints()
    ap = argparse.ArgumentParser(prog="sut", description=__doc__.replace(settings.DEFAULTS["server_name"], settings.server()),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=about.line())
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ticket"); p.add_argument("id"); p.add_argument("--log", type=int, default=8)
    p = sub.add_parser("tickets"); p.add_argument("--status", default=""); p.add_argument("--lane", default="")
    p.add_argument("--brief-due", action="store_true", help="only what waits on the owner with no write-up, or one older than its last change")
    p = sub.add_parser("note"); p.add_argument("id"); p.add_argument("text")
    p = sub.add_parser("set"); p.add_argument("id"); p.add_argument("pairs", nargs="+"); p.add_argument("--note", default="")
    p.add_argument("--looked", action="store_true", help="you read what the lookup showed and it does not answer the question")
    p.add_argument("--read", type=int, default=0, help="the number of the owner's latest answer you have read and acted on")
    p.add_argument("--reopen", action="store_true", help="put a closed ticket back in the owner's hands, on purpose")
    p = sub.add_parser("lookup"); p.add_argument("words")
    p = sub.add_parser("search"); p.add_argument("words", nargs="?", default=""); p.add_argument("--open", default="")
    p.add_argument("--in", dest="where", default="all"); p.add_argument("--since", default=""); p.add_argument("--until", default="")
    p.add_argument("--tool", default=""); p.add_argument("--folder", default=""); p.add_argument("--by", default="")
    p.add_argument("--limit", type=int, default=8); p.add_argument("--around", type=int, default=6)
    p.add_argument("--session", default=""); p.add_argument("--digests", action="store_true")
    p = sub.add_parser("fetch"); p.add_argument("path"); p.add_argument("--to", default="")
    p = sub.add_parser("attach"); p.add_argument("file"); p.add_argument("--ticket", default="")
    p = sub.add_parser("new")
    for f in ("title", "ask", "done-means", "next-step", "lane"):
        p.add_argument(f"--{f}", required=True)
    p.add_argument("--status", default="open"); p.add_argument("--waiting-on", default="")
    p.add_argument("--source", default=""); p.add_argument("--due", default=""); p.add_argument("--urgent", action="store_true")
    p = sub.add_parser("call"); p.add_argument("agent"); p.add_argument("instruction"); p.add_argument("--ticket", default="")
    p.add_argument("--tool", default="", help="the model CLI to do this once, if not the agent's own (claude, codex, grok)")
    p.add_argument("--model", default="", help="the model to do this once with, if not the agent's own (for claude: opus, sonnet, fable)")
    p.add_argument("--effort", default="", choices=("", "low", "medium", "high", "xhigh", "max"),
                   help="the effort to do this once with; else the picker's, by the work (docs/ROUTING.md)")
    p = sub.add_parser("draft"); p.add_argument("platform"); p.add_argument("about"); p.add_argument("--ticket", required=True)
    p.add_argument("--as", dest="agent", default="", help="the agent it is drafted under, if not you")
    sub.add_parser("platforms")
    sub.add_parser("subjects")
    p = sub.add_parser("subject"); p.add_argument("name")
    p = sub.add_parser("open"); p.add_argument("prompt", nargs="?", default=""); p.add_argument("--on", required=True)
    p.add_argument("--folder", required=True); p.add_argument("--as", dest="agent", default="")
    p.add_argument("--name", default=""); p.add_argument("--ask-each-time", action="store_true",
                                                         help="start in the CLI's normal permission mode, not its bypass mode")
    p.add_argument("--quiet", action="store_true", help="do not tell the owner when it is open (for practice launches)")
    sub.add_parser("routines"); p = sub.add_parser("routine"); p.add_argument("name")
    p = sub.add_parser("notify"); p.add_argument("text"); p.add_argument("--url", default=""); p.add_argument("--urgent", action="store_true")
    p = sub.add_parser("rules"); p.add_argument("area", nargs="?", default="")
    p = sub.add_parser("remind"); p.add_argument("when"); p.add_argument("text")
    p.add_argument("--as", dest="face", default=""); p.add_argument("--ticket", default="")
    p = sub.add_parser("later", help="end your run and look again at a set time, on the ticket or in the thread you work in")
    p.add_argument("when"); p.add_argument("what")
    p = sub.add_parser("reminders"); p.add_argument("--cancel", default="")
    p = sub.add_parser("usage"); p.add_argument("--days", type=int, default=7)
    p = sub.add_parser("approvals"); p.add_argument("--withdraw", default=""); p.add_argument("--why", default="")
    p = sub.add_parser("allow"); p.add_argument("--why", required=True); p.add_argument("--command", default="")
    p.add_argument("--file", default="", help="a file that holds the command, for one with quotes or several lines")
    p.add_argument("--tool", default="Bash", help="the tool it will be run with, as that tool is named to you")
    sub.add_parser("agents")
    sub.add_parser("tools")
    sub.add_parser("now", help="what is in flight, from the ledger: the in-flight part of an installation's NOW.md")
    p = sub.add_parser("stage", help="a ticket's stages, in order (a release: build, tests, review, ...)")
    p.add_argument("id"); p.add_argument("stage", nargs="*", help="NAME done|failed \"what shows it\"")
    p.add_argument("--plan", default="", help="the stages, comma-separated, set once")
    p = sub.add_parser("stuck"); p.add_argument("ticket"); p.add_argument("why")
    p = sub.add_parser("review"); p.add_argument("ticket"); p.add_argument("--repo", default=".")
    p.add_argument("--range", required=True, help="BASE..HEAD of the change")
    p.add_argument("--full", action="store_true", help="read the whole range, even after a fix first (a fix-check reads "
                                                       "only what changed since the last review)")
    p.add_argument("--author-cli", default=os.environ.get("NG_NEXT_SUTRADHAR_AUTHOR_CLI", ""),
                   help="the tool that wrote the change; not given: the asking agent's own")
    p.add_argument("--author-model", default=os.environ.get("NG_NEXT_SUTRADHAR_AUTHOR_MODEL", ""))
    p = sub.add_parser("handoff"); p.add_argument("agent"); p.add_argument("text"); p.add_argument("--title", required=True)
    p.add_argument("--notes", default=""); p.add_argument("--ticket", default="")
    p = sub.add_parser("pass-on"); p.add_argument("job")
    p = sub.add_parser("agent-new"); p.add_argument("name"); p.add_argument("--title", required=True)
    p.add_argument("--brief", required=True)
    for f in ("cli", "model", "mode", "runner", "cwd", "rules", "lanes"):
        p.add_argument(f"--{f}", default="")
    a = ap.parse_args()
    if a.cmd == "rules":                # local files; no key and no network needed
        return rules(a.area)

    try:
        api = Client()
    except KeyError as e:               # no writer named: say what is missing, in one line
        print(f"sut: {e.args[0]} is not set. It names the writer you are; that writer needs a key on this machine "
              f"(docs/INSTALL.md, \"Using sut by hand\").", file=sys.stderr)
        return 2
    except (RuntimeError, OSError, ValueError) as e:
        print(f"sut: {e}", file=sys.stderr)
        return 2
    try:
        if a.cmd in ("ticket", "tickets", "new", "call"):
            try:
                api.call("GET", "/api/health", timeout=6)
            except Offline:
                rc = offline(a, api)
                if rc is not None:
                    return rc
        if a.cmd == "ticket":
            t = api.call("GET", f"/api/tickets/{a.id}?log={a.log}")
            print(f"# {t['id']}")
            for k, v in t["fields"].items():
                if k != "id":
                    print(f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}")
            if t.get("with_chief"):
                print(f"now: {t['with_chief']}")
            print("\n## Log (last lines)")
            for ln in t["log"]:
                print(f"- {ln['at'][:16]} [{ln['writer']}] {ln['text']}" if ln["at"] else ln["text"])
        elif a.cmd == "stage":
            t = api.call("GET", f"/api/tickets/{a.id}?log=0")
            stages = list(t["fields"].get("stages") or [])
            if a.plan:
                if stages:
                    sys.exit(f"{a.id} has its stages already; they are not set again")
                stages = [{"name": " ".join(n.split()), "state": "waiting"} for n in a.plan.split(",") if n.strip()]
            elif a.stage:
                if len(a.stage) != 3 or a.stage[1] not in ("done", "failed"):
                    sys.exit('needs NAME done|failed "what shows it"')
                name, state, shows = a.stage
                hit = [s for s in stages if s.get("name") == name]
                if not hit:
                    sys.exit(f"{a.id} has no stage {name!r}: " + ", ".join(s.get("name", "") for s in stages))
                hit[0].update(state=state, shows=shows, by=api.w.name, at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"))
            if a.plan or a.stage:
                payload = {"set": {"stages": stages}, "note": f"Stage {a.stage[0]}: {a.stage[1]}. {a.stage[2]}" if a.stage
                           else "Stages: " + ", ".join(s["name"] for s in stages)}
                if os.environ.get("NG_NEXT_SUTRADHAR_JOB"):
                    payload["job"] = os.environ["NG_NEXT_SUTRADHAR_JOB"]
                e = api.event(a.id, "ticket.changed", payload)
                if e.get("queued"):
                    print(queued())
                    return 0
            for s in stages:
                print(f"{'x' if s.get('state') == 'done' else '!' if s.get('state') == 'failed' else ' '} {s.get('name')}"
                      + (f": {s.get('shows')}" if s.get("shows") else ""))
        elif a.cmd == "tickets":
            q = "&".join(f"{k}={v}" for k, v in (("status", a.status), ("lane", a.lane), ("brief", "due" if a.brief_due else "")) if v)
            for t in api.call("GET", "/api/tickets" + (f"?{q}" if q else ""))["tickets"]:
                print(f"{t['id']}  {t['status']:<15} {t['lane']:<12} {t['title']}")
        elif a.cmd == "note":
            e = api.event(a.id, "ticket.note", {"text": a.text})
            print(queued() if e.get("queued") else f"{e['ticket']} #{e['seq']} noted by {e['writer']}")
        elif a.cmd == "fetch":
            from pathlib import Path
            if Path(a.path).is_file():
                print(a.path)                      # this is the server: the file is already here
                return 0
            folder = Path(a.to).expanduser() if a.to else Path(os.environ.get("NG_NEXT_SUTRADHAR_DATA", ".")) / "given"
            folder.mkdir(parents=True, exist_ok=True)
            out, have = folder / a.path.replace(chr(92), "/").rsplit("/", 1)[-1], 0
            with open(out, "wb") as fh:
                while True:
                    data = api.call_bytes("GET", f"/api/files/get?path={urllib.parse.quote(a.path)}&offset={have}", timeout=300)
                    if not data:
                        break
                    fh.write(data); have += len(data)
                    if len(data) < 8 * 1024 * 1024:
                        break
            print(out)
        elif a.cmd == "attach":
            from pathlib import Path
            f = Path(a.file).expanduser()
            if not f.is_file():
                print(f"there is no file {f}", file=sys.stderr)
                return 1
            if f.stat().st_size > 100 * 1024 * 1024:
                print(f"larger than 100 MB: put it on {settings.server()} and give the owner its path there", file=sys.stderr)
                return 1
            r = api.call_raw("POST", "/api/files?name=" + urllib.parse.quote(f.name), f.read_bytes(), timeout=900)
            if a.ticket:
                api.event(a.ticket, "ticket.note", {"text": f"Attached: {r['path']} ({f.name}, {r['bytes']} bytes)"})
            print(r["path"])
        elif a.cmd == "search":
            if a.open:
                s = api.call("GET", f"/api/search/open?ref={urllib.parse.quote(a.open)}&around={a.around}&session={urllib.parse.quote(a.session)}", timeout=60)
                print(f"session {s['session']} ({s['tool']}, {s['kind']}) in {s['folder'] or '?'}: {s['title']}")
                for m in s["messages"]:
                    print(f"\n{'>>' if m['hit'] else '--'} {m['at'] or 'no time'} {m['who']}" + (f" ({m['note']})" if m["note"] else ""))
                    for part, label in ((m["said"], ""), (m["command"], "ran: "), (m["output"], "came back: ")):
                        if part:
                            print(label + part[:3000])
            else:
                q = urllib.parse.urlencode({"q": a.words, "where": a.where, "limit": a.limit, "since": a.since, "until": a.until,
                                            "tool": a.tool, "folder": a.folder, "by": a.by, "session": a.session,
                                            "digests": int(a.digests), "job": os.environ.get("NG_NEXT_SUTRADHAR_JOB", "")})
                print(api.call("GET", "/api/search?" + q, timeout=90)["text"])
        elif a.cmd == "lookup":
            show_lookup(api.call("GET", "/api/lookup?q=" + urllib.parse.quote(a.words)))
        elif a.cmd == "set":
            payload = {"set": parse_set(a.pairs)}
            if payload["set"].get("status") == "waiting-owner" and api.w.name != "owner":
                # Asking the owner: first, what is already on record. Not skippable by forgetting.
                asked = " ".join([a.note, str(payload["set"].get("next_step", ""))]).strip()
                terms = " ".join(intake.search_terms(asked)[:6])
                found = api.call("GET", "/api/search?" + urllib.parse.urlencode(
                    {"q": terms, "limit": 6, "job": os.environ.get("NG_NEXT_SUTRADHAR_JOB", "")}), timeout=90) if terms else {}
                hits = [h for h in found.get("own", []) if h.get("ref") != a.id] + found.get("chats", [])
                if hits and not a.looked:
                    print("Before this goes to the owner: this is already on record and may answer it.", file=sys.stderr)
                    print(found["text"], file=sys.stderr)
                    print("If one of these answers it, act on that and do not ask him. If none does, repeat the command "
                          "with --looked.", file=sys.stderr)
                    return 3
                a.note = (a.note + " " if a.note else "") + (
                    f"(Searched before asking: {terms}. What was found did not answer it.)" if hits
                    else f"(Searched before asking: {terms}. Nothing on record.)" if terms else "")
            if a.note:
                payload["note"] = a.note
            # who changes it, so the ledger can tell whether his answers came after this job started (0.9.88)
            if os.environ.get("NG_NEXT_SUTRADHAR_JOB"):
                payload["job"] = os.environ["NG_NEXT_SUTRADHAR_JOB"]
            if a.read:
                payload["read"] = a.read
            if a.reopen:
                payload["reopen"] = True
            e = api.event(a.id, "ticket.changed", payload)
            print(queued() if e.get("queued") else f"{e['ticket']} #{e['seq']} changed by {e['writer']}")
        elif a.cmd == "new":
            tid = getattr(a, "reserved_id", None) or api.call("GET", "/api/next-ticket-id")["id"]
            fields = {"id": tid, "title": a.title, "status": a.status, "lane": a.lane,
                      "asked": dt.date.today().isoformat(), "source": a.source or f"opened by {api.w.name}",
                      "ask": a.ask, "done_means": a.done_means, "next_step": a.next_step,
                      "waiting_on": a.waiting_on, "due": a.due, "evidence": []}
            if a.urgent:
                fields["priority"] = "urgent"
            e = api.event(tid, "ticket.created", {"fields": fields})
            print(f"{tid} " + (queued() if e.get("queued") else f"opened by {e['writer']}"))
        elif a.cmd == "notify":
            r = api.call("POST", "/api/notify", {"text": a.text, "url": a.url, "urgent": a.urgent})
            print(f"sent to {r['devices']} device(s)" if r["devices"] else
                  "not delivered: no device of the owner's has notifications turned on")
        elif a.cmd == "open":
            agent = a.agent or api.w.name
            payload = {"on": a.on, "folder": a.folder, "name": a.name, "prompt": a.prompt,
                       "bypass": not a.ask_each_time, "quiet": a.quiet, "reply_thread": f"agent/{agent}"}
            j = api.call("POST", "/api/jobs", {"agent": agent, "kind": "session", "payload": payload})
            print(f"queued: a session as {agent} on {a.on} in {a.folder} (job {j['id']}). "
                  "The runner there reports when it is open.")
        elif a.cmd == "routines":
            d = api.call("GET", "/api/routines")
            for r in d["routines"]:
                print(f"{r['name']:<28} {r['agent']:<12} {r['schedule']:<16} {'on ' if r['enabled'] else 'off'} "
                      f"{(r['last_state'] + ' ' + r['last_at'][:16]) if r['last_at'] else 'never run'}")
            for n, why in d["problems"].items():
                print(f"{n}: cannot be used: {why}")
            print(f"(times are {d['timezone']})")
        elif a.cmd == "routine":
            j = api.call("POST", f"/api/routines/{a.name}/run", {})
            print(f"queued now for {j['agent']}: job {j['id']}")
        elif a.cmd == "remind":
            face = a.face or api.w.name
            j = api.call("POST", "/api/jobs", {"agent": face, "kind": "remind", "when": a.when, "ticket": a.ticket,
                                               "payload": {"text": a.text, "reply_thread": f"agent/{face}"},
                                               "job": os.environ.get("NG_NEXT_SUTRADHAR_JOB", "")})
            print(f"reminder set for {j['due']}, to be said under {face} (id {j['id'][:8]})")
        elif a.cmd == "later":
            j = api.call("POST", "/api/later", {"when": a.when, "what": a.what, "job": os.environ.get("NG_NEXT_SUTRADHAR_JOB", "")})
            print(f"you are started again here at {j['due']} (a look set before for the same thread or ticket is taken back). "
                  "End your run now. Nobody is told: when you look again, write what you found on the ticket, or say it in the thread.")
        elif a.cmd == "reminders":
            if a.cancel:
                full = [r["id"] for r in api.call("GET", "/api/reminders")["reminders"] if r["id"].startswith(a.cancel)]
                if len(full) != 1:
                    print(f"{len(full)} waiting reminders start with {a.cancel!r}; give more of the id", file=sys.stderr)
                    return 1
                api.call("POST", f"/api/reminders/{full[0]}/cancel", {})
                print("taken back")
            else:
                rs = api.call("GET", "/api/reminders")["reminders"]
                for r in rs:
                    print(f"{r['id'][:8]}  {r['due']:<22} {r['face']:<12} {r['ticket']:<7} {r['text'][:90]}")
                if not rs:
                    print("no reminder is waiting")
        elif a.cmd == "approvals":
            rs = api.call("GET", "/api/approvals")["approvals"]
            if a.withdraw:
                given, _, step = a.withdraw.partition(".")
                full = [r["id"] for r in rs if r["id"].startswith(given)]
                if len(full) != 1:
                    print(f"{len(full)} waiting requests start with {a.withdraw!r}", file=sys.stderr)
                    return 1
                api.call("POST", f"/api/approvals/{full[0]}/withdraw", {"why": a.why, "step": step})
                print("taken back")
            else:
                for r in rs:
                    print(f"{r['id'][:8]}  {r['at'][:16]}  {r['by']:<12} {r['type']:<20} {r['summary'][:90]}")
                    steps = r.get("steps") or []
                    for s in steps if len(steps) > 1 else []:
                        print(f"    .{s['n']}  {s['type']:<20} {s['summary'][:100]}")
                if not rs:
                    print("nothing is waiting for the owner's word")
        elif a.cmd == "allow":
            from . import gate
            command = a.command
            if a.file:
                with open(a.file, encoding="utf-8") as f:
                    command = f.read().strip("\n")
            if not command.strip():
                print("give the command: --command 'THE COMMAND', or --file PATH", file=sys.stderr)
                return 1
            asked = gate.request_of(a.tool, {"command": command}, os.getcwd())
            if not asked:
                print("The check does not stop this command: run it, nothing has to be asked.")
                return 0
            if not asked["job"]:
                print("This is for a job Sutradhar runs. Here, run the command: the check asks when it is made.", file=sys.stderr)
                return 1
            v = api.call("POST", "/api/gate/ahead", {**asked, "why": a.why})
            print("The check lets this run without asking him: run it." if v.get("allow") and not v.get("approval") else v.get("reason", ""))
        elif a.cmd == "usage":
            d = api.call("GET", f"/api/usage?days={a.days}")
            print(f"since {d['since']}:  what / agent / runs / model runs / silent / failed / turns / tokens / CLI's cost figure")
            for r in d["rows"]:
                print(f"{r['what'][:30]:<30} {r['agent']:<12} {r['runs']:>4} {r['model_runs']:>4} {r['silent']:>4} "
                      f"{r['failed']:>3} {r['turns']:>5} {r['tokens']:>10,} {r['cost_usd']:>7.2f}")
        elif a.cmd == "review":
            d = review_request(a)
            since = api.call("GET", f"/api/reviews/since?ticket={a.ticket}&base={d['base']}")["since"]
            ends = ("base", "head", "since") if add_since(a, d, since) else ("base", "head")
            for end in ends:                # every end goes to the server first; it works out the change, and the review runs there
                d[f"{end}_archive"] = api.call_raw("POST", f"/api/files?name={a.ticket}-{end}.tar.gz", d.pop(f"{end}_tree"),
                                                   timeout=900)["path"]
            j = api.call("POST", "/api/reviews", d)
            if j.get("line"):
                print(j["line"])
            elif j.get("wait"):
                print(f"review {j['id']} waits for a limit ({j['why']}); it starts by itself")
            else:
                what = (f"fix-check of {j['since'][:7]}..{d['head'][:7]}, what changed since the last review"
                        if j.get("kind") == "fix-check" else f"{d['base'][:7]}..{d['head'][:7]}")
                print(f"review {j['id']} ({what}; pass {j['pass']}{', small' if j['small'] else ''}) queued with "
                      f"{j['cli']}{' ' + j['model'] if j['model'] else ''}: {j['how']}. The verdict goes on {a.ticket}.")
        elif a.cmd == "stuck":
            j = api.call("POST", "/api/reviews/stuck", {"ticket": a.ticket, "why": a.why})
            print(f"{a.ticket}: the owner is asked, with the choices, " + ("when this run has ended. End now; change nothing more." if j.get("later")
                  else "now. Do nothing more on it until he answers."))
        elif a.cmd == "now":
            print(now_text(api.call("GET", "/api/now")))
        elif a.cmd == "tools":
            got = api.call("GET", "/api/tools")
            rows = got["tools"]
            words = {"usable": "can run", "limited": "at its limit", "credits": "out of credits", "broken": "broken"}
            for r in rows:
                acts = r.get("acts_as") or r["state"]       # what routing acts on, not only what was last recorded
                state = words.get(acts, acts)
                if acts == "limited" and r.get("until"):
                    state += f" until {r['until'][:16].replace('T', ' ')}"
                if acts != "usable" and r.get("next_probe_at"):
                    state += f"; tested again at {r['next_probe_at'][:16].replace('T', ' ')}"
                if r.get("note"):
                    state += f" ({r['note']})"
                said = str((r.get("evidence") or {}).get("said") or "")
                print(f"{r['runner']:<14} {r['cli']}{' ' + r['model'] if r['model'] else '':<12} {state}"
                      f"  (since {str(r['since'])[:16].replace('T', ' ')}, by {r['source'] or '-'})"
                      + (f"\n{'':<14} it said: {said[:140]}" if said and acts != "usable" else ""))
            if not rows:
                print("nothing on record yet: a tool is recorded when a run on it ends")
            for r in got.get("seen") or []:         # what each tool says of itself (docs/TOOLS.md)
                if not r.get("installed"):
                    continue
                say = "signed out" if r.get("signed_in") is False else "signed in" if r.get("signed_in") else "sign-in not known"
                if r.get("signed_in") and r.get("ends_at"):
                    say += f" until {time.strftime('%Y-%m-%d %H:%M', time.localtime(r['ends_at']))}"
                say += f"; version {r.get('version') or '?'}" + (f", {r['newest']} is out" if r.get("behind") else "")
                for w in r.get("windows") or []:
                    say += f"; {w['window']}{' ' + w['model'] if w.get('model') else ''} {w['pct']}% used"
                print(f"{r['runner']:<14} {r['cli']:<12} {say}")
        elif a.cmd == "agents":
            for g in api.call("GET", "/api/agents")["agents"]:
                print(f"{g['name']:<14} {g['cli']}{' · ' + g['model'] if g['model'] else ''} on {g['runner'] or '-'}"
                      f"{'  (chief)' if g['chief'] else ''}\n{'':<14} {g['title']}\n{'':<14} works in {g['cwd'] or '-'}")
        elif a.cmd == "handoff":
            t = uuid.uuid4().hex[:8]
            thread = f"agent/{a.agent}/{t}"
            env = api._envelope(api.w, signing.make_message(api.w.name, a.agent, thread, a.text))
            j = api.call("POST", "/api/threads/handoff", {"agent": a.agent, "t": t, "title": a.title, "notes": a.notes,
                                                          "from": os.environ.get("NG_NEXT_SUTRADHAR_THREAD", ""), "message": env,
                                                          "ticket": a.ticket, "job": os.environ.get("NG_NEXT_SUTRADHAR_JOB", "")})
            print(f"handed to {a.agent} in a new thread: {j['page']} (job {j['job']})"
                  + (f", for {j['ticket']}" if j.get("ticket") else ""))
        elif a.cmd == "pass-on":
            api.call("POST", f"/api/jobs/{a.job}/pass-on", {"from_job": os.environ.get("NG_NEXT_SUTRADHAR_JOB", "")})
            print("his message is on its way to that run")
        elif a.cmd == "agent-new":
            split = lambda v: [x.strip() for x in v.split(",") if x.strip()]
            d = {"name": a.name, "title": a.title, "brief": a.brief, **{k: getattr(a, k) for k in ("cli", "model", "mode", "runner", "cwd") if getattr(a, k)}}
            if a.rules:
                d["rules"] = split(a.rules)
            if a.lanes:
                d["lanes"] = split(a.lanes)
            j = api.call("POST", "/api/agents/new", d)
            print(f"agent {j['name']} written: {j['file']}, key {j['key_id']}, runs on {j['runner']}")
        elif a.cmd == "draft":
            j = api.call("POST", "/api/drafts", {"platform": a.platform, "about": a.about, "ticket": a.ticket, "agent": a.agent})
            print(f"draft for {j['platform']} queued under {j['agent']}: {j['drafts']} drafts (job {j['draft']}), then "
                  f"{j['checks']} checks it (job {j['check']}). The draft and the check's verdict go on {a.ticket}, and "
                  "the ticket to the owner. Nothing is posted.")
        elif a.cmd == "platforms":
            got = api.call("GET", "/api/platforms")
            tool = lambda t, m: t + (f" {m}" if m else "")
            for g in got["platforms"]:
                print(f"{g['name']:<16} {tool(g['draft'], g['draft_model'])} drafts, {tool(g['check'], g['check_model'])} checks"
                      f"\n{'':<16} {g['title']}" + "".join(f"\n{'':<16} - {x}" for x in g["looks_for"]))
            for name, why in sorted(got["unreadable"].items()):
                print(f"{name:<16} cannot be used: {why}")
            if not got["platforms"] and not got["unreadable"]:
                print("no platform profiles yet (docs/PLATFORMS.md)")
        elif a.cmd == "subjects":
            got = api.call("GET", "/api/subjects")
            for g in got["subjects"]:
                show_subject(g)
            for name, why in sorted(got["unreadable"].items()):
                print(f"{name:<16} cannot be used: {why}")
            for name in got.get("unsaved") or []:
                print(f"{name:<16} not in use: written or changed outside the owner's page; used once he saves it there")
            if not got["subjects"] and not got["unreadable"] and not got.get("unsaved"):
                print("no cards yet: the owner writes them on the console's page Clients and projects (docs/SUBJECTS.md)")
        elif a.cmd == "subject":
            show_subject(api.call("GET", "/api/subjects?name=" + urllib.parse.quote(a.name))["subjects"][0], whole=True)
        elif a.cmd == "call":
            payload = {"instruction": a.instruction, "reply_thread": f"agent/{a.agent}", **({"cli": a.tool.lower()} if a.tool else {}),
                       **({"model": a.model.lower()} if a.model else {}), **({"effort": a.effort} if a.effort else {})}
            j = api.call("POST", "/api/jobs", {"agent": a.agent, "kind": "call", "ticket": a.ticket, "payload": payload,
                                               "job": os.environ.get("NG_NEXT_SUTRADHAR_JOB", "")})
            print(f"queued for {a.agent}{' with ' + a.tool.lower() if a.tool else ''}{' on ' + a.model.lower() if a.model else ''}: job {j['id']}")
        sys.stdout.flush()              # so a closed pipe shows here, not at exit
    except ApiError as e:
        print(f"refused: {e.detail}", file=sys.stderr)
        return 1
    except Offline as e:
        print(f"the console cannot be reached: {e}", file=sys.stderr)
        return 2
    except BrokenPipeError:             # the reader (`| head`) had enough; not an error
        try:
            sys.stdout = open(os.devnull, "w")
        except OSError:
            pass
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
