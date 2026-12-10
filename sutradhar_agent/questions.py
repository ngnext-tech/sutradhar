# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A question from the owner is answered first; nothing is done on it (docs/QUESTIONS.md).

A message of the owner's with a "?" outside fenced code blocks is a question (inline code does not hide one). The console marks the job
it makes answer-only; the runner starts the tool in its own read-only mode where it has one (Claude in plan mode,
Codex in its read-only sandbox) and tells the agent to answer and stop. His next message that means go is a job
like any other, but for one: a message that only says approved, while a request of that agent waits for his approval,
is answered by the console with the card, where the step is approved (docs/GATE.md). Whether any other message means
go is the agent's judgment, never this module's.
"""
import re

OPEN = re.compile(r"^(`{3,}|~{3,})([^\n]*)$")      # at the very start of a line: a top-level block


def strip_code(text: str) -> str:
    """The message without its fenced code blocks, as the owner's rule says ("except code blocks"): a block hides
    its lines only when it opens at the very start of a line (so it is top-level, never inside a list or quote) (a backtick fence's info string has no backtick) and a closing
    line of the same character, at least as long, follows. An unclosed fence hides nothing, and inline code hides
    nothing: a "?" in `ls?` makes a question too. Doubt counts as text."""
    lines, out, i = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"), [], 0
    while i < len(lines):
        m = OPEN.match(lines[i])
        para = []                           # the paragraph before the fence: HTML there may hold the fence as text
        for prev in reversed(lines[:i]):
            if not prev.strip():
                break
            para.append(prev)
        if m and not (m.group(1)[0] == "`" and "`" in m.group(2)) and not any(x.lstrip().startswith("<") for x in para):
            mark = m.group(1)
            # the block ends at the first closing fence CommonMark accepts: up to three spaces, the same character,
            # at least as long
            close = re.compile(r"^ {0,3}" + re.escape(mark[0]) + "{" + str(len(mark)) + r",}[ \t]*$")
            end = next((j for j in range(i + 1, len(lines)) if close.match(lines[j])), None)
            if end is not None:
                i = end + 1
                continue
        out.append(lines[i])
        i += 1
    # HTML outside the blocks can hold a fence as text: then no block hides anything. HTML inside a block is code.
    if any(x.lstrip(" ").startswith("<") for x in out):
        return "\n".join(lines)
    return "\n".join(out)


READ_ONLY = {"claude": "plan", "codex": "read-only"}

NOTE = ("## This message is a question: answer it, then stop\n\n"
        "The owner's message has a \"?\" outside code. His rule: answer first and stop. Do not edit, commit, push, "
        "deploy, restart, send, close a ticket or change anything in this run, even if the message also asks for "
        "something; reading and looking things up to build the answer is fine. Say what you would do, and wait for "
        "his next message that means go. This run was started read-only where the tool allows it.")


def asks(text: str) -> bool:
    """Whether a message holds a "?" outside fenced code and inline code."""
    return "?" in strip_code(text)
