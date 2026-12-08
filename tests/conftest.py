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
    runner.HELPER_SAID["why"] = None
    monkeypatch.setattr(runner, "PLACE_TOGETHER", False)      # one test client is not shared between threads
