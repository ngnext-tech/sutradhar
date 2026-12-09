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
