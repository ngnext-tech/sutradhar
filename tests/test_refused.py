# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for what the check before commands refuses without asking, and for the words of a schedule. No database."""
import io
import json

import pytest

from sutradhar_agent import gate, settings


@pytest.fixture
def named(tmp_path, monkeypatch):
    """A machine whose owner has named two sites as never to be opened from it."""
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_BLOCKED_SITES", raising=False)
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_REFUSE_BROWSER_NAME", raising=False)
    (tmp_path / "settings.json").write_text(json.dumps({"blocked_sites": "forum.example, News.Example.org"}), encoding="utf-8")
    return tmp_path


def shell(command):
    return gate.refused("Bash", {"command": command})


def test_a_site_the_owner_named_is_never_opened_and_nothing_is_asked(named):
    assert settings.blocked_sites() == ["forum.example", "news.example.org"]
    for opens in ("curl -s https://forum.example/t/1", "wget -q https://old.forum.example/r/x",
                  "curl -sL 'https://news.example.org/item?id=1' | head", "git clone https://forum.example/a/b.git",
                  "python3 -c \"import requests; requests.get('https://www.forum.example/x.json')\"",
                  "node -e \"fetch('https://news.example.org/').then(r => r.text())\"",
                  "Invoke-WebRequest https://forum.example/ -OutFile x.html"):
        why = shell(opens)
        assert why and "is never opened from it" in why and "Do not try another way" in why, opens
    # a fetch tool or a browser tool given the address
    assert "forum.example is never opened" in gate.refused("WebFetch", {"url": "https://forum.example/t/1", "prompt": "summarise"})
    assert gate.refused("mcp__browser__navigate", {"url": "https://m.news.example.org/"})
    # not an opening: another site whose name only looks alike, a note that names the site, a search of one's own files
    for runs in ("curl https://notforum.example.net/x", "curl https://search.example.com/api?query=forum",
                 "curl https://forum.example.evil.test/x",
                 "python3 - <<'E'\nopen('ideas.md', 'a').write('seen at https://news.example.org/item?id=1\\n')\nE",
                 "grep -rn forum.example notes/", "echo 'see https://forum.example/t/1' >> log.md"):
        assert shell(runs) is None, runs
    assert gate.refused("WebSearch", {"query": "site:forum.example routers"}) is None   # a search does not leave from this machine
    assert gate.refused("Write", {"file_path": "a.md", "content": "https://forum.example/t/1"}) is None


def test_no_site_is_named_until_the_owner_names_one(tmp_path, monkeypatch):
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_DATA", str(tmp_path))
    monkeypatch.delenv("NG_NEXT_SUTRADHAR_BLOCKED_SITES", raising=False)
    assert settings.DEFAULTS["blocked_sites"] == "none" and settings.blocked_sites() == []
    assert shell("curl -s https://forum.example/t/1") is None
    # a list in the file is read as well as a line of names, and one machine can have its own
    (tmp_path / "settings.json").write_text(json.dumps(
        {"blocked_sites": ["a.example"], "runners": {"runner-two": {"blocked_sites": "b.example, c.example"}}}), encoding="utf-8")
    assert settings.blocked_sites() == ["a.example"] and settings.blocked_sites("runner-two") == ["b.example", "c.example"]


def test_a_fetch_does_not_call_itself_a_browser(named, monkeypatch):
    for disguised in ("curl -sSL -m 40 -A \"Mozilla/5.0 (X11; Linux x86_64) Gecko/20100101 Firefox/130.0\" https://docs.example/x",
                      "UA='x'; curl --user-agent 'Mozilla/5.0 Chrome/131' https://docs.example/x",
                      "curl -H 'User-Agent: Mozilla/5.0 (Macintosh) Safari/605' https://docs.example/x",
                      "python3 -c \"import requests; requests.get('https://docs.example', headers={'User-Agent': 'Mozilla/5.0'})\"",
                      "wget --user-agent=\"Mozilla/5.0 Firefox/131\" https://docs.example/x"):
        why = shell(disguised)
        assert why and "browser's name" in why and "do not disguise" in why, disguised
    for honest in ("curl -s https://docs.example/x", "curl -A 'topic-scan/1 (owner@example.org)' https://docs.example/x",
                   "curl -H 'Accept: application/json' https://api.docs.example/x",
                   "echo 'Mozilla/5.0 Firefox' > ua.txt", "grep -c Firefox access.log"):
        assert shell(honest) is None, honest
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_REFUSE_BROWSER_NAME", "no")           # an owner may turn this one off
    assert shell("curl -A 'Mozilla/5.0 Firefox/130.0' https://docs.example/x") is None
    assert shell("curl -A 'Mozilla/5.0 Firefox/130.0' https://forum.example/x")  # a named site stays refused


def test_the_refusal_stops_the_call_before_any_rule_is_looked_at(named, monkeypatch, capsys, tmp_path):
    """The hook exits 2 with the reason, and the session's trace says "refused": no server is asked."""
    log = tmp_path / "trace.log"
    monkeypatch.setenv("NG_NEXT_SUTRADHAR_GATE_LOG", str(log))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(
        {"tool_name": "Bash", "tool_input": {"command": "curl -s https://forum.example/t/1"}, "cwd": str(tmp_path)})))
    assert gate.check() == 2
    assert "forum.example is never opened from it" in capsys.readouterr().err
    assert log.read_text(encoding="utf-8").strip().endswith("Bash refused stopped")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls -la"}})))
    assert gate.check() == 0


def test_a_schedule_is_said_in_words():
    pytest.importorskip("psycopg")              # the console's module needs it; a machine with only the agent side skips this
    from sutradhar_console.app import schedule_words
    assert schedule_words("30 9,17 * * *") == "at 09:30, 17:30, every day"
    assert schedule_words("0 9 * * 1") == "at 09:00, on Monday"
    assert schedule_words("15 * * * *") == "every hour at :15, from 00:15 to 23:15, every day"
    assert schedule_words("0 9-21 * * *") == "every hour at :00, from 09:00 to 21:00, every day"
    assert schedule_words("0 6 1 * *") == "at 06:00, on day 1 of the month"


def test_grok_runs_behind_a_hook_written_for_the_run_and_taken_away_after(tmp_path, monkeypatch):
    from sutradhar_agent import adapters
    seen = {}

    def fake(argv, prompt, cwd, env, timeout):
        hooks = list((tmp_path / ".grok" / "hooks").glob("sutradhar-gate-*.json"))
        seen["hook"] = json.loads(hooks[0].read_text(encoding="utf-8")) if hooks else None
        seen["argv"] = argv
        return 0, json.dumps({"text": "ready", "stopReason": "end_turn", "sessionId": "s1", "modelUsage": {"grok-4.7": {}}}), ""

    monkeypatch.setattr(adapters, "find", lambda exe: exe)
    monkeypatch.setattr(adapters, "run_process", fake)
    from sutradhar_agent import profiles
    res = adapters.run_grok(profiles.Profile(name="helper", cli="grok"), "hi", str(tmp_path),
                            {"NG_NEXT_SUTRADHAR_JOB": "j1", "PYTHONPATH": "/repo", "HOME": "/home/x", "SECRET_TOKEN": "no"}, 30)
    assert res.ok and res.text == "ready" and res.model == "grok-4.7"
    h = seen["hook"]["hooks"]["PreToolUse"][0]["hooks"][0]
    assert h["args"] == ["-P", "-m", "sutradhar_agent.gate"] and h["failClosed"] is True
    assert h["env"] == {"NG_NEXT_SUTRADHAR_JOB": "j1", "PYTHONPATH": "/repo"}          # only what the check needs
    assert "--trust" in seen["argv"] and "--always-approve" in seen["argv"]
    assert not (tmp_path / ".grok").exists()                                             # taken away after the run
    # grok's own tool names are checked as the others are
    assert gate.classify("run_terminal_command", {"command": "rm -rf /srv/data"})[0] == "delete.files"
    assert gate.classify("search_replace", {"path": "/home/x/sutradhar-data/settings.json", "old_string": "a", "new_string": "b"})[0] == "protect.rules"
    # the copy that decides while settings.json is broken, and the copies kept before each change, are his too
    for p in ("/home/x/sutradhar-data/settings-backups/last-readable.json", "/home/x/sutradhar-data/settings-backups/changes.jsonl",
              r"C:\Users\x\sutradhar-data\settings-backups\settings.json.20261211-100000.000000001"):
        assert gate.classify("write", {"file_path": p, "content": "{}"})[0] == "protect.rules", p
    assert gate.classify("bash", {"command": "cp /tmp/x ~/sutradhar-data/settings-backups/last-readable.json"})[0] == "protect.rules"
    assert (gate.classify("bash", {"command": "cat ~/sutradhar-data/settings-backups/changes.jsonl"}) or ("free",))[0] != "protect.rules"
    assert gate.classify("write", {"path": "/w/.grok/hooks/sutradhar-gate-ab12.json", "content": "{}"})[0] == "protect.rules"   # the run's own check
    assert gate.classify("run_terminal_command", {"command": "rm .grok/hooks/sutradhar-gate-ab12.json"})[0] in ("protect.rules", "delete.files")


def test_a_cli_in_its_own_install_folder_is_found_without_it_being_on_path(tmp_path, monkeypatch):
    from sutradhar_agent import adapters
    import os
    import stat
    home = tmp_path / "home"
    (home / ".grok" / "bin").mkdir(parents=True)
    exe = home / ".grok" / "bin" / ("grok.exe" if os.name == "nt" else "grok")
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(adapters.Path, "home", lambda: home)
    assert adapters.find("grok").lower() == str(exe).lower()
    with pytest.raises(FileNotFoundError):
        adapters.find("abacus")


def test_the_check_loads_the_installed_package_never_one_in_the_runs_folder(tmp_path):
    """Review c0bed7ef of 0.9.83: started as `python -m sutradhar_agent.gate`, the check ran whatever package of that
    name stood in the run's current folder: a review's copy of the code under review, or one an agent wrote."""
    import subprocess
    import sys
    from pathlib import Path
    from sutradhar_agent import adapters
    repo = Path(adapters.__file__).resolve().parent.parent
    assert " -P -m sutradhar_agent.gate" in adapters.hook_command() and " -P -m sutradhar_agent.gate" in adapters.hook_command(powershell=True)
    hook = adapters.grok_hook(str(tmp_path), {"PYTHONPATH": str(repo)})
    try:
        import json
        held = json.loads(hook.read_text(encoding="utf-8"))
        assert '"-P", "-m", "sutradhar_agent.gate"' in json.dumps(held), held
    finally:
        hook.unlink()
    for wrapper in ("sut", "sut.cmd"):
        assert "-P -m sutradhar_agent.cli" in (repo / "bin" / wrapper).read_text(encoding="utf-8")
    fake = tmp_path / "sutradhar_agent"
    fake.mkdir()
    (fake / "__init__.py").write_text('raise SystemExit("the copy in the folder ran")', encoding="utf-8")
    env = {**__import__("os").environ, "PYTHONPATH": str(repo)}
    probe = "import sutradhar_agent; print(sutradhar_agent.__file__)"
    plain = subprocess.run([sys.executable, "-c", probe], cwd=tmp_path, env=env, capture_output=True, text=True)
    safe = subprocess.run([sys.executable, "-P", "-c", probe], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert "the copy in the folder ran" in plain.stderr                  # what happened before
    assert safe.returncode == 0 and Path(safe.stdout.strip()).resolve().parent.parent == repo, safe
    # review 31b69fff: a job's PYTHONPATH ended in an empty entry, which Python reads as the current folder even under -P,
    # so a json.py in the job's folder was imported by the check. Built as a job gets it, with the stock service's
    # environment (no PYTHONPATH of its own), from a folder that also holds a hostile json.py.
    (tmp_path / "json.py").write_text('raise SystemExit("the json.py in the folder ran")', encoding="utf-8")
    import os
    os.environ.pop("PYTHONPATH", None)
    built = adapters.py_path(str(repo))
    assert built == str(repo) and "" not in built.split(os.pathsep)
    probe = "import json, sutradhar_agent.gate; print(json.__file__)"
    old_way = subprocess.run([sys.executable, "-P", "-c", probe], cwd=tmp_path, capture_output=True, text=True,
                             env={**os.environ, "PYTHONPATH": str(repo) + os.pathsep})
    job_way = subprocess.run([sys.executable, "-P", "-c", probe], cwd=tmp_path, capture_output=True, text=True,
                             env={**os.environ, "PYTHONPATH": built})
    assert "the json.py in the folder ran" in old_way.stderr, old_way          # what a job had before
    assert job_way.returncode == 0 and Path(job_way.stdout.strip()).parent != tmp_path, job_way
    os.environ["PYTHONPATH"] = os.pathsep.join(["", "relative/dir", str(tmp_path / "abs")])
    assert adapters.py_path(str(repo)).split(os.pathsep) == [str(repo), str(tmp_path / "abs")]
    os.environ.pop("PYTHONPATH")
    from sutradhar_agent import runner, sessions
    import inspect
    src = inspect.getsource(runner)
    assert 'os.pathsep + os.environ.get("PYTHONPATH"' not in src and src.count("adapters.py_path(str(REPO))") == 2
    assert '"-P", "-m", "sutradhar_agent.sessions"' in inspect.getsource(sessions)      # a full session starts the same way
    assert 'if defined PYTHONPATH' in (repo / "bin" / "sut.cmd").read_text(encoding="utf-8")
