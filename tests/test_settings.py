# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Settings come from one file in the private data folder; every key has a default and is documented. No database."""
import json
import os
import time
from pathlib import Path

from sutradhar_agent import settings

REPO = Path(__file__).resolve().parent.parent


def test_a_value_comes_from_the_environment_then_the_runner_then_the_file_then_the_default(tmp_path, monkeypatch):
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    for k in settings.DEFAULTS:
        monkeypatch.delenv("NG_NEXT_SUTRADHAR_" + k.upper(), raising=False)
    assert settings.get("per_agent") == 2 and settings.get("parallel", "runner-b") == 2          # no file: the defaults
    assert settings.server() == "the server" and settings.Server() == "The server"
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"per_agent": 3, "parallel": 2, "server_name": "basement",
                             "runners": {"runner-b": {"parallel": 4, "job_timeout_seconds": "3600"}}}), encoding="utf-8")
    assert settings.get("per_agent") == 3 and settings.server() == "basement" and settings.Server() == "Basement"
    assert settings.get("parallel", "runner-b") == 4 and settings.get("parallel", "runner-a") == 2
    assert settings.get("job_timeout_seconds", "runner-b") == 3600                              # read as the default's type
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_PARALLEL", "5")
    assert settings.get("parallel", "runner-b") == 5                                           # the environment comes first
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_PARALLEL", "many")
    assert settings.get("parallel", "runner-b") == 4                                           # a value that cannot be read is passed over

    # The file is read again when it changes; a file that cannot be read gives the defaults.
    f.write_text(json.dumps({"per_agent": 1}), encoding="utf-8")
    os.utime(f, (time.time() + 5, time.time() + 5))
    assert settings.get("per_agent") == 1 and settings.server() == "the server"
    f.write_text("{ not json", encoding="utf-8")
    os.utime(f, (time.time() + 10, time.time() + 10))
    assert settings.get("per_agent") == 2


def test_a_text_made_while_running_names_the_server_by_the_setting(tmp_path, monkeypatch):
    from sutradhar_agent import cli, runner, sessions
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_SERVER_NAME", raising=False)
    assert "the server is unreachable" in cli.queued()
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_SERVER_NAME", "basement")
    assert "basement is unreachable" in cli.queued() and "the server" not in cli.queued()
    for how in (runner.HOW, sessions.HOW):                      # what agents are told: the name is put in when it is used
        assert "{server}" in how and "kept on basement." in how.format(server=settings.server())


def test_every_setting_is_described():
    text = (REPO / "docs" / "SETTINGS.md").read_text(encoding="utf-8")
    missing = [k for k in settings.DEFAULTS if f"| `{k}` |" not in text]
    assert not missing, f"docs/SETTINGS.md does not describe: {', '.join(missing)}"
    for k, v in settings.DEFAULTS.items():                      # and with the default the code has
        assert f"| `{k}` | `{v}` |" in text, f"docs/SETTINGS.md gives another default for {k} than the code ({v})"
