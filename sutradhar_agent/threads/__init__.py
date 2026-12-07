# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Session threads on both machines: what each holds, and installing on one what only the other has.

The archive on the server holds an unchanged copy of every transcript file from both machines
(see `shipper.py`), and of the two files beside a Grok transcript that its CLI lists and resumes
a session from. This package is the return leg: it compares the two copies thread by thread
and installs a thread where it is missing or behind, in the folder its own CLI expects.

Everything that needs knowledge of one CLI lives in that CLI's module (`claude.py`, `grok.py`),
written and proven by that CLI's own agent. Claude threads are carried by default; Grok's only
when the pass is told so (`--tools claude,grok`), and its one-shot runs from a temp folder stay
on the machine that ran them unless asked for (`--grok-routine`). What is common is here: the folder map (`pathmap.py`) and the
plan (`plan.py`).

Rules that hold for every module:
  * what a person or a model said, and what a tool returned, is never changed; only the fields a
    CLI uses to place and resume a thread are translated;
  * nothing is deleted, and nothing is overwritten without a before-copy;
  * a thread whose two copies both changed is reported and left alone;
  * a thread in use (its file changed in the last hour) is left alone;
  * no login or token file is ever read.
"""
