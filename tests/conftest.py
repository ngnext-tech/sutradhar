# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Shared by all tests."""
import pytest


@pytest.fixture(autouse=True)
def no_real_proof_run(monkeypatch):
    """A job handled in a test must not start the real CLI to prove the check is called."""
    from sutradhar_agent import runner
    monkeypatch.setattr(runner, "gate_unproven", lambda cli="claude": "")
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_HELPER_TOOL", "claude")   # the owner of the test installation chose one
    # A test that runs the check in this process (gate.main) starts its time limit, which ends the whole process when it
    # runs out (as it must in the CLI's hook, where the process ends at once anyway). Left at 22 seconds, it ended the
    # test run itself, unsaid, once the suite ran longer than that after such a test. A test of the limit sets its own.
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_GATE_LIMIT", "3600")
    # The suite may itself be run by a job (a builder agent running the tests): what that job's environment says of
    # the job, its run and its thread is not the tests' (two tests failed inside a job, and passed outside one).
    for name in ("NG_NEXT_SUTRADHAR_JOB", "NG_NEXT_SUTRADHAR_RUN", "NG_NEXT_SUTRADHAR_THREAD"):
        monkeypatch.delenv(name, raising=False)
    runner.HELPER_SAID["why"] = None
    monkeypatch.setattr(runner, "PLACE_TOGETHER", False)      # one test client is not shared between threads
