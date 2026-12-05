# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The README is the first thing a newcomer reads, and no rule tied it to the work: it stood
at 0.8.0 for 125 commits while the tool went to 0.9.40. These checks need no database."""
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
README = (REPO / "README.md").read_text(encoding="utf-8")


def test_the_readme_states_the_version_in_use():
    version = (REPO / "VERSION").read_text(encoding="utf-8").strip()
    said = re.search(r"^Status: (\d+\.\d+\.\d+)\b", README, re.M)
    assert said, "the README has no line that starts with 'Status: ' and a version"
    assert said.group(1) == version, f"the README says {said.group(1)}, VERSION says {version}: bring the README up to date"


def test_the_readme_names_every_document_and_every_package():
    missing = [f"docs/{f.name}" for f in sorted((REPO / "docs").glob("*.md")) if f"docs/{f.name}" not in README]
    missing += [f"{d.name}/" for d in sorted(REPO.iterdir())
                if d.is_dir() and (d / "__init__.py").is_file() and f"`{d.name}/`" not in README]
    missing += [p for p in ("docs/state/NOW.md", "docs/state/INFRA.md", "docs/ops/MISTAKES.md", "db/migrations/") if p not in README]
    assert not missing, f"the README does not mention: {', '.join(missing)}"


def test_no_document_says_nothing_is_built():
    """A status line written before the build must not outlive it."""
    stale = [f.name for f in sorted((REPO / "docs").glob("*.md"))
             if re.search(r"^Status:.*(not built|nothing below is built|not yet built)", f.read_text(encoding="utf-8"), re.M | re.I)]
    assert not stale, f"a status line still says nothing is built: {', '.join(stale)}"


def test_no_tracked_file_uses_one_owners_own_word_for_the_server():
    """The machine that holds the ledger is "the server" in every text; what one installation
    calls it comes from the setting `server_name`. Not read: `docs/state/` (it describes one
    installation) and `db/migrations/` (a migration that was applied is not rewritten)."""
    word = "work" + "horse"             # in two pieces, so that this file does not hold it
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("this copy is not a git checkout")
    found = []
    for name in filter(None, out.decode("utf-8").split("\0")):
        if name.startswith(("docs/state/", "db/migrations/")) or not (REPO / name).is_file():
            continue
        data = (REPO / name).read_bytes()
        if b"\0" in data:               # a binary file
            continue
        if word in name.lower() or word in data.decode("utf-8", "replace").lower():
            found.append(name)
    assert not found, f"write \"the server\" (or use settings.server()) in: {', '.join(found)}"
