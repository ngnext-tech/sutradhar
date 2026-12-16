# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What a review of a release said (docs/REVIEW.md): read by rule, in one place, by the runner and the console."""
from __future__ import annotations

import re

VERDICT_LINE = re.compile(r"^\W*verdict:\s*(ship|fix first)\W*$", re.I)


def read_verdict(text: str) -> str | None:
    """"ship" or "fix first" from the last line of a review; None when the last line is not a verdict.
    Only the very last line counts: a verdict followed by anything else is not one."""
    lines = [x for x in (text or "").strip().splitlines() if x.strip()]
    m = VERDICT_LINE.match(lines[-1].strip()) if lines else None
    return m.group(1).lower() if m else None


# Each finding says whether it must be fixed before the change counts as done, or can wait (1.0.8). "Fix first" stood
# for both a lost file and a sentence in a guide, so every release was held, and the owner closed them by hand.
MUST, WAIT = "must fix", "can wait"
MARKED = re.compile(r"^[ \t]*(?:[-*][ \t]+)?(?:#+[ \t]*)?(?:\*\*)?(\d{1,3})[.)][ \t]*(?:\*\*)?[ \t]*\[(must fix|can wait)\](?:\*\*)?[ \t]*:?[ \t]*", re.I | re.M)
ENDS = re.compile(r"^\W*(?:documents?\b.{0,40}$|verdict:)", re.I | re.M)


def findings(text: str) -> list[dict]:
    """The marked findings of a review, in order: [{n, mark, text}]. One with no mark is not in the list."""
    text = text or ""
    starts = list(MARKED.finditer(text))
    out = []
    for i, m in enumerate(starts):
        body = text[m.end():starts[i + 1].start() if i + 1 < len(starts) else len(text)]
        end = ENDS.search(body)
        body = (body[:end.start()] if end else body).strip()
        if body:
            out.append({"n": int(m.group(1)), "mark": m.group(2).lower(), "text": body})
    return out


def first_sentence(text: str, most: int = 220) -> str:
    """The plain sentence a finding opens with."""
    t = " ".join(str(text or "").replace("**", "").split())
    s = re.split(r"(?<!e\.g\.)(?<!i\.e\.)(?<=[.!?])\s+", t, maxsplit=1)[0]
    return s if len(s) <= most else s[:most].rsplit(" ", 1)[0] + "…"


def judge(text: str) -> dict:
    """{verdict, note, must, wait}: what the review decides, from its own text alone. The marks decide: one finding that
    must be fixed is a fix first whatever the last line says. A review with no verdict line is a fix first, and so is
    one that says fix first and marks nothing: what is not clear never ships."""
    said, found = read_verdict(text), findings(text)
    must, wait = [f for f in found if f["mark"] == MUST], [f for f in found if f["mark"] == WAIT]
    if not said:
        return {"verdict": "fix first", "note": "the review ended without a verdict line, so it counts as fix first", "must": must, "wait": wait}
    if said == "ship" and must:
        return {"verdict": "fix first", "note": "it said ship and marked a finding that must be fixed, so it counts as fix first", "must": must, "wait": wait}
    return {"verdict": said, "note": "", "must": must, "wait": wait}
