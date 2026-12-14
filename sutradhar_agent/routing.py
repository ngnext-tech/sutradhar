# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Which model, at which effort and speed, does a piece of work (docs/ROUTING.md).

The work gets a tier from what it is (light, routine, standard or hard) and a kind (`work_for`: light, question,
routine, code, plan, review, fix_check, release_review). Inside the tier the model the catalog says is good at that
kind of work (its `effort_by_work`, from the makers' own pages), and that the machine can run now, does it, at the
effort the makers recommend for that work; else the catalog's first model for the tier. Price never decides: the
catalog's order and its makers' word do. A usage window is a limit on when a model runs, not a reason to pick another. The owner overrides this, and
the first that applies wins:

1. an explicit choice in his message (the tool, model or effort beside Send, or `sut call --tool/--model/--effort`);
2. a routing rule written from his words (`routing-rules.json` in the data folder; the chief writes them, quoting him);
3. Settings, and an agent profile that names its model (his own configuration);
4. the picker's defaults, from the catalog (`models.json`).

No model is written into code: the catalog says which exist, what they cost and when they retire.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

from . import profiles, settings

PACKAGE_CATALOG = Path(__file__).with_name("models.json")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
# Paths whose change is hard work whatever its size. This tool is itself a gate: its own code at any depth (the
# console, the runner, the review, the command check, signing, the database layer, session sync, the search loader),
# its migrations, its model catalog, its scripts and its install and deploy scripts are hard; its pages (templates),
# styles and browser scripts, documents and tests are judged by size. In any repository migrations, `tools/`, `bin/`
# and `deploy/` are hard: they run with power wherever they live.
HARD_PATHS = re.compile(r"(^|/)(sutradhar_\w+/(.+/)?[^/]+\.(py|json|sh|ps1|cmd|sql)$|db/migrations/|tools/|bin/|deploy/)", re.I)
# A change elsewhere (another repository) whose path has keys, secrets, credentials, billing or payments as a word of
# any of its names is hard too. A name is split into words as a reader splits it: at every mark that is not a letter
# or digit, where a capital follows a small letter (`storeSecrets`), where an acronym meets a word (`DBCredentials`,
# `getHTTPSSecret`), and between letters and digits (`billing2`). Two words that make an ordinary word together
# (`PayLoad`, `HotKey`) are that word.
WORDS = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
SENSITIVE = {"pay", "payment", "payments", "billing", "secret", "secrets", "key", "keys", "credential", "credentials",
             "apikey", "apikeys"}
GLUED = {"payload", "payloads", "keyboard", "keyboards", "keyframe", "keyframes", "keypad", "keypads", "keyword",
         "keywords", "keystroke", "keystrokes", "keynote", "keynotes", "hotkey", "hotkeys"}


def name_words(name: str) -> list[str]:
    """The words of one name, in lower case."""
    return [w.lower() for w in WORDS.findall(name)]


def sensitive_name(path: str) -> bool:
    """Whether a word of any name in the path is about keys, secrets, credentials, billing or payments."""
    for name in re.split(r"[^A-Za-z0-9]+", path):
        words = name_words(name)
        for i, w in enumerate(words):
            if w in SENSITIVE and not (i + 1 < len(words) and w + words[i + 1] in GLUED) \
                    and not (i and words[i - 1] + w in GLUED):
                return True
    return False


def hard_path(path: str) -> bool:
    return bool(HARD_PATHS.search(path) or sensitive_name(path))


def synced_catalog() -> Path:
    """Where a machine that keeps a working copy holds the server's catalog, as its last sync brought it."""
    import os
    d = os.environ.get("NG_NEXT_SUTRADHAR_WORKING_COPY")
    return (Path(d) if d else profiles.data_dir() / "working-copy") / "models.json"


def catalog() -> dict:
    """The installation's catalog: the server's, as a working copy's sync brought it to this machine; else the one in
    this machine's data folder (the server's own); else the one shipped with the code. One catalog for every runner,
    never copied by hand."""
    own = profiles.data_dir() / "models.json"
    for p in (synced_catalog(), own, PACKAGE_CATALOG):
        try:
            got = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not catalog_problem(got):
            return got
    return {"models": [], "tiers": {}}


def catalog_problem(got) -> str:
    """Why a catalog cannot be used, "" when it can: an object whose models are each an object naming its tool and
    model. One that cannot is passed over for the next, never read as a catalog with nothing in it."""
    if not isinstance(got, dict) or not isinstance(got.get("models"), list):
        return "it is not a catalog (an object with a list of models)"
    if not isinstance(got.get("tiers", {}), dict) or not all(isinstance(v, dict) for v in got.get("tiers", {}).values()):
        return "its tiers are not an object of tiers"
    if not isinstance(got.get("sources", {}), dict) or not isinstance(got.get("efforts", []), list):
        return "its sources or efforts are not what a catalog holds"
    def fits(r) -> bool:
        return (isinstance(r, dict) and isinstance(r.get("cli"), str) and isinstance(r.get("model"), str)
                and all(isinstance(r.get(k, []), list) for k in ("tiers", "roles", "efforts"))
                and all(isinstance(r.get(k, {}), dict) for k in ("effort_by_work",))
                and all(isinstance(r.get(k, ""), str) for k in ("retires", "never", "fast_model", "replaced_by", "good_at"))
                and all(isinstance(t, int) for t in r.get("tiers", [])))
    bad = [i for i, r in enumerate(got["models"]) if not fits(r)]
    if bad:
        return (f"model {bad[0] + 1} is not a model (an object with its cli and model, lists of tiers, roles and efforts, "
                "and its efforts by kind of work as an object)")
    said = got.get("said", {})
    if not isinstance(said, dict) or not all(isinstance(v, dict) for v in said.values()):
        return "what its makers said (`said`) is not an object of statements"
    for i, r in enumerate(got["models"]):
        by = r.get("by", {})
        if not all(isinstance(r.get(k, []), list) and all(isinstance(x, str) for x in r.get(k, [])) for k in CAPABILITIES) \
                or not isinstance(by, dict):
            return f"model {i + 1}'s inputs, outputs or strengths are not lists of words, or its `by` is not an object"
        # A capability is a maker's statement or it is not recorded: one with no statement behind it is refused here,
        # so the picker never chooses by a word nobody can check (the owner's rule of 13 Dec 2026).
        loose = [c for k in CAPABILITIES for c in r.get(k, []) if not statement_of(got, r, c)]
        if loose:
            return (f"model {i + 1} ({r['model']}) records {loose[0]!r} with no statement of its maker behind it "
                    "(`by` names one in `said`, with the page's address and its words)")
    needs = got.get("needs", {})
    if not isinstance(needs, dict) or not all(isinstance(needs.get(k, {}), dict) for k in CAPABILITIES) \
            or not all(isinstance(v, list) for k in ("inputs", "outputs") for v in needs.get(k, {}).values()) \
            or not all(isinstance(v, dict) and isinstance(v.get("lanes", []), list) and isinstance(v.get("words", []), list)
                       for v in needs.get("strengths", {}).values()):
        return "how needs are read (`needs`) is not what a catalog holds"
    words = [v.get("effort") for v in got.get("tiers", {}).values() if "effort" in v]
    for r in got["models"]:
        words += list(r.get("efforts") or []) + list((r.get("effort_by_work") or {}).values())
        words += [r["default_effort"]] if "default_effort" in r else []
    bad_word = next((w for w in words if w not in EFFORTS), None)
    return f"the effort {bad_word!r} in it is not one of {', '.join(EFFORTS)}" if bad_word is not None else ""


CAPABILITIES = ("inputs", "outputs", "strengths")


def statement_of(cat: dict, row: dict, capability: str) -> dict | None:
    """The maker's statement behind one capability of a model: the page's address and its words, or None. Only a
    statement with an https address and words counts."""
    s = (cat.get("said") or {}).get(str((row.get("by") or {}).get(capability) or ""))
    if isinstance(s, dict) and str(s.get("url") or "").startswith("https://") and str(s.get("words") or "").strip():
        return s
    return None


def needs_of(text: str = "", lane: str = "", attachments=()) -> dict:
    """What a piece of work needs, read from its attachments, its lane and its words, as the catalog's `needs` says to
    read them: the kinds of input it brings (a file's ending: an image, a PDF, a video, a recording), the kinds of
    output it asks for, and the strengths its lane and words point to. Each with why. A catalog with no `needs` reads
    none, and the picker then chooses as it did before 0.9.97."""
    how = catalog().get("needs") or {}
    out = {"inputs": [], "outputs": [], "strengths": [], "why": []}
    low = " ".join(str(text or "").lower().split())
    files = [str(a) for a in attachments] + re.findall(r"Attached: `([^`\n]+)`", str(text or ""))
    for kind, endings in (how.get("inputs") or {}).items():
        hit = next((f for f in files if f.lower().endswith(tuple(str(e).lower() for e in endings))), None)
        if hit and kind not in out["inputs"]:
            out["inputs"].append(kind)
            out["why"].append(f"{kind} input (the attached {hit.replace(chr(92), '/').rsplit('/', 1)[-1][:60]})")
    said = lambda w: bool(re.search(r"(?<![a-z0-9])" + re.escape(str(w).lower().strip()) + r"(?![a-z0-9])", low))
    for kind, words in (how.get("outputs") or {}).items():
        hit = next((w for w in words if str(w).strip() and said(w)), None)
        if hit:
            out["outputs"].append(kind)
            out["why"].append(f"{kind} output (the words \"{hit}\")")
    for kind, v in (how.get("strengths") or {}).items():
        if lane and lane.lower() in [str(x).lower() for x in v.get("lanes") or []]:
            out["strengths"].append(kind)
            out["why"].append(f"{kind.replace('_', ' ')} (the lane {lane})")
            continue
        hit = next((w for w in v.get("words") or [] if str(w).strip() and said(w)), None)
        if hit:
            out["strengths"].append(kind)
            out["why"].append(f"{kind.replace('_', ' ')} (the words \"{hit}\")")
    return out


def must(needs: dict | None) -> list[tuple[str, str]]:
    """What a model has to take or give for the work to be done at all: every input but text, every output but text."""
    n = needs or {}
    return [(k, c) for k in ("inputs", "outputs") for c in n.get(k) or [] if c != "text"]


def takes(row: dict, needs: dict | None) -> bool:
    """Whether a model's makers say it takes every kind of input the work brings and gives every kind of output it
    asks for. A capability the catalog does not record is not known, and not known does not count as yes."""
    return all(c in (row.get(k) or []) for k, c in must(needs))


def strong(row: dict, needs: dict | None) -> int:
    """How many of the strengths the work points to this model's makers name."""
    return len(set((needs or {}).get("strengths") or []) & set(row.get("strengths") or []))


def best(cli: str, tier: int, needs: dict | None, *, role: str = "", can_run=lambda cli, model: True,
         today: dt.date | None = None, work: str = "") -> tuple[dict | None, bool, int]:
    """The model of one tool the picker would choose for work with these needs, whether it takes what the work brings,
    and how many of its strengths it has. (None, False, 0) when the tool has no model that can run."""
    first = None
    for t in tier_walk(tier):
        for row in candidates(cli, t, role, today, work, needs):
            if not can_run(cli, row["model"]):
                continue
            if takes(row, needs):
                return row, True, strong(row, needs)
            first = first or row
    return first, False, strong(first, needs) if first else 0


def choose_maker(home: str, others, tier: int, needs: dict | None, *, by: str = "inputs", role: str = "",
                 can_run=lambda cli, model: True, today: dt.date | None = None, work: str = "") -> tuple[str, str]:
    """The tool that does work with these needs, and why, when nothing of the owner's fixed it: the agent's own (`home`)
    unless another of `others` (the makers switched on that can run now, in the order given) fits the work where the
    agent's own does not. A maker that takes what the work brings comes before one that does not; with `by` set to
    "strengths", among equals the one whose model has more of the strengths the work points to. A tie stays at home.
    Price plays no part."""
    if by not in ("inputs", "strengths") or not needs or not (must(needs) or (by == "strengths" and needs.get("strengths"))):
        return home, ""
    kw = dict(role=role, can_run=can_run, today=today, work=work)
    row, ok, n = best(home, tier, needs, **kw)
    mine = (bool(row) and ok, n if by == "strengths" else 0)
    pick_, top = home, mine
    for cli in others:
        if cli == home:
            continue
        r, ok2, n2 = best(cli, tier, needs, **kw)
        got = (bool(r) and ok2, n2 if by == "strengths" else 0)
        if r and got > top:
            pick_, top, row = cli, got, r
    if pick_ == home:
        return home, ""
    what = ", ".join(c for _, c in must(needs))
    if top[0] and not mine[0]:
        return pick_, (f"tool {pick_}: the work brings or asks for {what}, which no {home} model that can run here is "
                       f"said by its makers to take; {row['model']} is")
    return pick_, (f"tool {pick_}: its {row['model']} has more of the strengths the work points to "
                   f"({', '.join(needs.get('strengths') or [])}) than {home}'s model for it, by their makers' word")


def catalog_unreadable() -> str:
    """Why the installation's own catalog on this machine cannot be used, "" when it can or there is none."""
    own = profiles.data_dir() / "models.json"
    if not own.exists():
        return ""
    try:
        return catalog_problem(json.loads(own.read_text(encoding="utf-8")))
    except (OSError, ValueError) as e:
        return f"it cannot be read ({str(e)[:120]})"


def retired(row: dict, today: dt.date | None = None) -> bool:
    when = str(row.get("retires") or "")
    try:
        return bool(when) and dt.date.fromisoformat(when) <= (today or dt.date.today())
    except ValueError:
        return False


def never_list() -> set[str]:
    return {x.strip().lower() for x in str(settings.get("model_never") or "").split(",") if x.strip() and x.strip() != "none"}


def usable(row: dict, today: dt.date | None = None) -> bool:
    """A model the picker may choose: not retired, not marked never, not on the owner's never list."""
    return not retired(row, today) and not row.get("never") and str(row.get("model", "")).lower() not in never_list()


def catalog_knows(cli: str) -> bool:
    """Whether the catalog lists any model of a tool: then a run of it never falls back to the tool's bare default."""
    return any(r.get("cli") == cli for r in catalog().get("models", []))


def tier_walk(tier: int) -> list[int]:
    """The tier first, then upward, then downward: where to look when a tier has no model."""
    return [tier, *range(tier + 1, 4), *range(tier - 1, -1, -1)]


def fit_models(cli: str, tier: int, role: str = "", can_run=lambda cli, model: True, today: dt.date | None = None,
               work: str = "") -> list[str]:
    """The catalog models of a tool for a tier, those good at the work first, then those of the stronger tiers, that
    can run. Never a lighter tier: a review is not done by a weaker model than its tier asks for."""
    out: list[str] = []
    for t in range(tier, 4):
        out += [r["model"] for r in candidates(cli, t, role, today, work) if r["model"] not in out and can_run(cli, r["model"])]
    return out


def row_of(cli: str, model: str) -> dict | None:
    m = (model or "").lower()
    return next((r for r in catalog().get("models", []) if r.get("cli") == cli and str(r.get("model", "")).lower() == m), None)


WORK_KINDS = ("light", "question", "routine", "code", "plan", "review", "fix_check", "release_review", "second_opinion")


def work_for(kind: str, tier: int, *, answer_only: bool = False, chief: bool = False, second_pass: bool = False) -> str:
    """The kind of work, as the catalog's `effort_by_work` names it, from the same facts as the tier."""
    if kind == "codereview":
        return "fix_check" if second_pass else "release_review" if tier >= 3 else "review"
    if kind == "intake" or tier == 0:
        return "light"
    if answer_only:
        return "question"
    if kind == "routine":
        return "routine"
    if chief:
        return "plan"
    return "code"


def tier_for(kind: str, *, answer_only: bool = False, lines: int = 0, special: bool = False, paths=(),
             second_pass: bool = False, chief: bool = False) -> tuple[int, str]:
    """The tier of a piece of work, and why, from facts the console holds."""
    hard = [p for p in paths if hard_path(str(p))]
    if kind == "codereview":
        if second_pass and not hard:
            # A pass that checks whether the last pass's findings are fixed is its own kind of work: not a release
            # read again at the top tier (the owner's word of 12 Dec 2026: by what each model is good at). A hard
            # change stays at tier 3 on every pass: what changed since the last pass is not compared, so a fix-first
            # left open must not let a later hard change pass below the strong model (MISTAKES, 2026-12-09).
            return 2, "a later pass, which checks that the findings of the last one are fixed and nothing new is opened"
        if hard:
            return 3, f"it changes {hard[0]}"
        if lines < int(settings.get("review_small_lines")) and not special:
            return 1, f"a small change ({lines} lines) that touches no gate"
        return 2, f"a change of {lines} lines"
    if kind == "intake":
        return 0, "Sutradhar's own small job"
    if answer_only:
        return 1, "a question, answered read-only"
    if kind == "routine":
        return 1, "a routine"
    if chief:
        return 3, "the chief plans"
    return 2, "work on a ticket or a message"


def effort_for(tier: int, row: dict | None, *, raise_by: int = 0, ceiling: str = "", work: str = "") -> str:
    """The effort the model's makers recommend for this kind of work (its `effort_by_work` in the catalog), else the
    tier's, raised a step for each sign the work is harder than it looked, within what the model offers. A ceiling
    only ever lowers: the effort is that one or the ceiling, whichever is less."""
    said = str(((row or {}).get("effort_by_work") or {}).get(work) or "") if work else ""
    base = said if said in EFFORTS else str((catalog().get("tiers", {}).get(str(tier)) or {}).get("effort") or "medium")
    top = EFFORTS.index("xhigh" if tier >= 3 else "high")
    if ceiling in EFFORTS:
        top = min(top, EFFORTS.index(ceiling))
    i = min(EFFORTS.index(base) + max(0, raise_by), top)
    offered = (row or {}).get("efforts") or list(EFFORTS)
    while i > 0 and EFFORTS[i] not in offered:
        i -= 1
    return EFFORTS[i]


def review_effort(tier: int, row: dict | None, *, raise_by: int = 0, agent: str = "", ticket: str = "",
                  today: dt.date | None = None, work: str = "") -> tuple[str, str]:
    """A review's effort, and what to say when the owner's word lowered it. A review never reads above `high`, whatever
    its tier or pass. An effort in a routing rule of his for reviews (scope kind `codereview`) is a ceiling, not a
    fixed value: it lowers a review that would have been read above it, and never raises one below it."""
    plain = effort_for(tier, row, raise_by=raise_by, ceiling="high", work=work)
    # Only the effort of a rule is read for a review (its tool and model are not used), so the first covering rule
    # that names one: a rule before it naming only a tool must not hide it.
    rule = owner_rule(agent, "codereview", ticket, today, names="effort") or {}
    cap = str((rule.get("use") or {}).get("effort") or "").strip().lower()
    if cap not in EFFORTS:
        return plain, ""
    got = effort_for(tier, row, raise_by=raise_by, ceiling=EFFORTS[min(EFFORTS.index(cap), EFFORTS.index("high"))], work=work)
    if got == plain:
        return got, ""
    return got, f"effort no higher than {cap}, by the owner's word: \"{str(rule.get('owner_words'))[:120]}\""


def candidates(cli: str, tier: int, role: str = "", today: dt.date | None = None, work: str = "",
               needs: dict | None = None) -> list[dict]:
    """The catalog's models of one tool that fit a tier (and role): first those whose makers name this kind of work
    (`effort_by_work`), then the rest, each group in the catalog's own order. With the needs of the work (0.9.97):
    those that take what it brings come first, then those with more of the strengths it points to, then as before.
    Price plays no part."""
    rows = [r for r in catalog().get("models", []) if r.get("cli") == cli and tier in (r.get("tiers") or []) and usable(r, today)]
    if role:
        fit = [r for r in rows if role in (r.get("roles") or [])]
        rows = fit or rows
    return sorted(rows, key=lambda r: (0 if takes(r, needs) else 1, -strong(r, needs),     # a stable sort
                                       0 if work and work in (r.get("effort_by_work") or {}) else 1))


def owner_rule(agent: str, kind: str, ticket: str = "", today: dt.date | None = None, names: str = "") -> dict | None:
    """The first routing rule written from the owner's words that covers this work, or None. A rule without his
    quoted words is not applied: the chief may write a rule only from what he said. With `names` ("effort", say), the
    first covering rule that says that: a broader rule before it that says only a tool does not hide it."""
    path = profiles.data_dir() / "routing-rules.json"
    try:
        rules = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    for r in rules if isinstance(rules, list) else []:
        scope, use = r.get("scope") or {}, r.get("use") or {}
        if not str(r.get("owner_words") or "").strip() or not use:
            continue
        until = str(scope.get("until") or "")
        try:
            if until and dt.date.fromisoformat(until) < (today or dt.date.today()):
                continue
        except ValueError:
            r = {**r, "until_unread": until}       # applied, and the run's reason says its end could not be read
        if any(scope.get(k) and scope.get(k) != v for k, v in (("agent", agent), ("kind", kind), ("ticket", ticket))):
            continue
        if names and not str(use.get(names) or "").strip():
            continue
        return r
    return None


def pick(cli: str, tier: int, *, role: str = "", fixed_model: str = "", raise_by: int = 0,
         can_run=lambda cli, model: True, today: dt.date | None = None, work: str = "", needs: dict | None = None) -> dict:
    """Model, effort and the reason, for work on one tool. A model the agent's profile names (the owner's own
    choice) stands, with the effort for the work; otherwise the catalog model of the tier whose makers say it is good
    at this kind of work, else the tier's first, that can run now. With the needs of the work, a model that takes
    what the work brings is looked for first, in the tier and then in the nearest tiers (a model of a lighter tier
    only for a need it alone meets); when the tool has none, the choice is as without needs and the reason says so:
    the work is never refused for a need. {"model": "" } means the tool's own default, when the catalog has nothing
    for it."""
    if fixed_model:
        row = row_of(cli, fixed_model)
        return {"model": fixed_model, "effort": effort_for(tier, row, raise_by=raise_by, work=work),
                "why": f"tier {tier}; the model its profile names"}
    what = ", ".join(c for _, c in must(needs))
    if what:
        row, ok, _ = best(cli, tier, needs, role=role, can_run=can_run, today=today, work=work)
        if row and ok:
            t = tier if tier in (row.get("tiers") or []) else next(x for x in tier_walk(tier) if x in (row.get("tiers") or []))
            near = "" if t == tier else f" (none of tier {tier} does; tier {t}'s)"
            return {"model": row["model"], "effort": effort_for(tier, row, raise_by=raise_by, work=work), "meets": True,
                    "why": f"tier {tier}; the {cli} model its makers say takes {what}, which this work brings or asks "
                           f"for, that can run now{near}"}
    unmet = f"; no {cli} model that can run here is said by its makers to take {what}" if what else ""
    for t in tier_walk(tier):
        for row in candidates(cli, t, role, today, work, needs):
            if can_run(cli, row["model"]):
                near = "" if t == tier else f" (it has none for tier {tier}; tier {t}'s)"
                fits = work and work in (row.get("effort_by_work") or {})
                return {"model": row["model"], "effort": effort_for(tier, row, raise_by=raise_by, work=work),
                        "why": f"tier {tier}; " + (f"the {cli} model its makers name for {work.replace('_', ' ')} work"
                                                   if fits else f"the catalog's {cli} model for it")
                               + f" that can run now{near}{unmet}"}
    if catalog_knows(cli):              # every model it lists is excluded or absent here: refuse, never the bare default
        return {"model": "", "effort": "", "refuse": True,
                "why": f"every {cli} model the catalog lists is retired, marked never, on your never list or not offered here"}
    return {"model": "", "effort": effort_for(tier, None, raise_by=raise_by), "why": f"tier {tier}; the tool's own default"}


_OFFERED: dict = {"at": 0.0, "models": {}}


def offered_here(max_age: float = 3600) -> dict[str, list[str]]:
    """The models each CLI on this machine offers now, by its own list: Codex's model cache and `grok models`.
    Claude has no such list: its catalog names stand. A CLI whose list cannot be read is left out, and the picker then
    trusts the catalog for it."""
    import os
    import subprocess
    import time
    if os.environ.get("NG_NEXT_SUTRADHAR_OFFERED") == "none":     # tests: the catalog alone, not this machine's CLIs
        return {}
    if _OFFERED["models"] and time.time() - _OFFERED["at"] < max_age:
        return _OFFERED["models"]
    out: dict[str, list[str]] = {}
    try:
        d = json.loads((Path.home() / ".codex" / "models_cache.json").read_text(encoding="utf-8"))
        out["codex"] = [m["slug"] for m in d.get("models", []) if m.get("slug") and m.get("visibility") != "hide"]
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    for exe in ("grok", str(Path.home() / ".grok" / "bin" / "grok")):
        try:
            text = subprocess.run([exe, "models"], capture_output=True, text=True, timeout=60).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        names = re.findall(r"^\s*[*-]\s+([a-z0-9][a-z0-9.\-]+)", text, re.M)
        if names:
            out["grok"] = names
            break
    out["claude"] = [r["model"] for r in catalog().get("models", []) if r.get("cli") == "claude"]
    _OFFERED.update(at=time.time(), models=out)
    return out


def offered_check(cli: str, model: str) -> bool:
    """Whether this machine's CLI offers a model; True when its list is unknown."""
    if cli == "claude":                 # no list of its own: the catalog's word, as it is now (a sync may have changed it)
        return True
    have = offered_here().get(cli)
    return True if have is None else model in have


def light(cli: str) -> dict:
    """The model for Sutradhar's own small jobs: the tool's tier 0 model (the one its makers name for light work
    first), else its model of the lowest tier the catalog gives it, at low effort. {"model": ""} only when the catalog
    has nothing usable for the tool."""
    got = pick(cli, 0, can_run=offered_check, work="light")
    if got["model"] or got.get("refuse"):
        return got
    rows = sorted((r for r in catalog().get("models", []) if r.get("cli") == cli and r.get("tiers") and usable(r)
                   and offered_check(cli, r["model"])), key=lambda r: min(r.get("tiers") or [9]))
    return {"model": rows[0]["model"], "effort": "low", "why": "the tool has no light model; its lowest tier's"} if rows else got


def belongs_elsewhere(cli: str, model: str) -> bool:
    """Whether the catalog lists a model for another tool and not for this one (a rule naming opus for codex)."""
    m = (model or "").lower()
    # a row's fast model counts as that tool's too (grok's fast model named in a rule with no tool)
    rows = [r for r in catalog().get("models", []) if m and m in (str(r.get("model", "")).lower(), str(r.get("fast_model") or "").lower())]
    return bool(rows) and all(r.get("cli") != cli for r in rows)


def own_model(cli: str, model: str) -> str:
    """The model a profile names, if it is one of its own tool's; "" when the catalog lists it for another tool (it is
    passed over, so nothing may show it as the agent's model)."""
    return "" if not model or belongs_elsewhere(cli, model) else model


def apply_rule(rule: dict) -> dict:
    use = rule.get("use") or {}
    return {k: str(use.get(k) or "") for k in ("cli", "model", "effort")} | {
        "why": f"by the owner's word: \"{str(rule.get('owner_words'))[:120]}\""}
