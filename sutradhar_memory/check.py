# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The account of a corpus: every turn that no stored message has the time of is put in
exactly one class, by its content.

  nothing    the turn has no words: a record the corpus kept for an event with no text
  wrapper    only what a CLI puts around a message (instructions, environment, reminders)
  found      its words, its call or its result are in the store under the same session
             (a tool's result is kept on the message of the command that produced it; a
             CLI that records no times can only be matched this way)
  missing    not found: these are written out, and stored as "from the corpus" on --add

The corpus keeps the first 500 characters of a call's arguments and of a result, so those
are compared as beginnings. Words are compared after lowering and dropping punctuation.
"""
from __future__ import annotations

import collections
import hashlib
import json
import re

from . import parse

PUNCT = re.compile(r"[\W_]+")
HEAD = 2000          # how much of a stored text is read for the comparison
MAIN = re.compile(r'"(?:command|cmd|script|query|pattern|file_path|target_file|path|url|prompt)"\s*:\s*\[?\s*"((?:[^"\\]|\\.){1,160})')
WRAPPED = re.compile(r'^\s*\{\s*"output"\s*:\s*"')


def norm(s: str) -> str:
    return PUNCT.sub(" ", parse.clean(s).lower()).strip()


ESCAPE = re.compile(r"\\(u[0-9a-fA-F]{4}|.)", re.S)
CUT_ESCAPE = re.compile(r"\\(u[0-9a-fA-F]{0,3})?$")
PLAIN = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f"}


def unescape(s: str) -> str:
    """A cut-off piece of a JSON string, read as far as it can be. One pass from the left,
    so that an escaped backslash before a letter is not taken for a line feed or a tab."""
    def one(m):
        e = m.group(1)
        return chr(int(e[1:], 16)) if len(e) == 5 else PLAIN.get(e, e)
    return ESCAPE.sub(one, CUT_ESCAPE.sub("", s))


def corpus_key(t: dict, said: str) -> str:
    """The key a corpus turn is stored under when it is added as "from the corpus"."""
    return "m:" + hashlib.sha1(f"{t['session']}|{t.get('ts') or t['idx']}|{t['role']}|{said[:2000]}|{(t.get('command') or '')[:500]}"
                               .encode("utf-8", "replace")).hexdigest()[:32]


def begins(a: str, stored: list[str], whole: bool) -> bool:
    """Is `a` the beginning of one of the stored texts (or all of it, when `whole`)?"""
    if not a:
        return True
    for s in stored:
        if whole and len(a) < 300:
            if a == s or (len(s) >= len(a) and s.startswith(a)):
                return True
        else:
            n = min(len(a), len(s)) - 8          # the cut may fall inside a word
            if n >= 12 and a[:n] == s[:n]:
                return True
            if n < 12 and (s.startswith(a) or a.startswith(s)) and s:
                return True
    return False


class Session:
    """What the store holds of one session, in the forms the comparison needs."""

    def __init__(self):
        self.said: set[str] = set()
        self.outputs: dict[str, list[str]] = collections.defaultdict(list)
        self.commands: list[str] = []
        self.commands_norm = ""
        self.rows = 0

    def add(self, said, command, output):
        self.rows += 1
        if said:
            self.said.add(norm(said)[:200])
        if output:
            o = norm(output)
            self.outputs[o[:24]].append(o)
        if command:
            self.commands.append(command)

    def close(self):
        self.commands_norm = " \x00 ".join(norm(c) for c in self.commands)
        self.commands = ["\n".join(self.commands)]

    def has_words(self, text: str) -> bool:
        t = norm(text[:HEAD])[:200]
        return not t or t in self.said

    def has_result(self, preview: str) -> bool:
        a = norm(preview)
        if not a:
            return True
        cut = len(preview) >= 500
        if begins(a, self.outputs.get(a[:24], []), not cut):
            return True
        if WRAPPED.match(preview):                      # the CLI's own wrapping of an output; the store keeps what is inside
            b = norm(unescape(re.split(r'",\s*"metadata"', WRAPPED.sub("", preview, 1))[0].rstrip('"} \n')))
            if not b or begins(b, self.outputs.get(b[:24], []), False):
                return True
            if len(b) < 24 and any(k.startswith(b) for k in self.outputs):
                return True
        return False

    def has_call(self, name: str, args: str) -> bool:
        try:                                            # arguments kept whole: the very line the reader made
            whole = json.loads(args) if isinstance(args, str) and args.lstrip()[:1] in "{[" else args
            return parse.command_of(name, whole) in self.commands[0]
        except ValueError:
            pass                                        # cut at 500 characters: compare the beginning of what it ran
        m = MAIN.search(args or "")
        piece = norm(unescape(m.group(1)) if m else (args or ""))
        if len(piece) > 60:
            piece = piece[:60].rsplit(" ", 1)[0]
        return bool(piece) and norm(name) in self.commands_norm and piece in self.commands_norm


def shape(t: dict) -> tuple[str, str, list, list]:
    """(what was said, the second text if a turn holds two, calls, results) of a corpus turn."""
    text = t.get("text") or ""
    if t["role"] == "user":
        said = "" if t.get("tool") == "codex" and text.lstrip().startswith(parse.CODEX_SKIP) else parse.said_by_user(text)
    else:
        said = text
    calls = [c for c in t.get("calls") or [] if c and (c[0] or c[1])]
    results = [r for r in t.get("results") or [] if norm(r)]
    return said, (t.get("answer") or ""), calls, results


def account(c, path: str, out: str = "") -> dict:
    """Classify every turn in `path` (made by `corpus_export.py turns` from the list
    `corpus-unheld` wrote). Turns not found are written to `out` in the form `corpus` reads."""
    n: dict = collections.Counter()
    todo: dict[str, list] = collections.defaultdict(list)
    for line in open(path, encoding="utf-8"):
        t = json.loads(line)
        said, answer, calls, results = shape(t)
        if not (norm(said) or norm(answer) or calls or results):
            n[(t["tool"], "wrapper" if norm(t.get("text") or "") else "nothing")] += 1
            continue
        text = t.get("text") or ""
        key = corpus_key(t, parse.said_by_user(text) if t["role"] == "user" else text)
        todo[t["session"]].append((t["idx"], t["tool"], said[:HEAD], answer[:HEAD], calls, results, key))
    missing: dict[str, set] = collections.defaultdict(set)
    unknown = set()
    ids = sorted(todo)
    for i in range(0, len(ids), 150):
        part = ids[i:i + 150]
        # A Claude subagent's file is named for the agent alone; the store lists it under
        # its parent session and that name.
        known_as = {sid: sid for sid in part}
        agents = [sid for sid in part if sid.startswith("agent-")]
        if agents:
            for r in c.execute("select id from mem_sessions where id like any(%s)", (["%:" + a for a in agents],)):
                known_as[r["id"]] = r["id"].rsplit(":", 1)[1]
        held: dict[str, Session] = collections.defaultdict(Session)
        with c.cursor(name="mem_account") as cur:
            cur.itersize = 5000
            cur.execute("select i.session, left(m.said, %s) as said, m.command, left(m.output, 900) as output "
                        "from mem_in i join mem_messages m on m.key = i.key where i.session = any(%s)", (HEAD, list(known_as)))
            for r in cur:
                held[known_as[r["session"]]].add(r["said"], r["command"], r["output"])
        stored = {r["key"] for r in c.execute("select key from mem_messages where key = any(%s)",
                                               ([x[6] for sid in part for x in todo[sid]],))}
        for sid in part:
            s = held.get(sid)
            if s is None:
                unknown.add(sid)
                s = Session()
            s.close()
            for idx, tool, said, answer, calls, results, key in todo[sid]:
                kind = "result" if results and not (norm(said) or calls) else "call" if calls and not norm(said) else "words"
                if key in stored:
                    n[(tool, "found: stored from the corpus before")] += 1
                    continue
                ok = (s.has_words(said) and s.has_words(answer) and all(s.has_call(a, b) for a, b in calls)
                      and all(s.has_result(r) for r in results))
                n[(tool, f"found: {kind}" if ok else f"missing: {kind}")] += 1
                if not ok:
                    missing[sid].add(idx)
    said = {"turns": sum(n.values()), "by_class": {}, "by_cli": {}}
    for (tool, k), v in sorted(n.items()):
        said["by_class"][k] = said["by_class"].get(k, 0) + v
        said["by_cli"].setdefault(tool, {})[k] = v
    said["missing_in_sessions"] = len(missing)
    said["missing_in_sessions_the_store_does_not_know"] = len([x for x in missing if x in unknown])
    if out:
        with open(path, encoding="utf-8") as fh, open(out, "w", encoding="utf-8") as oh:
            for line in fh:
                t = json.loads(line)
                if t["idx"] in missing.get(t["session"], ()):
                    oh.write(line)
    return said
