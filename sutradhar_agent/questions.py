# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A question from the owner is answered first; nothing is done on it (docs/QUESTIONS.md).

A message of the owner's with a "?" outside code blocks and inline code is a question. The console marks the job
it makes answer-only; the runner starts the tool in its own read-only mode where it has one (Claude in plan mode,
Codex in its read-only sandbox) and tells the agent to answer and stop. His next message that means go is a job
like any other. Whether a message means go is the agent's judgment, never this module's.
"""
import re

OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})([^\n]*)$")


def _spans(text: str, cross_lines: bool) -> list[tuple[int, int]]:
    """Inline code spans as CommonMark reads them: outside code a backslash escapes the next character (two cancel
    out); an unescaped run of backticks opens a span closed by the next run of exactly the same length, with
    backslashes literal inside; an unclosed run is plain text. A span stays on its line, or with cross_lines may go on
    to later lines of its paragraph, never past a blank line."""
    spans, i, n = [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch != "`":
            i += 1
            continue
        j = i
        while j < n and text[j] == "`":
            j += 1
        run, k, close = j - i, j, -1
        while k < n:
            if text[k] == "\n" and (not cross_lines or text[k + 1:].lstrip(" \t").startswith("\n")):
                break
            if text[k] == "`":
                m = k
                while m < n and text[m] == "`":
                    m += 1
                if m - k == run:
                    close = m
                    break
                k = m
            else:
                k += 1
        if close < 0:
            i = j
        else:
            spans.append((i, close))
            i = close
    return spans


def strip_inline(text: str) -> str:
    """Text without its inline code, where doubt counts as text: a character is code only when it is inside a span
    both when spans are read within each line and when they may cross the lines of a paragraph. Markdown's own
    blocks (lists, quotes, headings) can end a span early; any reading that disagrees leaves the text standing."""
    hidden = None
    for cross in (False, True):
        inside = set()
        for a, b in _spans(text, cross):
            inside.update(range(a, b))
        hidden = inside if hidden is None else hidden & inside
    return "".join(" " if i in hidden else c for i, c in enumerate(text))


def strip_code(text: str) -> str:
    """The message without its code, read so that doubt counts as text: a fenced block hides its lines only when
    it opens on a line of its own (a backtick fence's info string has no backtick) and a closing line of the same
    character, at least as long, follows; an unclosed fence hides nothing. Inline spans as strip_inline reads them."""
    lines, out, i = (text or "").split("\n"), [], 0
    while i < len(lines):
        m = OPEN.match(lines[i])
        if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            mark = m.group(1)
            close = re.compile(r"^ {0,3}" + re.escape(mark[0]) + "{" + str(len(mark)) + r",}[ \t]*$")
            end = next((j for j in range(i + 1, len(lines)) if close.match(lines[j])), None)
            if end is not None:
                i = end + 1
                continue
        out.append(lines[i])
        i += 1
    return strip_inline("\n".join(out))


READ_ONLY = {"claude": "plan", "codex": "read-only"}

NOTE = ("## This message is a question: answer it, then stop\n\n"
        "The owner's message has a \"?\" outside code. His rule: answer first and stop. Do not edit, commit, push, "
        "deploy, restart, send, close a ticket or change anything in this run, even if the message also asks for "
        "something; reading and looking things up to build the answer is fine. Say what you would do, and wait for "
        "his next message that means go. This run was started read-only where the tool allows it.")


def asks(text: str) -> bool:
    """Whether a message holds a "?" outside fenced code and inline code."""
    return "?" in strip_code(text)
