# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What a session spent in tokens, read from its transcript, so that it can be counted once.

The method is the one another tool arrived at (its `claude_usage.py` and
`codex_usage.py`), kept the same so that the figures can be compared side by side:

  claude  One unit of spend is one answer of the model (its message id). The CLI writes a
          record per part of an answer and repeats the usage on each, so the largest value
          per field is taken. A resumed, forked or copied session repeats answers an earlier
          session holds: every session that holds an answer says so here, and the report
          gives it to the earliest.
  codex   The CLI records a running total per writing process. One unit is a step from one
          total to the next, counted for the model active at that moment. A counter that
          restarts is counted from zero; one that goes back a little is restored history,
          not new spend. A fork repeats its parent's steps exactly: the report counts a step
          once in a family of forks, for the earliest session that holds it.
  grok    The CLI records no usage.

Nothing is decided here about who a unit belongs to: each session lists what its file
holds, and the report decides. That makes the order files are read in irrelevant.
"""
from __future__ import annotations

import hashlib
import json

from . import parse

FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens", "total_tokens")
ZERO = (0, 0, 0, 0, 0)
RESET_FRACTION = 0.5          # a total below this share of every live counter is a counter that started again
LIVE_COUNTERS = 8


def _records(lines):
    for line in lines:
        if line.strip():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict):
                yield r


def claude(lines, rel: str) -> tuple[list[dict], dict]:
    """(units, about the session). A unit: session, unit, model, at, fresh, cache_read,
    cache_write, output, reasoning, total."""
    session, kind = parse.claude_session(rel)
    units: dict[tuple, dict] = {}
    about = {"session": session, "started": None}
    for r in _records(lines):
        about["started"] = about["started"] or r.get("timestamp")
        if r.get("type") != "assistant":
            continue
        m = r.get("message") if isinstance(r.get("message"), dict) else {}
        u = m.get("usage")
        if not isinstance(u, dict):
            continue
        sid = session
        if kind == "subagent" and ":" not in session and r.get("sessionId"):
            sid = f"{r['sessionId']}:{session}"
        about["session"] = sid
        ident = m.get("id") or r.get("requestId") or r.get("uuid")
        if not ident:
            continue
        vals = [int(u.get("input_tokens") or 0), int(u.get("cache_read_input_tokens") or 0),
                int(u.get("cache_creation_input_tokens") or 0), int(u.get("output_tokens") or 0)]
        was = units.get((sid, ident))
        if was is None:
            units[(sid, ident)] = {"session": sid, "unit": f"c:{ident}", "model": m.get("model") or "", "at": r.get("timestamp"),
                                   "fresh": vals[0], "cache_read": vals[1], "cache_write": vals[2], "output": vals[3],
                                   "reasoning": 0, "total": 0}
        else:
            was["model"] = was["model"] or m.get("model") or ""
            for k, v in zip(("fresh", "cache_read", "cache_write", "output"), vals):
                was[k] = max(was[k], v)
    return list(units.values()), about


def codex(lines, rel: str, state: dict | None = None) -> tuple[list[dict], dict, dict]:
    """(units, about the session, state to carry to the next pass over the same file)."""
    found = parse.SESSION_ID.findall(rel)
    st = state or {"session": found[-1] if found else rel, "named": False, "model": None, "first": None, "live": [],
                   "desktop": False, "started": None, "parent": ""}
    live = [tuple(s) for s in st["live"]]
    units: list[dict] = []
    for r in _records(lines):
        typ = r.get("type")
        p = r.get("payload") if isinstance(r.get("payload"), dict) else {}
        if typ == "session_meta":
            if not st["named"]:
                src = p.get("source")
                spawn = (((src.get("subagent") or {}) if isinstance(src.get("subagent"), dict) else {}).get("thread_spawn") or {}) if isinstance(src, dict) else {}
                st.update(session=p.get("id") or st["session"], named=True, started=p.get("timestamp") or r.get("timestamp"),
                          parent=str(p.get("forked_from_id") or (spawn.get("parent_thread_id") if isinstance(spawn, dict) else "") or ""),
                          desktop="Desktop" in str(p.get("originator") or "") or src == "vscode")
            continue
        if typ == "turn_context":
            if p.get("model"):
                st["model"] = p["model"]
                st["first"] = st["first"] or p["model"]
            continue
        if typ != "event_msg" or p.get("type") != "token_count":
            continue
        t = (p.get("info") or {}).get("total_token_usage") if isinstance(p.get("info"), dict) else None
        if not isinstance(t, dict):
            continue
        cur = tuple(int(t.get(f) or 0) for f in FIELDS)
        below = [s for s in live if s[4] <= cur[4]]
        if below:
            prev = max(below, key=lambda s: s[4])
            live.remove(prev)
            delta = tuple(max(0, c - q) for c, q in zip(cur, prev))
        else:
            top = max((s[4] for s in live), default=None)
            if top is None or cur[4] < RESET_FRACTION * top:
                prev, delta = ZERO, cur                 # the first total, or a counter that started again
            else:
                prev, delta = cur, ZERO                 # a step back: restored history
        live.append(cur)
        if len(live) > LIVE_COUNTERS:
            live.pop(0)
        if any(delta):
            step = int.from_bytes(hashlib.blake2b(repr((prev, cur)).encode(), digest_size=8).digest(), "big")
            inp, cached, out, reasoning, total = delta
            units.append({"session": st["session"], "unit": f"x:{step}", "model": st["model"] or "", "at": r.get("timestamp"),
                          "fresh": max(0, inp - cached), "cache_read": cached, "cache_write": 0, "output": out,
                          "reasoning": reasoning, "total": total})
    st["live"] = [list(s) for s in live]
    about = {"session": st["session"], "started": st["started"], "parent": st["parent"],
             "first_model": st["first"] or ("codex-desktop" if st["desktop"] else "")}
    return units, about, st


READERS = {"claude": claude, "codex": codex}
