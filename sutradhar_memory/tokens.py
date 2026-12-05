# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The monthly rollup of tokens and what they would have cost by the public price lists.

The shape of the result, the price table and the arithmetic are those of the owner's corpus
tool (`corpus/tokens.py`), so that the two can be laid side by side; the source is the
store's `mem_use` instead of the store. An estimate of what the API would have
charged: NOT what was spent, because the account is on subscriptions.

Who a unit of spend belongs to is decided here, at the time of the report:
  claude  an answer listed by several sessions goes to the one that began earliest;
  codex   a step listed by several sessions of one family of forks goes to the earliest.
"""
from __future__ import annotations

# USD per million tokens. Last reviewed 2026-10-16 (in the outside tool). An unknown model
# takes DEFAULT and keeps its own name.
PRICE: dict[str, dict[str, float]] = {
    "claude-fable-5-1":   {"input": 10.0, "output": 50.0, "cache_read": 0.25},
    "claude-mythos-5-1":  {"input": 10.0, "output": 50.0, "cache_read": 0.25},
    "claude-fable-5":     {"input": 10.0, "output": 50.0},
    "claude-mythos-5":    {"input": 10.0, "output": 50.0},
    "claude-opus-5-5":    {"input": 4.0,  "output": 20.0, "cache_read": 0.20},
    "claude-opus-5":      {"input": 5.0,  "output": 25.0},
    "claude-opus-4-8":    {"input": 5.0,  "output": 25.0},
    "claude-opus-4-7":    {"input": 5.0,  "output": 25.0},
    "claude-opus-4-6":    {"input": 5.0,  "output": 25.0},
    "claude-opus-4-5":    {"input": 5.0,  "output": 25.0},
    "claude-sonnet-5":    {"input": 2.0,  "output": 10.0},
    "claude-sonnet-4-6":  {"input": 3.0,  "output": 15.0},
    "claude-sonnet-4-5":  {"input": 3.0,  "output": 15.0},
    "claude-haiku-4-5":   {"input": 1.0,  "output": 5.0},
    "claude-haiku-4-5-20251001": {"input": 1.0, "output": 5.0},
    "gpt-6.1-sol":        {"input": 2.0,  "output": 10.0, "cache_read": 0.10},
    "gpt-5.6-sol":        {"input": 4.0,  "output": 20.0, "cache_read": 0.40},
    "gpt-5.6-luna":       {"input": 0.20, "output": 0.75, "cache_read": 0.02},
    "gpt-5.5":            {"input": 5.0,  "output": 30.0, "cache_read": 0.50},
    "gpt-5.4":            {"input": 2.50, "output": 15.0, "cache_read": 0.25},
    "gpt-5.4-mini":       {"input": 0.75, "output": 4.50, "cache_read": 0.075},
    "gpt-5.3-codex":      {"input": 1.75, "output": 14.0, "cache_read": 0.175},
    "gpt-5.2-codex":      {"input": 1.75, "output": 14.0, "cache_read": 0.175},
    "gpt-5.1-codex-max":  {"input": 1.25, "output": 10.0, "cache_read": 0.125},
    "gpt-5.1-codex":      {"input": 1.25, "output": 10.0, "cache_read": 0.125},
    "gpt-5.1-codex-mini": {"input": 0.25, "output": 2.00, "cache_read": 0.025},
    "gpt-5.1":            {"input": 1.25, "output": 10.0, "cache_read": 0.125},
    "gpt-5":              {"input": 1.25, "output": 10.0, "cache_read": 0.125},
    "gpt-5-codex":        {"input": 1.25, "output": 10.0, "cache_read": 0.125},
    "gpt-5-mini":         {"input": 0.25, "output": 2.00, "cache_read": 0.025},
    "o3":                 {"input": 2.0,  "output": 8.0},
    "o3-mini":            {"input": 1.10, "output": 4.40},
    "o4-mini":            {"input": 1.10, "output": 4.40},
    "codex-desktop":      {"input": 1.25, "output": 10.0, "cache_read": 0.125},
    "grok-4.5":           {"input": 2.0,  "output": 6.0,  "cache_read": 0.50},
}
DEFAULT = {"input": 5.0, "output": 20.0}
ANTHROPIC_CACHE_READ, ANTHROPIC_CACHE_WRITE, OPENAI_CACHE_READ = 0.10, 1.25, 0.10
AGENT = {"claude": "claude_code", "codex": "codex", "grok": "grok"}      # the names the outside tool's report uses

# Each session's own share, by model: one row per (session, model).
OWNED = """
with recursive up (id, top, hops) as (
    select id, id, 0 from mem_sessions where tool = 'codex'
  union all
    select up.id, s.parent, up.hops + 1 from up join mem_sessions s on s.id = up.top
    where s.parent <> '' and up.hops < 64 and exists (select 1 from mem_sessions p where p.id = s.parent)
), family as (select distinct on (id) id, top from up order by id, hops desc),
answers as (                                   -- claude: an answer once, for the earliest session that lists it
    select (array_agg(u.session order by s.started nulls last, u.session))[1] as session,
           coalesce((array_agg(u.model order by s.started nulls last, u.session) filter (where u.model <> ''))[1], '') as model,
           max(u.fresh) as fresh, max(u.cache_read) as cache_read, max(u.cache_write) as cache_write, max(u.output) as output,
           0::bigint as reasoning, max(u.fresh) + max(u.cache_read) + max(u.cache_write) + max(u.output) as total
    from mem_use u join mem_sessions s on s.id = u.session where u.unit like 'c:%%' group by u.unit
), steps as (                                  -- codex: a step once in a family of forks, for the earliest session
    select distinct on (f.top, u.unit) u.session, case when u.model <> '' then u.model else s.first_model end as model,
           u.fresh, u.cache_read, u.cache_write, u.output, u.reasoning,
           case when u.total > 0 then u.total else u.fresh + u.cache_read + u.cache_write + u.output end as total
    from mem_use u join mem_sessions s on s.id = u.session join family f on f.id = u.session
    where u.unit like 'x:%%' order by f.top, u.unit, s.started nulls last, u.session
), whole as (                                  -- taken over from the corpus as one figure per model
    select session, model, fresh, cache_read, cache_write, output, reasoning,
           case when total > 0 then total else fresh + cache_read + cache_write + output end from mem_use where unit like 'corpus:%%'
), every as (select * from answers union all select * from steps union all select * from whole)
select session, model, sum(fresh)::bigint as fresh, sum(cache_read)::bigint as cache_read, sum(cache_write)::bigint as cache_write,
       sum(output)::bigint as output, sum(reasoning)::bigint as reasoning, sum(total)::bigint as total
from every group by session, model
"""


def cost(model: str, fresh: int, cache_read: int, cache_write: int, output: int, untyped: int = 0) -> tuple[float, float]:
    """(all input at the input rate, with the published cache rates) in USD."""
    p = PRICE.get(model, DEFAULT)
    rate_in, rate_out = p["input"] / 1e6, p["output"] / 1e6
    simple = (fresh + cache_read + cache_write) * rate_in + output * rate_out
    if model.startswith("claude"):
        rate_cr = p.get("cache_read", p["input"] * ANTHROPIC_CACHE_READ) / 1e6
        aware = fresh * rate_in + cache_read * rate_cr + cache_write * rate_in * ANTHROPIC_CACHE_WRITE
    else:
        rate_cr = p.get("cache_read", p["input"] * OPENAI_CACHE_READ) / 1e6
        aware = fresh * rate_in + cache_read * rate_cr + cache_write * rate_in
    return simple + untyped * rate_in, aware + output * rate_out + untyped * rate_cr


def _bucket() -> dict:
    return {"sessions": 0, "fresh_input_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0, "output_tokens": 0,
            "reasoning_tokens": 0, "untyped_tokens": 0, "input_tokens_all": 0, "total_tokens": 0,
            "cost_simple_usd": 0.0, "cost_cache_aware_usd": 0.0, "by_agent": {}, "by_model": {}}


def _agent() -> dict:
    return {"sessions": 0, "fresh_input_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0, "output_tokens": 0,
            "reasoning_tokens": 0, "untyped_tokens": 0, "cost_simple_usd": 0.0, "cost_cache_aware_usd": 0.0}


def by_session(c) -> dict[str, dict[str, dict]]:
    """session -> model -> the six figures the outside tool keeps per session."""
    out: dict = {}
    for r in c.execute(OWNED):
        out.setdefault(r["session"], {})[r["model"] or "<unknown>"] = {
            "fresh_input_tokens": r["fresh"], "cache_read_tokens": r["cache_read"], "cache_write_tokens": r["cache_write"],
            "output_tokens": r["output"], "reasoning_tokens": r["reasoning"],
            "total_tokens": r["total"]}
    return out


def monthly(c) -> dict:
    months: dict[str, dict] = {}
    total = _bucket()
    sessions = {r["id"]: r for r in c.execute("select id, tool, to_char(started at time zone 'UTC', 'YYYY-MM') as ym from mem_sessions")}
    seen: dict[tuple, set] = {}
    for sid, models in by_session(c).items():
        s = sessions.get(sid) or {"tool": "", "ym": None}
        ym, agent = s["ym"] or "unknown", AGENT.get(s["tool"], s["tool"] or "unknown")
        for model, u in models.items():
            fresh, cr, cw, out, rsn = (u["fresh_input_tokens"], u["cache_read_tokens"], u["cache_write_tokens"],
                                       u["output_tokens"], u["reasoning_tokens"])
            unt = max(0, u["total_tokens"] - (fresh + cr + cw + out))
            simple, aware = cost(model, fresh, cr, cw, out, unt)
            for b in (months.setdefault(ym, _bucket()), total):
                a = b["by_agent"].setdefault(agent, _agent())
                for d in (b, a):
                    d["fresh_input_tokens"] += fresh
                    d["cache_read_tokens"] += cr
                    d["cache_write_tokens"] += cw
                    d["output_tokens"] += out
                    d["reasoning_tokens"] += rsn
                    d["untyped_tokens"] += unt
                    d["cost_simple_usd"] += simple
                    d["cost_cache_aware_usd"] += aware
                m = b["by_model"].setdefault(model, {"sessions": 0, "tokens": 0, "cost_simple_usd": 0.0, "cost_cache_aware_usd": 0.0})
                m["sessions"] += 1
                m["tokens"] += fresh + cr + cw + out + unt
                m["cost_simple_usd"] += simple
                m["cost_cache_aware_usd"] += aware
        seen.setdefault((ym, agent), set()).add(sid)
    for (ym, agent), ids in seen.items():
        for b in (months[ym], total):
            b["sessions"] += len(ids)
            b["by_agent"][agent]["sessions"] += len(ids)
    rows = []
    for ym in sorted(months):
        months[ym]["year_month"] = ym
        rows.append(months[ym])
    total["year_month"] = "TOTAL"
    for b in rows + [total]:
        b["input_tokens_all"] = b["fresh_input_tokens"] + b["cache_read_tokens"] + b["cache_write_tokens"]
        b["total_tokens"] = b["input_tokens_all"] + b["output_tokens"] + b["untyped_tokens"]
        for d in [b, *b["by_agent"].values(), *b["by_model"].values()]:
            d["cost_simple_usd"], d["cost_cache_aware_usd"] = round(d["cost_simple_usd"], 2), round(d["cost_cache_aware_usd"], 2)
        b["by_model"] = {k: v for k, v in b["by_model"].items() if v["tokens"]}
    return {"notes": ["An estimate of what the API would have charged: NOT what was spent. The account is on subscriptions.",
                      "cost_simple_usd: every input token at the model's input rate. cost_cache_aware_usd: with the published cache rates.",
                      "A session's month is the month it began. Only sessions with token figures are counted.",
                      "Grok transcripts carry no token figures."],
            "months": rows, "total": total}
