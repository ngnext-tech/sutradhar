# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Intake: what is done with the owner's message before any agent starts on it.

Two things went wrong most often with a conversation-first system: the last ask of a
run-on message was lost, and a short reply ("yes", "post all") was attached to the wrong
thing. Both are handled here by mechanism, so they do not depend on a model remembering.

1. A short reply is bound to a pending item by rule, with no model:
   - it names the item (`T-0123`, or its number in the list just shown): that one;
   - it says all, both or everything: every pending item of that thread;
   - exactly one item is pending: that one;
   - otherwise nothing is guessed: the owner is asked which, with the list.
   A pending item of a thread is a ticket that the thread's agent put in his hands.

2. A longer message that may hold several asks is split by one small model call, and the
   result is checked by rule before it is trusted: each ask must be the owner's own words,
   found in the message as written. Words that ended up in no ask are shown to him, not
   dropped. Two or more asks become one ticket each, listed back before any work starts.

Pure functions; no network, no database.
"""
from __future__ import annotations

import json
import re

REPLY = re.compile(
    r"^(yes|yep|yeah|ya|ok|okay|no|nope|go|go ahead|do it|do that|do this|approved?|post|send|skip|drop|done|all|both|"
    r"everything|proceed|fine|sure|agreed?|correct|right|haan|han|nahi|theek)\b", re.I)
ALL = re.compile(r"\b(all|both|everything|each|every one)\b", re.I)
TICKET = re.compile(r"\bT-\d{4,}\b", re.I)          # any length: T-12345 is not T-1234
JOINERS = re.compile(r"\b(and|also|then|plus|after that|another thing|one more|as well)\b|[;\n]|,\s", re.I)
FILLER = re.compile(r"\b(and|also|then|plus|please|pls|kindly|so|ok|okay|now|too|as well|after that|one more thing|"
                    r"another thing|hi|hey|hello|thanks|thank you|the|a|an|to|it|that|this)\b", re.I)


BARE_APPROVAL = re.compile(r"(?:(?:it'?s|it is|yes|ok|okay|ya|sure|fine)[,.!]?\s+)?(?:approved?|i approve(?: it)?)"
                           r"(?:\s+(?:it|that|this|now|please))?[.!]*", re.I)


def is_bare_approval(text: str) -> bool:
    """Only "approved" in a few words: an answer to a request for approval, which is given on its card."""
    plain = " ".join(text.split()).replace("\u2019", "'").replace("\u2018", "'")      # a phone's curly apostrophe
    return bool(BARE_APPROVAL.fullmatch(plain))


def card_text(links: list[str]) -> str:
    """The console's answer to a bare "approved" while requests wait: where to answer them."""
    cards = "; ".join(f"[request {n}]({u})" for n, u in enumerate(links, 1)) if len(links) > 1 else f"[the request]({links[0]})"
    return ("An approval is given on the request's card, so that it is recorded and signed in your name: "
            f"{cards}. Nothing was started from this message.")


# The console's answer to words that would have been taken as his answer, or met with a request's card, when they
# came from a session that may only converse (the console's owner_says): nothing was done with them, and where it is done.
ANSWER_ELSEWHERE = ("Nothing was answered by this message: an answer to what waits on you is given on its own page "
                    "or on the Waiting list of the console.")
APPROVAL_ELSEWHERE = "Nothing was approved by this message: a yes to a request is given on its card in the console."


def is_short_reply(text: str) -> bool:
    """A few words that only make sense against something already asked."""
    t = " ".join(text.split())
    if not t or len(t.split()) > 8:
        return False
    # A bare "?" is him asking what is happening, not an answer to anything.
    return bool(REPLY.match(t) or TICKET.search(t) or re.fullmatch(r"[\d\s,&and]+", t, re.I))


def resolve(text: str, pending: list[dict]) -> tuple[str, list[str]]:
    """What a short reply is bound to. ("bind", ids), ("which", []) when it cannot be
    told, or ("none", []) when nothing is pending."""
    if not pending:
        return "none", []
    ids = [p["id"] for p in pending]
    named = [t.upper() for t in TICKET.findall(text) if t.upper() in ids]
    if named:
        return "bind", list(dict.fromkeys(named))
    if TICKET.search(text):                        # names a ticket that is not pending here: do not guess
        return "which", []
    nums = [int(n) for n in re.findall(r"(?<![\w-])(\d{1,2})(?![\w-])", text)]
    if nums and len(text.split()) <= 4:
        if all(1 <= n <= len(ids) for n in nums):
            return "bind", list(dict.fromkeys(ids[n - 1] for n in nums))
        return "which", []                         # a number that is not in the list: do not guess
    if ALL.search(text):
        return "bind", ids
    if len(ids) == 1:
        return "bind", ids
    return "which", []


def which_text(pending: list[dict]) -> str:
    lines = [f"{i}. {p['id']}: {p.get('next_step') or p.get('title') or ''}".rstrip(": ") for i, p in enumerate(pending, 1)]
    return ("More than one thing is waiting on you here, so nothing was assumed. Which one is that for? "
            "Answer with its number, its ticket, or \"all\".\n\n" + "\n".join(lines))


def bound_text(words: str, items: list[dict]) -> str:
    what = "; ".join(f"{p['id']} ({p.get('title') or ''})".replace(" ()", "") for p in items)
    return f"Your reply \"{' '.join(words.split())}\" was recorded as your answer on: {what}."


def needs_split(text: str) -> bool:
    """Whether the message could hold more than one ask. Cheap; errs towards looking."""
    t = text.strip()
    return len(t.split()) >= 8 and (bool(JOINERS.search(t)) or len(t.split()) > 25 or t.count(".") + t.count("?") >= 2)


def split_prompt(text: str) -> str:
    return (
        "Below is one message from the owner of a small company to his assistant. It may hold one ask or several, "
        "joined with words like and, also, then. A rule or a fact he states in passing is not an ask.\n\n"
        "List every separate thing he wants done or answered. Answer with JSON only, no other text: a list of objects "
        "with these keys:\n"
        "- \"words\": his own words for that ask, copied exactly from the message, as one continuous piece\n"
        "- \"title\": one short plain line saying what he wants, no technical terms\n"
        "- \"done_means\": one plain line saying what would show it is done\n"
        "- \"lane\": one word: engineering, web, content, social, sales, finance, infra, personal or general\n\n"
        "If the whole message is one ask, the list has one object. Do not merge two asks. Do not drop the last one. "
        "Do not use any tool.\n\n--- message ---\n" + text.strip() + "\n--- end ---")


def _norm(s: str) -> str:
    return " ".join(s.lower().split())


def read_split(raw: str, text: str) -> tuple[list[dict], str]:
    """(the asks that are really his words, what was left over). An ask whose words are not
    found in the message as written is thrown out: the model made it up or paraphrased."""
    m = re.search(r"\[.*\]", raw or "", re.S)
    try:
        items = json.loads(m.group(0)) if m else []
    except ValueError:
        items = []
    msg, asks, spans = _norm(text), [], []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        words = " ".join(str(it.get("words", "")).split())
        at = msg.find(_norm(words)) if len(words.split()) >= 2 else -1
        if at < 0 or any(a < at + len(_norm(words)) and at < b for a, b in spans):      # not his words, or said twice
            continue
        spans.append((at, at + len(_norm(words))))
        asks.append({"words": words, "title": " ".join(str(it.get("title") or words).split())[:140],
                     "done_means": " ".join(str(it.get("done_means") or "").split())[:300],
                     "lane": re.sub(r"[^a-z-]", "", str(it.get("lane") or "general").lower()) or "general",
                     "at": at})
    asks.sort(key=lambda a: a.pop("at"))
    if not asks:                                   # nothing to trust: the message goes to the agent whole
        return [], ""
    rest, last = [], 0
    for a, b in sorted(spans):
        rest.append(msg[last:a]); last = b
    rest.append(msg[last:])
    leftover = " ".join(" ".join(FILLER.sub(" ", piece).split()).strip(" ,.;:-") for piece in rest)
    leftover = " ".join(leftover.split())
    return asks, leftover if len(re.sub(r"[^a-z0-9]", "", leftover)) >= 10 else ""


def listing(asks: list[dict], ids: list[str], leftover: str) -> str:
    """An ask that starts in a folder other than the agent's own says which (`folder` on the ask)."""
    out = [f"I read {len(asks)} separate asks in your message. Each has its own ticket and is being worked on:\n"]
    out += [f"{i}. {t}: {a['title']}\n   your words: \"{a['words']}\""
            + (f"\n   starts in: `{a['folder']}`" if a.get("folder") else "") for i, (a, t) in enumerate(zip(asks, ids), 1)]
    if leftover:
        out.append(f"\nNot placed in any ticket (tell me if this was an ask too): \"{leftover}\"")
    out.append("\nIf I split it wrongly, say so and name the number."
               + (" If a folder is wrong, send the ticket number and the right folder." if any(a.get("folder") for a in asks) else ""))
    return "\n".join(out)


# ---------------------------------------------------------------- what to search for

EXACT = [
    re.compile(r'"([^"\n]{4,120})"'),                                   # a quoted phrase
    re.compile(r"`([^`\n]{3,120})`"),                                   # something in code marks
    re.compile(r"\bT-\d{4}\b"),                                         # a ticket
    re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"),                         # an address
    re.compile(r"(?:[A-Za-z]:\\|~/|/)[\w.@%+-]+(?:[\\/][\w.@%+-]+)+"),  # a path
    re.compile(r"\b[\w-]+\.(?:py|sh|ps1|md|json|ya?ml|toml|conf|service|timer|sql|js|ts|html|css|log|txt)\b"),   # a file name
    re.compile(r"\b[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)+\.[a-z]{2,}\b"),  # a host name
    re.compile(r"\b[A-Za-z]+[-_][A-Za-z0-9_-]*[A-Za-z0-9]\b"),          # a name with a dash or underscore in it
    re.compile(r"\b(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{4,}\b"),   # letters and digits together
]
PLAIN = re.compile(r"[A-Za-z][A-Za-z0-9']{3,}")
COMMON = set("""about after again alert also another answer anything asked because been before being below between both
check could does doing done each every first from getting give going have here into just know like look made make
many more most much must need needs next only other over please problem same send should show some still such
take tell than that their them then there these they thing this those through time today under until very want
were what when where which while will with would your yours message comes sshes which process session script
laptop server getting started update change issue working work""".split())


def exact_things(text: str) -> list[str]:
    """The exact things a message names, each worth a search of its own: quoted text,
    ticket numbers, addresses, paths, file names, host names, names with a dash in them.
    In the order they occur, each once. No model is used."""
    found: list[tuple[int, str]] = []
    taken: list[tuple[int, int]] = []
    for rx in EXACT:
        for m in rx.finditer(text or ""):
            a, b = m.span()
            if any(a < y and x < b for x, y in taken):
                continue
            taken.append((a, b))
            found.append((a, m.group(1) if m.groups() else m.group(0)))
    out: list[str] = []
    for _, t in sorted(found):
        t = " ".join(t.split()).strip(".,;:")
        if len(t) >= 3 and t.lower() not in (x.lower() for x in out):
            out.append(f'"{t}"' if " " in t else t)
    return out


def search_terms(text: str) -> list[str]:
    """What to search for when a question is about to go to the owner: the exact things
    it names, then its less common words."""
    out = exact_things(text)
    seen = {w.lower() for w in out}
    for w in PLAIN.findall(text or ""):
        if w.lower() not in COMMON and w.lower() not in seen and not any(w.lower() in s for s in seen):
            seen.add(w.lower())
            out.append(w)
    return out[:10]


# ---------------------------------------------------------------- the folder a task starts in
#
# Work starts in the folder of its subject, not always in the agent's one folder. The order:
# a folder the owner names; the folder recorded on the ticket; else the folders in which past
# sessions on the same words ran, found by search, of which a small model may pick one or
# none. The model cannot name a folder of its own: only a number from the list is read.

QUOTED_PATH = re.compile(r'["`]((?:[A-Za-z]:[\\/]|~/|/)[^"`\n]{1,200})["`]')
BARE_PATH = re.compile(r"(?:(?<![A-Za-z])[A-Za-z]:[\\/]|(?<![\w/.:~])~/|(?<![\w/.:~])/)[\w.@%+-]+(?:[\\/][\w.@%+-]+)*")


def named_folders(text: str) -> list[str]:
    """The paths a message names, as written, in the order they occur. A path with a space
    in it is read only inside quotes or code marks."""
    found: list[tuple[int, str]] = []
    taken: list[tuple[int, int]] = []
    for rx in (QUOTED_PATH, BARE_PATH):
        for m in rx.finditer(text or ""):
            a, b = m.span()
            if any(a < y and x < b for x, y in taken):
                continue
            taken.append((a, b))
            found.append((a, (m.group(1) if m.groups() else m.group(0)).strip().rstrip(".,;:")))
    out: list[str] = []
    for _, p in sorted(found):
        if len(p) >= 3 and p not in out:
            out.append(p)
    return out


def folder_candidates(hits: list[dict], to_here, home: str = "", limit: int = 5) -> list[dict]:
    """The folders on this machine in which past sessions on the subject ran. `hits` are
    search hits of session history (each with folder, session, at, title, tool); `to_here`
    gives the folder on this machine for a folder as recorded, or "" when there is none.
    The agent's own folder is left out: it is where work starts when nothing else is found.
    Most sessions first, then the most recent."""
    same = lambda p: p.replace("/", "\\").rstrip("\\").lower()
    seen: dict[str, dict] = {}
    for h in hits:
        f = to_here(str(h.get("folder") or "").strip())
        if not f or (home and same(f) == same(home)):
            continue
        c = seen.setdefault(same(f), {"folder": f, "ids": set(), "last": "", "titles": [], "tools": set()})
        c["ids"].add(h.get("session") or h.get("ref") or len(c["ids"]))
        c["last"] = max(c["last"], str(h.get("at") or ""))
        if h.get("tool"):
            c["tools"].add(str(h["tool"]))
        title = " ".join(str(h.get("title") or "").split())[:90]
        if title and title not in c["titles"] and len(c["titles"]) < 2:
            c["titles"].append(title)
    ranked = sorted(seen.values(), key=lambda c: (len(c["ids"]), c["last"]), reverse=True)[:limit]
    return [{"folder": c["folder"], "sessions": len(c["ids"]), "last": c["last"], "titles": c["titles"],
             "tools": sorted(c["tools"])} for c in ranked]


def folder_prompt(ask: str, cands: list[dict]) -> str:
    lines = [f"{i}. {c['folder']} ({c['sessions']} past session(s) matched, the last on {c['last'][:10] or 'an unknown day'}"
             + (": " + "; ".join(c["titles"]) if c["titles"] else "") + ")" for i, c in enumerate(cands, 1)]
    return (
        "Below is one thing the owner of a small company asked his assistant to do, and a numbered list of folders on "
        "this machine in which past work sessions that used the same words took place.\n\n"
        "Decide in which of these folders this work belongs: the folder of the project the ask is about. A session "
        "that only mentioned the words is not the project. Answer with JSON only, no other text: "
        "{\"folder\": N, \"why\": \"one short plain line\"} where N is the number of one folder in the list, or 0 when "
        "none of them is clearly the project this ask is about (a general question, a lookup, or work on something "
        "else). 0 is a good answer; do not guess. Do not use any tool.\n\n"
        "--- the ask ---\n" + ask.strip() + "\n--- folders ---\n" + "\n".join(lines) + "\n--- end ---")


def read_folder_choice(raw: str, cands: list[dict]) -> tuple[str, str]:
    """(the folder picked, why), or ("", "") for none. Only a number of the list counts."""
    m = re.search(r"\{.*\}", raw or "", re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
        n = int(d.get("folder") or 0) if isinstance(d, dict) else 0
    except (ValueError, TypeError):
        return "", ""
    if not 1 <= n <= len(cands):
        return "", ""
    return cands[n - 1]["folder"], " ".join(str(d.get("why") or "").split())[:200]
