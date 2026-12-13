# Copyright 2026 NG-NeXT Tech Private Limited. SPDX-License-Identifier: AGPL-3.0-or-later
"""A switch that survives the restart of the runner that started it, and reports itself after (0.9.88)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from sutradhar_agent import about, runner

SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "switch.sh"


class Api:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def event(self, ticket, kind, payload):
        if self.fail:
            raise OSError("console not reachable")
        self.sent.append((ticket, kind, payload))
        return {"seq": 1}


def test_the_restarted_runner_writes_what_it_came_back_on_to_the_ticket(tmp_path, monkeypatch):
    monkeypatch.setattr(about, "commit", lambda: "0123456789abcdef0123456789abcdef01234567")
    note = tmp_path / "switched.json"
    note.write_text(json.dumps({"ticket": "T-9001", "commit": "0123456789ab", "before": "fedcba987654",
                                "log": "/home/someone/.local/state/sutradhar/switch-0123456789ab.log"}),
                    encoding="utf-8-sig")       # as PowerShell 5 writes it, with a byte-order mark
    # The console cannot be reached: nothing is lost, the note waits for the next start.
    assert runner.report_switch(Api(fail=True), "runner-x", tmp_path) == "" and note.exists()
    api = Api()
    text = runner.report_switch(api, "runner-x", tmp_path)
    assert api.sent and api.sent[0][:2] == ("T-9001", "ticket.note") and not note.exists()
    assert "the commit the switch moved to" in text and "NOT" not in text and "fedcba987654" in text
    assert runner.report_switch(api, "runner-x", tmp_path) == "" and len(api.sent) == 1          # only once
    # Came back on another commit: said plainly.
    note.write_text(json.dumps({"ticket": "T-9001", "commit": "aaaaaaaaaaaa"}), encoding="utf-8")
    assert "NOT the commit the switch moved to (aaaaaaaaaaaa)" in runner.report_switch(api, "runner-x", tmp_path)
    # A note that names no ticket is dropped, never sent anywhere.
    note.write_text(json.dumps({"ticket": "../../etc", "commit": "aaaaaaaaaaaa"}), encoding="utf-8")
    assert runner.report_switch(api, "runner-x", tmp_path) == "" and not note.exists() and len(api.sent) == 2


@pytest.mark.skipif(not shutil.which("sh"), reason="needs a POSIX shell")
def test_the_switch_script_parses_and_refuses_bad_arguments():
    assert subprocess.run(["sh", "-n", str(SCRIPT)]).returncode == 0
    for args in ([], ["not-hex", "--source", "x"], ["0123abcd"], ["0123abcd", "--source", "x", "--ticket", "../x"],
                 ["0123abcd", "--source", "x", "--bogus"]):
        r = subprocess.run(["sh", str(SCRIPT), *args], capture_output=True, text=True)
        assert r.returncode == 2, (args, r.stdout, r.stderr)
    text = SCRIPT.read_text(encoding="utf-8")
    # it waits for every other job, dumps and checks the dump before it moves anything, and restarts the console first
    assert text.index("pg_restore --list") < text.index("git fetch") < text.index("restart sutradhar-console") \
        < text.index("restart sutradhar-runner")
