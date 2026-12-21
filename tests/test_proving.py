# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a proof is (1.3.5): a PostgreSQL of the run's own, found to be that before a database is made in it; fixtures
that leave nothing behind; every test matched with one that ran; a record signed by the script that saw the run."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import conftest

REPO = Path(__file__).resolve().parent.parent
DEPLOY = REPO / "deploy"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, DEPLOY / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


prove, release = _load("prove"), _load("release")


# ---------------------------------------------------------------- only in a PostgreSQL that is the run's own

def test_the_suite_makes_databases_only_in_a_cluster_it_found_to_be_its_own(tmp_path):
    """The first reading of 1.3.5: the suite looked for a database by the name an installation's usually has, and so
    could run in the cluster of one whose database is named otherwise. Nothing is guessed now: three things must agree
    that the cluster is one deploy/testpg.sh made to be thrown away."""
    said = conftest.not_a_throwaway_cluster
    mine = tmp_path / "sutradhar-testpg.abc"
    (mine / "data").mkdir(parents=True)
    (mine / "made-by-testpg").write_text("made by deploy/testpg.sh", encoding="utf-8")
    env = {"NG_NEXT_SUTRADHAR_TEST_PG": str(mine), "NG_NEXT_SUTRADHAR_ADMIN_PSQL": "psql -h x"}
    here = lambda sql: str(mine / "data") + "\n"
    assert said(env, here) == ""
    # none named: an installation's cluster may be what the defaults reach, whatever its database is called
    stop = said({}, here)
    assert "none is named here" in stop and "deploy/prove.sh" in stop and "deploy/testpg.sh start" in stop
    assert said({"NG_NEXT_SUTRADHAR_TEST_PG": str(mine)}, here) != ""               # the folder named, and not how to reach it
    # named, but the mark the script leaves is not there
    other = tmp_path / "elsewhere"
    (other / "data").mkdir(parents=True)
    assert "its mark is not there" in said({**env, "NG_NEXT_SUTRADHAR_TEST_PG": str(other)}, here)
    # the mark is there, but the cluster that answers keeps its data somewhere else: it is not the one that was made
    assert "may be an installation's" in said(env, lambda sql: "/var/lib/postgresql/16/main\n")
    # it does not answer at all: it did not start, and nothing is made anywhere
    def gone(sql):
        raise RuntimeError("psql failed (2): connection refused")
    assert "cannot be reached" in said(env, gone) and "it did not start" in said(env, gone)


@pytest.mark.skipif(os.name != "posix", reason="a server is a POSIX machine")
def test_a_run_without_its_own_cluster_stops_before_a_fixture_makes_anything(tmp_path):
    """The whole run ends, with the sentence, at the first fixture that would make a database: asked of a real run."""
    test = tmp_path / "test_one.py"
    test.write_text("import conftest\n\ndef test_it():\n    with conftest.made_in_the_cluster('sutradhar_test_0c0c0c0c'):\n        pass\n", encoding="utf-8")
    shutil.copy(REPO / "tests" / "conftest.py", tmp_path / "conftest.py")
    env = {k: v for k, v in os.environ.items() if k not in ("NG_NEXT_SUTRADHAR_TEST_PG", "NG_NEXT_SUTRADHAR_ADMIN_PSQL")}
    ran = tmp_path / "ran"
    env.update(PYTHONPATH=str(REPO), NG_NEXT_SUTRADHAR_ADMIN_PSQL=f"sh -c 'touch {ran}' --")
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(test)], capture_output=True, text=True, env=env, cwd=tmp_path)
    assert r.returncode == 4 and "none is named here" in r.stdout + r.stderr, (r.stdout, r.stderr)
    assert not ran.exists(), "the cluster's administrator was asked for something before the cluster was known to be the run's own"


def test_no_fixture_can_make_a_database_without_the_check(tmp_path):
    """The second reading of 1.3.5: two fixtures made their database with store.init_db itself, past the helper that
    looks at the cluster first. For the whole run every word to a cluster's administrator goes through the look, so a
    fixture or a test that goes straight to the store is stopped as well. Asked of a real run."""
    test = tmp_path / "test_one.py"
    test.write_text("import pytest\nfrom sutradhar_db import store\n\n@pytest.fixture()\ndef db():\n"
                    "    store.init_db('sutradhar_test_0d0d0d0d')\n    yield\n\ndef test_it(db):\n    pass\n", encoding="utf-8")
    shutil.copy(REPO / "tests" / "conftest.py", tmp_path / "conftest.py")
    env = {k: v for k, v in os.environ.items() if k not in ("NG_NEXT_SUTRADHAR_TEST_PG", "NG_NEXT_SUTRADHAR_ADMIN_PSQL")}
    ran = tmp_path / "ran"
    env.update(PYTHONPATH=str(REPO), NG_NEXT_SUTRADHAR_ADMIN_PSQL=f"sh -c 'touch {ran}' --")
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(test)], capture_output=True, text=True, env=env, cwd=tmp_path)
    assert r.returncode == 4 and "none is named here" in r.stdout + r.stderr, (r.stdout, r.stderr)
    assert not ran.exists(), "a fixture reached the cluster's administrator before the cluster was known to be the run's own"
    # and in this very run the store's way to the administrator is the guarded one
    from sutradhar_db import store
    assert store.admin_psql.__name__ == "guarded" and conftest._OWN_CLUSTER.get("ok") in (True, None)
    # the two fixtures the reading named look at the cluster themselves as well, before they make anything
    for name in ("test_background.py", "test_seed_demo.py"):
        text = (REPO / "tests" / name).read_text(encoding="utf-8")
        assert text.count("store.init_db(") == 1 and text.index("conftest.own_cluster()") < text.index("store.init_db("), name


@pytest.mark.skipif(os.name != "posix", reason="a server is a POSIX machine")
def test_the_run_has_a_home_folder_of_its_own_and_no_inherited_way_to_a_postgres():
    from sutradhar_console import archive, auth
    home, was = Path.home(), conftest._OWN_HOME["was"]["HOME"]
    assert home.name.startswith("sutradhar-tests-home.") and str(home) == conftest._OWN_HOME["made"] and was and Path(was) != home
    for where in (archive.root(), auth.conf_dir(), Path("~/.local/state/sutradhar").expanduser(), Path("~/.claude").expanduser()):
        assert not str(Path(where).resolve()).startswith(str(Path(was).resolve()) + os.sep), where
    assert "name = Test" in (home / ".gitconfig").read_text(encoding="utf-8")
    assert not [k for k in conftest.PG_SETTINGS if k in os.environ]


def test_a_setup_that_stops_half_way_leaves_nothing_in_the_cluster_or_the_process(monkeypatch):
    """Before 1.3.5 a fixture that failed after its first step left its database and its logins in the cluster for good
    (logins are cluster-wide), and what it had set in the environment stayed for every test after it."""
    from sutradhar_db import signing, store
    ran = []
    monkeypatch.setattr(store, "admin_psql", lambda sql, db, tuples=False: ran.append((sql, db)) or "")
    monkeypatch.setattr(conftest, "_OWN_CLUSTER", {"ok": True})
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_KEYS", raising=False)
    role_of = signing.db_role
    with pytest.raises(RuntimeError, match="half way"):
        with conftest.made_in_the_cluster("sutradhar_test_0a0a0a0a") as (patch, logins):
            patch.setenv("NG_NEXT_SUTRADHAR_KEYS", "/somewhere")
            patch.setattr(signing, "db_role", lambda name: "other_" + name)
            logins.append("sut_t0a0a0a0a_console")
            logins.append("sut_t0a0a0a0a_owner")              # named before it was asked for: it may or may not exist
            raise RuntimeError("stopped half way")
    assert ran == [('drop database if exists "sutradhar_test_0a0a0a0a" with (force)', "postgres"),
                   ('drop role if exists "sut_t0a0a0a0a_console"', "postgres"), ('drop role if exists "sut_t0a0a0a0a_owner"', "postgres")]
    assert "NG_NEXT_SUTRADHAR_KEYS" not in os.environ and signing.db_role is role_of
    ran.clear()

    def fails_once(sql, db, tuples=False):
        ran.append(sql)
        if "drop database" in sql:
            raise RuntimeError("psql failed (1): the database is being accessed")
        return ""
    monkeypatch.setattr(store, "admin_psql", fails_once)
    with pytest.raises(RuntimeError, match="left in the cluster: drop database"):
        with conftest.made_in_the_cluster("sutradhar_test_0b0b0b0b") as (patch, logins):
            logins.append("sut_t0b0b0b0b_console")
    assert len(ran) == 2 and "drop role" in ran[1]


@pytest.mark.skipif(not shutil.which("sh"), reason="needs a POSIX shell")
def test_the_scripts_parse_and_a_cluster_that_does_not_start_ends_the_run():
    for name in ("testpg.sh", "prove.sh", "rehearse.sh", "switch.sh", "stage.sh"):
        assert subprocess.run(["sh", "-n", str(DEPLOY / name)]).returncode == 0, name
    assert subprocess.run(["sh", str(DEPLOY / "testpg.sh")], capture_output=True).returncode == 2
    r = subprocess.run(["sh", str(DEPLOY / "testpg.sh"), "stop", "/etc"], capture_output=True, text=True)
    assert r.returncode == 2 and "not a folder this script made" in r.stderr           # it removes only what it made
    assert subprocess.run(["sh", str(DEPLOY / "prove.sh"), "--bogus"], capture_output=True).returncode == 2
    assert subprocess.run(["sh", str(DEPLOY / "prove.sh"), "--commit", "zz", "--source", "x"], capture_output=True).returncode == 2
    assert subprocess.run(["sh", str(DEPLOY / "rehearse.sh"), "--bogus"], capture_output=True).returncode == 2
    r = subprocess.run(["sh", str(DEPLOY / "rehearse.sh"), "--dump", "/nonexistent/x.dump"], capture_output=True, text=True)
    assert r.returncode == 3 and "no nightly dump to rehearse on" in r.stderr
    # The first reading of 1.3.5: eval "$(testpg.sh start)" loses the code of a start that failed. Both scripts take the
    # output first and look at the code, then look for the mark the script leaves, before they go on.
    for name, stop in (("prove.sh", "the PostgreSQL of the run's own did not start; nothing was run"),
                       ("rehearse.sh", "the PostgreSQL of the rehearsal's own did not start; nothing was restored")):
        text = (DEPLOY / name).read_text(encoding="utf-8")
        assert 'eval "$(sh deploy/testpg.sh start)"' not in text and "MADE=$(sh deploy/testpg.sh start) ||" in text, name
        assert text.index("MADE=$(sh deploy/testpg.sh start) ||") < text.index('eval "$MADE"') < text.index('[ -f "$PG/made-by-testpg" ]'), name
        assert stop in text and "unset PGHOST PGPORT" in text and text.index("unset PGHOST PGPORT") < text.index("MADE=$(sh deploy/testpg.sh start)"), name


@pytest.mark.skipif(os.name != "posix" or not shutil.which("git"), reason="needs a POSIX system with git")
def test_the_proof_is_of_a_private_checkout_pinned_to_the_full_commit(tmp_path):
    """The first reading of 1.3.5: the commit and that the checkout was clean were read once, at the start, and the
    record was written for that commit after the run, whatever the files had become meanwhile. The run is made in a
    checkout of its own, and that is looked at again before the record is written."""
    text = (DEPLOY / "prove.sh").read_text(encoding="utf-8")
    assert text.index('git clone -q "$HERE" "$WORK/app"') < text.index('checkout -q --detach "$FULL"') < text.index('--inside "$FULL"')
    assert text.count("pinned ||") == 2 and text.rindex("pinned ||") < text.index('deploy/prove.py record "$OUT"')
    # a private checkout that is not at the commit it is told, or holds a change, proves nothing
    def git(*a):
        return subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "user.name=T", "-c", "user.email=t@example.org", *a],
                              cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()
    git("init", "-q", "-b", "main")
    for d in ("deploy", "tests"):
        (tmp_path / d).mkdir()
    for name in ("prove.sh", "prove.py", "release.py", "testpg.sh"):
        shutil.copy(DEPLOY / name, tmp_path / "deploy" / name)
    git("add", "-A"); git("commit", "-q", "-m", "one")
    head = git("rev-parse", "HEAD")
    run = lambda sha: subprocess.run(["sh", str(tmp_path / "deploy" / "prove.sh"), "--inside", sha], capture_output=True, text=True,
                                     env={**os.environ, "NG_NEXT_SUTRADHAR_STATE": str(tmp_path / "state")})
    r = run("0" * 40)
    assert r.returncode == 3 and "the private checkout is not at " + "0" * 40 in r.stderr, (r.stdout, r.stderr)
    (tmp_path / "tests" / "test_new.py").write_text("def test_it():\n    pass\n", encoding="utf-8")
    r = run(head)
    assert r.returncode == 3 and "with nothing changed" in r.stderr and not (tmp_path / "state").exists(), (r.stdout, r.stderr)


# ---------------------------------------------------------------- what was really run

def test_every_test_file_is_found_in_any_folder_and_is_in_exactly_one_part(tmp_path):
    files = {f: (REPO / f).stat().st_size for f in prove.test_files()}
    assert "tests/test_proving.py" in files and "tests/conftest.py" not in files and len(files) > 30
    for parts in (1, 3, 9, 200):
        groups = prove.plan(files, parts)
        assert sorted(f for g in groups for f in g) == sorted(files) and len(groups) == min(parts, len(files))
    # a test file in a folder under tests/ is a test file too (the first reading of 1.3.5: only the top folder was listed)
    (tmp_path / "tests" / "deep" / "er").mkdir(parents=True)
    for f in ("tests/test_top.py", "tests/deep/test_mid.py", "tests/deep/er/test_low.py", "tests/deep/helper.py"):
        (tmp_path / f).write_text("", encoding="utf-8")
    assert prove.test_files(tmp_path) == ["tests/deep/er/test_low.py", "tests/deep/test_mid.py", "tests/test_top.py"]
    assert prove.inventory_hash(prove.test_files(tmp_path)) == release.inventory_hash(prove.test_files(tmp_path))


def _a_run(out, cases, codes, collected, other=("tests/test_b.py::test_four",)):
    """A made-up run as pytest leaves it: one JUnit file and one exit code a part, what was collected, and the tests
    that carry the mark of another operating system (as the suite lists them while it collects)."""
    (out / "other-system.txt").write_text("".join(f"{t}\n" for t in other), encoding="utf-8")
    for part, rows in cases.items():
        body = "".join(f'<testcase classname="{c}" name="{n}">{inner}</testcase>' for c, n, inner in rows)
        (out / f"part-{part}.xml").write_text(f'<testsuites><testsuite name="pytest">{body}</testsuite></testsuites>', encoding="utf-8")
    for part, code in codes.items():
        (out / f"part-{part}.rc").write_text(f"{code}\n", encoding="utf-8")
    (out / "collected.txt").write_text("".join(f"{line}\n" for line in collected) + "\n5 tests collected in 0.10s\n", encoding="utf-8")


FILES = ["tests/deep/test_c.py", "tests/test_a.py", "tests/test_b.py"]
FOUND = ["tests/test_a.py::test_one", "tests/test_a.py::test_two[x-1]", "tests/test_b.py::TestThing::test_three", "tests/test_b.py::test_four",
         "tests/deep/test_c.py::test_five"]
WINDOWS = '<skipped type="pytest.skip" message="sut.cmd is run by cmd,   on Windows">...</skipped>'
PASSED = {1: [("tests.test_a", "test_one", ""), ("tests.test_a", "test_two[x-1]", "")],
          2: [("tests.test_b.TestThing", "test_three", ""), ("tests.test_b", "test_four", WINDOWS), ("tests.deep.test_c", "test_five", "")]}


def test_a_run_passes_only_when_every_test_collected_was_run_once(tmp_path):
    _a_run(tmp_path, PASSED, {1: 0, 2: 0}, FOUND)
    t = prove.tally(tmp_path, FILES)
    assert t["result"] == "passed" and (t["tests"], t["collected"], t["passed"], t["skipped"], t["files_run"]) == (5, 5, 4, 1, 3), t
    assert t["skips"] == [{"test": "tests/test_b.py::test_four", "why": "sut.cmd is run by cmd, on Windows"}]     # each skip, with its reason
    assert t["inventory"] == {"tests/deep/test_c.py": 1, "tests/test_a.py": 2, "tests/test_b.py": 2}
    assert prove.test_id("tests.test_b.TestThing", "test_three", set(FILES)) == "tests/test_b.py::TestThing::test_three"


def test_a_skip_is_for_another_system_only_by_the_tests_own_mark(tmp_path):
    """The second reading of 1.3.5: any skip whose words held "Windows" was taken for a test of another system. It is
    one only when the test carries the mark only_on, read from the collected test, and the mark is what skips it."""
    _a_run(tmp_path, PASSED, {1: 0, 2: 0}, FOUND, other=())
    t = prove.tally(tmp_path, FILES)
    assert t["result"] == "failed" and t["skipped_for_want_of_something"] == ["tests/test_b.py::test_four: sut.cmd is run by cmd, on Windows"], t
    (tmp_path / "other-system.txt").unlink()                       # and no list at all is no leave to skip
    assert prove.tally(tmp_path, FILES)["result"] == "failed"
    if os.name != "posix":
        return
    # asked of a real collection: the marked test is listed and skipped by its mark; one that skips itself with such words is not
    run = tmp_path / "run"
    run.mkdir()
    shutil.copy(REPO / "tests" / "conftest.py", run / "conftest.py")
    (run / "test_two.py").write_text(
        "import pytest\n\n@pytest.mark.only_on('nt')\ndef test_marked():\n    raise AssertionError('ran on another system')\n\n"
        "def test_says_so():\n    pytest.skip('this is run on Windows')\n\ndef test_plain():\n    pass\n", encoding="utf-8")
    listed = tmp_path / "listed.txt"
    env = {**os.environ, "PYTHONPATH": str(REPO), "NG_NEXT_SUTRADHAR_PROVE_OTHER_SYSTEM": str(listed)}
    r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "test_two.py"], capture_output=True, text=True, env=env, cwd=run)
    assert r.returncode == 0 and listed.read_text().split() == ["test_two.py::test_marked"], (r.stdout, r.stderr)
    env.pop("NG_NEXT_SUTRADHAR_PROVE_OTHER_SYSTEM")
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider", "test_two.py"], capture_output=True, text=True, env=env, cwd=run)
    assert r.returncode == 0 and "1 passed, 2 skipped" in r.stdout and "a test for nt; this is posix" in r.stdout, (r.stdout, r.stderr)
    # the two tests of this suite that are for another system carry the mark, and the proof takes the list at collection
    sessions = (REPO / "tests" / "test_sessions.py").read_text(encoding="utf-8")
    assert sessions.count('@pytest.mark.only_on("nt")\ndef test_') == 2
    script = (DEPLOY / "prove.sh").read_text(encoding="utf-8")
    assert 'NG_NEXT_SUTRADHAR_PROVE_OTHER_SYSTEM="$OUT/other-system.txt" "$PY" -m pytest --collect-only' in script
    assert "OTHER_SYSTEM" not in (DEPLOY / "prove.py").read_text(encoding="utf-8")       # no reading of a skip's words is left


@pytest.mark.parametrize("what, change, said", [
    ("a file there is was left out of the run", lambda c, k, f: (c, k, f, FILES + ["tests/test_d.py"]), ("not_found", "tests/test_d.py")),
    ("a part was never started", lambda c, k, f: ({1: c[1]}, {1: 0}, f, FILES), ("collected_but_not_run", "tests/test_b.py::test_four")),
    ("a test was collected and not run", lambda c, k, f: ({**c, 1: c[1][:1]}, k, f, FILES), ("collected_but_not_run", "tests/test_a.py::test_two[x-1]")),
    # (the first reading of 1.3.5: files were compared by how many tests ran in each, so this one passed)
    ("a test ran twice in place of another of its file", lambda c, k, f: ({**c, 1: [c[1][0], c[1][0]]}, k, f, FILES),
     ("run_but_not_collected", "tests/test_a.py::test_one")),
    ("a test failed", lambda c, k, f: ({**c, 1: [c[1][0], ("tests.test_a", "test_two[x-1]", '<failure message="no">x</failure>')]}, {1: 1, 2: 0}, f, FILES),
     ("failures", "tests/test_a.py::test_two[x-1]")),
    # (the first reading of 1.3.5: with no browser on the machine the browser tests were skipped and the release passed)
    ("a test was skipped for want of a browser", lambda c, k, f: ({**c, 1: [c[1][0], ("tests.test_a", "test_two[x-1]",
     '<skipped type="pytest.skip" message="no browser: BrowserType.launch: Executable does not exist">...</skipped>')]}, k, f, FILES),
     ("skipped_for_want_of_something", "tests/test_a.py::test_two[x-1]: no browser")),
    ("a test was skipped and does not say why", lambda c, k, f: ({**c, 1: [c[1][0], ("tests.test_a", "test_two[x-1]", "<skipped/>")]}, k, f, FILES),
     ("skipped_for_want_of_something", "no reason given")),
    ("a part ended oddly though nothing in it failed", lambda c, k, f: (c, {1: 137, 2: 0}, f, FILES), ("problems", "part-1: ended with code 137")),
    ("a part left no report", lambda c, k, f: ({2: c[2]}, {1: 2, 2: 0}, f, FILES), ("problems", "part-1: no report that can be read")),
    ("what was collected cannot be read", lambda c, k, f: (c, k, [], FILES), ("problems", "what pytest collects could not be read")),
])
def test_a_run_that_left_something_out_fails_and_leaves_no_record(tmp_path, what, change, said, monkeypatch):
    """On 20 Dec 2026 a run script written by hand left three test files out, twice, and "all pass" was said."""
    cases, codes, found, files = change(PASSED, {1: 0, 2: 0}, FOUND)
    _a_run(tmp_path, cases, codes, found)
    t = prove.tally(tmp_path, files)
    key, words = said
    assert t["result"] == "failed" and any(words in str(x) for x in t[key]), (what, t)
    monkeypatch.setattr(prove, "test_files", lambda repo=prove.REPO: files)
    with pytest.raises(SystemExit, match="did not pass"):
        prove.record(tmp_path, tmp_path / "state", {"commit": "c" * 40})
    assert not (tmp_path / "state").exists()                                    # no record of a run that did not pass


# ---------------------------------------------------------------- the record, and who may have written it

@pytest.fixture()
def machine(tmp_path, monkeypatch):
    """A machine with a writer key of its own, as a server has: what its scripts sign records with."""
    from sutradhar_db import signing
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_KEYS", str(tmp_path / "keys"))
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_RECORD_WRITER", raising=False)
    signing.create_writer("console", with_login=False)
    return tmp_path / "state"


def test_the_record_is_signed_by_the_script_that_saw_the_run(tmp_path, machine, monkeypatch):
    monkeypatch.setattr(prove, "test_files", lambda repo=prove.REPO: FILES)
    _a_run(tmp_path, PASSED, {1: 0, 2: 0}, FOUND)
    commit = "c" * 40
    prove.record(tmp_path, machine, {"commit": commit, "installed_sha256": "d" * 64, "migrations_rehearsed": "0035_x 0036_y",
                                     "rehearsal": "sutradhar-2026-12-21.dump", "parts": "2", "seconds": "7", "python": "Python 3.12",
                                     "ruff": "clean", "machine": "a-server"})
    where = machine / "proved" / f"{commit}.json"
    rec = release.read_record("proved", machine, commit)
    assert rec["commit"] == commit and rec["result"] == "passed" and rec["by"] == "deploy/prove.sh" and rec["signed_by"] and rec["signature"]
    assert (rec["tests"], rec["collected"], rec["passed"], rec["skipped"], rec["failed"], rec["parts"]) == (5, 5, 4, 1, 0, 2)
    assert rec["lock_sha256"] == prove.lock_hash(REPO, "requirements.lock") and rec["dev_lock_sha256"] == prove.lock_hash(REPO, "requirements-dev.lock")
    assert rec["inventory_sha256"] == prove.inventory_hash(FILES) and rec["skips"][0]["why"].endswith("on Windows")
    assert set(rec) - {"signed_by", "signature"} == set(release.SHAPES["proved"])
    assert (where.stat().st_mode & 0o077) == 0 and not [f for f in where.parent.iterdir() if f.name != where.name]      # for this user; written whole
    # every way a record can be no record
    refused = lambda: pytest.raises(release.Refused)
    with refused() as e:
        release.read_record("proved", machine, "d" * 40)
    assert "there is no proved record of it on this machine" in str(e.value)
    text = where.read_text(encoding="utf-8")
    where.write_text(text.replace('"passed": 4', '"passed": 5'), encoding="utf-8")
    with refused() as e:
        release.read_record("proved", machine, commit)
    assert "is not signed with this machine's key" in str(e.value)
    where.write_text(json.dumps({k: v for k, v in rec.items() if k not in ("signed_by", "signature")}), encoding="utf-8")       # by hand
    with refused():
        release.read_record("proved", machine, commit)
    where.write_text(text, encoding="utf-8")
    other = machine / "proved" / ("e" * 40 + ".json")
    other.write_text(text, encoding="utf-8")                                    # a true record under another commit's name
    with refused() as e:
        release.read_record("proved", machine, "e" * 40)
    assert "is of another commit" in str(e.value)
    os.link(where, machine / "proved" / "again.json")                           # more than one name for the file
    with refused() as e:
        release.read_record("proved", machine, commit)
    assert "a link or no plain file" in str(e.value)
    (machine / "proved" / "again.json").unlink()
    assert release.read_record("proved", machine, commit)["commit"] == commit
    # another machine's key: a record brought from elsewhere is not this machine's word
    from sutradhar_db import signing
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_KEYS", str(tmp_path / "other-keys"))
    signing.create_writer("console", with_login=False)
    with refused() as e:
        release.read_record("proved", machine, commit)
    assert "is not signed with this machine's key" in str(e.value)
    # and a machine with no key at all signs nothing and trusts nothing
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_KEYS", str(tmp_path / "no-keys"))
    with refused() as e:
        release.write_record("staged", machine / "staged" / f"{commit}.json", {**STAGED, "commit": commit})
    assert "has no writer key" in str(e.value) and not (machine / "staged").exists()


STAGED = {"commit": "a" * 40, "at": "2026-12-21T09:00:00+00:00", "first_at": "2026-12-21T09:00:00+00:00", "version": "2.0.1",
          "console": "http://127.0.0.1:8748", "pages": {"/": 200, "/waiting": 200}, "migrations_applied": [],
          "database_at": "0002_more", "libraries": {"file": "requirements.lock", "sha256": "c" * 64, "installed_sha256": "d" * 64},
          "content": "made-up"}


def test_a_record_goes_only_where_its_kind_and_commit_say(machine):
    for where in (machine / "staged" / "other.json", machine / "proved" / ("a" * 40 + ".json"), machine / ("a" * 40 + ".json")):
        with pytest.raises(release.Refused):
            release.write_record("staged", where, STAGED)
    with pytest.raises(release.Refused, match="not of the kind"):
        release.write_record("staged", machine / "staged" / ("a" * 40 + ".json"), {**STAGED, "version": 2})
    with pytest.raises((release.Refused, KeyError)):
        release.write_record("live", machine / "live" / ("a" * 40 + ".json"), STAGED)       # there is no such kind of record
    release.write_record("staged", machine / "staged" / ("a" * 40 + ".json"), STAGED)
    assert "it answered on this machine's staging console" in release.staged(machine, "a" * 40)


@pytest.mark.skipif(os.name != "posix", reason="links and modes as a server has them")
def test_a_record_is_not_written_through_a_link(tmp_path, machine):
    """1.3.5, from its reading: the signer made the folder of records if it was not there and set its mode, through
    a link if it was one. A folder of records that is a link into another tree had a file written into that tree and
    the tree's mode changed. The folder is looked at before anything is written, and the record's first file has a
    name nobody can know beforehand, made inside that very folder."""
    elsewhere = tmp_path / "another-tree"
    elsewhere.mkdir(); elsewhere.chmod(0o755)
    machine.mkdir(parents=True, exist_ok=True)
    os.symlink(elsewhere, machine / "staged")
    with pytest.raises(release.Refused, match="is a link or no folder"):
        release.write_record("staged", machine / "staged" / ("a" * 40 + ".json"), STAGED)
    assert not list(elsewhere.iterdir()) and (elsewhere.stat().st_mode & 0o777) == 0o755          # nothing written there, nothing changed
    os.unlink(machine / "staged")
    (machine / "staged").write_text("no folder", encoding="utf-8")
    with pytest.raises(release.Refused, match="is a link or no folder"):
        release.write_record("staged", machine / "staged" / ("a" * 40 + ".json"), STAGED)
    (machine / "staged").unlink()
    # a link laid where a file of a guessable name would be made is not written through
    (machine / "staged").mkdir()
    target = tmp_path / "not-to-be-written"
    target.write_text("as it was", encoding="utf-8")
    for guess in ("a" * 40 + ".json.tmp", "." + "a" * 40 + f".json.{os.getpid()}.tmp", "a" * 40 + ".json.unsigned"):
        os.symlink(target, machine / "staged" / guess)
    release.write_record("staged", machine / "staged" / ("a" * 40 + ".json"), STAGED)
    assert target.read_text() == "as it was" and "it answered on this machine's staging console" in release.staged(machine, "a" * 40)
    assert ((machine / "staged").stat().st_mode & 0o777) == 0o700
    assert sorted(p.name for p in (machine / "staged").iterdir() if not p.is_symlink()) == ["a" * 40 + ".json"]      # and no first file is left


@pytest.mark.skipif(os.name != "posix" or not shutil.which("git"), reason="runs the proof script's own start")
def test_a_proof_does_not_take_silence_for_no_installation(tmp_path):
    """1.3.5, from its reading: when the installation's database could not be asked which migrations it holds, the
    proof went on as if the machine held no installation, and rehearsed nothing. That it could not be asked stops the
    run; a machine that holds none is proved on by saying so, by name."""
    repo = tmp_path / "repo"
    (repo / "deploy").mkdir(parents=True); (repo / "tests").mkdir()
    for name in ("prove.sh", "prove.py", "release.py", "testpg.sh"):
        shutil.copy(DEPLOY / name, repo / "deploy" / name)
    (repo / "tests" / "test_it.py").write_text("def test_it():\n    pass\n", encoding="utf-8")
    _git("init", "-q", "-b", "main", cwd=repo); _git("add", "-A", cwd=repo); _git("commit", "-q", "-m", "one", cwd=repo)
    head = _git("rev-parse", "HEAD", cwd=repo)
    env = {k: v for k, v in os.environ.items() if not k.startswith("NG_NEXT_SUTRADHAR_")}
    env.update(NG_NEXT_SUTRADHAR_STATE=str(tmp_path / "state"), NG_NEXT_SUTRADHAR_PROVE_PYTHON=sys.executable, TMPDIR=str(tmp_path))

    def prove(way, *more):
        return subprocess.run(["sh", "deploy/prove.sh", "--inside", head, *more], capture_output=True, text=True, cwd=repo,
                              env={**env, "NG_NEXT_SUTRADHAR_ADMIN_PSQL": way}, timeout=120)
    r = prove("false")                                             # the way to the database fails
    assert r.returncode == 1 and "could not be asked which migrations its database holds" in r.stdout and "--no-installation" in r.stdout, (r.stdout, r.stderr)
    r = prove("true")                                              # it answers, with nothing
    assert r.returncode == 1 and "holds no migration at all" in r.stdout, (r.stdout, r.stderr)
    r = prove("false", "--no-installation")                        # said by name: the run goes on (and stops at the next thing this made-up commit lacks)
    assert "could not be asked" not in r.stdout + r.stderr and "requirements.lock and requirements-dev.lock are needed" in r.stderr, (r.stdout, r.stderr)
    assert not (tmp_path / "state" / "proved").exists()
    text = (DEPLOY / "prove.sh").read_text(encoding="utf-8")
    assert 'set -- "$@" --no-installation' in text                 # the proof of a named commit hands the word on to its own copy


@pytest.mark.skipif(os.name != "posix", reason="runs a piece of the proof script in a shell")
def test_the_proof_takes_no_options_for_pytest_from_the_shell(tmp_path):
    """1.3.5, from its reading: PYTEST_ADDOPTS in the shell reached both the collection and the run. A filter there
    left the same tests out of both, the two agreed, and a pass was signed for a run that left tests out."""
    text = (DEPLOY / "prove.sh").read_text(encoding="utf-8")
    start = text.index("alone() {")
    alone = text[start:text.index("\n}\n", start) + 3]
    r = subprocess.run(["sh", "-c", f'SAFE_HOME="{tmp_path}" OUT="{tmp_path}" BROWSERS="{tmp_path}"\n{alone}\nalone env'],
                       capture_output=True, text=True, env={**os.environ, "PYTEST_ADDOPTS": "-k test_one_only", "PYTEST_PLUGINS": "made_up"})
    assert r.returncode == 0 and "PYTEST_ADDOPTS" not in r.stdout and "PYTEST_PLUGINS" not in r.stdout, (r.stdout, r.stderr)
    assert f"HOME={tmp_path}" in r.stdout
    # the collection and every part run through it, and nothing else starts pytest
    starts = [ln.strip() for ln in text.splitlines() if "-m pytest" in ln and not ln.lstrip().startswith("#")]
    assert len(starts) == 2 and all(ln.startswith("alone ") for ln in starts), starts


def _git(*a, cwd):
    return subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "user.name=Test", "-c", "user.email=test@example.org", *a],
                          cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.mark.skipif(not shutil.which("git"), reason="asks git what a commit holds")
def test_the_releasers_check_reads_the_records_strictly(tmp_path, machine):
    """1.3.5: deploy/switch.sh does not read the records; whoever carries out a release does, before the switch, with
    `release.py gate`. It says yes only to a signed pass record of exactly this commit: of the lock files and the test
    files the commit holds, of a run in which every test collected ran and passed, with every migration the database
    lacks rehearsed; and, when asked, to a signed record that the commit answered on the staging console."""
    src = tmp_path / "src"
    (src / "tests").mkdir(parents=True); (src / "db" / "migrations").mkdir(parents=True)
    _git("init", "-q", "-b", "main", cwd=src)
    (src / "requirements.lock").write_text("alpha==1.0\n", encoding="utf-8")
    (src / "requirements-dev.lock").write_text("tester==1.0\n", encoding="utf-8")
    (src / "tests" / "test_it.py").write_text("def test_it():\n    pass\n", encoding="utf-8")
    for name in ("0001_core", "0002_more"):
        (src / "db" / "migrations" / f"{name}.sql").write_text("select 1;\n", encoding="utf-8")
    _git("add", "-A", cwd=src); _git("commit", "-q", "-m", "one", cwd=src)
    commit, store = _git("rev-parse", "HEAD", cwd=src), str(src / ".git")
    files = release.test_files(store, commit)
    true = {"commit": commit, "version": "2.0.1", "result": "passed", "lock_sha256": release.file_hash(store, commit, "requirements.lock"),
            "dev_lock_sha256": release.file_hash(store, commit, "requirements-dev.lock"), "inventory_sha256": release.inventory_hash(files),
            "installed_sha256": "e" * 64, "migrations_rehearsed": "", "rehearsal": "", "tests": 3, "collected": 3, "passed": 3, "skipped": 0,
            "failed": 0, "errors": 0, "files": 1, "parts": 1, "seconds": 1, "python": "Python 3", "ruff": "clean", "machine": "a-server",
            "at": "2026-12-21T10:00:00Z", "by": "deploy/prove.sh", "skips": [], "inventory": {f: 3 for f in files}}
    where = machine / "proved" / f"{commit}.json"

    def asked(had="0001_core 0002_more", staging="no"):
        r = subprocess.run([sys.executable, str(DEPLOY / "release.py"), "gate", "--state", str(machine), "--store", store, "--commit", commit,
                            "--had", had, "--staging", staging], capture_output=True, text=True)
        return r.returncode, r.stdout

    code, said = asked()
    assert code == 10 and "there is no proved record of it on this machine" in said, said          # nothing proved yet
    release.write_record("proved", where, true)
    code, said = asked()
    assert code == 0 and "proof: proved on this machine at 2026-12-21T10:00:00Z: 3 passed, 0 skipped, of 3 collected" in said, said
    for other, why in (({"result": "failed"}, "does not say that every test that was collected ran and passed"),
                       ({"failed": 1}, "does not say that every test that was collected ran and passed"),
                       ({"collected": 4}, "does not say that every test that was collected ran and passed"),
                       ({"lock_sha256": "a" * 64}, "its record is of another requirements.lock"),
                       ({"dev_lock_sha256": "a" * 64}, "its record is of another requirements-dev.lock"),
                       ({"inventory_sha256": "b" * 64}, "its record is of another set of test files than the commit holds"),
                       ({"inventory": {"tests/test_other.py": 3}}, "its record is of another set of test files than the commit holds")):
        where.unlink(); release.write_record("proved", where, {**true, **other})
        code, said = asked()
        assert code == 10 and why in said, (other, said)
    # written by hand, every word right: not a record. And a true one changed afterwards.
    where.write_text(json.dumps(true, indent=1), encoding="utf-8")
    assert asked()[0] == 10 and "is not signed with this machine's key" in asked()[1]
    where.unlink(); release.write_record("proved", where, true)
    rec = json.loads(where.read_text(encoding="utf-8"))
    where.write_text(json.dumps({**rec, "passed": 2, "skipped": 1}, indent=1), encoding="utf-8")
    assert "is not signed with this machine's key" in asked()[1]
    where.unlink(); release.write_record("proved", where, true)
    # a migration the database does not hold must have been rehearsed, and what the database holds must be known
    code, said = asked(had="0001_core")
    assert code == 10 and "brings the migration 0002_more, which its record does not show rehearsed" in said, said
    # a list that is empty was not read (a query that failed behind a pipe gives one): no yes on it
    code, said = asked(had="")
    assert code == 10 and "were not read" in said, said
    # and a checkout that does not hold the commit cannot be compared with the record
    other = tmp_path / "another"
    other.mkdir(); _git("init", "-q", "-b", "main", cwd=other)
    r = subprocess.run([sys.executable, str(DEPLOY / "release.py"), "gate", "--state", str(machine), "--store", str(other / ".git"),
                        "--commit", commit, "--had", "0001_core 0002_more"], capture_output=True, text=True)
    assert r.returncode == 10 and "does not hold the commit" in r.stdout, (r.stdout, r.stderr)
    where.unlink(); release.write_record("proved", where, {**true, "migrations_rehearsed": "0002_more", "rehearsal": "a-dump"})
    assert asked(had="0001_core")[0] == 0
    # staging, when it is asked for: a signed record that every page answered
    code, said = asked(staging="yes")
    assert code == 11 and "there is no staged record of it" in said, said
    release.write_record("staged", machine / "staged" / f"{commit}.json", {**STAGED, "commit": commit, "pages": {"/": 200, "/waiting": 500}})
    assert "does not say that every page answered" in asked(staging="yes")[1]
    (machine / "staged" / f"{commit}.json").unlink()
    release.write_record("staged", machine / "staged" / f"{commit}.json", {**STAGED, "commit": commit})
    code, said = asked(staging="yes")
    assert code == 0 and "staged: it answered on this machine's staging console at" in said, said
    # and no script brings a commit live on the strength of these records: the switch is as it was in 1.3.4
    switch = (DEPLOY / "switch.sh").read_text(encoding="utf-8")
    assert "release.py" not in switch and "proved" not in switch


def test_the_locks_pin_everything_the_requirements_ask_for():
    """requirements.txt says what is needed; requirements.lock says exactly which, for the server and for a proof."""
    norm = lambda n: re.sub(r"[-_.]+", "-", n).lower()
    seen = {}
    for asks, lock in (("requirements.txt", "requirements.lock"), ("requirements-dev.txt", "requirements-dev.lock")):
        pinned, odd = release.pins((REPO / lock).read_text(encoding="utf-8"))
        assert not odd, f"{lock} holds lines that are no plain pin: {odd}"
        for line in (REPO / asks).read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith("#"):
                name = norm(re.split(r"[\[<>=!~ ]", line.strip(), maxsplit=1)[0])
                assert name in pinned, f"{lock} does not pin {name}, which {asks} asks for"
        assert not set(pinned) & set(seen), f"pinned in both lock files: {sorted(set(pinned) & set(seen))}"
        seen.update(pinned)
    exact = "\n".join(seen.values())
    assert prove.holds(exact) == [] and prove.holds(exact + "\nleftpad==1.0\n") == ["holds leftpad==1.0, which no lock names"]
    assert prove.holds(exact + "\nalpha @ file:///tmp/alpha\n") == ["holds alpha @ file:///tmp/alpha, which is no plain pin"]


def test_every_python_file_compiles_and_a_broken_one_is_named(tmp_path):
    assert prove.syntax() == []
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "good.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "pkg" / "bad.py").write_text("def broken(:\n", encoding="utf-8")
    bad = prove.syntax(tmp_path)
    assert len(bad) == 1 and bad[0].startswith("pkg/bad.py:") and not list(tmp_path.rglob("__pycache__"))


# ---------------------------------------------------------------- the migrations, on a copy of real data

def _dump_of_an_installation(tmp_path, short, without=0):
    """The dump of a made-up installation, taken from the cluster the tests run on; `without`: how many of the newest
    migrations it has not had yet."""
    import secrets
    from sutradhar_db import signing, store
    admin = os.environ["NG_NEXT_SUTRADHAR_ADMIN_PSQL"]
    db = f"sutradhar_test_{secrets.token_hex(4)}"
    tag = db.rsplit("_", 1)[1]
    with conftest.made_in_the_cluster(db) as (patch, logins):
        patch.setenv("NG_NEXT_SUTRADHAR_KEYS", str(tmp_path / f"keys-{tag}"))
        patch.setattr(signing, "db_role", lambda name: f"sut_t{tag}_" + name.replace("-", "_"))
        if without:
            older = tmp_path / f"migrations-{tag}"
            older.mkdir()
            for f in sorted(store.MIGRATIONS.glob("*.sql"))[:-without]:
                shutil.copy(f, older / f.name)
            patch.setattr(store, "MIGRATIONS", older)
        store.init_db(db)
        store.migrate(db)
        w = signing.create_writer("console")
        logins.append(w.role)
        store.register_writer(db, w.name, w.key_id, w.public_bytes, "script", w.role, w.password, True, True)
        dump = tmp_path / f"sutradhar-2026-12-2{without}.dump"
        with open(dump, "wb") as f:
            subprocess.run([*admin.replace("psql ", "pg_dump ", 1).split(), "-Fc", db], stdout=f, check=True)
        run = lambda which: subprocess.run(["sh", str(DEPLOY / "rehearse.sh"), "--dump", str(which), "--python", sys.executable],
                                           capture_output=True, text=True, cwd=REPO, env={**os.environ, "TMPDIR": str(short)})
        yield db, dump, run, store


under_prove = pytest.mark.skipif(os.name != "posix" or not os.environ.get("NG_NEXT_SUTRADHAR_TEST_PG"),
                                 reason="needs the PostgreSQL deploy/testpg.sh makes (deploy/prove.sh runs it there)")


@under_prove
def test_a_rehearsal_applies_what_is_pending_to_a_copy_and_leaves_nothing(tmp_path):
    """The first reading of 1.3.5: the only test of the rehearsal used a dump that already held every migration, so
    nothing was ever applied in it. Here the dump is one migration behind, and then two (a nightly dump that is behind
    the installation): the rehearsal applies what is pending, says which, and the copy is gone."""
    import tempfile
    from sutradhar_db import store as real
    newest = [f.stem for f in sorted(real.MIGRATIONS.glob("*.sql"))]
    short = Path(tempfile.mkdtemp(prefix="sr"))            # a short path: a PostgreSQL's socket has a name of its own length limit
    try:
        for behind in (1, 2):
            for db, dump, run, store in _dump_of_an_installation(tmp_path, short, without=behind):
                r = run(dump)
                assert r.returncode == 0, (r.stdout, r.stderr)
                applied = re.search(r"^rehearse: migrations applied: (.*)$", r.stdout, re.M).group(1).split()
                assert applied == newest[-behind:], (applied, newest[-behind:])
                assert f"rehearse: rehearsed on: {dump.name}" in r.stdout and "rehearse: before: 0 tickets, 0 events, 0 messages" in r.stdout
                here = store.admin_psql("select datname from pg_database", "postgres", tuples=True).split()
                assert db in here and "sutradhar_rehearsal" not in here               # the copy stood in a cluster of its own
                assert not list(short.glob("sutradhar-testpg.*")), "the rehearsal's own PostgreSQL was left behind"
        # the proof asks that every migration the installation lacks ran in the rehearsal: more than those is no fault
        text = (DEPLOY / "prove.sh").read_text(encoding="utf-8")
        assert '[ "$got" = "$MIGRATIONS" ]' not in text and 'case " $got " in *" $v "*) ;;' in text
        # a dump that holds them all: nothing to apply, and it says so; one that is no dump: said, with nothing left
        for db, dump, run, store in _dump_of_an_installation(tmp_path, short):
            r = run(dump)
            assert r.returncode == 0 and re.search(r"^rehearse: migrations applied: $", r.stdout, re.M), (r.stdout, r.stderr)
            (tmp_path / "broken.dump").write_text("not a dump", encoding="utf-8")
            r = run(tmp_path / "broken.dump")
            assert r.returncode == 5 and "could not be restored" in r.stderr and not list(short.glob("sutradhar-testpg.*")), (r.stdout, r.stderr)
    finally:
        shutil.rmtree(short, ignore_errors=True)


def test_the_staging_script_signs_what_it_saw_and_a_record_by_hand_is_none(tmp_path, machine):
    """1.3.5: deploy/stage.sh writes what it saw of the staging console and has deploy/release.py sign it; only then is
    it a record."""
    code = (DEPLOY / "stage.sh").read_text(encoding="utf-8")
    assert code.index("json.dump(out, f, indent=1)") < code.index('release.py" sign staged') < code.index('say "staged: $FULL answers')
    commit = "b" * 40
    saw = {"commit": commit, "at": "2026-12-21T09:00:00+00:00", "first_at": "2026-12-21T09:00:00+00:00", "version": "2.0.1",
           "console": "http://127.0.0.1:8748", "pages": {"/": 200, "/waiting": 200}, "migrations_applied": ["0035_x"],
           "database_at": "0035_x", "libraries": {"file": "requirements.lock", "sha256": "c" * 64, "installed_sha256": "d" * 64},
           "content": "made-up"}
    (machine / "staged").mkdir(parents=True)
    unsigned = machine / "staged" / f"{commit}.json.unsigned"
    unsigned.write_text(json.dumps(saw, indent=1), encoding="utf-8")
    r = subprocess.run([sys.executable, str(DEPLOY / "release.py"), "sign", "staged", str(unsigned), "--state", str(machine)], capture_output=True, text=True)
    assert r.returncode == 0 and not unsigned.exists(), (r.stdout, r.stderr)
    assert "it answered on this machine's staging console at 2026-12-21T09:00:00+00:00" in release.staged(machine, commit)
    # what the script wrote, without the signing: not a record
    (machine / "staged" / f"{commit}.json").write_text(json.dumps(saw, indent=1), encoding="utf-8")
    with pytest.raises(release.Refused, match="is not signed with this machine's key"):
        release.staged(machine, commit)
    # and a staging whose pages did not all answer is never signed as one that did: the script stops before it
    assert code.index("these pages did not answer 200") < code.index('release.py" sign staged')
    # Signed only after the
    # checkout that answered was found to be exactly the commit, nothing in it changed, and the console said the commit.
    look = code.index('exact || { rm -f "$UNSIGNED"')
    said = code.index("the staging console does not say that it runs $FULL")
    assert code.index("json.dump(out, f, indent=1)") < look < said < code.index('release.py" sign staged')
    # what the check saw is written to a file made for this run alone, in staging's own folder; the folder of records
    # is first touched by the signer, which looks at it before it writes
    assert 'UNSIGNED=$(mktemp "$H/state/staged.XXXXXXXXXX")' in code and 'mkdir -p "$STATE/staged"' not in code
    assert 'record + ".tmp"' not in code and 'record + ".unsigned"' not in code
    assert '[ "$(git -C "$H/app" rev-parse HEAD 2> /dev/null)" = "$FULL" ] && [ -z "$(git -C "$H/app" status --porcelain 2> /dev/null)" ]' in code
    # it is this machine's record: signed with the key of whoever started the script, not with a key of staging's own
    assert code.index('MKEYS="${NG_NEXT_SUTRADHAR_KEYS-}"') < code.index('NG_NEXT_SUTRADHAR_KEYS="$H/keys"')
    assert 'as_machine "$PY" "$H/app/deploy/release.py" sign staged' in code
    # it brings staging to the commit by itself, in its own folder: it starts no switch
    assert "switch.sh" not in "\n".join(line for line in code.splitlines() if not line.lstrip().startswith("#"))
