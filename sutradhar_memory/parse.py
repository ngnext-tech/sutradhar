# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Reads a session transcript, as one of the model CLIs wrote it, into messages.

Nothing here writes to a transcript. A message is what one record said: the words, the
command it ran, and a trimmed copy of what the command printed. The full record stays in
the raw file; this is what is searched.

A message has a key that is its own, not its place in a file:
  claude  the record's uuid
  codex   for a call, the call's own id; for anything else a hash of the record's time,
          kind and content (the CLI gives no id). What a forked session's file repeats of
          its parent takes the parent's key (see `codex` below)
  grok    a hash of the session, the speaker, the content and how many times that same
          content has already occurred in the session (the CLI gives no id and no time)
"""
from __future__ import annotations

import datetime
import hashlib
import json
import re
import urllib.parse

TEXT_UP_TO = 60_000          # the most of one message's words that is kept for search
COMMAND_UP_TO = 6_000
OUTPUT_HEAD, OUTPUT_TAIL = 3_000, 1_500

REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
BOILER = re.compile(r"<(user_info|rules|environment_context|permissions instructions|INSTRUCTIONS|local-command-caveat)>.*?</\1>", re.S)
QUERY = re.compile(r"<user_query>\s*(.*?)\s*</user_query>", re.S)
SESSION_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
TODAY = re.compile(r"Today's date: (\d{4}-\d\d-\d\d)")
DIGEST = re.compile(r"^SESSION: \S+\s+CHUNK")          # a machine-made digest of another session


def _h(*parts) -> str:
    return hashlib.sha1("\x1f".join("" if p is None else str(p) for p in parts).encode("utf-8", "replace")).hexdigest()[:32]


def clean(s) -> str:
    """Text fit to store: no NUL (the database refuses it), no lone surrogates."""
    if not isinstance(s, str):
        s = "" if s is None else json.dumps(s, ensure_ascii=False)
    return s.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


def trim_output(s: str) -> str:
    s = clean(s)
    if len(s) <= OUTPUT_HEAD + OUTPUT_TAIL + 40:
        return s
    return s[:OUTPUT_HEAD] + f"\n… ({len(s) - OUTPUT_HEAD - OUTPUT_TAIL} characters left out) …\n" + s[-OUTPUT_TAIL:]


def words_of(content) -> str:
    """The text in a content field that may be a string or a list of parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content
                         if isinstance(p, dict) and isinstance(p.get("text"), str) and p.get("type") != "tool_result")
    return ""


def said_by_user(text: str) -> str:
    """What a person (or the parent agent) asked, without what the CLI put around it."""
    q = QUERY.findall(text)
    if q:
        return "\n".join(q).strip()
    return BOILER.sub("", REMINDER.sub("", text)).strip()


def command_of(name: str, args) -> str:
    """One line for a tool call: its name and what it was asked to do."""
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return clean(f"{name}: {args}")[:COMMAND_UP_TO]
    if isinstance(args, dict):
        for k in ("command", "cmd", "script", "query", "pattern", "file_path", "target_file", "path", "url", "prompt"):
            v = args.get(k)
            if isinstance(v, list):
                v = " ".join(str(x) for x in v)
            if isinstance(v, str) and v:
                rest = {a: b for a, b in args.items() if a != k and a not in ("description", "content", "new_string", "old_string")}
                extra = (" " + json.dumps(rest, ensure_ascii=False)) if rest and k not in ("command", "cmd", "script") else ""
                return clean(f"{name}: {v}{extra}")[:COMMAND_UP_TO]
    return clean(f"{name}: {json.dumps(args, ensure_ascii=False)}")[:COMMAND_UP_TO]


def msg(key, session, at, role, text="", command="", output="", folder="") -> dict:
    return {"key": key, "session": session, "at": at or None, "role": role, "text": clean(text)[:TEXT_UP_TO],
            "command": clean(command)[:COMMAND_UP_TO], "output": trim_output(output) if output else "", "folder": folder or ""}


# ---------------------------------------------------------------- claude

REBUILT_MARK = '"rebuiltFromCorpus":true'      # on every record of a thread re-made from the corpus


def claude_session(rel: str) -> tuple[str, str]:
    """(session a file belongs to, kind) from its path below the projects folder."""
    parts = rel.replace("\\", "/").split("/")
    stem = parts[-1].rsplit(".jsonl", 1)[0]
    if stem.startswith("agent-"):
        parent = next((p for p in reversed(parts[:-1]) if SESSION_ID.fullmatch(p)), "")
        return (f"{parent}:{stem}" if parent else stem), "subagent"
    return stem, "main"


def claude(lines, rel: str):
    """Messages of one Claude Code transcript. `lines` yields text lines."""
    session, kind = claude_session(rel)
    for line in lines:
        if not line.strip():
            continue
        if REBUILT_MARK in line:
            # a record that another tool rebuilt from a corpus so that a thread with no file
            # left could be resumed: a shortened rendering of what the store already holds
            continue
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        if r.get("type") == "summary" and r.get("summary"):
            yield {"title": clean(r["summary"])[:200], "session": session}
            continue
        uuid, typ = r.get("uuid"), r.get("type")
        if not uuid or typ not in ("user", "assistant"):
            continue
        sid = session
        if kind == "subagent" and ":" not in session and r.get("sessionId"):
            sid = f"{r['sessionId']}:{session}"
        m = r.get("message") if isinstance(r.get("message"), dict) else {}
        content, at, folder = m.get("content"), r.get("timestamp"), r.get("cwd") or ""
        if typ == "assistant":
            text = words_of(content)
            cmds = [command_of(p.get("name", "tool"), p.get("input")) for p in content or []
                    if isinstance(p, dict) and p.get("type") == "tool_use"] if isinstance(content, list) else []
            if text.strip() or cmds:
                yield msg(uuid, sid, at, "agent", text, "\n".join(cmds), "", folder)
            continue
        outs = []
        if isinstance(content, list):
            for p in content:
                if isinstance(p, dict) and p.get("type") == "tool_result":
                    outs.append(words_of(p.get("content")) if not isinstance(p.get("content"), str) else p["content"])
        text = said_by_user(words_of(content))
        if outs and not text:
            yield msg(uuid, sid, at, "tool", "", "", "\n".join(outs), folder)
        elif text or outs:
            role = "summary" if r.get("isCompactSummary") else "note" if r.get("isMeta") else "brief" if kind == "subagent" else "user"
            yield msg(uuid, sid, at, role, text, "", "\n".join(outs), folder)


# ---------------------------------------------------------------- codex

CODEX_SKIP = ("# AGENTS.md instructions", "<environment_context>", "<permissions instructions>", "<user_instructions>",
              "<turn_aborted>", "<skills_instructions>")


def _seconds(at: str):
    try:
        return datetime.datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _where(args) -> str:
    """The folder a command was run in, when the call names one: two calls of the same
    command in two folders are two different things."""
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return ""
    wd = args.get("workdir") or args.get("cwd") if isinstance(args, dict) else ""
    return f"  [in {wd}]" if isinstance(wd, str) and wd else ""


def codex(lines, rel: str, origin: dict | None = None):
    """Messages of one Codex rollout file.

    A file belongs to the session its first record names. A forked session's file begins
    with its parent's whole history, written again at the moment of the fork, the parent's
    own first record included: those are the parent's messages, not new ones. `origin`
    (made by `load.origin_of` from the parent's file) maps each of them to the parent's
    key and time, so that it is stored once and listed under both sessions.

    Every message carries `sig`: what it is, apart from when it was written."""
    found = SESSION_ID.findall(rel)
    session, folder, named = (found[-1] if found else rel), "", False
    calls: dict[str, dict] = {}
    times: dict[str, int] = {}
    n = 0

    copying, last = origin is not None, None

    def own(m: dict, sig: str) -> dict:
        m["sig"] = sig
        if copying:
            times[sig] = times.get(sig, 0) + 1
            was = origin.get((sig, times[sig]))
            if was:
                m["key"], m["at"], m["copy"] = was[0], was[1], True
        return m

    for line in lines:
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        n += 1
        at = r.get("timestamp")
        if copying and isinstance(at, str):
            # The parent's history is written in one burst. The first pause of a second
            # ends it: from there on every record is the fork's own, whatever it says.
            now = _seconds(at)
            copying = last is None or now is None or now - last <= 1.0
            last = now if now is not None else last
        p = r.get("payload") if isinstance(r.get("payload"), dict) else (r if "payload" not in r else {})
        typ = r.get("type")
        if typ == "session_meta" or (typ is None and p.get("id") and "cwd" in p):
            if not named:                      # a later one is the parent's, repeated by a fork
                session, folder, named = p.get("id") or session, p.get("cwd") or folder, True
                yield {"session": session, "folder": folder}
            continue
        if typ == "turn_context":
            folder = p.get("cwd") or folder
            continue
        if typ not in ("response_item", None, "message", "function_call", "function_call_output"):
            continue
        pt = p.get("type")
        when = at or f"{session}#{n}"
        if pt == "message":
            role = p.get("role")
            if role not in ("user", "assistant"):
                continue
            text = words_of(p.get("content"))
            if role == "user":
                if text.lstrip().startswith(CODEX_SKIP):
                    continue
                text = said_by_user(text)
            if text.strip():
                yield own(msg("x:" + _h(when, "message", role, text), session, at, "user" if role == "user" else "agent", text, folder=folder),
                          _h("m", role, text))
        elif pt in ("function_call", "custom_tool_call", "local_shell_call"):
            args = p.get("arguments") if pt == "function_call" else p.get("input") if pt == "custom_tool_call" else (p.get("action") or {})
            cmd = (command_of(p.get("name") or "shell", args) + _where(args))[:COMMAND_UP_TO]
            cid = p.get("call_id") or p.get("id")
            # A call has an id of its own: several calls of one command at one moment are
            # several messages, each with its own result, and a copy of a call is the call.
            m = own(msg("x:" + (_h("call", cid) if cid else _h(when, pt, cmd)), session, at, "agent", "", cmd, "", folder),
                    _h("c", cid) if cid else _h("c", cmd))
            if cid:
                if len(calls) > 400:
                    for old in list(calls)[:200]:
                        yield calls.pop(old)
                calls[cid] = m
            else:
                yield m
        elif pt in ("function_call_output", "custom_tool_call_output", "local_shell_call_output"):
            out = p.get("output")
            if isinstance(out, str) and out.startswith("{"):
                try:
                    j = json.loads(out)
                    out = j.get("output", out) if isinstance(j, dict) else out
                except ValueError:
                    pass
            out = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
            m = calls.pop(p.get("call_id"), None)
            if m and m.get("copy") and not copying:
                yield m                                 # the parent's call; what the fork got back for it is the fork's own
                m = None
            if m:
                m["output"] = trim_output(out)
                yield m
            elif out.strip():
                yield own(msg("x:" + _h(when, pt, out[:4000]), session, at, "tool", "", "", out, folder), _h("o", out[:4000]))
    yield from calls.values()


# ---------------------------------------------------------------- grok

def grok_session(rel: str) -> tuple[str, str]:
    """(session, folder it ran in) from a path like <encoded folder>/<session>/chat_history.jsonl."""
    parts = rel.replace("\\", "/").split("/")
    return (parts[-2] if len(parts) >= 2 else rel), (urllib.parse.unquote(parts[-3]) if len(parts) >= 3 else "")


def grok(lines, rel: str, started: str = ""):
    """Messages of one Grok session. The CLI records no time per message: the day the
    session names at its start is used for all of them, and the order in the file is kept.
    A message read before the day is known carries no time."""
    session, folder = grok_session(rel)
    seen: dict[str, int] = {}
    calls: dict[str, dict] = {}

    def key(role, body):
        h = _h(role, body)
        seen[h] = seen.get(h, 0) + 1
        return "g:" + _h(session, role, body, seen[h])

    for line in lines:
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        typ = r.get("type")
        if typ == "user":
            raw = words_of(r.get("content"))
            if not started:
                day = TODAY.search(raw)
                started = day.group(1) + "T00:00:00+00:00" if day else started
            text = said_by_user(raw)
            if text:
                yield msg(key("user", text), session, started, "user", text, folder=folder)
        elif typ == "assistant":
            text = words_of(r.get("content"))
            cmds = []
            for c in r.get("tool_calls") or []:
                if isinstance(c, dict):
                    cmds.append((c.get("id"), command_of(c.get("name") or "tool", c.get("arguments"))))
            if text.strip() or not cmds:
                if text.strip():
                    yield msg(key("agent", text), session, started, "agent", text, folder=folder)
            for cid, cmd in cmds:
                m = msg(key("call", cmd), session, started, "agent", "", cmd, "", folder)
                if cid:
                    calls[cid] = m
                else:
                    yield m
        elif typ == "tool_result":
            out = words_of(r.get("content")) if not isinstance(r.get("content"), str) else r["content"]
            m = calls.pop(r.get("tool_call_id"), None)
            if m:
                m["output"] = trim_output(out)
                yield m
            elif out.strip():
                yield msg(key("tool", out[:4000]), session, started, "tool", "", "", out, folder)
        elif typ == "backend_tool_call":
            kind = r.get("kind") if isinstance(r.get("kind"), dict) else {}
            act = kind.get("action") if isinstance(kind.get("action"), dict) else {}
            cmd = clean(f"{kind.get('tool_type', 'tool')}: {act.get('query') or act.get('url') or json.dumps(act, ensure_ascii=False)[:400]}")
            yield msg(key("call", cmd), session, started, "agent", "", cmd, "", folder)
    yield from calls.values()


PARSERS = {"claude": claude, "codex": codex, "grok": grok}


def is_digest(first_user_text: str) -> bool:
    return bool(DIGEST.match(first_user_text or ""))
