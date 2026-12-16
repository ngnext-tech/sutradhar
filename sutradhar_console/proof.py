# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What stands behind "done", and what is read by a fresh reader before it reaches the owner.

A ticket could be closed with any sentence as its evidence. Now, when an agent closes a
ticket, each new piece of evidence is looked at by rule, with no model:

  - a web address is fetched and must answer;
  - a path that exists on this machine is confirmed (one that does not may be on another machine);
  - a commit named beside a repository path must exist in it;
  - a ticket id must exist.

A piece that fails its check refuses the closing: a wrong claim is caught at the door.
A piece that cannot be checked by rule (a log read on another machine, a sentence) is
accepted and marked as taken on the closer's word, and a reviewer with a fresh context is
asked to check that closing by its own means, and to reopen the ticket if it does not hold.

The same fresh reviewer reads anything outbound (a post, a mail, a reply) when an agent
puts it in the owner's hands, so that what reaches him has been read once by someone who
did not write it.

The owner's own closing is never checked: his word closes a ticket.
"""
from __future__ import annotations

import re
import socket
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

from sutradhar_agent import about

from . import results

URL = re.compile(r"https?://[^\s\"'<>)\]]+")
SHA = re.compile(r"\b[0-9a-f]{7,40}\b")
PATH = re.compile(r"(?<![\w:/.-])(~?/(?:home|srv|var|etc|opt|tmp|usr)/[^\s\"'`,;:)\]]+|~/[^\s\"'`,;:)\]]+)")
TICKET = re.compile(r"\bT-\d{4}\b")
OUTBOUND = re.compile(r"\b(post(ed|ing)?|send|sent|sending|publish(ed|ing)?|repl(y|ies|ied)|e-?mail(ed|s)?|tweet|comment|"
                      r"outreach|newsletter|press release|dm|message to)\b", re.I)
def reviewer() -> str:
    """The agent that reads what is about to go out to other people: the setting `reviewer_agent`."""
    from sutradhar_agent import settings
    return str(settings.get("reviewer_agent"))
MARK = "Review by a fresh reader"


def _ipv4_first() -> None:
    if getattr(socket, "_sut_v4", False):
        return
    real = socket.getaddrinfo
    socket.getaddrinfo = lambda *a, **k: sorted(real(*a, **k), key=lambda r: r[0] != socket.AF_INET)
    socket._sut_v4 = True


def url_answers(url: str, timeout: float = 8.0) -> tuple[bool, str]:
    _ipv4_first()
    req = urllib.request.Request(url.rstrip(".,"), headers={"User-Agent": about.user_agent()})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return True, f"answered {r.status}"
    except urllib.error.HTTPError as e:
        if e.code == 405:               # there, and wants another method (a form that takes a POST): it answers
            return True, "answers, takes another method (405 to a GET)"
        return (e.code in (401, 403), f"answered {e.code}")        # behind a sign-in still exists
    except Exception as e:                                         # no route, no name, a timeout
        return False, f"did not answer ({type(e).__name__})"


def commit_exists(repo: Path, sha: str) -> bool:
    try:
        return subprocess.run(["git", "-C", str(repo), "cat-file", "-e", f"{sha}^{{commit}}"],
                              capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def check_entry(text: str, ticket_exists, fetch=url_answers) -> list[tuple[str, str, str]]:
    """The checkable claims in one piece of evidence: [(what, "ok" | "failed", detail)].
    An empty list means nothing in it can be checked by rule."""
    out = []
    for u in dict.fromkeys(URL.findall(text)):
        ok, why = fetch(u)
        out.append((u, "ok" if ok else "failed", why))
    rest = URL.sub(" ", text)
    # A path is read whole, spaces in a folder's name included (1.0.7): cut at the space, "/home/x/My Work/a.pdf"
    # was "confirmed" because a folder "/home/x/My" was there.
    for raw in dict.fromkeys(filter(None, (results.path_at(rest, m.start()) for m in PATH.finditer(rest)))):
        p = Path(raw).expanduser()
        if p.exists():
            out.append((raw, "ok", "is there"))
            if p.is_dir() and (p / ".git").exists():
                for sha in dict.fromkeys(SHA.findall(rest)):
                    if not sha.isdigit():
                        out.append((f"commit {sha}", "ok" if commit_exists(p, sha) else "failed",
                                    "is in that repository" if commit_exists(p, sha) else "is not in that repository"))
        # A path that is not here may be on another machine: that cannot be told by rule, so
        # it is neither confirmed nor failed. The fresh reader looks.
    for t in dict.fromkeys(TICKET.findall(rest)):
        if not ticket_exists(t):
            out.append((t, "failed", "no such ticket"))
    return out


def judge(new_evidence: list[str], ticket_exists, fetch=url_answers) -> dict:
    """What the new evidence of a closing amounts to."""
    confirmed, failed, unchecked = [], [], []
    for e in new_evidence:
        got = check_entry(str(e), ticket_exists, fetch)
        confirmed += [f"{w}: {d}" for w, s, d in got if s == "ok"]
        failed += [f"{w}: {d}" for w, s, d in got if s == "failed"]
        if not got:
            unchecked.append(" ".join(str(e).split())[:160])
    return {"confirmed": confirmed, "failed": failed, "unchecked": unchecked}


def closing_note(j: dict) -> str:
    parts = []
    if j["confirmed"]:
        parts.append(f"confirmed by a check made now: {'; '.join(j['confirmed'])}")
    if j["unchecked"]:
        parts.append(f"taken on the closer's word, could not be checked by rule: {'; '.join(j['unchecked'])}")
    said = ". ".join(parts[:2])              # only its first letter: a path is said as it is written
    return "Checked at closing. " + said[:1].upper() + said[1:] + "." if parts else ""


def refusal(j: dict) -> str:
    return ("not closed: this evidence does not hold when checked now: " + "; ".join(j["failed"])
            + ". Correct the evidence or the work, then close again.")


def is_outbound(*texts: str) -> bool:
    return bool(OUTBOUND.search(" ".join(t for t in texts if t)))


REVIEW_CLOSING = (
    "You are asked as a fresh reader: you did not do this work and have none of its context. Ticket {tid} was closed as "
    "done by {who}, on evidence that could not be checked by rule: {what}. Check it by your own means, read-only: read the "
    "log, open the page, look at the file, whatever the claim rests on. Then add one note to the ticket that starts with "
    "\"" + MARK + ":\" and says either that the closing holds, with what you saw, or that it does not, with what you saw. "
    "A closing that states facts about the present with no source and no check made now does not hold: say which fact. "
    "If it does not hold, reopen the ticket: `sut set {tid} status=open --note \"...\"`. Do not redo the work. Do not ask "
    "the owner anything. Keep your final answer to two lines.")
REVIEW_OUTBOUND = (
    "You are asked as a fresh reader: you did not write this and have none of its context. {who} has put ticket {tid} in "
    "the owner's hands, and it carries something that would go out to other people if he says yes. Read the ticket and "
    "the draft it points to. Load the rules of the area with `sut rules` (posting, mail, sales or content, whichever "
    "fits). Check: the facts against where they came from; the right recipient, mailbox and company; that it is in his "
    "voice where it speaks as him; that nothing private, no secret and no name on his keep-out list is in it; and that "
    "the ticket tells him in plain words what his yes and his no will do. Then add one note to the ticket that starts "
    "with \"" + MARK + ":\" and says pass, or lists each thing to fix with where it is. Do not rewrite the draft. Do not "
    "change the ticket's status: he sees your note beside the ask. Keep your final answer to two lines.")
