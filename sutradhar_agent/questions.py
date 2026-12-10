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


def strip_inline(line: str) -> str:
    """Text without its inline code spans, read the way CommonMark reads them: outside code a backslash escapes the
    next character (so two cancel out); an unescaped run of backticks opens a span that closes at the next run of
    exactly the same length, which may be on a later line of the same paragraph but never past a blank line, with
    backslashes literal inside; a run that is never closed is plain text."""
    out, i, n = [], 0, len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and i + 1 < n:
            out.append(line[i:i + 2])
            i += 2
            continue
        if ch != "`":
            out.append(ch)
            i += 1
            continue
        j = i
        while j < n and line[j] == "`":
            j += 1
        run = j - i
        k, close = j, -1
        while k < n:
            if line.startswith("\n", k) and line[k + 1:].lstrip(" \t").startswith("\n"):
                break                       # a blank line ends the paragraph: no span crosses it
            if line[k] == "`":
                m = k
                while m < n and line[m] == "`":
                    m += 1
                if m - k == run:
                    close = m
                    break
                k = m
            else:
                k += 1
        if close < 0:
            out.append(line[i:j])
            i = j
        else:
            out.append(" ")
            i = close
    return "".join(out)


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
