# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A second console to try a release on (deploy/stage.sh): what it refuses, so that it never touches the installation
that runs beside it. Bringing a staging installation up needs a machine's own PostgreSQL and systemd, and is tried on
one; these tests hold the refusals and what the script may never contain."""
import os
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "stage.sh"
posix = pytest.mark.skipif(os.name != "posix" or not shutil.which("sh"), reason="needs a POSIX shell")
COMMIT = "0123abcd"


def free_port() -> str:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return str(s.getsockname()[1])


def run(tmp_path, *args, **env):
    """The script with a staging folder of the test's own and a made-up installation beside it. Its ports and its
    unit names are the test's own too: the machine the tests run on may hold a staging installation, and a test must
    neither meet it nor be able to stop it."""
    e = {k: v for k, v in os.environ.items() if not k.startswith("NG_NEXT_SUTRADHAR_") and k != "DBUS_SESSION_BUS_ADDRESS"}
    e.update(HOME=str(tmp_path), NG_NEXT_SUTRADHAR_STAGE_HOME=str(tmp_path / "staging"),
             NG_NEXT_SUTRADHAR_HOME=str(tmp_path / "sutradhar"), NG_NEXT_SUTRADHAR_DATA=str(tmp_path / "sutradhar-data"),
             NG_NEXT_SUTRADHAR_STATE=str(tmp_path / "state"), NG_NEXT_SUTRADHAR_PORT="8747",
             NG_NEXT_SUTRADHAR_STAGE_UNIT="sutradhar-stage-test", NG_NEXT_SUTRADHAR_STAGE_PORT=free_port(),
             NG_NEXT_SUTRADHAR_STAGE_DB_PORT=free_port(), XDG_RUNTIME_DIR=str(tmp_path / "no-systemd-here"))
    e.update({"NG_NEXT_SUTRADHAR_" + k: v for k, v in env.items()})
    return subprocess.run(["sh", str(SCRIPT), *args], capture_output=True, text=True, env=e, timeout=60)


@posix
def test_the_staging_script_parses_and_refuses_bad_arguments(tmp_path):
    assert subprocess.run(["sh", "-n", str(SCRIPT)]).returncode == 0
    for args in ([], ["not-hex", "--source", "x"], [COMMIT], ["0123", "--source", "x"], [COMMIT, "--source", "x", "--bogus"],
                 [COMMIT, "--source"], [COMMIT, "--source", "x", "--ref", "-x"], ["status", "more"], ["stop", "more"]):
        r = run(tmp_path, *args)
        assert r.returncode == 2, (args, r.stdout, r.stderr)
    assert not (tmp_path / "staging").exists()          # a refusal makes nothing


@posix
def test_it_refuses_what_belongs_to_the_installation_beside_it(tmp_path):
    go = (COMMIT, "--source", "x")
    for env, words in (
            ({"STAGE_DB": "sutradhar"}, "the database name sutradhar is the installation's own"),
            ({"STAGE_DB": "shop", "DB": "shop"}, "the database name shop is the installation's own"),
            ({"STAGE_DB_PORT": "5432"}, "the database port 5432 is the installation's own"),
            ({"STAGE_DB_PORT": "6000", "DB_PORT": "6000"}, "the database port 6000 is the installation's own"),
            ({"STAGE_PORT": "8747"}, "the console port 8747 is the installation's own"),
            ({"STAGE_PORT": "9100", "PORT": "9100"}, "the console port 9100 is the installation's own"),
            ({"STAGE_PORT": "6100", "STAGE_DB_PORT": "6100"}, "cannot share port"),
            ({"STAGE_HOME": str(tmp_path / "sutradhar" / "staging")}, "lie in one another"),
            ({"STAGE_HOME": str(tmp_path / "sutradhar")}, "lie in one another"),
            ({"STAGE_HOME": str(tmp_path / "sutradhar-data" / "x")}, "lie in one another"),
            ({"STAGE_HOME": str(tmp_path)}, "lie in one another"),              # the installation would lie inside staging
            ({"STAGE_HOME": "staging"}, "must be a full path"),
            ({"STAGE_HOME": str(tmp_path / "a folder")}, "may hold letters"),
            ({"STAGE_UNIT": "sutradhar-console"}, "is an installation's own"),
            ({"STAGE_UNIT": "x; reboot"}, "the unit name may hold"),
            ({"STAGE_DB": "a b"}, "the database name may hold"),
            ({"STAGE_DB_PORT": "5432x"}, "must be a number")):
        r = run(tmp_path, *go, **env)
        assert r.returncode == 2 and words in r.stderr, (env, r.stdout, r.stderr)
        # the same holds for looking and for stopping: neither is pointed at the installation's own
        assert run(tmp_path, "status", **env).returncode == 2 and run(tmp_path, "stop", **env).returncode == 2, env
    assert not (tmp_path / "staging").exists() and not (tmp_path / "sutradhar").exists()


@posix
def test_it_never_uses_a_port_something_else_holds(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        port = str(s.getsockname()[1])
        for env in ({"STAGE_DB_PORT": port}, {"STAGE_PORT": port}):
            r = run(tmp_path, COMMIT, "--source", "x", **env)
            assert r.returncode == 2 and f"port {port} is taken by something else" in r.stderr, (env, r.stdout, r.stderr)
    assert not (tmp_path / "staging").exists()


@posix
def test_it_refuses_unit_names_that_belong_to_another_staging_folder(tmp_path):
    """Unit names are one user's, whatever folder a staging installation lies in: a second one with the same names
    would stop and start the first one's services."""
    units = tmp_path / ".config" / "systemd" / "user"
    units.mkdir(parents=True)
    (units / "sutradhar-stage-test-console.service").write_text(
        f"[Service]\nWorkingDirectory={tmp_path}/another-staging/app\n", encoding="utf-8")
    for args in ((COMMIT, "--source", "x"), ("status",), ("stop",)):
        r = run(tmp_path, *args)
        assert r.returncode == 2 and "belong to another staging folder" in r.stderr, (args, r.stdout, r.stderr)
    # its own units are its own
    (units / "sutradhar-stage-test-console.service").write_text(
        f"[Service]\nWorkingDirectory={tmp_path}/staging/app\n", encoding="utf-8")
    assert "belong to another" not in run(tmp_path, "status").stderr


@posix
def test_status_of_a_staging_that_is_not_there_says_so(tmp_path):
    r = run(tmp_path, "status")
    assert r.returncode == 1 and "no checkout" in r.stdout, (r.stdout, r.stderr)


def test_what_the_staging_script_may_never_contain():
    text = SCRIPT.read_text(encoding="utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "sudo" not in code                                   # it changes nothing of the system's or of another user's
    # the console listens on its own machine only, and no runner is ever started: nothing queued there is worked on
    assert "--host 127.0.0.1" in code and "0.0.0.0" not in code
    assert "sutradhar_agent.runner" not in code and "start sutradhar-runner" not in code
    # the only names of an installation's own units stand in the list of what it refuses to be called
    assert code.count("sutradhar-runner") == 1 and "restart sutradhar-console" not in code
    # run from the staging checkout, a copy of it runs: the checkout moves under it
    assert code.index('exec /bin/sh "$H/state/stage-run.sh"') < code.index("git checkout -q --detach")
    # the record is written only after every page answered, and never half
    assert code.index("these pages did not answer 200") < code.index("json.dump(out, f, indent=1)")
    # the owner's password is made and kept in a file of this user's only, and never shown
    assert 'chmod 600 "$H/owner-password"' in code and "umask 077" in code
    assert "cat \"$H/owner-password\"" not in code and "echo \"$(cat" not in code
    # its database is dropped by nothing, and the made-up content is written only into an empty one
    assert "drop database" not in code.lower() and "select count(*) from sutradhar.tickets" in code


@posix
def test_a_staging_folder_that_leads_into_the_installation_is_refused(tmp_path):
    """1.3.5, from its reading: the folders were compared as they are written. A staging folder that is a link to the
    installation's own passed, and the commit would have been checked out into the live one. They are compared as
    what they resolve to, and nothing staging keeps may be a link that leads out of its folder."""
    go = (COMMIT, "--source", "x")
    (tmp_path / "sutradhar" / "app").mkdir(parents=True)
    (tmp_path / "sutradhar-data").mkdir()
    for target in (tmp_path / "sutradhar", tmp_path / "sutradhar" / "app", tmp_path / "sutradhar-data"):
        os.symlink(target, tmp_path / "staging")
        r = run(tmp_path, *go)
        assert r.returncode == 2 and "lie in one another" in r.stderr, (target, r.stdout, r.stderr)
        assert sorted(p.name for p in target.iterdir()) in (["app"], []), "something was put into the installation's folder"
        os.unlink(tmp_path / "staging")
    # a staging folder of its own, with one of its subfolders a link that leads out of it
    (tmp_path / "staging").mkdir()
    (tmp_path / "elsewhere").mkdir()
    for sub in ("app", "state", "venv", "data"):
        os.symlink(tmp_path / "elsewhere", tmp_path / "staging" / sub)
        r = run(tmp_path, *go)
        assert r.returncode == 2 and f"the staging folder's {sub}" in r.stderr and "leads out of the staging folder" in r.stderr, (sub, r.stderr)
        os.unlink(tmp_path / "staging" / sub)
    assert not list((tmp_path / "elsewhere").iterdir())
    # (a link that stays inside is a link all the same: staging's folders are its own, as they are named)
    (tmp_path / "staging" / "real").mkdir()
    os.symlink(tmp_path / "staging" / "real", tmp_path / "staging" / "app")
    assert "leads out of the staging folder" in run(tmp_path, *go).stderr


def _the_check():
    """The check of the staging console as the script holds it: the Python between its marks."""
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index("\n", text.index('"$PY" - "http://127.0.0.1:$PORT" "$H" "$FULL"')) + 1
    return text[start:text.index("\nEOF\n", start)]


def test_a_page_that_sends_the_visitor_elsewhere_has_not_answered(tmp_path):
    """1.3.5, from its reading: the check followed redirects. A page that sent the visitor to the sign-in form was
    written down as answering 200, the form's own answer. A page that redirects has not answered; the one redirect
    that belongs is the sign-in's own."""
    import http.server
    import json
    import sys
    import threading
    box = {"redirects": "/settings", "sign_in": True, "asked": []}

    class Console(http.server.BaseHTTPRequestHandler):
        def answer(self, code, body=b"ok", **headers):
            self.send_response(code)
            for k, v in headers.items():
                self.send_header(k.replace("_", "-"), v)
            self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if box["sign_in"]:
                self.answer(303, b"", Location="/", Set_Cookie="session=made-up; Path=/")
            else:
                self.answer(200, b"the form again")

        def do_GET(self):
            box["asked"].append(self.path)
            if self.path == "/api/health":
                self.answer(200, json.dumps({"ok": True, "version": "2.0.1", "commit": "c" * 40}).encode())
            elif self.path == box["redirects"]:
                self.answer(303, b"", Location="/login")
            else:
                self.answer(200)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Console)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    home, seen = tmp_path / "home", tmp_path / "seen.json"
    home.mkdir(); (home / "owner-password").write_text("a made-up password\n", encoding="utf-8")

    def check():
        seen.write_text("", encoding="utf-8")
        return subprocess.run([sys.executable, "-", f"http://127.0.0.1:{server.server_address[1]}", str(home), "c" * 40,
                               str(tmp_path / "none-yet.json"), "", "requirements.lock", "c" * 64, "no", "0002_more", "d" * 64, str(seen)],
                              input=_the_check(), capture_output=True, text=True, timeout=120)
    try:
        r = check()
        assert r.returncode != 0 and "these pages did not answer 200: /settings (303)" in r.stderr, (r.stdout, r.stderr)
        assert seen.read_text() == "" and "/login" not in box["asked"]          # nothing was written down, and nothing was followed
        box["redirects"] = "none"
        r = check()
        assert r.returncode == 0, (r.stdout, r.stderr)
        saw = json.loads(seen.read_text())
        assert saw["commit"] == "c" * 40 and saw["pages"]["/settings"] == 200 and set(saw["pages"].values()) == {200}
        box["sign_in"] = False
        r = check()
        assert r.returncode != 0 and "sign-in was not accepted" in r.stderr, (r.stdout, r.stderr)
    finally:
        server.shutdown(); server.server_close()
