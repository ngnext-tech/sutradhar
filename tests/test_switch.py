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
    # that run stopped (no such installation) and left its note for a runner: in the folder the tests' environment
    # names, never in this machine's own state folder, where a real runner would pick it up (1.0.6)
    note = Path(__import__("os").environ["NG_NEXT_SUTRADHAR_STATE"]) / "switched.json"
    assert note.exists() and json.loads(note.read_text(encoding="utf-8"))["ticket"] == "T-100000"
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
    # (the count of running jobs it answers is 0, or what a test wrote in the file "busy" beside the installation)
    stand_in(bins, "psql", f'case "$*" in *schema_migrations*) cat "{versions}" ;; '
                           f'*) cat "{tmp_path / "busy"}" 2> /dev/null || echo 0 ;; esac\n')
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


def test_a_runner_reads_a_switchs_request_and_says_what_it_runs(tmp_path, monkeypatch):
    """0.9.89: a switch waits for the jobs of the runner it restarts. The runner reads quiet.json and says what it runs
    in running.json. A request whose time is over, or that cannot be read, counts for nothing: a switch that died must
    not keep a runner idle for ever. The runner never removes the request (a review of 0.9.89: one read in the instant
    it was being written looked unreadable, was removed, and the runner never went quiet)."""
    import time
    quiet, running = tmp_path / runner.QUIET_FILE, tmp_path / runner.RUNNING_FILE
    assert runner.asked_quiet(tmp_path) is False                                   # nothing asked
    quiet.write_text(json.dumps({"until": time.time() + 600}), encoding="utf-8-sig")   # as PowerShell 5 writes it
    assert runner.asked_quiet(tmp_path) is True and quiet.exists()
    assert runner.asked_quiet(tmp_path, now=time.time() + 601) is False            # its time is over
    whole = quiet.read_text(encoding="utf-8")
    quiet.write_text("", encoding="utf-8")                                         # read while it is being written
    assert runner.asked_quiet(tmp_path) is False and quiet.exists(), "a request half written was removed"
    quiet.write_text(whole, encoding="utf-8")                                      # the next look reads it whole
    assert runner.asked_quiet(tmp_path) is True
    quiet.write_text("not json", encoding="utf-8")
    assert runner.asked_quiet(tmp_path) is False and quiet.exists()
    monkeypatch.setattr(runner, "_RUNNING_SAID", {"what": None, "at": 0.0})
    assert runner.say_running("runner-x", ["b", "a"], True, tmp_path, now=1000.0) is True
    assert json.loads(running.read_text(encoding="utf-8")) == {"runner": "runner-x", "jobs": ["a", "b"], "quiet": True, "at": 1000}
    assert runner.say_running("runner-x", ["a", "b"], True, tmp_path, now=1005.0) is False        # nothing changed, said lately
    assert runner.say_running("runner-x", ["a", "b"], True, tmp_path, now=1011.0) is True         # said again: it is alive
    assert runner.say_running("runner-x", ["a"], True, tmp_path, now=1012.0) is True              # a job ended: said at once
    assert json.loads(running.read_text(encoding="utf-8"))["jobs"] == ["a"]


class _Stop(BaseException):
    """Ends the runner's endless loop in a test."""


def _run_the_loop(monkeypatch, tmp_path, jobs=(), sleeps=60, poll="3", on_sleep=None, parallel="2", late=None,
                  on_claim=None, when=None):
    """The runner's own loop (runner.main), run for `sleeps` sleeps against a console that records what it is asked
    for and hands out `jobs` (each to a claim that may take its kind). The clock is made up and moves only when the
    loop sleeps. `late`: a list the test adds jobs to while the loop runs (work that arrives later). `on_claim(n, now)`
    is called while the runner's n-th request for work is on its way to the console. `when`: a list that is given the
    loop's clock at each request for work, in order. Returns (the bodies
    of its claims, how long each sleep was, the jobs it started, the clock at the end)."""
    import sys
    import threading
    import time
    claims, slept, worked, left, clock, handed = [], [], [], list(jobs), [time.time()], []
    gate = threading.Event()

    class Console:
        url = "http://console.test"

        def __init__(self, *a, **k):
            pass

        def call(self, method, path, data=None, timeout=30):
            if path != "/api/jobs/claim":
                return {}
            claims.append(dict(data or {}))
            if when is not None:
                when.append(clock[0])
            if on_claim:
                on_claim(len(claims), clock[0])
            for j in left + (late if late is not None else []):
                if (data or {}).get("only") in (None, j["kind"]):
                    (left if j in left else late).remove(j)
                    handed.append(j["id"])
                    return {"job": j}
            return {"job": None}

        def event(self, *a, **k):
            return {"seq": 1}

    class Clock:
        """The runner module's own `time` for this run: only what runner.py itself does with it is made up. (The time
        module itself is left alone: other threads of the test process, the console's among them, sleep by it.)"""

        def __getattr__(self, name):
            return getattr(time, name)

        def time(self):
            return clock[0]

        def sleep(self, s):
            slept.append(s)
            clock[0] += s
            if on_sleep:
                on_sleep(len(slept), clock[0])
            if len(slept) >= sleeps:
                raise _Stop()

    def work(job, api, name, timeout):       # a job that runs until the test is over
        worked.append(job["id"])
        gate.wait(10)

    (tmp_path / "data" / "agents").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path / "data"))        # an installation of its own, with no agents
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_PROFILE_DIR", raising=False)
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_STATE", str(tmp_path))
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_POLL_SECONDS", poll)
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_PARALLEL", parallel)
    monkeypatch.setattr(runner, "Client", Console)
    monkeypatch.setattr(runner, "probe_loop", lambda *a, **k: None)
    monkeypatch.setattr(runner, "work", work)
    monkeypatch.setattr(runner, "log", lambda *a: None)
    monkeypatch.setattr(runner, "_RUNNING_SAID", {"what": None, "at": 0.0})
    monkeypatch.setattr(sys, "argv", ["runner", "--name", "runner-x", "--no-archive"])
    with monkeypatch.context() as m:        # the made-up clock is the loop's alone
        m.setattr(runner, "time", Clock())
        try:
            runner.main()
        except _Stop:
            pass
    for _ in range(100):                    # a job's thread may not have said it started yet
        if len(worked) >= len(handed):
            break
        gate.wait(0.05)
    gate.set()
    return claims, slept, worked, clock[0]


_ROUNDING = 0.1     # seconds: what a sum of the made-up clock's steps may differ by; no part of any interval


def _apart(when, since):
    """The longest the loop went without a request for work from `since` on, by its own clock: from `since` to the
    first request at or after it, and between each two after that."""
    looks = [t for t in when if t >= since]
    return max(b - a for a, b in zip([since] + looks, looks)) if looks else float("inf")


def test_the_runners_own_loop_takes_only_a_review_while_a_switch_asks(tmp_path, monkeypatch):
    """A review of 0.9.89: the test of the quiet runner called asked_quiet and say_running by themselves, and passed
    with the loop's own guard taken out. This runs the loop. While a switch asks, the runner takes no new job, and
    still one code review: a builder may be waiting for it inside a job the switch is waiting for (until this was so,
    a switch could wait its whole time on a builder that waited on a review no runner would take)."""
    import time
    quiet, running = tmp_path / runner.QUIET_FILE, tmp_path / runner.RUNNING_FILE
    job, review = {"id": "j1", "kind": "call", "agent": "helper"}, {"id": "r1", "kind": "codereview", "agent": "helper"}
    # nothing asked: the runner asks for any work, and takes what it is given
    claims, _, worked, _ = _run_the_loop(monkeypatch, tmp_path, jobs=[dict(job)])
    assert claims and all("only" not in b for b in claims) and worked == ["j1"]
    assert json.loads(running.read_text(encoding="utf-8"))["quiet"] is False
    # a switch asks: the runner asks for a code review and for nothing else, again and again (which also tells the
    # console that it is there), and the job that waits is left where it is
    quiet.write_text(json.dumps({"until": time.time() + 3600}), encoding="utf-8")
    claims, slept, worked, _ = _run_the_loop(monkeypatch, tmp_path, jobs=[dict(job)])
    assert len(claims) >= 3 and all(b.get("only") == "codereview" for b in claims), claims
    assert worked == [], "a quiet runner took a new job"
    said = json.loads(running.read_text(encoding="utf-8"))
    assert said["quiet"] is True and said["jobs"] == []
    # the review a builder waits for is taken, one at a time; the other job still is not
    claims, _, worked, _ = _run_the_loop(monkeypatch, tmp_path, jobs=[dict(job), dict(review)])
    assert worked == ["r1"] and len(claims) == 1 and claims[0].get("only") == "codereview", (worked, claims)
    said = json.loads(running.read_text(encoding="utf-8"))
    assert said["quiet"] is True and said["jobs"] == ["r1"]          # the switch reads that it must wait for it


def test_a_long_poll_does_not_make_the_runner_look_gone_to_a_switch(tmp_path, monkeypatch):
    """A review of 0.9.89: with poll_seconds over a minute (an hour is allowed) the runner slept the whole poll, said
    nothing meanwhile, and a switch took its stale running.json for a runner that was not there: it went on and
    restarted a runner that was working. The runner now sleeps in short pieces, says what it runs between them, and
    acts on a switch's request within a couple of seconds, however long the poll."""
    quiet, running = tmp_path / runner.QUIET_FILE, tmp_path / runner.RUNNING_FILE

    def a_switch_asks(n, now):
        if n == 5:
            quiet.write_text(json.dumps({"until": now + 3600}), encoding="utf-8")

    claims, slept, worked, end = _run_the_loop(monkeypatch, tmp_path, poll="3600", on_sleep=a_switch_asks)
    assert max(slept) <= runner.LOOK_EVERY, f"the runner slept {max(slept)} s without a look"
    said = json.loads(running.read_text(encoding="utf-8"))
    assert end - said["at"] <= runner.RUNNING_EVERY + runner.LOOK_EVERY          # what it runs is said all along
    assert said["quiet"] is True                                                  # the request was read mid-poll
    assert "only" not in claims[0] and len(claims) >= 2 and all(b.get("only") == "codereview" for b in claims[1:]), claims


def test_a_full_runner_with_a_long_poll_takes_the_review_when_a_switch_asks(tmp_path, monkeypatch):
    """A fix-check of 0.9.89: a runner whose only place was taken by a builder had asked for a review, found none, and
    set its next look a whole poll ahead (an hour is allowed). The builder then asked for its review and a switch
    began: the runner said it was quiet and went on skipping the look until that old time, so the switch waited its
    whole wait on a builder that waited on a review. While a switch asks, the next look is never more than ten
    seconds after the last one, whenever that was.

    How soon is measured, by the loop's own clock (a second fix-check: the test took a review claimed at any time in
    its two minutes for "within ten seconds", and passed with the ten seconds made thirty). The second run is the one
    that holds the interval: the review is asked for after the quiet runner has just looked and found none, so it
    waits for the next look.

    What is measured is the time between two looks, at the moment each is made (a third fix-check: the test measured
    from when the review was wanted to the sleep in which it saw it taken, and allowed fourteen seconds for that; a
    review wanted six seconds after a look was taken in thirteen with the runner's rest after a look that found none
    made eighteen seconds, and the test passed). No two looks are more than the ten seconds apart, and nothing is
    allowed on top but the rounding of the clock."""

    def run(folder, switch_at, review_at):
        folder.mkdir()
        late, at, when = [], {}, []

        def on_sleep(n, now):
            if n == switch_at:              # a switch of the machine begins
                (folder / runner.QUIET_FILE).write_text(json.dumps({"until": now + 7200}), encoding="utf-8")
                at["asked"] = now
            if n == review_at:              # the builder wants its review
                late.append({"id": "r1", "kind": "codereview", "agent": "helper"})
                at["wanted"] = now

        claims, _, worked, end = _run_the_loop(monkeypatch, folder, jobs=[{"id": "j1", "kind": "call", "agent": "helper"}],
                                               poll="3600", parallel="1", on_sleep=on_sleep, late=late, when=when)
        assert worked == ["j1", "r1"], f"the review was not taken in {end - at['wanted']:.0f} s: {claims}"
        assert "only" not in claims[0] and all(b.get("only") == "codereview" for b in claims[1:])
        # (the last look is the one that took the review: while it runs the runner asks for no other)
        return _apart(when, at["asked"]), when[-1] - at["wanted"], len([t for t in when if t >= at["asked"]])

    # mid-poll, both in one moment: the far-off time of the last look is not kept
    apart, took, looks = run(tmp_path / "a", 5, 5)
    assert looks == 1 and apart <= _ROUNDING, f"a runner that a switch had asked looked for a review only {apart:.1f} s later"
    assert took <= _ROUNDING, f"the review waited {took:.1f} s for a runner that a switch had asked"
    # the switch first; the runner looks at once and finds no review; then the builder asks for one
    apart, took, looks = run(tmp_path / "b", 5, 8)
    assert looks == 2, f"{looks} looks: the run was to hold one look that found none and the next that took the review"
    assert apart <= runner.RUNNING_EVERY + _ROUNDING, f"a quiet runner went {apart:.1f} s without a look, more than its ten seconds"
    assert took <= runner.RUNNING_EVERY + _ROUNDING, f"a quiet runner let a review wait {took:.1f} s, more than its ten seconds"


def test_a_switch_that_begins_while_the_runner_asks_is_acted_on_at_once(tmp_path, monkeypatch):
    """A second fix-check of 0.9.89: a full runner with a poll of an hour asked for a review; a switch wrote its
    request while that question was on its way, and the answer was "none". The loop still held "no switch asks" and
    went to rest for the hour; the rest took its own first look, which already saw the request, as where it started,
    saw no change after it, and slept the hour: longer than the switch waits, with the builder's review untaken. The
    rest is told what the loop last acted on, and ends at its first look when that is no longer so.

    The review is wanted only after the quiet runner's next look has found none, so the run holds both intervals: from
    the look the switch began in to the next, and from that one to the look that takes the review. Each is measured
    between the looks themselves and held to the ten seconds, with nothing on top but the clock's rounding (a third
    fix-check: measured from the wanting to the sleep in which the test saw the taking, with fourteen seconds allowed,
    it passed with the rest after a look that found none made eighteen seconds)."""
    quiet, late, at, when = tmp_path / runner.QUIET_FILE, [], {}, []

    def on_claim(n, now):
        if n == 2:                          # the full runner's look for a review is on its way: a switch begins
            quiet.write_text(json.dumps({"until": now + 7200}), encoding="utf-8")
        if n == 3:                          # the quiet runner's next look, which finds none; after it the builder
            at["after"] = True              # wants its review

    def on_sleep(n, now):
        if at.pop("after", False):
            late.append({"id": "r1", "kind": "codereview", "agent": "helper"})
            at["wanted"] = now

    claims, slept, worked, end = _run_the_loop(monkeypatch, tmp_path, jobs=[{"id": "j1", "kind": "call", "agent": "helper"}],
                                               poll="3600", parallel="1", on_sleep=on_sleep, on_claim=on_claim, late=late,
                                               when=when)
    assert "only" not in claims[0] and claims[1].get("only") == "codereview"
    assert worked == ["j1", "r1"], f"the runner slept on through a switch's request: {len(claims)} claims in {sum(slept):.0f} s"
    assert len(when) == 4, f"{len(when)} looks: the run was to hold the switch's, one that found none, and the one that took the review"
    apart = _apart(when, when[1])
    assert apart <= runner.RUNNING_EVERY + _ROUNDING, f"a quiet runner went {apart:.1f} s without a look, more than its ten seconds"
    took = when[-1] - at["wanted"]
    assert took <= runner.RUNNING_EVERY + _ROUNDING, f"the review waited {took:.1f} s"


def _a_runner_beside(state, stop, saw, jobs=()):
    """A stand-in for the runner's process beside a switch, made of the runner's own two functions, called as its loop
    calls them: it reads the request and says whether it is quiet."""
    while not stop.is_set():
        asked = runner.asked_quiet(state)
        if asked:
            saw.append(json.loads((state / runner.QUIET_FILE).read_text(encoding="utf-8")))
        runner.say_running("runner-x", list(jobs), asked, state)
        stop.wait(0.2)


@pytest.mark.skipif(not shutil.which("sh") or not shutil.which("git") or __import__("os").name == "nt",
                    reason="runs the server's script from end to end: needs a POSIX system with git")
def test_the_switch_asks_the_runner_to_take_no_new_job_and_takes_the_request_back(tmp_path, monkeypatch):
    """Until 0.9.89 a job claimed between the switch's idle check and the runner's stop was stopped and put back. The
    request is the script's own (a review of 0.9.89: the test wrote the runner's answer itself, so it passed with the
    script's request taken out): here a runner made of the runner's own functions answers only what the script wrote."""
    import threading
    import time
    for d in "abc":
        (tmp_path / d).mkdir()

    def switch(folder, *args, wait="10", beside=True):
        head, src, app, env = _made_up_installation(tmp_path / folder)
        state, stop, saw = Path(env["NG_NEXT_SUTRADHAR_STATE"]), threading.Event(), []
        monkeypatch.setattr(runner, "_RUNNING_SAID", {"what": None, "at": 0.0})
        t = threading.Thread(target=_a_runner_beside, args=(state, stop, saw), daemon=True)
        if beside:
            t.start()
        try:
            r = subprocess.run(["sh", str(SCRIPT), head, "--source", str(src), *args], capture_output=True, text=True,
                               env={**env, "NG_NEXT_SUTRADHAR_QUIET_WAIT": wait})
        finally:
            stop.set()
            if beside:
                t.join(5)
        return r, state, saw

    r, state, saw = switch("a")
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "the runner takes no new job while the switch waits" in r.stdout, r.stdout
    assert r.stdout.index("takes no new job") < r.stdout.index("idle after")
    assert saw and saw[0]["until"] > time.time() + 1800, "the runner never read a request of the script's"
    assert not (state / "quiet.json").exists() and not list(state.glob(".quiet.json.*"))      # taken back; nothing half written left
    # a runner that says nothing (an older one): said in the log, and the switch goes on as before
    r, state, saw = switch("b", wait="2", beside=False)
    assert r.returncode == 0 and "did not answer the request to take no new job" in r.stdout, (r.stdout, r.stderr)
    assert not (state / "quiet.json").exists()
    # a switch that stops after it asked (another job still runs when its wait is over) takes the request back too
    (tmp_path / "c" / "busy").write_text("1\n", encoding="utf-8")
    r, state, saw = switch("c", "--wait", "0")
    assert r.returncode == 3 and "still running" in r.stdout, (r.stdout, r.stderr)
    assert saw, "the switch stopped before it had asked: this would check the removal of a file that never was"
    assert not (state / "quiet.json").exists()


@pytest.mark.skipif(not shutil.which("sh") or not shutil.which("git") or __import__("os").name == "nt",
                    reason="runs the server's script from end to end: needs a POSIX system with git")
def test_the_switch_asks_again_while_it_waits(tmp_path):
    """A fix-check of 0.9.89 found the Windows wait's request could run out while the machine slept; the server's
    script wrote its request once and never again, the same fault behind a longer time (a suspended machine). While
    it waits for jobs it writes the request again at every look, so one that ran out stands again within seconds."""
    import time
    head, src, app, env = _made_up_installation(tmp_path)
    state, busy = Path(env["NG_NEXT_SUTRADHAR_STATE"]), tmp_path / "busy"
    busy.write_text("1\n", encoding="utf-8")
    p = subprocess.Popen(["sh", str(SCRIPT), head, "--source", str(src)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, env={**env, "NG_NEXT_SUTRADHAR_QUIET_WAIT": "0"})
    try:
        for _ in range(100):
            if (state / "quiet.json").exists():
                break
            time.sleep(0.1)
        assert runner.asked_quiet(state) is True
        time.sleep(1)                   # (the script is in its wait for the job by now)
        # as a suspended machine finds it on waking: the request's time is over
        (state / "quiet.json").write_text(json.dumps({"until": time.time() - 5}), encoding="utf-8")
        assert runner.asked_quiet(state) is False
        again = False
        for _ in range(150):
            again = runner.asked_quiet(state)
            if again or p.poll() is not None:
                break
            time.sleep(0.1)
        assert again, "the request that ran out was not written again while the switch waited"
    finally:
        busy.unlink()
        out = p.communicate(timeout=60)[0]
    assert p.returncode == 0 and "idle after" in out, out
    assert not (state / "quiet.json").exists() and not list(state.glob(".quiet.json.*"))


PS = shutil.which("powershell") or shutil.which("pwsh")
WAIT = SCRIPT.parent / "switch-wait.ps1"


def _says(state, jobs, quiet, age=0):
    """What the runner writes for a switch to read, written whole as the runner writes it."""
    import os
    import time
    tmp = state / "running.tmp"
    tmp.write_text(json.dumps({"runner": "runner-x", "jobs": jobs, "quiet": quiet, "at": int(time.time()) - age}), encoding="utf-8")
    for _ in range(50):                     # the script may be reading the old one in this instant (Windows)
        try:
            os.replace(tmp, state / "running.json")
            return
        except OSError:
            time.sleep(0.05)
    raise AssertionError("running.json could not be written")


def _wait(state, *args):
    return subprocess.Popen([PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(WAIT), "-State", str(state), *args],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


@pytest.mark.skipif(not PS, reason="runs the Windows wait itself: needs PowerShell")
def test_the_windows_wait_is_not_ended_by_a_stale_read_and_asks_whole(tmp_path):
    """A review of 0.9.89: the wait of the Windows switch was run by no test, and one stale or failed read of
    running.json after its first half minute ended it ("not waited for"), so a laptop that slept during the wait had
    its working runner restarted. The wait is a file of its own now and is run here: a stale read ends nothing, the
    runner's fresh word is waited for, and the request it writes is one the runner can read at any instant."""
    import time
    me = "11111111-2222-3333-4444-555555555555"
    _says(tmp_path, ["another-job", me], True, age=3600)            # as left behind by a machine that then slept
    p = _wait(tmp_path, "-Except", me, "-Every", "1", "-Reads", "8", "-Wait", "600")
    try:
        for _ in range(300):                # the script's own request, read by the runner's own function
            if (tmp_path / "quiet.json").exists():
                break
            time.sleep(0.1)
        assert runner.asked_quiet(tmp_path) is True
        assert not (tmp_path / "quiet.json").read_bytes().startswith(b"\xef\xbb\xbf") and not list(tmp_path.glob("quiet.json.*"))
        time.sleep(2.5)                     # stale reads meanwhile: nothing ends
        assert p.poll() is None, "one stale read ended the wait"
        _says(tmp_path, ["another-job", me], True)                  # the runner is awake again, and still working
        time.sleep(2.5)
        assert p.poll() is None, "the wait ended while another job ran"
        _says(tmp_path, [me], True)                                 # only the job that started the switch is left
        out = p.communicate(timeout=30)[0]
    finally:
        if p.poll() is None:
            p.kill()
    assert p.returncode == 0 and "idle after" in out and "not waited for" not in out, out


@pytest.mark.skipif(not PS, reason="runs the Windows wait itself: needs PowerShell")
def test_the_windows_wait_goes_on_without_a_runner_and_stops_when_jobs_still_run(tmp_path):
    """The other ends of the Windows wait: no runner answers (an older one), a runner that never says it is quiet,
    and jobs that still run when the wait is over."""
    for d in "abc":
        (tmp_path / d).mkdir()
    # no runner says anything: after the reads it is given, the switch goes on without waiting
    out = _wait(tmp_path / "a", "-Every", "1", "-Reads", "3").communicate(timeout=60)[0]
    assert "has said nothing in 3 reads" in out and "not waited for" in out, out
    # a runner that says what it runs but never that it takes no new job: the same, said differently
    _says(tmp_path / "b", [], False)
    out = _wait(tmp_path / "b", "-Every", "1", "-Reads", "3").communicate(timeout=60)[0]
    assert "has not answered the request" in out, out
    # another job still runs when the wait is over: it throws, so the switch changes nothing
    _says(tmp_path / "c", ["another-job"], True)
    p = _wait(tmp_path / "c", "-Every", "1", "-Wait", "2")
    out = p.communicate(timeout=60)[0]
    assert p.returncode != 0 and "1 job(s) still running after 2 s; nothing was changed" in out, out


@pytest.mark.skipif(not PS, reason="runs the Windows wait itself: needs PowerShell")
def test_the_windows_wait_asks_again_when_its_request_ran_out(tmp_path, monkeypatch):
    """A fix-check of 0.9.89: the request runs out by the clock, and it was written again only every twelve reads. A
    laptop that slept longer than the request's time straight after it was written woke with a runner that read a
    request already over, said it took jobs as usual, and twelve fresh reads of that ended the wait ("not waited
    for") before the request was ever written again: the working runner was restarted. Here the request is given two
    seconds to stand (-Wait -298: the wait's time plus five minutes), and the runner, made of the runner's own
    functions and holding another job, starts only after they are over. The wait must ask again, be answered, and
    then find that job (with a wait of less than nothing, it stops there: nothing may be changed).

    Three reads are all the wait is given (a second fix-check: with eight, the runner answered long before they were
    used up, and the test passed with the dropping of the counted reads taken out). Reads are a second apart and the
    request stands two seconds, so the third read is the one that finds it run out: if what was counted before is
    kept, that read ends the wait. Both counts are run: the reads that found no word of the runner at all, and the
    reads in which the runner said what it runs but not that it takes no new job."""
    import threading
    import time

    def slept_past_its_request(folder, says_first):
        folder.mkdir()
        stop, saw = threading.Event(), []
        monkeypatch.setattr(runner, "_RUNNING_SAID", {"what": None, "at": 0.0})
        t = threading.Thread(target=_a_runner_beside, args=(folder, stop, saw, ["another-job"]), daemon=True)
        if says_first:                      # the runner's word from before the request: it takes jobs as usual
            _says(folder, ["another-job"], False)
        p = _wait(folder, "-Every", "1", "-Reads", "3", "-Wait", "-298")
        try:
            for _ in range(300):
                if (folder / "quiet.json").exists():
                    break
                time.sleep(0.1)
            first = json.loads((folder / "quiet.json").read_text(encoding="utf-8-sig"))["until"]
            # the machine "sleeps" until the request's time is over and the wait has made its third read
            time.sleep(max(0.0, first - time.time()) + 2.0)
            t.start()
            out = p.communicate(timeout=60)[0]
        finally:
            stop.set()
            if p.poll() is None:
                p.kill()
        assert "not waited for" not in out, f"a runner that was working was taken for one that does not answer: {out}"
        assert p.returncode != 0 and "1 job(s) still running" in out, out
        assert saw and saw[-1]["until"] > first, "the runner never read a request written again"

    slept_past_its_request(tmp_path / "a", says_first=False)        # reads that found nothing ($mute)
    slept_past_its_request(tmp_path / "b", says_first=True)         # reads that found it not quiet ($deaf)


@pytest.mark.skipif(not PS, reason="runs the Windows wait itself: needs PowerShell")
def test_the_windows_wait_writes_its_request_again_every_minute(tmp_path, monkeypatch):
    """A second fix-check of 0.9.89: no test ran the ordinary branch, the request written again once a minute while
    the wait is awake (the tests above run only the one that finds it already run out). The minute is the script's
    own, so this test takes a little over a minute: a runner holding another job answers, the wait goes on, and the
    request's time must move on by the minute that passed.

    By the minute, and not by more (a third fix-check: "at least 60 s on, in under 80 s" passed with the script's
    minute made 75 seconds). The request's time is the moment the script wrote it plus a fixed length, so how far it
    moved is the time between the two writings by the script's own clock. The script looks once at each read, a
    second apart here: the second writing is due 60 to 61 seconds after the first, and four more are allowed for a
    busy machine, no more."""
    import threading
    import time
    stop, saw = threading.Event(), []
    monkeypatch.setattr(runner, "_RUNNING_SAID", {"what": None, "at": 0.0})
    t = threading.Thread(target=_a_runner_beside, args=(tmp_path, stop, saw, ["another-job"]), daemon=True)
    p = _wait(tmp_path, "-Every", "1", "-Wait", "600")

    def until():
        try:
            return json.loads((tmp_path / "quiet.json").read_text(encoding="utf-8-sig"))["until"]
        except (OSError, ValueError):       # being replaced in this instant
            return None

    try:
        for _ in range(300):
            if (tmp_path / "quiet.json").exists():
                break
            time.sleep(0.1)
        first = again = until()
        assert first, "the wait wrote no request"
        t.start()
        began = time.time()
        while time.time() - began < 90 and p.poll() is None and again == first:
            time.sleep(0.5)
            again = until() or again
        took, going = time.time() - began, p.poll() is None
    finally:
        stop.set()
        if p.poll() is None:
            p.kill()
        out = p.communicate(timeout=30)[0]
    assert going, f"the wait ended while another job ran: {out}"
    assert again != first, f"the request was not written again in {took:.0f} s of waiting: {out}"
    moved = again - first
    assert 60 <= moved <= 65, f"the request was written again {moved:.0f} s after the first, not once a minute: {out}"
    assert took < 70, f"the request was written again only after {took:.0f} s"


def test_the_windows_switch_waits_for_the_runner_before_it_changes_anything():
    """The Windows script itself cannot be run by a test (it registers a scheduled task); its order is read from its
    text: the wait for the runner (the text of switch-wait.ps1, which the tests above run) comes before the fetch, and
    the request is taken back however the switch ends."""
    text = (SCRIPT.parent / "switch-laptop.ps1").read_text(encoding="utf-8")
    assert "[string]$Except" in text and "[int]$Wait = 1800" in text
    body = text.index('@"')
    assert text.index("Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'switch-wait.ps1')") < body
    assert body < text.index("$waitText", body) < text.index("-Wait $Wait", body) < text.index("git fetch -q")
    assert text.index("} finally {") < text.index("Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path", text.index("} finally {"))
    wait = WAIT.read_text(encoding="utf-8")
    assert "Set-Content" not in wait and "[System.IO.File]::Replace" in wait      # the request is written whole
    assert "$made * $Every" in wait                                               # time is counted in reads, not from the clock


