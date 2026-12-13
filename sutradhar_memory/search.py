# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""One search over the ledger, Sutradhar's own files and all session history.

How a query is read:
- text in double quotes is an exact phrase;
- a word with anything but letters and digits in it (an address, a path, a file name, an
  id) is also matched as an exact run, without needing quotes;
- a plain word of four letters or more also matches words that begin with it.
Every part must match. If nothing does, the search is run again asking for any part, and
the result says so.

What comes back is in a fixed order: what Sutradhar itself runs and knows first (tickets,
notes, messages, its own files), then session history. Machine-made digest sessions are
left out unless asked for. Anything that looks like a secret is masked.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re

WORD = re.compile(r"[^\W_]+", re.UNICODE)
PART = re.compile(r'"([^"]+)"|(\S+)')
ROLE_WEIGHT = {"user": 1.6, "agent": 1.2, "brief": 1.0, "tool": 0.6, "summary": 0.5, "note": 0.4}
STOP = {"the", "and", "for", "with", "from", "that", "this", "what", "when", "where", "which", "why", "how", "was", "were",
        "are", "is", "did", "does", "do", "to", "of", "in", "on", "at", "it", "a", "an", "my", "me", "we", "our", "i",
        "by", "or", "be", "has", "have", "had", "not", "but", "as", "you", "your", "about", "into", "now", "then"}

MASKS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"\b(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,})"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{6,}"),
    # A value after a word like password or token, as it was read until 0.9.90. Kept as the measure of what the
    # reading below must still hide (`tests/test_console.py` runs both over one table and over made-up lines).
    re.compile(r"(?i)\b(pass(?:word|wd)?|secret|token|api[_-]?key|authorization|bearer|client[_-]?secret|private[_-]?key)(\"?\s*[:=]\s*\"?|\s+)([^\s\"',;]{8,})"),
]
NAMED = r"pass(?:word|wd)?|secret|token|api[_-]?key|authorization|bearer|client[_-]?secret|private[_-]?key"
NAME_END = re.compile(r"(?i)(?<![A-Za-z0-9])(?:%s)[\"']?[:=]?[\"']?$" % NAMED)       # a run of characters that ends in such a word
NAME_IN = re.compile(r"(?i)(?<![A-Za-z0-9])(?:%s)[\"']?[:=][\"']?" % NAMED)          # the word and its value in one run
VALUE = re.compile(r"[^\"',;]{8,}")
OPENS = re.compile(r"[\"':=]*")


def mask_named(text: str) -> str:
    """A value that stands after a name ending in a word like password or token (`access_token`, `DB_PASSWORD`,
    `Authorization:`), masked. The text is read run by run (what stands between spaces): a run that ends in such a
    word makes the next run a value, whatever that run looks like, and a value that itself ends in such a word makes
    the run after it one too; `name=value` in one run is read the same. So nothing depends on which of two words is
    taken for the name: `api_token` above `password VALUE` hides both what follows `api_token` and what follows
    `password`. (0.9.90. One expression did this until then, for the word by itself only; four changes to it, each
    made for the one case a review had named, each showed a value the expression before had hidden.)"""
    out, last, armed = [], 0, False
    for m in re.finditer(r"\S+", text):
        run, at = m.group(0), m.start()
        inner, v = NAME_IN.search(run), None
        if armed:
            lead = OPENS.match(run).end()
            if lead == len(run):
                continue                                  # a colon or an equals sign by itself: the value is still to come
            v = VALUE.match(run, lead)
        elif inner:
            v = VALUE.match(run, OPENS.match(run, inner.end()).end())
        if v:
            out.append(text[last:at + v.start()] + "[masked]")
            last = at + v.end()
        armed = bool(NAME_END.search(run))
    return "".join(out) + text[last:]


def mask(text: str) -> str:
    """The text with anything that looks like a secret value replaced."""
    if not text:
        return text
    text = MASKS[0].sub("[private key masked]", text)
    text = MASKS[1].sub("[secret masked]", text)
    text = MASKS[2].sub("[token masked]", text)
    return mask_named(text)


def words(s: str) -> list[str]:
    return [w.lower() for w in WORD.findall(s)]


def read_query(q: str) -> list[dict]:
    """The parts of a query: each a run of words that must be found together."""
    parts = []
    for quoted, bare in PART.findall(q or ""):
        ws = words(quoted or bare)
        if not ws:
            continue
        exact = bool(quoted) or len(ws) > 1
        if not exact and (ws[0] in STOP or len(ws[0]) < 2):
            continue
        parts.append({"words": ws, "exact": exact, "shown": quoted or bare})
    return parts[:12]


def tsquery(parts: list[dict], every: bool = True) -> str:
    out = []
    for p in parts:
        if p["exact"]:
            out.append("(" + " <-> ".join(p["words"]) + ")")
        else:
            w = p["words"][0]
            out.append(w + ":*" if len(w) >= 4 and not w.isdigit() else w)
    return (" & " if every else " | ").join(out)


def excerpt(texts: list[str], parts: list[dict], width: int = 300) -> str:
    """The line where the query is found, with a little around it."""
    probes = sorted({w for p in parts for w in p["words"]}, key=len, reverse=True)
    for p in parts:                                   # an exact run first, as it was written
        if p["exact"]:
            rx = re.compile(r"[\W_]+".join(re.escape(w) for w in p["words"]), re.I)
            for t in texts:
                m = rx.search(t or "")
                if m:
                    return _around(t, m.start(), m.end(), width)
    for w in probes:
        for t in texts:
            i = (t or "").lower().find(w)
            if i >= 0:
                return _around(t, i, i + len(w), width)
    return _around(next((t for t in texts if t), ""), 0, 0, width)


def _around(t: str, a: int, b: int, width: int) -> str:
    lo, hi = max(0, a - width // 2), min(len(t), b + width // 2)
    s = " ".join(t[lo:hi].split())
    return ("… " if lo else "") + s + (" …" if hi < len(t) else "")


def when(at) -> str:
    return at.astimezone().strftime("%Y-%m-%d %H:%M") if isinstance(at, dt.datetime) else (str(at)[:16] if at else "")


def _recent(at, now) -> float:
    if not isinstance(at, dt.datetime):
        return 1.0
    return 1.0 + 0.35 * math.exp(-max(0.0, (now - at).total_seconds() / 86400) / 90)


def chats(c, parts, tq, limit, since=None, until=None, tool="", folder="", session="", who="", digests=False) -> list[dict]:
    cond, args = ["m.tsv @@ to_tsquery('simple', %s)"], [tq]
    if since:
        cond.append("m.at >= %s"); args.append(since)
    if until:
        cond.append("m.at < %s"); args.append(until)
    if who:
        cond.append("m.role = any(%s)"); args.append({"owner": ["user"], "agent": ["agent", "brief"], "tool": ["tool"]}.get(who, [who]))
    rows = c.execute(
        "with hit as (select m.key, m.at, m.role, m.said, m.command, m.output, m.origin, "
        " ts_rank_cd('{0.1, 0.3, 0.6, 1.0}', m.tsv, to_tsquery('simple', %s)) as r "
        " from mem_messages m where " + " and ".join(cond) + " limit 4000) "
        "select h.*, s.id as session, s.tool, s.kind, s.folder, s.title from hit h "
        "join lateral (select s.* from mem_in i join mem_sessions s on s.id = i.session where i.key = h.key "
        "  order by (s.kind = 'main') desc, s.messages desc limit 1) s on true "
        "order by h.r desc limit 1200", [tq, *args]).fetchall()
    now, out, per, same = dt.datetime.now(dt.timezone.utc), [], {}, set()
    for r in rows:
        if r["kind"] == "digest" and not digests:
            continue
        if tool and r["tool"] != tool:
            continue
        if folder and folder.lower() not in (r["folder"] or "").lower():
            continue
        if session and not r["session"].startswith(session):
            continue
        r["score"] = float(r["r"]) * ROLE_WEIGHT.get(r["role"], 1.0) * _recent(r["at"], now) * (0.8 if r["kind"] == "subagent" else 1.0)
        out.append(r)
    out.sort(key=lambda r: r["score"], reverse=True)
    best = []
    for r in out:
        line = excerpt([r["said"], r["command"], r["output"]], parts)
        sig = " ".join(line.lower().split())[:160]
        if sig in same or per.get(r["session"], 0) >= 2:
            continue
        same.add(sig)
        per[r["session"]] = per.get(r["session"], 0) + 1
        best.append({"kind": "chat", "ref": "c:" + r["key"], "at": when(r["at"]), "who": r["role"], "tool": r["tool"],
                     "session": r["session"], "folder": r["folder"], "title": r["title"], "line": mask(line),
                     "note": "from the corpus, not an original transcript" if r["origin"] == "corpus"
                             else "the prompt only; the thread itself is lost" if r["origin"] == "prompt" else ""})
        if len(best) >= limit:
            break
    return best


def event_words(p) -> str:
    """What an event of a ticket says, as a person reads it: its words when it has words; for an event that only
    made or changed the ticket, each field with what it holds (until 0.9.90 the stored record itself was shown,
    braces and quotes and all)."""
    if not isinstance(p, dict):
        return str(p)
    said = str(p.get("text") or p.get("note") or "").strip()
    held = p.get("fields") if isinstance(p.get("fields"), dict) else p.get("set") if isinstance(p.get("set"), dict) else None
    if held:
        # the field's name as it is stored: the masking of what looks like a credential reads names such as api_key
        lines = [f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}"
                 for k, v in held.items() if v not in ("", [], {}, None)]
        return "\n".join(([said] if said else []) + lines)
    return said or json.dumps(p, ensure_ascii=False)


def ledger(c, parts, tq, limit) -> list[dict]:
    q = "to_tsquery('simple', %s)"
    out = []
    for t in c.execute(
            "select id, status, title, fields::text as body from tickets "
            f"where to_tsvector('simple', mem_words(id || ' ' || title || ' ' || fields::text)) @@ {q} order by id desc limit %s", (tq, limit)):
        out.append({"kind": "ticket", "ref": t["id"], "at": "", "who": t["status"], "title": t["title"],
                    "line": mask(excerpt([t["title"], t["body"]], parts))})
    for e in c.execute(
            "select ticket_id, writer, at, payload from events "
            f"where kind <> 'ticket.imported' and to_tsvector('simple', mem_words(left(payload::text, 200000))) @@ {q} order by at desc limit %s", (tq, limit)):
        out.append({"kind": "note", "ref": e["ticket_id"], "at": when(e["at"]), "who": e["writer"], "title": "",
                    "line": mask(excerpt([event_words(e["payload"])], parts))})
    for m in c.execute(
            "select thread, sender, at, body from messages "
            f"where to_tsvector('simple', mem_words(left(body, 200000))) @@ {q} order by at desc limit %s", (tq, limit)):
        out.append({"kind": "talk", "ref": m["thread"], "at": when(m["at"]), "who": m["sender"], "title": "",
                    "line": mask(excerpt([m["body"]], parts))})
    return out


def docs(c, parts, tq, limit) -> list[dict]:
    rows = c.execute("select path, part, changed, body, ts_rank_cd(tsv, to_tsquery('simple', %s)) as r from mem_docs "
                     "where tsv @@ to_tsquery('simple', %s) order by r desc limit %s", (tq, tq, limit * 4)).fetchall()
    out, per = [], {}
    for r in rows:
        if per.get(r["path"], 0) >= 2:
            continue
        per[r["path"]] = per.get(r["path"], 0) + 1
        out.append({"kind": "file", "ref": r["path"], "at": when(r["changed"]), "who": "", "title": r["path"].rsplit("/", 1)[-1],
                    "line": mask(excerpt([r["body"]], parts))})
        if len(out) >= limit:
            break
    return out


def search(c, q: str, where: str = "all", limit: int = 8, **filters) -> dict:
    """Run one search. `where` is all, ledger, files or chats."""
    parts = read_query(q)
    if not parts:
        return {"q": q, "parts": [], "loose": False, "own": [], "chats": [], "said": "Nothing to search for: give a word, a name or a phrase in quotes."}
    res = {"q": q, "parts": [p["shown"] for p in parts], "loose": False, "own": [], "chats": []}
    for every in (True, False):
        tq = tsquery(parts, every)
        if where in ("all", "ledger"):
            res["own"] += ledger(c, parts, tq, max(3, limit // 2))
        if where in ("all", "files"):
            res["own"] += docs(c, parts, tq, max(3, limit // 2))
        if where in ("all", "chats"):
            res["chats"] = chats(c, parts, tq, limit, **filters)
        if res["own"] or res["chats"] or len(parts) == 1:
            res["loose"] = not every
            break
    return res


def open_chat(c, key: str, around: int = 6, session: str = "") -> dict:
    """The messages around one message, in a session that holds it."""
    s = c.execute("select s.* from mem_in i join mem_sessions s on s.id = i.session where i.key = %s "
                  + ("and s.id = %s " if session else "") + "order by (s.kind = 'main') desc, s.messages desc limit 1",
                  (key, session) if session else (key,)).fetchone()
    if not s:
        return {}
    rows = c.execute(
        "with o as (select i.key, row_number() over (order by m.at nulls last, i.seq) as n from mem_in i "
        " join mem_messages m on m.key = i.key where i.session = %s) "
        "select m.key, m.at, m.role, m.said, m.command, m.output, m.origin, o.n from o join mem_messages m on m.key = o.key "
        "where o.n between (select n from o where key = %s) - %s and (select n from o where key = %s) + %s order by o.n",
        (s["id"], key, around, key, around)).fetchall()
    return {"session": s["id"], "tool": s["tool"], "kind": s["kind"], "folder": s["folder"], "title": s["title"],
            "messages": [{"key": r["key"], "at": when(r["at"]), "who": r["role"], "hit": r["key"] == key,
                          "said": mask(r["said"]), "command": mask(r["command"]), "output": mask(r["output"]),
                          "note": "from the corpus, not an original transcript" if r["origin"] == "corpus" else ""} for r in rows]}


def as_text(res: dict) -> str:
    """A search result as an agent or a person reads it in a terminal."""
    if res.get("said"):
        return res["said"]
    out = [f"Searched: {', '.join(res['parts'])}" + ("  (no place holds every part; these hold some)" if res["loose"] else "")]
    if res["own"]:
        out.append("\nSutradhar itself:")
        for h in res["own"]:
            head = {"ticket": f"ticket {h['ref']} [{h['who']}] {h['title']}", "note": f"note on {h['ref']} by {h['who']} {h['at']}",
                    "talk": f"message in {h['ref']} by {h['who']} {h['at']}", "file": f"file {h['ref']} (changed {h['at']})"}[h["kind"]]
            out.append(f"- {head}\n    {h['line']}")
    if res["chats"]:
        out.append("\nSession history:")
        for h in res["chats"]:
            out.append(f"- {h['at'] or 'no time'} {h['tool']} {h['who']}, session {h['session'][:13]} in {h['folder'] or '?'}"
                       + (f" ({h['note']})" if h["note"] else "") + f"\n    {h['line']}\n    open: sut search --open {h['ref']}")
    if not res["own"] and not res["chats"]:
        out.append("Nothing found. Say so, with these words, then check the live system or ask.")
    return "\n".join(out)
