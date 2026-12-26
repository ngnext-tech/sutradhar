# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A run he can speak to while it works (docs/LIVE.md): the one place that drives a model CLI through its streaming input.

The official claude CLI takes further messages on its standard input while it works, and repeats each one back when it
puts it into its conversation: that is how it is known to have been read, and nothing less is taken for it. A step that is
running goes on to its end; the next one may start before his words are read (the console holds back what matters:
hearing.unread). The one-shot way (adapters.run_claude) stays for every other tool, and is the way back."""
from __future__ import annotations

import json
import re
import subprocess
import threading
import time
import uuid

from . import adapters
from .client import ApiError, Offline

ASK_EVERY = 1.5             # seconds between two asks of the console whether he has written
RULE = """## He may write to you while you work

This run is live: what the owner writes in this thread reaches you as a message that begins "[From the owner, while you work: ID]". Read it before your next step, and look back at what you have already done in its light.
- A correction, an addition or a question about this work: follow it now, in this run. What he said later stands over what he said before.
- Something else that you can answer in a line or two: answer it in your final answer.
- Something else that is work of its own: do not start it; it gets a turn of its own after this one.
- It never approves a step that waits for his yes, and never lets you do more than this run may do.
Answer his words in your final answer too. End that answer, after everything else, with one line for each such message, exactly:
WORDS ID: done | needs you | not mine - a few words on what became of it
"done" only when it is done, "needs you" when you ask him something about it, "not mine" when it needs a turn of its own."""
SAID = re.compile(r"^[ \t>*`-]*WORDS\s+([0-9a-f]{8})[0-9a-f-]*`?\s*:\s*(done|needs you|not mine)\b[ \t]*[-–—:.]*[ \t]*(.*?)[ \t*`]*$", re.I | re.M)


def told(word: dict) -> str:
    """One message of his as the run is given it: his own words, whole."""
    text = str(word.get("text") or "")
    try:
        d = json.loads(text)
        text = str(d["text"]) if isinstance(d, dict) and "text" in d else text
    except ValueError:
        pass
    return f"[From the owner, while you work: {str(word['id'])[:8]}]\n\n{text}"


def accounts(text: str, given: list[str]) -> tuple[str, dict]:
    """The run's answer without its closing lines, and what those say became of each message it was given. A line that
    names no message it was given says nothing."""
    said = {}
    for m in SAID.finditer(text or ""):
        whole = next((g for g in given if g.startswith(m.group(1).lower())), None)
        if whole:
            said[whole] = {"state": m.group(2).lower(), "said": m.group(3).strip()}
    return re.sub(r"\n{3,}", "\n\n", SAID.sub("", text or "")).strip(), said


def step_words(part: dict) -> str:
    """A step in a few words: the tool, and its description, file or pattern. Never a command, an address or a prompt."""
    inp = part.get("input") if isinstance(part.get("input"), dict) else {}
    what = next((str(inp[k]) for k in ("description", "file_path", "path", "pattern") if inp.get(k)), "")
    return " ".join((f"{part.get('name') or 'a tool'}: {what}" if what else str(part.get("name") or "a tool")).split())[:160]


class Line:
    """What the driver asks of the console for one run. A console that is away for a while is no reason to stop the work:
    what he writes meanwhile waits in his thread, and is given when it is back, or has its own turn."""

    def __init__(self, api, jid: str, run: str, log=lambda s: None):
        self.api, self.jid, self.run, self.log, self.now = api, jid, run, log, ""

    def words(self, taken: list[str], closing: bool = False) -> dict | None:
        try:
            return self.api.call("POST", f"/api/jobs/{self.jid}/words", {"run": self.run, "taken": taken, "closing": closing})
        except (ApiError, Offline):
            return None

    def step(self, text: str) -> None:
        self.now = text
        try:
            self.api.call("POST", f"/api/jobs/{self.jid}/steps", {"run": self.run, "steps": [text]})
        except (ApiError, Offline):
            pass


def run_claude(line: Line):
    """The adapter of a live claude run, with the console to ask. Called as any adapter is."""
    def go(profile, prompt: str, cwd: str, env: dict, timeout: int) -> adapters.Result:
        sid, argv, prompt = adapters.claude_argv(profile, prompt, env)
        argv = [a for a in argv if a != "json"]
        argv[argv.index("--output-format") + 1:argv.index("--output-format") + 1] = ["stream-json", "--input-format", "stream-json", "--verbose", "--replay-user-messages"]
        code, out, err, answers, given = drive(argv, f"{prompt}\n\n{RULE}", cwd, env, timeout, line)
        res = adapters.claude_result(cwd, sid, env, code, out, err)
        text, said = accounts("\n\n".join(answers) if len(answers) > 1 else res.text, given)
        res.text = text
        res.words = said
        return res
    return go


def drive(argv: list[str], prompt: str, cwd: str, env: dict, timeout: int, line: Line) -> tuple[int, str, str, list[str], list[str]]:
    """Runs the CLI with its input held open. (exit code, its records as one JSON list, stderr, each answer it gave, the
    messages it took in.)"""
    records, answers, taken, waiting = [], [], [], {}
    err: list[str] = []
    lock, ended, busy = threading.Lock(), threading.Event(), threading.Event()
    busy.set()
    state = {"cut": 0, "cut_for": set()}        # interrupts sent whose end has not come yet; the messages they were for

    def session(p: subprocess.Popen) -> None:
        def send(o: dict) -> bool:
            try:
                with lock:
                    p.stdin.write(json.dumps(o) + "\n")
                    p.stdin.flush()
                return True
            except (OSError, ValueError):
                return False

        def say(text: str, mid: str = "") -> bool:
            return send({"type": "user", "message": {"role": "user", "content": text}, "uuid": mid or str(uuid.uuid4())})

        def ask(closing: bool = False) -> dict | None:
            got = line.words(list(taken), closing)
            for w in (got or {}).get("words") or []:
                waiting[str(w["id"])[:8]] = str(w["id"])
                busy.set()
                say(told(w), str(w["id"]))
            new = set(waiting.values()) - state["cut_for"]
            if (got or {}).get("interrupt") and new:        # once for what waits now: a second one would cut off the reading of it
                state["cut_for"] |= new
                state["cut"] += 1
                line.log("he asked to be read now: the running command is interrupted")
                send({"type": "control_request", "request_id": f"now-{len(taken)}", "request": {"subtype": "interrupt"}})
            return got

        def listen() -> None:               # he may write at any time
            while not ended.wait(ASK_EVERY):
                if busy.is_set():
                    ask()
        threading.Thread(target=lambda: err.extend(p.stderr), daemon=True).start()
        say(prompt)
        threading.Thread(target=listen, daemon=True).start()
        for raw in p.stdout:
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            kind = d.get("type")
            if kind in ("result", "rate_limit_event") or (kind == "system" and d.get("subtype") == "init"):
                records.append(d)
            content = (d.get("message") or {}).get("content") if isinstance(d.get("message"), dict) else None
            if kind == "assistant" and isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "tool_use":
                        line.step(step_words(part))
            if kind == "user" and "tool_result" not in json.dumps(content)[:200]:
                for short, mid in list(waiting.items()):
                    if f"[From the owner, while you work: {short}]" in json.dumps(content):
                        waiting.pop(short)
                        taken.append(mid)
                        line.step("Read what you wrote")
            if kind == "result":
                text = str(d.get("result") or "").strip()
                if text and not d.get("is_error"):
                    answers.append(text)
                if d.get("is_error") and state["cut"]:      # the end of what was interrupted, not of the run
                    state["cut"] -= 1
                    if not waiting:                         # it had just taken his words in when it was cut off
                        say("Go on now, from what the owner has just written to you.")
                    continue
                if d.get("is_error") and not waiting:
                    break
                if waiting:
                    continue                # his words come next, in the same session
                busy.clear()
                tries = 0
                while True:                 # nothing more may come before the run is let end
                    got = ask(closing=True)
                    if got is not None and (got.get("closed") or got.get("words")):
                        break
                    tries += 1
                    if tries > 20:          # the console is away: his words have turns of their own
                        break
                    time.sleep(0.5)
                if not waiting:
                    break
        ended.set()
        try:
            p.stdin.close()
        except OSError:
            pass
    code, more = adapters.run_session(argv, cwd, env, timeout, session)
    return code, json.dumps(records), "".join(err) + more, answers, taken
