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
    re.compile(r"(?i)\b(pass(?:word|wd)?|secret|token|api[_-]?key|authorization|bearer|client[_-]?secret|private[_-]?key)(\"?\s*[:=]\s*\"?|\s+)([^\s\"',;]{8,})"),
]


# A credential under a longer name. The fourth pattern above wants its word to stand by itself ("token", "password"),
# so a value after access_token, GITHUB_TOKEN, db.password or clientSecret was shown (every release until 0.9.96).
# These are read after the patterns above, on the text those left: whatever they hide stays hidden, and these only hide
# more. The word must end the name or be followed by a separator, so max_tokens and tokenizer are not names of a secret.
WORDS = r"(?:pass(?:word|wd)?|secret|token|api[_-]?key|private[_-]?key|credentials?)"
VALUE = r"[^\s\"',;]{8,}"
MORE = [
    # written with separators, a value after : or =  (access_token=..., "db.password": "...", X-Api-Key: ...)
    re.compile(r"(?i)(?<![A-Za-z0-9_.-])((?:[A-Za-z0-9]+[_.-])*" + WORDS + r"(?![A-Za-z])(?:[_-]?[A-Za-z0-9_-]{0,40})?)"
               r"([\"']?\s*[:=]\s*[\"']?)(" + VALUE + ")"),
    # written in one word with capitals, a value after : or =  (accessToken: ..., clientSecret=...)
    re.compile(r"(?<![A-Za-z0-9_.-])([A-Za-z0-9_.-]*[a-z0-9](?:Password|Passwd|Secret|Token|ApiKey|PrivateKey|Credentials?)"
               r"(?![a-z])[A-Za-z0-9_-]{0,40})([\"']?\s*[:=]\s*[\"']?)(" + VALUE + ")"),
    # a name with a separator in it, then a space, then a value that has both a letter and a digit
    # (GITHUB_TOKEN abcd1234efgh5678); a plain word after such a name is prose and is left
    re.compile(r"(?i)(?<![A-Za-z0-9_.-])((?:[A-Za-z0-9]+[_.-])+" + WORDS + r"(?![A-Za-z])(?:[_-][A-Za-z0-9_-]{0,40})?)"
               r"([ \t]+)((?=[^\s\"',;]*[0-9])(?=[^\s\"',;]*[A-Za-z])" + VALUE + ")"),
]


def mask_as_released(text: str) -> str:
    """The masking of every release until 0.9.95, unchanged: the first reading of `mask`, and what a test holds the
    present masking against."""
    if not text:
        return text
    text = MASKS[0].sub("[private key masked]", text)
    text = MASKS[1].sub("[secret masked]", text)
    text = MASKS[2].sub("[token masked]", text)
    return MASKS[3].sub(lambda m: m.group(1) + m.group(2) + "[masked]", text)


def mask(text: str) -> str:
    """The text with anything that looks like a secret value replaced: first as every release has masked it, then a
    value after a longer name, read on what the first reading left (so nothing it hid can come back into view)."""
    text = mask_as_released(text)
    if not text:
        return text
    for more in MORE:
        text = more.sub(lambda m: m.group(1) + m.group(2) + "[masked]", text)
    return text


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


def shown(texts: list, parts: list[dict]) -> str:
    """The line shown for a hit. Each text is masked whole before the line is cut from it, so a cut that falls between
    a name and its value cannot leave the value in view with nothing before it to say what it is (0.9.96); and the
    line is masked once more as it stands, as every release has done."""
    return mask(excerpt([mask(t or "") for t in texts], parts))


BESIDE = 12         # pieces read on each side of a hit in a file, to see a secret that an edge cuts
CUT_AT = 3600       # load.PIECE * 2: the length of a piece that was cut inside a long paragraph
KEY_OPENS = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
KEY_CLOSES = re.compile(r"-----END [A-Z ]*PRIVATE KEY-----")


def _joins(pieces: list[str], near: int) -> list[list[str]]:
    """The ways these pieces of one file may have stood together. A piece of any other length than CUT_AT ended with
    its paragraph, and a blank line followed it. A piece of exactly CUT_AT was either cut inside a paragraph (the next
    piece goes on from it) or was a paragraph of just that length: the store does not say which, so both are tried,
    for the four such edges nearest the piece at `near`; further ones are taken as cuts. Each way is a list of what
    stands after each piece ("" or a blank line)."""
    edges = [n for n in range(len(pieces) - 1) if len(pieces[n]) == CUT_AT]
    tried = sorted(edges, key=lambda n: abs(n + 0.5 - near))[:4]
    ways = []
    for bits in range(1 << len(tried)):
        after = ["" if n in edges else "\n\n" for n in range(len(pieces))]
        for i, n in enumerate(tried):
            if bits >> i & 1:
                after[n] = "\n\n"
        ways.append(after)
    return ways


def piece_masked(before: list[str], text: str, after: list[str]) -> str:
    """One piece of a file, with what of it belongs to a secret that begins in the pieces before it or ends in the
    pieces after it taken out. A file is kept in pieces, each read by itself: a key or a long value cut by the edge of
    a piece was shown, from the edge on, with nothing in that piece to say what it was (0.9.96).
    - A value after a name: read with the pieces put together in each way they may have stood (`_joins`); what any of
      those ways hides is hidden.
    - A private key: by its first and last lines, wherever they are among the pieces in view. A piece that follows a
      first line with no last line yet, or that is followed by a last line with no first line before it, is the key's
      own text, and is hidden whole up to the key's last line and from its first."""
    pieces, at = before + [text] + after, len(before)
    lo, hi = 0, len(text)
    for way in _joins(pieces, at):
        head = "".join(p + way[n] for n, p in enumerate(pieces[:at]))
        tail = way[at] + "".join(p + way[at + 1 + n] for n, p in enumerate(pieces[at + 1:]))
        whole, a, b = head + text + tail, len(head), len(head) + len(text)
        for rx in MASKS + MORE:
            for m in rx.finditer(whole):
                if m.start() < a < m.end():
                    lo = max(lo, min(m.end(), b) - a)
                if m.start() < b < m.end():
                    hi = min(hi, max(m.start(), a) - a)
    marks = lambda t: sorted([(m.start(), "open", m.end()) for m in KEY_OPENS.finditer(t)]
                             + [(m.start(), "close", m.end()) for m in KEY_CLOSES.finditer(t)])
    earlier, here, later = marks("\n".join(before)), marks(text), marks("\n".join(after))
    open_before = bool(earlier) and earlier[-1][1] == "open"
    closed_after = bool(later) and later[0][1] == "close"
    if not here and (open_before or closed_after):
        lo, hi = len(text), len(text)                   # a piece from the middle of a key
    if here and here[0][1] == "close":
        lo = max(lo, here[0][2])                        # the end of a key that began earlier
    if here and here[-1][1] == "open":
        hi = min(hi, here[-1][0])                       # the beginning of a key that ends later
    return ("[masked] " if lo > 0 else "") + (text[lo:hi] if lo < hi else "") + (" [masked]" if hi < len(text) else "")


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
        line = shown([r["said"], r["command"], r["output"]], parts)
        sig = " ".join(line.lower().split())[:160]
        if sig in same or per.get(r["session"], 0) >= 2:
            continue
        same.add(sig)
        per[r["session"]] = per.get(r["session"], 0) + 1
        best.append({"kind": "chat", "ref": "c:" + r["key"], "at": when(r["at"]), "who": r["role"], "tool": r["tool"],
                     "session": r["session"], "folder": r["folder"], "title": mask(r["title"] or ""), "line": line,
                     "note": "from the corpus, not an original transcript" if r["origin"] == "corpus"
                             else "the prompt only; the thread itself is lost" if r["origin"] == "prompt" else ""})
        if len(best) >= limit:
            break
    return best


def ledger(c, parts, tq, limit) -> list[dict]:
    q = "to_tsquery('simple', %s)"
    out = []
    for t in c.execute(
            "select id, status, title, fields::text as body from tickets "
            f"where to_tsvector('simple', mem_words(id || ' ' || title || ' ' || fields::text)) @@ {q} order by id desc limit %s", (tq, limit)):
        out.append({"kind": "ticket", "ref": t["id"], "at": "", "who": t["status"], "title": mask(t["title"] or ""),
                    "line": shown([t["title"], t["body"]], parts)})
    for e in c.execute(
            "select ticket_id, writer, at, coalesce(payload->>'text', payload->>'note', payload::text) as body from events "
            f"where kind <> 'ticket.imported' and to_tsvector('simple', mem_words(left(payload::text, 200000))) @@ {q} order by at desc limit %s", (tq, limit)):
        out.append({"kind": "note", "ref": e["ticket_id"], "at": when(e["at"]), "who": e["writer"], "title": "",
                    "line": shown([e["body"]], parts)})
    for m in c.execute(
            "select thread, sender, at, body from messages "
            f"where to_tsvector('simple', mem_words(left(body, 200000))) @@ {q} order by at desc limit %s", (tq, limit)):
        out.append({"kind": "talk", "ref": m["thread"], "at": when(m["at"]), "who": m["sender"], "title": "",
                    "line": shown([m["body"]], parts)})
    return out


def docs(c, parts, tq, limit) -> list[dict]:
    rows = c.execute("select path, part, changed, body, ts_rank_cd(tsv, to_tsquery('simple', %s)) as r from mem_docs "
                     "where tsv @@ to_tsquery('simple', %s) order by r desc limit %s", (tq, tq, limit * 4)).fetchall()
    out, per = [], {}
    for r in rows:
        if per.get(r["path"], 0) >= 2:
            continue
        per[r["path"]] = per.get(r["path"], 0) + 1
        # the pieces beside it, BESIDE on each side: a key or a value may run through more than one edge
        beside = {b["part"]: b["body"] or "" for b in c.execute(
            "select part, body from mem_docs where path = %s and part between %s and %s and part <> %s",
            (r["path"], r["part"] - BESIDE, r["part"] + BESIDE, r["part"]))}
        here, earlier, later = r["body"] or "", [], []
        for n in range(r["part"] - 1, r["part"] - BESIDE - 1, -1):         # the run of pieces that stands unbroken before it
            if n not in beside:
                break
            earlier.insert(0, beside[n])
        for n in range(r["part"] + 1, r["part"] + BESIDE + 1):
            if n not in beside:
                break
            later.append(beside[n])
        body = piece_masked(earlier, here, later)
        out.append({"kind": "file", "ref": r["path"], "at": when(r["changed"]), "who": "", "title": r["path"].rsplit("/", 1)[-1],
                    "line": shown([body], parts)})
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
    return {"session": s["id"], "tool": s["tool"], "kind": s["kind"], "folder": s["folder"], "title": mask(s["title"] or ""),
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
