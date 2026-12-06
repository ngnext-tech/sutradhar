# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The check command of an installation. These checks need no database."""
import json
import subprocess
import sys
from pathlib import Path

from sutradhar_agent import doctor

REPO = Path(__file__).resolve().parent.parent
UNIT = (REPO / "deploy" / "sutradhar-console.service").read_text(encoding="utf-8")


def filled(host, port):
    return UNIT.replace("SERVICE_HOST", host).replace("SERVICE_PORT", port)


def test_the_service_file_fixes_no_address_and_no_port():
    """Where the console listens is chosen at install time; the file in the repository holds two blanks."""
    assert "--host SERVICE_HOST --port SERVICE_PORT" in UNIT
    assert "0.0.0.0" not in UNIT and "8747" not in UNIT
    runner = (REPO / "deploy" / "sutradhar-runner.service").read_text(encoding="utf-8")
    assert "NG_NEXT_SUTRADHAR_URL=CONSOLE_URL" in runner and "8747" not in runner


def test_the_installer_listens_on_this_machine_only_unless_told():
    script = (REPO / "deploy" / "install-console.sh").read_text(encoding="utf-8")
    assert 'HOST="${HOST:-127.0.0.1}"' in script


def test_where_an_installed_console_is_reached_from_its_own_machine():
    assert doctor.listens(filled("127.0.0.1", "8747")) == ("127.0.0.1", "8747")
    assert doctor.local_url(filled("127.0.0.1", "9000")) == "http://127.0.0.1:9000"
    assert doctor.local_url(filled("0.0.0.0", "8747")) == "http://127.0.0.1:8747"      # every interface includes this one
    assert doctor.local_url(filled("10.1.2.3", "8747")) == "http://10.1.2.3:8747"
    assert doctor.listens("") == ("", "") and doctor.local_url("") == "http://127.0.0.1:8747"


def test_a_machine_with_nothing_set_up_fails_plainly_and_says_what_to_do(tmp_path, monkeypatch):
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_DATA", raising=False)
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_URL", raising=False)
    results = doctor.run("second", "http://127.0.0.1:9")            # a port nothing listens on
    by = {r["check"]: r for r in results}
    assert by["data folder"]["state"] == "FAIL" and "NG_NEXT_SUTRADHAR_DATA" in by["data folder"]["detail"]
    assert by["console answers"]["state"] == "FAIL" and by["console answers"]["fix"]
    assert all(set(r) == {"check", "state", "detail", "fix"} and r["state"] in ("ok", "FAIL", "warn", "skip") for r in results)
    assert all(r["fix"] for r in results if r["state"] == "FAIL")
    text = doctor.render(results)
    assert "failed" in text.splitlines()[-1] and "do: " in text

    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    (tmp_path / "settings.json").write_text("not json", encoding="utf-8")
    by = {r["check"]: r for r in doctor.run("second", "http://127.0.0.1:9")}
    assert by["data folder"]["state"] == "ok" and by["settings file"]["state"] == "FAIL"


def test_the_command_exits_1_while_something_fails_and_prints_json(tmp_path):
    env = {k: v for k, v in __import__("os").environ.items() if not k.startswith("NG_NEXT_SUTRADHAR_")}
    out = subprocess.run([sys.executable, "-m", "sutradhar_agent.doctor", "--json", "--role", "second", "--url", "http://127.0.0.1:9"],
                         cwd=REPO, capture_output=True, text=True, env=env)
    assert out.returncode == 1
    said = json.loads(out.stdout)
    assert said["version"] and any(c["state"] == "FAIL" for c in said["checks"])


def test_the_example_profile_in_the_files_own_header_loads_as_written(tmp_path, monkeypatch):
    """An installing agent copies the example. It carried comments after quoted values, and did not load."""
    from sutradhar_agent import profiles
    doc = profiles.__doc__
    example = "\n".join(line[4:] for line in doc[doc.index("    ---"):doc.index("Values are JSON")].rstrip().split("\n"))
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents" / "example.md").write_text(example + "\n", encoding="utf-8")
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_PROFILE_DIR", raising=False)
    pr = profiles.all_profiles()["example"]
    assert pr.cli == "claude" and pr.model == "" and pr.runner == "runner-home"
    assert pr.rules == ["knowledge.md"] and pr.lanes == ["engineering"] and pr.brief.startswith("The brief")
    assert profiles.unreadable() == {}

    (tmp_path / "agents" / "broken.md").write_text('---\nname: broken\ntitle: "x" y\n---\nbrief\n', encoding="utf-8")
    assert "broken" not in profiles.all_profiles() and "broken.md" in profiles.unreadable()
    by = {r["check"]: r for r in doctor.run("second", "http://127.0.0.1:9")}
    assert by["agent profiles"]["state"] == "FAIL" and "broken.md" in by["agent profiles"]["detail"]


def test_on_the_server_sut_finds_its_own_console_and_says_plainly_what_is_missing(tmp_path, monkeypatch):
    """Nobody should have to be told a chosen port twice, and a missing variable is one line, not a traceback."""
    from sutradhar_agent import client, settings
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_URL", raising=False)
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    unit = tmp_path / "sutradhar-console.service"
    monkeypatch.setattr(settings, "CONSOLE_UNIT", unit)
    try:
        client.console_url()
        assert False, "an address was found where there is none"
    except RuntimeError as e:
        assert "no console address" in str(e)
    unit.write_text(filled("127.0.0.1", "8750"), encoding="utf-8")
    assert client.console_url() == "http://127.0.0.1:8750"
    (tmp_path / "settings.json").write_text('{"console_url": "http://10.1.2.3:9000/"}', encoding="utf-8")
    assert client.console_url() == "http://10.1.2.3:9000"                # what the owner wrote down comes first

    env = {k: v for k, v in __import__("os").environ.items() if not k.startswith("NG_NEXT_SUTRADHAR_")}
    out = subprocess.run([sys.executable, "-m", "sutradhar_agent.cli", "tickets"], cwd=REPO, capture_output=True, text=True, env=env)
    assert out.returncode == 2 and "Traceback" not in out.stderr
    assert out.stderr.startswith("sut: NG_NEXT_SUTRADHAR_WRITER is not set")


def test_a_time_zone_nobody_has_is_a_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    (tmp_path / "settings.json").write_text('{"timezone": "Asia/Kolkata"}', encoding="utf-8")
    by = {r["check"]: r for r in doctor.run("second", "http://127.0.0.1:9")}
    assert by["settings file"]["state"] == "ok" and "Asia/Kolkata" in by["settings file"]["detail"]
    (tmp_path / "settings.json").write_text('{"timezone": "Mars/Olympus"}', encoding="utf-8")
    by = {r["check"]: r for r in doctor.run("second", "http://127.0.0.1:9")}
    try:
        __import__("zoneinfo").ZoneInfo("Europe/Paris")
    except Exception:                       # this Python has no zone data: the check says so and does not fail
        assert by["settings file"]["state"] == "ok" and "not checked" in by["settings file"]["detail"]
    else:
        assert by["settings file"]["state"] == "FAIL"


def test_the_check_says_whether_transcripts_are_copied_and_that_an_unasked_owner_copies_nothing(tmp_path, monkeypatch):
    """A runner copies session transcripts to the server only on its owner's answer; the check shows the answer."""
    import os
    import time
    from sutradhar_agent import settings, shipper
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_KEYS", str(tmp_path / "keys"))
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_COPY_TRANSCRIPTS", raising=False)
    (tmp_path / "keys").mkdir()
    check = lambda: {r["check"]: r for r in doctor.run("second", "http://127.0.0.1:9")}["transcripts"]
    assert check()["state"] == "skip"                                   # no runner here: nothing to copy
    (tmp_path / "keys" / "runner-x.json").write_text("{}", encoding="utf-8")

    assert settings.DEFAULTS["copy_transcripts"] == "ask" and settings.copy_transcripts("runner-x") == "ask"
    r = check()
    assert r["state"] == "warn" and "runner-x" in r["detail"] and "has not been asked" in r["detail"]
    assert '"all" or "none"' in r["fix"]

    f, n = tmp_path / "settings.json", [0]

    def say(text):
        f.write_text(text, encoding="utf-8")
        n[0] += 1
        os.utime(f, (time.time() + 60 * n[0],) * 2)

    say('{"copy_transcripts": "none"}')
    r = check()
    assert r["state"] == "ok" and shipper.SAYS["none"] in r["detail"]
    say('{"copy_transcripts": "ALL"}')
    r = check()
    assert r["state"] == "ok" and shipper.SAYS["all"] in r["detail"]
    say('{"copy_transcripts": true}')                                   # not one of the two words: nothing is copied, and the check says why
    r = check()
    assert settings.copy_transcripts("runner-x") == "ask"
    assert r["state"] == "warn" and "'True'" in r["detail"] and "neither" in r["detail"]
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_COPY_TRANSCRIPTS", "none")    # a service file may say it too
    assert check()["state"] == "ok"
