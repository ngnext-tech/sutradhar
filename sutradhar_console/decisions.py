# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What an answer from the owner does to a ticket. One definition, used by the main
console (which stores it at once) and the standby console (which queues it)."""
from __future__ import annotations

import datetime as dt


# What the record holds when he closes a ticket with a tap and no words of his own.
ANSWER_STEP = "Act on the owner's answer of "      # how the step an answer leaves begins
CLOSING_WORDS = {"done": "Closed as done, with no words added.", "drop": "Closed as not needed, with no words added."}
# What the record holds when he starts a ticket his agents hold with a tap and no words of his own (1.0.2).
START_WORDS = "Start it now: tapped, with no words added."


def owner_change(fields: dict, action: str, text: str, today: str | None = None, later_days: int = 7) -> tuple[str, dict]:
    """(event kind, payload) for the owner's answer, in the owner's words. ValueError
    carries a sentence fit to show."""
    text = text.strip()
    # Later (1.0.1): off his list for some days with one tap, and back by itself. Nothing else about the ticket
    # changes: it still waits on him. "back" brings it back at once.
    if action in ("later", "back"):
        if fields.get("status") != "waiting-owner":
            raise ValueError("Only a ticket that waits on you can be put off or brought back.")
        if action == "back":
            return "ticket.changed", {"set": {"later_until": ""}, "note": text or "Brought back to the list."}
        day = (dt.date.fromisoformat(today) if today else dt.date.today()) + dt.timedelta(days=max(1, int(later_days or 7)))
        return "ticket.changed", {"set": {"later_until": day.isoformat()},
                                  "note": text or f"Put off until {day.isoformat()}; it comes back to the list by itself then."}
    if action == "start":
        # His word on a ticket his agents hold (1.0.2): it is sent on to an agent as an answer is. The next step
        # stays as written: it is what he asks to have done. With no words it is a start and nothing more, and
        # the record says so.
        if fields.get("status") not in ("open", "waiting-outside"):
            raise ValueError("Only a ticket your agents hold can be started. This one is not with them now: reload the page.")
        # The day he started it is what changes (`started`; a change must set something); the status and who it waits
        # on are set only where they change, so on a ticket that is already theirs the record shows his words and the day.
        change = {"started": today or dt.date.today().isoformat(),
                  **({"status": "open"} if fields.get("status") != "open" else {}),
                  **({"waiting_on": ""} if fields.get("waiting_on") else {})}
        return "ticket.changed", {"set": change, "note": text or START_WORDS, "via": "answer",
                                  **({} if text else {"start": True})}
    if not text and action in CLOSING_WORDS:
        text = CLOSING_WORDS[action]            # closing needs no words (0.9.99): the record says which button it was
    if not text:
        raise ValueError("Say something first: the answer is recorded in your words.")
    today = today or dt.date.today().isoformat()
    ev = list(fields.get("evidence") or [])
    if action == "note":
        return "ticket.note", {"text": text}
    if action == "answer":
        change = {"status": "open", "waiting_on": "",
                  "next_step": f"{ANSWER_STEP}{today}; it is in the log."}
        if fields.get("step_before"):
            change["step_before"] = ""      # a step kept for the card of a review is older than this answer (1.1.0)
        if fields.get("choices"):
            change["choices"] = ""          # the fixed answers were for the question he has now answered (1.0.1)
        if fields.get("later_until"):
            change["later_until"] = ""      # answered: it is no longer put off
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
