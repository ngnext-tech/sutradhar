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


def _made_up_installation(tmp_path, applies=""):
    """An installation the real script can run against from end to end: a checkout, a source one commit ahead, and
    stand-ins on PATH for the programs it runs as another user or of the database and the services. `applies`: the
    migration the stand-in for `python -m sutradhar_db init` records, if any."""
    import os
    home, state, bins, versions = tmp_path / "home", tmp_path / "state", tmp_path / "bin", tmp_path / "versions"
    app, venv, src = home / "app", home / "venv" / "bin", tmp_path / "src"
    for d in (app, venv, state, bins):
        d.mkdir(parents=True)

    def git(*a, cwd=app):
        return subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                               *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q", "-b", "main")
    (app / "VERSION").write_text("2.0.0\n", encoding="utf-8")
    git("add", "VERSION"); git("commit", "-q", "-m", "one")
    git("clone", "-q", str(app), str(src), cwd=tmp_path)
    (src / "VERSION").write_text("2.0.1\n", encoding="utf-8")
    git("commit", "-q", "-a", "-m", "two", cwd=src)
    versions.write_text("0001_core\n0002_more\n", encoding="utf-8")

    def stand_in(folder, name, body):
        (folder / name).write_text("#!/bin/sh\n" + body, encoding="utf-8")
        (folder / name).chmod(0o755)

    stand_in(bins, "sudo", 'while [ $# -gt 0 ]; do case "$1" in -n) shift ;; -u) shift 2 ;; *) break ;; esac; done\nexec "$@"\n')
    stand_in(bins, "psql", f'case "$*" in *schema_migrations*) cat "{versions}" ;; *) echo 0 ;; esac\n')
    stand_in(bins, "pg_dump", "echo a dump\n")
    stand_in(bins, "pg_restore", "exit 0\n")
    stand_in(bins, "systemctl", 'case "$1" in is-active) echo active ;; esac\nexit 0\n')
    stand_in(bins, "curl", "case \"$*\" in *http_code*) printf 200 ;; *) printf '{\"ok\": true}' ;; esac\n")
    stand_in(venv, "python", f'echo "{applies}" >> "{versions}"\n' if applies else "exit 0\n")
    env = {**os.environ, "PATH": f"{bins}{os.pathsep}{os.environ['PATH']}", "NG_NEXT_SUTRADHAR_HOME": str(home),
           "NG_NEXT_SUTRADHAR_STATE": str(state), "NG_NEXT_SUTRADHAR_HOST": "127.0.0.1", "NG_NEXT_SUTRADHAR_QUIET_WAIT": "2"}
    return git("rev-parse", "HEAD", cwd=src), src, app, env


@pytest.mark.skipif(not shutil.which("sh") or not shutil.which("git") or __import__("os").name == "nt",
                    reason="runs the server's script from end to end: needs a POSIX system with git")
def test_the_switch_says_which_migrations_this_run_applied(tmp_path):
    """13 Dec 2026: a switch to the commit already running logged "migrations applied: 0028...", the latest version
    there is, although it had applied none. The log says what this run applied (0.9.89)."""
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir()
    head, src, app, env = _made_up_installation(tmp_path / "a")
    r = subprocess.run(["sh", str(SCRIPT), head, "--source", str(src)], capture_output=True, text=True, env=env)
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "migrations applied by this run: none (the database was already at 0002_more)" in r.stdout, r.stdout
    assert "switched: HEAD " + head in r.stdout and (app / "VERSION").read_text(encoding="utf-8").strip() == "2.0.1"
    head, src, app, env = _made_up_installation(tmp_path / "b", applies="0003_new")
    r = subprocess.run(["sh", str(SCRIPT), head, "--source", str(src)], capture_output=True, text=True, env=env)
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "migrations applied by this run: 0003_new (the database is now at 0003_new)" in r.stdout, r.stdout


def test_a_runner_takes_no_new_job_while_a_switch_asks_and_says_what_it_runs(tmp_path, monkeypatch):
    """0.9.89: a switch waits for the jobs of the runner it restarts. The runner reads quiet.json at every poll and
    takes nothing new while it stands; it says what it runs in running.json. A request whose time is over, or that
    cannot be read, is removed: a switch that died must not keep a runner idle for ever."""
    import time
    quiet, running = tmp_path / runner.QUIET_FILE, tmp_path / runner.RUNNING_FILE
    assert runner.asked_quiet(tmp_path) is False                                   # nothing asked
    quiet.write_text(json.dumps({"until": time.time() + 600}), encoding="utf-8-sig")   # as PowerShell 5 writes it
    assert runner.asked_quiet(tmp_path) is True and quiet.exists()
    assert runner.asked_quiet(tmp_path, now=time.time() + 601) is False and not quiet.exists()     # its time is over
    quiet.write_text("not json", encoding="utf-8")
    assert runner.asked_quiet(tmp_path) is False and not quiet.exists()
    monkeypatch.setattr(runner, "_RUNNING_SAID", {"what": None, "at": 0.0})
    assert runner.say_running("runner-x", ["b", "a"], True, tmp_path, now=1000.0) is True
    assert json.loads(running.read_text(encoding="utf-8")) == {"runner": "runner-x", "jobs": ["a", "b"], "quiet": True, "at": 1000}
    assert runner.say_running("runner-x", ["a", "b"], True, tmp_path, now=1005.0) is False        # nothing changed, said lately
    assert runner.say_running("runner-x", ["a", "b"], True, tmp_path, now=1011.0) is True         # said again: it is alive
    assert runner.say_running("runner-x", ["a"], True, tmp_path, now=1012.0) is True              # a job ended: said at once
    assert json.loads(running.read_text(encoding="utf-8"))["jobs"] == ["a"]


@pytest.mark.skipif(not shutil.which("sh") or not shutil.which("git") or __import__("os").name == "nt",
                    reason="runs the server's script from end to end: needs a POSIX system with git")
def test_the_switch_asks_the_runner_to_take_no_new_job_and_takes_the_request_back(tmp_path):
    """Until 0.9.89 a job claimed between the switch's idle check and the runner's stop was stopped and put back."""
    import time
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir()
    head, src, app, env = _made_up_installation(tmp_path / "a")
    state = Path(env["NG_NEXT_SUTRADHAR_STATE"])
    (state / "running.json").write_text(json.dumps({"runner": "runner-x", "jobs": [], "quiet": True, "at": int(time.time())}),
                                        encoding="utf-8")
    r = subprocess.run(["sh", str(SCRIPT), head, "--source", str(src)], capture_output=True, text=True, env=env)
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "the runner takes no new job while the switch waits" in r.stdout and not (state / "quiet.json").exists()
    assert r.stdout.index("takes no new job") < r.stdout.index("idle after")
    # a runner that says nothing (an older one): said in the log, and the switch goes on as before; a stop takes the request back too
    head, src, app, env = _made_up_installation(tmp_path / "b")
    state = Path(env["NG_NEXT_SUTRADHAR_STATE"])
    r = subprocess.run(["sh", str(SCRIPT), head, "--source", str(src)], capture_output=True, text=True, env=env)
    assert r.returncode == 0 and "did not answer the request to take no new job" in r.stdout, (r.stdout, r.stderr)
    (app / "untracked.txt").write_text("x", encoding="utf-8")
    r = subprocess.run(["sh", str(SCRIPT), head, "--source", str(src)], capture_output=True, text=True, env=env)
    assert r.returncode == 4 and not (state / "quiet.json").exists()


def test_the_windows_switch_waits_for_the_runner_before_it_changes_anything():
    """The Windows script cannot be run by a test (it registers a scheduled task); its order is read from its text:
    the request to the runner and the wait come before the fetch, and the request is taken back however it ends."""
    text = (SCRIPT.parent / "switch-laptop.ps1").read_text(encoding="utf-8")
    assert "[string]$Except" in text and "[int]$Wait = 1800" in text
    assert text.index("'quiet.json'") < text.index("Start-Sleep -Seconds 5") < text.index("git fetch -q")
    assert text.index("} finally {") < text.index("Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path", text.index("} finally {"))
    assert "does not wait for the runner" not in text
