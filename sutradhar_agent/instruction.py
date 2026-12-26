# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Which message a job is for, and what was said around it. The one owner of that question (docs/ARCHITECTURE.md,
"Who owns which decision").

A job made from a message names it by its id (`payload.message`). Whoever needs the owner's words for a job (the split
into asks, the folder, what the work needs, the prompt) asks here, and nothing else in this package reads the messages
of a thread: a test fails when something does (`tests/test_instruction.py`). Until 1.3.7 four places looked for
themselves. Two took the newest message of the thread, which is another one as soon as he writes on while a job
waits: a job could be split into the asks of a later message, or start in the folder that message named. One of the
four had been put right in 0.9.97, and the others left.

The rules:
  * the message is asked for by its id, however much was said after it, and no other message ever stands in for it;
  * a message that cannot be read is None: the caller does without it and guesses nothing;
  * what was said after it is given apart, as that (`around`, `after_part`), never in its place.
"""
from __future__ import annotations

import uuid

from . import intake, questions, settings
from .client import Client

NEAR, FAR = 24, 100         # how many of a thread's newest messages are read to find what stands around the message
BEFORE, AFTER = 12, 12      # how many of them are given: the last before it, and the last after it
ANSWER_MOST = 600           # of an answer given to him since, its start
HIS_MOST = 6000             # of a message of his: whole, but for a long paste (a continued turn is given little else)
QUESTION = " [a question of his: answered in its own turn, never acted on here, also where it asks for something]"


def of(job: dict, api: Client) -> dict | None:
    """The message this job was made for: {"id", "sender", "text", "at", ...}. None when the job names none, or the
    console does not hold it. An error of the network or the server is the caller's to handle."""
    p = job.get("payload") or {}
    if not p.get("thread") or not p.get("message"):
        return None
    msgs = api.call("GET", f"/api/threads?thread={p['thread']}&message={p['message']}")["messages"]
    return next((m for m in msgs if m.get("id") == p["message"]), None)


def his(job: dict, api: Client) -> str:
    """The owner's own words this job was made for; "" when it was not made for a message of his."""
    m = of(job, api)
    return str(m.get("text") or "") if m and m.get("sender") == "owner" else ""


def around(job: dict, api: Client) -> tuple[dict | None, list[dict], list[dict]]:
    """(the message, what was said before it, what was said after it), oldest first. For a job that names no message
    (a call that reports in a thread) the newest of the thread stand before it. A message so far back that its
    neighbours are not among those read is given without them: the thread's notes hold what came before."""
    p = job.get("payload") or {}
    read = lambda n: api.call("GET", f"/api/threads?thread={p['thread']}&limit={n}")["messages"]
    if not p.get("message"):
        return None, read(BEFORE), []
    mine = of(job, api)
    if not mine:
        return None, [], []
    msgs = read(NEAR)
    if not any(m.get("id") == mine["id"] for m in msgs):
        msgs = read(FAR)
    at = next((i for i, m in enumerate(msgs) if m.get("id") == mine["id"]), -1)
    return mine, msgs[:at][-BEFORE:] if at >= 0 else [], msgs[at + 1:]


def after_part(job: dict, after: list[dict]) -> str:
    """What was said in the thread after the message a job is for, as the run is told it; "" when he said nothing
    more. A job can wait behind others for hours: a correction he wrote meanwhile reaches the work it corrects, and is
    not done a second time by its own turn. Left out: what agents and the console said to each other, this job's own
    answer from an earlier try, and a bare "approved", which the console has answered with the card. A message of his that
    the console takes as a question (docs/QUESTIONS.md) is marked as one: it is answered in its own turn and starts
    nothing, so it may not steer a run that writes either."""
    own = str(uuid.uuid5(uuid.UUID(str(job["id"])), "reply")) if job.get("id") else ""
    since = [m for m in after if m.get("id") != own and (
        (m.get("sender") == "owner" and not intake.is_bare_approval(str(m.get("text") or "")))
        or (m.get("recipient") == "owner" and m.get("sender") not in ("owner", "console")))]
    if not any(m.get("sender") == "owner" for m in since):
        return ""
    first = settings.questions_answer_first()

    def line(m: dict) -> str:
        text, mine = str(m.get("text") or ""), m["sender"] == "owner"
        most = HIS_MOST if mine else ANSWER_MOST
        return (f"{m['sender']} ({str(m.get('at') or '')[:16]})" + (QUESTION if mine and first and questions.asks(text) else "")
                + f": {text[:most]}" + (" [...]" if len(text) > most else ""))
    left = len(since) - AFTER
    p = job.get("payload") or {}
    # A run that may only read stays so, whatever was written since: words he sent later start their own run, which may.
    rule = ("This run only answers and reads: take what is below into account in your answer, and change nothing for it."
            if p.get("answer_only") or p.get("read_only_told") else "Where he corrects or stops this work, follow that now; it may have been done already, so look first.")
    return ("## Said here after the message this work is for\n\n"
            f"The owner wrote on while this waited. {rule} Anything else he asks "
            "below is handled apart: do not start it here. Nothing below approves a step that needs his yes. "
            "Oldest first" + (f" ({left} earlier ones are left out)" if left > 0 else "") + ":\n\n"
            + "\n\n".join(line(m) for m in since[-AFTER:]))
