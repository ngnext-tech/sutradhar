# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A question from the owner is answered first; nothing is done on it (docs/QUESTIONS.md).

A message of the owner's with a "?" outside code blocks and inline code is a question. The console marks the job
it makes answer-only; the runner starts the tool in its own read-only mode where it has one (Claude in plan mode,
Codex in its read-only sandbox) and tells the agent to answer and stop. His next message that means go is a job
like any other. Whether a message means go is the agent's judgment, never this module's.
"""
import re

FENCE = re.compile(r"(?ms)^[ \t]*(```|~~~).*?(^[ \t]*\1|\Z)")   # a fence opens only at the start of a line
INLINE = re.compile(r"(?<!`)(`+)(?!`)[^\n]*?(?<!`)\1(?!`)")   # a span closes on a run of the same length; an unclosed one hides nothing
READ_ONLY = {"claude": "plan", "codex": "read-only"}

NOTE = ("## This message is a question: answer it, then stop\n\n"
        "The owner's message has a \"?\" outside code. His rule: answer first and stop. Do not edit, commit, push, "
        "deploy, restart, send, close a ticket or change anything in this run, even if the message also asks for "
        "something; reading and looking things up to build the answer is fine. Say what you would do, and wait for "
        "his next message that means go. This run was started read-only where the tool allows it.")


def asks(text: str) -> bool:
    """Whether a message holds a "?" outside fenced code and inline code."""
    return "?" in INLINE.sub(" ", FENCE.sub(" ", text or ""))
