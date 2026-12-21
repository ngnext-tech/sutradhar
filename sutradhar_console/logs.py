# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The console's one way of saying what happened: Python's `logging`, to standard output, one format.

A line reads `LEVEL area: what happened`, for example `INFO tools: the owner pressed signin for grok on runner-lab`
or `WARNING background: sweep failed, 3 in a row (KeyError at app.py:402)`. Under systemd the journal adds the time.
The area is the first word of the text, as the lines the console printed before had it, so a search of the journal
for `tools:` or `push:` finds the same lines as before.

What is said here is for whoever runs the installation, on its own machine. It still holds nothing of what the owner
and the agents write to each other, no account's address and no token: an area says what it did, to what, and how it
went.
"""
from __future__ import annotations

import logging
import sys

LOG = logging.getLogger("sutradhar.console")
FORMAT = "%(levelname)s %(message)s"
OURS = ("sutradhar_console", "sutradhar_agent", "sutradhar_db", "sutradhar_memory")     # this program's own packages


class _Out(logging.Handler):
    """Writes to whatever standard output is at that moment: a test that captures it sees the line, as it saw a print."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            print(self.format(record), file=sys.stdout, flush=True)
        except Exception:               # noqa: BLE001  a line that cannot be written must not break what was being done
            self.handleError(record)


def setup() -> None:
    """Once per process; a second call changes nothing."""
    if any(isinstance(h, _Out) for h in LOG.handlers):
        return
    h = _Out()
    h.setFormatter(logging.Formatter(FORMAT))
    LOG.addHandler(h)
    LOG.setLevel(logging.INFO)
    LOG.propagate = False               # the server's own logging does not print it a second time


def line(text: str, level: int = logging.INFO, **_) -> None:
    """One line, as `area: what happened`. Takes what `print` took (`flush=True` is accepted and not needed)."""
    setup()
    LOG.log(level, " ".join(str(text).split()))


def warn(text: str, **_) -> None:
    line(text, logging.WARNING)


def where(e: BaseException) -> str:
    """An error as its kind and the place in this program it came from, never its words: an error's words can carry
    what was being read or written. `KeyError at app.py:402`; a database error also names its class (`42P01`)."""
    kind = type(e).__name__
    state = getattr(e, "sqlstate", None)
    spot, tb = "", e.__traceback__
    while tb is not None:
        f = tb.tb_frame.f_code.co_filename.replace("\\", "/")
        if any(f"/{part}/" in f for part in OURS):
            spot = f"{f.rsplit('/', 1)[-1]}:{tb.tb_lineno}"
        tb = tb.tb_next
    return kind + (f" {state}" if state else "") + (f" at {spot}" if spot else "")
