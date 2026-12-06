# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What the tool says about itself. These checks need no database."""
import subprocess
import sys
from pathlib import Path

from sutradhar_agent import about, settings

REPO = Path(__file__).resolve().parent.parent
VERSION = (REPO / "VERSION").read_text(encoding="utf-8").strip()


def test_the_version_line_names_the_tool_and_its_maker():
    assert about.line() == f"Sutradhar {VERSION}, NG-NeXT Tech Private Limited"
    out = subprocess.run([sys.executable, "-m", "sutradhar_agent.cli", "--version"], cwd=REPO, capture_output=True, text=True)
    assert out.returncode == 0 and out.stdout.strip() == about.line()


def test_the_name_given_to_a_web_server_is_the_makers():
    assert about.user_agent() == f"NG-NeXT-Sutradhar/{VERSION}"


def test_the_source_address_is_a_setting(monkeypatch):
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_DATA", raising=False)
    assert about.foot()["source_url"] == settings.DEFAULTS["source_url"]
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_SOURCE_URL", "https://example.org/my-copy")
    assert about.foot()["source_url"] == "https://example.org/my-copy"
