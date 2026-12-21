#!/usr/bin/env python3
# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Fill an empty installation with made-up content: a demo, or a console to try a release on.

    python tools/seed_demo.py

Reads what every other program reads: NG_NEXT_SUTRADHAR_DATA (the data folder; the agents' profiles are written
there), NG_NEXT_SUTRADHAR_KEYS (where the console's and the owner's keys are; the agents' keys are made there),
NG_NEXT_SUTRADHAR_DB and where the database is. Run it on the machine that holds the database, after the console has
been installed (`python -m sutradhar_db init`, the writers `console` and `owner`), as a user who may administer the
database: it registers the agents as writers.

Everything it writes goes the way the console's own writes go: each ticket event and each message is signed by the
writer it names and stored through the database's own functions, so the ledger verifies afterwards
(`python -m sutradhar_db verify --as console`). Nothing in it is real: no person, client, machine or address.

It refuses a database that already holds a ticket. It starts no work: no job is queued, so no runner has anything
to take and no model is called.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from psycopg.types.json import Jsonb                                    # noqa: E402

from sutradhar_agent import gate                                        # noqa: E402
from sutradhar_db import signing, store                                 # noqa: E402

RUNNER = "runner-demo"

# name, title, chief, the areas it works in, what it is told
AGENTS = [
    ("asha", "Chief: understands a request, says where it belongs, hands it on", True, [],
     "You are the first to read what the owner asks. Say what you understood, then hand the work to the agent it belongs to."),
    ("bodhi", "Builds and changes the shop's website", False, ["website", "engineering"],
     "You build and change the website. Show what changed and how you checked it."),
    ("cyra", "Finds things out and writes them up with their sources", False, ["research"],
     "You find things out. Every claim carries where it came from."),
    ("dax", "Keeps the servers, backups and bills in order", False, ["operations", "billing"],
     "You keep the machines running. Nothing that changes production runs without the owner's word."),
    ("esme", "Writes the newsletter and the product pages", False, ["writing"],
     "You write for customers, in plain words."),
    ("reviewer", "Reads what is about to go out before the owner is asked", False, [],
     "You read what another agent is about to send out and say what is wrong with it, or that nothing is."),
]

# who raised it, its area, its status, urgent, days ago, the title, what is asked, then what its worker set on it
TICKETS = [
    ("owner", "website", "waiting-owner", True, 1, "Pick the day the spring catalogue goes live",
     "Which day does the spring catalogue go live?",
     {"next_step": "Name the day. The page is built and checked; it goes live the morning you name.",
      "choices": ["Monday", "Thursday", "Not yet"], "asker": "bodhi",
      "brief": {"what": "The spring catalogue page is finished and waits for a day to go live.",
                "how": "You asked for it two weeks ago; bodhi built it and the reviewer read it.",
                "yes": "On the morning you name, the page replaces the winter one and the newsletter points at it.",
                "no": "The winter page stays. Nothing else changes."}}),
    ("dax", "billing", "waiting-owner", False, 3, "The hosting bill went up by a third",
     "Keep the larger server, or go back to the smaller one?",
     {"next_step": "Say which. The larger one costs 40 more a month; the smaller one was full twice in March.",
      "choices": ["Keep the larger", "Go back"], "asker": "dax",
      "proposal": {"outcome": "answer", "answer": "Keep the larger",
                   "reason": "The smaller server ran out of room twice last month; the larger one costs less than one lost afternoon of orders."},
      "brief": {"what": "The monthly hosting bill rose from 120 to 160 because the server was made larger in March.",
                "how": "dax made it larger after the shop was slow on two Saturdays, and put the question to you.",
                "yes": "The larger server stays and the bill stays at 160.",
                "no": "dax moves the shop back in a quiet hour; a slow Saturday is possible again."}}),
    ("cyra", "research", "waiting-owner", False, 2, "Three couriers compared for parcels abroad",
     "Which courier do we offer for parcels abroad?",
     {"next_step": "Choose one of the three in the write-up, or ask for a fourth.", "asker": "cyra",
      "brief": {"what": "A comparison of three couriers for parcels to other countries: price, days, what happens to a lost parcel.",
                "how": "You asked after two customers abroad wrote in. cyra read each courier's own price list.",
                "yes": "The courier you name is added to the checkout by bodhi.",
                "no": "Parcels abroad stay off the checkout."}}),
    ("esme", "writing", "waiting-owner", False, 0, "April newsletter is ready to read",
     "Read the April newsletter and say whether it may go out.",
     {"next_step": "Read the draft. It goes to nobody until you say so.", "asker": "esme",
      "proposal": {"outcome": "agent", "reason": "The reviewer found one wrong price in the third paragraph; it should be corrected before you read it.",
                   "next_step": "Correct the price of the gardening set in the third paragraph, then put the draft back."}}),
    ("owner", "operations", "waiting-owner", False, 6, "Old backups fill the disk",
     "May the backups older than ninety days be removed?",
     {"next_step": "Say yes or no. Nothing is removed without your word.", "choices": ["Yes, remove them", "Keep them"], "asker": "dax"}),
    ("bodhi", "engineering", "waiting-owner", False, 4, "The search box finds nothing for words with accents",
     "Fix now, or with the next larger change?",
     {"next_step": "Say when. The fix is small; it touches the search that every page uses.", "asker": "bodhi",
      "proposal": {"outcome": "done", "reason": "The fix went out with last week's change and the search now finds accented words; this can be closed."}}),
    ("owner", "website", "open", False, 5, "Photos on the product pages load slowly on a phone",
     "Make the product photos load quickly on a phone.", {"next_step": "bodhi measures the five slowest pages and makes their photos smaller."}),
    ("asha", "website", "open", False, 2, "A page for returns and refunds",
     "Write and build a page that says how a return works.", {"next_step": "esme writes the words; bodhi builds the page after."}),
    ("dax", "operations", "open", True, 0, "The nightly backup did not run last night",
     "Find out why the nightly backup did not run and make it run.", {"next_step": "dax reads the backup's own log and runs it by hand."}),
    ("cyra", "research", "open", False, 8, "What customers ask most before they buy",
     "Read the last three months of questions and say what comes up most.", {"next_step": "cyra groups the questions and counts each group."}),
    ("esme", "writing", "open", False, 1, "Product pages for the six new garden tools",
     "Write the product pages for the six new garden tools.", {"next_step": "esme writes three today and three tomorrow."}),
    ("bodhi", "engineering", "open", False, 3, "Tidy the checkout's error messages",
     "Say in plain words what went wrong when a payment is refused.", {"next_step": "bodhi lists every message the checkout can show."}),
    ("owner", "billing", "waiting-outside", False, 9, "Refund from the card processor for the double charge",
     "Get the double charge of March refunded.", {"next_step": "Waits for the card processor's answer; dax looks again on Friday.", "waiting_on": "the card processor"}),
    ("dax", "operations", "waiting-outside", False, 12, "New certificate for the shop's address",
     "Renew the certificate before it runs out.", {"next_step": "Waits for the certificate authority to confirm the address.", "waiting_on": "the certificate authority"}),
    ("cyra", "research", "waiting-outside", False, 7, "Quote from the box supplier",
     "Get a price for boxes in two new sizes.", {"next_step": "Waits for the supplier's quote, asked for last week.", "waiting_on": "the box supplier"}),
    ("owner", "website", "done", False, 20, "A banner for the winter sale",
     "Put a banner for the winter sale on the first page.", {"evidence": ["The banner stood on the first page from the first to the last day of the sale."]}),
    ("bodhi", "engineering", "done", False, 15, "The basket forgot its contents after sign-in",
     "Keep the basket when a customer signs in.", {"evidence": ["A test signs in with three things in the basket and finds all three after."]}),
    ("esme", "writing", "done", False, 30, "March newsletter",
     "Write and send the March newsletter.", {"evidence": ["Sent on the first Tuesday of March, after the owner read it."]}),
    ("dax", "operations", "done", False, 25, "Move the backups to a second disk",
     "Keep the nightly backups on a disk other than the shop's own.", {"evidence": ["The last fourteen nightly backups are on the second disk; one was restored as a test."]}),
    ("owner", "research", "dropped", False, 40, "A loyalty card for regular customers",
     "Look into a loyalty card.", {"evidence": ["Dropped by the owner: not this year."]}),
    ("cyra", "billing", "dropped", False, 35, "A second payment provider",
     "Compare a second payment provider.", {"evidence": ["Dropped: the present provider lowered its fee."]}),
]

# The owner's talk with the chief: (who says it, to whom, the words). What agents tell each other stands folded in the thread.
CHIEF_TALK = [
    ("owner", "asha", "The spring catalogue should be up before the newsletter goes out. Who has it?"),
    ("asha", "owner", "bodhi has the page and esme the newsletter. I have told both that the page comes first. bodhi says the page is built and waits only for the day you name."),
    ("asha", "bodhi", "The owner wants the catalogue page live before the newsletter. Say when it is ready to go."),
    ("bodhi", "asha", "Ready now. It needs only the day. I have put that question on his list."),
    ("asha", "esme", "Hold the April newsletter until the catalogue page is live; its first link points there."),
    ("esme", "asha", "Held. The draft is with the reviewer."),
    ("owner", "asha", "Good. And the backup that did not run?"),
    ("asha", "owner", "dax is on it since this morning. He ran it by hand and it finished; he is reading why the timer did not start it. Nothing was lost."),
    ("console", "owner", "Handed to dax: find out why the nightly backup did not run."),
    ("owner", "asha", "Tell me when he knows."),
    ("asha", "owner", "I will. He has until this evening; if it is the full disk, your answer on the old backups decides it."),
]

SHORT_TALKS = {
    "cyra": [("owner", "cyra", "Did any of the three couriers say what happens to a lost parcel?"),
             ("cyra", "owner", "All three do. Two pay the value up to a limit; one pays only the postage. It is in the last table of the write-up, with each courier's own page as its source.")],
    "dax": [("owner", "dax", "Is the larger server really needed every day?"),
            ("dax", "owner", "Not every day. It was full on two Saturdays in March and close on a third. On weekdays the smaller one would do."),
            ("dax", "asha", "The backup ran by hand in eleven minutes. The timer was switched off by last week's update; I have switched it on again and will watch tonight's run.")],
    "esme": [("esme", "owner", "The April newsletter is drafted. The reviewer found one wrong price; I am correcting it before you read it."),
             ("owner", "esme", "Keep it short this time.")],
}

NAMED = ("Spring catalogue page", [
    ("owner", "bodhi", "Show me the catalogue page on a phone before it goes live."),
    ("bodhi", "owner", "It is on the trial address now. The photos are a third of their old size and the first screen shows in under two seconds on a slow connection."),
    ("owner", "bodhi", "The headline is too long on a small screen."),
    ("bodhi", "owner", "Shortened to four words. It fits on one line on the smallest phone I can test."),
])

# who asks, the command, the folder, why: two requests for the owner's yes
CARDS = [("bodhi", "rm -rf site/build", "site", "The old build of the catalogue page is in the way of the new one."),
         ("dax", "sudo systemctl restart shop-web", "", "The shop's web service must start again to read the new certificate.")]

LONG = 150      # the messages of the long thread: more than two pages of the console's sixty


def long_talk() -> list[tuple]:
    """A long piece of work between the owner and the builder, step by step, with the builder's notes to the chief between."""
    steps = ["read the old catalogue", "listed its 48 products", "matched each to a photo", "found 3 photos missing",
             "asked esme for the 3 texts", "built the grid", "made it fit a phone", "added the prices",
             "checked every price against the price list", "found 2 prices that differed", "corrected both",
             "added the search", "checked the search with accented words", "made the photos smaller",
             "measured the page on a slow connection"]
    out = []
    for i in range(LONG // 2):
        step = steps[i % len(steps)]
        if i % 5 == 0:
            out.append(("owner", "bodhi", f"How far is the catalogue? (question {i // 5 + 1})"))
        else:
            out.append(("bodhi", "asha", f"Catalogue, note {i + 1} for the chief: {step}."))
        out.append(("bodhi", "owner", f"Catalogue, step {i + 1}: {step}. Done and checked."))
    return out[:LONG]


def writer_for(name: str, db: str) -> signing.Writer:
    """A writer's own key, made here if it has none, and recorded in the database (no login: it writes through the console)."""
    try:
        w = signing.load_writer(name)
    except FileNotFoundError:
        w = signing.create_writer(name, with_login=False)
    store.register_writer(db, w.name, w.key_id, w.public_bytes, "script" if name.startswith("runner-") else "agent")
    return w


def profile_text(name: str, title: str, chief: bool, lanes: list, brief: str) -> str:
    head = [f"name: {name}", f'title: "{title}"', "cli: claude", f"runner: {RUNNER}"]
    if chief:
        head.append("chief: true")
    if lanes:
        head.append("lanes: [" + ", ".join(f'"{x}"' for x in lanes) + "]")
    return "---\n" + "\n".join(head) + "\n---\n" + brief + "\n"


def seed(db: str | None = None, say=print) -> dict:
    db = db or store.default_db()
    data = os.environ.get("NG_NEXT_SUTRADHAR_DATA")
    if not data:
        raise SystemExit("NG_NEXT_SUTRADHAR_DATA is not set: the data folder the agents' profiles are written to")
    console, owner = signing.load_writer("console"), signing.load_writer("owner")
    with store.connect(console, db) as c:
        if c.execute("select count(*) as n from tickets").fetchone()["n"]:
            raise SystemExit(f"database {db} already holds tickets: the demo is only written into an empty installation")
    who = {"owner": owner, "console": console, RUNNER: writer_for(RUNNER, db)}
    agents = Path(data) / "agents"
    agents.mkdir(parents=True, exist_ok=True)
    for name, title, chief, lanes, brief in AGENTS:
        who[name] = writer_for(name, db)
        (agents / f"{name}.md").write_text(profile_text(name, title, chief, lanes, brief), encoding="utf-8")
    now = dt.datetime.now(dt.timezone.utc)
    n = {"agents": len(AGENTS), "tickets": 0, "events": 0, "messages": 0, "threads": 0, "cards": 0}

    def event(c, w, tid, kind, payload, at):
        body = signing.make_body(w.name, tid, kind, payload, None, at)
        store.relay_event(c, body, w.sign(body), w.key_id)
        n["events"] += 1

    def tell(c, sender, recipient, thread, text, at):
        w = who[sender]
        body = signing.make_message(w.name, recipient, thread, text, "", None, at)
        store.post_message(c, body, w.sign(body), w.key_id)
        n["messages"] += 1

    # One statement, one transaction: a message is stamped with its transaction's time, and a thread is read in that order.
    with store.connect(console, db) as c:
        c.autocommit = True
        for raised, lane, status, urgent, days, title, ask, more in TICKETS:
            more = dict(more)
            asker = more.pop("asker", "")
            tid = store.next_ticket_id(c)
            made = now - dt.timedelta(days=days, hours=3)
            fields = {"id": tid, "title": title, "status": "open", "lane": lane, "asked": made.date().isoformat(),
                      "source": "demo", "ask": ask, "done_means": "The owner says it is as he wanted it.",
                      "next_step": "Waits for an agent to take it up.", "waiting_on": "", "due": "", "evidence": []}
            if urgent:
                fields["priority"] = "urgent"
            event(c, who[raised], tid, "ticket.created", {"fields": fields}, made)
            worker = asker or next((a[0] for a in AGENTS if lane in a[3]), "asha")
            event(c, who[worker], tid, "ticket.note", {"text": f"Taken up. {more.get('next_step') or 'Work has begun.'}"},
                  made + dt.timedelta(hours=1))
            change = dict(more)
            if status != "open":
                change["status"] = status
            if status == "waiting-owner":
                change["waiting_on"] = "owner"
            if status in ("done", "dropped"):
                change["next_step"] = ""
            if change:      # a ticket is dropped by the owner; everything else is set by the agent that worked it
                event(c, owner if status == "dropped" else who[worker], tid, "ticket.changed", {"set": change},
                      made + dt.timedelta(hours=2))
            n["tickets"] += 1

        at = now - dt.timedelta(hours=30)

        def talk(thread, lines):
            nonlocal at
            for sender, recipient, text in lines:
                at += dt.timedelta(minutes=4)
                tell(c, sender, recipient, thread, text, at)
            n["threads"] += 1

        talk("agent/asha", CHIEF_TALK)
        talk("agent/bodhi", long_talk())
        for name, lines in SHORT_TALKS.items():
            talk(f"agent/{name}", lines)
        title, lines = NAMED
        named = f"agent/bodhi/{uuid.uuid5(uuid.NAMESPACE_URL, 'sutradhar demo: ' + title).hex[:8]}"
        c.execute("insert into threads (name, agent, title) values (%s, %s, %s)", (named, "bodhi", title))
        talk(named, lines)

        # Two requests for his yes, as the check before commands leaves them: what each command is, by the check's own reading.
        for agent, command, cwd, why in CARDS:
            typ, summary, detail = gate.classify("Bash", {"command": command})
            fp = gate.fingerprint(typ, detail)
            rule = c.execute("select treatment from risk_rules where action_type in (%s, %s) "
                             "order by length(action_type) desc limit 1", (typ, typ.split(".")[0])).fetchone()
            needed = 2 if rule and rule["treatment"] == "ask twice" else 1
            aid = uuid.uuid4()
            c.execute("insert into approvals (id, action_type, fingerprint, summary, detail, requested_by, first_of_type, needed) "
                      "values (%s, %s, %s, %s, %s, %s, true, %s)", (aid, typ, fp, summary[:300], Jsonb(detail), agent, needed))
            c.execute("insert into approval_acts (approval, n, action_type, fingerprint, summary, detail, cwd, why, needed) "
                      "values (%s, 1, %s, %s, %s, %s, %s, %s, %s)", (aid, typ, fp, summary[:300], Jsonb(detail), cwd, why, needed))
            n["cards"] += 1
    say(f"demo written into {db}: {n['agents']} agents, {n['tickets']} tickets ({n['events']} events), "
        f"{n['messages']} messages in {n['threads']} threads, {n['cards']} requests for the owner's yes")
    return n


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", default=None, help="the database (default: NG_NEXT_SUTRADHAR_DB, else sutradhar)")
    a = ap.parse_args()
    seed(a.db)
    return 0


if __name__ == "__main__":
    sys.exit(main())
