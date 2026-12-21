# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Shared by all tests."""
import contextlib
import os
import shutil
import sys
import tempfile

import pytest

_OWN_HOME: dict = {}


def pytest_configure(config):
    """A home folder of the run's own, before any module of the tool is read (1.3.5).

    Where a variable names no folder the tool looks under the user's home: the session archive (~/sutradhar/archive),
    the nightly dumps, the console's configuration and the keys (~/.config/sutradhar), a runner's state
    (~/.local/state/sutradhar), and what the model CLIs keep (~/.claude, ~/.codex, ~/.grok). On a machine that runs
    the tool those are the installation's own: a test that left a variable unset read the live archive, and one wrote
    into the live state folder. Every such default now leads into a folder made for this run and removed after it.
    (POSIX, where a server is. Git finds a name to commit with there; a browser test finds the browsers that are
    installed.)"""
    config.addinivalue_line("markers", "only_on(name): a test for one operating system (os.name, such as nt); on any "
                                       "other it is skipped, by this mark and by nothing else")
    if os.name != "posix" or _OWN_HOME:
        return
    real = os.path.expanduser("~")
    made = tempfile.mkdtemp(prefix="sutradhar-tests-home.")
    keys = ("HOME", "PLAYWRIGHT_BROWSERS_PATH", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME")
    _OWN_HOME.update(made=made, was={k: os.environ.get(k) for k in keys})
    browsers = os.path.join(real, ".cache", "ms-playwright")
    if "PLAYWRIGHT_BROWSERS_PATH" not in os.environ and os.path.isdir(browsers):
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = browsers
    for k in keys[2:]:
        os.environ.pop(k, None)
    for k in PG_SETTINGS:               # nothing the shell was started with names a PostgreSQL for the tests (1.3.5)
        os.environ.pop(k, None)
    with open(os.path.join(made, ".gitconfig"), "w", encoding="utf-8") as f:
        f.write("[user]\n\tname = Test\n\temail = test@example.org\n[init]\n\tdefaultBranch = main\n")
    os.environ["HOME"] = made


def pytest_unconfigure(config):
    if _OWN_HOME:
        for k, v in _OWN_HOME["was"].items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(_OWN_HOME["made"], ignore_errors=True)
        _OWN_HOME.clear()


def pytest_collection_modifyitems(config, items):
    """A test marked only_on is skipped on every other operating system, here and nowhere else, and is listed for the
    proof (deploy/prove.py), which takes a skip for a test of another system only from this list: never from the words
    of a skip's message (1.3.5, from the second reading)."""
    other = []
    for item in items:
        mark = item.get_closest_marker("only_on")
        if mark and mark.args and os.name != mark.args[0]:
            item.add_marker(pytest.mark.skip(reason=f"a test for {mark.args[0]}; this is {os.name}"))
            other.append(item.nodeid)
    where = os.environ.get("NG_NEXT_SUTRADHAR_PROVE_OTHER_SYSTEM")
    if where:
        with open(where, "a", encoding="utf-8") as f:
            f.write("".join(n + "\n" for n in other))


PG_SETTINGS = ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE", "PGSERVICE", "PGSERVICEFILE", "PGPASSFILE",
               "PGOPTIONS", "PGSSLMODE")
_OWN_CLUSTER: dict = {}


def not_a_throwaway_cluster(env, ask, is_file=os.path.isfile, real=os.path.realpath) -> str:
    """The sentence the suite stops with unless the PostgreSQL it would use is one deploy/testpg.sh made to be thrown
    away, found by three things that must agree: the variable that script sets names a folder, the mark it leaves is in
    that folder, and the cluster the suite reaches says its data is kept there. "" when it is one.

    Until 1.3.5 the suite looked only for a database by the name an installation's usually has, and so could still run
    in the cluster of one whose database is named otherwise in its service file. Now nothing is guessed about
    installations: the suite makes a database only where it has found its own cluster. `ask(sql)` asks that cluster."""
    how = ('Run deploy/prove.sh, which makes a PostgreSQL of its own and throws it away, or: '
           'MADE=$(deploy/testpg.sh start) && eval "$MADE", then run the tests again.')
    folder = env.get("NG_NEXT_SUTRADHAR_TEST_PG") or ""
    if not folder or not env.get("NG_NEXT_SUTRADHAR_ADMIN_PSQL"):
        return "The tests make databases only in a PostgreSQL made for them to be thrown away, and none is named here. " + how
    if not is_file(os.path.join(folder, "made-by-testpg")):
        return f"{folder} is not a PostgreSQL that deploy/testpg.sh made (its mark is not there). " + how
    try:
        data = ask("show data_directory").strip()
    except Exception as e:              # noqa: BLE001
        return f"The PostgreSQL of this run ({folder}) cannot be reached ({str(e)[:120]}): it did not start, or it is gone. " + how
    if not data or real(data) != real(os.path.join(folder, "data")):
        return (f"The PostgreSQL the tests would use keeps its data in {data or 'a place it does not say'}, not in {folder}: "
                "it is not the one made for this run, and may be an installation's. " + how)
    return ""


def own_cluster() -> None:
    """Called before a fixture makes anything in a database: stops the whole run unless the cluster is the run's own."""
    if _OWN_CLUSTER.get("ok"):
        return
    from sutradhar_db import store
    stop = not_a_throwaway_cluster(os.environ, lambda sql: store.admin_psql(sql, "postgres", tuples=True))
    if stop:
        pytest.exit(stop, returncode=4)
    _OWN_CLUSTER["ok"] = True


@pytest.fixture(autouse=True, scope="session")
def nothing_is_asked_of_a_cluster_that_is_not_the_runs_own():
    """Every word the suite says to a cluster's administrator goes through store.admin_psql: making a database, a login,
    dropping one. For the whole run that function first finds the cluster to be the run's own throwaway one, and ends
    the run otherwise. So no fixture and no test can make anything in another cluster, whether or not it uses the
    helper below (1.3.5, from the second reading: two fixtures made their database without it)."""
    try:
        from sutradhar_db import store
    except ImportError:                 # a machine without the database driver runs no test that needs a database
        yield
        return
    real = store.admin_psql

    def guarded(sql, db, tuples=False):
        if not _OWN_CLUSTER.get("ok"):
            stop = not_a_throwaway_cluster(os.environ, lambda q: real(q, "postgres", tuples=True))
            if stop:
                pytest.exit(stop, returncode=4)
            _OWN_CLUSTER["ok"] = True
        return real(sql, db, tuples)
    store.admin_psql = guarded
    try:
        yield
    finally:
        store.admin_psql = real


@contextlib.contextmanager
def made_in_the_cluster(db: str):
    """For a fixture that makes a database and logins of its own: gives (patch, logins).

    `patch` is a MonkeyPatch for everything the fixture changes in this process (the environment, a function of a
    module): all of it is put back when the fixture ends. `logins` is a list the fixture adds each login's name to
    before it asks for the login. When the fixture ends, and also when its setup stops half-way, the database and
    those logins are dropped. Before 1.3.5 a setup that failed after its first step left its database and logins in
    the cluster for good, and the environment and `signing.db_role` it had set stayed for every test after it."""
    from sutradhar_db import store
    own_cluster()                       # before anything is made: only in a PostgreSQL that is the run's own (1.3.5)
    patch, logins = pytest.MonkeyPatch(), []
    try:
        yield patch, logins
    finally:
        failing = sys.exc_info()[0] is not None
        problems = []
        for sql in [f'drop database if exists "{db}" with (force)'] + [f'drop role if exists "{r}"' for r in logins]:
            try:
                store.admin_psql(sql, "postgres")
            except Exception as e:      # noqa: BLE001  the rest is still dropped
                problems.append(f"{sql}: {e}")
        patch.undo()
        if problems and not failing:    # (a failure already on its way is the one to show)
            raise RuntimeError("left in the cluster: " + "; ".join(problems))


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
