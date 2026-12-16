# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The notes an agent keeps on a thread, and the answer without them.

An agent told to keep a thread's notes writes them at the end of every answer it gives in that session, whatever
started the turn. The owner never sees them: the runner takes them out before the answer goes anywhere, and the
console takes them out of an answer stored before 1.0.7, when a step he had approved still sent them with it.
"""
from __future__ import annotations

import re

NOTES_BLOCK = re.compile(r"<thread-notes>\s*(.*?)\s*</thread-notes>", re.S)


def take_notes(text: str) -> tuple[str, str | None]:
    """The answer as the owner sees it, and the thread's notes the agent wrote in it (None if it wrote none).
    Only a block that ends the answer is the notes: one earlier in it (an example, a quotation) is part of
    the answer and stays."""
    last = None
    for last in NOTES_BLOCK.finditer(text or ""):
        pass
    if last is None or (text or "")[last.end():].strip():
        return text, None
    return text[:last.start()].rstrip(), last.group(1).strip()[:20000]
