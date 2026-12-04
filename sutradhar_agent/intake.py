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
TICKET = re.compile(r"\bT-\d{4}\b", re.I)
JOINERS = re.compile(r"\b(and|also|then|plus|after that|another thing|one more|as well)\b|[;\n]|,\s", re.I)
FILLER = re.compile(r"\b(and|also|then|plus|please|pls|kindly|so|ok|okay|now|too|as well|after that|one more thing|"
                    r"another thing|hi|hey|hello|thanks|thank you|the|a|an|to|it|that|this)\b", re.I)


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
    out = [f"I read {len(asks)} separate asks in your message. Each has its own ticket and is being worked on:\n"]
    out += [f"{i}. {t}: {a['title']}\n   your words: \"{a['words']}\"" for i, (a, t) in enumerate(zip(asks, ids), 1)]
    if leftover:
        out.append(f"\nNot placed in any ticket (tell me if this was an ask too): \"{leftover}\"")
    out.append("\nIf I split it wrongly, say so and name the number.")
    return "\n".join(out)
