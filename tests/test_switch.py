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
                 ["0123abcd", "--source", "x", "--bogus"], ["0123abcd", "--source", "x", "--except", "x' or '1'='1"],
                 ["0123abcd", "--source", "x", "--wait", "1;rm"]):
        r = subprocess.run(["sh", str(SCRIPT), *args], capture_output=True, text=True)
        assert r.returncode == 2, (args, r.stdout, r.stderr)
    # a ticket of more than four digits is a ticket too (a review of 0.9.88)
    r = subprocess.run(["sh", str(SCRIPT), "0123abcd", "--source", "x", "--ticket", "T-100000"], capture_output=True, text=True,
                       env={**__import__("os").environ, "NG_NEXT_SUTRADHAR_HOME": "/nonexistent"})
    assert "--ticket must" not in r.stderr, r.stderr
    text = SCRIPT.read_text(encoding="utf-8")
    # it waits for every other job, dumps and checks the dump before it moves anything, and restarts the console first
    assert text.index("stop sutradhar-runner") < text.index("pg_restore --list") < text.index("git fetch") \
        < text.index("restart sutradhar-console") < text.index("start sutradhar-runner", text.index("restart sutradhar-console"))
    # never a hard reset (a change in the checkout would be lost), and a dump only this user reads
    assert "reset -q --hard" not in text and "umask 077" in text and 'http_code' in text


def test_his_later_words_in_a_jobs_ticket_log_are_marked_not_its_own(monkeypatch):
    """0.9.88 (a review of 0.9.87): a writable job was shown the ticket's current log, which can hold a later question
    or go-ahead of the owner's, with nothing saying that is not this job's to act on."""
    from sutradhar_agent import profiles

    class Tickets:
        def call(self, method, path, data=None, timeout=30):
            return {"id": "T-9001", "fields": {"title": "Deploy the form", "status": "open"}, "answers_in_hand": 0,
                    "log": [{"at": "2026-12-13T06:00:00+00:00", "writer": "owner", "text": "Fix the form."},
                            {"at": "2026-12-13T07:30:00+00:00", "writer": "owner", "text": "Should we also delete the old one?",
                             "answer": True},
                            {"at": "2026-12-13T07:31:00+00:00", "writer": "helper", "text": "Noted."}]}
    pr = profiles.Profile(name="helper", cli="claude")
    job = {"id": "j", "kind": "call", "ticket_id": "T-9001", "created_at": "2026-12-13T07:00:00+00:00", "created_by": "helper",
           "payload": {"instruction": "Fix the form."}}
    text, _ = runner.build_prompt(pr, job, Tickets())
    line = lambda words: next(ln for ln in text.splitlines() if words in ln)
    assert "not for this job to act on" in line("delete the old one")
    assert "not for this job to act on" not in line("Fix the form.") and "not for this job" not in line("Noted.")


def test_starting_a_switch_is_asked_at_the_check():
    """A switch changes and restarts a machine: the check asks for it however it is started (a review of 0.9.88)."""
    from sutradhar_agent.gate import classify
    for tool, cmd in (("Bash", "sh deploy/switch.sh 0123abcd --source /tmp/b.bundle --detach"),
                      ("Bash", "/home/someone/sutradhar/app/deploy/switch.sh 0123abcd --source origin"),
                      ("PowerShell", r".\deploy\switch-laptop.ps1 -Commit 0123abcd -Source C:\b.bundle"),
                      ("PowerShell", r"& C:\work\app\deploy\switch-laptop.ps1 -Commit 0123abcd -Source origin"),
                      ("Bash", "powershell -File C:/work/app/deploy/switch-laptop.ps1 -Commit 0123abcd -Source x")):
        assert (classify(tool, {"command": cmd}) or [None])[0] == "production.deploy", cmd
    for cmd in ("cat deploy/switch.sh", "git add deploy/switch.sh deploy/switch-laptop.ps1", "cp deploy/switch.sh /tmp/switch.sh",
                "diff a/switch.sh b/switch.sh", 'git commit -m "fix switch.sh waits"'):
        assert classify("Bash", {"command": cmd}) is None, cmd                 # named, not run
    for cmd in ("sh -n deploy/switch.sh", "scripts/kill-switch.sh", r"powershell Get-Content deploy\switch-laptop.ps1"):
        assert classify("Bash", {"command": cmd}) is None, cmd                 # a syntax check; another script
    for cmd in ("setsid deploy/switch.sh 0123abcd --source x", "zsh deploy/switch.sh 0123abcd", ". deploy/switch.sh 0123abcd",
                "sudo -n deploy/switch.sh 0123abcd --source x", "source deploy/switch.sh 0123abcd",
                "systemd-run --user deploy/switch.sh 0123abcd --source x", "systemd-run --user --unit sw deploy/switch.sh 0123abcd",
                "systemd-run --user --collect /bin/sh deploy/switch.sh 0123abcd", "setsid /bin/sh deploy/switch.sh 0123abcd",
                r"powershell -NoProfile -ExecutionPolicy Bypass -File C:\work\app\deploy\switch-laptop.ps1 -Commit 0123abcd"):
        assert (classify("Bash", {"command": cmd}) or [None])[0] == "production.deploy", cmd



@pytest.mark.skipif(not shutil.which("sh"), reason="needs a POSIX shell")
def test_a_switch_that_stops_leaves_a_note_for_the_ticket(tmp_path):
    """Any stop, not only the ones the script explains, leaves a note the runner reports (a review of 0.9.88)."""
    import os
    env = {**os.environ, "NG_NEXT_SUTRADHAR_HOME": str(tmp_path / "no-such-home"), "NG_NEXT_SUTRADHAR_STATE": str(tmp_path / "st")}
    r = subprocess.run(["sh", str(SCRIPT), "0123abcd", "--source", "x", "--ticket", "T-0001"], capture_output=True, text=True, env=env)
    assert r.returncode != 0
    note = json.loads((tmp_path / "st" / "switched.json").read_text(encoding="utf-8"))
    assert note["ticket"] == "T-0001" and "stopped" in note["stopped"]



def test_a_running_runner_reports_only_a_stopped_switch(tmp_path, monkeypatch):
    """A note of a switch that went through waits for the runner's own restart; read by the old process mid-switch it
    would report the old commit as a failed switch (a review of 0.9.88)."""
    monkeypatch.setattr(about, "commit", lambda: "aaaaaaaaaaaa")
    note = tmp_path / "switched.json"
    note.write_text(json.dumps({"ticket": "T-9001", "commit": "bbbbbbbbbbbb"}), encoding="utf-8")
    api = Api()
    assert runner.report_switch(api, "runner-x", tmp_path, only_stopped=True) == "" and note.exists() and not api.sent
    note.write_text(json.dumps({"ticket": "T-9001", "stopped": "the fetch failed"}), encoding="utf-8")
    text = runner.report_switch(api, "runner-x", tmp_path, only_stopped=True)
    assert "stopped: the fetch failed" in text and not note.exists()
