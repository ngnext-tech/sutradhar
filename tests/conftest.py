# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Shared by all tests."""
import pytest


@pytest.fixture(autouse=True)
def no_real_proof_run(monkeypatch, tmp_path_factory):
    """A job handled in a test must not start the real CLI to prove the check is called."""
    from sutradhar_agent import runner
    monkeypatch.setattr(runner, "gate_unproven", lambda cli="claude": "")
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_HELPER_TOOL", "claude")   # the owner of the test installation chose one
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_READ_WORDS", "no")        # no test asks a real model what his words mean
    # The tests from before 1.3.2 ask when a ticket comes back, and read it off his list; that the chief looks first is
    # asked in tests/test_back_to_the_chief.py, which turns it on.
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_ENDED_WORK_TO_CHIEF", "no")
    # A test that runs the check in this process (gate.main) starts its time limit, which ends the whole process when it
    # runs out (as it must in the CLI's hook, where the process ends at once anyway). Left at 22 seconds, it ended the
    # test run itself, unsaid, once the suite ran longer than that after such a test. A test of the limit sets its own.
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_GATE_LIMIT", "3600")
    # The suite may itself be run by a job (a builder agent running the tests): what that job's environment says of
    # the job, its run and its thread is not the tests' (two tests failed inside a job, and passed outside one).
    # A continued run also carries the session it goes on with (RESUME and its word), which is not the tests' either.
    for name in ("NG_NEXT_SUTRADHAR_JOB", "NG_NEXT_SUTRADHAR_RUN", "NG_NEXT_SUTRADHAR_THREAD",
                 "NG_NEXT_SUTRADHAR_RESUME", "NG_NEXT_SUTRADHAR_RESUME_SAY"):
        monkeypatch.delenv(name, raising=False)
    # No test writes this machine's own state folder (1.0.6). One test ran the switch script with a ticket and without
    # this, and the script left its "the switch stopped" note where the machine's real runner looks: on a machine
    # that runs Sutradhar, the real runner then tried, every few seconds until the next real switch, to report a
    # switch that never was to a ticket that does not exist. A test that wants another folder sets its own.
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_STATE", str(tmp_path_factory.mktemp("state")))
    runner.HELPER_SAID["why"] = None
    monkeypatch.setattr(runner, "PLACE_TOGETHER", False)      # one test client is not shared between threads
