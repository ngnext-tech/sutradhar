# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What the tool says about itself: its name, its version and who makes it. In one place, so
that the foot of a console page, `sut --version`, the first line a service logs and the name
the tool gives a web server it fetches from all say the same."""
from __future__ import annotations

from pathlib import Path

NAME = "Sutradhar"
MAKER = "NG-NeXT"                       # written exactly so: not all in capitals, not all in small letters
MAKER_FULL = "NG-NeXT Tech Private Limited"
MAKER_URL = "https://ngnext.tech"
LICENCE = "AGPL-3.0-or-later"
VERSION = (Path(__file__).resolve().parent.parent / "VERSION").read_text(encoding="utf-8").strip()


def machine_words(text) -> str:
    """A sentence with each machine named as he names it: one leading "runner-" off each name, so `runner-runner-lab`
    reads runner-lab and is never taken for `runner-lab`."""
    import re
    return re.sub(r"\brunner-(\S+)", lambda m: m.group(1), str(text or ""))


_COMMIT: list = []


def commit() -> str:
    """The git commit this copy runs from, when it runs from a git checkout; "" otherwise. Read once, when this module
    is first imported, as the process starts: a checkout moved later is not what runs until a restart."""
    if not _COMMIT:
        import subprocess
        try:
            out = subprocess.run(["git", "-C", str(Path(__file__).resolve().parent.parent), "rev-parse", "HEAD"],
                                 capture_output=True, text=True, timeout=10).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            out = ""
        import re
        _COMMIT.append(out if re.fullmatch(r"[0-9a-f]{40}", out) else "")
    return _COMMIT[0]


commit()                                # as the process starts, before anything can move the checkout under it


def line() -> str:
    """One line: for `--version` and for the top of a service's log."""
    return f"{NAME} {VERSION}, {MAKER_FULL}"


def user_agent() -> str:
    """How the tool names itself to a web server it fetches from."""
    return f"{MAKER}-{NAME}/{VERSION}"


def foot() -> dict:
    """What the foot of every console page shows. Where the source is, is a setting, read for each page:
    whoever runs a changed copy for other people points it at the source of that copy."""
    from . import settings
    return {"name": NAME, "version": VERSION, "maker": MAKER, "maker_url": MAKER_URL, "licence": LICENCE,
            "source_url": str(settings.get("source_url")).strip() or settings.DEFAULTS["source_url"]}
