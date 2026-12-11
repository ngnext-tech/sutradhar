# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What an answer from the owner does to a ticket. One definition, used by the main
console (which stores it at once) and the standby console (which queues it)."""
from __future__ import annotations

import datetime as dt


def owner_change(fields: dict, action: str, text: str, today: str | None = None) -> tuple[str, dict]:
    """(event kind, payload) for the owner's answer, in the owner's words. ValueError
    carries a sentence fit to show."""
    text = text.strip()
    if not text:
        raise ValueError("Say something first: the answer is recorded in your words.")
    today = today or dt.date.today().isoformat()
    ev = list(fields.get("evidence") or [])
    if action == "note":
        return "ticket.note", {"text": text}
    if action == "answer":
        change = {"status": "open", "waiting_on": "",
                  "next_step": f"Act on the owner's answer of {today}; it is in the log."}
        # Given with the Answer button: the console that stores it sends it on to an agent (a reply bound in a chat
        # already has its own turn, and is recorded straight, never through the relay that reads this mark).
        return "ticket.changed", {"set": change, "note": text, "via": "answer"}
    elif action == "done":
        change = {"status": "done", "waiting_on": "",
                  "evidence": ev + [f"owner said it is done, {today}: {text}"]}
    elif action == "drop":
        change = {"status": "dropped", "waiting_on": "",
                  "evidence": ev + [f"dropped by the owner, {today}: {text}"]}
    else:
        raise ValueError("unknown action")
    return "ticket.changed", {"set": change, "note": text}
